# Veri Sözlüğü

`results/audit.csv` içindeki sütunlar. Her satır bir markadır.

Lisans: **CC BY 4.0** — kullanabilirsiniz, kaynak gösterin.

## Nasıl okunmalı

İki tuzağa dikkat:

1. **Paydayı kontrol edin.** `audit_status == "ok"` olmayan satırlarda ölçüm
   alanlarının çoğu boştur. Bir orana bakarken erişilebilen siteler üzerinden
   mi yoksa tüm liste üzerinden mi hesapladığınızı bilin.
2. **Ürün metrikleri için `product_verified` filtreleyin.** Ürün sayfası
   sezgisel olarak seçilir; doğrulanmamış satırlarda ölçülen sayfa gerçekte bir
   kategori ya da içerik sayfası olabilir.

## Kimlik

| Sütun | Açıklama |
|---|---|
| `brand_name`, `domain`, `segment` | Listeden gelir |
| `audited_at` | UTC zaman damgası |
| `audit_status` | `ok` \| `unreachable` \| `error` |
| `schema_version` | Kayıt şeması sürümü |

## Erişilebilirlik

| Sütun | Açıklama |
|---|---|
| `home_status`, `home_error` | HTTP durumu / hata |
| `home_redirected`, `home_redirected_offsite` | Yönlendirme başka alan adına mı gitti |
| `https_ok`, `hsts` | Aktarım güvenliği |
| `home_bytes`, `home_elapsed_ms` | Sayfa ağırlığı ve yanıt süresi |
| `encoding_used`, `encoding_mismatch` | Kullanılan charset; başlık ile HTML çelişiyor mu |
| `server_header`, `cdn` | Sunucu / CDN imzası |

## GEO — AI tarayıcı politikası

| Sütun | Açıklama |
|---|---|
| `robots_found`, `robots_status`, `robots_bytes` | robots.txt durumu |
| `robots_crawl_delay` | Sitenin talep ettiği gecikme |
| `ai_policy` | Tek kelimelik özet (aşağıya bakın) |
| `ai_mentions_bots`, `ai_named_bots` | robots.txt herhangi bir AI botunu anıyor mu |
| `ai_retrieval_allowed` / `_total` | İzin verilen **cevap motoru** sayısı |
| `ai_training_allowed` / `_total` | İzin verilen **eğitim** botu sayısı |
| `ai_blocks_any_retrieval`, `ai_blocks_all_retrieval` | AI cevaplarında görünürlük kaybı |
| `ai_blocks_any_training` | Model eğitimine veri gitmiyor |
| `bot_*_allowed` | Öne çıkan botlar için tek tek izin durumu |
| `search_bots_allowed` | Googlebot/Bingbot/YandexBot kontrol grubu |
| `wildcard_disallow_all` | `User-agent: *` her şeyi engelliyor |
| `waf_opacity_risk` | **Önemli:** CDN arkasında ve robots'ta AI politikası yok |
| `llms_txt_present`, `llms_txt_bytes`, `llms_txt_useful` | `llms.txt`; `useful` = 200 byte üstü |
| `llms_full_txt_*` | Aynısı `llms-full.txt` için |

`ai_policy` değerleri:

- `robots_yok` — robots.txt yok veya okunamadı
- `politika_yok` — var ama hiçbir AI botundan söz etmiyor
- `sadece_egitimi_engelliyor` — eğitim botları engelli, cevap motorları serbest
- `cevap_motorlarini_engelliyor` — en az bir cevap motoru engelli
- `tumunu_engelliyor` — hem eğitim hem cevap motorları engelli
- `acikca_izin_veriyor` — AI botları adıyla anılmış ve izin verilmiş

> `waf_opacity_risk == True` olan satırlarda "izin veriyor" bir **varsayımdır**,
> ölçüm değil. robots.txt güvenlik duvarı kurallarını göstermez ve bu araç
> engellenip engellenmediğini görmek için başka bir botun kimliğine bürünmez.

## Platform

| Sütun | Açıklama |
|---|---|
| `platform` | Birincil tespit; yoksa `Bilinmiyor` |
| `platform_category` | `tr_ecommerce` \| `global_ecommerce` \| `builder` \| `cms` |
| `platform_is_turkish` | Yerli e-ticaret altyapısı mı |
| `platform_all_matches` | Eşleşen tüm imzalar, `\|` ayraçlı |
| `framework` | Next.js / Nuxt vb. (platformun yerine geçmez) |
| `generator_meta` | Sitenin kendi `<meta name="generator">` beyanı |

## Sayfa keşfi

| Sütun | Açıklama |
|---|---|
| `sitemap_reachable`, `sitemap_url_count`, `sitemap_in_robots` | Sitemap durumu |
| `category_url`, `product_url` | Ölçülen sayfalar |
| `product_discovery`, `category_discovery` | `sitemap_declared` \| `sitemap_pattern` \| `homepage` \| `none` |
| `product_verified` | Sayfa ticaret sinyalleriyle doğrulandı mı |
| `product_attempts` | Kaç aday denendi |
| `product_commerce_signals` (0-3), `product_price_count` | Doğrulamanın ham girdileri |

## Sayfa sinyalleri

`home_`, `category_`, `product_` öneklerinin her biri için aynı set:

| Sütun | Açıklama |
|---|---|
| `*_status`, `*_error`, `*_bytes`, `*_elapsed_ms` | Getirme sonucu |
| `*_title`, `*_title_len`, `*_desc_len` | Başlık ve açıklama |
| `*_has_canonical`, `*_lang`, `*_hreflang_count` | Kanonikleştirme ve dil |
| `*_has_viewport`, `*_og_tags`, `*_h1_count`, `*_noindex` | Temel SEO |
| `*_word_count`, `*_internal_links` | İçerik hacmi |
| `*_jsonld_blocks`, `*_jsonld_invalid` | JSON-LD blok sayısı / bozuk olanlar |
| `*_schema_types` | Bulunan `@type` değerleri, `\|` ayraçlı |
| `*_has_organization`, `*_has_breadcrumb`, `*_has_faq`, `*_has_product` | Şema varlığı |

Sadece ürün sayfası için — **varlık değil eksiksizlik**:

| Sütun | Açıklama |
|---|---|
| `product_has_offers` / `_price` / `_availability` / `_rating` / `_brand` | Alan dolu mu |
| `product_schema_completeness` | Bu beş alanın oranı (0-1) |

## Anonim sürümde ne değişir

`beauty-audit anonymize` çıktısında:

- `brand_name` ve `domain` silinir, yerine tek bir `brand_id` (`BRAND_XXXXXXXX`) gelir
- Tüm URL'ler, başlıklar, `generator_meta`, `ai_named_bots`, `platform_all_matches` silinir
- Sayısal alanlar kovalara yuvarlanır
- `segment`, `platform`, `platform_category`, `cdn`, `ai_policy` k-anonimlik için
  gerektiğinde `*` ile genelleştirilir

Ayrıntı için ana [README](../README.md#anonimleştirme).
