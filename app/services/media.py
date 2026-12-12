"""The only way to view a stored photo: a short-lived signed URL (Security Lock #4),
issued only after Postgres RLS confirms the viewer may read the entry."""
from uuid import UUID

from app.db import acting_as, fetch_one
from app.integrations.storage import MediaStorage
from app.services.common import STAGING_TABLES

PHOTO_COLUMNS = {"WD": "live_photo_proof", "IN": "challan_photo", "AT": "headcount_photo_proof", "PM": "meter_photo",
                 "HV": "photo_proof", "QC": "lab_slip_photo"}


def signed_media_url(conn, storage: MediaStorage, viewer_user_id: UUID, stream: str, staging_id: UUID,
                     expires_in: int) -> str:
    table, column = STAGING_TABLES[stream], PHOTO_COLUMNS[stream]
    with conn.transaction(), acting_as(conn, viewer_user_id):
        row = fetch_one(conn, f"SELECT {column} AS path FROM public.{table} WHERE staging_id = %s", (staging_id,))
    if row is None or row["path"] is None:
        raise PermissionError("no photo available to this user")
    return storage.signed_url(row["path"], expires_in)
