"""test_scanner_20261211.py — AŞAMA 3: full futures evreni tarayıcı.

Kapsam (operatör talimatı v2 AŞAMA 3 + P0 2026-12-12 tam evren +
P0-B 2026-12-13 analiz/execution ayrımı):
  - SAF tarama katmanı: keşif→İKİ AYRI kapı (P0-B): veri bütünlüğü/
    tazelik (analiz engeli) ve likidite/spread/funding/filtre
    (execution engeli — analiz engeli DEĞİLDİR).
  - Dönürülmüş sıralama + TAM EVREN seçimi (P0 2026-12-12): üst-iki
    sınırı KALDIRILDI — kapı geçen TÜM semboller + elenen kayıtlar
    (neden listesiyle; sessiz eleme YOK) artefakta girer.
  - Artefakt sözleşmesi (v3): atomik yazım, şema, integrity_tag (tahrif
    RED), bayatlık (load_valid_artifact fail-closed), analysis/
    execution_eligible/status + ayrı neden listeleri tutarlılık
    kuralları, v1/v2 artefakt RED (senkron deploy).
  - 429/418 geri çekilme: artefakt ÜZERİNE YAZILMAZ.
  - Beyin entegrasyonu: artefakt geçerli → evren = TAM EVREN ∪ tutulan;
    RED → yeni aday YOK (fail-closed); path YOK → eski davranış.
Ağ YOK: bütün veriler fixture; PublicMarketClient sahte session ile.
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_scanner import (EXIT_BACKOFF, EXIT_OK, PublicMarketClient,  # noqa: E402
                            build_artifact, load_valid_artifact,
                            rank_rows, run_scan, scan_universe,
                            select_universe, validate_artifact,
                            write_artifact_atomic)


def _sym_row(symbol, base="X", quote="USDT"):
    """exchangeInfo symbols satırı (PERPETUAL, TRADING, süzgeçler tam)."""
    return {
        "symbol": symbol, "status": "TRADING", "baseAsset": base,
        "quoteAsset": quote, "marginAsset": quote,
        "contractType": "PERPETUAL", "underlyingType": "COIN",
        "filters": [
            {"filterType": "PRICE_FILTER", "tickSize": "0.001",
             "minPrice": "0.001", "maxPrice": "100000"},
            {"filterType": "LOT_SIZE", "stepSize": "0.01",
             "minQty": "0.01", "maxQty": "100000"},
        ],
    }


def _exchange_info(symbols):
    return {"symbols": symbols}


def _ticker(symbol, qv, last=100.0):
    return {"symbol": symbol, "lastPrice": str(last),
            "quoteVolume": str(qv)}


def _book(symbol, spread_pct, last=100.0):
    half = last * spread_pct / 100.0 / 2.0
    return {"symbol": symbol, "bidPrice": str(last - half),
            "askPrice": str(last + half)}


def _premium(symbol, rate, now_ms, last=100.0):
    return {"symbol": symbol, "lastFundingRate": str(rate),
            "markPrice": str(last), "time": now_ms}


NOW = 1_700_000_000_000


def _snapshot_set(symbols_spec, now_ms=NOW):
    """symbols_spec: [(symbol, qv, spread_pct, rate)] → (info, t, b, p)."""
    info = _exchange_info([_sym_row(s, base=f"B{i}")
                           for i, (s, _, _, _) in enumerate(symbols_spec)])
    t = [_ticker(s, qv) for (s, qv, _, _) in symbols_spec]
    b = [_book(s, sp) for (s, _, sp, _) in symbols_spec]
    p = [_premium(s, r, now_ms) for (s, _, _, r) in symbols_spec]
    return info, t, b, p


class TestScanUniverse(unittest.TestCase):
    """SAF tarama: İKİ AYRI kapı (P0-B), filtreler, nedenler, maliyet."""

    def _scan(self, spec, **kw):
        info, t, b, p = _snapshot_set(spec)
        return scan_universe(info, t, b, p, now_ms=NOW, **kw)

    def test_full_pass_row(self):
        res = self._scan([("AAAUSDT", 50e6, 0.02, 0.0001)])
        rows = {r["symbol"]: r for r in res["rows"]}
        r = rows["AAAUSDT"]
        self.assertTrue(r["analysis"])
        self.assertTrue(r["execution_eligible"])
        self.assertEqual(r["status"], "EXECUTION_ELIGIBLE")
        self.assertEqual(r["data_reasons"], ())
        self.assertEqual(r["execution_reasons"], ())
        self.assertIsNotNone(r["tick_size"])
        self.assertIsNotNone(r["roundtrip_cost_pct"])
        self.assertEqual(res["stats"]["filter_pass"], 1)
        self.assertEqual(res["stats"]["execution_eligible_n"], 1)
        self.assertEqual(res["stats"]["universe_eligible"], 1)

    def test_liquidity_is_execution_block_not_analysis(self):
        """P0-B: düşük likidite analiz engeli DEĞİLDİR — sembol analiz
        evreninde KALIR (skor beyinde üretilecek), yalnız execution
        engellenir (SCORED_EXECUTION_BLOCKED)."""
        res = self._scan([("AAAUSDT", 1e6, 0.02, 0.0001)])
        r = res["rows"][0]
        self.assertTrue(r["analysis"])
        self.assertFalse(r["execution_eligible"])
        self.assertEqual(r["status"], "SCORED_EXECUTION_BLOCKED")
        self.assertEqual(r["data_reasons"], ())
        self.assertTrue(any("BR_ILLIQUID_24H" in x
                            for x in r["execution_reasons"]))
        self.assertNotIn("BR_ILLIQUID_24H",
                         res["stats"]["eliminated_by_reason"])
        self.assertEqual(res["stats"]["scored_execution_blocked_n"], 1)
        self.assertEqual(res["stats"]["analysis_universe"], 1)

    def test_spread_is_execution_block_not_analysis(self):
        """P0-B: geniş spread analiz engeli DEĞİLDİR."""
        res = self._scan([("AAAUSDT", 50e6, 0.5, 0.0001)])
        r = res["rows"][0]
        self.assertTrue(r["analysis"])
        self.assertEqual(r["status"], "SCORED_EXECUTION_BLOCKED")
        self.assertTrue(any("BR_SPREAD_TOO_WIDE" in x
                            for x in r["execution_reasons"]))

    def test_freshness_is_data_insufficient(self):
        """Veri bayatlığı VERİ sorunu → DATA_INSUFFICIENT (skor YOK)."""
        info, t, b, p = _snapshot_set([("AAAUSDT", 50e6, 0.02, 0.0001)],
                                      now_ms=NOW - 10 * 60 * 1000)
        res = scan_universe(info, t, b, p, now_ms=NOW,
                            market_max_age_ms=120_000)
        r = res["rows"][0]
        self.assertFalse(r["analysis"])
        self.assertEqual(r["status"], "DATA_INSUFFICIENT")
        self.assertTrue(any("BR_STALE_MARKET_DATA" in x
                            for x in r["data_reasons"]))
        self.assertEqual(res["stats"]["data_insufficient_n"], 1)

    def test_extreme_funding_is_execution_block(self):
        """|rate| > eşik → execution engeli (P0-B: analiz engeli DEĞİL;
        sinyal katmanı değişmez; skor üretilir, emir öncesi engellenir)."""
        res = self._scan([("AAAUSDT", 50e6, 0.02, 0.05)])
        r = res["rows"][0]
        self.assertTrue(r["analysis"])
        self.assertEqual(r["status"], "SCORED_EXECUTION_BLOCKED")
        self.assertTrue(any(x.startswith("SC_FUNDING_EXTREME")
                            for x in r["execution_reasons"]))
        self.assertNotIn("SC_FUNDING_EXTREME",
                         res["stats"]["eliminated_by_reason"])

    def test_normal_funding_not_blocked(self):
        res = self._scan([("AAAUSDT", 50e6, 0.02, 0.0001)])
        self.assertEqual(res["rows"][0]["status"], "EXECUTION_ELIGIBLE")

    def test_missing_price_lot_filters_is_execution_block(self):
        """PRICE_FILTER/LOT_SIZE eksik → stop kurulabilirliği YOK →
        execution engeli (P0-B: analiz engeli DEĞİL)."""
        row = _sym_row("AAAUSDT")
        row["filters"] = [row["filters"][0]]      # LOT_SIZE yok
        info = _exchange_info([row])
        t = [_ticker("AAAUSDT", 50e6)]
        b = [_book("AAAUSDT", 0.02)]
        p = [_premium("AAAUSDT", 0.0001, NOW)]
        res = scan_universe(info, t, b, p, now_ms=NOW)
        r = res["rows"][0]
        self.assertTrue(r["analysis"])
        self.assertEqual(r["status"], "SCORED_EXECUTION_BLOCKED")
        self.assertTrue(any(x.startswith("SC_FILTERS")
                            for x in r["execution_reasons"]))

    def test_invalid_tick_step_values(self):
        row = _sym_row("AAAUSDT")
        row["filters"][0]["tickSize"] = "0"       # bozuk süzgeç
        info = _exchange_info([row])
        t = [_ticker("AAAUSDT", 50e6)]
        b = [_book("AAAUSDT", 0.02)]
        p = [_premium("AAAUSDT", 0.0001, NOW)]
        res = scan_universe(info, t, b, p, now_ms=NOW)
        r = res["rows"][0]
        self.assertTrue(r["analysis"])
        self.assertEqual(r["status"], "SCORED_EXECUTION_BLOCKED")
        self.assertTrue(any(x == "SC_FILTERS_INVALID"
                            for x in r["execution_reasons"]))

    def test_non_perpetual_excluded_from_universe(self):
        row = _sym_row("QQQUSDT")
        row["contractType"] = "CURRENT_QUARTER"
        info = _exchange_info([row, _sym_row("AAAUSDT")])
        t = [_ticker("AAAUSDT", 50e6)]
        b = [_book("AAAUSDT", 0.02)]
        p = [_premium("AAAUSDT", 0.0001, NOW)]
        res = scan_universe(info, t, b, p, now_ms=NOW)
        self.assertEqual([r["symbol"] for r in res["rows"]],
                         ["AAAUSDT"])
        # INELIGIBLE_CONTRACT sayımı (operatör kabul kriteri)
        self.assertEqual(res["stats"]["ineligible_contract"], 1)

    def test_missing_market_data_fail_closed(self):
        info = _exchange_info([_sym_row("AAAUSDT")])
        res = scan_universe(info, [], [], [], now_ms=NOW)
        r = res["rows"][0]
        self.assertFalse(r["analysis"])
        self.assertEqual(r["status"], "DATA_INSUFFICIENT")
        self.assertIn("BR_STALE_MARKET_DATA",
                      res["stats"]["eliminated_by_reason"])

    def test_cost_evidence_uses_brain_model(self):
        """Maliyet kanıtı beyinle AYNI model (roundtrip_cost_pct) —
        tarayıcı kendi maliyet eşiği icat ETMEZ."""
        from canary_brain import roundtrip_cost_pct
        res = self._scan([("AAAUSDT", 50e6, 0.02, 0.0001)])
        r = res["rows"][0]
        self.assertAlmostEqual(
            r["roundtrip_cost_pct"],
            roundtrip_cost_pct(0.02, 0.0001, hold_bars=2.0), places=9)


class TestRankAndSelect(unittest.TestCase):
    """Dönürülmüş sıralama + TAM EVREN seçimi (P0 2026-12-12)."""

    @staticmethod
    def _rows(spec):
        info, t, b, p = _snapshot_set(spec)
        res = scan_universe(info, t, b, p, now_ms=NOW)
        return res["rows"]

    def test_rank_liquidity_descending(self):
        rows = self._rows([("AAAUSDT", 10e6, 0.02, 0.0001),
                           ("BBBUSDT", 50e6, 0.02, 0.0001)])
        ranked = rank_rows(rows)
        self.assertEqual([r["symbol"] for r in ranked],
                         ["BBBUSDT", "AAAUSDT"])

    def test_rank_tie_break_spread_then_funding_then_symbol(self):
        rows = self._rows([("CCCUSDT", 50e6, 0.03, 0.0001),
                           ("AAAUSDT", 50e6, 0.02, 0.0002),
                           ("BBBUSDT", 50e6, 0.02, 0.0001)])
        ranked = rank_rows(rows)
        self.assertEqual([r["symbol"] for r in ranked],
                         ["BBBUSDT", "AAAUSDT", "CCCUSDT"])

    def test_rank_deterministic(self):
        rows = self._rows([("AAAUSDT", 50e6, 0.02, 0.0001),
                           ("BBBUSDT", 50e6, 0.02, 0.0001),
                           ("CCCUSDT", 60e6, 0.02, 0.0001)])
        a = [r["symbol"] for r in rank_rows(rows)]
        b = [r["symbol"] for r in rank_rows(list(reversed(rows)))]
        self.assertEqual(a, b)

    def test_rank_includes_execution_blocked(self):
        """P0-B: execution engelli (düşük likidite) sembol DE sıralanır —
        sıralama ANALİZ evreninin tamamını kapsar."""
        rows = self._rows([("AAAUSDT", 50e6, 0.02, 0.0001),
                           ("ILLUSDT", 1e6, 0.02, 0.0001)])
        ranked = rank_rows(rows)
        self.assertEqual([r["symbol"] for r in ranked],
                         ["AAAUSDT", "ILLUSDT"])

    def test_select_universe_no_cap(self):
        """P0: üst-iki sınırı YOK — 5 kapı-geçen sembolün TAMAMI girer."""
        rows = self._rows([(f"S{i}USDT", (60 - i) * 1e6, 0.02, 0.0001)
                           for i in range(5)])
        uni = select_universe(rows)
        self.assertEqual(len(uni), 5)
        self.assertEqual([c["rank"] for c in uni], [1, 2, 3, 4, 5])
        self.assertEqual(uni[0]["symbol"], "S0USDT")
        self.assertTrue(all(c["status"] == "EXECUTION_ELIGIBLE"
                            for c in uni))

    def test_select_universe_keeps_blocked_with_reasons(self):
        """P0-B: execution engelli sembol SİLİNMEZ — analiz evreninde
        kalır, execution neden listesiyle artefakta girer (sessiz eleme
        YOK); sıralamaya DAHİL edilir (skorlanacak)."""
        rows = self._rows([("AAAUSDT", 50e6, 0.02, 0.0001),
                           ("ILLUSDT", 1e6, 0.02, 0.0001)])
        uni = select_universe(rows)
        self.assertEqual([c["symbol"] for c in uni],
                         ["AAAUSDT", "ILLUSDT"])
        ill = uni[1]
        self.assertTrue(ill["analysis"])
        self.assertFalse(ill["execution_eligible"])
        self.assertEqual(ill["status"], "SCORED_EXECUTION_BLOCKED")
        self.assertTrue(ill["execution_reasons"])
        self.assertTrue(any("BR_ILLIQUID_24H" in x
                            for x in ill["execution_reasons"]))

    def test_select_universe_order_ok_blocked_datainsufficient(self):
        """P0-B sırası: EXECUTION_ELIGIBLE (dondurulmuş sıralama) →
        SCORED_EXECUTION_BLOCKED (dondurulmuş sıralama) →
        DATA_INSUFFICIENT (sembol sırası)."""
        rows = self._rows([("AAAUSDT", 10e6, 0.02, 0.0001),
                           ("BBBUSDT", 50e6, 0.02, 0.0001),
                           ("ZILLUSDT", 1e6, 0.02, 0.0001),
                           ("AILLUSDT", 2e6, 0.02, 0.0001)])
        # STALEUSDT: bayat veri → DATA_INSUFFICIENT (ayrı taranır)
        info, t, b, p = _snapshot_set(
            [("STALEUSDT", 50e6, 0.02, 0.0001)], now_ms=NOW - 10 * 60_000)
        stale_res = scan_universe(info, t, b, p, now_ms=NOW,
                                  market_max_age_ms=120_000)
        rows = rows + stale_res["rows"]
        uni = select_universe(rows)
        self.assertEqual([c["symbol"] for c in uni],
                         ["BBBUSDT", "AAAUSDT", "AILLUSDT", "ZILLUSDT",
                          "STALEUSDT"])
        self.assertEqual(uni[4]["status"], "DATA_INSUFFICIENT")

    def test_selected_carries_cost_and_filter_evidence(self):
        rows = self._rows([("AAAUSDT", 50e6, 0.02, 0.0001)])
        c = select_universe(rows)[0]
        for k in ("symbol", "quote_volume_24h", "spread_pct",
                  "last_funding_rate", "price", "tick_size", "step_size",
                  "roundtrip_cost_pct", "analysis", "execution_eligible",
                  "status", "data_reasons", "execution_reasons"):
            self.assertIn(k, c)
        self.assertIsNotNone(c["roundtrip_cost_pct"])


def _uni_entry(rank, symbol, status="EXECUTION_ELIGIBLE",
               data_reasons=None, execution_reasons=None):
    """v3 universe girdisi (analysis/execution_eligible/status kuralları
    dahil — bayraklar status'tan TÜRETİLİR, tutarlılık korunur)."""
    if status == "EXECUTION_ELIGIBLE":
        analysis, exec_elig = True, True
        data_reasons, execution_reasons = [], []
    elif status == "SCORED_EXECUTION_BLOCKED":
        analysis, exec_elig = True, False
        data_reasons = []
        execution_reasons = list(execution_reasons or
                                 ["BR_ILLIQUID_24H:qv=1000000<5000000"])
    else:                                   # DATA_INSUFFICIENT
        analysis, exec_elig = False, False
        execution_reasons = []
        data_reasons = list(data_reasons or
                            ["BR_STALE_MARKET_DATA:missing=24hr"])
    return {"rank": rank, "symbol": symbol, "analysis": analysis,
            "execution_eligible": exec_elig, "status": status,
            "data_reasons": data_reasons,
            "execution_reasons": execution_reasons}


class _TmpBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "scanner_ranking.json")
        self.addCleanup(self.tmp.cleanup)

    def _artifact(self, universe=None, stats=None, now_ms=NOW, **kw):
        return build_artifact(
            universe if universe is not None else [], stats or
            {"universe_eligible": 0, "filter_pass": 0,
             "contracts_trading_fapi": 0, "market_data_covered": 0,
             "eliminated_by_reason": {}},
            now_ms=now_ms, **kw)


