"""Daily jobs: Day 7 / Day 28 cube-test reminders, the evening eMB approval batch, and approval-gate upkeep.

Every run is wrapped in a Postgres advisory lock, so several uvicorn workers (or the external
POST /internal/jobs/{job} trigger and the in-app loop) never run the same job at the same moment. The jobs
themselves are idempotent: send_due_cube_reminders claims each reminder (SCHEDULED -> SENT) before sending, an eMB
entry already inside a pending batch is never batched twice, and gate maintenance only touches requests that lack a
checkpoint or a notification.
"""
import asyncio
import logging
from dataclasses import dataclass
from datetime import date, datetime, time
from typing import Callable, Dict, Optional

from fastapi.concurrency import run_in_threadpool

from app.engine.decimal_utils import IST
from app.integrations.whatsapp_client import WhatsAppClient
from app.services.qaqc_lock import send_due_cube_reminders
from app.workflows.gates import GateService

log = logging.getLogger(__name__)

# distinct advisory-lock keys (arbitrary constants, unique within this database)
JOB_LOCK_KEYS = {"cube_reminders": 7_410_001, "emb_batches": 7_410_002, "gate_maintenance": 7_410_003}
DAILY_AT = {"cube_reminders": time(9, 0), "emb_batches": time(20, 0)}      # IST
MAINTENANCE_EVERY_TICKS = 5


@dataclass
class JobContext:
    connect: Callable
    whatsapp: WhatsAppClient
    gates: GateService


def _cube_reminders(ctx: JobContext, today: date) -> int:
    with ctx.connect() as conn:
        return send_due_cube_reminders(conn, ctx.whatsapp, today)


def _emb_batches(ctx: JobContext, today: date) -> int:
    return len(ctx.gates.open_daily_emb_batches(today))


def _gate_maintenance(ctx: JobContext, today: date) -> int:
    return ctx.gates.resume_orphans() + ctx.gates.renotify_pending()


JOBS: Dict[str, Callable[[JobContext, date], int]] = {
    "cube_reminders": _cube_reminders, "emb_batches": _emb_batches, "gate_maintenance": _gate_maintenance,
}


def run_job(ctx: JobContext, name: str, today: date) -> Optional[int]:
    """Run one job under its advisory lock. Returns the job's count, or None when another worker holds the lock."""
    if name not in JOBS:
        raise KeyError(name)
    key = JOB_LOCK_KEYS[name]
    with ctx.connect() as lock_conn:
        if not lock_conn.execute("SELECT pg_try_advisory_lock(%s)", (key,)).fetchone()[0]:
            return None
        try:
            return JOBS[name](ctx, today)
        finally:
            lock_conn.execute("SELECT pg_advisory_unlock(%s)", (key,))


class Scheduler:
    def __init__(self, ctx: JobContext, now: Callable[[], datetime] = lambda: datetime.now(IST),
                 interval_seconds: int = 60):
        self.ctx, self._now, self.interval = ctx, now, interval_seconds
        self._last_run: Dict[str, date] = {}
        self._ticks = 0

    def tick(self) -> Dict[str, Optional[int]]:
        """Run whatever is due right now (each daily job at most once per calendar day per process)."""
        now = self._now()
        ran: Dict[str, Optional[int]] = {}
        for name, at in DAILY_AT.items():
            if now.time() >= at and self._last_run.get(name) != now.date():
                self._last_run[name] = now.date()
                ran[name] = self._safe(name, now.date())
        self._ticks += 1
        if self._ticks % MAINTENANCE_EVERY_TICKS == 1:
            ran["gate_maintenance"] = self._safe("gate_maintenance", now.date())
        return ran

    def _safe(self, name: str, today: date) -> Optional[int]:
        try:
            return run_job(self.ctx, name, today)
        except Exception:
            log.exception("scheduled job %s failed", name)
            self._last_run.pop(name, None)      # try again on the next tick
            return None

    async def run_forever(self) -> None:
        while True:
            await run_in_threadpool(self.tick)
            await asyncio.sleep(self.interval)
