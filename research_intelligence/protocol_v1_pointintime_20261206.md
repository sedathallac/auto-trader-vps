# CANARY Protocol v1 — Point-in-Time Evren + Keşif Koşusu Karar Çerçevesi

Durum: **TASLAK — RESMİ DONDURMA TUTULDU** (MME ve μ_alt sayısal olarak
KAYNAKLANABİLİR ancak benimsenmesi operatör kararıdır; aşağıda §7).
Tarih: 2026-12-06 · Yetki: operatör talimatı "POINT-IN-TIME EVREN
DÜZELTMESİ + PROTOCOL V1 — SINIRLI UYGULAMA YETKİSİ" (§9/§11/§12)
Temel dal: `fix/point-in-time-universe-20261206` @ `7f436bb`
(temel `f86b6fc`; `main@153afb6` DOKUNULMADI)

Bu belge, Task 12'de dondurulmuş `research_protocol_20261203.json`'ın
(A1 amendment'lı) ÜZERİNE eklenen point-in-time evren kurallarını ve
rastgele-giriş keşif koşusunun sayısal karar çerçevesini tanımlar.
Task 12 kapıları (LCB/DSR/PBO/Romano-Wolf/effN) DEĞİŞMEDİ.

---

## 1. Kapsam

Bu protokol YALNIZCA çevrimdışı araştırma/replay kararlarını bağlar.
Canlı sistemi, risk parametrelerini, HALT/ENTRY_PAUSE durumlarını ve
her türlü gerçek emri KAPSAMAZ. Gerçek emir 5 koşul + yazılı onayla
KAPALI kalır (şartname v2.0, 2026-12-04).

## 2. Point-in-time evren kuralları (DONMUŞ — sonuçlar görüldükten
sonra değiştirilemez)

### 2.1 Koleksiyon katmanı (§3, uygulandı — commit 7f436bb)
- Hacim (qv24h) elemesi VE 410-bar evren şartı KOLEKSİYONDA YOKTUR.
- Yalnız YAPISAL ihlal eler: ts ızgara hizası, duplicate, kendi
  segmentinde delik, OHLC tutarlılığı (NaN/inf fail-closed).
- Koleksiyon evreni ≠ aday-hazır evren: yetersiz geçmişli sembol
  KATALOĞDA KALIR (barlar korunur; `warmup_ready` bayrağı, eşik 410
  KAPALI bar = üretim KLINES_LIMIT).
- Çıktı sürümlü dizinde (`klines_4h_ohlc_v2`); her dosyanın sha256'ı
  katalogda (`_catalog.json`).

### 2.2 Likidite kuralı (§4, DONDURULMUŞ — brain_replay.py)
- Pencere: son ≤**30** tamamlanmış UTC günü.
- Geçerli gün: o UTC gününün **6 tamamlanmış 4h barının** quote-volume
  toplamı; eksik/tamamlanmamış gün SAYILMAZ.
- Ölçüm: geçerli günlerin **medyan** günlük quote-volume'ı.
- Gözlem şartı: ≥**7** geçerli gün; yoksa fail-closed (ölçüm 0.0'la
  kapıya gider → RED; sembol evrende KALIR, aday-hazır OLMAZ).
- Eşik: medyan ≥ **5.000.000 USDT** (üretim kapısı
  `gate_market_data` min_quote_volume_24h — değişmedi).
- Uygulama noktası: YALNIZCA replay KARAR ANINDA, sembol başına,
  karar zaman damgası başına (`liquidity_point_in_time`).
- Pencere dolu değilse mevcut 7-29 gözlem kullanılır; gözlem sayısı
  ve pencere sonu kayda geçer (`replay_decision_ts`).

