from __future__ import annotations

import csv
import heapq
import io
import json
import math
import sqlite3
import threading
import zipfile
from collections import defaultdict
from dataclasses import dataclass
from pathlib import Path

import httpx

AT_GTFS_URL = "https://gtfs.at.govt.nz/gtfs.zip"
NOMINATIM_URL = "https://nominatim.openstreetmap.org/search"

# Auckland region bounding box
AUCKLAND_LAT = (-37.35, -36.05)
AUCKLAND_LNG = (174.15, 175.45)

# Realistic walking & Auckland transit wait assumptions
WALK_DETOUR = 1.3
WALK_SPEED_MPS = 1.33  # ~4.8 km/h
FIRST_BOARD_WAIT_SEC = 240  # ~4 min average wait for first bus/train
TRANSFER_WAIT_SEC = 360  # ~6 min average transfer wait
MAX_ORIGIN_WALK_M = 1200.0
MAX_DEST_WALK_M = 1000.0
MAX_TRANSFER_WALK_M = 320.0
PEAK_START_SEC = 7 * 3600  # 07:00
PEAK_END_SEC = 9 * 3600 + 30 * 60  # 09:30

_graph_lock = threading.Lock()
_cached_graph_path: str = ""
_cached_graph_mtime: float = 0.0
_cached_graph: "TransitGraph | None" = None
_dest_cache: dict[tuple[str, float, float], dict[str, int]] = {}


def is_in_auckland(lat: float | None, lng: float | None) -> bool:
    if lat is None or lng is None:
        return False
    return AUCKLAND_LAT[0] <= lat <= AUCKLAND_LAT[1] and AUCKLAND_LNG[0] <= lng <= AUCKLAND_LNG[1]


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def walk_seconds(dist_m: float) -> int:
    return int(round((dist_m * WALK_DETOUR) / WALK_SPEED_MPS))


def _parse_gtfs_time(text: str) -> int | None:
    parts = (text or "").strip().split(":")
    if len(parts) != 3:
        return None
    try:
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + int(parts[2])
    except ValueError:
        return None