class TestArtifact(_TmpBase):
    def test_roundtrip_write_load(self):
        art = self._artifact(
            universe=[_uni_entry(1, "AAAUSDT")])
        write_artifact_atomic(self.path, art)
        got, reason = load_valid_artifact(self.path, now_ms=NOW + 1000)
        self.assertIsNone(reason)
        self.assertEqual(got["integrity_tag"], art["integrity_tag"])

    def test_atomic_no_tmp_leftover(self):
        art = self._artifact()
        write_artifact_atomic(self.path, art)
        leftovers = [f for f in os.listdir(self.tmp.name)
                     if f.startswith(".scanner_ranking.")]
        self.assertEqual(leftovers, [])

    def test_missing_file(self):
        art, reason = load_valid_artifact(self.path, now_ms=NOW)
        self.assertIsNone(art)
        self.assertIn("yok", reason)

    def test_corrupted_json(self):
        with open(self.path, "w") as f:
            f.write("{bozuk")
        art, reason = load_valid_artifact(self.path, now_ms=NOW)
        self.assertIsNone(art)

    def test_tamper_detected(self):
        art = self._artifact(
            universe=[_uni_entry(1, "AAAUSDT")])
        write_artifact_atomic(self.path, art)
        obj = json.load(open(self.path))
        obj["universe"][0]["symbol"] = "HHHACKUSDT"
        with open(self.path, "w") as f:
            json.dump(obj, f)
        got, reason = load_valid_artifact(self.path, now_ms=NOW + 1000)
        self.assertIsNone(got)
        self.assertIn("integrity_tag", reason)

    def test_stale_artifact_rejected(self):
        art = self._artifact(now_ms=NOW)
        write_artifact_atomic(self.path, art)
        got, reason = load_valid_artifact(
            self.path, now_ms=NOW + art["max_age_ms"] + 1)
        self.assertIsNone(got)
        self.assertIn("bayat", reason)

    def test_fresh_within_max_age(self):
        art = self._artifact(now_ms=NOW)
        write_artifact_atomic(self.path, art)
        got, reason = load_valid_artifact(
            self.path, now_ms=NOW + art["max_age_ms"] - 1)
        self.assertIsNone(reason)
        self.assertIsNotNone(got)

    def test_future_dated_rejected(self):
        art = self._artifact(now_ms=NOW + 60_000)
        write_artifact_atomic(self.path, art)
        got, reason = load_valid_artifact(self.path, now_ms=NOW)
        self.assertIsNone(got)
        self.assertIn("gelecek", reason)

    def test_schema_accepts_more_than_two(self):
        """P0: üst-iki sınırı KALDIRILDI — 3+ sembol geçerli artefakt."""
        art = self._artifact(universe=[
            _uni_entry(1, "A"), _uni_entry(2, "B"), _uni_entry(3, "C")])
        validate_artifact(art)          # ValueError YOK

    def test_schema_rejects_bad_rank(self):
        with self.assertRaises(ValueError):
            validate_artifact(self._artifact(universe=[
                {"rank": 2, "symbol": "A", "analysis": True,
                 "execution_eligible": True,
                 "status": "EXECUTION_ELIGIBLE",
                 "data_reasons": [], "execution_reasons": []}]))

    def test_schema_rejects_duplicate_symbol(self):
        with self.assertRaises(ValueError):
            validate_artifact(self._artifact(universe=[
                _uni_entry(1, "A"), _uni_entry(2, "A")]))

    def test_schema_rejects_eligible_with_reasons(self):
        """EXECUTION_ELIGIBLE kayıt neden taşıyamaz (çelişki)."""
        with self.assertRaises(ValueError):
            validate_artifact(self._artifact(universe=[
                {"rank": 1, "symbol": "A", "analysis": True,
                 "execution_eligible": True,
                 "status": "EXECUTION_ELIGIBLE",
                 "data_reasons": [], "execution_reasons": ["X"]}]))

    def test_schema_rejects_datainsufficient_without_reasons(self):
        """DATA_INSUFFICIENT kayıt veri nedeni ZORUNLU (sessiz eleme
        YOK; eksik veri sahte skor olarak değerlendirilMEZ)."""
        with self.assertRaises(ValueError):
            validate_artifact(self._artifact(universe=[
                {"rank": 1, "symbol": "A", "analysis": False,
                 "execution_eligible": False,
                 "status": "DATA_INSUFFICIENT",
                 "data_reasons": [], "execution_reasons": []}]))

    def test_schema_rejects_blocked_without_exec_reasons(self):
        """SCORED_EXECUTION_BLOCKED kayıt execution nedeni ZORUNLU."""
        with self.assertRaises(ValueError):
            validate_artifact(self._artifact(universe=[
                {"rank": 1, "symbol": "A", "analysis": True,
                 "execution_eligible": False,
                 "status": "SCORED_EXECUTION_BLOCKED",
                 "data_reasons": [], "execution_reasons": []}]))

    def test_schema_rejects_status_flag_contradiction(self):
        """status ile bayraklar çelişirse RED (fail-closed)."""
        with self.assertRaises(ValueError):
            validate_artifact(self._artifact(universe=[
                {"rank": 1, "symbol": "A", "analysis": True,
                 "execution_eligible": True,
                 "status": "DATA_INSUFFICIENT",
                 "data_reasons": ["BR_STALE_MARKET_DATA:x"],
                 "execution_reasons": []}]))

    def test_schema_rejects_unknown_status(self):
        with self.assertRaises(ValueError):
            validate_artifact(self._artifact(universe=[
                {"rank": 1, "symbol": "A", "analysis": True,
                 "execution_eligible": True, "status": "MAYBE",
                 "data_reasons": [], "execution_reasons": []}]))

    def test_schema_rejects_missing_status(self):
        with self.assertRaises(ValueError):
            validate_artifact(self._artifact(universe=[
                {"rank": 1, "symbol": "A", "analysis": True,
                 "execution_eligible": True,
                 "data_reasons": [], "execution_reasons": []}]))

    def test_schema_rejects_missing_fields(self):
        art = self._artifact()
        del art["stats"]
        with self.assertRaises(ValueError):
            validate_artifact(art)

    def test_schema_version_checked(self):
        art = self._artifact()
        art["schema_version"] = 99
        with self.assertRaises(ValueError):
            validate_artifact(art)

    def test_v1_artifact_rejected_fail_closed(self):
        """v1 ('selected' alanlı) artefakt RED — eski biçim sessizce
        işlenmez (beyin fail-closed scanner_red görür)."""
        art = self._artifact(universe=[_uni_entry(1, "AAAUSDT")])
        v1 = {k: v for k, v in art.items() if k != "universe"}
        v1["schema_version"] = 1
        v1["selected"] = [{"rank": 1, "symbol": "AAAUSDT"}]
        del v1["integrity_tag"]
        v1["integrity_tag"] = "0" * 64
        with open(self.path, "w") as f:
            json.dump(v1, f)
        got, reason = load_valid_artifact(self.path, now_ms=NOW + 1000)
        self.assertIsNone(got)
        self.assertIn("şema", reason)

    def test_v2_artifact_rejected_fail_closed(self):
        """v2 ('eligible' alanlı, P0) artefakt RED — P0-B v3 sözleşmesi
        ile SENKRON deploy (eski biçim sessizce işlenmez)."""
        art = self._artifact(universe=[_uni_entry(1, "AAAUSDT")])
        v2 = {k: v for k, v in art.items() if k != "universe"}
        v2["schema_version"] = 2
        v2["universe"] = [{"rank": 1, "symbol": "AAAUSDT",
                           "eligible": True, "reasons": []}]
        del v2["integrity_tag"]
        v2["integrity_tag"] = "0" * 64
        with open(self.path, "w") as f:
            json.dump(v2, f)
        got, reason = load_valid_artifact(self.path, now_ms=NOW + 1000)
        self.assertIsNone(got)
        self.assertIn("şema", reason)


