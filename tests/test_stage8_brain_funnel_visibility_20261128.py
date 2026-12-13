"""CANARY MASTER AŞAMA 8 (P2) 2026-11-28 — BEYİN GÖZLEMLENEBİLİRLİĞİ
testleri: tarama funnel'ında sembol-düzeyi elenme nedenleri.

Yalnızca BU aşamanın YENİ senaryoları (önceki paketler TEKRAR
ÇALIŞTIRILMAZ — Aşama 10 tam suite istisnası):

S8-1 (görev madde 1+2) — her eligible sembolün tarama sonucu görünür:
  run_cycle yalnız `warm_syms` için prediction_records üretiyordu; gate
  elenen (SPREAD/VOLUME/STALE) ve warm olmayan (INSUFFICIENT_HISTORY)
  semboller funnel'da YALNIZ aggregate sayı olarak görünüyordu — sembol
  düzeyinde neden YOKTU (görev: "Her eligible symbol için tarama funnel
  sonucu kaydedilsin"; nedenler ayırt edilsin). Düzeltme: funnel_json'a
  `eliminated_by_reason` sözlüğü — {neden-prefix: [semboller]}. prediction_
  records patlaması YOK (madde 4 gereksiz yük azaltma ile uyumlu: özet
  cycle kaydında, sembol başına satır DEĞİL).

Kapsam dışı bırakılanlar (aşama raporunda gerekçeli): maliyet tek kaynak
(zaten tek fonksiyon — roundtrip_cost_pct), kline cache (madde 6-8 veri
bütünlüğü temkinleri — ÖNERİLMEZ), candidate tekrar-log azaltımı (cache
gerekirir), REST ağırlıkları (doc doğrulaması raporda).

Düzenek: GERÇEK run_cycle, ağ YOK — _universe/_market_snapshots/
_klines_closed instance yamaları (Aşama 6 test 7-8 kalıbı; gate
kapıları gerçek gate_market_data koduyla çalışır). unshare -Urn.
"""
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_brain_runner import (  # noqa: E402
    BAR_MS, BrainRunner)
from canary_brain import (  # noqa: E402
    BR_SPREAD_TOO_WIDE, BR_ILLIQUID_24H, BR_INSUFFICIENT_HISTORY,
    BR_DATA_FETCH_ERROR, BR_STALE_MARKET_DATA)

