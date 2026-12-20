from __future__ import annotations

import hashlib
import json
import logging
import queue
import re
import threading
from datetime import datetime

from app.criteria import clean_criteria, compute_next_run
from app.dedup import collect_discrepancies, should_merge
from app.drafts import ListingDraft
from app.enrichment.commute import (
    CommuteResult,
    commute_address_cache_key,
    commute_cache_key,
    compute_commute,
    compute_commute_at_gtfs,
)
from app.enrichment.crime import (
    PoliceCrimeEnricher,
    disambiguate_area_units,
    read_meta,
    resolve_crime_csv,
    resolve_scoped_crime_areas,
    score_suburb_in_scope,
)
from app.enrichment.flood import AucklandFloodEnricher
from app.filters import passes_hard_filters, stage2_visible
from app.llm_router import AllProvidersFailed
from app.models import CommuteCache, Favorite, Listing, Property, SavedSearch, SearchMatch, SearchRun, Stage2Cache
from app.normalize import parse_address
from app.services.llm_service import complete_messages, stage2_allowed
from app.services.mailer import new_matches_email, send_email
from app.services.serialize import listing_dict, loads, property_dict
from app.services.settings_store import get_settings
from app.services.transit_update import geocode_cache_path, gtfs_db_path
from app.sources.collect import (
    collect_realestate,
    collect_trademe,
    fetch_realestate_page,
    fetch_trademe_page,
)

log = logging.getLogger("kete.pipeline")
_run_lock = threading.Lock()
_progress_lock = threading.Lock()
_cancel_event = threading.Event()
_progress = {"running": False, "percent": 0, "stage": "", "detail": "", "search_id": None, "matches_found": 0}

_flood_queue: queue.Queue[int] = queue.Queue()
_flood_queued_lock = threading.Lock()
_flood_queued: set[int] = set()
_flood_worker_started = False


def _flood_worker() -> None:
    from app.db import SessionLocal

    enricher = AucklandFloodEnricher()
    while True:
        prop_id = _flood_queue.get()
        try:
            with SessionLocal() as db:
                prop = db.get(Property, prop_id)
                if (
                    prop is not None
                    and (not prop.flood_risk or prop.flood_risk == "unknown")
                    and prop.lat is not None
                    and prop.lng is not None
                ):
                    try:
                        flood = enricher.enrich(prop)
                        prop.flood_risk = flood.level
                        prop.flood_detail = flood.detail
                        db.commit()
                    except Exception as exc:
                        db.rollback()
                        log.debug("Background flood check failed for property %s: %s", prop_id, exc)
        except Exception as exc:
            log.debug("Background flood worker error for property %s: %s", prop_id, exc)
        finally:
            with _flood_queued_lock:
                _flood_queued.discard(prop_id)
            _flood_queue.task_done()


def _enqueue_flood_backfill(prop_ids: list[int] | set[int]) -> None:
    global _flood_worker_started
    if not prop_ids:
        return
    with _flood_queued_lock:
        if not _flood_worker_started:
            threading.Thread(target=_flood_worker, name="kete-flood-bg", daemon=True).start()
            _flood_worker_started = True
        for pid in prop_ids:
            if pid not in _flood_queued:
                _flood_queued.add(pid)
                _flood_queue.put(pid)


def _set_progress(
    running: bool,
    percent: int,
    stage: str,
    detail: str = "",
    *,
    search_id: int | None = None,
    matches_found: int | None = None,
) -> None:
    with _progress_lock:
        _progress["running"] = running
        _progress["percent"] = max(0, min(100, int(percent)))
        _progress["stage"] = stage
        _progress["detail"] = detail
        if not running:
            _progress["search_id"] = None
            _progress["matches_found"] = 0
        else:
            if search_id is not None:
                _progress["search_id"] = search_id
            if matches_found is not None:
                _progress["matches_found"] = int(matches_found)


def run_progress() -> dict:
    with _progress_lock:
        return dict(_progress)


def request_cancel() -> bool:
    with _progress_lock:
        if not _progress["running"]:
            return False
        _cancel_event.set()
        _progress["detail"] = "Stopping…"
        return True


class BusyError(RuntimeError):
    pass


def run_saved_search(db, search_id: int, *, fetch=None, sleeper=None, api_get=None, judge=None, commute_lookup=None) -> dict:
    if not _run_lock.acquire(blocking=False):
        raise BusyError("Another search is already running.")
    _cancel_event.clear()
    _set_progress(True, 5, "starting", "Starting search…", search_id=search_id)
    try:
        return _run(
            db,
            search_id,
            fetch=fetch,
            sleeper=sleeper,
            api_get=api_get,
            judge=judge,
            commute_lookup=commute_lookup,
        )
    finally:
        _cancel_event.clear()
        _set_progress(False, 100, "idle", "")
        _run_lock.release()


def prune_stale_matches(db, search: SavedSearch) -> int:
    """Immediately drop previously matched rows that violate updated criteria."""
    criteria = clean_criteria(loads(search.criteria, {}))
    dest = (criteria.get("commute_destination") or "").strip()
    max_mins = criteria.get("commute_max_minutes")
    commute_mode = criteria.get("commute_mode") or "transit"
    safety_min = criteria.get("safety_min_score")
    crime_areas = []
    crime_scope = ""
    if safety_min is not None:
        crime_areas, crime_scope, _ = resolve_scoped_crime_areas(get_settings(db), criteria)
    matches = (
        db.query(SearchMatch)
        .filter(SearchMatch.saved_search_id == search.id, SearchMatch.matched.is_(True))
        .all()
    )
    pruned = 0
    for match in matches:
        prop = db.get(Property, match.property_id)
        if prop is None or prop.delisted or not passes_hard_filters(_view(prop), criteria):
            match.matched = False
            pruned += 1
            continue
        if safety_min is not None and crime_areas:
            c_score = score_suburb_in_scope(prop.suburb or "", crime_areas, crime_scope, db=db, prop=prop).get("crime_score")
            if c_score is not None and c_score < safety_min:
                match.matched = False
                pruned += 1
                continue
        if dest and max_mins:
            cached = db.get(CommuteCache, commute_cache_key(prop, dest, commute_mode))
            if cached is None:
                cached = db.get(CommuteCache, commute_address_cache_key(prop, dest, commute_mode))
            if cached is not None and cached.status in {"ok", "no_route"}:
                if cached.minutes is None or cached.minutes > max_mins:
                    match.matched = False
                    pruned += 1
    if pruned:
        db.flush()
    return pruned


