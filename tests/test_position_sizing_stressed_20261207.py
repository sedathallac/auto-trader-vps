#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_position_sizing_stressed_20261207.py — Talimat D §3 C4 birim
testleri: pozisyon boyutu SAF fonksiyonu (risk bütçesi ÷ stresli stop).

Koşum:  python3 -I -m unittest tests.test_position_sizing_stressed_20261207 -v
"""
import importlib.util
import math
import os
import unittest

_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "canary_research", "position_sizing_stressed_20261207.py")
_spec = importlib.util.spec_from_file_location("position_sizing_stressed", _PATH)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)
size_position_stressed = _mod.size_position_stressed


def _base(**over):
    """Tipik CANARY parametreleri (±% stop, taker gidiş-dönüş, 5 bar)."""
    kw = dict(
        risk_budget_usdt=100.0,
        entry_price=1.50,
        stop_price=1.485,          # %1 stop
        gap_pct=0.02,              # %0.02
        slippage_pct=0.03,         # %0.03
        commission_pct=0.09,       # %0.09 gidiş-dönüş (2×taker 0.045)
        funding_per_bar_pct=0.01,  # bar başına %0.01
        expected_hold_bars=30,
    )
    kw.update(over)
    return kw


class TestPositionSizingStressed(unittest.TestCase):
    """C4 saf fonksiyon — 13 test."""

    def test_basic_shape_and_units(self):
        r = size_position_stressed(**_base())
        for k in ("notional_usdt", "qty_base", "base_stop_distance_pct",
                  "stressed_stop_distance_pct", "stress_components_pct",
                  "loss_at_stressed_stop_usdt", "risk_budget_usdt"):
            self.assertIn(k, r)
        # temel mesafe %1
        self.assertAlmostEqual(r["base_stop_distance_pct"], 1.0, places=6)
        # stres ekleri: 0.02+0.03+0.09+0.01*30=0.44 → toplam %1.44
        self.assertAlmostEqual(r["stressed_stop_distance_pct"], 1.44, places=6)
        # notional = 100 / 0.0144
        self.assertAlmostEqual(r["notional_usdt"], 100.0 / 0.0144, places=6)
        # qty = notional / giriş
        self.assertAlmostEqual(r["qty_base"], r["notional_usdt"] / 1.50,
                               places=6)

    def test_loss_at_stressed_stop_equals_budget(self):
        """SÖZLEŞME: stresli senaryoda kayıp TAM risk bütçesi."""
        for rb in (10.0, 100.0, 1234.56):
            r = size_position_stressed(**_base(risk_budget_usdt=rb))
            self.assertAlmostEqual(r["loss_at_stressed_stop_usdt"], rb,
                                   places=6)

    def test_short_side_stop_above_entry(self):
        """SHORT: stop girişin ÜSTÜNDE — simetrik çalışmalı."""
        r = size_position_stressed(**_base(entry_price=1.50, stop_price=1.515))
        self.assertAlmostEqual(r["base_stop_distance_pct"], 1.0, places=6)
        # aynı stres → aynı notional
        r_long = size_position_stressed(**_base())
        self.assertAlmostEqual(r["notional_usdt"], r_long["notional_usdt"],
                               places=6)

    def test_bigger_stress_smaller_size(self):
        """MONOTONLUK: stres arttıkça boyut AZALIR."""
        r0 = size_position_stressed(**_base(gap_pct=0.0))["notional_usdt"]
        r1 = size_position_stressed(**_base(gap_pct=0.10))["notional_usdt"]
        r2 = size_position_stressed(**_base(gap_pct=0.50))["notional_usdt"]
        self.assertGreater(r0, r1)
        self.assertGreater(r1, r2)

    def test_longer_hold_more_funding_smaller_size(self):
        r5 = size_position_stressed(**_base(expected_hold_bars=5))["notional_usdt"]
        r50 = size_position_stressed(**_base(expected_hold_bars=50))["notional_usdt"]
        self.assertGreater(r5, r50)
        # funding bileşeni çizgisel
        c5 = size_position_stressed(
            **_base(expected_hold_bars=5))["stress_components_pct"][
                "funding_total_pct"]
        c50 = size_position_stressed(
            **_base(expected_hold_bars=50))["stress_components_pct"][
                "funding_total_pct"]
        self.assertAlmostEqual(c50, 10 * c5, places=6)

    def test_wider_stop_smaller_size(self):
        r1 = size_position_stressed(**_base())["notional_usdt"]
        r2 = size_position_stressed(**_base(stop_price=1.47))["notional_usdt"]  # %2 stop
        self.assertGreater(r1, r2)

    def test_zero_stress_equals_plain_risk_over_stop(self):
        """Stress parametreleri sıfır → klasik boyut = bütçe/mesafe."""
        r = size_position_stressed(**_base(gap_pct=0, slippage_pct=0,
                                           commission_pct=0,
                                           funding_per_bar_pct=0,
                                           expected_hold_bars=0))
        self.assertAlmostEqual(r["notional_usdt"], 100.0 / 0.01, places=6)
        self.assertAlmostEqual(r["stressed_stop_distance_pct"], 1.0, places=6)

    def test_fail_closed_nonpositive_inputs(self):
        for bad in (dict(risk_budget_usdt=0.0),
                    dict(risk_budget_usdt=-5.0),
                    dict(entry_price=0.0),
                    dict(entry_price=-1.0),
                    dict(stop_price=0.0)):
            with self.assertRaises(ValueError, msg=str(bad)):
                size_position_stressed(**_base(**bad))

    def test_fail_closed_stop_equals_entry(self):
        with self.assertRaises(ValueError):
            size_position_stressed(**_base(entry_price=1.50, stop_price=1.50))

    def test_fail_closed_nan_inf(self):
        for bad in (dict(risk_budget_usdt=float("nan")),
                    dict(risk_budget_usdt=float("inf")),
                    dict(entry_price=float("nan")),
                    dict(gap_pct=float("nan")),
                    dict(slippage_pct=float("inf")),
                    dict(commission_pct=float("nan")),
                    dict(funding_per_bar_pct=float("inf"))):
            with self.assertRaises(ValueError, msg=str(bad)):
                size_position_stressed(**_base(**bad))

    def test_fail_closed_bad_hold_type(self):
        for bad in (dict(expected_hold_bars=-1),
                    dict(expected_hold_bars=3.5),
                    dict(expected_hold_bars=True),
                    dict(expected_hold_bars="30")):
            with self.assertRaises(ValueError, msg=str(bad)):
                size_position_stressed(**_base(**bad))

    def test_fail_closed_negative_stress_params(self):
        """Negatif stres parametresi fail-closed (negatif maliyet saçma)."""
        with self.assertRaises(ValueError):
            size_position_stressed(**_base(gap_pct=-0.01))
        with self.assertRaises(ValueError):
            size_position_stressed(**_base(commission_pct=-0.09))

    def test_determinism_and_purity(self):
        """Aynı girdi → aynı çıktı; fonksiyon modül durumunu değiştirmez."""
        a = size_position_stressed(**_base())
        b = size_position_stressed(**_base())
        self.assertEqual(a, b)
        self.assertTrue(all(math.isfinite(v) for k, v in a.items()
                            if isinstance(v, float)))


if __name__ == "__main__":
    unittest.main(verbosity=2)
