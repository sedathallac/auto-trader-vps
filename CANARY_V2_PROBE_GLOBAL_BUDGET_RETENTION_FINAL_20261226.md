# CANARY V2 — PROBE GLOBAL BUDGET AND RETENTION FINAL CHECK (2026-12-26)

**Calisma alani:** `~/canary-v2-remediation-20261226-worktree`, branch
`fix/canary-v2-remediation-20261226`, base `6ad53ba`. FakeExchange + izole
SQLite; gercek Binance API / uretim DB / canli emir YOK.

## 1. Global (paylasilan IP) userTrades agirlik butcesi

**Onceki durum:** Agirlik penceresi `live_state` (`entry_comm_probe_weights_60s`)
key'inde tutuluyordu; okuma-yazma atomik degildi (ayri process'ler ayni
pencereyi yarisla ezer / her process kendi kopyasini gorur). Per-process
limit global IP limitiyle ayni DEGILDI.

**Kanit (per-process vs global):** iki worker ayni DB dosyasinda farkli
`RiskManager`/`LiveCanary` ornekleriyle calisti; eski `live_state` yaklasimi
iki worker'in toplamini 60s butcesinin uzerine cikarabiliyordu (test_1
eski halde 8 cagri -> butce 10 weight=2 cagri).

**Tasarim:** DB tabanli ortak quota `entry_comm_probe_ip_budget` tablosu
(`ts_ms, weight, owner, purpose`) + `probe_ip_reserve` (`BEGIN IMMEDIATE`):
tum worker'lar ayni 60s penceresini paylasir; reserve atomiktir -> toplam
agirlik `ENTRY_COMM_PROBE_WEIGHT_BUDGET_60S=60`'i **asamaz**. Kayitlar
pencere disi kalinca temizlenir (DELETE ts<=now-60s).

- `canary_risk.py`: `probe_ip_reserve`, `probe_ip_budget_state`,
  `probe_ip_note_used_weight`, `probe_ip_used_weight_header`,
  `probe_ip_reset` + `entry_comm_probe_ip_budget/meta` tablolari.
- `canary_live.py`: probe local window yerine `rm.probe_ip_reserve` kullanir.
- **Karar:** VERIFIED_FIXED / VERIFIED_TESTED

## 2. Uc takvim ayi erisim siniri

**Onceki durum:** sabit `90*86400*1000` (90 gun). Binance USD-M
`GET /fapi/v1/userTrades` = son **3 takvim ayi**; ay uzunluklari 28-31 gun
oldugu icin 3 ay 89-92 gundur -> 90 gun sabiti 3 ay icindeki bir fill'i
yanlis erken UNRECONCILABLE sayabiliyordu.

**Duzeltme:** `_three_calendar_months_back_ms(now_ms)` (datetime +
calendar.monthrange; ay sonu clamping) + `_entry_comm_history_cutoff`
bunu kullanir. Sinir `fill_ts >= cutoff` -> reconcile edilir; `< cutoff`
-> UNRECONCILABLE.

- **Testler:** `test_6_three_calendar_months_month_lengths` (2026-05-31 ->
  2026-02-28, 2026-03-31 -> 2025-12-31, 2026-01-31 -> 2025-10-31,
  2026-06-15 -> 2026-03-15), `test_7_calendar_cutoff_no_early_unreconcilable`
  (92 gunluk ay araligi 90 gun sabitiyle sinirda; takvim ayiyla dogru).
- **Karar:** VERIFIED_FIXED / VERIFIED_TESTED

## 3. Test komutlari, overlap ve benzersiz toplam

**Komutlar (izole worktree):**

```
# PKG1 — 214 EXIT
python3 -m pytest tests/test_blok28_1_risk_exit.py tests/test_blok28_1_total_halt.py \
  tests/test_r3b_open_position_safe_exit_20261209.py tests/test_r3_protection_fail_closed_20261209.py \
  tests/test_inc11_sol_double_close.py tests/test_inc121_close_intent.py tests/test_close_coordinator.py \
  tests/test_close_adapter.py tests/test_flat_reconcile_v3_entryprice_20261127.py \
  tests/test_exit_query_regression_20261210.py tests/test_hyp031_entry_20261224.py \
  tests/test_hyp031_audit_round_20261225.py -q -p no:cacheprovider
# -> 214 passed, 11 subtests

# PKG2 — 17 ENTRY
python3 -m pytest tests/test_entry_commission_accounting_20261202.py \
  tests/test_entry_commission_fast_close_20261226.py -q -p no:cacheprovider
# -> 17 passed

# PKG3 — 23 probe
python3 -m pytest tests/test_entry_commission_probe_budget_20261226.py \
  tests/test_entry_commission_probe_final_20261226.py -q -p no:cacheprovider
# -> 23 passed

# PKG4 — 11 global/retention (yeni)
python3 -m pytest tests/test_entry_commission_probe_global_budget_20261226.py -q -p no:cacheprovider
# -> 11 passed

# PKG5 — 89 diger
python3 -m pytest tests/test_tf_provider_20261210.py tests/test_five_tf_unanimous_gate_20261214.py \
  tests/test_decision_provenance_20261226.py tests/test_net_profit_shadow_20261226.py \
  tests/test_fee_ledger_reconciliation_20261226.py tests/test_sql_guard_20261127.py \
  tests/test_real_constructors_ci_20261208.py -q -p no:cacheprovider
# -> 89 passed

# BENZERSIZ TOPLAM (24 benzersiz dosya, tek komut — overlap 0)
# -> 354 passed, 11 subtests (214+17+23+11+89 = 354)
```

