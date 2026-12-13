"""CSV / Excel bulk uploads. Every row is validated through its Pydantic TableModel (Decimal, never float) BEFORE
anything is written; any error returns a row-level report and nothing is inserted. A valid file is inserted in a
single transaction as the signed-in user, so RLS applies, and uploads are insert-only: a duplicate key is a row
error, never an overwrite of a locked baseline.
"""
import csv
import io
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Callable, Dict, List, Optional, Tuple, Type
from uuid import UUID

import psycopg
from pydantic import ValidationError

from app.db import acting_as, insert_model
from app.engine.engineering import validate_bbs_weight
from app.engine.errors import EngineError
from app.models.common import TableModel
from app.models.engineering import BarBendingSchedule, SurveyCrossSection
from app.models.masters import CustomSection, MasterBoqItem, SectionBoqAllocation, WbsActivity, WbsDependency
from app.models.procurement import Material, MaterialConsumptionNorm, MaterialUnitConversion
from app.models.stream3_attendance import TradeWageRate
from app.models.stream4_machinery import MachineryAsset
from app.models.stream7_qaqc import ItpQualityBaseline

MAX_BYTES = 5 * 1024 * 1024
MAX_ROWS = 5000


class UploadError(Exception):
    """File-level problem (size, type, header). `errors` is the row-level report."""

    def __init__(self, message: str, errors: Optional[List[dict]] = None, status_code: int = 422):
        super().__init__(message)
        self.errors, self.status_code = errors or [], status_code


@dataclass(frozen=True)
class UploadKind:
    model: Type[TableModel]
    label: str
    example: Dict[str, str]
    scope: str = "project"                                  # project | entity
    extra: Optional[Callable] = None                        # per-row extra check(model) -> None, raises EngineError


def _bbs_check(m: BarBendingSchedule) -> None:
    validate_bbs_weight(m.bar_diameter_mm, m.cutting_length_m, m.bar_count, m.theoretical_steel_weight_kg)


