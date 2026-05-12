"""Flask dashboard for thread-radar."""

from __future__ import annotations

import os
import secrets
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from flask import Flask, flash, redirect, render_template, request, url_for

from src.config import load_config
from src.storage import (
    get_thread,
    get_threads,
    kpi_drafted_ready,
    kpi_new_today,
    kpi_next_to_post,
    kpi_posted_this_week,
    kpi_streak_days,
    mark_dismissed,
    mark_posted,
    update_draft,
)

app = Flask(__name__, template_folder="../ui/templates", static_folder="../ui/static")

# Read or generate FLASK_SECRET_KEY
_secret_key = os.getenv("FLASK_SECRET_KEY", "")
if not _secret_key:
    _secret_key = secrets.token_hex(32)
    env_path = Path(__file__).resolve().parent.parent / ".env"
    with env_path.open("a") as f:
        f.write(f"\nFLASK_SECRET_KEY={_secret_key}\n")
    print("Generated FLASK_SECRET_KEY and saved to .env")
app.config["SECRET_KEY"] = _secret_key

PLATFORMS = ["reddit", "hackernews", "indiehackers", "lobsters", "bluesky"]

PLATFORM_COLORS = {
    "reddit": "#FF4500",
    "hackernews": "#FF6600",
    "indiehackers": "#0E2439",
    "lobsters": "#AC130D",
    "bluesky": "#0085FF",
}


def _age_label(discovered_at: int) -> str:
    secs = int(datetime.now(timezone.utc).timestamp()) - discovered_at
    if secs < 60:
        return "just now"
    if secs < 3600:
        return f"{secs // 60}m ago"
    if secs < 86400:
        return f"{secs // 3600}h ago"
    if secs < 172800:
        return "1d ago"
    return f"{secs // 86400}d ago"


def _urgency_class(discovered_at: int) -> str:
    secs = int(datetime.now(timezone.utc).timestamp()) - discovered_at
    if secs <= 6 * 3600:
        return "urgency-fresh"
    if secs <= 24 * 3600:
        return "urgency-warm"
    if secs <= 48 * 3600:
        return "urgency-cool"
    return "urgency-stale"


def _build_groups(product: str, status: str, platform: str) -> dict:
    statuses = ["new", "drafted", "posted", "dismissed"]
    if status:
        statuses = [status]
    groups = {}
    for st in statuses:
        if st == "new":
            # Include both 'new' and 'filtered_in' in the New group
            groups[st] = get_threads(
                status="new",
                product_id=product or None,
                platform=platform or None,
                limit=100,
            ) + get_threads(
                status="filtered_in",
                product_id=product or None,
                platform=platform or None,
                limit=100,
            )
            # Sort by relevance DESC, discovered_at DESC
            groups[st].sort(key=lambda t: (-(t.relevance or 0), -t.discovered_at))
        else:
            groups[st] = get_threads(
                status=st,
                product_id=product or None,
                platform=platform or None,
                limit=100,
            )
    return groups


@app.route("/")
def index():
    product_filter = request.args.get("product", "")
    status_filter = request.args.get("status", "")
    platform_filter = request.args.get("platform", "")

    groups = _build_groups(product_filter, status_filter, platform_filter)
    cfg = load_config()
    products = cfg.products

    kpis = {
        "new_today": kpi_new_today(),
        "drafted_ready": kpi_drafted_ready(),
        "posted_this_week": kpi_posted_this_week(),
        "streak_days": kpi_streak_days(),
        "next_to_post": kpi_next_to_post(),
    }

    next_up = get_threads(
        status="drafted",
        product_id=product_filter or None,
        platform=platform_filter or None,
        limit=3,
    )

    total_new = len(groups.get("new", [])) + len(groups.get("drafted", []))
    total_ready = len(groups.get("drafted", []))
    page_title = f"thread-radar ({total_new} new, {total_ready} ready)"

    has_threads = any(bool(v) for v in groups.values())

    return render_template(
        "index.html",
        groups=groups,
        products=products,
        product_filter=product_filter,
        status_filter=status_filter,
        platform_filter=platform_filter,
        kpis=kpis,
        next_up=next_up,
        platforms=PLATFORMS,
        platform_colors=PLATFORM_COLORS,
        age_label=_age_label,
        urgency_class=_urgency_class,
        page_title=page_title,
        has_threads=has_threads,
    )


@app.route("/thread/<thread_id>", methods=["GET", "POST"])
def thread_detail(thread_id: str):
    t = get_thread(thread_id)
    if t is None:
        return "Thread not found", 404
    if request.method == "POST":
        draft_text = request.form.get("draft", "")
        update_draft(thread_id, draft_text, t.draft_model or "")
        return redirect(url_for("thread_detail", thread_id=thread_id))
    return render_template(
        "detail.html",
        thread=t,
        platform_colors=PLATFORM_COLORS,
        age_label=_age_label,
    )


@app.route("/thread/<thread_id>/post", methods=["POST"])
def post_thread(thread_id: str):
    t = get_thread(thread_id)
    if t is None:
        return "Thread not found", 404
    mark_posted(thread_id)
    # AJAX caller (button JS): return JSON so the dashboard tab can stay put
    # while the source thread opens in a separate tab.
    wants_json = (
        request.headers.get("X-Requested-With") == "XMLHttpRequest"
        or "application/json" in (request.headers.get("Accept") or "")
    )
    if wants_json:
        return {"ok": True, "url": t.url}, 200
    # JS-disabled fallback: go back to the dashboard (NOT to the source URL —
    # that one-shot redirect was the old bug that ate the dashboard tab).
    flash("Marked posted.")
    return redirect(request.referrer or url_for("index"))


@app.route("/thread/<thread_id>/dismiss", methods=["POST"])
def dismiss_thread(thread_id: str):
    mark_dismissed(thread_id)
    return redirect(url_for("index"))


@app.route("/thread/<thread_id>/draft", methods=["POST"])
def save_draft(thread_id: str):
    draft_text = request.form.get("draft", "")
    t = get_thread(thread_id)
    model = t.draft_model if t else ""
    update_draft(thread_id, draft_text, model)
    return redirect(url_for("thread_detail", thread_id=thread_id))


@app.route("/scan", methods=["POST"])
def scan_now():
    product = request.args.get("product", "")
    cmd = ["uv", "run", "radar", "scan"]
    if product:
        cmd += ["--product", product]
    subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    flash("Scan started - refresh in 30 seconds.")
    return redirect(url_for("index"))
