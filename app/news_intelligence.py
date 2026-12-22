from __future__ import annotations

import asyncio
import hashlib
import html
import json
import re
import statistics
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any

import httpx
from sqlalchemy import func, select
from sqlalchemy.exc import SQLAlchemyError

from app.storage.database import NewsArticleRecord

COINDESK_RSS_URL = "https://www.coindesk.com/arc/outboundfeeds/rss/"
NEWS_SOURCES = {
    "CoinDesk": COINDESK_RSS_URL,
    "Cointelegraph": "https://cointelegraph.com/rss",
    "Decrypt": "https://decrypt.co/feed",
}
MAX_FEED_BYTES = 2_000_000
MAX_ITEMS = 100

ASSET_TERMS = {
    "BTC": ("bitcoin", "btc"),
    "ETH": ("ethereum", "ether", "eth"),
    "BNB": ("binance coin", "bnb"),
    "SOL": ("solana", "sol"),
    "XRP": ("xrp", "ripple"),
    "DOGE": ("dogecoin", "doge"),
    "ADA": ("cardano", "ada"),
    "AVAX": ("avalanche", "avax"),
    "LINK": ("chainlink", "link"),
}
POSITIVE_TERMS = ("approved", "approval", "launch", "surge", "rally", "record high", "inflow", "wins")
NEGATIVE_TERMS = ("hack", "exploit", "breach", "lawsuit", "delist", "halt", "outage", "plunge", "ban")
HIGH_IMPACT_TERMS = ("hack", "exploit", "etf", "sec", "fed", "lawsuit", "ban", "delist", "upgrade", "approval")
INDIRECT_TERMS = ("fed", "rates", "inflation", "jobs report", "dollar", "treasury", "macro")
EVENT_TERMS = {
    "security_incident": ("hack", "exploit", "breach", "attack", "stolen"),
    "regulatory": ("sec", "lawsuit", "regulator", "ban", "approved", "approval", "court"),
    "institutional_flows": ("etf", "inflow", "outflow", "fund", "institutional"),
    "macro": ("fed", "rates", "inflation", "jobs report", "treasury", "dollar"),
    "product_or_listing": ("launch", "listing", "lists", "launches"),
    "protocol_change": ("upgrade", "hard fork", "mainnet", "proposal"),
}


def _plain_text(value: str) -> str:
    value = re.sub(r"<[^>]+>", " ", value or "")
    return re.sub(r"\s+", " ", html.unescape(value)).strip()[:2000]


def _published_at(value: str) -> str | None:
    if not value:
        return None
    try:
        parsed = parsedate_to_datetime(value)
    except (TypeError, ValueError, OverflowError):
        try:
            parsed = datetime.fromisoformat(value)
        except ValueError:
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC).isoformat()