### 2.3 Look-ahead kayıtları (§5, uygulandı)
Her aday kararı için `replay_decision_ts` tablosu: decision_now_ms,
entry_bar_ts/entry_now_ms (yalnız FILLED), feature_latest_closed_bar_ts
(= karar barı), liquidity_window_end_ts, liquidity_n_obs,
liquidity_median_daily_qv. Tüm filtre girdileri karar anında KAPALI
veriden gelir; look-ahead tespit edilirse sonuçlar GEÇERSİZ ve çalışma
DURUR.

### 2.4 Delist kapsamı ve survivorship (§6 — araştırma bulgusu)
- Binance Public Data arşivi (data.binance.vision) tarandı:
  `futures/um/monthly/klines` altında **935 USDT uçlu** sembol; üç aylık
  vadeli sözleşmeler ayrıştırıldığında güncel TRADING (522) dışında
  **413 delist/settled aday**; TÜMÜNÜN ilk/son aylık kline dosyası
  bulundu (0 hata). Delist semboller için **4h sözleşme klines, 4h mark
  klines, fundingRate** arşivleri de mevcut.
- Doğrulama penceresi (2025-05-19 → 2026-09-09) ile kesişen delist
  sembol: **389** (388'inin son arşiv ayı 2026-11 — Kasım 2026 toplu
  delist dalgası göstergesi; kanıt = arşiv dosya varlığı, KESİN
  listelenme/delist tarihi DEĞİLDİR).
- Bu 389 sembol HENÜZ İNDİRİLMEDİ (§6 yalnız araştırma yetkisiydi;
  indirme = ayrı operatör kararı). Sonuç: mevcut 517-sembol veri seti
  hâlâ **SURVIVORSHIP_BIAS_POSSIBLE_OPTIMISTIC**; "tam tarihsel evren"
  iddiası YOK. Erişim kanıtlandı: kapsam iyileştirmesi mümkün.
- Kanıt dosyaları: `~/canary-realdata-20261205/archive_usdt_symbols.json`
  (935 sembol), `archive_delist_usdt.json` (413 sembol ilk/son ay).

### 2.5 Eski 482-sembol sonucu (§8)
Görev C ok=482 sayımı BOZUKTUR (yarıda kesilen koşu + kontrolsüz
var-dosya atlaması; denetim 2026-12-06). Gerçek uygun sayı o gün
~230-260 idi. Eski 482-evreni sonuçları ile yeni (v2 katalog 517 /
doğrulamada likidite-kuralına göre değişen) evren sonuçları DOĞRUDAN
KARŞILAŞTIRILAMAZ; eski performans sonucu edge varlığının da yokluğunun
da kanıtı DEĞİLDİR. Eski veri/artefaktlar korunur (dokunulmadı).

## 3. Muhasebe doğrulaması (referans)

MANUAL_RECONCILIATION (2026-12-06, VERIFIED): Görev C LABUSDT işlemi
üzerinde NET = GROSS − 2×SLIP − 2×FEE − FUNDING bağımsız elle
doğrulandı (tek fark 1.22e-07 USDT ikinci-derece slippage-bacak
değerlemesi; funding satırları ham kline verisinden birebir).
Belge: `~/canary-realdata-20261205/MANUAL_RECONCILIATION_COSTGATE_20261206.md`.

## 4. Rastgele-giriş eşleştirme tasarımı (keşif koşusu — TASARIM)

Benchmark, stratejiyle AYNI koşullarda rastgele yönlü girişlerden
üretilir; eşleştirme kontrolleri:
1. **Likidite rejimi**: rastgele giriş yalnızca aynı karar anında
   dondurulmuş likidite kuralını (§2.2) GEÇEN sembollerden çekilir.
2. **Volatilite rejimi**: rastgele giriş sembolü, adayın sigma_bar
   sınıfından (aynı çeyrek) çekilir — volatilite farkı edge'i
   saptırmaz.
3. Aynı maliyet modeli (senaryo sabitleri), aynı risk kapıları, aynı
   çıkış mekanikleri (SL/SAFE/flip), aynı sansür (OPEN_AT_END).
