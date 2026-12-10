# MarketLens operations runbook

Commands run from the repository root on the server (where `docker-compose.yml` and `.env` live).
The full stack is `docker compose --profile app ...`; services: `postgres`, `redis`, `backend` (API), `worker`
(research runs + scheduled jobs), `frontend` (nginx serving the UI and proxying `/api`).

## 1. First deployment

1. Copy `.env.example` to `.env` and set at least: `POSTGRES_PASSWORD`, `REDIS_PASSWORD`, `MARKETLENS_SECRET_KEY`
   (`openssl rand -hex 32`), `INITIAL_ADMIN_EMAIL`, `INITIAL_ADMIN_PASSWORD`. Behind HTTPS also `COOKIE_SECURE=true`.
   Optional: `METRICS_TOKEN` (Prometheus), `ADMIN_API_TOKEN` (scripts), `WORKER_CONCURRENCY` (default 2).
2. `docker compose --profile app up -d --build`
3. `docker compose ps` — `backend` must become *healthy*; it applies migrations and seeds instruments at start.
4. Open `http://<host>:${FRONTEND_PORT:-8080}`, sign in as the initial admin, change the password (user menu).
5. Settings: market-data keys and routing, LLM provider + agent routing, SEC contact, users. Check
   **Settings → System & audit**: the research executor should be `worker` with `alive: true`.
6. Install the daily backup cron job (section 4) and do one test restore on a scratch host.

Keep a copy of `.env` outside the server. Without the same `MARKETLENS_SECRET_KEY`, stored API keys cannot be
decrypted (re-enter them in Settings).

## 2. Upgrade

```sh
infra/scripts/backup.sh /var/backups/marketlens      # always back up first
git pull
docker compose --profile app up -d --build           # backend runs `alembic upgrade head` on start
docker compose ps && docker compose logs --tail=50 backend worker
```
Running research is interrupted by the worker restart and resumes from its checkpoint when the worker is back.
Rollback: check out the previous commit, rebuild, and if a migration changed data, restore the pre-upgrade backup.

## 3. Health and monitoring

| Check | How | Healthy |
|---|---|---|
| API liveness | `GET /api/v1/health` (no sign-in) | `200`, `database: true` |
| Worker | Settings → System & audit, or `marketlens_worker_up` | alive / `1` |
| Scheduled jobs | Settings → Schedules (last run, status, detail) | `ok`, recent |
| Data freshness | Overview data-status widget; `stale` badges | `ok` for real providers |
| Agent failures | Settings → System & audit → Recent agent failures | none recurring |

Prometheus: set `METRICS_TOKEN`, scrape `http://backend:8000/metrics` with `Authorization: Bearer <token>`
(`/metrics` is not proxied by nginx; scrape the backend on the Docker network or publish the port privately).
Suggested alerts:

```yaml
- alert: MarketLensWorkerDown
  expr: marketlens_worker_up == 0
  for: 5m
- alert: MarketLensResearchQueueStuck
  expr: marketlens_research_queue_length > 0 and changes(marketlens_research_runs{status="completed"}[30m]) == 0
  for: 30m
- alert: MarketLensJobFailing
  expr: marketlens_job_last_success == 0
  for: 2h
- alert: MarketLensJobNotRunning     # market_sync every 30 min by default
  expr: time() - marketlens_job_last_run_timestamp_seconds{job="market_sync"} > 7200
- alert: MarketLensHigh5xx
  expr: sum(rate(marketlens_http_requests_total{status=~"5.."}[5m])) > 0.1
  for: 10m
```

Logs are JSON lines with `request_id` (also returned as the `x-request-id` response header):
`docker compose logs -f backend worker | grep <request_id>`.

## 4. Backup and restore

- **Backup** (daily cron; keeps 14 days, `KEEP_DAYS` to change):
  `15 2 * * * cd /opt/marketlens && infra/scripts/backup.sh /var/backups/marketlens >> /var/log/marketlens-backup.log 2>&1`
  The dump contains all application data: users, settings, encrypted keys, market bars, news, research runs and
  their checkpoints, forecasts, alerts. Copy `/var/backups/marketlens` off the host (rsync/object storage).
  News bundle files (`NEWS_BUNDLE_HOST_DIR`) are source data: back them up separately if they are not reproducible.
- **Restore**: `infra/scripts/restore.sh /var/backups/marketlens/marketlens-YYYYmmdd-HHMMSS.dump`
  (asks for confirmation; `CONFIRM=yes` for automation). It verifies the dump, stops backend and worker, restores in
  one transaction and starts them again; the backend applies newer migrations if the backup is older.
