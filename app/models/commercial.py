"""Commercial, treasury and settlement rows (Slice 4A).

Vendor invoices carry an invoice_category. Only MATERIAL and RENTAL invoices have a
three_way_match_status; SUBCONTRACTOR / SERVICE bills reconcile on their own refs and
never raise a missing-challan failure. vendor_quote_rates is the single invoiced unit
rate (NUMERIC(15,2)) compared against po_unit_rate / rental_rate.
"""
from datetime import date, datetime
from typing import Any, Dict, Optional
from uuid import UUID, uuid4

from pydantic import Field, model_validator

from app.models.common import (
    Code, Gstin, InstrumentStatus, InstrumentType, InvoiceApprovalStatus, InvoiceCategory, Money, Pct,
    PositiveMoney, Qty, RaBillApprovalStatus, SignedMoney, SignedQty, TableModel, ThreeWayMatchStatus,
    UnitStr, GstSlab,
)


class VendorInvoice(TableModel):
    TABLE = "vendor_invoices"
    JSONB_FIELDS = ("match_detail",)
    vendor_invoice_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    vendor_id: Code
    vendor_invoice_no: str = Field(min_length=1, max_length=60)
    invoice_category: InvoiceCategory
    po_number: Optional[Code] = None
    challan_no: Optional[str] = Field(default=None, min_length=1, max_length=60)
    asset_id: Optional[Code] = None
    subcontractor_id: Optional[Code] = None
    material_code: Optional[Code] = None
    invoice_date: date
    invoice_qty: Optional[Qty] = None
    invoice_amount: Money
    gst_amount: Money
    vendor_quote_rates: Optional[Money] = None
    gst_180_day_itc_due_date: date
    three_way_match_status: Optional[ThreeWayMatchStatus] = None
    match_detail: Optional[Dict[str, Any]] = None
    invoice_approval_status: InvoiceApprovalStatus = InvoiceApprovalStatus.PENDING
    approved_by_user_id: Optional[UUID] = None
    approved_at: Optional[datetime] = None
    resolution_note: Optional[str] = None
    recorded_by_user_id: UUID

    @model_validator(mode="after")
    def _category_rules(self):
        cat = self.invoice_category
        if cat == InvoiceCategory.MATERIAL.value and any(
            v is None for v in (self.po_number, self.challan_no, self.material_code,
                                self.invoice_qty, self.vendor_quote_rates)
        ):
            raise ValueError("MATERIAL invoices need po_number, challan_no, material_code, invoice_qty, vendor_quote_rates")
        if cat == InvoiceCategory.RENTAL.value and any(
            v is None for v in (self.asset_id, self.invoice_qty, self.vendor_quote_rates)
        ):
            raise ValueError("RENTAL invoices need asset_id, invoice_qty, vendor_quote_rates")
        if cat == InvoiceCategory.SUBCONTRACTOR.value and self.subcontractor_id is None:
            raise ValueError("SUBCONTRACTOR invoices need subcontractor_id")
        matchable = cat in (InvoiceCategory.MATERIAL.value, InvoiceCategory.RENTAL.value)
        if matchable != (self.three_way_match_status is not None):
            raise ValueError("three_way_match_status applies to MATERIAL / RENTAL invoices only")
        if self.invoice_approval_status == InvoiceApprovalStatus.APPROVED.value:
            if self.approved_by_user_id is None or self.approved_at is None:
                raise ValueError("APPROVED invoices need approved_by_user_id and approved_at")
            if self.three_way_match_status not in (None, ThreeWayMatchStatus.MATCHED.value) and not self.resolution_note:
                raise ValueError("approving a mismatched invoice needs a resolution_note")
        return self


class BankInstrument(TableModel):
    TABLE = "bank_instruments"
    bg_or_emd_id: Code
    entity_or_division_id: Code
    project_id: Optional[Code] = None
    instrument_type: InstrumentType
    amount: PositiveMoney
    issue_date: date
    expiry_date: date
    status: InstrumentStatus = InstrumentStatus.ACTIVE
    bg_release_date: Optional[date] = None

    @model_validator(mode="after")
    def _dates(self):
        if self.expiry_date < self.issue_date:
            raise ValueError("expiry_date must be >= issue_date")
        if (self.status == InstrumentStatus.RELEASED.value) != (self.bg_release_date is not None):
            raise ValueError("bg_release_date is set exactly when status is RELEASED")
        return self