NOW = (1_795_000_000_000 // BAR_MS + 1) * BAR_MS + 3 * 3600 * 1000


def _bars(n, base_px=100.0):
    """n adet TAM KAPANMIŞ 4h bar (open_ts artan; son bar NOW'dan önce
    kapanır)."""
    t0 = (NOW // BAR_MS - n) * BAR_MS
    return [(t0 + i * BAR_MS, base_px + i * 0.01, 1_000_000.0)
            for i in range(n)]


class BrainFunnelVisibilityBase(unittest.TestCase):

    def _runner(self, tmp, symbols, tickers, books, premium, klines):
        r = BrainRunner(db_path=os.path.join(tmp, "brain.db"),
                        log_dir=tmp,
                        now_ms=lambda: NOW)
        r._universe = lambda: (symbols, SimpleNamespace(coins=[]), None)
        r._market_snapshots = lambda: (tickers, books, premium)
        r._klines_closed = lambda symbol, now_ms: klines[symbol]
        return r


class TestFunnelEliminationVisibility(BrainFunnelVisibilityBase):

    def _setup(self, tmp, *, extra=None):
        """6 sembol: AAA temiz+warm; BBB spread; CCC hacim; DDD likit ama
        unwarm; EEE kline hatası; FFF premiumIndex eksik (stale)."""
        symbols = ["AAAUSDT", "BBBUSDT", "CCCUSDT", "DDDUSDT",
                   "EEEUSDT", "FFFUSDT"]
        good_ticker = {"lastPrice": "100", "quoteVolume": "10000000"}
        wide_ticker = {"lastPrice": "100", "quoteVolume": "10000000"}
        thin_ticker = {"lastPrice": "100", "quoteVolume": "1000"}
        tickers = {s: dict(good_ticker) for s in symbols}
        tickers["CCCUSDT"] = thin_ticker
        books = {s: {"bidPrice": "99.95", "askPrice": "100.05"}
                 for s in symbols}
        books["BBBUSDT"] = {"bidPrice": "97.5", "askPrice": "102.5"}  # %5
        premium = {s: {"markPrice": "100", "lastFundingRate": "0.0001",
                       "time": NOW - 1000} for s in symbols}
        del premium["FFFUSDT"]                       # eksik → STALE
        klines = {"AAAUSDT": _bars(200),
                  "DDDUSDT": _bars(10),               # unwarm
                  "BBBUSDT": _bars(200),              # gate reddi: kline
                  "CCCUSDT": _bars(200),              # istenMEZ ama yamada
                  "EEEUSDT": RuntimeError("sahte kline hatasi")}
        # EEE için yükselen yama
        r = BrainRunner(db_path=os.path.join(tmp, "brain.db"),
                        log_dir=tmp, now_ms=lambda: NOW)
        r._universe = lambda: (symbols, SimpleNamespace(coins=[]), None)
        r._market_snapshots = lambda: (tickers, books, premium)
        real_kl = dict(klines)
        # CCC kline'ı fetch edilMEZ (gate elendi) — yamada var ama
        # çağrılmayacak; EEE istisna fırlatır
        def _kl(symbol, now_ms):
            v = real_kl[symbol]
            if isinstance(v, Exception):
                raise v
            return v
        r._klines_closed = _kl
        return r

    # 1) elenen/engellenen semboller neden-prefix'iyle funnel'da görünür.
    #    P0-B (2026-12-13): spread (BBB) ve likidite (CCC) artık ANALİZİ
    #    engellemez — skorlanır ve execution_blocked_by_reason'da görünür;
    #    yalnız veri bütünlüğü (FFF stale) eliminated_by_reason'da kalır.
    def test_gate_rejected_symbols_with_reasons(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self._setup(tmp)
            try:
                summary = r.run_cycle()
            finally:
                r.db.close()
            elim = summary["funnel"]["eliminated_by_reason"]
            self.assertNotIn(BR_SPREAD_TOO_WIDE, elim)   # erken eleme YOK
            self.assertNotIn(BR_ILLIQUID_24H, elim)      # erken eleme YOK
            blocked = summary["funnel"]["execution_blocked_by_reason"]
            self.assertIn(BR_SPREAD_TOO_WIDE, blocked)
            self.assertIn("BBBUSDT", blocked[BR_SPREAD_TOO_WIDE])
            self.assertIn(BR_ILLIQUID_24H, blocked)
            self.assertIn("CCCUSDT", blocked[BR_ILLIQUID_24H])
            self.assertIn(BR_STALE_MARKET_DATA, elim)
            self.assertIn("FFFUSDT", elim[BR_STALE_MARKET_DATA])

    # 2) likit ama warm olmayan sembol INSUFFICIENT_HISTORY olarak görünür
    def test_unwarm_liquid_symbol_insufficient_history(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self._setup(tmp)
            try:
                summary = r.run_cycle()
            finally:
                r.db.close()
            elim = summary["funnel"]["eliminated_by_reason"]
            self.assertIn(BR_INSUFFICIENT_HISTORY, elim)
            self.assertIn("DDDUSDT", elim[BR_INSUFFICIENT_HISTORY])

    # 3) kline hatası DATA_FETCH_ERROR olarak görünür
    def test_kline_error_visible(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self._setup(tmp)
            try:
                summary = r.run_cycle()
            finally:
                r.db.close()
            elim = summary["funnel"]["eliminated_by_reason"]
            self.assertIn(BR_DATA_FETCH_ERROR, elim)
            self.assertIn("EEEUSDT", elim[BR_DATA_FETCH_ERROR])

    # 4) temiz sembol eleme listelerinde YOK
    def test_clean_symbol_not_listed(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self._setup(tmp)
            try:
                summary = r.run_cycle()
            finally:
                r.db.close()
            elim = summary["funnel"]["eliminated_by_reason"]
            for syms in elim.values():
                self.assertNotIn("AAAUSDT", syms)

    # 5) REGRESYON — funnel sayıları (P0-B v3 semantiği: BBB/CCC skorlanır)
    def test_funnel_counts_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = self._setup(tmp)
            try:
                summary = r.run_cycle()
                n = r.db.db.execute(
                    "SELECT COUNT(*) FROM prediction_records").fetchone()[0]
            finally:
                r.db.close()
            f = summary["funnel"]
            self.assertEqual(f["universe_eligible"], 6)
            self.assertEqual(f["analysis_universe"], 5)   # FFF stale hariç
            self.assertEqual(f["liquid"], 3)              # AAA/DDD/EEE
            self.assertEqual(f["kline_errors"], 1)        # EEE
            self.assertEqual(f["history_warm"], 3)        # AAA/BBB/CCC
            self.assertEqual(f["scored_symbols"], 3)
            self.assertEqual(f["execution_eligible"], 1)  # AAA
            self.assertEqual(f["scored_execution_blocked"], 2)  # BBB/CCC
            self.assertEqual(f["data_insufficient"], 3)   # DDD/EEE/FFF
            self.assertEqual(f["records"], 6)             # 3 sembol × 2 yön
            self.assertEqual(n, 6)                        # engelliler DE kayıt

    # 6) tamamen temiz tek sembol — boş eleme sözlüğü
    def test_clean_run_empty_eliminated(self):
        with tempfile.TemporaryDirectory() as tmp:
            symbols = ["AAAUSDT"]
            tickers = {"AAAUSDT": {"lastPrice": "100",
                                   "quoteVolume": "10000000"}}
            books = {"AAAUSDT": {"bidPrice": "99.95", "askPrice": "100.05"}}
            premium = {"AAAUSDT": {"markPrice": "100",
                                   "lastFundingRate": "0.0001",
                                   "time": NOW - 1000}}
            r = self._runner(tmp, symbols, tickers, books, premium,
                             {"AAAUSDT": _bars(200)})
            try:
                summary = r.run_cycle()
            finally:
                r.db.close()
            self.assertEqual(
                summary["funnel"]["eliminated_by_reason"], {})


if __name__ == "__main__":
    unittest.main()
