"""ONARIM 2026-12-08 — P0/P1 denetim bulguları: yeniden üretim + düzeltme
doğrulaması (görev §6: kanıt → yeniden üretim → kök neden → en küçük
düzeltme → hedefli test). Tüm senaryolar mock/fixture (FakeExchange,
tempfile DB) — ağ YOK, canlı DB YOK.

Bulgular:
  R1 (F1) canary_live.halt_state ÖZELLİĞİ `or HALT_ACTIVE` kalıbıyla bozuk/
     boş değeri sessizce CANARY_ACTIVE'e indiriyordu. Katı ham-okuma yalnız
     _evaluate_state_gate_records'te uygulanıyordu; _entry_blockers /
     _entry_submission_guard / _final_entry_gate / risk_tick HALT
     kontrolleri gevşek özelliği kullanıyordu (savunma-derinliği açığı).
  R2 (F2) canary_exchange istisna metinleri requests hatasının TAM URL'sini
     (signature= dahil) taşıyabiliyordu; bu metinler live_orders tablosuna +
     live_orders.jsonl'e kalıcı yazılıyor (API anahtarı/sırrı ASLA sızmaz;
     imza recvWindow=5000 sonrası replay-işe yaramaz — hijyen düzeltmesi).
  R3 (F3) risk_tick içinde rm.enforce hatası yutuluyordu: ENFORCE_ERROR
     yalnız cyc kaydına düşüyor, risk olayı YOK; ardışık hata risk-limit
     çıkışlarını (SAFE_EXIT/HALT tetikleri) süreç ayakta kalırken sessizce
     devre dışı bırakırdı. Düzeltme: (a) her hata görünür risk olayı,
     (b) ardışık sayaç, (c) HALT yalnız operatör bayrağıyla
     (enforce_fail_halt_enabled='1'; varsayılan KAPALI → mevcut davranış
     birebir korunur — OPERATÖR ONAYI GEREKLİ).
  R4 (F4) read_entry_pause (salt-okunur durum aracı) live_state tablosu
     olmayan/okunamayan DB'de entry_paused=False gösteriyordu (görünüm
     fail-open). Düzeltme: değer None + error alanı; canary_control
     görünümleri BİLİNEMİYOR etiketiyle gösterir.
"""
import os
import sqlite3
import sys
import tempfile
import unittest
import io
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.blok28_1_fake import make_canary, T0  # noqa: E402
from canary_live import (HALT_ACTIVE, HALT_INTENT, HALT_LOCKED,  # noqa: E402
                         HALT_RISK, STATUS_HALTED, read_entry_pause)
from canary_exchange import (BinanceFuturesClient,  # noqa: E402
                             ExchangeUnavailable, UnknownResult)

NOW = T0 + 10 * 3600 * 1000


class TestR1HaltStateStrict(unittest.TestCase):
    """F1 — halt_state özelliği bozuk değeri OLDUĞU GİBİ döndürmeli
    (yalnız eksik anahtar None → varsayılan HALT_ACTIVE)."""

    def test_corrupt_empty_value_passthrough(self):
        with tempfile.TemporaryDirectory() as td:
            lc = make_canary(td)
            lc._set_state("halt_state", "")
            # FIX ÖNCESİ: HALT_ACTIVE dönerdi (sessiz gevşeme)
            self.assertEqual(lc.halt_state, "")

    def test_corrupt_empty_blocks_final_gate(self):
        with tempfile.TemporaryDirectory() as td:
            lc = make_canary(td)
            lc._set_state("halt_state", "")
            reasons = lc._final_entry_gate(1)
            self.assertTrue(any("HALT" in r for r in reasons),
                            f"bozuk halt_state giriş kapısını engellemeli; "
                            f"alınan nedenler: {reasons}")

    def test_corrupt_empty_blocks_submission_guard(self):
        with tempfile.TemporaryDirectory() as td:
            lc = make_canary(td)
            lc._set_state("halt_state", "")
            from canary_live import EntryNotAuthorized
            with self.assertRaises(EntryNotAuthorized) as cm:
                lc._entry_submission_guard("ETHUSDT", 1)
            self.assertIn("HALT", cm.exception.code)

    def test_missing_key_defaults_active(self):
        with tempfile.TemporaryDirectory() as td:
            lc = make_canary(td)
            self.assertEqual(lc.halt_state, HALT_ACTIVE)

    def test_legitimate_states_passthrough(self):
        with tempfile.TemporaryDirectory() as td:
            lc = make_canary(td)
            for v in (HALT_INTENT, HALT_RISK, HALT_LOCKED):
                lc._set_state("halt_state", v)
                self.assertEqual(lc.halt_state, v)


