# CANARY — AŞAMA (e): ADAY SEÇİMİ — SERT KAPILAR + DONDURULMUŞ SIRALAMA (BÖLÜM 3, 2026-12-11)

Operatör talimatı v2 §2/e: "aday seçimi: sert kapılar + mevcut dondurulmuş
sıralama". Bu aşamada **YENİ sıralama/icat YOK** — mevcut, testlenmiş
seçim zinciri bileşen bazında doğrulandı ve belgelendi. Durum:
**VERIFIED_LOCAL** (kod + mevcut test kanıtları; kod değişikliği gerekmedi).

## 1. On kalite bileşeni ↔ kod yolu eşlemesi

Görev Bölüm 3'ün on bileşeni (talimat metninden birebir): TF uyumu,
sinyal gücü, likidite/derinlik, spread/slippage, komisyon+funding, net
beklenen getiri, notional/kapasite, SL kurulabilirliği, sinyal tazeliği,
mükerrer elemesi.

| # | Bileşen | Kod yolu (sert kapı) | Kapanış biçimi |
|---|---|---|---|
| 1 | **TF uyumu** (LLL→LONG/SSS→SHORT, 2/3 kuralı YOK) | `canary_tf_gate.py` — `ok` YALNIZ `all(...)` tam-uyumla üretilir; REQUIRED modda jeton olmadan ENTRY fiziksel olarak çıkmaz (`_entry_submission_guard` §4.5; compare-and-delete atomik tüketim) | fail-closed |
| 2 | **Sinyal gücü** | `canary_quality.QualityModel.compute` — mom_t/trend/vol_reg/vol_conf bileşenli skor + eşik; K1 momentum tükenmesi (TRAIN P95), K2 volatilite tavanı | fail-closed (eksik pencere → None → RET) |
| 3 | **Likidite/derinlik** | `canary_brain.gate_market_data` — min_quote_volume_24h (24s hacim) kapısı | fail-closed |
| 4 | **Spread/slippage** | `gate_market_data` max_spread_pct + `roundtrip_cost_pct` slippage tabanı `max(SLIPPAGE_FLOOR_PCT, spread/2)` | fail-closed |
| 5 | **Komisyon+funding** (funding ZORUNLU P0 maliyet) | `roundtrip_cost_pct` = 2×taker + 2×slippage + `hold_bars × max(FUNDING_FLOOR_PER_BAR, |rate|)` — "funding her zaman MALİYET sayılır"; NaN/±inf → None (Aşama 5.1 CostGate) | fail-closed |
| 6 | **Net beklenen getiri** | `net_edge_pct` — S4 tekilleştirme (kalibrasyon gömülü maliyet + sembol-bazlı AŞAN kısmın tek düşüşü); `not (net > 0)` → BR_COSTS_EXCEED_EXPECTED_EDGE; getiri tabanı bilinmiyorsa net üretilmez | fail-closed |
| 7 | **Notional/kapasite** | `canary_brain_sizing.SizingBrain.size` — notional = risk/stop (türel, hedef değil), `MAX_POSITION_NOTIONAL` tavan, bracket bazlı kaldıraç kontrolü | fail-closed |
| 8 | **SL kurulabilirliği** | `canary_stop_risk.py` (stop_trigger_price/stop_applicable/sözleşme toleransı) + sizing↔koruma bağlantısı (Aşama 5.4: stop maliyetin altındaysa SR_STOP_BELOW_COSTS ret) + R3-P0 koruma sağlığı NİHAİ kapıda | fail-closed |
| 9 | **Sinyal tazeliği** | `fresh_candidates` (DEFAULT_MAX_AGE_MS=5s) + kapı yaş kanıtı `market_data_age_ms` (provenance — taşımayan kapı aday ÜRETEMEZ) + T0 kapısı | fail-closed |
| 10 | **Mükerrer elemesi** | `_brain_sig_consumed` (kalıcı tüketim; RETRYABLE ayrı) + decision_id (karar barı açışından türetilir) + TF jetonu compare-and-delete | idempotent |

**Ek görev gereklilikleri:**
- **Eksik veri sıfır kabul edilmez**: her bileşende None/eksik → RET
  (uydurulan değer YOK); sıralamada eksik metrikli aday SONA demote
  edilir ve DEMOTE kaydı yazılır (BRAIN_ORDER_DEMOTE) — sessiz öne çıkarma
  yok.
- **Max 2 pozisyon**: `OPERATIONAL_MAX_OPEN_POSITIONS = 2`
  (canary_live.py:261; test_operational_two_position_cap_20261202.py).
- **İki geçerli aday yoksa kalitesiz aday seçilmez**: aday YOKsa
  `cycle_decision` → NO_TRADE; sinyal İCAT EDİLMEZ.

## 2. Dondurulmuş sıralama (değiştirilmedi)

`_brain_candidate_order_key` (canary_live.py):
`(missing, −expected_net_return_pct, −signal_score, decision_id)` —
deterministik, karar-kimliği kırıcı bağlantı; sabit Top-N YOK, sınırı risk
kapısı (2 pozisyon) koyar. Bu sıralama v2 talimat gereği AYNEN korundu
("mevcut dondurulmuş sıralama").

## 3. Test kanıtları (mevcut suit; bu aşamada yeni kod YOK)

- Sıralama/demote: `tests/test_brain_candidate_ordering_20261202.py`
- Üçlü TF kapısı (tam uyum, jeton, bypass yasağı):
  `tests/test_tf_gate_token_security_20261210.py`,
  `test_tf_gate_integration_20261210.py`, `test_tf_provider_20261210.py`
- 2 pozisyon cap'i: `tests/test_operational_two_position_cap_20261202.py`
- Kimlik/idempotans: `tests/test_stage3_brain_identity_idempotency_20261128.py`
- Maliyet kapısı (CostGate NaN/inf): Aşama 5.1 testleri (tam suit)
- Beyin tazelik/fail-closed: `tests/test_brain_primary.py`
- SL kurulabilirliği/boyutlama: Aşama 5.3/5.4 testleri (tam suit)

Tam suit bu teslimatta tek koşumla doğrulandı (aşama (d) commit'i).

## 4. Bilinçli sınır

Aday seçim zinciri **edge KANITSIZ** durumda çalışır: kalibrasyon
beklentileri NEGATİF/net-edge çoğu sembolde ret üretir (Görev C OOS:
4/4 varyant LCB_BELOW_COST → STRATEGY_NO_GO). Zincir bu yüzden aday
ÜRETMEZ — bu doğru davranıştır: "iki geçerli aday yoksa kalitesiz aday
seçme" koşulu mekanik olarak sağlanıyor. Edge kanıtı aşama (f)/OOS
konusudur; burada YALNIZCA seçim mekanizması doğrulandı.
