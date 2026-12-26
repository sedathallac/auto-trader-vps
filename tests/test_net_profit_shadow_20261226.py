"""tests/test_net_profit_shadow_20261226.py — SHADOW net-profit exit modulu.

OFF varsayilan; SHADOW emir uretmez; mevcut EXIT'e mudahale etmez.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tests.blok28_1_fake import T0, FakeClock, FakeExchange, make_canary, prime  # noqa: E402

H = 3600_000
SYM = "ETHUSDT"


class ShadowBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.ex.resp_no_fills = True
        self.lc = make_canary(self.tmp.name, self.ex)
        prime(self.lc)
        os.environ.pop("CANARY_NET_PROFIT_EXIT_MODE", None)

    def tearDown(self):
        os.environ.pop("CANARY_NET_PROFIT_EXIT_MODE", None)
        self.lc.stop()
        self.tmp.cleanup()

    def _open(self, notional=49.0):
        rec = self.lc.try_entry(SYM, 1, 100.0, T0 + 4 * H,
                                self.clock(), notional=notional)[0]
        self.assertIn("FILLED", rec["result"])
        return rec["pos_id"]


class TestShadowOFF(ShadowBase):
    def test_off_default_no_audit_and_no_order(self):
        pos_id = self._open()
        n_posts_before = len(self.ex.post_calls)
        res = self.lc._net_profit_shadow_tick(self.clock())
        self.assertEqual(res, [])
        self.assertEqual(len(self.ex.post_calls), n_posts_before)
        self.assertFalse(self.lc._net_profit_shadow_enabled())
        # pozisyon acik kaldi, exit_status dokunulmadi
        lp = self.lc._live_pos_row(pos_id)
        self.assertEqual(lp["exit_status"], "NONE")
        self.assertEqual(self.lc.rm._pos(pos_id)["status"], "OPEN")

    def test_shadow_enabled_no_order_no_exit(self):
        pos_id = self._open()
        os.environ["CANARY_NET_PROFIT_EXIT_MODE"] = "shadow"
        self.ex.set_mark(SYM, 120.0)  # karli
        n_posts_before = len(self.ex.post_calls)
        rows = self.lc._net_profit_shadow_tick(self.clock())
        self.assertEqual(len(rows), 1)
        self.assertEqual(len(self.ex.post_calls), n_posts_before)
        self.assertEqual(self.lc.rm._pos(pos_id)["status"], "OPEN")
        lp = self.lc._live_pos_row(pos_id)
        self.assertEqual(lp["exit_status"], "NONE")
        for key in ("symbol", "position_side", "entry_price", "mark_price",
                    "exchange_qty", "unrealized_pnl", "accrued_funding",
                    "entry_commission", "estimated_exit_commission",
                    "spread", "slippage_estimate", "estimated_net_pnl",
                    "threshold", "decision", "decision_reason",
                    "timestamp_ms", "policy_version_id"):
            self.assertIn(key, rows[0], key)

    def test_insufficient_data_not_positive(self):
        pos_id = self._open()
        os.environ["CANARY_NET_PROFIT_EXIT_MODE"] = "shadow"
        # mark yok → evaluate_position mark=None
        import canary_net_profit_shadow as nps
        pos = self.lc.rm._pos(pos_id)
        rec = nps.evaluate_position(self.lc, pos, None, self.clock())
        self.assertEqual(rec["decision"], "INSUFFICIENT_DATA")
        self.assertIsNone(rec["estimated_net_pnl"])


if __name__ == "__main__":
    unittest.main()
