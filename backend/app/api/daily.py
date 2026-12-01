"""Daily batch: prepare today's posts once per calendar day, in the background."""

import asyncio
import logging
import time
from datetime import date
from math import ceil

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.agents.research_agent import CompanyNotFoundError
from app.core.clock import now_local, to_local_date, today_local
from app.database.db import get_db
from app.database.models import Company, Post
from app.services import generation_service as generation
from app.services.gemini_service import GeminiServiceError
from app.services.image_service import ImageServiceError
from app.services.logo_service import LogoError
from app.services.tavily_service import TavilySearchError

logger = logging.getLogger(__name__)
router = APIRouter()

RETRY_COOLDOWN_SECONDS = 15 * 60
_JOBS: dict[int, dict] = {}


def _batch_date(db: Session, company_id: int) -> date | None:
    """Date of the last generated batch. Uses the marker; falls back to the newest post once."""
    entry = generation.read_markers().get(str(company_id))
    if isinstance(entry, dict) and entry.get("date"):
        try:
            return date.fromisoformat(entry["date"])
        except (TypeError, ValueError):
            pass
    created = db.scalars(
        select(Post.created_at).where(Post.company_id == company_id).order_by(Post.created_at.desc(), Post.id.desc()).limit(1)
    ).first()
    return to_local_date(created)


# ---------- background job ----------

async def _run(company_id: int) -> None:
    job = _JOBS[company_id]
    try:
        await generation.run_generation(company_id)
        job.update(state="ready", last_error=None)
    except generation.AlreadyRunning:
        job.update(state="idle", last_error=None)
    except asyncio.CancelledError:
        job.update(state="failed", last_error="Post preparation was cancelled.")
        raise
    except Exception as exc:
        if isinstance(exc, (CompanyNotFoundError, GeminiServiceError, ImageServiceError, LogoError, TavilySearchError)):
            message = str(exc) or type(exc).__name__
        else:
            message = f"Post preparation failed ({type(exc).__name__})."
        job.update(state="failed", last_error=message)
        logger.error("Daily batch failed for company_id=%s (%s)", company_id, type(exc).__name__)
    finally:
        job["finished_at"] = time.monotonic()
        generation.pending_jobs.discard(company_id)


def _start(company_id: int) -> None:
    generation.pending_jobs.add(company_id)
    _JOBS[company_id] = {
        "state": "running",
        "started_at": time.monotonic(),
        "started_iso": now_local().isoformat(),
        "last_error": None,
        "finished_at": None,
    }
    _JOBS[company_id]["task"] = asyncio.create_task(_run(company_id))


def _cooldown_left(job: dict | None) -> int:
    if not job or job["state"] != "failed":
        return 0
    return max(0, ceil(RETRY_COOLDOWN_SECONDS - (time.monotonic() - job["finished_at"])))


def _payload(company_id: int, batch_date: date | None) -> dict:
    job = _JOBS.get(company_id)
    today = today_local()
    if company_id in generation.pending_jobs or generation.generation_running(company_id):
        state = "running"
    elif batch_date == today:
        state = "ready"
    elif job and job["state"] == "failed":
        state = "failed"
    else:
        state = "idle"

    out = {
        "state": state,
        "today": today.isoformat(),
        "date": today.isoformat(),
        "batch_date": batch_date.isoformat() if batch_date else None,
        "started_at": None,
        "elapsed_seconds": None,
        "error": None,
        "retry_after_seconds": None,
    }
    if job:
        if job["state"] == "running":
            out["started_at"] = job["started_iso"]
            out["elapsed_seconds"] = int(time.monotonic() - job["started_at"])
        if state == "failed":
            out["error"] = job["last_error"]
            out["retry_after_seconds"] = _cooldown_left(job)
    return out


# ---------- routes ----------

@router.post("/posts/ensure-today/{company_id}")
async def ensure_today(company_id: int, force: bool = Query(False), db: Session = Depends(get_db)) -> dict:
    """Idempotent: make sure today's batch exists. Starts a background job only when needed."""
    if db.get(Company, company_id) is None:
        raise HTTPException(status_code=404, detail="Company not found.")
    batch_date = _batch_date(db, company_id)
    job = _JOBS.get(company_id)

    # No await between the checks and _start(), so two calls at the same moment start only one job.
    if company_id in generation.pending_jobs or generation.generation_running(company_id):
        return _payload(company_id, batch_date)
    if not force:
        if batch_date == today_local():
            return _payload(company_id, batch_date)
        if _cooldown_left(job) > 0:
            return _payload(company_id, batch_date)

    _start(company_id)
    return _payload(company_id, batch_date)


@router.get("/posts/daily-status/{company_id}")
async def daily_status(company_id: int, db: Session = Depends(get_db)) -> dict:
    if db.get(Company, company_id) is None:
        raise HTTPException(status_code=404, detail="Company not found.")
    return _payload(company_id, _batch_date(db, company_id))