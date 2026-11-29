"""CANARY MASTER AŞAMA 4 (P1) 2026-11-28 — ACCOUNT GATE KONFIG
AYRISTIRMASI VE AUDIT KALICILIĞI testleri.

Yalnızca BU aşamanın YENİ senaryoları (önceki paketler TEKRAR
ÇALIŞTIRILMAZ — Aşama 10 tam suite istisnası):

S4-A — konfig ayrıştırma NaN/Infinity/negatif:
  canary_runner._cfg_float("nan"/"inf"/"-inf") float() BAŞARISIZ OLMAZ →
  NaN tampon kapıya ulaşınca `avail < IM + NaN` HER ZAMAN False → İKİ
  marjin kontrolü de SESSİZ GEÇİYORDU (fail-OPEN — kaynakta yeniden
  üretildi: NaN buffer ile PASS). Negatif tampon kontrolü etkisizleştirir;
  negatif max_age geçersiz konfigi sessizce kabul eder. Düzeltme iki
  katman: (1) runner _cfg_int/_cfg_float sonlu/minimum doğrulaması,
  (2) AccountRiskGate kurucu savunması (geçersiz → None + AG_CONFIG_INVALID
  → güvenli varsayılan BLOCK).

S4-B — audit kalıcılığı:
  AccountGateDecision.audit her değerlendirmede kuruluyordu ama
  check_order BLOCK'ta yalnız OrderRejected(message) fırlatıyordu — audit
  dict (bakiye/bracket/envanter/güncellik kanıtı) HİÇBİR YERE yazılmıyordu.
  Düzeltme: her kapı kararının katı JSON kaydı risk_events tablosuna
  yazılır (ACCOUNT_GATE_BLOCK / ACCOUNT_GATE_PASS) — NaN/Infinity içeren
  alanlar strict-JSON-güvenli biçime dönüştürülür.

Düzenek: FakeTransport (tests/test_canary_account_adapter) + gerçek
RiskManager (izole TemporaryDirectory DB). Gerçek Binance YOK; ağ
izolasyonu koşu katmanında: unshare -Urn (bkz. aşama raporu).
"""
import json
import math
import os
import sys
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_account_risk_gate import (  # noqa: E402
    AccountRiskGate, AccountGateDecision, AG_CONFIG_INVALID,
    AG_FRESHNESS_THRESHOLD_UNCONFIGURED, AG_MARGIN_BUFFER_UNCONFIGURED)
from canary_risk import RiskManager, OrderRejected  # noqa: E402
from canary_runner import _cfg_int, _cfg_float  # noqa: E402
from tests.test_blok_b1_account_risk_gate import (  # noqa: E402
    _gate, _pass_responses, FakeRm, NOW, MAX_AGE, BUFFER)

NAN = float("nan")
INF = float("inf")


# ---------------------------------------------------------------------------
# S4-A — kapı kurucu savunması (geçersiz konfig → BLOCK, sessiz geçiş YOK)
# ---------------------------------------------------------------------------