def refilter_saved_search(db, search_id: int, *, judge=None, commute_lookup=None) -> dict:
    """Re-evaluate all already-scraped local properties against updated criteria (no web scraping)."""
    if not _run_lock.acquire(blocking=False):
        raise BusyError("Another search is already running.")
    _cancel_event.clear()
    _set_progress(True, 10, "refilter", "Re-filtering saved listings…", search_id=search_id, matches_found=0)
    try:
        search = db.get(SavedSearch, search_id)
        if search is None:
            raise LookupError("saved search not found")
        settings = get_settings(db)
        criteria = clean_criteria(loads(search.criteria, {}))
        started = datetime.utcnow()
        run = SearchRun(saved_search_id=search.id, started_at=started, status="ok", summary="{}")
        db.add(run)
        db.flush()

        pruned = prune_stale_matches(db, search)
        db.commit()

        _set_progress(
            True,
            35,
            "refilter",
            "Checking saved listings against updated criteria…",
            search_id=search_id,
            matches_found=_count_visible_matches(db, search.id),
        )
        bg_flood_ids: list[int] = []
        emailed, commute_note = _apply_matches(
            db,
            search,
            criteria,
            settings,
            judge,
            started,
            commute_lookup=commute_lookup,
            only_property_ids=None,
            bg_flood_out=bg_flood_ids,
        )
        cancelled = _cancel_event.is_set()
        found = _count_visible_matches(db, search.id)
        summary = {
            "mode": "refilter",
            "commute": commute_note,
            "pruned": pruned,
            "matches_found": found,
            "new_matches": len(emailed),
            "cancelled": cancelled,
        }
        run.finished_at = datetime.utcnow()
        run.summary = json.dumps(summary)
        run.status = "cancelled" if cancelled else "ok"
        search.last_run_at = started
        db.commit()
        if bg_flood_ids:
            _enqueue_flood_backfill(bg_flood_ids)
        return summary
    finally:
        _cancel_event.clear()
        _set_progress(False, 100, "idle", "")
        _run_lock.release()


def _run(db, search_id: int, *, fetch, sleeper, api_get, judge, commute_lookup) -> dict:
    search = db.get(SavedSearch, search_id)
    if search is None:
        raise LookupError("saved search not found")
    settings = get_settings(db)
    criteria = clean_criteria(loads(search.criteria, {}))
    started = datetime.utcnow()
    run = SearchRun(saved_search_id=search.id, started_at=started, status="ok", summary="{}")
    db.add(run)
    db.flush()

    if prune_stale_matches(db, search):
        db.commit()

    dest = (criteria.get("commute_destination") or "").strip()
    max_mins = criteria.get("commute_max_minutes")
    commute_mode = criteria.get("commute_mode") or "transit"
    if dest and max_mins:
        gmaps_key = (settings.get("google_maps_api_key") or "").strip()
        has_at_gtfs = commute_mode in {"transit", "walk"} and gtfs_db_path().exists()
        if commute_lookup is None and not gmaps_key and not has_at_gtfs:
            detail = (
                "Download the free Auckland Transport (AT GTFS) timetable or add a Google Maps API key "
                "in Settings to filter by commute time."
            )
            summary = {
                "trademe": {"transport": "skipped", "count": 0, "detail": "Commute provider not configured."},
                "realestate": {"transport": "skipped", "count": 0, "detail": "Commute provider not configured."},
                "commute": {
                    "status": "missing_key",
                    "provider": "none",
                    "destination": dest,
                    "mode": commute_mode,
                    "max_minutes": max_mins,
                    "checked": 0,
                    "filtered_out": 0,
                    "detail": detail,
                },
                "properties_touched": 0,
                "new_matches": 0,
                "email_sent": False,
                "email_error": "",
            }
            run.finished_at = datetime.utcnow()
            run.summary = json.dumps(summary)
            run.status = "ok"
            db.flush()
            return summary

    mode = settings.get("fixture_mode") or "never"
    raw_pages = settings.get("scrape_max_pages")
    raw_pages_int = 20 if raw_pages is None else int(raw_pages)
    unlimited = raw_pages_int <= 0
    max_pages = 500 if unlimited else max(1, raw_pages_int)
    if mode == "never" and (unlimited or max_pages > 1) and fetch is None and api_get is None:
        return _run_streaming(
            db,
            search,
            run,
            criteria,
            settings,
            started,
            max_pages,
            unlimited=unlimited,
            sleeper=sleeper,
            judge=judge,
            commute_lookup=commute_lookup,
        )

    _set_progress(True, 12, "trademe", "Fetching Trade Me listings…")
    trademe, trademe_note = collect_trademe(criteria, settings, fetch=fetch, sleeper=sleeper, api_get=api_get)
    _set_progress(True, 32, "realestate", f"Trade Me: {len(trademe)} · Fetching realestate.co.nz…")
    realestate, realestate_note = collect_realestate(criteria, settings, fetch=fetch, sleeper=sleeper)
    _set_progress(True, 45, "merging", f"Merging {len(trademe) + len(realestate)} listings…")
    touched: set[int] = set()
    for draft in trademe + realestate:
        listing = _upsert_listing(db, draft, started)
        prop = _attach(db, listing)
        touched.add(prop.id)
    total_touched = max(len(touched), 1)
    for idx, prop_id in enumerate(touched, start=1):
        _refresh_property(db, prop_id, started)
        if settings.get("enrich_on_run", True):
            if idx == 1 or idx % 5 == 0 or idx == total_touched:
                pct = 48 + int((idx / total_touched) * 28)
                _set_progress(True, pct, "enriching", f"Checking flood & crime ({idx}/{total_touched})…")
            _enrich(db, prop_id, settings)

    _set_progress(True, 80, "filtering", "Filtering criteria & commute time…")
    new_rows, commute_note = _apply_matches(db, search, criteria, settings, judge, started, commute_lookup=commute_lookup)
    _set_progress(True, 94, "finishing", "Finalizing results…")
    email_sent = False
    email_error = ""
    if new_rows and search.email_alerts:
        try:
            subject, body = new_matches_email(search.name, new_rows, settings.get("ui_language") or "en")
            send_email(settings, subject, body)
            email_sent = True
            for item in new_rows:
                item["match"].notified = True
        except Exception as exc:
            email_error = str(exc)
            log.warning("new-match email failed: %s", exc)
    elif new_rows and not search.email_alerts:
        for item in new_rows:
            item["match"].notified = True

    search.last_run_at = started
    search.next_run_at = compute_next_run(search.interval_minutes, search.preferred_hour, started)
    summary = {
        "trademe": trademe_note,
        "realestate": realestate_note,
        "commute": commute_note,
        "properties_touched": len(touched),
        "new_matches": len(new_rows),
        "email_sent": email_sent,
        "email_error": email_error,
    }
    run.finished_at = datetime.utcnow()
    run.summary = json.dumps(summary)
    run.status = "ok"
    db.flush()
    return summary


