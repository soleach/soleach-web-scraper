"""Per-brand audit: fetch, detect, flatten into one record.

Output is one flat dict per brand, written as JSON Lines. Flat because the
result has to survive a trip through a spreadsheet, and JSONL because it is
append-only: a run that dies at brand 140 of 200 keeps everything it collected,
and re-running skips what the HTTP cache already holds.
"""

from __future__ import annotations

import asyncio
import json
import os
from collections.abc import Callable
from contextlib import AsyncExitStack
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from .brands import Brand
from .browser import BrowserSession
from .config import CrawlConfig
from .detect import ai_crawlers, commerce, page, platform, tracking
from .discover import discover
from .fetch import Fetcher, Response

SCHEMA_VERSION = 1

# Bots reported as individual columns. The rest stay aggregated in the counts,
# so the CSV does not grow a column per crawler.
HEADLINE_BOTS = [
    "GPTBot",
    "OAI-SearchBot",
    "ChatGPT-User",
    "ClaudeBot",
    "Claude-User",
    "PerplexityBot",
    "Google-Extended",
    "CCBot",
    "Bytespider",
    "Googlebot",
]


async def audit_brand(
    fetcher: Fetcher, brand: Brand, browser: BrowserSession | None = None
) -> dict[str, Any]:
    record: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "audited_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "brand_name": brand.name,
        "domain": brand.domain,
        "segment": brand.segment,
    }

    # --- homepage --------------------------------------------------------
    home = await fetcher.get(brand.start_url, brand.domain)
    record |= _reachability(home, brand)

    if not home.ok:
        record["audit_status"] = "unreachable"
        # Still record the robots policy: a site can be down while robots.txt,
        # served from a CDN edge, answers fine.
        robots_info, _ = await fetcher.robots(brand.domain)
        record |= _ai_policy_fields(robots_info, home.headers, brand)
        record |= _empty_page_fields("home")
        record |= _empty_page_fields("category")
        record |= _empty_page_fields("product")
        record |= {
            "product_url": None,
            "product_verified": False,
            "product_attempts": 0,
            "product_commerce_signals": None,
            "product_price_count": None,
        }
        record |= _empty_discovery_fields()
        record |= _empty_tracking_fields()
        # `_empty_page_fields("home")` above blanks `home_status`/`home_error`,
        # so the real reason has to be put back. Without this every failure
        # reads as "not_fetched" and the most important question about the
        # unreachable third of a run — refused us, or does not exist? — becomes
        # unanswerable.
        record |= _reachability(home, brand)
        return record

    record["audit_status"] = "ok"

    # --- robots.txt + AI crawler policy ---------------------------------
    robots_info, _ = await fetcher.robots(brand.domain)
    record |= _ai_policy_fields(robots_info, home.headers, brand)

    # --- llms.txt --------------------------------------------------------
    record |= await _llms_txt_fields(fetcher, brand)

    # --- platform fingerprint -------------------------------------------
    platform_info = platform.detect(home.text, home.headers)
    record["platform"] = platform_info.label
    record["platform_category"] = platform_info.category
    record["platform_all_matches"] = "|".join(platform_info.all_matches)
    record["platform_is_turkish"] = platform_info.is_turkish_platform
    record["framework"] = platform_info.framework
    record["generator_meta"] = platform_info.generator_meta

    # --- homepage content ------------------------------------------------
    record |= _page_fields("home", home, brand.domain)

    # --- category + product pages ----------------------------------------
    found = await discover(
        fetcher,
        brand.domain,
        robots_sitemaps=robots_info.sitemaps,
        home_html=home.text,
        home_final_url=home.final_url,
    )
    record["sitemap_reachable"] = found.sitemap_reachable
    record["sitemap_url_count"] = found.sitemap_url_count
    record["sitemap_in_robots"] = len(robots_info.sitemaps) > 0
    record["discovery_source"] = found.source
    record["product_discovery"] = found.product_source
    record["category_discovery"] = found.category_source
    record["category_url"] = found.category_url

    # --- category page ----------------------------------------------------
    if found.category_url is None:
        record |= _empty_page_fields("category")
    else:
        response = await fetcher.get(found.category_url, brand.domain)
        if response.ok:
            record |= _page_fields("category", response, brand.domain)
        else:
            record |= _empty_page_fields("category")
            record["category_status"] = response.status
            record["category_error"] = response.error

    # --- product page -----------------------------------------------------
    record |= await _product_fields(fetcher, brand, found.product_candidates)

    # --- rendered page: advertising and analytics tags ---------------------
    if browser is None:
        record |= _empty_tracking_fields()
    else:
        record |= await _tracking_fields(
            fetcher,
            browser,
            brand,
            record.get("product_url"),
            platform_category=record.get("platform_category"),
            product_verified=bool(record.get("product_verified")),
        )

    return record


