"""Offline tests. No network: every case is a literal fixture.

Several of these are regression tests for bugs found while running the pilot.
They are marked as such, because each one produced plausible-looking but wrong
data rather than an error, which is the failure mode that actually matters in a
study like this.
"""

from __future__ import annotations

import pandas as pd
import pytest

from beauty_audit import anonymize
from beauty_audit.brands import BrandListError, load_brands, normalise_domain
from beauty_audit.detect import ai_crawlers, commerce, page, platform, tracking
from beauty_audit.discover import CATEGORY_PATTERNS, PRODUCT_PATTERNS, _pick, _usable
from beauty_audit.fetch import decode_body

# --------------------------------------------------------------- brand list


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("flormar.com.tr", "flormar.com.tr"),
        ("www.flormar.com.tr", "flormar.com.tr"),
        ("https://www.gratis.com/kampanyalar?x=1", "gratis.com"),
        ("HTTP://Farmasi.COM.TR/", "farmasi.com.tr"),
        ("tr.oriflame.com", "tr.oriflame.com"),  # meaningful subdomain kept
        ("example.co.uk:8443/path", "example.co.uk"),
    ],
)
def test_normalise_domain(raw, expected):
    assert normalise_domain(raw) == expected


def test_normalise_domain_rejects_nonsense():
    with pytest.raises(BrandListError):
        normalise_domain("not-a-domain")


def test_load_brands_txt(tmp_path):
    path = tmp_path / "brands.txt"
    path.write_text(
        "# yorum\n"
        "## Yerli\n"
        "flormar.com.tr | Flormar\n"
        "https://www.farmasi.com.tr/\n"
        "\n"
        "## Perakende\n"
        "gratis.com   # satır sonu yorumu\n"
        "GRATIS.com\n",  # duplicate, different case
        encoding="utf-8",
    )
    brands = load_brands(path)

    assert [b.domain for b in brands] == ["flormar.com.tr", "farmasi.com.tr", "gratis.com"]
    assert brands[0].name == "Flormar"
    assert brands[1].name == "Farmasi"  # derived from the domain
    assert brands[0].segment == "Yerli"
    assert brands[2].segment == "Perakende"


def test_load_brands_reports_bad_line_numbers(tmp_path):
    path = tmp_path / "brands.txt"
    path.write_text("ok.com\n???\n", encoding="utf-8")
    with pytest.raises(BrandListError, match="satır 2"):
        load_brands(path)


# ------------------------------------------------------------- ai crawlers

ROBOTS_BLOCK_EVERYTHING_AI = """
User-agent: GPTBot
Disallow: /

User-agent: OAI-SearchBot
Disallow: /

User-agent: PerplexityBot
Disallow: /

User-agent: *
Allow: /
"""

ROBOTS_TRAINING_ONLY = """
User-agent: GPTBot
Disallow: /

User-agent: CCBot
Disallow: /

User-agent: *
Allow: /
"""


def _policy(raw: str):
    return ai_crawlers.detect(
        robots_raw=raw,
        robots_found=True,
        robots_status=200,
        home_headers={},
        site_root="https://example.com/",
    )


def test_blocking_training_bots_is_not_blocking_answer_engines():
    """The distinction the whole GEO section rests on."""
    policy = _policy(ROBOTS_TRAINING_ONLY)
    assert policy.blocks_any_training is True
    assert policy.blocks_any_retrieval is False
    assert policy.policy_label == "sadece_egitimi_engelliyor"


def test_blocking_retrieval_bots_is_detected():
    policy = _policy(ROBOTS_BLOCK_EVERYTHING_AI)
    assert policy.blocks_any_retrieval is True
    assert policy.per_bot["OAI-SearchBot"] is False
    assert policy.per_bot["Googlebot"] is True
    assert policy.policy_label == "cevap_motorlarini_engelliyor"


def test_no_robots_means_everything_allowed():
    policy = ai_crawlers.detect(
        robots_raw="", robots_found=False, robots_status=404,
        home_headers={}, site_root="https://example.com/",
    )
    assert policy.policy_label == "robots_yok"
    assert all(policy.per_bot.values())


def test_cdn_without_stated_policy_is_flagged_as_unmeasurable():
    policy = ai_crawlers.detect(
        robots_raw="User-agent: *\nAllow: /\n", robots_found=True, robots_status=200,
        home_headers={"cf-ray": "abc123", "server": "cloudflare"},
        site_root="https://example.com/",
    )
    assert policy.cdn == "cloudflare"
    assert policy.mentions_ai_bots is False


