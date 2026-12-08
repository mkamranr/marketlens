import hmac
import threading
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from starlette.middleware.base import BaseHTTPMiddleware

from app.api.v1 import admin, forecasts, monitoring, research
from app.api.v1 import auth as auth_api
from app.api.v1.routes import public_router, router
from app.core.config import get_settings
from app.core import metrics
from app.core.logging import RequestIdMiddleware, configure_logging
from app.db.session import get_session_factory
from app.services import auth, scheduler
from app.services.research import resume_interrupted, runs_inline

settings = get_settings()
configure_logging(settings.log_level)


@asynccontextmanager
async def lifespan(_: FastAPI):
    with get_session_factory()() as db:
        auth.bootstrap_admin(db)
    # Research runs interrupted by a restart resume from their LangGraph checkpoints (the worker does this itself).
    if runs_inline():
        threading.Thread(target=resume_interrupted, name="resume-research", daemon=True).start()
    stop = scheduler.start() if settings.scheduler_enabled else None
    yield
    if stop:
        stop.set()


app = FastAPI(
    title="MarketLens API",
    version="0.5.0",
    description="Market research and decision-support API. Analysis is uncertain and is not investment advice. "
                "The mock market-data provider serves DEMO (synthetic) data.",
    lifespan=lifespan,
)
SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": "default-src 'none'; frame-ancestors 'none'",
    "Cache-Control": "no-store",
}
UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}
DOCS_PATHS = {"/docs", "/docs/oauth2-redirect", "/redoc"}


class SecurityMiddleware(BaseHTTPMiddleware):
    """Security headers on every response; cross-site state-changing requests are refused.

    Browsers send Origin on POST/PATCH/DELETE. It must be this site (same host:port) or an allowed CORS origin;
    requests without Origin (scripts, curl) rely on authentication alone."""

    async def dispatch(self, request: Request, call_next):
        origin = request.headers.get("origin")
        if (request.method in UNSAFE_METHODS and origin and origin not in settings.cors_origins
                and urlsplit(origin).netloc != request.headers.get("host")):
            response = JSONResponse({"detail": "cross-site request refused"}, status_code=403)
        else:
            response = await call_next(request)
        docs = request.url.path in DOCS_PATHS  # Swagger/ReDoc pages load their assets from a CDN
        for k, v in SECURITY_HEADERS.items():
            if not (docs and k == "Content-Security-Policy"):
                response.headers.setdefault(k, v)
        return response


app.add_middleware(metrics.MetricsMiddleware)
app.add_middleware(SecurityMiddleware)
app.add_middleware(RequestIdMiddleware)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["GET", "POST", "PATCH", "DELETE"], allow_credentials=True,
                   allow_headers=["*"])
app.include_router(public_router)
app.include_router(auth_api.router)
app.include_router(router)
app.include_router(research.router)
app.include_router(forecasts.router)
app.include_router(monitoring.router)
app.include_router(admin.router)


@app.get("/metrics", include_in_schema=False)
def prometheus_metrics(authorization: str | None = Header(None)):
    """Prometheus scrape endpoint; requires `Authorization: Bearer $METRICS_TOKEN` and is off while unset."""
    token = settings.metrics_token
    if not token:
        raise HTTPException(404)
    supplied = (authorization or "").removeprefix("Bearer ").strip()
    if not hmac.compare_digest(supplied.encode(), token.encode()):
        raise HTTPException(401, "invalid metrics token", headers={"WWW-Authenticate": "Bearer"})
    return Response(metrics.render(), media_type="text/plain; version=0.0.4")
