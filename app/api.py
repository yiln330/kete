from __future__ import annotations

import json
from datetime import datetime

from fastapi import APIRouter, Depends, File, HTTPException, Query, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.criteria import FAVORITE_STATUSES, clamp_hour, clamp_interval, clean_criteria, compute_next_run, is_auto_name, suggest_name
from app.db import get_db
from app.enrichment.commute import (
    commute_address_cache_key,
    commute_cache_key,
    compute_commute_at_gtfs,
    maps_directions_url,
)
from app.enrichment.crime import resolve_scoped_crime_areas, score_suburb_in_scope
from app.filters import stage2_visible
from app.models import ChatMessage, CommuteCache, Favorite, Listing, Property, SavedSearch, SearchMatch, SearchRun
from app.services.chat import delete_messages_for_search, handle_chat, recent_messages
from app.services.export_xlsx import FAVORITE_COLUMNS, RESULT_COLUMNS, build_workbook
from app.services.llm_service import load_cooldowns, month_spend, sync_budget
from app.services.mailer import MailError, send_email
from app.services.pipeline import (
    BusyError,
    prune_stale_matches,
    refilter_saved_search,
    request_cancel,
    run_progress,
    run_saved_search,
)
from app.services.serialize import favorite_dict, loads, match_dict, property_dict, search_dict
from app.services.settings_store import get_settings, merge_settings, public_settings, save_settings
from app.services.transit_update import geocode_cache_path, gtfs_db_path

router = APIRouter(prefix="/api")


class SearchBody(BaseModel):
    name: str | None = None
    criteria: dict = Field(default_factory=dict)
    interval_minutes: int = 1440
    preferred_hour: int | None = None
    email_alerts: bool = True
    paused: bool = False


class ChatBody(BaseModel):
    message: str
    search_id: int | None = None
    new_thread: bool = False


class FavoriteBody(BaseModel):
    property_id: int


class FavoritePatch(BaseModel):
    notes: str | None = None
    status: str | None = None


class SeenBody(BaseModel):
    property_id: int | None = None
    all: bool = False


class SettingsBody(BaseModel):
    values: dict


def _search_or_404(db: Session, search_id: int) -> SavedSearch:
    row = db.get(SavedSearch, search_id)
    if row is None:
        raise HTTPException(404, "Saved search not found")
    return row


def _decorate(db: Session, row: SavedSearch) -> dict:
    base_q = (
        db.query(SearchMatch)
        .join(Property, Property.id == SearchMatch.property_id)
        .filter(
            SearchMatch.saved_search_id == row.id,
            SearchMatch.matched.is_(True),
            SearchMatch.stage2_status.notin_(("fail", "error")),
            Property.delisted.is_(False),
        )
    )
    total_count = base_q.count()
    new_count = base_q.filter(SearchMatch.seen.is_(False)).count()
    last = (
        db.query(SearchRun)
        .filter(SearchRun.saved_search_id == row.id)
        .order_by(SearchRun.id.desc())
        .first()
    )
    return search_dict(row, new_count=new_count, last_run=last, total_count=total_count)


@router.get("/health")
def health():
    from app import __version__

    return {"ok": True, "name": "kete", "version": __version__}


@router.get("/settings")
def read_settings(db: Session = Depends(get_db)):
    from app import __version__

    settings = get_settings(db)
    budget = sync_budget(db, settings)
    db.commit()
    payload = public_settings(settings)
    payload["budget"] = budget
    payload["app_version"] = __version__
    return payload


@router.put("/settings")
def write_settings(body: SettingsBody, db: Session = Depends(get_db)):
    from app import __version__

    current = get_settings(db)
    merged = merge_settings(current, body.values or {})
    save_settings(db, merged)
    db.commit()
    payload = public_settings(get_settings(db))
    payload["app_version"] = __version__
    return payload


@router.get("/crime/status")
def crime_status(db: Session = Depends(get_db)):
    from app.services.crime_update import public_status

    return public_status(get_settings(db))


@router.post("/crime/update")
def crime_update():
    from app.services.crime_update import start_crime_update

    if not start_crime_update():
        raise HTTPException(409, "A crime update is already running.")
    return {"ok": True, "state": "running"}


