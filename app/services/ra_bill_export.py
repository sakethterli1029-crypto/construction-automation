"""Client-ready RA bill documents (Excel and PDF) from app.services.ra_bill_report.load_ra_bill_report.

Formatting only: every figure is a stored bill amount or an engine result; nothing is calculated here except the
column totals (Decimal sums). DRAFT bills carry a DRAFT watermark / banner and are marked not for submission.
"""
from decimal import Decimal
from io import BytesIO
from typing import List, Sequence
from xml.sax.saxutils import escape

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from app.engine.decimal_utils import ZERO, q2, q3

DRAFT_NOTE = "DRAFT - not approved, not for submission to the client"
MONEY_FMT = "#,##0.00"
QTY_FMT = "#,##0.000"


def fmt_inr(value) -> str:
    """12345678.5 -> '1,23,45,678.50' (string manipulation only)."""
    s = format(q2(Decimal(value)), "f")
    neg = s.startswith("-")
    whole, frac = (s[1:] if neg else s).split(".")
    last3, rest = whole[-3:], whole[:-3]
    while rest:
        last3 = rest[-2:] + "," + last3
        rest = rest[:-2]
    return ("-" if neg else "") + last3 + "." + frac


def fmt_qty(value) -> str:
    return format(q3(Decimal(value)), "f")


def filename(report: dict, ext: str) -> str:
    b = report["bill"]
    tag = "_DRAFT" if report["is_draft"] else ""
    return f"RA_Bill_{b['project_id']}_{b['ra_bill_no']}{tag}.{ext}"


def abstract_rows(report: dict) -> List[tuple]:
    """(label, amount) rows of the abstract, in the order a client reads them."""
    b = report["bill"]
    return [
        ("Opening billed amount (before cutover, inside the previous cumulative)", report["opening_billed_amount"]),
        ("Previous cumulative billed amount", report["previous_cumulative_billed"]),
        ("Current bill gross amount", b["current_bill_gross_amount"]),
        ("Cumulative billed amount (after this bill)", b["cumulative_billed_amount"]),
        ("Add: GST payable", b["gst_payable"]),
        ("Less: Retention deduction", b["retention_deduction"]),
        ("Less: Advance adjustment", b["advance_adjustment"]),
        ("Less: Income Tax TDS", b["it_tds_deduction"]),
        ("Less: GST TDS", b["gst_tds_deduction"]),
        ("Less: BOCW labour cess", b["bocw_cess_deduction"]),
        ("Net receivable amount", b["net_receivable_amount"]),
    ]


def header_facts(report: dict) -> List[tuple]:
    p, b = report["project"], report["bill"]
    facts = [("Project", f"{p['project_name']} ({p['project_id']})"), ("Client", p["client_name"]),
             ("Client category", b["client_category"]), ("RA bill no.", b["ra_bill_no"]),
             ("Bill / as-of date", b["as_of"].isoformat()), ("Status", b["ra_bill_approval_status"])]
    if b.get("ra_bill_submission_date"):
        facts.append(("Submitted on", b["ra_bill_submission_date"].isoformat()))
    return facts


def _summary_totals(report: dict) -> Decimal:
    return q2(sum((r["amount"] for r in report["item_summary"]), ZERO))