async def _tracking_fields(
    fetcher: Fetcher,
    browser: BrowserSession,
    brand: Brand,
    product_url: str | None,
    *,
    platform_category: str | None = None,
    product_verified: bool = False,
) -> dict[str, Any]:
    """Render the homepage (and product page) and read the tags that fire.

    robots.txt is checked before navigating, exactly as for a plain fetch —
    driving a real browser does not make a disallowed URL allowed.
    """
    fields = _empty_tracking_fields()

    if not await fetcher.allowed(brand.start_url, brand.domain):
        fields["browser_error"] = "robots_disallowed"
        return fields

    home = await browser.capture(brand.start_url)
    fields["browser_status"] = home.status
    fields["browser_error"] = home.error
    fields["browser_ms"] = home.duration_ms
    # Refused the browser while serving the same crawler over plain HTTP. The
    # giveaway is Chromium's `sec-ch-ua: "HeadlessChrome"` header, which it
    # sends regardless of the User-Agent we set. Recorded as a finding, not
    # worked around: retrying such a site in headful mode would be evasion, and
    # would also make the dataset a mix of two measurement modes.
    fields["browser_blocked"] = home.status in (401, 403, 429)

    if not home.ok:
        return fields

    store = commerce.detect(
        cart_links=home.cart_links,
        cart_elements=home.cart_elements,
        add_to_cart_text=home.add_to_cart_text,
        retailer_links=home.retailer_links,
        rendered_html=home.html,
        requests=home.requests,
        platform_category=platform_category,
        product_page_verified=product_verified,
    )
    fields |= {
        "store_type": store.store_type,
        "store_has_own_shop": store.has_own_store,
        "store_sells_online": store.sells_online,
        "store_evidence": "|".join(store.evidence),
        "store_cart_links": store.cart_links,
        "store_cart_elements": store.cart_elements,
        "store_add_to_cart_text": store.add_to_cart_text,
        "store_weak_signals": "|".join(store.weak_signals),
        "store_retailer_links": "|".join(store.retailer_links),
        "store_payment_providers": "|".join(store.payment_providers),
    }

    profile = tracking.detect(
        home.requests, home.html, brand.domain, consent_ui_visible=home.consent_ui
    )
    fields |= {
        "px_meta_pixel": profile.meta_pixel_fired,
        "px_meta_pixel_script": profile.meta_pixel_script,
        "px_meta_pixel_count": profile.meta_pixel_count,
        "px_meta_events": "|".join(profile.meta_events),
        "px_meta_event_id": profile.meta_event_id,
        "px_meta_pixel_without_capi": profile.meta_pixel_without_capi,
        "px_ga4": profile.ga4,
        "px_ga4_count": profile.ga4_count,
        "px_gtm": profile.gtm,
        "px_gtag": profile.gtag,
        "px_google_ads": profile.google_ads,
        "px_consent_mode": profile.consent_mode,
        "px_consent_mode_v2": profile.consent_mode_v2,
        "px_consent_ad_storage": profile.consent_ad_storage,
        "px_consent_analytics_storage": profile.consent_analytics_storage,
        "px_cmp": profile.cmp,
        "px_custom_banner": profile.custom_banner,
        "px_consent_ui_visible": profile.consent_ui_visible,
        "px_has_consent_ui": profile.has_consent_ui,
        "px_verdict": profile.verdict,
        "px_vendors": "|".join(profile.vendors),
        "px_vendor_count": len(profile.vendors),
        "px_tag_count": profile.tag_count,
        "px_third_party_domains": profile.third_party_domains,
        "px_total_requests": profile.total_requests,
        "px_marketing_before_consent": profile.marketing_tags_before_consent,
    }

    # The product page is where `ViewContent` should fire. A shop running the
    # pixel but never firing ViewContent cannot build product audiences or
    # optimise for catalogue events, which is a more specific and more useful
    # finding than "has a pixel".
    if product_url and await fetcher.allowed(product_url, brand.domain):
        product = await browser.capture(product_url)
        fields["px_product_captured"] = product.ok
        if product.ok:
            product_profile = tracking.detect(
                product.requests,
                product.html,
                brand.domain,
                consent_ui_visible=product.consent_ui,
            )
            fields |= {
                "px_product_meta_pixel": product_profile.meta_pixel_fired,
                "px_product_meta_events": "|".join(product_profile.meta_events),
                "px_product_viewcontent": "ViewContent" in product_profile.meta_events,
                "px_product_event_id": product_profile.meta_event_id,
            }

    return fields


