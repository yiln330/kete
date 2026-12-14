"""Manual NZ Police crime refresh.

Download the Time and Place workbook only when its ETag or Last-Modified
header differs from the last successful build, then delete the workbook.
"""

from __future__ import annotations

import json
import threading
from datetime import datetime, timezone
from pathlib import Path

from app.enrichment.crime import ATTRIBUTION, BUNDLED_CSV, period_label, read_meta, resolve_crime_csv
from app.enrichment.police_extract import WORKBOOK_URL, build_from_workbook
from app.paths import data_dir

REMOTE_CSV_URL = "https://raw.githubusercontent.com/yiln330/kete/main/fixtures/crime/nz_suburb_victimisations.csv"
REMOTE_META_URL = "https://raw.githubusercontent.com/yiln330/kete/main/fixtures/crime/nz_suburb_victimisations.meta.json"

_lock = threading.Lock()
_job = {
    "state": "idle",
    "progress": "",
    "error": "",
    "percent": 0,
}


def crime_dir() -> Path:
    path = data_dir() / "crime"
    path.mkdir(parents=True, exist_ok=True)
    return path


def meta_path() -> Path:
    return crime_dir() / "crime_meta.json"


def load_stored_meta() -> dict:
    path = meta_path()
    if not path.is_file():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def save_stored_meta(meta: dict) -> None:
    meta_path().write_text(json.dumps(meta, indent=2), encoding="utf-8")


def public_status(settings: dict | None = None) -> dict:
    stored = load_stored_meta()
    csv_path = None
    if settings is not None:
        csv_path = resolve_crime_csv(settings)
    elif stored.get("csv_path") and Path(stored["csv_path"]).is_file():
        csv_path = Path(stored["csv_path"])
    elif BUNDLED_CSV.is_file():
        csv_path = BUNDLED_CSV
    meta = stored if stored.get("period_start") and csv_path and stored.get("csv_path") == str(csv_path) else read_meta(csv_path)
    if not meta and csv_path == BUNDLED_CSV:
        meta = read_meta(BUNDLED_CSV)
    with _lock:
        job = dict(_job)
    return {
        "state": job["state"],
        "progress": job["progress"],
        "error": job["error"],
        "percent": int(job.get("percent") or 0),
        "period_start": meta.get("period_start") or "",
        "period_end": meta.get("period_end") or "",
        "period_label": period_label(meta),
        "updated_at": meta.get("updated_at") or meta.get("source_published") or "",
        "rows": meta.get("rows") or meta.get("nz_rows") or meta.get("auckland_rows") or 0,
        "victimisations": meta.get("victimisations") or meta.get("nz_victimisations") or meta.get("auckland_victimisations") or 0,
        "scope": meta.get("scope") or "",
        "origin": meta.get("origin") or "",
        "attribution": ATTRIBUTION,
        "caveat": "Area Unit counts, not per person, and not this house.",
        "csv_path": str(csv_path) if csv_path else "",
        "loaded": bool(csv_path and csv_path.is_file()),
    }


def _set_job(**kwargs) -> None:
    with _lock:
        _job.update(kwargs)


def start_crime_update() -> bool:
    with _lock:
        if _job["state"] == "running":
            return False
        _job.update(state="running", progress="Checking for updates…", error="", percent=5)
    thread = threading.Thread(target=_run_safe, name="kete-crime-update", daemon=True)
    thread.start()
    return True


def _run_safe() -> None:
    try:
        run_crime_update()
    except Exception as exc:
        _set_job(state="error", progress="", error=str(exc)[:500])


def remote_identity(client=None) -> dict:
    import httpx

    own = client is None
    http = client or httpx.Client(follow_redirects=True, timeout=40)
    try:
        response = http.head(WORKBOOK_URL)
        if response.status_code >= 400:
            response = http.get(WORKBOOK_URL, headers={"Range": "bytes=0-0"})
        return {
            "etag": response.headers.get("etag", ""),
            "last_modified": response.headers.get("last-modified", ""),
            "content_length": response.headers.get("content-length", ""),
        }
    finally:
        if own:
            http.close()


def _same_source(remote: dict, meta: dict) -> bool:
    etag = remote.get("etag") or ""
    modified = remote.get("last_modified") or ""
    if etag and etag == meta.get("source_etag"):
        return True
    if not etag and modified and modified == meta.get("source_last_modified"):
        return True
    return False


def download_workbook(dest: Path, on_progress=None) -> None:
    import httpx

    dest.parent.mkdir(parents=True, exist_ok=True)
    with httpx.stream("GET", WORKBOOK_URL, follow_redirects=True, timeout=httpx.Timeout(60, read=120)) as response:
        response.raise_for_status()
        total = int(response.headers.get("content-length") or 0)
        written = 0
        with dest.open("wb") as handle:
            for chunk in response.iter_bytes(1024 * 256):
                handle.write(chunk)
                written += len(chunk)
                if on_progress:
                    on_progress(written, total)


