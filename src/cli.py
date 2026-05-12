"""Click CLI for thread-radar."""

from __future__ import annotations

import concurrent.futures
import logging
import os
import sys
import webbrowser
from functools import partial
from time import time

import click
import requests
from rich.console import Console
from rich.table import Table

from src.config import Config, load_config
from src.drafter import draft_reply
from src.filter import score_thread
from src.llm import complete
from src.scrapers.bluesky_scraper import BlueskyScraper
from src.scrapers.hn_scraper import HackerNewsScraper
from src.scrapers.indiehackers_scraper import IndieHackersScraper
from src.scrapers.lobsters_scraper import LobstersScraper
from src.scrapers.reddit_scraper import RedditScraper
from src.storage import (
    delete_test_threads,
    get_thread,
    get_threads,
    mark_dismissed,
    mark_posted,
    stats,
    update_draft,
    update_filter,
    upsert_thread,
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)
logger = logging.getLogger(__name__)
console = Console()


def _all_scrapers(cfg: Config):
    scrapers = []
    # Reddit scraper is now Camoufox-based (no Reddit API creds required).
    scrapers.append(RedditScraper(cfg))
    scrapers.append(HackerNewsScraper(cfg))
    scrapers.append(IndieHackersScraper(cfg))
    scrapers.append(LobstersScraper(cfg))
    if cfg.bluesky_handle and cfg.bluesky_app_password:
        scrapers.append(BlueskyScraper(cfg))
    else:
        logger.info("Bluesky creds missing; skipping Bluesky scraper.")
    if cfg.youtube_api_key:
        from src.scrapers.youtube_scraper import YouTubeScraper
        scrapers.append(YouTubeScraper(cfg))
    else:
        logger.info("YouTube API key missing; skipping YouTube scraper.")
    return scrapers


@click.group()
def cli() -> None:
    """thread-radar - find threads worth engaging with."""
    pass


@cli.command()
@click.option("--product", default=None, help="Only scan one product by ID.")
@click.option("--platform", default=None, help="Only scan one platform.")
@click.option("--no-draft", is_flag=True, help="Skip draft generation (filter only).")
@click.option("--dry-run/--no-dry-run", default=False, help="Skip LLM calls; estimate cost instead.")
def scan(product: str | None, platform: str | None, no_draft: bool, dry_run: bool) -> None:
    """Run all scrapers, filter results, draft top hits."""
    cfg = load_config()

    products = cfg.products
    if product:
        products = [p for p in products if p.id == product]
        if not products:
            console.print(f"[red]Product '{product}' not found.[/red]")
            sys.exit(1)

    scrapers = _all_scrapers(cfg)
    if platform:
        scrapers = [s for s in scrapers if s.platform == platform]
        if not scrapers:
            console.print(f"[red]Platform '{platform}' not available.[/red]")
            sys.exit(1)

    # Scrape
    all_threads = []
    for prod in products:
        for sc in scrapers:
            try:
                found = sc.scan(prod)
                all_threads.extend(found)
                logger.info("%s -> %s found %d threads", sc.platform, prod.id, len(found))
            except Exception as exc:
                logger.warning("Scraper %s failed for %s: %s", sc.platform, prod.id, exc)

    # Upsert
    new_count = 0
    for t in all_threads:
        if upsert_thread(t):
            new_count += 1

    if dry_run:
        # Skip LLM calls; mark all new threads as filtered_in for visibility
        for t in all_threads:
            existing = get_thread(t.id)
            if existing and existing.relevance is not None:
                continue
            update_filter(t.id, None, "dry-run", "filtered_in")

        # Estimate token cost
        would_filter = new_count
        # Heuristic: assume ~30% of filtered threads would draft
        would_draft_est = int(would_filter * 0.3)

        # Token estimate: filter ~1500 tokens input + ~50 tokens output per thread
        # draft ~3000 tokens input + ~500 tokens output per drafted thread
        filter_input_tokens = would_filter * 1500
        filter_output_tokens = would_filter * 50
        draft_input_tokens = would_draft_est * 3000
        draft_output_tokens = would_draft_est * 500

        total_input = filter_input_tokens + draft_input_tokens
        total_output = filter_output_tokens + draft_output_tokens

        # claude-sonnet-4-5 pricing: $3/M input, $15/M output
        est_cost = (total_input / 1_000_000) * 3.0 + (total_output / 1_000_000) * 15.0

        console.print(
            f"[yellow]DRY RUN: scraped {len(all_threads)}, {new_count} new, "
            f"would-have-filtered {would_filter} threads, would-have-drafted ~{would_draft_est} threads.[/yellow]"
        )
        console.print(
            f"[yellow]Estimated tokens: {total_input + total_output:,} total "
            f"({total_input:,} input + {total_output:,} output). "
            f"Estimated cost: ${est_cost:.4f}.[/yellow]"
        )
        return

    # Filter new threads
    llm = partial(complete, cfg=cfg)
    filtered_in_count = 0
    for t in all_threads:
        # Only filter threads that were just inserted (new) or have no relevance yet
        existing = get_thread(t.id)
        if existing and existing.relevance is not None:
            continue
        prod = cfg.product(t.product_id)
        if prod is None:
            continue
        score, reason = score_thread(t, prod, llm)
        status = "filtered_in" if score >= cfg.filter.min_score else "filtered_out"
        update_filter(t.id, score, reason, status)
        if status == "filtered_in":
            filtered_in_count += 1

    # Draft
    drafted_count = 0
    if not no_draft:
        for t in all_threads:
            existing = get_thread(t.id)
            if existing is None or existing.status != "filtered_in":
                continue
            if existing.relevance is None or existing.relevance < cfg.filter.draft_threshold:
                continue
            if existing.draft:
                continue
            prod = cfg.product(t.product_id)
            if prod is None:
                continue
            draft = draft_reply(t, prod, cfg.founder, llm)
            if draft:
                update_draft(t.id, draft, cfg.model)
                drafted_count += 1

    console.print(
        f"[green]Scanned {len(all_threads)} threads, {new_count} new, "
        f"{filtered_in_count} filtered in, {drafted_count} drafted.[/green]"
    )