async def _product_fields(
    fetcher: Fetcher, brand: Brand, candidates: list[str]
) -> dict[str, Any]:
    """Try candidates until one behaves like a product page.

    Verification deliberately uses commerce UI signals (cart button, price,
    quantity field) and never structured data. Selecting on `Product` markup
    would guarantee that every page we measure has `Product` markup, which is
    the metric — the study would report ~100% and mean nothing.

    When nothing verifies we keep the first candidate and mark it unverified,
    rather than silently dropping the brand. Analyses that need a clean
    denominator can filter on `product_verified`.
    """
    if not candidates:
        fields = _empty_page_fields("product")
        fields |= {
            "product_url": None,
            "product_verified": False,
            "product_attempts": 0,
            "product_commerce_signals": None,
            "product_price_count": None,
        }
        return fields

    first: tuple[Response, str, int, int] | None = None

    for attempt, url in enumerate(candidates, 1):
        response = await fetcher.get(url, brand.domain)
        if not response.ok:
            continue
        verdict, signals, prices = page.looks_like_product_page(response.text)
        if first is None:
            first = (response, url, signals, prices)

        if verdict:
            fields = _page_fields("product", response, brand.domain)
            fields |= {
                "product_url": url,
                "product_verified": True,
                "product_attempts": attempt,
                "product_commerce_signals": signals,
                "product_price_count": prices,
            }
            return fields

    if first is not None:
        response, url, signals, prices = first
        fields = _page_fields("product", response, brand.domain)
        fields |= {
            "product_url": url,
            "product_verified": False,
            "product_attempts": len(candidates),
            "product_commerce_signals": signals,
            "product_price_count": prices,
        }
        return fields

    fields = _empty_page_fields("product")
    fields |= {
        "product_url": candidates[0],
        "product_verified": False,
        "product_attempts": len(candidates),
        "product_commerce_signals": None,
        "product_price_count": None,
    }
    return fields


# ---------------------------------------------------------------- sections


def _reachability(home: Response, brand: Brand) -> dict[str, Any]:
    final_host = ""
    if home.final_url:
        from urllib.parse import urlsplit

        final_host = (urlsplit(home.final_url).hostname or "").lower()

    return {
        "home_status": home.status,
        "home_error": home.error,
        "home_final_url": home.final_url,
        "home_redirected": bool(home.final_url) and home.final_url != brand.start_url,
        "home_redirected_offsite": bool(final_host) and brand.domain not in final_host,
        "home_elapsed_ms": home.elapsed_ms,
        "home_bytes": home.body_bytes,
        "https_ok": home.ok and home.final_url.startswith("https://"),
        "hsts": "strict-transport-security" in home.headers,
        "server_header": home.headers.get("server"),
        "encoding_used": home.encoding_used,
        "encoding_mismatch": home.encoding_mismatch,
        "from_cache": home.from_cache,
    }


