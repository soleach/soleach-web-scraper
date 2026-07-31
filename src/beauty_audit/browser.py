"""Headless browser capture.

Needed because the thing this study most wants to measure is invisible to plain
HTTP. Almost no site puts the Meta Pixel in its HTML any more: Google Tag
Manager injects it at runtime, so the only way to see it is to run the page and
watch what it asks the network for.

**We never click the cookie banner.** That is deliberate on two counts. Consent
is the site visitor's to give, not a crawler's. And measuring the pre-consent
state is the more interesting measurement anyway: every tracking request seen
here is one that fired *before* the visitor agreed to anything.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Self

from playwright.async_api import Browser, Playwright, async_playwright

from .config import USER_AGENT

# Beyond this, a page is either broken or endlessly polling; either way we have
# seen the tags that fire on load, which is what we came for.
NAVIGATION_TIMEOUT_MS = 45_000
# Tags fire after `load`, so we wait a bit longer. `networkidle` alone hangs on
# sites with long-polling widgets (chat, personalisation), which is most of
# retail, so it is used with a short budget and a hard fallback.
SETTLE_MS = 6_000


# Looks for a consent dialog the way a visitor would: an element that is
# actually on screen, big enough to be a banner, carrying accept-button text.
# Searching the raw HTML for "çerez" instead misses every English-language
# banner and every one rendered by a script into a container with no Turkish in
# it — which was the majority of the global brands in the pilot.
CONSENT_UI_PROBE = """
() => {
  const selector = [
    '[id*="cookie" i]', '[class*="cookie" i]',
    '[id*="consent" i]', '[class*="consent" i]',
    '[id*="cerez" i]', '[class*="cerez" i]',
    '[id*="onetrust" i]', '[id*="gdpr" i]', '[id*="kvkk" i]',
    '[role="dialog"]', '[aria-label*="cookie" i]'
  ].join(',');
  const accept = /kabul|onayl|izin\\s*ver|tamam|accept|allow|agree|got\\s*it|anladım/i;
  for (const node of document.querySelectorAll(selector)) {
    const box = node.getBoundingClientRect();
    if (box.width < 150 || box.height < 40) continue;
    const style = window.getComputedStyle(node);
    if (style.display === 'none' || style.visibility === 'hidden') continue;
    if (accept.test(node.innerText || '')) return true;
  }
  return false;
}
"""


# Is there a way to buy on this site, or does it send you elsewhere?
#
# Has to run against the rendered DOM. Turkish beauty storefronts are mostly
# JS-rendered, so searching the HTML source for a `/sepet` link finds nothing on
# sites that plainly do have a basket — in the pilot that mistake would have
# filed Flormar and Golden Rose as brochure sites.
STORE_PROBE = """
() => {
  // Two tiers, because they are not equally trustworthy. A link whose href
  // actually points at a basket URL is close to proof. An element that merely
  // has "cart" somewhere in its class name is not — L'Oréal's retailer
  // widgets carry such classes on sites that have no basket at all.
  const cartLinkSelector = [
    'a[href*="sepet" i]', 'a[href*="/cart" i]', 'a[href*="basket" i]',
    'a[href*="checkout" i]'
  ].join(',');
  const cartElementSelector = [
    '[class*="cart" i]', '[class*="sepet" i]', '[class*="basket" i]',
    '[id*="cart" i]', '[id*="sepet" i]',
    '[data-testid*="cart" i]', '[aria-label*="sepet" i]', '[aria-label*="cart" i]'
  ].join(',');

  // "Sepete ekle" means this site has a basket. "Satın al" does not — on a
  // catalogue site it opens a list of shops that stock the product. Only the
  // unambiguous phrasing counts as evidence of an own store.
  const addToCart = /sepete\\s*(ekle|at)|add\\s+to\\s+(cart|bag|basket)/i;

  // Turkish marketplaces and retail chains a brand site links to when it has
  // no basket of its own. `eczane` catches the dermocosmetic pharmacy channel.
  const retailer = new RegExp(
    'trendyol|hepsiburada|n11\\\\.com|amazon\\\\.com\\\\.tr|ciceksepeti|pttavm' +
    '|gratis\\\\.com|watsons|rossmann|migros|carrefoursa|a101|sokmarket' +
    '|boyner|morhipo|flo\\\\.com|sephora|douglas|eczane|dermo',
    'i'
  );

  const host = location.hostname.replace(/^www\\./, '');
  const found = new Set();
  for (const anchor of document.querySelectorAll('a[href]')) {
    const href = anchor.href || '';
    if (href.includes(host)) continue;
    const match = href.match(retailer);
    if (match) found.add(match[0].toLowerCase());
  }

  return {
    cartLinks: document.querySelectorAll(cartLinkSelector).length,
    cartElements: document.querySelectorAll(cartElementSelector).length,
    addToCart: addToCart.test(document.body ? document.body.innerText : ''),
    retailers: [...found]
  };
}
"""


@dataclass
class PageCapture:
    url: str
    final_url: str
    status: int | None
    html: str
    # Every URL the page requested. This is the actual payload of this module.
    requests: list[str] = field(default_factory=list)
    duration_ms: int = 0
    error: str | None = None
    # Whether a consent banner was on screen and unanswered when we looked.
    consent_ui: bool = False
    # Purchase-path signals read from the rendered DOM.
    cart_links: int = 0
    cart_elements: int = 0
    add_to_cart_text: bool = False
    retailer_links: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.error is None and self.status is not None and 200 <= self.status < 400


class BrowserSession:
    """One Chromium instance, one fresh context per page.

    A fresh context each time matters: cookies from the previous site would
    otherwise change what tags fire on the next one, and a returning-visitor
    state is not what we are measuring.
    """

    def __init__(self, concurrency: int = 2, headless: bool = True) -> None:
        self.concurrency = concurrency
        self.headless = headless
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._slot = asyncio.Semaphore(concurrency)

    async def __aenter__(self) -> Self:
        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(
            headless=self.headless,
            args=["--disable-blink-features=AutomationControlled"],
        )
        return self

    async def __aexit__(self, *exc: object) -> None:
        if self._browser is not None:
            await self._browser.close()
        if self._playwright is not None:
            await self._playwright.stop()

    async def capture(self, url: str) -> PageCapture:
        if self._browser is None:
            raise RuntimeError("BrowserSession must be used as an async context manager")

        async with self._slot:
            context = await self._browser.new_context(
                user_agent=USER_AGENT,
                locale="tr-TR",
                timezone_id="Europe/Istanbul",
                viewport={"width": 1366, "height": 900},
                ignore_https_errors=False,
            )
            requests: list[str] = []
            context.on("request", lambda request: requests.append(request.url))

            page = await context.new_page()
            started = asyncio.get_event_loop().time()
            capture = PageCapture(url=url, final_url=url, status=None, html="")

            try:
                response = await page.goto(
                    url, wait_until="load", timeout=NAVIGATION_TIMEOUT_MS
                )
                capture.status = response.status if response else None

                # Give tag managers time to inject and fire. `networkidle` is
                # the ideal signal but never arrives on many retail sites.
                try:
                    await page.wait_for_load_state("networkidle", timeout=SETTLE_MS)
                except Exception:
                    await page.wait_for_timeout(SETTLE_MS)

                capture.html = await page.content()
                capture.final_url = page.url
                try:
                    capture.consent_ui = bool(await page.evaluate(CONSENT_UI_PROBE))
                except Exception:
                    capture.consent_ui = False
                try:
                    store = await page.evaluate(STORE_PROBE)
                    capture.cart_links = int(store.get("cartLinks", 0))
                    capture.cart_elements = int(store.get("cartElements", 0))
                    capture.add_to_cart_text = bool(store.get("addToCart", False))
                    capture.retailer_links = sorted(store.get("retailers", []))
                except Exception:
                    # Leaves the defaults (no cart, no retailers). The page
                    # itself loaded, so the tag measurements stay valid; only
                    # the store classification degrades to "vitrin".
                    capture.cart_elements = 0
            except Exception as exc:
                capture.error = f"{type(exc).__name__}: {exc}"
            finally:
                capture.requests = requests
                capture.duration_ms = int(
                    (asyncio.get_event_loop().time() - started) * 1000
                )
                await context.close()

            return capture
