# CANARY V2 — ENTRY COMMISSION ACCEPTANCE GATE (2026-12-26)

**Calisma alani:** `~/canary-v2-remediation-20261226-worktree` (branch `fix/canary-v2-remediation-20261226`, base `6ad53ba`).
Yalniz izole worktree + FakeExchange + sentetik SQLite. Gercek Binance API / uretim DB / canli emir YOK.

## 0. Git dogrulamasi
- Base commit korundu: `6ad53ba088afff9f7e57f201002c6e6e12a052f7`.
- Ana repo degismedi: `git status --short` bos, HEAD `6ad53ba`.
- `git diff --check` -> temiz (exit 0).
- Commit / merge / push / deploy YAPILMADI.

## 1. ENTRY komisyon kod yolu (gercek kod)
1. `canary_exchange.new_order` -> `newOrderRespType=RESULT` (fills[] YOK).
2. `_on_entry_filled` (canary_live.py:3680) -> `_entry_comm_from_response` (3500):
   - fills[] yoksa 0 DEGIL, taker tahmini + `UNKNOWN`;
   - fills[] varsa USDT ise gercek toplam + `CONFIRMED` + `entry_fills` (PK order_id,trade_id) idempotent.
3. `open_position` (canary_risk.py:283): `positions.entry_comm`, `entry_comm_status`, `stop_risk_usdt` INSERT.
4. `risk_tick` 3.1 probe (~60s): `_confirm_entry_commission` (3557) -> userTrades orderId+qty kaniti -> `entry_fills` + `set_entry_comm(...CONFIRMED)`.
5. `close_position` (canary_risk.py:306): kapanista UNKNOWN -> ESTIMATED.

### Gercek sema (`PRAGMA table_info`)
- positions: pos_id, symbol, direction, units, entry_px, entry_ts, entry_comm, status, exit_px, exit_ts, exit_comm, exit_comm_status, realized, entry_comm_status, stop_risk_usdt
- entry_fills: order_id, trade_id, symbol, price, qty, commission, commission_asset, ts (PK order_id+trade_id)
- funding: pos_id, ts, amount
- exit_audit: pos_id, exit_client_id, symbol, side, exit_reason, exchange_order_id, requested_qty, executed_qty, remaining_qty, avg_exit_price, realized_pnl, commission, funding, net_realized_pnl, created_at, submitted_at, confirmed_at, final_state

## 2. `887645c` vs base `6ad53ba` vs remediation diff
- `git diff 887645c 6ad53ba -- canary_live.py canary_risk.py` -> ENTRY fee yolunda (`entry_comm_status`, `_confirm_entry_commission`, `_entry_comm_from_response`, `note_entry_fill`, `entry_fills`) HICBIR FARK YOK.
- Yani ENTRY komisyon duzeltmesi `887645c`'den gelir; base `6ad53ba` zaten icerir.
- Remediation diff'inde ENTRY fee yolunu degistiren satir YOKTUR; diff'teki ENTRY dokunusu yalniz yeni `_probe_entry_commissions` tarama fonksiyonu (asagida P1 hizli-kapanis duzeltmesi) ve `_record_exit_audit_final` icindeki `entry_comm` OKUMASIDIR.
- EXIT tarafi degisiklikleri (`exit_comm_status`, `set_exit_comm`, `_finalize_close`) ENTRY komisyon kaniti SAYILMADI.
## 3. 13 mevcut ENTRY senaryosu — gercek fonksiyon / DB / sonuc eslesmesi