def _count_visible_matches(db, search_id: int) -> int:
    return (
        db.query(SearchMatch)
        .join(Property, Property.id == SearchMatch.property_id)
        .filter(
            SearchMatch.saved_search_id == search_id,
            SearchMatch.matched.is_(True),
            SearchMatch.stage2_status.notin_(("fail", "error")),
            Property.delisted.is_(False),
        )
        .count()
    )


def _run_streaming(
    db,
    search: SavedSearch,
    run: SearchRun,
    criteria: dict,
    settings: dict,
    started: datetime,
    max_pages: int,
    *,
    unlimited: bool = False,
    sleeper,
    judge,
    commute_lookup,
) -> dict:
    """Fetch page-by-page across sources, committing filtered/AI-checked batches incrementally."""
    def page_tag(page_num: int) -> str:
        return f"Page {page_num}" if unlimited else f"Page {page_num}/{max_pages}"

    def page_pct(page_num: int) -> int:
        if unlimited:
            return min(90, 8 + int((1.0 - 1.0 / (1.0 + page_num / 12.0)) * 82))
        return min(88, 8 + int(((page_num - 1) / max_pages) * 80))
    tm_seen: set[str] = set()
    re_seen: set[str] = set()
    tm_done = False
    re_done = False
    tm_complete = False
    re_complete = False
    tm_note = {"transport": "scraper", "count": 0, "detail": "Trade Me search."}
    re_note = {"transport": "scraper", "count": 0, "detail": "realestate.co.nz search."}
    touched: set[int] = set()
    pending_filter_ids: set[int] = set()
    all_new_rows: list[dict] = []
    commute_note: dict | None = None

    def flush_batch(batch_ids: set[int], page_num: int) -> None:
        nonlocal commute_note
        if not batch_ids:
            return
        pct = page_pct(page_num)
        _set_progress(True, pct, "filtering", f"{page_tag(page_num)} · Checking commute & AI review…")
        bg_flood_ids: list[int] = []
        batch_new, c_note = _apply_matches(
            db,
            search,
            criteria,
            settings,
            judge,
            started,
            commute_lookup=commute_lookup,
            only_property_ids=batch_ids,
            bg_flood_out=bg_flood_ids,
        )
        all_new_rows.extend(batch_new)
        if c_note is not None:
            if commute_note is None:
                commute_note = dict(c_note)
            else:
                commute_note["checked"] = int(commute_note.get("checked") or 0) + int(c_note.get("checked") or 0)
                commute_note["filtered_out"] = int(commute_note.get("filtered_out") or 0) + int(c_note.get("filtered_out") or 0)
        db.commit()
        if bg_flood_ids:
            _enqueue_flood_backfill(bg_flood_ids)
        found = _count_visible_matches(db, search.id)
        _set_progress(
            True,
            pct,
            "streaming",
            f"{page_tag(page_num)} · {found} matches found…",
            matches_found=found,
        )

    for page in range(1, max_pages + 1):
        if (tm_done and re_done) or _cancel_event.is_set():
            break
        pct = page_pct(page)
        page_drafts = []

        if not tm_done and not _cancel_event.is_set():
            _set_progress(True, pct, "trademe", f"{page_tag(page)} · Fetching Trade Me…")
            batch, note = fetch_trademe_page(criteria, settings, page, sleeper=sleeper)
            if note.get("transport") == "error":
                if tm_note["count"] == 0:
                    tm_note = note
                tm_done = True
            else:
                fresh = [d for d in batch if d.external_id not in tm_seen]
                for d in fresh:
                    tm_seen.add(d.external_id)
                tm_note["transport"] = note.get("transport") or tm_note["transport"]
                tm_note["count"] = len(tm_seen)
                tm_note["detail"] = note.get("detail") or tm_note["detail"]
                page_drafts.extend(fresh)
                if not fresh:
                    tm_done = True
                    tm_complete = len(tm_seen) > 0

        if not re_done and not _cancel_event.is_set():
            _set_progress(True, pct + 2, "realestate", f"{page_tag(page)} · Fetching realestate.co.nz…")
            batch, note = fetch_realestate_page(criteria, settings, page, sleeper=sleeper)
            if note.get("transport") == "error":
                if re_note["count"] == 0:
                    re_note = note
                re_done = True
            else:
                fresh = [d for d in batch if d.external_id not in re_seen]
                for d in fresh:
                    re_seen.add(d.external_id)
                re_note["transport"] = note.get("transport") or re_note["transport"]
                re_note["count"] = len(re_seen)
                re_note["detail"] = note.get("detail") or re_note["detail"]
                page_drafts.extend(fresh)
                if not fresh:
                    re_done = True
                    re_complete = len(re_seen) > 0

        page_touched: set[int] = set()
        for draft in page_drafts:
            listing = _upsert_listing(db, draft, started)
            prop = _attach(db, listing)
            page_touched.add(prop.id)
            touched.add(prop.id)

        for prop_id in page_touched:
            _refresh_property(db, prop_id, started)
            if settings.get("enrich_on_run", True):
                _enrich_crime(db, prop_id, settings)

        pending_filter_ids.update(page_touched)

        if _cancel_event.is_set():
            break

        # Page 1 flushes immediately so users see their first batch right away;
        # subsequent pages batch up to 25 properties before running AI review.
        if page == 1 or len(pending_filter_ids) >= 25 or (tm_done and re_done) or page == max_pages:
            flush_batch(pending_filter_ids, page)
            pending_filter_ids = set()

    cancelled = _cancel_event.is_set()
    if pending_filter_ids and not cancelled:
        flush_batch(pending_filter_ids, max_pages)

    # Mark previously matched properties as possibly delisted ONLY when every source
    # they belong to completed naturally to the last page without error (never when cancelled).
    completed_sources = (
        {
            src
            for src, ok in (("trademe", tm_complete), ("realestate", re_complete))
            if ok
        }
        if not cancelled
        else set()
    )
    delisted_count = 0
    if completed_sources:
        prev_matches = (
            db.query(SearchMatch)
            .filter(SearchMatch.saved_search_id == search.id, SearchMatch.matched.is_(True))
            .all()
        )
        for match in prev_matches:
            if match.property_id in touched:
                continue
            prop = db.get(Property, match.property_id)
            if prop is None or prop.delisted:
                continue
            prop_sources = {
                src
                for (src,) in db.query(Listing.source).filter(Listing.property_id == prop.id).all()
                if src
            }
            if prop_sources and prop_sources.issubset(completed_sources):
                is_fav = db.query(Favorite.id).filter(Favorite.property_id == prop.id).first() is not None
                if is_fav:
                    prop.delisted = True
                else:
                    db.query(SearchMatch).filter(SearchMatch.property_id == prop.id).delete()
                    db.query(Listing).filter(Listing.property_id == prop.id).delete()
                    db.delete(prop)
                delisted_count += 1
        if delisted_count:
            db.flush()

    # Also evaluate any existing active DB properties not touched in this run
    if not cancelled:
        existing_ids = {
            pid
            for (pid,) in db.query(Property.id).filter(Property.delisted.is_(False)).all()
        } - touched
        if existing_ids:
            flush_batch(existing_ids, max_pages)

    _set_progress(True, 96, "finishing", "Stopping…" if cancelled else "Finalizing results…")
    for item in all_new_rows:
        item["match"].notified = True

    search.last_run_at = started
    search.next_run_at = compute_next_run(search.interval_minutes, search.preferred_hour, started)
    summary = {
        "trademe": tm_note,
        "realestate": re_note,
        "commute": commute_note,
        "properties_touched": len(touched),
        "new_matches": len(all_new_rows),
        "cancelled": cancelled,
        "email_sent": False,
        "email_error": "",
    }
    run.finished_at = datetime.utcnow()
    run.summary = json.dumps(summary)
    run.status = "ok"
    db.commit()
    return summary


