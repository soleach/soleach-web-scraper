"""Chart output for the article.

Three deliberate choices:

* **Emphasis, not categorical.** Each share chart has one finding that is the
  point and a handful of others that are context. That is the "emphasis" form:
  the one bar in the accent hue, the rest recessive grey. Giving eight
  independent metrics eight hues would bury the number the piece is about.
* **The ordinal ramp is one hue, light to dark.** The consent verdicts are an
  ordered scale (fires before consent → holds until consent), so they get a
  single-hue ordinal ramp, validated for monotone lightness, step separation and
  contrast against the chart surface — not a rainbow.
* **Every chart states its denominator.** A share without an `n` is not a
  finding, and a 20-brand pilot must never be drawn so it looks like a census.
"""

from __future__ import annotations

from pathlib import Path

import matplotlib
import pandas as pd

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.patches import Patch

SURFACE = "#fcfcfb"
INK = "#0b0b0b"
INK_SOFT = "#52514e"
GRID = "#e4e3de"

ACCENT = "#4a3aa7"
CONTEXT = "#a8a7a0"

# Validated ordinal ramp (single hue, monotone lightness, light end clears the
# surface at 2.35:1). See scripts/validate_palette.js in the dataviz skill.
ORDINAL = ["#a99fe0", "#8577cf", "#6656bb", "#4a3aa7"]

plt.rcParams.update(
    {
        "figure.facecolor": SURFACE,
        "axes.facecolor": SURFACE,
        "savefig.facecolor": SURFACE,
        "font.family": "DejaVu Sans",
        "font.size": 10,
        "axes.edgecolor": GRID,
        "text.color": INK,
    }
)


def _style(ax: plt.Axes) -> None:
    for side in ("top", "right", "left"):
        ax.spines[side].set_visible(False)
    ax.spines["bottom"].set_color(GRID)
    ax.xaxis.grid(True, color=GRID, linewidth=0.8)
    ax.set_axisbelow(True)
    ax.tick_params(axis="both", length=0, colors=INK_SOFT)


def share_chart(
    rows: list[tuple[str, int, int]],
    title: str,
    subtitle: str,
    out_path: Path,
    emphasise: str | None = None,
) -> Path:
    """Horizontal bars of shares, one highlighted.

    `rows` is (label, numerator, denominator). Denominators are printed on every
    bar rather than assumed equal, because they are not: reachability, render
    success and product-page verification each shrink the base.
    """
    rows = [r for r in rows if r[2]]
    if not rows:
        raise ValueError("no rows to plot")

    labels = [r[0] for r in rows]
    values = [100 * r[1] / r[2] for r in rows]
    colors = [ACCENT if label == emphasise else CONTEXT for label in labels]

    height = max(2.4, 0.52 * len(rows) + 1.7)
    fig, ax = plt.subplots(figsize=(9.5, height), dpi=200)

    positions = range(len(rows))
    ax.barh(list(positions), values, height=0.62, color=colors)

    ax.set_yticks(list(positions))
    ax.set_yticklabels(labels, color=INK)
    ax.invert_yaxis()
    ax.set_xlim(0, 100)
    ax.set_xticks([0, 25, 50, 75, 100])
    ax.set_xticklabels(["0", "25", "50", "75", "100%"])

    for index, (label, numerator, denominator) in enumerate(rows):
        pct = 100 * numerator / denominator
        # Label sits outside short bars and inside long ones, so it never
        # collides with the plot edge.
        inside = pct > 78
        ax.text(
            pct - 2 if inside else pct + 2,
            index,
            f"%{pct:.0f}  ({numerator}/{denominator})",
            va="center",
            ha="right" if inside else "left",
            color=SURFACE if inside else INK_SOFT,
            fontsize=9,
        )

    _style(ax)
    fig.suptitle(title, x=0.012, ha="left", fontsize=13.5, fontweight="bold", color=INK)
    ax.set_title(subtitle, loc="left", fontsize=9.5, color=INK_SOFT, pad=12)
    fig.tight_layout(rect=(0, 0.02, 1, 0.96))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, bbox_inches="tight")
    plt.close(fig)
    return out_path


