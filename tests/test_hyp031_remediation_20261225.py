"""tests/test_hyp031_remediation_20261225.py — HYP-031 entegrasyon
düzeltmeleri (2026-12-25 kök neden raporu K1–K5 + simetri).

Kapsam (her test ilgili K maddesine bağlıdır):
  K1 — 5TF oybirliği kapısı HYP-031 arm'inde UYGULANMAZ (legacy'de
       ZORUNLU kalır, davranış birebir).
  K2 — HYP-031 arm'i likidite tabanı prereg aralığı (varsayılan 200k);
       legacy 5M DEĞİŞMEZ; tarayıcı artefaktının 5M eşikli
       BR_ILLIQUID_24H nedeni bu arm'de düşer.
  K3 — HYP-031 sizing: sabit confidence=1.0 (eski V2 8-sembol
       kalibrasyonu DEĞİL) + holding_H'ye ölçekli stop
       (stop_sigma_mult × √42 → 2σ_haftalık); legacy birebir.
  K4 — aday sırası kanat-içi en güçlü üye önce: LONG z azalan,
       SHORT z ARTAN (en negatif z = en güçlü short; eski kusur).
  P1-4 — dolar-nötr simetri: HYP-031 arm'inde aynı yönde 2. pozisyon
       AÇILMAZ; karşı bacak adayı değerlendirilir.

Tümü sentetik (FakeExchange + geçici DB/geçici dizin); ağ YOK, emir
gerçek borsaya GİTMEZ.
"""
import json
import math
import os
import sqlite3
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_hyp031_entry_20261224 import (  # noqa: E402
    _BrainArmBase, _make_runner, H8LiveBase, H10LiveBase,
    NOW, TICK_NOW, WK2_NOW, WK2_NEXT, hyp031_brain_record)
from tests.blok28_1_fake import make_canary, prime  # noqa: E402
import canary_quality as cq  # noqa: E402
from canary_brain import MODEL_VERSION, BR_ILLIQUID_24H  # noqa: E402
from canary_brain_adapter import (BrainDecisionSource,  # noqa: E402
                                  brain_fixture_db, SIGNAL_SOURCE_BRAIN)
from canary_brain_runner import (BrainRunner,  # noqa: E402
                                 HYP031_CONFIDENCE,
                                 DEFAULT_HYP031_MIN_QUOTE_VOLUME_24H,
                                 DEFAULT_HYP031_HOLD_BARS)
from canary_entry_source import (ENTRY_SOURCE_LEGACY,  # noqa: E402
                                 ENTRY_SOURCE_HYP031)
from canary_hyp031 import (compute_cross_section,  # noqa: E402
                           select_quartiles)
from canary_live import LiveCanary, set_direction_enabled  # noqa: E402


class _Dec:
    """_brain_candidate_order_key_hyp031 için minimal karar nesnesi."""

    def __init__(self, symbol, direction, score):
        self.decision_id = f"d:{symbol}:{direction}"
        self.symbol = symbol
        self.direction = direction
        self.record = {"signal_score": score} if score is not None else {}


class TestK1TfGateArmScoped(H8LiveBase):
    """K1 — 5TF kapısı yalnız legacy arm'de ZORUNLU."""

    def _make_with_tf(self, records, entry_source):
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
            brain_source=brain, entry_source=entry_source,
            tf_gate_mode="REQUIRED")
        prime(self.lc)
        self.lc._set_state("brain_exit_policy", "RISK_ONLY")
        set_direction_enabled(self.lc.db_path, 1, True, "t", "test")
        set_direction_enabled(self.lc.db_path, -1, True, "t", "test")
        return self.lc

    def test_hyp031_arm_tf_gate_not_required(self):
        lc = self._make_with_tf(
            [hyp031_brain_record("APTUSDT", 1, composite_z=1.5)],
            ENTRY_SOURCE_HYP031)
        self.assertFalse(lc._tf_gate_required())
        # davranışsal: TF kanıtı SAĞLAYICISI YOK iken aday yine girer
        out = self._tick(lc)
        self.assertTrue(out)
        self.assertNotEqual(self.ex.positions["APTUSDT"]["positionAmt"],
                            0.0)
        self.assertEqual(lc._last_brain_tick.get("tf_prefiltered"), [])

    def test_legacy_arm_tf_gate_still_required(self):
        lc = self._make_with_tf([], ENTRY_SOURCE_LEGACY)
        self.assertTrue(lc._tf_gate_required())


