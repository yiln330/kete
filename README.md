# Kete

Self-hosted AI rental search and comparison app for New Zealand. It runs locally on your computer, stores everything in SQLite, and searches Trade Me and [realestate.co.nz](https://www.realestate.co.nz) on demand.

## Disclaimer

**Scraping Trade Me or realestate.co.nz may breach those sites’ terms of use.** Kete’s scrapers are for **personal use only**. You are responsible for how you run them, including complying with each site’s terms and with the law.

Kete rate-limits live requests (at least one second between requests, three seconds by default). Do not turn that delay down to hammer a site. Prefer the official Trade Me API when you have a key.

## Install (Desktop App)

Download the latest installer from [GitHub Releases](https://github.com/yiln330/kete/releases) — no Docker or Python required:

- **macOS (Apple Silicon)**: `Kete-*-macOS-arm64.dmg` — open and drag **Kete** into **Applications**.
- **Windows**: `Kete-*-Windows-Setup.exe` — run the installer and launch **Kete**.

All data (SQLite database, API keys, transit timetable, and crime data) stays locally on your machine:
- macOS: `~/Library/Application Support/Kete`
- Windows: `%LOCALAPPDATA%\Kete` (automatically cleaned up on uninstall)

## What's New in v1.3.3

- **Official 1–5 Safety Score Hard Filter (`safety_min_score`)**: When you ask Chat AI for a "safe area" without a number, Kete no longer guesses or excludes areas arbitrarily — it saves your search and asks whether you want a minimum official NZ Police Safety Score (e.g. `≥ 3/5` or `≥ 4/5`) or to browse all listings and sort by safety yourself. Setting a minimum score filters locally in Stage 1 (0 AI tokens, matching card badges 100%) and is also editable in the Search dialog.
- **Hard-Delete Unstarred Delisted Listings**: When a full search finishes to the last page naturally (never when stopped or errored), unstarred delisted properties are permanently deleted from the local SQLite database (`properties`, `listings`, `search_matches`), while starred favourites are kept and flagged `Possibly delisted` (and auto-cleaned if unstarred later).
- **Walking-Time Breakdown for AI & Tooltips**: AT GTFS transit calculations now track total walking minutes alongside total commute time (`incl. ~X min walk`, zero extra download or API cost), displayed on commute pill hover tooltips and passed to Stage-2 AI so users can filter by walking limits (e.g., "max 10 min walk").
- **Multi-Level Sorting (`Sort` + `Then by`) & Commute Sort**: Replaced `Max rent on this page` with a secondary sort (`Then by`), added **Commute time (shortest first)** sorting, removed redundant `Newest`, and persisted both sort preferences in `localStorage`.
- **Resizable Sidebar, Smarter Chat Names & Counts**: Drag the left sidebar border to resize (`180px–480px`, double-click to reset, saved in `localStorage`); compact auto-generated chat names put area, budget, and commute first (`Auckland · ≤$550 · ≤20m → 205 Queen Street · 1+pk`) and auto-update when criteria change; hovering any chat shows a full multi-line summary; `View results (37 · 6 new)` and sidebar badges now show total matches alongside unread count.
- **Smarter Chat Guardrails, Groq Model Upgrade & Batch Cache Stability**: Added backend validation rejecting vague city-only commute destinations (forcing AI to ask for a specific address/landmark and transport mode), clarified walking-portion vs walk-only commute in Chat AI, split Stage-2 commute/walking lines clearly (`Total transit commute` + `Walking portion only`), upgraded Groq's default free model from retired `llama-3.3-70b-versatile` to `groq/openai/gpt-oss-120b` (with automatic migration for existing installs), ensured AI replies strictly in the latest message's language without repeating button tips unnecessarily, and fixed SQLite `UNIQUE constraint failed` crashes when multiple apartments in the same building appear in one batch.

## What's New in v1.3.2

- **Local Re-filter Without Re-scraping (`Re-filter saved`)**: Added a dedicated **Re-filter saved** button next to **Search now** (in both Chat and Results) so when you tweak budget, commute time, bedrooms, or subjective notes, you can immediately re-filter all already-scraped properties in your local database with **0 website requests** while reusing commute & AI caches.
- **Instant Stale-Match Pruning**: Updating criteria via Chat or Edit (or starting a new search) immediately hides previously matched listings that no longer fit the new hard filters or commute limit (e.g., dropping `$600/wk` homes as soon as budget is lowered to `$550/wk`), while preserving `seen` / `new` states and `Fetched order` for still-valid homes.
- **Non-Blocking Background Flood Enrichment & Faster Pages**: Flood queries (`Auckland Council ArcGIS`) now run asynchronously in a background worker (`kete-flood-bg`) with HTTP Keep-Alive connection pooling and short-circuiting (`Flood_Plains` → `High`), so search results stream onto your screen immediately without waiting 30+ seconds per page. (When a search explicitly excludes flood zones, flood checks still run synchronously only for homes that pass commute filtering.)
- **Real Website Filter Parameters (`realestate.co.nz` & Trade Me)**: `realestate.co.nz` now uses verified server-side filter parameters (`minp`, `maxp`, `minbe`, `maxbe`, `minba`) and Trade Me includes `bedrooms_max` / `bathrooms_min`, dramatically reducing total pages fetched.
- **Stop Button & Unlimited Pages**: Added a **Stop** button to both Results and Chat to cancel an in-progress search cleanly (never marking delisted items on cancellation), and setting **Max pages per source** to `0` or leaving it blank fetches all available pages until the site's last page.
- **Manual-Only Runs, Fair AI Review & Reliable Commute Links**: Completely removed background auto-scheduled searches so Kete only searches when you click **Search now**; added a hard 35s LiteLLM timeout; fixed Stage-2 AI review and Chat prompts so unrequested area exclusions (such as CBD) are never invented; ensured Results & Favourites always display Google Maps directions links with automatic offline AT GTFS backfill when coordinates are present; and fixed disabled pagination buttons showing a wait cursor.

## What's New in v1.3.0

- **Residential Per-1,000 Safety Score**: Excludes retail shoplifting (`Theft from retail premises`) and non-residential building burglary (~40% commercial noise), excludes oceanic/inlet/uninhabited areas, joins Stats NZ 2,012 Area Unit population counts for per-1,000-resident rates, uses median instead of sum across multi-unit suburbs, adds 40+ Auckland suburb aliases (`Mount Roskill`, `Greenlane`, `Devonport`, `Milford`, `Flat Bush`, etc.), and updates the monthly GitHub Actions crime extractor.
- **Progressive Streaming & 25-per-Page Pagination**: Scrapes page by page (default 20 pages/source) using native NZ region URLs (`/rent/auckland`, `/rental/auckland`, etc.), opens Results as soon as the first batch is ready, appends new matches strictly at the tail without jumping existing cards, defaults to `Fetched order` while remembering your chosen sort in `localStorage`, and automatically re-attaches the live progress bar if you refresh mid-search.
- **Upgraded Result Cards & Instant Interactions**: Dedicated row for `Safety` + `Flood` badges (`white-space: nowrap`), listing date display + sort by listed date, auto-clear `new` badge when opening Trade Me / realestate.co.nz links (preserved on Google Maps clicks), removed `Scraper` label, click-to-highlight active card, `×` dismiss button to gray out unwanted listings, and SQLite WAL mode + optimistic starring so starring never stalls during active searches.
- **Smarter Filtering, Caching & Delisted Detection**: General `excluded_areas` Stage-1 hard filter (0 AI tokens, auto-filled by Chat AI or editable in the search form), cached flood checks per property on re-runs, upfront guard if a commute filter is set before AT GTFS / Google Maps is configured, OpenRouter default upgraded to `openrouter/openrouter/free`, AI `error` results hidden from normal results instead of leaking unchecked listings, and automatic delisted hiding on completed full scrapes with a `Possibly delisted` badge on Favourites.
- **Clean Windows Uninstall**: Uninstalling on Windows automatically removes `%LOCALAPPDATA%\Kete`.

## Run with Docker or Python

Using Docker Compose:

```bash
docker compose up --build
```

Then open <http://127.0.0.1:4317>. The database and cached data live in the `kete-data` Docker volume.

Or directly from a Python 3.12 environment:

```bash
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 4317
```

## Features & Using It

1. **Multi-thread AI chat search**: Describe what you are looking for in any language (English, Traditional Chinese, Japanese, Korean, etc. — AI replies in your language). Each chat thread maintains its own conversation history, search criteria (including optional `excluded_areas` hard exclusions), and results. Configure at least one AI API key in Settings to chat, or edit criteria directly from the right-hand panel.
2. **Progressive streaming search (`Search now`) & local `Re-filter saved`**: Fetches live listings page by page from Trade Me and realestate.co.nz using native NZ region URLs and server-side filter parameters (default 20 pages/source, or `0`/blank for all pages, with a **Stop** button to cancel anytime), streams the first batch to Results immediately, and appends new matches to 25-per-page pagination without jumping existing cards. Tweak criteria via Chat or Edit and click **Re-filter saved** to re-filter already-scraped local listings instantly without hitting websites again; stale matches that no longer meet your updated criteria are automatically pruned. Searches run strictly on demand (no unexpected background auto-runs), and completed full scrapes permanently delete unstarred delisted listings from the local database while keeping starred favourites flagged as `Possibly delisted`.
3. **Commute time pre-filtering**:
   - **Free offline Auckland option**: Download the official Auckland Transport (**AT GTFS**) timetable in Settings (no API key or credit card required) to filter by Auckland bus/train/ferry or walking commute time. Estimates use weekday 8:00 AM peak schedules (+~4 min average wait) and automatically backfill on Results/Favourites cards whenever coordinates are present.
   - **Optional Google Maps API key**: Only needed for driving commute times or cities outside Auckland (Wellington, Christchurch, Hamilton, etc.).
   - Upfront guard warns immediately if a commute filter is set before AT GTFS or Google Maps is configured.
4. **Flood risk & residential per-1,000 safety score**:
   - **Flood**: Queries Auckland Council’s public flood plain, flood prone, and flood sensitive ArcGIS layers using pooled Keep-Alive connections and short-circuiting. Runs asynchronously in the background after matches appear so it never blocks page streaming (or synchronously after commute filtering when flood exclusion is explicitly set), cached per property, and displays `Flood: Low / Medium / High` badges directly on Results and Favourites cards.
   - **Safety score**: Uses New Zealand Police Victimisations Time and Place data ([CC BY 4.0](https://www.police.govt.nz/creative-commons), attributable to New Zealand Police) combined with Stats NZ Area Unit population counts to score properties 1–5 by **residential & personal crime per 1,000 residents** (excluding retail shoplifting, non-residential building burglary, and uninhabited oceanic/inlet units, using median across multi-unit suburbs and 40+ Auckland suburb aliases). Nationwide data is bundled out of the box and refreshed monthly via GitHub Actions — clicking **Update crime data** in Settings downloads the lightweight CSV in about 1 second.
5. **Polished Results & Favourites UX**: Default `Fetched order` sorting (remembers your preferred sort in `localStorage`), listing date + sort by listed date, auto-clear `new` badge when opening a listing link, click-to-highlight active card, `×` dismiss button to gray out unwanted listings, instant optimistic starring backed by SQLite WAL mode, side-by-side comparison, and Excel (`.xlsx`) export.
6. **Clean Settings & Packaging**: Dirty-state Save button (stays gray `Saved` until edited), unsaved-changes leave confirmation, streamlined model cards (`API base` only shown for local Ollama; OpenRouter defaults to `openrouter/openrouter/free`), live percentage progress bar for crime data updates, bottom-left app version display, and full local data cleanup on Windows uninstall.

## Models

Calls go through a [LiteLLM](https://github.com/BerriAI/litellm) `Router` in the order configured in Settings. The default fallback chain is:

1. Gemini free tier
2. Groq free tier (`groq/openai/gpt-oss-120b`)
3. OpenRouter free models (`openrouter/openrouter/free`)
4. Your paid key (OpenAI, Anthropic, Gemini, xAI, etc.)
5. Local Ollama

A 429, 5xx, auth failure, or timeout cools that provider down and automatically falls back to the next enabled provider. API keys stay strictly in your local SQLite database.

Hard filters (budget, area, rooms, parking, type, flood preference, commute time) run locally without calling a model. Subjective AI filter rules (e.g. quiet street, natural light, exclusions outside website filters) are batched and cached for listings that pass hard filters.

## Tests

```bash
pip install -r requirements.txt
pytest
```

## Layout

| Path | Role |
| --- | --- |
| `app/parsers/` | Trade Me API, Trade Me HTML, realestate.co.nz HTML |
| `app/sources/` | Scrapling fetch and rate-limited collection |
| `app/services/pipeline.py` | Save, merge, hard/commute filters, batched Stage-2 AI judge |
| `app/services/chat.py` | Per-thread tool-calling AI chat |
| `app/llm_router.py` | Ordered LiteLLM fallback and cooldowns |
| `app/enrichment/` | AT GTFS offline transit, Google Routes API, Auckland flood, NZ Police crime |
| `app/static/` | Web UI |
| `desktop_launcher.py` | macOS menu bar & Windows system tray desktop launcher |
| `packaging/` | PyInstaller spec, icon generator, macOS DMG & Windows Inno Setup scripts |
