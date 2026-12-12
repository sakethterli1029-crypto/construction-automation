"""Approval gates: one LangGraph graph (interrupt() + PostgresSaver) over the existing approval primitives.

    notify -> wait [interrupt] -> apply -> finish          (apply refused -> back to wait, the gate stays open)

* `approval_requests` mirrors every paused thread (thread_id == approval_request_id) and is the dashboard inbox.
* `decide()` is the only way a decision enters: authority is checked (app.engine.approvals), the decision is
  recorded under a unique idempotency key, a per-request advisory lock serialises concurrent decisions, and the
  graph is resumed with Command(resume=...). Replaying a key returns the stored result and writes nothing.
* `apply` runs the domain primitive in ONE transaction that also flips the request status, so a crash and
  replay can never write twice: a replay finds the request already decided and skips.
* No LLM and no arithmetic of its own: amounts come from app.engine.approvals via app.workflows.handlers.
"""
import hashlib
import json
import logging
import threading
from contextlib import contextmanager
from datetime import date
from decimal import Decimal
from typing import Any, Callable, Dict, List, Optional, Tuple, TypedDict
from uuid import UUID, uuid4

import psycopg
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command, interrupt
from psycopg.types.json import Jsonb

from app.db import fetch_all, fetch_one
from app.engine.approvals import (
    GATE_ROLES, authorize_decision, authorize_rejection, eligible, inbox_entry, is_director_only, requires_director,
)
from app.engine.errors import ApprovalLimitExceededError, ApprovalNotAuthorizedError, EngineError
from app.integrations.whatsapp_client import WhatsAppClient
from app.services import cards
from app.services.actors import Actor, load_actor
from app.services.common import ButtonsReply, TextReply
from app.services.promotion import ApprovalError
from app.workflows.checkpointer import Checkpointer
from app.workflows.handlers import GATE_LABELS, HANDLERS

log = logging.getLogger(__name__)

# a refusal by the domain (ceiling breach, missing note, over limit, RLS / trigger): the gate stays open
DOMAIN_ERRORS = (EngineError, ApprovalError, psycopg.errors.RestrictViolation, psycopg.errors.InsufficientPrivilege,
                 psycopg.errors.CheckViolation)


class GateError(Exception):
    status_code = 400


class NotFound(GateError):
    status_code = 404


class Forbidden(GateError):
    status_code = 403


class Conflict(GateError):
    status_code = 409


class Refused(GateError):
    """The decision was understood but the domain refused it; the approval stays open."""
    status_code = 422


ERRORS_BY_CODE = {403: Forbidden, 404: NotFound, 409: Conflict, 422: Refused}


class GateState(TypedDict, total=False):
    request_id: str
    decision: dict
    last_error: Optional[str]
    outcome: Optional[str]


def _send(whatsapp: WhatsAppClient, to: str, reply) -> None:
    if isinstance(reply, ButtonsReply):
        whatsapp.send_buttons(to, reply.body, reply.buttons)
    else:
        whatsapp.send_text(to, reply.body)


