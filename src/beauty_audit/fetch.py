"""Polite, cached, robots-aware HTTP layer.

Three properties matter here, in this order:

1. **We obey robots.txt.** A study about how sites treat crawlers has no
   standing if the crawler collecting it ignores the rules. There is no
   override flag.
2. **We are slow.** One connection per domain, a delay between requests, and
   we honour a site's own Crawl-delay when it asks for more than our default.
3. **We cache everything.** A full run takes hours. Iterating on parsing logic
   must not mean re-hitting live sites, and a crash at hour six must not mean
   starting over.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from typing import Self

import httpx
from protego import Protego

from .config import UA_TOKEN, USER_AGENT, CrawlConfig


@dataclass
class Response:
    url: str
    final_url: str
    status: int
    headers: dict[str, str]
    text: str
    elapsed_ms: int
    from_cache: bool = False
    error: str | None = None
    encoding_used: str | None = None
    # True when the HTTP header and the HTML meta tag declare different
    # charsets. Common on Turkish sites (header says windows-1254, document is
    # really UTF-8) and it silently corrupts every ş, ğ and ı in the data.
    encoding_mismatch: bool = False

    @property
    def ok(self) -> bool:
        return self.error is None and 200 <= self.status < 300

    @property
    def body_bytes(self) -> int:
        return len(self.text.encode("utf-8", errors="ignore"))


@dataclass
class RobotsInfo:
    """What a domain's robots.txt says. Kept raw so detectors can re-parse it."""

    fetched: bool
    status: int | None
    raw: str
    crawl_delay: float | None
    sitemaps: list[str] = field(default_factory=list)
    error: str | None = None


