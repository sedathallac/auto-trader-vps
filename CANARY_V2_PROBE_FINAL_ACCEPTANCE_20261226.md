# CANARY V2 — PROBE FINAL ACCEPTANCE (2026-12-26)

**Calisma alani:** `~/canary-v2-remediation-20261226-worktree`, branch
`fix/canary-v2-remediation-20261226`, base `6ad53ba`. FakeExchange +
izole SQLite; gercek Binance API / uretim DB / canli emir YOK.

## Madde A — ESTIMATED retryable (P1)

- **Kod:** `canary_live.py` `_probe_entry_commissions` (due set =
  `entry_comm_status IN ('UNKNOWN','ESTIMATED')` + non-terminal +
  next_retry_at due), `_confirm_entry_commission` (ESTIMATED tekrar
  denenir; USDT-disi -> ESTIMATED retryable; 3-ay siniri -> UNRECONCILABLE).
- **Durum makinesi:** UNKNOWN=retryable; ESTIMATED=retryable; CONFIRMED=terminal
  (set_entry_comm force=False asla ezmez); RETRYABLE_ERROR=next_retry_at'te
  retry; UNRECONCILABLE=yalniz kanitli kalici engel (userTrades 90-gun
  gecmis siniri; `terminal_reason`+`terminal_at` DB'de).
- **Testler** (`tests/test_entry_commission_probe_final_20261226.py`):
  - `test_1_estimated_closed_reprobed` PASS
  - `test_2_estimated_open_reprobed` PASS
  - `test_3_late_real_fee_confirms_estimated` PASS
  - `test_4_confirmed_not_requeried` PASS
  - `test_5_unreconcilable_only_proven_permanent` PASS
  - `test_6_pnl_recomputed_idempotent` PASS
- **Karar:** VERIFIED_FIXED / VERIFIED_TESTED

## Madde B — Persistent retry state

- **Kod:** `canary_risk.py` `entry_comm_probe` tablosu
  (pos_id PK, next_retry_at, attempt_count, last_error_class, last_attempt_at,
  terminal_status, terminal_reason, terminal_at, claim_owner, claim_until,
  last_success_at) + `probe_get/probe_due_ids/probe_claim/probe_release`.
- **Restart:** DB'de kalici; `test_7_restart_preserves_next_retry_at_and_attempt_count`
  PASS — next_retry_at + attempt_count aynen korunur; not-due sorgulanmaz;
  due olunca islenir; ayni kayit iki kez islenmez (claim).
- **Karar:** VERIFIED_FIXED / VERIFIED_TESTED

## Madde C — Multi-worker concurrency

- **Kod:** `RiskManager.probe_claim` — `BEGIN IMMEDIATE` atomic claim
  (`claim_owner`, `claim_until`); ayri SQLite baglantisi (coklu proses).
  Claim TTL (`ENTRY_COMM_PROBE_CLAIM_TTL_MS=120_000`) dolunca guvenli
  recovery (yeniden claim).
- **Testler:** `test_8_two_workers_single_claim_single_query` PASS
  (workerA claim, workerB `claimed_by_other`; TTL dolunca recovery);
  `test_9_claim_prevents_double_commission` PASS (tek entry_fills satiri).
- **Karar:** VERIFIED_FIXED / VERIFIED_TESTED

## Madde D — API governor

- **Endpooint agirligi:** `GET /fapi/v1/userTrades` = weight 5 per symbol
  (Binance USD-M docs; `ENTRY_COMM_PROBE_WEIGHT_PER_CALL = 5`).
- **Kaynakli butce:** IP limiti 2400/dk (`canary_brain_runner.py:23`;
  `canary_research` WEIGHT_CEILING=2000). Merkezi `RateScheduler` yalniz
  `canary_brain_runner`'da; `canary_live` ayri surec/istemci — merkezi
  governor'ya bagli degil (kanit: `canary_live.py`/`canary_runner.py`
  RateScheduler import ETMEZ; ayri `BinanceFuturesClient`, kendi risk loop).
  Bu yuzden ayri, acikca sinirli probe payi: 60 weight/dk = 12 cagri/dk
  (2400'un ~%2.5'i; brain 400 + canary yuku altinda pay) ve 4 cagri/pass
  (60s kadans -> 20 weight). Gerekce `canary_live.py` ENTRY_COMM_PROBE_*
  yorumunda kaynakli.
