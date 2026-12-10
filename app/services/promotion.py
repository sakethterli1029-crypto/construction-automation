"""Office approval: CONFIRMED staging -> locked eMB / stock ledgers.

The ledger INSERT runs as the approver (SET ROLE authenticated), so Postgres RLS
(ledger_rls) rejects field roles and non-members: Security Lock #5. Slice 4
puts the LangGraph approval gate and UI on top of these functions.
"""
from datetime import datetime, timezone
from uuid import UUID, uuid4

from app.db import acting_as, fetch_one, insert_model
from app.engine.inventory import normalize_movement
from app.engine.measurement import check_measurement, compute_line_qty
from app.models.stream1_work_done import EmbEntry
from app.models.stream2_material import MaterialIssue, MaterialReceipt
from app.services.stream1_work_done import lock_section_item, prior_cumulative_qty, section_ceiling
from app.services.stream2_material import conversions


class ApprovalError(Exception):
    """The staging row is not in a state that can be approved."""


def _confirmed_row(conn, table: str, ledger: str, staging_id: UUID) -> dict:
    row = fetch_one(conn, f"SELECT * FROM public.{table} WHERE staging_id = %s FOR UPDATE", (staging_id,))
    if row is None:
        raise ApprovalError("staging entry not found")
    if row["entry_confirmation_status"] != "CONFIRMED":
        raise ApprovalError(f"entry is {row['entry_confirmation_status']}; only CONFIRMED entries can be approved")
    if fetch_one(conn, f"SELECT 1 FROM public.{ledger} WHERE staging_id = %s", (staging_id,)):
        raise ApprovalError("entry is already in the ledger")
    return row


def approve_work_done(conn, approver_user_id: UUID, staging_id: UUID) -> EmbEntry:
    """billing_engineer_emb_approval: promote to eMB. Raises SectionCeilingBreachError."""
    with conn.transaction():
        row = _confirmed_row(conn, "work_done_staging", "emb_entries", staging_id)
        key = (row["project_id"], row["section_id"], row["boq_item_code"])
        lock_section_item(conn, *key)
        qty = compute_line_qty(row["length_m"], row["breadth_m"], row["depth_or_height_m"], row["count_or_raw_qty"])
        check = check_measurement(
            prior_cumulative_qty(conn, *key, include_confirmed_staging=False), qty, row["entry_type"],
            section_ceiling(conn, *key), context=f"{key[1]} / {key[2]}")
        photo = row["live_photo_proof"]
        link = None
        if photo:
            link = f"storage://private/{photo}" + (f"?gps={row['gps_coords']}" if row["gps_coords"] else "")
        entry = EmbEntry(
            emb_entry_id=uuid4(), staging_id=staging_id, computed_qty=qty, cumulative_qty=check.cumulative_qty,
            photo_and_gps_audit_link=link, billing_engineer_emb_approval="APPROVED",
            approved_by_user_id=approver_user_id, approved_at=datetime.now(timezone.utc),
            **{f: row[f] for f in (
                "project_id", "section_id", "wbs_code", "boq_item_code", "entry_type", "subcontractor_id",
                "pour_batch_id", "length_m", "breadth_m", "depth_or_height_m", "count_or_raw_qty", "unit",
                "timestamp")},
        )
        with acting_as(conn, approver_user_id):
            insert_model(conn, entry)
    return entry


def approve_material_inward(conn, approver_user_id: UUID, staging_id: UUID) -> MaterialReceipt:
    with conn.transaction():
        row = _confirmed_row(conn, "material_inward_staging", "material_receipts", staging_id)
        factor, base_qty = normalize_movement(
            conversions(conn, row["project_id"], row["material_code"]), row["qty_received"], row["unit"],
            row["weighbridge_net_weight"])
        receipt = MaterialReceipt(
            receipt_id=uuid4(), staging_id=staging_id, unit_conversion_factor=factor,
            received_qty_base_unit=base_qty,
            **{f: row[f] for f in (
                "project_id", "challan_no", "vendor_id", "po_number", "material_code", "qty_received", "unit",
                "weighbridge_net_weight", "fuel_rate_per_liter", "delivery_timestamp", "challan_photo")},
        )
        with acting_as(conn, approver_user_id):
            insert_model(conn, receipt)
    return receipt


def approve_material_issue(conn, approver_user_id: UUID, staging_id: UUID) -> MaterialIssue:
    with conn.transaction():
        row = _confirmed_row(conn, "material_issue_staging", "material_issues", staging_id)
        factor, base_qty = normalize_movement(
            conversions(conn, row["project_id"], row["material_code"]), row["qty_issued_or_consumed"], row["unit"])
        issue = MaterialIssue(
            issue_id=uuid4(), staging_id=staging_id, unit_conversion_factor=factor, issued_qty_base_unit=base_qty,
            **{f: row[f] for f in (
                "project_id", "material_code", "section_id", "wbs_code", "qty_issued_or_consumed", "unit",
                "timestamp")},
        )
        with acting_as(conn, approver_user_id):
            insert_model(conn, issue)
    return issue
