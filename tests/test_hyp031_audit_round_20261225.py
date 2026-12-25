"""tests/test_hyp031_audit_round_20261225.py — HYP-031 geliştirme turu
(2026-12-25 kaptan denetimi F1–F11) kabul testleri.

F2  — aday kaydı dürüstlüğü:
      (a) bütçe aşımı iddiası: `pos_rem > 5` (kârlı kapanmış işlem) etkin
          riski AŞMAZ — SizingBrain risk_allowed min() üst sınırı (kanıt
          testi; kod değişikliği gerekmez).
      (b) sizing başarısız aday (SR_NO_RISK_BUDGET…) kayıtta REJECTED +
          neden olarak yazılır; funnel reason_counts'ta görünür;
          candidates yalnız gerçekten yürütülebilir adayları sayar.
      (d) yön simetrisi brain kaydında görünür: açık pozisyon yönündeki
          adaylar HYP031_DIRECTION_OCCUPIED ile REJECTED; karşı kanat
          aday olur; funnel hyp031.held_directions/direction_blocked.
F4  — fiyat sapması kapısı HYP-031 arm'inde kararı KALICI tüketmez;
      sapma kayda bilgilendirici yazılır; legacy davranışı BİREBİR.
F8  — bütçe dolu iken hipotetik boyut alanları (would_be_*) sizing
      çıktısında görünür; ok/reasons DEĞİŞMEZ.
F10 — E1 emniyet sınırları (max_stop_pct / min_notional) sınır testleri:
      etkin risk 5 USDT'yi aşmaz, koruma stop fiyatı > 0 kalır.
F6  — 168h tutma çıkışı + haftalık rotasyon ek senaryolar (RISK_AND_H1
      politikası altında da flip çıkışı yok; holding çıkışı idempotent).

Tümü sentetik (FakeExchange + geçici DB); ağ YOK, canlıya yazma YOK.
"""
import json
import os
import sqlite3
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_hyp031_entry_20261224 import (  # noqa: E402
    _BrainArmBase, _make_runner, H8LiveBase, H10LiveBase,
    NOW, TICK_NOW, WK2_NOW, WK3_NOW, hyp031_brain_record)
import canary_quality as cq  # noqa: E402
from canary_brain import MODEL_VERSION  # noqa: E402
from canary_brain_adapter import (BrainDecisionSource,  # noqa: E402
                                  brain_fixture_db, SIGNAL_SOURCE_BRAIN)
from canary_brain_runner import HYP031_DIRECTION_OCCUPIED  # noqa: E402
from canary_brain_sizing import SizingBrain  # noqa: E402
from canary_entry_source import (ENTRY_SOURCE_LEGACY,  # noqa: E402
                                 ENTRY_SOURCE_HYP031)
from canary_live import set_direction_enabled  # noqa: E402
from canary_risk import MAX_POSITION_NET_LOSS  # noqa: E402
from tests.blok28_1_fake import make_canary, prime  # noqa: E402


def _budget_blocked_sizing(calls):
    """_size_direction sahtesi: bütçe dolu → SR_NO_RISK_BUDGET."""
    def _size(s, d, gates, closes, sigma_bar, bar_ts_s, held_risk,
              held_series, account, budget_per, budget_total_consumed,
              hold_bars=None, sizing=None, confidence=None):
        calls.append((s, d))
        return {"ok": False,
                "reasons": ["SR_NO_RISK_BUDGET:pos=5.00 total=0.00"],
                "warnings": [], "capped_by": [],
                "stop_distance_pct": 30.0, "confidence": 1.0,
                "portfolio_factor": 1.0}
    return _size


def _ok_sizing(calls):
    """_size_direction sahtesi: başarılı boyutlama (bütçe müsait)."""
    def _size(s, d, gates, closes, sigma_bar, bar_ts_s, held_risk,
              held_series, account, budget_per, budget_total_consumed,
              hold_bars=None, sizing=None, confidence=None):
        calls.append((s, d))
        return {"ok": True, "reasons": [], "warnings": [], "capped_by": [],
                "stop_distance_pct": 30.0, "notional": 15.0,
                "qty": 0.15, "risk_usdt": 4.5, "confidence": 1.0,
                "portfolio_factor": 0.9}
    return _size