_SIGNED_URL_MSG = (
    "HTTPSConnectionPool(host='fapi.binance.com', port=443): Max retries "
    "exceeded with url: /fapi/v1/order?symbol=ETHUSDT&side=BUY&type=MARKET"
    "&timestamp=1733640000000&recvWindow=5000"
    "&signature=abcdef0123456789abcdef0123456789abcdef0123456789abcdef"
    "0123456789 (Caused by ConnectTimeoutError(...))")


class TestR2ExceptionRedaction(unittest.TestCase):
    """F2 — istisna metinlerinden imzalı sorgu dizgisi kaldırılmalı."""

    def test_unknown_result_redacted(self):
        import requests
        cause = requests.RequestException(_SIGNED_URL_MSG)
        e = UnknownResult("POST", "/fapi/v1/order", "C281E1", cause)
        s = str(e)
        self.assertNotIn("signature=", s)
        self.assertNotIn("abcdef0123456789", s)
        self.assertIn("[QUERY-REDACTED]", s)
        self.assertIn("C281E1", s)          # izlenebilirlik korunur
        self.assertIn("/fapi/v1/order", s)  # yol korunur

    def test_exchange_unavailable_redacted_via_request_once(self):
        import requests

        class _BoomSession:
            def request(self, *a, **kw):
                raise requests.RequestException(_SIGNED_URL_MSG)

        client = BinanceFuturesClient(
            "test-key", "test-secret", session=_BoomSession(),
            clock_ms=lambda: 1733640000000)
        with self.assertRaises(ExchangeUnavailable) as cm:
            client._request_once("GET", "/fapi/v1/order",
                                 {"symbol": "ETHUSDT"}, True, False)
        s = str(cm.exception)
        self.assertNotIn("signature=", s)
        self.assertNotIn("abcdef0123456789", s)
        self.assertIn("[QUERY-REDACTED]", s)

    def test_api_key_never_in_message(self):
        import requests
        cause = requests.RequestException(_SIGNED_URL_MSG)
        e = UnknownResult("POST", "/fapi/v1/order", "C281E9", cause)
        self.assertNotIn("test-key", str(e))
        self.assertNotIn("test-secret", str(e))


