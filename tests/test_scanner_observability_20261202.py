"""GÖREV 9 §8 (P1) 2026-12-02 — SCANNER GÖZLEMLENEBİLİRLİĞİ testleri.

run_cycle funnel'ına eklenen yeni ölçümler (API çağrısı EKLENMEZ —
yalnız kayıt; kanıt: scheduler_calls sayısı değişmez):
  - scan_started_ms / scan_ended_ms (tarama başlangıç/bitiş damgası)
  - kline_error_types (hata tipi histogramı — timeout/hata sayısı)
  - quality_computed_symbols (başarılı feature hesaplama sayısı)
  - signal_scored_symbols (skorlanan sembol sayısı)
  - stale_market_data_symbols (eksik/eski veri sayısı)
  - market_data_missing_symbols + market_data_coverage_complete
    (KISMI API cevabı tam evren olarak kabul EDİLMEZ — bayrak + not)
  - last_scanned (sembol başına son tarama zamanı — yalnız jsonl)

Düzenek: Aşama 8 kalıbı — GERÇEK run_cycle, ağ YOK, instance yamaları.
"""
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_brain_runner import BAR_MS, BrainRunner

NOW = (1_795_000_000_000 // BAR_MS + 1) * BAR_MS + 3 * 3600 * 1000


def _bars(n, base_px=100.0):
    t0 = (NOW // BAR_MS - n) * BAR_MS
    return [(t0 + i * BAR_MS, base_px + i * 0.01, 1_000_000.0)
            for i in range(n)]


class ScannerObservabilityBase(unittest.TestCase):
    """6 sembol: AAA temiz+warm; BBB spread; CCC hacim; DDD unwarm;
    EEE kline hatası; FFF premiumIndex eksik (stale + kısmi evren)."""

    def _runner(self, tmp, *, drop_premium=None):
        symbols = ["AAAUSDT", "BBBUSDT", "CCCUSDT", "DDDUSDT",
                   "EEEUSDT", "FFFUSDT"]
        tickers = {s: {"lastPrice": "100", "quoteVolume": "10000000"}
                   for s in symbols}
        tickers["CCCUSDT"] = {"lastPrice": "100", "quoteVolume": "1000"}
        books = {s: {"bidPrice": "99.95", "askPrice": "100.05"}
                 for s in symbols}
        books["BBBUSDT"] = {"bidPrice": "97.5", "askPrice": "102.5"}  # %5
        premium = {s: {"markPrice": "100", "lastFundingRate": "0.0001",
                       "time": NOW - 1000} for s in symbols}
        if drop_premium:
            del premium[drop_premium]
        klines = {"AAAUSDT": _bars(200), "DDDUSDT": _bars(10),
                  "BBBUSDT": _bars(200), "CCCUSDT": _bars(200),
                  "FFFUSDT": _bars(10)}    # likit ama unwarm
        r = BrainRunner(db_path=os.path.join(tmp, "brain.db"),
                        log_dir=tmp, now_ms=lambda: NOW)
        r._universe = lambda: (symbols, SimpleNamespace(coins=[]), None)
        r._market_snapshots = lambda: (tickers, books, premium)

        def _kl(symbol, now_ms):
            if symbol == "EEEUSDT":
                raise TimeoutError("sahte kline timeout")
            return klines[symbol]
        r._klines_closed = _kl
        return r

    def _cycle(self, **kw):
        with tempfile.TemporaryDirectory() as tmp:
            r = self._runner(tmp, **kw)
            try:
                summary = r.run_cycle()
            finally:
                r.db.close()
            jsonl = os.path.join(tmp, "brain_cycles.jsonl")
            log = None
            if os.path.exists(jsonl):
                with open(jsonl) as fh:
                    log = json.loads(fh.read().strip())
            return summary, log


class TestScanTimestamps(ScannerObservabilityBase):
    def test_start_end_duration_and_last_scanned(self):
        summary, log = self._cycle()
        f = summary["funnel"]
        self.assertIn("scan_started_ms", f)
        self.assertIn("scan_ended_ms", f)
        self.assertGreaterEqual(f["scan_ended_ms"], f["scan_started_ms"])
        self.assertEqual(f["scan_started_ms"], NOW)   # sabit saat
        # jsonl: süre + sembol başına son tarama damgası (TÜM evren)
        self.assertIsNotNone(log)
        self.assertIn("duration_ms", log)
        self.assertIn("last_scanned", log)
        self.assertEqual(set(log["last_scanned"].keys()), {
            "AAAUSDT", "BBBUSDT", "CCCUSDT", "DDDUSDT",
            "EEEUSDT", "FFFUSDT"})
        self.assertTrue(all(v == NOW for v in log["last_scanned"].values()))

    def test_db_summary_compact_no_last_scanned(self):
        # last_scanned yalnız jsonl'de — DB funnel JSON'unda DEĞİL
        summary, _ = self._cycle()
        self.assertNotIn("last_scanned", summary["funnel"])


class TestPartialUniverseFlag(ScannerObservabilityBase):
    def test_missing_premium_flagged_partial(self):
        summary, _ = self._cycle(drop_premium="FFFUSDT")
        f = summary["funnel"]
        self.assertEqual(f["market_data_missing_symbols"], 1)
        self.assertFalse(f["market_data_coverage_complete"])
        self.assertTrue(any("KISMİ PİYASA VERİSİ" in n
                            for n in summary["notes"]),
                        msg=f"not eksik: {summary['notes']}")

    def test_complete_universe_flagged_complete(self):
        # FFF premium'u VAR (eksik silinmedi) → tam kapsam... ancak FFF
        # stale (time eski değil, kayıt VAR) → yine de tam kapsam bayrağı
        summary, _ = self._cycle()   # FFF premium VAR bu düzende
        f = summary["funnel"]
        # FFF premium mevcut → covered; stale YOK → coverage complete
        self.assertEqual(f["market_data_missing_symbols"], 0)
        self.assertTrue(f["market_data_coverage_complete"])
        self.assertFalse(any("KISMİ" in n for n in summary["notes"]))

    def test_snapshot_failure_no_cycle_written(self):
        # tarama TAMAMLANMADAN başarılı raporlanMAZ: snapshot istisnası
        # döngüyü düşürür → DB'ye döngü YAZILMAZ
        with tempfile.TemporaryDirectory() as tmp:
            r = self._runner(tmp)
            r._market_snapshots = lambda: (_ for _ in ()).throw(
                RuntimeError("snapshot hatası"))
            with self.assertRaises(RuntimeError):
                r.run_cycle()
            n = r.db.db.execute(
                "SELECT COUNT(*) FROM brain_cycles").fetchone()[0]
            r.db.close()
            self.assertEqual(n, 0, msg="başarısız döngü kaydedildi")


class TestErrorAndDataQualityCounts(ScannerObservabilityBase):
    def test_kline_error_types_histogram(self):
        summary, _ = self._cycle()
        f = summary["funnel"]
        self.assertEqual(f["kline_errors"], 1)
        self.assertEqual(f["kline_error_types"], {"TimeoutError": 1})

    def test_stale_market_data_count(self):
        # FFF premium eksik → STALE (aynı zamanda kısmi evren)
        summary, _ = self._cycle(drop_premium="FFFUSDT")
        f = summary["funnel"]
        self.assertEqual(f["stale_market_data_symbols"], 1)

    def test_quality_and_signal_scored_counts(self):
        summary, _ = self._cycle()
        f = summary["funnel"]
        # P0-B (2026-12-13): BBB (spread) ve CCC (hacim) erken elenmediği
        # için feature/skor hesabı onlarda DA çalışır → AAA+BBB+CCC = 3
        # (DDD/FFF unwarm; EEE kline hatası)
        self.assertEqual(f["quality_computed_symbols"], 3)
        self.assertEqual(f["signal_scored_symbols"], 3)
        self.assertEqual(f["history_warm"], 3)


class TestNoExtraApiCalls(ScannerObservabilityBase):
    def test_scheduler_calls_unchanged_by_observability(self):
        # gözlemlenebilirlik YALNIZ kayıt ekler: scheduler çağrı sayısı
        # evren+kline ihtiyacıyla SINIRLI (network katmanı yamalı olduğundan
        # gerçek _get çağrılmaz; acquire sayacı = 0 → kanıt: ek istek YOK)
        with tempfile.TemporaryDirectory() as tmp:
            r = self._runner(tmp)
            try:
                r.run_cycle()
                self.assertEqual(r.sched.calls, 0)
                self.assertEqual(r.sched.used_total, 0)
            finally:
                r.db.close()


if __name__ == "__main__":
    unittest.main()
