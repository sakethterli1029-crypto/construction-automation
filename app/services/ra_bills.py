"""Client RA bill abstracts: draft from approved eMB, Director sign-off before client submission.

The arithmetic is app.engine.billing.compute_ra_bill (HOLD_BILLING rows are excluded, opening quantities
are never re-billed). This module only loads rows, persists the abstract and enforces the approval tier.
"""
from datetime import date, datetime, timezone
from decimal import Decimal
from types import SimpleNamespace
from typing import Optional
from uuid import UUID

from app.db import acting_as, fetch_all, fetch_one
from app.engine.billing import compute_ra_bill
from app.engine.decimal_utils import ZERO
from app.engine.errors import ApprovalNotAuthorizedError, EngineError
from app.models.commercial import RaBill, RaBillLine
from app.db import insert_model
from app.services.ledger_rows import cutover_date, one, rows

COUNTED = ("DIRECTOR_APPROVED", "SUBMITTED", "CERTIFIED")      # drafts never count as earlier bills


def _previous_bills(conn, project_id: str) -> list:
    bills = fetch_all(conn, "SELECT * FROM public.ra_bills WHERE project_id = %s AND ra_bill_approval_status = ANY(%s) "
                            "ORDER BY as_of, ra_bill_no", (project_id, list(COUNTED)))
    out = []
    for b in bills:
        lines = rows(conn, "ra_bill_lines", project_id, "ra_bill_no = %s", (b["ra_bill_no"],))
        out.append(SimpleNamespace(**b, lines=tuple(lines)))
    return out


def draft_ra_bill(conn, creator_user_id: UUID, project_id: str, as_of: date, ra_bill_no: Optional[str] = None) -> RaBill:
    with conn.transaction():
        project = one(conn, "SELECT * FROM public.projects WHERE project_id = %s", (project_id,))
        cutover = one(conn, "SELECT * FROM public.cutover_project_baseline WHERE project_id = %s", (project_id,))
        previous = _previous_bills(conn, project_id)
        existing = fetch_one(conn, "SELECT count(*) AS n FROM public.ra_bills WHERE project_id = %s", (project_id,))
        number = ra_bill_no or f"RA-{existing['n'] + 1:02d}"
        advance = fetch_one(conn, """SELECT COALESCE(SUM(client_advance_received), 0) AS total
                                     FROM public.treasury_transactions
                                     WHERE project_id = %s AND (%s::date IS NULL OR transaction_date > %s)""",
                            (project_id, cutover.cutover_date if cutover else None,
                             cutover.cutover_date if cutover else None))
        abstract = compute_ra_bill(number, project, rows(conn, "master_boq", project_id),
                                   rows(conn, "emb_entries", project_id), as_of, previous, cutover, advance["total"])
        header = RaBill(
            project_id=project_id, ra_bill_no=number, client_category=abstract.client_category, as_of=as_of,
            current_bill_gross_amount=abstract.current_bill_gross_amount,
            cumulative_billed_amount=abstract.cumulative_billed_amount, retention_deduction=abstract.retention_deduction,
            advance_adjustment=abstract.advance_adjustment, it_tds_deduction=abstract.it_tds_deduction,
            gst_tds_deduction=abstract.gst_tds_deduction, bocw_cess_deduction=abstract.bocw_cess_deduction,
            gst_payable=abstract.gst_payable, net_receivable_amount=abstract.net_receivable_amount,
            advance_balance_after=abstract.advance_balance_after, created_by_user_id=creator_user_id)
        with acting_as(conn, creator_user_id):
            insert_model(conn, header)
            for line in abstract.lines:
                insert_model(conn, RaBillLine(
                    project_id=project_id, ra_bill_no=number, boq_item_code=line.boq_item_code, qty=line.qty,
                    unit_rate=line.unit_rate, amount=line.amount, gst_slab=line.gst_slab,
                    retention_pct=line.retention_pct))
    return header


def director_approve_ra_bill(conn, director_user_id: UUID, project_id: str, ra_bill_no: str) -> None:
    """Final RA bill abstracts are approved by a Director before client submission (rule #3)."""
    user = fetch_one(conn, "SELECT role, is_active FROM public.user_roles WHERE user_id = %s", (director_user_id,))
    if user is None or not user["is_active"] or user["role"] != "DIRECTOR":
        raise ApprovalNotAuthorizedError("Only a DIRECTOR can approve an RA bill for client submission.")
    with conn.transaction():
        bill = fetch_one(conn, "SELECT ra_bill_approval_status FROM public.ra_bills WHERE project_id = %s "
                               "AND ra_bill_no = %s FOR UPDATE", (project_id, ra_bill_no))
        if bill is None:
            raise EngineError(f"RA bill {ra_bill_no} not found")
        if bill["ra_bill_approval_status"] != "DRAFT":
            raise EngineError(f"RA bill is already {bill['ra_bill_approval_status']}")
        with acting_as(conn, director_user_id):
            conn.execute("""UPDATE public.ra_bills SET ra_bill_approval_status = 'DIRECTOR_APPROVED',
                            approved_by_user_id = %s, approved_at = %s WHERE project_id = %s AND ra_bill_no = %s""",
                         (director_user_id, datetime.now(timezone.utc), project_id, ra_bill_no))
