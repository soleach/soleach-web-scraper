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

### 2. Ölçüm ve reklam etiketleri

Bu kısım için **gerçek tarayıcı** şart. Bugün neredeyse hiçbir site Meta Pixel'i
HTML'ine yazmıyor; Google Tag Manager çalışma anında enjekte ediyor. Yani kesin
olarak çalışan bir pixel, sayfanın kaynak kodunda hiç görünmüyor. Araç sayfayı
Chromium'da açıp **giden network isteklerini** dinliyor.

İki ölçüm burada "pixel var mı yok mu"dan çok daha değerli:

- **CAPI deduplication.** Meta Pixel isteğinde `eid` parametresi varsa site bir
  `event_id` üretiyor demektir; `event_id`'nin tek işlevi tarayıcı olayını
  Conversions API ile sunucudan gönderilen aynı olayla eşleştirip tekilleştirmek.
  Yoksa dönüşümler çift sayılıyor ve raporlanan ROAS şişkin.
- **Consent Mode.** GA4 isteğindeki `gcs` parametresi Consent Mode'un aktif
  olduğunu, değeri de neye izin verildiğini söylüyor. Buradaki nüans ters yönde:
  `gcs=G100` ile atılan bir GA4 isteği **doğru** davranıştır — etiket çalıştı ama
  depolama reddedildi.

Ayrıca: GA4, Google Ads, TikTok, Pinterest, Snapchat, Criteo, RTB House, Clarity,
Hotjar **ve Türkiye'ye özgü martech** — Insider, Related Digital, Segmentify,
D-engage, Yandex Metrica. Ürün sayfasında `ViewContent` tetikleniyor mu ayrıca
ölçülüyor; pixel'i olup ViewContent atmayan bir mağaza katalog kampanyası
kuramaz.

> **Çerez banner'ına dokunulmuyor.** Onay ziyaretçinin vereceği bir şey, bir
> tarayıcı botunun değil. Bunun yan faydası şu: görülen her etiket, ziyaretçi
> hiçbir şeyi onaylamadan **önce** çalışmış demektir.
>
> Bu yüzden `px_meta_pixel = False` "pixel yok" anlamına **gelmez** — düzgün
> kurulmuş bir onay platformu olan site onay gelene kadar hiçbir şey tetiklemez,
> yani pixel'ini göremeyiz. Bu uyumluluktur, yokluk değil. `px_verdict` sütunu bu
> dört durumu ayırır:
>
> | Değer | Anlamı |
> |---|---|
> | `onay_oncesi_tetikliyor` | Banner var, etiket zaten çalışmış |
> | `onay_ui_yok_tetikliyor` | Onay arayüzü yok, etiket çalışıyor |
> | `onay_bekliyor` | Etiket tutuluyor — doğru davranış, kurulum görünmüyor |
> | `etiket_yok` | Ne banner ne etiket |

### 3. Satış kanalı — mağazası var mı?

Türkiye'deki güzellik markası sitelerinin azımsanmayacak kısmı **mağaza değil,
katalog**. Özellikle global markaların `.com.tr` siteleri ürünü anlatıp sizi
Trendyol'a, Gratis'e ya da eczaneye yönlendiriyor.

Bunları başarısız mağaza saymak iki kere yanlış olur: eksik `Product` şeması ve
tetiklenmeyen `ViewContent` bir hata değil, hiç var olmamış bir şeyin yokluğu.
Ayırmak veri setinin geri kalanını kullanılabilir kılıyor — GEO, yapılandırılmış
veri ve teknik hijyen her marka için geçerli; ürün ve funnel metrikleri sadece
funnel'ı olanlar için.

| `store_type` | Anlamı |
|---|---|
| `kendi_magazasi` | Sitede sepete ekleyebiliyorsunuz |
| `pazaryeri_yonlendirme` | Sepet yok, ama pazaryeri/eczane linkleri var — marka satıyor, burada değil |
| `vitrin` | Satın alma yolu bulunamadı |

Kanıt render edilmiş DOM'dan okunuyor ve iki kademeli: **sepet URL'sine giden
bir link** ya da **"Sepete ekle" metni** güçlü kanıt; sınıf adında "cart" geçen
bir öğe değil — katalog sitelerindeki perakendeci widget'ları o sınıfları
taşıyor. `"Satın al"` da tek başına sayılmıyor; katalog sitesinde sepet değil,
mağaza listesi açıyor.

Ayrıca ödeme altyapısı tespit ediliyor: iyzico, PayTR, Craftgate, Param, Sipay,
Masterpass, Paycell, Shopier, Stripe.

> `vitrin` "bu marka hiçbir yerde satmıyor" demek değil — "sitesinde satın alma
> yolu bulamadık" demek. Marka listenize mağazası olmayan markaları rahatlıkla
> ekleyebilirsiniz; ticaret metrikleri onları otomatik olarak dışarıda bırakır.

### 4. Yapılandırılmış veri

JSON-LD blokları ayrıştırılır: `Organization`, `FAQPage`, `BreadcrumbList`,
`Product`. Ürün sayfalarında **varlık değil eksiksizlik** ölçülür — `offers`,
`price`, `availability`, `aggregateRating`, `brand` alanları dolu mu. Yarım
bırakılmış `Product` işaretlemesi en yaygın durum. Parse edilemeyen bozuk
JSON-LD blokları da ayrıca sayılır.

### 5. E-ticaret altyapısı

Shopify, WooCommerce, Magento, PrestaShop **ve Türkiye'ye özgü platformlar**:
Ticimax, İdeasoft, T-Soft, ikas, Platin Market, Projesoft, Faprika.

