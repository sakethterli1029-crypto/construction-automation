"""Read-only MIS: project health, schedule, S-curve, stock, wastage, fuel, treasury, RA bills and exports.
Every query runs as the signed-in user (SET LOCAL ROLE authenticated), so Postgres RLS filters it as well."""
from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response

from app.api.deps import ApiContext, db, get_context, project_actor
from app.api.serialize import ok
from app.db import acting_as, fetch_all, fetch_one
from app.engine.decimal_utils import IST
from app.services import accounting_export, dashboard, ra_bill_export, ra_bill_report
from app.services.actors import Actor
from app.services.eot import build_eot_dossier

router = APIRouter(prefix="/api/projects/{project_id}")


def _today() -> date:
    return datetime.now(IST).date()


def _as_of(as_of: Optional[date]) -> date:
    return as_of or _today()


@router.get("/health")
def health(project_id: str, as_of: Optional[date] = None, actor: Actor = Depends(project_actor), conn=Depends(db)):
    with acting_as(conn, actor.user_id):
        return ok(dashboard.project_health(conn, project_id, _as_of(as_of)))


@router.get("/schedule")
def schedule(project_id: str, as_of: Optional[date] = None, actor: Actor = Depends(project_actor), conn=Depends(db)):
    with acting_as(conn, actor.user_id):
        h = dashboard.project_health(conn, project_id, _as_of(as_of))
    return ok({"project_id": project_id, "as_of": h["as_of"], "schedule": h["schedule"],
               "updated_critical_path_tasks": h["updated_critical_path_tasks"],
               "slippage_alert_flag": h["slippage_alert_flag"]})


@router.get("/s-curve")
def s_curve(project_id: str, as_of: Optional[date] = None, actor: Actor = Depends(project_actor), conn=Depends(db)):
    with acting_as(conn, actor.user_id):
        return ok(dashboard.s_curve(conn, project_id, _as_of(as_of)))


@router.get("/stock")
def stock(project_id: str, as_of: Optional[date] = None, actor: Actor = Depends(project_actor), conn=Depends(db)):
    with acting_as(conn, actor.user_id):
        return ok(dashboard.stock_monitor(conn, project_id, _as_of(as_of)))


@router.get("/wastage")
def wastage(project_id: str, actor: Actor = Depends(project_actor), conn=Depends(db)):
    with acting_as(conn, actor.user_id):
        return ok({"project_id": project_id, "wastage": dashboard.wastage(conn, project_id)})


@router.get("/fuel")
def fuel(project_id: str, actor: Actor = Depends(project_actor), conn=Depends(db)):
    with acting_as(conn, actor.user_id):
        return ok({"project_id": project_id, "fuel": dashboard.fuel(conn, project_id)})


@router.get("/treasury")
def treasury(project_id: str, as_of: Optional[date] = None, actor: Actor = Depends(project_actor), conn=Depends(db)):
    with acting_as(conn, actor.user_id):
        return ok(dashboard.treasury_view(conn, project_id, _as_of(as_of)))


@router.get("/ra-bills")
def ra_bills(project_id: str, actor: Actor = Depends(project_actor), conn=Depends(db)):
    with acting_as(conn, actor.user_id):
        return ok(fetch_all(conn, "SELECT * FROM public.ra_bills WHERE project_id = %s ORDER BY as_of, ra_bill_no",
                            (project_id,)))


@router.get("/ra-bills/{ra_bill_no}")
def ra_bill(project_id: str, ra_bill_no: str, actor: Actor = Depends(project_actor), conn=Depends(db)):
    with acting_as(conn, actor.user_id):
        bill = fetch_one(conn, "SELECT * FROM public.ra_bills WHERE project_id = %s AND ra_bill_no = %s",
                         (project_id, ra_bill_no))
        if bill is None:
            raise HTTPException(404, "RA bill not found")
        lines = fetch_all(conn, "SELECT * FROM public.ra_bill_lines WHERE project_id = %s AND ra_bill_no = %s "
                                "ORDER BY boq_item_code", (project_id, ra_bill_no))
    return ok({**bill, "lines": lines})


@router.get("/ra-bills/{ra_bill_no}/reconciliation")
def ra_bill_reconciliation(project_id: str, ra_bill_no: str, actor: Actor = Depends(project_actor),
                           conn=Depends(db)):
    """Line-by-line eMB reconciliation: included rows, HOLD_BILLING rows with reasons, work not yet in eMB."""
    with acting_as(conn, actor.user_id):
        r = ra_bill_report.load_ra_bill_report(conn, project_id, ra_bill_no)
    return ok({"project_id": project_id, "ra_bill_no": ra_bill_no, "status": r["bill"]["ra_bill_approval_status"],
               "as_of": r["bill"]["as_of"], "window": r["window"], "included": r["included"],
               "included_total_amount": r["included_total_amount"], "by_item": r["by_item"], "held": r["held"],
               "held_total_amount": r["held_total_amount"], "not_in_emb": r["not_in_emb"]})


@router.get("/ra-bills/{ra_bill_no}/export")
def export_ra_bill(project_id: str, ra_bill_no: str, fmt: str = Query("pdf", pattern="^(pdf|xlsx)$"),
                   actor: Actor = Depends(project_actor), conn=Depends(db)):
    """Client-ready RA bill (PDF or Excel). DRAFT bills are watermarked DRAFT."""
    with acting_as(conn, actor.user_id):
        report = ra_bill_report.load_ra_bill_report(conn, project_id, ra_bill_no)
    body = ra_bill_export.build_pdf(report) if fmt == "pdf" else ra_bill_export.build_xlsx(report)
    return Response(body, media_type=EXPORT_MEDIA[fmt], headers={
        "Content-Disposition": f'attachment; filename="{ra_bill_export.filename(report, fmt)}"'})


@router.get("/settlements")
def settlements(project_id: str, actor: Actor = Depends(project_actor), conn=Depends(db)):
    with acting_as(conn, actor.user_id):
        return ok(dashboard.list_settlements(conn, project_id))


@router.get("/exports/eot")
def export_eot(project_id: str, period_start: date = Query(alias="from"), period_end: date = Query(alias="to"),
               actor: Actor = Depends(project_actor), ctx: ApiContext = Depends(get_context), conn=Depends(db)):
    if period_end < period_start:
        raise HTTPException(422, "'to' precedes 'from'")
    dossier = build_eot_dossier(conn, ctx.storage, actor.user_id, project_id, period_start, period_end,
                                url_expires_in=min(ctx.settings.signed_url_ttl_seconds, 300))
    return ok(dossier)


EXPORT_MEDIA = {"pdf": "application/pdf",
                "xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"}
MEDIA = {"csv": ("text/csv", "csv"), "json": ("application/json", "json"), "tally": ("application/xml", "xml")}


@router.get("/exports/vouchers")
def export_vouchers(project_id: str, period_start: date = Query(alias="from"), period_end: date = Query(alias="to"),
                    fmt: str = Query("csv", pattern="^(csv|json|tally)$"), actor: Actor = Depends(project_actor),
                    conn=Depends(db)):
    if period_end < period_start:
        raise HTTPException(422, "'to' precedes 'from'")
    with acting_as(conn, actor.user_id):
        body = accounting_export.accounting_voucher_export_payload(
            conn, project_id, period_start, period_end, "tally_xml" if fmt == "tally" else fmt)
    media, ext = MEDIA[fmt]
    return Response(body, media_type=media, headers={
        "Content-Disposition": f'attachment; filename="vouchers_{project_id}_{period_start}_{period_end}.{ext}"'})
