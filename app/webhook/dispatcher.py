"""Route one claimed WhatsApp message to the right service, then reply.

Single-step routing: interactive reply ids carry the state, staging rows and the
event log hold the drafts. Replies are sent only after the database commit.
"""
import hashlib
import logging
from dataclasses import dataclass
from datetime import datetime
from typing import Callable, ContextManager, Optional
from uuid import UUID

from app.config import Settings
from app.db import fetch_all, fetch_one
from app.engine.errors import EngineError
from app.integrations.gemini_parser import MessageParser
from app.integrations.storage import MediaStorage
from app.integrations.whatsapp_client import WhatsAppClient
from app.parsing.guards import ParseRejected
from app.parsing.prompts import build_prompt
from app.parsing.schemas import ParsedMessage
from app.services import (
    cards, stream1_work_done as stream1, stream2_material as stream2, stream3_attendance as stream3,
    stream4_machinery as stream4, stream5_indent as stream5, stream6_hindrance as stream6, stream7_qaqc as stream7,
)
from app.services.actors import load_actor
from app.services.common import (
    STAGING_TABLES, ButtonsReply, ListReply, Outcome, Sender, TextReply, UserError, load_own_staging,
    reject_entry, require_pending, staging_id_for,
)
from app.webhook.idempotency import claim_event, finish_event
from app.webhook.payload import SUPPORTED_TYPES, InboundMessage
from app.webhook.senders import lookup_sender
from app.workflows.gates import GateError, GateService

log = logging.getLogger(__name__)

UNSUPPORTED_REPLY = "I can only read text messages, camera photos and button / list taps."
HELP_REPLY = ("I could not understand that. You can send: work done (section, BOQ code, L x B x D), "
              "a material issue, a photo of the delivery challan, attendance (trade, headcount, section), "
              "a machine log (machine, meter start/end, diesel), an indent (material, quantity, by when), "
              "a hindrance (what stopped work, from and to time) or a QA/QC result (slump / cube strength).")
FAILURE_REPLY = "Something went wrong on our side and nothing was saved. Please send it again."
EXTENSIONS = {"image/jpeg": "jpg", "image/png": "png", "image/webp": "webp", "image/heic": "heic"}


# One entry per stream code: the [Confirm] step, the section pick and the section list for [More sections].
CONFIRM = {"WD": stream1.confirm, "MI": stream2.confirm_issue, "IN": stream2.confirm_inward,
           "AT": stream3.confirm, "PM": stream4.confirm, "SI": stream5.confirm, "HV": stream6.confirm,
           "QC": stream7.confirm}
PICK_SECTION = {"WD": stream1.pick_section, "MI": stream2.pick_issue_section, "AT": stream3.pick_section,
                "PM": stream4.pick_section, "SI": stream5.pick_section, "HV": stream6.pick_section,
                "QC": stream7.pick_section}
SECTION_OPTIONS = {"WD": stream1.section_options, "MI": stream2.issue_section_options,
                   "AT": stream3.section_options, "PM": stream4.section_options, "SI": stream5.section_options,
                   "HV": stream6.section_options, "QC": stream7.section_options}
# intents whose numbers are physical or contractual facts: a photo alone is never enough
TYPED_TEXT_INTENTS = ("WORK_DONE", "MATERIAL_ISSUE", "ATTENDANCE", "SITE_INDENT", "HINDRANCE", "QA_QC")


@dataclass
class Services:
    settings: Settings
    connect: Callable[[], ContextManager]
    whatsapp: WhatsAppClient
    storage: MediaStorage
    parser: MessageParser
    gates: Optional[GateService] = None      # approval gates (APV: / RJV: button taps); None = not available


def send_reply(whatsapp: WhatsAppClient, to: str, reply) -> None:
    if isinstance(reply, TextReply):
        whatsapp.send_text(to, reply.body)
    elif isinstance(reply, ButtonsReply):
        whatsapp.send_buttons(to, reply.body, reply.buttons)
    elif isinstance(reply, ListReply):
        whatsapp.send_list(to, reply.body, reply.button_label, reply.rows)


