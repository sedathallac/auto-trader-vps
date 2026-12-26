"""tests/test_entry_commission_probe_global_budget_20261226.py — global
IP budget + 3-calendar-month retention + UNRECONCILABLE zero-preservation.

FakeExchange + isolated SQLite only; no API/order.
"""
import datetime as _dt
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


class GlobalBudgetBase(unittest.TestCase):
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

    def _pos(self, pid):
        return self.lc.rm._pos(pid)

    def _make_unknown(self, count, symbols=None):
        base = list(self.ex.symbols)
        if symbols is None:
            symbols = [base[i % len(base)] for i in range(count)]
        ids = []
        for i, sym in enumerate(symbols):
            pid = self.lc.rm.open_position(
                sym, 1, 49.0, 100.0, T0 + 4 * H, 49.0 * EST_RATE, "UNKNOWN")
            self.lc._upsert_order(
                f"C281G{pid}", "ENTRY", sym, "FILLED", pos_id=pid,
                result={"clientOrderId": f"C281G{pid}", "symbol": sym,
                        "side": "BUY", "orderId": 810000 + pid,
                        "executedQty": "0.49", "avgPrice": "100.0",
                        "status": "FILLED", "updateTime": int(self.clock())})
            self.ex.trades.append({
                "time": int(self.clock()), "symbol": sym, "side": "BUY",
                "price": "100.0", "qty": "0.49", "commission": "0.049",
                "buyer": True, "orderId": 810000 + pid,
                "tradeId": 9000 + pid, "commissionAsset": "USDT",
                "positionSide": "BOTH"})
            ids.append(pid)
        return ids


class TestGlobalIPBudget(GlobalBudgetBase):
    def test_1_two_workers_separate_pending_share_ip_budget(self):
        """Iki worker (ayni DB/IP), farkli pending kayitlar: paylasilan
        60s agirlik butcesi asilmaz (eski per-process pencere asilirdi)."""
        _ = self._make_unknown(8)           # 8 farkli sembol -> 8 cagri
        # butce 10 weight = 2 cagri/pass
        self.lc.ENTRY_COMM_PROBE_WEIGHT_BUDGET_60S = 10
        before = self._ut_calls
        r1 = self.lc._probe_entry_commissions(self.clock(), owner="W1")
        r2 = self.lc._probe_entry_commissions(self.clock(), owner="W2")
        total = self._ut_calls - before
        # global 10 weight = 2 cagri toplam (ikisi toplam)
        self.assertLessEqual(total, 2,
                             "iki worker toplamda 60s butcesini asti")
        self.assertLessEqual(r1["calls"] + r2["calls"], 2)

    def test_2_two_workers_restart_shared_budget(self):
        """Worker restart olduktan sonra da ortak butce korunur (DB)."""
        _ = self._make_unknown(8)
        self.lc.ENTRY_COMM_PROBE_WEIGHT_BUDGET_60S = 10
        self.lc._probe_entry_commissions(self.clock(), owner="W1")
        used_after_w1 = self.lc.rm.probe_ip_budget_state(
            self.clock())["used"]
        self.assertEqual(used_after_w1, 10)   # 2 cagri x 5 weight
        # restart ayni DB
        self.lc.stop()
        self.lc = make_canary(self.tmp.name, self.ex)
        prime(self.lc)
        # DB ortak pencere restart'tan sonra da korunur
        used_after_restart = self.lc.rm.probe_ip_budget_state(
            self.clock())["used"]
        self.assertEqual(used_after_restart, 10)
        self.lc.ENTRY_COMM_PROBE_WEIGHT_BUDGET_60S = 10
        before_pass = self._ut_calls
        res = self.lc._probe_entry_commissions(
            self.clock() + 1_000, owner="W2")
        self.assertEqual(res["calls"], 0,
                         "restart sonrasi ortak butce asildi")
        self.assertEqual(self._ut_calls, before_pass)

    def test_3_header_high_defers_probe(self):
        """X-MBX-USED-WEIGHT-1M yuksekken probe defer eder."""
        _ = self._make_unknown(3)
        self.ex.last_used_weight_1m = 1500
        self.ex.last_used_weight_ts_ms = self.clock()
        n = self._ut_calls
        res = self.lc._probe_entry_commissions(self.clock())
        self.assertEqual(self._ut_calls, n, "header yuksekken sorgu yapildi")
        self.assertTrue(res.get("header_deferred"))
        self.assertEqual(res["calls"], 0)

    def test_4_header_missing_safe(self):
        """Header yoksa guvenli davranis: butce kurallari yine uygulanir."""
        _ = self._make_unknown(3)
        self.ex.last_used_weight_1m = None
        res = self.lc._probe_entry_commissions(self.clock())
        # header yok -> normal butce ile calisir (cokme yok)
        self.assertGreaterEqual(res["calls"], 0)
        self.assertIsNone(self.lc._probe_ip_header_used(self.clock()))

    def test_5_429_and_418_cooldown_defer(self):
        """429/418 cooldown aktifken probe defer eder (borsaya vurmaz)."""
        _ = self._make_unknown(2)
        self.ex._rate_cooldown_until_ms = self.clock() + 120_000
        n = self._ut_calls
        res = self.lc._probe_entry_commissions(self.clock())
        self.assertEqual(self._ut_calls, n)
        self.assertTrue(res.get("cooldown_deferred"))
        # cooldown bitince normal
        self.ex._rate_cooldown_until_ms = 0
        res2 = self.lc._probe_entry_commissions(self.clock() + 130_000)
        self.assertGreaterEqual(res2["calls"], 0)