| # | Test | Gercek fonksiyon | DB yazimi | Beklenen sonuc |
|---|---|---|---|---|
| 1 | test_01_single_fill_estimate_then_confirm | `_on_entry_filled`->`_entry_comm_from_response`->`open_position`; `_confirm_entry_commission` | positions.entry_comm/status; entry_fills | RESULT sonrasi tahmin+UNKNOWN; probe sonrasi REAL_RATE+CONFIRMED |
| 2 | test_02_multi_fill_single_order_sums_all | `_confirm_entry_commission` (3 userTrades fill, ayni orderId) | entry_fills 3 satir; positions.entry_comm=0.049 | CONFIRMED, 3 fill toplami |
| 3 | test_03_partial_fill_commission_only_filled_part | `try_entry`->partial `_resolve_entry_order`->`_on_entry_filled` | positions.units=0.2, entry_comm=0.2*100*EST | kismi dolan kismin komisyonu; probe CONFIRMED |
| 4 | test_03b_partial_fill_growth_then_full_confirm | `_apply_entry_fill_growth` + `_confirm_entry_commission` | positions.units 0.49->0.79, entry_comm 0+delta tahmin; sonra CONFIRMED | 0-oran bug regresyonu kapali |
| 5 | test_04_same_fill_reprocessed_no_double_count | `_confirm_entry_commission` x N + `_tick` | entry_fills PK (order_id,trade_id) | tek satir, komisyon degismez |
| 6 | test_05_delayed_user_trades_confirms_later | probe (bos trades) -> trades eklenir -> probe | UNKNOWN->CONFIRMED | gec gelen fee dogrulanir |
| 7 | test_06_non_usdt_commission_asset_not_converted | `_confirm_entry_commission` (BNB fill) | positions.entry_comm_status=ESTIMATED; ENTRY_COMM_NON_USDT event | otomatik cevrim YOK, tahmin kalir |
| 8 | test_07_fill_history_never_found_safe_behavior | probe bos x2 + `close_position` | UNKNOWN+est -> ESTIMATED (deger ayni) | 0 YAZILMAZ; position_net_loss tahmini icerir |
| 9 | test_08_entry_exit_commission_once_in_net_pnl | `position_net_loss` + `total_net_loss` | realized + entry_comm + exit_comm + funding bir kez | cift sayim yok |
| 10 | test_note_entry_fill_idempotent | `note_entry_fill` x2 | entry_fills 1 satir | ayni fill ikinci kez satir acmaz |
| 11 | test_set_entry_comm_confirmed_never_overwritten | `set_entry_comm` (force=False) | CONFIRMED degismez; force yazar | ezilmez |
| 12 | test_legacy_db_migration_labels_unknown | `RiskManager()__init__` ALTER migration | eski DB: entry_comm_status eklenir; eski 0 DOKUNULMAZ | backward-compatible |
| 13 | test_restart_probe_confirms_without_double_count | restart (yeni make_canary ayni DB) + probe | restart sonrasi UNKNOWN korunur; probe CONFIRMED; entry_fills cogalmaz | surec-arası idempotent |

Ek (fill_accounting_5_2): test_20 maker fill, test_21 qty mismatch (UNKNOWN + ENTRY_COMM_INCOMPLETE_HISTORY), test_30/31/32 uretim 4-pozisyon eski/duzeltilmis karsilastirma (0.05417061).

## 4. Istenen 10 durum
| Durum | Sonuc |
|---|---|
| 1 Tam ENTRY dolumu | VERIFIED_TESTED (test_01/20, positions.entry_comm CONFIRMED) |
| 2 Coklu partial fill | VERIFIED_TESTED (test_02/03/03b) |
| 3 Ayni fill yeniden isleme | VERIFIED_TESTED (test_04, PK idempotent) |
| 4 RESULT sonrasi commission gelmesi | VERIFIED_TESTED (test_01/05) |
| 5 Reconciliation ile tamamlanma | VERIFIED_TESTED (probe CONFIRMED) |
| 6 Restart sonrasi eksik fee | VERIFIED_TESTED (test_restart_probe) |
| 7 Farkli commission asset | VERIFIED_TESTED (test_06 BNB -> ESTIMATED) |
| 8 UNKNOWN/PENDING fee | VERIFIED_TESTED (tahmin + UNKNOWN, 0 YAZILMAZ) |
| 9 Gercek vs tahmini ayrim | VERIFIED_TESTED (CONFIRMED/UNKNOWN/ESTIMATED) |
| 10 Ayni komisyon iki kez yazilmama | VERIFIED_TESTED (entry_fills PK + set_entry_comm) |

