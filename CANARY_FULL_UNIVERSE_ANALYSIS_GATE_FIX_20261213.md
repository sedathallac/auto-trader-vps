# CANARY P0-B — TAM EVRENDE ERKEN ELEMEYİ KALDIR VE ANALİZİ AYIR
## Kanıt Raporu — 2026-12-13

Dal: `fix/full-universe-analysis-gate-20261213` (b110fc3 üzerinden;
worktree `/home/reisfurkan/futures-canary-p0b`). **Push/merge/deploy YOK.**

---

## 0. NİHAİ KARARLAR

| Karar | Sonuç |
|---|---|
| `FULL_UNIVERSE_ANALYSIS` | **VERIFIED** |
| `EXECUTION_FILTER_SEPARATION` | **VERIFIED** |
| `DEPLOY_READY` | **YES** (operatör kapılarıyla; bu teslimde push/merge/deploy YAPILMADI) |
| `STRATEGY_NO_GO` | **KORUNUR** (bu düzeltme veri kapsamı düzeltmesidir; strateji kanıtı değildir) |

Gerekçe özeti: §5 — 520/520 sembol analiz edildi ve skorlandı (1040/1040
kayıt skorlu; 0 DATA_INSUFFICIENT); §6 — 12-12'de erken elenen 382
sembolün TAMAMI bugün skorlandı (764/764 skorlu kayıt; 369'u hâlâ
execution-engelli, 13'ü koşullar düzelerek eligible).

---

## 1. KAPSAM VE KORUMA

Operatör talimatı (P0-B, 2026-12-13) uyarınca:

- `features.py` (PID 80840) akademik araştırma süreci KESİLMEDİ; araştırma
  ağacındaki dosyalara ve `~/canary-academic-20261212/features.db`'ye
  DOKUNULMADI. Tüm çalışma ayrı worktree'de (`futures-canary-p0b`), ayrı
  dalda yapıldı.
- Üretim deploy/push/merge YAPILMADI. VPS'e DOKUNULMADI.
- `canary_live.py` DEĞİŞMEDİ (CANDIDATE kayıtlarını tüketen taraf);
  BrainDB şeması DEĞİŞMEDİ (brain_cycles sabit sütunlar; yeni funnel
  anahtarları JSON içinde; `execution_status` kayıt düzeyinde
  `record_json` içinde — şema-güvenli).
- Emir YOK; yalnız public (imzasız) market GET'leri.

## 2. KÖK NEDEN (12-12 kabul kapısının PARTIAL gerekçesi)

12-12 P0 düzeltmesi üst-iki kısıtını kaldırdı AMA likidite/spread/funding
kapıları hâlâ **strateji puanlamasından ÖNCE** çalışıyordu:

- `canary_brain.gate_market_data` Tek işlevde hem veri bütünlüğü hem
  likidite/spread kontrolü yapıyordu; `BrainRunner.run_cycle` bu kapıyı
  analiz evrenini belirlerken çağırıyordu → düşük likidite/geniş spread
  olan sembol **hiç skorlanmadan** elebilmekteydi.
- 12-12 gerçek veri artefaktı kanıtı (`/tmp/scanner_fulluniverse_demo.json`,
  v2): 520 sembolden 382'si `eligible=false` — neden sayıları
  BR_ILLIQUID_24H 369, BR_SPREAD_TOO_WIDE 82, SC_FUNDING_EXTREME 3
  (bir sembol birden fazla neden taşıyabilir; 382 sembolün tamamı
  kategori-3 erken çıkarma).

Bu, operatör kabul kapısının 3. kategorisinin (düşük likidite/yüksek
spread — analiz VE puanlama yapılmalı, yalnız işlem kapısında reddedilmeli)
ihlaliydi → `FULL_UNIVERSE_ANALYSIS: PARTIAL`.

## 3. DÜZELTME — ANALİZ / EXECUTION AYRIMI

### 3.1 `canary_brain.py`

- **`gate_market_data_integrity(symbol, *, ticker, book, premium, now_ms,
  max_age_ms)`** — YALNIZ veri bütünlüğü/tazelik (missing/parse/nonfinite/
  fiyat-geçersiz/zaman nedenleri). Sonucu `eligible` → analiz edilebilir.
- **`gate_execution_reasons(gate, *, min_quote_volume_24h, max_spread_pct)`**
  — SAF işlev; likidite (`BR_ILLIQUID_24H`) + spread (`BR_SPREAD_TOO_WIDE`)
  nedenlerini döndürür; bütünlük RED ise sessizce boş (o sembol zaten
  DATA_INSUFFICIENT). Strateji analizini ASLA engellemez.
- `gate_market_data(...)` — bileşim sarmalayıcı olarak korundu (eski
  çağıranlar/test/replay uyumluluğu; üretim analiz akışı kullanmaz).
- `BrainScanner.evaluate(..., execution_reasons=())`: execution nedenleri
  strateji kapılarından (veri → kalite → maliyet) **SONRA** `reasons`'a
  eklenir; skor her durumda hesaplanır ve kayda girer. Yeni
  `PredictionRecord.execution_status` alanı:
  `EXECUTION_ELIGIBLE` / `SCORED_EXECUTION_BLOCKED` (neden verilmediyse
  `None` — eski çağıranlar).
- Durum sabitleri: `EXECUTION_STATUS_ELIGIBLE/BLOCKED`,
  `DATA_STATUS_INSUFFICIENT`, `CONTRACT_STATUS_INELIGIBLE`.

### 3.2 `canary_scanner.py`

- `SCANNER_VERSION = "canary_scanner-v3-analysisgate-20261213"`,
  `ARTIFACT_SCHEMA_VERSION = 3`.
- `scan_universe` sembol başına: filtre eksikliği (`SC_FILTERS_MISSING`/
  `SC_FILTERS_INVALID`) ve likidite/spread/aşırı funding
  (`SC_FUNDING_EXTREME`) **execution nedeni**; yalnız bütünlük RED →
  `DATA_INSUFFICIENT`. Durum: `EXECUTION_ELIGIBLE` /
  `SCORED_EXECUTION_BLOCKED` / `DATA_INSUFFICIENT`.
- `rank_rows` artık `analysis=True` satırların TAMAMINI sıralar
  (execution engelliler DAHİL) — global sıralama kapsamı tam.
- `select_universe` sırası: exec-geçen → exec-engelli (ikisi rank
  sıralı) → DATA_INSUFFICIENT (sembol sıralı); satırlar neden
  listelerini (`data_reasons`, `execution_reasons`) taşır.
- `validate_artifact` v3: durum ⟺ bayrak ⟺ neden tutarlılık
  kuralları; bilinmeyen durum RED; **v2 artefakt RED** (eşzamanlı
  tarayıcı+beyin deploy sözleşmesi — eski şemayı yeni beyin tüketmez).
- Yeni sayımlar: `analysis_universe`, `execution_eligible_n`,
  `data_insufficient_n`, `scored_execution_blocked_n`,
  `ineligible_contract` (PERPETUAL/USDT/TRADING dışı fapi sözleşme).

### 3.3 `canary_brain_runner.py`

- `_universe()`: artefakttan `eligible_n` (EXECUTION_ELIGIBLE),
  `analysis_n` ve `artifact_exec_reasons` ({sembol: execution nedenleri})
  taşır.
- `run_cycle` yeni huni: evren → bütünlük kapısı (`analysis`) →
  kline replay TÜM analiz sembolleri → `history_warm` → skor → global
  sıralama → execution engeli (sıralamadan SONRA).
- Boyutlama yalnız execution-temiz sembollerde (engelli kayıt
  `sizing=None` — emir üretmeyecek kayıt için stop mesafesi hesaplanmaz);
  engelli kayıtlar skor + `execution_status` + nedenlerle
  `prediction_records`'a yazılır (gözlemlenebilirlik).
- Funnel yeni anahtarlar: `analysis_universe`, `execution_eligible`,
  `scored_execution_blocked`, `data_insufficient`,
  `execution_blocked_by_reason`; `liquid` anahtarı süreklilik için
  korundu (anlam: execution-geçen).
- `summary["liquid"]` bayat referansı `funnel["liquid"]` olarak
  düzeltildi (runtime NameError önlenmiş oldu).

### 3.4 Bilinçli DEĞİŞMEYENLER

- `canary_live.py`, CANDIDATE semantiği (tüm kapılar geçen kayıt),
  BrainDecisionSource, RiskManager, TF 15m+1h+4h oybirliği, stop
  korumaları, maks 2 pozisyon / 1 yeni giriş, canlı faz limitleri.
- Strateji eşikleri, puanlama mantığı, yön kuralları, maliyet modeli.
- `brain_replay.py` bileşik `gate_market_data` sarmalayıcısıyla uyumlu
  (replay araştırma sürümlenmesi ayrı iş).

## 4. TEST KANITLARI (§7 — yalnız 5 hedefli davranış + etkilenen paketler)

Yeni paket `tests/test_full_universe_analysis_gate_20261213.py` (11 test):

- **D1** düşük hacimli sembol strateji puanı ALIR: tarayıcıda
  `SCORED_EXECUTION_BLOCKED` + `analysis=True`; gerçek zincirde
  `signal_score=72.0` ÜRETİLİR, aday DEĞİL; nedensellik kanıtı — aynı
  sembol execution nedeni verilmediğinde CANDIDATE olur ve skor AYNIDIR
  (engel skora değil execution'a bağlı).
- **D2** geniş spread sembol global sıralamaya GİRER (6 kaydın tamamı;
  engelli kayıt kaybolmaz, skoru vardır).
- **D3** aşırı funding sembol puanlanır + execution'da engellenir
  (tarayıcı `SC_FUNDING_EXTREME` execution nedeni; zincirde skorlu+RED).
- **D4** eksik veri → `DATA_INSUFFICIENT` (bayat premiumIndex: analiz
  YOK, skor ÜRETİLMEZ); isınmamış sembol → `BR_INSUFFICIENT_HISTORY`,
  `signal_score=None`, `cycle_decision=NO_TRADE` (sahte sinyal YOK).
- **D5** TÜM uygun semboller global sıralamada (4 sembol × 2 yön = 8/8;
  engelliler dahil) + gerçek `run_cycle`: düşük hacimli sembol kayıt
  üretir, funnel'da `scored_execution_blocked=1` sayılır.
- **EK (gerçek-veri koşumunda bulundu)**: karar-anı anlık görüntüsü VE
  tarayıcı artefaktı aynı kategoriyi bildirirse kayıtta TEK satır
  (çift sayım YOK) — `TestExecutionReasonMergeNoDuplicate`.

Etkilenen paketler (kasıtlı davranış değişikliği nedeniyle güncellendi):

| Paket | Sonuç | Güncelleme |
|---|---|---|
| test_full_universe_analysis_gate_20261213 (YENİ) | 11/11 | — |
| test_scanner_20261211 | 52/52 | v3 sözleşme (durum/neden alanları, v2 RED) |
| test_full_universe_discovery_20261212 | 9/9 | `eligible`→`status` |
| test_stage8_brain_funnel_visibility_20261128 | 6/6 | BBB/CCC artık `execution_blocked_by_reason`; funnel sayıları v3 |
| test_scanner_observability_20261202 | 9/9 | `quality_computed/signal_scored/history_warm` 1→3 (BBB/CCC artık skorlanıyor) |
| test_blok29_runner, test_brain_replay_shadow, test_brain_serve_fix, test_canary_brain, test_canary_watchdog, test_costgate_5_1, test_exhaustion_volcap_gates, test_master_universe_e2e, test_point_in_time_liquidity, test_stage6_brain_db_integrity, test_stage_a_premium_freshness, test_stage_b_corr_alignment, test_universe_refresh | 235/235 | DEĞİŞİKLİK GEREKMEDİ |

**Birleşik: 314/314 geçti** (`python3 -m pytest` tek koşum, ~39 sn).
flake8 (`--select=F`) değiştirilen dosyalarda temiz (runner'da
kullanılmayan 2 içe aktarım kaldırıldı; `canary_brain.py:38 field` ve
`canary_brain_runner.py:53 LIVE_ELIGIBLE` F401'leri HEAD'de önceden
vardır — bilinçli olarak dokunulmadı).

## 5. GERÇEK VERİ KANITI — 9 KABUL SAYIMI (§5)

Kaynak: `~/canary-p0b-fulluniverse-20261213/` — taze koşum çifti
(tarayıcı ~05:2x UTC, ardından tek beyin döngüsü; kod = teslim edilen
son hâl, neden tekilleştirmesi dahil).

| # | Sayım | Tarayıcı | Beyin döngüsü | Kayıt |
|---|---|---|---|---|
| 1 | Exchange eligible universe (PERPETUAL+USDT+TRADING) | 520 | 520 | artefakt `universe_eligible` |
| 2 | Analysis universe (bütünlük geçen) | 520 | 520 | `analysis_universe` |
| 3 | Feature evaluated | — | 520 | funnel `history_warm`=`quality_computed_symbols` |
| 4 | Score generated | — | 520 sembol / 1040 kayıt | funnel `signal_scored_symbols`; DB: 1040/1040 kayıtta `signal_score` DOLU |
| 5 | Global ranking included | — | 1040 kayıt | funnel `records` (520 sembol × 2 yön) |
| 6 | DATA_INSUFFICIENT | 0 | 0 | `data_insufficient_n` / funnel `data_insufficient` |
| 7 | SCORED_EXECUTION_BLOCKED | 404 | 407 | `scored_execution_blocked_n` / funnel |
| 8 | EXECUTION_ELIGIBLE | 116 | 113 | `execution_eligible_n` / funnel |
| 9 | INELIGIBLE_CONTRACT (yalnız sayım) | 306 | — | `ineligible_contract` |

Ek kanıtlar:
- `contracts_trading_fapi=826`; kline çekimi 520/520, hata 0.
- Tarayıcı execution-neden dağılımı: BR_ILLIQUID_24H 392, BR_SPREAD_TOO_WIDE 102.
- Beyin dağılımı: BR_ILLIQUID_24H 392, BR_SPREAD_TOO_WIDE 15.
- Tarayıcı (116/404) ↔ beyin (113/407) farkı: beyin döngüsü taramadan
  dakikalar sonra KENDİ canlı anlık görüntüsüyle yeniden değerlendirir —
  koşum-anı piyasa oynaması (kasıtlı tasarım: karar-anı ölçümü geçerli).
- Kayıt düzeyi (DB): 1040/1040 kayıtta `signal_score` DOLU;
  `execution_status` dağılımı 814 `SCORED_EXECUTION_BLOCKED` +
  226 `EXECUTION_ELIGIBLE` (407/113 sembol × 2 yön).
- Artefakt bütünlük etiketi: `828340487e08e0cf…` (taze koşum).
- Döngü kararı `NO_TRADE` (aday 0): strateji kapıları (kalite/eşik)
  bugün aday üretmedi — kapsam düzeltmesinden BAĞIMSIZ, meşru sonuç.
- Demo ortamı sınırı (bilinçli): `canary_db` yokluğu → boyutlama
  fail-closed notları (`bütçe defteri okunamadı`); üretimde canary_db
  mevcuttur. Skorlama/sıralama/ayrım doğrulamasını etkilemez.

## 6. 382 SEMBOLÜN AKİBETİ (12-12 PARTIAL gerekçesinin kapanışı)

Yöntem: 12-12 v2 artefaktındaki (`/tmp/scanner_fulluniverse_demo.json`)
382 elenen sembol, 13-12 v3 koşusunun artefaktı + gerçek beyin DB'si
üzerinde sembol sembol izlendi (`fate_of_382.py` → `fate_of_382.json`).

**Sonuç — varsayım DEĞİL, gerçek kayıt sayıları:**

- 382/382 sembol bugünkü evrende (delist/kayıp YOK).
- 382/382 sembol beyin kaydı ÜRETTİ: **764 kayıt (382 × 2 yön)**.
- **764/764 kayıt skorlu** (`signal_score` dolu) — erken eleme KALDI.
- Bugünkü durumları: 369 `SCORED_EXECUTION_BLOCKED` (skorlandı, yalnız
  emir öncesi engelli), 13 `EXECUTION_ELIGIBLE` (koşullar düzeldi).

Eski neden → bugünkü durum geçiş matrisi (sembol, neden bazında):

| Eski neden (12-12) | → SCORED_EXECUTION_BLOCKED | → EXECUTION_ELIGIBLE |
|---|---|---|
| BR_ILLIQUID_24H (369 sembol) | 361 | 8 (likidite eşiği üstüne çıktı) |
| BR_SPREAD_TOO_WIDE (82 sembol) | 80 | 2 (spread daraldı) |
| SC_FUNDING_EXTREME (3 sembol) | 0 | 3 (funding normale döndü) |

Yorum: 13 sembolün eşik geçişi piyasa koşulu değişimidir (ölçüm-anı
farkı), kural hatası değil — aynı sembol dün engelli bugün serbest
olabildiği VE tersi de olabildiği için engel karar-anında, skordan
sonra değerlendirilir (tasarımın doğrulaması).

Ek düzeltme (bu koşum sırasında bulunup kapatıldı): ilk demo koşumunda
(v1 — `brain_cycle_demo_v1/`) karar-anı anlık görüntü nedenleri ile
tarayıcı artefakt nedenleri AYNI kategoride kayıtta İKİ kez
görünüyordu (karara etkisi YOK; neden sayımını şişiriyordu).
`run_cycle` birleştirmesi prefix-bazlı tekilleştirmeyle düzeltildi;
regresyon testi eklendi (11/11); nihai koşum kanıtı: BR_ILLIQUID_24H
kayıt sayısı 784 = 392 sembol × 2 yön (çift sayım YOK).

## 7. GÜVENLİK DURUŞU (§6 — değişmeyen)

- Likidite/spread/funding İŞLEM engelleri KALDI (yalnızca sırası
  skorlamadan sonraya taşındı): engelli kayıt CANDIDATE olamaz, emir
  üretemez; `canary_live` yalnız CANDIDATE tüketir.
- Maks 2 pozisyon, maks 1 yeni giriş/döngü, 15m+1h+4h oybirliği,
  stop-loss/tasfiye korumaları, canlı faz limitleri (2027-03-11 /
  40 işlem / 150 USDT), grant/HALT/monitor: DOKUNULMADI.
- `STRATEGY_NO_GO` korunur.

## 8. TESLİMATLAR

- Dal: `fix/full-universe-analysis-gate-20261213` (yerel; push YOK)
- Kanıt dizini: `~/canary-p0b-fulluniverse-20261213/`
  - `scanner_ranking_v3.json` (gerçek veri v3 artefaktı, tag 82834048…)
  - `brain_cycle_demo.py` + `brain_cycle_demo/` (DB + jsonl — nihai koşum)
  - `brain_cycle_summary.json`, `brain_cycle.log`, `scanner_v2.log`
  - `fate_of_382.py` + `fate_of_382.json` (12-12 kohortu sembol sembol)
  - `brain_cycle_demo_v1/`, `brain_cycle_summary_v1.json` (çift-neden
    bulgusunun ilk koşumu — düzeltme öncesi kanıt)
- Bu rapor: `CANARY_FULL_UNIVERSE_ANALYSIS_GATE_FIX_20261213.md`

## 9. OPERATÖR KAPILARI (deploy öncesi)

1. Bu raporun kabulü (`DEPLOY_READY` kararı).
2. Merge: `fix/full-universe-analysis-gate-20261213` → main (PR/CI/E14).
3. **Eşzamanlı tarayıcı+beyin deploy** — v3 artefakt şeması eski beyinle
   uyumsuz (v2 RED, fail-closed): tarayıcı VE beyin aynı sürümde
   yeniden başlatılmalı (resmî `deploy/deploy_canary_release.py`
   prosedürü bunu sağlar).
4. VPS deploy + monitor commit uyuşmazlığı kontrolü.
5. STRATEGY_NO_GO kalkmaz; canlı faz limitleri değişmez.