KINDS: Dict[str, UploadKind] = {
    "master_boq": UploadKind(MasterBoqItem, "Master BOQ", {
        "boq_item_code": "RCC-M25-SLAB", "item_description": "RCC M25 slab", "unit": "CUM", "contracted_qty": "120.000",
        "unit_rate": "7850.00", "gst_slab": "18", "retention_pct": "5"}),
    "custom_sections": UploadKind(CustomSection, "Custom section directory", {
        "section_id": "BLK-A-FL1", "section_name": "BLOCK-A-FL1-SLAB", "parent_section_id": ""}),
    "section_boq_allocations": UploadKind(SectionBoqAllocation, "Section BOQ allocation ceilings", {
        "section_id": "BLK-A-FL1", "boq_item_code": "RCC-M25-SLAB", "section_allocated_qty_ceiling": "40.000"}),
    "wbs_activities": UploadKind(WbsActivity, "WBS activities", {
        "wbs_code": "WBS-A-FL1", "activity_name": "Floor 1 slab", "section_id": "BLK-A-FL1",
        "boq_item_code": "RCC-M25-SLAB", "planned_start_date": "2026-01-05", "planned_end_date": "2026-01-20",
        "planned_value_curve": "314000.00"}),
    "wbs_dependencies": UploadKind(WbsDependency, "WBS dependencies", {
        "wbs_code": "WBS-A-FL2", "predecessor_wbs_code": "WBS-A-FL1", "dependency_type": "FS", "lag_days": "0"}),
    "materials": UploadKind(Material, "Material master", {
        "material_code": "CEMENT-OPC53", "material_name": "OPC 53 cement", "base_material_unit": "BAGS",
        "total_project_estimated_qty": "5000.000", "unit_purchase_price": "385.00", "criticality_priority_flag": "HIGH",
        "ordering_cost_per_po": "1500.00", "holding_cost_per_unit_period": "12.00", "carrying_cost_pct": "",
        "min_order_qty_moq": "100.000", "site_storage_capacity_limit": "800.000", "avg_lead_time_days": "4",
        "max_lead_time_days": "8", "planned_avg_daily_consumption": "40.000", "max_daily_consumption": "70.000",
        "safety_stock_days": "3"}),
    "material_unit_conversions": UploadKind(MaterialUnitConversion, "Material unit conversions", {
        "material_code": "CEMENT-OPC53", "from_unit": "TON", "unit_conversion_factor": "20.000000"}),
    "material_consumption_norms": UploadKind(MaterialConsumptionNorm, "Material consumption norms", {
        "boq_item_code": "RCC-M25-SLAB", "material_code": "CEMENT-OPC53", "theoretical_qty_per_unit_work": "7.500000",
        "allowable_wastage_pct": "2.00", "rate_analysis_recipe_id": ""}),
    "itp_quality_baselines": UploadKind(ItpQualityBaseline, "ITP quality baselines", {
        "boq_item_code": "RCC-M25-SLAB", "mandatory_checklist_id": "ITP-RCC-01", "cube_test_required_flag": "true",
        "test_intervals_days": "7;28", "target_characteristic_strength_mpa": "25.00"}),
    "trade_wage_rate_card": UploadKind(TradeWageRate, "Trade wage rate card", {
        "trade": "MASON", "standard_daily_wage_rate": "950.00"}),
    "machinery_assets": UploadKind(MachineryAsset, "Machinery assets", {
        "asset_id": "EXC-01", "asset_name": "Excavator 200", "asset_type": "EXCAVATOR", "ownership_type": "owned",
        "rental_billing_basis": "", "rental_rate": "", "owned_asset_daily_cost": "9000.00", "meter_unit": "HOURS",
        "standard_fuel_liters_per_hour": "14.000", "standard_km_per_liter": "", "vendor_id": ""}, scope="entity"),
    "bbs_schedules": UploadKind(BarBendingSchedule, "Bar bending schedules", {
        "bbs_id": "BBS-001", "section_id": "BLK-A-FL1", "boq_item_code": "STEEL-FE500", "bar_diameter_mm": "16",
        "cutting_length_m": "6.000", "bar_count": "100", "theoretical_steel_weight_kg": "948.148"}, extra=_bbs_check),
    "survey_cross_sections": UploadKind(SurveyCrossSection, "Survey cross-sections", {
        "chainage_or_section": "CH-0+000", "initial_ground_level": "100.500", "design_level": "99.800",
        "cut_volume_cum": "35.000", "fill_volume_cum": "0.000"}),
}


def columns(kind: str) -> List[str]:
    k = KINDS[kind]
    hidden = {"project_id", "entity_or_division_id"}
    return [n for n in k.model.model_fields if n not in hidden]


def template_csv(kind: str) -> str:
    k = KINDS[kind]
    cols = columns(kind)
    buf = io.StringIO()
    w = csv.writer(buf, lineterminator="\n")
    w.writerow(cols)
    w.writerow([k.example.get(c, "") for c in cols])
    return buf.getvalue()


# ---------------------------------------------------------------------------
# Reading the file
# ---------------------------------------------------------------------------
def _cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float):
        return format(Decimal(repr(value)), "f")           # no binary-float noise reaches a Decimal field
    if hasattr(value, "isoformat"):
        return value.date().isoformat() if hasattr(value, "date") else value.isoformat()
    return str(value).strip()


def read_rows(filename: str, data: bytes) -> Tuple[List[str], List[Tuple[int, Dict[str, str]]]]:
    if len(data) > MAX_BYTES:
        raise UploadError("file is larger than 5 MB", status_code=413)
    name = (filename or "").lower()
    if name.endswith(".csv"):
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            raise UploadError("CSV must be UTF-8 encoded")
        reader = csv.reader(io.StringIO(text))
        table = [[c.strip() for c in row] for row in reader]
    elif name.endswith(".xlsx"):
        from openpyxl import load_workbook
        try:
            wb = load_workbook(io.BytesIO(data), read_only=True, data_only=True)
        except Exception:
            raise UploadError("not a readable .xlsx workbook")
        table = [[_cell(c) for c in row] for row in wb.worksheets[0].iter_rows(values_only=True)]
    else:
        raise UploadError("upload a .csv or .xlsx file", status_code=415)
    table = [r for r in table if any(c for c in r)]
    if not table:
        raise UploadError("the file is empty")
    header, body = table[0], table[1:]
    if len(body) > MAX_ROWS:
        raise UploadError(f"more than {MAX_ROWS} data rows", status_code=413)
    if not body:
        raise UploadError("the file has a header but no data rows")
    rows = []
    for i, r in enumerate(body, start=2):
        padded = (r + [""] * len(header))[:len(header)]
        rows.append((i, dict(zip(header, padded))))
    return header, rows


