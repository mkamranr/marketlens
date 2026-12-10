from datetime import datetime, timezone
from pathlib import Path

import pandas as pd
import py7zr
import pytest
from sqlalchemy import select

from app.models import IngestedFile, Instrument, NewsArticle, NewsInstrumentLink
from app.providers import news as P
from app.services import news as N

UTC = timezone.utc


def test_clean_text_strips_html_and_scripts():
    raw = '<p>Rates <b>rose</b> &amp; fell</p><script>alert("x")</script><style>p{}</style>'
    assert N.clean_text(raw) == "Rates rose & fell"
    assert N.clean_text("word " * 50, limit=20).endswith("…")


def test_canonical_url_drops_tracking_and_fragments():
    assert N.canonical_url("HTTPS://Example.COM/a/b/?utm_source=x&id=5#frag") == "https://example.com/a/b?id=5"
    assert N.canonical_url("javascript:alert(1)") is None
    assert N.canonical_url(None) is None


def test_match_instruments_uses_whole_words(db):
    instruments = list(db.scalars(select(Instrument)))
    sym = {i.id: i.symbol for i in instruments}

    def matched(title, body=""):
        return {sym[i]: rel for i, _, rel in N.match_instruments(title, body, instruments)}

    assert matched("Apple unveils new chips") == {"AAPL": "title_mention"}
    assert matched("Pineapple prices and Applebee's earnings") == {}
    assert matched("Markets wrap", "Nvidia and TSLA moved") == {"NVDA": "body_mention", "TSLA": "body_mention"}
    assert "TSLA" not in matched("tsla lowercase is not a ticker mention")
    assert matched("S&P 500 closes higher") == {"SPY": "title_mention"}
    assert matched("Markets open at 0700 GMT") == {}  # numeric tickers (Tencent 0700) match by alias only
    assert matched("Tencent shares rise") == {"0700": "title_mention"}


def test_ingest_deduplicates_by_canonical_url(db):
    src = {"id": "test-src", "trust_tier": "secondary"}
    item = P.RawNews(title="Microsoft reports results", url="https://news.test/msft?utm_medium=rss",
                     publisher="Test Wire", published_at=datetime(2026, 12, 1, tzinfo=UTC), summary="<b>Microsoft</b> beat.")
    dup = P.RawNews(title="Microsoft reports results (updated)", url="https://news.test/msft#top",
                    publisher="Test Wire", published_at=datetime(2026, 12, 1, tzinfo=UTC))
    assert N.ingest(db, src, [item, dup]) == 1
    assert N.ingest(db, src, [item]) == 0
    art = db.scalar(select(NewsArticle).where(NewsArticle.canonical_url == "https://news.test/msft"))
    assert art.summary == "Microsoft beat." and art.trust_tier == "secondary"
    link = db.scalar(select(NewsInstrumentLink).where(NewsInstrumentLink.news_id == art.id))
    assert db.get(Instrument, link.instrument_id).symbol == "MSFT"


RSS = b"""<?xml version="1.0"?><rss version="2.0"><channel><title>Fed News</title>
<item><title>Rate decision</title><link>https://fed.test/a</link><description>&lt;p&gt;Held&lt;/p&gt;</description>
<pubDate>Wed, 03 Dec 2026 19:00:00 GMT</pubDate><guid>a1</guid></item></channel></rss>"""

ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom"><title>SEC</title>
<entry><title>Order issued</title><link href="https://sec.test/x"/><id>x1</id>
<published>2026-12-02T10:00:00-05:00</published><summary>Summary text</summary></entry></feed>"""


def test_parse_rss_and_atom():
    r = P.parse_feed(RSS)[0]
    assert (r.title, r.url, r.publisher, r.external_id) == ("Rate decision", "https://fed.test/a", "Fed News", "a1")
    assert r.published_at == datetime(2026, 12, 3, 19, tzinfo=UTC)
    a = P.parse_feed(ATOM)[0]
    assert a.url == "https://sec.test/x" and a.published_at == datetime(2026, 12, 2, 15, tzinfo=UTC)


def test_parse_feed_rejects_xml_entity_expansion():
    bomb = b'<?xml version="1.0"?><!DOCTYPE x [<!ENTITY a "aaaa"><!ENTITY b "&a;&a;">]><rss><channel><title>&b;</title></channel></rss>'
    with pytest.raises(Exception):
        P.parse_feed(bomb)


def _bundle(directory: Path, name: str, frames: list[pd.DataFrame]) -> Path:
    path = directory / name
    with py7zr.SevenZipFile(path, "w") as z:
        for i, df in enumerate(frames):
            tmp = directory / f"part{i}.parquet"
            df.to_parquet(tmp)
            z.write(tmp, f"rss_part_{i}.parquet")
            tmp.unlink()
    return path


def _frame(n: int, prefix: str) -> pd.DataFrame:
    return pd.DataFrame({
        "id": [f"{prefix}{i}" for i in range(n)],
        "title": [f"Tesla factory update {prefix}{i}" for i in range(n)],
        "url": [f"https://wire.test/{prefix}/{i}" for i in range(n)],
        "summary": ["Tesla said output rose."] * n, "content": ["Tesla said output rose. More text."] * n,
        "published": ["2026-12-05T13:00:10"] * n, "collected_at": ["2026-12-05T13:06:12.72"] * n,
        "publisher_name": ["Wire"] * n, "source": ["wire.test"] * n, "language": ["en"] * n,
        "keywords": [["tesla", "ev"]] * n})


def test_read_bundle_maps_columns_and_localizes_naive_timestamps(tmp_path):
    path = _bundle(tmp_path, "news_bundle_2026_12_05_13_10.7z", [_frame(2, "a"), _frame(1, "b")])
    items, warnings = P.read_bundle(path, tz="Asia/Dubai")
    assert len(items) == 3 and warnings == []
    first = items[0]
    assert first.published_at == datetime(2026, 12, 5, 9, 0, 10, tzinfo=UTC)  # 13:00 Dubai = 09:00 UTC
    assert first.publisher == "Wire" and first.meta["keywords"] == ["tesla", "ev"]
    assert first.meta["bundle"] == path.name


def test_read_bundle_without_parquet_fails(tmp_path):
    path = tmp_path / "news_bundle_2026_12_05_13_10.7z"
    with py7zr.SevenZipFile(path, "w") as z:
        z.writestr(b"hello", "readme.txt")
    with pytest.raises(ValueError, match="no parquet"):
        P.read_bundle(path)


def test_bundle_sync_is_idempotent_and_records_errors(db):
    directory = N.bundle_dir({"directory": "unused"})
    _bundle(directory, "news_bundle_2026_12_05_13_10.7z", [_frame(2, "c")])
    (directory / "news_bundle_2026_12_06_08_00.7z").write_bytes(b"not a 7z file")
    (directory / "random.7z").write_bytes(b"ignored: name does not match")
    src = {"id": "bundles-test", "type": "bundle", "trust_tier": "secondary", "timezone": "UTC"}
    first = N.sync_source(db, src)
    assert first["status"] == "ok" and first["added"] == 2
    assert any("news_bundle_2026_12_06_08_00.7z" in n for n in first["notes"])
    files = {f.name: f.status for f in db.scalars(select(IngestedFile).where(IngestedFile.source_id == "bundles-test"))}
    assert files == {"news_bundle_2026_12_05_13_10.7z": "ok", "news_bundle_2026_12_06_08_00.7z": "error"}
    assert N.sync_source(db, src)["added"] == 0
