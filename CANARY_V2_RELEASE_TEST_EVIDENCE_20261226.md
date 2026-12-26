# CANARY V2 — RELEASE TEST EVIDENCE (2026-12-26)

**Ortam:** izole worktree `~/canary-v2-remediation-20261226-worktree`, branch
`fix/canary-v2-remediation-20261226`, base `6ad53ba` (prod `0bb33f28` ağacı ile aynı).
FakeExchange + izole SQLite; gercek Binance API / emir YOK.

## 1. Tam suit (CI job `test`)

```
python3 -m pytest tests/ -q -p no:cacheprovider
```
Sonuc: **2657 passed, 118 skipped, 1 xfailed, 33 subtests passed** (exit 0, ~15 dk).

## 2. Benzersiz kabul seti (24 dosya, tek komut)

```
python3 -m pytest tests/test_blok28_1_risk_exit.py tests/test_blok28_1_total_halt.py \
 tests/test_r3b_open_position_safe_exit_20261209.py tests/test_r3_protection_fail_closed_20261209.py \
 tests/test_inc11_sol_double_close.py tests/test_inc121_close_intent.py tests/test_close_coordinator.py \
 tests/test_close_adapter.py tests/test_flat_reconcile_v3_entryprice_20261127.py \
 tests/test_exit_query_regression_20261210.py tests/test_hyp031_entry_20261224.py \
 tests/test_hyp031_audit_round_20261225.py tests/test_entry_commission_accounting_20261202.py \
 tests/test_entry_commission_fast_close_20261226.py tests/test_entry_commission_probe_budget_20261226.py \
 tests/test_entry_commission_probe_final_20261226.py tests/test_entry_commission_probe_global_budget_20261226.py \
 tests/test_tf_provider_20261210.py tests/test_five_tf_unanimous_gate_20261214.py \
 tests/test_decision_provenance_20261226.py tests/test_net_profit_shadow_20261226.py \
 tests/test_fee_ledger_reconciliation_20261226.py tests/test_sql_guard_20261127.py \
 tests/test_real_constructors_ci_20261208.py -q -p no:cacheprovider
```
Sonuc: **358 passed, 11 subtests**.

Dagitim: 214 EXIT + 17 ENTRY + 23 probe + 15 global/retention (11+4 review-fix)
+ 89 diger = 358. Dosyalar tamamen ayrik (overlap 0).

## 3. Lint ratchet (CI job `lint`)

```
python3 scripts/lint_ratchet.py --check
```
-> **PASS: 667 ihlal / 268 anahtar — baseline ile birebir ayni (667)**.

## 4. E14 guard (CI job `e14-guard`)

```
bash tests/run_guarded.sh tests/test_entry_auth_5_5_20261204.py -q -p no:cacheprovider
```
-> **90 passed, 61 subtests passed**.

## 5. Diger kontroller

| Kontrol | Sonuc |
|---|---|
| `python3 -m py_compile` (6 degisen/yeni modul) | OK |
| `git diff --check` | temiz (exit 0) |
| Migration (eski sema -> yeni) | OK — eski degerler dokunulmadi, integrity ok |
| SQL guard + constructors | 16 passed |
| `pip-audit -r requirements-futures-canary.txt` | No known vulnerabilities |
| Secret scan (degisen moduller) | temiz |
| Import cycle | yeni moduller canary_live'i import etmez (lazy) |

## 6. Bagimsiz review

Ikinci bir review ajani diff'i inceledi; 6 bulgu (3 MED / 3 LOW) raporladi:
1. `probe_ip_reserve` header'i tx icinde yeniden okumuyordu -> duzeltildi (re-read).
2. `probe_ip_reserve` claim'den once cagriliyordu (skipped iterasyon butce tuketiyordu)
   -> claim-first + `probe_cancel_claim` eklendi.
3. `_record_exit_audit_final` net pre-snapshot'tan hesapliyordu -> live pos'tan.
4. Kanit yoksa `final_state="CONFIRMED"` yaziliyordu -> `ESTIMATED_FEE`.
5. `_finalize_close_verified` exit_comm_status UNKNOWN kaliyordu -> source'a gore.
6. Test callers dict donusu (zararsiz) -> yok.
