"""CSV / Excel bulk uploads and their downloadable templates (ADMIN / DIRECTOR; BILLING_ENGINEER gets 403)."""
from fastapi import APIRouter, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response

from app.api.deps import db, master_actor, project_actor
from app.api.errors import _problem
from app.api.serialize import ok
from app.services import bulk_import
from app.services.actors import MASTER_EDITOR_ROLES, Actor

router = APIRouter(prefix="/api")


@router.get("/uploads")
def upload_kinds(actor: Actor = Depends(master_actor)):
    return ok([{"kind": k, "label": v.label, "scope": v.scope, "columns": bulk_import.columns(k)}
               for k, v in bulk_import.KINDS.items()])


@router.get("/templates/{kind}.csv")
def template(kind: str, actor: Actor = Depends(master_actor)):
    if kind not in bulk_import.KINDS:
        raise HTTPException(404, f"unknown upload kind {kind!r}")
    return Response(bulk_import.template_csv(kind), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{kind}_template.csv"'})


@router.post("/projects/{project_id}/uploads/{kind}")
async def upload(project_id: str, kind: str, file: UploadFile = File(...), actor: Actor = Depends(project_actor),
                 conn=Depends(db)):
    actor.require_role(MASTER_EDITOR_ROLES, "bulk uploads")
    if kind not in bulk_import.KINDS:
        raise HTTPException(404, f"unknown upload kind {kind!r}")
    data = await file.read(bulk_import.MAX_BYTES + 1)
    try:
        return ok(bulk_import.import_file(conn, actor.user_id, project_id, actor.entity_or_division_id, kind,
                                          file.filename or "", data), 201)
    except bulk_import.UploadError as exc:
        return _problem(exc.status_code, str(exc), errors=exc.errors)
