"""CANARY MASTER EK AŞAMA A (K7) 2026-11-29 — PREMIUM TIMESTAMP
FAIL-CLOSED testleri.

Dış inceleme K7: premiumIndex satırı `time` alanı taşımıyorsa /
geçersizse eski kod age=None üretip tazelik kontrolünü ATLIYORDU
(fail-open). Aşama A düzeltmesi: timestamp ZORUNLU ve doğrulanmış —
eksik/None/0/negatif/parse-edilemez/saniye-birimli/gelecek değer RED.

Yalnızca BU aşamanın YENİ senaryoları (önceki paketler tekrar
çalıştırılmaz; Aşama 10 tam suite istisnası). unshare -Urn altında;
ağ çağrısı YOK (runner testleri _universe/_market_snapshots/
_klines_closed yamaları — Aşama 8 kalıbı).
"""
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_brain import (  # noqa: E402
    gate_market_data, BrainScanner, UniverseGateResult,
    DECISION_REJECTED,
    BR_STALE_MARKET_DATA,
    PREMIUM_TIME_MIN_MS, PREMIUM_TIME_FUTURE_TOL_MS)
from canary_brain_runner import BAR_MS, BrainRunner  # noqa: E402

NOW = 1_792_000_000_000
TICKER_OK = {"symbol": "AAAUSDT", "lastPrice": "100.0",
             "quoteVolume": "50000000"}
BOOK_OK = {"symbol": "AAAUSDT", "bidPrice": "99.99", "askPrice": "100.01"}
PREMIUM_OK = {"symbol": "AAAUSDT", "markPrice": "100.0",
              "lastFundingRate": "0.0001", "time": NOW - 5_000}
MAX_AGE = 120_000


def _gate(premium, **kw):
    d = dict(symbol="AAAUSDT", ticker=TICKER_OK, book=BOOK_OK,
             premium=premium, now_ms=NOW, max_age_ms=MAX_AGE,
             min_quote_volume_24h=5_000_000, max_spread_pct=0.10)
    d.update(kw)
    return gate_market_data(**d)


