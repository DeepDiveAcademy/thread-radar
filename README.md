# thread-radar

Find threads worth engaging with for your products across Reddit, Hacker News, Indie Hackers, Lobsters, Bluesky, and YouTube. Drafts founder-voice replies you review and post yourself. Never autoposts.

## What it does

1. Scrapes each platform for threads matching keywords you define per product.
2. Sends each thread through an LLM relevance filter (0-10 score) so you only see the genuinely on-topic ones.
3. Drafts a reply for the top-scoring threads in a voice you configure per product (founder disclosure, tone rules, hard nos).
4. You review drafts in a local Flask dashboard, edit, then post them yourself on the actual platform.

The point: surface high-signal conversations without the doomscroll, and write replies that disclose who you are instead of pretending to be a random commenter.

## Hard rules

- No autoposting. The tool drafts; you post.
- Every draft opens with explicit founder disclosure (`I built X` / `Disclosure: I'm the dev of Y`).
- No emojis, no em dashes, no exclamation marks in copy (configurable per product).
- Off-topic signals per product let you decline to draft on threads that look related but aren't a fit (e.g. parental-control questions for a personal-use app).

## Setup

```bash
git clone <this-repo>
cd thread-radar
cp config/products.example.yaml config/products.yaml   # then edit for your products
cp .env.example .env                                    # then fill in keys you want
uv sync                                                 # or: pip install -e .
uv run camoufox fetch                                   # one-time Camoufox browser fetch
uv run radar doctor                                     # verifies setup
uv run radar scan                                       # first scrape + filter + draft
uv run radar dashboard                                  # http://localhost:5051
```

Each platform's scraper is independent and gracefully no-ops if its creds are missing:

| Platform     | Needs                                | Cost                                              |
|--------------|--------------------------------------|---------------------------------------------------|
| Reddit       | Nothing (Camoufox public scrape)     | Free                                              |
| Hacker News  | Nothing (Algolia search API)         | Free                                              |
| Indie Hackers| Nothing (public RSS)                 | Free                                              |
| Lobsters     | Nothing (public RSS)                 | Free                                              |
| Bluesky      | Bluesky handle + app password        | Free                                              |
| YouTube      | YouTube Data API v3 key              | Free tier 10k units/day (100/keyword, 1/video)    |
| LLM          | Anthropic API key                    | Pay-per-use (Sonnet by default; ~$0.01/thread)    |

## Configuring your products

Open `config/products.yaml` and define one product entry per thing you're monitoring for. Each product has:

- `id` - short slug used in storage and the dashboard
- `name` - display name
- `url` - canonical URL (used inside drafted founder disclosure)
- `one_liner` - what the product does, in your voice
- `keywords` - phrases that imply someone might benefit. Mix obvious category terms with phrases describing the underlying problem.
- `reddit_subs` - subs to scan. Pick ones you genuinely participate in or have a credible reason to be in. Self-promo policies vary; pick subs that allow founder self-disclosure (most do if it's on-topic).
- `voice_notes` - anything that should shape the AI's drafts: tone, vocabulary you'd never use, common framings, hard nos.
- `off_topic_signals` - phrases that should make the AI DECLINE to draft even if keywords match (e.g. "homework help", "for my child").

See `config/products.example.yaml` for a fully-worked example. Start with one product, get the dashboard happy, then add more.

The `founder` block at the bottom of the YAML lets you skip your own Reddit posts and your own YouTube channel's comments so the tool doesn't draft replies to threads you already replied on.

## Architecture

```
                    +------------------+
                    |   products.yaml  |
                    |   .env           |
                    +--------+---------+
                             |
                             v
+------------+   +-----------+------------+   +---------+
|  Reddit    |   |                        |   |         |
|  HN        +--->   Scrapers (read-only) +---> Storage |
|  IH        |   |                        |   | SQLite  |
|  Lobsters  |   +-----------+------------+   +----+----+
|  Bluesky   |               |                     |
|  YouTube   |               |                     |
+------------+               v                     v
                       +-----+-----+         +-----+-----+
                       |  Filter   |         | Dashboard |
                       |  (LLM)    |         |  (Flask)  |
                       +-----+-----+         +-----------+
                             |
                             v
                       +-----+-----+
                       |  Drafter  |
                       |  (LLM)    |
                       +-----------+
```

## Commands

| Command                       | What it does                                                     |
|-------------------------------|------------------------------------------------------------------|
| `radar scan`                  | run all enabled scrapers, filter results, draft top hits         |
| `radar scan --product <id>`   | run only one product                                             |
| `radar scan --platform <id>`  | run only one platform (reddit, hackernews, ...)                  |
| `radar scan --no-draft`       | filter only, skip drafts                                         |
| `radar scan --dry-run`        | estimate token + dollar cost, don't actually call the LLM        |
| `radar review`                | print drafted threads as a table                                 |
| `radar mark-posted <id>`      | move thread to `posted` status                                   |
| `radar dismiss <id>`          | move thread to `dismissed` status                                |
| `radar stats`                 | counts by status                                                 |
| `radar doctor`                | run health checks across deps, API keys, DB                      |
| `radar dashboard`             | launch web UI at http://localhost:5051                           |
| `radar wipe-test`             | delete test rows from the DB                                     |

## How scoring works

Each scraped thread gets a 0-10 relevance score from the LLM filter. Two thresholds in `config/products.yaml` control the funnel:

- `min_score` (default 6) - threads below this are dropped
- `draft_threshold` (default 7) - threads at-or-above get a drafted reply

Bump `draft_threshold` higher (8 or 9) if you only want the obviously-relevant ones drafted. Drop `min_score` if you want more in the dashboard for manual triage.

## Reddit scraper note

The Reddit scraper uses [Camoufox](https://github.com/daijro/camoufox) (anti-fingerprint headless Firefox) hitting the public `/r/<sub>/new/.json` endpoint. No Reddit API credentials needed, no account at risk. Volume is low (one read per sub per scan, ~10 req/min ceiling).

## YouTube scraper note

The YouTube scraper uses the YouTube Data API v3. Free tier is 10,000 quota units/day - search costs 100 units per keyword, comment fetch costs 1 unit per video. Get a key at the [Google Cloud console](https://console.cloud.google.com/apis/credentials) and set `YOUTUBE_API_KEY` in `.env`. If the key is missing, the scraper is skipped with an info log.

## Cost ballpark

For a single product with ~5 keywords, scanned daily:

- Scraping: free (Reddit/HN/IH/Lobsters/Bluesky) + ~500 YouTube units (well under the 10k free tier)
- LLM filter + drafter: ~$0.50-$2/day with Claude Sonnet, depending on thread volume

Use `radar scan --dry-run` after your first scrape to get a concrete estimate for your configured products before paying for the real run.

## License

MIT. Do whatever, no warranty.
