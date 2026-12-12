"""Phase 2 pour & cube-test lock (CLAUDE.md workflow rule #4).

* A confirmed structural concrete entry (ADD on an RCC-* item) auto-generates a pour_batch_id and
  schedules the Day 7 / Day 28 (ITP intervals) lab-slip reminders.
* A FAIL at the final test age flips billing_hold_status = 'HOLD_BILLING' on every eMB row of that pour;
  billable_qty_by_item then excludes them from RA bill abstracts.
* Only an active DIRECTOR can sign the NCR closure (service check + RLS UPDATE policy + DB trigger);
  the hold is released only when no other NCR on the pour is still open.
"""
from datetime import date, datetime, timezone
from typing import Optional
from uuid import NAMESPACE_URL, UUID, uuid5

from app.db import acting_as, fetch_all, fetch_one
from app.engine.decimal_utils import site_date
from app.engine.errors import ApprovalNotAuthorizedError
from app.engine.qaqc import cube_reminder_dates, requires_pour_batch

DEFAULT_INTERVALS = (7, 28)


def pour_batch_id_for(staging_id: UUID) -> UUID:
    """Deterministic, so a replayed confirm can never create a second pour for one entry."""
    return uuid5(NAMESPACE_URL, f"pour-batch:{staging_id}")


def ncr_id_for(staging_id: UUID) -> str:
    return f"NCR-{staging_id.hex[:10].upper()}"


def register_pour_if_structural(conn, row: dict) -> Optional[UUID]:
    """Called inside the Stream #1 confirm transaction with the work_done_staging row."""
    if row["entry_type"] != "ADD" or not requires_pour_batch(row["boq_item_code"]):
        return None
    pour_id = pour_batch_id_for(row["staging_id"])
    pour_date = site_date(row["timestamp"])
    itp = fetch_one(conn, "SELECT test_intervals_days FROM public.itp_quality_baselines "
                          "WHERE project_id = %s AND boq_item_code = %s", (row["project_id"], row["boq_item_code"]))
    intervals = tuple(itp["test_intervals_days"]) if itp else DEFAULT_INTERVALS
    conn.execute("""INSERT INTO public.pour_batches
                    (pour_batch_id, project_id, staging_id, section_id, boq_item_code, pour_date, submitted_by_user_id)
                    VALUES (%s, %s, %s, %s, %s, %s, %s) ON CONFLICT (pour_batch_id) DO NOTHING""",
                 (pour_id, row["project_id"], row["staging_id"], row["section_id"], row["boq_item_code"],
                  pour_date, row["submitted_by_user_id"]))
    for age, due in cube_reminder_dates(pour_date, intervals):
        conn.execute("""INSERT INTO public.cube_test_reminders
                        (reminder_id, project_id, pour_batch_id, test_age_days, due_date)
                        VALUES (%s, %s, %s, %s, %s) ON CONFLICT (pour_batch_id, test_age_days) DO NOTHING""",
                     (uuid5(NAMESPACE_URL, f"cube-reminder:{pour_id}:{age}"), row["project_id"], pour_id, age, due))
    conn.execute("UPDATE public.work_done_staging SET pour_batch_id = %s WHERE staging_id = %s",
                 (pour_id, row["staging_id"]))
    return pour_id