class TestGateConfigValidation(unittest.TestCase):
    """Geçersiz eşik değerleri kapıya NE olursa olsun güvenli varsayılan
    BLOCK üretir (fail-closed) — kurucu katmanı runner'dan bağımsızdır."""

    def _blocked_with(self, **kw):
        g = _gate(**kw)
        d = g.evaluate(symbol="BTCUSDT", direction=1, notional=100.0,
                       rm=g._rm, now_ms=NOW)
        return d

    # 1) NaN tampon — ESKİ DAVRANIŞ: her iki marjin kontrolü sessiz GEÇER
    def test_nan_buffer_blocks(self):
        d = self._blocked_with(margin_buffer_usdt=NAN)
        self.assertFalse(d.passed)
        self.assertTrue(any(r.startswith(AG_CONFIG_INVALID) for r in d.reasons),
                        d.reasons)
        # ikame: None muamelesi → yapılandırılmamış da görünür (BLOCK)
        self.assertIn(AG_MARGIN_BUFFER_UNCONFIGURED, " | ".join(d.reasons))

    # 2) +Infinity tampon — eskiden sessiz BLOCK'tu ama GEÇERSİZ konfig
    #    olarak işaretlenmiyordu (operatör hatası görünmezdi); düzeltmede
    #    None'a çevrilir → yapılandırılmamış dalı da tetiklenir
    def test_inf_buffer_blocks_flagged_invalid(self):
        d = self._blocked_with(margin_buffer_usdt=INF)
        self.assertFalse(d.passed)
        self.assertTrue(any(r.startswith(AG_CONFIG_INVALID) for r in d.reasons))
        self.assertIn(AG_MARGIN_BUFFER_UNCONFIGURED,
                      " | ".join(d.reasons))

    # 3) -Infinity tampon
    def test_neg_inf_buffer_blocks(self):
        d = self._blocked_with(margin_buffer_usdt=-INF)
        self.assertFalse(d.passed)
        self.assertTrue(any(r.startswith(AG_CONFIG_INVALID) for r in d.reasons))

    # 4) negatif tampon — ESKİ DAVRANIŞ: kontrol etkisiz (avail < IM - X)
    def test_negative_buffer_blocks(self):
        d = self._blocked_with(margin_buffer_usdt=-5000.0)
        self.assertFalse(d.passed)
        self.assertTrue(any(r.startswith(AG_CONFIG_INVALID) for r in d.reasons))

    # 5) negatif max_age — eskiden geçersiz konfig sessizce kabul
    def test_negative_max_age_blocks(self):
        d = self._blocked_with(max_age_ms=-1)
        self.assertFalse(d.passed)
        self.assertTrue(any(r.startswith(AG_CONFIG_INVALID) for r in d.reasons))
        self.assertIn(AG_FRESHNESS_THRESHOLD_UNCONFIGURED,
                      " | ".join(d.reasons))

    # 6) True==1 sahte-tamsayı (Aşama 2 disiplini) → geçersiz
    def test_bool_max_age_invalid(self):
        d = self._blocked_with(max_age_ms=True)
        self.assertFalse(d.passed)
        self.assertTrue(any(r.startswith(AG_CONFIG_INVALID) for r in d.reasons))

    # 7) float max_age (tamsayı ms beklenir) → geçersiz
    def test_float_max_age_invalid(self):
        d = self._blocked_with(max_age_ms=5000.0)
        self.assertFalse(d.passed)
        self.assertTrue(any(r.startswith(AG_CONFIG_INVALID) for r in d.reasons))

    # 8) REGRESYON — geçerli konfig davranışı DEĞİŞMEZ (PASS kalır)
    def test_valid_config_still_passes(self):
        g = _gate()
        d = g.evaluate(symbol="BTCUSDT", direction=1, notional=100.0,
                       rm=g._rm, now_ms=NOW)
        self.assertTrue(d.passed, d.reasons)
        self.assertFalse(any(r.startswith(AG_CONFIG_INVALID) for r in d.reasons))
        # 0 geçerli sınırdır (aşırı katı ama güvenli yön)
        g0 = _gate(max_age_ms=0)
        d0 = g0.evaluate(symbol="BTCUSDT", direction=1, notional=100.0,
                         rm=g0._rm, now_ms=NOW)
        self.assertFalse(d0.passed)   # yaş 950ms > 0 → STALE (fail-closed)
        self.assertFalse(any(r.startswith(AG_CONFIG_INVALID)
                             for r in d0.reasons))

    # 9) geçersiz konfig denetim kaydında GÖRÜNÜR (sessiz düzelme yok)
    def test_invalid_config_visible_in_audit(self):
        d = self._blocked_with(margin_buffer_usdt=NAN)
        self.assertIn("config_invalid", d.audit)
        self.assertTrue(d.audit["config_invalid"])


