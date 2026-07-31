"""Advertising and analytics tags, read from the network requests a page makes.

This is the part of the study that plain HTTP cannot do. Tag Manager injects
almost everything at runtime, so a pixel that is definitely running is nowhere
in the HTML source.

Two measurements here are worth more than "has a pixel: yes/no".

**CAPI deduplication.** A Meta Pixel request carrying an `eid` parameter means
the site sets an `event_id`, and an `event_id` only exists to deduplicate the
browser event against the same event sent server-side through the Conversions
API. Its absence on a site that claims to run CAPI means events are being
double-counted, and reported ROAS is inflated.

**Consent Mode.** A GA4 request carrying `gcs` means Google Consent Mode is
active, and the value says what was granted. This needs care in the other
direction from what you would expect: a site firing GA4 with `gcs=G100` is
behaving *correctly* — the tag fired but storage was denied. A Meta Pixel firing
before consent has no such nuance; it simply fired.

Pixel and measurement IDs are parsed in order to count distinct tags, and are
deliberately **not** returned. Presence is the finding; the identifier belongs
to the brand.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, urlsplit

# --- vendor signatures, matched against request URLs --------------------

META_PIXEL_SCRIPT = re.compile(r"connect\.facebook\.net/.*/fbevents\.js", re.IGNORECASE)
META_PIXEL_BEACON = re.compile(r"facebook\.com/tr/?\?", re.IGNORECASE)
GA4_COLLECT = re.compile(
    r"(google-analytics\.com|analytics\.google\.com)/(g/collect|collect)", re.IGNORECASE
)
GTAG_SCRIPT = re.compile(r"googletagmanager\.com/gtag/js\?id=", re.IGNORECASE)
GTM_SCRIPT = re.compile(r"googletagmanager\.com/gtm\.js\?id=GTM-", re.IGNORECASE)
GOOGLE_ADS = re.compile(
    r"googleads\.g\.doubleclick\.net/pagead/viewthroughconversion"
    r"|google\.com(\.tr)?/pagead/1p-conversion"
    r"|googleadservices\.com/pagead/conversion",
    re.IGNORECASE,
)

# label -> pattern. Order is irrelevant; all are reported independently.
VENDORS: dict[str, re.Pattern[str]] = {
    "tiktok": re.compile(r"analytics\.tiktok\.com", re.IGNORECASE),
    "pinterest": re.compile(r"ct\.pinterest\.com|s\.pinimg\.com/ct/", re.IGNORECASE),
    "snapchat": re.compile(r"sc-static\.net/scevent|tr\.snapchat\.com", re.IGNORECASE),
    "linkedin": re.compile(r"snap\.licdn\.com|px\.ads\.linkedin\.com", re.IGNORECASE),
    "clarity": re.compile(r"clarity\.ms", re.IGNORECASE),
    "hotjar": re.compile(r"(static|script)\.hotjar\.com", re.IGNORECASE),
    "yandex_metrica": re.compile(r"mc\.yandex\.(ru|com)/metrika", re.IGNORECASE),
    "criteo": re.compile(r"(static\.criteo\.net|criteo\.com/js)", re.IGNORECASE),
    "rtb_house": re.compile(r"creativecdn\.com", re.IGNORECASE),
    "klaviyo": re.compile(r"klaviyo\.com", re.IGNORECASE),
    # Turkish martech, invisible in every international dataset.
    "insider": re.compile(r"useinsider\.com|inside-graph\.com", re.IGNORECASE),
    "related_digital": re.compile(r"relateddigital\.com|visilabs", re.IGNORECASE),
    "segmentify": re.compile(r"segmentify\.com", re.IGNORECASE),
    "dengage": re.compile(r"dengage\.com", re.IGNORECASE),
}

# Consent management platforms.
CMP_SIGNATURES: dict[str, re.Pattern[str]] = {
    "onetrust": re.compile(r"cdn\.cookielaw\.org|onetrust", re.IGNORECASE),
    "cookiebot": re.compile(r"consent\.cookiebot\.com", re.IGNORECASE),
    "iubenda": re.compile(r"cdn\.iubenda\.com", re.IGNORECASE),
    "usercentrics": re.compile(r"usercentrics\.eu", re.IGNORECASE),
    "cookieyes": re.compile(r"cookieyes\.com|cdn-cookieyes", re.IGNORECASE),
    "didomi": re.compile(r"privacy-center\.org|didomi", re.IGNORECASE),
    "sourcepoint": re.compile(r"sp-prod\.net|sourcepoint", re.IGNORECASE),
    "termly": re.compile(r"termly\.io", re.IGNORECASE),
    "osano": re.compile(r"osano\.com", re.IGNORECASE),
}

# Turkish sites very often hand-roll the banner instead of buying a CMP, so a
# vendor match alone would undercount consent UI badly.
CUSTOM_BANNER_RE = re.compile(
    r"(çerez|cerez|kvkk|gizlilik\s*politikas)"
    r".{0,400}?"
    r"(kabul\s*et|tümünü\s*kabul|onayl|izin\s*ver|accept)",
    re.IGNORECASE | re.DOTALL,
)


@dataclass
class TrackingProfile:
    # Meta
    meta_pixel_script: bool = False
    meta_pixel_fired: bool = False
    meta_pixel_count: int = 0
    meta_events: list[str] = field(default_factory=list)
    meta_event_id: bool = False  # CAPI deduplication signal

    # Google
    ga4: bool = False
    ga4_count: int = 0
    gtm: bool = False
    gtag: bool = False
    google_ads: bool = False
    consent_mode: bool = False
    consent_mode_v2: bool = False
    consent_ad_storage: bool | None = None
    consent_analytics_storage: bool | None = None

    # Everything else
    vendors: list[str] = field(default_factory=list)

    # Consent UI
    cmp: str | None = None
    custom_banner: bool = False
    consent_ui_visible: bool = False

    total_requests: int = 0
    third_party_domains: int = 0

    @property
    def has_consent_ui(self) -> bool:
        return self.cmp is not None or self.custom_banner or self.consent_ui_visible

    @property
    def verdict(self) -> str:
        """What the pre-consent state actually tells us.

        This exists because `meta_pixel = False` is genuinely ambiguous, and
        reading it as "no pixel" would be wrong often enough to ruin the
        analysis. A site with a properly configured consent platform fires
        nothing until the visitor agrees, so we cannot see its pixel at all —
        that is compliance, not absence.
        """
        if self.any_marketing_tag and self.has_consent_ui:
            return "onay_oncesi_tetikliyor"
        if self.any_marketing_tag:
            return "onay_ui_yok_tetikliyor"
        if self.has_consent_ui:
            return "onay_bekliyor"  # correct behaviour; setup not observable
        return "etiket_yok"

    @property
    def any_marketing_tag(self) -> bool:
        return bool(
            self.meta_pixel_fired
            or self.ga4
            or self.google_ads
            or {"tiktok", "pinterest", "snapchat", "criteo", "rtb_house"} & set(self.vendors)
        )

    @property
    def meta_pixel_without_capi(self) -> bool:
        """Pixel running, but no event_id — browser and server events cannot be
        deduplicated, so conversions are counted twice."""
        return self.meta_pixel_fired and not self.meta_event_id

    @property
    def marketing_tags_before_consent(self) -> bool:
        """Fired a marketing tag while a consent banner was still unanswered.

        The crawler never interacts with the banner, so anything observed here
        ran before the visitor agreed to it.
        """
        return self.has_consent_ui and self.any_marketing_tag

    @property
    def tag_count(self) -> int:
        base = sum([self.meta_pixel_fired, self.ga4, self.google_ads])
        return base + len(self.vendors)


def detect(
    requests: list[str], html: str, site_domain: str, consent_ui_visible: bool = False
) -> TrackingProfile:
    profile = TrackingProfile(
        total_requests=len(requests), consent_ui_visible=consent_ui_visible
    )

    meta_ids: set[str] = set()
    ga4_ids: set[str] = set()
    events: set[str] = set()
    third_party: set[str] = set()

    for url in requests:
        host = (urlsplit(url).hostname or "").lower()
        if host and site_domain not in host:
            third_party.add(host)

        if META_PIXEL_SCRIPT.search(url):
            profile.meta_pixel_script = True

        if META_PIXEL_BEACON.search(url):
            profile.meta_pixel_fired = True
            params = _params(url)
            if pixel_id := params.get("id"):
                meta_ids.add(pixel_id)
            if event := params.get("ev"):
                events.add(event)
            # `eid` is the event_id used to deduplicate against a server-side
            # Conversions API event. Its presence is the only reliable
            # client-side sign that CAPI is wired up correctly.
            if params.get("eid"):
                profile.meta_event_id = True

        if GA4_COLLECT.search(url):
            profile.ga4 = True
            params = _params(url)
            if measurement_id := params.get("tid"):
                ga4_ids.add(measurement_id)
            _read_consent(profile, params)

        if GTM_SCRIPT.search(url):
            profile.gtm = True
        if GTAG_SCRIPT.search(url):
            profile.gtag = True
        if GOOGLE_ADS.search(url):
            profile.google_ads = True
            _read_consent(profile, _params(url))

        for label, pattern in VENDORS.items():
            if label not in profile.vendors and pattern.search(url):
                profile.vendors.append(label)

        if profile.cmp is None:
            for label, pattern in CMP_SIGNATURES.items():
                if pattern.search(url):
                    profile.cmp = label
                    break

    if profile.cmp is None:
        for label, pattern in CMP_SIGNATURES.items():
            if pattern.search(html):
                profile.cmp = label
                break

    profile.custom_banner = bool(CUSTOM_BANNER_RE.search(html))
    profile.meta_pixel_count = len(meta_ids)
    profile.ga4_count = len(ga4_ids)
    profile.meta_events = sorted(events)
    profile.vendors.sort()
    profile.third_party_domains = len(third_party)
    return profile


def _params(url: str) -> dict[str, str]:
    return {k: v[0] for k, v in parse_qs(urlsplit(url).query).items() if v}


def _read_consent(profile: TrackingProfile, params: dict[str, str]) -> None:
    """Read Google Consent Mode state out of a measurement request.

    `gcs` is `G1` followed by two flags: ad_storage then analytics_storage,
    `1` granted and `0` denied. `gcd` is the richer v2 payload.
    """
    gcs = params.get("gcs")
    if gcs:
        profile.consent_mode = True
        flags = gcs[2:]
        if len(flags) >= 2:
            profile.consent_ad_storage = flags[0] == "1"
            profile.consent_analytics_storage = flags[1] == "1"
    if params.get("gcd"):
        profile.consent_mode = True
        profile.consent_mode_v2 = True
