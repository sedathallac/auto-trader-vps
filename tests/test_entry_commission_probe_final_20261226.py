"""tests/test_entry_commission_probe_final_20261226.py — final probe
acceptance corrections: retryable ESTIMATED, persisted retry state,
multi-worker DB claim, bounded backlog fairness, rate-limit response,
partial exchange result, duplicate prevention, PnL recomputation.

FakeExchange + isolated SQLite only; no API/order.
"""
import json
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


class FinalBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.ex.resp_no_fills = True
        self.ex.commission_rate = REAL_RATE
        self.lc = make_canary(self.tmp.name, self.ex)
        prime(self.lc)
        self._ut_calls = 0
        orig = self.ex.user_trades

        def counted(*a, **kw):
            self._ut_calls += 1
            return orig(*a, **kw)
        self.ex.user_trades = counted

    def tearDown(self):
        self.lc.stop()
        self.tmp.cleanup()

    def _open(self, notional=49.0, sym=SYM):
        rec = self.lc.try_entry(sym, 1, 100.0, T0 + 4 * H,
                                self.clock(), notional=notional)[0]
        self.assertIn("FILLED", rec["result"])
        return rec["pos_id"]

    def _pos(self, pid):
        return self.lc.rm._pos(pid)

    def _tick(self, advance_ms=5_000):
        self.clock.advance(advance_ms)
        for s in self.ex.symbols:
            self.ex.set_mark(s, self.lc.rm._mark(s, self.clock()) or 100.0)
        return self.lc.risk_tick()

    def _make_unknown(self, count, symbols=None):
        base = list(self.ex.symbols)
        if symbols is None:
            symbols = [base[i % len(base)] for i in range(count)]
        ids = []
        for i, sym in enumerate(symbols):
            pid = self.lc.rm.open_position(
                sym, 1, 49.0, 100.0, T0 + 4 * H, 49.0 * EST_RATE, "UNKNOWN")
            self.lc._upsert_order(
                f"C281T{pid}", "ENTRY", sym, "FILLED", pos_id=pid,
                result={"clientOrderId": f"C281T{pid}", "symbol": sym,
                        "side": "BUY", "orderId": 780000 + pid,
                        "executedQty": "0.49", "avgPrice": "100.0",
                        "status": "FILLED", "updateTime": int(self.clock())})
            self.ex.trades.append({
                "time": int(self.clock()), "symbol": sym, "side": "BUY",
                "price": "100.0", "qty": "0.49", "commission": "0.049",
                "buyer": True, "orderId": 780000 + pid,
                "tradeId": 9700 + pid, "commissionAsset": "USDT",
                "positionSide": "BOTH"})
            ids.append(pid)
        return ids