class _FakeResponse:
    def __init__(self, status_code=200, payload=None, headers=None):
        self.status_code = status_code
        self._payload = payload
        self.headers = headers or {}

    def json(self):
        return self._payload

    def raise_for_status(self):
        if self.status_code >= 400:
            import requests
            raise requests.HTTPError(f"HTTP {self.status_code}")


class _FakeSession:
    """Sırayla önceden yüklenmiş yanıtlar döndürür."""

    def __init__(self, responses):
        self._responses = list(responses)
        self.calls = []

    def get(self, url, timeout=None):
        self.calls.append(url)
        r = self._responses.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


class TestBackoffAndRunScan(_TmpBase):
    """429/418 geri çekilme: koşu iptal, artefakt ÜZERİNE YAZILMAZ."""

    def _ok_responses(self, spec):
        info, t, b, p = _snapshot_set(spec)
        return [_FakeResponse(200, info), _FakeResponse(200, t),
                _FakeResponse(200, b), _FakeResponse(200, p)]

    def test_backoff_429_keeps_old_artifact(self):
        art = self._artifact(now_ms=NOW - 60_000)
        write_artifact_atomic(self.path, art)
        sess = _FakeSession([_FakeResponse(429, None,
                                           {"Retry-After": "60"})])
        rc, got = run_scan(artifact_path=self.path, now_ms=NOW,
                           client=PublicMarketClient(session=sess))
        self.assertEqual(rc, EXIT_BACKOFF)
        self.assertIsNone(got)
        # artefakt DEĞİŞMEDİ (bayat da olsa — beyin red nedeni görür)
        with open(self.path) as f:
            self.assertEqual(json.load(f)["integrity_tag"],
                             art["integrity_tag"])

    def test_backoff_418(self):
        sess = _FakeSession([_FakeResponse(418, None)])
        rc, _ = run_scan(artifact_path=self.path, now_ms=NOW,
                         client=PublicMarketClient(session=sess))
        self.assertEqual(rc, EXIT_BACKOFF)
        self.assertFalse(os.path.exists(self.path))

    def test_successful_scan_writes_full_universe(self):
        spec = [("AAAUSDT", 50e6, 0.02, 0.0001),
                ("BBBUSDT", 40e6, 0.03, 0.0001),
                ("CCCUSDT", 30e6, 0.04, 0.0001)]
        sess = _FakeSession(self._ok_responses(spec))
        rc, art = run_scan(artifact_path=self.path, now_ms=NOW,
                           client=PublicMarketClient(session=sess))
        self.assertEqual(rc, EXIT_OK)
        # P0: TAM evren — 3 kapı-geçen sembolün TAMAMI (üst-iki DEĞİL)
        self.assertEqual([c["symbol"] for c in art["universe"]],
                         ["AAAUSDT", "BBBUSDT", "CCCUSDT"])
        self.assertTrue(all(c["status"] == "EXECUTION_ELIGIBLE"
                            for c in art["universe"]))
        got, reason = load_valid_artifact(self.path, now_ms=NOW + 1000)
        self.assertIsNone(reason)
        self.assertEqual(len(got["universe"]), 3)
        # yalnız 4 toplu public GET — sembol başına istek YOK
        self.assertEqual(len(sess.calls), 4)
        for url in sess.calls:
            self.assertNotIn("?", url)     # per-symbol parametreli uç yok

    def test_scan_keeps_illiquid_with_reasons(self):
        spec = [("AAAUSDT", 50e6, 0.02, 0.0001),
                ("ILLUSDT", 1e6, 0.02, 0.0001)]
        sess = _FakeSession(self._ok_responses(spec))
        rc, art = run_scan(artifact_path=self.path, now_ms=NOW,
                           client=PublicMarketClient(session=sess))
        self.assertEqual(rc, EXIT_OK)
        uni = {c["symbol"]: c for c in art["universe"]}
        self.assertEqual(len(uni), 2)      # elenen sembol SİLİNMEDİ
        self.assertEqual(uni["AAAUSDT"]["status"], "EXECUTION_ELIGIBLE")
        # P0-B: düşük likidite ANALİZİ engellemez — sembol skorlanır,
        # yalnız execution aşamasında engellenir
        self.assertEqual(uni["ILLUSDT"]["status"], "SCORED_EXECUTION_BLOCKED")
        self.assertTrue(uni["ILLUSDT"]["analysis"])
        self.assertTrue(any("BR_ILLIQUID_24H" in x
                            for x in uni["ILLUSDT"]["execution_reasons"]))