def _cache_key(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()[:32]


_HEADER_CHARSET_RE = re.compile(r"charset\s*=\s*[\"']?([\w\-]+)", re.IGNORECASE)
_META_CHARSET_RE = re.compile(rb"""charset\s*=\s*["']?([\w\-]+)""", re.IGNORECASE)

# Byte sequences that appear when UTF-8 text is decoded as a single-byte
# codepage. Used to score candidate decodings rather than trusting either
# declaration outright.
_MOJIBAKE_MARKERS = ("Ã¼", "Ã§", "Ä±", "ÅŸ", "ÄŸ", "Ã–", "Ãœ", "â€™", "â€œ", "Ã‡")


def decode_body(content: bytes, content_type: str | None) -> tuple[str, str | None, bool]:
    """Decode a response body, preferring whichever charset yields clean text.

    Servers and documents disagree constantly. The HTTP spec says the header
    wins, but in practice a Turkish site served as `windows-1254` whose HTML
    declares `utf-8` is almost always UTF-8, and following the spec turns every
    Turkish character into mojibake. So we try both and keep the better result.

    Returns (text, encoding used, whether the declarations disagreed).
    """
    if not content:
        return "", None, False

    header_charset = None
    if content_type:
        match = _HEADER_CHARSET_RE.search(content_type)
        if match:
            header_charset = match.group(1).lower()

    meta_charset = None
    meta_match = _META_CHARSET_RE.search(content[:4096])
    if meta_match:
        meta_charset = meta_match.group(1).decode("ascii", errors="ignore").lower()

    mismatch = bool(header_charset and meta_charset and header_charset != meta_charset)

    candidates = [c for c in (meta_charset, header_charset, "utf-8") if c]
    seen: set[str] = set()
    best_text, best_encoding, best_score = None, None, -1.0

    for charset in candidates:
        if charset in seen:
            continue
        seen.add(charset)
        try:
            text = content.decode(charset, errors="replace")
        except (LookupError, UnicodeDecodeError):
            continue
        # Penalise replacement characters and mojibake; both mean wrong charset.
        bad = text.count("�") + sum(text.count(m) for m in _MOJIBAKE_MARKERS)
        score = -bad
        if score > best_score:
            best_text, best_encoding, best_score = text, charset, score
        if bad == 0:
            break

    if best_text is None:
        return content.decode("utf-8", errors="replace"), "utf-8", mismatch
    return best_text, best_encoding, mismatch


class Fetcher:
    """Shared HTTP client with per-domain pacing and an on-disk cache."""

    def __init__(self, config: CrawlConfig) -> None:
        self.config = config
        self.cache_dir = config.cache_dir / "http"
        self.cache_dir.mkdir(parents=True, exist_ok=True)

        self._client = httpx.AsyncClient(
            headers={
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.8",
            },
            follow_redirects=True,
            timeout=config.timeout,
            http2=True,
            # Some Turkish hosts have incomplete certificate chains. We still
            # verify; a TLS failure is itself a finding worth recording.
            verify=True,
        )
        self._global_lock = asyncio.Lock()
        self._last_request = 0.0
        self._domain_locks: dict[str, asyncio.Lock] = {}
        self._domain_last_hit: dict[str, float] = {}
        self._domain_failures: dict[str, int] = {}
        self._robots: dict[str, tuple[RobotsInfo, Protego | None]] = {}
        self._slot = asyncio.Semaphore(config.concurrency)

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    # ---------------------------------------------------------------- cache

    def _read_cache(self, url: str) -> Response | None:
        path = self.cache_dir / f"{_cache_key(url)}.json"
        if not path.exists():
            return None
        age_hours = (time.time() - path.stat().st_mtime) / 3600
        if age_hours > self.config.cache_max_age_hours:
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return None
        # Throttling responses are never served from cache. New ones are not
        # written, but entries left by an earlier, faster run would otherwise
        # be replayed forever — a retry would read the old 429 and never make
        # a request, which is exactly what defeated the first recovery pass.
        if data.get("status") in (429, 503):
            return None
        return Response(**data | {"from_cache": True})

    def _write_cache(self, response: Response) -> None:
        path = self.cache_dir / f"{_cache_key(response.url)}.json"
        payload = response.__dict__ | {"from_cache": False}
        path.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")

    # --------------------------------------------------------------- robots

    async def robots(self, domain: str) -> tuple[RobotsInfo, Protego | None]:
        """Fetch and parse a domain's robots.txt once, then reuse it."""
        if domain in self._robots:
            return self._robots[domain]

        response = await self._raw_get(f"https://{domain}/robots.txt", is_robots=True)

        parser: Protego | None = None
        if response.ok and response.text.strip():
            try:
                parser = Protego.parse(response.text)
            except Exception as exc:  # malformed robots.txt is common
                info = RobotsInfo(
                    fetched=True,
                    status=response.status,
                    raw=response.text,
                    crawl_delay=None,
                    error=f"parse failed: {exc}",
                )
                self._robots[domain] = (info, None)
                return self._robots[domain]

        delay: float | None = None
        sitemaps: list[str] = []
        if parser is not None:
            try:
                delay = parser.crawl_delay(UA_TOKEN)
            except Exception:
                delay = None
            try:
                sitemaps = list(parser.sitemaps or [])
            except Exception:
                sitemaps = []

        info = RobotsInfo(
            fetched=response.ok,
            status=response.status if response.error is None else None,
            raw=response.text if response.ok else "",
            crawl_delay=float(delay) if delay else None,
            sitemaps=sitemaps,
            error=response.error,
        )
        self._robots[domain] = (info, parser)
        return self._robots[domain]

    async def allowed(self, url: str, domain: str) -> bool:
        if not self.config.respect_robots:
            return True
        _, parser = await self.robots(domain)
        if parser is None:
            # No usable robots.txt means no restrictions were expressed.
            return True
        try:
            return bool(parser.can_fetch(url, UA_TOKEN))
        except Exception:
            return True

    # ---------------------------------------------------------------- fetch

    async def get(self, url: str, domain: str) -> Response:
        """Fetch a URL, refusing anything robots.txt disallows."""
        if self._domain_failures.get(domain, 0) >= self.config.domain_failure_budget:
            return Response(url, url, 0, {}, "", 0, error="domain_failure_budget_exhausted")

        if not await self.allowed(url, domain):
            return Response(url, url, 0, {}, "", 0, error="robots_disallowed")

        return await self._raw_get(url, domain=domain)

    async def _raw_get(
        self, url: str, *, domain: str | None = None, is_robots: bool = False
    ) -> Response:
        cached = self._read_cache(url)
        if cached is not None:
            return cached

        # robots.txt itself is exempt from the robots check but not from pacing.
        pace_domain = domain or httpx.URL(url).host or url

        async with self._slot:
            lock = self._domain_locks.setdefault(pace_domain, asyncio.Lock())
            async with lock:
                await self._wait_turn(pace_domain, is_robots=is_robots)
                await self._wait_global()
                response = await self._attempt(url)
                self._domain_last_hit[pace_domain] = time.monotonic()

        if response.error is not None or response.status >= 500:
            self._domain_failures[pace_domain] = self._domain_failures.get(pace_domain, 0) + 1

        # Cache failures too, so a resumed run does not retry a dead host
        # forever — except throttling responses, which say nothing about the
        # site and everything about how fast we were going. Caching those would
        # freeze a temporary 429 into the dataset as "unreachable".
        if response.status not in (429, 503):
            self._write_cache(response)
        return response

    async def _wait_global(self) -> None:
        """Hold the floor rate across every domain, not just per host."""
        interval = self.config.global_min_interval
        if interval <= 0:
            return
        async with self._global_lock:
            remaining = interval - (time.monotonic() - self._last_request)
            if remaining > 0:
                await asyncio.sleep(remaining)
            self._last_request = time.monotonic()

    async def _wait_turn(self, domain: str, *, is_robots: bool) -> None:
        delay = self.config.delay
        if not is_robots and domain in self._robots:
            site_delay = self._robots[domain][0].crawl_delay
            if site_delay:
                delay = max(delay, site_delay)

        last = self._domain_last_hit.get(domain)
        if last is not None:
            remaining = delay - (time.monotonic() - last)
            if remaining > 0:
                await asyncio.sleep(remaining)

    async def _attempt(self, url: str) -> Response:
        last_error = "unknown"
        for attempt in range(self.config.max_retries + 1):
            started = time.monotonic()
            try:
                r = await self._client.get(url)
            except httpx.HTTPError as exc:
                last_error = f"{type(exc).__name__}: {exc}"
            except Exception as exc:  # e.g. certificate / decoding failures
                last_error = f"{type(exc).__name__}: {exc}"
            else:
                elapsed = int((time.monotonic() - started) * 1000)
                # 429/503 mean "slow down", so back off rather than hammering.
                if r.status_code in (429, 503) and attempt < self.config.max_retries:
                    # A server that says "slow down" usually says how long for.
                    header = r.headers.get("retry-after", "")
                    try:
                        wait = float(header)
                    except ValueError:
                        wait = self.config.retry_backoff * (attempt + 1) * 2
                    await asyncio.sleep(min(wait, 60.0))
                    last_error = f"HTTP {r.status_code}"
                    continue
                text, encoding, mismatch = decode_body(r.content, r.headers.get("content-type"))
                return Response(
                    url=url,
                    final_url=str(r.url),
                    status=r.status_code,
                    headers={k.lower(): v for k, v in r.headers.items()},
                    text=text,
                    elapsed_ms=elapsed,
                    encoding_used=encoding,
                    encoding_mismatch=mismatch,
                )

            if attempt < self.config.max_retries:
                await asyncio.sleep(self.config.retry_backoff * (attempt + 1))

        return Response(url, url, 0, {}, "", 0, error=last_error)


def load_cache_stats(config: CrawlConfig) -> tuple[int, float]:
    """(entry count, total MB) for the HTTP cache — used by the CLI."""
    cache = config.cache_dir / "http"
    if not cache.exists():
        return 0, 0.0
    files = list(cache.glob("*.json"))
    total = sum(f.stat().st_size for f in files)
    return len(files), total / (1024 * 1024)