def _ai_policy_fields(robots_info, home_headers: dict[str, str], brand: Brand) -> dict[str, Any]:
    policy = ai_crawlers.detect(
        robots_raw=robots_info.raw,
        robots_found=robots_info.fetched,
        robots_status=robots_info.status,
        home_headers=home_headers,
        site_root=brand.start_url,
    )

    fields: dict[str, Any] = {
        "robots_found": policy.robots_found,
        "robots_status": policy.robots_status,
        "robots_bytes": policy.robots_bytes,
        "robots_crawl_delay": robots_info.crawl_delay,
        "robots_sitemap_count": len(robots_info.sitemaps),
        "ai_policy": policy.policy_label,
        "ai_mentions_bots": policy.mentions_ai_bots,
        "ai_named_bots": "|".join(policy.named_bots),
        "ai_retrieval_allowed": policy.retrieval_allowed,
        "ai_retrieval_total": len(ai_crawlers.RETRIEVAL_BOTS),
        "ai_training_allowed": policy.training_allowed,
        "ai_training_total": len(ai_crawlers.TRAINING_BOTS),
        "ai_blocks_any_retrieval": policy.blocks_any_retrieval,
        "ai_blocks_all_retrieval": policy.blocks_all_retrieval,
        "ai_blocks_any_training": policy.blocks_any_training,
        "search_bots_allowed": policy.search_allowed,
        "wildcard_disallow_all": policy.has_wildcard_disallow_all,
        "cdn": policy.cdn,
        # robots.txt cannot show firewall rules. When a CDN is in front and the
        # site expresses no AI policy, "allowed" is an assumption, not a fact.
        "waf_opacity_risk": bool(policy.cdn) and not policy.mentions_ai_bots,
    }
    for bot in HEADLINE_BOTS:
        fields[f"bot_{bot.replace('-', '_').lower()}_allowed"] = policy.per_bot.get(bot, True)
    return fields


# A file containing just "# LLMs.txt" is a placeholder, not an answer-engine
# strategy. Counting it the same as a real one overstates adoption, which is
# the headline number here, so anything below this is reported separately.
LLMS_TXT_USEFUL_BYTES = 200


async def _llms_txt_fields(fetcher: Fetcher, brand: Brand) -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for name, key in (("llms.txt", "llms_txt"), ("llms-full.txt", "llms_full_txt")):
        response = await fetcher.get(f"https://{brand.domain}/{name}", brand.domain)
        # Many sites answer 200 with an HTML 404 page. Require it to look like
        # text, not markup.
        looks_like_text = response.ok and "<html" not in response.text[:2000].lower()
        present = bool(looks_like_text and response.text.strip())
        size = response.body_bytes if looks_like_text else 0
        fields[f"{key}_present"] = present
        fields[f"{key}_bytes"] = size
        fields[f"{key}_useful"] = present and size >= LLMS_TXT_USEFUL_BYTES
    return fields


