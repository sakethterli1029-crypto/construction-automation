"""Project rows as attribute objects, the shape the pure engine functions expect."""
from types import SimpleNamespace
from typing import List, Optional

from app.db import fetch_all, fetch_one


def rows(conn, table: str, project_id: str, where: str = "", params: tuple = ()) -> List[SimpleNamespace]:
    sql = f"SELECT * FROM public.{table} WHERE project_id = %s" + (f" AND {where}" if where else "")
    return [SimpleNamespace(**r) for r in fetch_all(conn, sql, (project_id, *params))]


def one(conn, sql: str, params: tuple = ()) -> Optional[SimpleNamespace]:
    row = fetch_one(conn, sql, params)
    return SimpleNamespace(**row) if row else None


def cutover_date(conn, project_id: str):
    row = fetch_one(conn, "SELECT cutover_date FROM public.cutover_project_baseline WHERE project_id = %s",
                    (project_id,))
    return row["cutover_date"] if row else None
