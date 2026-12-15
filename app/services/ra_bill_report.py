"""Read-only data for one RA bill: eMB reconciliation and the client export. All arithmetic is in
app.engine.billing / app.engine.ra_reconciliation (Decimal). Nothing here writes."""
from dataclasses import asdict
from typing import Dict, List

from app.db import fetch_all, fetch_one
from app.engine.decimal_utils import ZERO, q2
from app.engine.ra_reconciliation import (
    hold_reason, item_reconciliation, item_summary, partition_emb, window_lower_bound,
)
from app.services.ledger_rows import one, rows

COUNTED = ("DIRECTOR_APPROVED", "SUBMITTED", "CERTIFIED")
NOT_IN_EMB_LIST_LIMIT = 50


def _with_names(lines, sections: Dict[str, str]) -> List[dict]:
    """Rows for display/export: amount is rupees-and-paise, amount_exact keeps the unrounded product."""
    return [{**asdict(ln), "amount": q2(ln.amount), "amount_exact": ln.amount,
             "section_name": sections.get(ln.section_id, ln.section_id)} for ln in lines]


def load_ra_bill_report(conn, project_id: str, ra_bill_no: str) -> dict:
    bill = fetch_one(conn, "SELECT * FROM public.ra_bills WHERE project_id = %s AND ra_bill_no = %s",
                     (project_id, ra_bill_no))
    if bill is None:
        raise LookupError(f"RA bill {ra_bill_no} not found on this project")
    project = fetch_one(conn, "SELECT project_id, project_name, client_name, client_category "
                              "FROM public.projects WHERE project_id = %s", (project_id,))
    cutover = one(conn, "SELECT * FROM public.cutover_project_baseline WHERE project_id = %s", (project_id,))
    lines = rows(conn, "ra_bill_lines", project_id, "ra_bill_no = %s", (ra_bill_no,))
    boq = {b.boq_item_code: b for b in rows(conn, "master_boq", project_id)}
    sections = {r["section_id"]: r["section_name"] for r in fetch_all(
        conn, "SELECT section_id, section_name FROM public.custom_sections WHERE project_id = %s", (project_id,))}

    # the engine counts every approved bill drafted before this one as "previous", whatever its as_of
    previous = [b for b in fetch_all(
        conn, "SELECT * FROM public.ra_bills WHERE project_id = %s AND ra_bill_approval_status = ANY(%s)",
        (project_id, list(COUNTED)))
        if (b["created_at"], b["ra_bill_no"]) < (bill["created_at"], bill["ra_bill_no"])]
    previous_qty: Dict[str, object] = {}
    for b in previous:
        for ln in rows(conn, "ra_bill_lines", project_id, "ra_bill_no = %s", (b["ra_bill_no"],)):
            previous_qty[ln.boq_item_code] = previous_qty.get(ln.boq_item_code, ZERO) + ln.qty
    opening_qty: Dict[str, object] = {}
    for o in rows(conn, "cutover_section_boq_baseline", project_id):
        opening_qty[o.boq_item_code] = opening_qty.get(o.boq_item_code, ZERO) + o.opening_executed_qty

    cutover_day = cutover.cutover_date if cutover else None
    after = window_lower_bound(cutover_day, [b["as_of"] for b in previous])
    included, held = partition_emb(rows(conn, "emb_entries", project_id), {c: b.unit_rate for c, b in boq.items()},
                                   bill["as_of"], cutover_day, after)

    pours = sorted({ln.pour_batch_id for ln in held if ln.pour_batch_id is not None}, key=str)
    checks: Dict[object, List[dict]] = {}
    if pours:
        for c in fetch_all(conn, """SELECT pour_batch_id, pass_fail_status, ncr_id, ncr_closure_signoff,
                                    compressive_strength_mpa, target_characteristic_strength_mpa, cube_test_age_days
                                    FROM public.qa_qc_checks WHERE project_id = %s AND pour_batch_id = ANY(%s)
                                    ORDER BY "timestamp" DESC""", (project_id, pours)):
            checks.setdefault(c["pour_batch_id"], []).append(c)
    held_rows = [{**r, "reason": hold_reason(r["pour_batch_id"], checks)} for r in _with_names(held, sections)]

    return {
        "project": project, "bill": bill, "is_draft": bill["ra_bill_approval_status"] == "DRAFT",
        "opening_billed_amount": cutover.opening_billed_amount if cutover else q2(ZERO),
        "previous_cumulative_billed": q2(bill["cumulative_billed_amount"] - bill["current_bill_gross_amount"]),
        "window": {"after_exclusive": after, "through_inclusive": bill["as_of"]},
        "included": _with_names(included, sections),
        "included_total_amount": q2(sum((ln.amount for ln in included), ZERO)),
        "by_item": item_reconciliation(included, lines),
        "item_summary": item_summary(lines, boq, opening_qty, previous_qty),
        "held": held_rows,
        "held_total_amount": q2(sum((ln.amount for ln in held), ZERO)),
        "not_in_emb": _not_in_emb(conn, project_id, sections),
    }


def _not_in_emb(conn, project_id: str, sections: Dict[str, str]) -> dict:
    """PENDING / CONFIRMED work-done entries not yet APPROVED into eMB (REJECTED entries are ignored).
    emb_status is None when no eMB row exists yet, or the status of the eMB row awaiting approval."""
    pending = fetch_all(conn, """
        SELECT s.staging_id, s.entry_confirmation_status AS status, s."timestamp", s.section_name, s.section_id,
               s.boq_item_code, s.entry_type, e.billing_engineer_emb_approval AS emb_status
        FROM public.work_done_staging s
        LEFT JOIN public.emb_entries e ON e.staging_id = s.staging_id
        WHERE s.project_id = %s AND s.entry_confirmation_status IN ('PENDING', 'CONFIRMED')
          AND COALESCE(e.billing_engineer_emb_approval, 'NONE') <> 'APPROVED'
        ORDER BY s."timestamp", s.staging_id""", (project_id,))
    counts = {"PENDING": 0, "CONFIRMED": 0}
    for r in pending:
        counts[r["status"]] += 1
    entries = [{**r, "section_name": sections.get(r["section_id"], r["section_name"])}
               for r in pending[:NOT_IN_EMB_LIST_LIMIT]]
    return {"pending_count": counts["PENDING"], "confirmed_count": counts["CONFIRMED"], "total_count": len(pending),
            "entries": entries, "list_truncated": len(pending) > NOT_IN_EMB_LIST_LIMIT}
