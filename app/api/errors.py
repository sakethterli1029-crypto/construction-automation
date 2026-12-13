"""Maps domain, validation and database refusals to HTTP status codes (never a 500 for a refused action)."""
import logging

import psycopg
from fastapi import FastAPI, Request
from pydantic import ValidationError

from app.api.serialize import ok
from app.engine.errors import ApprovalNotAuthorizedError, EngineError
from app.services.common import UserError
from app.services.promotion import ApprovalError
from app.workflows.gates import GateError

log = logging.getLogger(__name__)


def _problem(status: int, message: str, **extra):
    return ok({"error": message, **extra}, status)


def validation_errors(exc: ValidationError) -> list:
    return [{"column": ".".join(str(p) for p in e["loc"]) or None, "message": e["msg"]}
            for e in exc.errors(include_url=False, include_input=False, include_context=False)]


def register_handlers(app: FastAPI) -> None:
    @app.exception_handler(GateError)
    async def _gate(_: Request, exc: GateError):
        return _problem(exc.status_code, str(exc))

    @app.exception_handler(ApprovalNotAuthorizedError)
    async def _forbidden(_: Request, exc: ApprovalNotAuthorizedError):
        return _problem(403, str(exc))

    @app.exception_handler(EngineError)
    async def _engine(_: Request, exc: EngineError):
        return _problem(422, str(exc))

    @app.exception_handler(ApprovalError)
    async def _approval(_: Request, exc: ApprovalError):
        return _problem(422, str(exc))

    @app.exception_handler(UserError)
    async def _user(_: Request, exc: UserError):
        return _problem(422, str(exc))

    @app.exception_handler(LookupError)
    async def _lookup(_: Request, exc: LookupError):
        return _problem(404, str(exc))

    @app.exception_handler(ValidationError)
    async def _pydantic(_: Request, exc: ValidationError):
        return _problem(422, "validation failed", details=validation_errors(exc))

    @app.exception_handler(psycopg.errors.UniqueViolation)
    async def _unique(_: Request, exc):
        return _problem(409, "a record with the same key already exists")

    @app.exception_handler(psycopg.errors.InsufficientPrivilege)
    async def _rls(_: Request, exc):
        return _problem(403, "not permitted for your role or project")

    @app.exception_handler(psycopg.errors.RestrictViolation)
    async def _restrict(_: Request, exc):
        return _problem(403, str(exc).splitlines()[0])

    @app.exception_handler(psycopg.errors.IntegrityError)
    async def _integrity(_: Request, exc):
        return _problem(422, str(exc).splitlines()[0])

    @app.exception_handler(psycopg.errors.DataError)
    async def _data(_: Request, exc):
        return _problem(422, str(exc).splitlines()[0])