4. Simetrik yön çifti mekanik sonucu (Görev 11.1): rastgele giriş
   net bekleyişi = −maliyetler; bu, benchmark'un iç tutarlılık
   denetimidir (yaklaşık −0,32%/işlem, bkz. §5).

## 5. Sayısal girdiler (kaynaklı)

| Girdi | Değer | Kaynak |
|---|---|---|
| family_alpha | 0,05 | Task 12 donmuş protokol |
| LCB | %95 tek taraf, stationary bootstrap, 2000 replika | pipeline.py (Task 12) |
| Blok uzunluğu KURALI | Politis-White 2009 otomatik (SPB) | canary_intelligence/bootstrap.py |
| Blok uzunluğu PİLOT değeri | **1,346** (işlem-sıralı V0 net getiri serisi) | Görev C V0 artefaktından hesap (2026-12-06) |
| Pilot n (V0 gerçekleşmiş) | **12** | Görev C trial_V0 replay_trades |
| Pilot net getiri ort. | **−12,398 %/işlem** | Görev C V0 |
| Pilot σ (net getiri) | **16,737 %/işlem** | Görev C V0 (n=12 — DÜŞÜK hassasiyet) |
| Pilot brüt getiri ort. | −11,968 %/işlem | Görev C V0 |
| Maliyet (işlem başına, senaryo) | ort. 0,430 % / medyan **0,323 %** | Görev C V0 (slip+comm+funding)/notional |
| Benchmark μ₀ (rastgele giriş) | **≈ −0,32 %/işlem** (≈ −medyan maliyet; mekanik) | Görev 11.1 yön-çifti aynası + Görev C maliyet ölçümü |
| MME (ÖNERİ) | **0,323 %/işlem** (medyan senaryo maliyeti — bunun altı pazarlanabilir değil) | Görev C V0 maliyet dağılımı; BENİMSEMİLMEDİ |
| μ_alt (ÖNERİ adayları) | 0,5 %/işlem veya 1,0 %/işlem | güç analizi (§6); BENİMSEMİLMEDİ |
| σ güvenlik marjı | z=1,645 (%95 tek taraf LCB'de gömülü) | Task 12 |
| Maliyet üst sınırı kapısı | LCB_gross > cost_upper | Task 12 (değişmedi) |
| Doğrulama penceresi | grid [12000,14868) = 2025-05-19 → 2026-09-09 | Görev C koşu parametresi |
| Varyant başına işlem hacmi (mevcut pencere) | 10-16 | Görev C V0-V3 |

## 6. Güç analizi ve ÇÖZÜMLENEMEYEN uyuşmazlık

Tek taraf α=0,05, güç 0,80, Normal yaklaşımı, pilot σ=16,737 %:
- μ_alt = 0,5 %/işlem → gerekli N ≈ **6.927**
- μ_alt = 1,0 %/işlem → gerekli N ≈ **1.732**
- Mevcut doğrulama penceresi varyant başına **10-16 işlem** üretir.

**Uyuşmazlık:** Mevcut pencerede hiçbir (μ_alt, N) çifti güçlü bir
test kuramaz (fark ~2 büyüklük mertebesi). Çözüm yolları (operatör
kararı gerektirir): (a) pencerenin genişletilmesi (GÖRÜLMÜŞ pencere
guard'ı ihlal edilir — ayrı amendment gerekir), (b) işlem başına değil
bar başına getiri toplamı üzerinde hipotez (hipotez değişir), (c)
güçsüz koşunun açıkça DEVELOPMENT/EXPLORATORY etiketiyle kabulü.

## 7. Dondurma durumu

- **MME ve μ_alt: UNRESOLVED (BENİMSENMEMİŞ).** Sayısal öneriler
  kaynaklı olarak sunuldu (§5) fakat uyuşmazlık (§6) nedeniyle
  operatör benimsemesi bekleniyor.
- Bu nedenle **resmi Protocol v1 dondurması TUTULDU**; bu belge TASLAK.
- **Keşif (rastgele-giriş) koşusu BAŞLATILMADI** (talimat §12).

## 8. PASS koşulları (koşu tasarımının benimsenmesi halinde)

Task 12 kapıları DEĞİŞMEDİ: LCB_net > 0 VE LCB_gross > maliyet üst
sınırı; DSR ≥ 0,95; PBO < 0,10 (CSCV); Romano-Wolf stepdown (aile=
varyant hipotezleri); etkin N ≥ 30. EK koşul: rastgele-giriş
benchmark'u §4 eşleştirme kontrolleriyle üretilmiş olmalı; üretilmemiş
benchmark ile karşılaştırma GEÇERSİZ.

Sonuç etiketi kuralı (değişmedi): point-in-time evren düzeltmesi
sonrası sonuçlar dahi keşif aşamasında DEVELOPMENT/EXPLORATORY;
PASS/GO veya bağımsız OOS başarı iddiası BU PROTOKOLDE YOK.

## 9. Keşif koşusu yeteneği değerlendirmesi (§12)

Mevcut ReplayEngine rastgele-girişi KOD DEĞİŞİKLİĞİ OLMADAN
KOŞAMAZ: girişler `BrainDecisionSource.fresh_candidates` üzerinden
beyin adaylarını tüketir; rastgele-giriş kaynağı yoktur. Teknik öneri
(UYGULANMADI):SimulationExecution'ın aday kaynağı, §4 eşleştirme
kontrolleriyle aynı barlarda rastgele aday üreten bir vekil kaynakla
değiştirilebilir (VariantOverride deseni; motor/çıkış/maliyet/risk
zinciri DEĞİŞMEZ). Yeni kod YAZILMADI — koşu, MME/μ_alt dondurulmadan
başlatılmayacak.

## 10. Değişiklik prosedürü

Benimseme sonrası bu belve append-only dondurulur (Task 12
protokolündeki gibi hash manifesto + sha256 + imza varsa). Eşikler
(30/7/5M, 410 warm-up, maliyetler) sonuçlar GÖRÜLDÜKTEN SONRA
DEĞİŞTİRİLEMEZ; değişiklik yalnız yeni amendment kimliğiyle.

---

# EK r2 — Talimat B §8: üç bileşenli MME türetimi (2026-12-06)

Yetki: operatör talimatı "DELİST VERİLERİ + RANDOM-ENTRY HARNESS +
MULTI-REGIME ARAŞTIRMA HAZIRLIĞI" §8. Bu ek, §5-§7'deki eski
tek-sayı önerilerini (0,323 / 0,5 / 1,0) **geçersiz kılmaz** —
onların yerine üç bileşenli türetimi kaynaklı olarak sunar.
Durum: **PROPOSED_NOT_ADOPTED — dondurma TUTULDU**.

## r2.1 Girdiler (tümü kanıt dosyalı)

| Girdi | Değer | Kaynak |
|---|---|---|
| Pilot σ_4h (sembol havuzu medyanı) | **2,463 %/bar** | pilot_variance (930 sembol: v2 517 + delist 413; pencere sonu 2026-12-05) |
| Pilot σ_daily (medyan) | 5,367 %/gün | aynı pilot |
| Varyans oranı VR6 (medyan) | 0,813 | aynı pilot (gün-içi negatif kümelenme) |
| C1 — benchmark maliyeti | **0,3023 %/işlem** | Görev C V0 ölçülmüş senaryo maliyet medyanı (yapısal alanlar; getiri OKUNMADI) |
| hold_bars (medyan) | 30 bar | Görev C V0 (yapısal) |
| trades/day | 0,0721 | Görev C V0 (yapısal; pencere 166,5 gün) |
| Funding |rate| P90 | 0,0346 %/8h | delist funding arşivi (653.184 gözlem) |
| σ_trade (türetilmiş) | 13,489 %/işlem | σ_4h × √30 |
| σ_daily,eq (türetilmiş) | 0,0276 %/gün | Little: √(eşzamanlı)×(notional/E0)×σ_daily |
| Otokorelasyon VIF (günlük) | 0,869 | pilot ρ₁..ρ₅ (hepsi küçük/negatif) |

## r2.2 Üç bileşenli MME (ÖNERİ — benimsenmedi)

- **C1** benchmark: 0,3023 %/işlem (rastgele-giriş bekleyişi = −maliyet;
  Görev 11.1 yön-çifti aynası mekanik sonucu)
- **C2** maliyet belirsizlik rezervi: 0,4887 %/işlem
  (slippage üst ek +0,12 = 2×(0,18/2−0,03); funding üst 0,5187 =
  (P90/2)×30 bar − taban 0,15)
- **C3** rejim/canlı bozulma güvenlik marjı: 0,7910 %/işlem (= C1+C2;
  ÖNERİ olarak %100 katkı — operatör onayı gerekir)
- **MME = μ_alt = 1,5821 %/işlem** (N'yi azaltmak için
  KÜÇÜLTÜLMEDİ — ekonomik anlam: piyasalanabilir en küçük avantaj)
- ALTERNATİF +%50 maliyet senaryosu: 0,1512 %/işlem (yalnız
  karşılaştırma için; nihai DEĞİL)
- Normalizasyon: risk birimi = işlem başına notional yüzdesi; günlük
  equity getirisi = 9,78×10⁻⁶ /gün (E0 = 3490 USDT)

## r2.3 Güç analizi (güncellenmiş uyuşmazlık)

α=0,05 tek taraf, güç 0,80: gerekli **N ≈ 449,5 işlem** (varyant
başına; σ_trade 13,489) / **≈ 4288,6 gün** (σ_daily,eq 0,0276, VIF
0,869). Mevcut pencere: varyant başına 10-16 işlem, 166,5 gün.
**Verdict: INSUFFICIENT_SAMPLE_SIZE** (§6'daki ~2 büyüklük mertebesi
uyuşmazlığı SÜRÜYOR; çözüm yolları değişmedi — operatör kararı).

## r2.4 Kalibrasyon kanıtı (Talimat B §7; tek-atış)

Test A (null FPR): hipotez-düzeyi FPR **0,0813** (hedef 0,05; tolerans
üst 0,085 — SINIRA YAKIN: küçük-n bootstrap LCB hafif
anti-konservatif; PASS koşulları yorumlanırken dikkate alınmalı),
aile FWER (Romano-Wolf) **0,0650**. Test B (güç): **0,880** ≥ 0,80.
Denklik/eşleştirme/determinizm nirengileri: 13/13 (ilk tek-atış
koşusunda 3 altyapı testi test-yardımcısı SQL hatasıyla düştü; hata
düzenirken YALNIZ o üçü yeniden koşuldu; Test A/B yeniden
koşulmadı). Loglar: `~/canary-realdata-20261205/logs/`.

## r2.5 Keşif koşusu yeteneği (güncelleme)

Rastgele-giriş koşumu ARTIK KOD HAZIR: `canary_research.random_entry`
(matched_pool/schedule/harness; ÜRETİM SimulationExecution zinciri
DEĞİŞMEDİ — yalnız aday kaynağı değiştirilir; commit 56058f3).
Monte Carlo koşum sayısı tohumla SABİT (5.000; RandomEntryConfig).
**Koşu YİNE BAŞLATILMADI** (§11/§12: MME/μ_alt benimsenmeden
performans keşfi YOK — kalibrasyon muafiyeti dışında).

## r2.6 Delist verisi (güncelleme)

`delisted_data_downloaded`: **true** — 413/413 sembol, 20.221 dosya
SHA256 VERIFIED (4h klines + 4h mark + funding; borsa-tarafı delikler
kayıtlı, UYDURMA YOK). SURVIVORSHIP etiketi değişmez; mark yeniden
denemesi: 2/5 kurtarıldı, 3 gerçek segment deliği (PARTIAL).
