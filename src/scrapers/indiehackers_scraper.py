"""Indie Hackers scraper via RSS."""

from __future__ import annotations

import hashlib
import logging
import time

import feedparser

from src.config import Config, Product
from src.scrapers.base import Scraper
from src.storage import Thread

logger = logging.getLogger(__name__)


class IndieHackersScraper(Scraper):
    min_request_interval_s = 2.0

    def __init__(self, cfg: Config):
        super().__init__(cfg)
        self.platform = "indiehackers"

    def scan(self, product: Product) -> list[Thread]:
        threads: list[Thread] = []
        feed_url = self.cfg.scrapers.indiehackers_feed

        try:
            self._throttle()
            parsed = feedparser.parse(feed_url)
        except Exception as exc:
            logger.warning("IndieHackers feed error: %s", exc)
            return threads

        for entry in parsed.entries:
            title = entry.get("title") or ""
            summary = entry.get("summary") or ""
            text = f"{title} {summary}"
            if not any(kw.lower() in text.lower() for kw in product.keywords):
                continue

            native_id = entry.get("id") or ""
            link = entry.get("link") or ""
            if not native_id and link:
                native_id = hashlib.sha256(link.encode()).hexdigest()[:16]

            created_at = 0
            if hasattr(entry, "published_parsed") and entry.published_parsed:
                try:
                    created_at = int(time.mktime(entry.published_parsed))
                except (TypeError, OverflowError):
                    pass

            threads.append(
                self._make_thread(
                    native_id=native_id,
                    product_id=product.id,
                    url=link,
                    title=title,
                    body=summary,
                    author=entry.get("author"),
                    created_at=created_at,
                )
            )

        return threads
