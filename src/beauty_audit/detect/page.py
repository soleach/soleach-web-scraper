"""Page-level signals: SEO basics and structured data.

Structured data is the part that matters most for the GEO question. An answer
engine reading a product page can only state a price or a rating confidently if
the page says so in a machine-readable way. `Product` markup that omits `offers`
is the common half-done case, so we record completeness rather than mere
presence.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field

from selectolax.parser import HTMLParser


@dataclass
class SeoBasics:
    title: str | None
    title_length: int
    meta_description: str | None
    meta_description_length: int
    canonical: str | None
    lang: str | None
    hreflang_count: int
    hreflang_langs: list[str] = field(default_factory=list)
    has_viewport: bool = False
    og_tags: int = 0
    twitter_tags: int = 0
    h1_count: int = 0
    h1_text: str | None = None
    noindex: bool = False
    word_count: int = 0
    internal_links: int = 0
    external_links: int = 0


@dataclass
class StructuredData:
    jsonld_blocks: int
    jsonld_invalid: int
    types: list[str] = field(default_factory=list)
    has_organization: bool = False
    has_website: bool = False
    has_breadcrumb: bool = False
    has_faq: bool = False
    has_product: bool = False
    # Product completeness — only meaningful when has_product is True.
    product_has_offers: bool = False
    product_has_price: bool = False
    product_has_availability: bool = False
    product_has_rating: bool = False
    product_has_brand: bool = False
    microdata_itemtypes: int = 0

    @property
    def product_completeness(self) -> float | None:
        """Share of the five fields an answer engine actually wants."""
        if not self.has_product:
            return None
        fields = [
            self.product_has_offers,
            self.product_has_price,
            self.product_has_availability,
            self.product_has_rating,
            self.product_has_brand,
        ]
        return round(sum(fields) / len(fields), 2)


_WORD_RE = re.compile(r"\w+", re.UNICODE)

# Signals that a page is a real product page, chosen to be **independent of
# structured data**. Verifying with `Product` JSON-LD would be circular: we
# would keep trying candidate URLs until we found one with the markup, and then
# report that ~100% of product pages have the markup. These look at the
# commerce UI instead — a cart button, a price, a quantity field.
_COMMERCE_SIGNALS = [
    re.compile(
        r"sepete\s*(ekle|at)|add\s+to\s+(cart|bag|basket)|satın\s*al|hemen\s*al|buy\s+now",
        re.IGNORECASE,
    ),
    re.compile(
        r"""itemprop=["']price["']|₺\s*\d|\d+[.,]\d{2}\s*(?:TL|₺)|"price"\s*:""",
        re.IGNORECASE,
    ),
    re.compile(
        r"""name=["']quantity["']|id=["']qty["']|data-product-id|data-variant-id""",
        re.IGNORECASE,
    ),
]


_PRICE_OCCURRENCE_RE = re.compile(r"\d+[.,]\d{2}\s*(?:TL|₺)|₺\s*\d+(?:[.,]\d+)?", re.IGNORECASE)

# A product page shows one price, maybe a few (was/now, variants). A listing
# page shows one per tile. Kept as a loose backstop only: plenty of genuine
# product pages carry a "you may also like" carousel with 40 more prices in it.
LISTING_PRICE_THRESHOLD = 60

# Open Graph types that mean "this is editorial content, not a product". Used
# as a *negative* filter only. That direction matters: excluding pages the site
# itself declares as articles cannot bias the structured-data metric, whereas
# selecting *for* a positive markup signal would.
EDITORIAL_OG_TYPES = {"article", "blog", "news", "website.blog", "video"}


def og_type(html: str) -> str | None:
    node = HTMLParser(html).css_first('meta[property="og:type"]')
    if node is None:
        return None
    value = node.attributes.get("content")
    return value.strip().lower() if value else None


def commerce_signals(html: str) -> int:
    """How many independent commerce indicators the page shows (0-3)."""
    return sum(1 for pattern in _COMMERCE_SIGNALS if pattern.search(html))


def price_occurrences(html: str) -> int:
    return len(_PRICE_OCCURRENCE_RE.findall(html))


def looks_like_product_page(html: str) -> tuple[bool, int, int]:
    """(verdict, signal count, price count).

    Heuristic, and still imperfect — a blog post carrying a "related products"
    carousel passes the commerce checks on its own, which is why the `og:type`
    exclusion is applied first. Rows carry `product_verified` so analyses can
    use a clean denominator, and the raw counts are kept so a surprising
    verdict can be re-examined without re-crawling.
    """
    signals = commerce_signals(html)
    prices = price_occurrences(html)
    if og_type(html) in EDITORIAL_OG_TYPES:
        return False, signals, prices
    verdict = signals >= 2 and prices <= LISTING_PRICE_THRESHOLD
    return verdict, signals, prices