def _send_all(services: Services, to: str, replies) -> None:
    for reply in replies:
        try:
            send_reply(services.whatsapp, to, reply)
        except Exception:  # the data is already committed; a failed reply must not undo it
            log.exception("could not send WhatsApp reply")


def handle_message(services: Services, msg: InboundMessage) -> str:
    """Returns the final processing_status (or 'DUPLICATE')."""
    with services.connect() as conn:
        sender = lookup_sender(conn, msg.phone)
        with conn.transaction():
            claimed_at = claim_event(conn, msg, sender)
        if claimed_at is None:
            return "DUPLICATE"
        if sender is None:  # no reply: do not reveal the bot to strangers
            with conn.transaction():
                finish_event(conn, msg.message_id, claimed_at, "IGNORED_SENDER")
            return "IGNORED_SENDER"

        meta = {"media_path": None, "parsed_draft": None}
        try:
            if msg.type not in SUPPORTED_TYPES:
                status, replies = "UNSUPPORTED", [TextReply(UNSUPPORTED_REPLY)]
                with conn.transaction():
                    finish_event(conn, msg.message_id, claimed_at, status)
            elif not sender.project_ids:
                raise UserError("You are not assigned to any project yet. Please ask the office.")
            elif msg.type == "interactive":
                with conn.transaction():
                    outcome = _handle_action(conn, sender, msg.reply_id or "", services, msg.message_id)
                    finish_event(conn, msg.message_id, claimed_at, "PROCESSED", outcome)
                status, replies = "PROCESSED", outcome.replies
            else:
                status, replies = "PROCESSED", _handle_capture(services, conn, sender, msg, claimed_at, meta)
        except (UserError, ParseRejected, EngineError) as exc:
            status, replies = "PROCESSED", [TextReply(str(exc))]
            with conn.transaction():
                finish_event(conn, msg.message_id, claimed_at, status, error_detail=str(exc), **meta)
        except Exception as exc:
            log.exception("failed to process WhatsApp message %s", msg.message_id)
            status, replies = "FAILED", [TextReply(FAILURE_REPLY)]
            with conn.transaction():
                finish_event(conn, msg.message_id, claimed_at, status,
                             error_detail=f"{type(exc).__name__}: {exc}"[:1000], **meta)
    _send_all(services, msg.phone, replies)
    return status


# ---------------------------------------------------------------------------
# New capture: text or photo
# ---------------------------------------------------------------------------
def _prompt_context(conn, project_ids) -> tuple:
    boq = fetch_all(conn, """SELECT DISTINCT boq_item_code, item_description, unit FROM public.master_boq
                             WHERE project_id = ANY(%s) ORDER BY boq_item_code""", (list(project_ids),))
    materials = fetch_all(conn, """SELECT DISTINCT material_code, material_name, base_material_unit
                                   FROM public.materials WHERE project_id = ANY(%s) ORDER BY material_code""",
                          (list(project_ids),))
    assets = fetch_all(conn, """SELECT DISTINCT a.asset_id, a.asset_name, a.asset_type FROM public.machinery_assets a
                                JOIN public.projects p ON p.entity_or_division_id = a.entity_or_division_id
                                WHERE p.project_id = ANY(%s) ORDER BY a.asset_id""", (list(project_ids),))
    trades = fetch_all(conn, """SELECT DISTINCT trade FROM public.trade_wage_rates WHERE project_id = ANY(%s)
                                ORDER BY trade""", (list(project_ids),))
    return ([(r["boq_item_code"], r["item_description"], r["unit"]) for r in boq],
            [(r["material_code"], r["material_name"], r["base_material_unit"]) for r in materials],
            [(r["asset_id"], r["asset_name"], r["asset_type"]) for r in assets],
            [r["trade"] for r in trades])


def _store_photo(services: Services, sender: Sender, msg: InboundMessage) -> tuple:
    data, mime = services.whatsapp.get_media(msg.media_id)
    mime = mime.split(";")[0].strip().lower()
    if mime not in EXTENSIONS:
        raise UserError("Please send a camera photo (JPG or PNG).")
    folder = sender.project_ids[0] if len(sender.project_ids) == 1 else "unassigned"
    name = hashlib.sha256(msg.message_id.encode()).hexdigest()[:32]
    object_path = f"{folder}/{msg.timestamp:%Y/%m}/{name}.{EXTENSIONS[mime]}"
    return services.storage.upload_private(object_path, data, mime), (data, mime)