class GateService:
    def __init__(self, connect: Callable, whatsapp: WhatsAppClient, open_checkpointer: Callable[[], Checkpointer]):
        self._connect = connect
        self.whatsapp = whatsapp
        self._open_checkpointer = open_checkpointer
        self._checkpointer: Optional[Checkpointer] = None
        self._graph = None
        self._build_lock = threading.Lock()

    # ------------------------------------------------------------------ graph
    @property
    def graph(self):
        with self._build_lock:
            if self._graph is None:
                self._checkpointer = self._open_checkpointer()
                self._graph = self._build(self._checkpointer.saver)
            return self._graph

    def close(self) -> None:
        with self._build_lock:
            if self._checkpointer is not None:
                self._checkpointer.close()
            self._checkpointer = self._graph = None

    def _build(self, saver):
        g = StateGraph(GateState)
        g.add_node("notify", self._node_notify)
        g.add_node("wait", self._node_wait)
        g.add_node("apply", self._node_apply)
        g.add_node("finish", self._node_finish)
        g.add_edge(START, "notify")
        g.add_edge("notify", "wait")
        g.add_edge("wait", "apply")
        g.add_conditional_edges("apply", lambda s: "wait" if s.get("last_error") else "finish",
                                {"wait": "wait", "finish": "finish"})
        g.add_edge("finish", END)
        return g.compile(checkpointer=saver)

    @staticmethod
    def _cfg(rid: UUID) -> dict:
        return {"configurable": {"thread_id": str(rid)}}

    def _node_notify(self, state: GateState) -> dict:
        self.notify_approvers(UUID(state["request_id"]))
        return {}

    def _node_wait(self, state: GateState) -> dict:
        # Nothing may happen before interrupt(): LangGraph re-runs this node from the top when it resumes.
        decision = interrupt({"request_id": state["request_id"], "last_error": state.get("last_error")})
        return {"decision": decision}

    def _node_apply(self, state: GateState) -> dict:
        rid = UUID(state["request_id"])
        try:
            outcome = self._apply(rid, state["decision"])
        except DOMAIN_ERRORS as exc:
            self._record_error(rid, str(exc))
            return {"last_error": str(exc), "outcome": None}
        return {"last_error": None, "outcome": outcome}

    def _node_finish(self, state: GateState) -> dict:
        try:
            self._notify_outcome(UUID(state["request_id"]))
        except Exception:
            log.exception("could not send the approval outcome notice")
        return {}

    # ------------------------------------------------------------------ apply (one transaction)
    def _apply(self, rid: UUID, d: dict) -> str:
        with self._connect() as conn:
            with conn.transaction():
                req = fetch_one(conn, "SELECT * FROM public.approval_requests WHERE approval_request_id = %s FOR UPDATE",
                                (rid,))
                if req is None:
                    raise EngineError("approval request not found")
                if req["status"] != "PENDING":      # replay after a crash: already applied, write nothing
                    return req["status"]
                approver = UUID(d["user_id"])
                actor = load_actor(conn, approver)
                actor.require_member(req["project_id"])
                handler = HANDLERS[req["gate_type"]]
                note = (d.get("note") or "").strip() or None
                if d["decision"] == "APPROVE":
                    authorize_decision(req["gate_type"], actor.role, actor.approval_limit_inr, req["subject_amount_inr"])
                    handler.approve(conn, approver, req, note, d.get("overrides") or {})
                    status = "APPROVED"
                else:
                    authorize_rejection(req["gate_type"], actor.role)
                    handler.reject(conn, approver, req, note)
                    status = "REJECTED"
                conn.execute("""UPDATE public.approval_requests SET status = %s, decided_by_user_id = %s,
                                decided_at = now(), decision_note = %s, last_error = NULL
                                WHERE approval_request_id = %s""", (status, approver, note, rid))
                return status

    def _record_error(self, rid: UUID, message: str) -> None:
        with self._connect() as conn:
            conn.execute("UPDATE public.approval_requests SET last_error = %s WHERE approval_request_id = %s",
                         (message[:1000], rid))

    # ------------------------------------------------------------------ opening a gate
    def open_gate(self, conn, gate_type: str, project_id: str, subject_ref: str, requested_by: UUID,
                  payload: Optional[dict] = None) -> Tuple[UUID, bool]:
        """Insert the PENDING approval_requests row (or find the live one). Call inside the caller's transaction
        together with whatever created the subject, then call launch() after it commits."""
        if gate_type not in HANDLERS:
            raise EngineError(f"unknown approval gate {gate_type!r}")
        payload = payload or {}
        amount = HANDLERS[gate_type].amount(conn, project_id, subject_ref, payload)
        limits = self._non_director_limits(conn, project_id)
        director_only = is_director_only(gate_type)
        escalated = (not director_only) and requires_director(gate_type, amount, limits)
        rid = uuid4()
        row = fetch_one(conn, """
            INSERT INTO public.approval_requests (approval_request_id, project_id, gate_type, subject_ref,
              subject_amount_inr, director_only, escalated_to_director, thread_id, payload, requested_by_user_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (gate_type, project_id, subject_ref) WHERE status = 'PENDING' DO NOTHING
            RETURNING approval_request_id""",
                        (rid, project_id, gate_type, subject_ref, amount, director_only, escalated, str(rid),
                         Jsonb(payload), requested_by))
        if row is not None:
            return rid, True
        live = fetch_one(conn, """SELECT approval_request_id FROM public.approval_requests
                                  WHERE gate_type = %s AND project_id = %s AND subject_ref = %s AND status = 'PENDING'""",
                         (gate_type, project_id, subject_ref))
        return live["approval_request_id"], False

    @staticmethod
    def _non_director_limits(conn, project_id: str) -> List[Decimal]:
        return [r["approval_limit_inr"] for r in fetch_all(conn, """
            SELECT u.approval_limit_inr FROM public.user_roles u JOIN public.projects p ON p.project_id = %s
            WHERE u.is_active AND u.role IN ('BILLING_ENGINEER', 'ADMIN')
              AND EXISTS (SELECT 1 FROM public.user_project_assignments a
                          WHERE a.user_id = u.user_id AND a.project_id = p.project_id)""", (project_id,))]

    def request_gate(self, gate_type: str, project_id: str, subject_ref: str, requested_by: UUID,
                     payload: Optional[dict] = None) -> UUID:
        """open_gate in its own transaction, then launch."""
        with self._connect() as conn:
            with conn.transaction():
                rid, _ = self.open_gate(conn, gate_type, project_id, subject_ref, requested_by, payload)
        self.launch(rid)
        return rid

    def launch(self, rid: UUID) -> None:
        """Start the graph for a PENDING request that has no checkpoint yet (safe to call any number of times)."""
        with self._request_lock(rid):
            if self.graph.checkpointer.get_tuple(self._cfg(rid)) is not None:
                return
            with self._connect() as conn:
                req = fetch_one(conn, "SELECT status FROM public.approval_requests WHERE approval_request_id = %s",
                                (rid,))
            if req is not None and req["status"] == "PENDING":
                self.graph.invoke({"request_id": str(rid)}, self._cfg(rid))

    @contextmanager
    def _request_lock(self, rid: UUID):
        """Serialise everything that touches one thread (a session advisory lock on a dedicated connection)."""
        key = rid.int % (2 ** 63)
        with self._connect() as conn:
            conn.execute("SELECT pg_advisory_lock(%s)", (key,))
            try:
                yield
            finally:
                conn.execute("SELECT pg_advisory_unlock(%s)", (key,))

    # ------------------------------------------------------------------ deciding
    def decide(self, rid: UUID, actor: Actor, decision: str, note: Optional[str], overrides: Optional[dict],
               idempotency_key: str) -> dict:
        if decision not in ("APPROVE", "REJECT"):
            raise Refused("decision must be APPROVE or REJECT")
        if not idempotency_key or len(idempotency_key) > 128:
            raise Refused("an Idempotency-Key of 1-128 characters is required")
        overrides = overrides or {}
        digest = hashlib.sha256(json.dumps(
            {"r": str(rid), "d": decision, "n": note or "", "o": overrides, "u": str(actor.user_id)},
            sort_keys=True, default=str).encode()).hexdigest()

        with self._connect() as conn:
            req = fetch_one(conn, "SELECT * FROM public.approval_requests WHERE approval_request_id = %s", (rid,))
            if req is None:
                raise NotFound("approval request not found")
            if not actor.is_member(req["project_id"]):
                raise Forbidden("you are not assigned to this project")
            replay = self._replay(conn, idempotency_key, rid, digest)
            if replay is not None:
                return replay
            try:
                if decision == "APPROVE":
                    authorize_decision(req["gate_type"], actor.role, actor.approval_limit_inr, req["subject_amount_inr"])
                else:
                    authorize_rejection(req["gate_type"], actor.role)
            except ApprovalLimitExceededError as exc:
                escalated = self._escalate(conn, req)
                raise Forbidden(f"{exc}" + (". It has been escalated to a Director." if escalated else
                                            ". Ask a colleague with a higher limit."))
            except ApprovalNotAuthorizedError as exc:
                raise Forbidden(str(exc))
            conn.execute("""INSERT INTO public.approval_decisions (approval_request_id, project_id, idempotency_key,
                            decided_by_user_id, decision, note, request_hash) VALUES (%s, %s, %s, %s, %s, %s, %s)
                            ON CONFLICT (idempotency_key) DO NOTHING""",
                         (rid, req["project_id"], idempotency_key, actor.user_id, decision, note, digest))

        with self._request_lock(rid):
            with self._connect() as conn:
                replay = self._replay(conn, idempotency_key, rid, digest)       # a concurrent twin finished first
                if replay is not None:
                    return replay
                req = fetch_one(conn, "SELECT status FROM public.approval_requests WHERE approval_request_id = %s",
                                (rid,))
                if req["status"] != "PENDING":
                    decided = fetch_one(conn, "SELECT status, decided_by_user_id FROM public.approval_requests "
                                              "WHERE approval_request_id = %s", (rid,))
                    mine = (decided["decided_by_user_id"] == actor.user_id
                            and decided["status"] == ("APPROVED" if decision == "APPROVE" else "REJECTED"))
                    if not mine:
                        return self._finish_decision(conn, idempotency_key, 409,
                                                     {"error": f"this request is already {req['status']}"})
                    # applied just before a crash: let the graph finish, then report success
                    try:
                        self._run_graph(rid, {"decision": decision, "user_id": str(actor.user_id), "note": note,
                                              "overrides": overrides, "idempotency_key": idempotency_key})
                    except Conflict:
                        pass
                    return self._finish_decision(conn, idempotency_key, 200, {
                        "request_id": str(rid), "status": decided["status"]})
            payload = {"decision": decision, "user_id": str(actor.user_id), "note": note, "overrides": overrides,
                       "idempotency_key": idempotency_key}
            try:
                values = self._run_graph(rid, payload)
            except Conflict as exc:
                with self._connect() as conn:
                    self._finish_decision(conn, idempotency_key, 409, {"error": str(exc)})
            with self._connect() as conn:
                if values.get("outcome") in ("APPROVED", "REJECTED"):
                    return self._finish_decision(conn, idempotency_key, 200, {
                        "request_id": str(rid), "status": values["outcome"]})
                return self._finish_decision(conn, idempotency_key, 422, {
                    "error": values.get("last_error") or "the decision was not applied"})

    def _run_graph(self, rid: UUID, payload: dict) -> dict:
        g, cfg = self.graph, self._cfg(rid)
        if g.checkpointer.get_tuple(cfg) is None:
            g.invoke({"request_id": str(rid)}, cfg)                  # launch crashed earlier: start it now
        pending = g.get_state(cfg).next
        if pending == ("wait",):
            g.invoke(Command(resume=payload), cfg)
        elif pending == ("apply",):                                  # an earlier apply died mid-way: redo it with THIS decision
            g.update_state(cfg, {"decision": payload}, as_node="wait")
            g.invoke(None, cfg)
        else:
            raise Conflict("this approval has already completed")
        return g.get_state(cfg).values

    def _replay(self, conn, key: str, rid: UUID, digest: str) -> Optional[dict]:
        row = fetch_one(conn, "SELECT * FROM public.approval_decisions WHERE idempotency_key = %s", (key,))
        if row is None:
            return None
        if row["approval_request_id"] != rid or row["request_hash"] != digest:
            raise Refused("this Idempotency-Key was already used for a different request")
        if row["result_status"] == "PROCESSING":
            return None
        body = dict(row["result_body"] or {})
        code = body.pop("status_code", 200)
        if code != 200:
            raise ERRORS_BY_CODE.get(code, GateError)(body.get("error", "refused"))
        return {**body, "replayed": True}

    def _finish_decision(self, conn, key: str, code: int, body: dict) -> dict:
        conn.execute("""UPDATE public.approval_decisions SET result_status = %s, result_body = %s
                        WHERE idempotency_key = %s""",
                     ("APPLIED" if code == 200 else "FAILED", Jsonb({**body, "status_code": code}), key))
        if code != 200:
            raise ERRORS_BY_CODE.get(code, GateError)(body.get("error", "refused"))
        return {**body, "replayed": False}

    # ------------------------------------------------------------------ inbox and evidence
    def list_inbox(self, conn, actor: Actor, project_id: Optional[str] = None, status: str = "PENDING") -> List[dict]:
        projects = [project_id] if project_id else list(actor.project_ids)
        if project_id and not actor.is_member(project_id):
            raise Forbidden("you are not assigned to this project")
        rows = fetch_all(conn, """
            SELECT r.*, u.full_name AS requested_by_name FROM public.approval_requests r
            JOIN public.user_roles u ON u.user_id = r.requested_by_user_id
            WHERE r.project_id = ANY(%s) AND r.status = %s ORDER BY r.created_at, r.approval_request_id""",
                         (projects, status))
        out = []
        for r in rows:
            entry = inbox_entry(r["gate_type"], actor.role, actor.approval_limit_inr, r["subject_amount_inr"])
            if not entry.visible:
                continue
            can_decide, reason = entry.can_decide, entry.reason
            if can_decide and r["escalated_to_director"] and actor.role != "DIRECTOR":
                can_decide, reason = False, "Escalated to a Director: above every Billing Engineer / Admin limit"
            out.append({
                "approval_request_id": str(r["approval_request_id"]), "project_id": r["project_id"],
                "gate_type": r["gate_type"], "label": GATE_LABELS[r["gate_type"]], "subject_ref": r["subject_ref"],
                "subject_amount_inr": r["subject_amount_inr"], "director_only": r["director_only"],
                "escalated_to_director": r["escalated_to_director"], "status": r["status"],
                "requested_by": r["requested_by_name"], "created_at": r["created_at"].isoformat(),
                "can_decide": can_decide, "cannot_decide_reason": reason, "last_error": r["last_error"],
                "requires_resolution_note": HANDLERS[r["gate_type"]].requires_note(conn, r)})
        return out

    def get_request(self, conn, actor: Actor, rid: UUID) -> dict:
        req = fetch_one(conn, "SELECT * FROM public.approval_requests WHERE approval_request_id = %s", (rid,))
        if req is None:
            raise NotFound("approval request not found")
        if not actor.is_member(req["project_id"]):
            raise Forbidden("you are not assigned to this project")
        entry = inbox_entry(req["gate_type"], actor.role, actor.approval_limit_inr, req["subject_amount_inr"])
        if not entry.visible:
            raise Forbidden(f"role {actor.role} cannot view this approval")
        return {"approval_request_id": str(rid), "project_id": req["project_id"], "gate_type": req["gate_type"],
                "label": GATE_LABELS[req["gate_type"]], "subject_ref": req["subject_ref"],
                "subject_amount_inr": req["subject_amount_inr"], "status": req["status"],
                "director_only": req["director_only"], "escalated_to_director": req["escalated_to_director"],
                "decision_note": req["decision_note"], "last_error": req["last_error"],
                "can_decide": entry.can_decide, "cannot_decide_reason": entry.reason,
                "evidence": HANDLERS[req["gate_type"]].describe(conn, req)}

    # ------------------------------------------------------------------ notifications (best effort)
    def _recipients(self, conn, req: dict) -> List[dict]:
        roles = ["DIRECTOR"] if (req["director_only"] or req["escalated_to_director"]) else list(GATE_ROLES[req["gate_type"]])
        rows = fetch_all(conn, """
            SELECT u.user_id, u.role, u.approval_limit_inr, u.whatsapp_phone_e164 FROM public.user_roles u
            JOIN public.projects p ON p.project_id = %(p)s
            WHERE u.is_active AND u.role = ANY(%(roles)s)
              AND (EXISTS (SELECT 1 FROM public.user_project_assignments a
                           WHERE a.user_id = u.user_id AND a.project_id = p.project_id)
                   OR (u.role = 'DIRECTOR' AND u.entity_or_division_id = p.entity_or_division_id))
            ORDER BY u.user_id""", {"p": req["project_id"], "roles": roles})
        return [r for r in rows if eligible(req["gate_type"], r["role"], r["approval_limit_inr"],
                                            req["subject_amount_inr"])]

    def _send_to_approvers(self, conn, req: dict) -> int:
        handler = HANDLERS[req["gate_type"]]
        lines = [f"*{GATE_LABELS[req['gate_type']]}* needs your approval", f"Project: {req['project_id']}",
                 f"Ref: {req['subject_ref']}"]
        if req["subject_amount_inr"] is not None:
            lines.append(f"Amount: {cards.format_inr(req['subject_amount_inr'])}")
        if req["director_only"]:
            lines.append("Director sign-off required.")
        elif req["escalated_to_director"]:
            lines.append("Escalated: above the Billing Engineer / Admin limits.")
        card = cards.approval_card(req["approval_request_id"], lines, not handler.requires_note(conn, req))
        sent = 0
        for r in self._recipients(conn, req):
            try:
                _send(self.whatsapp, r["whatsapp_phone_e164"], card)
                sent += 1
            except Exception:
                log.exception("could not notify approver")
        return sent

    def notify_approvers(self, rid: UUID) -> int:
        """Claim notified_at first so a replayed node never messages twice; give the claim back if nobody got it."""
        with self._connect() as conn:
            req = fetch_one(conn, """UPDATE public.approval_requests SET notified_at = now()
                                     WHERE approval_request_id = %s AND status = 'PENDING' AND notified_at IS NULL
                                     RETURNING *""", (rid,))
            if req is None:
                return 0
            try:
                sent = self._send_to_approvers(conn, req)
            except Exception:
                log.exception("approval notification failed")
                sent = 0
            if sent == 0:
                conn.execute("UPDATE public.approval_requests SET notified_at = NULL WHERE approval_request_id = %s",
                             (rid,))
            return sent

    def _escalate(self, conn, req: dict) -> bool:
        """Flag the request for Directors only when no Billing Engineer / Admin of the project can cover the amount
        (limits may have changed since it was opened). Returns True when the request is now escalated."""
        if req["director_only"]:
            return False
        if not requires_director(req["gate_type"], req["subject_amount_inr"],
                                 self._non_director_limits(conn, req["project_id"])):
            return bool(req["escalated_to_director"])
        row = fetch_one(conn, """UPDATE public.approval_requests SET escalated_to_director = true
                                 WHERE approval_request_id = %s AND status = 'PENDING' AND NOT escalated_to_director
                                 RETURNING *""", (req["approval_request_id"],))
        if row is not None:
            try:
                self._send_to_approvers(conn, row)
            except Exception:
                log.exception("escalation notice failed")
        return True

    def _notify_outcome(self, rid: UUID) -> None:
        with self._connect() as conn:
            row = fetch_one(conn, """
                SELECT r.gate_type, r.subject_ref, r.status, r.decision_note, d.full_name AS decider,
                       q.whatsapp_phone_e164 AS phone
                FROM public.approval_requests r
                JOIN public.user_roles q ON q.user_id = r.requested_by_user_id AND q.is_active
                LEFT JOIN public.user_roles d ON d.user_id = r.decided_by_user_id
                WHERE r.approval_request_id = %s""", (rid,))
        if row is None or row["status"] == "PENDING":
            return
        text = f"{GATE_LABELS[row['gate_type']]} {row['subject_ref']} was {row['status'].lower()} by {row['decider']}."
        if row["decision_note"]:
            text += f" Note: {row['decision_note']}"
        self.whatsapp.send_text(row["phone"], text)

    # ------------------------------------------------------------------ maintenance (scheduler)
    def resume_orphans(self) -> int:
        """PENDING requests whose graph never started (a crash between commit and launch)."""
        with self._connect() as conn:
            ids = [r["approval_request_id"] for r in fetch_all(
                conn, "SELECT approval_request_id FROM public.approval_requests WHERE status = 'PENDING'")]
        started = 0
        for rid in ids:
            if self.graph.checkpointer.get_tuple(self._cfg(rid)) is None:
                self.launch(rid)
                started += 1
        return started

    def renotify_pending(self) -> int:
        with self._connect() as conn:
            ids = [r["approval_request_id"] for r in fetch_all(conn, """
                SELECT approval_request_id FROM public.approval_requests
                WHERE status = 'PENDING' AND notified_at IS NULL AND created_at < now() - interval '1 minute'""")]
        return sum(self.notify_approvers(rid) for rid in ids)

    def open_daily_emb_batches(self, day: date) -> List[UUID]:
        """One EMB_BATCH request per project for CONFIRMED work-done entries that are neither in the ledger nor
        already inside a pending batch."""
        opened: List[UUID] = []
        with self._connect() as conn:
            projects = fetch_all(conn, "SELECT DISTINCT project_id FROM public.work_done_staging "
                                       "WHERE entry_confirmation_status = 'CONFIRMED'")
            for p in projects:
                pid = p["project_id"]
                rows = fetch_all(conn, """
                    SELECT s.staging_id, s.submitted_by_user_id FROM public.work_done_staging s
                    WHERE s.project_id = %s AND s.entry_confirmation_status = 'CONFIRMED'
                      AND NOT EXISTS (SELECT 1 FROM public.emb_entries e WHERE e.staging_id = s.staging_id)
                      AND NOT EXISTS (SELECT 1 FROM public.approval_requests r
                                      WHERE r.project_id = s.project_id AND r.gate_type = 'EMB_BATCH'
                                        AND r.status = 'PENDING'
                                        AND r.payload -> 'staging_ids' ? s.staging_id::text)
                    ORDER BY s.timestamp, s.staging_id""", (pid,))
                if not rows:
                    continue
                n = fetch_one(conn, "SELECT count(*) AS n FROM public.approval_requests WHERE project_id = %s "
                                    "AND gate_type = 'EMB_BATCH' AND subject_ref LIKE %s",
                              (pid, f"EMB-{pid}-{day:%Y%m%d}%"))["n"]
                ref = f"EMB-{pid}-{day:%Y%m%d}" + (f"-{n + 1}" if n else "")
                payload = {"staging_ids": [str(r["staging_id"]) for r in rows], "batch_date": day.isoformat()}
                with conn.transaction():
                    rid, created = self.open_gate(conn, "EMB_BATCH", pid, ref, rows[0]["submitted_by_user_id"], payload)
                if created:
                    opened.append(rid)
        for rid in opened:
            self.launch(rid)
        return opened
