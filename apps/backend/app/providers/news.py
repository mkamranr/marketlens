"""News source adapters. Only sources listed in config/news.yaml are used (allowlist).

- mock:   deterministic, clearly labelled demo headlines (no network).
- rss:    RSS 2.0 / Atom feeds parsed with defusedxml (safe against XML attacks).
- bundle: offline .7z archives named news_bundle_YYYY_MM_DD_HH_MM.7z holding 1-3 parquet files.
"""

import hashlib
import logging
import re
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path, PurePosixPath
from zoneinfo import ZoneInfo

import httpx
import pandas as pd
import py7zr
from defusedxml import ElementTree

log = logging.getLogger(__name__)

BUNDLE_NAME = re.compile(r"^news_bundle_(\d{4})_(\d{2})_(\d{2})_(\d{2})_(\d{2})\.7z$")
MAX_FEED_BYTES = 5 * 1024 * 1024
MAX_PARQUET_FILES = 3


@dataclass
class RawNews:
    title: str
    url: str | None
    publisher: str | None
    published_at: datetime | None  # tz-aware UTC
    summary: str | None = None
    content: str | None = None
    language: str | None = None
    external_id: str | None = None
    instrument_symbols: list[str] = field(default_factory=list)  # explicit tags from the source, if any
    meta: dict = field(default_factory=dict)


# ---------------------------------------------------------------- mock

_TEMPLATES = [
    ("{name} draws attention as analysts weigh the sector outlook",
     "Market commentators discussed {name} and its sector this session. No company announcement was made."),
    ("Trading volume in {name} shifts ahead of scheduled economic data",
     "Participants adjusted positions in {name} before upcoming macroeconomic releases. Views were mixed."),
    ("{name}: commentary highlights both upside and downside risks",
     "Several commentators noted possible catalysts for {name} as well as valuation and macro risks."),
]


def fetch_mock(instruments: list[dict], now: datetime | None = None) -> list[RawNews]:
    """Three synthetic headlines per instrument for each of the last 3 days. Labelled [DEMO]."""
    now = now or datetime.now(timezone.utc)
    out = []
    for inst in instruments:
        for day in range(3):
            d = (now - timedelta(days=day)).date()
            for n, (title, body) in enumerate(_TEMPLATES):
                published = datetime(d.year, d.month, d.day, 8 + 3 * n, tzinfo=timezone.utc)
                if published > now:
                    continue
                out.append(RawNews(
                    title=f"[DEMO] {title.format(name=inst['name'])}",
                    url=f"https://demo.marketlens.invalid/{inst['symbol']}/{d.isoformat()}/{n}",
                    publisher="MarketLens Demo Feed", published_at=published,
                    summary=f"[DEMO] {body.format(name=inst['name'])} This is synthetic text for development only.",
                    language="en", instrument_symbols=[inst["symbol"]], meta={"demo": True}))
    return out


# ---------------------------------------------------------------- rss / atom

def _text(el, path: str, ns: dict | None = None) -> str | None:
    found = el.find(path, ns or {})
    return found.text.strip() if found is not None and found.text else None


def _parse_date(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        dt = parsedate_to_datetime(value)
    except (TypeError, ValueError):
        try:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
        except ValueError:
            return None
    return (dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)).astimezone(timezone.utc)


def parse_feed(xml: bytes) -> list[RawNews]:
    root = ElementTree.fromstring(xml)
    atom = {"a": "http://www.w3.org/2005/Atom"}
    if root.tag.endswith("rss") or root.find("channel") is not None:
        channel = root.find("channel")
        publisher = _text(channel, "title")
        return [RawNews(title=_text(i, "title") or "(untitled)", url=_text(i, "link"), publisher=publisher,
                        published_at=_parse_date(_text(i, "pubDate")), summary=_text(i, "description"),
                        external_id=_text(i, "guid")) for i in channel.findall("item")]
    if root.tag == "{http://www.w3.org/2005/Atom}feed":
        publisher = _text(root, "a:title", atom)
        out = []
        for e in root.findall("a:entry", atom):
            link = e.find("a:link[@rel='alternate']", atom)
            if link is None:  # Elements without children are falsy, so no `or` here
                link = e.find("a:link", atom)
            out.append(RawNews(title=_text(e, "a:title", atom) or "(untitled)",
                               url=link.get("href") if link is not None else None, publisher=publisher,
                               published_at=_parse_date(_text(e, "a:published", atom) or _text(e, "a:updated", atom)),
                               summary=_text(e, "a:summary", atom) or _text(e, "a:content", atom),
                               external_id=_text(e, "a:id", atom)))
        return out
    raise ValueError("unrecognized feed format (expected RSS 2.0 or Atom)")


