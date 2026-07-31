# beauty-web-audit

Güzellik ve kozmetik markalarının web sitelerini tarayıp **ölçülebilir dijital
olgunluk sinyalleri** çıkaran açık kaynaklı bir araç.

Bu depo, [soleach.com](https://soleach.com) blogunda yayımlanan araştırmanın
kaynak kodudur. Amaç, sonuçları okuyanın *aynı testi kendi listesiyle tekrar
edebilmesi*. Veriler zamanla değişeceği için birebir aynı sayıları elde
etmeyeceksiniz — beklenen de bu. Değişmeyecek olan, ölçüm yöntemidir.

---

## Ne ölçüyor?

### 1. AI erişimi (GEO)

Bir markanın ChatGPT, Perplexity veya Google AI Overviews cevaplarında
görünebilmesi için önce o motorların siteyi okuyabilmesi gerekir. Araç,
`robots.txt`'i ayrıştırıp her botun ana sayfaya erişip erişemediğini çıkarır ve
ikiye ayırır:

| Kategori | Botlar | Engellemenin anlamı |
|---|---|---|
| **Cevap motoru** (retrieval) | `OAI-SearchBot`, `ChatGPT-User`, `PerplexityBot`, `Claude-User`, `Claude-SearchBot`, `Meta-ExternalFetcher`, `DuckAssistBot`, `YouBot` | Marka AI cevaplarında **hiç görünmez** |
| **Eğitim** (training) | `GPTBot`, `ClaudeBot`, `Google-Extended`, `CCBot`, `Bytespider`, `Applebot-Extended`, … | Model eğitimine veri gitmez — savunulabilir bir tercih |
| **Klasik arama** (kontrol grubu) | `Googlebot`, `Bingbot`, `YandexBot` | Engelleniyorsa bu bir hatadır, tercih değil |

Bu ayrım aracın var oluş sebebi. Çoğu site "AI botlarını engelle" düğmesine
basarken ikinci kategoriyi engellediğini bilmiyor. Ayrıca `llms.txt` /
`llms-full.txt` varlığı da ölçülür.

### 2. Yapılandırılmış veri

JSON-LD blokları ayrıştırılır: `Organization`, `FAQPage`, `BreadcrumbList`,
`Product`. Ürün sayfalarında **varlık değil eksiksizlik** ölçülür — `offers`,
`price`, `availability`, `aggregateRating`, `brand` alanları dolu mu. Yarım
bırakılmış `Product` işaretlemesi en yaygın durum. Parse edilemeyen bozuk
JSON-LD blokları da ayrıca sayılır.

### 3. E-ticaret altyapısı

Shopify, WooCommerce, Magento, PrestaShop **ve Türkiye'ye özgü platformlar**:
Ticimax, İdeasoft, T-Soft, ikas, Platin Market, Projesoft, Faprika.

Çoğu "bu site hangi CMS'te" aracı yerli platformları tanımadığı için onları
"bilinmiyor" diye raporlar ve her veri setinden düşerler. Oysa Türkiye güzellik
e-ticaretinin önemli bir kısmı bu platformlarda. Varsayılan SEO/işaretleme
çıktılarını Shopify ile karşılaştırmak bu çalışmanın en özgün kısmı.

### 4. Teknik hijyen

HTTPS, HSTS, canonical, viewport, `noindex` kazaları, sitemap erişilebilirliği,
hreflang, sayfa ağırlığı, yanıt süresi.

---

## Kurulum

[uv](https://docs.astral.sh/uv/) gerekli. Başka hiçbir şey gerekmiyor —
sanal ortam, `pip install`, Python sürüm yönetimi hepsi otomatik.

```bash
git clone https://github.com/soleach/beauty-web-audit && cd beauty-web-audit && uv sync
```

## Kullanım

```bash
uv run beauty-audit validate
```

```bash
uv run beauty-audit audit --limit 10
```

```bash
uv run beauty-audit export && uv run beauty-audit analyze
```

Tarama yarıda kesilirse **aynı komut kaldığı yerden devam eder** — tamamlanan
markalar `out/audit.jsonl` dosyasına anında yazılır, HTTP yanıtları `.cache/`
altında tutulur. Sıfırdan başlamak için `--fresh`.

### Marka listesi

`data/brands.txt` elle düzenlenir. Format kasıtlı olarak affedicidir:

```
## Yerli Üretici          <- bölüm başlığı, altındakilerin segmenti olur
farmasi.com.tr            <- sade alan adı
flormar.com.tr | Flormar  <- açık isim vermek isterseniz
https://www.gratis.com/kampanyalar    <- tarayıcıdan yapıştırın, temizlenir
# bu satır yorum
```

Excel tercih ederseniz `domain,name,segment` sütunlu bir `.csv` de kabul edilir:
`--list data/brands.csv`.

`validate` komutu listeyi taramadan önce kontrol eder; geçersiz satırı numarasıyla
söyler.

---

## Anonimleştirme

Ana çıktı **isimlidir** ve öyle olmalıdır: araştırmanın doğrulanabilir olması
için okuyucunun hangi markanın ölçüldüğünü görmesi gerekir.

Ayrı bir komut, gerektiğinde yayınlanabilir anonim sürüm üretir:

```bash
uv run beauty-audit anonymize results/audit.csv --k 5
```

İsim silmek tek başına yetmez. Bir satırda *segment + platform + CDN*
kombinasyonu veri setinde tekse, isim gitmiş ama marka gitmemiştir. Araç bu
yüzden üç iş yapar:

1. **Takma ad** — marka adı ve alan adı, salt'lı HMAC ile `BRAND_A1B2C3D4`
   biçimine çevrilir. Aynı marka her raporda aynı etiketi alır (yıllık
   karşılaştırma mümkün kalır), ama okuyucu salt olmadan geri çeviremez.
2. **Serbest metin temizliği** — sayfa başlıkları marka adını birebir içerir;
   bunlar `[MARKA]` ile değiştirilir. Yüksek çözünürlüklü sayısal alanlar
   (bayt, milisaniye) kovalara yuvarlanır.
3. **k-anonimlik** — her nitelik kombinasyonu en az *k* markada görünene kadar
   değerler genelleştirilir. Çözülemeyen gruplar raporlanır; `--suppress` ile
   silinebilir.

Salt gizli kalmalı: `BEAUTY_AUDIT_SALT` ortam değişkeni ya da `--salt`.
`--mapping-out` ile üretilen eşleme tablosu anonimleştirmeyi **geri alır** —
`.gitignore` bu dosyaları kapsıyor, yine de dikkat edin.

> **Kapsam notu.** Marka verisi kişisel veri değildir; bu araç bir KVKK/GDPR
> kontrolü değildir. Toplanan her şey zaten herkese açık. Anonimleştirme
> ticari ve itibari maruziyeti yönetmek içindir — isim vererek bir bulgu
> yayımlarken elinizde bir seçenek olsun diye.

---

## Tarama etiği

Bu araç sitelerin tarayıcılara nasıl davrandığını ölçüyor. Kendisi kural
tanımazsa çalışmanın hiçbir hükmü kalmaz.

- **`robots.txt`'e uyulur.** Devre dışı bırakan bir bayrak yok, bilinçli olarak.
- **Kimliğimizi bildiririz.** User-Agent depoya ve bir e-posta adresine işaret
  eder. Erişim kaydında görüp ne yaptığımızı merak eden bulabilsin.
- **Kimliğe bürünmeyiz.** GPTBot gibi davranıp engellenip engellenmediğimize
  bakmayız. Bunun bedeli, güvenlik duvarı seviyesindeki engellerin (Cloudflare'in
  "AI tarayıcılarını engelle" düğmesi gibi) `robots.txt`'te görünmemesidir; araç
  bu durumu `waf_opacity_risk` alanıyla işaretler ve o siteler "izin veriyor"
  diye sayılmaz, "ölçülemedi" diye raporlanır.
- **Yavaşız.** Site başına tek bağlantı, varsayılan 4 saniye gecikme, sitenin
  kendi `Crawl-delay` değeri daha uzunsa ona uyulur. 429/503 gelirse geri
  çekilinir. Tam tarama saatler sürer; sorun değil.
- **Az istek.** Marka başına en fazla ~7 istek: ana sayfa, `robots.txt`,
  `llms.txt`, `llms-full.txt`, sitemap, bir kategori, bir ürün sayfası.
- **Agresif önbellek.** Ayrıştırma mantığını geliştirirken canlı siteye tekrar
  gidilmez.
- **Kişisel veri toplanmaz.** Pixel kimlikleri tespit edilir ama yayımlanmaz;
  sadece var/yok bilgisi raporlanır.

---

## Örnekleme hakkında

Liste "GEO'yu iyi yapan markalar"dan seçilmemelidir. Öyle seçilirse **seçim
yanlılığı** oluşur ve sonuç anlamsızlaşır. Doğru evren, pazarda ağırlığı olan
markalardır; bulgu da zaten *"bu ölçekteki markalar bile yapmıyor"* olur.

`data/brands.txt` bu yüzden segmentlere ayrılmıştır — yerli üretici, global
markanın TR sitesi, perakende zinciri, D2C. Kırılımlı karşılaştırma tek bir
ortalamadan daha fazlasını söyler.

---

## Çıktılar

| Yol | İçerik |
|---|---|
| `out/audit.jsonl` | Ham kayıtlar, marka başına bir satır (git dışı) |
| `.cache/http/` | Ham HTTP yanıtları (git dışı) |
| `results/audit.csv` | Düzleştirilmiş tablo |
| `results/by_platform.csv` | Platform kırılımı |
| `results/by_segment.csv` | Segment kırılımı |

---

## Lisans

Kod **MIT**. `results/` altındaki veri seti **CC BY 4.0** — kullanabilirsiniz,
kaynak gösterin.

---

## English

A reproducible audit of beauty brand websites, measuring AI crawler policy
(separating *retrieval* bots that fetch pages at answer time from *training*
bots), structured data completeness, e-commerce platform — including Turkish
platforms most tools miss — and technical hygiene.

The crawler obeys `robots.txt`, identifies itself, never impersonates another
user agent, and is deliberately slow. A companion `anonymize` command produces a
publishable version with salted pseudonyms, scrubbed free text and k-anonymity
enforcement over quasi-identifiers.

```bash
uv sync && uv run beauty-audit audit --limit 10 && uv run beauty-audit export && uv run beauty-audit analyze
```
