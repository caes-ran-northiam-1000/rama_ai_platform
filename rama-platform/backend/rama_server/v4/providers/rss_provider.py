"""Keyless RSS/Atom feed adapter — proof adapter for the news/blog category.

Fetches a configured list of public RSS 2.0 / Atom feeds (news outlets,
blogs, scholarly archives that expose feeds — e.g. arXiv, DOI blogs, SEC
EDGAR full-index is *not* RSS but many journals are) and normalizes entries
into :class:`~.base.SearchHit` objects.

No API key is required. Feeds are fetched with the shared scheme-allowlisted,
size-capped :func:`~.base.fetch_url_bytes` helper (stdlib ``urllib`` under the
hood; if a platform "safe fetch" module becomes importable it can be swapped
in behind the same signature).

Query semantics: RSS feeds are not searchable, so ``SearchRequest.query`` is
applied client-side as a case-insensitive term match over title + summary.
An empty query returns the most recent entries across all feeds. Feeds that
fail are skipped (their exception propagates only if *every* feed fails, so
the registry still sees a failure signal).
"""
from __future__ import annotations

import email.utils
import logging
import re
import xml.etree.ElementTree as ET
from datetime import datetime, UTC
from typing import Any
from collections.abc import Iterable
from urllib.parse import urlparse

from .base import (ProviderError, SearchHit, SearchRequest, fetch_url_bytes,
                   run_blocking, sanitize_error_text, sanitize_url, utcnow)

log = logging.getLogger(__name__)

_DEFAULT_UA = "rama-v4-rss/0.1"

#: RSS 2.0 elements (no namespace) and Atom elements (2005 namespace).
_ATOM_NS = "{http://www.w3.org/2005/Atom}"


def _local(tag: str) -> str:
    """Strip an XML namespace from a tag name."""
    return tag.rsplit("}", 1)[-1]


def _text(el: ET.Element | None) -> str:
    if el is None:
        return ""
    return "".join(el.itertext()).strip()


def _first_text(el: ET.Element, *names: str) -> str:
    for name in names:
        child = el.find(name)
        if child is not None:
            value = _text(child)
            if value:
                return value
    return ""


def _parse_date(raw: str | None) -> datetime | None:
    """Best-effort RSS pubDate (RFC-822) / Atom date (ISO-8601) parsing."""
    if not raw:
        return None
    raw = raw.strip()
    # Atom / ISO-8601 first (also handles 'Z').
    try:
        return datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        pass
    try:
        parsed = email.utils.parsedate_to_datetime(raw)
        if parsed is not None:
            if parsed.tzinfo is None:
                parsed = parsed.replace(tzinfo=UTC)
            return parsed
    except (TypeError, ValueError):
        pass
    return None


def _strip_html(text: str, limit: int = 400) -> str:
    """Crude tag strip for RSS descriptions (many feeds embed HTML)."""
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text[:limit]


def _entry_url(entry: ET.Element) -> str:
    """RSS uses <link>text</link>; Atom uses <link href=.../> or <id>."""
    link = entry.find("link")
    if link is not None:
        href = link.get("href") or _text(link)
        if href:
            return href.strip()
    # Atom alternate link preference
    for child in entry:
        if _local(child.tag) == "link" and child.get("rel", "alternate") == "alternate":
            if child.get("href"):
                return child.get("href").strip()
    return _text(entry.find(f"{_ATOM_NS}id")) or _text(entry.find("id"))


def parse_feed(data: bytes, *, provider_name: str,
               retrieved_at: datetime | None = None) -> list[dict[str, Any]]:
    """Parse RSS 2.0 / Atom bytes into raw entry dicts (no SearchHit yet)."""
    retrieved_at = retrieved_at or utcnow()
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ProviderError(f"feed is not valid XML: {exc}") from None
    tag = _local(root.tag)
    entries: list[dict[str, Any]] = []

    if tag == "rss" or root.find("channel") is not None:
        channel = root.find("channel")
        items = channel.findall("item") if channel is not None else []
        feed_title = _text(channel.find("title")) if channel is not None else ""
        for item in items:
            entries.append({
                "title": _first_text(item, "title") or feed_title or "(untitled)",
                "url": _entry_url(item),
                "snippet": _strip_html(_first_text(item, "description", "summary")),
                "published_at": _parse_date(
                    _first_text(item, "pubDate", "date", "published", "updated")),
            })
    elif tag == "feed":  # Atom
        feed_title = _text(root.find(f"{_ATOM_NS}title")) or _text(root.find("title"))
        for entry in root.findall(f"{_ATOM_NS}entry") or root.findall("entry"):
            summary = (_first_text(entry, f"{_ATOM_NS}summary", "summary")
                       or _first_text(entry, f"{_ATOM_NS}content", "content"))
            entries.append({
                "title": (_first_text(entry, f"{_ATOM_NS}title", "title")
                          or feed_title or "(untitled)"),
                "url": _entry_url(entry),
                "snippet": _strip_html(summary),
                "published_at": _parse_date(
                    _first_text(entry, f"{_ATOM_NS}published", "published",
                                f"{_ATOM_NS}updated", "updated")),
            })
    else:
        raise ProviderError(f"unrecognized feed root element '{tag}'")

    for entry in entries:
        entry["provider"] = provider_name
        entry["retrieved_at"] = retrieved_at
    return entries


