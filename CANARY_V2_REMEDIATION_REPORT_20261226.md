# CANARY V2 — REMEDIATION REPORT (2026-12-26)

**Calisma alani:** Yerel izole worktree `~/canary-v2-remediation-20261226-worktree`, branch `fix/canary-v2-remediation-20261226`, base `6ad53ba066` (temiz).
Ana repo `~/canary-v2-analysis-20261218/gitclone` degismedi. Canli VPS/DB/emir yok. `LIVE TRADING CHANGE: NONE`.

## 0. Baslangic durumu
- Ana repo: branch `fix/hyp031-f1-f5b-f3-20261225`, HEAD `6ad53ba088afff9f7e57f201002c6e6e12a052f7`, `git status --short` bos, diff bos.
- Mevcut 4 worktree korundu; yeni worktree ayri olusturuldu.
- Onceki dort rapor okundu: `~/canary-v2-analysis-20261218/artifacts/20261226-exit-pnl-validation/reports/`; onceki test `tests/test_fee_ledger_reconciliation_20261226.py` incelendi.

## 1. Ozet tablo
| Bulgu | Sonuc |
|---|---|
| Eksik giris komisyonu kok nedeni | VERIFIED_FIXED (gelecek fill'ler) / PARTIAL (tarihsel pos1-4 backfill yok) |
| Yeni fill'lerde fee kayd guvencesi | VERIFIED_TESTED |
| EXIT reason / client ID kaydi | VERIFIED_FIXED / VERIFIED_TESTED |
| Mevcut EXIT guvenligi | VERIFIED_TESTED (214 passed) |
| 214 eski EXIT testi | VERIFIED_TESTED (214 passed, 11 subtests) |
| Yeni EXIT testleri | 18 passed (fee 7 + shadow 3 + provenance/audit 8) |
| OOS pozitif net-profit exit politikasi | NO_EVIDENCE / NOT_IMPLEMENTED |
| SHADOW EXIT | VERIFIED_FIXED / VERIFIED_TESTED (emir uretmez) |
| Recorder provenance | PARTIAL (hash/retrieval/manifest eklendi; tam kline serisi yok) |
| Ana repo / VPS / prod DB | degismedi |

## 2. Degisen dosyalar (isolated worktree)
- `canary_risk.py`: `positions.exit_comm_status` (migration), `exit_audit` tablosu, `set_exit_comm`, `note_exit_audit`, `get_exit_audit`, `_finalize_close` exit_comm_status.
- `canary_live.py`: `_finalize_close(..., exit_comm_status)`, `_check_flat_and_finalize` CONFIRMED/ESTIMATED ayrimi, `_submit_exit`/`_progress_exit` exit_audit yazimi, `_record_exit_audit_final`, risk_tick sonuna OFF-by-default SHADOW hook.
- `canary_tf_provider.py`: her TF kanitina `provenance` alani (source_hash, retrieval_ts, market_data_source, manifest_version, strategy_version).
- YENI: `canary_net_profit_shadow.py`, `canary_decision_provenance.py`.
- YENI testler: `tests/test_net_profit_shadow_20261226.py`, `tests/test_decision_provenance_20261226.py`, `tests/test_fee_ledger_reconciliation_20261226.py`.

## 3. Mimari uyumluluk
- CostModel -> `canary_brain.roundtrip_cost_pct` / `TAKER_FEE_PCT` / `SLIPPAGE_FLOOR_PCT`.
- NetPnLCalculator -> `canary_risk.RiskManager.position_net_loss` / `total_net_loss`.
- ExitPolicy -> mevcut `_hyp031_holding_exits` / SAFE_EXIT / stop; yeni net-profit politikasi YOK (`NET_PROFIT_EXIT = OFF`).
- PositionLifecycleManager -> `canary_live` `_finalize_close` / `live_positions` / yeni `exit_audit`.
- CapitalRotationScheduler -> YES: HYP-031 haftalik rotasyon `_hyp031_holding_exits` (168h); net-profit rotation canliya BAGLANMADI (OOS kaniti yok).

## 4. Test ozeti
- Mevcut 214 EXIT testi: 214 passed, 11 subtests (izole worktree).
- Yeni fee ledger: 7 passed.
- Yeni SHADOW: 3 passed.
- Yeni provenance + exit audit: 8 passed.
- Kombine (19 dosya): 310 passed, 11 subtests.
- TF provider + 5TF gate: 55 passed; SQL guard + constructors: 16 passed.
- py_compile: OK; secret scan: temiz; migration backward-compatible.

## 5. Son sorular
1. Eksik giris komisyonu kok nedeni duzeltildi mi? **VERIFIED_FIXED (yeni fill'ler) / PARTIAL (tarihsel pos1-4 degismedi, prod DB'ye yazma yok).**
2. Yeni fill'lerde fee kayd guvencesi var mi? **VERIFIED_TESTED** (`entry_fills` PK, CONFIRMED/UNKNOWN/ESTIMATED, `exit_comm_status`).
3. EXIT reason/client ID dogru kaydediliyor mu? **VERIFIED_FIXED / VERIFIED_TESTED** (`exit_audit` 17 alan + `live_positions`).
4. Mevcut EXIT guvenligi korundu mu? **VERIFIED_TESTED (214 passed).**
5. 214 eski EXIT testi hala geciyor mu? **Evet (214 passed, 11 subtests).**
6. Yeni EXIT testleri kac basarili/basarisiz? **18 basarili / 0 basarisiz** (fee 7 + shadow 3 + provenance/audit 8); +19 ilgili mevcut test dosyasiyla 310 passed.
7. OOS'ta pozitif net-profit exit politikasi kanitlandi mi? **Hayir — KANITLANMADI / NO_EVIDENCE.**
8. Shadow EXIT calisiyor mu ve gercek emir uretmedigi kanitlandi mi? **Evet — VERIFIED_TESTED; post_calls degismedi, pozisyon OPEN, OFF varsayilan.**
9. Recorder karar provenance'i iyilestirildi mi? **PARTIAL** (source_hash/retrieval_ts/manifest_version/strategy_version eklendi; tam kline serisi saklanmiyor).
10. Ana repo ve canli VPS degismeden kaldi mi? **Evet — degismedi.**

## 6. Canliya gecis sarti
Operator onayi; 214 + yeni testler + migration testi; prod DB'ye backfill ayri karar.

LIVE TRADING CHANGE: NONE
PRODUCTION DB CHANGE: NONE
VPS CHANGE: NONE
DEPLOY: NONE
PUSH/MERGE: NONE