def _upsert_listing(db, draft: ListingDraft, now: datetime) -> Listing:
    row = (
        db.query(Listing)
        .filter(Listing.source == draft.source, Listing.external_id == draft.external_id)
        .one_or_none()
    )
    parts = parse_address(draft.address, draft.suburb, draft.city, draft.region)
    photos = json.dumps(draft.photos)
    raw = json.dumps(draft.raw, default=str)[:20000]
    if row is None:
        row = Listing(
            source=draft.source,
            external_id=draft.external_id,
            first_seen_at=now,
        )
        db.add(row)
    row.acquisition = draft.acquisition
    row.fixture = bool(draft.fixture)
    row.url = draft.url
    row.title = draft.title
    row.address_raw = draft.address
    row.address_key = parts.key
    row.suburb = parts.suburb or draft.suburb
    row.city = parts.city or draft.city
    row.region = draft.region or parts.city
    row.bedrooms = draft.bedrooms
    row.bathrooms = draft.bathrooms
    row.parking = draft.parking
    row.rent_weekly = draft.rent_weekly
    row.property_type = draft.property_type
    row.description = draft.description
    row.photos = photos
    row.lat = draft.lat
    row.lng = draft.lng
    row.content_hash = draft.content_hash()
    row.raw_json = raw
    row.last_seen_at = now
    db.flush()
    return row


