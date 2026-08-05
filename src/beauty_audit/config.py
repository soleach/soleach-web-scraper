"""Crawl settings.

Defaults are deliberately slow. A full run is meant to take hours, not minutes:
being polite is cheaper than being blocked, and this tool measures how sites
treat crawlers, so it had better behave like a good one itself.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

# Identifies the crawler and points at the source. Anyone seeing this in their
# access log can find out exactly what we did and why.
USER_AGENT = (
    "SoleachResearchBot/0.1 "
    "(+https://github.com/soleach/beauty-web-audit; research@soleach.com)"
)

# Token we match robots.txt rules against. Must be the bot name without version,
# per the robots.txt convention.
UA_TOKEN = "SoleachResearchBot"


@dataclass(frozen=True)
class CrawlConfig:
    # Seconds to wait between two consecutive requests to the SAME domain.
    # A site's own Crawl-delay overrides this when it asks for more.
    delay: float = 4.0

    # How many different domains to work on at once. Per-domain concurrency is
    # always 1 — we never open parallel connections to a single site.
    concurrency: int = 4

    # Minimum gap between any two requests, across all domains.
    #
    # Per-domain pacing is not enough on its own. A large share of these sites
    # are Shopify tenants, and Shopify rate-limits by client IP across every
    # store it hosts — so being polite to each domain separately still trips a
    # 429 when several of its tenants are crawled at once. In the first full
    # run that cost 45 of 216 brands, every one of which answered normally when
    # retried one at a time.
    global_min_interval: float = 1.5

    # Headless pages are far heavier than plain fetches — each one loads the
    # whole site. Kept low so memory stays bounded on a long run.
    browser_concurrency: int = 2

    timeout: float = 30.0
    max_retries: int = 2
    retry_backoff: float = 5.0

    # Skip a domain's remaining pages once this many requests to it have failed.
    domain_failure_budget: int = 3

    cache_dir: Path = Path(".cache")
    out_dir: Path = Path("out")

    # Ignore cached responses older than this. A fresh research run should set
    # this low; iterating on parsing logic should leave it high so you are not
    # re-hitting live sites while debugging a regex.
    cache_max_age_hours: float = 24 * 7

    # If False, the crawler refuses to fetch paths robots.txt disallows.
    # There is no flag to turn this off. It is a constant on purpose.
    respect_robots: bool = True