@cli.command(name="review")
@click.option("--product", default=None, help="Filter by product ID.")
def review(product: str | None) -> None:
    """Print top drafted threads."""
    rows = get_threads(status="drafted", product_id=product, limit=50)
    if not rows:
        console.print("[yellow]No drafted threads found.[/yellow]")
        return

    table = Table(title="Drafted Threads")
    table.add_column("ID", style="cyan", no_wrap=True)
    table.add_column("Platform")
    table.add_column("Product")
    table.add_column("Score", justify="right")
    table.add_column("Title")
    table.add_column("Link")

    for t in rows:
        title = t.title
        if len(title) > 60:
            title = title[:57] + "..."
        table.add_row(
            t.id,
            t.platform,
            t.product_id,
            str(t.relevance or ""),
            title,
            f"[link={t.url}]View ->[/link]",
        )
    console.print(table)


@cli.command(name="mark-posted")
@click.argument("thread_id")
def mark_posted_cmd(thread_id: str) -> None:
    """Move thread to 'posted' status."""
    mark_posted(thread_id)
    console.print(f"[green]Marked {thread_id} as posted.[/green]")


@cli.command()
@click.argument("thread_id")
def dismiss(thread_id: str) -> None:
    """Move thread to 'dismissed' status."""
    mark_dismissed(thread_id)
    console.print(f"[green]Dismissed {thread_id}.[/green]")


@cli.command(name="stats")
def stats_cmd() -> None:
    """Print stats by status."""
    data = stats()
    table = Table(title="Thread Stats")
    table.add_column("Status", style="cyan")
    table.add_column("Count", justify="right")
    for status, count in sorted(data.items()):
        table.add_row(status, str(count))
    console.print(table)


