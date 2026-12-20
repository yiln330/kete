from __future__ import annotations

import json
import re
from datetime import datetime

from app.criteria import (
    FAVORITE_STATUSES,
    clamp_hour,
    clamp_interval,
    clean_criteria,
    compute_next_run,
    is_auto_name,
    suggest_name,
)
from app.llm_router import AllProvidersFailed
from app.models import ChatMessage, Favorite, Listing, Property, SavedSearch, SearchMatch, SearchRun
from app.services.llm_service import complete_messages, ready_providers
from app.services.serialize import favorite_dict, loads, search_dict
from app.services.settings_store import get_settings

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "create_saved_search",
            "description": "Create a saved New Zealand rental search.",
            "parameters": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "budget_min_weekly": {"type": "number"},
                    "budget_max_weekly": {"type": "number"},
                    "areas": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "ONLY real NZ city or suburb names (e.g. ['Auckland'] or ['Ponsonby', 'Grey Lynn']). NEVER put exclusions or notes like 'Auckland (Outside CBD)' here.",
                    },
                    "excluded_areas": {
                        "type": "array",
                        "items": {"type": "string"},
                        "description": "ONLY set this if the user EXPLICITLY asks to exclude specific suburbs or areas (e.g. 'outside CBD', 'not Otara'). Leave empty [] otherwise — NEVER infer exclusions from 'safe area' or 'quiet'.",
                    },
                    "bedrooms_min": {"type": "integer"},
                    "bedrooms_max": {"type": "integer"},
                    "bathrooms_min": {"type": "integer"},
                    "parking_min": {
                        "type": "integer",
                        "description": "Only set >=1 if dedicated private/off-street parking is strictly required. Leave unset if street parking is acceptable.",
                    },
                    "property_types": {"type": "array", "items": {"type": "string"}},
                    "flood_risk_preference": {
                        "type": "string",
                        "enum": ["any", "avoid_high", "avoid_medium_and_high"],
                    },
                    "safety_min_score": {
                        "type": ["integer", "null"],
                        "minimum": 1,
                        "maximum": 5,
                        "description": "Minimum official NZ Police Safety Score (1 to 5, where 5 is safest). Only set if the user specifies a score threshold (e.g. 3 or 4).",
                    },
                    "subjective_notes": {
                        "type": "string",
                        "description": "ALL extra/nuanced/exclusion rules that rental websites do not natively filter (e.g. 'Outside Auckland CBD / City Centre', 'Private or street parking OK', 'quiet', 'good natural light', 'pet friendly').",
                    },
                    "commute_destination": {"type": "string", "description": "Destination address for commute filtering, e.g. '87 Albert Street, Auckland'"},
                    "commute_mode": {"type": "string", "enum": ["transit", "drive", "walk"]},
                    "commute_max_minutes": {"type": "integer", "description": "Maximum commute duration in minutes"},
                    "interval_minutes": {"type": "integer"},
                    "preferred_hour": {"type": "integer"},
                    "email_alerts": {"type": "boolean"},
                },
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "update_saved_search",
            "description": "Change an existing saved search. Only include fields that should change.",
            "parameters": {
                "type": "object",
                "properties": {
                    "search_id": {"type": "integer"},
                    "name": {"type": "string"},
                    "budget_max_weekly": {"type": "number"},
                    "budget_min_weekly": {"type": "number"},
                    "areas": {"type": "array", "items": {"type": "string"}},
                    "excluded_areas": {"type": "array", "items": {"type": "string"}},
                    "bedrooms_min": {"type": "integer"},
                    "bedrooms_max": {"type": "integer"},
                    "bathrooms_min": {"type": "integer"},
                    "parking_min": {"type": "integer"},
                    "property_types": {"type": "array", "items": {"type": "string"}},
                    "flood_risk_preference": {"type": "string"},
                    "safety_min_score": {"type": ["integer", "null"], "minimum": 1, "maximum": 5},
                    "subjective_notes": {"type": "string"},
                    "commute_destination": {"type": "string"},
                    "commute_mode": {"type": "string", "enum": ["transit", "drive", "walk"]},
                    "commute_max_minutes": {"type": "integer"},
                    "interval_minutes": {"type": "integer"},
                    "preferred_hour": {"type": "integer"},
                    "email_alerts": {"type": "boolean"},
                },
                "required": ["search_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "pause_saved_search",
            "description": "Pause scheduled fetches for a saved search.",
            "parameters": {
                "type": "object",
                "properties": {"search_id": {"type": "integer"}},
                "required": ["search_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "resume_saved_search",
            "description": "Resume a paused saved search.",
            "parameters": {
                "type": "object",
                "properties": {"search_id": {"type": "integer"}},
                "required": ["search_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_saved_search",
            "description": "Delete a saved search and its matches. Does not delete favourites.",
            "parameters": {
                "type": "object",
                "properties": {"search_id": {"type": "integer"}},
                "required": ["search_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_results",
            "description": "List current matches for a saved search so you can answer questions about them.",
            "parameters": {
                "type": "object",
                "properties": {"search_id": {"type": "integer"}},
                "required": ["search_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "list_favorites",
            "description": "List starred listings, including notes and status, from their saved snapshots.",
            "parameters": {"type": "object", "properties": {}},
        },
    },
]

_CN_DIGIT = {"一": 1, "二": 2, "兩": 2, "两": 2, "三": 3, "四": 4, "五": 5, "六": 6, "七": 7, "八": 8, "九": 9}
_PLACES = [
    "grey lynn",
    "freemans bay",
    "herne bay",
    "mount eden",
    "mt eden",
    "new lynn",
    "north shore",
    "palmerston north",
    "ponsonby",
    "kingsland",
    "westmere",
    "sandringham",
    "newmarket",
    "parnell",
    "remuera",
    "takapuna",
    "devonport",
    "birkenhead",
    "auckland",
    "wellington",
    "christchurch",
    "queenstown",
    "dunedin",
    "hamilton",
    "tauranga",
    "nelson",
    "napier",
    "epsom",
    "howick",
    "botany",
    "albany",
    "henderson",
    "kelburn",
    "thorndon",
    "te aro",
    "cbd",
]
_CN_PLACES = {
    "北岸": "North Shore",
    "奧克蘭": "Auckland",
    "奥克兰": "Auckland",
    "威靈頓": "Wellington",
    "基督城": "Christchurch",
    "皇后鎮": "Queenstown",
    "漢密爾頓": "Hamilton",
    "陶朗加": "Tauranga",
    "但尼丁": "Dunedin",
    "龐森比": "Ponsonby",
}


def execute_tool(db, name: str, args: dict) -> dict:
    args = args or {}
    try:
        if name == "create_saved_search":
            return {"ok": True, "search": _create_search(db, args)}
        if name == "update_saved_search":
            return {"ok": True, "search": _update_search(db, args)}
        if name == "pause_saved_search":
            return {"ok": True, "search": _set_paused(db, int(args["search_id"]), True)}
        if name == "resume_saved_search":
            return {"ok": True, "search": _set_paused(db, int(args["search_id"]), False)}
        if name == "delete_saved_search":
            _delete_search(db, int(args["search_id"]))
            return {"ok": True, "deleted": int(args["search_id"])}
        if name == "list_results":
            return {"ok": True, "results": _list_results(db, int(args["search_id"]))}
        if name == "list_favorites":
            return {"ok": True, "favorites": [_compact_favorite(favorite_dict(row)) for row in db.query(Favorite).all()]}
    except (LookupError, ValueError, KeyError) as exc:
        return {"ok": False, "error": str(exc)}
    return {"ok": False, "error": f"unknown tool {name}"}


_VAGUE_DESTINATIONS = {
    "auckland",
    "wellington",
    "christchurch",
    "hamilton",
    "tauranga",
    "dunedin",
    "queenstown",
    "nelson",
    "napier",
    "new zealand",
    "nz",
    "奧克蘭",
    "威靈頓",
    "基督城",
    "漢密爾頓",
    "紐西蘭",
    "オークランド",
    "ウェリントン",
    "ニュージーランド",
}


def _validate_commute_args(args: dict, current: dict | None = None) -> None:
    if "commute_destination" not in args and "commute_max_minutes" not in args:
        return
    base = current or {}
    dest = str(args.get("commute_destination", base.get("commute_destination", "")) or "").strip()
    mins = args.get("commute_max_minutes", base.get("commute_max_minutes"))
    if not dest and not mins:
        return
    norm = re.sub(r",?\s*(new zealand|nz)$", "", dest, flags=re.I).strip().lower()
    if not norm or norm in _VAGUE_DESTINATIONS:
        raise ValueError(
            "commute_destination is missing or too vague (cannot use a whole city like 'Auckland'). "
            "Ask the user for their specific workplace/street address or landmark AND whether they commute by public transit, driving, or walking."
        )


def _create_search(db, args: dict) -> dict:
    _validate_commute_args(args)
    criteria = clean_criteria(args)
    name = suggest_name(criteria)
    now = datetime.utcnow()
    interval = clamp_interval(args.get("interval_minutes") or 1440)
    hour = clamp_hour(args.get("preferred_hour")) if "preferred_hour" in args else None
    row = SavedSearch(
        name=name[:200],
        criteria=json.dumps(criteria),
        interval_minutes=interval,
        preferred_hour=hour,
        paused=False,
        email_alerts=bool(args.get("email_alerts", True)),
        created_at=now,
        next_run_at=compute_next_run(interval, hour, now),
    )
    db.add(row)
    db.flush()
    return search_dict(row)


def _update_search(db, args: dict) -> dict:
    row = db.get(SavedSearch, int(args["search_id"]))
    if row is None:
        raise LookupError("saved search not found")
    current = loads(row.criteria, {})
    _validate_commute_args(args, current)
    criteria_keys = {
        "budget_min_weekly",
        "budget_max_weekly",
        "areas",
        "excluded_areas",
        "bedrooms_min",
        "bedrooms_max",
        "bathrooms_min",
        "parking_min",
        "property_types",
        "flood_risk_preference",
        "safety_min_score",
        "subjective_notes",
        "commute_destination",
        "commute_mode",
        "commute_max_minutes",
    }
    patch = {key: args[key] for key in criteria_keys if key in args}
    if patch:
        new_criteria = clean_criteria(patch, base=current)
        row.criteria = json.dumps(new_criteria)
        from app.services.pipeline import prune_stale_matches

        prune_stale_matches(db, row)
        if not args.get("name"):
            row.name = suggest_name(new_criteria)
    if args.get("name"):
        row.name = str(args["name"])[:200]
    if "interval_minutes" in args and args["interval_minutes"] is not None:
        row.interval_minutes = clamp_interval(args["interval_minutes"])
    if "preferred_hour" in args:
        row.preferred_hour = clamp_hour(args.get("preferred_hour"))
    if "email_alerts" in args and args["email_alerts"] is not None:
        row.email_alerts = bool(args["email_alerts"])
    row.next_run_at = compute_next_run(row.interval_minutes, row.preferred_hour, datetime.utcnow())
    db.flush()
    return search_dict(row)


def _set_paused(db, search_id: int, paused: bool) -> dict:
    row = db.get(SavedSearch, search_id)
    if row is None:
        raise LookupError("saved search not found")
    row.paused = paused
    if not paused:
        row.next_run_at = compute_next_run(row.interval_minutes, row.preferred_hour, datetime.utcnow())
    db.flush()
    return search_dict(row)


def _delete_search(db, search_id: int) -> None:
    row = db.get(SavedSearch, search_id)
    if row is None:
        raise LookupError("saved search not found")
    db.query(SearchMatch).filter(SearchMatch.saved_search_id == search_id).delete()
    db.query(SearchRun).filter(SearchRun.saved_search_id == search_id).delete()
    db.delete(row)
    db.flush()


def _list_results(db, search_id: int) -> list[dict]:
    if db.get(SavedSearch, search_id) is None:
        raise LookupError("saved search not found")
    rows = []
    matches = db.query(SearchMatch).filter(SearchMatch.saved_search_id == search_id, SearchMatch.matched.is_(True)).all()
    for match in matches:
        prop = db.get(Property, match.property_id)
        if prop is None:
            continue
        rows.append(
            {
                "property_id": prop.id,
                "address": prop.address_display,
                "suburb": prop.suburb,
                "rent_weekly": prop.rent_weekly,
                "bedrooms": prop.bedrooms,
                "bathrooms": prop.bathrooms,
                "parking": prop.parking,
                "property_type": prop.property_type,
                "is_new": not match.seen,
                "stage2_status": match.stage2_status,
                "stage2_reason": match.stage2_reason,
                "flood_risk": prop.flood_risk,
                "discrepancies": loads(prop.discrepancies, []),
            }
        )
    return rows


def _compact_favorite(row: dict) -> dict:
    return {
        "id": row["id"],
        "address": row["address"],
        "rent_weekly": row["rent_weekly"],
        "bedrooms": row["bedrooms"],
        "status": row["status"],
        "notes": row["notes"],
        "sources": row["sources"],
    }


def _is_ja(text: str) -> bool:
    return bool(re.search(r"[\u3040-\u30ff]", text or ""))


def _is_zh(text: str) -> bool:
    if _is_ja(text):
        return False
    return bool(re.search(r"[\u4e00-\u9fff]", text or ""))


def _digit(token: str) -> int | None:
    if token.isdigit():
        return int(token)
    return _CN_DIGIT.get(token)


def interpret_offline(
    text: str,
    searches: list[dict],
    favorites: list[dict] | None = None,
    active_search_id: int | None = None,
) -> dict:
    """Rule-based stand-in used when no model key is configured or every model fails."""
    raw = (text or "").strip()
    lowered = raw.lower()
    zh = _is_zh(raw)
    favorites = favorites or []
    target = _match_search(raw, searches)
    active_item = next((s for s in searches if s["id"] == active_search_id), None) if active_search_id else None

    if re.search(r"\b(delete|remove)\b|刪除|移除", raw, re.I):
        if target is None:
            return {"reply": _ask_which(zh, "delete"), "actions": []}
        return {
            "reply": f"已刪除「{target['name']}」。" if zh else f"Deleted “{target['name']}”.",
            "actions": [{"tool": "delete_saved_search", "arguments": {"search_id": target["id"]}}],
            "active_search_id": None,
        }
    if re.search(r"\bresume\b|恢復|继续|繼續", raw, re.I):
        if target is None:
            return {"reply": _ask_which(zh, "resume"), "actions": []}
        return {
            "reply": f"已恢復「{target['name']}」。" if zh else f"Resumed “{target['name']}”.",
            "actions": [{"tool": "resume_saved_search", "arguments": {"search_id": target["id"]}}],
            "active_search_id": target["id"],
        }
    if re.search(r"\bpause\b|暫停|先停", raw, re.I):
        if target is None:
            return {"reply": _ask_which(zh, "pause"), "actions": []}
        return {
            "reply": f"已暫停「{target['name']}」。" if zh else f"Paused “{target['name']}”.",
            "actions": [{"tool": "pause_saved_search", "arguments": {"search_id": target["id"]}}],
            "active_search_id": target["id"],
        }

    if _is_favorite_question(raw):
        return {"reply": _answer_favorites(favorites, zh), "actions": []}
    if re.search(r"how many|幾筆|几笔|多少", raw, re.I) and target:
        return {
            "reply": (
                f"「{target['name']}」目前標成新刊登的有 {target.get('new_count', 0)} 筆。打開結果頁可看全部。"
                if zh
                else f"“{target['name']}” has {target.get('new_count', 0)} unseen match(es). Open the results to see the full list."
            ),
            "actions": [],
            "active_search_id": target["id"],
        }

    criteria, schedule = _extract(raw)
    looks_like_search = bool(
        criteria.get("areas")
        or criteria.get("budget_max_weekly")
        or criteria.get("bedrooms_min") is not None
        or criteria.get("bathrooms_min") is not None
        or criteria.get("parking_min") is not None
        or criteria.get("property_types")
        or criteria.get("flood_risk_preference")
        or criteria.get("subjective_notes")
        or criteria.get("commute_destination")
        or criteria.get("commute_max_minutes") is not None
    )
    existing = active_item or target or (searches[-1] if searches else None)
    if existing and (looks_like_search or schedule):
        patch = {k: v for k, v in criteria.items() if _present(raw, k, v)}
        args = {"search_id": existing["id"], **patch, **schedule}
        if re.search(r"don't email|do not email|no email|不要信|不用提醒|別寄", raw, re.I):
            args["email_alerts"] = False
        elif re.search(r"email|提醒|寄信|信我", raw, re.I):
            args["email_alerts"] = True
        merged_criteria = clean_criteria(patch, base=existing.get("criteria") or {})
        args["name"] = suggest_name(merged_criteria)
        reply = (
            f"已更新你的找房條件（{args['name']}）。你可以在右側面板點擊「立即找房（Search now）」開始抓取最新房源，抓完後點「查看結果（View results）」瀏覽。"
            if zh
            else f"Updated your search criteria ({args['name']}). Click “Search now” on the right panel to fetch listings, and “View results” to browse matches."
        )
        return {
            "reply": reply,
            "actions": [{"tool": "update_saved_search", "arguments": args}],
            "active_search_id": existing["id"],
        }
    if looks_like_search:
        args = {**criteria, **schedule}
        if re.search(r"don't email|do not email|no email|不要信|不用提醒|別寄", raw, re.I):
            args["email_alerts"] = False
        else:
            args["email_alerts"] = True
        name = suggest_name(clean_criteria(args))
        args["name"] = name
        reply = (
            f"已幫你設定好找房條件（{name}）。你可以在右側面板點擊「立即找房（Search now）」抓取 Trade Me 與 realestate.co.nz，再點「查看結果（View results）」看房源。"
            if zh
            else f"Your search criteria are set ({name}). Click “Search now” on the right panel to fetch Trade Me and realestate.co.nz, then click “View results” to browse matches."
        )
        return {"reply": reply, "actions": [{"tool": "create_saved_search", "arguments": args}], "active_search_id": None}
    help_en = (
        "Tell me what kind of rental you're looking for — suburbs, weekly budget, bedrooms, or things like quiet streets and natural light. "
        "For example: “2 bedrooms in Ponsonby and Grey Lynn under $750 a week.”"
    )
    help_zh = "直接跟我聊聊你想找什麼樣的房子（區域、每週預算、房數、採光安靜等），我會直接幫你設定好。例如：「兩房，Ponsonby 或 Grey Lynn，每週 750 以內，要安靜採光」。"
    help_ja = "ご希望の条件（エリア、週あたりの家賃上限、部屋数、通勤先など）を教えてください。例：「Mt Wellington で 2ベッドルーム、週 $600 以内」。※AI を利用するには Settings で API キーを設定してください。"
    if _is_ja(raw):
        return {"reply": help_ja, "actions": []}
    return {"reply": help_zh if zh else help_en, "actions": []}


def _present(raw: str, key: str, value) -> bool:
    if value in (None, "", [], "any"):
        return False
    if key == "subjective_notes":
        return bool(value)
    if key == "areas":
        return bool(value)
    return True


def _ask_which(zh: bool, verb: str) -> str:
    if zh:
        return "我找到不只一組，或對不上名稱。請說出搜尋的名字。"
    return f"Which saved search should I {verb}? Use its name."


def _match_search(text: str, searches: list[dict]) -> dict | None:
    lowered = text.lower()
    ranked = []
    for search in searches:
        name = (search.get("name") or "").lower()
        areas = " ".join(search.get("criteria", {}).get("areas") or []).lower()
        score = 0
        if name and name in lowered:
            score += len(name) + 10
        for area in search.get("criteria", {}).get("areas") or []:
            if area.lower() in lowered:
                score += len(area)
        if score == 0 and areas and any(part in lowered for part in areas.split()):
            score += 1
        if score:
            ranked.append((score, search))
    if not ranked:
        if len(searches) == 1:
            return searches[0]
        return None
    ranked.sort(key=lambda item: item[0], reverse=True)
    if len(ranked) > 1 and ranked[0][0] == ranked[1][0]:
        return None
    return ranked[0][1]


def _extract(text: str) -> tuple[dict, dict]:
    criteria: dict = {}
    areas = []
    lowered = text.lower()
    for phrase in sorted(_PLACES, key=len, reverse=True):
        if phrase in lowered and phrase not in [item.lower() for item in areas]:
            label = "Mount Eden" if phrase in {"mt eden", "mount eden"} else phrase.title()
            if phrase == "cbd":
                label = "CBD"
            if phrase == "te aro":
                label = "Te Aro"
            areas.append(label)
            lowered = lowered.replace(phrase, " ")
    for token, label in _CN_PLACES.items():
        if token in text and label not in areas:
            areas.append(label)
    if areas:
        criteria["areas"] = areas

    budget = re.search(r"(?:under|below|up to|max(?:imum)?|預算|以内|以內|以下)\s*\$?\s*([\d,]{2,6})", text, re.I)
    if not budget:
        budget = re.search(r"(?:每週|每周)\s*([\d,]{2,6})", text)
    if not budget:
        budget = re.search(r"([\d,]{2,6})\s*(?:per week|a week|pw|/week|以內|以下)", text, re.I)
    if not budget:
        budget = re.search(r"\$\s*([\d,]{2,6})", text)
    if budget:
        criteria["budget_max_weekly"] = float(budget.group(1).replace(",", ""))

    beds = re.search(r"(\d+)\s*(?:bed(?:room)?s?|br)\b", text, re.I)
    if not beds:
        beds = re.search(r"([一二兩三四五六七八九\d])\s*房", text)
    if beds:
        value = _digit(beds.group(1))
        if value is not None:
            criteria["bedrooms_min"] = value
    baths = re.search(r"(\d+)\s*bath", text, re.I)
    if not baths:
        baths = re.search(r"([一二兩三四五六七八九\d])\s*衛", text)
    if baths:
        value = _digit(baths.group(1))
        if value is not None:
            criteria["bathrooms_min"] = value
    if re.search(r"車位|车位|car\s*park|parking", text, re.I):
        park = re.search(r"(\d+)\s*(?:car\s*parks?|parks?|車位|车位)", text, re.I)
        criteria["parking_min"] = int(park.group(1)) if park else 1

    types = []
    if re.search(r"apartment|公寓", text, re.I):
        types.append("apartment")
    if re.search(r"\bhouse\b|獨立屋|透天|别墅|別墅", text, re.I):
        types.append("house")
    if re.search(r"townhouse|連棟|联排", text, re.I):
        types.append("townhouse")
    if re.search(r"\bunit\b|單位", text, re.I):
        types.append("unit")
    if types:
        criteria["property_types"] = types
    if re.search(r"avoid medium|中高|中或高", text, re.I):
        criteria["flood_risk_preference"] = "avoid_medium_and_high"
    elif re.search(r"avoid flood|不要淹|避開淹|避开淹|no flood", text, re.I):
        criteria["flood_risk_preference"] = "avoid_high"

    subjective = []
    if re.search(r"quiet|安靜|安静|不吵", text, re.I):
        subjective.append("quiet")
    if re.search(r"natural light|sunny|bright|採光|采光|光線|光线", text, re.I):
        subjective.append("good natural light")
    if subjective:
        criteria["subjective_notes"] = ", ".join(subjective)

    commute_mins = re.search(r"(\d{1,3})\s*(?:分鐘|分钟|mins?|minutes?)\s*(?:內|内|以內|以内|到達|到达|or less)?", text, re.I)
    if commute_mins and re.search(r"公車|公车|巴士|火車|火车|捷運|大眾運輸|大众运输|通勤|開車|开车|走路|步行|bus|train|transit|commute|driv(?:e|ing)|walk(?:ing)?", text, re.I):
        criteria["commute_max_minutes"] = int(commute_mins.group(1))
        if re.search(r"開車|开车|driv(?:e|ing)|car\b", text, re.I) and not re.search(r"公車|公车|巴士|火車|大眾運輸|bus|train|transit", text, re.I):
            criteria["commute_mode"] = "drive"
        elif re.search(r"走路|步行|walk(?:ing)?", text, re.I) and not re.search(r"公車|公车|巴士|火車|大眾運輸|bus|train|transit", text, re.I):
            criteria["commute_mode"] = "walk"
        else:
            criteria["commute_mode"] = "transit"
    addr_match = re.search(
        r"(?<![A-Za-z0-9])(\d+[A-Za-z]?\s+[A-Za-z][A-Za-z\s'\-]{1,40}?\s+(?:Street|St|Road|Rd|Avenue|Ave|Drive|Dr|Place|Pl|Crescent|Cres|Terrace|Tce|Lane|Ln|Way|Quay|Parade|Boulevard|Blvd)(?:[,\s]+(?:Auckland(?:\s+Central|\s+CBD)?|Wellington|Christchurch|Hamilton|Tauranga|Dunedin))?)(?![A-Za-z0-9])",
        text,
        re.I,
    )
    if addr_match:
        dest = addr_match.group(1).strip().rstrip(",.")
        if "auckland" not in dest.lower() and re.search(r"奧克蘭|奥克兰|auckland", text, re.I):
            dest = f"{dest}, Auckland"
        criteria["commute_destination"] = dest

    schedule: dict = {}
    if re.search(r"each morning|every morning|每天早上|每日早上|早上提醒", text, re.I):
        schedule["interval_minutes"] = 1440
        schedule["preferred_hour"] = 7
    elif re.search(r"\bdaily\b|each day|每天|每日", text, re.I):
        schedule["interval_minutes"] = 1440
    elif re.search(r"hourly|每小時|每小时", text, re.I):
        schedule["interval_minutes"] = 60
    else:
        hours = re.search(r"every\s+(\d+)\s+hours?", text, re.I)
        if hours:
            schedule["interval_minutes"] = int(hours.group(1)) * 60
        elif re.search(r"weekly email|每週提醒|每周提醒|每週信", text, re.I):
            schedule["interval_minutes"] = 10080
    return criteria, schedule


def _is_favorite_question(text: str) -> bool:
    return bool(re.search(r"favou?rite|收藏|加星|星號|星标", text, re.I)) and bool(
        re.search(r"cheap|划算|便宜|which|哪|compare|比較|比较|note|備註|备注", text, re.I)
    )


def _answer_favorites(favorites: list[dict], zh: bool) -> str:
    if not favorites:
        return "收藏還是空的。" if zh else "You have not starred anything yet."
    priced = [row for row in favorites if row.get("rent_weekly") is not None]
    if not priced:
        return "收藏裡還沒有租金可比較。" if zh else "None of the favourites have a weekly rent to compare."
    cheapest = min(priced, key=lambda row: float(row["rent_weekly"]))
    if zh:
        return (
            f"以每週租金來看，「{cheapest['address']}」最便宜，"
            f"${float(cheapest['rent_weekly']):g}/週，狀態是 {cheapest.get('status') or 'want_to_view'}。"
        )
    return (
        f"By weekly rent, {cheapest['address']} is the lowest at "
        f"${float(cheapest['rent_weekly']):g}/week (status: {cheapest.get('status') or 'want_to_view'})."
    )


class ChatBodyHelper:
    pass


def _msg_search_id(row: ChatMessage) -> int | None:
    meta = loads(row.meta, {})
    val = meta.get("search_id")
    return int(val) if val is not None else None


def handle_chat(db, text: str, active_search_id: int | None = None, *, new_thread: bool = False) -> dict:
    settings = get_settings(db)
    searches = _search_briefs(db)
    favorites = [favorite_dict(row) for row in db.query(Favorite).all()]
    providers = ready_providers(settings.get("llm_chain") or [])
    mode = "error"
    provider = None
    tool_trace = []
    active = None if new_thread else active_search_id

    user_msg = ChatMessage(role="user", content=text, meta=json.dumps({"search_id": active}))
    db.add(user_msg)
    db.flush()

    scoped_searches = (
        []
        if new_thread
        else ([s for s in searches if s["id"] == active] if active else searches)
    )
    if providers:
        try:
            reply, provider, tool_trace, active = _llm_chat(db, settings, text, scoped_searches, active, new_thread=new_thread)
            mode = "llm"
        except AllProvidersFailed:
            reply = (
                "Could not reach the configured AI models (all enabled providers failed or hit rate limits). "
                "Please check your API keys and network connection in Settings, then try again."
            )
        except Exception as exc:
            reply = f"AI model error: {exc}\n\nPlease check your API keys and network connection in Settings."
    else:
        reply = (
            "No AI model API key is configured yet. "
            "Please open Settings and add a free API key (e.g. Gemini, OpenRouter, or Groq) to start chatting."
        )

    # Tag the user message with the resolved thread search_id (important when a new thread just created a search)
    if active is not None:
        user_msg.meta = json.dumps({"search_id": active})
    db.add(
        ChatMessage(
            role="assistant",
            content=reply,
            meta=json.dumps({"mode": mode, "provider": provider, "tools": tool_trace, "search_id": active}),
        )
    )
    db.flush()
    return {
        "reply": reply,
        "mode": mode,
        "provider": provider,
        "tool_calls": tool_trace,
        "active_search_id": active,
        "searches": _search_briefs(db),
    }


def _run_offline(db, offline: dict, active):
    trace = []
    for action in offline.get("actions") or []:
        result = execute_tool(db, action["tool"], action.get("arguments") or {})
        trace.append({"name": action["tool"], "arguments": action.get("arguments") or {}, "result": result})
        search = result.get("search")
        if search and search.get("id"):
            active = search["id"]
        if action["tool"] == "delete_saved_search" and result.get("ok"):
            active = None
    if offline.get("active_search_id"):
        active = offline["active_search_id"]
    return offline.get("reply") or "", trace, active


def _search_briefs(db) -> list[dict]:
    rows = []
    for search in db.query(SavedSearch).order_by(SavedSearch.id.asc()).all():
        new_count = (
            db.query(SearchMatch)
            .filter(
                SearchMatch.saved_search_id == search.id,
                SearchMatch.matched.is_(True),
                SearchMatch.seen.is_(False),
                SearchMatch.stage2_status != "fail",
            )
            .count()
        )
        payload = search_dict(search, new_count=new_count)
        rows.append(payload)
    return rows


def _llm_chat(db, settings, text, searches, active, *, new_thread: bool = False):
    catalog = [
        {
            "id": item["id"],
            "name": item["name"],
            "paused": item["paused"],
            "has_been_run": bool(item.get("last_run_at")),
            "criteria": item["criteria"],
        }
        for item in searches
    ]
    system = (
        "You are Kete, a friendly personal rental advisor helping the user find and compare New Zealand rentals on their own computer. "
        "ALWAYS reply strictly in the single language of the user's LATEST message (e.g. pure Traditional Chinese, English, Japanese, or Korean) — NEVER mix languages from earlier messages in the thread. "
        "Keep replies concise and natural (2-3 short sentences). "
        "Discuss their needs naturally, ask clarifying questions when helpful, and maintain ONE rental search rule-set for THIS chat thread. "
        "If THIS chat thread already has a search profile below, ALWAYS use update_saved_search to refine or change it in place. "
        "If THIS chat thread has no search profile yet (empty list below), call create_saved_search once the user states what they want. "
        "Put ONLY standard website-filterable facts into structured fields: budget, real NZ city/suburb names in areas, bedrooms, bathrooms, strict private parking_min, property_types, flood_risk_preference, and commute_destination/commute_mode/commute_max_minutes. "
        "CRITICAL: `areas` must ONLY contain real NZ place names (like 'Auckland' or 'Ponsonby') — NEVER qualifiers like 'Auckland (Outside CBD)'. "
        "ONLY populate `excluded_areas` when the user EXPLICITLY asks to exclude specific areas (e.g. 'outside CBD' or 'not Otara'); NEVER infer or invent `excluded_areas`, `bedrooms_min`, or `bathrooms_min` from general phrases like 'safe area'. "
        "SAFETY SCORE: Kete has an official 1–5 NZ Police Safety Score (5 = safest). If the user asks for a 'safe area' / '治安好的地方' without giving a score number, do NOT put 'safe area' into `subjective_notes` and do NOT exclude any areas — leave `safety_min_score` unset (null) for now and ask in your reply whether they want to set a minimum Safety Score (e.g. 3/5 or 4/5+) or view all listings and sort by Safety Score themselves. If they specify a number (e.g. '4分以上' / '4/5+'), set `safety_min_score` to that integer (1–5). "
        "If the user says street parking is acceptable alongside private parking, do NOT set parking_min (set it to null) because websites often list street-only homes as 0 parking. "
        "Put ONLY extra/subjective rules that are NOT already covered by structured fields (e.g. flexible parking, pets, furnishing, quiet streets, good natural light) into `subjective_notes`. "
        "NEVER repeat structured fields (like weekly budget, commute minutes, bedrooms, or parking_min) inside `subjective_notes`. "
        "COMMUTE CLARIFICATION: If the user mentions commute time without giving a specific destination address/landmark (e.g. a street address, suburb, or campus) OR without saying how they commute (public transit, driving, or walking), ALWAYS ask them for the exact destination and transport mode instead of guessing a vague city name like 'Auckland'. "
        "WALKING vs TRANSIT: If this thread already has a `transit` commute (or the user mentions both public transit and a walking limit like 'max 10 min walk' / '步行10分鐘內'), DO NOT overwrite `commute_mode` to `walk` or replace `commute_max_minutes` — keep `commute_mode='transit'` and the total transit cap, add the walking-portion limit (e.g. 'Walking portion max 10 min') into `subjective_notes` (Stage 2 AI sees each listing's estimated walking minutes), and briefly ask in your reply to confirm whether they meant max walking as part of transit (set now) or walking the entire trip without transit. Only set `commute_mode='walk'` directly when the user clearly wants to walk all the way. "
        "When calling `update_saved_search` to change any structured field (e.g. raising budget from $500 to $600), ALWAYS also pass an updated `subjective_notes` with any stale/contradictory text removed so Stage 2 AI never rejects listings using an outdated rule. "
        "Money is weekly NZD. Do not invent listings; call list_results or list_favorites to answer questions about them. "
        "IMPORTANT: Creating or updating criteria does NOT automatically start scraping. NEVER tell the user that you are currently searching or fetching listings for them. "
        "ONLY mention the right-panel buttons when you actually called create_saved_search or update_saved_search in this turn (never mention them during general Q&A). "
        "Check `has_been_run` in the search profile below: if `has_been_run` is false (never searched yet), ONLY mention 'Search now' — NEVER tell them to click 'Re-filter saved' before they have ever run a search! "
        "Only when `has_been_run` is true AND you called update_saved_search, mention they can click 'Re-filter saved' (or 'Search now') on the right. "
        "When you call create_saved_search: briefly confirm the saved criteria, mention 'Search now' once, and optionally add ONE short sentence asking if they have preferences for key unspecified fields (e.g. bedrooms, parking, or flood risk). "
        "When you call update_saved_search: briefly confirm what changed without repeatedly asking about bedrooms/flood risk unless there is a genuine ambiguity (like missing commute destination/mode or walking vs transit). "
        f"This chat thread's search profile: {json.dumps(catalog, ensure_ascii=False)}"
    )
    if new_thread:
        prior = []
    else:
        all_rows = (
            db.query(ChatMessage)
            .filter(ChatMessage.role.in_(["user", "assistant"]))
            .order_by(ChatMessage.id.desc())
            .limit(80)
            .all()
        )
        all_rows.reverse()
        if active is not None:
            filtered = [r for r in all_rows if _msg_search_id(r) == active]
        else:
            filtered = all_rows
        # The current user message was just added to DB; avoid duplicating it.
        prior = (filtered[:-1] if filtered and filtered[-1].role == "user" and filtered[-1].content == text else filtered)[-12:]
    messages = [{"role": "system", "content": system}]
    for item in prior:
        messages.append({"role": item.role, "content": item.content})
    messages.append({"role": "user", "content": text})
    provider = None
    trace = []
    reply = ""
    for _ in range(4):
        result = complete_messages(db, settings, messages, purpose="chat", tools=TOOLS)
        provider = result["provider"]
        reply = result["content"]
        if not result["tool_calls"]:
            break
        messages.append(_assistant_tool_message(reply, result["tool_calls"]))
        for tool in result["tool_calls"]:
            try:
                args = json.loads(tool["arguments"] or "{}")
            except json.JSONDecodeError:
                args = {}
            output = execute_tool(db, tool["name"], args)
            trace.append({"name": tool["name"], "arguments": args, "result": output})
            search = output.get("search") or {}
            if search.get("id"):
                active = search["id"]
            if tool["name"] == "delete_saved_search" and output.get("ok"):
                active = None
            messages.append(
                {
                    "role": "tool",
                    "tool_call_id": tool["id"],
                    "content": json.dumps(output, ensure_ascii=False, default=str),
                }
            )
    if not reply:
        reply = "Done. The conditions panel shows the saved search." if not _is_zh(text) else "好了，條件面板會顯示這組搜尋。"
    return reply, provider, trace, active


def _assistant_tool_message(content: str, tool_calls: list[dict]) -> dict:
    return {
        "role": "assistant",
        "content": content or "",
        "tool_calls": [
            {
                "id": tool["id"],
                "type": "function",
                "function": {
                    "name": tool["name"],
                    "arguments": tool["arguments"] if isinstance(tool["arguments"], str) else json.dumps(tool["arguments"]),
                },
            }
            for tool in tool_calls
        ],
    }


def recent_messages(db, limit: int = 40, search_id: int | None = None) -> list[dict]:
    rows = db.query(ChatMessage).order_by(ChatMessage.id.desc()).limit(200).all()
    rows.reverse()
    if search_id is not None:
        # Only attach legacy untagged messages (search_id is None) to the oldest search, never to a newly created chat.
        oldest = db.query(SavedSearch).order_by(SavedSearch.id.asc()).first()
        is_oldest = oldest is not None and oldest.id == search_id
        rows = [
            row
            for row in rows
            if _msg_search_id(row) == search_id or (is_oldest and _msg_search_id(row) is None)
        ]
    rows = rows[-limit:]
    return [
        {
            "id": row.id,
            "role": row.role,
            "content": row.content,
            "search_id": _msg_search_id(row),
            "created_at": row.created_at.isoformat() + "Z",
        }
        for row in rows
    ]


def delete_messages_for_search(db, search_id: int | None = None) -> None:
    if search_id is None:
        db.query(ChatMessage).delete()
        return
    oldest = db.query(SavedSearch).order_by(SavedSearch.id.asc()).first()
    is_oldest = oldest is not None and oldest.id == search_id
    for row in db.query(ChatMessage).all():
        sid = _msg_search_id(row)
        if sid == search_id or (is_oldest and sid is None):
            db.delete(row)