def _draft_from_row(row: Listing) -> ListingDraft:
    return ListingDraft(
        source=row.source,
        external_id=row.external_id,
        url=row.url,
        title=row.title,
        address=row.address_raw,
        suburb=row.suburb,
        city=row.city,
        region=row.region,
        bedrooms=row.bedrooms,
        bathrooms=row.bathrooms,
        parking=row.parking,
        rent_weekly=row.rent_weekly,
        property_type=row.property_type,
        description=row.description,
        photos=loads(row.photos, []),
        lat=row.lat,
        lng=row.lng,
        acquisition=row.acquisition,
        fixture=row.fixture,
    )


def _attach(db, listing: Listing) -> Property:
    draft = _draft_from_row(listing)
    if listing.property_id:
        current = db.get(Property, listing.property_id)
        if current is not None:
            siblings = (
                db.query(Listing)
                .filter(Listing.property_id == current.id, Listing.id != listing.id)
                .all()
            )
            if not siblings or any(should_merge(draft, _draft_from_row(sib)).merge for sib in siblings):
                return current
            listing.property_id = None
    others = db.query(Listing).filter(Listing.id != listing.id, Listing.property_id.isnot(None)).all()
    for other in others:
        if should_merge(draft, _draft_from_row(other)).merge:
            listing.property_id = other.property_id
            db.flush()
            return db.get(Property, other.property_id)
    parts = parse_address(listing.address_raw, listing.suburb, listing.city, listing.region)
    prop = Property(
        address_display=listing.address_raw,
        address_key=parts.key,
        suburb=listing.suburb,
        city=listing.city,
        region=listing.region,
        created_at=listing.last_seen_at,
        updated_at=listing.last_seen_at,
    )
    db.add(prop)
    db.flush()
    listing.property_id = prop.id
    db.flush()
    return prop


def _refresh_property(db, prop_id: int, now: datetime) -> None:
    prop = db.get(Property, prop_id)
    listings = db.query(Listing).filter(Listing.property_id == prop_id).all()
    if prop is None or not listings:
        return
    drafts = [_draft_from_row(row) for row in listings]
    longest = max(listings, key=lambda row: len(row.address_raw or ""))
    prop.address_display = longest.address_raw
    prop.address_key = longest.address_key
    prop.suburb = next((row.suburb for row in listings if row.suburb), "")
    prop.city = next((row.city for row in listings if row.city), "")
    prop.region = next((row.region for row in listings if row.region), "")
    prop.bedrooms = next((row.bedrooms for row in listings if row.bedrooms is not None), None)
    prop.bathrooms = next((row.bathrooms for row in listings if row.bathrooms is not None), None)
    prop.parking = next((row.parking for row in listings if row.parking is not None), None)
    rents = [row.rent_weekly for row in listings if row.rent_weekly is not None]
    prop.rent_weekly = min(rents) if rents else None
    prop.property_type = next((row.property_type for row in listings if row.property_type), "")
    prop.title = max((row.title or "" for row in listings), key=len, default="")
    prop.description = max((row.description or "" for row in listings), key=len, default="")
    photos: list[str] = []
    for row in listings:
        for photo in loads(row.photos, []):
            if photo not in photos:
                photos.append(photo)
    prop.photos = json.dumps(photos)
    prop.lat = next((row.lat for row in listings if row.lat is not None), None)
    prop.lng = next((row.lng for row in listings if row.lng is not None), None)
    prop.discrepancies = json.dumps(collect_discrepancies(drafts))
    prop.delisted = False
    prop.updated_at = now
    db.flush()


def _enrich_crime(db, prop_id: int, settings: dict) -> None:
    prop = db.get(Property, prop_id)
    if prop is None:
        return
    try:
        crime_path = resolve_crime_csv(settings)
        crime = PoliceCrimeEnricher(str(crime_path or ""), read_meta(crime_path)).enrich(prop)
        prop.crime_level = crime.level
        prop.crime_detail = crime.detail
    except Exception as exc:
        prop.crime_level = "unknown"
        prop.crime_detail = f"Crime module error: {exc}"
    db.flush()


def _enrich_flood(db, prop: Property) -> None:
    if not prop.flood_risk or prop.flood_risk == "unknown":
        try:
            flood = AucklandFloodEnricher().enrich(prop)
            prop.flood_risk = flood.level
            prop.flood_detail = flood.detail
        except Exception as exc:
            prop.flood_risk = "unknown"
            prop.flood_detail = f"Flood module error: {exc}"
        db.flush()


def _enrich(db, prop_id: int, settings: dict) -> None:
    prop = db.get(Property, prop_id)
    if prop is None:
        return
    _enrich_flood(db, prop)
    _enrich_crime(db, prop_id, settings)


def _property_hash(listings: list[Listing]) -> str:
    joined = "|".join(sorted(row.content_hash or "" for row in listings))
    return hashlib.sha256(joined.encode()).hexdigest()


def _brief(prop: Property, listings: list[Listing], commute_detail: str = "") -> str:
    lines = [
        f"Address: {prop.address_display}",
        f"Suburb: {prop.suburb or 'unknown'} | City: {prop.city or 'unknown'} | Region: {prop.region or 'unknown'}",
        f"Rent from ${prop.rent_weekly}/week" if prop.rent_weekly is not None else "Rent unknown",
        f"Bedrooms: {prop.bedrooms}",
        f"Bathrooms: {prop.bathrooms}",
        f"Parking (listed off-street): {prop.parking}",
        f"Type: {prop.property_type}",
    ]
    if commute_detail:
        m = re.search(r"(\d+)\s*min\b.*?\(incl\.\s*~?(\d+)\s*min\s*walk\)", commute_detail, re.I)
        if m:
            lines.append(f"Total transit commute: {m.group(1)} min")
            lines.append(f"Walking portion only: ~{m.group(2)} min")
        else:
            lines.append(f"Commute: {commute_detail}")
    for row in listings:
        lines.append(f"[{row.source} / {row.acquisition}] {row.title}")
        if row.description:
            lines.append(row.description[:1200])
    return "\n".join(lines)[:4000]


