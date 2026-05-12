"""Hacker News scraper using the public Algolia search API."""

from __future__ import annotations

import logging
from time import time

import requests

from src.config import Config, Product
from src.scrapers.base import Scraper
from src.storage import Thread

logger = logging.getLogger(__name__)


class HackerNewsScraper(Scraper):
    min_request_interval_s = 0.5

    def __init__(self, cfg: Config):
        super().__init__(cfg)
        self.platform = "hackernews"

    def scan(self, product: Product) -> list[Thread]:
        threads: list[Thread] = []
        cutoff = time() - (self.cfg.scrapers.hn_max_age_hours * 3600)
        limit = self.cfg.scrapers.hn_max_results_per_keyword

        for keyword in product.keywords:
            try:
                self._throttle()
                resp = self._with_retry(
                    lambda: requests.get(
                        "https://hn.algolia.com/api/v1/search_by_date",
                        params={
                            "query": keyword,
                            "tags": "story",
                            "hitsPerPage": limit,
                        },
                        timeout=30,
                    )
                )
                resp.raise_for_status()
                data = resp.json()
            except requests.RequestException as exc:
                logger.warning("HN request failed for keyword '%s': %s", keyword, exc)
                continue

            for hit in data.get("hits", []):
                created_at = hit.get("created_at_i") or 0
                if created_at < cutoff:
                    continue

                object_id = hit["objectID"]
                title = hit.get("title") or ""
                body = hit.get("story_text") or hit.get("comment_text") or ""
                text = f"{title} {body}"
                if not any(kw.lower() in text.lower() for kw in product.keywords):
                    continue

                threads.append(
                    self._make_thread(
                        native_id=object_id,
                        product_id=product.id,
                        url=f"https://news.ycombinator.com/item?id={object_id}",
                        title=title,
                        body=body,
                        author=hit.get("author"),
                        score=hit.get("points") or 0,
                        comment_count=hit.get("num_comments") or 0,
                        created_at=created_at,
                    )
                )

        return threads
