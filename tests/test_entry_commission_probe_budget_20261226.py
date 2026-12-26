"""tests/test_entry_commission_probe_budget_20261226.py - probe kisitlari.
1) risk_tick 5sn'de bir calissa bile her seferinde userTrades sorgusu YOK.
2) CLOSED bekleyen UNKNOWN komisyonlar uzlastirilir; CONFIRMED/ESTIMATED
   yeniden sorgulanmaz.
3) Probe risk dongusunu geciktirmez (sleep yok) ve API weight butcesini
   asmaz.
FakeExchange + izole SQLite; gercek API/emir YOK.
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


class ProbeBudgetBase(unittest.TestCase):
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

    def _open(self, notional=49.0):
        rec = self.lc.try_entry(SYM, 1, 100.0, T0 + 4 * H,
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


class TestProbeFrequency(ProbeBudgetBase):
    def test_1_five_second_ticks_no_repeat_user_trades(self):
        """5sn'lik 12 tick (60s) -> 60s kadansindan once tekrar sorgu YOK."""
        _ = self._open()
        self._tick(61_000)
        before = self._ut_calls
        for _ in range(10):
            self._tick(5_000)
        self.assertEqual(self._ut_calls, before,
                         "5sn tick'lerde userTrades tekrar cagirildi")

    def test_2_confirmed_not_requeried_on_later_ticks(self):
        """CONFIRMED olan pozisyon sonraki 60s pass'lerde sorgulanmaz."""
        pid = self._open()
        self._tick(61_000)
        pos = self._pos(pid)
        self.assertEqual(pos["entry_comm_status"], "CONFIRMED")
        n = self._ut_calls
        for _ in range(10):
            self._tick(61_000)
        self.assertEqual(self._ut_calls, n,
                         "CONFIRMED pozisyon yeniden sorgulandi")

    def test_3_estimated_is_retryable(self):
        """ESTIMATED (USDT-disi) artik retryable: gercek fee bulunana kadar
        kuyrukta kalir (next_retry_at gelince tekrar sorgulanir)."""
        pid = self._open()
        _cid, r = self.lc._entry_order_row(pid)
        oid = json.loads(r)["orderId"]
        self.ex.trades = [t for t in self.ex.trades
                          if str(t.get("orderId")) != str(oid)]
        self.ex.trades.append({
            "time": int(self.clock()), "symbol": SYM, "side": "BUY",
            "price": "100.0", "qty": "0.49", "commission": "0.0095",
            "buyer": True, "orderId": oid, "tradeId": 9400,
            "commissionAsset": "BNB", "positionSide": "BOTH"})
        self._tick(61_000)
        self.assertEqual(self._pos(pid)["entry_comm_status"], "ESTIMATED")
        n = self._ut_calls
        # next_retry_at dolmadan (30sn < 60sn backoff) sorgu YOK
        self._tick(30_000)
        self.assertEqual(self._ut_calls, n)
        # next_retry_at gecince retryable ESTIMATED tekrar sorgulanir
        for _ in range(30):
            self._tick(61_000)
        self.assertGreater(self._ut_calls, n,
                           "ESTIMATED retryable kuyrukta kalmali")