class TestBrainUniverseIntegration(_TmpBase):
    """canary_brain_runner._universe: tarayıcı artefaktı sözleşmesi."""

    def _runner(self, artifact_path=None):
        from canary_brain_runner import BrainRunner
        db = os.path.join(self.tmp.name, "brain.db")
        log = os.path.join(self.tmp.name, "log")
        calls = []

        class _NoNet:
            def __getattr__(self, name):
                raise AssertionError(
                    "tarayıcı modunda exchangeInfo ÇAĞIRILMAMALI")

        class _R(BrainRunner):
            def _get(self, path, params=None, weight=1):
                calls.append(path)
                raise AssertionError("tarayıcı modunda ağ çağrısı YASAK")

        r = _R(db_path=db, log_dir=log, scanner_artifact_path=artifact_path)
        r._net_calls = calls
        # artefaktlar NOW (2023 fixture) üzerinde üretilir → saati dondur
        r._now_ms = lambda: NOW + 1000
        return r

    def test_valid_artifact_universe_is_full(self):
        """P0: TAM evren — artefakt TÜM sembolleri beyne taşır (execution
        engelli dahil; brain kendi kapılarıyla yeniden değerlendirir).
        P0-B: engelli sembolün execution nedenleri beyne TAŞINIR
        (skoru değil yalnız emir öncesini etkiler)."""
        art = self._artifact(universe=[
            _uni_entry(1, "AAAUSDT"), _uni_entry(2, "BBBUSDT"),
            _uni_entry(3, "CCCUSDT"),
            _uni_entry(4, "ILLUSDT", status="SCORED_EXECUTION_BLOCKED")])
        write_artifact_atomic(self.path, art)
        r = self._runner(self.path)
        symbols, discovery, info = r._universe()
        self.assertEqual(symbols,
                         ["AAAUSDT", "BBBUSDT", "CCCUSDT", "ILLUSDT"])
        self.assertIsNone(discovery)
        self.assertIn("scanner_ok", info)
        self.assertEqual(info["scanner_ok"]["universe_n"], 4)
        self.assertEqual(info["scanner_ok"]["eligible_n"], 3)
        self.assertEqual(info["scanner_ok"]["analysis_n"], 4)
        aer = info["scanner_ok"]["artifact_exec_reasons"]
        self.assertTrue(any("BR_ILLIQUID_24H" in x for x in aer["ILLUSDT"]))
        self.assertEqual(aer["AAAUSDT"], [])
        self.assertEqual(r._net_calls, [])

    def test_stale_artifact_fail_closed_no_candidates(self):
        art = self._artifact(universe=[
            _uni_entry(1, "AAAUSDT")], now_ms=NOW)
        write_artifact_atomic(self.path, art)
        r = self._runner(self.path)
        r._now_ms = lambda: NOW + art["max_age_ms"] + 1
        symbols, discovery, info = r._universe()
        self.assertEqual(symbols, [])
        self.assertIn("scanner_red", info)
        self.assertIn("bayat", info["scanner_red"])

    def test_missing_artifact_fail_closed(self):
        r = self._runner(os.path.join(self.tmp.name, "yok.json"))
        symbols, discovery, info = r._universe()
        self.assertEqual(symbols, [])
        self.assertIn("scanner_red", info)

    def test_tampered_artifact_fail_closed(self):
        art = self._artifact(universe=[_uni_entry(1, "AAAUSDT")])
        write_artifact_atomic(self.path, art)
        obj = json.load(open(self.path))
        obj["universe"][0]["symbol"] = "HHHACKUSDT"
        with open(self.path, "w") as f:
            json.dump(obj, f)
        r = self._runner(self.path)
        symbols, _, info = r._universe()
        self.assertEqual(symbols, [])
        self.assertIn("integrity_tag", info["scanner_red"])

    def test_v1_artifact_fail_closed(self):
        """v1 ('selected') artefakt → beyin aday ÜRETMEZ (fail-closed);
        eski biçim sessizce 'üst-iki'miş gibi işlenmez."""
        art = self._artifact(universe=[_uni_entry(1, "AAAUSDT")])
        v1 = {k: v for k, v in art.items() if k != "universe"}
        v1["schema_version"] = 1
        v1["selected"] = [{"rank": 1, "symbol": "AAAUSDT"}]
        del v1["integrity_tag"]
        v1["integrity_tag"] = "0" * 64
        with open(self.path, "w") as f:
            json.dump(v1, f)
        r = self._runner(self.path)
        symbols, _, info = r._universe()
        self.assertEqual(symbols, [])
        self.assertIn("scanner_red", info)

    def test_none_path_legacy_full_scan(self):
        """Path YOK → eski tam-keşif davranışı (test/replay uyumluluğu)."""
        from contract_discovery import discover_contracts
        from canary_brain import eligible_symbols
        r = self._runner(None)
        info = _exchange_info([_sym_row("AAAUSDT")])
        r._get = lambda path, params=None, weight=1: info
        symbols, discovery, sc = r._universe()
        self.assertEqual(symbols, ["AAAUSDT"])
        self.assertIsNone(sc)
        self.assertEqual(
            symbols, eligible_symbols(
                discover_contracts(fapi_info=info, dapi_info=None)))

    def test_held_positions_merged_into_universe(self):
        """Tutulan pozisyon sembolü korelasyon/boyutlama için evrende
        KALIR (artefakta olmasa bile)."""
        art = self._artifact(universe=[
            _uni_entry(1, "AAAUSDT"), _uni_entry(2, "BBBUSDT")])
        write_artifact_atomic(self.path, art)
        r = self._runner(self.path)
        r._held_positions = lambda: (["HELDUSDT"], None)
        symbols, _, _ = r._universe()
        self.assertEqual(symbols, ["AAAUSDT", "BBBUSDT", "HELDUSDT"])

    def test_held_not_duplicated(self):
        art = self._artifact(universe=[
            _uni_entry(1, "AAAUSDT"), _uni_entry(2, "BBBUSDT")])
        write_artifact_atomic(self.path, art)
        r = self._runner(self.path)
        r._held_positions = lambda: (["AAAUSDT"], None)
        symbols, _, _ = r._universe()
        self.assertEqual(symbols, ["AAAUSDT", "BBBUSDT"])


if __name__ == "__main__":
    unittest.main()
