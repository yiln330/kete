from __future__ import annotations

import logging
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api import router
from app.db import Base, SessionLocal, engine
from app.paths import STATIC
from app.services.scheduler import start_scheduler, stop_scheduler
from app.services.settings_store import seed_settings

log = logging.getLogger("kete")


def _ensure_columns() -> None:
    from sqlalchemy import text

    with engine.begin() as conn:
        cols = {row[1] for row in conn.execute(text("PRAGMA table_info(properties)"))}
        if "delisted" not in cols:
            conn.execute(text("ALTER TABLE properties ADD COLUMN delisted BOOLEAN NOT NULL DEFAULT 0"))


def init_db() -> None:
    from app import models  # noqa: F401

    Base.metadata.create_all(engine)
    _ensure_columns()
    db = SessionLocal()
    try:
        seed_settings(db)
        db.commit()
    finally:
        db.close()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    logging.basicConfig(level=logging.INFO)
    init_db()
    start_scheduler()
    yield
    stop_scheduler()


app = FastAPI(title="Kete", lifespan=lifespan)
app.include_router(router)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")
