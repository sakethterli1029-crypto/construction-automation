"""External scheduler trigger (cron / Windows Task Scheduler / a platform cron). Protected by a shared token."""
import hmac
from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.concurrency import run_in_threadpool

from app.api.deps import ApiContext, get_context
from app.api.serialize import ok
from app.engine.decimal_utils import IST
from app.jobs.scheduler import JOBS, JobContext, run_job
from app.integrations.whatsapp_client import HttpWhatsAppClient

router = APIRouter(prefix="/internal")


def job_context(ctx: ApiContext = Depends(get_context)) -> JobContext:
    s = ctx.settings
    return JobContext(ctx.connect, ctx.gates.whatsapp, ctx.gates)


@router.post("/jobs/{job}")
async def trigger(job: str, x_job_token: str = Header(default=""), ctx: ApiContext = Depends(get_context),
                  jobs: JobContext = Depends(job_context)):
    expected = ctx.settings.job_runner_token
    if not expected or not hmac.compare_digest(x_job_token.encode(), expected.encode()):
        raise HTTPException(401, "invalid job token")
    if job not in JOBS:
        raise HTTPException(404, "unknown job")
    count = await run_in_threadpool(run_job, jobs, job, datetime.now(IST).date())
    return ok({"job": job, "count": count, "skipped_already_running": count is None})
