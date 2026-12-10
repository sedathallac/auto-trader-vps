# CANARY AŞAMA 6 — TAM EVREN / KALİTE SEÇİMİ CHECKPOINT (2026-12-10)

Etiketler: **VERIFIED** (kod+test kanıtlı) / **PARTIAL** / **INSUFFICIENT** /
**NOT IMPLEMENTED**. Tüm çalışma YEREL: VPS/canlı hesap/emir/DB'ye DOKUNULMADI;
push/merge/deploy YAPILMADI. Branch: `audit/full-15m-1h-4h-20261209`.

---

## 0. Özet

Talimat §5 (tam evren taraması → kalite puanlama → en iyi coin seçimi)
mevcut sistem parçaları + bu aşamada eklenen iki sözleşmeyle kapatıldı:

1. **Dinamik evren keşfi** (§5.1) — VERIFIED (önceden var; BLOK32)
2. **Hard-filter → puanlama sırası** (§5.2) — VERIFIED (önceden var +
   yeni TF ön filtresi)
3. **Kalite skoru** (§5.3) — VERIFIED (beynin kendi doğrulanmış
   metrikleri; ağırlık İCAT EDİLMEDİ)
4. **En iyi aday seçimi** (§5.4) — VERIFIED (YENİ: döngü başına 1 yeni
   giriş bütçesi + RET/BLOKE bütçe tüketmez)
5. **Karar/audit kaydı** (§5.5) — VERIFIED (tick alanları +
   tf_gate audit; KISMİ: sıralama konumu dizi sırasıyla örtük)
6. **Zorunlu testler** (§5.6) — VERIFIED (8 yeni test + mevcut suitler)

Yeni davranış değişikliği (bilinçli, talimat §5.4 ile zorunlu):
**15m karar döngüsü başına en fazla 1 yeni coin ENTRY.** Eski "aynı
döngüde birden çok geçerli aday dolar" sözleşmesi değişti — ikinci ve
sonraki adaylar `CYCLE_ENTRY_BUDGET_SPENT` ile SONRAKİ döngüye
ertelenir (atılmaz; brainsig yazılmaz → retryable).

---

## 1. Dinamik evren keşfi (§5.1) — VERIFIED (önceden var)

Sabit 8-coin whitelist YOK. `BrainRunner._universe` her döngüde
`/fapi/v1/exchangeInfo` çekip `contract_discovery.discover_contracts`
ile işlem yapılabilir USDⓈ-M perpetual'ları dinamik belirler
(PERPETUAL + USDT quote/margin + TRADING); `eligible_symbols` yalnız
canlı-yasal sözleşmeleri döndürür.

- Delist/suspend/trading-kapalı/yanlış contract-type → keşifte ELENİR
  (`test_blok32_contract_discovery.py`: not_trading, quarterly, USDC
  quote, inverse, tradfi, index/premarket, eksik alan fail-closed —
  20+ test)
- Yeni listelenen sembol keşfi + legacy fallback YOK
  (`test_master_universe_e2e.py::test_newusdt_eligible_and_exclusions_rejected`,
  `test_empty_universe_is_empty_no_legacy_fallback`)
- Veri ısınma politikası: `engine.warm(s)` — warm olmayan sembol
  `BR_INSUFFICIENT_HISTORY` ile ret, aday OLMAZ
  (`test_canary_brain_runner.py`)
- Evren DIŞI açık pozisyonun risk yönetimi kesintisiz sürer
  (`test_master_universe_e2e.py::TestDynamicUniversePosition` — mark
  güncellenir, drift bayrağı konur)
- Tarihsel delist evreni (backtest/OOS survivorship): araştırma
  tarafında point-in-time evren + delist 413/413 VERIFIED (Görev 13 /
  Talimat B, 2026-12-06; bu repoda `research_intelligence/`)

Bu aşamada YENİ kod YOK (yeniden doğrulama + test koşumu).

## 2. Hard filter → puanlama sırası (§5.2) — VERIFIED

Aday işleniş zinciri (sıra sabit):

1. Sözleşme/işlem yapılabilirlik — keşifte (yukarıda)
2. 15m/1h/4h veri kalite+tazelik — `TfEvidenceProvider.validate_kline_series`
   (gap/stale/kapanmamış mum/ileriye bakma; Aşama 5)
3. **Üç yönün aynı döngüde aynı olması — YENİ ÖN FİLTRE** (aşağıda §4)
4. TF başına minimum kalite eşiği — `TFG_QUALITY_BELOW_MIN`
   (`test_tf_gate_signals_20261210.py::test_kalite_tabani_ret`);
   ortalama puan zayıf TF'yi ÖRTMEZ (üç TF ayrı değerlendirilir)
5. İndikatör/strateji kapıları — beyin motoru (donmuş TSMOM ailesi)
6. Likidite/spread/slippage/fee/funding + CostGate — beyin tarama
   katmanı + `CostGate` (mevcut; `test_brain_primary.py` ret nedenleri)
