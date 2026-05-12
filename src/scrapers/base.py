"""Abstract base class for all scrapers."""

from __future__ import annotations

import random
import time
from abc import ABC, abstractmethod
from typing import Callable, TypeVar

from src.config import Config, Product
from src.storage import Thread

T = TypeVar("T")


class Scraper(ABC):
    """Platform-specific thread scraper."""

    # Subclasses can override
    min_request_interval_s: float = 1.0
    max_retries: int = 3

    _last_request_ts: float = 0.0

    def __init__(self, cfg: Config):
        self.cfg = cfg
        self.platform: str = ""

    @abstractmethod
    def scan(self, product: Product) -> list[Thread]:
        """Return a list of Thread objects for *product*."""
        ...

    def _throttle(self) -> None:
        """Sleep so successive requests are at least min_request_interval_s apart."""
        elapsed = time.monotonic() - self._last_request_ts
        if elapsed < self.min_request_interval_s:
            time.sleep(self.min_request_interval_s - elapsed + random.uniform(0, 0.1))
        self._last_request_ts = time.monotonic()

    def _with_retry(self, fn: Callable[[], T]) -> T:
        """Run fn with exponential backoff on 429 / 503 / network errors."""
        last_exc: Exception | None = None
        for attempt in range(self.max_retries):
            try:
                return fn()
            except Exception as exc:
                last_exc = exc
                # Retry on rate-limit or server-error status codes
                status = getattr(exc, "response", None)
                status_code = getattr(status, "status_code", None) if status else None
                if status_code in (429, 503, 502, 504) or status_code is None:
                    delay = min(2**attempt + random.uniform(0, 1), 30)
                    time.sleep(delay)
                else:
                    raise
        raise last_exc  # type: ignore[misc]

    def _make_thread(
        self,
        *,
        native_id: str,
        product_id: str,
        url: str,
        title: str,
        body: str = "",
        author: str | None = None,
        score: int | None = None,
        comment_count: int | None = None,
        created_at: int = 0,
    ) -> Thread:
        return Thread(
            id=Thread.make_id(self.platform, native_id),
            platform=self.platform,
            native_id=native_id,
            product_id=product_id,
            url=url,
            title=title,
            body=body,
            author=author,
            score=score,
            comment_count=comment_count,
            created_at=created_at,
        )
