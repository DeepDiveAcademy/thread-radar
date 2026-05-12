"""Reddit scraper using Camoufox (anti-fingerprint browser, no Reddit API creds required).

Hits the public `https://www.reddit.com/r/<sub>/new/.json` endpoint via a real-browser
context so Reddit's unauthenticated rate limiting is much harder to enforce. Camoufox
spoofs fingerprint surface (canvas, WebGL, fonts, screen, navigator, timezone, etc.) and
ships pre-patched Firefox so requests look like a normal logged-out human visiting old
threads. Volume is low (subreddit count × keywords scope) so this stays well below any
realistic abuse thresholds.

Tradeoffs vs PRAW:
  - No Reddit API creds needed — opens immediately for new users.
  - No accounts at risk — all access is unauthenticated browser sessions.
  - Slightly heavier runtime (~3s browser startup per product scan).
  - Lower-fidelity data (no `removed_by_category`, only `removed`/`stickied` flags).
  - Subject to public-page rate limits, mitigated by Camoufox + per-request throttling.
"""

from __future__ import annotations

import json
import logging
from time import time
from typing import Any

from src.config import Config, Product
from src.scrapers.base import Scraper
from src.storage import Thread

logger = logging.getLogger(__name__)


class RedditScraper(Scraper):
    """Camoufox-driven scrape of public Reddit JSON endpoints. No creds required."""

    # Reddit unauthenticated tolerance is roughly 10 req/min from a single IP without
    # auth; 2.5s spacing keeps us comfortable below that even with retries.
    min_request_interval_s = 2.5

    # Per-page navigation timeout. Reddit's JSON endpoint typically responds in <2s
    # but can spike. 20s is generous, keeps a stuck request from hanging the whole scan.
    page_timeout_ms = 20_000

    def __init__(self, cfg: Config):
        super().__init__(cfg)
        self.platform = "reddit"

    def scan(self, product: Product) -> list[Thread]:
        if not product.reddit_subs:
            return []

        # Lazy import so the dep cost is only paid when Reddit scraping actually runs.
        from camoufox.sync_api import Camoufox

        threads: list[Thread] = []
        cutoff = time() - (self.cfg.scrapers.reddit_max_age_hours * 3600)
        skip_user = (self.cfg.founder.reddit_username or "").lower()

        # One browser per product scan. Startup is ~2-3s; reused across all subs for
        # this product. Closes automatically on `with` exit even if scan errors.
        try:
            with Camoufox(headless=True) as browser:
                page = browser.new_page()

                for sub_name in product.reddit_subs:
                    try:
                        self._throttle()
                        sub_threads = self._scan_subreddit(page, product, sub_name, cutoff, skip_user)
                        threads.extend(sub_threads)
                    except Exception as exc:
                        # Per-sub isolation: one bad sub (deleted, private, banned)
                        # never kills the rest of the scan.
                        logger.warning("Reddit error in r/%s: %s", sub_name, exc)
                        continue
        except Exception as exc:
            logger.warning("Camoufox session failed for product %s: %s", product.id, exc)
            return threads

        return threads

    def _scan_subreddit(
        self,
        page: Any,
        product: Product,
        sub_name: str,
        cutoff: float,
        skip_user: str,
    ) -> list[Thread]:
        """Fetch + parse a single subreddit's `new/.json` feed."""
        limit = self.cfg.scrapers.reddit_max_posts_per_sub
        url = f"https://www.reddit.com/r/{sub_name}/new/.json?limit={limit}"

        # Camoufox loads the URL like a browser does — JSON renders inside a <pre> in
        # Firefox, so `document.body.innerText` is the raw JSON string.
        page.goto(url, timeout=self.page_timeout_ms)
        body = page.evaluate("document.body.innerText")

        try:
            data = json.loads(body)
        except json.JSONDecodeError as exc:
            # Reddit serves an HTML error page (rate limit, auth wall, etc.) instead of
            # JSON. Surface as a warning and move on.
            snippet = body[:120].replace("\n", " ") if body else "(empty)"
            logger.warning(
                "Reddit r/%s returned non-JSON (likely rate limited): %s",
                sub_name,
                snippet,
            )
            return []

        children = data.get("data", {}).get("children", []) if isinstance(data, dict) else []
        out: list[Thread] = []

        for child in children:
            d = child.get("data") or {}
            if d.get("stickied") or d.get("removed") or d.get("removed_by"):
                continue

            created_utc = d.get("created_utc") or 0
            if created_utc < cutoff:
                continue

            author = d.get("author") or ""
            if skip_user and author.lower() == skip_user:
                continue

            title = d.get("title") or ""
            selftext = d.get("selftext") or ""
            text = f"{title} {selftext}".lower()
            if not any(kw.lower() in text for kw in product.keywords):
                continue

            permalink = d.get("permalink") or ""
            full_url = f"https://www.reddit.com{permalink}" if permalink else (d.get("url") or "")

            out.append(
                self._make_thread(
                    native_id=d.get("id") or "",
                    product_id=product.id,
                    url=full_url,
                    title=title,
                    body=selftext,
                    author=author or None,
                    score=d.get("score"),
                    comment_count=d.get("num_comments"),
                    created_at=int(created_utc),
                )
            )

        return out