7. Risk motoru ve pozisyon kapasitesi — `try_entry` (cap 2, notional,
   boyut doğrulama; mevcut)
8. Puan sıralaması YALNIZ hard gate'leri geçenler arasında —
   `_brain_candidate_order_key` (Görev 2026-12-02: eksik metrik →
   demote + kayıt; expected_net ↓, signal_score ↓, decision_id ↑)

**Yön uyuşmazlığı olan coin puanı ne olursa olsun elenir**: ön filtre
sıralamadan SONRA ama emir zincirinden ÖNCE çalışır — uyumsuz aday
`evaluated` listesine (yürütme sıralamasına) HİÇ girmez, `tf_prefiltered`
kaydına düşer. `test_05b_puan_yuksekligi_yonu_kurtaramaz` (kapı) +
`test_s6_4_tf_prefilter_blocks_nonconsensus` (uç-uca) kanıtlar.

## 3. Kalite skoru (§5.3) — VERIFIED (uydurma YOK)

Sıralama ölçütleri beynin KENDİ doğrulanmış çıktı alanlarıdır
(`expected_net_return_pct`, `signal_score`) — yeni ağırlık/normalizasyon
İCAT EDİLMEDİ (talimat: "mevcut doğrulanmış sistemden alınmalı"). Her
adayın kanıt paketi zaten toplanıyor: 15m/1h/4h yön+kalite (tf_gate
audit), trend/momentum (`momentum`, `mom_t`, `sigma_bar`), stop mesafesi,
likidite/spread (`quote_volume_24d`, `spread_pct`), slippage/fee/funding
tahminleri, CostGate sonucu, kalibrasyon durumu — hepsi
`prediction_records` + BRAIN_DECISION kaydında.

## 4. En yüksek puanlı aday seçimi (§5.4) — VERIFIED (YENİ kod)

`canary_live.py` `_brain_tick` (bu aşamanın değişikliği):

- **`MAX_NEW_ENTRIES_PER_CYCLE = 1`** — 15m karar döngüsü başına en
  fazla 1 yeni coin ENTRY zincirine gönderilir
- Bütçeyi YALNIZ gönderime ulaşan aday tüketir: `FILLED` /
  `entry status …` (SUBMITTED/PARTIAL) / `ENTRY_UNKNOWN`
