"""Parser for the brand list.

The list is a plain text file because a human maintains it by hand. Rules are
kept forgiving on purpose: you should be able to paste a URL straight out of the
address bar and have it work.

    ## Yerli Üretici          <- section heading, becomes the `segment`
    farmasi.com.tr            <- bare domain
    flormar.com.tr | Flormar  <- domain with an explicit display name
    https://www.gratis.com/kampanyalar   <- full URL, normalised to gratis.com
    # bu satır yorum          <- ignored

A `.csv` file with `domain,name,segment` columns is accepted too, for people who
would rather work in a spreadsheet.
"""

from __future__ import annotations

import csv
import re
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

import tldextract

_SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*://")


@dataclass(frozen=True)
class Brand:
    domain: str
    name: str
    segment: str
    line_no: int = 0

    @property
    def start_url(self) -> str:
        return f"https://{self.domain}/"

    @property
    def slug(self) -> str:
        return self.domain.replace(".", "-")


class BrandListError(ValueError):
    """Raised when a line cannot be turned into a Brand."""


def normalise_domain(raw: str) -> str:
    """Turn anything URL-ish into a bare registrable domain.

    Strips scheme, path, query, port, credentials and a leading `www.`.
    Keeps multi-part public suffixes intact, so `flormar.com.tr` survives.
    """
    value = raw.strip().strip(",;").strip()
    if not value:
        raise BrandListError("empty domain")

    if not _SCHEME_RE.match(value):
        value = "https://" + value

    host = urlsplit(value).hostname or ""
    if not host:
        raise BrandListError(f"no host in {raw!r}")

    ext = tldextract.extract(host)
    if not ext.suffix:
        # Not a real public suffix (typo, or an intranet name).
        raise BrandListError(f"{host!r} has no valid public suffix")
    if not ext.domain:
        raise BrandListError(f"{host!r} has no domain part")

    # `subdomain` is dropped except when it is meaningful. `www` never is.
    # Country sites like `tr.example.com` are meaningful, so keep anything
    # that is not `www`.
    sub = ".".join(p for p in ext.subdomain.split(".") if p and p != "www")
    base = f"{ext.domain}.{ext.suffix}"
    return f"{sub}.{base}" if sub else base


def _name_from_domain(domain: str) -> str:
    ext = tldextract.extract(domain)
    return (ext.domain or domain).replace("-", " ").title()


def load_brands(path: Path) -> list[Brand]:
    """Read a brand list, deduplicating by domain (first occurrence wins)."""
    if path.suffix.lower() == ".csv":
        rows = _load_csv(path)
    else:
        rows = _load_txt(path)

    seen: dict[str, Brand] = {}
    for brand in rows:
        seen.setdefault(brand.domain, brand)
    return list(seen.values())


def _load_txt(path: Path) -> list[Brand]:
    brands: list[Brand] = []
    segment = "Sınıflandırılmamış"
    errors: list[str] = []

    for line_no, raw in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        line = raw.strip()
        if not line:
            continue

        if line.startswith("##"):
            segment = line.lstrip("#").strip() or segment
            continue
        if line.startswith("#"):
            continue

        # Trailing `# note` on a data line is a comment, not part of the name.
        line = line.split(" #", 1)[0].strip()

        domain_part, _, name_part = line.partition("|")
        try:
            domain = normalise_domain(domain_part)
        except BrandListError as exc:
            errors.append(f"  satır {line_no}: {raw.strip()!r} — {exc}")
            continue

        name = name_part.strip() or _name_from_domain(domain)
        brands.append(Brand(domain=domain, name=name, segment=segment, line_no=line_no))

    if errors:
        raise BrandListError(
            f"{path} içinde {len(errors)} geçersiz satır:\n" + "\n".join(errors)
        )
    return brands


def _load_csv(path: Path) -> list[Brand]:
    brands: list[Brand] = []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        if reader.fieldnames is None or "domain" not in reader.fieldnames:
            raise BrandListError(f"{path}: 'domain' sütunu yok")
        for line_no, row in enumerate(reader, 2):
            raw_domain = (row.get("domain") or "").strip()
            if not raw_domain:
                continue
            domain = normalise_domain(raw_domain)
            brands.append(
                Brand(
                    domain=domain,
                    name=(row.get("name") or "").strip() or _name_from_domain(domain),
                    segment=(row.get("segment") or "").strip() or "Sınıflandırılmamış",
                    line_no=line_no,
                )
            )
    return brands
