# CANARY V2 — PROBE CONSTRAINT ACCEPTANCE (2026-12-26)

**Calisma alani:** `~/canary-v2-remediation-20261226-worktree`
(branch `fix/canary-v2-remediation-20261226`, base `6ad53ba`).
FakeExchange + izole SQLite; gercek Binance API / uretim DB / canli emir YOK.

## Uc kabul kisiti — ONCEKI DURUM vs DUZELTME

| # | Kiritik kisit | Onceki durum | Duzeltme |
|---|---|---|---|
| 1 | `risk_tick` her 5sn'de bir calissa bile her seferinde `userTrades` sorgusu YAPILMAMALI | 60s kadansi vardi (`last_entry_comm_probe > 60_000`), ama pass icinde TUM UNKNOWN+ESTIMATED pozisyonlar sinirsiz sorgulanirdi | Kadans korundu; ayrica per-pass cagri tavani + kayan-60s agirlik butcesi |
| 2 | CLOSED bekleyen ENTRY komisyonlari uzlastirilmali; CONFIRMED yeniden sorgulanmamali | Sweep tüm statulere genisletildi (fast-close fix) ama ESTIMATED da taranıyordu | Tarama `entry_comm_status IS NULL OR ='UNKNOWN'`; CONFIRMED ve ESTIMATED terminal — tekrar sorgu YOK; CLOSED-first siralama |
| 3 | Probe risk dongusunu geciktirmemeli ve API governor butcesini asmamali | Sleep yoktu ama cagri/weight tavani yoktu (N pozisyon = N userTrades) | `ENTRY_COMM_PROBE_MAX_CALLS_PER_PASS=4`, `ENTRY_COMM_PROBE_WEIGHT_PER_CALL=5`, `ENTRY_COMM_PROBE_WEIGHT_BUDGET_60S=60`; bloklayan sleep YOK, butce dolunca deferred |

## Degisen dosyalar (bu tur)
- `canary_live.py`: `_probe_entry_commissions` yeniden yazildi (UNKNOWN-only,
  CLOSED-first, per-pass cap, kayan-60s weight penceresi state'te
  `entry_comm_probe_weights_60s`, deferred sayimi); `_confirm_entry_commission`
  icindeki `user_trades` cagrisi `_entry_comm_user_trades_calls` sayacini
  artirir; `_entry_comm_probe_call_count()` eklendi.
- YENI: `tests/test_entry_commission_probe_budget_20261226.py` (11 senaryo).

## 11 yeni senaryo (tamami PASS)
1. `test_1_five_second_ticks_no_repeat_user_trades` — 10x5sn tick sonrasi ek userTrades YOK.
2. `test_2_confirmed_not_requeried_on_later_ticks` — CONFIRMED 10 pass'te tekrar sorgulanmaz.
3. `test_3_estimated_not_required` — ESTIMATED (BNB) terminal, tekrar sorgulanmaz.
4. `test_4_per_pass_call_cap` — 6 UNKNOWN, 1 pass'te <=4 cagri, >=2 deferred.
5. `test_5_weight_budget_60s_not_exceeded` — 60s agirlik butcesi asilmaz.
6. `test_6_time_budget_deferred_counted` — butce dolunca calls=1, deferred=2.
7. `test_7_closed_pending_processed_first` — CLOSED bekleyen once islenir, OPEN deferred.
8. `test_8_non_blocking_no_sleep` — probe icinde sleep>=1s cagrilmaz, sure<1s.
9. `test_9_deferred_picked_next_pass` — deferred pozisyon sonraki pass'te tamamlanir.
10. `test_10_duplicate_probe_no_double_fee` — tekrar pass'te entry_fills cogalmaz.
11. `test_11_restart_closed_pending_reconciled` — restart sonrasi CLOSED+UNKNOWN probe ile CONFIRMED.

## Kabul sarti testleri
- 214 EXIT testi: **214 passed, 11 subtests**.
- 17 ENTRY testi (13 mevcut + 4 fast-close): **17 passed**.
- 11 yeni probe senaryosu: **11 passed**.
- Genis regresyon (21 dosya): **325 passed, 11 subtests**.

## Git
- Base `6ad53ba` korundu; ana repo degismedi (`git status` bos).
- Worktree: `canary_live.py` degisik (probe bütçesi) + `canary_risk.py`,
  `canary_tf_provider.py` (onceki remediation) + yeni moduller/testler.
- Commit / merge / push / deploy YAPILMADI.

LIVE TRADING CHANGE: NONE
PRODUCTION DB CHANGE: NONE
VPS CHANGE: NONE
DEPLOY: NONE
PUSH/MERGE: NONE