def send_due_cube_reminders(conn, whatsapp, today: date) -> int:
    """Send every SCHEDULED reminder due on or before `today` to the person who poured. Idempotent:
    a reminder is claimed (SCHEDULED -> SENT) before it is sent and put back if the send fails."""
    due = fetch_all(conn, """
        SELECT r.reminder_id, r.test_age_days, p.boq_item_code, p.pour_date, s.section_name, u.whatsapp_phone_e164
        FROM public.cube_test_reminders r
        JOIN public.pour_batches p ON p.pour_batch_id = r.pour_batch_id
        JOIN public.custom_sections s ON s.project_id = p.project_id AND s.section_id = p.section_id
        JOIN public.user_roles u ON u.user_id = p.submitted_by_user_id AND u.is_active
        WHERE r.reminder_status = 'SCHEDULED' AND r.due_date <= %s
        ORDER BY r.due_date, r.reminder_id""", (today,))
    sent = 0
    for r in due:
        claimed = fetch_one(conn, """UPDATE public.cube_test_reminders SET reminder_status = 'SENT', sent_at = now()
                                     WHERE reminder_id = %s AND reminder_status = 'SCHEDULED'
                                     RETURNING reminder_id""", (r["reminder_id"],))
        if claimed is None:         # another run got it first
            continue
        try:
            whatsapp.send_text(
                r["whatsapp_phone_e164"],
                f"🧪 Day {r['test_age_days']} cube test is due for {r['boq_item_code']} ({r['section_name']}), "
                f"poured {r['pour_date']:%d-%b-%Y}. Please send the lab slip photo with the strength, e.g. "
                f"'cube {r['test_age_days']} day 31.5 {r['section_name']}'.")
        except Exception:
            conn.execute("UPDATE public.cube_test_reminders SET reminder_status = 'SCHEDULED', sent_at = NULL "
                         "WHERE reminder_id = %s", (r["reminder_id"],))
            raise
        sent += 1
    return sent


def mark_reminder_result_recorded(conn, project_id: str, pour_batch_id: UUID, test_age_days: int) -> None:
    conn.execute("""UPDATE public.cube_test_reminders
                    SET reminder_status = 'RESULT_RECORDED', sent_at = COALESCE(sent_at, now())
                    WHERE project_id = %s AND pour_batch_id = %s AND test_age_days = %s""",
                 (project_id, pour_batch_id, test_age_days))


def pour_has_open_ncr(conn, pour_batch_id: UUID) -> bool:
    return fetch_one(conn, """SELECT 1 FROM public.qa_qc_checks WHERE pour_batch_id = %s
                              AND pass_fail_status = 'FAIL' AND NOT ncr_closure_signoff""",
                     (pour_batch_id,)) is not None


def hold_pour(conn, pour_batch_id: UUID) -> int:
    """Flip every eMB row of the pour to HOLD_BILLING; returns how many rows changed."""
    return conn.execute("UPDATE public.emb_entries SET billing_hold_status = 'HOLD_BILLING' "
                        "WHERE pour_batch_id = %s AND billing_hold_status <> 'HOLD_BILLING'",
                        (pour_batch_id,)).rowcount


def release_pour_if_clear(conn, pour_batch_id: UUID) -> int:
    if pour_has_open_ncr(conn, pour_batch_id):
        return 0
    return conn.execute("UPDATE public.emb_entries SET billing_hold_status = 'READY' "
                        "WHERE pour_batch_id = %s AND billing_hold_status = 'HOLD_BILLING'",
                        (pour_batch_id,)).rowcount


def close_ncr(conn, director_user_id: UUID, project_id: str, ncr_id: str) -> int:
    """Director NCR closure sign-off. Returns the number of eMB rows released to READY."""
    user = fetch_one(conn, "SELECT role, is_active FROM public.user_roles WHERE user_id = %s", (director_user_id,))
    if user is None or not user["is_active"] or user["role"] != "DIRECTOR":
        raise ApprovalNotAuthorizedError("Only a DIRECTOR can sign off an NCR closure.")
    with conn.transaction():
        check = fetch_one(conn, """SELECT qa_qc_check_id, pour_batch_id, ncr_closure_signoff FROM public.qa_qc_checks
                                   WHERE project_id = %s AND ncr_id = %s FOR UPDATE""", (project_id, ncr_id))
        if check is None:
            raise ApprovalNotAuthorizedError(f"NCR {ncr_id} not found on this project.")
        if check["ncr_closure_signoff"]:
            return 0
        with acting_as(conn, director_user_id):      # RLS + trigger enforce the Director-only rule again
            updated = conn.execute("""UPDATE public.qa_qc_checks SET ncr_closure_signoff = true,
                                      ncr_closed_by_user_id = %s, ncr_closed_at = %s
                                      WHERE qa_qc_check_id = %s""",
                                   (director_user_id, datetime.now(timezone.utc), check["qa_qc_check_id"])).rowcount
            if updated != 1:
                raise ApprovalNotAuthorizedError("NCR closure was refused by row level security.")
        return release_pour_if_clear(conn, check["pour_batch_id"])
