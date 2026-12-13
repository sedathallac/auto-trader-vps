"""test_full_universe_discovery_20261212.py — P0 (2026-12-12) hedefli
doğrulama KANITLARI: tam evren keşfi + çok stratejili kalite sıralaması.

Operatör talimatı §7 — YALNIZCA 3 kanıt:
  KANIT 1 (§7-1): dinamik evrendeki TÜM eligible semboller analize
    girer — tarayıcı artefaktı tam evreni taşır (elenen kayıtlar neden
    listesiyle) ve beyin _universe() TAMAMINI alır (üst-iki bloğu YOK).
  KANIT 2 (§7-2): BTC/ETH DIŞI semboller GERÇEK skor üretir (gerçek
    zincir: gate → sizing → BrainScanner.evaluate — sahte skor YOK) ve
    global kalite sıralaması TÜM kayıtları kapsar; sıralama anahtarı
    canary_live._brain_candidate_order_key'in dondurulmuş mantığıyla
    AYNI işleniş sırasını verir.
  KANIT 3 (§7-3): en yüksek skorlu adaylar TF/risk kapılarına ÜST-İKİ
    BLOĞU OLMADAN ulaşır — BrainDecisionSource TÜM CANDIDATE kayıtlarını
    döndürür (sayı sınırı YOK) ve canary_live._brain_tick tamamını işler.

Emir YOK: FakeExchange bellek içi; STRATEGY_NO_GO duruşu değişmez.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.blok28_1_fake import (FakeExchange, FakeClock, make_canary,  # noqa: E402
                                 prime, T0)
import canary_quality as cq  # noqa: E402
from canary_live import LiveCanary, set_direction_enabled  # noqa: E402
from canary_brain_adapter import (BrainDecisionSource, brain_fixture_db,  # noqa: E402
                                  SIGNAL_SOURCE_BRAIN)
from canary_brain import (MODEL_VERSION, BrainScanner, gate_market_data,  # noqa: E402
                          roundtrip_cost_pct, DECISION_CANDIDATE)
from canary_brain_sizing import SizingBrain  # noqa: E402
from canary_brain_runner import (BrainRunner, global_ranking,  # noqa: E402
                                 global_ranking_top)
from canary_scanner import EXIT_OK, PublicMarketClient, run_scan  # noqa: E402

BAR = 4 * 3600 * 1000
NOW = T0 + 100 * BAR

# Kanıt sembolleri — HEPSİ BTC/ETH DIŞI (KANIT 2/3'ün öznesi)
PROOF_SYMS = ["APTUSDT", "WLDUSDT", "PEPEUSDT", "SUIUSDT", "AAVEUSDT"]


# ---------------------------------------------------------------------------
# KANIT 1 (§7-1): tarayıcı → beyin evren sözleşmesi (tam evren)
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


def _sym_row(symbol, base):
    return {
        "symbol": symbol, "status": "TRADING", "baseAsset": base,
        "quoteAsset": "USDT", "marginAsset": "USDT",
        "contractType": "PERPETUAL", "underlyingType": "COIN",
        "filters": [
            {"filterType": "PRICE_FILTER", "tickSize": "0.001",
             "minPrice": "0.001", "maxPrice": "100000"},
            {"filterType": "LOT_SIZE", "stepSize": "0.01",
             "minQty": "0.01", "maxQty": "100000"},
        ],
    }


class TestKanit1FullUniverseReachesBrain(unittest.TestCase):
    """§7-1: TÜM eligible dinamik-evren sembolleri analize girer."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.art_path = os.path.join(self.tmp.name, "scanner_ranking.json")

    def _scan_spec(self):
        # 5 eligible (BTC/ETH hariç) + 1 elenen (likidite) + BTC/ETH
        # kontrol amaçlı EN SONDA (qv düşük) — üst-iki olsaydı BTC/ETH
        # seçilirdi; tam evrende hepsi artefakta
        return [("APTUSDT", 90e6, 0.02, 0.0001),
                ("WLDUSDT", 80e6, 0.02, 0.0001),
                ("PEPEUSDT", 70e6, 0.02, 0.0001),
                ("SUIUSDT", 60e6, 0.02, 0.0001),
                ("AAVEUSDT", 50e6, 0.02, 0.0001),
                ("ILLUSDT", 1e6, 0.02, 0.0001),
                ("BTCUSDT", 20e6, 0.02, 0.0001),
                ("ETHUSDT", 10e6, 0.02, 0.0001)]

    def _run_scan(self):
        spec = self._scan_spec()
        symbols = [s for (s, _, _, _) in spec]
        info = {"symbols": [_sym_row(s, f"B{i}")
                            for i, s in enumerate(symbols)]}
        tickers = [{"symbol": s, "lastPrice": "100",
                    "quoteVolume": str(qv)} for (s, qv, _, _) in spec]
        books = [{"symbol": s, "bidPrice": "99.99",
                  "askPrice": "100.01"} for (s, _, _, _) in spec]
        premium = [{"symbol": s, "lastFundingRate": "0.0001",
                    "markPrice": "100", "time": NOW}
                   for (s, _, _, _) in spec]
        sess = _FakeSession([_FakeResponse(x) for x in
                             (info, tickers, books, premium)])
        return run_scan(artifact_path=self.art_path, now_ms=NOW,
                        client=PublicMarketClient(session=sess))

    def test_artifact_carries_full_universe(self):
        rc, art = self._run_scan()
        self.assertEqual(rc, EXIT_OK)
        # TAM evren: 8 sembolün TAMAMI (5 eligible + 1 elenen + BTC/ETH)
        self.assertEqual(len(art["universe"]), 8)
        eligible = [c["symbol"] for c in art["universe"]
                    if c["status"] == "EXECUTION_ELIGIBLE"]
        blocked = [c for c in art["universe"]
                   if c["status"] == "SCORED_EXECUTION_BLOCKED"]
        self.assertEqual(len(eligible), 7)      # üst-iki DEĞİL — TAMAMI
        self.assertEqual(len(blocked), 1)
        self.assertEqual(blocked[0]["symbol"], "ILLUSDT")
        # P0-B: düşük likidite analizi DEĞİL yalnız execution'u engeller
        self.assertTrue(blocked[0]["analysis"])
        self.assertTrue(blocked[0]["execution_reasons"])  # sessiz eleme YOK

    def test_brain_receives_all_symbols(self):
        """Beyin _universe() TAM evreni alır — 8 sembolün TAMAMI beyin
        analizine girer (BTC/ETH dahil, elenen dahil; beyin kendi
        kapılarıyla yeniden değerlendirir)."""
        self._run_scan()
        db = os.path.join(self.tmp.name, "brain.db")
        log = os.path.join(self.tmp.name, "log")

        class _R(BrainRunner):
            def _get(self, path, params=None, weight=1):
                raise AssertionError("tarayıcı modunda ağ çağrısı YASAK")

        r = _R(db_path=db, log_dir=log, scanner_artifact_path=self.art_path)
        r._now_ms = lambda: NOW + 1000
        symbols, discovery, info = r._universe()
        self.assertIsNone(discovery)
        self.assertIn("scanner_ok", info)
        self.assertEqual(len(symbols), 8)       # TAM evren — sınır YOK
        for s in ("APTUSDT", "WLDUSDT", "PEPEUSDT", "SUIUSDT", "AAVEUSDT",
                  "ILLUSDT", "BTCUSDT", "ETHUSDT"):
            self.assertIn(s, symbols)
        self.assertEqual(info["scanner_ok"]["universe_n"], 8)
        self.assertEqual(info["scanner_ok"]["eligible_n"], 7)


