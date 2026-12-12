"""Approval authority matrix (CLAUDE.md workflow rule #3), deterministic and Decimal-only.

* Site Engineer: confirms their own entries (not an approval gate).
* Billing Engineer / Admin: eMB batches, routine POs and vendor invoices, each up to their own
  user_roles.approval_limit_inr. Above the cap the item escalates to a DIRECTOR.
* Director only: variation order signed rates, NCR closure sign-off, final RA bill approval.

The same rules are enforced again by Postgres (RLS + triggers) when the approval is written.
"""
from dataclasses import dataclass
from decimal import Decimal
from typing import Iterable, Mapping, Optional, Sequence

from app.engine.decimal_utils import ZERO, q2, require_decimal, require_non_negative
from app.engine.errors import ApprovalLimitExceededError, ApprovalNotAuthorizedError, EngineError
from app.engine.measurement import ENTRY_SIGN, compute_line_qty

OFFICE_APPROVER_ROLES = ("BILLING_ENGINEER", "ADMIN", "DIRECTOR")
GATE_ROLES = {
    "EMB_BATCH": OFFICE_APPROVER_ROLES,
    "PURCHASE_ORDER": OFFICE_APPROVER_ROLES,
    "VENDOR_INVOICE": OFFICE_APPROVER_ROLES,
    "VARIATION_ORDER": ("DIRECTOR",),
    "NCR_CLOSURE": ("DIRECTOR",),
    "RA_BILL": ("DIRECTOR",),
}
# Gates whose authority is capped by the approver's approval_limit_inr.
LIMITED_GATES = frozenset({"EMB_BATCH", "PURCHASE_ORDER", "VENDOR_INVOICE"})


def _require_gate(gate_type: str) -> None:
    if gate_type not in GATE_ROLES:
        raise EngineError(f"unknown approval gate {gate_type!r}")


def is_director_only(gate_type: str) -> bool:
    _require_gate(gate_type)
    return GATE_ROLES[gate_type] == ("DIRECTOR",)


def po_total_amount(lines: Iterable) -> Decimal:
    """Sum of round(po_qty x po_unit_rate, 0.01) per line: the same figure the database trigger checks."""
    total = q2(ZERO)
    for ln in lines:
        total += q2(require_decimal("po_qty", ln.po_qty) * require_decimal("po_unit_rate", ln.po_unit_rate))
    return total


def variation_value(executed_qty: Decimal, signed_rate: Decimal) -> Decimal:
    """Value of a variation order at its proposed / signed rate (shown on the approval card)."""
    require_non_negative("executed_qty", executed_qty)
    require_non_negative("signed_rate", signed_rate)
    return q2(executed_qty * signed_rate)


def emb_batch_value(rows: Iterable, rate_by_item: Mapping[str, Decimal]) -> Decimal:
    """Gross contract value of a batch of work-done rows. ADD counts positive and DEDUCT negative; the authority
    amount is the absolute net value, so a batch of deductions still needs the same approver."""
    total = q2(ZERO)
    for r in rows:
        if r.boq_item_code not in rate_by_item:
            raise EngineError(f"no BOQ rate for {r.boq_item_code}")
        qty = compute_line_qty(r.length_m, r.breadth_m, r.depth_or_height_m, r.count_or_raw_qty)
        total += ENTRY_SIGN[r.entry_type] * q2(qty * rate_by_item[r.boq_item_code])
    return abs(total)


def authorize_decision(gate_type: str, role: str, approval_limit_inr: Decimal,
                       amount: Optional[Decimal]) -> None:
    """Raises ApprovalNotAuthorizedError (wrong role) or ApprovalLimitExceededError (over the cap)."""
    _require_gate(gate_type)
    require_non_negative("approval_limit_inr", approval_limit_inr)
    if role not in GATE_ROLES[gate_type]:
        who = "a DIRECTOR" if is_director_only(gate_type) else "a Billing Engineer, Admin or Director"
        raise ApprovalNotAuthorizedError(f"{gate_type} can only be decided by {who}; role {role} cannot")
    if gate_type in LIMITED_GATES:
        if amount is None:
            raise EngineError(f"{gate_type} needs an amount to check approval_limit_inr")
        require_non_negative("amount", amount)
        if amount > approval_limit_inr:
            raise ApprovalLimitExceededError(
                f"{gate_type} amount {amount} exceeds approval_limit_inr {approval_limit_inr}: Director approval needed")


def authorize_rejection(gate_type: str, role: str) -> None:
    """Rejecting commits no money, so it needs the gate's role but not an approval_limit_inr."""
    _require_gate(gate_type)
    if role not in GATE_ROLES[gate_type]:
        raise ApprovalNotAuthorizedError(f"role {role} cannot reject a {gate_type} request")


def eligible(gate_type: str, role: str, approval_limit_inr: Decimal, amount: Optional[Decimal]) -> bool:
    try:
        authorize_decision(gate_type, role, approval_limit_inr, amount)
    except (ApprovalNotAuthorizedError, ApprovalLimitExceededError):
        return False
    return True


def requires_director(gate_type: str, amount: Optional[Decimal], non_director_limits: Sequence[Decimal]) -> bool:
    """True when no Billing Engineer / Admin can cover the item: a Director-only gate, or an amount above every
    non-Director approval_limit_inr. Such items are routed to Directors only."""
    if is_director_only(gate_type):
        return True
    if amount is None:
        return False
    return amount > max(non_director_limits, default=ZERO)


@dataclass(frozen=True)
class InboxEntry:
    visible: bool
    can_decide: bool
    reason: Optional[str]


def inbox_entry(gate_type: str, role: str, approval_limit_inr: Decimal, amount: Optional[Decimal]) -> InboxEntry:
    """Who sees a pending item, and whether they may decide it. A role allowed on the gate always sees it
    (an over-cap Billing Engineer sees it greyed out with the reason); other roles never do."""
    _require_gate(gate_type)
    if role not in GATE_ROLES[gate_type]:
        return InboxEntry(False, False, None)
    try:
        authorize_decision(gate_type, role, approval_limit_inr, amount)
    except ApprovalLimitExceededError as exc:
        return InboxEntry(True, False, str(exc))
    return InboxEntry(True, True, None)