class TestF2SizingRejectedInRecord(_BrainArmBase):
    """F2(b) — bütçe/sizing reddi kayda KALICI neden olarak yazılır."""

    def _make_canary_db(self, held_sides):
        """Runner'ın canary DB okuma yolu için minimal defter (salt-okunur
        açılır): positions + funding. held_sides {sym: direction}."""
        cpath = os.path.join(self.tmp.name, "canary_live.db")
        con = sqlite3.connect(cpath)
        con.execute("CREATE TABLE IF NOT EXISTS positions (pos_id INTEGER "
                    "PRIMARY KEY, symbol TEXT, direction INTEGER, status "
                    "TEXT, realized REAL, entry_comm REAL, exit_comm REAL)")
        con.execute("CREATE TABLE IF NOT EXISTS funding (pos_id INTEGER, "
                    "amount REAL)")
        for i, (sym, d) in enumerate((held_sides or {}).items(), 1):
            con.execute("INSERT OR REPLACE INTO positions VALUES (?,?,?,?,"
                        "NULL,0,0)", (i, sym, int(d), "OPEN"))
        con.commit()
        con.close()
        return cpath

    def _run(self, sizing_fn=None, held_sides=None):
        runner = _make_runner(self.tmp.name, now_ms=NOW)
        self._patch_network(runner)
        if held_sides:
            runner.canary_db_path = self._make_canary_db(held_sides)
        calls = []
        runner._size_direction = (sizing_fn or _ok_sizing)(calls)
        try:
            summary = runner.run_cycle()
        finally:
            runner.db.close()
        con = sqlite3.connect(os.path.join(self.tmp.name, "brain.db"))
        try:
            rows = con.execute(
                "SELECT record_json FROM prediction_records").fetchall()
        finally:
            con.close()
        recs = [json.loads(r[0]) for r in rows]
        return summary, recs

    def test_budget_blocked_records_are_rejected_with_reason(self):
        summary, recs = self._run(sizing_fn=_budget_blocked_sizing)
        f = summary["funnel"]
        self.assertEqual(f["records"], 4)
        self.assertEqual(f["candidates"], 0,
                         "bütçe dolu → CANDIDATE YOK (dürüst sayım)")
        self.assertEqual(summary["decision"], "NO_TRADE")
        for r in recs:
            self.assertEqual(r["decision"], "REJECTED")
            self.assertTrue(any(x.startswith("SR_NO_RISK_BUDGET")
                                for x in r["rejection_reasons"]),
                            "SR_NO_RISK_BUDGET kayıtta kalıcı neden olmalı")
        rc = f["rejection_reason_counts"]
        self.assertEqual(rc.get("SR_NO_RISK_BUDGET"), 4)
        self.assertEqual(f["long_candidates"], 0)
        self.assertEqual(f["short_candidates"], 0)

    def test_sizing_ok_keeps_candidates(self):
        summary, recs = self._run(sizing_fn=_ok_sizing)
        f = summary["funnel"]
        self.assertEqual(f["candidates"], 4)
        self.assertEqual(summary["decision"], "CANDIDATE")

    def test_direction_occupied_rejects_that_wing_only(self):
        # açık LONG var → LONG kanadı HYP031_DIRECTION_OCCUPIED; SHORT aday
        summary, recs = self._run(
            sizing_fn=_ok_sizing, held_sides={"RIVERUSDT": 1})
        longs = [r for r in recs if r["direction"] == 1]
        shorts = [r for r in recs if r["direction"] == -1]
        self.assertEqual(len(longs), 2)
        self.assertEqual(len(shorts), 2)
        for r in longs:
            self.assertEqual(r["decision"], "REJECTED")
            self.assertTrue(any(x.startswith(HYP031_DIRECTION_OCCUPIED)
                                for x in r["rejection_reasons"]))
        for r in shorts:
            self.assertEqual(r["decision"], "CANDIDATE")
        f = summary["funnel"]
        self.assertEqual(f["long_candidates"], 0)
        self.assertEqual(f["short_candidates"], 2)
        info = f["hyp031"]
        self.assertEqual(info.get("held_directions"), [1])
        self.assertEqual(len(info.get("direction_blocked") or []), 2)