# ---------------------------------------------------------------------------
# KANIT 2 (§7-2): BTC/ETH dışı gerçek skor + global sıralama kapsamı
# ---------------------------------------------------------------------------
def _real_record(symbol, direction, *, quality_score, spread_bps,
                 cycle_id=11, now=NOW):
    """GERÇEK beyin zinciriyle kayıt: gate → sizing → evaluate.
    Sahte skor YOK — BrainScanner kendi kalite/maliyet modeliyle hesaplar.
    spread_bps: sembole özgü spread (maliyet → net return farkı)."""
    price = 100.0
    ticker = {"symbol": symbol, "quoteVolume": "90000000",
              "lastPrice": str(price)}
    book = {"bidPrice": str(price * (1 - spread_bps / 20000)),
            "askPrice": str(price * (1 + spread_bps / 20000))}
    premium = {"markPrice": str(price), "lastFundingRate": "0.0001",
               "time": now}
    gate = gate_market_data(
        symbol, ticker=ticker, book=book, premium=premium, now_ms=now,
        max_age_ms=30_000, min_quote_volume_24h=5_000_000.0,
        max_spread_pct=0.10)
    sigma_bar = 0.01
    costs = roundtrip_cost_pct(gate.spread_pct, gate.last_funding_rate,
                               hold_bars=174.3)
    sizing = SizingBrain().size(
        price=price, sigma_bar=sigma_bar, roundtrip_cost_pct=costs,
        position_budget_remaining=5.0, total_budget_remaining=10.0,
        available_balance=10_000.0,
        brackets=[{"floor": 0, "cap": 50_000, "max_leverage": 50,
                   "maint_margin_ratio": 0.004}])
    quality = {"quality_score": quality_score, "quality_threshold": 66.5,
               "quality_pass": quality_score >= 66.5,
               "momentum_strength": 1.8, "trend_confirmation": True,
               "volatility_context": 1.2, "volume_confirmation": True}
    rec = BrainScanner().evaluate(
        symbol, direction, cycle_id=cycle_id, now_ms=now, gate=gate,
        quality=quality, sigma_bar=sigma_bar,
        momentum=(0.05 if direction > 0 else -0.05),
        warm=True, sizing=sizing)
    return rec


