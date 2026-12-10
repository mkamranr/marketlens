"""News ingestion: sync configured sources, normalize, de-duplicate, link to instruments, and read back."""

import html
import logging
import re
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

import yaml
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import REPO_ROOT, get_settings
from app.models import IngestedFile, Instrument, NewsArticle, NewsInstrumentLink, SystemSetting
from app.providers import news as sources
from app.providers.news import RawNews

log = logging.getLogger(__name__)

SYNC_KEY = "news_sync"
EXCERPT_CHARS = 1500
TRACKING_PARAMS = re.compile(r"^(utm_|fbclid$|gclid$|mc_|ref$)")


def load_news_config() -> dict:
    with open(get_settings().config_dir / "news.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def bundle_dir(source: dict) -> Path:
    configured = get_settings().news_bundle_dir or Path(source.get("directory", "./data/news_bundles"))
    return configured if configured.is_absolute() else REPO_ROOT / configured


# ---------------------------------------------------------------- normalization

_SCRIPT = re.compile(r"<(script|style)\b.*?</\1\s*>", re.S | re.I)
_TAG = re.compile(r"<[^>]+>")


def clean_text(value: str | None, limit: int | None = None) -> str | None:
    """Strip HTML (incl. script/style), unescape entities and collapse whitespace."""
    if not value:
        return None
    text = html.unescape(_TAG.sub(" ", _SCRIPT.sub(" ", value)))
    text = re.sub(r"\s+", " ", text).strip()
    if limit and len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0] + " …"
    return text or None


