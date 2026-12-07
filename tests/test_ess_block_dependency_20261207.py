#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_ess_block_dependency_20261207.py — ESS/blok-bağımlılık
fonksiyonlarının birim testleri (sentetik seri kontrolleri).

Koşum:  /usr/bin/python3 -I tests/test_ess_block_dependency_20261207.py -v
"""
import importlib.util
import os
import unittest

import numpy as np

_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                     "canary_research", "random_entry",
                     "ess_block_dependency_20261207.py")
_spec = importlib.util.spec_from_file_location("ess_block", _PATH)
_mod = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(_mod)


class TestESS(unittest.TestCase):
    """Sentetik seri kontrolleri — 8 test."""

    def test_autocorr_white_noise_near_zero(self):
        rng = np.random.default_rng(42)
        x = rng.normal(size=20000)
        for lag in (1, 2, 5):
            self.assertLess(abs(_mod.autocorr(x, lag)), 0.03)

    def test_autocorr_known_ar1(self):
        """AR(1), ρ=0.6 → lag-1 otokorelasyon ≈ 0.6."""
        rng = np.random.default_rng(7)
        n, rho = 200000, 0.6
        e = rng.normal(size=n)
        x = np.empty(n)
        x[0] = e[0]
        for i in range(1, n):
            x[i] = rho * x[i - 1] + e[i]
        self.assertAlmostEqual(_mod.autocorr(x, 1), rho, delta=0.01)

    def test_autocorr_constant_series_returns_zero(self):
        self.assertEqual(_mod.autocorr([5.0] * 100, 1), 0.0)

    def test_autocorr_lag_too_large_returns_zero(self):
        self.assertEqual(_mod.autocorr([1.0, 2.0, 3.0], 5), 0.0)

    def test_ess_white_noise_approx_n(self):
        rng = np.random.default_rng(11)
        x = rng.normal(size=50000)
        self.assertAlmostEqual(_mod.ess(x, max_lag=14), 50000, delta=1500)

    def test_ess_ar1_matches_theory(self):
        """AR(1) teorik ESS = T(1−ρ)/(1+ρ)."""
        rng = np.random.default_rng(13)
        n, rho = 200000, 0.5
        e = rng.normal(size=n)
        x = np.empty(n)
        x[0] = e[0]
        for i in range(1, n):
            x[i] = rho * x[i - 1] + e[i]
        theory = n * (1 - rho) / (1 + rho)
        self.assertAlmostEqual(_mod.ess(x, max_lag=14), theory,
                               delta=theory * 0.03)

    def test_sum_autocorr_stops_at_first_negative(self):
        # pozitif ρ'lar sonra negatif: kes kuralı
        x = list(np.sin(np.linspace(0, 3 * 3.14159, 500)))  # periyodik
        s = _mod.sum_autocorr(x, max_lag=10)
        self.assertGreaterEqual(s, 0.0)
        # lag-1 negatif seri (alterne) → ilk adımda kesilir, toplam 0
        self.assertEqual(_mod.sum_autocorr([1.0, -1.0] * 250,
                                           max_lag=5), 0.0)

    def test_determinism_same_input_same_output(self):
        rng = np.random.default_rng(99)
        x = rng.integers(0, 30, size=1000).astype(float)
        a = _mod.ess(x, max_lag=14)
        b = _mod.ess(x.tolist(), max_lag=14)
        self.assertEqual(a, b)

    def test_phi_and_cond_sd_against_frozen_numbers(self):
        """A2 donmuş sayılarıyla çapraz: sd(31857,1580)=0.2381;
        güç C1=0.1655, C2=0.4249."""
        self.assertAlmostEqual(_mod.cond_sd(31857, 1580), 0.2381, delta=0.0001)
        self.assertAlmostEqual(_mod.first_step_power(0.3023, 31857, 1580),
                               0.1655, delta=0.0002)
        self.assertAlmostEqual(_mod.first_step_power(0.4887, 31857, 1580),
                               0.4249, delta=0.0002)


def math_sqrt_inv():
    return 1.0


if __name__ == "__main__":
    unittest.main(verbosity=2)