class TestKanit2RealScoresAndGlobalRanking(unittest.TestCase):
    """§7-2: BTC/ETH dışı semboller gerçek skor üretir; global sıralama
    TÜM kayıtları kapsar ve dondurulmuş sıralama anahtarıyla sıralar."""

    def setUp(self):
        # 5 BTC/ETH DIŞI sembol × 2 yön = 10 kayıt; skor/spread çeşitli
        self.records = []
        for i, sym in enumerate(PROOF_SYMS):
            self.records.append(_real_record(
                sym, 1, quality_score=70.0 + i, spread_bps=2))
            self.records.append(_real_record(
                sym, -1, quality_score=68.0 + i, spread_bps=2))

    def test_non_btc_eth_produce_real_scores(self):
        """Gerçek zincir çıktısı: her kayıt signal_score + net getiri
        TAŞIR (None DEĞİL — skor hesaplandı)."""
        for r in self.records:
            self.assertNotIn(r.symbol, ("BTCUSDT", "ETHUSDT"))
            self.assertIsNotNone(r.signal_score)
            self.assertIsNotNone(r.expected_net_return_pct)
        scores = {r.signal_score for r in self.records}
        self.assertGreater(len(scores), 1)   # çeşitlilik: skorlar farklı

    def test_global_ranking_covers_all_records(self):
        ranked = global_ranking(self.records)
        self.assertEqual(len(ranked), len(self.records))   # TAM kapsam
        self.assertEqual({id(r) for r in ranked},
                         {id(r) for r in self.records})    # kayıp YOK

    def test_global_ranking_frozen_key_order(self):
        """Sıralama dondurulmuş anahtarla: (missing, −net, −skor,
        sembol, yön). En yüksek net en ÖNDE."""
        ranked = global_ranking(self.records)
        keys = [(1 if (r.expected_net_return_pct is None
                       or r.signal_score is None) else 0,
                 -(r.expected_net_return_pct or 0.0),
                 -(r.signal_score or 0.0), r.symbol, r.direction)
                for r in ranked]
        self.assertEqual(keys, sorted(keys))
        # 5 sembolün hepsi sıralamada görünür (görüntüleme değil — kapsam)
        self.assertEqual({r.symbol for r in ranked}, set(PROOF_SYMS))

    def test_global_ranking_top20_display_fields(self):
        """Top-N görüntüleme çıktısı sözleşmesi (rank/symbol/direction/
        score/net/decision/reason) — aday sayısını SINIRLAMAZ."""
        top = global_ranking_top(self.records)
        self.assertEqual(len(top), len(self.records))  # ≤20 hepsi görünür
        for e in top:
            for k in ("rank", "symbol", "direction", "signal_score",
                      "expected_net_return_pct", "decision", "reason"):
                self.assertIn(k, e)
        self.assertEqual(top[0]["symbol"], PROOF_SYMS[-1])  # en yüksek skor

    def test_ranking_matches_live_order_key(self):
        """Global sıralama, canary_live._brain_candidate_order_key ile
        AYNI işleniş sırasını verir (aynı bar kayıtları için) — beyin
        sıralaması ile execution işleniş sırası TUTARLI."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        db_path = os.path.join(tmp.name, "brain.db")
        brain_fixture_db(db_path, [{
            "cycle_id": 11, "ts": NOW, "decision": "CANDIDATE",
            "model_version": MODEL_VERSION,
            "records": [r.to_dict() for r in self.records]}])
        src = BrainDecisionSource(db_path=db_path,
                                  expected_model_version=MODEL_VERSION)
        decs = src.candidates(11)
        self.assertEqual(len(decs), len(self.records))
        live_order = [d.decision_id for d in sorted(
            decs, key=LiveCanary._brain_candidate_order_key)]
        runner_order = [f"BR{((r.ts // BAR) - 1) * BAR}:{r.symbol}:"
                        f"{r.direction}" for r in global_ranking(self.records)]
        self.assertEqual(runner_order, live_order)


# ---------------------------------------------------------------------------
# KANIT 3 (§7-3): adaylar TF/risk kapılarına üst-iki bloğu OLMADAN ulaşır
# ---------------------------------------------------------------------------
class TestKanit3CandidatesReachGates(unittest.TestCase):
    """§7-3: BrainDecisionSource TÜM CANDIDATE kayıtlarını döndürür;
    canary_live._brain_tick tamamını işler (candidates_seen == N)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        base = FakeExchange()
        self.ex.filters = dict(base.filters)
        novi = {"tickSize": "0.010", "stepSize": "0.01", "minQty": "0.01",
                "minNotional": "5", "quantityPrecision": 2,
                "pricePrecision": 4}
        for s in PROOF_SYMS:
            self.ex.filters.setdefault(s, dict(novi))
            self.ex.brackets_raw.append({
                "symbol": s, "brackets": [
                    {"bracket": 1, "initialLeverage": 50,
                     "notionalFloor": 0, "notionalCap": 50_000,
                     "maintMarginRatio": 0.004, "cum": 0.0}]})
            self.ex.margin_modes[s] = "cross"
            self.ex.leverages[s] = 10
            self.ex.mark_px.setdefault(s, 100.0)
            self.ex.mark_ts.setdefault(s, self.clock())
            self.ex.positions.setdefault(
                s, {"positionAmt": 0.0, "entryPrice": 0.0})
        self.ex.symbols = list(PROOF_SYMS)
        # 5 BTC/ETH DIŞI sembolden 5 CANDIDATE (gerçek zincir kaydı)
        records = [_real_record(s, -1, quality_score=70.0 + i,
                                spread_bps=2).to_dict()
                   for i, s in enumerate(PROOF_SYMS)]
        for rec in records:
            self.assertEqual(rec["decision"], DECISION_CANDIDATE)
        self.brain_path = os.path.join(self.tmp.name, "brain.db")
        brain_fixture_db(self.brain_path, [{
            "cycle_id": 11, "ts": NOW, "decision": "CANDIDATE",
            "model_version": MODEL_VERSION, "universe_eligible": 5,
            "records": records}])
        self.brain = BrainDecisionSource(
            db_path=self.brain_path, expected_model_version=MODEL_VERSION)
        self.lc = make_canary(
            self.tmp.name, self.ex, entry_policy=cq.ENTRY_POLICY_QUALITY,
            symbols=list(PROOF_SYMS), signal_source=SIGNAL_SOURCE_BRAIN,
            brain_source=self.brain)
        prime(self.lc)
        self.lc._set_state("brain_exit_policy", "RISK_ONLY")
        set_direction_enabled(self.lc.db_path, -1, True, "test", "test")
        set_direction_enabled(self.lc.db_path, 1, True, "test", "test")

    def tearDown(self):
        self.lc.stop()

    def test_fresh_candidates_no_cap(self):
        """Adapter TÜM CANDIDATE kayıtlarını döndürür — 5/5 (üst-iki
        bloğu YOK; aday sayısı sınırını risk kapıları koyar)."""
        fresh = self.brain.fresh_candidates(NOW + 1000)
        self.assertTrue(fresh["ok"], fresh["reasons"])
        self.assertEqual(len(fresh["candidates"]), 5)
        self.assertEqual({c.symbol for c in fresh["candidates"]},
                         set(PROOF_SYMS))

    def test_live_tick_processes_all_candidates(self):
        """canary_live tek döngüde TÜM adayları görür ve işler:
        candidates_seen == 5; her aday değerlendirme kaydına girer
        (emir/bütçe/kapı sonucu ne olursa olsun — üst-iki kesmesi YOK)."""
        self.clock.advance(NOW - self.clock())
        for s in list(self.ex.mark_ts):
            self.ex.mark_ts[s] = self.clock()
        self.lc._brain_tick(self.clock())
        tick = self.lc._last_brain_tick
        self.assertEqual(tick["candidates_seen"], 5)
        evaluated = tick.get("evaluated") or []
        tf_pre = tick.get("tf_prefiltered") or []
        seen_ids = ({e["decision_id"] for e in evaluated}
                    | {e["decision_id"] for e in tf_pre})
        fresh = self.brain.fresh_candidates(self.clock())
        self.assertEqual(seen_ids,
                         {c.decision_id for c in fresh["candidates"]})


if __name__ == "__main__":
    unittest.main()