class PremiumTimestampGateTests(unittest.TestCase):
    """K7 zorunlu vaka listesi — kapı düzeyi."""

    def test_fresh_time_passes_with_age_provenance(self):
        g = _gate(PREMIUM_OK)
        self.assertTrue(g.eligible)
        self.assertIsNotNone(g.market_data_age_ms)   # provenance taşınır
        self.assertEqual(g.market_data_age_ms, 5_000)

    def test_missing_time_key_blocks(self):
        p = dict(PREMIUM_OK)
        del p["time"]
        g = _gate(p)
        self.assertFalse(g.eligible)
        self.assertTrue(any(r.startswith(f"{BR_STALE_MARKET_DATA}:time_missing")
                            for r in g.reasons))

    def test_none_time_blocks(self):
        g = _gate(dict(PREMIUM_OK, time=None))
        self.assertFalse(g.eligible)
        self.assertTrue(any(r.startswith(f"{BR_STALE_MARKET_DATA}:time_missing")
                            for r in g.reasons))

    def test_zero_time_blocks(self):
        g = _gate(dict(PREMIUM_OK, time=0))
        self.assertFalse(g.eligible)
        self.assertTrue(any(r.startswith(f"{BR_STALE_MARKET_DATA}:time_invalid")
                            for r in g.reasons))

    def test_negative_time_blocks(self):
        g = _gate(dict(PREMIUM_OK, time=-12345))
        self.assertFalse(g.eligible)
        self.assertTrue(any(r.startswith(f"{BR_STALE_MARKET_DATA}:time_invalid")
                            for r in g.reasons))

    def test_unparseable_string_time_blocks(self):
        g = _gate(dict(PREMIUM_OK, time="not-a-number"))
        self.assertFalse(g.eligible)
        self.assertTrue(any(r.startswith(f"{BR_STALE_MARKET_DATA}:parse")
                            for r in g.reasons))

    def test_seconds_unit_time_blocks(self):
        """Saniye-birim değer (now/1000) ms eşik altında kalır → RED.
        Otomatik birim çevrimi YOK — sözleşme sapması maskeLenmez."""
        g = _gate(dict(PREMIUM_OK, time=NOW // 1000))
        self.assertFalse(g.eligible)
        self.assertTrue(any(
            r.startswith(f"{BR_STALE_MARKET_DATA}:time_unit_suspect")
            for r in g.reasons))

    def test_below_plausible_ms_floor_blocks(self):
        g = _gate(dict(PREMIUM_OK, time=PREMIUM_TIME_MIN_MS - 1))
        self.assertFalse(g.eligible)
        self.assertTrue(any(
            r.startswith(f"{BR_STALE_MARKET_DATA}:time_unit_suspect")
            for r in g.reasons))

    def test_stale_time_blocks(self):
        g = _gate(dict(PREMIUM_OK, time=NOW - MAX_AGE - 1))
        self.assertFalse(g.eligible)
        self.assertTrue(any(r.startswith(f"{BR_STALE_MARKET_DATA}:age=")
                            for r in g.reasons))

    def test_future_beyond_tolerance_blocks(self):
        g = _gate(dict(PREMIUM_OK,
                       time=NOW + PREMIUM_TIME_FUTURE_TOL_MS + 1))
        self.assertFalse(g.eligible)
        self.assertTrue(any(
            r.startswith(f"{BR_STALE_MARKET_DATA}:time_future")
            for r in g.reasons))

    def test_boundary_age_exactly_max_passes(self):
        """Sınır değerde timestamp: age == max_age → hâlâ fresh."""
        g = _gate(dict(PREMIUM_OK, time=NOW - MAX_AGE))
        self.assertTrue(g.eligible)
        self.assertEqual(g.market_data_age_ms, MAX_AGE)

    def test_boundary_future_exactly_tolerance_passes(self):
        """Saat kayması toleransının tam sınırı → kabul (belgelenmiş
        tolerans; fazlası RED — bkz. üstteki test)."""
        g = _gate(dict(PREMIUM_OK, time=NOW + PREMIUM_TIME_FUTURE_TOL_MS))
        self.assertTrue(g.eligible)


class ScannerProvenanceTests(unittest.TestCase):
    """K7 madde 6-8: eksik/stale veriyle ADAY ÜRETİLMEZ; tazelik kontrolü
    bir sonraki modülde atlanamaz (provenance taşınır)."""

    def _scan(self, gate):
        sc = BrainScanner()
        return sc.evaluate(
            "AAAUSDT", 1, cycle_id=1, now_ms=NOW, gate=gate,
            quality={"quality_score": 90.0, "quality_threshold": 50.0,
                     "quality_pass": True, "momentum_strength": 1.8,
                     "trend_confirmation": 1.0, "volatility_context": 0.8,
                     "volume_confirmation": 1.5},
            sigma_bar=1.2, momentum=0.5, warm=True, sizing=None)

    def test_missing_time_rejects_candidate(self):
        p = dict(PREMIUM_OK)
        del p["time"]
        rec = self._scan(_gate(p))
        self.assertEqual(rec.decision, DECISION_REJECTED)
        self.assertTrue(any(r.startswith(BR_STALE_MARKET_DATA)
                            for r in rec.rejection_reasons))

    def test_eligible_gate_without_age_provenance_rejects(self):
        """Savunma derinliği: eligible görünen ama yaş kanıtı taşımayan
        kapı (gelecekteki refactor) aday ÜRETEMEZ."""
        gate = UniverseGateResult(
            "AAAUSDT", True, (), price=100.0, spread_pct=0.02,
            quote_volume_24h=50_000_000.0, last_funding_rate=0.0001,
            market_data_age_ms=None)          # yaş kanıtı YOK
        rec = self._scan(gate)
        self.assertEqual(rec.decision, DECISION_REJECTED)
        self.assertIn(f"{BR_STALE_MARKET_DATA}:age_missing",
                     rec.rejection_reasons)


class RunnerNoCandidateTests(unittest.TestCase):
    """K7 'eksik veriyle aday ve emir intent oluşmaması' — gerçek
    run_cycle düzeyi (canary tarafına intent, yalnız beyin ADAY'larından
    gelir; aday yok → try_entry/emir intent yok)."""

    def test_cycle_produces_no_candidates_when_time_missing(self):
        symbols = ["AAAUSDT", "BBBUSDT"]
        tickers = {s: {"lastPrice": "100", "quoteVolume": "10000000"}
                   for s in symbols}
        books = {s: {"bidPrice": "99.95", "askPrice": "100.05"}
                 for s in symbols}
        now = (1_795_000_000_000 // BAR_MS + 1) * BAR_MS + 3 * 3600 * 1000
        # AAA: time eksik → RED; BBB: taze → kontrol (aday üretebilir)
        premium = {"BBBUSDT": {"markPrice": "100", "lastFundingRate":
                               "0.0001", "time": now - 1000}}
        t0 = (now // BAR_MS - 220) * BAR_MS
        klines = {s: [(t0 + i * BAR_MS, 100.0 + i * 0.05, 1_000_000.0)
                      for i in range(220)] for s in symbols}
        with tempfile.TemporaryDirectory() as tmp:
            r = BrainRunner(db_path=os.path.join(tmp, "brain.db"),
                            log_dir=tmp, now_ms=lambda: now)
            try:
                r._universe = lambda: (symbols, SimpleNamespace(coins=[]), None)
                r._market_snapshots = lambda: (tickers, books, premium)
                r._klines_closed = lambda symbol, now_ms: klines[symbol]
                summary = r.run_cycle()
                recs = r.db.db.execute(
                    "SELECT symbol FROM prediction_records").fetchall()
            finally:
                r.db.close()
        # AAA evrenden elendi — funnel'da STALE olarak görünür
        elim = summary["funnel"]["eliminated_by_reason"]
        self.assertIn(BR_STALE_MARKET_DATA, elim)
        self.assertIn("AAAUSDT", elim[BR_STALE_MARKET_DATA])
        # AAA için HİÇBİR prediction kaydı üretilmedi (aday = emir intent
        # zincirinin başı; burada yok)
        for (sym,) in recs:
            self.assertNotEqual(sym, "AAAUSDT",
                                "time eksik sembolden aday üretildi (K7)")


if __name__ == "__main__":
    unittest.main()
