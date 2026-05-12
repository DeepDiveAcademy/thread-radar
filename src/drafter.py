"""Founder-voice reply drafter."""

from __future__ import annotations

import logging

from src.config import Founder, Product
from src.filter import _build_product_context
from src.llm import CompleteFn
from src.storage import Thread

logger = logging.getLogger(__name__)


def _build_voice_rules() -> dict:
    """Return cached voice-rules system block."""
    return {
        "type": "text",
        "text": (
            "Voice rules for every draft:\n"
            "  1. Open with explicit founder disclosure: "
            "'I'm the dev of <Product Name>' or 'Disclosure: I built X'. "
            "Pick one per draft.\n"
            "  2. Lead with genuine value addressing OP's actual question, "
            "BEFORE mentioning the product.\n"
            "  3. Mention the product as ONE option, never the only one. "
            "If a competitor is genuinely better for OP's specific case, say so.\n"
            "  4. Match the platform's voice register: concise + technical for "
            "HN/Lobsters; warmer + first-person for r/digitalminimalism / r/getdisciplined; etc.\n"
            "  5. No emojis. No exclamation marks unless quoting OP.\n"
            "  6. No em dashes (use commas, periods, or sentences). Hard rule.\n"
            "  7. 80-220 words. No more.\n"
            "  8. End with a question for OP only if it is natural. Never tack one on.\n"
        ),
        "cache_control": {"type": "ephemeral"},
    }


def draft_reply(
    thread: Thread, product: Product, founder: Founder, llm: CompleteFn
) -> str:
    """Draft a founder-voice reply for *thread*.

    Returns the draft text directly (no wrappers).
    """
    system: list[dict] = [
        _build_product_context(product),
        _build_voice_rules(),
        {
            "type": "text",
            "text": (
                "Draft a reply to the thread below following all rules above. "
                "Return only the reply text. No headers, no markdown wrappers."
            ),
        },
    ]

    user_msg = (
        f"Platform: {thread.platform}\n"
        f"Sub/Forum: {thread.product_id}\n"
        f"Title: {thread.title}\n"
        f"Body: {thread.body}\n"
        f"Filter score: {thread.relevance or 'N/A'}\n"
        f"Filter reason: {thread.relevance_note or 'N/A'}\n"
    )

    response_text = llm(
        system=system,
        messages=[{"role": "user", "content": user_msg}],
        max_tokens=2048,
    )

    if not response_text:
        return ""

    return response_text.strip()