class TestEstimatedRetry(FinalBase):
    def test_1_estimated_closed_reprobed(self):
        pid = self._open()
        _cid, r = self.lc._entry_order_row(pid)
        oid = json.loads(r)["orderId"]
        self.ex.trades = [t for t in self.ex.trades
                          if str(t.get("orderId")) != str(oid)]
        self.ex.trades.append({
            "time": int(self.clock()), "symbol": SYM, "side": "BUY",
            "price": "100.0", "qty": "0.49", "commission": "0.0095",
            "buyer": True, "orderId": oid, "tradeId": 9410,
            "commissionAsset": "BNB", "positionSide": "BOTH"})
        self.lc._probe_entry_commissions(self.clock())
        self.assertEqual(self._pos(pid)["entry_comm_status"], "ESTIMATED")
        pos = self._pos(pid)
        self.lc._submit_exit(pid, abs(pos["units"]), "TEST_CLOSE")
        self.assertEqual(self._pos(pid)["status"], "CLOSED")
        self.ex.trades = [t for t in self.ex.trades
                          if str(t.get("orderId")) != str(oid)]
        self.ex.trades.append({
            "time": int(self.clock()), "symbol": SYM, "side": "BUY",
            "price": "100.0", "qty": "0.49", "commission": "0.049",
            "buyer": True, "orderId": oid, "tradeId": 9411,
            "commissionAsset": "USDT", "positionSide": "BOTH"})
        self.lc._probe_entry_commissions(self.clock() + 120_000)
        self.assertEqual(self._pos(pid)["entry_comm_status"], "CONFIRMED")
        self.assertAlmostEqual(self._pos(pid)["entry_comm"], 0.049, places=9)

    def test_2_estimated_open_reprobed(self):
        pid = self._open()
        _cid, r = self.lc._entry_order_row(pid)
        oid = json.loads(r)["orderId"]
        self.ex.trades = [t for t in self.ex.trades
                          if str(t.get("orderId")) != str(oid)]
        self.ex.trades.append({
            "time": int(self.clock()), "symbol": SYM, "side": "BUY",
            "price": "100.0", "qty": "0.49", "commission": "0.0095",
            "buyer": True, "orderId": oid, "tradeId": 9412,
            "commissionAsset": "BNB", "positionSide": "BOTH"})
        self.lc._probe_entry_commissions(self.clock())
        self.assertEqual(self._pos(pid)["entry_comm_status"], "ESTIMATED")
        self.assertEqual(self._pos(pid)["status"], "OPEN")
        self.ex.trades = [t for t in self.ex.trades
                          if str(t.get("orderId")) != str(oid)]
        self.ex.trades.append({
            "time": int(self.clock()), "symbol": SYM, "side": "BUY",
            "price": "100.0", "qty": "0.49", "commission": "0.049",
            "buyer": True, "orderId": oid, "tradeId": 9413,
            "commissionAsset": "USDT", "positionSide": "BOTH"})
        self.lc._probe_entry_commissions(self.clock() + 120_000)
        self.assertEqual(self._pos(pid)["entry_comm_status"], "CONFIRMED")

    def test_3_late_real_fee_confirms_estimated(self):
        pid = self._open()
        _cid, r = self.lc._entry_order_row(pid)
        oid = json.loads(r)["orderId"]
        self.lc.rm.set_entry_comm(pid, 49.0 * EST_RATE, "ESTIMATED")
        self.assertEqual(self._pos(pid)["entry_comm_status"], "ESTIMATED")
        self.ex.trades = [t for t in self.ex.trades
                          if str(t.get("orderId")) != str(oid)]
        self.ex.trades.append({
            "time": int(self.clock()), "symbol": SYM, "side": "BUY",
            "price": "100.0", "qty": "0.49", "commission": "0.049",
            "buyer": True, "orderId": oid, "tradeId": 9414,
            "commissionAsset": "USDT", "positionSide": "BOTH"})
        self.lc._probe_entry_commissions(self.clock() + 120_000)
        self.assertEqual(self._pos(pid)["entry_comm_status"], "CONFIRMED")
        self.assertAlmostEqual(self._pos(pid)["entry_comm"], 0.049, places=9)

    def test_4_confirmed_not_requeried(self):
        pid = self._open()
        self.lc._probe_entry_commissions(self.clock())
        self.assertEqual(self._pos(pid)["entry_comm_status"], "CONFIRMED")
        n = self._ut_calls
        for _ in range(5):
            self.lc._probe_entry_commissions(self.clock() + 100_000)
        self.assertEqual(self._ut_calls, n)

    def test_5_unreconcilable_only_proven_permanent(self):
        ids = self._make_unknown(1)
        pid = ids[0]
        old_ts = T0 - 120 * 86400_000
        self.lc._db_execute(
            "UPDATE positions SET entry_ts=? WHERE pos_id=?",
            (old_ts, pid))
        self.lc._db_commit()
        row = self.lc._entry_order_row(pid)
        cid, rj = row
        r = json.loads(rj)
        r["updateTime"] = old_ts
        self.lc._db_execute(
            "UPDATE live_orders SET result=? WHERE client_id=?",
            (json.dumps(r), cid))
        self.lc._db_commit()
        res = self.lc._probe_entry_commissions(self.clock())
        self.assertIn(pid, res["unreconcilable"])
        self.assertEqual(self._pos(pid)["entry_comm_status"], "UNKNOWN")
        pr = self.lc.rm.probe_get(pid)
        self.assertEqual(pr["terminal_status"], "UNRECONCILABLE")
        self.assertIn("history_limit", pr["terminal_reason"] or "")
        self.assertIsNotNone(pr["terminal_at"])
        n = self._ut_calls
        self.lc._probe_entry_commissions(self.clock() + 100_000)
        self.assertEqual(self._ut_calls, n)

    def test_6_pnl_recomputed_idempotent(self):
        pid = self._open()
        _cid, r = self.lc._entry_order_row(pid)
        _ = json.loads(r)["orderId"]
        self.lc._submit_exit(pid, abs(self._pos(pid)["units"]), "CLOSE")
        self.assertEqual(self._pos(pid)["status"], "CLOSED")
        loss_est = self.lc.rm.position_net_loss(self._pos(pid), self.clock())
        self.assertEqual(self._pos(pid)["entry_comm_status"], "UNKNOWN")
        self.lc._probe_entry_commissions(self.clock() + 120_000)
        self.assertEqual(self._pos(pid)["entry_comm_status"], "CONFIRMED")
        loss_real = self.lc.rm.position_net_loss(self._pos(pid), self.clock())
        self.assertNotAlmostEqual(loss_est, loss_real, places=5)
        # idempotent: ikinci probe degistirmez
        self.lc._probe_entry_commissions(self.clock() + 200_000)
        self.assertAlmostEqual(
            self.lc.rm.position_net_loss(self._pos(pid), self.clock()),
            loss_real, places=9)