class SubcontractorAdvance(TableModel):
    TABLE = "subcontractor_advances"
    advance_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    subcontractor_id: Code
    transaction_date: date
    subcontractor_advance_paid: PositiveMoney
    reference_doc_no: str = Field(min_length=1, max_length=60)


class SitePettyCashExpense(TableModel):
    TABLE = "site_petty_cash_expenses"
    expense_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    transaction_date: date
    site_petty_cash_expense: PositiveMoney
    section_id: Optional[Code] = None
    description: str = Field(min_length=1)
    reference_doc_no: Optional[str] = Field(default=None, max_length=60)


class TreasuryTransaction(TableModel):
    TABLE = "treasury_transactions"
    transaction_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    transaction_date: date
    reference_doc_no: str = Field(min_length=1, max_length=60)
    bank_receipt_amount: Money = 0
    bank_payment_amount: Money = 0
    cc_od_drawn_amount: Money = 0
    client_advance_received: Money = 0
    retention_released_amount: Money = 0
    retention_release_date: Optional[date] = None

    @model_validator(mode="after")
    def _consistent(self):
        amounts = (self.bank_receipt_amount, self.bank_payment_amount, self.cc_od_drawn_amount,
                   self.client_advance_received, self.retention_released_amount)
        if not any(a > 0 for a in amounts):
            raise ValueError("a treasury transaction needs at least one non-zero amount")
        if self.retention_released_amount > 0 and self.retention_release_date is None:
            raise ValueError("retention_released_amount needs retention_release_date")
        return self


class RaBill(TableModel):
    TABLE = "ra_bills"
    project_id: Code
    ra_bill_no: Code
    client_category: str
    as_of: date
    current_bill_gross_amount: SignedMoney
    cumulative_billed_amount: SignedMoney
    retention_deduction: SignedMoney
    advance_adjustment: Money
    it_tds_deduction: SignedMoney
    gst_tds_deduction: SignedMoney
    bocw_cess_deduction: SignedMoney
    gst_payable: SignedMoney
    net_receivable_amount: SignedMoney
    advance_balance_after: Money
    ra_bill_submission_date: Optional[date] = None
    client_certification_date: Optional[date] = None
    ra_bill_approval_status: RaBillApprovalStatus = RaBillApprovalStatus.DRAFT
    approved_by_user_id: Optional[UUID] = None
    approved_at: Optional[datetime] = None
    created_by_user_id: UUID

    @model_validator(mode="after")
    def _status(self):
        st = self.ra_bill_approval_status
        if st != RaBillApprovalStatus.DRAFT.value and (self.approved_by_user_id is None or self.approved_at is None):
            raise ValueError("a non-DRAFT RA bill needs approved_by_user_id and approved_at")
        if st in (RaBillApprovalStatus.SUBMITTED.value, RaBillApprovalStatus.CERTIFIED.value) \
                and self.ra_bill_submission_date is None:
            raise ValueError("SUBMITTED / CERTIFIED RA bills need ra_bill_submission_date")
        if st == RaBillApprovalStatus.CERTIFIED.value and self.client_certification_date is None:
            raise ValueError("CERTIFIED RA bills need client_certification_date")
        return self


class RaBillLine(TableModel):
    TABLE = "ra_bill_lines"
    project_id: Code
    ra_bill_no: Code
    boq_item_code: Code
    qty: SignedQty
    unit_rate: Money
    amount: SignedMoney
    gst_slab: GstSlab
    retention_pct: Pct
    client_certified_qty: Optional[Qty] = None


class SubcontractorSettlement(TableModel):
    TABLE = "subcontractor_settlements"
    settlement_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    subcontractor_id: Code
    period_start: date
    period_end: date
    verified_work_qty: SignedQty
    gross_payable: SignedMoney
    advance_deducted: Money
    net_payable: SignedMoney
    muster_vs_allocated_headcount_variance: int
    created_by_user_id: UUID

    @model_validator(mode="after")
    def _arith(self):
        if self.period_end < self.period_start:
            raise ValueError("period_end must be >= period_start")
        if self.net_payable != self.gross_payable - self.advance_deducted:
            raise ValueError("net_payable must equal gross_payable - advance_deducted")
        return self


class SubcontractorSettlementLine(TableModel):
    TABLE = "subcontractor_settlement_lines"
    project_id: Code
    settlement_id: UUID
    subcontractor_id: Code
    boq_item_code: Code
    verified_work_qty: SignedQty
    piece_rate: Money
    line_amount: SignedMoney