# ---------------------------------------------------------------------------
# S4-A — runner konfig ayrıştırıcıları (module-level, test edilebilir)
# ---------------------------------------------------------------------------

class TestRunnerCfgParsing(unittest.TestCase):

    def test_cfg_float_nonfinite_none(self):
        logs = []
        log = logs.append
        for raw in ("nan", "NaN", "inf", "-inf", "Infinity", "-Infinity"):
            with mock.patch.dict(os.environ,
                                 {"X_TEST_BUF": raw}, clear=False):
                self.assertIsNone(
                    _cfg_float("X_TEST_BUF", log=log, minimum=0), raw)
        self.assertEqual(len(logs), 6)          # her red kayda geçti
        self.assertTrue(all("X_TEST_BUF" in l["error"] for l in logs))
        self.assertTrue(all(l["kind"] == "ACCOUNT_GATE_CONFIG" for l in logs))

    def test_cfg_float_valid_and_minimum(self):
        with mock.patch.dict(os.environ, {"X_TEST_BUF": "50.5"}):
            self.assertEqual(_cfg_float("X_TEST_BUF", minimum=0), 50.5)
        with mock.patch.dict(os.environ, {"X_TEST_BUF": "-1"}):
            self.assertIsNone(_cfg_float("X_TEST_BUF", log=lambda r: None,
                                         minimum=0))

    def test_cfg_float_garbage_unset_empty(self):
        for raw in (None, "", "  ", "abc"):
            env = {} if raw is None else {"X_TEST_BUF": raw}
            with mock.patch.dict(os.environ, env, clear=False):
                os.environ.pop("X_TEST_BUF", None) if raw is None else None
                self.assertIsNone(_cfg_float("X_TEST_BUF"))

    def test_cfg_int_negative_none(self):
        logs = []
        with mock.patch.dict(os.environ, {"X_TEST_AGE": "-5"}):
            self.assertIsNone(_cfg_int("X_TEST_AGE", log=logs.append,
                                       minimum=0))
        self.assertEqual(len(logs), 1)
        with mock.patch.dict(os.environ, {"X_TEST_AGE": "30000"}):
            self.assertEqual(_cfg_int("X_TEST_AGE", minimum=0), 30000)

    def test_cfg_int_garbage(self):
        with mock.patch.dict(os.environ, {"X_TEST_AGE": "abc"}):
            self.assertIsNone(_cfg_int("X_TEST_AGE", log=lambda r: None))


# ---------------------------------------------------------------------------
# S4-B — audit kalıcılığı (check_order → risk_events)
# ---------------------------------------------------------------------------

