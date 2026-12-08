from __future__ import annotations

import json
import os
import threading
from datetime import datetime, timezone
from pathlib import Path

import httpx

from app.enrichment.at_gtfs import AT_GTFS_URL, build_gtfs_index
from app.paths import data_dir

_lock = threading.Lock()
_job = {"state": "idle", "progress": "", "error": ""}


def transit_dir() -> Path:
    path = data_dir() / "transit"
    path.mkdir(parents=True, exist_ok=True)
    return path


def gtfs_db_path() -> Path:
    return transit_dir() / "at_gtfs.sqlite"


def gtfs_meta_path() -> Path:
    return transit_dir() / "at_gtfs.meta.json"


def geocode_cache_path() -> Path:
    return transit_dir() / "geocode_cache.json"


def read_gtfs_meta() -> dict:
    path = gtfs_meta_path()
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return {}


def public_status() -> dict:
    meta = read_gtfs_meta()
    loaded = gtfs_db_path().exists()
    with _lock:
        job = dict(_job)
    return {
        "state": job["state"],
        "progress": job["progress"],
        "error": job["error"],
        "loaded": loaded,
        "stops": meta.get("stops") or 0,
        "edges": meta.get("edges") or 0,
        "routes": meta.get("routes") or 0,
        "updated_at": meta.get("updated_at") or "",
        "source": "Auckland Transport (AT GTFS)",
    }


def _set(state: str, progress: str = "", error: str = "") -> None:
    with _lock:
        _job["state"] = state
        _job["progress"] = progress
        _job["error"] = error


def run_gtfs_update(*, head_fn=None, download_fn=None) -> dict:
    meta = read_gtfs_meta()
    prev_etag = (meta.get("etag") or "").strip()
    prev_mod = (meta.get("last_modified") or "").strip()

    _set("running", "Checking Auckland Transport GTFS feed…")
    headers: dict = {}
    try:
        if head_fn is not None:
            headers = head_fn(AT_GTFS_URL) or {}
        else:
            trust_env = os.environ.get("NO_PROXY") != "*"
            with httpx.Client(timeout=20.0, follow_redirects=True, trust_env=trust_env) as client:
                resp = client.head(AT_GTFS_URL)
                if resp.status_code < 400:
                    headers = dict(resp.headers)
    except Exception:
        headers = {}

    etag = (headers.get("etag") or headers.get("ETag") or "").strip()
    last_mod = (headers.get("last-modified") or headers.get("Last-Modified") or "").strip()

    if gtfs_db_path().exists() and ((etag and etag == prev_etag) or (last_mod and last_mod == prev_mod)):
        _set("ok", "AT GTFS timetable is already up to date.")
        return public_status()

    zip_path = transit_dir() / "gtfs.zip"
    try:
        _set("running", "Downloading Auckland Transport GTFS (~24 MB)…")
        if download_fn is not None:
            download_fn(AT_GTFS_URL, zip_path)
        else:
            trust_env = os.environ.get("NO_PROXY") != "*"
            with httpx.Client(timeout=180.0, follow_redirects=True, trust_env=trust_env) as client:
                with client.stream("GET", AT_GTFS_URL) as resp:
                    resp.raise_for_status()
                    with zip_path.open("wb") as handle:
                        for chunk in resp.iter_bytes(chunk_size=131072):
                            handle.write(chunk)

        _set("running", "Indexing Auckland bus & train timetable…")
        stats = build_gtfs_index(zip_path, gtfs_db_path())
        _clear_commute_cache()
        new_meta = {
            **stats,
            "etag": etag,
            "last_modified": last_mod,
            "updated_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "source": "Auckland Transport (AT GTFS)",
        }
        gtfs_meta_path().write_text(json.dumps(new_meta, indent=2), encoding="utf-8")
        _set("ok", "Auckland transit timetable updated.")
    except Exception as exc:
        _set("error", "", str(exc)[:300])
    finally:
        if zip_path.exists():
            try:
                zip_path.unlink()
            except OSError:
                pass
    return public_status()


def _clear_commute_cache() -> None:
    try:
        from app.db import SessionLocal
        from app.models import CommuteCache

        db = SessionLocal()
        try:
            db.query(CommuteCache).delete()
            db.commit()
        finally:
            db.close()
    except Exception:
        pass


def start_gtfs_update() -> bool:
    with _lock:
        if _job["state"] == "running":
            return False
        _job["state"] = "running"
        _job["progress"] = "Starting…"
        _job["error"] = ""

    def worker():
        run_gtfs_update()

    threading.Thread(target=worker, daemon=True).start()
    return True
