import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import admin, forecasts, research
from app.api.v1.routes import router
from app.core.config import get_settings
from app.core.logging import RequestIdMiddleware, configure_logging
from app.services.research import resume_interrupted

settings = get_settings()
configure_logging(settings.log_level)


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Research runs interrupted by a restart resume from their LangGraph checkpoints.
    threading.Thread(target=resume_interrupted, name="resume-research", daemon=True).start()
    yield


app = FastAPI(
    title="MarketLens API",
    version="0.3.0",
    description="Market research and decision-support API. Analysis is uncertain and is not investment advice. "
                "The mock market-data provider serves DEMO (synthetic) data.",
    lifespan=lifespan,
)
app.add_middleware(RequestIdMiddleware)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["GET", "POST", "PATCH"],
                   allow_headers=["*"])
app.include_router(router)
app.include_router(research.router)
app.include_router(forecasts.router)
app.include_router(admin.router)