# ---------------------------------------------------------------- platform


def test_wordpress_theme_path_is_not_prestashop():
    """Regression: `/themes/*/assets/` matched WordPress and Drupal too.

    It labelled two WordPress sites and one Drupal site as PrestaShop in the
    pilot run — wrong, and silently so.
    """
    html = """
    <html><head><meta name="generator" content="WordPress 6.9" />
    <link href='https://x.com/wp-content/themes/hello-elementor/assets/css/reset.css'>
    </head><body></body></html>
    """
    assert platform.detect(html).platform == "WordPress"


def test_drupal_theme_path_is_not_prestashop():
    html = '<html><head><link href="/themes/custom/brand_theme/assets/fonts/x.woff">' \
           '<script src="/sites/default/files/js/drupal.js"></script></head></html>'
    assert platform.detect(html).platform == "Drupal"


def test_woocommerce_beats_wordpress_generator():
    """A self-reported generator must not override a more specific storefront."""
    html = """
    <html><head><meta name="generator" content="WordPress 6.5" /></head>
    <body><link href="/wp-content/plugins/woocommerce/assets/css/x.css"></body></html>
    """
    assert platform.detect(html).platform == "WooCommerce"


def test_turkish_platforms_are_recognised():
    for html, expected in [
        ('<script src="https://cdn.myikas.com/x.js"></script>', "ikas"),
        ('<link href="https://x.ideacdn.net/y.css">', "İdeasoft"),
        ('<script>var TicimaxJs = 1;</script>', "Ticimax"),
    ]:
        info = platform.detect(html)
        assert info.platform == expected
        assert info.is_turkish_platform is True


def test_framework_does_not_win_the_platform_slot():
    html = '<script src="/cdn/shop/x.js"></script><div id="__NEXT_DATA__"></div>'
    info = platform.detect(html)
    assert info.platform == "Shopify"
    assert info.framework == "Next.js"


# -------------------------------------------------------------------- page


def test_structured_data_reads_graph_and_list_shapes():
    html = """
    <script type="application/ld+json">
    {"@context":"https://schema.org","@graph":[
      {"@type":"Organization","name":"X"},
      {"@type":"BreadcrumbList"}]}
    </script>
    <script type="application/ld+json">
    [{"@type":"FAQPage"}]
    </script>
    """
    sd = page.parse_structured_data(html)
    assert sd.has_organization and sd.has_breadcrumb and sd.has_faq
    assert sd.jsonld_blocks == 2 and sd.jsonld_invalid == 0


def test_broken_jsonld_is_counted_not_swallowed():
    html = '<script type="application/ld+json">{"@type": "Product", bad}</script>'
    sd = page.parse_structured_data(html)
    assert sd.jsonld_blocks == 1
    assert sd.jsonld_invalid == 1
    assert sd.has_product is False


def test_product_completeness_measures_fields_not_presence():
    html = """
    <script type="application/ld+json">
    {"@type":"Product","name":"Serum","brand":{"@type":"Brand","name":"X"},
     "offers":{"@type":"Offer","price":"199.90"}}
    </script>
    """
    sd = page.parse_structured_data(html)
    assert sd.has_product is True
    assert sd.product_has_offers and sd.product_has_price and sd.product_has_brand
    assert sd.product_has_availability is False
    assert sd.product_completeness == 0.6


def test_editorial_pages_are_rejected_as_product_pages():
    """Regression: a blog post and a listing page both passed the commerce
    checks because of their related-products carousels."""
    html = """
    <meta property="og:type" content="article" />
    <button>Sepete Ekle</button><span>199,90 TL</span>
    """
    verdict, signals, _ = page.looks_like_product_page(html)
    assert signals >= 2  # commerce signals really are present
    assert verdict is False  # but the site says this is an article


def test_real_product_page_passes():
    html = """
    <meta property="og:type" content="website" />
    <h1>Serum</h1><button class="add-to-cart">Sepete Ekle</button>
    <span>249,90 TL</span><input name="quantity" value="1">
    """
    verdict, _, _ = page.looks_like_product_page(html)
    assert verdict is True


def test_product_verification_ignores_structured_data():
    """Verification must stay independent of the metric being measured."""
    html_with_schema_only = """
    <script type="application/ld+json">{"@type":"Product","name":"X"}</script>
    """
    verdict, _, _ = page.looks_like_product_page(html_with_schema_only)
    assert verdict is False


# ---------------------------------------------------------------- discovery