## 5. P1 HIZLI KAPANIS ACIKI (tespit + duzeltme)
**Onceki durum:** `risk_tick` probe dongusu yalniz `open_positions()` tarardi; `_finalize_close` `entry_comm_status`'u degistirmez (UNKNOWN kalir). Pozisyon ENTRY probe'indan once kapanirsa entry_comm UNKNOWN/tahmin olarak kalici olur (hizli kapanis gap'i).
**Senaryo (FakeExchange):** ENTRY FILLED -> RESULT (fills yok) -> entry_comm UNKNOWN tahmin -> hizli EXIT FILLED -> CLOSED -> sonradan ENTRY userTrades reconciliation.
**Duzeltme (`canary_live.py`):** yeni `_probe_entry_commissions()` TUM statularda (OPEN/SAFE_EXIT/CLOSED) `entry_comm_status IN ('UNKNOWN','ESTIMATED')` pozisyonlari tarar; CONFIRMED olanlar `_refresh_closed_position_net` ile exit_audit net_realized_pnl'i gunceller. risk_tick probe dongusu bu fonksiyonu cagirir.
**Kontrol sorulari:**
1. Kapanmis pozisyon ENTRY fee reconciliation kapsaminda mi? > **EVET (duzeltme sonrasi)** — oncesinde HAYIR idi.
2. ENTRY fill kayitlari kapanistan sonra erisilebilir mi? > **EVET** (`entry_order_row`/live_orders EMPTY degil, userTrades orderId).
3. Reconciliation yalniz acik pozisyonlari mi tariyor? > **DUZELTILDI** — artik tüm statuler.
4. Closed position'a sonradan ENTRY commission yazilabiliyor mu? > **EVET** (duzeltme sonrasi, test ile).
5. Net PnL tahmini fee ile finalize edilmisse yeniden hesaplaniyor mu? > **EVET** (`position_net_loss` live read; exit_audit net guncellenir).
6. Ayni commission tekrar islenince duplicate? > **HAYIR** (entry_fills PK + probe idempotent).
7. CONFIRMED fee ESTIMATED ile ezilebilir mi? > **HAYIR** (`set_entry_comm` force=False + test).

**Yeni testler:** `tests/test_entry_commission_fast_close_20261226.py` (4 test, tamami PASS): fast-close reconcile, probe sweep CLOSED, net-PnL recompute, CONFIRMED protection.

## 6. Test sonuclari
- 13 mevcut ENTRY senaryosu: **13 PASS**.
- fill_accounting_5_2 + entry_commission + fast_close + prov + shadow + fee ledger: **45 PASS**.
- Genis regresyon (214 EXIT + ENTRY + TF + shadow + prov + fee): **312 passed, 11 subtests**.

## 7. Nihai karar
**VERIFIED_TESTED** — ENTRY komisyonu gercek DB'ye yaziliyor (CONFIRMED gercek; UNKNOWN/ESTIMATED tahmin etiketli), her partial fill icin dogru komisyon, restart sonrasi tamamlanma, bilinmeyen 0 kabul edilmiyor, ENTRY/EXIT ayri (`entry_comm_status` vs `exit_comm_status`), hizli kapanis gap'i duzeltildi. Kok neden (`887645c`) base'de mevcut ve remediation diff'i ENTRY fee yolunu degistirmiyordu; bir eksik (hizli-kapanis sweep) tespit edilip bu kapida duzeltildi.

### Son sorular
1. ENTRY komisyonu gercekten DB'ye yaziliyor mu? **Evet — VERIFIED_TESTED.**
2. Her partial fill icin dogru komisyon kaydediliyor mu? **Evet.**
3. Restart sonrasi eksik komisyon tamamlanir mi? **Evet.**
4. Bilinmeyen komisyon sifir kabul ediliyor mu? **Hayir — tahmin + UNKNOWN/ESTIMATED.**
5. ENTRY ve EXIT komisyonlari ayrilmis mi? **Evet (`entry_comm_status` / `exit_comm_status` farkli kolonlar).**
6. Onceki 0.05417061 farkinin kok nedeni yeni islemler icin giderilmis mi? **Evet (887645c), ancak hizli-kapanis gap'i bu kapida kapatildi.**
7. Yeni ENTRY komisyon testleri kac basarili/basarisiz? **13 mevcut + 4 yeni = 17 ENTRY testi, 17 PASS / 0 FAIL.**
8. Hangi dosyalar degismis? `canary_live.py` (probe sweep + fast-close), `tests/test_entry_commission_fast_close_20261226.py` (yeni). Onceki remediation'dan: `canary_risk.py`, `canary_tf_provider.py`, `canary_net_profit_shadow.py`, `canary_decision_provenance.py`.

## 8. Patch scriptleri
- `patch_live_exit.py`, `patch_live_exit2.py`, `patch_live_exit3.py` worktree/repo ICINDE DEGIL; scratch alaninda `~/.config/Claude-3p/scratch-workspaces/.../scratch-2026-12-26-2488e6/` altinda yalniz degisiklik uretme yardimcisi olarak duruyorlar. Uretim kodu degil; silinmedi/temizlenmedi (durum raporlandi).

LIVE TRADING CHANGE: NONE
PRODUCTION DB CHANGE: NONE
VPS CHANGE: NONE
DEPLOY: NONE
PUSH/MERGE: NONE