# ---------------------------------------------------------------------------
# Validation and insert
# ---------------------------------------------------------------------------
def _parse(kind: str, header: List[str], rows, project_id: str, entity_id: str):
    k = KINDS[kind]
    allowed, required = set(columns(kind)), {n for n, f in k.model.model_fields.items()
                                            if f.is_required() and n in columns(kind)}
    errors: List[dict] = []
    unknown = [h for h in header if h not in allowed]
    missing = sorted(required - set(header))
    for h in unknown:
        errors.append({"row": 1, "column": h, "message": "unknown column"})
    for h in missing:
        errors.append({"row": 1, "column": h, "message": "required column is missing"})
    if errors:
        raise UploadError("the header does not match the template", errors)
    models, seen = [], set()
    for line, raw in rows:
        data = {c: v for c, v in raw.items() if v != ""}
        if "test_intervals_days" in data:
            data["test_intervals_days"] = [int(x) for x in data["test_intervals_days"].replace(",", ";").split(";") if x.strip()]
        if "cube_test_required_flag" in data:
            data["cube_test_required_flag"] = data["cube_test_required_flag"].lower() in ("true", "1", "yes", "y")
        data["entity_or_division_id" if k.scope == "entity" else "project_id"] = entity_id if k.scope == "entity" else project_id
        try:
            model = k.model.model_validate(data)
            if k.extra:
                k.extra(model)
        except ValidationError as exc:
            for e in exc.errors(include_url=False, include_input=False, include_context=False):
                errors.append({"row": line, "column": ".".join(str(p) for p in e["loc"]) or None, "message": e["msg"]})
            continue
        except (EngineError, ValueError, InvalidOperation) as exc:
            errors.append({"row": line, "column": None, "message": str(exc)})
            continue
        key = _identity(k.model, model)
        if key in seen:
            errors.append({"row": line, "column": None, "message": "duplicate of an earlier row in this file"})
            continue
        seen.add(key)
        models.append((line, model))
    if errors:
        raise UploadError("validation failed - nothing was imported", errors)
    return models


def _identity(model_cls, model) -> tuple:
    """Natural key = the leading identifier columns of the row (project + codes), enough to catch in-file duplicates."""
    row = model.model_dump(mode="python")
    return tuple(str(row[n]) for n in model_cls.model_fields if n.endswith("_code") or n.endswith("_id") or n == "trade"
                 or n in ("chainage_or_section", "from_unit", "predecessor_wbs_code"))


def import_file(conn, actor_user_id: UUID, project_id: str, entity_id: str, kind: str, filename: str,
                data: bytes) -> dict:
    if kind not in KINDS:
        raise LookupError(f"unknown upload kind {kind!r}")
    header, rows = read_rows(filename, data)
    models = _parse(kind, header, rows, project_id, entity_id)
    current = 0
    try:
        with conn.transaction(), acting_as(conn, actor_user_id):
            for line, model in models:
                current = line
                with conn.transaction():
                    insert_model(conn, model)
    except psycopg.errors.UniqueViolation:
        raise UploadError("validation failed - nothing was imported",
                          [{"row": current, "column": None, "message": "this record already exists (uploads never overwrite)"}],
                          409)
    except psycopg.errors.InsufficientPrivilege:
        raise
    except psycopg.errors.Error as exc:
        raise UploadError("validation failed - nothing was imported",
                          [{"row": current, "column": None, "message": str(exc).splitlines()[0]}])
    return {"kind": kind, "rows_imported": len(models)}