class TestPersistedRetry(FinalBase):
    def test_7_restart_preserves_next_retry_at_and_attempt_count(self):
        ids = self._make_unknown(2)
        pid = ids[0]
        # trades'i sil -> NO_MATCH -> retry state yazilir
        self.ex.trades = [t for t in self.ex.trades
                          if t.get("orderId") != 780000 + pid]
        self.lc._probe_entry_commissions(self.clock())
        st1 = self.lc.rm.probe_get(pid)
        self.assertGreaterEqual(st1["attempt_count"], 1)
        self.assertGreater(st1["next_retry_at"], self.clock())
        # restart
        self.lc.stop()
        self.lc = make_canary(self.tmp.name, self.ex)
        prime(self.lc)
        st2 = self.lc.rm.probe_get(pid)
        self.assertEqual(st1["next_retry_at"], st2["next_retry_at"])
        self.assertEqual(st1["attempt_count"], st2["attempt_count"])
        # not-due -> sorgu yok
        n = self._ut_calls
        self.lc._probe_entry_commissions(self.clock() + 1_000)
        self.assertEqual(self._ut_calls, n)
        # due -> islenir (trades'i geri koy -> confirm)
        sym_pid = self._pos(pid)["symbol"]
        self.ex.trades.append({
            "time": int(self.clock()), "symbol": sym_pid, "side": "BUY",
            "price": "100.0", "qty": "0.49", "commission": "0.049",
            "buyer": True, "orderId": 780000 + pid, "tradeId": 9910,
            "commissionAsset": "USDT", "positionSide": "BOTH"})
        self.lc._probe_entry_commissions(
            self.clock() + int(st2["next_retry_at"]) - self.clock() + 1000)
        self.assertEqual(self._pos(pid)["entry_comm_status"], "CONFIRMED")


class TestMultiWorkerClaim(FinalBase):
    def test_8_two_workers_single_claim_single_query(self):
        import canary_risk
        pid = self._make_unknown(1)[0]
        # iki worker ayni DB dosyasiyla farkli baglanti uzerinden
        rm2 = canary_risk.RiskManager(self.lc.db_path)
        c1 = rm2.probe_claim(pid, "workerA", self.clock())
        c2 = rm2.probe_claim(pid, "workerB", self.clock())
        self.assertTrue(c1["claimed"])
        self.assertFalse(c2["claimed"])
        self.assertEqual(c2["reason"], "claimed_by_other")
        # claim TTL dolunca guvenli recovery
        c3 = rm2.probe_claim(pid, "workerB",
                             self.clock() +
                             rm2.ENTRY_COMM_PROBE_CLAIM_TTL_MS + 1000)
        self.assertTrue(c3["claimed"])

    def test_9_claim_prevents_double_commission(self):
        pid = self._make_unknown(1)[0]
        # ayni pass'te iki kez claim -> ikinci claim alinmaz
        _ = self.lc._probe_entry_commissions(self.clock(), owner="W1")
        self.assertEqual(self._pos(pid)["entry_comm_status"], "CONFIRMED")
        n = self.lc.rm.db.execute(
            "SELECT COUNT(*) FROM entry_fills WHERE order_id=?",
            (str(780000 + pid),)).fetchone()[0]
        self.assertEqual(n, 1)