def _handle_capture(services: Services, conn, sender: Sender, msg: InboundMessage, claimed_at: datetime,
                    meta: dict) -> list:
    image = None
    if msg.type == "image":
        meta["media_path"], image = _store_photo(services, sender, msg)
    elif not (msg.text or "").strip():
        raise UserError(HELP_REPLY)
    boq, materials, assets, trades = _prompt_context(conn, sender.project_ids)
    parsed = services.parser.parse(build_prompt(boq, materials, msg.text, assets, trades), image)
    meta["parsed_draft"] = {
        "parsed": parsed.model_dump(mode="json"), "text": msg.text, "photo": meta["media_path"],
        "timestamp": msg.timestamp.isoformat(),
    }

    with conn.transaction():
        if len(sender.project_ids) > 1:
            rows = tuple((f"PRJ:{msg.message_id}:{p}", p, p) for p in sender.project_ids[:10])
            outcome = Outcome([ListReply("Which project is this for?", "Pick project", rows)])
        else:
            outcome = _create_from_draft(conn, sender, sender.project_ids[0], meta["parsed_draft"], msg.message_id)
        finish_event(conn, msg.message_id, claimed_at, "PROCESSED", outcome, **meta)
    return outcome.replies


def _create_from_draft(conn, sender: Sender, project_id: str, draft: dict, event_key: str,
                       vendor_id: Optional[str] = None, asset_id: Optional[str] = None) -> Outcome:
    parsed = ParsedMessage.model_validate(draft["parsed"])
    text, photo = draft.get("text"), draft.get("photo")
    timestamp = datetime.fromisoformat(draft["timestamp"])
    staging_id = staging_id_for(event_key)

    if parsed.intent == "MATERIAL_INWARD" and parsed.challan:
        return stream2.create_inward_draft(
            conn, sender, project_id, parsed.challan, text, photo is not None, timestamp, photo, staging_id,
            event_key, vendor_id)
    if parsed.intent == "MACHINERY_LOG" and parsed.machinery_log:   # meter photos may be OCR-read and verified
        if not (text or "").strip() and photo is None:
            raise UserError("Please send the meter photo or type the meter readings.")
        return stream4.create_draft(conn, sender, project_id, parsed.machinery_log, text, photo is not None,
                                    timestamp, photo, staging_id, event_key, asset_id)
    if parsed.intent in TYPED_TEXT_INTENTS and not (text or "").strip():
        # physical quantities are typed by a human, never read off a site photo
        raise UserError("Please type the numbers (measurements, headcount, quantity, times or test results) "
                        "as the message or photo caption.")
    if parsed.intent == "ATTENDANCE" and parsed.attendance:
        return stream3.create_draft(conn, sender, project_id, parsed.attendance, text, timestamp, photo, staging_id)
    if parsed.intent == "SITE_INDENT" and parsed.indent:
        return stream5.create_draft(conn, sender, project_id, parsed.indent, text, timestamp, staging_id)
    if parsed.intent == "HINDRANCE" and parsed.hindrance:
        return stream6.create_draft(conn, sender, project_id, parsed.hindrance, text, timestamp, photo, staging_id)
    if parsed.intent == "QA_QC" and parsed.qa_qc:
        return stream7.create_draft(conn, sender, project_id, parsed.qa_qc, text, timestamp, photo, staging_id)
    if parsed.intent == "WORK_DONE" and parsed.work_done:
        return stream1.create_draft(conn, sender, project_id, parsed.work_done, text, timestamp, photo, staging_id)
    if parsed.intent == "MATERIAL_ISSUE" and parsed.material_issue:
        return stream2.create_issue_draft(conn, sender, project_id, parsed.material_issue, text, timestamp,
                                          staging_id)
    raise UserError(HELP_REPLY)


