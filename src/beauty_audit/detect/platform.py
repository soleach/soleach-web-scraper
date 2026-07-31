"""E-commerce platform / CMS fingerprinting.

The Turkish market matters here. Most "what CMS is this site on" tools only know
Shopify, WooCommerce and Magento, so local platforms — Ticimax, İdeasoft,
T-Soft, ikas, Platin Market, Projesoft — get reported as "unknown" and vanish
from every dataset. They are a large share of Turkish beauty e-commerce, and
comparing their default SEO/tracking output against Shopify's is one of the more
useful things this study can do.

Signatures are ordered: the first match wins, so specific platforms are checked
before the generic CMS they are built on (WooCommerce before WordPress).
"""

from __future__ import annotations

import re
from dataclasses import dataclass

# (label, category, [regex patterns matched against raw HTML])
SIGNATURES: list[tuple[str, str, list[str]]] = [
    # --- Turkish e-commerce platforms -----------------------------------
    ("Ticimax", "tr_ecommerce", [r"ticimax", r"TicimaxJs", r"\.ticimax\.cloud"]),
    ("İdeasoft", "tr_ecommerce", [r"ideacdn\.net", r"ideasoft", r"idealcdn"]),
    ("T-Soft", "tr_ecommerce", [r"tsoftecommerce", r"/Data/EditorFiles/", r"tsoft\.com\.tr"]),
    ("ikas", "tr_ecommerce", [r"myikas\.com", r"cdn\.myikas", r"ikas\.com/"]),
    ("Platin Market", "tr_ecommerce", [r"platinmarket"]),
    ("Projesoft", "tr_ecommerce", [r"projesoft"]),
    ("Faprika", "tr_ecommerce", [r"faprika"]),
    ("Akinsoft", "tr_ecommerce", [r"akinsoft"]),
    # --- Global e-commerce platforms ------------------------------------
    ("Shopify", "global_ecommerce", [r"cdn\.shopify\.com", r"Shopify\.theme", r"/cdn/shop/"]),
    ("WooCommerce", "global_ecommerce", [r"wp-content/plugins/woocommerce", r"woocommerce-"]),
    ("Magento", "global_ecommerce", [r"Magento_", r"/static/version\d+/", r"mage/cookies"]),
    # `prestashop` must appear as a word. An earlier version also matched
    # `/themes/*/assets/`, which is just as true of WordPress and Drupal —
    # it labelled two WordPress sites and one Drupal site as PrestaShop.
    ("PrestaShop", "global_ecommerce", [r"\bprestashop\b", r"/modules/ps_", r"var\s+prestashop"]),
    ("BigCommerce", "global_ecommerce", [r"bigcommerce\.com", r"stencil-utils"]),
    ("Salesforce Commerce", "global_ecommerce", [r"demandware", r"/on/demandware\.store/"]),
    ("SAP Hybris", "global_ecommerce", [r"hybris", r"/_ui/responsive/"]),
    ("Shopware", "global_ecommerce", [r"shopware"]),
    # --- Site builders ---------------------------------------------------
    ("Wix", "builder", [r"wix\.com", r"wixstatic\.com", r"X-Wix-"]),
    ("Squarespace", "builder", [r"squarespace\.com", r"static1\.squarespace"]),
    ("Webflow", "builder", [r"webflow\.com", r"wf-"]),
    ("Shoppy/Tilda", "builder", [r"tildacdn"]),
    # --- Generic CMS -----------------------------------------------------
    ("WordPress", "cms", [r"wp-content", r"wp-includes", r"wp-json"]),
    ("Drupal", "cms", [r"drupal", r"/sites/default/files/"]),
    ("Joomla", "cms", [r"joomla", r"/media/jui/"]),
    # --- JS frameworks (not a platform, but worth recording) -------------
    ("Next.js", "framework", [r"__NEXT_DATA__", r"/_next/static"]),
    ("Nuxt", "framework", [r"__NUXT__", r"/_nuxt/"]),
    ("Gatsby", "framework", [r"___gatsby", r"/page-data/"]),
    ("Angular", "framework", [r"ng-version="]),
]

_COMPILED = [
    (label, category, [re.compile(p, re.IGNORECASE) for p in patterns])
    for label, category, patterns in SIGNATURES
]

_GENERATOR_RE = re.compile(
    r'<meta[^>]+name=["\']generator["\'][^>]+content=["\']([^"\']+)["\']', re.IGNORECASE
)


# `<meta name="generator">` is self-reported and authoritative when present.
GENERATOR_HINTS: list[tuple[str, str, str]] = [
    ("woocommerce", "WooCommerce", "global_ecommerce"),
    ("shopify", "Shopify", "global_ecommerce"),
    ("prestashop", "PrestaShop", "global_ecommerce"),
    ("shopware", "Shopware", "global_ecommerce"),
    ("wordpress", "WordPress", "cms"),
    ("drupal", "Drupal", "cms"),
    ("joomla", "Joomla", "cms"),
]


@dataclass
class PlatformInfo:
    platform: str | None
    category: str | None
    all_matches: list[str]
    generator_meta: str | None
    framework: str | None = None

    @property
    def label(self) -> str:
        return self.platform or "Bilinmiyor"

    @property
    def is_turkish_platform(self) -> bool:
        return self.category == "tr_ecommerce"


def detect(html: str, headers: dict[str, str] | None = None) -> PlatformInfo:
    headers = headers or {}
    # Header hints (e.g. `x-powered-by: Shopify`) count as part of the haystack.
    haystack = html + "\n" + "\n".join(f"{k}: {v}" for k, v in headers.items())

    matches: list[str] = []
    for label, _category, patterns in _COMPILED:
        if any(p.search(haystack) for p in patterns):
            matches.append(label)

    primary: str | None = None
    primary_category: str | None = None
    framework: str | None = None
    for label, category, _ in _COMPILED:
        if label not in matches:
            continue
        # Frameworks never win the "platform" slot — a Shopify store built with
        # Next.js is still a Shopify store — but they are worth recording.
        if category == "framework":
            framework = framework or label
        elif primary is None:
            primary, primary_category = label, category

    generator_match = _GENERATOR_RE.search(html)
    generator = generator_match.group(1).strip() if generator_match else None

    if generator:
        lowered = generator.lower()
        for needle, label, category in GENERATOR_HINTS:
            if needle not in lowered:
                continue
            # A self-report overrides nothing more specific than a generic CMS.
            # WooCommerce sites report themselves as "WordPress", and
            # WooCommerce is the useful answer.
            if primary is None or primary_category == "cms":
                primary, primary_category = label, category
            if label not in matches:
                matches.append(label)
            break

    return PlatformInfo(
        platform=primary,
        category=primary_category,
        all_matches=matches,
        generator_meta=generator,
        framework=framework,
    )
