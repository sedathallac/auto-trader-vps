"""P0 ULTRA (BÖLÜM F, 2026-12-14) — ACADEMIC V2 CANLI KARAR KAYNAĞI
hedefli kabul testleri (hazırlık belgesi CANARY_ACADEMIC_V2_LIVE_
MIGRATION_READINESS_20261213 §11 T1-T8).

Kapsam (YALNIZ kritik kabul davranışları — geniş/tekrarlı paket YOK):
  T1 weights fail-closed — artefakt yok/bozuk/sha uyuşmaz/sürüm uyuşmaz/
     factors=0/stale → UNAVAILABLE, skor YOK (legacy'ye geri düşüş YOK).
  T2 kompozit doğruluğu — sign-corrected eşit ağırlık z; bilinen girdiyle
     eldeki beklenen değer + DONMUŞ araştırma motoruyla altın-değer
     regresyonu (28/28 faktör, ff57667 port sözleşmesi).
  T3 PIT/bar sözleşmesi — son bar kapanmadan faktör hesaplanmaz; <181 bar
     → faktör YOK; ızgara delikleri/ters sıra fail-closed.
  T4 kaynak guard (§8) — v2 arm + source!="v2" aday → RET +
     V2_SOURCE_MISMATCH; emir GÖNDERİLMEZ. Doğru kaynaklı aday zincire
     girer (denetim alanlarıyla).
  T5 order key determinizmi — v2_composite_z sıralaması; eksik metrik
     demote (mevcut desen); legacy anahtar donmuş.
  T6 exit bağımsızlığı — v2 modunda açık pozisyon exit tick + koruma
     döngüsü çalışır; guard yalnız YENİ girişi bloklar.
  T7 tazelik/model sözleşmesi — bayat döngü / model uyuşmazlığı → aday
     YOK (adapter sözleşmelerinin v2 varyantı).
  T8 export bütünlüğü — export_v2_weights yalnız SUPPORTED yazar;
     sha-pin doğrulanır; SUPPORTED=0 → üretim YOK (exit 1).

Test izolasyonu: FakeExchange + sentetik BRAIN_DB + tmp artefaktlar;
ağ YOK, gerçek Binance emri YOK (talimat: hiçbir aşamada gerçek/test
emir gönderme — FakeExchange bellek içi).
"""
import importlib.util
import json
import math
import os
import random
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
import unittest

# ARŞİV (2026-12-23, operatör kararı): V2 arşive kaldırıldı — bu suit
# tarihsel referanstır. Canlı koddan v2 arm'i kaldırıldığı için yeni
# kodla ÇALIŞMAZ; canlı suite'te toplanmaz (bkz. archive/v2/README.md).
_HERE = os.path.dirname(os.path.abspath(__file__))                 # archive/v2
_ROOT = os.path.dirname(os.path.dirname(_HERE))                     # repo kökü
sys.path.insert(0, _HERE)
sys.path.insert(0, _ROOT)
raise unittest.SkipTest(
    "V2 arsive kaldirildi (2026-12-23) — tarihsel referans; canli koddan "
    "v2 arm'i kaldirildi, bu suit yeni kodla calismaz "
    "(archive/v2/README.md)")

from tests.blok28_1_fake import (FakeExchange, FakeClock, make_canary,  # noqa: E402
                                 prime, T0)
import canary_quality as cq  # noqa: E402
from canary_live import LiveCanary, set_direction_enabled  # noqa: E402
from canary_brain import MODEL_VERSION  # noqa: E402
from canary_brain_adapter import (BrainDecisionSource, BrainDecision,  # noqa: E402
                                  brain_fixture_db, SIGNAL_SOURCE_BRAIN,
                                  BA_CYCLE_STALE, BA_MODEL_MISMATCH)
from canary_v2_adapter import (  # noqa: E402
    ENTRY_SOURCE_LEGACY, ENTRY_SOURCE_V2, V2_MODEL_VERSION,
    WEIGHTS_SCHEMA_VERSION, COMPOSITE_RULE, WeightFactor, Weights,
    load_weights, weights_payload_sha256, score_factors,
    is_v2_candidate, score_symbol,
    V2W_MISSING, V2W_UNREADABLE, V2W_SCHEMA, V2W_SHA, V2W_VERSION,
    V2W_NO_FACTORS, V2W_FACTOR_UNKNOWN, V2W_ZREF, V2W_THRESHOLD,
    V2W_STALE, V2W_MIN_BARS)
from canary_v2_engine import (compute_factors, FACTOR_NAMES, HIST_BARS)  # noqa: E402

BAR = 4 * 3600 * 1000
NOW_MS = int(time.time() * 1000)


# ---------------------------------------------------------- weights fixture
def make_weights_payload(*, factors=None, thr=0.5,
                         version=V2_MODEL_VERSION, schema=WEIGHTS_SCHEMA_VERSION,
                         rule=COMPOSITE_RULE, min_bars=HIST_BARS,
                         gen_ms=None, extra=None):
    """Geçerli weights artefakt gövdesi (self_sha256 hariç)."""
    payload = {
        "schema_version": schema,
        "v2_model_version": version,
        "composite_rule": rule,
        "candidate_min_dir_z": thr,
        "min_bars": min_bars,
        "generated_at_ms": int(gen_ms if gen_ms is not None else NOW_MS),
        "factors": factors if factors is not None else [
            {"col": "A2", "expected_sign": 1,
             "z_ref": {"mean": 0.0, "sd": 1.0}},
            {"col": "B1", "expected_sign": -1,
             "z_ref": {"mean": 0.0, "sd": 1.0}}],
        "provenance": {"factors_supported_n": 2},
    }
    if extra:
        payload.update(extra)
    return payload