# ---------------------------------------------------------------------------
# Button / list taps
# ---------------------------------------------------------------------------
def _resume_draft(conn, sender: Sender, kind: str, event_key: str, choice: str) -> Outcome:
    """PRJ: / VEN: / AST: pick -> rebuild from the stored draft (no second LLM call)."""
    event = fetch_one(conn, """SELECT project_id, parsed_draft, staging_id FROM public.whatsapp_webhook_events
                               WHERE message_id = %s AND sender_user_id = %s FOR UPDATE""",
                      (event_key, sender.user_id))
    if event is None or event["parsed_draft"] is None:
        raise UserError("That message has expired. Please send it again.")
    if event["staging_id"] is not None:
        raise UserError("That message was already handled. Nothing changed.")
    project_id = choice if kind == "PRJ" else event["project_id"]
    if project_id not in sender.project_ids:
        raise UserError("You are not assigned to that project.")
    outcome = _create_from_draft(conn, sender, project_id, event["parsed_draft"], event_key,
                                 vendor_id=choice if kind == "VEN" else None,
                                 asset_id=choice if kind == "AST" else None)
    conn.execute("""UPDATE public.whatsapp_webhook_events SET project_id = %s, staging_table = %s, staging_id = %s
                    WHERE message_id = %s""",
                 (project_id, outcome.staging_table, outcome.staging_id, event_key))
    return outcome


def _decide_approval(conn, services: Optional[Services], sender: Sender, request_id: str, approve: bool,
                     message_id: str) -> Outcome:
    """APV: / RJV: tap -> resume the paused approval graph. Authority, the approval_limit_inr cap and idempotency
    are all enforced by GateService.decide (the WhatsApp message id is the idempotency key)."""
    if services is None or services.gates is None:
        raise UserError("Approvals are not available right now. Please use the dashboard.")
    try:
        rid = UUID(request_id)
    except ValueError:
        raise UserError("I did not recognise that button.")
    try:
        result = services.gates.decide(rid, load_actor(conn, sender.user_id), "APPROVE" if approve else "REJECT",
                                       None, None, f"wa:{message_id}")
    except GateError as exc:
        raise UserError(str(exc))
    verb = "approved" if result["status"] == "APPROVED" else "rejected"
    return Outcome([TextReply(f"✅ Done: the request was {verb}.")])


def _handle_action(conn, sender: Sender, reply_id: str, services: Optional[Services] = None,
                   message_id: str = "") -> Outcome:
    kind, _, rest = reply_id.partition(":")
    if kind in ("APV", "RJV"):
        return _decide_approval(conn, services, sender, rest, kind == "APV", message_id)
    if kind in ("PRJ", "VEN", "AST"):
        event_key, _, choice = rest.rpartition(":")
        return _resume_draft(conn, sender, kind, event_key, choice)

    parts = rest.split(":")
    try:
        stream, staging_id = parts[0], UUID(parts[1])
        if stream not in STAGING_TABLES:
            raise ValueError(stream)
        argument = parts[2] if kind in ("SEC", "MORE", "POUR") else None
    except (IndexError, ValueError):
        raise UserError("I did not recognise that button. Please send the entry again.")

    if kind == "CNF":
        return CONFIRM[stream](conn, sender, staging_id)
    if kind == "EDT":
        return reject_entry(conn, sender, stream, staging_id)
    if kind == "SEC" and stream in PICK_SECTION:
        return PICK_SECTION[stream](conn, sender, staging_id, argument)
    if kind == "POUR" and stream == "QC":
        try:
            pour_batch_id = UUID(argument)
        except (TypeError, ValueError):
            raise UserError("I did not recognise that button. Please send the entry again.")
        return stream7.pick_pour(conn, sender, staging_id, pour_batch_id)
    if kind == "MORE" and stream in SECTION_OPTIONS and argument.isdigit():
        row = load_own_staging(conn, sender, stream, staging_id)
        require_pending(row)
        options = SECTION_OPTIONS[stream](conn, row)
        return Outcome([cards.section_list(stream, staging_id, row["section_name"], options, int(argument))],
                       row["project_id"], STAGING_TABLES[stream], staging_id)
    raise UserError("I did not recognise that button. Please send the entry again.")
