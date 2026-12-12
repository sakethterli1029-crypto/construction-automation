"""Commercial, treasury and settlement tables.

Multi-category vendor invoices (3-way match), bank guarantees / EMDs,
subcontractor advances, site petty cash, dated treasury actuals, persisted RA
bill abstracts (Director approval is trigger-enforced) and subcontractor
settlements.

Revision ID: 0011
Revises: 0010
Create Date: 2026-12-12
"""
from alembic import op

from db.migrations.rls import entity_rls, ledger_rls, run

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None

TABLES_DDL = [
    r"""
    CREATE TABLE public.vendor_invoices (
      vendor_invoice_id        UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id               VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      vendor_id                VARCHAR(40) NOT NULL REFERENCES public.vendors(vendor_id),
      vendor_invoice_no        VARCHAR(60) NOT NULL,
      invoice_category         VARCHAR(16) NOT NULL
                               CHECK (invoice_category IN ('MATERIAL', 'RENTAL', 'SUBCONTRACTOR', 'SERVICE')),
      po_number                VARCHAR(40) NULL,
      challan_no               VARCHAR(60) NULL,
      asset_id                 VARCHAR(40) NULL REFERENCES public.machinery_assets(asset_id),
      subcontractor_id         VARCHAR(40) NULL,
      material_code            VARCHAR(40) NULL,
      invoice_date             DATE NOT NULL,
      invoice_qty              NUMERIC(15,3) NULL CHECK (invoice_qty >= 0),
      invoice_amount           NUMERIC(15,2) NOT NULL CHECK (invoice_amount >= 0),
      gst_amount               NUMERIC(15,2) NOT NULL CHECK (gst_amount >= 0),
      vendor_quote_rates       NUMERIC(15,2) NULL CHECK (vendor_quote_rates >= 0),
      gst_180_day_itc_due_date DATE NOT NULL,
      three_way_match_status   VARCHAR(14) NULL
                               CHECK (three_way_match_status IN ('MATCHED', 'QTY_MISMATCH', 'RATE_MISMATCH')),
      match_detail             JSONB NULL,
      invoice_approval_status  VARCHAR(10) NOT NULL DEFAULT 'PENDING'
                               CHECK (invoice_approval_status IN ('PENDING', 'APPROVED', 'REJECTED')),
      approved_by_user_id      UUID NULL REFERENCES public.user_roles(user_id),
      approved_at              TIMESTAMPTZ NULL,
      resolution_note          TEXT NULL,
      recorded_by_user_id      UUID NOT NULL REFERENCES public.user_roles(user_id),
      created_at               TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (vendor_id, vendor_invoice_no),
      FOREIGN KEY (project_id, po_number) REFERENCES public.purchase_orders (project_id, po_number),
      FOREIGN KEY (project_id, material_code) REFERENCES public.materials (project_id, material_code),
      FOREIGN KEY (project_id, subcontractor_id)
        REFERENCES public.project_subcontractors (project_id, subcontractor_id),
      CONSTRAINT vendor_invoices_material_refs CHECK (
        invoice_category <> 'MATERIAL'
        OR (po_number IS NOT NULL AND challan_no IS NOT NULL AND material_code IS NOT NULL
            AND invoice_qty IS NOT NULL AND vendor_quote_rates IS NOT NULL)),
      CONSTRAINT vendor_invoices_rental_refs CHECK (
        invoice_category <> 'RENTAL'
        OR (asset_id IS NOT NULL AND invoice_qty IS NOT NULL AND vendor_quote_rates IS NOT NULL)),
      CONSTRAINT vendor_invoices_subcontractor_refs CHECK (
        invoice_category <> 'SUBCONTRACTOR' OR subcontractor_id IS NOT NULL),
      CONSTRAINT vendor_invoices_match_only_when_applicable CHECK (
        (invoice_category IN ('MATERIAL', 'RENTAL')) = (three_way_match_status IS NOT NULL)),
      CONSTRAINT vendor_invoices_approval_complete CHECK (
        invoice_approval_status <> 'APPROVED' OR (approved_by_user_id IS NOT NULL AND approved_at IS NOT NULL)),
      CONSTRAINT vendor_invoices_mismatch_needs_note CHECK (
        invoice_approval_status <> 'APPROVED'
        OR three_way_match_status IS NULL OR three_way_match_status = 'MATCHED'
        OR resolution_note IS NOT NULL)
    )
    """,
    r"CREATE INDEX ix_vendor_invoices_project ON public.vendor_invoices (project_id, invoice_approval_status)",
    r"""
    CREATE TABLE public.bank_instruments (
      bg_or_emd_id          VARCHAR(40) PRIMARY KEY,
      entity_or_division_id VARCHAR(40) NOT NULL REFERENCES public.entity_credit_limits(entity_or_division_id),
      project_id            VARCHAR(40) NULL REFERENCES public.projects(project_id),
      instrument_type       VARCHAR(3) NOT NULL CHECK (instrument_type IN ('BG', 'EMD', 'FSD')),
      amount                NUMERIC(15,2) NOT NULL CHECK (amount > 0),
      issue_date            DATE NOT NULL,
      expiry_date           DATE NOT NULL,
      status                VARCHAR(8) NOT NULL DEFAULT 'ACTIVE' CHECK (status IN ('ACTIVE', 'RELEASED')),
      bg_release_date       DATE NULL,
      created_at            TIMESTAMPTZ NOT NULL DEFAULT now(),
      CONSTRAINT bank_instruments_dates CHECK (expiry_date >= issue_date),
      CONSTRAINT bank_instruments_release_matches_status CHECK ((status = 'RELEASED') = (bg_release_date IS NOT NULL))
    )
    """,
    r"""
    CREATE TABLE public.subcontractor_advances (
      advance_id                 UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id                 VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      subcontractor_id           VARCHAR(40) NOT NULL,
      transaction_date           DATE NOT NULL,
      subcontractor_advance_paid NUMERIC(15,2) NOT NULL CHECK (subcontractor_advance_paid > 0),
      reference_doc_no           VARCHAR(60) NOT NULL,
      created_at                 TIMESTAMPTZ NOT NULL DEFAULT now(),
      FOREIGN KEY (project_id, subcontractor_id)
        REFERENCES public.project_subcontractors (project_id, subcontractor_id)
    )
    """,
    r"""
    CREATE TABLE public.site_petty_cash_expenses (
      expense_id              UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id              VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      transaction_date        DATE NOT NULL,
      site_petty_cash_expense NUMERIC(15,2) NOT NULL CHECK (site_petty_cash_expense > 0),
      section_id              VARCHAR(40) NULL,
      description             TEXT NOT NULL,
      reference_doc_no        VARCHAR(60) NULL,
      created_at              TIMESTAMPTZ NOT NULL DEFAULT now(),
      FOREIGN KEY (project_id, section_id) REFERENCES public.custom_sections (project_id, section_id)
    )
    """,
    r"""
    CREATE TABLE public.treasury_transactions (
      transaction_id            UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id                VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      transaction_date          DATE NOT NULL,
      reference_doc_no          VARCHAR(60) NOT NULL,
      bank_receipt_amount       NUMERIC(15,2) NOT NULL DEFAULT 0 CHECK (bank_receipt_amount >= 0),
      bank_payment_amount       NUMERIC(15,2) NOT NULL DEFAULT 0 CHECK (bank_payment_amount >= 0),
      cc_od_drawn_amount        NUMERIC(15,2) NOT NULL DEFAULT 0 CHECK (cc_od_drawn_amount >= 0),
      client_advance_received   NUMERIC(15,2) NOT NULL DEFAULT 0 CHECK (client_advance_received >= 0),
      retention_released_amount NUMERIC(15,2) NOT NULL DEFAULT 0 CHECK (retention_released_amount >= 0),
      retention_release_date    DATE NULL,
      created_at                TIMESTAMPTZ NOT NULL DEFAULT now(),
      CONSTRAINT treasury_retention_has_date CHECK (
        retention_released_amount = 0 OR retention_release_date IS NOT NULL),
      CONSTRAINT treasury_has_amount CHECK (
        bank_receipt_amount > 0 OR bank_payment_amount > 0 OR cc_od_drawn_amount > 0
        OR client_advance_received > 0 OR retention_released_amount > 0)
    )
    """,
    r"CREATE INDEX ix_treasury_transactions_date ON public.treasury_transactions (project_id, transaction_date)",
    r"""
    CREATE TABLE public.ra_bills (
      project_id                  VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      ra_bill_no                  VARCHAR(40) NOT NULL,
      client_category             VARCHAR(20) NOT NULL CHECK (client_category IN ('GOVT_PSU', 'PRIVATE_COMMERCIAL')),
      as_of                       DATE NOT NULL,
      current_bill_gross_amount   NUMERIC(15,2) NOT NULL,
      cumulative_billed_amount    NUMERIC(15,2) NOT NULL,
      retention_deduction         NUMERIC(15,2) NOT NULL,
      advance_adjustment          NUMERIC(15,2) NOT NULL CHECK (advance_adjustment >= 0),
      it_tds_deduction            NUMERIC(15,2) NOT NULL,
      gst_tds_deduction           NUMERIC(15,2) NOT NULL,
      bocw_cess_deduction         NUMERIC(15,2) NOT NULL,
      gst_payable                 NUMERIC(15,2) NOT NULL,
      net_receivable_amount       NUMERIC(15,2) NOT NULL,
      advance_balance_after       NUMERIC(15,2) NOT NULL CHECK (advance_balance_after >= 0),
      ra_bill_submission_date     DATE NULL,
      client_certification_date   DATE NULL,
      ra_bill_approval_status     VARCHAR(20) NOT NULL DEFAULT 'DRAFT'
                                  CHECK (ra_bill_approval_status IN
                                         ('DRAFT', 'DIRECTOR_APPROVED', 'SUBMITTED', 'CERTIFIED')),
      approved_by_user_id         UUID NULL REFERENCES public.user_roles(user_id),
      approved_at                 TIMESTAMPTZ NULL,
      created_by_user_id          UUID NOT NULL REFERENCES public.user_roles(user_id),
      created_at                  TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, ra_bill_no),
      CONSTRAINT ra_bills_approved_complete CHECK (
        ra_bill_approval_status = 'DRAFT' OR (approved_by_user_id IS NOT NULL AND approved_at IS NOT NULL)),
      CONSTRAINT ra_bills_submitted_has_date CHECK (
        ra_bill_approval_status NOT IN ('SUBMITTED', 'CERTIFIED') OR ra_bill_submission_date IS NOT NULL),
      CONSTRAINT ra_bills_certified_has_date CHECK (
        ra_bill_approval_status <> 'CERTIFIED' OR client_certification_date IS NOT NULL)
    )
    """,
    r"""
    CREATE TABLE public.ra_bill_lines (
      project_id           VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      ra_bill_no           VARCHAR(40) NOT NULL,
      boq_item_code        VARCHAR(40) NOT NULL,
      qty                  NUMERIC(15,3) NOT NULL,
      unit_rate            NUMERIC(15,2) NOT NULL CHECK (unit_rate >= 0),
      amount               NUMERIC(15,2) NOT NULL,
      gst_slab             NUMERIC(6,3) NOT NULL CHECK (gst_slab IN (0, 5, 12, 18, 28, 40)),
      retention_pct        NUMERIC(6,3) NOT NULL CHECK (retention_pct BETWEEN 0 AND 100),
      client_certified_qty NUMERIC(15,3) NULL CHECK (client_certified_qty >= 0),
      created_at           TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, ra_bill_no, boq_item_code),
      FOREIGN KEY (project_id, ra_bill_no) REFERENCES public.ra_bills (project_id, ra_bill_no),
      FOREIGN KEY (project_id, boq_item_code) REFERENCES public.master_boq (project_id, boq_item_code)
    )
    """,
    r"""
    CREATE TABLE public.subcontractor_settlements (
      settlement_id                          UUID PRIMARY KEY DEFAULT gen_random_uuid(),
      project_id                             VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      subcontractor_id                       VARCHAR(40) NOT NULL,
      period_start                           DATE NOT NULL,
      period_end                             DATE NOT NULL,
      verified_work_qty                      NUMERIC(15,3) NOT NULL,
      gross_payable                          NUMERIC(15,2) NOT NULL,
      advance_deducted                       NUMERIC(15,2) NOT NULL CHECK (advance_deducted >= 0),
      net_payable                            NUMERIC(15,2) NOT NULL,
      muster_vs_allocated_headcount_variance INTEGER NOT NULL,
      created_by_user_id                     UUID NOT NULL REFERENCES public.user_roles(user_id),
      created_at                             TIMESTAMPTZ NOT NULL DEFAULT now(),
      UNIQUE (project_id, settlement_id),
      FOREIGN KEY (project_id, subcontractor_id)
        REFERENCES public.project_subcontractors (project_id, subcontractor_id),
      CONSTRAINT subcontractor_settlements_period CHECK (period_end >= period_start),
      CONSTRAINT subcontractor_settlements_net CHECK (net_payable = gross_payable - advance_deducted)
    )
    """,
    r"""
    CREATE TABLE public.subcontractor_settlement_lines (
      project_id        VARCHAR(40) NOT NULL REFERENCES public.projects(project_id),
      settlement_id     UUID NOT NULL,
      subcontractor_id  VARCHAR(40) NOT NULL,
      boq_item_code     VARCHAR(40) NOT NULL,
      verified_work_qty NUMERIC(15,3) NOT NULL,
      piece_rate        NUMERIC(15,2) NOT NULL CHECK (piece_rate >= 0),
      line_amount       NUMERIC(15,2) NOT NULL,
      created_at        TIMESTAMPTZ NOT NULL DEFAULT now(),
      PRIMARY KEY (project_id, settlement_id, boq_item_code),
      FOREIGN KEY (project_id, settlement_id)
        REFERENCES public.subcontractor_settlements (project_id, settlement_id),
      FOREIGN KEY (project_id, subcontractor_id, boq_item_code)
        REFERENCES public.subcontractor_work_rates (project_id, subcontractor_id, boq_item_code)
    )
    """,
]

