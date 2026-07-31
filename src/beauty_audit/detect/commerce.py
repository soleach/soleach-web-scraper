"""Does this brand actually sell on its own site?

A surprising share of beauty brand sites in Turkey are catalogues, not shops.
Global brands in particular run a `.com.tr` that describes products and then
hands you off to Trendyol, Gratis or a pharmacy. Treating those as failed shops
would be wrong twice over: their missing `Product` schema and missing
`ViewContent` event are not mistakes, they are the absence of a thing that was
never there.

Separating them makes the rest of the dataset usable. GEO, structured data and
technical hygiene apply to every brand; product-page and purchase-funnel
metrics only apply to brands that have a funnel.

Three outcomes:

* `kendi_magazasi` — you can put something in a basket here.
* `pazaryeri_yonlendirme` — no basket, but the site links out to marketplaces
  or pharmacies. The brand sells; just not here.
* `vitrin` — no purchase path found at all. Read this as "we could not find
  one", not "this brand does not sell anywhere".
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# Turkish payment infrastructure alongside the international names. Seeing one
# of these on a page is close to proof of a working checkout.
PAYMENT_PROVIDERS: dict[str, re.Pattern[str]] = {
    "iyzico": re.compile(r"iyzico|iyzipay", re.IGNORECASE),
    "paytr": re.compile(r"paytr\.com", re.IGNORECASE),
    "craftgate": re.compile(r"craftgate", re.IGNORECASE),
    "param": re.compile(r"param\.com\.tr|parampos", re.IGNORECASE),
    "sipay": re.compile(r"sipay\.com", re.IGNORECASE),
    "masterpass": re.compile(r"masterpass", re.IGNORECASE),
    "paycell": re.compile(r"paycell", re.IGNORECASE),
    "stripe": re.compile(r"js\.stripe\.com", re.IGNORECASE),
    "paypal": re.compile(r"paypal\.com/sdk", re.IGNORECASE),
    "shopier": re.compile(r"shopier", re.IGNORECASE),
}

# A stray element whose class contains "cart" is not a shop — retailer widgets
# on catalogue sites carry those classes. Only a link that actually points at a
# basket URL counts on its own.
CART_LINK_THRESHOLD = 1

ECOMMERCE_CATEGORIES = {"global_ecommerce", "tr_ecommerce"}


@dataclass
class StoreProfile:
    cart_links: int = 0
    cart_elements: int = 0
    add_to_cart_text: bool = False
    retailer_links: list[str] = field(default_factory=list)
    payment_providers: list[str] = field(default_factory=list)
    platform_is_ecommerce: bool = False
    product_page_verified: bool = False
    # Which signal decided it, so a surprising row can be traced.
    evidence: list[str] = field(default_factory=list)
    # Suggestive but not sufficient; recorded for review, never decisive.
    weak_signals: list[str] = field(default_factory=list)

    @property
    def has_own_store(self) -> bool:
        return bool(self.evidence)

    @property
    def store_type(self) -> str:
        if self.has_own_store:
            return "kendi_magazasi"
        if self.retailer_links:
            return "pazaryeri_yonlendirme"
        return "vitrin"

    @property
    def sells_online(self) -> bool:
        """Own shop or a demonstrable route to buying elsewhere."""
        return self.store_type != "vitrin"


def detect(
    *,
    cart_links: int,
    cart_elements: int,
    add_to_cart_text: bool,
    retailer_links: list[str],
    rendered_html: str,
    requests: list[str],
    platform_category: str | None,
    product_page_verified: bool,
) -> StoreProfile:
    profile = StoreProfile(
        cart_links=cart_links,
        cart_elements=cart_elements,
        add_to_cart_text=add_to_cart_text,
        retailer_links=sorted(set(retailer_links)),
        platform_is_ecommerce=platform_category in ECOMMERCE_CATEGORIES,
        product_page_verified=product_page_verified,
    )

    haystack = rendered_html + "\n" + "\n".join(requests)
    profile.payment_providers = sorted(
        label for label, pattern in PAYMENT_PROVIDERS.items() if pattern.search(haystack)
    )

    # Any one of these is enough; they are recorded together so a
    # single-signal call can be reviewed rather than taken on trust.
    if cart_links >= CART_LINK_THRESHOLD:
        profile.evidence.append("sepet_linki")
    if add_to_cart_text:
        profile.evidence.append("sepete_ekle_metni")
    if profile.platform_is_ecommerce:
        profile.evidence.append("eticaret_altyapisi")
    if profile.payment_providers:
        profile.evidence.append("odeme_saglayici")
    # Deliberately not evidence on its own. Product-page verification accepts
    # "Satın al", which on a catalogue site opens a retailer list rather than a
    # basket — trusting it alone filed two brochure sites as shops.
    if product_page_verified:
        profile.weak_signals.append("dogrulanmis_urun_sayfasi")
    if cart_elements:
        profile.weak_signals.append("sepet_gorunumlu_oge")

    return profile
