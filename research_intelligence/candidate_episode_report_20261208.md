# CANDIDATE EPİZOT SAYIM RAPORU — Talimat F §2

- **Yetki:** TALİMAT F §2 (2026-12-08) — "Önce episode kurallarını
  dokümante et, test ekle, hash'le; SONRA yalnız DEV verisinde
  count-only sayım"
- **Tarih:** 2026-12-08 (UTC)
- **Ön-kayıt:** `episode_rules_preregistration_20261208.md`
  (sha256 4d0f44f9…70dea) — kurallar R1-R9 koşumdan ÖNCE donduruldu
- **Kayıt:** trial_registry TC012 (REGISTERED → COMPLETED_VERIFIED;
  sonuç görülmeden önce kaydedildi)
- **Kanıt dizini:** `~/canary-realdata-20261205/pipeline_full/
  episode_counts_20261208/` — `episodes_report_20261208.json`
  (sha256 5da1c790…9304), `episode_run_20261208.log` (sha256
  6473ce46…f75, **EXIT=0**, gerçek süre 44,8 s)
- **Veri:** TC006 koşum DB'leri (run_id=1; DEV-dilim, holdout
  mühürlü): replay_brain.db (sha256 90b6c7fc…576a),
  replay_results.db (sha256 aa790a7a…5e4e)
- **Sınıflandırma: VERIFIED** (tek koşum, gerçek exit code, ön-kayıt
  disiplini; count-only — performans metriği ÜRETİLMEDİ)

## 1. Uygulama

| Bileşen | Konum | sha256 |
|---|---|---|
| Kural ön-kaydı (R1-R9) | `research_intelligence/episode_rules_preregistration_20261208.md` | 4d0f44f9…70dea |
| Çıkarım modülü | `canary_research/random_entry/candidate_episodes_20261208.py` | 6c1e394e…7d9d |
| Testler | `tests/test_candidate_episodes_20261208.py` | e5b74b92…11bc |

- Testler **30/30 PASS** (run birleştirme, kapanış nedenleri, exit-split
  uç durumları, kapasite ayrımı, dedup, fail-closed kendi-kendini
  kontrol, CLI uçtan uca, yasaklı-tanımlayıcı kaynak taraması).
- **Kod düzeyi garanti (talimat §2 yasak listesi):** modül fiyat/getiri
  sütunlarını OKUMAZ — yalnız karar/bar/deneme/çıkış-ZAMANI sütunları;
  test kaynak taramasıyla güvence altında. Forward getiri, kâr, PF,
  isabet oranı ve performans sıralaması HESAPLANMADI.
- Kendi-kendini kontroller (fail-closed, koşumda geçti): aday↔deneme
  birebirliği (43.628 ↔ 43.628); türetilmiş-bar uzlaşısı
  (prediction_records ts → bar, decision_ts.bar_ts ile birebir);
  bar hizası (BAR_MS katları); run maksimallik.

## 2. Sayım sonuçları (izinli çıktılar — tam liste)

### 2.1 Toplamlar

| Ölçüm | Değer |
|---|---|
| Toplam aday (CANDIDATE kaydı) | **43.628** |
| Toplam episode | **21.031** |
| Tekrarlanan aday (dedup edilen) | **22.597** (%51,8) |
| Yıllık episode sayısı | **4.121,4 / yıl** (5,103 yıl üzerinde) |
| Episode üreten sembol sayısı | **240** |

### 2.2 Sembol/yön grubu

- LONG episode: **9.819** (%46,7) / SHORT episode: **11.212** (%53,3)
- Sembol başına episode: min 1, medyan 68,5, maks 340 (240 sembol)
- Takvim yılı dökümü: 2019: 8 → 2020: 787 → 2021: 3.437 →
  2022: 4.288 → 2023: 6.231 → 2024: 6.280 (episode üretimi yıllar
  içinde büyüyor — evren/likidite genişlemesiyle tutarlı)

### 2.3 Süre dağılımı (bar cinsinden episode uzunluğu)

Medyan **1 bar**; maks **34 bar**. Histogram (uzunluk → episode):

| Uzunluk | 1 | 2 | 3 | 4 | 5 | 6-10 | 11-20 | 21-34 |
|---|---|---|---|---|---|---|---|---|
| Episode | 12.129 | 4.383 | 1.764 | 947 | 652 | 904 | 278 | 74 |

Yani episode'ların %57,7'si tek barlık (aday bir kez üretiliyor,
sonraki bar kapı kapanıyor); %95,9'u ≤ 10 bar.

### 2.4 Kapanış nedeni dağılımı

| Neden | Episode | Pay |
|---|---|---|
| GATE_CLOSE (beyin kapısı kapandı) | 21.011 | %99,9 |
| ABSENT (evren/veri yok) | 14 | %0,07 |
| EXIT_SPLIT (dolgu çıkışı böldü) | 5 | %0,02 |
| GRID_END (grid sonu) | 1 | %0,005 |

### 2.5 Kapasite-nedeniyle-engellenen episode (silinmedi — ayrı durum)

| Durum | Episode |
|---|---|
| FILLED | 270 |
| CAPACITY_BLOCKED | **20.761** |

- Kapasite, episode'ların **%98,7'sini** engelliyor (20.761/21.031) —
  aday üretimi (4.121/yıl) ile işlem üretimi (τ=0,1442/gün ≈ 52,7/yıl)
  arasındaki ~78× farkın tamamen kapasite kapısından geldiği sayım
  düzeyinde doğrulandı.
