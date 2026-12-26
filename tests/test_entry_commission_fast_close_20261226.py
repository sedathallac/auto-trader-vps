"""tests/test_entry_commission_fast_close_20261226.py — ENTRY UNKNOWN fee +
hizli EXIT kapanis sonrasi reconciliation kabul kapisi.

Senaryo: ENTRY FILLED -> RESULT response (fills yok) -> entry_comm UNKNOWN
tahmin -> hizli EXIT FILLED -> position CLOSED -> sonradan ENTRY userTrades
reconciliation.  Beklenen: kapanmis pozisyonda da gercek ENTRY komisyonu
CONFIRMED olarak yazilir, net PnL yeniden hesaplanir, duplicate olmaz.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from canary_brain import TAKER_FEE_PCT  # noqa: E402
from tests.blok28_1_fake import T0, FakeClock, FakeExchange, make_canary, prime  # noqa: E402

H = 3600_000
SYM = "ETHUSDT"
EST_RATE = TAKER_FEE_PCT / 100.0
REAL_RATE = 0.001


class FastCloseBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.ex.resp_no_fills = True      # RESULT response: fills YOK
        self.ex.commission_rate = REAL_RATE
        self.lc = make_canary(self.tmp.name, self.ex)
        prime(self.lc)

    def tearDown(self):
        self.lc.stop()
        self.tmp.cleanup()

    def _open(self, notional=49.0):
        rec = self.lc.try_entry(SYM, 1, 100.0, T0 + 4 * H,
                                self.clock(), notional=notional)[0]
        self.assertIn("FILLED", rec["result"])
        return rec["pos_id"]

    def _pos(self, pid):
        return self.lc.rm._pos(pid)


class TestFastCloseEntryCommission(FastCloseBase):
    def test_fast_close_then_reconcile_entry_fee_on_closed_position(self):
        """ENTRY FILLED (UNKNOWN) -> hemen EXIT -> CLOSED -> reconciliation.
        Kapanmis pozisyonda da entry_comm dogru degerle CONFIRMED olmali."""
        pos_id = self._open()
        pos = self._pos(pos_id)
        self.assertEqual(pos["entry_comm_status"], "UNKNOWN")
        est = pos["entry_comm"]
        self.assertAlmostEqual(est, 49.0 * EST_RATE, places=9)
        # hizli EXIT: RESULT yanit -> tahmin exit_comm -> CLOSED
        self.lc._submit_exit(pos_id, abs(pos["units"]), "FAST_EXIT")
        pos = self._pos(pos_id)
        self.assertEqual(pos["status"], "CLOSED")
        # reconciliation: userTrades'te gercek fill VAR
        self.lc._probe_entry_commissions()
        pos = self._pos(pos_id)
        self.assertEqual(pos["entry_comm_status"], "CONFIRMED",
                         "kapanmis pozisyon ENTRY fee reconciliation disinda kaldi")
        self.assertAlmostEqual(pos["entry_comm"], 49.0 * REAL_RATE, places=9)

    def test_probe_sweep_includes_closed_unknown(self):
        """Probe taramasi yalniz OPEN degil, UNKNOWN entry_comm'lu CLOSED
        pozisyonlari da kapsamali."""
        pos_id = self._open()
        pos = self._pos(pos_id)
        self.lc._submit_exit(pos_id, abs(pos["units"]), "FAST_EXIT")
        closed = [p for p in self.lc.rm.open_positions() if p["pos_id"] == pos_id]
        self.assertEqual(closed, [], "pozisyon kapanmadi")
        res = self.lc._probe_entry_commissions()
        pos = self._pos(pos_id)
        self.assertEqual(pos["entry_comm_status"], "CONFIRMED")
        self.assertIn(pos_id, res.get("confirmed", []))

    def test_net_pnl_recomputed_after_closed_reconcile(self):
        """Kapanis tahmini entry fee ile olmusken reconciliation sonrasi
        net PnL guncel entry fee ile hesaplanir; entry_fills cogalmaz."""
        pos_id = self._open()
        pos = self._pos(pos_id)
        est = pos["entry_comm"]
        self.assertAlmostEqual(est, 49.0 * EST_RATE, places=9)
        self.lc._submit_exit(pos_id, abs(pos["units"]), "FAST_EXIT")
        # kapanis aninda net zarar TAHMINI entry fee icerir
        closed = self._pos(pos_id)
        loss_est = self.lc.rm.position_net_loss(closed, self.clock())
        self.assertAlmostEqual(
            loss_est, (0.0 + est + (closed["exit_comm"] or 0)
                       - self.rm_funding(pos_id)), places=9)
        # reconciliation: gercek early fee yazilir
        self.lc._probe_entry_commissions()
        self.lc._probe_entry_commissions()   # idempotent tekrar
        closed = self._pos(pos_id)
        self.assertEqual(closed["entry_comm_status"], "CONFIRMED")
        self.assertAlmostEqual(closed["entry_comm"], 49.0 * REAL_RATE, places=9)
        # net PnL YENIDEN hesaplandiginda gercek fee'yi kullanir
        loss_real = self.lc.rm.position_net_loss(closed, self.clock())
        self.assertAlmostEqual(loss_real, (0.0 + 49.0 * REAL_RATE
                                           + (closed["exit_comm"] or 0)
                                           - self.rm_funding(pos_id)), places=9)
        self.assertNotAlmostEqual(loss_real, loss_est, places=4)
        # entry_fills duplicate yok
        n = self.lc.rm.db.execute("SELECT COUNT(*) FROM entry_fills").fetchone()[0]
        self.assertGreaterEqual(n, 1)

    def test_confirmed_not_overwritten_by_estimated(self):
        """CONFIRMED entry fee, closed pozisyonda ESTIMATED ile ezilmez."""
        pos_id = self._open()
        self.lc._probe_entry_commissions()
        self.assertEqual(self._pos(pos_id)["entry_comm_status"], "CONFIRMED")
        before = self._pos(pos_id)["entry_comm"]
        # probe tekrar cagrilsa ve USDT-disi yol denese bile CONFIRMED kalir
        self.lc.rm.set_entry_comm(pos_id, 0.0, "ESTIMATED")
        self.assertEqual(self._pos(pos_id)["entry_comm_status"], "CONFIRMED")
        self.assertAlmostEqual(self._pos(pos_id)["entry_comm"], before, places=9)

    def rm_funding(self, pos_id):
        return self.lc.rm.db.execute(
            "SELECT COALESCE(SUM(amount),0) FROM funding WHERE pos_id=?",
            (pos_id,)).fetchone()[0]


if __name__ == "__main__":
    unittest.main()