- **Test restores** quarterly on a scratch host: restore the latest dump, sign in, open a recent research report.
- **Development (SQLite)**: `python -m app.scripts.backup_sqlite backup --out backups` /
  `python -m app.scripts.backup_sqlite restore <file>` (stop the app before restoring).

## 5. Provider failures

**Market data** (Settings → Market data providers shows the last error and usage against limits):
- Each asset class has an ordered provider list (Settings → Data routing). If the first provider fails or is rate
  limited, the next one is tried; the UI shows the source and a `stale` badge when data is old.
- Daily/monthly budget exhausted: calls stop until the window resets; raise the limit only within your plan.
- Bad or expired key: re-enter it (encrypted) and press **Test**. Repeated `401/403` in the provider's last error
  means the key or plan, not MarketLens.
- Vendor outage: move another provider up in the routing for the affected asset class, or accept stale data
  (research withholds outlook labels on stale data by design). Run **Schedules → market_sync → Run now** afterwards.

**LLM server** (agent steps fail with a timeout or connection error; Settings → System & audit lists failures):
- Press **Test** on the provider. Timeouts: turn **Thinking** off, lower **Max simultaneous requests**, or raise the
  timeout. Configure a fallback model per agent for resilience.
- Research still completes as *partial* with code-calculated sections; the outlook label is rule-based and does not
  depend on the LLM. Retry partial runs once the LLM is back (button on the run page).

**SEC EDGAR / Alpha Vantage**: fundamentals or macro show as unavailable with the reason; cached values (7/3 days)
are used meanwhile. SEC requires a contact User-Agent (Settings → Data sources).

**On-chain sources** (crypto research): keyless public APIs, cached for 6 hours. If a source is unreachable, that
metric is listed as unavailable in the report and the run continues. Allow these outbound HTTPS hosts through
firewalls or proxies: `mempool.space` (Bitcoin), `api.llama.fi` and `stablecoins.llama.fi` (Ethereum, Solana).

## 6. Worker and scheduler

- Worker down (`marketlens_worker_up == 0`, runs stay *queued*): `docker compose --profile app logs --tail=200 worker`,
  then `docker compose --profile app restart worker`. Interrupted runs are requeued and resume from checkpoints.
- More throughput: raise `WORKER_CONCURRENCY` (bounded by LLM capacity) or run more workers
  (`docker compose --profile app up -d --scale worker=2`); runs are claimed atomically. Only one process should run
  the scheduler: with several workers set `SCHEDULER_ENABLED=false` on all but one.
- A job failing (Settings → Schedules shows the error in the last run's detail): fix the cause (usually a provider),
  then **Run now**. Jobs can be paused there without a restart.

## 7. Security operations

- Users: Settings → Users. Disabling a user, changing the role or resetting the password ends their sessions at once.
  Locked out after 5 failed sign-ins: wait 15 minutes or restart the backend.
- Lost admin access: if another admin exists, they reset the password. Otherwise, on the server:
  `docker compose --profile app exec backend python -c "from app.db.session import get_session_factory; from app.services import auth; from app.models import User; db=get_session_factory()(); u=db.query(User).filter_by(email='ADMIN_EMAIL').one(); auth.update_user(db, u.id, {'password': 'NEW-TEMPORARY-PASSWORD', 'active': True}, 'runbook')"`
  then sign in and choose a new password.
- Rotate `ADMIN_API_TOKEN` / `METRICS_TOKEN`: change `.env`, `docker compose --profile app up -d backend worker`.
- Rotate `MARKETLENS_SECRET_KEY`: stored API keys become unreadable; re-enter them in Settings after the change.
- Audit trail: Settings → System & audit (every settings, user, schedule and sync action with actor and time).
- Dependency audit before each release: `pip-audit` in the backend venv, `npm audit` in `apps/frontend`.

## 8. Incident checklist

1. Scope: which page/feature, since when, which users. Note a `x-request-id` from a failing request.
2. `docker compose ps`; `GET /api/v1/health`; Settings → System & audit; recent job runs.
3. Logs for the request id / time window (`backend`, `worker`, `frontend`).
4. Contain: pause the failing job, disable the failing provider or switch routing, disable a compromised user.
5. Recover: fix, restart the affected service, re-run jobs, retry partial research runs.
6. If data was damaged: restore the latest good backup (section 4); data newer than the backup must be re-fetched.
7. Write down cause, impact and follow-ups.