def _page_fields(label: str, response: Response, domain: str) -> dict[str, Any]:
    seo = page.parse_seo(response.text, domain)
    sd = page.parse_structured_data(response.text)

    fields = {
        f"{label}_status": response.status,
        f"{label}_error": None,
        f"{label}_bytes": response.body_bytes,
        f"{label}_elapsed_ms": response.elapsed_ms,
        f"{label}_title": seo.title,
        f"{label}_title_len": seo.title_length,
        f"{label}_desc_len": seo.meta_description_length,
        f"{label}_has_canonical": seo.canonical is not None,
        f"{label}_lang": seo.lang,
        f"{label}_hreflang_count": seo.hreflang_count,
        f"{label}_has_viewport": seo.has_viewport,
        f"{label}_og_tags": seo.og_tags,
        f"{label}_h1_count": seo.h1_count,
        f"{label}_noindex": seo.noindex,
        f"{label}_word_count": seo.word_count,
        f"{label}_internal_links": seo.internal_links,
        f"{label}_jsonld_blocks": sd.jsonld_blocks,
        f"{label}_jsonld_invalid": sd.jsonld_invalid,
        f"{label}_schema_types": "|".join(sd.types),
        f"{label}_has_organization": sd.has_organization,
        f"{label}_has_breadcrumb": sd.has_breadcrumb,
        f"{label}_has_faq": sd.has_faq,
        f"{label}_has_product": sd.has_product,
    }
    if label == "product":
        fields |= {
            "product_has_offers": sd.product_has_offers,
            "product_has_price": sd.product_has_price,
            "product_has_availability": sd.product_has_availability,
            "product_has_rating": sd.product_has_rating,
            "product_has_brand": sd.product_has_brand,
            "product_schema_completeness": sd.product_completeness,
        }
    return fields


def _empty_page_fields(label: str) -> dict[str, Any]:
    fields: dict[str, Any] = {
        f"{label}_status": None,
        f"{label}_error": "not_fetched",
        f"{label}_bytes": None,
        f"{label}_elapsed_ms": None,
        f"{label}_title": None,
        f"{label}_title_len": None,
        f"{label}_desc_len": None,
        f"{label}_has_canonical": None,
        f"{label}_lang": None,
        f"{label}_hreflang_count": None,
        f"{label}_has_viewport": None,
        f"{label}_og_tags": None,
        f"{label}_h1_count": None,
        f"{label}_noindex": None,
        f"{label}_word_count": None,
        f"{label}_internal_links": None,
        f"{label}_jsonld_blocks": None,
        f"{label}_jsonld_invalid": None,
        f"{label}_schema_types": None,
        f"{label}_has_organization": None,
        f"{label}_has_breadcrumb": None,
        f"{label}_has_faq": None,
        f"{label}_has_product": None,
    }
    if label == "product":
        fields |= {
            "product_has_offers": None,
            "product_has_price": None,
            "product_has_availability": None,
            "product_has_rating": None,
            "product_has_brand": None,
            "product_schema_completeness": None,
        }
    return fields


def _empty_tracking_fields() -> dict[str, Any]:
    return {
        "browser_status": None,
        "browser_error": None,
        "browser_ms": None,
        "browser_blocked": None,
        "store_type": None,
        "store_has_own_shop": None,
        "store_sells_online": None,
        "store_evidence": None,
        "store_cart_links": None,
        "store_cart_elements": None,
        "store_add_to_cart_text": None,
        "store_weak_signals": None,
        "store_retailer_links": None,
        "store_payment_providers": None,
        "px_meta_pixel": None,
        "px_meta_pixel_script": None,
        "px_meta_pixel_count": None,
        "px_meta_events": None,
        "px_meta_event_id": None,
        "px_meta_pixel_without_capi": None,
        "px_ga4": None,
        "px_ga4_count": None,
        "px_gtm": None,
        "px_gtag": None,
        "px_google_ads": None,
        "px_consent_mode": None,
        "px_consent_mode_v2": None,
        "px_consent_ad_storage": None,
        "px_consent_analytics_storage": None,
        "px_cmp": None,
        "px_custom_banner": None,
        "px_consent_ui_visible": None,
        "px_has_consent_ui": None,
        "px_verdict": None,
        "px_vendors": None,
        "px_vendor_count": None,
        "px_tag_count": None,
        "px_third_party_domains": None,
        "px_total_requests": None,
        "px_marketing_before_consent": None,
        "px_product_captured": None,
        "px_product_meta_pixel": None,
        "px_product_meta_events": None,
        "px_product_viewcontent": None,
        "px_product_event_id": None,
    }


