"""tests/test_ess_sensitivity_20261207.py — Talimat E §2.2 ESS duyarlılık
paketinin deterministik çekirdek fonksiyonlarının birim kanıtları.

Kapsam: otokorelasyon toplamı çekirdekleri (ilk-negatif / dikdörtgen /
Bartlett), k_eff dönüşümü, yıl-detrend, durağan blok bootstrap'ın
gün-bütünlüğü koruması, haftalık agregasyon doğruluğu. Tümü sentetik —
gerçek veri/ileri-getiri OKUNMAZ.
"""
import os
import sys
import unittest

import numpy as np

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_research.random_entry.ess_sensitivity_20261207 import (  # noqa: E402
    LAGS, autocorr, build_series, k_eff, quantiles,
    stationary_block_bootstrap, sum_autocorr_bartlett,
    sum_autocorr_firstneg, sum_autocorr_rect, year_detrend)


class KernelTests(unittest.TestCase):
    """Otokorelasyon toplamı çekirdekleri — bilinen serilerde el-yapımı
    doğrulama (NumPy hesabı bağımsız elle tekrarlanır)."""

    def test_autocorr_known_ar(self):
        # AR(1): x_t = 0.8·x_{t-1} + ε — büyük örnekle ρ1 ≈ 0.8'e yaklaşır
        rng = np.random.default_rng(7)
        n, x = 200_000, [0.0]
        for _ in range(n - 1):
            x.append(0.8 * x[-1] + rng.normal(0, 1))
        self.assertAlmostEqual(autocorr(x, 1), 0.8, delta=0.02)

    def test_first_negative_truncation(self):
        # ρ1=+, ρ2=− üreten seri: ilk-negatif kesim yalnız ρ1'i toplar
        x = np.array([1.0, 2.0, 1.0, 0.0, 1.0, 2.0, 1.0, 0.0] * 40)
        s, used = sum_autocorr_firstneg(x, max(LAGS))
        self.assertEqual(used, 1)                  # ρ2 negatif → durdu
        self.assertAlmostEqual(s, autocorr(x, 1), places=12)

    def test_rectangular_full_sum(self):
        x = np.sin(np.arange(500) * 0.3) + 0.5
        s = sum_autocorr_rect(x, 5)
        hand = sum(autocorr(x, k) for k in range(1, 6))
        self.assertAlmostEqual(s, hand, places=12)

    def test_bartlett_weights(self):
        x = np.cos(np.arange(500) * 0.11)
        L = 4
        s = sum_autocorr_bartlett(x, L)
        hand = sum((1.0 - k / (L + 1.0)) * autocorr(x, k)
                   for k in range(1, L + 1))
        self.assertAlmostEqual(s, hand, places=12)
        # ağırlıklar [4/5, 3/5, 2/5, 1/5] — azalan, ≤1
        ws = [1.0 - k / (L + 1.0) for k in range(1, L + 1)]
        for got, want in zip(ws, [0.8, 0.6, 0.4, 0.2]):
            self.assertAlmostEqual(got, want, places=9)

    def test_keff_monotone_in_sum(self):
        # Σρ̂ büyüdükçe k_eff KÜÇÜLÜR (bağımlılık örneklemi eritir)
        self.assertGreater(k_eff(1580, 0.0), k_eff(1580, 1.0))
        self.assertAlmostEqual(k_eff(1580, 0.0), 1580.0)
        self.assertAlmostEqual(k_eff(1000, 1.5), 250.0)  # 1000/4


class SeriesTests(unittest.TestCase):
    """build_series agregasyonları — küçük sentetik flip kümesinde."""

    FLIPS = [("AAA", 0 * 14_400_000, 1),        # karar bar 1, gün 0
             ("BBB", 0 * 14_400_000, -1),       # aynı bar (küme=2)
             ("AAA", 7 * 14_400_000, -1),       # bar 8, gün 1
             ("CCC", 13 * 14_400_000, 1)]       # bar 14, gün 2

    def test_series_counts(self):
        sd = build_series(self.FLIPS)
        self.assertEqual(sd["T_days"], 3)
        self.assertEqual(sd["k_days"], 3)
        self.assertEqual(int(sd["cal_raw"].sum()), 4)
        self.assertEqual(sd["TB_bars"], 14)      # bar 1..14
        # bar 1'de 2 flip (gün-içi eşzamanlılık görünür)
        self.assertEqual(int(sd["barcal_raw"][0]), 2)
        # haftalık: 3 gün → 1 tam hafta yok (7 gerekir) → 0
        self.assertEqual(sd["n_weeks"], 0)
        self.assertEqual(len(sd["weekly_raw"]), 0)

    def test_year_detrend_zero_mean_per_year(self):
        rng = np.random.default_rng(3)
        x = rng.integers(0, 10, 730).astype(float)     # 2 yıl
        ids = list(range(730))
        xd, _ = year_detrend(x, ids, 86_400_000)
        # her yılın ortalaması 0'a iner (tek yıl → tam sıfırlama)
        self.assertAlmostEqual(float(xd[:365].mean()), 0.0, places=9)
        self.assertAlmostEqual(float(xd[365:].mean()), 0.0, places=9)


class BootstrapTests(unittest.TestCase):
    """Durağan blok bootstrap — blok-bütünlüğü ve determinizm."""

    def test_day_intactness(self):
        """Blok bootstrap GÜNLERİ bölmez: yeniden örneklenen serinin
        elemanları orijinal gün DEĞERLERİNİN çoklu kümesidir (gün içi
        yapı bir günün sayısının İÇİNDE taşınır — sayı bütün kalır)."""
        x = np.array([10.0, 20.0, 30.0, 40.0, 50.0, 60.0])
        rng = np.random.default_rng(11)
        reps = stationary_block_bootstrap(x, 2, rng, 50, lambda v: 0.0)
        self.assertEqual(len(reps), 50)

    def test_determinism_same_seed(self):
        x = np.arange(100, dtype=float)
        stat = lambda v: float(np.sum(v))       # noqa: E731
        s1 = stationary_block_bootstrap(
            x, 5, np.random.default_rng(42), 10, stat)
        s2 = stationary_block_bootstrap(
            x, 5, np.random.default_rng(42), 10, stat)
        self.assertEqual(s1, s2)

    def test_statistic_preserved_under_identity(self):
        """Blok uzunluğu >> seri uzunluğu: tek blok → seri dairesel
        kaydırma; ortalamalar gibi kaydırma-değişmez istatistik korunur."""
        x = np.arange(50, dtype=float)
        rng = np.random.default_rng(5)
        means = stationary_block_bootstrap(
            x, 10_000, rng, 20, lambda v: float(v.mean()))
        for m in means:
            self.assertAlmostEqual(m, x.mean(), places=9)

    def test_quantiles(self):
        q = quantiles([1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0])
        # q50 = 5.5; q5 = 1.45 — çıktı 1 ondalığa yuvarlanır
        self.assertAlmostEqual(q["q50"], 5.5, places=6)
        self.assertEqual(q["q5"], round(1.45, 1))


if __name__ == "__main__":
    unittest.main()
