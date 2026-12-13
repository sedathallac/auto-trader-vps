# CANARY — P0 DÜZELTMESİ: TAM BİNANCE FUTURES EVRENİ + ÇOK STRATEJİLİ COIN KEŞFİ VE KALİTE SIRALAMASI

**Tarih:** 2026-12-12
**Dal:** `fix/full-universe-discovery-20261212` (main @7328e74'ten)
**Commit:** `c483a27` (bu rapor: ayrı işleme)
**Duruş:** STRATEGY_NO_GO KORUNUR · VPS DEPLOY YOK (bu aşama) · GERÇEK EMİR YOK

---

## 1. ESKİ ÜST-İKİ KODUNUN KAYNAĞI (kök neden)

No-trade kök neden analizi (`~/canary-gates-20261211/CANARY_NO_TRADE_ROOT_CAUSE_20261212.md`)
tarayıcının üst-iki seçimini P0 olarak işaretledi. Kısıt **yalnız görünür
`select_top_two` fonksiyonunda değildi**; üç katmanda yaşşıyordu:

| # | Dosya | Eski kod | Etki |
|---|-------|----------|------|
| 1 | `canary_scanner.py` | `select_top_two(rank_rows(rows))` → en fazla 2 kayıt | qv-azalan dondurulmuş sıralama mekanik olarak BTC+ETH seçiyordu |
| 2 | `canary_scanner.py` | `ARTIFACT_SCHEMA_VERSION = 1`, artefakt alanı `selected`, `validate_artifact` ≤2 üst sınırı | Artefakt sözleşmesi üst-ikiyi KALICI kılıyordu |
| 3 | `canary_brain_runner.py` `_universe()` | `art["selected"]` tüketimi | Beyin yalnız 2 sembol görüyordu → 0 aday (BTC/ETH kalite/vol RED) |

Canlı zincirin geri kalanında (adapter, sıralama, TF kapısı, risk kapıları)
sembol/aday sınırı YOKTU — darboğaz yalnız tarayıcı artefaktı + beyin
tüketimiydi. Cycle 89 kırılmasından (2026-12-11 12:01Z) itibaren evren
519→2 kırpılmış, cycles 89-94'ün hepsi candidates=0 olmuştu.

## 2. DEĞİŞEN AKIŞ VE DOSYALAR

```
canary_scanner.py   (15dk timer)          canary_brain_runner.py (4h bar)      canary_live.py (değişmedi)
exchangeInfo ─┐                            artefakt yükle (v2, fail-closed)
ticker/24hr ──┼─ scan_universe → kapılar    → TAM EVREN (520 sembol)            BRAIN_DB → BrainDecisionSource
bookTicker ───┘   ↓                         → beyin kapıları (tazelik/          → TÜM CANDIDATE kayıtları
premiumIndex     select_universe              likidite/spread) — yeniden         → _brain_candidate_order_key
                 (SINIR YOK)                  → kline replay + skor (138×2)       (dondurulmuş, değişmedi)
                 → artefakt v2               → global sıralama (§4)             → TF 15m+1h+4h konsensüs
                   "universe": 520 kayıt     → prediction_records (276)         → RiskManager/hesap kapısı
                   (elenenler nedenli)       → brain_cycles funnel              → emir (bütçe 1/döngü)
```

**`canary_scanner.py`** — `SCANNER_VERSION = "canary_scanner-v2-fulluniverse-20261212"`,
`ARTIFACT_SCHEMA_VERSION = 2`:
- `select_top_two` KALDIRILDI → `select_universe(rows)`: sayı sınırı YOK;
  eligible kayıtlar dondurulmuş `rank_rows` sırasıyla önde, ELENEN kayıtlar
  sembol sırasıyla arkada ve **neden listesiyle** (sessiz eleme YOK).
- `build_artifact(universe, ...)`: `selected` → `universe` alanı.
- `validate_artifact` v2: rank==i+1, sembol tekliği, `eligible` bool zorunlu;
  **eligible+neden çelişkisi RED**, **elenen+nedensiz RED**; sayı üst sınırı YOK.
  v1 (`selected` alanlı) artefakt RED — fail-closed (iki servis birlikte deploy).
- `run_scan`/`main --verify` çıktıları tam evreni raporlar.
- `rank_rows` docstring: sıralama yalnız işleniş/görüntüleme sırası — hiçbir
  sembol bu sıralamayla ELENMEZ.

**`canary_brain_runner.py`**:
- `_universe()`: artefakt v2'nin TAM evrenini alır (`universe_n`, `eligible_n`,
  tag, stats → `scanner_ok` bilgisi) ∪ tutulan pozisyon sembolleri. RED/bayat/
  v1 → boş evren, fail-closed.
- `run_cycle`: 520 sembolün TAMAMI beyin kapılarından (veri→kalite→maliyet)
  geçer; likit sembollerin TAMAMI kline replay + skorlamaya girer.
