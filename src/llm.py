"""Thin Anthropic SDK wrapper with prompt-caching support."""

from __future__ import annotations

import logging
from typing import Callable

import anthropic

from src.config import Config

logger = logging.getLogger(__name__)

_ClientType = anthropic.Anthropic


class _LazyClient:
    """Lazy-initialise the Anthropic client so Config can be loaded first."""

    _instance: anthropic.Anthropic | None = None

    @classmethod
    def get(cls, cfg: Config | None = None) -> anthropic.Anthropic:
        if cls._instance is None:
            key = cfg.anthropic_api_key if cfg else ""
            cls._instance = anthropic.Anthropic(api_key=key)
        return cls._instance


CompleteFn = Callable[..., str]


def complete(
    system: list[dict] | str,
    messages: list[dict],
    model: str | None = None,
    max_tokens: int = 1024,
    cfg: Config | None = None,
) -> str:
    """Call Anthropic and return assistant text.

    *system* may be a plain string or a list of content blocks.  When passed as a
    list you can attach ``cache_control={"type": "ephemeral"}`` to individual
    blocks for prompt caching.
    """
    client = _LazyClient.get(cfg)
    resolved_model = model or (cfg.model if cfg else "claude-sonnet-4-5")

    kwargs: dict = {
        "model": resolved_model,
        "max_tokens": max_tokens,
        "messages": messages,
    }

    if isinstance(system, list):
        kwargs["system"] = system
    else:
        kwargs["system"] = system

    try:
        response = client.messages.create(**kwargs)
    except anthropic.APIError as exc:
        logger.warning("Anthropic API error: %s", exc)
        return ""

    text_parts: list[str] = []
    for block in response.content:
        if getattr(block, "type", None) == "text" and hasattr(block, "text"):
            text_parts.append(block.text)
    return "".join(text_parts)