**Overlap:** PKG1..PKG5 dosya listeleri tamamen ayrik (24 benzersiz dosya,
tekrar yok) -> benzersiz toplam **354 passed, 11 subtests** (214+17+23+11+89).

## 4. Ek testler (11, tamami PASS)

`tests/test_entry_commission_probe_global_budget_20261226.py`:
1. `test_1_two_workers_separate_pending_share_ip_budget` — iki worker,
   ayri pending, ortak IP butcesi asilmaz.
2. `test_2_two_workers_restart_shared_budget` — restart sonrasi DB ortak
   butce korunur (used=10; yeni pass calls=0).
3. `test_3_header_high_defers_probe` — `X-MBX-USED-WEIGHT-1M`=1500 ->
   header_deferred, calls=0.
4. `test_4_header_missing_safe` — header yok -> normal butce ile calisir
   (cokme yok; `_probe_ip_header_used` None).
5. `test_5_429_and_418_cooldown_defer` — 429/418 cooldown aktifken
   cooldown_deferred, calls=0; cooldown bitince normal.
6. `test_6_three_calendar_months_month_lengths` — ay uzunluklari farkli
   (28/30/31) takvim ayi hesabi dogru.
7. `test_7_calendar_cutoff_no_early_unreconcilable` — 92 gunluk aralik
   (3 takvim ayi) erken UNRECONCILABLE olmaz.
8. `test_8_unreconcilable_does_not_zero_commission` — UNRECONCILABLE
   komisyonu SIFIRLAMAZ, status UNKNOWN kalir, deger korunur.
9. `test_9_x_mbx_used_weight_header_captured` — gercek client FakeSession
   ile header'i yakalar (`last_used_weight_1m`).
10. `test_10_429_sets_cooldown_probe_defers` — gercek 429 yaniti
    cooldown acar; probe defer.
11. `test_11_418_sets_long_cooldown` — gercek 418 ban yaniti cooldown
    acar; probe defer.

## 5. Degisen dosyalar (bu tur)

- `canary_risk.py`: `entry_comm_probe_ip_budget` + `entry_comm_probe_ip_meta`
  tablolari, `probe_ip_reserve` (`BEGIN IMMEDIATE`), `probe_ip_budget_state`,
  `probe_ip_note_used_weight`, `probe_ip_used_weight_header`,
  `probe_ip_reset`.
- `canary_live.py`: probe global quota kullanir; header defer
  (`ENTRY_COMM_PROBE_HEADER_DEFER_WEIGHT=1000`), cooldown defer
  (`_probe_in_exchange_cooldown`), `_three_calendar_months_back_ms`
  (3 takvim ayi) + `_entry_comm_history_cutoff`.
- `canary_exchange.py`: `X-MBX-USED-WEIGHT-1M` header yakalama
  (`last_used_weight_1m`, `last_used_weight_ts_ms`) — onceki turdan.
- YENI: `tests/test_entry_commission_probe_global_budget_20261226.py`
  (11 test).

## 6. Karar etiketleri

| Konu | Karar |
|---|---|
| 1 — Global IP butcesi (per-process vs global kanit) | VERIFIED_FIXED / VERIFIED_TESTED |
| 2 — Uc takvim ayi siniri (erken UNRECONCILABLE onleme) | VERIFIED_FIXED / VERIFIED_TESTED |
| 3 — Test komutlari/overlap/benzersiz toplam (354) | VERIFIED_TESTED |
| Ek 11 test | VERIFIED_TESTED |
| Canli/VPS/prod DB/ana repo | degismedi |

## 7. Kalan risk / notlar

- Merkezi `RateScheduler` hala yalniz `canary_brain_runner`'da; bu
  worktree'de canary_live kendi DB tabanli ortak quota'sini kullanir
  (ayri surec, kendi istemcisi). Ayni VPS IP'sinde baska surecler
  (tarayici/recorder) varsa onlarin agirligi bu quota'nin disindadir;
  header telemetrisi (>=1000 defer) + 429/418 cooldown bu durumu
  yakalar (fail-closed).
- `ENTRY_COMM_PROBE_HEADER_DEFER_WEIGHT=1000` IP limitinin (2400)
  altinda, guvenli pay (brain 400 + canary yuku ~200-300); kanit
  proje kaynagi (canary_brain_runner.py:23, WEIGHT_CEILING=2000).
- `ENTRY_COMM_USER_TRADES_HISTORY_MS` (90 gun sabiti) geriye uyumluluk
  icin sinifta durur; `_entry_comm_history_cutoff` artik takvim ayi
  kullanir.
- Prod DB/backfill yok; canli VPS/ana repo degismedi.

LIVE TRADING CHANGE: NONE
PRODUCTION DB CHANGE: NONE
VPS CHANGE: NONE
DEPLOY: NONE
PUSH/MERGE: NONE