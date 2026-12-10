"""Seed providers, instruments and initial LLM config from config/, then backfill daily history.

Usage: python -m app.scripts.seed   (idempotent)
"""

import logging

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.logging import configure_logging
from app.db.session import get_session_factory
from app.models import DataProvider, Instrument
from app.providers.registry import load_provider_config
from app.services.llm_config import seed_llm
from app.services.market_data import ensure_history

log = logging.getLogger("marketlens.seed")


def seed(db: Session, backfill: bool = True) -> None:
    for p in load_provider_config()["providers"]:
        row = db.get(DataProvider, p["id"])
        if row is None:  # enabled flag, keys and settings are admin-managed after the first seed
            row = DataProvider(id=p["id"], enabled=p.get("enabled", True), settings={})
            db.add(row)
        row.provider_type, row.description, row.license_metadata = p["type"], p.get("description"), p.get("license", {})

    with open(get_settings().config_dir / "instruments.seed.yaml", encoding="utf-8") as f:
        entries = yaml.safe_load(f)["instruments"]
    for e in entries:
        inst = db.scalar(select(Instrument).where(Instrument.symbol == e["symbol"],
                                                  Instrument.exchange == e["exchange"]))
        if inst is None:
            inst = Instrument(symbol=e["symbol"], exchange=e["exchange"])
            db.add(inst)
        inst.name = e["name"]
        inst.asset_class = e["asset_class"]
        inst.provider_symbol = e.get("provider_symbol", e["symbol"])
        inst.currency = e["currency"]
        inst.timezone = e["timezone"]
        inst.sector = e.get("sector")
        inst.industry = e.get("industry")
        inst.meta = {"aliases": e.get("aliases", []), **({"mock": e["mock"]} if "mock" in e else {}),
                     **({"symbols": e["symbols"]} if "symbols" in e else {})}
        inst.active = e.get("active", True)
    db.commit()
    seed_llm(db)

    if backfill:
        for inst in db.scalars(select(Instrument).where(Instrument.active.is_(True))):
            ensure_history(db, inst)
            log.info("history ready", extra={"extra_fields": {"symbol": inst.symbol}})


if __name__ == "__main__":
    configure_logging(get_settings().log_level)
    with get_session_factory()() as session:
        seed(session)