def parse_verdict(text: str) -> tuple[bool, str]:
    match = re.search(r"\{.*\}", text or "", re.S)
    if not match:
        return False, (text or "The model did not return JSON.")[:300]
    try:
        data = json.loads(match.group(0))
    except json.JSONDecodeError:
        return False, "Could not read the model's JSON."
    return bool(data.get("pass")), str(data.get("reason") or "")[:400]


def _default_judge(db, settings):
    def judge(listing_text: str, subjective: str):
        messages = [
            {
                "role": "system",
                "content": (
                    "You are Stage 2 AI reviewer for a New Zealand rental search. "
                    "Hard filters (budget, area, excluded areas, rooms, parking, commute time) already ran. "
                    "ONLY check rules explicitly stated in Preferences below — such as flexible parking wishes, lifestyle/subjective notes, pets, furnishing, or any area exclusion explicitly written in Preferences. "
                    "NEVER invent or assume exclusions (do NOT reject CBD/City Centre or any suburb unless Preferences explicitly asks to exclude it). "
                    "Be reasonable when a detail is simply unmentioned. "
                    "Reply with JSON only: "
                    '{"pass": true or false, "reason": "one short sentence in the same language as Preferences"}.'
                ),
            },
            {"role": "user", "content": f"Preferences:\n{subjective}\n\nListing:\n{listing_text}"},
        ]
        result = complete_messages(db, settings, messages, purpose="stage2")
        passed, reason = parse_verdict(result["content"])
        return passed, reason, result.get("model") or result.get("provider") or ""

    return judge


def _parse_batch_verdicts(text: str) -> dict[int, tuple[bool, str]]:
    match = re.search(r"\[.*\]", text or "", re.S)
    if not match:
        return {}
    try:
        items = json.loads(match.group(0))
    except json.JSONDecodeError:
        return {}
    out: dict[int, tuple[bool, str]] = {}
    if not isinstance(items, list):
        return out
    for item in items:
        if not isinstance(item, dict) or "id" not in item:
            continue
        try:
            pid = int(item["id"])
        except (TypeError, ValueError):
            continue
        out[pid] = (bool(item.get("pass")), str(item.get("reason") or "")[:400])
    return out


def _batch_judge(db, settings, subjective: str, items: list[tuple[int, str]]) -> tuple[dict[int, tuple[bool, str]], str]:
    """Judge up to 15 listings in a single LLM call to avoid free-tier RPM rate limits."""
    listing_blocks = []
    for pid, brief in items:
        listing_blocks.append(f"--- LISTING id={pid} ---\n{brief[:900]}")
    prompt = (
        f"Preferences:\n{subjective}\n\n"
        "Evaluate each listing below and return a JSON array ONLY, with one object per listing: "
        '[{"id": <int>, "pass": true or false, "reason": "one short sentence in the same language as Preferences"}].\n\n'
        + "\n\n".join(listing_blocks)
    )
    messages = [
        {
            "role": "system",
            "content": (
                "You are Stage 2 AI reviewer for a New Zealand rental search. "
                "Hard filters (budget, area, excluded areas, rooms, parking, commute time) already ran. "
                "ONLY check rules explicitly stated in Preferences below — such as flexible parking wishes, lifestyle/subjective notes, pets, furnishing, or any area exclusion explicitly written in Preferences. "
                "NEVER invent or assume exclusions (do NOT reject CBD/City Centre or any suburb unless Preferences explicitly asks to exclude it). "
                "Be reasonable when a detail is simply unmentioned. "
                "Reply with a valid JSON array only."
            ),
        },
        {"role": "user", "content": prompt},
    ]
    result = complete_messages(db, settings, messages, purpose="stage2")
    verdicts = _parse_batch_verdicts(result["content"])
    model = result.get("model") or result.get("provider") or ""
    return verdicts, model


def _stage2_hash(subjective: str, content_hash: str) -> str:
    return hashlib.sha256(f"v2|{subjective.strip()}|{content_hash}".encode()).hexdigest()


def _stage2(db, settings, subjective: str, content_hash: str, brief: str, judge) -> tuple[str, str, str]:
    if not subjective.strip():
        return "not_needed", "", ""
    cache_key = _stage2_hash(subjective, content_hash)
    cached = db.get(Stage2Cache, cache_key)
    if cached is not None:
        return ("pass" if cached.passed else "fail"), cached.reason, cached.model
    if not stage2_allowed(db, settings):
        return "skipped_budget", "Monthly AI budget reached. Subjective checks are paused.", ""
    from app.services.llm_service import ready_providers

    if judge is None and not ready_providers(settings.get("llm_chain") or []):
        return "skipped_no_provider", "No LLM provider is configured. Hard filters still apply.", ""
    judge_fn = judge or _default_judge(db, settings)
    try:
        passed, reason, model = judge_fn(brief, subjective)
    except AllProvidersFailed:
        return "error", "Every configured model failed or is cooling down.", ""
    except Exception as exc:
        return "error", str(exc)[:300], ""
    db.add(Stage2Cache(cache_key=cache_key, passed=bool(passed), reason=reason, model=model or ""))
    db.flush()
    return ("pass" if passed else "fail"), reason, model or ""