def stacked_share_chart(
    segments: list[tuple[str, int]],
    title: str,
    subtitle: str,
    out_path: Path,
) -> Path:
    """One part-to-whole bar for an ordered scale, with a 2px surface gap."""
    segments = [s for s in segments if s[1] > 0]
    total = sum(count for _, count in segments)
    if not total:
        raise ValueError("nothing to plot")

    fig, ax = plt.subplots(figsize=(9.5, 2.7), dpi=200)

    left = 0.0
    handles: list[Patch] = []
    # Darkest step goes to the first segment. The scale runs worst-compliance
    # first, and a reader takes darker to mean "more of the problem" — running
    # the ramp the other way would make the best-behaved group the heaviest
    # mark on the chart.
    ramp = list(reversed(ORDINAL))
    for index, (label, count) in enumerate(segments):
        width = 100 * count / total
        color = ramp[min(index, len(ramp) - 1)]
        ax.barh([0], [width], left=left, height=0.5, color=color)
        if width > 9:
            ax.text(
                left + width / 2,
                0,
                f"%{width:.0f}",
                va="center",
                ha="center",
                color=SURFACE,
                fontsize=10,
                fontweight="bold",
            )
        handles.append(Patch(facecolor=color, label=f"{label} ({count})"))
        # 2px surface gap between segments, drawn as a thin spacer.
        left += width
        if index < len(segments) - 1:
            ax.barh([0], [0.45], left=left, height=0.5, color=SURFACE)
            left += 0.45

    ax.set_xlim(0, 100.5)
    ax.set_ylim(-0.6, 0.6)
    ax.set_yticks([])
    ax.set_xticks([])
    for side in ("top", "right", "left", "bottom"):
        ax.spines[side].set_visible(False)

    # Matplotlib fills legend columns top-to-bottom, so with two columns the
    # entries would read down-then-across while the bar reads left-to-right.
    # Reordering makes the legend follow the segment order as printed.
    columns = 2
    rows_count = -(-len(handles) // columns)
    reordered = [
        handles[row * columns + column]
        for column in range(columns)
        for row in range(rows_count)
        if row * columns + column < len(handles)
    ]
    ax.legend(
        handles=reordered,
        loc="upper left",
        bbox_to_anchor=(0, -0.05),
        ncol=columns,
        frameon=False,
        fontsize=9,
        labelcolor=INK_SOFT,
    )

    fig.suptitle(title, x=0.012, ha="left", fontsize=13.5, fontweight="bold", color=INK)
    ax.set_title(subtitle, loc="left", fontsize=9.5, color=INK_SOFT, pad=14)
    fig.tight_layout(rect=(0, 0.02, 1, 0.95))
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fig.savefig(out_path, bbox_inches="tight")
    plt.close(fig)
    return out_path


# --------------------------------------------------------------- assembly


def build_all(df: pd.DataFrame, out_dir: Path) -> list[Path]:
    """Render every chart the data supports. Missing columns are skipped."""
    reachable = df[df["audit_status"] == "ok"] if "audit_status" in df else df
    written: list[Path] = []
    if reachable.empty:
        return written

    n = len(reachable)

    def share(column: str, invert: bool = False) -> int:
        series = reachable[column].fillna(False).astype(bool)
        return int((~series).sum() if invert else series.sum())

    # --- GEO ------------------------------------------------------------
    geo_rows: list[tuple[str, int, int]] = []
    if "ai_mentions_bots" in reachable:
        geo_rows.append(
            ("robots.txt'te AI botu için\nhiçbir kural yok", share("ai_mentions_bots", True), n)
        )
    if "waf_opacity_risk" in reachable:
        geo_rows.append(("CDN arkasında, politika yok\n(ölçülemiyor)",
                         share("waf_opacity_risk"), n))
    if "llms_txt_useful" in reachable:
        geo_rows.append(("İçi dolu llms.txt var", share("llms_txt_useful"), n))
    if "home_has_organization" in reachable:
        geo_rows.append(("Ana sayfada Organization şeması", share("home_has_organization"), n))
    if "home_has_faq" in reachable:
        geo_rows.append(("Ana sayfada FAQPage şeması", share("home_has_faq"), n))
    if "ai_blocks_any_retrieval" in reachable:
        geo_rows.append(("Cevap motorlarını engelliyor", share("ai_blocks_any_retrieval"), n))

    if geo_rows:
        written.append(
            share_chart(
                geo_rows,
                "Markaların neredeyse tamamının AI tarayıcılara dair bir politikası yok",
                f"Erişilebilen {n} güzellik markası sitesi · robots.txt ve ana sayfa ölçümü",
                out_dir / "geo.png",
                emphasise=geo_rows[0][0],
            )
        )

    # --- tracking -------------------------------------------------------
    rendered = (
        reachable[reachable["px_verdict"].notna()]
        if "px_verdict" in reachable
        else reachable.iloc[0:0]
    )
    if not rendered.empty:
        m = len(rendered)

        def rshare(column: str) -> int:
            return int(rendered[column].fillna(False).astype(bool).sum())

        tag_rows = [
            ("Google Tag Manager", rshare("px_gtm"), m),
            ("GA4 ölçüm isteği", rshare("px_ga4"), m),
            ("Google Ads dönüşüm etiketi", rshare("px_google_ads"), m),
            ("Meta Pixel", rshare("px_meta_pixel"), m),
            ("Meta Pixel + CAPI deduplication\n(event_id)", rshare("px_meta_event_id"), m),
        ]
        captured = rendered[rendered["px_product_captured"].fillna(False).astype(bool)] \
            if "px_product_captured" in rendered else rendered.iloc[0:0]
        if not captured.empty:
            tag_rows.append(
                (
                    "Ürün sayfasında ViewContent",
                    int(captured["px_product_viewcontent"].fillna(False).astype(bool).sum()),
                    len(captured),
                )
            )
        written.append(
            share_chart(
                tag_rows,
                # Not "few sites have a pixel": a site holding its tags until
                # consent looks identical to a site with no pixel from here.
                "Onay öncesi görünen etiketler: CAPI deduplication neredeyse hiç yok",
                f"Tarayıcıda render edilebilen {m} site · çerez banner'ına dokunulmadan ölçüldü",
                out_dir / "tracking.png",
                emphasise=tag_rows[4][0],
            )
        )

        order = [
            ("Onay öncesi etiket tetikliyor", "onay_oncesi_tetikliyor"),
            ("Onay arayüzü yok, tetikliyor", "onay_ui_yok_tetikliyor"),
            ("Hiç etiket yok", "etiket_yok"),
            ("Onay bekliyor, etiket tutuluyor", "onay_bekliyor"),
        ]
        counts = [(label, int((rendered["px_verdict"] == key).sum())) for label, key in order]
        written.append(
            stacked_share_chart(
                counts,
                "Sitelerin çoğu, ziyaretçi onay vermeden pazarlama etiketi çalıştırıyor",
                f"Tarayıcıda render edilebilen {m} site · banner'a hiç dokunulmadı, "
                "yani görülen her etiket onay öncesi çalışmış",
                out_dir / "consent.png",
            )
        )

    return written
