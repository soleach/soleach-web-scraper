"""Command line interface."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from . import analyze as analyze_mod
from . import anonymize as anon_mod
from .audit import run_audit
from .brands import BrandListError, load_brands
from .config import USER_AGENT, CrawlConfig
from .fetch import load_cache_stats

app = typer.Typer(
    add_completion=False,
    help="Güzellik markası web sitelerinin dijital olgunluk taraması.",
)
console = Console()

DEFAULT_LIST = Path("data/brands.txt")
DEFAULT_JSONL = Path("out/audit.jsonl")


@app.command()
def validate(
    list_path: Annotated[Path, typer.Option("--list", "-l", help="Marka listesi")] = DEFAULT_LIST,
) -> None:
    """Marka listesini kontrol et: format, tekrar, segment dağılımı."""
    try:
        brands = load_brands(list_path)
    except BrandListError as exc:
        console.print(f"[red]Liste hatalı:[/red]\n{exc}")
        raise typer.Exit(1)
    except FileNotFoundError:
        console.print(f"[red]Liste bulunamadı:[/red] {list_path}")
        raise typer.Exit(1)

    table = Table(title=f"{list_path} — {len(brands)} marka")
    table.add_column("Segment")
    table.add_column("Adet", justify="right")
    counts: dict[str, int] = {}
    for brand in brands:
        counts[brand.segment] = counts.get(brand.segment, 0) + 1
    for segment, count in sorted(counts.items(), key=lambda kv: -kv[1]):
        table.add_row(segment, str(count))
    console.print(table)
    console.print(f"[green]Liste geçerli.[/green] {len(brands)} benzersiz alan adı.")


@app.command()
def audit(
    list_path: Annotated[Path, typer.Option("--list", "-l")] = DEFAULT_LIST,
    out: Annotated[Path, typer.Option("--out", "-o")] = DEFAULT_JSONL,
    delay: Annotated[float, typer.Option(help="Aynı siteye istekler arası saniye")] = 4.0,
    concurrency: Annotated[int, typer.Option(help="Eşzamanlı site sayısı")] = 4,
    limit: Annotated[int, typer.Option(help="Sadece ilk N marka (test için)")] = 0,
    fresh: Annotated[bool, typer.Option("--fresh", help="Önbelleği ve ilerlemeyi yok say")] = False,
    cache_hours: Annotated[float, typer.Option(help="Önbellek geçerlilik süresi (saat)")] = 168.0,
    browser: Annotated[
        bool,
        typer.Option(
            "--browser/--no-browser",
            help="Sayfaları gerçek tarayıcıda aç (pixel/GA4/consent tespiti için şart)",
        ),
    ] = True,
    browser_concurrency: Annotated[int, typer.Option(help="Eşzamanlı tarayıcı sekmesi")] = 2,
    global_interval: Annotated[
        float, typer.Option(help="Tüm siteler arası asgari istek aralığı (saniye)")
    ] = 1.5,
    retry_failed: Annotated[
        bool, typer.Option("--retry-failed", help="Sadece erişilemeyen markaları yeniden dene")
    ] = False,
) -> None:
    """Taramayı çalıştır. Yarıda kesilirse aynı komut kaldığı yerden devam eder."""
    try:
        brands = load_brands(list_path)
    except (BrandListError, FileNotFoundError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(1)

    if limit:
        brands = brands[:limit]

    config = CrawlConfig(
        delay=delay,
        concurrency=concurrency,
        browser_concurrency=browser_concurrency,
        global_min_interval=global_interval,
        cache_max_age_hours=0.0 if fresh else cache_hours,
    )

    console.print(f"[bold]{len(brands)}[/bold] marka taranacak")
    console.print(f"User-Agent : {USER_AGENT}")
    console.print(
        f"Hız        : site başına {delay}s gecikme, {concurrency} eşzamanlı site, "
        f"genel {global_interval}s aralık"
    )
    console.print(
        "Tarayıcı   : "
        + (
            f"açık, {browser_concurrency} eşzamanlı sekme (çerez banner'ına dokunulmaz)"
            if browser
            else "[yellow]kapalı — pixel/GA4/consent ölçülmeyecek[/yellow]"
        )
    )
    console.print(f"Çıktı      : {out}\n")

    if fresh and out.exists():
        out.unlink()

    total = len(brands)

    def progress(brand, record, completed: int) -> None:
        status = record.get("audit_status")
        if status == "ok":
            platform = record.get("platform", "?")
            tags = []
            if record.get("px_meta_pixel"):
                tags.append("Meta" + ("+CAPI" if record.get("px_meta_event_id") else ""))
            if record.get("px_ga4"):
                tags.append("GA4" + ("+CM" if record.get("px_consent_mode") else ""))
            if record.get("px_vendor_count"):
                tags.append(f"+{record['px_vendor_count']}")
            mark = "[green]✓[/green]"
            detail = f"{platform:<16} {record.get('ai_policy', '?'):<28} {' '.join(tags)}"
        else:
            mark = "[red]✗[/red]"
            detail = f"[red]{status}[/red] {record.get('home_error') or ''}"
        console.print(f"{mark} [{completed:>3}/{total}] {brand.domain:<32} {detail}")

    results = asyncio.run(
        run_audit(
            brands,
            config,
            out,
            on_done=progress,
            resume=not fresh,
            use_browser=browser,
            retry_failed=retry_failed,
        )
    )

    ok = sum(1 for r in results if r.get("audit_status") == "ok")
    entries, megabytes = load_cache_stats(config)
    console.print(
        f"\n[bold]Bitti.[/bold] {ok}/{len(results)} site erişilebilir. "
        f"Önbellek: {entries} yanıt, {megabytes:.1f} MB"
    )
    console.print(f"CSV üretmek için: [cyan]beauty-audit export --input {out}[/cyan]")


@app.command()
def export(
    input_path: Annotated[Path, typer.Option("--input", "-i")] = DEFAULT_JSONL,
    out: Annotated[Path, typer.Option("--out", "-o")] = Path("results/audit.csv"),
) -> None:
    """JSONL çıktısını CSV'ye çevir."""
    import pandas as pd

    if not input_path.exists():
        console.print(f"[red]Bulunamadı:[/red] {input_path}")
        raise typer.Exit(1)

    records = [
        json.loads(line)
        for line in input_path.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    if not records:
        console.print("[red]Kayıt yok.[/red]")
        raise typer.Exit(1)

    # The JSONL is append-only, so a domain can appear more than once — a run
    # that was restarted, or two runs writing to the same file. Keeping both
    # would silently double-count that brand in every percentage.
    by_domain: dict[str, dict] = {}
    for record in records:
        domain = record.get("domain")
        if not domain:
            continue
        previous = by_domain.get(domain)
        if previous is None or record.get("audited_at", "") >= previous.get("audited_at", ""):
            by_domain[domain] = record

    collapsed = len(records) - len(by_domain)
    if collapsed:
        console.print(
            f"[yellow]{collapsed} yinelenen kayıt birleştirildi[/yellow] "
            f"({len(records)} satır → {len(by_domain)} marka); her marka için en yeni tarama alındı."
        )

    df = pd.DataFrame(list(by_domain.values())).sort_values(["segment", "domain"])
    out.parent.mkdir(parents=True, exist_ok=True)
    df.to_csv(out, index=False)
    console.print(f"[green]{len(df)} satır × {len(df.columns)} sütun[/green] → {out}")


@app.command()
def analyze(
    input_path: Annotated[Path, typer.Option("--input", "-i")] = Path("results/audit.csv"),
    out_dir: Annotated[Path, typer.Option("--out-dir")] = Path("results"),
    charts: Annotated[bool, typer.Option("--charts/--no-charts", help="PNG grafik üret")] = True,
) -> None:
    """Özet istatistikleri hesapla, kırılımları ve grafikleri yaz."""
    import pandas as pd

    if not input_path.exists():
        console.print(f"[red]Bulunamadı:[/red] {input_path}")
        raise typer.Exit(1)

    df = pd.read_csv(input_path)

    for title, stats in analyze_mod.summarise(df).items():
        if not stats:
            continue
        console.print(f"\n[bold cyan]{title}[/bold cyan]")
        for stat in stats:
            console.print("  " + stat.line())

    out_dir.mkdir(parents=True, exist_ok=True)

    platforms = analyze_mod.platform_breakdown(df)
    if not platforms.empty:
        console.print("\n[bold cyan]Platform kırılımı[/bold cyan]")
        console.print(platforms.to_string())
        platforms.to_csv(out_dir / "by_platform.csv")

    segments = analyze_mod.segment_breakdown(df)
    if not segments.empty:
        console.print("\n[bold cyan]Segment kırılımı[/bold cyan]")
        console.print(segments.to_string())
        segments.to_csv(out_dir / "by_segment.csv")

    if charts:
        from .charts import build_all

        written = build_all(df, out_dir)
        for path in written:
            console.print(f"[green]grafik[/green] → {path}")

    console.print(f"\n[green]Kırılım tabloları {out_dir}/ altına yazıldı.[/green]")


@app.command()
def anonymize(
    input_path: Annotated[Path, typer.Argument(help="Anonimleştirilecek CSV")],
    out: Annotated[Path, typer.Option("--out", "-o")] = Path("results/audit.anon.csv"),
    k: Annotated[int, typer.Option(help="k-anonimlik eşiği")] = 5,
    salt: Annotated[str, typer.Option(help=f"Sabit salt (yoksa {anon_mod.SALT_ENV_VAR})")] = "",
    mapping_out: Annotated[
        Path | None, typer.Option("--mapping-out", help="Eşleme tablosu (ASLA commit etmeyin)")
    ] = None,
    suppress: Annotated[
        bool, typer.Option("--suppress", help="k altında kalan satırları sil")
    ] = False,
    strict: Annotated[
        bool,
        typer.Option(
            "--strict",
            help="Parmak izi sütunlarını da sil (vendor listesi, şema tipleri, sunucu…)",
        ),
    ] = False,
) -> None:
    """Sonuç CSV'sini yayınlanabilir anonim sürüme çevir."""
    import pandas as pd

    if not input_path.exists():
        console.print(f"[red]Bulunamadı:[/red] {input_path}")
        raise typer.Exit(1)

    df = pd.read_csv(input_path)
    resolved_salt, source = anon_mod.resolve_salt(salt or None)

    anonymous, mapping, report = anon_mod.anonymise(
        df, salt=resolved_salt, salt_source=source, k=k, suppress=suppress, strict=strict
    )
    anon_mod.write_outputs(anonymous, mapping, out, mapping_out)

    console.print(f"\n[bold cyan]Anonimleştirme raporu[/bold cyan]  {input_path} → {out}")
    for line in report.lines():
        console.print("  " + line)

    if source.startswith("rastgele"):
        console.print(
            f"\n[yellow]Not:[/yellow] salt rastgele üretildi, bu çalıştırmaya özel. "
            f"Takma adların raporlar arasında sabit kalması için "
            f"[cyan]{anon_mod.SALT_ENV_VAR}[/cyan] ortam değişkenini ayarlayın."
        )
    if mapping_out:
        console.print(
            f"[yellow]Uyarı:[/yellow] {mapping_out} anonimleştirmeyi geri alır. "
            f"Commit etmeyin (.gitignore kapsıyor)."
        )
    if report.unique_on_all_columns:
        share = 100 * report.unique_on_all_columns / max(report.rows_out, 1)
        console.print(
            f"\n[bold red]Satır düzeyinde anonim DEĞİL.[/bold red] {report.rows_out} satırın "
            f"{report.unique_on_all_columns}'i (%{share:.0f}) tüm sütunlar birlikte "
            f"kullanıldığında tekil kalıyor"
            + (" — [cyan]--strict[/cyan] açıkken bile.\n" if report.strict else ".\n")
        )
        console.print(
            "Sebep yöntemsel: buradaki her alan kamuya açık bir gözlem. Birisi bu aracı "
            "şüphelendiği markaya çalıştırıp parmak izini eşleştirebilir. "
            f"k={report.k_target} güvencesi yalnızca beyan edilen quasi-identifier'lar için "
            "geçerlidir, satırın tamamı için değil."
        )
        console.print(
            "[bold]Yayımlayacaksanız:[/bold] satır düzeyindeki bu dosyayı değil, "
            "[cyan]analyze[/cyan] komutunun ürettiği toplulaştırılmış çıktıyı kullanın "
            "(results/by_platform.csv, results/by_segment.csv ve özet oranlar). "
            "Toplulaştırılmış sonuçlar tek tek markaya geri götürülemez."
        )

    if report.unresolved_groups:
        console.print(
            f"\n[bold red]ANONİM DEĞİL:[/bold red] {report.unresolved_groups} satır k={k} "
            f"eşiğinin altında kaldı. Nitelik kombinasyonları veri setinde tek olduğu için "
            f"isim silinmiş olsa da marka tanınabilir.\n"
            f"Bu dosyayı olduğu gibi yayımlamayın. Ya [cyan]--suppress[/cyan] ile o satırları "
            f"silin, ya [cyan]--k[/cyan] değerini düşürün, ya da veri setini genişletin."
        )


if __name__ == "__main__":
    app()