@cli.command()
def doctor() -> None:
    """Run health checks and print status table."""
    cfg = load_config()
    table = Table(title="thread-radar -- Health Check")
    table.add_column("Check", style="cyan")
    table.add_column("Result", style="bold")
    table.add_column("Detail")

    passes = 0
    skips = 0
    fails = 0

    def _check(name: str, result: str, detail: str) -> None:
        nonlocal passes, skips, fails
        if result == "PASS":
            passes += 1
            style = "green"
        elif result == "SKIP":
            skips += 1
            style = "yellow"
        else:
            fails += 1
            style = "red"
        table.add_row(name, f"[{style}]{result}[/{style}]", detail)

    # 1. Anthropic key + endpoint
    try:
        if not cfg.anthropic_api_key:
            _check("Anthropic / Kimi API", "FAIL", "ANTHROPIC_API_KEY is empty")
        else:
            def _ping():
                client = __import__("anthropic").Anthropic(api_key=cfg.anthropic_api_key)
                return client.messages.create(
                    model=cfg.model,
                    max_tokens=10,
                    messages=[{"role": "user", "content": "ping"}],
                )
            with concurrent.futures.ThreadPoolExecutor() as ex:
                fut = ex.submit(_ping)
                fut.result(timeout=5)
            masked = f"...{cfg.anthropic_api_key[-4:]}"
            _check("Anthropic / Kimi API", "PASS", f"{masked} (base: {os.getenv('ANTHROPIC_BASE_URL', 'default')})")
    except Exception as exc:
        _check("Anthropic / Kimi API", "FAIL", str(exc)[:60])

    # 2. Products config
    try:
        products = cfg.products
        valid = [p for p in products if p.keywords]
        if not valid:
            _check("Products config", "FAIL", "no products with keywords")
        else:
            names = ", ".join([p.id for p in valid])
            _check("Products config", "PASS", f"{len(valid)} products ({names})")
    except Exception as exc:
        _check("Products config", "FAIL", str(exc)[:60])

    # 3. SQLite DB
    try:
        from src.storage import db
        with db() as conn:
            row = conn.execute("SELECT COUNT(*) AS n FROM threads").fetchone()
            count = row["n"]
            cols = [c[1] for c in conn.execute("PRAGMA table_info(threads)").fetchall()]
            expected = ["id", "platform", "native_id", "product_id", "url", "title", "body",
                        "author", "score", "comment_count", "created_at", "discovered_at",
                        "relevance", "relevance_note", "draft", "draft_model", "status", "posted_at"]
            missing = [c for c in expected if c not in cols]
            if missing:
                _check("SQLite DB", "FAIL", f"missing columns: {', '.join(missing)}")
            else:
                _check("SQLite DB", "PASS", f"data/threads.db, schema OK, {count} rows")
    except Exception as exc:
        _check("SQLite DB", "FAIL", str(exc)[:60])

    # 4. Reddit scraper (Camoufox browser)
    try:
        # Verify the Camoufox browser binary is fetched + the import works. Don't
        # actually launch — that costs ~3s and we keep doctor fast.
        from camoufox.utils import installed_verstr  # raises if not installed
        ver = installed_verstr()
        _check("Reddit scraper", "PASS", f"Camoufox {ver} (no Reddit API creds needed)")
    except Exception as exc:
        _check(
            "Reddit scraper",
            "FAIL",
            f"Camoufox not installed; run `uv run camoufox fetch`. ({str(exc)[:40]})",
        )

    # 5. Bluesky creds
    if not cfg.bluesky_handle:
        _check("Bluesky creds", "SKIP", "no handle (Bluesky scraper will no-op)")
    else:
        try:
            from atproto import Client
            c = Client()
            with concurrent.futures.ThreadPoolExecutor() as ex:
                fut = ex.submit(lambda: c.login(cfg.bluesky_handle, cfg.bluesky_app_password))
                fut.result(timeout=5)
            _check("Bluesky creds", "PASS", "authenticated")
        except Exception as exc:
            _check("Bluesky creds", "FAIL", str(exc)[:60])

    # 6. HN scraper
    try:
        resp = requests.get(
            "https://hn.algolia.com/api/v1/search?query=test&hitsPerPage=1",
            timeout=5,
        )
        if resp.status_code == 200:
            _check("HN scraper", "PASS", f"Algolia API reachable ({resp.status_code} OK in {resp.elapsed.total_seconds()*1000:.0f}ms)")
        else:
            _check("HN scraper", "FAIL", f"status {resp.status_code}")
    except Exception as exc:
        _check("HN scraper", "FAIL", str(exc)[:60])

    # 7. Indie Hackers feed
    try:
        resp = requests.get(cfg.scrapers.indiehackers_feed, timeout=5)
        if resp.status_code == 200:
            _check("Indie Hackers feed", "PASS", "feed reachable (200 OK)")
        else:
            _check("Indie Hackers feed", "FAIL", f"status {resp.status_code}")
    except Exception as exc:
        _check("Indie Hackers feed", "FAIL", str(exc)[:60])

    # 8. Lobsters feed
    try:
        resp = requests.get(cfg.scrapers.lobsters_feed, timeout=5)
        if resp.status_code == 200:
            _check("Lobsters feed", "PASS", "feed reachable (200 OK)")
        else:
            _check("Lobsters feed", "FAIL", f"status {resp.status_code}")
    except Exception as exc:
        _check("Lobsters feed", "FAIL", str(exc)[:60])

    console.print(table)
    verdict = "ready to scan" if fails == 0 else "needs attention"
    console.print(f"Status: {passes} PASS / {skips} SKIP / {fails} FAIL -- {verdict}.")
    sys.exit(1 if fails > 0 else 0)


@cli.command(name="wipe-test")
@click.option("--yes", is_flag=True, help="Skip confirmation prompt.")
def wipe_test(yes: bool) -> None:
    """Delete test threads from the database."""
    if not yes:
        click.confirm("Delete all threads with test IDs?", abort=True)
    count = delete_test_threads()
    console.print(f"[green]Deleted {count} test threads.[/green]")


@cli.command()
def dashboard() -> None:
    """Launch Flask dashboard at localhost:5051."""
    from src.dashboard import app

    console.print("[green]Starting dashboard at http://localhost:5051[/green]")
    webbrowser.open("http://localhost:5051")
    app.run(host="127.0.0.1", port=5051, debug=False)


if __name__ == "__main__":
    cli()
