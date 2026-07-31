"""Which AI crawlers a site allows, according to its robots.txt.

The distinction this module exists to make:

* A **training** crawler (GPTBot, ClaudeBot, CCBot…) collects pages to train
  models. Blocking it is a legitimate, considered choice.
* A **retrieval** crawler (OAI-SearchBot, ChatGPT-User, PerplexityBot,
  Claude-User…) fetches a page *at answer time* so the assistant can read and
  cite it. Blocking it removes the brand from AI answers entirely.

Most sites that block "AI bots" block both, usually via a one-click setting or a
copy-pasted robots.txt snippet, without knowing the second category exists. That
gap is the finding.

Everything here is derived from the site's own published robots.txt. We never
send a request pretending to be one of these bots — impersonating a user agent
to see whether you would be blocked is exactly the kind of thing this study
criticises. The cost is that firewall-level blocks (Cloudflare's "block AI
scrapers" toggle, for instance) are invisible in robots.txt, so we flag when a
site sits behind a CDN whose rules we cannot see.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from protego import Protego

# (token, category). Tokens are matched case-insensitively by robots.txt rules.
AI_CRAWLERS: dict[str, str] = {
    # Fetched at answer time — blocking these costs you AI visibility.
    "OAI-SearchBot": "retrieval",
    "ChatGPT-User": "retrieval",
    "PerplexityBot": "retrieval",
    "Perplexity-User": "retrieval",
    "Claude-User": "retrieval",
    "Claude-SearchBot": "retrieval",
    "Meta-ExternalFetcher": "retrieval",
    "DuckAssistBot": "retrieval",
    "YouBot": "retrieval",
    # Corpus collection for model training.
    "GPTBot": "training",
    "ClaudeBot": "training",
    "anthropic-ai": "training",
    "Google-Extended": "training",
    "Applebot-Extended": "training",
    "CCBot": "training",
    "Bytespider": "training",
    "meta-externalagent": "training",
    "Amazonbot": "training",
    "cohere-ai": "training",
    "Diffbot": "training",
    "ImagesiftBot": "training",
    "AI2Bot": "training",
    "Timpibot": "training",
    # Classic search crawlers, kept as a control group: a site that blocks
    # Googlebot is broken, not privacy-conscious, and we want to see that.
    "Googlebot": "search",
    "Bingbot": "search",
    "YandexBot": "search",
}

RETRIEVAL_BOTS = [b for b, c in AI_CRAWLERS.items() if c == "retrieval"]
TRAINING_BOTS = [b for b, c in AI_CRAWLERS.items() if c == "training"]
SEARCH_BOTS = [b for b, c in AI_CRAWLERS.items() if c == "search"]

# Response headers that reveal a CDN/WAF able to block bots without ever
# mentioning them in robots.txt.
CDN_HEADER_SIGNATURES: dict[str, tuple[str, ...]] = {
    "cloudflare": ("cf-ray", "cf-cache-status"),
    "fastly": ("x-served-by", "x-fastly-request-id"),
    "akamai": ("x-akamai-transformed", "akamai-grn"),
    "sucuri": ("x-sucuri-id",),
    "incapsula": ("x-iinfo", "x-cdn"),
    "vercel": ("x-vercel-id",),
    "netlify": ("x-nf-request-id",),
}


@dataclass
class AiCrawlerPolicy:
    robots_found: bool
    robots_status: int | None
    robots_bytes: int

    # Per-bot verdict for the site root. True = allowed.
    per_bot: dict[str, bool] = field(default_factory=dict)

    # Does robots.txt name any AI crawler at all? Distinguishes a deliberate
    # policy from a site that simply has no opinion.
    mentions_ai_bots: bool = False
    named_bots: list[str] = field(default_factory=list)

    has_wildcard_disallow_all: bool = False
    cdn: str | None = None

    @property
    def retrieval_allowed(self) -> int:
        return sum(1 for b in RETRIEVAL_BOTS if self.per_bot.get(b, True))

    @property
    def training_allowed(self) -> int:
        return sum(1 for b in TRAINING_BOTS if self.per_bot.get(b, True))

    @property
    def blocks_any_retrieval(self) -> bool:
        return self.retrieval_allowed < len(RETRIEVAL_BOTS)

    @property
    def blocks_all_retrieval(self) -> bool:
        return self.retrieval_allowed == 0

    @property
    def blocks_any_training(self) -> bool:
        return self.training_allowed < len(TRAINING_BOTS)

    @property
    def search_allowed(self) -> int:
        return sum(1 for b in SEARCH_BOTS if self.per_bot.get(b, True))

    @property
    def policy_label(self) -> str:
        """Single-word summary, for cross-tabulating in the report."""
        if not self.robots_found:
            return "robots_yok"
        if not self.mentions_ai_bots:
            return "politika_yok"
        if self.blocks_all_retrieval and self.blocks_any_training:
            return "tumunu_engelliyor"
        if self.blocks_any_retrieval:
            return "cevap_motorlarini_engelliyor"
        if self.blocks_any_training:
            return "sadece_egitimi_engelliyor"
        return "acikca_izin_veriyor"


def detect(
    *,
    robots_raw: str,
    robots_found: bool,
    robots_status: int | None,
    home_headers: dict[str, str],
    site_root: str,
) -> AiCrawlerPolicy:
    policy = AiCrawlerPolicy(
        robots_found=robots_found,
        robots_status=robots_status,
        robots_bytes=len(robots_raw.encode("utf-8", errors="ignore")),
        cdn=_detect_cdn(home_headers),
    )

    if not robots_found or not robots_raw.strip():
        policy.per_bot = {bot: True for bot in AI_CRAWLERS}
        return policy

    lowered = robots_raw.lower()
    policy.named_bots = sorted(
        bot for bot in AI_CRAWLERS if f"user-agent: {bot.lower()}" in lowered
        or f"user-agent:{bot.lower()}" in lowered
    )
    policy.mentions_ai_bots = any(
        AI_CRAWLERS[b] in ("training", "retrieval") for b in policy.named_bots
    )

    try:
        parser = Protego.parse(robots_raw)
    except Exception:
        policy.per_bot = {bot: True for bot in AI_CRAWLERS}
        return policy

    for bot in AI_CRAWLERS:
        try:
            policy.per_bot[bot] = bool(parser.can_fetch(site_root, bot))
        except Exception:
            policy.per_bot[bot] = True

    try:
        policy.has_wildcard_disallow_all = not parser.can_fetch(site_root, "*")
    except Exception:
        policy.has_wildcard_disallow_all = False

    return policy


def _detect_cdn(headers: dict[str, str]) -> str | None:
    lowered = {k.lower(): v for k, v in headers.items()}
    server = lowered.get("server", "").lower()
    for name, keys in CDN_HEADER_SIGNATURES.items():
        if any(k in lowered for k in keys) or name in server:
            return name
    return None
