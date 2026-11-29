"""CANARY MASTER EK AŞAMA D (K14) 2026-11-29 — RATE SCHEDULER
İMKÂNSIZ AĞIRLIKTA SONSUZ BEKLEME testleri.

Dış inceleme K14: istek ağırlığı scheduler bütçesinden büyükse
`used + weight <= budget` hiçbir zaman doğru olamazdı → acquire SONSUZ
sleep döngüsü (hata YOK, log YOK, süreç donar). Mevcut 400/dk
yapılandırmada tetiklenmez ama yanlış BRAIN_WEIGHT_BUDGET_1M veya
gelecekte değişen endpoint ağırlıkları için regresyon koruması şart.

Düzeltme: acquire/constructor fail-fast doğrulama + BrainRunner
başlangıçında config-compatibility (bilinen en ağır endpoint ağırlığı
bütçeye sığmalı). Geçerli ağırlıklarda kayan pencere davranışı AYNEN.

Yalnızca BU aşamanın YENİ senaryoları. unshare -Urn; ağ YOK.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_brain_runner import (  # noqa: E402
    RateScheduler, BrainRunner, W_TICKER_24H)


class FakeClock:
    def __init__(self):
        self.t = 1000.0
        self.slept = []

    def time(self):
        return self.t

    def sleep(self, s):
        self.slept.append(s)
        self.t += s


class RateSchedulerValidationTests(unittest.TestCase):
    """K14 zorunlu vaka listesi (fake sleep ile bekleme sayısı kontrolü)."""

    def test_weight_equal_budget_acquires_without_sleep(self):
        clk = FakeClock()
        s = RateScheduler(10, sleep=clk.sleep, clock=clk.time)
        s.acquire(10)                              # == bütçe → sığar
        self.assertEqual(clk.slept, [])
        self.assertEqual(s.used_total, 10)

    def test_weight_below_budget_acquires(self):
        clk = FakeClock()
        s = RateScheduler(10, sleep=clk.sleep, clock=clk.time)
        s.acquire(3)
        self.assertEqual(clk.slept, [])
        self.assertEqual(s.calls, 1)

    def test_weight_above_budget_fails_fast_no_sleep(self):
        """weight > budget → anında ValueError; HİÇ sleep YOK (eski kod
        sonsuz beklerdi)."""
        clk = FakeClock()
        s = RateScheduler(10, sleep=clk.sleep, clock=clk.time)
        with self.assertRaises(ValueError) as cm:
            s.acquire(11)
        self.assertIn("CONFIGURATION ERROR", str(cm.exception))
        self.assertIn("BRAIN_WEIGHT_BUDGET_1M", str(cm.exception))
        self.assertEqual(clk.slept, [])            # donma YOK
        self.assertEqual(s.calls, 0)

    def test_weight_zero_fails_fast(self):
        clk = FakeClock()
        s = RateScheduler(10, sleep=clk.sleep, clock=clk.time)
        with self.assertRaises(ValueError):
            s.acquire(0)
        self.assertEqual(clk.slept, [])

    def test_weight_negative_fails_fast(self):
        clk = FakeClock()
        s = RateScheduler(10, sleep=clk.sleep, clock=clk.time)
        with self.assertRaises(ValueError):
            s.acquire(-5)
        self.assertEqual(clk.slept, [])

    def test_weight_invalid_type_fails_fast(self):
        clk = FakeClock()
        s = RateScheduler(10, sleep=clk.sleep, clock=clk.time)
        for bad in (None, "5", 1.5, [5], True):
            with self.assertRaises(ValueError, msg=f"bad={bad!r}"):
                s.acquire(bad)
        self.assertEqual(clk.slept, [])

    def test_budget_zero_rejected_at_construction(self):
        with self.assertRaises(ValueError):
            RateScheduler(0)
        with self.assertRaises(ValueError):
            RateScheduler(-1)

    def test_budget_invalid_type_rejected_at_construction(self):
        for bad in ("400", 400.0, None, True):
            with self.assertRaises(ValueError, msg=f"bad={bad!r}"):
                RateScheduler(bad)

    def test_valid_weights_window_limit_preserved(self):
        """Geçerli isteklerde kayan pencere bütçesi KORUNUR — her an
        pencere toplamı ≤ bütçe; beklemeler pencere kayarken sınırlı."""
        clk = FakeClock()
        s = RateScheduler(10, sleep=clk.sleep, clock=clk.time)
        for _ in range(6):
            s.acquire(4)
            used = sum(w for _, w in s._win)
            self.assertLessEqual(used, 10)         # pencere asla aşmaz
        self.assertEqual(s.used_total, 24)
        self.assertEqual(s.calls, 6)
        self.assertTrue(any(x > 0 for x in clk.slept))   # geri basınç var


class BrainRunnerCompatibilityTests(unittest.TestCase):
    """K14 madde 4: bilinen endpoint ağırlıklarıyla config compatibility
    BAŞLANGIÇTA doğrulanır (heaviest = W_TICKER_24H = 35)."""

    def test_budget_below_heaviest_endpoint_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError) as cm:
                BrainRunner(db_path=os.path.join(td, "brain.db"),
                            log_dir=td, weight_budget_1m=W_TICKER_24H - 1)
            self.assertIn("K14", str(cm.exception))

    def test_budget_at_heaviest_endpoint_accepted(self):
        with tempfile.TemporaryDirectory() as td:
            r = BrainRunner(db_path=os.path.join(td, "brain.db"),
                            log_dir=td, weight_budget_1m=W_TICKER_24H)
            try:
                self.assertEqual(r.sched.budget, W_TICKER_24H)
            finally:
                r.db.close()

    def test_default_budget_compatible(self):
        with tempfile.TemporaryDirectory() as td:
            r = BrainRunner(db_path=os.path.join(td, "brain.db"),
                            log_dir=td)
            try:
                self.assertGreaterEqual(r.sched.budget, W_TICKER_24H)
            finally:
                r.db.close()


if __name__ == "__main__":
    unittest.main()