def _matches_query(entry: dict[str, Any], terms: list[str]) -> bool:
    if not terms:
        return True
    haystack = f"{entry.get('title', '')} {entry.get('snippet', '')}".casefold()
    return all(term in haystack for term in terms)


class RSSProvider:
    """SearchProvider over a configured set of RSS/Atom feed URLs.

    Parameters
    ----------
    feeds:
        Feed URLs (http/https only). RSS 2.0 and Atom are supported.
    category:
        Registry category — ``"news"`` (default), ``"web_search"`` or
        ``"archive"`` all fit depending on feed content.
    name:
        Registry-unique provider name (default ``"rss"``).
    timeout / max_feed_bytes / max_entries_per_feed:
        Fetch/parse safety limits.
    """

    def __init__(self, feeds: Iterable[str] = (), *, name: str = "rss",
                 category: str = "news", timeout: float = 15.0,
                 max_feed_bytes: int = 2 * 1024 * 1024,
                 max_entries_per_feed: int = 50,
                 user_agent: str = _DEFAULT_UA) -> None:
        self.name = name
        self.category = category
        self.feeds = [f.strip() for f in feeds if f and f.strip()]
        self.timeout = float(timeout)
        self.max_feed_bytes = int(max_feed_bytes)
        self.max_entries_per_feed = int(max_entries_per_feed)
        self.user_agent = user_agent

    # --------------------------------------------------------- protocol --
    async def search(self, request: SearchRequest) -> list[SearchHit]:
        feeds = self._select_feeds(request)
        if not feeds:
            return []
        terms = [t.casefold() for t in request.query.split() if t.strip()]
        per_feed = max(1, self.max_entries_per_feed)
        limit = max(1, request.limit)

        def _work() -> list[SearchHit]:
            hits: list[SearchHit] = []
            errors: list[Exception] = []
            retrieved_at = utcnow()
            for url in feeds:
                try:
                    data = fetch_url_bytes(
                        url, timeout=self.timeout,
                        max_bytes=self.max_feed_bytes,
                        headers={"User-Agent": self.user_agent,
                                 "Accept": "application/rss+xml, application/atom+xml, application/xml, text/xml;q=0.9, */*;q=0.5"})
                    entries = parse_feed(data, provider_name=self.name,
                                         retrieved_at=retrieved_at)
                except ProviderError as exc:
                    log.warning("rss feed %s failed: %s",
                                sanitize_url(url),
                                sanitize_error_text(exc))
                    errors.append(exc)
                    continue
                except Exception as exc:  # noqa: BLE001 - isolate per-feed
                    log.warning("rss feed %s unexpected error: %s",
                                sanitize_url(url),
                                sanitize_error_text(exc))
                    errors.append(exc)
                    continue
                matched = 0
                for entry in entries[:per_feed]:
                    if not _matches_query(entry, terms):
                        continue
                    url_hit = entry.get("url") or ""
                    if not url_hit or urlparse(url_hit).scheme not in {"http", "https"}:
                        continue
                    hits.append(SearchHit(
                        provider=self.name,
                        title=entry["title"][:300],
                        url=url_hit,
                        snippet=entry.get("snippet") or None,
                        retrieved_at=retrieved_at,
                        published_at=entry.get("published_at"),
                        source_id=url,
                    ))
                    matched += 1
                    if matched >= limit:
                        break
                if len(hits) >= limit * len(feeds):
                    break
            if not hits and errors:
                # Every feed failed — surface the first error so the registry
                # records health correctly instead of seeing a silent empty.
                raise errors[0]
            hits.sort(key=lambda h: (h.published_at or h.retrieved_at),
                      reverse=True)
            return hits[:limit]

        return await run_blocking(_work)

    # ----------------------------------------------------------- helpers --
    def _select_feeds(self, request: SearchRequest) -> list[str]:
        """Feeds from options['feeds'] win; else the configured list.

        ``options['feeds']`` lets a caller scope a request to specific feeds
        (validated to http/https). ``options['feed']`` adds one feed.
        """
        opts = request.options or {}
        candidates: list[str] = []
        extra = opts.get("feeds") or opts.get("feed")
        if isinstance(extra, str):
            candidates.append(extra)
        elif isinstance(extra, (list, tuple)):
            candidates.extend(str(f) for f in extra)
        candidates.extend(self.feeds)
        out: list[str] = []
        for url in candidates:
            parsed = urlparse(url)
            if parsed.scheme in {"http", "https"} and parsed.hostname:
                if url not in out:
                    out.append(url)
        return out

    def __repr__(self) -> str:
        return f"RSSProvider(name={self.name!r}, feeds={len(self.feeds)})"
