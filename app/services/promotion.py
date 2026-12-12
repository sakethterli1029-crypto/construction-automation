"""Office approval: CONFIRMED staging -> locked eMB / stock ledgers.

The ledger INSERT runs as the approver (SET ROLE authenticated), so Postgres RLS
(ledger_rls) rejects field roles and non-members: Security Lock #5. Slice 4
puts the LangGraph approval gate and UI on top of these functions.
"""
from datetime import datetime, timezone
from uuid import UUID, uuid4

from app.db import acting_as, fetch_one, insert_model
from app.engine.fuel import fuel_efficiency, meter_continuity
from app.engine.inventory import normalize_movement
from app.engine.measurement import check_measurement, compute_line_qty
from app.engine.qaqc import cube_result_status
from app.models.stream1_work_done import EmbEntry
from app.models.stream3_attendance import AttendanceRegister
from app.models.stream4_machinery import MachineryLog
from app.models.stream5_indent import SiteIndent
from app.models.stream6_hindrance import HindranceLog, VariationOrder
from app.models.stream7_qaqc import QaQcCheck
from app.models.stream2_material import MaterialIssue, MaterialReceipt
from app.services.qaqc_lock import hold_pour, mark_reminder_result_recorded, ncr_id_for, pour_has_open_ncr
from app.services.stock_status import load_stock_status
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
            billing_hold_status=("HOLD_BILLING" if row["pour_batch_id"] and pour_has_open_ncr(conn, row["pour_batch_id"])
                                 else "READY"),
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


# ---------------------------------------------------------------------------
# Streams #3-#7 (Slice 4A)
# ---------------------------------------------------------------------------
def _copy(row: dict, fields) -> dict:
    return {f: row[f] for f in fields}


def approve_attendance(conn, approver_user_id: UUID, staging_id: UUID) -> AttendanceRegister:
    with conn.transaction():
        row = _confirmed_row(conn, "attendance_staging", "attendance_register", staging_id)
        entry = AttendanceRegister(attendance_id=uuid4(), staging_id=staging_id, **_copy(row, (
            "project_id", "attendance_date", "employment_type", "subcontractor_id", "trade",
            "morning_muster_headcount", "gate_biometric_headcount", "wbs_allocated_headcount",
            "headcount_photo_proof", "shift_hours", "section_id", "wbs_code", "timestamp")))
        with acting_as(conn, approver_user_id):
            insert_model(conn, entry)
    return entry


def approve_machinery_log(conn, approver_user_id: UUID, staging_id: UUID) -> MachineryLog:
    """Promotes the log and computes fuel_liters_per_hour / fuel_km_per_liter / fuel_anomaly_flag."""
    with conn.transaction():
        row = _confirmed_row(conn, "machinery_log_staging", "machinery_logs", staging_id)
        asset = fetch_one(conn, "SELECT * FROM public.machinery_assets WHERE asset_id = %s", (row["asset_id"],))
        previous = fetch_one(conn, """SELECT end_meter_reading FROM public.machinery_logs
                                      WHERE project_id = %s AND asset_id = %s ORDER BY log_date DESC,
                                      end_meter_reading DESC LIMIT 1""", (row["project_id"], row["asset_id"]))
        meter_continuity(previous["end_meter_reading"] if previous else None, row["start_meter_reading"])
        eff = fuel_efficiency(asset["meter_unit"], row["start_meter_reading"], row["end_meter_reading"],
                              row["diesel_issued_liters"], asset["standard_fuel_liters_per_hour"],
                              asset["standard_km_per_liter"])
        entry = MachineryLog(
            log_id=uuid4(), staging_id=staging_id, fuel_liters_per_hour=eff.fuel_liters_per_hour,
            fuel_km_per_liter=eff.fuel_km_per_liter, fuel_anomaly_flag=eff.fuel_anomaly_flag,
            **_copy(row, ("project_id", "log_date", "asset_id", "section_id", "start_meter_reading",
                          "end_meter_reading", "meter_photo", "idle_hours", "breakdown_hours",
                          "diesel_issued_liters", "timestamp")))
        with acting_as(conn, approver_user_id):
            insert_model(conn, entry)
    return entry


def approve_site_indent(conn, approver_user_id: UUID, staging_id: UUID) -> SiteIndent:
    """Normalizes the quantity into base_material_unit and issues draft_rfq_id / draft_po_id."""
    with conn.transaction():
        row = _confirmed_row(conn, "site_indent_staging", "site_indents", staging_id)
        factor, base_qty = normalize_movement(
            conversions(conn, row["project_id"], row["material_code"]), row["qty_needed"], row["unit"])
        indent_id = uuid4()
        entry = SiteIndent(
            indent_id=indent_id, staging_id=staging_id, unit_conversion_factor=factor, qty_needed_base_unit=base_qty,
            draft_rfq_id=f"RFQ-{indent_id.hex[:10].upper()}", draft_po_id=f"PO-DRAFT-{indent_id.hex[:10].upper()}",
            **_copy(row, ("project_id", "material_code", "qty_needed", "unit", "required_by_date", "section_id",
                          "wbs_code", "urgency_level", "timestamp")))
        with acting_as(conn, approver_user_id):
            insert_model(conn, entry)
    return entry


