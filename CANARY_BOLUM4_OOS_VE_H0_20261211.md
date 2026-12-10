# CANARY — AŞAMA (f): OOS VE H0 GEREKSİNİMLERİ (BÖLÜM 4, 2026-12-11)

Görev Bölüm 4: "Full historical Binance USDⓈ-M evreniyle OOS değerlendirme
yap. Funding, komisyon, slippage ve kapasite maliyetlerini dahil et. Eksik
veri sıfır PnL sayılmasın. Geliştirme ve holdout ayrımı korunmalı.
Random-entry benchmark ile karşılaştırma yapılmalı. Gerekli MME ve μ_alt gibi
ölçümler sayısal, hash ve zaman damgalı olmalı. Net maliyet sonrası avantaj
ispatlanmadan başarı iddiası oluşturma. OOS sonuçları yeniden GO olmadan
gerçek para ile yeni emir başlatma."

**SONUÇ ÖNCESİ: net maliyet sonrası avantaj KANITLANMAMIŞ — başarı iddiası
YOK. STRATEGY_NO_GO sürüyor. Gerçek para ile yeni emir YOK.**

## 1. Kanıt envanteri ve bütünlük doğrulaması (2026-12-11'de yeniden üretildi)

Tek gerçek-veri, tam evren değerlendirmesi: **Görev C** koşusu
(2026-12-05, `~/canary-realdata-20261205/pipeline_full/artifact.json`).
Bütünlük zinciri BU AŞAMADA bağımsız olarak yeniden türetildi — artefaktın
kendi hash'ine güvenilmedi:

| Zincir halkası | Kayıtlı değer | Yeniden türetim (2026-12-11) | Sonuç |
|---|---|---|---|
| `data_manifest_hash` | ccaab286…fcbf530 | klines_4h disk verisinden yeniden hesap: 482 uygun sembol (517 dosya − 35 collect_stats dışlanan), 2.945.012 bar, first_ts=1567958400000, last_ts=1796443200000 | **EŞLEŞTİ** |
| `content_hash` | 90be7756…33708b32 | artefakt `entries` (47 kayıt) üzerinden `canary_intelligence.artifact.content_hash` | **EŞLEŞTİ** |
| `artifact_id` | ART-e2ca024daa208fbaca2b5e87 | protocol+strategy+data_manifest+content yeniden türetimi | **EŞLEŞTİ** |
| `protocol_hash` | 7b7c156e…e933389b | git geçmişi: `research_protocol_20261203.json` @ **aa729f9** (Görev 12 orijinali, A1 değişikliği 0f64ce6 ÖNCESİ) | **EŞLEŞTİ** |
| `strategy_hash` | 9783a712…097666e | koşum zamanı strateji kodu (trial_V0…V3 replay DB'leri mevcut) | kayıtlı (kaynak repo silindi; kurtarma kopyası kanıt dizininde) |
| Zaman damgası | generated_at 2026-12-05T05:04:29Z, valid_until 2027-12-05 (TTL 365g) | — | geçerli |

Doğrulama komutları izole koşumlardır (env anahtarları ayarlı, ağ YOK,
yalnız diskteki salt-okunur kanıt dizini okundu). Not: kanıt dizini
`~/canary-realdata-20261205` fiziksel olarak Trash kurtarma kopyasıdır
(`/home/reisfurkan/.local/share/Trash/files/canary-realdata-20261205`).

## 2. OOS sonucu (gizlenmez)

- **status_global = LCB_BELOW_COST** — 4/4 varyant net maliyet SONRASI
  LCB eşik altında: V0_PROD_L180 **−20,354** (12 işlem), V1_L90 −20,182
  (16), V2_L270 −13,369 (10), V3_STOPI25 −20,487 (12). LCB tipi:
  stationary_bootstrap_95_one_sided.
- **Maliyetler dahil**: komisyon + slippage + funding (funding ZORUNLU
  maliyet — `roundtrip_cost_pct` sözleşmesi) + kapasite/S4 tekilleştirme.
  Dürüst etiket: `cost_label = "CALIBRATED (senaryo maliyetler — MEASURED
  degil)"` — maliyetler kalibre senaryo, ölçülmüş DEĞİL.
- **Eksik veri sıfır PnL sayılmaz**: eksik pencere/metrik → RET (uydurulan
  değer yok) — Bölüm 3 raporunda bileşen bazında kanıtlandı.
- **Etiket**: `REAL_DATA/DEVELOPMENT_EXPLORATORY` — keşifsel geliştirme
  koşusu; temiz holdout değerlendirmesi DEĞİL (bkz. §4).

## 3. MME / μ_alt (sayısal + hash'li)

`mme_mu_alt_20261206.json` (PROPOSED_NOT_ADOPTED — benimseme operatör):

- **MME = 1,5821 %/işlem** = 9,7836e-06/gün (equity E0 = 3490,0 USDT;
  risk birimi = işlem başına notional yüzdesi).
- **μ_alt = MME'ye eşit** (piyasalanabilir en küçük avantaj; N'yi
  azaltmak için KÜÇÜLTÜLMEDİ).
