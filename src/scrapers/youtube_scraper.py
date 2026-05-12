"""YouTube comment scraper using the YouTube Data API v3.

Quota math (free tier = 10,000 units/day):
- search.list costs 100 units per call.
- commentThreads.list costs 1 unit per call.
- With default settings (5 videos/keyword, 30 comments/video, 168h age),
  a single product with 10 keywords costs:
  10 * 100 + 10 * 5 * 1 = 1,050 units.
  Well within the free tier for daily scans across a small portfolio.

Only top-level comments are fetched (replies are ignored for V1).
Comments are matched against product keywords post-hoc because YouTube
search matches video metadata, not comment text.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from time import time
from typing import Any

import requests

from src.config import Config, Product
from src.scrapers.base import Scraper
from src.storage import Thread

logger = logging.getLogger(__name__)

_SEARCH_URL = "https://www.googleapis.com/youtube/v3/search"
_COMMENT_THREADS_URL = "https://www.googleapis.com/youtube/v3/commentThreads"


class YouTubeScraper(Scraper):
    """Read-only scraper for YouTube comment threads via Data API v3."""

    min_request_interval_s = 0.2

    def __init__(self, cfg: Config):
        super().__init__(cfg)
        self.platform = "youtube"

    def scan(self, product: Product) -> list[Thread]:
        if not self.cfg.youtube_api_key:
            return []

        threads: list[Thread] = []
        cutoff = time() - (self.cfg.scrapers.youtube_max_age_hours * 3600)
        skip_channel = self.cfg.founder.youtube_channel_id or ""
        max_videos = self.cfg.scrapers.youtube_max_videos_per_keyword
        max_comments = self.cfg.scrapers.youtube_max_comments_per_video

        for keyword in product.keywords:
            try:
                self._throttle()
                videos = self._with_retry(
                    lambda: self._search_videos(keyword, max_videos, cutoff)
                )
            except Exception as exc:
                logger.warning("YouTube search error for '%s': %s", keyword, exc)
                continue

            for video in videos:
                try:
                    self._throttle()
                    video_threads = self._with_retry(
                        lambda: self._fetch_comments(
                            video, product, cutoff, skip_channel, max_comments
                        )
                    )
                    threads.extend(video_threads)
                except Exception as exc:
                    logger.warning(
                        "YouTube comment fetch error for video %s: %s",
                        video.get("id", "?"),
                        exc,
                    )
                    continue

        return threads

    def _search_videos(
        self, keyword: str, max_results: int, cutoff: float
    ) -> list[dict[str, Any]]:
        """Call search.list and return a list of video dicts with id and title."""
        published_after = (
            datetime.fromtimestamp(cutoff, tz=timezone.utc)
            .replace(microsecond=0)
            .isoformat()
            .replace("+00:00", "Z")
        )
        params = {
            "key": self.cfg.youtube_api_key,
            "q": keyword,
            "part": "snippet",
            "type": "video",
            "order": "relevance",
            "maxResults": max_results,
            "publishedAfter": published_after,
            "relevanceLanguage": "en",
        }
        resp = requests.get(_SEARCH_URL, params=params, timeout=15)
        resp.raise_for_status()
        data = resp.json()

        # Handle quotaExceeded early so we don't keep burning retries
        if data.get("error", {}).get("errors", [{}])[0].get("reason") == "quotaExceeded":
            logger.critical("YouTube API quota exceeded -- stopping scan.")
            raise RuntimeError("quotaExceeded")

        out: list[dict[str, Any]] = []
        for item in data.get("items", []):
            vid = item.get("id", {}).get("videoId")
            if not vid:
                continue
            snippet = item.get("snippet", {})
            out.append(
                {
                    "id": vid,
                    "title": snippet.get("title", ""),
                    "published_at": snippet.get("publishedAt", ""),
                }
            )
        return out

    def _fetch_comments(
        self,
        video: dict[str, Any],
        product: Product,
        cutoff: float,
        skip_channel: str,
        max_results: int,
    ) -> list[Thread]:
        """Call commentThreads.list and map top-level comments to Threads."""
        params = {
            "key": self.cfg.youtube_api_key,
            "videoId": video["id"],
            "part": "snippet",
            "order": "relevance",
            "maxResults": max_results,
            "textFormat": "plainText",
        }
        resp = requests.get(_COMMENT_THREADS_URL, params=params, timeout=15)

        # Gracefully skip videos with comments disabled or that are deleted
        if resp.status_code == 403:
            logger.warning(
                "Comments disabled for video %s (%s)", video["id"], video.get("title", "")
            )
            return []
        if resp.status_code == 404:
            logger.warning(
                "Video %s not found or deleted (%s)", video["id"], video.get("title", "")
            )
            return []

        resp.raise_for_status()
        data = resp.json()

        if data.get("error", {}).get("errors", [{}])[0].get("reason") == "quotaExceeded":
            logger.critical("YouTube API quota exceeded -- stopping scan.")
            raise RuntimeError("quotaExceeded")

        out: list[Thread] = []
        for item in data.get("items", []):
            top = item.get("snippet", {}).get("topLevelComment", {}).get("snippet", {})
            if not top:
                continue

            comment_id = (
                item.get("snippet", {})
                .get("topLevelComment", {})
                .get("id", "")
            )
            if not comment_id:
                continue

            author_channel = top.get("authorChannelId", {}).get("value", "")
            if skip_channel and author_channel == skip_channel:
                continue

            comment_text = top.get("textDisplay", "")
            if len(comment_text) < 20:
                continue

            # Post-filter: comment must contain at least one product keyword
            if not any(kw.lower() in comment_text.lower() for kw in product.keywords):
                continue

            published_at = top.get("publishedAt", "")
            created_at = 0
            try:
                dt = datetime.fromisoformat(published_at.replace("Z", "+00:00"))
                created_at = int(dt.timestamp())
            except (ValueError, AttributeError):
                pass

            if created_at < cutoff:
                continue

            like_count = top.get("likeCount", 0) or 0
            total_replies = item.get("snippet", {}).get("totalReplyCount", 0) or 0

            out.append(
                self._make_thread(
                    native_id=comment_id,
                    product_id=product.id,
                    url=f"https://www.youtube.com/watch?v={video['id']}&lc={comment_id}",
                    title=video.get("title", "")[:80],
                    body=comment_text,
                    author=top.get("authorDisplayName"),
                    score=int(like_count),
                    comment_count=int(total_replies),
                    created_at=created_at,
                )
            )

        return out