class TestProbeBudget(ProbeBudgetBase):
    def _make_unknown_positions(self, count, symbols=None):
        """DB'de UNKNOWN entry_comm + entry order kaydı olan pozisyonlar.
        symbols verilmezse her pozisyon FARKLI sembol alir (sembol
        gruplamasi tek sorguya indirger; butce testleri benzersiz
        sembol ister)."""
        if symbols is None:
            # FakeExchange'de 8 sembol var; yeterli degilse dongu
            base = list(self.ex.symbols)
            symbols = [base[i % len(base)] for i in range(count)]
        ids = []
        for i, sym in enumerate(symbols):
            pid = self.lc.rm.open_position(
                sym, 1, 49.0, 100.0, T0 + 4 * H, 49.0 * EST_RATE, "UNKNOWN")
            self.lc._upsert_order(
                f"C281TEST{pid}", "ENTRY", sym, "FILLED", pos_id=pid,
                result={"clientOrderId": f"C281TEST{pid}", "symbol": sym,
                        "side": "BUY", "orderId": 770000 + pid,
                        "executedQty": "0.49", "avgPrice": "100.0",
                        "status": "FILLED", "updateTime": int(self.clock())})
            self.ex.trades.append({
                "time": int(self.clock()), "symbol": sym, "side": "BUY",
                "price": "100.0", "qty": "0.49",
                "commission": "0.049", "buyer": True,
                "orderId": 770000 + pid, "tradeId": 9600 + pid,
                "commissionAsset": "USDT", "positionSide": "BOTH"})
            ids.append(pid)
        return ids

    def test_4_per_pass_call_cap(self):
        """6 UNKNOWN (farkli sembol) -> tek pass'te max 4 userTrades cagrisi."""
        _ = self._make_unknown_positions(6)
        before = self._ut_calls
        res = self.lc._probe_entry_commissions(self.clock())
        self.assertLessEqual(self._ut_calls - before, 4)
        self.assertLessEqual(res["calls"], 4)
        self.assertGreaterEqual(res["deferred"], 2)

    def test_5_weight_budget_60s_not_exceeded(self):
        """Kayan 60s agirlik butcesi (20) asilmaz -> toplam cagri <= 4."""
        _ = self._make_unknown_positions(6)
        self.lc.ENTRY_COMM_PROBE_WEIGHT_BUDGET_60S = 20
        before = self._ut_calls
        self.lc._probe_entry_commissions(self.clock())
        self.lc._probe_entry_commissions(self.clock() + 1_000)
        self.assertLessEqual(self._ut_calls - before, 4)

    def test_6_time_budget_deferred_counted(self):
        """Butce dolunca kalan pozisyonlar deferred; cagri yapilmaz."""
        _ = self._make_unknown_positions(3)
        self.lc.ENTRY_COMM_PROBE_WEIGHT_BUDGET_60S = 5  # tek cagri
        res = self.lc._probe_entry_commissions(self.clock())
        self.assertEqual(res["calls"], 1)
        self.assertEqual(res["deferred"], 2)

    def test_7_closed_pending_processed_first(self):
        """CLOSED bekleyen UNKNOWN once taramada (oncelikli)."""
        ids = self._make_unknown_positions(2)
        pid_closed, pid_open = ids[0], ids[1]
        # ids[0] CLOSED (live_positions satiri + status)
        self.lc._db_execute(
            "UPDATE positions SET status='CLOSED', exit_px=100.0, "
            "exit_ts=? WHERE pos_id=?", (int(self.clock()), pid_closed))
        self.lc._db_execute(
            "INSERT OR REPLACE INTO live_positions (pos_id, symbol, "
            "protection_status, exit_status, updated_ts) VALUES "
            "(?,?,?,?,?)",
            (pid_closed, SYM, "PROTECTED", "EXIT_CONFIRMED",
             int(self.clock())))
        self.lc._db_commit()
        # butce 1 cagri -> CLOSED once islenir, OPEN deferred
        self.lc.ENTRY_COMM_PROBE_WEIGHT_BUDGET_60S = 5
        self.lc._probe_entry_commissions(self.clock())
        self.assertEqual(self._pos(pid_closed)["entry_comm_status"],
                         "CONFIRMED")
        self.assertEqual(self._pos(pid_open)["entry_comm_status"],
                         "UNKNOWN")

    def test_8_non_blocking_no_sleep(self):
        """Probe risk_tick icinde gercek saat sleep'i cagirmaz."""
        import time
        _ = self._make_unknown_positions(3)
        real_sleep = time.sleep
        calls = []

        def spy(d):
            calls.append(d)
            return real_sleep(0)
        time.sleep = spy
        try:
            t0 = time.time()
            self.lc._probe_entry_commissions(self.clock())
            dt = time.time() - t0
        finally:
            time.sleep = real_sleep
        self.assertLess(dt, 1.0)
        self.assertEqual([c for c in calls if c >= 1], [])

    def test_9_deferred_picked_next_pass(self):
        """Butce dolan pozisyon sonraki pass'te islenir, kaybolmaz."""
        ids = self._make_unknown_positions(2)
        self.lc.ENTRY_COMM_PROBE_WEIGHT_BUDGET_60S = 5
        self.lc._probe_entry_commissions(self.clock())
        st = [self._pos(p)["entry_comm_status"] for p in ids]
        self.assertEqual(st.count("CONFIRMED"), 1)
        self.lc.ENTRY_COMM_PROBE_WEIGHT_BUDGET_60S = 60
        self.lc._probe_entry_commissions(self.clock() + 61_000)
        st = [self._pos(p)["entry_comm_status"] for p in ids]
        self.assertEqual(st.count("CONFIRMED"), 2)

    def test_10_duplicate_probe_no_double_fee(self):
        """Ayni pass tekrar calisirsa entry_fills cogalmaz."""
        _ = self._open()
        self.lc._probe_entry_commissions(self.clock())
        n1 = self.lc.rm.db.execute(
            "SELECT COUNT(*) FROM entry_fills").fetchone()[0]
        self.lc._probe_entry_commissions(self.clock() + 1000)
        self.lc._probe_entry_commissions(self.clock() + 2000)
        n2 = self.lc.rm.db.execute(
            "SELECT COUNT(*) FROM entry_fills").fetchone()[0]
        self.assertEqual(n1, n2)

    def test_11_restart_closed_pending_reconciled(self):
        """Restart sonrasi CLOSED+UNKNOWN pozisyon probe ile tamamlanir."""
        pid = self._open()
        _cid, r = self.lc._entry_order_row(pid)
        oid = json.loads(r)["orderId"]
        self.ex.trades = [t for t in self.ex.trades
                          if str(t.get("orderId")) != str(oid)]
        # hizli kapat
        pos = self._pos(pid)
        self.lc._submit_exit(pid, abs(pos["units"]), "FAST_CLOSE")
        self.assertEqual(self._pos(pid)["status"], "CLOSED")
        # fill'i geri koy (gecmis)
        self.ex.trades.append({
            "time": int(self.clock()), "symbol": SYM, "side": "BUY",
            "price": "100.0", "qty": "0.49", "commission": "0.049",
            "buyer": True, "orderId": oid, "tradeId": 9500,
            "commissionAsset": "USDT", "positionSide": "BOTH"})
        # restart
        self.lc.stop()
        self.lc = make_canary(self.tmp.name, self.ex)
        prime(self.lc)
        self.lc._probe_entry_commissions(self.clock())
        pos = self._pos(pid)
        self.assertEqual(pos["status"], "CLOSED")
        self.assertEqual(pos["entry_comm_status"], "CONFIRMED")
        self.assertAlmostEqual(pos["entry_comm"], 0.049, places=9)


if __name__ == "__main__":
    unittest.main()