RA_APPROVAL_TRIGGER_FN = r"""
CREATE OR REPLACE FUNCTION private.require_director_ra_bill_approval()
RETURNS trigger
LANGUAGE plpgsql
SECURITY DEFINER
SET search_path = ''
AS $fn$
BEGIN
  IF NEW.ra_bill_approval_status <> 'DRAFT'
     AND (TG_OP = 'INSERT' OR OLD.ra_bill_approval_status = 'DRAFT') THEN
    IF NOT EXISTS (
      SELECT 1 FROM public.user_roles u
      WHERE u.user_id = NEW.approved_by_user_id AND u.role = 'DIRECTOR' AND u.is_active
    ) THEN
      RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
        MESSAGE = 'an RA bill leaves DRAFT only with an active DIRECTOR as approved_by_user_id';
    END IF;
    IF (SELECT auth.uid()) IS NOT NULL AND NEW.approved_by_user_id <> (SELECT auth.uid()) THEN
      RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
        MESSAGE = 'approved_by_user_id must be the signing user';
    END IF;
  END IF;
  IF TG_OP = 'UPDATE' AND OLD.ra_bill_approval_status <> 'DRAFT' AND NEW.ra_bill_approval_status = 'DRAFT' THEN
    RAISE EXCEPTION USING ERRCODE = 'restrict_violation',
      MESSAGE = 'an approved RA bill cannot return to DRAFT';
  END IF;
  RETURN NEW;
END
$fn$
"""