@router.get("/transit/status")
def transit_status():
    from app.services.transit_update import public_status

    return public_status()


@router.post("/transit/update")
def transit_update():
    from app.services.transit_update import start_gtfs_update

    if not start_gtfs_update():
        raise HTTPException(409, "An AT GTFS transit update is already running.")
    return {"ok": True, "state": "running"}


@router.post("/crime/upload")
async def crime_upload(file: UploadFile = File(...), db: Session = Depends(get_db)):
    from app.services.crime_update import crime_dir

    name = (file.filename or "crime.csv").lower()
    if not name.endswith(".csv"):
        raise HTTPException(400, "Upload a CSV with columns suburb, victimisations.")
    raw = await file.read()
    if not raw:
        raise HTTPException(400, "The CSV is empty.")
    dest = crime_dir() / "uploaded.csv"
    dest.write_bytes(raw)
    meta = {
        "origin": "upload",
        "scope": "custom",
        "csv_path": str(dest),
        "attribution": "Source: New Zealand Police, CC BY 4.0",
    }
    dest.with_suffix(".meta.json").write_text(json.dumps(meta), encoding="utf-8")
    save_settings(db, {"crime_csv_path": str(dest)})
    db.commit()
    return {"ok": True, "csv_path": str(dest)}


@router.post("/settings/test-email")
def test_email(db: Session = Depends(get_db)):
    settings = get_settings(db)
    try:
        send_email(
            settings,
            "Kete test email",
            "If you can read this in Mailpit (or your inbox), SMTP is configured.",
        )
    except MailError as exc:
        raise HTTPException(400, str(exc)) from exc
    return {"ok": True}


@router.get("/usage")
def usage(db: Session = Depends(get_db)):
    settings = get_settings(db)
    budget = sync_budget(db, settings)
    db.commit()
    now = datetime.utcnow()
    cooldowns = [
        {"provider": key, "until": value.isoformat() + "Z"}
        for key, value in load_cooldowns(db, now).items()
    ]
    return {"budget": budget, "month_spend_usd": month_spend(db), "cooldowns": cooldowns}


@router.get("/searches")
def list_searches(db: Session = Depends(get_db)):
    rows = db.query(SavedSearch).order_by(SavedSearch.id.desc()).all()
    return [_decorate(db, row) for row in rows]


@router.get("/searches/run-status")
def search_run_status():
    return run_progress()


@router.post("/searches/cancel")
def cancel_search_run():
    return {"ok": True, "stopping": request_cancel()}


