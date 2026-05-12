"""Tests for the YouTube comment scraper."""

from __future__ import annotations

from datetime import datetime, timezone
from time import time
from unittest.mock import MagicMock, patch

from src.config import Config, Founder, FilterConfig, Product, ScraperConfig
from src.scrapers.youtube_scraper import YouTubeScraper


def _make_cfg(**overrides) -> Config:
    return Config(
        products=[
            Product(
                id="example",
                name="Example",
                url="https://example.com",
                one_liner="Test app",
                keywords=overrides.pop("keywords", ["test keyword", "another keyword"]),
            )
        ],
        founder=Founder(name="Founder", youtube_channel_id="UC_FOUNDER"),
        youtube_api_key=overrides.pop("youtube_api_key", "test-key"),
        filter=FilterConfig(),
        scrapers=ScraperConfig(),
        **overrides,
    )


def _search_response(video_id: str, title: str = "Test Video") -> dict:
    return {
        "items": [
            {
                "id": {"videoId": video_id},
                "snippet": {
                    "title": title,
                    "publishedAt": datetime.now(timezone.utc)
                    .replace(microsecond=0)
                    .isoformat()
                    .replace("+00:00", "Z"),
                },
            }
        ]
    }


def _comment_item(
    comment_id: str,
    text: str,
    author: str = "User",
    author_channel_id: str = "UC_123",
    like_count: int = 3,
    reply_count: int = 1,
) -> dict:
    return {
        "snippet": {
            "topLevelComment": {
                "id": comment_id,
                "snippet": {
                    "textDisplay": text,
                    "authorDisplayName": author,
                    "authorChannelId": {"value": author_channel_id},
                    "likeCount": like_count,
                    "publishedAt": datetime.now(timezone.utc)
                    .replace(microsecond=0)
                    .isoformat()
                    .replace("+00:00", "Z"),
                },
            },
            "totalReplyCount": reply_count,
        }
    }


def _comment_threads_response(items: list[dict]) -> dict:
    return {"items": items}


def _mock_get_side_effect(url: str, **kwargs) -> MagicMock:
    resp = MagicMock()
    resp.status_code = 200
    resp.raise_for_status.return_value = None

    if "search" in url:
        resp.json.return_value = _search_response("vid1", "Keyword Test")
    elif "commentThreads" in url:
        resp.json.return_value = _comment_threads_response(
            [
                _comment_item("c1", "I have a problem with test keyword every night"),
                _comment_item("c2", "This is just a short generic comment here"),
            ]
        )
    else:
        resp.json.return_value = {}

    return resp


class TestYouTubeScraper:
    def test_no_api_key_returns_empty(self):
        """Without an API key the scraper should short-circuit."""
        cfg = _make_cfg(youtube_api_key="")
        scraper = YouTubeScraper(cfg)
        product = cfg.products[0]

        with patch("src.scrapers.youtube_scraper.requests.get") as mock_get:
            result = scraper.scan(product)

        assert result == []
        mock_get.assert_not_called()

    def test_happy_path_keyword_filter(self):
        """Only comments matching product keywords become Threads."""
        cfg = _make_cfg(keywords=["test keyword"])
        scraper = YouTubeScraper(cfg)
        product = cfg.products[0]

        with patch(
            "src.scrapers.youtube_scraper.requests.get",
            side_effect=_mock_get_side_effect,
        ):
            result = scraper.scan(product)

        assert len(result) == 1
        thread = result[0]
        assert thread.platform == "youtube"
        assert thread.native_id == "c1"
        assert "test keyword" in thread.body.lower()
        assert thread.author == "User"
        assert thread.score == 3
        assert thread.comment_count == 1
        assert thread.url == "https://www.youtube.com/watch?v=vid1&lc=c1"

    def test_founder_skip(self):
        """Comments from the founder's own channel are skipped."""
        cfg = _make_cfg(keywords=["test keyword"])
        scraper = YouTubeScraper(cfg)
        product = cfg.products[0]

        def side_effect(url: str, **kwargs) -> MagicMock:
            resp = MagicMock()
            resp.status_code = 200
            resp.raise_for_status.return_value = None
            if "search" in url:
                resp.json.return_value = _search_response("vid1")
            elif "commentThreads" in url:
                resp.json.return_value = _comment_threads_response(
                    [
                        _comment_item(
                            "c1",
                            "I have a problem with test keyword every night",
                            author_channel_id="UC_FOUNDER",
                        ),
                    ]
                )
            else:
                resp.json.return_value = {}
            return resp

        with patch(
            "src.scrapers.youtube_scraper.requests.get", side_effect=side_effect
        ):
            result = scraper.scan(product)

        assert result == []

    def test_bad_video_isolation(self):
        """One failing video should not kill threads from the next video."""
        cfg = _make_cfg(keywords=["test keyword"])
        scraper = YouTubeScraper(cfg)
        product = cfg.products[0]

        call_count = 0

        def side_effect(url: str, **kwargs) -> MagicMock:
            nonlocal call_count
            call_count += 1
            resp = MagicMock()
            resp.raise_for_status.return_value = None

            if "search" in url:
                resp.status_code = 200
                resp.json.return_value = {
                    "items": [
                        {
                            "id": {"videoId": "bad_vid"},
                            "snippet": {
                                "title": "Bad",
                                "publishedAt": datetime.now(timezone.utc)
                                .replace(microsecond=0)
                                .isoformat()
                                .replace("+00:00", "Z"),
                            },
                        },
                        {
                            "id": {"videoId": "good_vid"},
                            "snippet": {
                                "title": "Good",
                                "publishedAt": datetime.now(timezone.utc)
                                .replace(microsecond=0)
                                .isoformat()
                                .replace("+00:00", "Z"),
                            },
                        },
                    ]
                }
            elif "commentThreads" in url:
                video_id = kwargs.get("params", {}).get("videoId", "")
                if video_id == "bad_vid":
                    resp.status_code = 404
                    resp.raise_for_status.side_effect = Exception("Not Found")
                else:
                    resp.status_code = 200
                    resp.json.return_value = _comment_threads_response(
                        [
                            _comment_item(
                                "c_good",
                                "test keyword is out of control lately",
                            ),
                        ]
                    )
            else:
                resp.status_code = 200
                resp.json.return_value = {}

            return resp

        with patch(
            "src.scrapers.youtube_scraper.requests.get", side_effect=side_effect
        ):
            result = scraper.scan(product)

        assert len(result) == 1
        assert result[0].native_id == "c_good"

    def test_comments_disabled_returns_empty(self):
        """A 403 response should be treated as comments disabled and skipped."""
        cfg = _make_cfg(keywords=["test keyword"])
        scraper = YouTubeScraper(cfg)
        product = cfg.products[0]

        def side_effect(url: str, **kwargs) -> MagicMock:
            resp = MagicMock()
            resp.raise_for_status.return_value = None
            if "search" in url:
                resp.status_code = 200
                resp.json.return_value = _search_response("vid1")
            elif "commentThreads" in url:
                resp.status_code = 403
                resp.json.return_value = {
                    "error": {
                        "errors": [{"reason": "commentsDisabled"}],
                    }
                }
            else:
                resp.status_code = 200
                resp.json.return_value = {}
            return resp

        with patch(
            "src.scrapers.youtube_scraper.requests.get", side_effect=side_effect
        ):
            result = scraper.scan(product)

        assert result == []
