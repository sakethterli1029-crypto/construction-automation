"""Client Running Account bill abstract with statutory deductions and the cutover anchor.

Cutover Anchor Rule: opening amounts appear in cumulative figures only. The
current bill is built exclusively from post-cutover APPROVED + READY eMB rows,
less what earlier post-cutover bills already billed.

Deduction base: retention, advance recovery, IT TDS, GST TDS and BOCW cess are
all computed on the pre-GST gross.
"""
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Dict, Iterable, Mapping, Sequence, Tuple

from app.engine.decimal_utils import ZERO, pct_of, q2, q3, require_non_negative
from app.engine.measurement import SectionItemKey, billable_qty_by_item


@dataclass(frozen=True)
class RaBillLine:
    boq_item_code: str
    qty: Decimal
    unit_rate: Decimal
    amount: Decimal
    gst_slab: Decimal
    retention_pct: Decimal


@dataclass(frozen=True)
class RaBillAbstract:
    ra_bill_no: str
    project_id: str
    client_category: str
    as_of: date
    lines: Tuple[RaBillLine, ...]
    current_bill_gross_amount: Decimal
    cumulative_billed_amount: Decimal
    retention_deduction: Decimal
    advance_adjustment: Decimal
    it_tds_deduction: Decimal
    gst_tds_deduction: Decimal
    bocw_cess_deduction: Decimal
    gst_payable: Decimal
    net_receivable_amount: Decimal
    advance_balance_after: Decimal


def _sum_by_rate(lines: Sequence[RaBillLine], rate_attr: str) -> Decimal:
    """Group line amounts by rate, round once per rate, then add."""
    bases: Dict[Decimal, Decimal] = {}
    for line in lines:
        rate = getattr(line, rate_attr)
        bases[rate] = bases.get(rate, ZERO) + line.amount
    return sum((q2(pct_of(base, rate)) for rate, base in bases.items()), q2(ZERO))


def compute_ra_bill(
    ra_bill_no: str,
    project,
    boq_items: Iterable,
    emb_entries: Iterable,
    as_of: date,
    previous_bills: Sequence[RaBillAbstract] = (),
    cutover_project=None,
    client_advance_received: Decimal = ZERO,
) -> RaBillAbstract:
    """previous_bills: every earlier post-cutover RA bill of this project.
    client_advance_received: total advance received after cutover (or since start).
    """
    require_non_negative("client_advance_received", client_advance_received)
    pid = project.project_id
    if any(b.project_id != pid for b in previous_bills):
        raise ValueError("previous_bills belong to another project")
    if cutover_project is not None and cutover_project.project_id != pid:
        raise ValueError("cutover_project belongs to another project")
    items = {i.boq_item_code: i for i in boq_items if i.project_id == pid}
    billable = billable_qty_by_item(
        (e for e in emb_entries if e.project_id == pid),
        as_of,
        after=None if cutover_project is None else cutover_project.cutover_date,
    )
    already: Dict[str, Decimal] = {}
    for bill in previous_bills:
        for line in bill.lines:
            already[line.boq_item_code] = already.get(line.boq_item_code, ZERO) + line.qty

    lines = []
    # an item billed earlier but since held or reversed shows up as a negative (recovery) line
    for code in sorted(set(billable) | set(already)):
        qty = q3(billable.get(code, ZERO) - already.get(code, ZERO))
        if qty == 0:
            continue
        item = items[code]
        lines.append(
            RaBillLine(code, qty, item.unit_rate, q2(qty * item.unit_rate), item.gst_slab, item.retention_pct)
        )

    gross = sum((line.amount for line in lines), q2(ZERO))
    gst = _sum_by_rate(lines, "gst_slab")
    retention = _sum_by_rate(lines, "retention_pct")

    opening_advance = ZERO if cutover_project is None else cutover_project.opening_client_advance_balance
    outstanding = max(
        ZERO,
        opening_advance + client_advance_received - sum((b.advance_adjustment for b in previous_bills), ZERO),
    )
    advance = q2(max(ZERO, min(q2(pct_of(gross, project.client_advance_recovery_pct)), outstanding)))

    it_tds = q2(pct_of(gross, project.tds_pct))
    gst_tds = q2(pct_of(gross, project.gst_tds_pct))
    bocw = q2(pct_of(gross, project.bocw_cess_pct))
    net = gross + gst - retention - advance - it_tds - gst_tds - bocw

    opening_billed = ZERO if cutover_project is None else cutover_project.opening_billed_amount
    cumulative = opening_billed + sum((b.current_bill_gross_amount for b in previous_bills), ZERO) + gross

    return RaBillAbstract(
        ra_bill_no=ra_bill_no,
        project_id=pid,
        client_category=project.client_category,
        as_of=as_of,
        lines=tuple(lines),
        current_bill_gross_amount=gross,
        cumulative_billed_amount=q2(cumulative),
        retention_deduction=retention,
        advance_adjustment=advance,
        it_tds_deduction=it_tds,
        gst_tds_deduction=gst_tds,
        bocw_cess_deduction=bocw,
        gst_payable=gst,
        net_receivable_amount=q2(net),
        advance_balance_after=q2(outstanding - advance),
    )


def executed_value(boq_items: Iterable, cumulative_qty_by_key: Mapping[SectionItemKey, Decimal]) -> Decimal:
    """Contract value of work executed: sum of cumulative_qty x unit_rate per section + item."""
    rates = {i.boq_item_code: i.unit_rate for i in boq_items}
    return sum((q2(qty * rates[code]) for (_, code), qty in cumulative_qty_by_key.items()), q2(ZERO))


def unbilled_work_value(
    boq_items: Iterable,
    cumulative_qty_by_key: Mapping[SectionItemKey, Decimal],
    cumulative_billed_amount: Decimal,
) -> Decimal:
    """Executed value (opening + post-cutover) not yet billed. Includes any
    pre-cutover backlog, which is reported here and never billed by the engine.
    """
    require_non_negative("cumulative_billed_amount", cumulative_billed_amount)
    return executed_value(boq_items, cumulative_qty_by_key) - cumulative_billed_amount
