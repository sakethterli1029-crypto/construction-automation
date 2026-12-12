"""Subcontractor settlement: verified_work_qty (capped by what the client can be billed), gross_payable,
advance_deducted, net_payable and the muster-vs-allocated headcount variance. Maths: app.engine.settlement."""
from datetime import date
from uuid import UUID

from app.db import acting_as, fetch_all, fetch_one, insert_model
from app.engine.decimal_utils import ZERO
from app.engine.errors import EngineError
from app.engine.measurement import billable_qty_by_item
from app.engine.settlement import compute_settlement, subcontractor_net_qty_by_item
from app.models.commercial import SubcontractorSettlement, SubcontractorSettlementLine
from app.services.ledger_rows import cutover_date, rows


def compute_and_store_settlement(conn, creator_user_id: UUID, project_id: str, subcontractor_id: str,
                                 period_start: date, period_end: date) -> SubcontractorSettlement:
    with conn.transaction():
        terms = fetch_one(conn, """SELECT advance_recovery_pct FROM public.project_subcontractors
                                   WHERE project_id = %s AND subcontractor_id = %s""", (project_id, subcontractor_id))
        if terms is None:
            raise EngineError(f"{subcontractor_id} is not registered on {project_id}")
        after = cutover_date(conn, project_id)
        emb = rows(conn, "emb_entries", project_id)
        sub_qty = subcontractor_net_qty_by_item(emb, subcontractor_id, period_end, after)
        client_qty = billable_qty_by_item(emb, period_end, after)
        settled: dict = {}
        for r in fetch_all(conn, """SELECT boq_item_code, SUM(verified_work_qty) AS qty
                                    FROM public.subcontractor_settlement_lines
                                    WHERE project_id = %s AND subcontractor_id = %s GROUP BY boq_item_code""",
                           (project_id, subcontractor_id)):
            settled[r["boq_item_code"]] = r["qty"]
        rates = {r["boq_item_code"]: r["piece_rate"] for r in fetch_all(
            conn, "SELECT boq_item_code, piece_rate FROM public.subcontractor_work_rates "
                  "WHERE project_id = %s AND subcontractor_id = %s", (project_id, subcontractor_id))}
        opening = fetch_one(conn, """SELECT opening_subcontractor_advance FROM public.cutover_subcontractor_baseline
                                     WHERE project_id = %s AND subcontractor_id = %s""", (project_id, subcontractor_id))
        paid = fetch_one(conn, """SELECT COALESCE(SUM(subcontractor_advance_paid), 0) AS total
                                  FROM public.subcontractor_advances
                                  WHERE project_id = %s AND subcontractor_id = %s AND transaction_date <= %s""",
                         (project_id, subcontractor_id, period_end))
        recovered = fetch_one(conn, """SELECT COALESCE(SUM(advance_deducted), 0) AS total
                                       FROM public.subcontractor_settlements
                                       WHERE project_id = %s AND subcontractor_id = %s""", (project_id, subcontractor_id))
        outstanding = max(ZERO, (opening["opening_subcontractor_advance"] if opening else ZERO)
                          + paid["total"] - recovered["total"])
        headcount = fetch_one(conn, """SELECT COALESCE(SUM(morning_muster_headcount), 0) AS muster,
                                              COALESCE(SUM(wbs_allocated_headcount), 0) AS allocated
                                       FROM public.attendance_register
                                       WHERE project_id = %s AND subcontractor_id = %s
                                         AND attendance_date BETWEEN %s AND %s""",
                              (project_id, subcontractor_id, period_start, period_end))
        result = compute_settlement(subcontractor_id, sub_qty, client_qty, settled, rates,
                                    terms["advance_recovery_pct"], outstanding, int(headcount["muster"]),
                                    int(headcount["allocated"]))
        header = SubcontractorSettlement(
            project_id=project_id, subcontractor_id=subcontractor_id, period_start=period_start,
            period_end=period_end, verified_work_qty=result.verified_work_qty, gross_payable=result.gross_payable,
            advance_deducted=result.advance_deducted, net_payable=result.net_payable,
            muster_vs_allocated_headcount_variance=result.muster_vs_allocated_headcount_variance,
            created_by_user_id=creator_user_id)
        with acting_as(conn, creator_user_id):
            insert_model(conn, header)
            for line in result.lines:
                insert_model(conn, SubcontractorSettlementLine(
                    project_id=project_id, settlement_id=header.settlement_id, subcontractor_id=subcontractor_id,
                    boq_item_code=line.boq_item_code, verified_work_qty=line.verified_work_qty,
                    piece_rate=line.piece_rate, line_amount=line.line_amount))
    return header
