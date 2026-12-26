"""tests/test_decision_provenance_20261226.py — karar provenance + exit audit."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from tests.blok28_1_fake import T0, FakeClock, FakeExchange, make_canary, prime  # noqa: E402

H = 3600_000
SYM = "ETHUSDT"


class TestProvenanceHash(unittest.TestCase):
    def test_hash_deterministic_and_changes_on_value(self):
        import canary_decision_provenance as p
        rows = [[T0, "1", "2", "0.5", "1.5", "10", T0 + 300000]]
        h1 = p.canonical_bars_hash(rows, 300000)
        h2 = p.canonical_bars_hash(rows, 300000)
        self.assertEqual(h1, h2)
        rows2 = [[T0, "1", "2", "0.5", "1.6", "10", T0 + 300000]]
        self.assertNotEqual(h1, p.canonical_bars_hash(rows2, 300000))

    def test_build_provenance_fields(self):
        import canary_decision_provenance as p
        rows = [[T0, "1", "2", "0.5", "1.5", "10", T0 + 300000]]
        rec = p.build_provenance("D1", "SC1", SYM, "5m", T0, T0 + 300000,
                                 rows, 300000, retrieval_ts=T0 + 400000,
                                 manifest_version=2)
        for k in ("decision_id", "cycle_id", "symbol", "timeframe",
                  "bar_open_ts", "bar_close_ts", "market_data_source",
                  "retrieval_ts", "data_freshness_ms", "source_hash",
                  "missing", "manifest_version", "strategy_version",
                  "feature_snapshot_ref"):
            self.assertIn(k, rec, k)
        self.assertEqual(rec["decision_id"], "D1")
        self.assertEqual(rec["timeframe"], "5m")
        self.assertEqual(rec["missing"], False)
        self.assertEqual(rec["data_freshness_ms"], 100000)

    def test_missing_rows_flag(self):
        import canary_decision_provenance as p
        rec = p.build_provenance("D2", "SC2", SYM, "5m", None, None,
                                 [], 300000)
        self.assertTrue(rec["missing"])


class ExitAuditBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.ex.resp_no_fills = True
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


class TestExitAudit(ExitAuditBase):
    def test_exit_audit_row_complete_fields(self):
        pos_id = self._open()
        pos = self.lc.rm._pos(pos_id)
        self.lc._submit_exit(pos_id, abs(pos["units"]), "TEST_REASON")
        rows = self.lc.rm.get_exit_audit(pos_id)
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual(r["symbol"], SYM)
        self.assertEqual(r["exit_reason"], "TEST_REASON")
        self.assertEqual(r["side"], "SELL")
        # RESULT yaniti exit fee'yi TAHMIN uretir -> final_state dogru
        # sekilde ESTIMATED_FEE (kanit yoksa CONFIRMED yazilmaz).
        self.assertIn(r["final_state"], ("CONFIRMED", "ESTIMATED_FEE"))
        for key in ("requested_qty", "executed_qty", "remaining_qty",
                    "avg_exit_price", "realized_pnl", "commission",
                    "funding", "net_realized_pnl", "created_at",
                    "submitted_at", "confirmed_at", "exchange_order_id"):
            self.assertIn(key, r, key)
        self.assertEqual(r["remaining_qty"], 0.0)
        self.assertIsNotNone(r["exit_client_id"])

    def test_exit_reason_and_client_id_persist_after_restart(self):
        pos_id = self._open()
        pos = self.lc.rm._pos(pos_id)
        self.lc._submit_exit(pos_id, abs(pos["units"]), "HYP031_HOLDING_EXIT")
        lp = self.lc._live_pos_row(pos_id)
        self.assertEqual(lp["exit_reason"], "HYP031_HOLDING_EXIT")
        cid = lp["exit_client_id"]
        self.assertTrue(cid.startswith("C281X"))
        # restart: same DB read
        self.lc.stop()
        self.lc = make_canary(self.tmp.name, self.ex)
        self.assertEqual(self.lc._live_pos_row(pos_id)["exit_client_id"], cid)

    def test_exit_comm_status_confirmed_vs_estimated(self):
        pos_id = self._open()
        pos = self.lc.rm._pos(pos_id)
        self.lc._submit_exit(pos_id, abs(pos["units"]), "TEST")
        p = self.lc.rm._pos(pos_id)
        self.assertIn(p["exit_comm_status"], ("CONFIRMED", "ESTIMATED"))
        self.assertGreater(p["exit_comm"], 0)


class TestFeeLedgerContract(unittest.TestCase):
    """RiskManager exit audit + exit_comm_status idempotency."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        import canary_risk
        self.rm = canary_risk.RiskManager(
            os.path.join(self.tmp.name, "rm.db"))

    def tearDown(self):
        self.tmp.cleanup()

    def test_exit_audit_idempotent_and_partial_update(self):
        self.rm.note_exit_audit(1, "C281X1n1", symbol="ETHUSDT",
                                exit_reason="A", requested_qty=1.0,
                                created_at=100)
        self.rm.note_exit_audit(1, "C281X1n1", executed_qty=0.4,
                                remaining_qty=0.6, final_state="PARTIAL")
        rows = self.rm.get_exit_audit(1)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["exit_reason"], "A")
        self.assertAlmostEqual(rows[0]["executed_qty"], 0.4)
        self.assertAlmostEqual(rows[0]["remaining_qty"], 0.6)

    def test_set_exit_comm_confirmed_not_overwritten(self):
        self.rm.open_position("ETHUSDT", 1, 49.0, 100.0, 1, 0.0, "UNKNOWN")
        pid = 1
        self.assertEqual(self.rm.set_exit_comm(pid, 0.0245, "UNKNOWN"), True)
        self.assertEqual(self.rm.set_exit_comm(pid, 0.049, "CONFIRMED"), True)
        self.assertEqual(self.rm.set_exit_comm(pid, 0.001, "ESTIMATED"), False)
        self.assertEqual(self.rm._pos(pid)["exit_comm_status"], "CONFIRMED")
        self.assertAlmostEqual(self.rm._pos(pid)["exit_comm"], 0.049)


if __name__ == "__main__":
    unittest.main()
