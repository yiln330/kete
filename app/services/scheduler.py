from __future__ import annotations

import logging
import os
from datetime import datetime

from app.models import SavedSearch
from app.services.pipeline import BusyError, run_saved_search

log = logging.getLogger("kete.scheduler")
_scheduler = None


def start_scheduler() -> None:
    """Auto-scheduling is disabled; searches run only when manually triggered."""
    return


def stop_scheduler() -> None:
    global _scheduler
    if _scheduler is not None:
        _scheduler.shutdown(wait=False)
        _scheduler = None


def tick() -> None:
    from app.db import SessionLocal

    db = SessionLocal()
    try:
        now = datetime.utcnow()
        due = (
            db.query(SavedSearch)
            .filter(SavedSearch.paused.is_(False), SavedSearch.next_run_at.isnot(None), SavedSearch.next_run_at <= now)
            .all()
        )
        ids = [row.id for row in due]
        for search_id in ids:
            try:
                summary = run_saved_search(db, search_id)
                db.commit()
                if isinstance(summary, dict) and summary.get("cancelled"):
                    return
            except BusyError:
                db.rollback()
                return
            except Exception:
                db.rollback()
                log.exception("scheduled search %s failed", search_id)
    finally:
        db.close()