class TestK2Hyp031Liquidity(_BrainArmBase):
    """K2 — HYP-031 arm'i likidite tabanı 200k (legacy 5M DEĞİL)."""

    def _quartile_member(self):
        from canary_hyp031 import anchor_open_ms
        comp, _ = compute_cross_section(self.bars_1h, anchor_open_ms(2))
        longs, shorts = select_quartiles(comp)
        return (longs + shorts)[0]

    def _run_with_qv(self, qv_str, *, artifact_illiquid=False):
        runner = _make_runner(self.tmp.name, now_ms=NOW)
        self._patch_network(runner)
        member = self._quartile_member()
        original = runner._market_snapshots

        def snapshots():
            tickers, books, premium = original()
            tickers = dict(tickers)
            tickers[member] = {"lastPrice": "100",
                               "quoteVolume": qv_str}
            return tickers, books, premium
        runner._market_snapshots = snapshots
        if artifact_illiquid:
            # tarayıcı artefaktı LEGACY 5M eşiğiyle BR_ILLIQUID_24H
            # yazmış olsa bile HYP-031 arm'inde bu neden DÜŞMELİ
            # (canlı taze ölçüm arm eşiğiyle yeniden yapılır).
            runner._universe = lambda: (
                self.syms, None,
                {"scanner_ok": {
                    "artifact_exec_reasons": {
                        member: [f"{BR_ILLIQUID_24H}:qv=1000000<5000000"]}}})
        try:
            runner.run_cycle()
        finally:
            runner.db.close()
        con = sqlite3.connect(os.path.join(self.tmp.name, "brain.db"))
        try:
            rows = con.execute(
                "SELECT record_json FROM prediction_records").fetchall()
        finally:
            con.close()
        recs = {json.loads(r[0])["symbol"]: json.loads(r[0]) for r in rows}
        return recs, member

    def test_qv_between_200k_and_5m_is_candidate_in_hyp031(self):
        recs, member = self._run_with_qv("1000000")
        self.assertNotIn(BR_ILLIQUID_24H,
                         " | ".join(recs[member]["rejection_reasons"]))
        self.assertEqual(recs[member]["decision"], "CANDIDATE")

    def test_qv_below_200k_still_rejected(self):
        recs, member = self._run_with_qv("100000")
        self.assertTrue(any(r.startswith(BR_ILLIQUID_24H)
                            for r in recs[member]["rejection_reasons"]))

    def test_artifact_legacy_illiquid_reason_dropped_for_hyp031(self):
        recs, member = self._run_with_qv("1000000",
                                         artifact_illiquid=True)
        self.assertNotIn(BR_ILLIQUID_24H,
                         " | ".join(recs[member]["rejection_reasons"]))
        self.assertEqual(recs[member]["decision"], "CANDIDATE")

    def test_default_constant_and_legacy_scanner_unchanged(self):
        self.assertEqual(DEFAULT_HYP031_MIN_QUOTE_VOLUME_24H, 200_000.0)
        r = BrainRunner(db_path=os.path.join(self.tmp.name, "x.db"),
                        log_dir=os.path.join(self.tmp.name, "xl"),
                        now_ms=lambda: 0)
        try:
            self.assertEqual(r.hyp031_min_quote_volume_24h, 200_000.0)
            # legacy scanner eşiği DEĞİŞMEDİ
            self.assertEqual(r.scanner.min_quote_volume_24h, 5_000_000.0)
        finally:
            r.db.close()