class TestAuditPersistence(unittest.TestCase):

    def _rm(self, td):
        import pathlib
        return RiskManager(str(pathlib.Path(td) / "risk.db"))

    def _events(self, rm):
        rows = rm.db.execute(
            "SELECT kind, detail FROM risk_events").fetchall()
        return rows

    # 1) BLOCK → OrderRejected + kalıcı ACCOUNT_GATE_BLOCK kaydı
    def test_block_persists_audit_event(self):
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            rm = self._rm(td)
            rm.account_gate = _gate(max_age_ms=None)   # eşik yok → BLOCK
            # EK AŞAMA C (K3) fixture onarımı (2026-11-29): check_order
            # artık YEREL kontrolleri ÖNCE yapar — gate-BLOCK yolunu
            # test etmek için yerel durum geçerli olmalı (mark taze);
            # yoksa reddi yerel FAIL_CLOSED verir, kapı hiç çağrılmaz
            rm.update_mark("BTCUSDT", 96000.0, NOW)
            with self.assertRaises(OrderRejected):
                rm.check_order("BTCUSDT", 1, 100.0, now_ms=NOW)
            rows = self._events(rm)
            self.assertEqual(len(rows), 1)
            kind, detail = rows[0]
            self.assertEqual(kind, "ACCOUNT_GATE_BLOCK")
            rec = json.loads(detail)                  # strict JSON parse
            self.assertFalse(rec["passed"])
            self.assertTrue(any(AG_FRESHNESS_THRESHOLD_UNCONFIGURED in r
                                for r in rec["reasons"]))
            self.assertIn("notional", rec["audit"])

    # 2) PASS → kalıcı ACCOUNT_GATE_PASS kaydı + emir zinciri devam eder
    def test_pass_persists_audit_event(self):
        import tempfile
        resp = _pass_responses()
        resp["/fapi/v2/positionRisk"] = [
            dict(r, positionAmt="0", maintMargin="0")
            for r in resp["/fapi/v2/positionRisk"]]
        with tempfile.TemporaryDirectory() as td:
            rm = self._rm(td)
            rm.account_gate = _gate(responses=resp)
            rm.update_mark("BTCUSDT", 96000.0, NOW)
            res = rm.check_order("BTCUSDT", 1, 100.0, now_ms=NOW)
            self.assertTrue(res["allowed"])
            rows = self._events(rm)
            kinds = [k for k, _ in rows]
            self.assertIn("ACCOUNT_GATE_PASS", kinds)
            rec = json.loads(
                [d for k, d in rows if k == "ACCOUNT_GATE_PASS"][0])
            self.assertTrue(rec["passed"])
            # denetim kanıtı alanları kalıcı (bakiye/bracket/güncellik)
            self.assertIn("available_balance", rec["audit"])
            self.assertIn("account_data_age_ms", rec["audit"])

    # 3) NaN içeren audit → strict JSON (allow_nan=False) yazılır;
    #    NaN/Infinity alanları bilgi kaybıyla DEĞİL, etiketli string olarak
    def test_audit_nan_sanitized_strict_json(self):
        import tempfile

        class StubGate:
            def evaluate(self, symbol, direction, notional, rm, now_ms):
                return AccountGateDecision(
                    True, (), (),
                    {"available_balance": NAN, "total_cross_wallet": INF,
                     "total_cross_un_pnl": -INF, "candidate_im": 5.0})

        with tempfile.TemporaryDirectory() as td:
            rm = self._rm(td)
            rm.account_gate = StubGate()
            rm.update_mark("BTCUSDT", 96000.0, NOW)
            rm.check_order("BTCUSDT", 1, 100.0, now_ms=NOW)
            _, detail = self._events(rm)[0]
            # strict ayrıştırıcı geçerli JSON görür
            rec = json.loads(detail,
                             parse_constant=lambda c: (_ for _ in ()).throw(
                                 ValueError(f"strict JSON: {c}")))
            a = rec["audit"]
            self.assertEqual(a["available_balance"], "NaN")
            self.assertEqual(a["total_cross_wallet"], "Infinity")
            self.assertEqual(a["total_cross_un_pnl"], "-Infinity")
            self.assertEqual(a["candidate_im"], 5.0)

    # 4) audit GÜVENLİĞİ — kimlik bilgisi/transport alanı TAŞIMAZ
    #    (alan adları beyaz liste: key/secret/headers/signature YASAK)
    def test_audit_no_credentials(self):
        d = _gate().evaluate(symbol="BTCUSDT", direction=1, notional=100.0,
                             rm=FakeRm(), now_ms=NOW)
        blob = json.dumps(d.audit, default=str).lower()
        for banned in ("key", "secret", "signature", "header", "password",
                       "token"):
            self.assertNotIn(banned, blob)

    # 5) safe_json çıktısı her zaman strict-JSON serileştirilebilir
    def test_safe_json_strict(self):
        d = AccountGateDecision(
            False, ("x",), ("w",), {"v": NAN, "n": None, "l": [INF, 1]})
        s = d.safe_json()
        json.dumps(s, allow_nan=False)              # ValueError ATMAMALI
        rec = json.loads(s)
        self.assertFalse(rec["passed"])
        self.assertEqual(rec["audit"]["v"], "NaN")


if __name__ == "__main__":
    unittest.main()