def write_weights_file(path, *, sha=None, **kw):
    payload = make_weights_payload(**kw)
    payload["self_sha256"] = sha if sha is not None else \
        weights_payload_sha256(payload)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    return payload


# ------------------------------------------- altın-değer sentetik evren
# DONMUŞ araştırma motoruyla (research/academic-multifactor-v2-20261212
# @ff57667 features.py) 28/28 faktör BİREBİR doğrulanmış üretim portu —
# /tmp/v2_golden_driver.py üretimi; altın değerler aşağıya gömülü
# (provenance: golden driver 2026-12-14, rel_tol=1e-12).
GOLDEN_BASE_TS = 1735689600000
GOLDEN_N_BARS = 400


def _synth_symbol(seed_off, n=GOLDEN_N_BARS):
    r = random.Random(9000 + seed_off)
    ts, o, h, l, c, qv = [], [], [], [], [], []
    px = 100.0 * (1.0 + seed_off * 0.37)
    for k in range(n):
        t = GOLDEN_BASE_TS + k * BAR
        drift = 0.0004 * math.sin(k / 37.0 + seed_off)
        ret = r.gauss(drift, 0.012)
        new_px = px * math.exp(ret)
        hi = max(px, new_px) * (1.0 + abs(r.gauss(0, 0.004)))
        lo = min(px, new_px) * (1.0 - abs(r.gauss(0, 0.004)))
        ts.append(t)
        o.append(px)
        h.append(hi)
        l.append(lo)
        c.append(new_px)
        qv.append(1.0e6 * (1.0 + r.random() * 4.0))
        px = new_px
    return list(zip(ts, o, h, l, c, qv))


def golden_universe():
    """(sym_bars, btc_bars, funding, market_cs) — altın-değer sürüsü."""
    sym_bars = _synth_symbol(1)
    universe = [_synth_symbol(s) for s in range(1, 13)]
    btc_bars = [(b[0], b[4] * 3.5) for b in _synth_symbol(77)]
    market_cs = {}
    btc_series = [(t, cl, cl, cl, cl, 2e6) for (t, cl) in btc_bars]
    for series in universe + [btc_series]:
        p = None
        for b in series:
            if p is not None:
                rr = math.log(b[4] / p)
                s, cnt = market_cs.get(b[0], (0.0, 0))
                market_cs[b[0]] = (s + rr, cnt + 1)
            p = b[4]
    rng = random.Random(20261214)
    funding = []
    ft = GOLDEN_BASE_TS
    while ft < GOLDEN_BASE_TS + GOLDEN_N_BARS * BAR:
        funding.append((ft, rng.uniform(-0.0003, 0.0005)))
        ft += 8 * 3600 * 1000
    return sym_bars, btc_bars, funding, market_cs


GOLDEN_FACTORS = {
    "A1": -0.04472805439390723, "A2": -0.20436025990756737,
    "A3": -0.005814023789504352, "A4": -0.0009151775279080759,
    "A5": 21.642959982740404, "A6": -16.128010353426234,
    "B1": 39.40518157306346, "B2": 0.09286356421115796,
    "B3": -1.6285457431553656, "B4": -0.015399156117955615,
    "C1": 0.014063887412430873, "C2": 0.5841589489420399,
    "C3": 0.8680785263931635, "C4": 0.49457284442044724,
    "C5": 0.22214072389592285, "C6": 0.5760272363229831,
    "D1": 1.0254428206306596, "D2": -0.1714674578908698,
    "D3": -0.04362690440854342, "D4": 0.00154002443799257,
    "D5": 0.15078123378058075, "E1": 0.00018374100264839405,
    "E2": 0.000133101218667543, "E3": 0.0025734379846169453,
    "F1": 0.07609386351904832, "F2": -0.2048040635384007,
    "F3": -0.0648441333569757, "F4": 0.5825635415555773,
}


def _golden_weights():
    """Altın-değer evreninde skoralanabilir 2 faktörlü weights."""
    return Weights(
        factors=(WeightFactor("A2", 1, 0.0, 1.0),
                 WeightFactor("B1", -1, 0.0, 1.0)),
        candidate_min_dir_z=0.5, v2_model_version=V2_MODEL_VERSION,
        min_bars=HIST_BARS, generated_at_ms=NOW_MS)