def fetch_rss(url: str, transport: httpx.BaseTransport | None = None) -> list[RawNews]:
    if not url.startswith(("https://", "http://")):
        raise ValueError("feed URL must be http(s)")
    with httpx.Client(timeout=15, follow_redirects=True, max_redirects=3, transport=transport,
                      headers={"User-Agent": "MarketLens/0.2 (news reader)"}) as client:
        with client.stream("GET", url) as r:
            r.raise_for_status()
            body = b""
            for chunk in r.iter_bytes():
                body += chunk
                if len(body) > MAX_FEED_BYTES:
                    raise ValueError("feed exceeds size limit")
    return parse_feed(body)


# ---------------------------------------------------------------- offline bundles

def list_bundles(directory: Path) -> list[Path]:
    if not directory.is_dir():
        return []
    return sorted(p for p in directory.iterdir() if p.is_file() and BUNDLE_NAME.match(p.name))


def _naive_to_utc(value, tz: str) -> datetime | None:
    if value is None or (isinstance(value, float) and pd.isna(value)) or value == "":
        return None
    ts = pd.Timestamp(value)
    if pd.isna(ts):
        return None
    ts = ts.tz_localize(ZoneInfo(tz)) if ts.tzinfo is None else ts
    return ts.tz_convert("UTC").to_pydatetime()


def _str(row: dict, key: str) -> str | None:
    v = row.get(key)
    if v is None or (isinstance(v, float) and pd.isna(v)):
        return None
    v = str(v).strip()
    return v or None


def read_bundle(path: Path, tz: str = "UTC") -> tuple[list[RawNews], list[str]]:
    """Extract parquet members to a private temp dir and map rows to RawNews. Returns (items, warnings)."""
    warnings = []
    with tempfile.TemporaryDirectory(prefix="mlbundle_") as tmp, py7zr.SevenZipFile(path, mode="r") as archive:
        names = [n for n in archive.getnames() if n.lower().endswith(".parquet")]
        safe = [n for n in names if not PurePosixPath(n).is_absolute() and ".." not in PurePosixPath(n).parts]
        if len(safe) != len(names):
            warnings.append(f"{len(names) - len(safe)} archive member(s) with unsafe paths ignored")
        if not safe:
            raise ValueError("bundle contains no parquet files")
        if len(safe) > MAX_PARQUET_FILES:
            warnings.append(f"bundle has {len(safe)} parquet files (expected at most {MAX_PARQUET_FILES})")
        archive.extract(path=tmp, targets=safe)
        root = Path(tmp).resolve()
        frames = []
        for n in safe:
            f = (root / n).resolve()
            if root not in f.parents:
                continue
            frames.append(pd.read_parquet(f))
    df = pd.concat(frames, ignore_index=True)
    if "title" not in df.columns:
        raise ValueError("parquet files have no 'title' column")

    items = []
    for row in df.to_dict("records"):
        title = _str(row, "title")
        if not title:
            continue
        keywords = row.get("keywords")
        collected = _naive_to_utc(row.get("collected_at"), tz)
        items.append(RawNews(
            title=title, url=_str(row, "url"),
            publisher=_str(row, "publisher_name") or _str(row, "source"),
            published_at=_naive_to_utc(row.get("published"), tz),
            summary=_str(row, "summary"), content=_str(row, "content"), language=_str(row, "language"),
            external_id=_str(row, "id"),
            meta={k: v for k, v in {
                "bundle": path.name, "author": _str(row, "author"), "category": _str(row, "category"),
                "source_domain": _str(row, "source"), "publisher_country": _str(row, "publisher_country"),
                "publisher_region": _str(row, "publisher_region"), "publisher_bias": _str(row, "publisher_bias"),
                "content_source": _str(row, "content_source"),
                "collected_at": collected.isoformat() if collected else None,
                "keywords": [str(k) for k in keywords] if keywords is not None and len(keywords) else None,
            }.items() if v}))
    return items, warnings


def content_hash(*parts: str | None) -> str:
    return hashlib.sha256("|".join(p or "" for p in parts).encode()).hexdigest()
