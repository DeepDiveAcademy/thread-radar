"""Bluesky scraper using atproto."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from src.config import Config, Product
from src.scrapers.base import Scraper
from src.storage import Thread

logger = logging.getLogger(__name__)


class BlueskyScraper(Scraper):
    min_request_interval_s = 0.5

    def __init__(self, cfg: Config):
        super().__init__(cfg)
        self.platform = "bluesky"
        self._client = None

        if not cfg.bluesky_handle or not cfg.bluesky_app_password:
            logger.info("Bluesky credentials missing; scraper will be skipped.")
            return

        try:
            from atproto import Client

            self._client = Client()
            self._throttle()
            self._client.login(cfg.bluesky_handle, cfg.bluesky_app_password)
        except Exception as exc:
            logger.warning("Bluesky auth failed: %s", exc)
            self._client = None

    def scan(self, product: Product) -> list[Thread]:
        threads: list[Thread] = []
        if self._client is None:
            return threads

        limit = self.cfg.scrapers.bluesky_max_results_per_keyword

        for keyword in product.keywords:
            try:
                self._throttle()
                resp = self._with_retry(
                    lambda: self._client.app.bsky.feed.search_posts(
                        {"q": keyword, "limit": limit}
                    )
                )
            except Exception as exc:
                logger.warning("Bluesky search error for '%s': %s", keyword, exc)
                continue

            for post in resp.posts:
                text = post.record.text
                if not any(kw.lower() in text.lower() for kw in product.keywords):
                    continue

                # Build bsky.app URL from at-uri
                uri = post.uri
                url = uri
                try:
                    # at://did:plc:.../app.bsky.feed.post/<rkey>
                    parts = uri.split("/")
                    rkey = parts[-1]
                    handle = post.author.handle
                    url = f"https://bsky.app/profile/{handle}/post/{rkey}"
                except Exception:
                    pass

                created_at = 0
                try:
                    dt = datetime.fromisoformat(
                        post.indexed_at.replace("Z", "+00:00")
                    )
                    created_at = int(dt.timestamp())
                except (ValueError, AttributeError):
                    pass

                threads.append(
                    self._make_thread(
                        native_id=uri,
                        product_id=product.id,
                        url=url,
                        title=text[:80],
                        body=text,
                        author=post.author.handle,
                        score=post.like_count or 0,
                        comment_count=post.reply_count or 0,
                        created_at=created_at,
                    )
                )

        return threads
