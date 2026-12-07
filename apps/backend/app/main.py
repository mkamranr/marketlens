from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.routes import router
from app.core.config import get_settings
from app.core.logging import RequestIdMiddleware, configure_logging

settings = get_settings()
configure_logging(settings.log_level)

app = FastAPI(
    title="MarketLens API",
    version="0.1.0",
    description="Market research and decision-support API. Forecasts are uncertain and are not "
                "investment advice. Phase 1 serves DEMO (synthetic) market data only.",
)
app.add_middleware(RequestIdMiddleware)
app.add_middleware(CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["GET"],
                   allow_headers=["*"])
app.include_router(router)
