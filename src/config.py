"""Config loader. Reads products.yaml + .env. Single source of truth."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent


@dataclass
class Product:
    id: str
    name: str
    url: str
    one_liner: str
    keywords: list[str]
    reddit_subs: list[str] = field(default_factory=list)
    voice_notes: str = ""
    off_topic_signals: list[str] = field(default_factory=list)


@dataclass
class Founder:
    name: str = ""
    reddit_username: str = ""
    youtube_channel_id: str = ""


@dataclass
class FilterConfig:
    min_score: int = 6
    draft_threshold: int = 7


@dataclass
class ScraperConfig:
    reddit_max_posts_per_sub: int = 25
    reddit_max_age_hours: int = 48
    hn_max_results_per_keyword: int = 20
    hn_max_age_hours: int = 72
    indiehackers_feed: str = "https://www.indiehackers.com/feed.xml"
    lobsters_feed: str = "https://lobste.rs/rss"
    bluesky_max_results_per_keyword: int = 25
    youtube_max_videos_per_keyword: int = 5
    youtube_max_comments_per_video: int = 30
    youtube_max_age_hours: int = 168


@dataclass
class Config:
    products: list[Product]
    founder: Founder
    filter: FilterConfig
    scrapers: ScraperConfig
    # secrets pulled from env
    anthropic_api_key: str = ""
    reddit_client_id: str = ""
    reddit_client_secret: str = ""
    reddit_user_agent: str = ""
    bluesky_handle: str = ""
    bluesky_app_password: str = ""
    youtube_api_key: str = ""
    model: str = "claude-sonnet-4-5"

    def product(self, product_id: str) -> Product | None:
        return next((p for p in self.products if p.id == product_id), None)


def _load_yaml(path: Path) -> dict[str, Any]:
    with path.open() as f:
        return yaml.safe_load(f) or {}


def load_config(products_path: Path | None = None) -> Config:
    """Load config from disk + env. Errors loud if products.yaml missing."""
    load_dotenv(ROOT / ".env")

    products_path = products_path or (ROOT / "config" / "products.yaml")
    if not products_path.exists():
        raise FileNotFoundError(
            f"{products_path} not found. Copy config/products.example.yaml to "
            f"config/products.yaml and fill in your products."
        )

    raw = _load_yaml(products_path)

    products = [
        Product(
            id=p["id"],
            name=p["name"],
            url=p.get("url", ""),
            one_liner=p.get("one_liner") or "",
            keywords=p.get("keywords") or [],
            reddit_subs=p.get("reddit_subs") or [],
            voice_notes=p.get("voice_notes") or "",
            off_topic_signals=p.get("off_topic_signals") or [],
        )
        for p in raw.get("products", [])
        if p.get("keywords")  # skip product entries that have no keywords yet
    ]

    founder_raw = raw.get("founder") or {}
    founder = Founder(
        name=founder_raw.get("name", ""),
        reddit_username=founder_raw.get("reddit_username", "") or "",
        youtube_channel_id=founder_raw.get("youtube_channel_id", "") or "",
    )

    filter_raw = raw.get("filter") or {}
    filter_cfg = FilterConfig(
        min_score=filter_raw.get("min_score", 6),
        draft_threshold=filter_raw.get("draft_threshold", 7),
    )

    s = raw.get("scrapers") or {}
    scrapers = ScraperConfig(
        reddit_max_posts_per_sub=s.get("reddit", {}).get("max_posts_per_sub", 25),
        reddit_max_age_hours=s.get("reddit", {}).get("max_age_hours", 48),
        hn_max_results_per_keyword=s.get("hackernews", {}).get("max_results_per_keyword", 20),
        hn_max_age_hours=s.get("hackernews", {}).get("max_age_hours", 72),
        indiehackers_feed=s.get("indiehackers", {}).get(
            "feed", "https://www.indiehackers.com/feed.xml"
        ),
        lobsters_feed=s.get("lobsters", {}).get("feed", "https://lobste.rs/rss"),
        bluesky_max_results_per_keyword=s.get("bluesky", {}).get("max_results_per_keyword", 25),
        youtube_max_videos_per_keyword=s.get("youtube", {}).get("max_videos_per_keyword", 5),
        youtube_max_comments_per_video=s.get("youtube", {}).get("max_comments_per_video", 30),
        youtube_max_age_hours=s.get("youtube", {}).get("max_age_hours", 168),
    )

    return Config(
        products=products,
        founder=founder,
        filter=filter_cfg,
        scrapers=scrapers,
        anthropic_api_key=os.getenv("ANTHROPIC_API_KEY", ""),
        reddit_client_id=os.getenv("REDDIT_CLIENT_ID", ""),
        reddit_client_secret=os.getenv("REDDIT_CLIENT_SECRET", ""),
        reddit_user_agent=os.getenv(
            "REDDIT_USER_AGENT", "thread-radar by u/anonymous"
        ),
        bluesky_handle=os.getenv("BLUESKY_HANDLE", ""),
        bluesky_app_password=os.getenv("BLUESKY_APP_PASSWORD", ""),
        youtube_api_key=os.getenv("YOUTUBE_API_KEY", ""),
        model=os.getenv("RADAR_MODEL", "claude-sonnet-4-5"),
    )