def _empty_discovery_fields() -> dict[str, Any]:
    return {
        "sitemap_reachable": False,
        "sitemap_url_count": 0,
        "sitemap_in_robots": False,
        "discovery_source": "none",
        "product_discovery": "none",
        "category_discovery": "none",
        "category_url": None,
        "product_url": None,
        "llms_txt_present": False,
        "llms_txt_bytes": 0,
        "llms_txt_useful": False,
        "llms_full_txt_present": False,
        "llms_full_txt_bytes": 0,
        "llms_full_txt_useful": False,
        "platform": "Bilinmiyor",
        "platform_category": None,
        "platform_all_matches": "",
        "platform_is_turkish": False,
        "framework": None,
        "generator_meta": None,
    }


# ------------------------------------------------------------------- runner


async def run_audit(
    brands: list[Brand],
    config: CrawlConfig,
    out_path: Path,
    *,
    on_done: Callable[[Brand, dict[str, Any], int], None] | None = None,
    resume: bool = True,
    use_browser: bool = True,
    retry_failed: bool = False,
) -> list[dict[str, Any]]:
    """Audit every brand, appending each result to `out_path` as it lands."""
    out_path.parent.mkdir(parents=True, exist_ok=True)

    # A full run takes hours, which makes it very easy to start a second one in
    # another terminal believing the first has hung. Both then append to the
    # same file and every duplicated brand is counted twice in the results.
    lock_path = out_path.with_suffix(out_path.suffix + ".lock")
    if lock_path.exists():
        try:
            owner = int(lock_path.read_text().strip())
            os.kill(owner, 0)
        except (ValueError, ProcessLookupError, OSError):
            lock_path.unlink(missing_ok=True)  # stale lock from a killed run
        else:
            raise RuntimeError(
                f"{out_path} için zaten çalışan bir tarama var (PID {owner}). "
                f"Gerçekten durduysa {lock_path} dosyasını silin."
            )
    lock_path.write_text(str(os.getpid()))

    already: dict[str, dict[str, Any]] = {}
    if resume and out_path.exists():
        for line in out_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            # A brand that came back unreachable can be retried without
            # discarding the hours already spent on the ones that worked.
            if retry_failed and record.get("audit_status") != "ok":
                continue
            already[record.get("domain", "")] = record

    todo = [b for b in brands if b.domain not in already]
    results: list[dict[str, Any]] = [already[b.domain] for b in brands if b.domain in already]

    if not todo:
        lock_path.unlink(missing_ok=True)
        return results

    completed = len(results)
    lock = asyncio.Lock()

    async with AsyncExitStack() as stack:
        fetcher = await stack.enter_async_context(Fetcher(config))
        browser: BrowserSession | None = None
        if use_browser:
            browser = await stack.enter_async_context(
                BrowserSession(concurrency=config.browser_concurrency)
            )

        # Per-domain pacing lives in Fetcher; here we just bound how many
        # brands are in flight so slow sites do not stall the whole run.
        gate = asyncio.Semaphore(config.concurrency)

        async def worker(brand: Brand) -> None:
            nonlocal completed
            async with gate:
                try:
                    record = await audit_brand(fetcher, brand, browser)
                except Exception as exc:  # one bad site must not kill the run
                    record = {
                        "schema_version": SCHEMA_VERSION,
                        "audited_at": datetime.now(UTC).isoformat(timespec="seconds"),
                        "brand_name": brand.name,
                        "domain": brand.domain,
                        "segment": brand.segment,
                        "audit_status": "error",
                        "home_error": f"{type(exc).__name__}: {exc}",
                    }
            async with lock:
                results.append(record)
                completed += 1
                with out_path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(record, ensure_ascii=False) + "\n")
                if on_done:
                    on_done(brand, record, completed)

        try:
            await asyncio.gather(*(worker(b) for b in todo))
        finally:
            lock_path.unlink(missing_ok=True)

    return results