def _commute_check(
    db,
    prop: Property,
    destination: str,
    mode: str,
    api_key: str,
    commute_lookup=None,
    use_at_gtfs: bool = False,
) -> CommuteResult:
    key = commute_cache_key(prop, destination, mode)
    cached = db.get(CommuteCache, key)
    if cached is not None and cached.status in {"ok", "no_route"}:
        # Seamlessly backfill walking-time breakdown for legacy AT GTFS cache entries (offline, <2ms)
        if (
            use_at_gtfs
            and commute_lookup is None
            and not api_key
            and cached.status == "ok"
            and "AT GTFS" in (cached.detail or "")
            and "walk" not in (cached.detail or "").lower()
            and prop.lat is not None
            and prop.lng is not None
        ):
            refreshed = compute_commute_at_gtfs(prop, destination, mode, gtfs_db_path(), geocode_cache_path())
            if refreshed.status == "ok" and refreshed.detail:
                cached.minutes = refreshed.minutes
                cached.detail = refreshed.detail
                db.flush()
        return CommuteResult(cached.minutes, cached.status, cached.detail)
    if commute_lookup is not None:
        res = commute_lookup(prop, destination, mode)
    elif api_key:
        res = compute_commute(prop, destination, mode, api_key)
    elif use_at_gtfs:
        res = compute_commute_at_gtfs(prop, destination, mode, gtfs_db_path(), geocode_cache_path())
    else:
        return CommuteResult(None, "no_key", "No commute provider configured.")
    if res.status in {"ok", "no_route"}:
        if cached is None:
            db.add(CommuteCache(cache_key=key, minutes=res.minutes, status=res.status, detail=res.detail))
        else:
            cached.minutes = res.minutes
            cached.status = res.status
            cached.detail = res.detail
        db.flush()
    return res