# ---------------------------------------------------------------------------------------------------------- Excel
def build_xlsx(report: dict) -> bytes:
    wb = Workbook()
    bold = Font(bold=True)
    head_fill = PatternFill("solid", fgColor="DDE6F0")
    red = Font(bold=True, color="C00000", size=12)

    def sheet_header(ws, title, ncols):
        ws.append([title])
        ws["A1"].font = Font(bold=True, size=14)
        if report["is_draft"]:
            ws.append([DRAFT_NOTE])
            ws["A2"].font = red
            ws.oddHeader.center.text = "DRAFT"
            ws.oddHeader.center.size = 20
            ws.oddHeader.center.font = "Arial,Bold"
        ws.page_setup.orientation = "landscape"
        ws.page_setup.fitToWidth = 1
        ws.page_setup.fitToHeight = 0
        ws.sheet_properties.pageSetUpPr.fitToPage = True
        ws.append([])

    def table_head(ws, labels):
        ws.append(labels)
        for c in ws[ws.max_row]:
            c.font, c.fill, c.alignment = bold, head_fill, Alignment(wrap_text=True, vertical="center")

    def widths(ws, ws_widths):
        for i, w in enumerate(ws_widths, start=1):
            ws.column_dimensions[chr(64 + i)].width = w

    # 1. cover / abstract
    ws = wb.active
    ws.title = "Abstract"
    sheet_header(ws, "RUNNING ACCOUNT (RA) BILL - ABSTRACT", 2)
    for k, v in header_facts(report):
        ws.append([k, v])
        ws.cell(ws.max_row, 1).font = bold
    ws.append([])
    table_head(ws, ["Particulars", "Amount (INR)"])
    last = len(abstract_rows(report))
    for i, (label, amount) in enumerate(abstract_rows(report), start=1):
        ws.append([label, amount])
        ws.cell(ws.max_row, 2).number_format = MONEY_FMT
        if i == last:
            ws.cell(ws.max_row, 1).font = ws.cell(ws.max_row, 2).font = bold
    widths(ws, [70, 24])

    # 2. item summary
    ws = wb.create_sheet("eMB Summary")
    sheet_header(ws, f"RA BILL {report['bill']['ra_bill_no']} - MEASUREMENT SUMMARY BY BOQ ITEM", 9)
    table_head(ws, ["BOQ item", "Description", "Unit", "Opening qty", "Previous bills qty", "Current qty",
                    "Cumulative qty", "BOQ rate", "Amount (current bill)"])
    for r in report["item_summary"]:
        ws.append([r["boq_item_code"], r["item_description"], r["unit"], r["opening_qty"], r["previous_bills_qty"],
                   r["current_qty"], r["cumulative_qty"], r["unit_rate"], r["amount"]])
        for col in (4, 5, 6, 7):
            ws.cell(ws.max_row, col).number_format = QTY_FMT
        for col in (8, 9):
            ws.cell(ws.max_row, col).number_format = MONEY_FMT
    ws.append(["Total", None, None, None, None, None, None, None, _summary_totals(report)])
    ws.cell(ws.max_row, 1).font = ws.cell(ws.max_row, 9).font = bold
    ws.cell(ws.max_row, 9).number_format = MONEY_FMT
    widths(ws, [16, 44, 8, 14, 16, 14, 16, 14, 20])

    # 3. itemized eMB lines
    ws = wb.create_sheet("Measurement Book")
    sheet_header(ws, f"RA BILL {report['bill']['ra_bill_no']} - ITEMIZED eMB LINES INCLUDED", 11)
    table_head(ws, ["Date", "eMB entry", "Section", "WBS", "BOQ item", "Unit", "Opening / previous qty",
                    "Current qty", "Cumulative qty", "BOQ rate", "Amount"])
    for r in report["included"]:
        ws.append([r["day"], str(r["emb_entry_id"]), r["section_name"], r["wbs_code"], r["boq_item_code"], r["unit"],
                   r["previous_qty"], r["signed_qty"], r["cumulative_qty"], r["unit_rate"], r["amount"]])
        ws.cell(ws.max_row, 1).number_format = "yyyy-mm-dd"
        for col in (7, 8, 9):
            ws.cell(ws.max_row, col).number_format = QTY_FMT
        for col in (10, 11):
            ws.cell(ws.max_row, col).number_format = MONEY_FMT
    ws.append(["Total", None, None, None, None, None, None, None, None, None, report["included_total_amount"]])
    ws.cell(ws.max_row, 1).font = ws.cell(ws.max_row, 11).font = bold
    ws.cell(ws.max_row, 11).number_format = MONEY_FMT
    ws.freeze_panes = "A5" if report["is_draft"] else "A4"
    widths(ws, [12, 38, 26, 14, 16, 8, 22, 14, 16, 14, 18])

    out = BytesIO()
    wb.save(out)
    return out.getvalue()