def parse_seo(html: str, base_domain: str) -> SeoBasics:
    tree = HTMLParser(html)

    title_node = tree.css_first("title")
    title = title_node.text(strip=True) if title_node else None

    desc = _meta_content(tree, "description")
    canonical_node = tree.css_first('link[rel="canonical"]')
    canonical = canonical_node.attributes.get("href") if canonical_node else None

    html_node = tree.css_first("html")
    lang = html_node.attributes.get("lang") if html_node else None

    hreflangs = [
        n.attributes.get("hreflang", "")
        for n in tree.css('link[rel="alternate"]')
        if n.attributes.get("hreflang")
    ]

    robots_meta = (_meta_content(tree, "robots") or "").lower()

    h1_nodes = tree.css("h1")
    h1_text = h1_nodes[0].text(strip=True) if h1_nodes else None

    body = tree.css_first("body")
    text = body.text(separator=" ", strip=True) if body else ""

    internal = external = 0
    for a in tree.css("a[href]"):
        href = a.attributes.get("href") or ""
        if href.startswith(("#", "mailto:", "tel:", "javascript:")):
            continue
        if href.startswith("http"):
            if base_domain in href:
                internal += 1
            else:
                external += 1
        else:
            internal += 1

    return SeoBasics(
        title=title,
        title_length=len(title or ""),
        meta_description=desc,
        meta_description_length=len(desc or ""),
        canonical=canonical,
        lang=lang,
        hreflang_count=len(hreflangs),
        hreflang_langs=sorted({h.lower() for h in hreflangs}),
        has_viewport=tree.css_first('meta[name="viewport"]') is not None,
        og_tags=len(tree.css('meta[property^="og:"]')),
        twitter_tags=len(tree.css('meta[name^="twitter:"]')),
        h1_count=len(h1_nodes),
        h1_text=h1_text[:200] if h1_text else None,
        noindex="noindex" in robots_meta,
        word_count=len(_WORD_RE.findall(text)),
        internal_links=internal,
        external_links=external,
    )


def _meta_content(tree: HTMLParser, name: str) -> str | None:
    node = tree.css_first(f'meta[name="{name}"]')
    if node is None:
        node = tree.css_first(f'meta[property="og:{name}"]')
    if node is None:
        return None
    value = node.attributes.get("content")
    return value.strip() if value else None


def parse_structured_data(html: str) -> StructuredData:
    tree = HTMLParser(html)
    result = StructuredData(jsonld_blocks=0, jsonld_invalid=0)

    types: set[str] = set()
    product_nodes: list[dict] = []

    for node in tree.css('script[type="application/ld+json"]'):
        raw = node.text()
        if not raw or not raw.strip():
            continue
        result.jsonld_blocks += 1
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            # Unescaped quotes in generated markup are extremely common —
            # counting these is itself a finding.
            result.jsonld_invalid += 1
            continue

        for entity in _walk_entities(data):
            entity_type = entity.get("@type")
            for t in _as_list(entity_type):
                if isinstance(t, str):
                    types.add(t)
                    if t.lower() == "product":
                        product_nodes.append(entity)

    result.types = sorted(types)
    lowered = {t.lower() for t in types}
    result.has_organization = bool(lowered & {"organization", "corporation", "localbusiness",
                                              "onlinestore", "store", "healthandbeautybusiness"})
    result.has_website = "website" in lowered
    result.has_breadcrumb = "breadcrumblist" in lowered
    result.has_faq = "faqpage" in lowered
    result.has_product = bool(product_nodes)

    for product in product_nodes:
        offers = product.get("offers")
        if offers:
            result.product_has_offers = True
            for offer in _as_list(offers):
                if isinstance(offer, dict):
                    if offer.get("price") or offer.get("priceSpecification"):
                        result.product_has_price = True
                    if offer.get("availability"):
                        result.product_has_availability = True
        if product.get("aggregateRating") or product.get("review"):
            result.product_has_rating = True
        if product.get("brand"):
            result.product_has_brand = True

    result.microdata_itemtypes = len(tree.css("[itemtype]"))
    return result


def _as_list(value: object) -> list:
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _walk_entities(data: object, depth: int = 0):
    """Yield every dict that looks like a schema.org entity.

    Handles the three shapes seen in the wild: a bare object, a top-level list,
    and an `@graph` wrapper.
    """
    if depth > 6:
        return
    if isinstance(data, list):
        for item in data:
            yield from _walk_entities(item, depth + 1)
    elif isinstance(data, dict):
        if "@graph" in data:
            yield from _walk_entities(data["@graph"], depth + 1)
        if "@type" in data:
            yield data
        for value in data.values():
            if isinstance(value, (dict, list)):
                yield from _walk_entities(value, depth + 1)