TABLES = ("vendor_invoices", "bank_instruments", "subcontractor_advances", "site_petty_cash_expenses",
          "treasury_transactions", "ra_bills", "ra_bill_lines", "subcontractor_settlements",
          "subcontractor_settlement_lines")


def upgrade() -> None:
    run(op, TABLES_DDL)
    op.execute(RA_APPROVAL_TRIGGER_FN)
    op.execute("REVOKE ALL ON FUNCTION private.require_director_ra_bill_approval() FROM PUBLIC")
    op.execute(
        "CREATE TRIGGER trg_ra_bills_director_approval BEFORE INSERT OR UPDATE ON public.ra_bills "
        "FOR EACH ROW EXECUTE FUNCTION private.require_director_ra_bill_approval()")
    run(op, ledger_rls("vendor_invoices"))
    run(op, entity_rls("bank_instruments", ("ADMIN", "DIRECTOR")))
    for t in ("subcontractor_advances", "site_petty_cash_expenses", "treasury_transactions", "ra_bills",
              "ra_bill_lines", "subcontractor_settlements", "subcontractor_settlement_lines"):
        run(op, ledger_rls(t))


def downgrade() -> None:
    for t in reversed(TABLES):
        op.execute(f"DROP TABLE IF EXISTS public.{t}")
    op.execute("DROP FUNCTION IF EXISTS private.require_director_ra_bill_approval()")