# ------------------------------------------------------------------------------------------------------------ PDF
def build_pdf(report: dict) -> bytes:
    styles = getSampleStyleSheet()
    small = styles["BodyText"].clone("small", fontSize=7, leading=9)
    para = lambda text, style=small: Paragraph(escape(str(text)), style)
    b = report["bill"]
    out = BytesIO()
    doc = SimpleDocTemplate(out, pagesize=landscape(A4), leftMargin=12 * mm, rightMargin=12 * mm, topMargin=14 * mm,
                            bottomMargin=14 * mm, title=f"RA Bill {b['ra_bill_no']}", author="")
    grid = [("GRID", (0, 0), (-1, -1), 0.25, colors.grey), ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#DDE6F0")),
            ("FONTSIZE", (0, 0), (-1, -1), 7), ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
            ("VALIGN", (0, 0), (-1, -1), "TOP")]

    def table(data, col_widths, num_cols=(), total_row=False):
        style = list(grid) + [("ALIGN", (c, 0), (c, -1), "RIGHT") for c in num_cols]
        if total_row:
            style.append(("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"))
        return Table(data, colWidths=[w * mm for w in col_widths], repeatRows=1, style=TableStyle(style))

    story = [Paragraph(f"RUNNING ACCOUNT (RA) BILL {escape(b['ra_bill_no'])} - ABSTRACT", styles["Title"])]
    if report["is_draft"]:
        story.append(Paragraph(f"<font color='#C00000'><b>{DRAFT_NOTE}</b></font>", styles["Normal"]))
    story.append(Spacer(1, 4 * mm))
    story.append(table([[para(k), para(v)] for k, v in header_facts(report)], [50, 120]))
    story.append(Spacer(1, 4 * mm))
    amounts = [["Particulars", "Amount (Rs.)"]] + [[para(k), fmt_inr(v)] for k, v in abstract_rows(report)]
    story.append(table(amounts, [150, 40], num_cols=(1,), total_row=True))

    story.append(Paragraph("<br/>Measurement summary by BOQ item", styles["Heading3"]))
    rows = [["BOQ item", "Description", "Unit", "Opening qty", "Previous bills qty", "Current qty", "Cumulative qty",
             "BOQ rate", "Amount"]]
    rows += [[r["boq_item_code"], para(r["item_description"]), r["unit"], fmt_qty(r["opening_qty"]),
              fmt_qty(r["previous_bills_qty"]), fmt_qty(r["current_qty"]), fmt_qty(r["cumulative_qty"]),
              fmt_inr(r["unit_rate"]), fmt_inr(r["amount"])] for r in report["item_summary"]]
    rows.append(["Total", "", "", "", "", "", "", "", fmt_inr(_summary_totals(report))])
    story.append(table(rows, [26, 60, 12, 24, 26, 22, 26, 22, 28], num_cols=(3, 4, 5, 6, 7, 8), total_row=True))

    story.append(Paragraph("<br/>Itemized measurement book (eMB lines included in this bill)", styles["Heading3"]))
    lines = [["Date", "Section", "WBS", "BOQ item", "Unit", "Opening / previous qty", "Current qty", "Cumulative qty",
              "BOQ rate", "Amount"]]
    lines += [[r["day"].isoformat(), para(r["section_name"]), r["wbs_code"] or "-", r["boq_item_code"], r["unit"],
               fmt_qty(r["previous_qty"]), fmt_qty(r["signed_qty"]), fmt_qty(r["cumulative_qty"]),
               fmt_inr(r["unit_rate"]), fmt_inr(r["amount"])] for r in report["included"]]
    lines.append(["Total", "", "", "", "", "", "", "", "", fmt_inr(report["included_total_amount"])])
    story.append(table(lines, [20, 50, 22, 28, 12, 30, 22, 26, 22, 28], num_cols=(5, 6, 7, 8, 9), total_row=True))

    def page(canvas, _doc):
        canvas.saveState()
        canvas.setFont("Helvetica", 7)
        canvas.drawString(12 * mm, 8 * mm, f"{report['project']['project_id']} / RA bill {b['ra_bill_no']}")
        canvas.drawRightString(landscape(A4)[0] - 12 * mm, 8 * mm, f"Page {canvas.getPageNumber()}")
        if report["is_draft"]:
            canvas.setFont("Helvetica-Bold", 110)
            canvas.setFillColor(colors.Color(0.8, 0.1, 0.1, alpha=0.12))
            canvas.translate(landscape(A4)[0] / 2, landscape(A4)[1] / 2)
            canvas.rotate(30)
            canvas.drawCentredString(0, 0, "DRAFT")
        canvas.restoreState()

    doc.build(story, onFirstPage=page, onLaterPages=page)
    return out.getvalue()
