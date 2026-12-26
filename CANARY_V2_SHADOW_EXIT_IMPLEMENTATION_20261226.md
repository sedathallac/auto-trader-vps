# CANARY V2 — SHADOW EXIT IMPLEMENTATION (2026-12-26)

**Modül:** `canary_net_profit_shadow.py` (yeni). **OFF varsayılan.**
- `CANARY_NET_PROFIT_EXIT_MODE` != `shadow` → `run_shadow_tick` hiçbir şey yapmaz.
- SHADOW modu **emir üretmez**; `_submit_exit`/`initiate_risk_exit`/`_submit_exchange_order` çağırmaz; mevcut SAFE_EXIT/stop/holding zincirine dokunmaz; `exit_status`/`positions.status` yazmaz.
- `risk_tick` sonuna OFF-by-default hook eklendi (`_net_profit_shadow_tick`) — hata olsa bile try/except ile tick bozulmaz.

## Her değerlendirmede kaydedilen alanlar
symbol, position_side, entry_price, mark_price, exchange_qty, unrealized_pnl, accrued_funding, entry_commission, estimated_exit_commission, spread, slippage_estimate, estimated_net_pnl, threshold, decision, decision_reason, timestamp_ms, policy_version_id (`net_profit_exit_shadow_v1_20261226`).

## Davranış
- Eksik girdi (mark/entry/qty/comm/funding/spread) → `decision=INSUFFICIENT_DATA`, `estimated_net_pnl=null` (pozitif kâr varsayılmaz).
- `estimated_net_pnl = -(position_net_loss) - estimated_exit_commission` — giriş maliyeti `position_net_loss` içinde **bir kez**; çıkış komisyonu ayrı eklenir.
- Eşik `roundtrip_cost_pct` ile aynı modelden; karar `WOULD_EXIT_SHADOW` / `HOLD`.
- JSONL audit `live_orders.jsonl`'a yazılır (`kind=NET_PROFIT_EXIT_SHADOW`).

## Testler
`tests/test_net_profit_shadow_20261226.py` — 3 PASS:
- OFF varsayılan: audit yok, emir yok, exit_status NONE.
- SHADOW açık: emir sayısı değişmedi (post_calls sabit), pozisyon OPEN, tüm audit alanları mevcut.
- INSUFFICIENT_DATA: mark yok → estimated_net_pnl None.

**Etiket:** VERIFIED_FIXED (modül), VERIFIED_TESTED (3 test). Gerçek emir üretmediği test ile kanıtlı (`post_calls` değişmedi).
