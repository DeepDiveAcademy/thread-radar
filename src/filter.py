"""AI relevance scorer. Returns a 0-10 score + one-line reason per thread."""

from __future__ import annotations

import json
import logging
from time import time

from src.config import Product
from src.llm import CompleteFn
from src.storage import Thread

logger = logging.getLogger(__name__)


def _build_product_context(product: Product) -> dict:
    """Return a system content block describing the product.

    Kept as a pure helper so *filter* and *drafter* emit IDENTICAL bytes
    for the cache key to hit.
    """
    body = (
        f"Product: {product.name}\n"
        f"URL: {product.url}\n"
        f"One-liner: {product.one_liner}\n"
    )
    if product.off_topic_signals:
        body += "Off-topic signals:\n" + "\n".join(
            f"  - {s}" for s in product.off_topic_signals
        )
    if product.voice_notes:
        body += f"\nVoice notes: {product.voice_notes}"
    return {
        "type": "text",
        "text": body,
        "cache_control": {"type": "ephemeral"},
    }


def _build_system_prompt(product: Product) -> list[dict]:
    """Two-part system prompt: cached product context + uncached rubric."""
    product_block = _build_product_context(product)
    rubric = (
        "You are a relevance filter for a founder who wants to engage honestly "
        "in online communities.\n\n"
        "For each thread, decide how relevant it is to the product above.\n\n"
        "Scoring guide:\n"
        "  9-10: OP is explicitly looking for a tool that solves what this product does. "
        "Founder reply would be obviously welcome.\n"
        "  7-8: Topic adjacent. Reply with the product as one option among several would be valued.\n"
        "  5-6: Tangentially relevant. A reply might be useful but is borderline self-promo.\n"
        "  0-4: Off-topic, off-topic_signal hit, thread saturated, or community hostile to product mentions.\n\n"
        "Output format - return JSON ONLY, no prose, no markdown:\n"
        '{"score": int 0-10, "reason": "<=120 char string"}'
    )
    return [product_block, {"type": "text", "text": rubric}]


def score_thread(
    thread: Thread, product: Product, llm: CompleteFn
) -> tuple[int, str]:
    """Score *thread* for relevance to *product*.

    Returns (score, one_line_reason).
    """
    system = _build_system_prompt(product)

    body_preview = thread.body
    if len(body_preview) > 1500:
        body_preview = body_preview[:1500] + "..."

    age_hours = max(0, int((time() - thread.created_at) / 3600)) if thread.created_at else 0

    user_msg = (
        f"Platform: {thread.platform}\n"
        f"Sub/Forum: {thread.product_id}\n"  # product_id context
        f"Title: {thread.title}\n"
        f"Body: {body_preview}\n"
        f"Comments: {thread.comment_count or 0}\n"
        f"Age (hours): {age_hours}\n"
    )

    response_text = llm(system=system, messages=[{"role": "user", "content": user_msg}])

    if not response_text:
        return 0, "llm_error"

    # Try to extract JSON even if wrapped in markdown fences
    raw = response_text.strip()
    if raw.startswith("```json"):
        raw = raw[7:]
    elif raw.startswith("```"):
        raw = raw[3:]
    if raw.endswith("```"):
        raw = raw[:-3]
    raw = raw.strip()

    try:
        data = json.loads(raw)
        score = int(data.get("score", 0))
        reason = str(data.get("reason", ""))[:120]
        score = max(0, min(10, score))
        return score, reason
    except (json.JSONDecodeError, ValueError, TypeError) as exc:
        logger.warning("Failed to parse filter JSON (%s): %s", exc, response_text[:200])
        return 0, "parse_error"
