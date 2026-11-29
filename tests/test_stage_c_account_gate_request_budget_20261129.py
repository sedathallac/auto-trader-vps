"""CANARY MASTER EK AŞAMA C (K3) 2026-11-29 — ACCOUNT GATE REST
ÇAĞRI SIRASI VE RATE BÜTÇESİ testleri.

Dış inceleme K3: check_order, AccountGate'in 7 isteklik REST
baseline'ını YEREL kontrollerden ÖNCE çekiyordu — yerel koşullardan
zaten reddedilecek her aday için gereksiz REST ağırlığı (beyin aynı
barda çok aday önerince çarpanlı). Düzeltme: yerel-önce sıralama +
gate SONRA + nihai yerel yeniden kontrol (TOCTOU). Kapı atlanmaz,
fail-closed korunur, risk limitleri değişmez.

Yalnızca BU aşamanın YENİ senaryoları. Ağ YOK (FakeTransport).
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_account_risk_gate import (  # noqa: E402
    AccountRiskGate, AccountGateDecision)
from canary_risk import (  # noqa: E402
    RiskManager, OrderRejected, MAX_OPEN_POSITIONS,
    MAX_POSITION_NOTIONAL, MAX_TOTAL_NOTIONAL,
    MAX_POSITION_NET_LOSS, MAX_CANARY_NET_LOSS)
from tests.test_canary_account_adapter import FakeTransport  # noqa: E402
from tests.test_canary_account_model import T_REQ  # noqa: E402
from tests.test_blok_b1_account_risk_gate import (  # noqa: E402
    _pass_responses, BRACKETS)

NOW = T_REQ + 2_000
MAX_AGE = 5_000
BUFFER = 50.0

ENDPOINTS = [
    "/fapi/v1/accountConfig",
    "/fapi/v2/account",
    "/fapi/v3/account",
    "/fapi/v3/balance",
    "/fapi/v2/positionRisk",
    "/fapi/v1/openOrders",
    "/fapi/v1/openAlgoOrders",
]


def _rm_gate(td, responses=None, fail=None):
    """Gerçek RiskManager + gerçek AccountRiskGate + FakeTransport.
    Varsayılan yanıtlar flat-envanter (blok_b1 kalıbı: gerçek rm'nin
    boş defteriyle mutabakat → PASS yolu)."""
    import pathlib
    if responses is None:
        responses = _pass_responses()
        responses = dict(responses)
        responses["/fapi/v2/positionRisk"] = [
            dict(r, positionAmt="0", maintMargin="0")
            for r in responses["/fapi/v2/positionRisk"]]
    rm = RiskManager(str(pathlib.Path(td) / "risk.db"))
    transport = FakeTransport(responses, fail=fail)
    rm.account_gate = AccountRiskGate(
        transport, brackets_by_symbol=BRACKETS,
        max_age_ms=MAX_AGE, margin_buffer_usdt=BUFFER,
        clock_ms=lambda: NOW)
    return rm, transport


class LocalFirstOrderingTests(unittest.TestCase):
    """K3 zorunlu davranışlar — sıralama ve istek sayısı."""

    def test_locally_rejected_candidate_makes_no_rest_calls(self):
        """Yerel risk kontrolünden reddedilen aday (notional 150 > 100)
        → HİÇ REST çağrısı YOK (eski kod 7 istek çekiyordu)."""
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            rm, transport = _rm_gate(td)
            rm.update_mark("BTCUSDT", 96000.0, NOW)
            with self.assertRaises(OrderRejected) as cm:
                rm.check_order("BTCUSDT", 1, 150.0, now_ms=NOW)
            self.assertIn("pozisyon notional", str(cm.exception))
            self.assertEqual(transport.calls, [])

    def test_locally_passing_candidate_gate_runs_full_baseline(self):
        """Yerel kontrollerden geçen aday → AccountGate yine ÇALIŞIYOR
        (SON güvenlik kapısı; 7 endpoint, belgelenmiş sıra)."""
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            rm, transport = _rm_gate(td)
            rm.update_mark("BTCUSDT", 96000.0, NOW)
            res = rm.check_order("BTCUSDT", 1, 100.0, now_ms=NOW)
            self.assertTrue(res["allowed"])
            self.assertEqual(transport.calls, ENDPOINTS)

    def test_second_candidate_rejected_locally_no_extra_rest(self):
        """Çok aday senaryosu: ilk giriş tam boyutla doldu → ikinci aday
        toplam-notional kapısından YEREL olarak reddedilir; ek REST
        YOK (istek sayısı ölçülür — cache'siz tasarımda geçen her aday
        kendi TAZE baseline'ını alır, reddedilen hiç almaz)."""
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            rm, transport = _rm_gate(td)
            rm.update_mark("BTCUSDT", 96000.0, NOW)
            rm.update_mark("ETHUSDT", 3000.0, NOW)
            # 1. aday: submit_order içi TEK check_order → 1×7 istek
            # (mevcut atomiklik tasarımı; canary_live try_entry akışı
            # ayrıca kendi check_order'ını çağırır)
            rm.submit_order("BTCUSDT", 1, 100.0, 96000.0, now_ms=NOW)
            self.assertEqual(len(transport.calls), len(ENDPOINTS))
            # 2. aday: toplam notional 100+100 > 100 → YEREL red, ek REST YOK
            with self.assertRaises(OrderRejected) as cm:
                rm.check_order("ETHUSDT", 1, 100.0, now_ms=NOW)
            self.assertIn("toplam notional", str(cm.exception))
            self.assertEqual(len(transport.calls), len(ENDPOINTS))

    def test_toctou_recheck_after_gate_rejects_stale_state(self):
        """REST gecikmesi boyunca defter değişirse (başka giriş) nihai
        YEREL yeniden kontrol reddeder — stale ara durumla ikinci emir
        gönderilmez. Kapı PASS dönerken bile."""
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            rm, transport = _rm_gate(td)
            rm.update_mark("BTCUSDT", 96000.0, NOW)
            rm.update_mark("ETHUSDT", 3000.0, NOW)
            real_gate = rm.account_gate
            called = {"n": 0}

            def spy_evaluate(**kw):
                called["n"] += 1
                # gate REST süresince başka bir giriş deftere yazıldı
                # (doğrudan open_position — check_order çağırmaz)
                rm.open_position("ETHUSDT", 1, 100.0, 3000.0, NOW)
                return AccountGateDecision(True, (), (), {})

            real_gate.evaluate = spy_evaluate
            with self.assertRaises(OrderRejected) as cm:
                rm.check_order("BTCUSDT", 1, 100.0, now_ms=NOW)
            self.assertEqual(called["n"], 1)      # kapı ÇAĞRILDI (PASS)
            self.assertIn("toplam notional", str(cm.exception))
            # REST çağrısı yapılmadı (spy kararı üretti) — sıralama kanıtı:
            # reddi YEREL yeniden kontrolden geldi, kapı atlanmadı
            self.assertEqual(transport.calls, [])


class GateFailClosedTests(unittest.TestCase):
    """K3 madde 4-10: kapı atlanmaz, fail-open yok, veri taze."""

    def test_endpoint_error_fail_closed(self):
        """Account endpoint hatası (401/-2015) → bileşen eksik → BLOCK
        (fail-closed; 429/418 transport soğuması da aynı yola düşer)."""
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            rm, transport = _rm_gate(td, fail={"/fapi/v3/balance"})
            rm.update_mark("BTCUSDT", 96000.0, NOW)
            with self.assertRaises(OrderRejected) as cm:
                rm.check_order("BTCUSDT", 1, 100.0, now_ms=NOW)
            self.assertIn("ACCOUNT_GATE", str(cm.exception))

    def test_every_order_gets_fresh_baseline_no_stale_cache(self):
        """Cache YOK: her geçen aday TAZE baseline ister. İlk çağrı
        geçer; ikinci çağrıda balance bozulursa → BLOCK (stale/bozuk
        snapshot'la ikinci emir gönderilmez)."""
        import tempfile
        with tempfile.TemporaryDirectory() as td:
            rm, transport = _rm_gate(td)
            rm.update_mark("BTCUSDT", 96000.0, NOW)
            self.assertTrue(rm.check_order(
                "BTCUSDT", 1, 100.0, now_ms=NOW)["allowed"])
            self.assertEqual(len(transport.calls), len(ENDPOINTS))
            transport.fail = {"/fapi/v3/balance"}
            with self.assertRaises(OrderRejected) as cm:
                rm.check_order("BTCUSDT", 1, 100.0, now_ms=NOW)
            self.assertIn("ACCOUNT_GATE", str(cm.exception))
            # ikinci çağrı KENDİ baseline'ını çekti (cache yok kanıtı)
            self.assertEqual(len(transport.calls), 2 * len(ENDPOINTS))

    def test_risk_limits_unchanged(self):
        """Aşama risk sınırlarını DEĞİŞTİRMEDİ (sabit doğrulama)."""
        self.assertEqual(MAX_OPEN_POSITIONS, 2)
        self.assertEqual(MAX_POSITION_NOTIONAL, 100)
        self.assertEqual(MAX_TOTAL_NOTIONAL, 100)
        self.assertEqual(MAX_POSITION_NET_LOSS, 5)
        self.assertEqual(MAX_CANARY_NET_LOSS, 10)


if __name__ == "__main__":
    unittest.main()