- **Header telemetrisi:** `canary_exchange.py` `X-MBX-USED-WEIGHT-1M`
  yakalar (`last_used_weight_1m`); 429/418'de mevcut S7-B cooldown
  fail-closed.
- **Sembol gruplama:** ayni sembol+tarih araligi tek userTrades cagrisi
  (`symbol_cache`, pass icinde).
- **Karar:** VERIFIED_FIXED / VERIFIED_TESTED (test_10 backlog sembol
  grubunu kullanir)

## Madde E — Backlog ve retention

- **1000 kayit fixture:** `test_10_backlog_1000_bounded_closed_first_no_starvation`
  PASS — ilk pass <=4 cagri, deferred>0, bounded batch ile 250 pass'te
  1000/1000 CONFIRMED (starvation yok); 500 CLOSED-first oncelikli.
- **Deferred kaybolmaz:** sonraki pass'te islenir (test_9 probe budget:
  `test_9_deferred_picked_next_pass` PASS).
- **Binance 3 ay (90 gun) erisim siniri:** `ENTRY_COMM_USER_TRADES_HISTORY_MS`;
  eski window -> UNRECONCILABLE (sessiz zero fee YOK; terminal_reason +
  provenance; test_5 PASS).
- **Karar:** VERIFIED_FIXED / VERIFIED_TESTED

## Madde F — Testler (mevcut korundu + yeni)

| Paket | Sonuc |
|---|---|
| 214 EXIT | **214 passed, 11 subtests** |
| 17 ENTRY commission (13 + 4 fast-close) | **17 passed** |
| 11 onceki probe test | **11 passed** |
| 12 yeni final test | **12 passed** |
| ENTRY+probe birlesik | **50 passed** |
| TF + provenance + shadow + fee ledger + sql guard + constructors | **89 passed** |
| py_compile (6 modul) | OK |
| git diff --check | temiz (exit 0) |

Yeni final testler: ESTIMATED retry (closed/open), persisted retry+restart,
multi-worker claim (single claim/single query/TTL recovery), 1000 backlog
fairness, rate-limit response retryable, restart, partial exchange result,
duplicate prevention, PnL recomputation, UNRECONCILABLE.

## Madde G — Degisen dosyalar

- `canary_risk.py`: `entry_comm_probe` tablosu + probe state/claim metotlari.
- `canary_live.py`: yeni `_probe_entry_commissions` (retryable
  UNKNOWN/ESTIMATED, DB claim, persisted retry, sembol gruplama, 3-ay
  siniri, 1000 backlog bounded/CLOSED-first), `_confirm_entry_commission`
  yeni imza/donus + 3-ay siniri.
- `canary_exchange.py`: `X-MBX-USED-WEIGHT-1M` header yakalama.
- YENI: `tests/test_entry_commission_probe_final_20261226.py`.

## Nihai kararlar

| Madde | Karar |
|---|---|
| A — ESTIMATED retry | VERIFIED_FIXED / VERIFIED_TESTED |
| B — Persistent retry state | VERIFIED_FIXED / VERIFIED_TESTED |
| C — Multi-worker claim | VERIFIED_FIXED / VERIFIED_TESTED |
| D — API governor/butce | PARTIAL (merkezi governor'a bagli degil; ayri sinirli probe butcesi + header telemetri + 429 cooldown) |
| E — Backlog/retention | VERIFIED_FIXED / VERIFIED_TESTED |
| F — Testler | VERIFIED_TESTED |
| G — Rapor | VERIFIED_FIXED |

## Kalan risk

- `canary_live` merkezi `RateScheduler`'i kullanmiyor; ayri 60 weight/dk
  probe butcesi IP 2400/dk limiti icinde kalir (brain 400 + canary yuku).
  Gelecekte canary_live'e merkezi governor baglanirsa bu sabit ona
  baglanmali.
- UNRECONCILABLE 3-ay siniri Binance dokumani varsayimi; canli dogrulama
  (eski bir pozisyonda userTrades bos donmesi) bu gorevin disindadir.
- Prod DB'ye backfill/degisiklik yok; eski pos1-4 kaydi degismedi.

LIVE TRADING CHANGE: NONE
PRODUCTION DB CHANGE: NONE
VPS CHANGE: NONE
DEPLOY: NONE
PUSH/MERGE: NONE