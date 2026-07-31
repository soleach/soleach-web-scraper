"""Summary statistics — the numbers that go in the article.

Every figure is reported with its denominator. "%38 blocks GPTBot" means
nothing without knowing whether that is 38% of 200 brands or of the 12 that
happened to be reachable, and the difference between those two is where most
bad data journalism comes from.
"""

from __future__ import annotations

from dataclasses import dataclass

import pandas as pd


@dataclass
class Stat:
    label: str
    numerator: int
    denominator: int
    note: str = ""

    @property
    def pct(self) -> float:
        return round(100 * self.numerator / self.denominator, 1) if self.denominator else 0.0

    def line(self) -> str:
        # A zero denominator means this row is a standalone figure, not a
        # share — printing "0/0 0.0%" after it would be nonsense.
        if not self.denominator:
            return self.label
        base = f"{self.label:<52} {self.numerator:>4}/{self.denominator:<4} {self.pct:>5.1f}%"
        return f"{base}  {self.note}" if self.note else base


def _share(df: pd.DataFrame, mask: pd.Series, label: str, note: str = "") -> Stat:
    return Stat(label, int(mask.sum()), len(df), note)


def summarise(df: pd.DataFrame) -> dict[str, list[Stat]]:
    reachable = df[df["audit_status"] == "ok"] if "audit_status" in df else df
    groups: dict[str, list[Stat]] = {}

    groups["Kapsam"] = [
        Stat("Listedeki marka", len(df), len(df)),
        Stat("Erişilebilen site", len(reachable), len(df)),
    ]

    if reachable.empty:
        return groups

    # --- GEO -------------------------------------------------------------
    geo: list[Stat] = [_share(reachable, reachable["robots_found"].fillna(False),
                              "robots.txt var")]
    if "ai_mentions_bots" in reachable:
        geo.append(
            _share(reachable, reachable["ai_mentions_bots"].fillna(False),
                   "robots.txt'te AI botu için kural var")
        )
    if "ai_blocks_any_retrieval" in reachable:
        geo.append(
            _share(reachable, reachable["ai_blocks_any_retrieval"].fillna(False),
                   "En az bir cevap motorunu engelliyor", "← GEO görünürlük kaybı")
        )
        geo.append(
            _share(reachable, reachable["ai_blocks_all_retrieval"].fillna(False),
                   "TÜM cevap motorlarını engelliyor")
        )
    if "ai_blocks_any_training" in reachable:
        geo.append(
            _share(reachable, reachable["ai_blocks_any_training"].fillna(False),
                   "En az bir eğitim botunu engelliyor")
        )
    for column, label in (
        ("bot_gptbot_allowed", "GPTBot'a izin veriyor"),
        ("bot_oai_searchbot_allowed", "OAI-SearchBot'a izin veriyor"),
        ("bot_perplexitybot_allowed", "PerplexityBot'a izin veriyor"),
        ("bot_claudebot_allowed", "ClaudeBot'a izin veriyor"),
        ("bot_google_extended_allowed", "Google-Extended'a izin veriyor"),
        ("bot_googlebot_allowed", "Googlebot'a izin veriyor"),
    ):
        if column in reachable:
            geo.append(_share(reachable, reachable[column].fillna(True), label))
    if "llms_txt_present" in reachable:
        geo.append(_share(reachable, reachable["llms_txt_present"].fillna(False),
                          "llms.txt var"))
    if "llms_txt_useful" in reachable:
        geo.append(
            _share(reachable, reachable["llms_txt_useful"].fillna(False),
                   "  └ içi dolu (>200 byte)", "← boş şablonlar hariç")
        )
    if "waf_opacity_risk" in reachable:
        geo.append(
            _share(reachable, reachable["waf_opacity_risk"].fillna(False),
                   "CDN arkasında + robots'ta AI politikası yok",
                   "← WAF engeli görünmez, ölçülemedi")
        )
    groups["GEO / AI erişimi"] = geo

    # --- structured data --------------------------------------------------
    schema: list[Stat] = []
    for column, label in (
        ("home_has_organization", "Ana sayfada Organization şeması"),
        ("home_has_faq", "Ana sayfada FAQPage şeması"),
        ("home_has_breadcrumb", "Ana sayfada BreadcrumbList"),
    ):
        if column in reachable:
            schema.append(_share(reachable, reachable[column].fillna(False), label))
    if "home_jsonld_invalid" in reachable:
        schema.append(
            _share(reachable, reachable["home_jsonld_invalid"].fillna(0) > 0,
                   "Bozuk (parse edilemeyen) JSON-LD bloğu")
        )

    # Product metrics are reported over *verified* product pages only. Using
    # every page we managed to fetch would mix in category and content pages
    # that were picked by mistake, which drags the schema rate down and makes
    # the headline number wrong in a way nobody could see from the output.
    fetched = (
        reachable[reachable["product_status"].notna()]
        if "product_status" in reachable
        else reachable.iloc[0:0]
    )
    with_product = (
        fetched[fetched["product_verified"].fillna(False)]
        if "product_verified" in fetched
        else fetched
    )
    if not fetched.empty:
        schema.append(Stat("Ürün sayfası getirilebilen marka", len(fetched), len(reachable)))
        schema.append(
            Stat(
                "  └ gerçekten ürün sayfası olduğu doğrulanan",
                len(with_product),
                len(reachable),
                "← aşağıdaki oranların paydası",
            )
        )
    if not with_product.empty:
        # Product markup helps an answer engine describe the item whether or not
        # you can buy it here, so this one keeps the full denominator.
        for column, label in (
            ("product_has_product", "Ürün sayfasında Product şeması"),
            ("product_has_brand", "  └ brand alanı dolu"),
            ("product_has_rating", "  └ aggregateRating var"),
        ):
            if column in with_product:
                schema.append(
                    Stat(label, int(with_product[column].fillna(False).sum()),
                         len(with_product))
                )

        # `offers`, `price` and `availability` describe a transaction. On a
        # catalogue site that sends you to a pharmacy there is no transaction to
        # describe, so counting their absence as a failure would be wrong.
        shops = (
            with_product[with_product["store_type"] == "kendi_magazasi"]
            if "store_type" in with_product
            else with_product
        )
        if not shops.empty:
            schema.append(
                Stat("Bunlardan kendi mağazası olan", len(shops), len(with_product),
                     "← ticaret alanlarının paydası")
            )
            for column, label in (
                ("product_has_offers", "  └ offers alanı dolu"),
                ("product_has_price", "  └ price alanı dolu"),
                ("product_has_availability", "  └ availability alanı dolu"),
            ):
                if column in shops:
                    schema.append(
                        Stat(label, int(shops[column].fillna(False).sum()), len(shops))
                    )
    groups["Yapılandırılmış veri"] = schema

    # --- sales channel -----------------------------------------------------
    if "store_type" in reachable:
        classified = reachable[reachable["store_type"].notna()]
        if not classified.empty:
            k = len(classified)
            channel = [
                Stat("Satış kanalı belirlenebilen marka", k, len(reachable),
                     "← aşağıdaki oranların paydası"),
                Stat("Kendi mağazası var",
                     int((classified["store_type"] == "kendi_magazasi").sum()), k),
                Stat("Pazaryeri/eczaneye yönlendiriyor",
                     int((classified["store_type"] == "pazaryeri_yonlendirme").sum()), k),
                Stat("Vitrin — sitede satın alma yolu yok",
                     int((classified["store_type"] == "vitrin").sum()), k,
                     "← ürün/funnel metrikleri bunlar için anlamsız"),
            ]
            if "store_payment_providers" in classified:
                providers = (
                    classified["store_payment_providers"].dropna().astype(str)
                    .str.split("|").explode()
                )
                providers = providers[providers.str.len() > 0]
                if not providers.empty:
                    top = ", ".join(
                        f"{name} ({count})"
                        for name, count in providers.value_counts().head(5).items()
                    )
                    channel.append(Stat(f"Görülen ödeme altyapıları: {top}", 0, 0))
            groups["Satış kanalı"] = channel

    # --- technical hygiene -------------------------------------------------
    tech: list[Stat] = []
    for column, label in (
        ("https_ok", "HTTPS çalışıyor"),
        ("hsts", "HSTS başlığı var"),
        ("home_has_viewport", "Mobil viewport meta'sı var"),
        ("home_has_canonical", "Ana sayfada canonical var"),
        ("sitemap_reachable", "Sitemap erişilebilir"),
        ("sitemap_in_robots", "Sitemap robots.txt'te bildirilmiş"),
    ):
        if column in reachable:
            tech.append(_share(reachable, reachable[column].fillna(False), label))
    if "home_noindex" in reachable:
        tech.append(_share(reachable, reachable["home_noindex"].fillna(False),
                           "Ana sayfa noindex", "← ciddi hata"))
    if "encoding_mismatch" in reachable:
        tech.append(
            _share(reachable, reachable["encoding_mismatch"].fillna(False),
                   "Charset uyuşmazlığı (başlık ≠ HTML)", "← Türkçe karakterler bozuluyor")
        )
    groups["Teknik hijyen"] = tech

    # --- tracking (browser phase) ------------------------------------------
    rendered = (
        reachable[reachable["px_verdict"].notna()]
        if "px_verdict" in reachable
        else reachable.iloc[0:0]
    )
    if not rendered.empty:
        tags: list[Stat] = [
            Stat("Tarayıcıda render edilebilen site", len(rendered), len(reachable),
                 "← aşağıdaki oranların paydası"),
        ]
        if "browser_blocked" in reachable:
            tags.append(
                _share(reachable, reachable["browser_blocked"].fillna(False),
                       "HTTP'de açık, tarayıcıya kapalı",
                       "← headless imzası engelleniyor; aşılmadı")
            )
        verdicts = rendered["px_verdict"]
        tags += [
            Stat("Onay öncesi pazarlama etiketi tetikliyor",
                 int((verdicts == "onay_oncesi_tetikliyor").sum()), len(rendered),
                 "← banner var, ama etiket zaten çalışmış"),
            Stat("Onay arayüzü yok, etiket tetikliyor",
                 int((verdicts == "onay_ui_yok_tetikliyor").sum()), len(rendered)),
            Stat("Onay bekliyor — etiket tutuluyor",
                 int((verdicts == "onay_bekliyor").sum()), len(rendered),
                 "← doğru davranış; kurulum görünmez"),
            Stat("Hiç etiket yok", int((verdicts == "etiket_yok").sum()), len(rendered)),
        ]
        for column, label in (
            ("px_gtm", "Google Tag Manager"),
            ("px_ga4", "GA4 ölçüm isteği gönderdi"),
            ("px_consent_mode", "  └ Consent Mode aktif"),
            ("px_consent_mode_v2", "  └ Consent Mode v2"),
            ("px_meta_pixel", "Meta Pixel tetikledi"),
            ("px_meta_event_id", "  └ event_id var (CAPI deduplication)"),
            ("px_google_ads", "Google Ads dönüşüm etiketi"),
        ):
            if column in rendered:
                tags.append(_share(rendered, rendered[column].fillna(False), label))

        fired = rendered[rendered["px_meta_pixel"].fillna(False)]
        if not fired.empty:
            tags.append(
                Stat("Pixel'i çalışan sitelerde CAPI deduplication yok",
                     int(fired["px_meta_pixel_without_capi"].fillna(False).sum()),
                     len(fired), "← dönüşümler çift sayılıyor")
            )

        # ViewContent is a shop event. A catalogue site has nothing to fire it
        # for, so it belongs in the store-only denominator.
        with_product_render = (
            rendered[rendered["px_product_captured"].fillna(False)]
            if "px_product_captured" in rendered
            else rendered.iloc[0:0]
        )
        if "store_type" in with_product_render:
            with_product_render = with_product_render[
                with_product_render["store_type"] == "kendi_magazasi"
            ]
        if not with_product_render.empty:
            tags.append(
                Stat("Ürün sayfasında ViewContent tetikleniyor",
                     int(with_product_render["px_product_viewcontent"].fillna(False).sum()),
                     len(with_product_render),
                     "← sadece kendi mağazası olanlar")
            )
        if "px_third_party_domains" in rendered:
            median = rendered["px_third_party_domains"].median()
            tags.append(Stat(f"Medyan üçüncü taraf alan adı sayısı: {median:.0f}", 0, 0))
        groups["Ölçüm ve reklam etiketleri"] = tags

    return groups