class TestCalendarMonthRetention(GlobalBudgetBase):
    def test_6_three_calendar_months_month_lengths(self):
        """Uc takvim ayi: ay uzunluklari farkli (28-31 gun). Sabit 90 gun
        yanlis erken UNRECONCILABLE uretirdi."""
        # 2026-05-31 -> 3 ay geri = 2026-02-28 (28 gun!)
        # 2026-03-31 -> 3 ay geri = 2025-12-31
        # 2026-01-31 -> 3 ay geri = 2025-10-31
        cases = [
            (_dt.datetime(2026, 5, 31, tzinfo=_dt.timezone.utc),
             _dt.datetime(2026, 2, 28, tzinfo=_dt.timezone.utc)),
            (_dt.datetime(2026, 3, 31, tzinfo=_dt.timezone.utc),
             _dt.datetime(2025, 12, 31, tzinfo=_dt.timezone.utc)),
            (_dt.datetime(2026, 1, 31, tzinfo=_dt.timezone.utc),
             _dt.datetime(2025, 10, 31, tzinfo=_dt.timezone.utc)),
            (_dt.datetime(2026, 6, 15, tzinfo=_dt.timezone.utc),
             _dt.datetime(2026, 3, 15, tzinfo=_dt.timezone.utc)),
        ]
        for now, expect in cases:
            now_ms = int(now.timestamp() * 1000)
            got = self.lc._three_calendar_months_back_ms(now_ms)
            exp_ms = int(expect.timestamp() * 1000)
            self.assertEqual(got, exp_ms,
                             f"{now.date()} -> 3 ay geri uc ay")

    def test_7_calendar_cutoff_no_early_unreconcilable(self):
        """3 takvim ayi icindeki fill (92 gun olabilir) UNRECONCILABLE
        OLMAMALI; 3 ay oncesi olmali."""
        # 2026-05-31'den 2026-02-28'e: 92 gun. 3 ay > 90 gun.
        now = _dt.datetime(2026, 5, 31, tzinfo=_dt.timezone.utc)
        now_ms = int(now.timestamp() * 1000)
        fill_ts = int(_dt.datetime(2026, 2, 28, tzinfo=_dt.timezone.utc)
                      .timestamp() * 1000)   # exactly 3 calendar months
        cutoff = self.lc._entry_comm_history_cutoff(now_ms)
        self.assertEqual(cutoff, fill_ts)
        # fill cut-off'a esit -> UNRECONCILABLE DEGIL (>=)
        self.assertGreaterEqual(fill_ts, cutoff)
        # 1 gun once -> UNRECONCILABLE
        earlier = fill_ts - 86400_000
        self.assertLess(earlier, cutoff)

    def test_8_unreconcilable_does_not_zero_commission(self):
        """UNRECONCILABLE kaydi komisyonu SIFIRLAMAZ; tahmin/mevcut deger
        korunur, status UNKNOWN kalir."""
        ids = self._make_unknown(1)
        pid = ids[0]
        old_ts = T0 - 120 * 86400_000
        self.lc._db_execute(
            "UPDATE positions SET entry_ts=? WHERE pos_id=?", (old_ts, pid))
        self.lc._db_commit()
        row = self.lc._entry_order_row(pid)
        cid, rj = row
        r = json.loads(rj)
        r["updateTime"] = old_ts
        self.lc._db_execute(
            "UPDATE live_orders SET result=? WHERE client_id=?",
            (json.dumps(r), cid))
        self.lc._db_commit()
        before = self._pos(pid)["entry_comm"]
        res = self.lc._probe_entry_commissions(self.clock())
        self.assertIn(pid, res["unreconcilable"])
        after = self._pos(pid)["entry_comm"]
        self.assertEqual(after, before, "UNRECONCILABLE komisyonu degistirdi")
        self.assertNotEqual(after, 0.0, "UNRECONCILABLE komisyonu sifirladi")
        self.assertEqual(self._pos(pid)["entry_comm_status"], "UNKNOWN")