class TestF2aBudgetCapProof(unittest.TestCase):
    """F2(a) — pos_rem > 5 (kârlı kapanmış işlem) etkin riski AŞMAZ."""

    def test_position_budget_above_5_is_capped_by_sizing_brain(self):
        for sb in (SizingBrain(stop_sigma_mult=2.0),
                   SizingBrain(stop_sigma_mult=12.96,
                               max_stop_pct=50.0, min_notional=6.25)):
            out = sb.size(price=100.0, sigma_bar=0.02,
                          roundtrip_cost_pct=0.37,
                          position_budget_remaining=5.26,
                          total_budget_remaining=10.0,
                          confidence=1.0, held_positions=[],
                          available_balance=None, brackets=None)
            self.assertTrue(out["ok"])
            self.assertLessEqual(out["risk_usdt"],
                                 MAX_POSITION_NET_LOSS + 1e-9,
                                 "risk 5 USDT tavanını AŞAMAZ")
            self.assertLessEqual(out["risk_before_scaling"],
                                 MAX_POSITION_NET_LOSS + 1e-9)

    def test_zero_total_budget_still_blocks_with_pos_above_5(self):
        sb = SizingBrain(stop_sigma_mult=12.96, max_stop_pct=50.0,
                         min_notional=6.25)
        out = sb.size(price=100.0, sigma_bar=0.02,
                      roundtrip_cost_pct=0.37,
                      position_budget_remaining=5.26,
                      total_budget_remaining=0.0,
                      confidence=1.0, held_positions=[],
                      available_balance=None, brackets=None)
        self.assertFalse(out["ok"])
        self.assertTrue(any(r.startswith("SR_NO_RISK_BUDGET")
                            for r in out["reasons"]))


class TestF8HypotheticalSizing(unittest.TestCase):
    """F8 — bütçe dolu iken would_be_* hipotetik alanları (gözlem)."""

    def test_would_be_fields_present_when_budget_blocked(self):
        sb = SizingBrain(stop_sigma_mult=12.96, max_stop_pct=50.0,
                         min_notional=6.25)
        out = sb.size(price=100.0, sigma_bar=0.02,
                      roundtrip_cost_pct=0.37,
                      position_budget_remaining=5.0,
                      total_budget_remaining=0.0,
                      confidence=1.0, held_positions=[],
                      available_balance=None, brackets=None)
        self.assertFalse(out["ok"])
        self.assertEqual(out["reasons"],
                         ["SR_NO_RISK_BUDGET:pos=5.00 total=0.00"])
        self.assertAlmostEqual(out["would_be_stop_pct"], 25.92, places=2)
        # tam bütçeyle: risk 5 → notional 5/0.2592 ≈ 19.29
        self.assertAlmostEqual(out["would_be_notional"],
                               5.0 / 0.2592, places=2)
        self.assertLessEqual(out["would_be_risk_usdt"],
                             MAX_POSITION_NET_LOSS + 1e-9)

    def test_would_be_fields_absent_when_sizing_ok(self):
        sb = SizingBrain(stop_sigma_mult=12.96, max_stop_pct=50.0,
                         min_notional=6.25)
        out = sb.size(price=100.0, sigma_bar=0.02,
                      roundtrip_cost_pct=0.37,
                      position_budget_remaining=5.0,
                      total_budget_remaining=10.0,
                      confidence=1.0, held_positions=[],
                      available_balance=None, brackets=None)
        self.assertTrue(out["ok"])
        self.assertNotIn("would_be_notional", out)

    def test_would_be_uses_min_notional_floor(self):
        # hipotetik TAM bütçeyle (pos=5,total=10) hesaplanır; taban ancak
        # portföy harcırahi (pf = 1/(1+5/10) = 0.667) + geniş stop ile
        # devreye girer: stop = 12.96×5% = 64.8% → risk 3.33 → notional
        # 5.14 < 6.25 → taban 6.25; risk 6.25×0.648 = 4.05 ≤ 5.
        sb = SizingBrain(stop_sigma_mult=12.96, min_notional=6.25)
        out = sb.size(price=100.0, sigma_bar=0.05,
                      roundtrip_cost_pct=0.37,
                      position_budget_remaining=5.0,
                      total_budget_remaining=0.0,
                      confidence=1.0, held_positions=[(1.0, 5.0)],
                      available_balance=None, brackets=None)
        self.assertFalse(out["ok"])
        self.assertAlmostEqual(out["would_be_notional"], 6.25, places=2)
        self.assertLessEqual(out["would_be_risk_usdt"],
                             MAX_POSITION_NET_LOSS + 1e-9)