def test_vitamin_c_is_not_a_category_url():
    """Regression: the İdeasoft/Ticimax `-c-\\d+` category pattern matched
    `vitamin-c-125-serum` and filed serums as category pages. In a beauty
    dataset that is not a rare edge case."""
    urls = ["https://x.com/celenes-vitamin-c-125-oats-niacinamide-serum-30-ml"]
    assert _pick(urls, CATEGORY_PATTERNS) is None


def test_anchored_category_suffix_still_matches():
    urls = ["https://x.com/cilt-bakimi-c-42"]
    assert _pick(urls, CATEGORY_PATTERNS) == urls[0]


def test_verification_files_are_never_picked():
    assert _usable("https://x.com/yandex_dae375433da37dcf.html") is False
    assert _usable("https://x.com/google1234567890abcdef.html") is False


def test_product_slug_containing_an_excluded_word_survives():
    """`mag` is only excluded as a whole path segment, or `/magnesium-serum`
    would be thrown away."""
    assert _usable("https://x.com/magnesium-repair-serum") is True
    assert _usable("https://x.com/mag/nasil-uygulanir") is False


def test_magento_product_url_matches():
    urls = ["https://x.com/catalog/product/view/id/28151"]
    assert _pick(urls, PRODUCT_PATTERNS) == urls[0]


# ----------------------------------------------------------------- encoding


def test_meta_charset_wins_when_header_lies():
    """Regression: a real site served `Charset=windows-1254` while its HTML
    declared UTF-8. Trusting the header turned every Turkish character into
    mojibake, silently corrupting titles and word counts."""
    body = '<meta http-equiv="Content-Type" content="text/html; charset=utf-8">' \
           "<title>Güzellik Ürünleri</title>"
    content = body.encode("utf-8")

    text, encoding, mismatch = decode_body(content, "text/html; Charset=windows-1254")
    assert "Güzellik Ürünleri" in text
    assert encoding == "utf-8"
    assert mismatch is True


def test_genuine_windows_1254_still_decodes():
    body = "<title>Güzellik</title>"
    content = body.encode("windows-1254")
    text, _, _ = decode_body(content, "text/html; charset=windows-1254")
    assert "Güzellik" in text


# -------------------------------------------------------------- anonymising


def _frame() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "brand_name": ["Flormar", "Gratis", "Farmasi", "Nivea", "Vichy", "Selin"],
            "domain": [f"{n}.com.tr" for n in
                       ("flormar", "gratis", "farmasi", "nivea", "vichy", "selin")],
            "segment": ["Yerli", "Perakende", "Yerli", "Global", "Global", "Yerli"],
            "platform": ["Shopify", "Magento", "ikas", "Drupal", "Drupal", "WordPress"],
            "platform_category": ["global", "global", "tr", "cms", "cms", "cms"],
            "cdn": ["cloudflare", None, "akamai", "cloudflare", "cloudflare", None],
            "ai_policy": ["politika_yok"] * 6,
            "home_title": ["Flormar Makyaj", "Gratis Market", "Farmasi TR",
                           "Nivea Anasayfa", "Vichy Bakım", "Selin Kolonya"],
            "home_bytes": [120_345, 98_765, 45_000, 200_000, 150_000, 30_000],
        }
    )


def test_pseudonyms_are_stable_for_a_given_salt():
    assert anonymize.pseudonym("flormar.com.tr", "s1") == anonymize.pseudonym(
        "flormar.com.tr", "s1"
    )
    assert anonymize.pseudonym("flormar.com.tr", "s1") != anonymize.pseudonym(
        "flormar.com.tr", "s2"
    )


def test_anonymise_removes_names_and_urls():
    out, mapping, _ = anonymize.anonymise(_frame(), salt="s", salt_source="test", k=2)

    assert "brand_name" not in out.columns
    assert "home_title" not in out.columns
    assert out["brand_id"].str.startswith("BRAND_").all()
    # The mapping is the only place the real names survive.
    assert set(mapping["brand_name"]) == {"Flormar", "Gratis", "Farmasi",
                                          "Nivea", "Vichy", "Selin"}


def test_anonymise_generalises_toward_k():
    out, _, report = anonymize.anonymise(_frame(), salt="s", salt_source="test", k=2)

    assert report.k_before == 1
    assert report.generalised_columns
    # Most rows are protected by generalisation alone.
    qis = [c for c in anonymize.QUASI_IDENTIFIERS if c in out.columns]
    sizes = out.groupby(qis, dropna=False)[qis[0]].transform("size")
    assert (sizes >= 2).mean() > 0.5