def _apply_matches(
    db,
    search: SavedSearch,
    criteria: dict,
    settings: dict,
    judge,
    now: datetime,
    *,
    commute_lookup=None,
    only_property_ids: set[int] | None = None,
    bg_flood_out: list[int] | None = None,
) -> tuple[list[dict], dict | None]:
    if only_property_ids is not None:
        if not only_property_ids:
            return [], None
        properties = db.query(Property).filter(Property.id.in_(only_property_ids)).all()
    else:
        properties = db.query(Property).filter(Property.delisted.is_(False)).all()
    emailed = []
    subjective = criteria.get("subjective_notes") or ""
    dest = (criteria.get("commute_destination") or "").strip()
    max_mins = criteria.get("commute_max_minutes")
    commute_mode = criteria.get("commute_mode") or "transit"
    need_commute = bool(dest and max_mins)
    flood_pref = criteria.get("flood_risk_preference") or "any"
    safety_min = criteria.get("safety_min_score")
    crime_areas, crime_scope = ([], "")
    if safety_min is not None:
        crime_areas, crime_scope, _ = resolve_scoped_crime_areas(settings, criteria)
    need_sync_flood = bool(flood_pref != "any" and settings.get("enrich_on_run", True))
    pre_criteria = {**criteria, "flood_risk_preference": "any"} if need_sync_flood else criteria
    gmaps_key = (settings.get("google_maps_api_key") or "").strip()
    has_at_gtfs = commute_mode in {"transit", "walk"} and gtfs_db_path().exists()
    can_commute = bool(commute_lookup is not None or gmaps_key or has_at_gtfs)
    commute_provider = "google" if gmaps_key else ("at_gtfs" if has_at_gtfs else ("custom" if commute_lookup else "none"))
    commute_note: dict | None = None
    if need_commute:
        commute_note = {
            "status": "ok" if can_commute else "missing_key",
            "provider": commute_provider,
            "destination": dest,
            "mode": commute_mode,
            "max_minutes": max_mins,
            "checked": 0,
            "filtered_out": 0,
            "detail": (
                ""
                if can_commute
                else "Download the free Auckland Transport (AT GTFS) timetable or add a Google Maps API key in Settings to filter by commute time."
            ),
        }

    pending_stage2: list[tuple[Property, list[Listing], SearchMatch, str]] = []
    matched_records: list[tuple[Property, list[Listing], SearchMatch]] = []
    commute_details: dict[int, str] = {}
    for prop in properties:
        listings = db.query(Listing).filter(Listing.property_id == prop.id).all()
        view = _view(prop)
        ok = passes_hard_filters(view, pre_criteria)
        if ok and safety_min is not None and crime_areas:
            c_score = score_suburb_in_scope(prop.suburb or "", crime_areas, crime_scope, db=db, prop=prop).get("crime_score")
            if c_score is not None and c_score < safety_min:
                ok = False
        if ok and need_commute:
            if not can_commute:
                ok = False
                commute_note["filtered_out"] += 1
            else:
                commute_note["checked"] += 1
                res = _commute_check(
                    db,
                    prop,
                    dest,
                    commute_mode,
                    gmaps_key,
                    commute_lookup=commute_lookup,
                    use_at_gtfs=has_at_gtfs,
                )
                if res.status == "error":
                    commute_note["status"] = "error"
                    commute_note["detail"] = res.detail
                    ok = False
                    commute_note["filtered_out"] += 1
                elif res.minutes is None or res.minutes > max_mins:
                    ok = False
                    commute_note["filtered_out"] += 1
                elif res.detail:
                    commute_details[prop.id] = res.detail
        if ok and need_sync_flood:
            _enrich_flood(db, prop)
            ok = passes_hard_filters(_view(prop), criteria)
        match = (
            db.query(SearchMatch)
            .filter(SearchMatch.saved_search_id == search.id, SearchMatch.property_id == prop.id)
            .one_or_none()
        )
        if not ok:
            if match is not None:
                match.matched = False
                match.last_matched_at = now
            continue
        content_hash = _property_hash(listings)
        desired_hash = _stage2_hash(subjective, content_hash) if subjective.strip() else content_hash
        created = match is None
        if match is None:
            match = SearchMatch(
                saved_search_id=search.id,
                property_id=prop.id,
                first_matched_at=now,
                last_matched_at=now,
                seen=False,
                notified=False,
                matched=True,
            )
            db.add(match)
        else:
            match.matched = True
            match.last_matched_at = now
        if not subjective.strip():
            match.stage2_status = "not_needed"
            match.stage2_reason = ""
            match.content_hash = content_hash
        else:
            cached = db.get(Stage2Cache, desired_hash)
            if cached is not None:
                match.stage2_status = "pass" if cached.passed else "fail"
                match.stage2_reason = cached.reason
                match.stage2_model = cached.model
                match.content_hash = desired_hash
            else:
                need_stage2 = (
                    created
                    or match.content_hash != desired_hash
                    or match.stage2_status in {"", "pending", "not_needed", "error", "skipped_no_provider"}
                )
                if need_stage2:
                    pending_stage2.append((prop, listings, match, content_hash))
        matched_records.append((prop, listings, match))

    if pending_stage2:
        if judge is not None:
            for prop, listings, match, content_hash in pending_stage2:
                status, reason, model = _stage2(
                    db,
                    settings,
                    subjective,
                    content_hash,
                    _brief(prop, listings, commute_details.get(prop.id, "")),
                    judge,
                )
                match.stage2_status = status
                match.stage2_reason = reason
                match.stage2_model = model
                match.content_hash = _stage2_hash(subjective, content_hash)
        else:
            from app.services.llm_service import ready_providers

            if not stage2_allowed(db, settings):
                for _p, _l, match, content_hash in pending_stage2:
                    match.stage2_status = "skipped_budget"
                    match.stage2_reason = "Monthly AI budget reached. Subjective checks are paused."
                    match.content_hash = _stage2_hash(subjective, content_hash)
            elif not ready_providers(settings.get("llm_chain") or []):
                for _p, _l, match, content_hash in pending_stage2:
                    match.stage2_status = "skipped_no_provider"
                    match.stage2_reason = "No LLM provider is configured. Hard filters still apply."
                    match.content_hash = _stage2_hash(subjective, content_hash)
            else:
                batch_size = 25
                for start in range(0, len(pending_stage2), batch_size):
                    if _cancel_event.is_set():
                        break
                    chunk = pending_stage2[start : start + batch_size]
                    _set_progress(True, 88, "stage2", f"AI reviewing listings ({min(start + batch_size, len(pending_stage2))}/{len(pending_stage2)})…")
                    try:
                        verdicts, model = _batch_judge(
                            db,
                            settings,
                            subjective,
                            [(prop.id, _brief(prop, listings, commute_details.get(prop.id, ""))) for prop, listings, _m, _ch in chunk],
                        )
                    except AllProvidersFailed:
                        for _p, _l, match, content_hash in chunk:
                            match.stage2_status = "error"
                            match.stage2_reason = "Every configured model failed or is cooling down."
                            match.content_hash = _stage2_hash(subjective, content_hash)
                        continue
                    except Exception as exc:
                        for _p, _l, match, content_hash in chunk:
                            match.stage2_status = "error"
                            match.stage2_reason = str(exc)[:300]
                            match.content_hash = _stage2_hash(subjective, content_hash)
                        continue
                    for prop, listings, match, content_hash in chunk:
                        cache_key = _stage2_hash(subjective, content_hash)
                        if prop.id in verdicts:
                            passed, reason = verdicts[prop.id]
                            match.stage2_status = "pass" if passed else "fail"
                            match.stage2_reason = reason
                            match.stage2_model = model
                            match.content_hash = cache_key
                            db.merge(Stage2Cache(cache_key=cache_key, passed=bool(passed), reason=reason, model=model or ""))
                        else:
                            status, reason, m2 = _stage2(
                                db,
                                settings,
                                subjective,
                                content_hash,
                                _brief(prop, listings, commute_details.get(prop.id, "")),
                                None,
                            )
                            match.stage2_status = status
                            match.stage2_reason = reason
                            match.stage2_model = m2
                            match.content_hash = cache_key
                    db.flush()

    visible_props = [prop for prop, _listings, match in matched_records if stage2_visible(match.stage2_status)]
    if visible_props:
        scoped_areas, _scope_label, _meta = resolve_scoped_crime_areas(settings, criteria)
        disambiguate_area_units(db, visible_props, scoped_areas, settings)
        if bg_flood_out is not None and not need_sync_flood and settings.get("enrich_on_run", True):
            for prop in visible_props:
                if (
                    (not prop.flood_risk or prop.flood_risk == "unknown")
                    and prop.lat is not None
                    and prop.lng is not None
                ):
                    bg_flood_out.append(prop.id)

    for prop, listings, match in matched_records:
        if stage2_visible(match.stage2_status) and not match.notified:
            payload = property_dict(prop, listings)
            emailed.append(
                {
                    "match": match,
                    "address": payload["address"],
                    "rent_weekly": payload["rent_weekly"],
                    "bedrooms": payload["bedrooms"],
                    "sources": [item["source_label"] for item in payload["listings"]],
                    "discrepancy": _discrepancy_text(payload["discrepancies"]),
                }
            )
    db.flush()
    return emailed, commute_note


def _view(prop: Property) -> dict:
    return {
        "address": prop.address_display,
        "suburb": prop.suburb,
        "city": prop.city,
        "region": prop.region,
        "bedrooms": prop.bedrooms,
        "bathrooms": prop.bathrooms,
        "parking": prop.parking,
        "rent_weekly": prop.rent_weekly,
        "property_type": prop.property_type,
        "flood_risk": prop.flood_risk,
        "title": prop.title,
    }


def _discrepancy_text(items: list[dict]) -> str:
    bits = []
    for item in items or []:
        values = ", ".join(f"{entry.get('source')} {entry.get('value')}" for entry in item.get("values") or [])
        bits.append(f"{item.get('field')}: {values}")
    return "; ".join(bits)


def listing_public(row: Listing) -> dict:
    return listing_dict(row)