@router.post("/searches")
def create_search(body: SearchBody, db: Session = Depends(get_db)):
    criteria = clean_criteria(body.criteria)
    try:
        hour = clamp_hour(body.preferred_hour)
        interval = clamp_interval(body.interval_minutes)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    now = datetime.utcnow()
    row = SavedSearch(
        name=(body.name or "").strip()[:200] or suggest_name(criteria),
        criteria=json.dumps(criteria),
        interval_minutes=interval,
        preferred_hour=hour,
        email_alerts=body.email_alerts,
        paused=body.paused,
        created_at=now,
        next_run_at=compute_next_run(interval, hour, now),
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return _decorate(db, row)


@router.get("/searches/{search_id}")
def get_search(search_id: int, db: Session = Depends(get_db)):
    return _decorate(db, _search_or_404(db, search_id))


@router.put("/searches/{search_id}")
def update_search(search_id: int, body: SearchBody, db: Session = Depends(get_db)):
    row = _search_or_404(db, search_id)
    old_criteria = clean_criteria(loads(row.criteria, {}))
    submitted_name = (body.name or "").strip()[:200]
    if body.criteria:
        new_criteria = clean_criteria(body.criteria, base=old_criteria)
        row.criteria = json.dumps(new_criteria)
        prune_stale_matches(db, row)
        if not submitted_name or is_auto_name(submitted_name, old_criteria):
            row.name = suggest_name(new_criteria)
        else:
            row.name = submitted_name
    elif submitted_name:
        row.name = submitted_name
    try:
        if body.preferred_hour is not None or "preferred_hour" in body.model_fields_set:
            row.preferred_hour = clamp_hour(body.preferred_hour)
        row.interval_minutes = clamp_interval(body.interval_minutes)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    row.email_alerts = body.email_alerts
    row.paused = body.paused
    row.next_run_at = compute_next_run(row.interval_minutes, row.preferred_hour, datetime.utcnow())
    db.commit()
    return _decorate(db, row)


@router.post("/searches/{search_id}/pause")
def pause_search(search_id: int, db: Session = Depends(get_db)):
    row = _search_or_404(db, search_id)
    row.paused = True
    db.commit()
    return _decorate(db, row)


@router.post("/searches/{search_id}/resume")
def resume_search(search_id: int, db: Session = Depends(get_db)):
    row = _search_or_404(db, search_id)
    row.paused = False
    row.next_run_at = compute_next_run(row.interval_minutes, row.preferred_hour, datetime.utcnow())
    db.commit()
    return _decorate(db, row)


@router.delete("/searches/{search_id}")
def delete_search(search_id: int, db: Session = Depends(get_db)):
    row = _search_or_404(db, search_id)
    delete_messages_for_search(db, search_id)
    db.query(SearchMatch).filter(SearchMatch.saved_search_id == search_id).delete()
    db.query(SearchRun).filter(SearchRun.saved_search_id == search_id).delete()
    db.delete(row)
    db.commit()
    return {"ok": True}


@router.post("/searches/{search_id}/run")
def run_search(search_id: int, db: Session = Depends(get_db)):
    _search_or_404(db, search_id)
    try:
        summary = run_saved_search(db, search_id)
    except BusyError as exc:
        raise HTTPException(409, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    db.commit()
    return {"ok": True, "summary": summary, "search": _decorate(db, _search_or_404(db, search_id))}


@router.post("/searches/{search_id}/refilter")
def refilter_search(search_id: int, db: Session = Depends(get_db)):
    _search_or_404(db, search_id)
    try:
        summary = refilter_saved_search(db, search_id)
    except BusyError as exc:
        raise HTTPException(409, str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(404, str(exc)) from exc
    db.commit()
    return {"ok": True, "summary": summary, "search": _decorate(db, _search_or_404(db, search_id))}


@router.get("/searches/{search_id}/results")
def results(
    search_id: int,
    sort: str = "fetched",
    sort2: str = "",
    only_new: str = "false",
    include_rejected: str = "false",
    max_rent: float | None = None,
    q: str = "",
    db: Session = Depends(get_db),
):
    _search_or_404(db, search_id)
    return query_results(
        db,
        search_id,
        sort,
        _flag(only_new),
        _flag(include_rejected),
        max_rent,
        q,
        sort2=sort2,
    )


@router.post("/searches/{search_id}/seen")
def mark_seen(search_id: int, body: SeenBody, db: Session = Depends(get_db)):
    _search_or_404(db, search_id)
    query = db.query(SearchMatch).filter(SearchMatch.saved_search_id == search_id)
    if body.all:
        query.update({SearchMatch.seen: True})
    elif body.property_id:
        query.filter(SearchMatch.property_id == body.property_id).update({SearchMatch.seen: True})
    else:
        raise HTTPException(400, "Provide property_id or all=true")
    db.commit()
    return {"ok": True}


@router.get("/searches/{search_id}/export.xlsx")
def export_results(
    search_id: int,
    sort: str = "newest",
    only_new: str = "false",
    include_rejected: str = "false",
    max_rent: float | None = None,
    q: str = "",
    db: Session = Depends(get_db),
):
    search = _search_or_404(db, search_id)
    rows = query_results(db, search_id, sort, _flag(only_new), _flag(include_rejected), max_rent, q)
    flat = [_flat_result(row) for row in rows]
    data = build_workbook(flat, RESULT_COLUMNS)
    filename = f"kete-{search.id}.xlsx"
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


def _flag(value) -> bool:
    return str(value).lower() in {"1", "true", "yes", "on"}


def _resolve_commute_minutes(db, prop, dest: str, commute_mode: str) -> tuple[int | None, str, bool]:
    key = commute_cache_key(prop, dest, commute_mode)
    cached = db.get(CommuteCache, key)
    if cached is None:
        cached = db.get(CommuteCache, commute_address_cache_key(prop, dest, commute_mode))
    needs_walk_backfill = (
        cached is not None
        and cached.status == "ok"
        and "AT GTFS" in (cached.detail or "")
        and "walk" not in (cached.detail or "").lower()
    )
    if cached is not None and not needs_walk_backfill:
        return cached.minutes, cached.detail or "", False
    if (
        commute_mode in {"transit", "walk"}
        and getattr(prop, "lat", None) is not None
        and getattr(prop, "lng", None) is not None
        and gtfs_db_path().exists()
    ):
        try:
            res = compute_commute_at_gtfs(prop, dest, commute_mode, gtfs_db_path(), geocode_cache_path())
            if res.status in {"ok", "no_route"}:
                db.merge(CommuteCache(cache_key=key, minutes=res.minutes, status=res.status, detail=res.detail))
                return res.minutes, res.detail or "", True
        except Exception:
            pass
    if cached is not None:
        return cached.minutes, cached.detail or "", False
    return None, "", False


def query_results(db, search_id, sort, only_new, include_rejected, max_rent, q, *, sort2: str = "") -> list[dict]:
    search = db.get(SavedSearch, search_id)
    criteria = clean_criteria(loads(search.criteria, {})) if search is not None else {}
    dest = (criteria.get("commute_destination") or "").strip()
    commute_mode = criteria.get("commute_mode") or "transit"
    settings = get_settings(db)
    crime_areas, crime_scope, _crime_meta = resolve_scoped_crime_areas(settings, criteria)
    favorites = {row.property_id: row.id for row in db.query(Favorite).all() if row.property_id}
    matches = db.query(SearchMatch).filter(SearchMatch.saved_search_id == search_id, SearchMatch.matched.is_(True)).all()
    needle = (q or "").strip().lower()
    rows = []
    cache_dirty = False
    for match in matches:
        if not stage2_visible(match.stage2_status, include_rejected=include_rejected):
            continue
        prop = db.get(Property, match.property_id)
        if prop is None or prop.delisted:
            continue
        listings = db.query(Listing).filter(Listing.property_id == prop.id).all()
        row = match_dict(match, property_dict(prop, listings), favorites.get(prop.id))
        row.update(score_suburb_in_scope(prop.suburb or "", crime_areas, crime_scope, db=db, prop=prop))
        if dest:
            mins, c_detail, wrote = _resolve_commute_minutes(db, prop, dest, commute_mode)
            if wrote:
                cache_dirty = True
            row["commute_minutes"] = mins
            row["commute_detail"] = c_detail
            row["commute_mode"] = commute_mode
            row["commute_destination"] = dest
            row["commute_maps_url"] = maps_directions_url(prop, dest, commute_mode)
        if only_new and not row["is_new"]:
            continue
        if max_rent is not None and row["rent_weekly"] is not None and row["rent_weekly"] > max_rent:
            continue
        if needle:
            blob = " ".join(
                [
                    row.get("address") or "",
                    row.get("suburb") or "",
                    row.get("title") or "",
                    row.get("description") or "",
                ]
            ).lower()
            if needle not in blob:
                continue
        rows.append(row)
    def _apply_sort(items: list[dict], mode: str) -> None:
        if mode == "rent_asc":
            items.sort(key=lambda item: item["rent_weekly"] if item["rent_weekly"] is not None else 10**9)
        elif mode == "rent_desc":
            items.sort(key=lambda item: item["rent_weekly"] or -1, reverse=True)
        elif mode == "beds":
            items.sort(key=lambda item: item["bedrooms"] or 0, reverse=True)
        elif mode == "suburb":
            items.sort(key=lambda item: (item.get("suburb") or "", item.get("address") or ""))
        elif mode == "safety":
            items.sort(key=lambda item: (item.get("crime_score") is not None, item.get("crime_score") or 0), reverse=True)
        elif mode == "commute":
            items.sort(key=lambda item: (item.get("commute_minutes") is None, item.get("commute_minutes") if item.get("commute_minutes") is not None else 10**9))
        elif mode == "listed":
            items.sort(key=lambda item: (item.get("listed_at") is not None, item.get("listed_at") or item.get("first_matched_at") or ""), reverse=True)
        elif mode == "newest":
            items.sort(key=lambda item: (item.get("first_matched_at") or "", item.get("id") or 0), reverse=True)
        else:
            items.sort(key=lambda item: (item.get("first_matched_at") or "", item.get("id") or 0))

    # Timsort is stable: apply secondary sort first, then primary sort so sort2 breaks ties.
    if sort2 and sort2 != sort:
        _apply_sort(rows, sort2)
    _apply_sort(rows, sort)
    if cache_dirty:
        try:
            db.commit()
        except Exception:
            db.rollback()
    return rows


def _flat_result(row: dict) -> dict:
    listings = row.get("listings") or []
    return {
        "address": row.get("address"),
        "suburb": row.get("suburb"),
        "city": row.get("city"),
        "rent_weekly": row.get("rent_weekly"),
        "bedrooms": row.get("bedrooms"),
        "bathrooms": row.get("bathrooms"),
        "parking": row.get("parking"),
        "property_type": row.get("property_type"),
        "sources": ", ".join(item.get("source_label") or item.get("source") or "" for item in listings),
        "acquisition": ", ".join(sorted({item.get("acquisition") or "" for item in listings})),
        "fixture": "yes" if row.get("fixture") else "no",
        "discrepancies": json.dumps(row.get("discrepancies") or [], ensure_ascii=False),
        "flood_risk": row.get("flood_risk"),
        "crime_level": row.get("crime_level"),
        "crime_detail": row.get("crime_detail"),
        "stage2_status": row.get("stage2_status"),
        "stage2_reason": row.get("stage2_reason"),
        "is_new": "yes" if row.get("is_new") else "no",
        "urls": " ".join(item.get("url") or "" for item in listings),
    }


def _enrich_favorite(db: Session, fav_dict: dict, search_id: int | None = None) -> dict:
    settings = get_settings(db)
    search = db.get(SavedSearch, search_id) if search_id else db.query(SavedSearch).order_by(SavedSearch.id.desc()).first()
    criteria = clean_criteria(loads(search.criteria, {})) if search is not None else {}
    dest = (criteria.get("commute_destination") or "").strip()
    commute_mode = criteria.get("commute_mode") or "transit"
    if not dest:
        for other in db.query(SavedSearch).order_by(SavedSearch.id.desc()).all():
            oc = clean_criteria(loads(other.criteria, {}))
            if (oc.get("commute_destination") or "").strip():
                dest = oc["commute_destination"].strip()
                commute_mode = oc.get("commute_mode") or "transit"
                criteria = oc
                break

    prop = db.get(Property, fav_dict.get("property_id")) if fav_dict.get("property_id") else None
    snap_prop = (fav_dict.get("snapshot") or {}).get("property") or {}
    target_obj = prop if prop is not None else snap_prop

    crime_areas, crime_scope, _ = resolve_scoped_crime_areas(settings, criteria)
    fav_dict.update(
        score_suburb_in_scope(
            fav_dict.get("suburb") or "",
            crime_areas,
            crime_scope,
            db=db,
            prop=target_obj,
        )
    )
    if prop is not None:
        fav_dict["flood_risk"] = prop.flood_risk
        fav_dict["flood_detail"] = prop.flood_detail
        fav_dict["delisted"] = bool(prop.delisted)
    else:
        fav_dict["flood_detail"] = snap_prop.get("flood_detail") or ""
        fav_dict["delisted"] = False

    if dest and target_obj:
        mins, c_detail, wrote = _resolve_commute_minutes(db, target_obj, dest, commute_mode)
        if wrote:
            try:
                db.commit()
            except Exception:
                db.rollback()
        fav_dict["commute_minutes"] = mins
        fav_dict["commute_detail"] = c_detail
        fav_dict["commute_mode"] = commute_mode
        fav_dict["commute_destination"] = dest
        fav_dict["commute_maps_url"] = maps_directions_url(target_obj, dest, commute_mode)
    return fav_dict


@router.get("/favorites")
def list_favorites(search_id: int | None = None, db: Session = Depends(get_db)):
    rows = db.query(Favorite).order_by(Favorite.id.desc()).all()
    return [_enrich_favorite(db, favorite_dict(row), search_id=search_id) for row in rows]


@router.post("/favorites")
def star(body: FavoriteBody, db: Session = Depends(get_db)):
    prop = db.get(Property, body.property_id)
    if prop is None:
        raise HTTPException(404, "Property not found")
    existing = db.query(Favorite).filter(Favorite.property_id == prop.id).one_or_none()
    if existing:
        return favorite_dict(existing)
    listings = db.query(Listing).filter(Listing.property_id == prop.id).all()
    payload = property_dict(prop, listings)
    snapshot = {
        "property": payload,
        "listings": payload["listings"],
        "starred_at": datetime.utcnow().isoformat() + "Z",
    }
    row = Favorite(property_id=prop.id, snapshot=json.dumps(snapshot), status="want_to_view", notes="")
    db.add(row)
    db.commit()
    db.refresh(row)
    return favorite_dict(row)


@router.put("/favorites/{favorite_id}")
def update_favorite(favorite_id: int, body: FavoritePatch, db: Session = Depends(get_db)):
    row = db.get(Favorite, favorite_id)
    if row is None:
        raise HTTPException(404, "Favourite not found")
    if body.notes is not None:
        row.notes = body.notes
    if body.status is not None:
        if body.status not in FAVORITE_STATUSES:
            raise HTTPException(400, "Unknown status")
        row.status = body.status
    row.updated_at = datetime.utcnow()
    db.commit()
    return favorite_dict(row)


@router.delete("/favorites/{favorite_id}")
def unstar(favorite_id: int, db: Session = Depends(get_db)):
    row = db.get(Favorite, favorite_id)
    if row is None:
        raise HTTPException(404, "Favourite not found")
    prop_id = row.property_id
    db.delete(row)
    db.flush()
    if prop_id is not None:
        prop = db.get(Property, prop_id)
        if prop is not None and prop.delisted:
            still_fav = db.query(Favorite.id).filter(Favorite.property_id == prop_id).first() is not None
            if not still_fav:
                db.query(SearchMatch).filter(SearchMatch.property_id == prop_id).delete()
                db.query(Listing).filter(Listing.property_id == prop_id).delete()
                db.delete(prop)
    db.commit()
    return {"ok": True}


@router.get("/favorites/export.xlsx")
def export_favorites(db: Session = Depends(get_db)):
    rows = []
    for favorite in db.query(Favorite).order_by(Favorite.id.asc()).all():
        item = favorite_dict(favorite)
        listings = item.get("listings") or []
        rows.append(
            {
                "address": item["address"],
                "suburb": item["suburb"],
                "rent_weekly": item["rent_weekly"],
                "bedrooms": item["bedrooms"],
                "bathrooms": item["bathrooms"],
                "parking": item["parking"],
                "property_type": item["property_type"],
                "status": item["status"],
                "notes": item["notes"],
                "sources": ", ".join(item.get("sources") or []),
                "urls": " ".join(entry.get("url") or "" for entry in listings),
                "crime_level": item.get("crime_level"),
                "crime_detail": item.get("crime_detail"),
                "starred_at": (item.get("snapshot") or {}).get("starred_at"),
            }
        )
    data = build_workbook(rows, FAVORITE_COLUMNS)
    return Response(
        content=data,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="kete-favourites.xlsx"'},
    )


@router.get("/chat")
def chat_log(search_id: int | None = None, db: Session = Depends(get_db)):
    return recent_messages(db, search_id=search_id)


@router.delete("/chat")
def clear_chat(search_id: int | None = None, db: Session = Depends(get_db)):
    delete_messages_for_search(db, search_id=search_id)
    db.commit()
    return {"ok": True}


@router.post("/chat")
def chat(body: ChatBody, db: Session = Depends(get_db)):
    message = (body.message or "").strip()
    if not message:
        raise HTTPException(400, "Message is empty")
    result = handle_chat(db, message, body.search_id, new_thread=body.new_thread)
    db.commit()
    return result