def test_rows_that_cannot_reach_k_are_reported_not_hidden():
    """Generalisation cannot always succeed: a single row with a unique
    profile stays unique even with every quasi-identifier masked. That must be
    surfaced, never quietly passed off as anonymous."""
    _, _, report = anonymize.anonymise(_frame(), salt="s", salt_source="test", k=2)
    assert report.unresolved_groups > 0
    assert report.rows_suppressed == 0


def test_suppress_guarantees_k_anonymity():
    out, _, report = anonymize.anonymise(
        _frame(), salt="s", salt_source="test", k=2, suppress=True
    )
    qis = [c for c in anonymize.QUASI_IDENTIFIERS if c in out.columns]
    assert out.groupby(qis, dropna=False).size().min() >= 2
    assert report.unresolved_groups == 0
    assert report.rows_suppressed > 0
    assert report.rows_out < report.rows_in


def test_numeric_columns_are_bucketed():
    out, _, _ = anonymize.anonymise(_frame(), salt="s", salt_source="test", k=2)
    # 120_345 -> 100_000 with a 50k bucket width.
    assert set(out["home_bytes"]) <= {0, 50_000, 100_000, 150_000, 200_000}


def test_free_text_scrubbing_removes_brand_names():
    df = _frame()
    df["note"] = [
        "Flormar sitesinde flormar.com.tr adresi geçiyor ve uzun bir metin var",
        "Gratis market hakkında uzunca açıklayıcı bir serbest metin alanı burada",
        "Farmasi ile ilgili yeterince uzun bir serbest metin alanı örneği burada",
        "Nivea hakkında yeterince uzun bir serbest metin alanı örneği burada yer",
        "Vichy hakkında yeterince uzun bir serbest metin alanı örneği burada yer",
        "Selin hakkında yeterince uzun bir serbest metin alanı örneği burada yer",
    ]
    out, _, report = anonymize.anonymise(df, salt="s", salt_source="test", k=2)

    assert "note" in report.text_columns_scrubbed
    joined = " ".join(out["note"].astype(str)).lower()
    for leaked in ("flormar", "gratis", "farmasi", "nivea", "vichy"):
        assert leaked not in joined


# ----------------------------------------------------------------- tracking


def _requests(*urls: str) -> list[str]:
    return list(urls)


def test_meta_pixel_event_id_is_read_as_capi_deduplication():
    profile = tracking.detect(
        _requests(
            "https://connect.facebook.net/en_US/fbevents.js",
            "https://www.facebook.com/tr/?id=123&ev=PageView&eid=abc-123",
        ),
        "",
        "example.com",
    )
    assert profile.meta_pixel_script and profile.meta_pixel_fired
    assert profile.meta_event_id is True
    assert profile.meta_pixel_without_capi is False
    assert profile.meta_events == ["PageView"]


def test_pixel_without_event_id_is_flagged():
    profile = tracking.detect(
        _requests("https://www.facebook.com/tr/?id=123&ev=PageView"), "", "example.com"
    )
    assert profile.meta_pixel_fired is True
    assert profile.meta_pixel_without_capi is True


def test_consent_mode_state_is_read_from_gcs():
    denied = tracking.detect(
        _requests("https://www.google-analytics.com/g/collect?tid=G-XYZ&gcs=G100&gcd=11t1t1t1t5"),
        "",
        "example.com",
    )
    assert denied.consent_mode is True
    assert denied.consent_mode_v2 is True
    assert denied.consent_ad_storage is False
    assert denied.consent_analytics_storage is False

    granted = tracking.detect(
        _requests("https://www.google-analytics.com/g/collect?tid=G-XYZ&gcs=G111"),
        "",
        "example.com",
    )
    assert granted.consent_ad_storage is True
    assert granted.consent_analytics_storage is True


def test_pixel_ids_are_counted_but_never_returned():
    """The README promises identifiers are not published. Keep it true."""
    profile = tracking.detect(
        _requests(
            "https://www.facebook.com/tr/?id=111111&ev=PageView",
            "https://www.facebook.com/tr/?id=222222&ev=PageView",
            "https://www.google-analytics.com/g/collect?tid=G-SECRET1",
        ),
        "",
        "example.com",
    )
    assert profile.meta_pixel_count == 2
    assert profile.ga4_count == 1
    serialised = repr(profile)
    for identifier in ("111111", "222222", "G-SECRET1"):
        assert identifier not in serialised