- **YENİ §4**: `global_ranking(records)` + `global_ranking_top(records, 20)` —
  `canary_live._brain_candidate_order_key`'in dondurulmuş mantığını AYNEN
  yansıtır: `(missing, −expected_net_return_pct, −signal_score, sembol, yön)`.
  Yeni ağırlık/eşik icat EDİLMEDİ. Funnel'a `strategy_engines`,
  `global_ranking_n`, `global_ranking_top20` (rank/sembol/yön/skor/net/karar/
  neden) eklenir. **Top-20 yalnız GÖRÜNTÜLEME — aday sayısı sınırı YOK.**

**`canary_live.py`** — DEĞİŞMEDİ (denetlendi): adapter TÜM CANDIDATE kayıtlarını
okur; `_brain_candidate_order_key` dondurulmuş; TF ön filtresi her sıralı adayı
değerlendirir; `MAX_NEW_ENTRIES_PER_CYCLE=1` ve `OPERATIONAL_MAX_OPEN_POSITIONS=2`
korunur (§5).

## 3. MEVCUT STRATEJİ ENVANTERİ (§3 — yeni strateji YOK)

Canlı yığında tek sinyal motoru vardır ve **her coin her iki yönüyle** bu
motorla değerlendirilir:

- **`CANARY_BRAIN_v1.1:H1_TSMOM_4H_L180+BLOK32_QUALITY+CostGate+EXH_VOLCAP`**
  (funnel `strategy_engines` alanında kayda geçer) — 4h TSMOM sinyal +
  BLOK32 kalite skoru + maliyet kapısı + volatilite tavanı + momentum
  tükenmesi. Parametreler/eşikler DEĞİŞMEDİ (kalite 66.0/66.5, vol tavanı
  1.8014, mom_t 2.0642).
- Araştırma/legacy motorlar (canary_intelligence, brain_replay, H1 yerel
  motor) canlı karar akışına bağlı DEĞİLDİR — bilinçli envanter notu; bu
  düzeltme kapsamı dışında (yeni strateji eklemek talimatça YASAK).
- OI (openInterest) canlı beyin yolunda kullanılmaz (önceki taramalarla uyumlu).

Coin başına çıktılar zaten `prediction_records`'ta mevcuttur (sembol, yön,
signal_score, kalite eşiği/geçişi, rejim, momentum/mom_t, sigma, vol_reg,
spread/qv/funding, maliyetler, net beklenti, stop mesafesi, ret nedenleri,
veri tazeliği `market_data_age_ms`).

## 4. GERÇEK VERİ KANITI (2026-12-12, public GET, emir YOK, VPS DIŞI)

**Tarama** (yerel koşu, `canary_scanner` — 4 toplu public GET, ağırlık 48):

| Ölçüm | Değer |
|---|---|
| contracts_trading_fapi (PERPETUAL/USDT/TRADING öncesi) | 826 |
| **Dinamik evren (artefakt `universe`)** | **520** |
| Kapı-geçen (eligible) | 138 |
| Elenen (nedenli, kayıtlı) | 382 |
| BTC/ETH dışı eligible | 136 (SOL, ZEC, AT, EVAA, RIVER, XRP, HYPE, ...) |
| Üst-5 (qv↓) | BTCUSDT, ETHUSDT, SOLUSDT, ZECUSDT, ATUSDT |

**Beyin döngüsü** (yerel, `run_cycle` — ağırlık ~323/400dk, Era A emsali
içinde; emir ÜRETMEZ):

| Ölçüm | Değer |
|---|---|
| universe_eligible / market_data_covered | 520 / 520 (kapsam TAM) |
| liquid → history_warm → scored | 138 → 138 → 138 (eski: 2) |
| Kayıt (sembol×yön) | 276 |
| **global_ranking_n** | **276** (tam kapsam) |
| **CANDIDATE** | **2 SHORT** (eski: 0) |
| Ret dağılımı | QUALITY 272, VOL_TOO_HIGH 78, COSTS 57, MOMENTUM_EXHAUSTED 6 |

**BTC/ETH DIŞI adaylar (skor + net + gerekçe):**

| Sembol | Yön | signal_score | net % | maliyet % | rejim | stop % |
|---|---|---|---|---|---|---|
| TIAUSDT | SHORT | **70.65** | +0.989 | 0.971 | LOW_VOL_DOWN_TREND | 4.91 |
| AVAXUSDT | SHORT | **66.52** | +0.989 | 0.971 | HIGH_VOL_DOWN_TREND | 3.73 |

Üst-iki sözleşmesi varken bu adaylar **hiç üretilmiyordu** (evren=BTC+ETH,
ikisi de RED). Düzeltmeyle TF/risk kapılarına ulaştılar.

