# Kete

Self-hosted search and comparison for New Zealand rental listings. It runs on your computer, stores everything in SQLite, and is meant for one person keeping an eye on Trade Me and [realestate.co.nz](https://www.realestate.co.nz).

## Disclaimer

**Scraping Trade Me or realestate.co.nz may breach those sites’ terms of use.** Kete’s scrapers are for **personal use only**. You are responsible for how you run them, including complying with each site’s terms and with the law.

Kete rate-limits live requests (at least one second between them, three seconds by default). Do not turn that delay down to hammer a site. Prefer the official Trade Me API when you have a key. The Trade Me developer programme says it does not provide API access for personal use or for buyer tools, so a key may be refused. Listings marked as restricted from third-party API access are omitted even when a key works.

Recorded HTML fixtures ship with this repo so parsers and the app can be tested without calling the live sites.

## Run it

Docker Compose is the one-command install. It starts the app and [Mailpit](https://github.com/axllent/mailpit), a local inbox that catches alert mail.

```bash
docker compose up --build
```

On Windows, install [Docker Desktop](https://www.docker.com/products/docker-desktop/), start it, unzip this project, and run the same command from PowerShell in that folder. No `.env` file is required. The container starts `uvicorn` directly, not a shell script. `.gitattributes` keeps Docker files and any `*.sh` as LF.

- App: <http://127.0.0.1:4317>
- Mailpit: <http://127.0.0.1:8025>

The database and Scrapling’s adaptive-selector store live in the `kete-data` volume. Stop with Ctrl-C. `docker compose down` keeps the volume; add `-v` to wipe it.

Without Docker, from a Python 3.12 environment:

```bash
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 4317
```

Point SMTP at Mailpit (`localhost` / port `1025`) in Settings if you run the app on the host and Mailpit in Docker.

## Using it

1. Describe a search in the chat, or use **New search**. The chat writes structured conditions; the panel next to it is the same record, and you can edit it by hand. With no model key configured, a small offline parser handles straightforward English and Traditional Chinese.
2. **Run now** fetches Trade Me and realestate.co.nz. If you saved a Trade Me consumer key and secret, Trade Me goes through the [Rental search API](https://developer.trademe.co.nz/api-reference/search-methods/rental-search). Otherwise Kete fetches the search HTML with [Scrapling](https://github.com/D4Vinci/Scrapling) (BSD-3). Each listing is labelled **API** or **Scraper**.
3. The same dwelling on both sites is merged. Rent, bathroom, parking, or type mismatches are flagged. A different flat number is kept as a different home.
4. Star a result to freeze a snapshot, notes, and a status (want to view, viewed, applied, dropped). Compare two or more favourites, and export either the results or the favourites to Excel.
5. Each saved search has its own interval (minimum 15 minutes) and can email you when new matches appear. A daily check can also name an hour in Pacific/Auckland time.

The interface is English by default. Use the language button for Traditional Chinese. Listing text stays in the language of the source.

## When a live site blocks you

Settings → **When a live fetch fails**:

- **Use recorded fixtures** (default). If a fetch is blocked, empty, or errors, Kete loads the HTML in `fixtures/` and marks those rows as sample fixtures.
- **Always use fixtures.** No live requests.
- **Never use fixtures.** You only see what the live fetch returned.

The results page says when a run used fixtures. Parsers try embedded JSON (`application/ld+json`, `__NEXT_DATA__`, and similar) first. CSS fallbacks live in `app/parsers/html_cards.py` (`TRADEME_SELECTORS` and `REALESTATE_SELECTORS`). Update those selectors when a site changes its markup. Live pages also turn on Scrapling’s adaptive selectors; fingerprints are stored in the data directory so a small layout shift can still find the same fields.

Scrapling’s HTTP fetcher is what runs by default. It does not execute JavaScript. Rendering with Scrapling’s stealth browser needs the browser binaries (`scrapling install` after `pip install "scrapling[fetchers]"`). JavaScript-only result pages will look empty and, in auto mode, fall back to fixtures.

## Models and cost

Calls go through a [LiteLLM](https://github.com/BerriAI/litellm) `Router`, one deployment at a time, in the order you set. The default order is:

1. Gemini free tier
2. OpenRouter free models
3. Groq free tier
4. Your paid key (set the model string to an OpenAI, Anthropic, Gemini, or xAI model)
5. Local Ollama

A 429, a 5xx, an auth failure, or a timeout cools that provider down (15 minutes unless the response says otherwise) and the next one is tried. A 400 is not retried. Keys stay in SQLite on this machine. Ollama is only called when something is listening on its API base. Inside Docker, point that base at `http://host.docker.internal:11434` if Ollama runs on the host.

Hard filters (budget, area, rooms, parking, type, flood preference) never call a model. Subjective notes are judged only for new or changed listings that already passed those filters, and the verdict is cached. A monthly USD cap warns by email and then pauses that second stage. `0` means no cap. Free-tier and Ollama calls are recorded as $0 unless you turn off **Count as free**.

## Flood and crime (phase 4)

These are pluggable modules in `app/enrichment/`.

- **Flood.** Auckland Council’s public flood plain, flood prone, and flood sensitive layers are queried when a listing has coordinates inside the Auckland bounding box. No coordinates, a failed request, or a home outside Auckland stays unknown or not applicable. Other councils are not implemented; add another `Enricher` rather than special-casing this one.
- **Crime.** Counts come from New Zealand Police, Victimisations Time and Place, licence [CC BY 4.0](https://www.police.govt.nz/creative-commons). Attribute “New Zealand Police”. The bundled file is Auckland Area Units for November 2025–October 2026. **Update crime data** / **更新治安資料** in Settings downloads the official workbook (about 318 MB, no browser), rebuilds `suburb,victimisations` for the latest 12 months, and deletes the workbook. If the remote ETag or Last-Modified header matches the last build, it does not download again. A CSV path or upload is the alternative. Names are Police Area Units (trailing full stops removed, unassigned `999999` dropped). A listing suburb is matched by normalised name, a small alias list (for example Auckland CBD), a prefix sum (Ponsonby East + Ponsonby West), then a single fuzzy match. Anything else stays unknown. The band is a count, not per person, and not a score for one house. Rebuild by hand with `python scripts/build_suburb_victimisations.py --workbook VictimisationsTimeandPlace.twb`.

## Tests

```bash
pip install -r requirements.txt
pytest
```

Parsers, dedup, hard filters, the model fallback (mocked, including a check that LiteLLM’s `Router` is what performs the call), flood classification, the crime CSV loader, and an end-to-end run against fixtures are covered. Live sites are not required.

## Layout

| Path | Role |
| --- | --- |
| `app/parsers/` | Trade Me API, Trade Me HTML, realestate.co.nz HTML |
| `app/sources/` | Scrapling fetch, rate limit, fixture fallback |
| `app/services/pipeline.py` | Save, merge, filter, stage-2 judge, email |
| `app/services/chat.py` | Tool-calling chat and the offline parser |
| `app/llm_router.py` | Ordered fallback and cooldowns |
| `app/enrichment/` | Auckland flood and NZ Police CSV |
| `app/static/` | The web UI (English and Traditional Chinese) |
| `fixtures/` | Recorded HTML and a sample API payload |
