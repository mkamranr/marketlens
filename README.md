# MarketLens

*See the signals. Understand the risks. Make informed decisions.*

AI-assisted, quantitative-first market research and decision-support platform. Full requirements:
[`MarketLens_Project_Specification.md`](MarketLens_Project_Specification.md). Plan, status and roadmap:
[`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md).

> **Current status: Phase 2** (LLM gateway, news, first agents, LangGraph research workflow).
> The only market-data provider is still a deterministic **mock** that generates **synthetic demo data**;
> the UI says so on every page. No forecasts, outlook labels or trading exist yet. Research software, not investment advice.

## What works

- Instrument registry (18 seeded instruments across equities, ETFs, indices, crypto, forex, commodities) and search
- Provider adapter interface (`app/providers/base.py`) with a mock provider routed per asset class (`config/providers.yaml`)
- OHLCV ingestion with normalization (UTC, de-duplication, ordering, OHLC sanity checks) into `market_bars`
- History API with daily / weekly / monthly bars, quotes with explicit freshness labels and market status
- Technical indicators computed in code: SMA, EMA, RSI, MACD, Bollinger, ATR, ADX, OBV, volatility, momentum, trend regime
- React UI: overview dashboard, markets table, instrument detail with candlestick/volume chart, overlays and indicators
- JSON structured logs with `x-request-id`, health endpoint, Alembic migrations, Docker Compose

Phase 2:
- **LLM gateway**: OpenAI-compatible (vLLM, OpenRouter, LM Studio…), Ollama and a mock backend. Providers, models and
  per-agent routing are configured at runtime in **Settings**; API keys are encrypted at rest and never returned.
  Every LLM response is validated against a typed schema, with retry and optional fallback provider.
- **News**: allow-listed sources only (`config/news.yaml`): demo feed, official RSS/Atom feeds and offline
  `.7z` bundles of parquet files. De-duplicated by canonical URL, linked to instruments by symbol/alias.
- **Agents**: technical explanation (values come from code; invented numbers are rejected) and news analysis
  (every claim must quote its source verbatim; unsupported claims are removed and reported).
- **Research workflow (LangGraph)**: technical and news branches run in parallel, with checkpointing (runs resume
  after a restart), live progress, failed agents shown as failed, partial reports, validation checks and evidence.

## Repository layout

```
apps/backend/    FastAPI + SQLAlchemy + Alembic (Python ≥3.10)
apps/frontend/   React + TypeScript + Vite + Tailwind + Lightweight Charts
config/          providers.yaml, instruments.seed.yaml
infra/docker/    Dockerfiles, nginx config
docs/            implementation plan and roadmap
```

## 1. Run Postgres + Redis on the server

```bash
# on the server, in a checkout of this repo
cp .env.example .env          # set POSTGRES_PASSWORD and REDIS_PASSWORD
docker compose up -d          # starts postgres (TimescaleDB) and redis only
docker compose ps             # both should become "healthy"
```

By default the ports bind to `127.0.0.1` on the server. Reach them from your PC with an SSH tunnel:

```bash
ssh -N -L 5432:localhost:5432 -L 6379:localhost:6379 user@your-server
```

(Alternatively set `POSTGRES_BIND=0.0.0.0` / `REDIS_BIND=0.0.0.0` and restrict access with a firewall.)

## 2. Local development (this PC)

Create `.env` in the repo root with `DATABASE_URL` / `REDIS_URL` pointing at the tunnel (see `.env.example`).
No server handy? Use `DATABASE_URL=sqlite:///./marketlens.db` and leave `REDIS_URL` empty.

```bash
# backend
cd apps/backend
python -m venv .venv
.venv/Scripts/python -m pip install -e ".[dev]"     # Linux/macOS: .venv/bin/python
.venv/Scripts/python -m alembic upgrade head
.venv/Scripts/python -m app.scripts.seed            # idempotent; backfills demo history
.venv/Scripts/python -m uvicorn app.main:app --reload --port 8000
# API docs: http://localhost:8000/docs

# frontend (Node 20+)
cd apps/frontend
npm install
npm run dev                                          # http://localhost:5173 (proxies /api to :8000)
```

## 3. Deploy the full stack on the server

```bash
docker compose --profile app up -d --build
# UI: http://server:8080   API health: http://server:8080/api/v1/health
```

The backend container runs migrations and the (idempotent) seed on start.

## Configure your LLM (Settings page)

1. Set `ADMIN_API_TOKEN` and `MARKETLENS_SECRET_KEY` in `.env` and restart the backend.
2. Open **Settings**, enter the admin token, click **Add provider**:
   - vLLM / LM Studio / OpenRouter → type *OpenAI-compatible*, base URL like `http://your-server:8000/v1`
   - Ollama → type *Ollama*, base URL like `http://your-server:11434`
   - From inside Docker, an LLM on the same host is reachable at `http://host.docker.internal:<port>`.
3. Press **Test**: the models the server reports are registered automatically.
4. Under **Agents**, pick the provider and model for *technical analysis* and *news analysis*.

Until then the **mock LLM** is used and every report says so.

## News bundles

Drop files named `news_bundle_YYYY_MM_DD_HH_MM.7z` (1–3 parquet files each, columns as in the RSS collector:
`id, title, url, summary, content, published, collected_at, publisher_name, language, keywords, …`) into the bundle
folder (`NEWS_BUNDLE_HOST_DIR` for Docker, `NEWS_BUNDLE_DIR` for local dev). They are imported on the next research run
or via **Settings → News sources → Sync now**; each bundle is processed once. Timestamps without a timezone are read as
UTC (`config/news.yaml`). Only a 1,500-character excerpt of each article is stored. Disable the `mock-news` demo source
in `config/news.yaml` for production.

## Tests

```bash
cd apps/backend && .venv/Scripts/python -m pytest      # unit + API tests on a temporary SQLite DB, no network
cd apps/frontend && npm test && npm run typecheck && npm run build
```

## API (v1)

| Method | Path | Notes |
|---|---|---|
| GET | `/api/v1/health` | DB + cache status |
| GET | `/api/v1/instruments/search?q=&asset_class=&limit=` | exact symbol matches ranked first |
| GET | `/api/v1/instruments/{id}` | |
| GET | `/api/v1/instruments/{id}/quote` | price, previous close, change, freshness, market status |
| GET | `/api/v1/instruments/{id}/history?timeframe=1d\|1w\|1mo&start=&end=` | `start`/`end` must be timezone-aware ISO 8601 |
| GET | `/api/v1/instruments/{id}/technicals?timeframe=` | latest values, series for overlays, trend regime + methodology |
| GET | `/api/v1/market/snapshot?asset_class=` | quotes + 30-session sparklines |
| GET | `/api/v1/system/data-status` | provider list, latest bar, bar count, demo mode |
| GET | `/api/v1/instruments/{id}/news` | linked articles with source, timestamps, trust tier |
| POST | `/api/v1/research` | `{instrument_id, mode, horizons}`; optional `Idempotency-Key` header; returns 202 |
| GET | `/api/v1/research`, `/research/{id}`, `/progress`, `/report`, `/agents`, `/evidence` | run status, live steps, report, evidence |
| POST | `/api/v1/research/{id}/retry` | new run for a failed/partial run |
| * | `/api/v1/admin/providers`, `/models`, `/agents`, `/news/*`, `/system/health`, `/audit-logs` | `Authorization: Bearer $ADMIN_API_TOKEN` |

## Known limitations

- Mock data only; real provider adapters (Polygon, Tiingo, CoinGecko, …) are not implemented yet.
- Daily bars only (weekly/monthly are resampled); no intraday data or VWAP.
- Market calendar models weekends but not exchange holidays.
- No user login/RBAC yet (Phase 5); only admin endpoints are protected (shared token). Do not expose the stack to
  untrusted networks.
- Research runs execute in the API process (background tasks), not a separate worker; one API worker is assumed.
- No outlook label, forecasts, fundamentals, macro, risk or contrarian agents yet (Phases 3–4).
- Docker Compose files have not been run on this development PC (no Docker); verify on the server.
