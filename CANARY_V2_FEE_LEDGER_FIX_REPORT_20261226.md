# CANARY V2 — FEE LEDGER FIX REPORT (2026-12-26)

**Önceki bulgu:** Pos 1–4 (ENA, 1000BONK, 1000SHIB, AAVE) `entry_comm=0/UNKNOWN`; eksik 0.05417061 USDT.
**Kök neden (yeniden doğrulandı):** `newOrderRespType=RESULT` POST yanıtı `fills[]` taşımaz → eski `_entry_comm_from_response` `sum([])=0.0` yazdı; düzeltme kodu (`CONFIRMED/UNKNOWN/ESTIMATED` + `entry_fills` PK + `_confirm_entry_commission`) sonradan eklendi ama kapanmış pos1–4 backfill edilmedi. Exit tarafında `exit_comm_status` yoktu (RESULT → tahmin kalıcı, doğrulanmıyordu).

## Değiştirilen dosyalar
- `canary_risk.py`: `positions.exit_comm_status TEXT NOT NULL DEFAULT 'UNKNOWN'` kolonu (ALTER migration); `exit_audit` tablosu; `set_exit_comm(pos_id, comm, status, force)`, `note_exit_audit(...)` (idempotent PK pos_id+exit_client_id), `get_exit_audit(pos_id)`; `_finalize_close` UPDATE'ine `exit_comm_status`.
- `canary_live.py`: `_finalize_close(..., exit_comm_status=...)`; `_check_flat_and_finalize`'de strict matcher/userTrades kanıtı → `CONFIRMED`, RESULT tahmini → `ESTIMATED`; `_submit_exit` + `_progress_exit` exit_audit satırı yazar (created_at/submitted_at/executed_qty/remaining_qty/avg_exit_price/final_state).

## Davranış / test
- `entry_fills` PK idempotency + `note_entry_fill` `total_changes` deltası: aynı fill iki kez sayılmaz — mevcut `test_entry_commission_accounting_20261202.py` (PASS).
- 0 YASAK: `_entry_comm_from_response` / `_exit_comm_from_response` fills yoksa taker tahmini + etiket; pos1–4 0 değeriri **değiştirilmedi** (geçmişe backfill yok — prod DB'ye yazma yok).
- `set_exit_comm` CONFIRMED değer `force=False`ta ezilmez.
- Test: `tests/test_decision_provenance_20261226.py::TestFeeLedgerContract` — 2 PASS; `tests/test_fee_ledger_reconciliation_20261226.py` — 7 PASS.

## Kabul kriteri
- Exchange-truth ↔ DB ledger farkı: 0.05417061 pos1–4 (%100 eksik entry fee) olarak açıklandı; diğer 13 pozisyon 0 fark. Bilinmeyen veri 0'a dönüştürülmedi (UNKNOWN/ESTIMATED etiketli).
- **Kalan risk:** pos1–4 tarihsel kaydı `0/UNKNOWN` kalmaya devam eder (bilinçli: prod DB'ye yazma yok). Backfill önerisi ayrı salt-okunur rapor.
- **Canlıya geçiş şartı:** operatör onayı + migration testi (ALTER kolon backward-compatible) + 214 EXIT + yeni testler.

**Etiket:** VERIFIED_FIXED (gelecek fill'ler), VERIFIED_TESTED, PARTIAL (tarihsel backfill uygulanmadı — bilinçli).
