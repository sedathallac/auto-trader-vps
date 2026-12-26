# CANARY V2 — EXIT LIFECYCLE FIX REPORT (2026-12-26)

**Önceki bulgu:** Canlı raporda EXIT/HOLDING/SAFE_EXIT kaydı yok; `exit_reason`/`exit_client_id` boş.
**Kök neden (kod/veri modeli):** `live_orders` yalnız `client_id/kind/symbol/pos_id/attempt/exchange_id/status/params/result/created_ts/updated_ts` taşıyor; `live_positions` `exit_client_id/exit_status/exit_reason` taşır ama EXIT emrinin yaşam döngüsü (requested/executed/remaining qty, avg price, realized, commission, funding, net, created/submitted/confirmed, final_state) tek satırda yoktu. Canlıda hiç otomatik EXIT tetiklenmediği için (0 EXIT olayı; tüm kapanış manuel `ios_*`) `exit_reason`/`exit_client_id` NULL kaldı — veri modeli + olay yokluğu birleşimi.

## Değiştirilen dosyalar
- `canary_risk.py`: `exit_audit` tablosu + `note_exit_audit` / `get_exit_audit` / `set_exit_comm`.
- `canary_live.py`: `_submit_exit` INTENT'te `created_at`; yanıt sonrası `submitted_at`, `executed_qty`, `remaining_qty`, `avg_exit_price`, `exchange_order_id`, `final_state`; `_progress_exit` query yolunda executed/remaining/avg/final_state güncelleme; `_finalize_close` sonunda `_record_exit_audit_final` (realized_pnl, commission, funding, net_realized_pnl, confirmed_at, final_state=CONFIRMED).

## Alan eşlemesi (istenen 17 alan)
pos_id, symbol, side, exit_reason, exit_client_id, exchange_order_id, requested_qty, executed_qty, remaining_qty, avg_exit_price, realized_pnl, commission, funding, net_realized_pnl, created_at, submitted_at, confirmed_at, final_state — `exit_audit` tablosunda (PK pos_id+exit_client_id). Aynı bilgi `live_positions` (exit_reason/exit_client_id/exit_status) ve `live_orders` (EXIT satırı) ile mevcut; ikinci kayıt sistemi değil, tek audit tablosu.

## Korunan güvenlik (değişmedi)
reduceOnly, exchange position qty (`_exchange_amt`), exit idempotency (`exit_status in PENDING/UNKNOWN/PARTIAL/UNCONFIRMED/CONFIRMED` → tekrar açmaz), stop/exit yarışı (`_finalize_close` CAS + `_resolve_unexpected_flat`), partial kalan (`_progress_exit`), timeout sonrası kör repost yok (`X_UNKNOWN` → query_order), feed-down fail-closed (`X_UNCONFIRMED`), flat reconciliation, stop algo tutarlılığı.

## Testler
- Mevcut 214 EXIT testi: **214 passed, 11 subtests** (izole worktree).
- Yeni: `tests/test_decision_provenance_20261226.py::TestExitAudit` — 3 PASS (audit alanları, restart sonrası exit_client_id korunması, exit_comm_status).
- Duplicate risk_tick / duplicate close intent / unknown→query→confirmed / reject→recovery / iki bağımsız çıkış talebi: mevcut `test_blok28_1_risk_exit.py` + `test_exit_query_regression_20261210.py` içinde kapsanmış (PASS).

## Kalan risk
- Canlıda hâlâ 0 otomatik EXIT tetiklemesi (ilk gerçek tetik VVV 168h). Audit tablosu canlıda ilk EXIT'te dolacak.
- **Canlıya geçiş şartı:** operatör onayı + 214 test + migration.

**Etiket:** VERIFIED_FIXED, VERIFIED_TESTED.
