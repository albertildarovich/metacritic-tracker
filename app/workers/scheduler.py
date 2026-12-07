from __future__ import annotations

import logging

from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.interval import IntervalTrigger

from app.config import get_settings
from app.db import SessionLocal
from app.services.pipeline import start_pipeline_async

log = logging.getLogger(__name__)

_scheduler: BackgroundScheduler | None = None


def _scheduled_crawl() -> None:
    started = start_pipeline_async(SessionLocal, trigger="scheduled")
    if not started:
        log.info("Плановый запуск пропущен: обход уже выполняется")


def start_scheduler() -> BackgroundScheduler:
    global _scheduler
    if _scheduler is not None:
        return _scheduler
    settings = get_settings()
    _scheduler = BackgroundScheduler()
    _scheduler.add_job(
        _scheduled_crawl,
        IntervalTrigger(hours=settings.crawl_interval_hours),
        id="hourly_crawl",
        name="Hourly Metacritic crawl",
        max_instances=1,
        coalesce=True,
    )
    _scheduler.start()
    log.info("Планировщик запущен: обход каждые %s ч.", settings.crawl_interval_hours)
    return _scheduler


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None


def next_run_time():
    if _scheduler is None:
        return None
    job = _scheduler.get_job("hourly_crawl")
    return job.next_run_time if job else None