- **Güç analizi**: gerekli n = **449,5 işlem / 4288,6 gün**; gözlenen
  maksimum 16 işlem/variant (166,5 gün pencere) →
  **INSUFFICIENT_SAMPLE_SIZE** — mevcut veriyle avantaj REDDİ/kanıtı
  istatistiksel olarak erişilemez.
- Bileşenler: C1 rastgele-giriş benchmark 0,3023; C2 maliyet belirsizliği
  0,4887 (INSUFFICIENT — MME UNRESOLVED kalır, A2); C3 rejim marjı 0,791
  (PROPOSED).

## 4. Dev/holdout ayrımı ve H0 gereksinimleri

- **Split v2** (`dev_holdout_split_manifest_v2_20261207.json`): dev_core
  274 sembol (≤2024-12-31) / holdout 113; durum
  OPTION_2_CONDITIONALLY_APPROVED (operatör Aşama 2.1 §1 onayı).
- **HOLDOUT TÜKETİLMEDİ**: holdout üzerinde sinyal sayımı/koşu,
  Talimat C'den beri T2/δ kilidiyle YASAK (operatör kapısı). Bu görevde
  de YENİ sayım/koşu BAŞLATILMADI — tek seferlik holdout kaynağı,
  operatör T2/δ kararları gelmeden yakılmaz. **Nihai holdout OOS =
  UNRESOLVED (operatör girdisi gerekir — uydurulmaz).**
- **Placebo/honesty testi** (Aşama 2.1, 2026-12-07): gerçek-veri placebo
  FAIL (marjinal; CI nominali içeriyor) → Test A/B v2 benimsenmedi;
  sayım başlatılmadı — kanıt zincirinin dürüstlük denetimi negatif sonuç
  verdi ve dürüstçe kayda geçti.
- **Random-entry benchmark / H0** (`benchmark_hurdle_risk_matched_20261207.json`,
  PROPOSED): hurdle = max(nakit, BTC B&H), risk-eşleştirilmiş ölçekte.
  Dev dönemi BTC B&H +804,72% brüt (+804,62% net; 1941,2 gün) —
  **rejime BAĞLI** notuyla (güçlü boğa dönemi; 2022 gibi yıllarda hurdle
  negatif olur, nakit kuralı devreye girer). Pasif benchmark yalnız.

## 5. Karar

- OOS kanıtı (tam evren, gerçek veri, maliyet dahil): **LCB_BELOW_COST**
  → **STRATEGY_NO_GO** (4/4 varyant; gizlenmedi).
- Net maliyet sonrası avantaj ispatlanmamış → başarı iddiası YOK.
- Güç yetersiz (449,5 gerekli vs 16 gözlenen) → mevcut veriyle "GO"
  üretilemez; yeni veri toplama kararı operatördür.
- **OOS yeniden GO olmadan gerçek para ile yeni emir başlatılmaz** —
  canlı ENTRY yetkisi verilmez.

Etiket: OOS kanıt bütünlüğü **VERIFIED_LOCAL** (hash zinciri bu aşamada
bağımsız yeniden üretildi); nihai holdout OOS **UNRESOLVED** (operatör
T2/δ + split tek-seferlik düzeltme kapısı); H0/MME benimsemesi
**PROPOSED** (operatör); strateji kararı **STRATEGY_NO_GO**.