def test_verdict_separates_consent_gating_from_absence():
    """`meta_pixel = False` is ambiguous; the verdict must not be."""
    gated = tracking.detect([], "", "example.com", consent_ui_visible=True)
    assert gated.verdict == "onay_bekliyor"

    nothing = tracking.detect([], "", "example.com", consent_ui_visible=False)
    assert nothing.verdict == "etiket_yok"

    firing = tracking.detect(
        _requests("https://www.facebook.com/tr/?id=1&ev=PageView"),
        "",
        "example.com",
        consent_ui_visible=True,
    )
    assert firing.verdict == "onay_oncesi_tetikliyor"
    assert firing.marketing_tags_before_consent is True

    no_ui = tracking.detect(
        _requests("https://www.facebook.com/tr/?id=1&ev=PageView"), "", "example.com"
    )
    assert no_ui.verdict == "onay_ui_yok_tetikliyor"


def test_turkish_martech_is_recognised():
    profile = tracking.detect(
        _requests(
            "https://api.useinsider.com/x.js",
            "https://cdn.segmentify.com/y.js",
            "https://mc.yandex.ru/metrika/tag.js",
        ),
        "",
        "example.com",
    )
    assert profile.vendors == ["insider", "segmentify", "yandex_metrica"]


def test_first_party_requests_are_not_counted_as_third_party():
    profile = tracking.detect(
        _requests("https://example.com/app.js", "https://cdn.other.com/x.js"),
        "",
        "example.com",
    )
    assert profile.third_party_domains == 1


# ----------------------------------------------------------------- commerce


def _store(**kwargs):
    base = dict(
        cart_links=0,
        cart_elements=0,
        add_to_cart_text=False,
        retailer_links=[],
        rendered_html="",
        requests=[],
        platform_category=None,
        product_page_verified=False,
    )
    return commerce.detect(**(base | kwargs))


def test_cart_link_marks_an_own_store():
    profile = _store(cart_links=2)
    assert profile.store_type == "kendi_magazasi"
    assert "sepet_linki" in profile.evidence


def test_satin_al_alone_is_not_a_store():
    """Regression: two catalogue sites were filed as shops.

    Their product pages passed commerce verification on the strength of a
    "Satın al" button — which on nivea.com.tr and maybelline.com.tr opens a
    list of retailers, not a basket. Neither site has "Sepete ekle" anywhere.
    """
    profile = _store(product_page_verified=True)
    assert profile.store_type == "vitrin"
    assert profile.evidence == []
    assert "dogrulanmis_urun_sayfasi" in profile.weak_signals


def test_cart_shaped_class_alone_is_not_a_store():
    """Retailer widgets on catalogue sites carry `cart` in their class names."""
    profile = _store(cart_elements=3)
    assert profile.store_type == "vitrin"
    assert "sepet_gorunumlu_oge" in profile.weak_signals


def test_retailer_links_without_a_basket_are_a_third_category():
    profile = _store(retailer_links=["trendyol", "hepsiburada", "trendyol"])
    assert profile.store_type == "pazaryeri_yonlendirme"
    assert profile.sells_online is True
    assert profile.retailer_links == ["hepsiburada", "trendyol"]


def test_ecommerce_platform_counts_even_without_a_visible_cart():
    profile = _store(platform_category="tr_ecommerce")
    assert profile.store_type == "kendi_magazasi"
    assert "eticaret_altyapisi" in profile.evidence


def test_turkish_payment_providers_are_recognised():
    profile = _store(requests=["https://api.iyzipay.com/x", "https://www.paytr.com/y"])
    assert profile.payment_providers == ["iyzico", "paytr"]
    assert profile.store_type == "kendi_magazasi"


def test_showcase_site_has_no_purchase_path():
    profile = _store()
    assert profile.store_type == "vitrin"
    assert profile.sells_online is False


def test_retailer_links_do_not_leak_dataset_brand_names():
    """Regression: the anonymous CSV still named Watsons and Rossmann.

    Both are rows in this dataset, so a `store_retailer_links` value naming
    them re-identified those rows outright. Scrubbing had skipped the column
    because its values were short rather than prose-like.
    """
    df = _frame()
    df["store_retailer_links"] = [
        "gratis|trendyol", "gratis", "", "trendyol", "", "nivea|gratis",
    ]
    out, _, _ = anonymize.anonymise(df, salt="s", salt_source="test", k=2)

    assert "store_retailer_links" not in out.columns
    assert out["store_retailer_count"].tolist() == [2, 1, 0, 1, 0, 2]
    joined = " ".join(
        " ".join(out[c].dropna().astype(str))
        for c in out.columns
        if pd.api.types.is_string_dtype(out[c])
    ).lower()
    assert "nivea" not in joined