# --------------------------------------------------------------- T1
class TestT1WeightsFailClosed(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "w.json")
        write_weights_file(self.path)

    def tearDown(self):
        self.tmp.cleanup()

    def _load(self):
        return load_weights(self.path, now_ms=NOW_MS)

    def test_valid_artifact_ready(self):
        w, st = self._load()
        self.assertTrue(st.ready)
        self.assertIsNotNone(w)
        self.assertEqual(w.v2_model_version, V2_MODEL_VERSION)
        self.assertEqual([f.col for f in w.factors], ["A2", "B1"])
        self.assertEqual(w.candidate_min_dir_z, 0.5)

    def test_missing_file(self):
        w, st = load_weights(os.path.join(self.tmp.name, "yok.json"),
                             now_ms=NOW_MS)
        self.assertIsNone(w)
        self.assertFalse(st.ready)
        self.assertTrue(st.reason.startswith(V2W_MISSING))

    def test_unreadable(self):
        with open(self.path, "w") as f:
            f.write("{bozuk json")
        w, st = self._load()
        self.assertIsNone(w)
        self.assertTrue(st.reason.startswith(V2W_UNREADABLE))

    def test_schema_mismatch(self):
        write_weights_file(self.path, schema=99)
        w, st = self._load()
        self.assertIsNone(w)
        self.assertTrue(st.reason.startswith(V2W_SCHEMA))

    def test_composite_rule_mismatch(self):
        write_weights_file(self.path, rule="baska_kural")
        w, st = self._load()
        self.assertIsNone(w)
        self.assertTrue(st.reason.startswith(V2W_SCHEMA))

    def test_self_sha_mismatch(self):
        write_weights_file(self.path, sha="0" * 64)
        w, st = self._load()
        self.assertIsNone(w)
        self.assertTrue(st.reason.startswith(V2W_SHA))

    def test_model_version_mismatch(self):
        write_weights_file(self.path, version="canary-v2-ESKI")
        w, st = self._load()
        self.assertIsNone(w)
        self.assertTrue(st.reason.startswith(V2W_VERSION))

    def test_no_supported_factors(self):
        write_weights_file(self.path, factors=[])
        w, st = self._load()
        self.assertIsNone(w)
        self.assertTrue(st.reason.startswith(V2W_NO_FACTORS))

    def test_unknown_factor_col(self):
        write_weights_file(self.path, factors=[
            {"col": "ZZ9", "expected_sign": 1,
             "z_ref": {"mean": 0.0, "sd": 1.0}}])
        w, st = self._load()
        self.assertIsNone(w)
        self.assertTrue(st.reason.startswith(V2W_FACTOR_UNKNOWN))

    def test_invalid_zref(self):
        write_weights_file(self.path, factors=[
            {"col": "A2", "expected_sign": 1,
             "z_ref": {"mean": 0.0, "sd": 0.0}}])
        w, st = self._load()
        self.assertIsNone(w)
        self.assertTrue(st.reason.startswith(V2W_ZREF))

    def test_threshold_missing(self):
        p = make_weights_payload()
        del p["candidate_min_dir_z"]
        p["self_sha256"] = weights_payload_sha256(p)
        with open(self.path, "w") as f:
            json.dump(p, f)
        w, st = self._load()
        self.assertIsNone(w)
        self.assertTrue(st.reason.startswith(V2W_THRESHOLD))

    def test_min_bars_invalid(self):
        write_weights_file(self.path, min_bars=100)
        w, st = self._load()
        self.assertIsNone(w)
        self.assertTrue(st.reason.startswith(V2W_MIN_BARS))

    def test_stale_artifact(self):
        write_weights_file(self.path,
                           gen_ms=NOW_MS - 181 * 24 * 3600 * 1000)
        w, st = self._load()
        self.assertIsNone(w)
        self.assertTrue(st.reason.startswith(V2W_STALE))

    def test_future_generated_at(self):
        write_weights_file(self.path, gen_ms=NOW_MS + 48 * 3600 * 1000)
        w, st = self._load()
        self.assertIsNone(w)
        self.assertTrue(st.reason.startswith(V2W_STALE))

    def test_hand_edit_detected(self):
        # geçerli artefaktta TEK alan elle değiştirilir → sha bozulur
        with open(self.path) as f:
            p = json.load(f)
        p["candidate_min_dir_z"] = 0.9
        with open(self.path, "w") as f:
            json.dump(p, f)
        w, st = self._load()
        self.assertIsNone(w)
        self.assertTrue(st.reason.startswith(V2W_SHA))


# --------------------------------------------------------------- T2
class TestT2CompositeCorrectness(unittest.TestCase):

    def test_sign_corrected_equal_weight(self):
        w = _golden_weights()
        score = score_factors(w, {"A2": 2.0, "B1": 1.0})
        self.assertIsNotNone(score)
        # z(A2)=2 (işaret +1), z(B1)=1 (işaret −1) → (2−1)/2 = 0.5
        self.assertAlmostEqual(score["dir_long_z"], 0.5, places=12)
        # donmuş etiket sözleşmesi aynası
        self.assertAlmostEqual(score["dir_short_z"], -0.5, places=12)
        self.assertEqual(score["n_factors"], 2)

    def test_zref_shift_and_scale(self):
        w = Weights(
            factors=(WeightFactor("A2", 1, 1.0, 0.5),),
            candidate_min_dir_z=0.5, v2_model_version=V2_MODEL_VERSION,
            min_bars=HIST_BARS, generated_at_ms=NOW_MS)
        score = score_factors(w, {"A2": 3.0})
        self.assertAlmostEqual(score["dir_long_z"], 4.0, places=12)

    def test_missing_factor_no_score(self):
        w = _golden_weights()
        self.assertIsNone(score_factors(w, {"A2": 2.0}))          # B1 yok
        self.assertIsNone(score_factors(w, {"A2": 2.0, "B1": None}))
        self.assertIsNone(score_factors(w, {"A2": float("nan"),
                                            "B1": 1.0}))

    def test_zero_expected_sign_no_score(self):
        w = Weights(
            factors=(WeightFactor("A2", 0, 0.0, 1.0),),
            candidate_min_dir_z=0.5, v2_model_version=V2_MODEL_VERSION,
            min_bars=HIST_BARS, generated_at_ms=NOW_MS)
        self.assertIsNone(score_factors(w, {"A2": 2.0}))

    def test_candidate_threshold_from_artifact(self):
        w = _golden_weights()                                     # thr=0.5
        score = {"dir_long_z": 0.5, "dir_short_z": -0.5}
        self.assertTrue(is_v2_candidate(w, score, 1))             # 0.5≥0.5
        self.assertFalse(is_v2_candidate(w, score, -1))           # −0.5<0.5

    def test_score_symbol_golden_universe(self):
        sym, btc, funding, mcs = golden_universe()
        w = _golden_weights()
        score = score_symbol(w, sym, funding=funding, btc_bars=btc,
                             market_cs=mcs)
        self.assertIsNotNone(score)
        self.assertEqual(score["n_bars"], GOLDEN_N_BARS)
        # eldeki beklenen değer: altın A2/B1 üzerinden aynı formül
        exp = (GOLDEN_FACTORS["A2"] * 1 + GOLDEN_FACTORS["B1"] * -1) / 2
        self.assertAlmostEqual(score["dir_long_z"], exp, places=9)

    def test_engine_golden_28_factors(self):
        """Donmuş araştırma motoruyla birebirlik (ff57667 port sözleşmesi):
        28/28 faktör altın değerlerle karşılaştırılır (rel_tol=1e-12)."""
        sym, btc, funding, mcs = golden_universe()
        vals, miss = compute_factors(sym, funding=funding, btc_bars=btc,
                                     market_cs=mcs)
        self.assertEqual(miss, [])
        self.assertEqual(sorted(vals), sorted(FACTOR_NAMES))
        for k in FACTOR_NAMES:
            self.assertIsNotNone(vals[k], k)
            self.assertTrue(
                math.isclose(vals[k], GOLDEN_FACTORS[k],
                             rel_tol=1e-12, abs_tol=1e-12),
                f"{k}: port={vals[k]!r} altın={GOLDEN_FACTORS[k]!r}")

    def test_score_symbol_insufficient_bars(self):
        sym, btc, funding, mcs = golden_universe()
        w = _golden_weights()
        self.assertIsNone(score_symbol(w, sym[:180], funding=funding,
                                       btc_bars=btc, market_cs=mcs))