def canonical_url(url: str | None) -> str | None:
    if not url:
        return None
    parts = urlsplit(url.strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        return None
    query = urlencode([(k, v) for k, v in parse_qsl(parts.query) if not TRACKING_PARAMS.match(k.lower())])
    path = parts.path.rstrip("/") or "/"
    return urlunsplit((parts.scheme.lower(), parts.netloc.lower(), path, query, ""))


def article_hash(item: RawNews, canon: str | None) -> str:
    if canon:
        return sources.content_hash(canon)
    day = item.published_at.date().isoformat() if item.published_at else ""
    return sources.content_hash(re.sub(r"\W+", " ", item.title.lower()).strip(), item.publisher or "", day)


# ---------------------------------------------------------------- instrument linking

@lru_cache(maxsize=512)
def _pattern(term: str, case_sensitive: bool) -> re.Pattern:
    return re.compile(rf"(?<![\w]){re.escape(term)}(?![\w])", 0 if case_sensitive else re.I)


def match_instruments(title: str, body: str, instruments: list[Instrument]) -> list[tuple[str, float, str]]:
    """Whole-word matches of aliases (case-insensitive) and symbols (case-sensitive, >=3 chars, not all digits)."""
    out = []
    for inst in instruments:
        terms = [(a, False) for a in (inst.meta or {}).get("aliases", [])]
        if len(inst.symbol) >= 3 and not inst.symbol.isdigit():  # "0700" would match times like "0700 GMT"
            terms.append((inst.symbol, True))
        if any(_pattern(t, cs).search(title) for t, cs in terms):
            out.append((inst.id, 1.0, "title_mention"))
        elif body and any(_pattern(t, cs).search(body) for t, cs in terms):
            out.append((inst.id, 0.6, "body_mention"))
    return out


# ---------------------------------------------------------------- ingestion

def ingest(db: Session, source: dict, items: list[RawNews]) -> int:
    instruments = list(db.scalars(select(Instrument).where(Instrument.active.is_(True))))
    by_symbol = {i.symbol: i.id for i in instruments}
    prepared = {}
    for item in items:
        canon = canonical_url(item.url)
        h = article_hash(item, canon)
        prepared.setdefault(h, (item, canon))
    if not prepared:
        return 0
    existing = set(db.scalars(select(NewsArticle.content_hash).where(NewsArticle.content_hash.in_(list(prepared)))))
    now = datetime.now(timezone.utc)
    added = 0
    for h, (item, canon) in prepared.items():
        if h in existing:
            continue
        title = clean_text(item.title, 1000) or "(untitled)"
        summary = clean_text(item.summary, 2000)
        excerpt = clean_text(item.content, EXCERPT_CHARS)
        art = NewsArticle(source_id=source["id"], external_id=item.external_id, title=title, url=item.url,
                          canonical_url=canon, publisher=clean_text(item.publisher, 200), published_at=item.published_at,
                          retrieved_at=now, language=item.language, content_hash=h, summary=summary, excerpt=excerpt,
                          trust_tier=source.get("trust_tier", "secondary"),
                          license_metadata={"retention": "excerpt_only", "excerpt_chars": EXCERPT_CHARS},
                          meta=item.meta)
        db.add(art)
        db.flush()
        links = {iid: (score, rel) for iid, score, rel in match_instruments(title, f"{summary or ''} {excerpt or ''}", instruments)}
        for sym in item.instrument_symbols:
            if sym in by_symbol:
                links[by_symbol[sym]] = (1.0, "provider_tag")
        for iid, (score, rel) in links.items():
            db.add(NewsInstrumentLink(news_id=art.id, instrument_id=iid, relevance_score=score, relation_type=rel))
        added += 1
    db.commit()
    return added


def _sync_bundles(db: Session, source: dict) -> tuple[int, list[str]]:
    added, notes = 0, []
    done = set(db.scalars(select(IngestedFile.name).where(IngestedFile.source_id == source["id"],
                                                         IngestedFile.status == "ok")))
    for path in sources.list_bundles(bundle_dir(source)):
        if path.name in done:
            continue
        try:
            items, warnings = sources.read_bundle(path, source.get("timezone", "UTC"))
            n = ingest(db, source, items)
            db.merge(IngestedFile(name=path.name, source_id=source["id"], articles_added=n, status="ok",
                                  detail="; ".join(warnings) or None, processed_at=datetime.now(timezone.utc)))
            added += n
            notes += [f"{path.name}: {w}" for w in warnings]
        except Exception as e:  # one bad bundle must not block the others
            db.rollback()
            log.warning("bundle failed", extra={"extra_fields": {"bundle": path.name, "error": str(e)}})
            db.merge(IngestedFile(name=path.name, source_id=source["id"], articles_added=0, status="error",
                                  detail=str(e)[:2000], processed_at=datetime.now(timezone.utc)))
            notes.append(f"{path.name}: {e}")
        db.commit()
    return added, notes


def sync_source(db: Session, source: dict) -> dict:
    started = datetime.now(timezone.utc)
    try:
        if source["type"] == "mock":
            instruments = [{"symbol": i.symbol, "name": i.name}
                           for i in db.scalars(select(Instrument).where(Instrument.active.is_(True)))]
            added, notes = ingest(db, source, sources.fetch_mock(instruments)), []
        elif source["type"] == "rss":
            added, notes = ingest(db, source, sources.fetch_rss(source["url"])), []
        elif source["type"] == "bundle":
            added, notes = _sync_bundles(db, source)
        else:
            raise ValueError(f"unknown news source type '{source['type']}'")
        status = {"status": "ok", "added": added, "notes": notes}
    except Exception as e:
        db.rollback()
        log.warning("news sync failed", extra={"extra_fields": {"source": source["id"], "error": str(e)}})
        status = {"status": "error", "added": 0, "error": str(e)[:500]}
    status["last_sync"] = started.isoformat()
    row = db.get(SystemSetting, SYNC_KEY) or SystemSetting(key=SYNC_KEY, value_json={})
    row.value_json = {**(row.value_json or {}), source["id"]: status}
    db.merge(row)
    db.commit()
    return status


def sync_all(db: Session, max_age: timedelta | None = None) -> dict:
    """Sync every enabled source; with max_age, skip sources synced more recently than that."""
    state = (db.get(SystemSetting, SYNC_KEY).value_json if db.get(SystemSetting, SYNC_KEY) else {}) or {}
    now = datetime.now(timezone.utc)
    results = {}
    for source in load_news_config()["sources"]:
        if not source.get("enabled"):
            continue
        last = state.get(source["id"], {}).get("last_sync")
        if max_age and last and now - datetime.fromisoformat(last) < max_age:
            results[source["id"]] = {**state[source["id"]], "skipped": "recently synced"}
            continue
        results[source["id"]] = sync_source(db, source)
    return results


def sources_status(db: Session) -> list[dict]:
    state = (db.get(SystemSetting, SYNC_KEY).value_json if db.get(SystemSetting, SYNC_KEY) else {}) or {}
    out = []
    for s in load_news_config()["sources"]:
        entry = {"id": s["id"], "type": s["type"], "enabled": bool(s.get("enabled")),
                 "trust_tier": s.get("trust_tier"), "url": s.get("url"), "last": state.get(s["id"])}
        if s["type"] == "bundle":
            d = bundle_dir(s)
            files = {f.name: f for f in db.scalars(select(IngestedFile).where(IngestedFile.source_id == s["id"]))}
            entry["directory"] = str(d)
            entry["bundles"] = [{"name": p.name, "status": files[p.name].status if p.name in files else "pending",
                                 "articles_added": files[p.name].articles_added if p.name in files else None,
                                 "detail": files[p.name].detail if p.name in files else None}
                                for p in sources.list_bundles(d)]
        out.append(entry)
    return out


def articles_for(db: Session, instrument_id: str, days: int = 30, limit: int = 20) -> list[tuple[NewsArticle, NewsInstrumentLink]]:
    since = datetime.now(timezone.utc) - timedelta(days=days)
    stmt = (select(NewsArticle, NewsInstrumentLink)
            .join(NewsInstrumentLink, NewsInstrumentLink.news_id == NewsArticle.id)
            .where(NewsInstrumentLink.instrument_id == instrument_id, NewsArticle.published_at >= since)
            .order_by(NewsInstrumentLink.relevance_score.desc(), NewsArticle.published_at.desc())
            .limit(limit))
    return [(a, link) for a, link in db.execute(stmt).all()]

