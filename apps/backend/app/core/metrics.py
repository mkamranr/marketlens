"""Prometheus metrics: HTTP traffic from middleware, plus research/scheduler/worker state read at scrape time."""

import time

from prometheus_client import CollectorRegistry, Counter, Histogram, generate_latest
from prometheus_client.core import GaugeMetricFamily
from sqlalchemy import func, select
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

REGISTRY = CollectorRegistry()
REQUESTS = Counter("marketlens_http_requests_total", "HTTP requests", ["method", "route", "status"], registry=REGISTRY)
LATENCY = Histogram("marketlens_http_request_seconds", "HTTP request latency", ["route"], registry=REGISTRY,
                    buckets=(0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30))


class MetricsMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        route = getattr(request.scope.get("route"), "path", "unmatched")  # template, e.g. /research/{run_id}
        REQUESTS.labels(request.method, route, str(response.status_code)).inc()
        LATENCY.labels(route).observe(time.perf_counter() - start)
        return response


class StateCollector:
    """Reads current state from the database on every scrape."""

    def collect(self):
        from app.db.session import get_session_factory
        from app.models import JobRun, ResearchRun
        from app.services import research, scheduler

        with get_session_factory()() as db:
            runs = GaugeMetricFamily("marketlens_research_runs", "Research runs by status", labels=["status"])
            for status, n in db.execute(select(ResearchRun.status, func.count()).group_by(ResearchRun.status)):
                runs.add_metric([status], n)
            yield runs

            w = research.worker_status(db)
            yield GaugeMetricFamily("marketlens_research_queue_length", "Queued research runs", value=w["queued_runs"])
            if "alive" in w:
                yield GaugeMetricFamily("marketlens_worker_up", "1 if a research worker reported in the last minute",
                                        value=int(w["alive"]))

            ok = GaugeMetricFamily("marketlens_job_last_success", "1 if the job's last finished run succeeded", labels=["job"])
            last = GaugeMetricFamily("marketlens_job_last_run_timestamp_seconds", "Start of the job's last run", labels=["job"])
            for name in scheduler.JOBS:
                r = db.scalar(select(JobRun).where(JobRun.job == name, JobRun.status != "running")
                              .order_by(JobRun.started_at.desc()).limit(1))
                if r:
                    ok.add_metric([name], int(r.status == "ok"))
                    last.add_metric([name], r.started_at.timestamp())
            yield ok
            yield last


REGISTRY.register(StateCollector())


def render() -> bytes:
    return generate_latest(REGISTRY)