# --------------------------------------------------------------- T3
class TestT3PitBarContract(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.sym, cls.btc, cls.funding, cls.mcs = golden_universe()

    def test_insufficient_history(self):
        vals, miss = compute_factors(self.sym[:HIST_BARS - 1])
        self.assertEqual(miss, ["insufficient_history"])
        self.assertTrue(all(v is None for v in vals.values()))

    def test_non_ascending_rejected(self):
        bars = list(self.sym)
        bars[100], bars[101] = bars[101], bars[100]
        vals, miss = compute_factors(bars)
        self.assertEqual(miss, ["bar_series_not_ascending"])

    def test_grid_gap_rejected(self):
        bars = [b for i, b in enumerate(self.sym) if i != 350]
        vals, miss = compute_factors(bars)
        self.assertEqual(miss, ["grid_gap"])

    def test_asof_excludes_unclosed_last_bar(self):
        # tam seri (asof yok) — referans
        full, _ = compute_factors(self.sym, funding=self.funding,
                                  btc_bars=self.btc, market_cs=self.mcs)
        # asof = SON barın kapanışından 1 ms önce → son bar KAPANMAMIŞ
        last_open = self.sym[-1][0]
        asof = last_open + BAR - 2
        v_before, m_before = compute_factors(
            self.sym, funding=self.funding, btc_bars=self.btc,
            market_cs=self.mcs, asof_ms=asof)
        self.assertEqual(m_before, [])
        # son barı DÜŞMÜŞ seriyle birebir (PIT: kapanmamış veri yok)
        prefix, _ = compute_factors(self.sym[:-1], funding=self.funding,
                                    btc_bars=self.btc, market_cs=self.mcs)
        for k in FACTOR_NAMES:
            self.assertEqual(v_before[k], prefix[k], k)
        # tam seriyle FARKLI olmalı (son bar dahil değildir)
        self.assertNotEqual(v_before["A2"], full["A2"])

    def test_asof_at_close_includes_last_bar(self):
        full, _ = compute_factors(self.sym, funding=self.funding,
                                  btc_bars=self.btc, market_cs=self.mcs)
        close_ms = self.sym[-1][0] + BAR - 1
        v_at, _ = compute_factors(self.sym, funding=self.funding,
                                  btc_bars=self.btc, market_cs=self.mcs,
                                  asof_ms=close_ms)
        for k in FACTOR_NAMES:
            self.assertEqual(v_at[k], full[k], k)


# ------------------------------------------------ T4/T6 canlı harness
SYM = "ETHUSDT"
TICK_NOW = T0 + 100 * BAR


def v2_brain_record(symbol, direction, *, ts=TICK_NOW, price=100.0,
                    notional=80.0, ok=True, source=ENTRY_SOURCE_V2,
                    v2_model_version=V2_MODEL_VERSION,
                    v2_composite_z=1.5, **extra):
    """V2 kaynaklı beyin kaydı (PredictionRecord.to_dict biçimi + BÖLÜM F
    denetim alanları)."""
    rec = {"symbol": symbol, "direction": direction, "ts": ts,
           "cycle_id": 7, "decision": "CANDIDATE", "regime": "V2",
           "signal_score": None, "quality_threshold": 66.5,
           "quality_pass": True, "calibrated_probability": 0.34,
           "probability_is_calibrated": False,
           "expected_gross_return_pct": 1.6,
           "expected_net_return_pct": 1.1,
           "expected_transaction_costs_pct": 0.5,
           "funding_estimate_pct": 0.1, "slippage_estimate_pct": 0.03,
           "prediction_uncertainty_pct": 5.2, "stop_distance_pct": 2.0,
           "expected_holding_bars": 174.3, "expected_holding_hours": 697.2,
           "rejection_reasons": [],
           "model_version": MODEL_VERSION, "calibration_domain": "V2",
           "price": price, "spread_pct": 0.02, "quote_volume_24h": 9e7,
           "last_funding_rate": 0.0001, "momentum": 0.05, "mom_t": 2.0,
           "sigma_bar": 0.01,
           "sizing": {"ok": ok, "reasons": [], "warnings": [],
                      "capped_by": [], "stop_distance_pct": 2.0,
                      "notional": notional if ok else None,
                      "qty": (notional / price) if ok else None,
                      "risk_usdt": notional * 0.02 if ok else None},
           "source": source, "v2_model_version": v2_model_version,
           "v2_composite_z": v2_composite_z,
           "v2_factor_z": {"A2": 1.2, "B1": -0.3}}
    rec.update(extra)
    return rec


class V2LiveBase(unittest.TestCase):
    """FakeExchange + sentetik BRAIN_DB + entry_source=v2 arm'li canary."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.syms = ["APTUSDT", "ETHUSDT", "WLDUSDT"]
        self.ex.symbols = self.syms
        base = FakeExchange()
        self.ex.filters = dict(base.filters)
        novi = {"tickSize": "0.010", "stepSize": "0.01", "minQty": "0.01",
                "minNotional": "5", "quantityPrecision": 2,
                "pricePrecision": 4}
        for s in ("APTUSDT", "WLDUSDT"):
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
        self.brain_path = os.path.join(self.tmp.name, "brain.db")
        self.lc = None

    def tearDown(self):
        if self.lc is not None:
            self.lc.stop()
        self.tmp.cleanup()

    def _make(self, records, *, entry_source=ENTRY_SOURCE_V2):
        brain_fixture_db(self.brain_path, [{
            "cycle_id": 7, "ts": TICK_NOW, "decision": "CANDIDATE",
            "model_version": MODEL_VERSION, "universe_eligible": 519,
            "market_data_covered": 519, "liquid": 152, "history_warm": 152,
            "scored": 152, "records": records}])
        brain = BrainDecisionSource(
            db_path=self.brain_path, expected_model_version=MODEL_VERSION,
            now_ms=lambda: self.clock())
        self.lc = make_canary(
            self.tmp.name, self.ex, entry_policy=cq.ENTRY_POLICY_QUALITY,
            symbols=self.syms, signal_source=SIGNAL_SOURCE_BRAIN,
            brain_source=brain, entry_source=entry_source)
        prime(self.lc)
        self.lc._set_state("brain_exit_policy", "RISK_ONLY")
        # yön kilidi: varsayılan KAPALI (fail-closed) — pozitif yol
        # testleri açık operatör iznini modeller (test_brain_primary deseni)
        set_direction_enabled(self.lc.db_path, 1, True, "t", "test")
        set_direction_enabled(self.lc.db_path, -1, True, "t", "test")
        return self.lc

    def _tick(self, lc=None):
        lc = lc or self.lc
        if self.clock() < TICK_NOW:
            self.clock.advance(TICK_NOW - self.clock())
            for s in list(self.ex.mark_ts):
                self.ex.mark_ts[s] = self.clock()
            self.ex.book_ticker_time = {}
            for r in self.ex.premium_index():
                lc.rm.update_mark(r["symbol"], float(r["markPrice"]),
                                  int(r["time"]))
        return lc.strategy_tick(now_ms=self.clock())

    def _orders_log(self):
        p = os.path.join(self.tmp.name, "live_orders.jsonl")
        if not os.path.exists(p):
            return []
        return [json.loads(x) for x in open(p) if x.strip()]


# --------------------------------------------------------------- T4
class TestT4SourceGuard(V2LiveBase):

    def test_legacy_source_candidate_blocked_no_order(self):
        lc = self._make([v2_brain_record(SYM, 1, source=ENTRY_SOURCE_LEGACY)])
        out = self._tick()
        logs = self._orders_log()
        # guard olayı
        mism = [r for r in logs if r["kind"] == "V2_SOURCE_MISMATCH"]
        self.assertEqual(len(mism), 1)
        self.assertEqual(mism[0]["record_source"], ENTRY_SOURCE_LEGACY)
        self.assertEqual(mism[0]["expected_v2_model_version"],
                         V2_MODEL_VERSION)
        self.assertEqual(mism[0]["action"], "RETRYABLE_BLOCK")
        # emir GÖNDERİLMEDİ: giriş denemesi/beyin kararı yok, pozisyon yok
        self.assertFalse([r for r in logs
                          if r.get("kind") == "LIVE_ENTRY_ATTEMPT"])
        self.assertFalse([r for r in logs
                          if r.get("kind") == "BRAIN_DECISION"])
        self.assertEqual(out, [])
        self.assertEqual(self.ex.positions[SYM]["positionAmt"], 0.0)
        # tick görünürlüğü + aday zincirden çıkarıldı
        self.assertTrue(lc._last_brain_tick["v2_source_mismatched"])
        self.assertEqual(lc._last_brain_tick["candidates_seen"], 1)

    def test_v2_version_mismatch_blocked(self):
        self._make([v2_brain_record(SYM, 1,
                                    v2_model_version="canary-v2-ESKI")])
        self._tick()
        logs = self._orders_log()
        mism = [r for r in logs if r["kind"] == "V2_SOURCE_MISMATCH"]
        self.assertEqual(len(mism), 1)
        self.assertEqual(mism[0]["record_v2_model_version"], "canary-v2-ESKI")
        self.assertFalse([r for r in logs
                          if r.get("kind") == "LIVE_ENTRY_ATTEMPT"])

    def test_valid_v2_candidate_enters_chain_with_audit_fields(self):
        self._make([v2_brain_record(SYM, 1, v2_composite_z=1.5)])
        out = self._tick()
        self.assertNotEqual(out, [])
        logs = self._orders_log()
        # emir gönderildi + doldu (FakeExchange bellek içi); giriş
        # denemesi kaydı entry_source taşır (monitor §8.2 okur)
        atts = [r for r in logs
                if r.get("kind") == "LIVE_ENTRY_ATTEMPT"]
        self.assertTrue(atts)
        self.assertEqual(atts[0]["entry_source"], ENTRY_SOURCE_V2)
        self.assertNotEqual(self.ex.positions[SYM]["positionAmt"], 0.0)
        # guard olayı YOK (doğru kaynaklı)
        self.assertFalse([r for r in logs
                          if r["kind"] == "V2_SOURCE_MISMATCH"])

    def test_v2_audit_fields_on_brain_decision_record(self):
        # geçerli kaynak + geçersiz boyutlandırma → BLOCKED yolu
        # BRAIN_DECISION kaydını yazar; BÖLÜM F denetim alanları orada
        # görünür (entry_source/record_source/v2_model_version/v2_composite_z)
        self._make([v2_brain_record(SYM, 1, ok=False, notional=0,
                                    v2_composite_z=1.5)])
        self._tick()
        logs = self._orders_log()
        bds = [r for r in logs if r.get("kind") == "BRAIN_DECISION"]
        self.assertTrue(bds)
        self.assertEqual(bds[0]["entry_source"], ENTRY_SOURCE_V2)
        self.assertEqual(bds[0]["record_source"], ENTRY_SOURCE_V2)
        self.assertEqual(bds[0]["v2_model_version"], V2_MODEL_VERSION)
        self.assertEqual(bds[0]["v2_composite_z"], 1.5)
        self.assertEqual(bds[0]["result"], "BLOCKED")

    def test_unknown_entry_source_rejected_at_construction(self):
        # kurulum sözleşmesi: bilinmeyen entry_source → ValueError
        with self.assertRaises(ValueError):
            make_canary(self.tmp.name, self.ex,
                        entry_policy=cq.ENTRY_POLICY_QUALITY,
                        symbols=self.syms,
                        signal_source=SIGNAL_SOURCE_BRAIN,
                        brain_source=BrainDecisionSource(
                            db_path=self.brain_path),
                        entry_source="bilinmeyen")


# --------------------------------------------------------------- T5
def _dec(did, exp, record):
    return BrainDecision(
        decision_id=did, symbol="XUSDT", direction=1, ts=1, cycle_id=1,
        model_version="m", expected_net_return_pct=exp,
        expected_transaction_costs_pct=0.1, calibrated_probability=0.5,
        probability_is_calibrated=False,
        prediction_uncertainty_pct=1.0, stop_distance_pct=2.0,
        suggested_notional=10.0, suggested_quantity=1.0,
        rejection_reasons=(), calibration_domain=None, price=100.0,
        sizing={"ok": True}, record=record)


class TestT5OrderKeyDeterminism(unittest.TestCase):

    def test_v2_composite_z_primary(self):
        hi = _dec("BR1:XUSDT:1", 0.01, {"v2_composite_z": 2.0})
        lo = _dec("BR2:XUSDT:1", 9.99, {"v2_composite_z": 0.5})
        # z birincil: exp 9.99 olsa da z 0.5 olan SONA düşer
        ordered = sorted([lo, hi], key=LiveCanary._brain_candidate_order_key_v2)
        self.assertEqual([d.decision_id for d in ordered],
                         ["BR1:XUSDT:1", "BR2:XUSDT:1"])

    def test_missing_metric_demoted(self):
        full = _dec("BR1:XUSDT:1", 0.01, {"v2_composite_z": 0.1})
        no_z = _dec("BR2:XUSDT:1", 9.99, {})            # z yok
        no_exp = _dec("BR3:XUSDT:1", None, {"v2_composite_z": 5.0})
        ordered = sorted([full, no_z, no_exp],
                         key=LiveCanary._brain_candidate_order_key_v2)
        self.assertEqual(ordered[0].decision_id, "BR1:XUSDT:1")
        self.assertEqual({d.decision_id for d in ordered[1:]},
                         {"BR2:XUSDT:1", "BR3:XUSDT:1"})
        for d in ordered[1:]:
            self.assertEqual(
                LiveCanary._brain_candidate_order_key_v2(d)[0], 1)

    def test_tie_break_deterministic(self):
        a = _dec("BR1:XUSDT:1", 1.0, {"v2_composite_z": 2.0})
        b = _dec("BR2:XUSDT:1", 1.0, {"v2_composite_z": 2.0})
        k1 = LiveCanary._brain_candidate_order_key_v2(a)
        k2 = LiveCanary._brain_candidate_order_key_v2(b)
        self.assertEqual(k1[:3], k2[:3])
        self.assertLess(k1[3], k2[3])                   # decision_id artan
        self.assertEqual(
            LiveCanary._brain_candidate_order_key_v2(a),
            LiveCanary._brain_candidate_order_key_v2(a))  # deterministik

    def test_legacy_key_frozen_signal_score(self):
        # legacy anahtar sözleşmesi DEĞİŞMEDİ: signal_score kullanır,
        # v2_composite_z'a BAKMAZ
        a = _dec("BR1:XUSDT:1", 1.0, {"signal_score": 50.0,
                                      "v2_composite_z": -9.0})
        b = _dec("BR2:XUSDT:1", 1.0, {"signal_score": 70.0,
                                      "v2_composite_z": 9.0})
        ordered = sorted([a, b], key=LiveCanary._brain_candidate_order_key)
        self.assertEqual(ordered[0].decision_id, "BR2:XUSDT:1")


# --------------------------------------------------------------- T6
class TestT6ExitIndependence(V2LiveBase):

    def test_open_position_untouched_and_exit_tick_runs(self):
        # 1) doğru kaynaklı V2 adayıyla pozisyon aç
        self._make([v2_brain_record(SYM, 1)])
        self._tick()
        pos = self.lc.rm.open_positions()
        self.assertEqual(len(pos), 1)
        self.assertEqual(pos[0]["symbol"], SYM)
        # 2) RISK_AND_H1 onayıyla H1 hedef-yön çıkış katmanı aktif
        self.lc._set_state("brain_exit_policy", "RISK_AND_H1")
        # 3) yeni döngüde LEGACY kaynaklı aday → guard REDder; pozisyon
        #    ve çıkış/koruma katmanları DOKUNULMAZ çalışır
        brain_fixture_db(self.brain_path, [{
            "cycle_id": 8, "ts": TICK_NOW + BAR, "decision": "CANDIDATE",
            "model_version": MODEL_VERSION, "universe_eligible": 519,
            "market_data_covered": 519, "liquid": 152, "history_warm": 152,
            "scored": 152,
            "records": [v2_brain_record(SYM, 1, ts=TICK_NOW + BAR,
                                        source=ENTRY_SOURCE_LEGACY)]}])
        self.clock.advance(BAR)
        self._tick()
        logs = self._orders_log()
        self.assertTrue([r for r in logs
                         if r["kind"] == "V2_SOURCE_MISMATCH"])
        # pozisyon hâlâ açık (zorla kapatılmadı)
        pos2 = self.lc.rm.open_positions()
        self.assertEqual(len(pos2), 1)
        self.assertEqual(pos2[0]["symbol"], SYM)
        # H1 hedef-yön çıkış tick'i v2 modunda da çalıştı
        self.assertTrue([r for r in logs
                         if r["kind"] == "BRAIN_H1_EXIT_TICK"])
        # koruma döngüsü (risk tick) çalışır — pozisyon satırı korunur
        # (protection_status: exchange SL doğrulaması brain/v2 kaynağından
        # bağımsızdır; PROTECTION_PENDING üstü her değer kabul)
        row = self.lc._live_pos_row(pos2[0]["pos_id"]) or {}
        self.assertIn(row.get("protection_status"),
                      ("PROTECTED", "PROTECTION_PENDING"))


# --------------------------------------------------------------- T7
class TestT7FreshnessModelContract(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "brain.db")
        self.now = TICK_NOW

    def tearDown(self):
        self.tmp.cleanup()

    def _db(self, *, cycle_ts, model_version=MODEL_VERSION):
        brain_fixture_db(self.path, [{
            "cycle_id": 7, "ts": cycle_ts, "decision": "CANDIDATE",
            "model_version": model_version, "universe_eligible": 519,
            "records": [v2_brain_record(SYM, 1, ts=cycle_ts)]}])

    def _fresh(self):
        src = BrainDecisionSource(db_path=self.path,
                                  expected_model_version=MODEL_VERSION,
                                  now_ms=lambda: self.now)
        return src.fresh_candidates(now_ms=self.now)

    def test_stale_cycle_no_candidates(self):
        self._db(cycle_ts=self.now - 6 * 3600 * 1000)
        out = self._fresh()
        self.assertFalse(out["ok"])
        self.assertFalse(out["candidates"])
        self.assertTrue(any(BA_CYCLE_STALE in r for r in out["reasons"]))

    def test_model_mismatch_no_candidates(self):
        self._db(cycle_ts=self.now, model_version="baska-surum")
        out = self._fresh()
        self.assertFalse(out["ok"])
        self.assertTrue(any(BA_MODEL_MISMATCH in r for r in out["reasons"]))

    def test_v2_fields_propagate_to_brain_decision(self):
        self._db(cycle_ts=self.now)
        out = self._fresh()
        self.assertTrue(out["ok"])
        self.assertEqual(len(out["candidates"]), 1)
        d = out["candidates"][0]
        self.assertEqual(d.source, ENTRY_SOURCE_V2)
        self.assertEqual(d.v2_model_version, V2_MODEL_VERSION)
        self.assertEqual(d.v2_composite_z, 1.5)


# --------------------------------------------------------------- T8
# ARŞİV: export aracı da archive/v2/ altına taşındı (2026-12-23)
EXPORT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "export_v2_weights.py")
P_VAL_END_MS = 1772323200000        # 2026-03-01T00:00Z (prereg §7.1)
EXPORT_N = 1500


def _load_export_module():
    spec = importlib.util.spec_from_file_location(
        "export_v2_weights_test", EXPORT_PATH)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["export_v2_weights_test"] = mod
    spec.loader.exec_module(mod)
    return mod


def _make_research_dbs(dirpath, *, supported=(("A2", 1),)):
    """Fixture ic_results.db + features.db (TRAINVAL A2=1..N serisi)."""
    ic = os.path.join(dirpath, "ic_results.db")
    con = sqlite3.connect(ic)
    con.executescript("""
    CREATE TABLE factor_classification (col TEXT PRIMARY KEY, label TEXT,
        n_pass INTEGER, sign INTEGER, c3 TEXT, c4 TEXT, c5 TEXT, c6 TEXT,
        c7 TEXT, cluster_rep INTEGER, rw_q010_trainval REAL);
    """)
    for col, sign in supported:
        con.execute("INSERT INTO factor_classification VALUES "
                    "(?,?,?,?,?,?,?,?,?,?,?)",
                    (col, "SUPPORTED", 5, sign, "p", "p", "p", "p", "p",
                     1, 0.05))
    con.execute("INSERT INTO factor_classification VALUES "
                "(?,?,?,?,?,?,?,?,?,?,?)",
                ("B1", "NOT_PROVEN", 0, -1, "x", "x", "x", "x", "x",
                 0, 0.5))
    con.commit()
    con.close()
    feat = os.path.join(dirpath, "features.db")
    con = sqlite3.connect(feat)
    con.executescript("""
    CREATE TABLE factor_meta (name TEXT, expected_sign INTEGER);
    CREATE TABLE feat (seg TEXT, ts INTEGER, A2 REAL);
    """)
    for col, sign in supported:
        con.execute("INSERT INTO factor_meta VALUES (?,?)", (col, sign))
    con.execute("INSERT INTO factor_meta VALUES ('B1', -1)")
    rows = [("S", P_VAL_END_MS - (EXPORT_N - i) * 3600 * 1000, float(i + 1))
            for i in range(EXPORT_N)]
    con.executemany("INSERT INTO feat VALUES (?,?,?)", rows)
    con.commit()
    con.close()
    return ic, feat


class TestT8ExportIntegrity(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = self.tmp.name
        self.ic, self.feat = _make_research_dbs(self.d)
        self.prereg = os.path.join(self.d, "prereg.md")
        with open(self.prereg, "w") as f:
            f.write("donmus prereg\n")
        self.out = os.path.join(self.d, "canary_v2_weights.json")

    def tearDown(self):
        self.tmp.cleanup()

    def _run_export(self, out=None, thr="0.25", ic=None):
        return subprocess.run(
            [sys.executable, EXPORT_PATH,
             "--ic-results", ic or self.ic,
             "--features", self.feat,
             "--prereg", self.prereg,
             "--candidate-min-dir-z", thr,
             "--out", out or self.out],
            capture_output=True, text=True, timeout=120,
            cwd=os.path.dirname(EXPORT_PATH))

    def test_export_writes_only_supported_and_loads(self):
        r = self._run_export()
        self.assertEqual(r.returncode, 0, r.stderr + r.stdout)
        self.assertTrue(os.path.exists(self.out))
        w, st = load_weights(self.out, now_ms=NOW_MS)
        self.assertTrue(st.ready, st.reason)
        self.assertEqual([f.col for f in w.factors], ["A2"])  # B1 YOK
        self.assertEqual(w.factors[0].expected_sign, 1)
        self.assertEqual(w.candidate_min_dir_z, 0.25)         # CLI'den
        # z_ref TRAINVAL dağılımından: A2=1..N → mean=(N+1)/2
        self.assertAlmostEqual(w.factors[0].z_mean, (EXPORT_N + 1) / 2,
                               places=6)
        self.assertAlmostEqual(
            w.factors[0].z_sd,
            statistics.pstdev(range(1, EXPORT_N + 1)), places=6)
        # provenance taşınır
        with open(self.out) as f:
            p = json.load(f)
        self.assertEqual(p["provenance"]["factors_supported_n"], 1)
        self.assertEqual(p["provenance"]["p_val_end_ms"], P_VAL_END_MS)

    def test_hand_edit_breaks_sha(self):
        self.assertEqual(self._run_export().returncode, 0)
        with open(self.out) as f:
            p = json.load(f)
        p["candidate_min_dir_z"] = 0.99        # elle düzenleme
        with open(self.out, "w") as f:
            json.dump(p, f)
        w, st = load_weights(self.out, now_ms=NOW_MS)
        self.assertIsNone(w)
        self.assertTrue(st.reason.startswith(V2W_SHA))

    def test_zero_supported_refuses_exit1(self):
        ic0 = os.path.join(self.d, "ic_empty.db")
        con = sqlite3.connect(ic0)
        con.executescript("""
        CREATE TABLE factor_classification (col TEXT PRIMARY KEY, label TEXT,
            n_pass INTEGER, sign INTEGER, c3 TEXT, c4 TEXT, c5 TEXT, c6 TEXT,
            c7 TEXT, cluster_rep INTEGER, rw_q010_trainval REAL);
        INSERT INTO factor_classification VALUES
            ('A2','NOT_PROVEN',0,1,'x','x','x','x','x',0,0.5);
        """)
        con.commit()
        con.close()
        out2 = os.path.join(self.d, "yok.json")
        r = self._run_export(out=out2, ic=ic0)
        self.assertEqual(r.returncode, 1)
        self.assertFalse(os.path.exists(out2))     # artefakt ÜRETİLMEDİ

    def test_sign_conflict_with_meta_refuses(self):
        # classification SUPPORTED işareti factor_meta ile ÇAKIŞIYOR → RED
        ic2 = os.path.join(self.d, "ic_conflict.db")
        con = sqlite3.connect(ic2)
        con.executescript("""
        CREATE TABLE factor_classification (col TEXT PRIMARY KEY, label TEXT,
            n_pass INTEGER, sign INTEGER, c3 TEXT, c4 TEXT, c5 TEXT, c6 TEXT,
            c7 TEXT, cluster_rep INTEGER, rw_q010_trainval REAL);
        INSERT INTO factor_classification VALUES
            ('A2','SUPPORTED',5,-1,'p','p','p','p','p',1,0.05);
        """)
        con.commit()
        con.close()
        r = self._run_export(ic=ic2)
        self.assertEqual(r.returncode, 1)

    def test_mirror_aligned_with_adapter(self):
        """Ayna sabit/SHA fonksiyonu canary_v2_adapter ile HİZALI (tek
        sözleşme — repo dışı çalıştırmada düşüş aynası bozulmasın)."""
        mod = _load_export_module()
        self.assertEqual(mod.V2_MODEL_VERSION_FALLBACK, V2_MODEL_VERSION)
        payload = make_weights_payload()
        self.assertEqual(mod._payload_sha256_mirror(payload),
                         weights_payload_sha256(payload))


if __name__ == "__main__":
    unittest.main()