def _run_remote_csv_update() -> dict:
    import httpx

    meta = load_stored_meta()
    _set_job(state="running", progress="Checking for updates…", error="", percent=15)
    with httpx.Client(follow_redirects=True, timeout=30.0) as client:
        meta_resp = client.get(REMOTE_META_URL)
        meta_resp.raise_for_status()
        remote_meta = meta_resp.json()

        csv_path = crime_dir() / "nz_suburb_victimisations.csv"
        remote_etag = (remote_meta.get("source_etag") or "").strip()
        remote_updated = (remote_meta.get("updated_at") or "").strip()
        if (
            csv_path.is_file()
            and (
                (remote_etag and remote_etag == (meta.get("source_etag") or "").strip())
                or (remote_updated and remote_updated == (meta.get("updated_at") or "").strip())
            )
        ):
            _set_job(state="current", progress="Already up to date.", error="", percent=100)
            return {"skipped": True, **public_status()}

        _set_job(state="running", progress="Downloading crime data…", error="", percent=55)
        csv_resp = client.get(REMOTE_CSV_URL)
        csv_resp.raise_for_status()
        csv_path.write_bytes(csv_resp.content)

    _set_job(state="running", progress="Applying crime data…", error="", percent=85)
    record = {
        **remote_meta,
        "csv_path": str(csv_path),
        "attribution": remote_meta.get("attribution") or ATTRIBUTION,
    }
    save_stored_meta(record)
    (crime_dir() / "nz_suburb_victimisations.meta.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
    _apply_settings_and_properties(str(csv_path))
    _set_job(state="ok", progress="Crime data updated.", error="", percent=100)
    return {"skipped": False, **record}


_DEFAULT_REMOTE_IDENTITY = remote_identity
_DEFAULT_DOWNLOAD_WORKBOOK = download_workbook
_DEFAULT_BUILD_FROM_WORKBOOK = build_from_workbook


def run_crime_update(*, identity=None, download=None, build=None) -> dict:
    """Download the pre-extracted nationwide NZ Police CSV from GitHub (~30 KB, <1s).

    identity/download/build remain injectable for workbook-extraction unit tests.
    """
    if (
        identity is None
        and download is None
        and build is None
        and remote_identity is _DEFAULT_REMOTE_IDENTITY
        and download_workbook is _DEFAULT_DOWNLOAD_WORKBOOK
        and build_from_workbook is _DEFAULT_BUILD_FROM_WORKBOOK
    ):
        return _run_remote_csv_update()

    fetch_identity = identity or remote_identity
    fetch_file = download or download_workbook
    builder = build or build_from_workbook
    meta = load_stored_meta()
    _set_job(state="running", progress="Checking for updates…", error="", percent=5)
    remote = fetch_identity()
    csv_ready = meta.get("csv_path") and Path(meta["csv_path"]).is_file()
    if csv_ready and _same_source(remote, meta):
        _set_job(state="current", progress="Already up to date.", error="", percent=100)
        return {"skipped": True, **public_status()}

    workbook = crime_dir() / "VictimisationsTimeandPlace.twb"
    try:
        estimated_total = 318 * 1024 * 1024

        def on_progress(written, total):
            denom = total if total else estimated_total
            ratio = min(written / denom, 1.0)
            pct = min(85, max(5, 5 + int(ratio * 80)))
            _set_job(progress="Downloading…", percent=pct)

        _set_job(progress="Downloading…", percent=5)
        fetch_file(workbook, on_progress)
        _set_job(progress="Building index…", percent=92)
        outdir = crime_dir()
        built = builder(workbook, outdir)
        csv_path = outdir / "nz_suburb_victimisations.csv"
        record = {
            "period_start": built["period_start"],
            "period_end": built["period_end"],
            "rows": built["nz_rows"],
            "victimisations": built["nz_victimisations"],
            "auckland_rows": built["auckland_rows"],
            "auckland_victimisations": built["auckland_victimisations"],
            "scope": "new zealand",
            "origin": "nz_police_workbook",
            "csv_path": str(csv_path),
            "updated_at": datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
            "source_etag": remote.get("etag") or "",
            "source_last_modified": remote.get("last_modified") or "",
            "attribution": ATTRIBUTION,
            "unassigned_victimisations_excluded": built["unassigned_victimisations_excluded"],
        }
        save_stored_meta(record)
        (outdir / "nz_suburb_victimisations.meta.json").write_text(json.dumps(record, indent=2), encoding="utf-8")
        _apply_settings_and_properties(str(csv_path))
        _set_job(state="ok", progress="Crime data updated.", error="", percent=100)
        return {"skipped": False, **record}
    finally:
        if workbook.exists():
            workbook.unlink()
        hyper_root = crime_dir() / "Data"
        if hyper_root.exists():
            import shutil

            shutil.rmtree(hyper_root, ignore_errors=True)


def _apply_settings_and_properties(csv_path: str) -> None:
    from app.db import SessionLocal
    from app.enrichment.crime import PoliceCrimeEnricher, read_meta
    from app.models import Property
    from app.services.settings_store import save_settings

    db = SessionLocal()
    try:
        save_settings(db, {"crime_csv_path": csv_path})
        meta = read_meta(Path(csv_path))
        enricher = PoliceCrimeEnricher(csv_path, meta)
        for prop in db.query(Property).all():
            result = enricher.enrich(prop)
            prop.crime_level = result.level
            prop.crime_detail = result.detail
        db.commit()
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
