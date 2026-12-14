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
- Windows: `%LOCALAPPDATA%\Kete`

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

1. **Multi-thread AI chat search**: Describe what you are looking for in any language (English, Traditional Chinese, Japanese, Korean, etc. — AI replies in your language). Each chat thread maintains its own conversation history, search criteria, and results. Configure at least one AI API key in Settings to chat, or edit criteria directly from the right-hand panel.
2. **On-demand search (`Search now`)**: Fetches live listings from Trade Me and realestate.co.nz (using the Trade Me Rental API if you provide keys, otherwise Scrapling HTML scraping), merges duplicate listings across sites, flags discrepancies, and displays property thumbnails.
3. **Commute time pre-filtering**:
   - **Free offline Auckland option**: Download the official Auckland Transport (**AT GTFS**) timetable in Settings (no API key or credit card required) to filter by Auckland bus/train/ferry or walking commute time. Estimates use weekday 8:00 AM peak schedules (+~4 min average wait).
   - **Optional Google Maps API key**: Only needed for driving commute times or cities outside Auckland (Wellington, Christchurch, Hamilton, etc.).
4. **Flood risk & regional 1–5 safety score**:
   - **Flood**: Queries Auckland Council’s public flood plain, flood prone, and flood sensitive ArcGIS layers on the fly for listings inside Auckland (listings outside Auckland are marked `Not applicable` without error).
   - **Safety score**: Uses New Zealand Police Victimisations Time and Place data ([CC BY 4.0](https://www.police.govt.nz/creative-commons), attributable to New Zealand Police) to score properties 1–5 relative to other Area Units within the same search region, with AI Area Unit disambiguation for suburbs spanning multiple Police Area Units. Nationwide data (1,890 Area Units) is bundled out of the box and refreshed monthly via GitHub Actions — clicking **Update crime data** in Settings downloads the lightweight ~30 KB CSV in about 1 second.
5. **Favourites, comparison & Excel export**: Star properties to save snapshots with notes and viewing status, compare shortlisted homes side by side, and export results or favourites to `.xlsx`.
6. **Clean Settings UX**: Dirty-state Save button (stays gray `Saved` until edited), unsaved-changes leave confirmation, streamlined model cards (`API base` only shown for local Ollama), live percentage progress bar for crime data updates, and automatic app version display in the bottom-left sidebar.

## Models

Calls go through a [LiteLLM](https://github.com/BerriAI/litellm) `Router` in the order configured in Settings. The default fallback chain is:

1. Gemini free tier
2. OpenRouter free models
3. Groq free tier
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