**Global sıralama top-20 örneği (ilk 8):**
1. SENTUSDT LONG 64.25 (RED: 64.2<66.5) · 2. EDENUSDT LONG 57.63 ·
3. ELSAUSDT LONG 52.26 · 4. ATUSDT LONG 40.91 · 5. SHELLUSDT LONG 40.84 ·
6. SKYAIUSDT LONG 33.41 · 7. ACTUSDT LONG 31.10 · 8. TIAUSDT LONG 26.91
(momentum_opposite) — sıralama (−net, −skor) dondurulmuş anahtarıyla;
TIAUSDT/AVAXUSDT SHORT adayları CANDIDATE olarak kayda geçti.

**Adayların TF/risk kapılarına ulaşması (§7-3):** `BrainDecisionSource`
TÜM CANDIDATE kayıtlarını döndürür (sayı sınırı YOK — kanıt testi 5/5);
`canary_live._brain_tick` `candidates_seen==N` ile tamamını dondurulmuş
sırayla değerlendirir; sınırı yalnız `MAX_NEW_ENTRIES_PER_CYCLE=1` (döngü
başı yeni giriş bütçesi) ve risk kapıları koyar (§5 korunur).

## 5. KORUNAN GÜVENLİK KAPILARI (§5 — hepsi DEĞİŞMEDİ)

15m+1h+4h TF konsensüsü (REQUIRED + fail-closed), kalite eşikleri, funding/
maliyet/spread/slippage/likidite kapıları, RiskManager + hesap riski kapısı,
stop-loss/boyutlama/likidasyon güvenliği, döngü başına 1 yeni giriş, maks 2
eşzamanlı pozisyon, canlı faz limitleri (40 işlem / 150 USDT / 2027-03-11),
grant/PID/TTL/HALT/monitor fail-closed, brainsig dedup, artefakt
integrity_tag + bayatlık fail-closed. Hiçbir filtre gevşetilmedi; hiçbir
eşik/parametre değiştirilmedi; sinyal üretilmedi; STRATEGY_NO_GO korunur.

## 6. TEST SONUÇLARI (yalnız hedefli — §7)

| Paket | Sonuç |
|---|---|
| `tests/test_full_universe_discovery_20261212.py` (YENİ — 3 kanıt) | 9/9 geçti |
| `tests/test_scanner_20261211.py` (v2 sözleşmeye güncellendi) | 48/48 geçti |
| Brain runner/primary/e2e/observability/funnel regresyonları | 63/63 geçti |
| Kalan brain-runner regresyon paketleri | 102/102 geçti |
| **Toplam** | **222/222, 0 başarısız** |

Yeni kanıt testleri: (1) tam evren artefaktı + beyin 520 sembolün tamamını
alır; (2) BTC/ETH dışı semboller GERÇEK zincirle (gate→sizing→evaluate) skor
üretir + global sıralama tam kapsam + canary_live sıralama anahtarıyla
işleniş tutarlılığı; (3) adapter aday sayısı sınırlamaz + `_brain_tick`
tamamını işler. Hiçbir mevcut test gevşetilmedi/silinmedi; üst-iki
sözleşmesini doğrulayan testler v2 tam-evren sözleşmesiyle YENİDEN YAZILDI
(sözleşme değişti — davranış kasıtlı). flake8: yeni/güncellenen dosyalarda
0 yeni bulgu (runner'ın 6 önceden-var bulgusu ratchet taban çizgisinde).

## 7. DEĞİŞEN DOSYALAR + COMMIT

- **Commit:** `c483a27` — `fix/full-universe-discovery-20261212`
- `canary_scanner.py` (v2 tam evren artefaktı)
- `canary_brain_runner.py` (tam evren tüketimi + global sıralama)
- `tests/test_scanner_20261211.py` (v2 sözleşme)
- `tests/test_full_universe_discovery_20261212.py` (YENİ — 3 kanıt)

## 8. SONUÇ ÖLÇÜTÜ

`universe_eligible=520` yalnız BAŞLANGIÇtir; nihai ölçüt karşılandı:
**520 sembolün tamamı kapılandı → 138'i likit+warm+skorlandı → 276 kayıt
sıralandı (global_ranking_n=276) → 2 aday TF/risk kapılarına üst-iki bloğu
OLMADAK ulaştı.** Deploy operatör kararıdır (bu aşamada VPS dokunulmadı).

## 9. OPERATÖRE AÇIK KAPILAR

1. **Deploy kararı:** dal push + VPS bundle geçişi (scanner timer + brain
   drop-in aynı anda — v1 artefakt RED olduğu için geçiş senkron olmalı).
2. **STRATEGY_NO_GO:** düzeltme keşif kısıtını kaldırır; strateji edge
   değerlendirmesi ayrı konu — etiket korundu.
3. Demo kanıtları: `/tmp/fulluniverse-brain-demo/` (brain.db + loglar) ve
   `/tmp/scanner_fulluniverse_demo.json` (artefakt, tag 424e60f3c8ce) —
   yerel, geçici; kalıcı kopya için operatör talimatı beklenir.
