"""JSON output: Decimal is always a string (never a float), so no precision is lost between engine and screen."""
from dataclasses import asdict, is_dataclass
from datetime import date, datetime
from decimal import Decimal
from types import SimpleNamespace
from uuid import UUID

from fastapi.responses import JSONResponse


def to_jsonable(obj):
    if isinstance(obj, Decimal):
        return format(obj, "f")
    if isinstance(obj, (datetime, date)):
        return obj.isoformat()
    if isinstance(obj, UUID):
        return str(obj)
    if isinstance(obj, dict):
        return {str(k): to_jsonable(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, set)):
        return [to_jsonable(v) for v in obj]
    if is_dataclass(obj) and not isinstance(obj, type):
        return to_jsonable(asdict(obj))
    if isinstance(obj, SimpleNamespace):
        return to_jsonable(vars(obj))
    if hasattr(obj, "model_dump"):
        return to_jsonable(obj.model_dump(mode="python"))
    return obj


def ok(payload, status_code: int = 200) -> JSONResponse:
    return JSONResponse(to_jsonable(payload), status_code=status_code)
