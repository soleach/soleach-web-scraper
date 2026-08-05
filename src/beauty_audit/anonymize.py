"""Turn an identified results CSV into a publishable anonymous one.

Removing the brand name is the easy part and, on its own, useless. If a row says
*segment=Perakende Zinciri, platform=Ticimax, cdn=akamai* and only one brand in
the dataset matches, the name has been removed but the brand has not. So this
tool does three things:

1. **Pseudonymises** direct identifiers (name, domain, URLs) with a salted HMAC,
   so the same brand keeps the same label across runs and a year-on-year
   comparison stays possible — without the label being reversible by a reader.
2. **Scrubs free text**, because page titles contain the brand name verbatim.
3. **Enforces k-anonymity** over the quasi-identifiers, generalising values
   until every combination is shared by at least *k* brands.

The salt is the secret. With it, anyone can re-derive the mapping; without it,
nobody can. Keep it out of the repo — `.gitignore` already covers `.env`.

Note on scope: brand data is not personal data, so this is not a KVKK/GDPR
control. It exists to manage commercial and reputational exposure when
publishing a finding that names names.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

SALT_ENV_VAR = "BEAUTY_AUDIT_SALT"

# Columns that name the brand outright. Pseudonymised, not dropped, so rows
# stay linkable across runs.
PSEUDONYMISE = ["brand_name", "domain"]

# Columns that leak the identity and carry no analytical value once the brand
# is hidden.
DROP = [
    "home_final_url",
    "category_url",
    "product_url",
    "home_title",
    "category_title",
    "product_title",
    "generator_meta",
    "ai_named_bots",
    "platform_all_matches",
    # Names the retailers a brand links out to — and several of those retailers
    # (Watsons, Rossmann, Gratis) are themselves rows in this dataset, so their
    # own rows carried their own names straight through the anonymiser. Replaced
    # by a count, which is what the analysis actually uses.
    "store_retailer_links",
]

# Combinations of these can single out a brand even with names removed.
QUASI_IDENTIFIERS = ["segment", "platform", "platform_category", "cdn", "ai_policy"]

# Generalised in this order when a group is too small — least analytically
# valuable first, so the headline findings survive.
GENERALISATION_ORDER = ["cdn", "platform_category", "platform", "segment", "ai_policy"]

# High-cardinality numerics are quasi-identifiers too: an exact byte count is
# close to unique. Bucketed rather than dropped.
NUMERIC_BUCKETS = {
    "home_bytes": 50_000,
    "category_bytes": 50_000,
    "product_bytes": 50_000,
    "home_elapsed_ms": 250,
    "category_elapsed_ms": 250,
    "product_elapsed_ms": 250,
    "sitemap_url_count": 100,
    "robots_bytes": 500,
    "llms_txt_bytes": 500,
    "llms_full_txt_bytes": 500,
    "home_word_count": 250,
    "category_word_count": 250,
    "product_word_count": 250,
    "home_internal_links": 25,
    "category_internal_links": 25,
    "product_internal_links": 25,
}

MASK = "*"

# Columns whose value combinations fingerprint a brand even after names are
# removed. They are the technical detail that makes the dataset interesting,
# and that is exactly the problem: every one of them is a *public observation*.
# Anyone can point this tool at a candidate brand and match the fingerprint, so
# k-anonymity over the declared quasi-identifiers alone buys much less than the
# `k = 5` line suggests. Measured on the 216-brand run: k=5 held over the
# declared columns, but adding these left 192 of 216 rows uniquely identifiable.
HIGH_CARDINALITY = [
    "px_vendors",
    "px_meta_events",
    "px_product_meta_events",
    "home_schema_types",
    "category_schema_types",
    "product_schema_types",
    "store_evidence",
    "store_weak_signals",
    "server_header",
    "framework",
    "encoding_used",
    "robots_crawl_delay",
    "home_lang",
    "category_lang",
    "product_lang",
]


@dataclass
class AnonymiseReport:
    rows_in: int
    rows_out: int
    salt_source: str
    columns_dropped: list[str] = field(default_factory=list)
    columns_pseudonymised: list[str] = field(default_factory=list)
    columns_bucketed: list[str] = field(default_factory=list)
    text_columns_scrubbed: list[str] = field(default_factory=list)
    k_target: int = 5
    k_before: int = 0
    k_after: int = 0
    generalised_columns: list[str] = field(default_factory=list)
    rows_suppressed: int = 0
    unresolved_groups: int = 0
    strict: bool = False
    fingerprint_dropped: list[str] = field(default_factory=list)
    # Rows that stay unique once *every* retained column is used, not just the
    # declared quasi-identifiers. This is the number that actually describes
    # exposure, and it is reported whether it is flattering or not.
    unique_on_all_columns: int = 0

    def lines(self) -> list[str]:
        out = [
            f"Girdi satırı            : {self.rows_in}",
            f"Çıktı satırı            : {self.rows_out}"
            + (f"  ({self.rows_suppressed} satır bastırıldı)" if self.rows_suppressed else ""),
            f"Salt kaynağı            : {self.salt_source}",
            f"Takma ad verilen sütun  : {', '.join(self.columns_pseudonymised) or '—'}",
            f"Silinen sütun           : {len(self.columns_dropped)} adet",
            f"Kovalanan sayısal sütun : {len(self.columns_bucketed)} adet",
            f"Metin temizlenen sütun  : {', '.join(self.text_columns_scrubbed) or '—'}",
            f"k-anonimlik hedefi      : k = {self.k_target}",
            f"  önce en küçük grup    : {self.k_before}",
            f"  sonra en küçük grup   : {self.k_after}",
            f"  genelleştirilen sütun : {', '.join(self.generalised_columns) or '—'}",
            "",
            f"Sıkı mod                : {'açık' if self.strict else 'KAPALI'}"
            + (f"  ({len(self.fingerprint_dropped)} parmak izi sütunu silindi)"
               if self.fingerprint_dropped else ""),
            f"TÜM sütunlarla tek kalan: {self.unique_on_all_columns}/{self.rows_out} satır",
        ]
        if self.unresolved_groups:
            out.append(
                f"  UYARI: {self.unresolved_groups} grup hâlâ k altında "
                f"(--suppress ile bastırabilirsiniz)"
            )
        return out


def resolve_salt(explicit: str | None) -> tuple[str, str]:
    """Return (salt, human-readable source)."""
    if explicit:
        return explicit, "--salt argümanı"
    env = os.environ.get(SALT_ENV_VAR)
    if env:
        return env, f"{SALT_ENV_VAR} ortam değişkeni"
    generated = secrets.token_hex(16)
    return generated, "rastgele üretildi (bu çalıştırmaya özel)"


def pseudonym(value: str, salt: str, prefix: str = "BRAND") -> str:
    digest = hmac.new(salt.encode("utf-8"), value.encode("utf-8"), hashlib.sha256).hexdigest()
    return f"{prefix}_{digest[:8].upper()}"


def anonymise(
    df: pd.DataFrame,
    *,
    salt: str,
    salt_source: str,
    k: int = 5,
    suppress: bool = False,
    strict: bool = False,
) -> tuple[pd.DataFrame, pd.DataFrame, AnonymiseReport]:
    """Return (anonymous frame, mapping frame, report)."""
    report = AnonymiseReport(
        rows_in=len(df), rows_out=len(df), salt_source=salt_source, k_target=k,
        strict=strict,
    )
    out = df.copy()

    # Keep the signal, lose the names.
    if "store_retailer_links" in out.columns:
        out["store_retailer_count"] = (
            out["store_retailer_links"]
            .fillna("")
            .astype(str)
            .map(lambda v: len([p for p in v.split("|") if p]))
        )

    # --- 1. free text, before the names are removed ---------------------
    brand_terms = _brand_terms(out)
    for column in out.columns:
        if column in DROP or column in PSEUDONYMISE:
            continue
        # `dtype == object` is not a reliable test for "holds strings": pandas
        # 3 gives string columns a dedicated `str` dtype, and checking against
        # object silently skipped every text column.
        if not pd.api.types.is_string_dtype(out[column]):
            continue
        # Every string column, regardless of length. Restricting this to
        # "looks like prose" let `store_retailer_links` through with brand
        # names intact — short values carry identity just as well as long ones.
        scrubbed = out[column].map(lambda v: _scrub(v, brand_terms))
        if not scrubbed.equals(out[column]):
            out[column] = scrubbed
            report.text_columns_scrubbed.append(column)

    # --- 2. pseudonymise direct identifiers ------------------------------
    key_column = "domain" if "domain" in out.columns else PSEUDONYMISE[0]
    if key_column in out.columns:
        labels = out[key_column].astype(str).map(lambda v: pseudonym(v, salt))
        report.columns_pseudonymised = [c for c in PSEUDONYMISE if c in out.columns]

        mapping = pd.DataFrame(
            {
                "pseudonym": labels,
                **{c: out[c] for c in PSEUDONYMISE if c in out.columns},
            }
        ).drop_duplicates()

        for column in PSEUDONYMISE:
            if column in out.columns:
                out[column] = labels
        # Both columns now hold the same label; one is enough.
        if "brand_name" in out.columns and "domain" in out.columns:
            out = out.drop(columns=["brand_name"])
            out = out.rename(columns={"domain": "brand_id"})
        elif key_column in out.columns:
            out = out.rename(columns={key_column: "brand_id"})
    else:
        mapping = pd.DataFrame()

    # --- 3. drop identifying columns -------------------------------------
    to_drop = [c for c in DROP if c in out.columns]
    if strict:
        report.fingerprint_dropped = [c for c in HIGH_CARDINALITY if c in out.columns]
        to_drop += report.fingerprint_dropped
    out = out.drop(columns=to_drop)
    report.columns_dropped = to_drop

    # --- 4. bucket high-cardinality numerics ------------------------------
    for column, width in NUMERIC_BUCKETS.items():
        if column not in out.columns:
            continue
        numeric = pd.to_numeric(out[column], errors="coerce")
        if numeric.notna().sum() == 0:
            continue
        out[column] = (numeric // width) * width
        report.columns_bucketed.append(column)

    # --- 5. k-anonymity ---------------------------------------------------
    qis = [c for c in QUASI_IDENTIFIERS if c in out.columns]
    if qis and k > 1:
        report.k_before = int(out.groupby(qis, dropna=False).size().min())

        for column in GENERALISATION_ORDER:
            if column not in qis:
                continue
            sizes = out.groupby(qis, dropna=False)[qis[0]].transform("size")
            if sizes.min() >= k:
                break
            # Mask this column only for the rows sitting in a too-small group,
            # so well-populated groups keep their detail.
            out.loc[sizes < k, column] = MASK
            report.generalised_columns.append(column)

        # Masking one column at a time moves rows between groups, and a row can
        # land in a *new* small group made of rows that were masked
        # differently. Without this sweep the loop above finishes reporting
        # success while singletons remain — which is the one failure this tool
        # must not have. Anything still exposed gets every quasi-identifier
        # masked, collapsing it into the fully-generalised group.
        sizes = out.groupby(qis, dropna=False)[qis[0]].transform("size")
        if sizes.min() < k:
            out.loc[sizes < k, qis] = MASK
            for column in qis:
                if column not in report.generalised_columns:
                    report.generalised_columns.append(column)

        sizes = out.groupby(qis, dropna=False)[qis[0]].transform("size")
        report.unresolved_groups = int((sizes < k).sum())
        if suppress and report.unresolved_groups:
            out = out[sizes >= k]
            report.rows_suppressed = report.unresolved_groups
            report.unresolved_groups = 0

        if len(out):
            report.k_after = int(out.groupby(qis, dropna=False).size().min())

    report.rows_out = len(out)
    report.unique_on_all_columns = _unique_rows(out)
    return out, mapping, report


def _unique_rows(df: pd.DataFrame) -> int:
    """Rows that no other row matches across every column.

    The honest exposure figure. `k = 5` over five hand-picked columns says
    nothing about a reader who also has the vendor list and the schema types —
    and since every field here is a public observation, they can get those by
    running this same tool against a brand they suspect.
    """
    comparable = df.drop(columns=[c for c in ("brand_id",) if c in df.columns])
    if comparable.empty or not len(comparable.columns):
        return 0
    # `duplicated` compares whole rows and handles missing values properly;
    # joining stringified cells does not, since pandas 3 leaves NaN as a float.
    return int((~comparable.duplicated(keep=False)).sum())


# ---------------------------------------------------------------- helpers


def _brand_terms(df: pd.DataFrame) -> list[str]:
    """Every string worth removing from free text: names and domain stems."""
    terms: set[str] = set()
    for column in ("brand_name", "domain"):
        if column not in df.columns:
            continue
        for value in df[column].dropna().astype(str):
            value = value.strip()
            if len(value) < 3:
                continue
            terms.add(value)
            # `flormar.com.tr` -> `flormar`, which is what appears in titles.
            stem = value.split(".")[0]
            if len(stem) >= 3:
                terms.add(stem)
    # Longest first, so "golden rose" is removed before "golden".
    return sorted(terms, key=len, reverse=True)


def _scrub(value: object, terms: list[str]) -> object:
    if not isinstance(value, str) or not value:
        return value
    scrubbed = value
    for term in terms:
        scrubbed = re.sub(re.escape(term), "[MARKA]", scrubbed, flags=re.IGNORECASE)
    return scrubbed


def write_outputs(
    anonymous: pd.DataFrame,
    mapping: pd.DataFrame,
    out_path: Path,
    mapping_path: Path | None,
) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    anonymous.to_csv(out_path, index=False)
    if mapping_path is not None and not mapping.empty:
        mapping_path.parent.mkdir(parents=True, exist_ok=True)
        mapping.to_csv(mapping_path, index=False)