Çoğu "bu site hangi CMS'te" aracı yerli platformları tanımadığı için onları
"bilinmiyor" diye raporlar ve her veri setinden düşerler. Oysa Türkiye güzellik
e-ticaretinin önemli bir kısmı bu platformlarda. Varsayılan SEO/işaretleme
çıktılarını Shopify ile karşılaştırmak bu çalışmanın en özgün kısmı.

### 6. Teknik hijyen

HTTPS, HSTS, canonical, viewport, `noindex` kazaları, sitemap erişilebilirliği,
hreflang, sayfa ağırlığı, yanıt süresi.

---

## Kurulum

[uv](https://docs.astral.sh/uv/) gerekli. Başka hiçbir şey gerekmiyor —
sanal ortam, `pip install`, Python sürüm yönetimi hepsi otomatik.

```bash
git clone https://github.com/soleach/beauty-web-audit && cd beauty-web-audit && uv sync
```

Tarayıcı fazı için Chromium bir kez indirilmeli (~150 MB):

```bash
uv run playwright install chromium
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

`analyze` özet istatistikleri yazdırır, kırılım tablolarını ve makale için üç
grafiği (`geo.png`, `tracking.png`, `consent.png`) `results/` altına üretir.

Tarayıcı fazı taramanın en yavaş kısmı. Sadece robots.txt/şema/altyapı
ölçümleriyle yetinecekseniz `--no-browser` ile atlayabilirsiniz — ama o zaman
pixel, GA4 ve consent ölçülmez.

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

### Satır düzeyinde anonimlik mümkün değil

Bunu net söylemek gerekiyor, çünkü `k = 5` satırı yanıltıcı olabilir: o güvence
yalnızca **beyan edilen** quasi-identifier'lar için geçerli. Satırın tamamı
kullanıldığında 216 markanın 216'sı hâlâ tekil — `--strict` açıkken bile.

Sebep yöntemsel ve kapatılamaz: bu veri setindeki her alan **kamuya açık bir
gözlem**. Aracı yayımladığımız için, birisi şüphelendiği markaya çalıştırıp
parmak izini eşleştirebilir. Vendor listesi, şema tipleri, sunucu başlığı ve
sayfa ağırlığı birlikte neredeyse her markayı tek başına ayırt eder.

`--strict`, en kolay parmak izi sütunlarını (vendor listesi, şema tipleri,
sunucu, framework) siler. Faydalıdır ama yeterli değildir.

**Yayımlayacaksanız satır düzeyindeki dosyayı değil, `analyze` çıktısındaki
toplulaştırılmış sonuçları kullanın** — `results/by_platform.csv`,
`results/by_segment.csv` ve özet oranlar. Bunlar tek tek markaya geri
götürülemez. Anonimleştirme aracı, iç kullanım ve isim vermeden örnek paylaşımı
için uygundur; kamuya açık satır düzeyi yayın için değil.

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
- **Az istek.** Marka başına ~10 HTTP isteği (ana sayfa, `robots.txt`,
  `llms.txt`, `llms-full.txt`, sitemap'ler, bir kategori, birkaç ürün sayfası
  adayı) ve en fazla 2 tarayıcı sayfası.
- **Çerez banner'ına dokunulmaz.** Onay vermek ziyaretçinin işi. Bot hiçbir
  düğmeye basmaz.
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

| Yol | İçerik | Depoda |
|---|---|---|
| `out/audit.jsonl` | Ham kayıtlar, marka başına bir satır | hayır |
| `.cache/http/` | Ham HTTP yanıtları | hayır |
| `results/audit.csv` | Marka bazlı düzleştirilmiş tablo | **hayır** |
| `results/audit.anon.csv` | Takma adlı sürüm | hayır |
| `results/by_platform.csv` | Platform kırılımı | evet |
| `results/by_segment.csv` | Segment kırılımı | evet |
| `results/*.png` | Makale grafikleri | evet |

**Marka bazlı sonuçlar bilerek depoda değil.** Yukarıda anlatılan sebeple satır
düzeyinde anonimlik sağlanamıyor, isimli yayın da markalara karşı adil olmayan
bir maruziyet yaratıyor. Depo yalnızca **aracı, marka listesini ve
toplulaştırılmış sonuçları** içerir — bu üçü çalışmayı tekrar üretmeye yeter:
listeyi kendi makinenizde tarayıp kendi `audit.csv`'nizi üretirsiniz.

---

## Lisans

Kod **MIT**. `results/` altındaki veri seti **CC BY 4.0** — kullanabilirsiniz,
kaynak gösterin.

---

## English

A reproducible audit of beauty brand websites, measuring AI crawler policy
(separating *retrieval* bots that fetch pages at answer time from *training*
bots), advertising and analytics tags read from real browser network traffic
(including Meta CAPI deduplication and Google Consent Mode state), structured
data completeness, e-commerce platform — including Turkish platforms most tools
miss — and technical hygiene.

The crawler obeys `robots.txt`, identifies itself, never impersonates another
user agent, never touches a cookie banner, and is deliberately slow. Because the
banner is never answered, every tag observed is one that fired before consent —
and a site that correctly withholds its tags is reported as such rather than as
having none.

A companion `anonymize` command produces a publishable version with salted
pseudonyms, scrubbed free text and k-anonymity enforcement over
quasi-identifiers.

```bash
uv sync && uv run playwright install chromium && uv run beauty-audit audit --limit 10 && uv run beauty-audit export && uv run beauty-audit analyze
```