def build_gtfs_index(zip_path: Path, db_path: Path) -> dict:
    """Parse Auckland Transport gtfs.zip into a compact SQLite transit graph."""
    db_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_db = db_path.with_suffix(".tmp.sqlite")
    if tmp_db.exists():
        tmp_db.unlink()

    with zipfile.ZipFile(zip_path, "r") as zf:
        names = set(zf.namelist())

        # 1. Load stops
        stops: dict[str, tuple[str, float, float]] = {}
        with zf.open("stops.txt") as raw:
            reader = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig"))
            for row in reader:
                sid = (row.get("stop_id") or "").strip()
                if not sid:
                    continue
                try:
                    lat = float(row.get("stop_lat") or "")
                    lng = float(row.get("stop_lon") or "")
                except ValueError:
                    continue
                if not is_in_auckland(lat, lng):
                    continue
                stops[sid] = ((row.get("stop_name") or "").strip(), lat, lng)

        # 2. Identify active weekday service_ids
        weekday_services: set[str] = set()
        if "calendar.txt" in names:
            with zf.open("calendar.txt") as raw:
                reader = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig"))
                for row in reader:
                    if row.get("monday") == "1" or row.get("tuesday") == "1" or row.get("wednesday") == "1":
                        sid = (row.get("service_id") or "").strip()
                        if sid:
                            weekday_services.add(sid)

        # 3. Load routes (short name)
        routes: dict[str, str] = {}
        if "routes.txt" in names:
            with zf.open("routes.txt") as raw:
                reader = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig"))
                for row in reader:
                    rid = (row.get("route_id") or "").strip()
                    if rid:
                        routes[rid] = (row.get("route_short_name") or row.get("route_long_name") or rid).strip()

        # 4. Load weekday trips -> route_short_name
        trip_route: dict[str, str] = {}
        with zf.open("trips.txt") as raw:
            reader = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig"))
            for row in reader:
                tid = (row.get("trip_id") or "").strip()
                sid = (row.get("service_id") or "").strip()
                rid = (row.get("route_id") or "").strip()
                if not tid:
                    continue
                if weekday_services and sid not in weekday_services:
                    continue
                trip_route[tid] = routes.get(rid, rid)

        # 5. Stream stop_times.txt and collect morning-peak consecutive stop edges
        # Keep minimum/typical travel time per (from_stop, to_stop, route)
        trip_prev: dict[str, tuple[int, str, int]] = {}
        edge_times: dict[tuple[str, str, str], list[int]] = defaultdict(list)

        with zf.open("stop_times.txt") as raw:
            reader = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig"))
            for row in reader:
                tid = (row.get("trip_id") or "").strip()
                rname = trip_route.get(tid)
                if rname is None:
                    continue
                stop_id = (row.get("stop_id") or "").strip()
                if stop_id not in stops:
                    continue
                dep = _parse_gtfs_time(row.get("departure_time") or row.get("arrival_time") or "")
                arr = _parse_gtfs_time(row.get("arrival_time") or row.get("departure_time") or "")
                if dep is None or arr is None:
                    continue
                if not (PEAK_START_SEC <= dep <= PEAK_END_SEC):
                    continue
                try:
                    seq = int(row.get("stop_sequence") or "0")
                except ValueError:
                    continue
                prev = trip_prev.get(tid)
                if prev is not None and seq > prev[0]:
                    prev_seq, prev_stop, prev_dep = prev
                    dt = arr - prev_dep
                    if 0 <= dt <= 2400 and prev_stop != stop_id:
                        bucket = edge_times[(prev_stop, stop_id, rname)]
                        if len(bucket) < 15:
                            bucket.append(max(dt, 20))
                trip_prev[tid] = (seq, stop_id, dep)

    # Collapse per-(from_stop, to_stop) keeping fastest route(s) + median duration
    collapsed: dict[tuple[str, str, str], int] = {}
    used_stops: set[str] = set()
    for (u, v, rname), samples in edge_times.items():
        samples.sort()
        median_sec = samples[len(samples) // 2]
        collapsed[(u, v, rname)] = median_sec
        used_stops.add(u)
        used_stops.add(v)

    conn = sqlite3.connect(tmp_db)
    try:
        conn.execute("CREATE TABLE stops (stop_id TEXT PRIMARY KEY, name TEXT, lat REAL, lng REAL)")
        conn.execute("CREATE TABLE edges (from_stop TEXT, to_stop TEXT, route TEXT, duration_sec INTEGER)")
        conn.execute("CREATE INDEX idx_edges_to ON edges(to_stop)")
        conn.executemany(
            "INSERT INTO stops VALUES (?, ?, ?, ?)",
            [(sid, stops[sid][0], stops[sid][1], stops[sid][2]) for sid in used_stops],
        )
        conn.executemany(
            "INSERT INTO edges VALUES (?, ?, ?, ?)",
            [(u, v, rname, sec) for (u, v, rname), sec in collapsed.items()],
        )
        conn.commit()
    finally:
        conn.close()

    tmp_db.replace(db_path)
    _invalidate_graph_cache()
    return {
        "stops": len(used_stops),
        "edges": len(collapsed),
        "routes": len({r for (_, _, r) in collapsed}),
    }


def _invalidate_graph_cache() -> None:
    global _cached_graph, _cached_graph_path, _cached_graph_mtime
    with _graph_lock:
        _cached_graph = None
        _cached_graph_path = ""
        _cached_graph_mtime = 0.0
        _dest_cache.clear()


@dataclass
class TransitGraph:
    stops: dict[str, tuple[str, float, float]]
    # Reverse adjacency: to_stop -> list of (from_stop, route, duration_sec)
    rev_edges: dict[str, list[tuple[str, str, int]]]
    # Spatial grid for fast nearby-stop queries (~500m cells)
    grid: dict[tuple[int, int], list[str]]
    # Walking transfer neighbors: stop_id -> list of (other_stop, walk_sec)
    walk_neighbors: dict[str, list[tuple[str, int]]]

    @staticmethod
    def _cell(lat: float, lng: float) -> tuple[int, int]:
        return int(math.floor(lat / 0.005)), int(math.floor(lng / 0.005))

    def nearby_stops(self, lat: float, lng: float, max_m: float) -> list[tuple[str, float]]:
        cy, cx = self._cell(lat, lng)
        radius_cells = max(1, int(math.ceil(max_m / 450.0)))
        found: list[tuple[str, float]] = []
        for dy in range(-radius_cells, radius_cells + 1):
            for dx in range(-radius_cells, radius_cells + 1):
                for sid in self.grid.get((cy + dy, cx + dx), ()):
                    _, slat, slng = self.stops[sid]
                    d = haversine_m(lat, lng, slat, slng)
                    if d <= max_m:
                        found.append((sid, d))
        found.sort(key=lambda item: item[1])
        return found

    def reverse_times_to(self, dest_lat: float, dest_lng: float, max_seconds: int = 5400) -> dict[str, tuple[int, int]]:
        """Compute minimum (total_sec, walk_sec) from every reachable stop to destination."""
        dest_stops = self.nearby_stops(dest_lat, dest_lng, MAX_DEST_WALK_M)
        if not dest_stops:
            return {}

        # State: (cost_sec, walk_sec, stop_id, current_route_or_empty)
        best_stop_route: dict[tuple[str, str], int] = {}
        best_stop: dict[str, tuple[int, int]] = {}
        pq: list[tuple[int, int, str, str]] = []

        for sid, dist_m in dest_stops:
            w = walk_seconds(dist_m)
            if w <= max_seconds:
                best_stop_route[(sid, "")] = w
                if sid not in best_stop or w < best_stop[sid][0]:
                    best_stop[sid] = (w, w)
                heapq.heappush(pq, (w, w, sid, ""))

        while pq:
            cost, w_total, cur, cur_route = heapq.heappop(pq)
            if cost > max_seconds:
                break
            if cost > best_stop_route.get((cur, cur_route), 10**9):
                continue

            # Walk transfers between nearby stops (resets route to "")
            if cur_route != "":
                for other, wsec in self.walk_neighbors.get(cur, ()):
                    nc = cost + wsec
                    nw = w_total + wsec
                    if nc <= max_seconds and nc < best_stop_route.get((other, ""), 10**9):
                        best_stop_route[(other, "")] = nc
                        if other not in best_stop or nc < best_stop[other][0]:
                            best_stop[other] = (nc, nw)
                        heapq.heappush(pq, (nc, nw, other, ""))

            # Reverse transit edges: prev_stop -> cur on route
            for prev_stop, route, dur in self.rev_edges.get(cur, ()):
                if cur_route == route:
                    penalty = 0
                elif cur_route == "":
                    penalty = FIRST_BOARD_WAIT_SEC
                else:
                    penalty = TRANSFER_WAIT_SEC
                nc = cost + dur + penalty
                if nc <= max_seconds and nc < best_stop_route.get((prev_stop, route), 10**9):
                    best_stop_route[(prev_stop, route)] = nc
                    if prev_stop not in best_stop or nc < best_stop[prev_stop][0]:
                        best_stop[prev_stop] = (nc, w_total)
                    heapq.heappush(pq, (nc, w_total, prev_stop, route))

        return best_stop


def load_graph(db_path: Path) -> TransitGraph | None:
    global _cached_graph, _cached_graph_path, _cached_graph_mtime
    if not db_path.exists():
        return None
    mtime = db_path.stat().st_mtime
    with _graph_lock:
        if _cached_graph is not None and _cached_graph_path == str(db_path) and _cached_graph_mtime == mtime:
            return _cached_graph

        conn = sqlite3.connect(db_path)
        try:
            stops = {
                row[0]: (row[1], float(row[2]), float(row[3]))
                for row in conn.execute("SELECT stop_id, name, lat, lng FROM stops")
            }
            rev_edges: dict[str, list[tuple[str, str, int]]] = defaultdict(list)
            for u, v, route, dur in conn.execute("SELECT from_stop, to_stop, route, duration_sec FROM edges"):
                rev_edges[v].append((u, route, int(dur)))
        finally:
            conn.close()

        grid: dict[tuple[int, int], list[str]] = defaultdict(list)
        for sid, (_, lat, lng) in stops.items():
            grid[TransitGraph._cell(lat, lng)].append(sid)

        # Precompute short walking transfers (< 320m)
        walk_neighbors: dict[str, list[tuple[str, int]]] = defaultdict(list)
        for sid, (_, lat, lng) in stops.items():
            cy, cx = TransitGraph._cell(lat, lng)
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    for other in grid.get((cy + dy, cx + dx), ()):
                        if other == sid:
                            continue
                        _, olat, olng = stops[other]
                        d = haversine_m(lat, lng, olat, olng)
                        if d <= MAX_TRANSFER_WALK_M:
                            walk_neighbors[sid].append((other, walk_seconds(d)))

        graph = TransitGraph(stops=stops, rev_edges=rev_edges, grid=grid, walk_neighbors=walk_neighbors)
        _cached_graph = graph
        _cached_graph_path = str(db_path)
        _cached_graph_mtime = mtime
        _dest_cache.clear()
        return graph


def geocode_nz(address: str, cache_path: Path | None = None, *, get=None) -> tuple[float, float] | None:
    """Free OpenStreetMap Nominatim geocoding for NZ addresses, cached on disk."""
    clean = (address or "").strip()
    if not clean:
        return None
    key = clean.lower()
    cache: dict = {}
    if cache_path and cache_path.exists():
        try:
            cache = json.loads(cache_path.read_text(encoding="utf-8"))
        except Exception:
            cache = {}
    if key in cache:
        val = cache[key]
        return (float(val[0]), float(val[1])) if val else None

    query = clean if "new zealand" in key or key.endswith("nz") else f"{clean}, New Zealand"
    try:
        if get is not None:
            data = get(query)
        else:
            with httpx.Client(timeout=10.0, headers={"User-Agent": "Kete-NZ-Rentals/0.1 (local self-hosted)"}) as client:
                resp = client.get(
                    NOMINATIM_URL,
                    params={"q": query, "format": "json", "countrycodes": "nz", "limit": 1},
                )
                if resp.status_code != 200:
                    return None
                data = resp.json()
    except Exception:
        return None

    coords = None
    if isinstance(data, list) and data:
        try:
            coords = [float(data[0]["lat"]), float(data[0]["lon"])]
        except (KeyError, ValueError, TypeError):
            coords = None

    if cache_path:
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache[key] = coords
        try:
            cache_path.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
        except Exception:
            pass
    return (coords[0], coords[1]) if coords else None


def estimate_auckland_transit_breakdown(
    db_path: Path,
    origin_lat: float,
    origin_lng: float,
    dest_lat: float,
    dest_lng: float,
) -> tuple[int, int] | None:
    """Estimate (total_minutes, walk_minutes) using AT GTFS timetable."""
    if not (is_in_auckland(origin_lat, origin_lng) and is_in_auckland(dest_lat, dest_lng)):
        return None
    graph = load_graph(db_path)
    if graph is None:
        return None

    # Direct walking option if close enough
    direct_walk_sec = walk_seconds(haversine_m(origin_lat, origin_lng, dest_lat, dest_lng))
    best_sec: int | None = direct_walk_sec if direct_walk_sec <= 3600 else None
    best_walk_sec: int | None = direct_walk_sec if direct_walk_sec <= 3600 else None

    dest_key = (str(db_path), round(dest_lat, 4), round(dest_lng, 4))
    with _graph_lock:
        stop_times = _dest_cache.get(dest_key)
    if stop_times is None:
        stop_times = graph.reverse_times_to(dest_lat, dest_lng)
        with _graph_lock:
            if len(_dest_cache) > 16:
                _dest_cache.clear()
            _dest_cache[dest_key] = stop_times

    origin_stops = graph.nearby_stops(origin_lat, origin_lng, MAX_ORIGIN_WALK_M)
    for sid, dist_m in origin_stops:
        entry = stop_times.get(sid)
        if entry is None:
            continue
        t_from_stop, w_from_stop = entry
        o_walk = walk_seconds(dist_m)
        total = o_walk + t_from_stop
        if best_sec is None or total < best_sec:
            best_sec = total
            best_walk_sec = o_walk + w_from_stop

    if best_sec is None:
        return None
    total_mins = max(1, math.ceil(best_sec / 60.0))
    walk_mins = max(0, math.ceil((best_walk_sec or 0) / 60.0))
    return total_mins, min(walk_mins, total_mins)


def estimate_auckland_transit_minutes(
    db_path: Path,
    origin_lat: float,
    origin_lng: float,
    dest_lat: float,
    dest_lng: float,
) -> int | None:
    """Estimate total transit minutes (walk + wait + ride/transfer + walk) using AT GTFS."""
    res = estimate_auckland_transit_breakdown(db_path, origin_lat, origin_lng, dest_lat, dest_lng)
    return res[0] if res is not None else None
