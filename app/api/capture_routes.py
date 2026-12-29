"""Read-only views for the dashboard: parsed field captures (WhatsApp draft JSON + what it became) and the approval
decision log. No writes, no arithmetic: every number is read from a stored row (Decimal -> string on the way out).
Queries run as the signed-in user, so Postgres RLS filters them as well."""
from fastapi import APIRouter, Depends

from app.api.deps import db, project_actor
from app.api.serialize import ok
from app.db import acting_as, fetch_all
from app.matching.section_matcher import match_section
from app.services.actors import Actor
from app.services.common import project_sections, section_aliases

router = APIRouter(prefix="/api/projects/{project_id}")
CAPTURE_LIMIT = 20
LOG_LIMIT = 50


@router.get("/field-captures")
def field_captures(project_id: str, actor: Actor = Depends(project_actor), conn=Depends(db)):
    """Newest first: the parsed JSON the model produced (with its field confidences), the typed staging row it became
    and, for cube results, the linked QA/QC check and the billing-hold status of the pour's eMB rows."""
    with acting_as(conn, actor.user_id):
        events = fetch_all(conn, """
            SELECT e.message_id, e.created_at, e.message_type, e.processing_status, e.parsed_draft, e.staging_table,
                   e.staging_id, u.full_name AS sender
            FROM public.whatsapp_webhook_events e LEFT JOIN public.user_roles u ON u.user_id = e.sender_user_id
            WHERE e.project_id = %s AND e.parsed_draft IS NOT NULL
            ORDER BY e.created_at DESC, e.message_id LIMIT %s""", (project_id, CAPTURE_LIMIT))
        sections = project_sections(conn, project_id)
        aliases = section_aliases(project_id)
        out = []
        for e in events:
            parsed = (e["parsed_draft"] or {}).get("parsed") or {}
            item = {"message_id": e["message_id"], "received_at": e["created_at"], "sender": e["sender"],
                    "message_type": e["message_type"], "source_text": (e["parsed_draft"] or {}).get("text"),
                    "parsed": parsed, "stream": e["staging_table"], "staging_id": e["staging_id"]}
            qc = parsed.get("qa_qc") or {}
            if qc.get("section_name"):
                m = match_section(qc["section_name"], sections, aliases)
                top = m.ranked[0] if m.ranked else None
                item["section_match"] = {"typed": qc["section_name"], "official_section_name":
                                         m.matched.section_name if m.matched else None,
                                         "score": f"{top.score:.0f}" if top else None, "auto_mapped": m.matched is not None}
            if e["staging_table"] == "qa_qc_staging" and e["staging_id"]:
                item["qa_qc"] = _qa_qc_view(conn, project_id, e["staging_id"])
            out.append(item)
    return ok(out)


def _qa_qc_view(conn, project_id: str, staging_id) -> dict:
    rows = fetch_all(conn, """
        SELECT s.entry_confirmation_status, s.boq_item_code, s.cube_test_age_days, s.compressive_strength_mpa,
               s.slump_mm, s.pour_batch_id, c.pass_fail_status, c.target_characteristic_strength_mpa, c.ncr_id,
               c.ncr_closure_signoff
        FROM public.qa_qc_staging s
        LEFT JOIN public.qa_qc_checks c ON c.project_id = s.project_id AND c.staging_id = s.staging_id
        WHERE s.project_id = %s AND s.staging_id = %s""", (project_id, staging_id))
    if not rows:
        return {}
    r = rows[0]
    emb = []
    if r["pour_batch_id"]:
        emb = fetch_all(conn, """
            SELECT emb_entry_id, boq_item_code, computed_qty, unit, billing_hold_status
            FROM public.emb_entries WHERE project_id = %s AND pour_batch_id = %s ORDER BY "timestamp", emb_entry_id""",
                        (project_id, r["pour_batch_id"]))
    return {**r, "approved": r["pass_fail_status"] is not None, "emb_rows": emb}


@router.get("/approval-log")
def approval_log(project_id: str, actor: Actor = Depends(project_actor), conn=Depends(db)):
    """Every recorded decision on this project's approval gates, newest first, with who decided and the outcome."""
    with acting_as(conn, actor.user_id):
        rows = fetch_all(conn, """
            SELECT d.decision_id, d.created_at, d.decision, d.note, d.result_status, d.idempotency_key,
                   r.gate_type, r.subject_ref, r.status AS request_status, r.created_at AS requested_at,
                   du.full_name AS decided_by, du.role AS decided_by_role, ru.full_name AS requested_by
            FROM public.approval_decisions d
            JOIN public.approval_requests r ON r.approval_request_id = d.approval_request_id
            JOIN public.user_roles du ON du.user_id = d.decided_by_user_id
            JOIN public.user_roles ru ON ru.user_id = r.requested_by_user_id
            WHERE d.project_id = %s ORDER BY d.created_at DESC, d.decision_id LIMIT %s""", (project_id, LOG_LIMIT))
    return ok(rows)