class TestK3Hyp031Sizing(_BrainArmBase):
    """K3 — sabit confidence=1.0 + haftalık ufka ölçekli stop."""

    def test_stop_sigma_mult_scaled_by_holding_horizon(self):
        r = _make_runner(self.tmp.name, now_ms=NOW)
        try:
            self.assertEqual(r.sizing.stop_sigma_mult, 2.0)
            self.assertAlmostEqual(r.hyp031_stop_sigma_mult,
                                   2.0 * math.sqrt(42.0), places=6)
            self.assertAlmostEqual(r.sizing_hyp031.stop_sigma_mult,
                                   r.hyp031_stop_sigma_mult, places=6)
        finally:
            r.db.close()

    def test_hyp031_record_passes_arm_sizing_and_confidence(self):
        from canary_hyp031 import anchor_open_ms
        r = _make_runner(self.tmp.name, now_ms=NOW)
        self._patch_network(r)
        calls = []

        def spy(s, d, gates, closes, sigma_bar, bar_ts_s, held_risk,
                held_series, account, budget_per, budget_total_consumed,
                hold_bars=None, sizing=None, confidence=None):
            calls.append((sizing, confidence, hold_bars))
            return {"ok": True, "reasons": [], "warnings": [],
                    "capped_by": [], "stop_distance_pct": 25.0,
                    "notional": 20.0, "qty": 0.2, "risk_usdt": 5.0}
        r._size_direction = spy
        try:
            r._hyp031_records(
                1, NOW, self.syms, self._gates(NOW), {}, self.engine,
                self._warm(), self.bar_ts, {}, {}, None, None, 0.0)
        finally:
            r.db.close()
        self.assertTrue(calls)
        for sizing, confidence, hold_bars in calls:
            self.assertIs(sizing, r.sizing_hyp031)
            self.assertEqual(confidence, HYP031_CONFIDENCE)
            self.assertEqual(confidence, 1.0)
            self.assertEqual(hold_bars, DEFAULT_HYP031_HOLD_BARS)
        _ = anchor_open_ms  # import doğrulama

    def test_weekly_stop_is_sqrt42_wider_than_legacy(self):
        r = _make_runner(self.tmp.name, now_ms=NOW)
        try:
            kw = dict(price=100.0, sigma_bar=0.02, roundtrip_cost_pct=0.37,
                      position_budget_remaining=5.0,
                      total_budget_remaining=10.0, confidence=1.0,
                      held_positions=[], available_balance=None,
                      brackets=None)
            lg = r.sizing.size(**kw)
            hy = r.sizing_hyp031.size(**kw)
            self.assertTrue(lg["ok"] and hy["ok"])
            self.assertAlmostEqual(
                hy["stop_distance_pct"] / lg["stop_distance_pct"],
                math.sqrt(42.0), places=6)
            # σ=2% → legacy stop %4; HYP-031 stop %25.92 →
            # notional = 5 / 0.2592 ≈ 19.29 (hard cap'ten küçük)
            self.assertAlmostEqual(hy["notional"], 5.0 / 0.2592, places=2)
        finally:
            r.db.close()

    def test_stop_cap_and_notional_floor_keep_protection_stop_valid(self):
        """Haftalık stop %100'ü aşarsa koruma stop fiyatı ≤0 olur (LONG);
        stop tavanı (50%) + notional tabanı (6.25) bunu engeller ve etkin
        risk MAX_POSITION_NET_LOSS'u AŞMAZ."""
        from canary_risk import MAX_POSITION_NET_LOSS
        r = _make_runner(self.tmp.name, now_ms=NOW)
        try:
            kw = dict(price=100.0, sigma_bar=0.06, roundtrip_cost_pct=0.37,
                      position_budget_remaining=5.0,
                      total_budget_remaining=10.0, confidence=1.0,
                      held_positions=[], available_balance=None,
                      brackets=None)
            hy = r.sizing_hyp031.size(**kw)
            self.assertTrue(hy["ok"])
            self.assertEqual(hy["stop_distance_pct"], 50.0)
            self.assertTrue(any(w.startswith("STOP_CAPPED")
                                for w in hy["warnings"]))
            # koruma stop mesafesi = 5/notional < %100 (fiyat > 0)
            self.assertLess(5.0 / hy["notional"], 1.0)
            # küçük bütçede notional tabanı devreye girer; risk ≤ 5 kalır
            kw2 = dict(kw, sigma_bar=0.02, position_budget_remaining=1.0)
            hy2 = r.sizing_hyp031.size(**kw2)
            self.assertTrue(hy2["ok"])
            self.assertGreaterEqual(hy2["notional"], 6.25 - 1e-9)
            self.assertTrue(any(w.startswith("MIN_NOTIONAL_FLOOR")
                                for w in hy2["warnings"]))
            self.assertLessEqual(hy2["risk_usdt"],
                                 MAX_POSITION_NET_LOSS + 1e-9)
        finally:
            r.db.close()