class TestHeaderAndCooldownClient(GlobalBudgetBase):
    def test_9_x_mbx_used_weight_header_captured(self):
        """Gerçek BinanceFuturesClient FakeSession ile X-MBX-USED-WEIGHT-1M
        header'ini yakalar (last_used_weight_1m)."""
        from canary_exchange import BinanceFuturesClient
        from tests.test_stage7_network_resilience_20261128 import (
            FakeResponse, FakeSession, FakeClockMs)

        clock = FakeClockMs()
        sess = FakeSession([FakeResponse(
            200, [{"symbol": "BTCUSDT"}],
            headers={"X-MBX-USED-WEIGHT-1M": "1234"})])
        c = BinanceFuturesClient("k", "s", session=sess, clock_ms=clock,
                                 sleep=lambda s: None)
        c.premium_index()
        self.assertEqual(c.last_used_weight_1m, 1234)
        self.assertIsNotNone(c.last_used_weight_ts_ms)

    def test_10_429_sets_cooldown_probe_defers(self):
        """Gerçek 429 yanıtı client cooldown'unu açar; probe cooldown
        içinde defer eder (borsaya vurmaz)."""
        from canary_exchange import BinanceFuturesClient, BinanceApiError
        from tests.test_stage7_network_resilience_20261128 import (
            FakeResponse, FakeSession, FakeClockMs)
        _ = self._make_unknown(2)
        clock = FakeClockMs(start_ms=self.clock())
        sess = FakeSession([FakeResponse(
            429, {"code": -1003, "msg": "way too many"},
            headers={"Retry-After": "60"})])
        c = BinanceFuturesClient("k", "s", session=sess, clock_ms=clock,
                                 sleep=lambda s: None)
        with self.assertRaises(BinanceApiError):
            c.premium_index()
        self.assertGreater(c._rate_cooldown_until_ms, clock())
        # probe'a bu istemciyi ver -> cooldown -> defer
        self.lc.exchange._rate_cooldown_until_ms = c._rate_cooldown_until_ms
        n = self._ut_calls
        res = self.lc._probe_entry_commissions(self.clock())
        self.assertEqual(self._ut_calls, n)
        self.assertTrue(res.get("cooldown_deferred"))

    def test_11_418_sets_long_cooldown(self):
        """418 (ban) benzeri uzun cooldown açar; probe defer eder."""
        from canary_exchange import BinanceFuturesClient, BinanceApiError
        from tests.test_stage7_network_resilience_20261128 import (
            FakeResponse, FakeSession, FakeClockMs)
        _ = self._make_unknown(1)
        clock = FakeClockMs(start_ms=self.clock())
        sess = FakeSession([FakeResponse(418, {"msg": "banned"})])
        c = BinanceFuturesClient("k", "s", session=sess, clock_ms=clock,
                                 sleep=lambda s: None)
        with self.assertRaises(BinanceApiError):
            c.premium_index()
        self.assertGreater(c._rate_cooldown_until_ms, clock())
        self.lc.exchange._rate_cooldown_until_ms = c._rate_cooldown_until_ms
        n = self._ut_calls
        res = self.lc._probe_entry_commissions(self.clock())
        self.assertEqual(self._ut_calls, n)
        self.assertTrue(res.get("cooldown_deferred"))