class TestR3EnforceDegradation(unittest.TestCase):
    """F3 — enforce hatası görünür + sayılır; HALT yalnız operatör
    bayrağıyla (varsayılan KAPALI — mevcut davranış birebir)."""

    def _mk(self, td):
        return make_canary(td)

    def _events(self, lc, kind):
        return lc.rm.db.execute(
            "SELECT detail FROM risk_events WHERE kind=?", (kind,)).fetchall()

    def test_error_visible_as_risk_event(self):
        with tempfile.TemporaryDirectory() as td:
            lc = self._mk(td)
            lc.rm.enforce = lambda now_ms=None: (_ for _ in ()).throw(
                RuntimeError("enforce-boom"))
            lc.risk_tick(NOW)
            rows = self._events(lc, "ENFORCE_ERROR")
            # FIX ÖNCESİ: risk_events'te ENFORCE_ERROR YOKTU (yalnız cyc)
            self.assertTrue(rows, "ENFORCE_ERROR risk olayı yazılmalı")
            self.assertIn("ardışık 1", rows[0][0])

    def test_default_flag_off_no_halt(self):
        with tempfile.TemporaryDirectory() as td:
            lc = self._mk(td)
            lc.rm.enforce = lambda now_ms=None: (_ for _ in ()).throw(
                RuntimeError("enforce-boom"))
            for _ in range(10):
                lc.risk_tick(NOW)
            # varsayılan: davranış DEĞİŞMEDİ — HALT tetiklenmez
            self.assertNotEqual(lc.rm.status, STATUS_HALTED)

    def test_consecutive_counter_increments(self):
        with tempfile.TemporaryDirectory() as td:
            lc = self._mk(td)
            lc.rm.enforce = lambda now_ms=None: (_ for _ in ()).throw(
                RuntimeError("enforce-boom"))
            for _ in range(3):
                lc.risk_tick(NOW)
            rows = self._events(lc, "ENFORCE_ERROR")
            self.assertEqual(len(rows), 3)
            self.assertIn("ardışık 3", rows[-1][0])

    def test_operator_flag_halts_after_threshold(self):
        with tempfile.TemporaryDirectory() as td:
            lc = self._mk(td)
            lc._set_state("enforce_fail_halt_enabled", "1")
            lc.rm.enforce = lambda now_ms=None: (_ for _ in ()).throw(
                RuntimeError("enforce-boom"))
            for _ in range(3):
                lc.risk_tick(NOW)
                if lc.rm.status == STATUS_HALTED:
                    break
            self.assertEqual(lc.rm.status, STATUS_HALTED)
            reason = lc.rm.db.execute(
                "SELECT value FROM canary_state WHERE key="
                "'halt_reason'").fetchone()
            self.assertIsNotNone(reason)
            self.assertIn("enforce", reason[0])

    def test_success_resets_counter(self):
        with tempfile.TemporaryDirectory() as td:
            lc = self._mk(td)
            lc._set_state("enforce_fail_halt_enabled", "1")
            real_enforce = lc.rm.enforce

            def boom(now_ms=None):
                raise RuntimeError("enforce-boom")

            lc.rm.enforce = boom
            lc.risk_tick(NOW)      # ardışık 1
            lc.risk_tick(NOW)      # ardışık 2
            lc.rm.enforce = real_enforce
            lc.risk_tick(NOW)      # BAŞARI → sayaç sıfır
            lc.rm.enforce = boom
            lc.risk_tick(NOW)      # ardışık 1 (2 değil)
            lc.risk_tick(NOW)      # ardışık 2 — eşik altı
            self.assertNotEqual(lc.rm.status, STATUS_HALTED,
                                "başarıdan sonra sayaç sıfırlanmalı")

    def test_risk_loop_failure_note_helper(self):
        """risk_tick'in TAMAMEN patlaması (enforce'a ulaşamadan) durumunda
        sayaç/yardımcı aynı sözleşmeyi izler."""
        with tempfile.TemporaryDirectory() as td:
            lc = self._mk(td)
            lc._set_state("enforce_fail_halt_enabled", "1")
            err = RuntimeError("tick-boom")
            for _ in range(3):
                lc._note_risk_loop_failure(err)
            self.assertEqual(lc.rm.status, STATUS_HALTED)
            rows = self._events(lc, "RISK_TICK_FAIL")
            self.assertEqual(len(rows), 3)


class TestR4ReadEntryPauseFailClosed(unittest.TestCase):
    """F4 — okunamayan DB'de 'duraklatılmamış' GÖSTERİLMEZ."""

    def test_missing_state_table_marks_unknown(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "not_a_canary.db")
            sqlite3.connect(p).close()       # boş dosya: tablo YOK
            out = read_entry_pause(p)
            # FIX ÖNCESİ: entry_paused=False (fail-open görünüm)
            self.assertIsNone(out["entry_paused"])
            self.assertIn("error", out)

    def test_non_db_file_marks_unknown(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "garbage.db")
            with open(p, "wb") as f:
                f.write(b"\x00garbage-not-sqlite")
            out = read_entry_pause(p)
            self.assertIsNone(out["entry_paused"])
            self.assertIn("error", out)

    def test_normal_db_unchanged(self):
        with tempfile.TemporaryDirectory() as td:
            lc = make_canary(td)
            out = read_entry_pause(lc.db_path)
            self.assertIs(out["entry_paused"], False)
            self.assertNotIn("error", out)
            self.assertIn("halt_state", out)

    def test_control_print_state_unknown_label(self):
        import canary_control
        st = {"db": "x.db", "exists": True, "entry_paused": None,
              "error": "test", "halt_state": None, "rm_status": None,
              "worker_pid": None, "pending_entries": []}
        buf = io.StringIO()
        with redirect_stdout(buf):
            canary_control._print_state(st)
        out = buf.getvalue()
        self.assertIn("BİLİNEMİYOR", out)


if __name__ == "__main__":
    unittest.main()
