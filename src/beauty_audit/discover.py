"""Find one representative category page and one product page per site.

Sitemaps are the polite way to do this: the site publishes them precisely so
crawlers do not have to spider their way around.

The main lesson encoded here is that **URL patterns are the weak signal and the
sitemap's own file names are the strong one**. Turkish e-commerce sites very
often use flat product URLs — `site.com.tr/urun-adi-30-ml`, with no `/product/`
segment anywhere — so pattern matching alone finds nothing on exactly the sites
this study is about. But those same sites publish `sitemap_products_1.xml`, and
every URL inside it is a product by definition.

Patterns remain as a fallback, and they are kept strict. An earlier version used
`-c-\\d+` for İdeasoft/Ticimax category URLs; in a beauty dataset that happily
matched `vitamin-c-125-serum` and classified serums as category pages.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import urljoin, urlsplit

from selectolax.parser import HTMLParser

from .fetch import Fetcher

# Anchored so a trailing id suffix cannot match mid-slug.
PRODUCT_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"/products?/[\w\-]{3,}",              # Shopify, WooCommerce
        r"/catalog/product/view/id/\d+",       # Magento
        r"/urun/[\w\-]{3,}",                   # generic Turkish
        r"/urun-detay",
        r"-p-\d+/?$",                          # İdeasoft / Ticimax
        r"/p/[\w\-]{3,}",
    )
]

CATEGORY_PATTERNS = [
    re.compile(p, re.IGNORECASE)
    for p in (
        r"/collections/[\w\-]{3,}",            # Shopify
        r"/product-category/[\w\-]{3,}",       # WooCommerce
        r"/kategori/[\w\-]{3,}",               # generic Turkish
        r"/c/[\w\-]{3,}",
        r"-c-\d+/?$",                          # İdeasoft / Ticimax, anchored
    )
]

# Sitemap file names that declare what they contain. Category is tested first:
# "product-categories.xml" contains both words and is not a product sitemap.
CATEGORY_SITEMAP_RE = re.compile(r"categor|kategori|collection|koleksiyon", re.IGNORECASE)
PRODUCT_SITEMAP_RE = re.compile(r"product|urun|ürün|item|catalog|katalog", re.IGNORECASE)

# Never pick these as a "representative" page. Split in two so that keywords
# which could plausibly appear inside a real product slug are only matched as a
# whole path segment — otherwise `/magnesium-serum` gets excluded by `mag`.
EXCLUDE_PREFIX_RE = re.compile(
    r"/(cart|sepet|checkout|hesabim|account|login|giris|uye|blog|haber|iletisim|contact"
    r"|kvkk|gizlilik|privacy|sozlesme|terms|sss|faq|hakkimizda|about|store-locator"
    r"|kampanya|sitemap|feed|wp-json|search|arama|eczane|bayi|segmentify|yetkili)",
    re.IGNORECASE,
)
EXCLUDE_SEGMENT_RE = re.compile(
    r"/(mag|dergi|magazine|journal|magaza|news|press|basin|kariyer|career)(/|$)",
    re.IGNORECASE,
)

# Search-engine ownership verification files, which are technically valid HTML
# pages sitting at the site root and will otherwise win any weak match.
VERIFICATION_RE = re.compile(
    r"/(yandex_\w+|google[0-9a-f]{12,}|BingSiteAuth|pinterest-\w+)\.(html?|xml)$",
    re.IGNORECASE,
)

MAX_CHILD_SITEMAPS = 4
MAX_SITEMAP_BYTES = 12_000_000
MAX_URLS = 20_000


MAX_PRODUCT_CANDIDATES = 5


@dataclass
class Discovered:
    sitemap_urls: list[str]
    sitemap_reachable: bool
    sitemap_url_count: int
    category_url: str | None
    # Several candidates, because a sitemap that claims to hold products often
    # also holds store locators and magazine articles. The caller fetches these
    # in order and keeps the first one that behaves like a product page.
    product_candidates: list[str]
    product_source: str = "none"
    category_source: str = "none"

    @property
    def product_url(self) -> str | None:
        return self.product_candidates[0] if self.product_candidates else None

    @property
    def source(self) -> str:
        for value in (self.product_source, self.category_source):
            if value != "none":
                return value
        return "none"


async def discover(
    fetcher: Fetcher,
    domain: str,
    *,
    robots_sitemaps: list[str],
    home_html: str,
    home_final_url: str,
) -> Discovered:
    roots = list(dict.fromkeys(robots_sitemaps)) or [f"https://{domain}/sitemap.xml"]

    all_urls: list[str] = []
    product_urls: list[str] = []   # from a sitemap that says it holds products
    category_urls: list[str] = []
    reachable = False

    for root in roots[:2]:
        response = await fetcher.get(root, domain)
        if not response.ok or "<" not in response.text:
            continue
        reachable = True
        locs = _extract_locs(response.text)

        if "<sitemapindex" in response.text.lower():
            for child in _rank_children(locs)[:MAX_CHILD_SITEMAPS]:
                child_response = await fetcher.get(child, domain)
                if not child_response.ok or len(child_response.text) > MAX_SITEMAP_BYTES:
                    continue
                child_locs = _extract_locs(child_response.text)
                all_urls.extend(child_locs)
                # The file name is the strong signal: trust it over URL shape.
                if CATEGORY_SITEMAP_RE.search(child):
                    category_urls.extend(child_locs)
                elif PRODUCT_SITEMAP_RE.search(child):
                    product_urls.extend(child_locs)
                if len(all_urls) > MAX_URLS:
                    break
        else:
            all_urls.extend(locs)
            if CATEGORY_SITEMAP_RE.search(root):
                category_urls.extend(locs)
            elif PRODUCT_SITEMAP_RE.search(root):
                product_urls.extend(locs)

        if len(all_urls) > MAX_URLS:
            break

    candidates, product_source = _resolve_candidates(
        declared=product_urls, pool=all_urls, patterns=PRODUCT_PATTERNS
    )
    category_list, category_source = _resolve_candidates(
        declared=category_urls, pool=all_urls, patterns=CATEGORY_PATTERNS
    )
    category = category_list[0] if category_list else None

    # Fall back to the homepage's own links only if the sitemap gave nothing.
    if not candidates or category is None:
        links = _homepage_links(home_html, home_final_url, domain)
        if not candidates:
            picked = _pick(links, PRODUCT_PATTERNS)
            if picked:
                candidates, product_source = [picked], "homepage"
        if category is None:
            picked = _pick(links, CATEGORY_PATTERNS)
            if picked:
                category, category_source = picked, "homepage"

    return Discovered(
        sitemap_urls=roots[:2],
        sitemap_reachable=reachable,
        sitemap_url_count=len(all_urls),
        category_url=category,
        product_candidates=candidates,
        product_source=product_source,
        category_source=category_source,
    )


_LOC_RE = re.compile(r"<loc>\s*(.*?)\s*</loc>", re.IGNORECASE | re.DOTALL)


def _extract_locs(xml: str) -> list[str]:
    return [m.strip() for m in _LOC_RE.findall(xml) if m.strip().startswith("http")]


def _rank_children(urls: list[str]) -> list[str]:
    """Product sitemaps first, then category ones, then everything else."""

    def rank(url: str) -> tuple[int, int]:
        if CATEGORY_SITEMAP_RE.search(url):
            return (1, len(url))
        if PRODUCT_SITEMAP_RE.search(url):
            return (0, len(url))
        return (2, len(url))

    return sorted(urls, key=rank)


def _resolve_candidates(
    *, declared: list[str], pool: list[str], patterns: list[re.Pattern[str]]
) -> tuple[list[str], str]:
    """Prefer URLs the sitemap declared, then fall back to pattern matching."""
    usable = [u for u in declared if _usable(u)]
    if usable:
        # URLs matching a product pattern go first — when a sitemap holds a
        # mix, those are the safest bets. The rest are sampled across the file
        # rather than taken from the front, since sitemaps tend to lead with
        # edge cases (placeholders, sold-out items, redirect stubs).
        strong = [u for u in usable if any(p.search(urlsplit(u).path) for p in patterns)]
        ordered = strong + [u for u in _spread(usable) if u not in strong]
        return ordered[:MAX_PRODUCT_CANDIDATES], "sitemap_declared"

    matched = [
        u
        for pattern in patterns
        for u in pool
        if _usable(u) and pattern.search(urlsplit(u).path)
    ]
    if matched:
        return list(dict.fromkeys(matched))[:MAX_PRODUCT_CANDIDATES], "sitemap_pattern"
    return [], "none"


def _spread(urls: list[str], count: int = MAX_PRODUCT_CANDIDATES) -> list[str]:
    """Evenly spaced sample, so candidates are not all neighbours in the file."""
    if len(urls) <= count:
        return urls
    step = len(urls) / (count + 1)
    return [urls[int(step * (i + 1))] for i in range(count)]


def _usable(url: str) -> bool:
    path = urlsplit(url).path
    if not path or path == "/":
        return False
    if EXCLUDE_PREFIX_RE.search(path) or EXCLUDE_SEGMENT_RE.search(path):
        return False
    return not VERIFICATION_RE.search(path)


def _pick(urls: list[str], patterns: list[re.Pattern[str]]) -> str | None:
    """First URL matching the strongest pattern, skipping utility pages.

    Patterns are tried in order, so a Shopify `/products/` URL beats a weaker
    match elsewhere on the same site.
    """
    for pattern in patterns:
        for url in urls:
            if not _usable(url):
                continue
            if pattern.search(urlsplit(url).path):
                return url
    return None


def _homepage_links(html: str, base_url: str, domain: str) -> list[str]:
    tree = HTMLParser(html)
    links: list[str] = []
    for node in tree.css("a[href]"):
        href = node.attributes.get("href") or ""
        if not href or href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        absolute = urljoin(base_url, href)
        if domain in urlsplit(absolute).netloc:
            links.append(absolute)
    return list(dict.fromkeys(links))