- Kapasite sınıfı deneme redleri: pozisyon sınırı 40.702;
  SAME_SYMBOL_OPEN 2.612; SAME_SYMBOL_FLAT_WAIT 30; notional cap 14.
- Kapasite redli deneme taşıyan episode: 20.917; TAMAMI kapasite
  sınıfı red olan: 20.761. OTHER_BLOCKED: 0 (beklendiği gibi).
- Kapasite × kapanış çaprazı: CAPACITY_BLOCKED|GATE_CLOSE 20.747,
  |ABSENT 13, |GRID_END 1; FILLED|GATE_CLOSE 264, |EXIT_SPLIT 5,
  |ABSENT 1.

### 2.6 Kalite/maliyet/likidite kapılarında elenen adaylar

(REJECTED kayıtları — aday-üretim aşaması; bir kayıt birden fazla
neden taşıyabilir; toplam REJECTED kayıt 2.165.872, boş neden 0)

| Beyin kapısı | Elenen kayıt |
|---|---|
| BR_QUALITY_BELOW_THRESHOLD (kalite) | 2.142.833 |
| BR_VOL_TOO_HIGH (volatilite tavanı) | 155.414 |
| BR_MOMENTUM_EXHAUSTED (exhaustion) | 101.842 |
| BR_INSUFFICIENT_HISTORY (warmup) | 6.056 |
| BR_NEUTRAL_MOMENTUM (nötr momentum) | 882 |

Not: maliyet/likidite kapıları (CostGate, BR_ILLIQUID_24H) bu
koşumda REJECTED üretmedi — evren/likidite elemeleri beyin-öncesi
funnel'da gerçekleşiyor (TC006 hunisi; `eliminated_by_reason`).

## 3. Yorum (yalnız sayım düzeyinde; performans iddiası YOK)

1. **Episode üretimi bol, işlem üretimi kapasite-sınırlı:** 21.031
   DEV episode'undan yalnız 270'i dolgu buldu. Varyans pilotu (§3)
   için episode örneklem büyüklüğü zengin; ama işlem-düzeyi örneklem
   kapasite politikasına bağlı kalır.
2. **Episode'lar kısa:** medyan 1 bar → bölüm çoğunluğu tek-öneri;
   tekrar yapısı (22.597 tekrar) uzun kuyruklu azınlıktan geliyor.
3. **GATE_CLOSE baskın kapanış:** episode'lar çoğunlukla kalite
   eşiğine takılarak kapanıyor (flip sonrası momentum zayıflıyor) —
   §1'deki devam-bazlı üretim modelinin doğal sonucu.
4. EXIT_SPLIT nadir (5): dolgu sonrası aday zincirinin çıkışa kadar
   sürmesi beklenmedik değil (SAME_SYMBOL_OPEN redleri bunu doğrular).

## 4. Sınırlamalar (dürüst kayıt)

- Sayım TC006 DEV-dilimine aittir (≤2024-12-31); holdout'a
  UYGULANMADI (mühürlü).
- GATE_CLOSE sınıflaması beyin-öncesi evren/likidite elemeleriyle
  ABSENT arasında kayıt-düzeyinde ayrım yapamaz (ön-kayıt §3 R5 —
  tek sınıf bilinçli karardır).
- Kapasite sınıfı red listesi bu replay'in ürettiği neden
  dizisiyle donduruldu; üretimde farklı neden dizisi çıkarsa
  OTHER_BLOCKED sınıfı devreye girer (kural tanımlı, veri yok).
- Performans karşılaştırması YASAK olduğundan bu rapor hiçbir
  getiri/kâr/isabet çıktısı içermez (talimat §2).

**§2 Sınıflandırması: VERIFIED** (ön-kayıt + test + tek koşum + gerçek
exit code + hash zinciri). Sayım sonuçları §9 nihai raporun
DEV_ONLY_EPISODE_COUNTS bölümüne taşınacak.

---

## EK (2026-12-08): TC012A — sansürlü kodlama düzeltmesi

§3 varyans pilotunun deneme-1 koşumu (TC013, EXIT=1) sırasında keşfedilen
veri kodlaması: sansürlü işlemler (OPEN_AT_END, 2 adet) `exit_bar_ts`'yi
**grid sonuna taranmış olarak** taşır (1735675200000; tüm aday
barlarının ötesinde) ve `net_pnl` NULL'dır. Uygulama sansürlülüğü
"exit NULL" koşuluyla kodlamıştı — ön-kayıt R6 kural metni ("OPEN_AT_END
→ bölme YOK") ile uygulama arasında tespit-koşulu uyumsuzluğu.

**Düzeltme (kural DEĞİŞMEDİ, tespit koşulu `exit_reason` ile
düzeltildi):** TC012A olarak ayrı koşum; BEKLENEN etki koşumdan ÖNCE
kayıtlıydı: yalnız 2 episode'un alt-etiketi FILLED → FILLED_CENSORED.
**Doğrulandı (diff, birebir):** değişen alanlar yalnız
`episodes_by_fill_status.FILLED: 270 → 268` ve
`fill_status_x_close_reason.FILLED|GATE_CLOSE: 264 → 262` (yeni
`FILLED_CENSORED|GATE_CLOSE: 2`). Episode sayıları (21.031), bölmeler
(EXIT_SPLIT 5), kapanış nedenleri, kapasite ve kapı sayımları
DEĞİŞMEDİ. Kanıt: `episodes_report_20261208_v2.json` (sha256
654eed18…f3efe; log 0e7e03d9…5fee, EXIT=0). Yukarıdaki §2 tablolarında
FILLED 270 → **268** ve FILLED_CENSORED **2** olarak okunmalıdır.
