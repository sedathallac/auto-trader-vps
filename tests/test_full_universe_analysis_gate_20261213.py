"""test_full_universe_analysis_gate_20261213.py — P0-B (2026-12-13)
hedefli doğrulama: TAM EVRENDE ERKEN ELEME KALDIRILDI, analiz ve
execution uygunluğu AYRILDI.

Operatör talimatı §7 — YALNIZCA 5 hedefli davranış:
  D1: düşük hacimli sembol strateji puanı ALIR (skor ÜRETİLİR;
      yalnız execution aşamasında BR_ILLIQUID_24H ile engellenir).
  D2: geniş spread sembol global sıralamaya GİRER.
  D3: aşırı funding sembol puanlanır + execution aşamasında
      engellenir (SC_FUNDING_EXTREME).
  D4: eksik veri/geçmişli sembol DATA_INSUFFICIENT olur — sıfır skor
      veya sahte olumlu sinyal ÜRETİLMEZ.
  D5: analiz evrenindeki TÜM uygun semboller global sıralamadadır
      (execution engelliler DAHİL).

Zincir GERÇEK (sahte skor YOK):
  tarayıcı  : scan_universe (gerçek keşif + kapı kodu)
  beyin     : gate_market_data_integrity → SizingBrain.size →
              BrainScanner.evaluate (execution_reasons parametresiyle)
  sıralama  : canary_brain_runner.global_ranking (dondurulmuş anahtar)

Emir YOK; STRATEGY_NO_GO duruşu değişmez.
"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_brain_runner import (  # noqa: E402
    BAR_MS, BrainRunner, global_ranking)
from canary_brain import (  # noqa: E402
    BR_ILLIQUID_24H, BR_INSUFFICIENT_HISTORY, BR_SPREAD_TOO_WIDE,
    DECISION_CANDIDATE, DECISION_REJECTED, BrainScanner,
    DATA_STATUS_INSUFFICIENT, EXECUTION_STATUS_BLOCKED,
    EXECUTION_STATUS_ELIGIBLE, cycle_decision, gate_execution_reasons,
    gate_market_data_integrity, roundtrip_cost_pct)
from canary_brain_sizing import SizingBrain  # noqa: E402
from canary_scanner import (  # noqa: E402
    EXIT_OK, PublicMarketClient, run_scan, scan_universe)

NOW = (1_795_000_000_000 // BAR_MS + 1) * BAR_MS + 3 * 3600 * 1000

MIN_QV = 5_000_000.0
MAX_SPREAD = 0.10          # %0.10


# ---------------------------------------------------------------------------
# tarayıcı düzenekleri (gerçek scan_universe; ağ YOK)
# ---------------------------------------------------------------------------
def _sym_row(symbol):
    return {
        "symbol": symbol, "status": "TRADING", "baseAsset": symbol[:-4],
        "quoteAsset": "USDT", "marginAsset": "USDT",
        "contractType": "PERPETUAL", "underlyingType": "COIN",
        "filters": [
            {"filterType": "PRICE_FILTER", "tickSize": "0.001",
             "minPrice": "0.001", "maxPrice": "100000"},
            {"filterType": "LOT_SIZE", "stepSize": "0.01",
             "minQty": "0.01", "maxQty": "100000"},
        ],
    }


def _scan(spec, *, funding="0.0001", premium_ages=None):
    """spec: [(symbol, qv, spread_pct, funding_or_None)] — gerçek
    scan_universe çağrısı (keşif + kapılar gerçek kodla çalışır).
    premium_ages: {symbol: age_ms} — varsayılan 1000 (taze)."""
    premium_ages = premium_ages or {}
    info = {"symbols": [_sym_row(s) for (s, _, _, _) in spec]}
    tickers = [{"symbol": s, "lastPrice": "100", "quoteVolume": str(qv)}
               for (s, qv, _, _) in spec]
    # spread_pct'e karşılık gelen bid/ask
    books = []
    for (s, _, sp, _) in spec:
        half = sp / 2.0
        books.append({"symbol": s,
                      "bidPrice": str(100 * (1 - half / 100)),
                      "askPrice": str(100 * (1 + half / 100))})
    premium = [{"symbol": s, "markPrice": "100",
                "lastFundingRate": _fund_for(spec, s, funding),
                "time": NOW - premium_ages.get(s, 1000)}
               for (s, _, _, _) in spec]
    return scan_universe(info, tickers, books, premium, now_ms=NOW,
                         min_quote_volume_24h=MIN_QV,
                         max_spread_pct=MAX_SPREAD)


def _fund_for(spec, symbol, default):
    for (s, _, _, f) in spec:
        if s == symbol and f is not None:
            return f
    return default


def _rows_by_symbol(res):
    return {r["symbol"]: r for r in res["rows"]}


# ---------------------------------------------------------------------------
# beyin zincir düzeneği (gerçek evaluate; sahte skor YOK)
# ---------------------------------------------------------------------------
def _chain_record(symbol, direction, *, qv, spread_pct,
                  execution_reasons=(), quality_score=72.0,
                  funding_rate=0.0001, warm=True, quality=None):
    """Gerçek zincir: bütünlük kapısı → boyutlama → evaluate.
    quality None DEĞİLSE quality_score ile QualityModel çıktı sözlüğü
    kurulur (KANIT 2 kalıbı — skor BrainScanner'da hesaplanır)."""
    price = 100.0
    ticker = {"symbol": symbol, "quoteVolume": str(qv),
              "lastPrice": str(price)}
    book = {"bidPrice": str(price * (1 - spread_pct / 200)),
            "askPrice": str(price * (1 + spread_pct / 200))}
    premium = {"markPrice": str(price),
               "lastFundingRate": str(funding_rate), "time": NOW}
    gate = gate_market_data_integrity(
        symbol, ticker=ticker, book=book, premium=premium, now_ms=NOW,
        max_age_ms=120_000)
    assert gate.eligible, gate.reasons     # veri TEMİZ — engel execution'da
    sigma_bar = 0.01
    costs = roundtrip_cost_pct(gate.spread_pct, gate.last_funding_rate,
                               hold_bars=174.3)
    sizing = SizingBrain().size(
        price=price, sigma_bar=sigma_bar, roundtrip_cost_pct=costs,
        position_budget_remaining=5.0, total_budget_remaining=10.0,
        available_balance=10_000.0,
        brackets=[{"floor": 0, "cap": 50_000, "max_leverage": 50,
                   "maint_margin_ratio": 0.004}])
    if quality is None and quality_score is not None:
        quality = {"quality_score": quality_score,
                   "quality_threshold": 66.5,
                   "quality_pass": quality_score >= 66.5,
                   "momentum_strength": 1.8, "trend_confirmation": True,
                   "volatility_context": 1.2, "volume_confirmation": True}
    return BrainScanner().evaluate(
        symbol, direction, cycle_id=11, now_ms=NOW, gate=gate,
        quality=quality, sigma_bar=sigma_bar,
        momentum=(0.05 if direction > 0 else -0.05),
        warm=warm, sizing=sizing, execution_reasons=execution_reasons)


def _exec_reasons(qv, spread_pct):
    """gate_execution_reasons — SAF işlev (üretimdeki çağrı şekli)."""
    price = 100.0
    ticker = {"symbol": "XUSDT", "quoteVolume": str(qv),
              "lastPrice": str(price)}
    book = {"bidPrice": str(price * (1 - spread_pct / 200)),
            "askPrice": str(price * (1 + spread_pct / 200))}
    premium = {"markPrice": str(price), "lastFundingRate": "0.0001",
               "time": NOW}
    g = gate_market_data_integrity("XUSDT", ticker=ticker, book=book,
                                   premium=premium, now_ms=NOW,
                                   max_age_ms=120_000)
    return gate_execution_reasons(g, min_quote_volume_24h=MIN_QV,
                                  max_spread_pct=MAX_SPREAD)


# ---------------------------------------------------------------------------
# D1 — düşük hacimli sembol strateji puanı ALIR
# ---------------------------------------------------------------------------
class TestD1LowVolumeGetsStrategyScore(unittest.TestCase):

    def test_scanner_marks_scored_execution_blocked(self):
        res = _scan([("ILLUSDT", 1e6, 0.02, None),
                     ("OK1USDT", 50e6, 0.02, None)])
        rows = _rows_by_symbol(res)
        ill = rows["ILLUSDT"]
        # analiz ENGELLENMEZ — erken eleme YOK
        self.assertTrue(ill["analysis"])
        self.assertEqual(ill["status"], "SCORED_EXECUTION_BLOCKED")
        self.assertTrue(any(x.startswith(BR_ILLIQUID_24H)
                            for x in ill["execution_reasons"]))
        self.assertEqual(ill["data_reasons"], ())
        self.assertEqual(rows["OK1USDT"]["status"], "EXECUTION_ELIGIBLE")

    def test_brain_scores_illiquid_symbol(self):
        """Gerçek zincir: düşük hacimli sembol için skor ÜRETİLİR; engel
        yalnız CANDIDATE olmayı ve emir öncesini etkiler."""
        reasons = _exec_reasons(qv=1e6, spread_pct=0.02)
        self.assertEqual(len(reasons), 1)
        self.assertTrue(reasons[0].startswith(BR_ILLIQUID_24H))
        rec = _chain_record("ILLUSDT", 1, qv=1e6, spread_pct=0.02,
                            execution_reasons=reasons, quality_score=72.0)
        # D1 ÖZNESİ: strateji puanı ÜRETİLDİ (None DEĞİL — sıfır skor YOK)
        self.assertIsNotNone(rec.signal_score)
        self.assertEqual(rec.signal_score, 72.0)
        self.assertIsNotNone(rec.expected_net_return_pct)
        # ...ama execution engelli: aday DEĞİL, durum kesin
        self.assertEqual(rec.decision, DECISION_REJECTED)
        self.assertEqual(rec.execution_status, EXECUTION_STATUS_BLOCKED)
        self.assertTrue(any(x.startswith(BR_ILLIQUID_24H)
                            for x in rec.rejection_reasons))
        # karşıt: engel YOKSKEN aynı sembol aday olur (engel skora değil
        # execution'a bağlı — nedensellik kanıtı)
        clean = _chain_record("ILLUSDT", 1, qv=1e6, spread_pct=0.02,
                              execution_reasons=(), quality_score=72.0)
        self.assertEqual(clean.decision, DECISION_CANDIDATE)
        self.assertEqual(clean.execution_status, EXECUTION_STATUS_ELIGIBLE)
        self.assertEqual(clean.signal_score, rec.signal_score)


# ---------------------------------------------------------------------------
# D2 — geniş spread sembol global sıralamaya GİRER
# ---------------------------------------------------------------------------
class TestD2WideSpreadEntersGlobalRanking(unittest.TestCase):

    def test_scanner_keeps_wide_spread_in_analysis(self):
        res = _scan([("WIDEUSDT", 50e6, 1.0, None),   # %1 spread
                     ("OK1USDT", 50e6, 0.02, None)])
        rows = _rows_by_symbol(res)
        wide = rows["WIDEUSDT"]
        self.assertTrue(wide["analysis"])             # erken eleme YOK
        self.assertEqual(wide["status"], "SCORED_EXECUTION_BLOCKED")
        self.assertTrue(any(x.startswith(BR_SPREAD_TOO_WIDE)
                            for x in wide["execution_reasons"]))

    def test_ranked_among_all_records(self):
        """3 sembol (1 engelli) × 2 yön = 6 kayıt — engelli kayıt global
        sıralamada KAYBOLMAZ; sıralama kapsamı TAM."""
        records = []
        for sym, (qv, sp) in {"OK1USDT": (50e6, 0.02),
                              "OK2USDT": (40e6, 0.03),
                              "WIDEUSDT": (50e6, 1.0)}.items():
            exec_r = _exec_reasons(qv, sp)
            for d in (1, -1):
                records.append(_chain_record(
                    sym, d, qv=qv, spread_pct=sp,
                    execution_reasons=exec_r,
                    quality_score=(70.0 if d > 0 else 68.0)))
        ranked = global_ranking(records)
        self.assertEqual(len(ranked), 6)              # kayıp YOK
        wide_ids = {id(r) for r in ranked if r.symbol == "WIDEUSDT"}
        self.assertEqual(len(wide_ids), 2)            # engelli DAHİL
        for r in ranked:
            if r.symbol == "WIDEUSDT":
                self.assertIsNotNone(r.signal_score)  # skorlanmış


# ---------------------------------------------------------------------------
# D3 — aşırı funding: puanlanır + execution'da engellenir
# ---------------------------------------------------------------------------
class TestD3ExtremeFundingScoredButBlocked(unittest.TestCase):

    def test_scanner_marks_extreme_funding_execution_block(self):
        res = _scan([("FUNDUSDT", 50e6, 0.02, "0.02"),   # |%2| > %1 tavan
                     ("OK1USDT", 50e6, 0.02, None)])
        rows = _rows_by_symbol(res)
        f = rows["FUNDUSDT"]
        self.assertTrue(f["analysis"])                # analiz ENGELLENMEZ
        self.assertEqual(f["status"], "SCORED_EXECUTION_BLOCKED")
        self.assertTrue(any(x.startswith("SC_FUNDING_EXTREME")
                            for x in f["execution_reasons"]))
        self.assertEqual(rows["OK1USDT"]["status"], "EXECUTION_ELIGIBLE")

    def test_brain_scores_but_blocks_at_execution(self):
        rec = _chain_record(
            "FUNDUSDT", -1, qv=50e6, spread_pct=0.02,
            execution_reasons=("SC_FUNDING_EXTREME:|rate|=0.020000>0.01",),
            quality_score=71.0)
        self.assertIsNotNone(rec.signal_score)        # puanlandı
        self.assertEqual(rec.decision, DECISION_REJECTED)
        self.assertEqual(rec.execution_status, EXECUTION_STATUS_BLOCKED)
        self.assertTrue(any(x.startswith("SC_FUNDING_EXTREME")
                            for x in rec.rejection_reasons))


# ---------------------------------------------------------------------------
# D4 — eksik veri/geçmiş → DATA_INSUFFICIENT (sahte sinyal YOK)
# ---------------------------------------------------------------------------
class TestD4InsufficientDataNoFakeSignal(unittest.TestCase):

    def test_scanner_stale_data_is_data_insufficient(self):
        """Bayat premiumIndex → veri bütünlüğü RED → DATA_INSUFFICIENT:
        skor ÜRETİLMEZ, sıfır skor/sahte olumlu sinyal YOK."""
        res = _scan([("STALEUSDT", 50e6, 0.02, None),
                     ("OK1USDT", 50e6, 0.02, None)],
                    premium_ages={"STALEUSDT": 10 * 60_000})  # 10dk bayat
        rows = _rows_by_symbol(res)
        stale = rows["STALEUSDT"]
        self.assertEqual(stale["status"], DATA_STATUS_INSUFFICIENT)
        self.assertFalse(stale["analysis"])
        self.assertTrue(stale["data_reasons"])
        self.assertEqual(stale["execution_reasons"], ())
        # karşıt: taze sembol EXECUTION_ELIGIBLE (bayatlık likiditeye
        # bağlanmadı — kök neden veri bütünlüğü)
        self.assertEqual(rows["OK1USDT"]["status"], "EXECUTION_ELIGIBLE")

    def test_brain_insufficient_history_rejects_without_fake_score(self):
        """Isınmamış sembol: BR_INSUFFICIENT_HISTORY ile RED; skor None
        kalır (uydurulmaz), aday ÜRETİLMEZ."""
        rec = _chain_record("COLDUSDT", 1, qv=50e6, spread_pct=0.02,
                            warm=False, quality_score=None, quality=None)
        self.assertIsNone(rec.signal_score)           # sıfır skor YOK
        self.assertIn(BR_INSUFFICIENT_HISTORY, rec.rejection_reasons)
        self.assertEqual(rec.decision, DECISION_REJECTED)
        # döngü kararı: sahte olumlu sinyal YOK
        self.assertEqual(cycle_decision([rec]), "NO_TRADE")


# ---------------------------------------------------------------------------
# D5 — TÜM uygun semboller global sıralamada (engelliler DAHİL)
# ---------------------------------------------------------------------------
class TestD5AllSymbolsInGlobalRanking(unittest.TestCase):
    """4 sembol (2 execution-temiz + 1 düşük hacim + 1 geniş spread)
    × 2 yön = 8 kayıt — global sıralama TAM KAPSAM."""

    def _records(self):
        records = []
        spec = {"OK1USDT": (50e6, 0.02), "OK2USDT": (40e6, 0.03),
                "ILLUSDT": (1e6, 0.02), "WIDEUSDT": (50e6, 1.0)}
        for sym, (qv, sp) in spec.items():
            exec_r = _exec_reasons(qv, sp)
            for d in (1, -1):
                records.append(_chain_record(
                    sym, d, qv=qv, spread_pct=sp, execution_reasons=exec_r,
                    quality_score=(70.0 if d > 0 else 68.0)))
        return records, spec

    def test_ranking_covers_entire_analysis_universe(self):
        records, spec = self._records()
        ranked = global_ranking(records)
        self.assertEqual(len(ranked), 8)
        self.assertEqual({r.symbol for r in ranked}, set(spec))
        # engelli semboller DE sıralamada (erken eleme YOK)
        for sym in ("ILLUSDT", "WIDEUSDT"):
            self.assertEqual(len([r for r in ranked if r.symbol == sym]), 2)

    def test_runner_cycle_counts_blocked_as_scored(self):
        """Gerçek run_cycle: düşük hacimli sembol kayıt ÜRETİR (skor
        zinciri çalışır) ve funnel'da SCORED_EXECUTION_BLOCKED sayılır."""
        with tempfile.TemporaryDirectory() as tmp:
            symbols = ["AAAUSDT", "ILLUSDT"]
            tickers = {"AAAUSDT": {"lastPrice": "100",
                                   "quoteVolume": "50000000"},
                       "ILLUSDT": {"lastPrice": "100",
                                   "quoteVolume": "1000"}}
            books = {s: {"bidPrice": "99.95", "askPrice": "100.05"}
                     for s in symbols}
            premium = {s: {"markPrice": "100",
                           "lastFundingRate": "0.0001",
                           "time": NOW - 1000} for s in symbols}
            t0 = (NOW // BAR_MS - 200) * BAR_MS
            klines = {s: [(t0 + i * BAR_MS, 100.0 + i * 0.5, 1_000_000.0)
                          for i in range(200)] for s in symbols}
            r = BrainRunner(db_path=os.path.join(tmp, "brain.db"),
                            log_dir=tmp, now_ms=lambda: NOW)
            r._universe = lambda: (symbols, SimpleNamespace(coins=[]), None)
            r._market_snapshots = lambda: (tickers, books, premium)
            r._klines_closed = lambda symbol, now_ms: klines[symbol]
            try:
                summary = r.run_cycle()
            finally:
                r.db.close()
            f = summary["funnel"]
            self.assertEqual(f["universe_eligible"], 2)
            self.assertEqual(f["analysis_universe"], 2)   # ILL erken elenMEDİ
            self.assertEqual(f["history_warm"], 2)
            self.assertEqual(f["scored_symbols"], 2)      # ILL skorlandı
            self.assertEqual(f["execution_eligible"], 1)  # AAA
            self.assertEqual(f["scored_execution_blocked"], 1)  # ILL
            self.assertIn(BR_ILLIQUID_24H, f["execution_blocked_by_reason"])
            self.assertIn("ILLUSDT",
                          f["execution_blocked_by_reason"][BR_ILLIQUID_24H])


# ---------------------------------------------------------------------------
# EK — execution neden birleştirme tekilleştirmesi (canlı + artefakt)
# ---------------------------------------------------------------------------
class _FakeResponse:
    def __init__(self, payload):
        self.status_code = 200
        self._payload = payload
        self.headers = {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        pass


class _FakeSession:
    def __init__(self, responses):
        self._responses = list(responses)

    def get(self, url, timeout=None):
        return self._responses.pop(0)


def _bars(n, base_px=100.0):
    t0 = (NOW // BAR_MS - n) * BAR_MS
    return [(t0 + i * BAR_MS, base_px + i * 0.01, 1_000_000.0)
            for i in range(n)]


class TestExecutionReasonMergeNoDuplicate(unittest.TestCase):
    """Karar-anı anlık görüntüsü VE tarayıcı artefaktı AYNI kategoriyi
    (ör. BR_ILLIQUID_24H) bildirirse kayıtta TEK satır görünür — çift
    sayım/neden şişmesi YOK (karar değişmez)."""

    def test_live_and_artifact_same_category_counted_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            art_path = os.path.join(tmp, "scanner_ranking.json")
            # 1) tarayıcı: ILLUSDT düşük hacim → artefakta execution nedeni
            spec = [("AAAUSDT", 50e6, 0.02, None),
                    ("ILLUSDT", 1e6, 0.02, None)]
            info = {"symbols": [_sym_row(s) for (s, _, _, _) in spec]}
            tickers = [{"symbol": s, "lastPrice": "100",
                        "quoteVolume": str(qv)} for (s, qv, _, _) in spec]
            books = [{"symbol": s, "bidPrice": "99.99",
                      "askPrice": "100.01"} for (s, _, _, _) in spec]
            premium = [{"symbol": s, "markPrice": "100",
                        "lastFundingRate": "0.0001", "time": NOW}
                       for (s, _, _, _) in spec]
            sess = _FakeSession([_FakeResponse(x) for x in
                                 (info, tickers, books, premium)])
            rc, art = run_scan(artifact_path=art_path, now_ms=NOW,
                               client=PublicMarketClient(session=sess))
            self.assertEqual(rc, EXIT_OK)
            uni = {c["symbol"]: c for c in art["universe"]}
            self.assertEqual(uni["ILLUSDT"]["status"],
                             "SCORED_EXECUTION_BLOCKED")

            # 2) beyin döngüsü: canlı anlık görüntü DE düşük hacim bildirir
            #    (aynı kategori — farklı ölçüm anı)
            live_tickers = {"AAAUSDT": {"lastPrice": "100",
                                        "quoteVolume": "50000000"},
                            "ILLUSDT": {"lastPrice": "100",
                                        "quoteVolume": "900000"}}
            live_books = {s: {"bidPrice": "99.95", "askPrice": "100.05"}
                          for s in ("AAAUSDT", "ILLUSDT")}
            live_premium = {s: {"markPrice": "100",
                                "lastFundingRate": "0.0001",
                                "time": NOW + 1000}
                            for s in ("AAAUSDT", "ILLUSDT")}
            r = BrainRunner(db_path=os.path.join(tmp, "brain.db"),
                            log_dir=tmp,
                            scanner_artifact_path=art_path)
            r._now_ms = lambda: NOW + 1000
            r._market_snapshots = lambda: (live_tickers, live_books,
                                           live_premium)
            r._klines_closed = lambda symbol, now_ms: _bars(200)
            try:
                summary = r.run_cycle()
            finally:
                r.db.close()
            self.assertEqual(summary["funnel"]["scored_execution_blocked"], 1)
            con = sqlite3.connect(os.path.join(tmp, "brain.db"))
            rows = con.execute(
                "SELECT record_json FROM prediction_records "
                "WHERE symbol='ILLUSDT'").fetchall()
            con.close()
            self.assertEqual(len(rows), 2)         # iki yön
            for (rj,) in rows:
                d = json.loads(rj)
                n_ill = sum(1 for x in d["rejection_reasons"]
                            if x.startswith(BR_ILLIQUID_24H))
                self.assertEqual(n_ill, 1)          # ÇİFT SATIR YOK
                self.assertEqual(d["execution_status"],
                                 EXECUTION_STATUS_BLOCKED)


if __name__ == "__main__":
    unittest.main()