def platform_breakdown(df: pd.DataFrame) -> pd.DataFrame:
    """Platform × key signals. This is where local platforms get compared."""
    reachable = df[df["audit_status"] == "ok"] if "audit_status" in df else df
    if reachable.empty or "platform" not in reachable:
        return pd.DataFrame()

    aggregations: dict[str, tuple[str, str]] = {"marka_sayisi": ("platform", "size")}
    for column, name in (
        ("ai_blocks_any_retrieval", "cevap_motoru_engel_%"),
        ("llms_txt_present", "llms_txt_%"),
        ("home_has_organization", "organization_schema_%"),
        ("product_has_product", "product_schema_%"),
        ("home_has_canonical", "canonical_%"),
    ):
        if column in reachable:
            aggregations[name] = (column, "mean")

    table = reachable.groupby("platform").agg(**aggregations)
    for column in table.columns:
        if column.endswith("_%"):
            table[column] = (table[column] * 100).round(1)
    return table.sort_values("marka_sayisi", ascending=False)


def segment_breakdown(df: pd.DataFrame) -> pd.DataFrame:
    reachable = df[df["audit_status"] == "ok"] if "audit_status" in df else df
    if reachable.empty or "segment" not in reachable:
        return pd.DataFrame()

    aggregations: dict[str, tuple[str, str]] = {"marka_sayisi": ("segment", "size")}
    for column, name in (
        ("ai_blocks_any_retrieval", "cevap_motoru_engel_%"),
        ("ai_blocks_any_training", "egitim_botu_engel_%"),
        ("llms_txt_present", "llms_txt_%"),
        ("home_has_organization", "organization_schema_%"),
    ):
        if column in reachable:
            aggregations[name] = (column, "mean")

    table = reachable.groupby("segment").agg(**aggregations)
    for column in table.columns:
        if column.endswith("_%"):
            table[column] = (table[column] * 100).round(1)
    return table.sort_values("marka_sayisi", ascending=False)