class TestF10SafetyBoundaries(unittest.TestCase):
    """F10 — E1 emniyet sınırları: risk ≤ 5, koruma stop fiyatı > 0."""

    def _check(self, sigma_bar, budget, total, confidence=1.0,
               held=None):
        sb = SizingBrain(stop_sigma_mult=12.96, max_stop_pct=50.0,
                         min_notional=6.25)
        return sb.size(price=100.0, sigma_bar=sigma_bar,
                       roundtrip_cost_pct=0.37,
                       position_budget_remaining=budget,
                       total_budget_remaining=total,
                       confidence=confidence,
                       held_positions=held or [],
                       available_balance=None, brackets=None)

    def test_risk_never_exceeds_5_and_protection_stop_positive(self):
        for sigma in (0.005, 0.02, 0.05, 0.115):
            for budget, total in ((5, 10), (3, 10), (5, 5), (1, 10),
                                  (5.26, 10)):
                out = self._check(sigma, budget, total)
                if not out["ok"]:
                    continue
                self.assertLessEqual(out["risk_usdt"],
                                     MAX_POSITION_NET_LOSS + 1e-9)
                # FIXED modda koruma stop'u 5 USDT bütçeden türer:
                # mesafe = 5/notional < %100 (LONG stop fiyatı > 0)
                self.assertGreater(out["notional"], 5.0)
                self.assertLess(5.0 / out["notional"], 1.0)

    def test_tiny_stop_floor_does_not_blow_risk(self):
        # σ çok küçük → stop %6; küçük bütçe (1 USDT) → notional 3.86 <
        # taban → taban 6.25; risk = 6.25×0.06 = 0.375 ≤ 5 ✓
        out = self._check(0.005, 1.0, 10.0)
        self.assertTrue(out["ok"])
        self.assertGreaterEqual(out["notional"], 6.25 - 1e-9)
        self.assertLessEqual(out["risk_usdt"],
                             MAX_POSITION_NET_LOSS + 1e-9)

    def test_cap_and_floor_together_high_vol_small_budget(self):
        out = self._check(0.115, 1.0, 10.0)   # çiğ stop %149 → tavan 50
        self.assertTrue(out["ok"])
        self.assertEqual(out["stop_distance_pct"], 50.0)
        self.assertGreaterEqual(out["notional"], 6.25 - 1e-9)
        self.assertLessEqual(out["risk_usdt"],
                             MAX_POSITION_NET_LOSS + 1e-9)
        self.assertLess(5.0 / out["notional"], 1.0)


class TestF4StaleGateArmScoped(H8LiveBase):
    """F4 — fiyat sapması HYP-031 arm'inde kararı kalıcı tüketmez."""

    def _make_with_price(self, records, price, entry_source):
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
        set_direction_enabled(self.lc.db_path, 1, True, "t", "test")
        set_direction_enabled(self.lc.db_path, -1, True, "t", "test")
        # kayıt fiyatı 100.0; canlı icra fiyatı FakeExchange'te 100 → sapma
        # için kaydın price'ını %3 düşük yaz (taze 100 vs beyin 97.08)
        return self.lc

    def test_hyp031_deviation_does_not_consume_decision(self):
        rec = hyp031_brain_record("APTUSDT", 1, composite_z=1.5)
        rec["price"] = 97.0            # canlı 100 → sapma %3.09 > %2
        self._make_with_price([rec], 100.0, ENTRY_SOURCE_HYP031)
        self._tick(self.lc)
        logs = self._orders_log()
        stale = [r for r in logs if r.get("kind") == "BRAIN_SIGNAL_STALE"]
        stale += [r for r in logs
                  if r.get("result") == "BRAIN_SIGNAL_STALE"]
        self.assertFalse(stale, "HYP-031'de sapma KALICI ret üretmemeli")
        # sapma bilgilendirici olarak kayda düşmeli
        dev = [r for r in logs if r.get("kind") == "BRAIN_PRICE_DEVIATION"]
        self.assertEqual(len(dev), 1)
        self.assertEqual(dev[0]["action"], "INFO_ONLY_HYP031")
        self.assertGreater(dev[0]["deviation_pct"], 2.0)
        # giriş zinciri DEVAM etmiş: canlı emir denemesi + pozisyon
        atts = [r for r in logs if r.get("kind") == "LIVE_ENTRY_ATTEMPT"]
        self.assertTrue(atts, "sapma girişi bloklamamalı")
        self.assertNotEqual(self.ex.positions["APTUSDT"]["positionAmt"],
                            0.0)

    def test_legacy_deviation_still_permanent_reject(self):
        from canary_entry_source import ENTRY_SOURCE_LEGACY as LEG
        rec = hyp031_brain_record("APTUSDT", 1, composite_z=1.5)
        rec["source"] = LEG
        rec["price"] = 97.0
        self._make_with_price([rec], 100.0, ENTRY_SOURCE_LEGACY)
        self._tick(self.lc)
        bds = [r for r in self._orders_log()
               if r.get("kind") == "BRAIN_DECISION"]
        self.assertTrue(bds)
        self.assertEqual(bds[0].get("result"), "BRAIN_SIGNAL_STALE",
                         "legacy davranış BİREBİR korunmalı")


