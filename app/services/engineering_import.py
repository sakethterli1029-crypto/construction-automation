"""Direct imports from engineering files (CSV): Bar Bending Schedules and Survey / Earthwork cross-sections.
Steel weights are validated against app.engine.engineering (d^2/162 x length x count); a row whose stated
weight disagrees is refused, so a wrong sheet never reaches the tables."""
import csv
import io
from decimal import Decimal, InvalidOperation
from typing import List
from uuid import UUID

from app.db import acting_as, insert_model
from app.engine.engineering import validate_bbs_weight
from app.engine.errors import EngineError
from app.models.engineering import BarBendingSchedule, SurveyCrossSection

BBS_COLUMNS = ("bbs_id", "section_id", "boq_item_code", "bar_diameter_mm", "cutting_length_m", "bar_count",
               "theoretical_steel_weight_kg")
SURVEY_COLUMNS = ("chainage_or_section", "initial_ground_level", "design_level", "cut_volume_cum", "fill_volume_cum")


def _reader(text: str, columns) -> list:
    reader = csv.DictReader(io.StringIO(text))
    missing = [c for c in columns if c not in (reader.fieldnames or [])]
    if missing:
        raise EngineError("CSV is missing columns: " + ", ".join(missing))
    return list(reader)


def _dec(row: dict, name: str, line: int) -> Decimal:
    try:
        return Decimal(row[name].strip())
    except (InvalidOperation, AttributeError):
        raise EngineError(f"line {line}: {name} is not a number: {row.get(name)!r}")


def import_bbs(conn, importer_user_id: UUID, project_id: str, csv_text: str) -> List[BarBendingSchedule]:
    parsed = []
    for n, row in enumerate(_reader(csv_text, BBS_COLUMNS), start=2):
        dia, length, weight = _dec(row, "bar_diameter_mm", n), _dec(row, "cutting_length_m", n), \
            _dec(row, "theoretical_steel_weight_kg", n)
        count = _dec(row, "bar_count", n)
        if count != count.to_integral_value():
            raise EngineError(f"line {n}: bar_count must be a whole number")
        try:
            validate_bbs_weight(dia, length, int(count), weight)
        except EngineError as exc:
            raise EngineError(f"line {n} ({row['bbs_id']}): {exc}")
        parsed.append(BarBendingSchedule(
            project_id=project_id, bbs_id=row["bbs_id"].strip(), section_id=row["section_id"].strip(),
            boq_item_code=row["boq_item_code"].strip(), bar_diameter_mm=dia, cutting_length_m=length,
            bar_count=int(count), theoretical_steel_weight_kg=weight))
    with conn.transaction(), acting_as(conn, importer_user_id):     # all rows or none
        for model in parsed:
            insert_model(conn, model)
    return parsed


def import_survey(conn, importer_user_id: UUID, project_id: str, csv_text: str) -> List[SurveyCrossSection]:
    parsed = []
    for n, row in enumerate(_reader(csv_text, SURVEY_COLUMNS), start=2):
        parsed.append(SurveyCrossSection(
            project_id=project_id, chainage_or_section=row["chainage_or_section"].strip(),
            **{c: _dec(row, c, n) for c in SURVEY_COLUMNS[1:]}))
    with conn.transaction(), acting_as(conn, importer_user_id):
        for model in parsed:
            insert_model(conn, model)
    return parsed
