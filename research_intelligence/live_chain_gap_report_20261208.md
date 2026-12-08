# H1 HAM SİNYALİ ↔ TAM CANLI ADAY ZİNCİRİ FARKI — Talimat E §2.1 NİHAİ RAPOR

- **Yetki:** MASTER TALİMAT E §2.1 (2026-12-07)
- **Tarih:** 2026-12-08 (UTC)
- **Ortam:** worktree `canary-pointintime-20261206`, dal
  `release/canary-live-readiness-20261207`; sürücü
  `canary_research/random_entry/live_chain_gap_20261207.py`
  (commit f553e5f)
- **Sınıflandırma: VERIFIED** (ölçüm; üretim zinciri DEĞİŞTİRİLMEDİ —
  yalnız bağımsız replay adapter)

## 1. Yöntem ve kapsam

Donmuş K2 H1 flip kümesi (31.857 dev_core flip; üretim kapılı yeniden
üretim, motor sha256 `6fef8577…`) ile TAM canlı aday zinciri
(`brain_replay.ReplayEngine` — momentum/kalite, likidite, vol,
exhaustion, CostGate, yön kilidi, slot sınırı, risk/stop, ENTRY
uygunluğu) aynı veri üzerinde koşturuldu ve flip çapraz-tablosuyla
karşılaştırıldı.

- Koşum: 11.238 karar barı (bar 410→11.648; 2019-11-16 → 2024-12-31;
  1.873 gün), 274 sembol, 1.196.612 sembol-barı; run_id=1;
  17.711 s; EXIT=0.
- Kapsam: YALNIZ dev_core (≤2024-12-31); holdout MÜHÜRLÜ — yükleme
  katmanında kesildi (TC006 kapsamı).
- Emir YOK; canlı sistem etkisi YOK.
- Sınırlar (run_meta limitations): mark fiyat verisi YOK → SL tetik
  close vekili (k3_partial=206/206); tarihsel funding/spread YOK →
  SENARYO sabitleri (slippage %0,03/yön + komisyon %0,05/yön +
  funding tabanı %0,005/bar); delist semboller veride yok
  (point-in-time evren listeleme tarafı tam, delist tarafı eksik).

## 2. Huni (dönüşüm başına ortalamalar; 11.238 çevrim)

| Katman | Ortalama | Not |
|---|---|---|
| trading_contracts_fapi / universe_eligible | 113,49 | evren |
| liquid | 101,26 | likidite kapısından geçen |
| history_warm / scored | 98,30 | warmup tamamlanan |
| signal_scored / quality_computed | 98,00 | |
| candidates | 3,88 | long 1,73 + short 2,15 |

## 3. BAŞBULGU: H1 flip'leri canlı aday zincirinden neredeyse tamamen
elinir

**Flip çapraz-tablosu (31.857 donmuş H1 flip):**

| Kategori | Adet | Pay |
|---|---|---|
| flip barında CANDIDATE | **1** | %0,003 |
| flip barında REJECTED | 31.791 | %99,79 |
| — BR_QUALITY_BELOW_THRESHOLD | 31.770 | |
| — BR_INSUFFICIENT_HISTORY | 21 | |
| kayıt YOK (beyin öncesi elendi) | 65 | %0,20 |
| — BR_ILLIQUID_24H | 65 | |
| flip barından sonraki ≤30 barda ilk aday | 1 | |

**Yorum (ölçüm, hüküm değil):** H1 momentum işareti DEĞİŞTİĞİ barlarda
aday kalitesi neredeyse daima eşiğin altındadır — kalite kapısı flip
girişlerini fiilen tamamen eler. Zincirin ürettiği adaylar DEVAM-bazlıdır
(momentum işareti sürdüğü barlarda yeniden değerlendirme): beyin
kayıtları toplam 43.628 CANDIDATE / 2.165.872 REJECTED. Flip-barı
olmayan devam-barı adayları ayrıca raporlanmak üzere kayıt mevcuttur.

