# MarketLens

*See the signals. Understand the risks. Make informed decisions.*

AI-assisted, quantitative-first market research and decision-support platform. Full requirements:
[`MarketLens_Project_Specification.md`](MarketLens_Project_Specification.md). Plan, status and roadmap:
[`docs/IMPLEMENTATION_PLAN.md`](docs/IMPLEMENTATION_PLAN.md).

> **Current status: Phase 0 + Phase 1 skeleton.** The only market-data provider is a deterministic **mock**
> that generates **synthetic demo data** — it is not real market data, and the UI says so on every page.
> No research agents, LLMs, forecasts or trading exist yet. This is research software, not investment advice.

## What works

- Instrument registry (18 seeded instruments across equities, ETFs, indices, crypto, forex, commodities) and search
- Provider adapter interface (`app/providers/base.py`) with a mock provider routed per asset class (`config/providers.yaml`)
- OHLCV ingestion with normalization (UTC, de-duplication, ordering, OHLC sanity checks) into `market_bars`
- History API with daily / weekly / monthly bars, quotes with explicit freshness labels and market status
- Technical indicators computed in code: SMA, EMA, RSI, MACD, Bollinger, ATR, ADX, OBV, volatility, momentum, trend regime
- React UI: overview dashboard, markets table, instrument detail with candlestick/volume chart, overlays and indicators
- JSON structured logs with `x-request-id`, health endpoint, Alembic migrations, Docker Compose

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

## Known limitations (Phase 1)

- Mock data only; real provider adapters (Polygon, Tiingo, CoinGecko, …) are not implemented yet.
- Daily bars only (weekly/monthly are resampled); no intraday data or VWAP.
- Market calendar models weekends but not exchange holidays.
- No authentication/RBAC yet: do not expose the stack to untrusted networks.
- Docker Compose files have not been run on this development PC (no Docker); verify on the server.