class TestK4OrderKeyWingAware(unittest.TestCase):
    """K4 — kanat-içi en güçlü üye önce (SHORT en negatif z önce)."""

    def test_long_wing_highest_z_first(self):
        a = _Dec("A", 1, 0.5)
        b = _Dec("B", 1, 2.5)
        ordered = sorted([a, b],
                         key=LiveCanary._brain_candidate_order_key_hyp031)
        self.assertEqual([d.symbol for d in ordered], ["B", "A"])

    def test_short_wing_most_negative_z_first(self):
        weak = _Dec("W", -1, -0.5)
        strong = _Dec("S", -1, -4.0)
        ordered = sorted([weak, strong],
                         key=LiveCanary._brain_candidate_order_key_hyp031)
        self.assertEqual([d.symbol for d in ordered], ["S", "W"],
                         "en negatif z = en güçlü SHORT ilk sırada olmalı")

    def test_missing_score_last(self):
        good = _Dec("G", 1, 0.2)
        miss = _Dec("M", 1, None)
        ordered = sorted([miss, good],
                         key=LiveCanary._brain_candidate_order_key_hyp031)
        self.assertEqual([d.symbol for d in ordered], ["G", "M"])


class TestP14DollarNeutralSymmetry(H10LiveBase):
    """P1-4 — hyp031 arm'inde 1 LONG + 1 SHORT simetri."""

    def test_same_direction_second_position_blocked_other_wing_enters(self):
        # hafta 2: ilk döngü → APTUSDT LONG açılır
        # notional 40+40=80 ≤ toplam 100 tavanı (iki pozisyon birlikte)
        self._make([hyp031_brain_record("APTUSDT", 1, ts=WK2_NOW,
                                        composite_z=2.0, notional=40.0)])
        self._tick_at(WK2_NOW)
        self.assertNotEqual(self.ex.positions["APTUSDT"]["positionAmt"],
                            0.0)
        # aynı hafta sonraki döngü: aynı yönde (LONG) ikinci aday +
        # karşı bacak (SHORT) adayı → LONG atlanır, SHORT girer
        self._cycle([hyp031_brain_record("ETHUSDT", 1, ts=WK2_NEXT,
                                         composite_z=1.8, notional=40.0),
                     hyp031_brain_record("WLDUSDT", -1, ts=WK2_NEXT,
                                         composite_z=-3.0,
                                         notional=40.0)], WK2_NEXT)
        self._tick_at(WK2_NEXT)
        self.assertEqual(self.ex.positions["ETHUSDT"]["positionAmt"], 0.0,
                         "aynı yönde ikinci pozisyon AÇILMAMALI")
        self.assertLess(self.ex.positions["WLDUSDT"]["positionAmt"], 0.0,
                        "karşı bacak (SHORT) açılmalı")
        logs = self._orders_log()
        sym = [r for r in logs
               if r.get("kind") == "HYP031_DIRECTION_SYMMETRY_SKIP"]
        self.assertEqual([r["symbol"] for r in sym], ["ETHUSDT"])
        self.assertEqual(sym[0]["action"], "RETRYABLE_BLOCK")
        skipped = self.lc._last_brain_tick.get("hyp031_direction_skipped")
        self.assertEqual([s["symbol"] for s in skipped], ["ETHUSDT"])

    def test_direction_reopens_after_position_close(self):
        self._make([hyp031_brain_record("APTUSDT", 1, ts=WK2_NOW,
                                        composite_z=2.0)])
        self._tick_at(WK2_NOW)
        self._close("APTUSDT")
        # pozisyon kapandı → LONG yönü serbest (hafta-2 slotu APTUSDT'ye
        # ait; BAŞKA sembol ETHUSDT LONG girebilir)
        self._cycle([hyp031_brain_record("ETHUSDT", 1, ts=WK2_NEXT,
                                         composite_z=1.8, notional=40.0)],
                    WK2_NEXT)
        self._tick_at(WK2_NEXT)
        self.assertNotEqual(self.ex.positions["ETHUSDT"]["positionAmt"],
                            0.0)


if __name__ == "__main__":
    unittest.main()