def draft_po_prefill(conn, indent: SiteIndent, as_of) -> dict:
    """Draft PO pre-fill for the purchaser: last vendor and rate for the material, the indent quantity,
    and the engine's recommended_order_qty. A draft only: the PO itself is raised and approved by a person."""
    last = fetch_one(conn, """
        SELECT p.vendor_id, l.po_unit_rate FROM public.purchase_order_lines l
        JOIN public.purchase_orders p USING (project_id, po_number)
        WHERE l.project_id = %s AND l.material_code = %s AND p.po_approval_status = 'APPROVED'
        ORDER BY p.po_date DESC, p.po_number DESC LIMIT 1""",
                     (indent.project_id, indent.material_code))
    status = load_stock_status(conn, indent.project_id, indent.material_code, as_of)
    return {"draft_po_id": indent.draft_po_id, "draft_rfq_id": indent.draft_rfq_id,
            "material_code": indent.material_code, "qty_needed_base_unit": indent.qty_needed_base_unit,
            "required_by_date": indent.required_by_date, "suggested_vendor_id": last["vendor_id"] if last else None,
            "last_po_unit_rate": last["po_unit_rate"] if last else None,
            "recommended_order_qty": status.recommended_order_qty}


def approve_hindrance(conn, approver_user_id: UUID, staging_id: UUID) -> HindranceLog:
    """Promotes the hindrance; a client_extra entry with a quantity also opens an UNSIGNED variation order
    (the signed rate is Director-only and added later)."""
    with conn.transaction():
        row = _confirmed_row(conn, "hindrance_staging", "hindrance_log", staging_id)
        entry = HindranceLog(hindrance_id=uuid4(), staging_id=staging_id, **_copy(row, (
            "project_id", "section_id", "wbs_code", "hindrance_or_variation_type", "responsibility_party",
            "start_time", "end_time", "downtime_hours", "variation_executed_qty", "unit",
            "supporting_instruction_ref", "description_text", "photo_proof", "gps_coords", "weather_log",
            "timestamp")))
        with acting_as(conn, approver_user_id):
            insert_model(conn, entry)
            if row["hindrance_or_variation_type"] == "client_extra" and row["variation_executed_qty"] is not None:
                insert_model(conn, VariationOrder(
                    project_id=row["project_id"], hindrance_id=entry.hindrance_id, section_id=row["section_id"],
                    unbilled_extra_item_description=row["description_text"],
                    executed_qty=row["variation_executed_qty"], unit=row["unit"],
                    supporting_instruction_ref=row["supporting_instruction_ref"]))
    return entry


def approve_qa_qc(conn, approver_user_id: UUID, staging_id: UUID) -> QaQcCheck:
    """Promotes a QA/QC entry. pass_fail_status comes from app.engine.qaqc; a FAIL at the final test age
    generates the ncr_id and flips every eMB row of the pour to HOLD_BILLING."""
    with conn.transaction():
        row = _confirmed_row(conn, "qa_qc_staging", "qa_qc_checks", staging_id)
        target = None
        status, early_low = "PASS", False
        if row["compressive_strength_mpa"] is not None:
            itp = fetch_one(conn, "SELECT * FROM public.itp_quality_baselines WHERE project_id = %s "
                                  "AND boq_item_code = %s", (row["project_id"], row["boq_item_code"]))
            if itp is not None and itp["target_characteristic_strength_mpa"] is not None:
                target = itp["target_characteristic_strength_mpa"]
                result = cube_result_status(row["compressive_strength_mpa"], target, row["cube_test_age_days"],
                                            itp["test_intervals_days"])
                status, early_low = result.pass_fail_status, result.early_age_low_flag
        entry = QaQcCheck(
            qa_qc_check_id=uuid4(), staging_id=staging_id, target_characteristic_strength_mpa=target,
            early_age_low_flag=early_low, pass_fail_status=status,
            ncr_id=ncr_id_for(staging_id) if status == "FAIL" else None,
            **_copy(row, ("project_id", "section_id", "boq_item_code", "pour_batch_id", "itp_checklist_responses",
                          "slump_mm", "cube_test_age_days", "compressive_strength_mpa", "lab_slip_photo",
                          "timestamp")))
        with acting_as(conn, approver_user_id):
            insert_model(conn, entry)
        if status == "FAIL":
            hold_pour(conn, row["pour_batch_id"])
        if row["compressive_strength_mpa"] is not None and row["pour_batch_id"] is not None:
            mark_reminder_result_recorded(conn, row["project_id"], row["pour_batch_id"], row["cube_test_age_days"])
    return entry
