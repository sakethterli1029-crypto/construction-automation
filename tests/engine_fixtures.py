"""Load the committed sandbox fixtures into the Pydantic row models (no database)."""
import json
from functools import lru_cache
from pathlib import Path
from typing import Dict, List

import app.models
from app.models.common import TableModel

FIXTURE_DIR = Path(__file__).resolve().parents[1] / "fixtures"

_MODEL_BY_TABLE = {
    obj.TABLE: obj
    for obj in vars(app.models).values()
    if isinstance(obj, type) and issubclass(obj, TableModel) and obj is not TableModel
}


class SandboxData:
    def __init__(self, tables: Dict[str, List[TableModel]]):
        self._tables = tables

    def __getitem__(self, table: str) -> List[TableModel]:
        return list(self._tables.get(table, []))

    @property
    def project(self):
        return self["projects"][0]

    @property
    def cutover(self):
        rows = self["cutover_project_baseline"]
        return rows[0] if rows else None

    def material(self, code: str):
        return next(m for m in self["materials"] if m.material_code == code)

    def opening_stock(self, code: str):
        from decimal import Decimal

        return next(
            (r.opening_stock_qty for r in self["cutover_material_baseline"] if r.material_code == code),
            Decimal("0"),
        )


@lru_cache(maxsize=None)
def load(name: str) -> SandboxData:
    raw = json.loads((FIXTURE_DIR / f"{name}.json").read_text(encoding="utf-8"))
    return SandboxData(
        {table: [_MODEL_BY_TABLE[table](**row) for row in rows] for table, rows in raw["tables"].items()}
    )