- **RED/BLOKE aday bütçe TÜKETMEZ** — en iyi YÜRÜTÜLEBİLİR aday seçilir:
  en iyi aday risk/sizing/CostGate'de elenirse sıradaki geçerli aday
  AYNI döngüde değerlendirilir (talimat §5.4: "yalnız önceden tanımlı
  sıralama politikası izin veriyorsa sıradaki geçerli adayı değerlendir")
- `ENTRY_UNKNOWN` bütçeyi TÜKETİR (emir borsada OLABİLİR — mükerrer
  giriş riski fiziksel olarak engellenir)
- Bütçe bitince kalan adaylar `CYCLE_ENTRY_BUDGET_SPENT` ile
  ertelenir: brainsig YAZILMAZ → kalıcı ret değil, sonraki döngüde
  yeni kanıtla yeniden değerlendirilir
- Hiç geçerli aday yoksa işlem yok (fail-closed, mevcut)
- Eşit skor → deterministik tie-break: `decision_id` artan
  (`test_full_tie_decision_id_ascending`) — rastgelelik YOK
- **TF ön filtresi (REQUIRED modda)**: sıralı adaylar döngü kesitinde
  `_tf_gate_verdict` ile değerlendirilir; geçmeyen aday emir zincirine
  ALINMAZ (`tf_prefiltered` kaydı; kanıt sağlayıcı (symbol, cycle)
  önbelleğinden — try_entry AYNI kanıtla yeniden değerlendirir, TOCTOU
  yok). OFF modda (yalnız test fabrikası) ön filtre çalışmaz
- Açık pozisyonların risk/SL/exit yönetimi taramadan etkilenmez
  (`risk_tick` ayrı döngü; `_brain_tick` yalnız giriş zinciri)
- **Operatör cap'i DEĞİŞMEDİ: `OPERATIONAL_MAX_OPEN_POSITIONS = 2`**
  (pin'li: `test_s6_7_operational_constants_pinned`; üçüncü pozisyon
  `OPERATIONAL_POSITION_CAP` ile BLOCKED: `test_s6_6`)

## 5. Karar/audit kaydı (§5.5) — VERIFIED (bir alan KISMİ)

Her BRAIN_TICK kaydı: `brain_cycle_id`, aday `decision_id`,
`tf_prefiltered` (sembol+yön+ret nedenleri), `entry_budget`,
`entry_spent_by`, `evaluated` (sonuç+blocker'lar; **dizi sırası =
kalite sıralaması**). Her ENTRY denemesi: `tf_gate.audit` (üç TF kapanmış
bar ts'leri, yönler, kalite skorları, stale/gap/integrity, konsensüs
sonucu), CostGate/sizing sonuçları, final gate blocker'ları, kaynak
beyin döngüsü (`cycle_id`, `brain_ts`, `model_version`).

KISMİ: "sıralama pozisyonu" ayrı sayı alanı YOK — `evaluated` dizisinin
sırası kodlar (belgeleme bu checkpoint'te). Secret/imza/kişisel veri
YAZILMAZ; ham kline dizileri karara GÖMÜLMEZ (yalnız özet kanıt).

## 6. Zorunlu testler (§5.6) → kapsam matrisi

| Talimat zorunlu testi | Kanıt |
|---|---|
| tam evren dinamik keşif; yeni/kapalı/delist | `test_blok32_contract_discovery.py` (20+), `test_master_universe_e2e.py` (keşif+fallback-yok) — VERIFIED |
| 15m/1h/4h verisi eksik sembol elenir | `TFG_MISSING_TF` (`test_tf_gate_signals_20261210.py::test_09`), `test_tf_provider_20261210.py` (seri 8 test) — VERIFIED |
| 3 TF uyumsuz sembol sıralamaya girmez | `test_s6_4` (uç-uca: evaluated'da YOK, POST yok) + `test_03/04/05` (kapı) — VERIFIED |
| üçlü LONG ve üçlü SHORT ayrı ayrı | `test_01_lll_long_aday`, `test_02_sss_short_aday` + entegrasyon (Aşama 5) — VERIFIED |
| en yüksek geçerli skor seçilir | `test_01_alphabetical_priority_ends` (ordering) + `test_s6_2` (RED'de sıradaki dolar) — VERIFIED |
| puanı yüksek ama CostGate/risk başarısız elenir | `test_s6_2` (sizing BLOCKED→ZZZ dolar; bütçe tükenmez) + `test_brain_primary.py::test_brain_rejection_reasons_visible` / `test_brain_sizing_not_ok_blocks` — VERIFIED |
| skor eşitliği deterministik | `test_full_tie_decision_id_ascending` — VERIFIED |
| aynı cycle'da birden fazla yeni ENTRY yok | `test_s6_1`, `test_s6_3` (UNKNOWN dahil) — VERIFIED |
| açık pozisyon sınırı 2 | `test_s6_6`, `test_s6_7` — VERIFIED |
| snapshot farkı/gap/stale/kapanmamış mum ret | `test_tf_gate_signals_20261210.py::test_10/11/12/12b`, provider seri testleri — VERIFIED |
| aynı cycle restart/idempotency mükerrer yok | `test_03_idempotency_preserved`, `test_duplicate_decision_id_no_second_order`, `test_stage3_brain_identity_idempotency_20261128.py` — VERIFIED |

Yeni dosya: `tests/test_stage6_universe_selection_20261210.py`
(8 test: S6-1/2/3/4/5/6/7). Güncellenen mevcut testler (yeni sözleşme):
`test_brain_candidate_ordering_20261202.py` (erteleme semantiği),
`test_brain_primary.py::test_duplicate_decision_id_no_second_order`
(tek adaylı izolasyon — iki adaylı db'de ertelenen ikinci aday 2. tıkta
dedup yerine risk kapısına düştüğü için; etkileşim Stage 6 suitinde
kapsanır).

## 7. Bilinçli değişiklikler / risk notları

1. **İşlem hızı düştü** (döngü başına 1 giriş): cap 2'ye dolma en hızlı
   2 döngüde. Talimatın açık zorunluluğu; operatör isterse
   `MAX_NEW_ENTRIES_PER_CYCLE` sabiti tek noktadan değiştirilebilir
   (pin'li test bilinçli değişiklikte güncellenmelidir).
2. Ertelenen aday sonraki döngüde YENİ kanıtla değerlendirilir — kanıt
   değiştiyse (ör. TF yönü döndü) aynı decision_id GİRMEZ (yeni karar
   yeni barda yeni kimliktir); kanıt aynıysa ve aday hâlâ geçerliyse
   dolar. Erteleme ≠ kalıcı ret.
3. tf_prefiltered yalnız REQUIRED modda çalışır; üretim kurulumu
   REQUIRED'dır (Aşama 5). Sağlayıcı YOK → kapı zaten fail-closed.

## 8. Değişiklik listesi

- `canary_live.py` — `MAX_NEW_ENTRIES_PER_CYCLE` sabiti; `_brain_tick`
  TF ön filtresi + döngü giriş bütçesi + tick alanları
  (`tf_prefiltered`, `entry_budget`, `entry_spent_by`)
- `tests/test_stage6_universe_selection_20261210.py` — YENİ (8 test)
- `tests/test_brain_candidate_ordering_20261202.py` — yeni sözleşmeye
  güncellendi (4 test)
- `tests/test_brain_primary.py` — duplicate-decision testi tek adaylı
  izolasyona alındı
- Bu rapor

Tam paket sonucu: bölüm 9'da (Stage 9 matrisi) birleştirilecek; ara
koşum: beyin+TF suitleri 113 passed. Push/merge/deploy YOK.