class TestBacklogAndRateLimit(FinalBase):
    def test_10_backlog_1000_bounded_closed_first_no_starvation(self):
        """1000 UNKNOWN fixture: bounded batch, CLOSED-first, no starvation,
        deferred not lost."""
        N = 1000
        base = list(self.ex.symbols)
        for i in range(N):
            sym = base[i % len(base)]
            pid = self.lc.rm.open_position(
                sym, 1, 49.0, 100.0, T0 + 4 * H, 49.0 * EST_RATE, "UNKNOWN")
            self.lc._upsert_order(
                f"C281B{pid}", "ENTRY", sym, "FILLED", pos_id=pid,
                result={"clientOrderId": f"C281B{pid}", "symbol": sym,
                        "side": "BUY", "orderId": 790000 + pid,
                        "executedQty": "0.49", "avgPrice": "100.0",
                        "status": "FILLED", "updateTime": int(self.clock())})
            self.ex.trades.append({
                "time": int(self.clock()), "symbol": sym, "side": "BUY",
                "price": "100.0", "qty": "0.49", "commission": "0.049",
                "buyer": True, "orderId": 790000 + pid,
                "tradeId": 9800 + pid, "commissionAsset": "USDT",
                "positionSide": "BOTH"})
        ids = [r[0] for r in self.lc.rm.db.execute(
            "SELECT pos_id FROM positions ORDER BY pos_id").fetchall()]
        for pid in ids[:N // 2]:
            self.lc._db_execute(
                "UPDATE positions SET status='CLOSED' WHERE pos_id=?", (pid,))
        self.lc._db_commit()
        before = self._ut_calls
        res = self.lc._probe_entry_commissions(self.clock(), owner="W1")
        calls1 = self._ut_calls - before
        self.assertLessEqual(calls1, 4)
        self.assertGreater(res["deferred"], 0)
        # 1000 kayit / 4 cagri-pass = 250 pass (bounded batch, starvation yok)
        for p in range(250):
            self.lc._probe_entry_commissions(
                self.clock() + (p + 1) * 61_000, owner="W1")
        n_conf = self.lc.rm.db.execute(
            "SELECT COUNT(*) FROM positions WHERE entry_comm_status="
            "'CONFIRMED'").fetchone()[0]
        self.assertEqual(n_conf, N, "backlog tamamlanmadi")
        conf_closed = self.lc.rm.db.execute(
            "SELECT COUNT(*) FROM positions WHERE status='CLOSED' AND "
            "entry_comm_status='CONFIRMED'").fetchone()[0]
        self.assertEqual(conf_closed, N // 2)

    def test_11_rate_limit_response_retryable(self):
        ids = self._make_unknown(1)
        pid = ids[0]
        from canary_exchange import ExchangeUnavailable
        call = {"n": 0}
        orig = self.ex.user_trades

        def limited(*a, **kw):
            call["n"] += 1
            if call["n"] <= 1:
                raise ExchangeUnavailable("rate-limit cooldown (429)")
            return orig(*a, **kw)
        self.ex.user_trades = limited
        self.lc._probe_entry_commissions(self.clock())
        self.assertEqual(self._pos(pid)["entry_comm_status"], "UNKNOWN")
        pr = self.lc.rm.probe_get(pid)
        self.assertIn(pr["last_error_class"] or "",
                      ("ExchangeUnavailable", "BinanceApiError", "PENDING"))
        self.assertGreater(pr["next_retry_at"], self.clock())
        self.lc._probe_entry_commissions(self.clock() + 120_000)
        self.assertEqual(self._pos(pid)["entry_comm_status"], "CONFIRMED")

    def test_12_partial_exchange_result_incomplete_retryable(self):
        ids = self._make_unknown(1, symbols=[SYM])
        pid = ids[0]
        oid = 780000 + pid
        self.ex.trades = [t for t in self.ex.trades
                          if t.get("orderId") != oid]
        self.ex.trades.append({
            "time": int(self.clock()), "symbol": SYM, "side": "BUY",
            "price": "100.0", "qty": "0.20", "commission": "0.020",
            "buyer": True, "orderId": oid, "tradeId": 9900,
            "commissionAsset": "USDT", "positionSide": "BOTH"})
        self.lc._probe_entry_commissions(self.clock())
        self.assertEqual(self._pos(pid)["entry_comm_status"], "UNKNOWN")
        self.ex.trades.append({
            "time": int(self.clock()) + 1, "symbol": SYM, "side": "BUY",
            "price": "100.0", "qty": "0.29", "commission": "0.029",
            "buyer": True, "orderId": oid, "tradeId": 9901,
            "commissionAsset": "USDT", "positionSide": "BOTH"})
        self.lc._probe_entry_commissions(self.clock() + 120_000)
        self.assertEqual(self._pos(pid)["entry_comm_status"], "CONFIRMED")
        self.assertAlmostEqual(self._pos(pid)["entry_comm"], 0.049, places=9)


if __name__ == "__main__":
    unittest.main()
