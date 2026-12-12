"""accounting_voucher_export_payload: CSV / JSON / Tally Prime XML for Excel and Tally import.

Not a ledger (CLAUDE.md out-of-scope): vouchers are built on the fly from approved source rows by
app.engine.vouchers, each balanced to the paisa, and handed over as a file payload.
Included: APPROVED vendor invoices (Purchase), Director-approved RA bills (Sales), subcontractor settlements
(Journal) and petty cash (Payment), dated within the period.
"""
import csv
import io
import json
from datetime import date
from decimal import Decimal
from typing import List
from xml.etree import ElementTree as ET

from app.db import fetch_all, fetch_one
from app.engine.errors import EngineError
from app.engine.vouchers import Voucher, petty_cash_voucher, purchase_voucher, sales_voucher, settlement_voucher
from app.services.ledger_rows import rows

FORMATS = ("csv", "json", "tally_xml")


def collect_vouchers(conn, project_id: str, period_start: date, period_end: date) -> List[Voucher]:
    out: List[Voucher] = []
    for inv in fetch_all(conn, """
            SELECT i.*, v.vendor_name FROM public.vendor_invoices i JOIN public.vendors v USING (vendor_id)
            WHERE i.project_id = %s AND i.invoice_approval_status = 'APPROVED' AND i.invoice_date BETWEEN %s AND %s
            ORDER BY i.invoice_date, i.vendor_invoice_no""", (project_id, period_start, period_end)):
        out.append(purchase_voucher(inv["invoice_category"], inv["vendor_invoice_no"], inv["invoice_date"],
                                    inv["vendor_name"], inv["invoice_amount"], inv["gst_amount"]))
    client = fetch_one(conn, "SELECT client_name FROM public.projects WHERE project_id = %s", (project_id,))
    for bill in rows(conn, "ra_bills", project_id,
                     "ra_bill_approval_status IN ('DIRECTOR_APPROVED', 'SUBMITTED', 'CERTIFIED') "
                     "AND as_of BETWEEN %s AND %s ORDER BY as_of, ra_bill_no", (period_start, period_end)):
        out.append(sales_voucher(bill, client["client_name"]))
    for s in fetch_all(conn, """SELECT s.*, c.subcontractor_name FROM public.subcontractor_settlements s
                                JOIN public.subcontractors c USING (subcontractor_id)
                                WHERE s.project_id = %s AND s.period_end BETWEEN %s AND %s
                                ORDER BY s.period_end, s.settlement_id""", (project_id, period_start, period_end)):
        out.append(settlement_voucher(str(s["settlement_id"]), s["period_end"], s["subcontractor_name"],
                                      s["gross_payable"], s["advance_deducted"], s["net_payable"]))
    for p in fetch_all(conn, """SELECT * FROM public.site_petty_cash_expenses WHERE project_id = %s
                                AND transaction_date BETWEEN %s AND %s ORDER BY transaction_date, expense_id""",
                       (project_id, period_start, period_end)):
        out.append(petty_cash_voucher(p["reference_doc_no"] or str(p["expense_id"]), p["transaction_date"],
                                      p["site_petty_cash_expense"], p["description"]))
    return out


def _money(value: Decimal) -> str:
    return f"{value:.2f}"


def to_csv(vouchers: List[Voucher]) -> str:
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\n")
    writer.writerow(["voucher_type", "voucher_no", "voucher_date", "party", "ledger", "debit", "credit", "narration"])
    for v in vouchers:
        for ln in v.lines:
            writer.writerow([v.voucher_type, v.voucher_no, v.voucher_date.isoformat(), v.party or "", ln.ledger,
                             _money(ln.dr), _money(ln.cr), v.narration])
    return buf.getvalue()


def to_json(vouchers: List[Voucher]) -> str:
    return json.dumps([{
        "voucher_type": v.voucher_type, "voucher_no": v.voucher_no, "voucher_date": v.voucher_date.isoformat(),
        "party": v.party, "narration": v.narration,
        "lines": [{"ledger": ln.ledger, "debit": _money(ln.dr), "credit": _money(ln.cr)} for ln in v.lines],
    } for v in vouchers], indent=2)


def to_tally_xml(vouchers: List[Voucher], company: str = "") -> str:
    """Tally Prime import envelope. In Tally a debit is a negative amount with ISDEEMEDPOSITIVE = Yes."""
    envelope = ET.Element("ENVELOPE")
    header = ET.SubElement(envelope, "HEADER")
    ET.SubElement(header, "TALLYREQUEST").text = "Import Data"
    body = ET.SubElement(envelope, "BODY")
    desc = ET.SubElement(ET.SubElement(body, "IMPORTDATA"), "REQUESTDESC")
    ET.SubElement(desc, "REPORTNAME").text = "Vouchers"
    if company:
        ET.SubElement(ET.SubElement(desc, "STATICVARIABLES"), "SVCURRENTCOMPANY").text = company
    data = ET.SubElement(body.find("IMPORTDATA"), "REQUESTDATA")
    for v in vouchers:
        el = ET.SubElement(ET.SubElement(data, "TALLYMESSAGE"), "VOUCHER", VCHTYPE=v.voucher_type, ACTION="Create")
        ET.SubElement(el, "DATE").text = v.voucher_date.strftime("%Y%m%d")
        ET.SubElement(el, "VOUCHERTYPENAME").text = v.voucher_type
        ET.SubElement(el, "VOUCHERNUMBER").text = v.voucher_no
        if v.party:
            ET.SubElement(el, "PARTYLEDGERNAME").text = v.party
        ET.SubElement(el, "NARRATION").text = v.narration
        for ln in v.lines:
            entry = ET.SubElement(el, "ALLLEDGERENTRIES.LIST")
            ET.SubElement(entry, "LEDGERNAME").text = ln.ledger
            debit = ln.dr > 0
            ET.SubElement(entry, "ISDEEMEDPOSITIVE").text = "Yes" if debit else "No"
            ET.SubElement(entry, "AMOUNT").text = _money(-ln.dr if debit else ln.cr)
    return ET.tostring(envelope, encoding="unicode")


def accounting_voucher_export_payload(conn, project_id: str, period_start: date, period_end: date,
                                      fmt: str = "csv") -> str:
    if fmt not in FORMATS:
        raise EngineError(f"fmt must be one of {FORMATS}")
    vouchers = collect_vouchers(conn, project_id, period_start, period_end)
    return {"csv": to_csv, "json": to_json, "tally_xml": to_tally_xml}[fmt](vouchers)