class TestF6HoldingExitExtra(H10LiveBase):
    """F6 — 168h tutma çıkışı ek senaryolar."""

    def test_holding_exit_idempotent_across_ticks(self):
        self._make([hyp031_brain_record("APTUSDT", 1, ts=WK2_NOW,
                                        composite_z=1.5)])
        self._tick_at(WK2_NOW)
        pos = [p for p in self.lc.rm.open_positions()
               if p["symbol"] == "APTUSDT"][0]
        t = int(pos["entry_ts"]) + 168 * 3600 * 1000
        self.lc._hyp031_holding_exits(t)
        self.lc._hyp031_holding_exits(t + 60_000)
        logs = [r for r in self._orders_log()
                if r.get("kind") == "HYP031_HOLDING_EXIT"]
        # ikinci çağrıda exit_status zaten sürüyor → yeni tetik yok
        self.assertEqual(len(logs), 1)

    def test_risk_and_h1_policy_does_not_flip_exit_hyp031(self):
        # politika RISK_AND_H1 olsa bile hyp031'de flip çıkışı KAPALI
        self._make([hyp031_brain_record("APTUSDT", 1, ts=WK2_NOW,
                                        composite_z=1.5)])
        self.lc._set_state("brain_exit_policy", "RISK_AND_H1")
        self._tick_at(WK2_NOW)
        self.assertNotEqual(self.ex.positions["APTUSDT"]["positionAmt"],
                            0.0)
        self.lc.engine._state("APTUSDT")["dir"] = -1
        before = {p["pos_id"]: p["status"]
                  for p in self.lc.rm.open_positions()}
        self.lc._quality_target_exits(self.clock())
        after = {p["pos_id"]: p["status"]
                 for p in self.lc.rm.open_positions()}
        self.assertEqual(before, after)
        self.assertFalse([r for r in self._orders_log()
                          if r.get("kind") == "QUALITY_REVERSAL_EXIT"])

    def test_week_rollover_holding_exit_then_new_week_entry(self):
        # hafta 2 giriş → 168h sonra (hafta 3) tutma çıkışı + yeni hafta
        # slotu → yeni kesit girişi (tam döngü)
        self._make([hyp031_brain_record("APTUSDT", 1, ts=WK2_NOW,
                                        composite_z=1.5, notional=40.0)])
        self._tick_at(WK2_NOW)
        pos = [p for p in self.lc.rm.open_positions()
               if p["symbol"] == "APTUSDT"][0]
        t_exp = int(pos["entry_ts"]) + 168 * 3600 * 1000
        self.lc._hyp031_holding_exits(t_exp)
        ex_logs = [r for r in self._orders_log()
                   if r.get("kind") == "HYP031_HOLDING_EXIT"]
        self.assertEqual(len(ex_logs), 1)
        self.assertEqual(ex_logs[0]["result"]["status"], "EXIT_CONFIRMED")
        # FakeExchange reduce-only çıkışı anında doldurdu → defter kapandı;
        # hafta 3 döngüsü: yeni slot (week=3+) + yeni kesit
        self._cycle([hyp031_brain_record("APTUSDT", 1, ts=WK3_NOW,
                                         composite_z=1.5, notional=40.0)],
                    WK3_NOW)
        self._tick_at(WK3_NOW)
        self.assertNotEqual(self.ex.positions["APTUSDT"]["positionAmt"],
                            0.0, "yeni hafta slotu yenilenip giriş olmalı")


if __name__ == "__main__":
    unittest.main()