class TestReviewFixes(GlobalBudgetBase):
    def test_12_reserve_rereads_shared_header_inside_tx(self):
        """Review fix: pass basindaki header dusukken baska worker yeni
        yuksek header yazarsa reserve (BEGIN IMMEDIATE icinde) yeniden
        okur -> header_high defer."""
        _ = self._make_unknown(2)
        # pass basi dusuk header
        self.ex.last_used_weight_1m = 10
        self.ex.last_used_weight_ts_ms = self.clock()
        # eski yuksek header'i pass basindan once DB'ye yaz (baska worker)
        self.lc.rm.probe_ip_note_used_weight(1500, self.clock())
        res = self.lc.rm.probe_ip_reserve(
            self.clock(), 5, "W1", 60,
            header_weight=10, header_hard_cap=1000)
        self.assertFalse(res["reserved"])
        self.assertEqual(res["reason"], "header_high")

    def test_13_claimed_by_other_does_not_consume_quota(self):
        """Review fix: claim basarisiz olunca shared quota weight
        tuketilmez."""
        _ = self._make_unknown(1)
        pid = 1
        # baska worker (aynı DB, farkli baglanti) claim etmis
        c = self.lc.rm.probe_claim(pid, "OTHER", self.clock())
        self.assertTrue(c["claimed"])
        before = self.lc.rm.probe_ip_budget_state(self.clock())["used"]
        self.lc._probe_entry_commissions(self.clock(), owner="W1")
        after = self.lc.rm.probe_ip_budget_state(self.clock())["used"]
        self.assertEqual(after, before,
                         "claimed-by-other iterasyonu quota tuketti")

    def test_14_cancel_claim_does_not_increase_attempt_count(self):
        """Review fix: budget deferred -> claim geri alinir, attempt_count
        artmaz; pozisyon sonraki pass'te due kalir."""
        _ = self._make_unknown(1)
        pid = 1
        c = self.lc.rm.probe_claim(pid, "W1", self.clock())
        self.assertTrue(c["claimed"])
        before = self.lc.rm.probe_get(pid)["attempt_count"]
        self.lc.rm.probe_cancel_claim(pid, "W1", self.clock())
        st = self.lc.rm.probe_get(pid)
        self.assertEqual(st["attempt_count"], before - 1)
        self.assertIsNone(st["claim_owner"])
        # sonraki pass'te hemen due (next_retry_at < now)
        self.assertIn(pid, self.lc.rm.probe_due_ids(self.clock()))

    def test_15_estimated_fee_final_state_not_confirmed(self):
        """Review fix: exit fee kaniti tahminse final_state CONFIRMED
        yazilmaz (ESTIMATED_FEE)."""
        ids = self._make_unknown(1)
        pid = ids[0]
        pos = self.lc.rm._pos(pid)
        self.lc._record_exit_audit_final(
            pos, 100.0, 0.0245, 0.0, "ESTIMATED", self.clock())
        rows = self.lc.rm.get_exit_audit(pid)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["final_state"], "ESTIMATED_FEE")
        # kanit CONFIRMED ise CONFIRMED yazilir
        self.lc._record_exit_audit_final(
            pos, 100.0, 0.049, 0.0, "CONFIRMED", self.clock())
        rows = self.lc.rm.get_exit_audit(pid)
        self.assertEqual(rows[0]["final_state"], "CONFIRMED")


if __name__ == "__main__":
    unittest.main()