## 4. Girişler ve işlemler

- Giriş denemesi: 43.628 → **FILLED 270** (%0,62) / REJECTED 43.358
  (pozisyon sınırı [kapasite-2] 40.702; SAME_SYMBOL_OPEN 2.612;
  SAME_SYMBOL_FLAT_WAIT 30; toplam-notional cap 14).
- İşlem: 270. Çıkışlar: **SL_EXIT 206 (%76,3)**,
  QUALITY_TARGET_FLIP_EXIT 62 (%23,0), OPEN_AT_END 2 (sansürlü —
  gerçekleşmemiş PnL ayrı işaretlendi: +11,20 USDT brüt hayali).
- Muhasebe (SENARYO maliyetleri): gerçekleşen net PnL **+268,14 USDT**
  (kalite çıkışları +480,80; SL çıkışları −212,66). `gross_pnl_ref`
  ↔ `ledger_realized` tutarlı (±0,2%).

**DÜRÜST UYARI:** Bu PnL bir EDGE KANITI DEĞİLDİR. (a) dev_core =
geliştirme penceresi (kalite eşikleri TRAIN ≤2023 verisinden
kalibre edildi — örnekleme içi); (b) maliyetler SENARYO, ölçülmüş
değil; (c) SL tetikleyicisi close vekili (mark verisi yok); (d)
Görev C gerçek-veri OOS kanıtı (4/4 LCB_BELOW_COST) ve
`STRATEGY_NO_GO` duruşu DEĞİŞMEDİ. Sayı, zincir muhasebesinin
dürüst kaydıdır; strateji başarısı olarak SUNULMAZ.

## 5. τ (net giriş hızı) — MME girdisi (Talimat E §3)

- Tam-zincir gerçekleşen giriş hızı: **τ = 270 dolgu / 1.873 gün =
  0,1442 işlem/gün** (0,0240 işlem/karar-barı).
- Kıyas: Görev C gerçekleşeni 0,0721/gün (12 dolguluk OOS örneği);
  flip hızı 20,2/gün GİRİŞ DEĞİL (üst sınır bağlamı — TC009 kaydı).
- **Sınıflandırma: MEASURED (dev_core tam-zincir replay; senaryo
  maliyetleri, close-vekil SL).** MME benimsemesi için τ yalnızca
  gerekli girdilerden biridir; K3 operatör risk beyanı boş kaldığı
  sürece MME değeri ÜRETİLMEZ (TC009 duruşu aynen korundu). Hurdle'ın
  işlem-uzayı karşılığı AYNI τ ile yeniden türetilmelidir (çift sayım
  önlemi; mme_daily_units §2 notu).

## 6. Kanıtlar

| Kanıt | sha256 |
|---|---|
| `pipeline_full/live_chain_gap_report_20261207.json` (aggregate) | c85bfd93…5695b |
| `logs/live_chain_gap_full_20261207.log` (koşum; EXIT=0) | c41fb98c…42c7 |
| `logs/live_chain_gap_aggregate_20261208.log` (aggregate çıktısı) | 84a8104b…792 |
| `pipeline_full/live_chain_gap_flips_devcore_20261207.json` (donmuş flip) | d02b7532…5420 |
| work_dir: `pipeline_full/live_chain_gap_full_20261207/` (DB'ler + run_meta) | run_id=1, code_hash 6a99d816…95cb7 |

## 7. Sonuç

**§2.1 ÖLÇÜMÜ: VERIFIED.** H1 ham sinyal katmanı ile TAM canlı aday
zinciri arasındaki fark NİTEYSEL: 31.857 flip'ten flip barında yalnız
1'i aday çıkar (%99,79 RED, ağırlık kalite eşiği); zincirin gerçek
giriş üretimi devam-bazlı adaylardan gelir ve kapasite-2 + sembol
kilitleriyle 270 dolguya iner (τ=0,1442/gün). Üretim zinciri hiçbir
dosyada değiştirilmedi; ölçüm bağımsız replay ile yapıldı.