def _contains_term(text: str, term: str) -> bool:
    return bool(re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", text))


def analyze_headline(
    title: str, summary: str, url: str, published_at: str | None, source: str = "CoinDesk"
) -> dict[str, Any]:
    text = f"{title} {summary}".casefold()
    assets = sorted(
        asset
        for asset, terms in ASSET_TERMS.items()
        if any(re.search(rf"(?<![a-z0-9]){re.escape(term)}(?![a-z0-9])", text) for term in terms)
    )
    positive = sum(_contains_term(text, term) for term in POSITIVE_TERMS)
    negative = sum(_contains_term(text, term) for term in NEGATIVE_TERMS)
    sentiment = "positive" if positive > negative else ("negative" if negative > positive else "unclear")
    high_impact = any(_contains_term(text, term) for term in HIGH_IMPACT_TERMS)
    indirect = any(_contains_term(text, term) for term in INDIRECT_TERMS)
    item_id = hashlib.sha256(f"{source.casefold()}|{url or f'{title}|{published_at}'}".encode()).hexdigest()
    event_type = next((kind for kind, terms in EVENT_TERMS.items()
                       if any(_contains_term(text, term) for term in terms)), "general")
    impact_score = min(1.0, (0.6 if high_impact else 0.0) + (0.25 if assets else 0.0)
                       + (0.15 if published_at else 0.0))
    return {
        "item_id": item_id,
        "source": source,
        "title": title,
        "summary": summary,
        "url": url,
        "published_at": published_at,
        "event_time": None,
        "event_time_status": "not_disclosed_by_source",
        "mentioned_assets": assets,
        "affected_assets_confidence": "mention_only" if assets else "none_identified",
        "sentiment": sentiment,
        "sentiment_method": "headline_keyword_heuristic",
        "sentiment_confidence": "low",
        "classification_confidence": round(impact_score, 2),
        "event_type": event_type,
        "expected_direction": sentiment if sentiment != "unclear" else "uncertain",
        "importance": "high" if high_impact and assets else "medium" if high_impact or assets else "low",
        "importance_score": round(impact_score, 2),
        "potential_impact": "potentially_high" if high_impact else "unclassified",
        "impact_type": "indirect_macro" if indirect else ("asset_specific_mention" if assets else "unclassified"),
        "duplicate_status": "unique",
        "duplicate_of": None,
        "market_reaction": {
            "status": "not_measured_no_event_time_or_pre_event_baseline",
            "price_change_pct": None,
            "volume_change_pct": None,
        },
    }


class NewsIntelligenceService:
    """On-demand, source-attributed RSS ingestion with conservative classifications."""

    def __init__(self, client: httpx.AsyncClient | None = None, rest_client=None, database=None) -> None:
        self.client = client or httpx.AsyncClient(timeout=12.0, follow_redirects=True)
        self._owns_client = client is None
        self.rest = rest_client
        self.database = database
        self.items: list[dict[str, Any]] = []
        self.last_refresh_at: str | None = None
        self.last_error: str | None = None
        self.source_status: dict[str, str] = {}
        self.runtime = None

    async def initialize(self, database=None) -> None:
        if database is not None:
            self.database = database
        if self.database is None:
            return
        async with self.database.sessions() as session:
            rows = (await session.scalars(select(NewsArticleRecord).order_by(
                NewsArticleRecord.published_at.desc()).limit(1000))).all()
        self.items = [json.loads(row.payload) for row in rows]

    async def refresh(self) -> dict[str, Any]:
        async def fetch(source: str, url: str):
            try:
                response = await self.client.get(url, headers={"User-Agent": "BMI-NewsIntelligence/1.0"})
                response.raise_for_status()
                if len(response.content) > MAX_FEED_BYTES:
                    raise ValueError("news_feed_too_large")
                self.source_status[source] = "ok"
                return self.parse_feed(response.content, source)
            except (httpx.HTTPError, ValueError, ET.ParseError) as exc:
                self.source_status[source] = type(exc).__name__
                return []

        feeds = await asyncio.gather(*(fetch(source, url) for source, url in NEWS_SOURCES.items()))
        items = self._deduplicate([item for feed in feeds for item in feed])
        if not items and all(status != "ok" for status in self.source_status.values()):
            self.last_error = "all_sources_unavailable"
            raise httpx.TransportError(self.last_error)
        self.items = items
        if self.database is not None:
            await self._persist(items)
            await self._load_merged(limit=1000)
        self.last_error = None
        self.last_refresh_at = datetime.now(UTC).isoformat()
        return self.snapshot()

    async def _persist(self, items: list[dict[str, Any]]) -> None:
        now = datetime.now(UTC)
        async with self.database._write_lock, self.database.sessions() as session:
            for item in items:
                row = await session.get(NewsArticleRecord, item["item_id"])
                published = item.get("published_at")
                parsed = datetime.fromisoformat(published) if published else None
                if row is None:
                    row = NewsArticleRecord(item_id=item["item_id"], source=item["source"],
                                            published_at=parsed, first_seen_at=now, updated_at=now,
                                            payload=json.dumps(item, ensure_ascii=False))
                    session.add(row)
                else:
                    old = json.loads(row.payload)
                    prior_reaction = old.get("market_reaction")
                    old.update(item)
                    if prior_reaction and prior_reaction.get("status") == "measured_association_only":
                        old["market_reaction"] = prior_reaction
                    row.payload = json.dumps(old, ensure_ascii=False)
                    row.updated_at = now
                    if "market_reaction" not in item and old.get("market_reaction"):
                        item["market_reaction"] = old["market_reaction"]
            await session.commit()

    async def _load_merged(self, limit: int = 1000) -> None:
        async with self.database.sessions() as session:
            rows = (await session.scalars(select(NewsArticleRecord).order_by(
                NewsArticleRecord.published_at.desc()).limit(limit))).all()
        self.items = [json.loads(row.payload) for row in rows]

    async def run(self, refresh_seconds: int = 900) -> None:
        """Refresh feeds and route only verified high-impact candidates to review."""
        while self.runtime is not None and self.runtime.running:
            try:
                await self.refresh()
                await self.process_review_candidates(limit=1)
            except asyncio.CancelledError:
                raise
            except (httpx.HTTPError, SQLAlchemyError, ValueError, RuntimeError, OSError,
                    ET.ParseError) as exc:
                self.last_error = type(exc).__name__
            await asyncio.sleep(refresh_seconds)

    async def process_review_candidates(self, limit: int = 1) -> list[dict[str, Any]]:
        if self.runtime is None:
            return []
        now = datetime.now(UTC)
        candidates = []
        for item in self.items:
            if (item.get("importance") != "high" or item.get("duplicate_status") != "unique"
                    or not item.get("mentioned_assets") or item.get("classification_confidence", 0) < 0.85
                    or item.get("review_draft_status") == "queued" or not item.get("published_at")):
                continue
            published_at = datetime.fromisoformat(item["published_at"])
            if (now - published_at).total_seconds() > 2 * 3600:
                continue
            candidates.append(item)
        queued = []
        for item in sorted(candidates, key=lambda x: x["published_at"], reverse=True)[:max(0, limit)]:
            try:
                queued.append(await self.create_review_draft_for_news(item["item_id"]))
            except (httpx.HTTPError, OSError, RuntimeError, ValueError):
                continue
        return queued

    async def create_review_draft_for_news(self, item_id: str) -> dict[str, Any]:
        if self.runtime is None:
            raise ValueError("news_workflow_unavailable")
        item = next((x for x in self.items if x["item_id"] == item_id), None)
        if item is None and self.database is not None:
            async with self.database.sessions() as session:
                row = await session.get(NewsArticleRecord, item_id)
                item = json.loads(row.payload) if row else None
        if item is None:
            raise ValueError("news_item_not_found")
        if item.get("duplicate_status") == "duplicate":
            raise ValueError("duplicate_news_not_eligible")
        if not item.get("mentioned_assets"):
            raise ValueError("news_has_no_mapped_asset")
        report, chart_png = await self.runtime.chart_intelligence.generate(
            f"{item['mentioned_assets'][0]}USDT", "spot", "1h")
        report["image_studio"] = await asyncio.to_thread(
            self.runtime.image_studio.create_chart_cover, report, chart_png)
        draft = await self.runtime.chart_intelligence.create_review_draft(
            self.runtime, report, news_item=item)
        draft_id = draft.get("draft_id") if isinstance(draft, dict) else draft.draft_id
        item["review_draft_status"] = "queued"
        item["review_draft_id"] = draft_id
        await self._save_item(item)
        return {"item_id": item_id, "draft_id": draft_id,
                "review_required": True, "published": False}

    async def _save_item(self, item: dict[str, Any]) -> None:
        if self.database is not None:
            async with self.database._write_lock, self.database.sessions() as session:
                row = await session.get(NewsArticleRecord, item["item_id"])
                if row:
                    row.payload = json.dumps(item, ensure_ascii=False)
                    row.updated_at = datetime.now(UTC)
                    await session.commit()
        self.items = [item if old["item_id"] == item["item_id"] else old for old in self.items]

    async def reaction(self, item_id: str, market_type: str = "spot") -> dict[str, Any]:
        if self.database is not None:
            async with self.database.sessions() as session:
                row = await session.get(NewsArticleRecord, item_id)
                item = json.loads(row.payload) if row else None
        else:
            item = next((value for value in self.items if value["item_id"] == item_id), None)
        if item is None:
            raise ValueError("news_item_not_found")
        published = item.get("published_at")
        if not published or self.rest is None:
            raise ValueError("reaction_source_time_or_market_data_unavailable")
        proxy = datetime.fromisoformat(published).astimezone(UTC)
        start_ms = int((proxy - timedelta(hours=3)).timestamp() * 1000)
        end_ms = int((proxy + timedelta(hours=26)).timestamp() * 1000)
        results = {}
        benchmark_rows = []
        if any(asset != "BTC" for asset in item.get("mentioned_assets", [])):
            try:
                benchmark_rows = await self.rest.klines("BTCUSDT", market_type, "1h", limit=60,
                                                        start_time=start_ms, end_time=end_ms)
            except (httpx.HTTPError, OSError, RuntimeError, ValueError):
                benchmark_rows = []
        for asset in item.get("mentioned_assets", []):
            symbol = f"{asset}USDT"
            try:
                rows = await self.rest.klines(symbol, market_type, "1h", limit=60,
                                               start_time=start_ms, end_time=end_ms)
            except (httpx.HTTPError, OSError, RuntimeError, ValueError):
                results[asset] = {"status": "binance_data_unavailable"}
                continue
            closed = [r for r in rows if len(r) >= 8 and int(r[6]) < int(datetime.now(UTC).timestamp() * 1000)]
            before = [r for r in closed if int(r[6]) <= int(proxy.timestamp() * 1000)]
            if not before:
                results[asset] = {"status": "no_pre_publication_candle"}
                continue
            baseline = float(before[-1][4]); baseline_time = int(before[-1][6])
            windows = {}
            for hours in (1, 4, 24):
                after = [r for r in closed if int(r[6]) >= int((proxy + timedelta(hours=hours)).timestamp() * 1000)]
                future = after[0] if after else None
                if future is None:
                    windows[f"{hours}h"] = None
                    continue
                period = [r for r in closed if baseline_time < int(r[6]) <= int(future[6])]
                returns = [float(period[i][4]) / float(period[i - 1][4]) - 1
                           for i in range(1, len(period)) if float(period[i - 1][4]) > 0]
                before_volume = [r for r in closed if int(r[6]) <= baseline_time][-max(1, hours):]
                post_volume = [r for r in closed if baseline_time < int(r[6]) <= int(future[6])]
                volume_base = sum(float(r[7]) for r in before_volume) / max(1, len(before_volume))
                volume_after = sum(float(r[7]) for r in post_volume) / max(1, len(post_volume))
                windows[f"{hours}h"] = {
                    "end_time": datetime.fromtimestamp(int(future[6]) / 1000, UTC).isoformat(),
                    "return_pct": (float(future[4]) / baseline - 1) * 100,
                    "range_pct": (max(float(r[2]) for r in period) / min(float(r[3]) for r in period) - 1) * 100 if period else 0,
                    "realized_hourly_volatility_pct": statistics.pstdev(returns) * 100 if len(returns) > 1 else None,
                    "mean_quote_volume": volume_after,
                    "quote_volume_change_pct": (volume_after / volume_base - 1) * 100 if volume_base else None,
                }
            measured = {"status": "measured_from_publication_time_proxy",
                        "time_basis": "RSS published_at used as proxy; actual event time may differ",
                        "baseline_close_time": datetime.fromtimestamp(baseline_time / 1000, UTC).isoformat(),
                        "baseline_price": baseline, "windows": windows,
                        "causality_claim": False}
            if asset != "BTC":
                benchmark_closed = [r for r in benchmark_rows if len(r) >= 8 and int(r[6]) < int(datetime.now(UTC).timestamp() * 1000)]
                benchmark_before = [r for r in benchmark_closed if int(r[6]) <= int(proxy.timestamp() * 1000)]
                benchmark_windows = {}
                if benchmark_before:
                    benchmark_base = float(benchmark_before[-1][4])
                    for hours in (1, 4, 24):
                        benchmark_after = [r for r in benchmark_closed if int(r[6]) >= int((proxy + timedelta(hours=hours)).timestamp() * 1000)]
                        benchmark_future = benchmark_after[0] if benchmark_after else None
                        alt_return = windows[f"{hours}h"]["return_pct"] if windows[f"{hours}h"] else None
                        btc_return = (float(benchmark_future[4]) / benchmark_base - 1) * 100 if benchmark_future else None
                        benchmark_windows[f"{hours}h"] = {"return_pct": btc_return,
                            "relative_return_vs_btc_pct_points": alt_return - btc_return
                            if alt_return is not None and btc_return is not None else None}
                measured["benchmark"] = {"symbol": "BTCUSDT",
                    "status": "measured" if benchmark_windows else "binance_data_unavailable",
                    "windows": benchmark_windows}
            results[asset] = measured
        item["market_reaction"] = {"status": "measured_association_only", "assets": results,
                                   "causality_claim": False}
        if self.database is not None:
            async with self.database.sessions() as session:
                row = await session.get(NewsArticleRecord, item_id)
                if row:
                    row.payload = json.dumps(item, ensure_ascii=False)
                    row.updated_at = datetime.now(UTC)
                    await session.commit()
        self.items = [item if x["item_id"] == item_id else x for x in self.items]
        return item["market_reaction"]

    @staticmethod
    def parse_feed(content: bytes, source: str = "CoinDesk") -> list[dict[str, Any]]:
        if b"<!DOCTYPE" in content.upper() or b"<!ENTITY" in content.upper():
            raise ValueError("news_feed_doctype_not_allowed")
        root = ET.fromstring(content)
        rows: list[dict[str, Any]] = []
        for item in root.findall(".//item")[:MAX_ITEMS]:
            fields = {child.tag.rsplit("}", 1)[-1]: (child.text or "") for child in item}
            title, url = _plain_text(fields.get("title", "")), fields.get("link", "").strip()
            if not title or not url.startswith("https://"):
                continue
            summary = _plain_text(fields.get("description", ""))
            rows.append(analyze_headline(title, summary, url, _published_at(fields.get("pubDate", "")), source))
        return rows

    @staticmethod
    def _deduplicate(items: list[dict[str, Any]]) -> list[dict[str, Any]]:
        seen_urls: dict[str, str] = {}
        seen_titles: dict[str, str] = {}
        result = []
        for item in items:
            normalized = re.sub(r"[^a-z0-9]+", " ", item["title"].casefold()).strip()
            duplicate_of = seen_urls.get(item["url"]) or seen_titles.get(normalized)
            if duplicate_of:
                item = {**item, "duplicate_status": "duplicate", "duplicate_of": duplicate_of}
            else:
                seen_urls[item["url"]] = item["item_id"]
                seen_titles[normalized] = item["item_id"]
            result.append(item)
        return result

    def snapshot(self) -> dict[str, Any]:
        return {
            "source": "multiple_publishers",
            "sources": NEWS_SOURCES,
            "source_status": self.source_status,
            "items": self.items,
            "item_count": len(self.items),
            "last_refresh_at": self.last_refresh_at,
            "last_error": self.last_error,
            "market_reaction_note": "RSS publication-time windows are reported as temporal association only; publication time is not necessarily event time and no causal claim is made.",
        }

    def to_ai_summary(self, max_items: int = 15) -> dict:
        """
        ملخص مُقلَّص للأخبار جاهز لتغذية LLM.
        - يستبعد المكررات.
        - يرتب حسب importance_score (الأهم أولًا).
        - يقلّص summary إلى 200 حرف.
        - يعيد dict قابلًا لـ json.dumps.
        """
        raw = list(self.items or [])

        # استبعاد المكررات إن وُجد duplicate_status
        unique = [
            x for x in raw
            if x.get("duplicate_status", "unique") != "duplicate"
        ]
        if not unique:
            unique = raw

        # ترتيب حسب importance_score تنازليًا، ثم published_at
        def _sort_key(x: dict) -> tuple:
            score = x.get("importance_score")
            score = float(score) if isinstance(score, (int, float)) else 0.0
            pub = x.get("published_at") or ""
            return (-score, str(pub))

        unique.sort(key=_sort_key)
        selected = unique[:max_items]

        def _trim_summary(value) -> str:
            text = (value or "").strip()
            return text[:200] if len(text) > 200 else text

        items_out = []
        for x in selected:
            items_out.append({
                "title": x.get("title"),
                "summary": _trim_summary(x.get("summary")),
                "source": x.get("source"),
                "published_at": x.get("published_at"),
                "mentioned_assets": x.get("mentioned_assets", []),
                "sentiment": x.get("sentiment"),
                "event_type": x.get("event_type"),
                "importance": x.get("importance"),
                "importance_score": x.get("importance_score"),
                "impact_type": x.get("impact_type"),
                "potential_impact": x.get("potential_impact"),
                "market_reaction": x.get("market_reaction"),
            })

        return {
            "count": len(items_out),
            "total_available": len(unique),
            "items": items_out,
        }

    async def history(self, limit: int = 100, offset: int = 0) -> dict[str, Any]:
        limit, offset = min(100, max(1, limit)), max(0, offset)
        if self.database is None:
            items = self.items[offset:offset + limit]
            total = len(self.items)
        else:
            async with self.database.sessions() as session:
                total = await session.scalar(select(func.count()).select_from(NewsArticleRecord)) or 0
                rows = (await session.scalars(select(NewsArticleRecord).order_by(
                    NewsArticleRecord.published_at.desc()).offset(offset).limit(limit))).all()
            items = [json.loads(row.payload) for row in rows]
        return {**self.snapshot(), "items": items, "item_count": total,
                "limit": limit, "offset": offset}

    async def close(self) -> None:
        if self._owns_client:
            await self.client.aclose()
