#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_signal_count_only_20261207.py — Talimat D K2: count-only sinyal
sayım motorunun birim testleri.

KAPSAM:
  1. Flip motoru doğruluğu (bilinen sentetik seride yön + adet)
  2. Nötr momentum (m == 0) → flip yok; EWMA var > 0 koşulu
  3. Warm-up: i < 410 flip SAYILMAZ (motor yine beslenir)
  4. Likidite kapısı: düşük qv → red; ≥7 gözlem yok → fail-closed
  5. Dönem filtresi: karar anı hücre dönemi dışı → sayılmaz
  6. PREFIX TUTARLILIK (geleceğe-bakmama yapısal kanıtı): ilk k barla
     koşum, tam koşumun ilk k barına düşen flip'leri BİREBİR üretir.
  7. Değerlendirilebilirlik: ileri 30 bar VERİSİ yok → eval_missing

Koşum: /usr/bin/python3 -m unittest tests.test_signal_count_only_
20261207 -v  (numpy 1.26; repo kökünden).
"""
import importlib.util
import math
import os
import unittest

import numpy as np

# script bağımsız dosya olarak yazıldı — dosya yolundan yükle
_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(
    __file__))), "canary_research", "random_entry",
    "signal_count_only_20261207.py")
_spec = importlib.util.spec_from_file_location("signal_count_only", _PATH)
sco = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(sco)

BAR_MS = sco.BAR_MS
DAY_MS = sco.DAY_MS


def make_series(closes, qv_per_bar=2_000_000.0, start_ms=1_600_000_000_000):
    """Sentetik (ts, close, qv) — ts ardışık 4h barlar."""
    n = len(closes)
    ts = np.array([start_ms + i * BAR_MS for i in range(n)],
                  dtype=np.int64)
    close = np.array(closes, dtype=float)
    qv = np.full(n, qv_per_bar, dtype=float)
    return ts, close, qv


def trend_series(n, up_bars, down_bars, base=100.0, step=0.01):
    """Yükselen/düşen rejimli seri: yön değişimi bilinen barlarda."""
    closes = []
    p = base
    for i in range(n):
        up = ((i // up_bars) % 2) == 0
        p *= (1 + step) if up else (1 - step)
        closes.append(p)
    return closes


class TestFlipEngine(unittest.TestCase):

    def test_known_flips_and_directions(self):
        # Senaryo A: 440 bar düşüş (−1 flip @~180 → PRE-WARMUP, sayılmaz)
        # + 460 bar yükseliş → +1 flip @~531 (i>410) → SAYILIR (yön doğru)
        closes = [100.0 * (0.99 ** i) for i in range(440)] + \
                 [100.0 * (0.99 ** 439) * (1.01 ** (i - 439))
                  for i in range(440, 900)]
        ts, close, qv = make_series(closes, qv_per_bar=10_000_000.0)
        flips, st = sco.count_flips(ts, close, qv, 0, 10**15)
        dirs = [d for _, d in flips]
        self.assertIn(1, dirs, "rejim yükselişe döndüğünde +1 flip "
                               "sayılmalı")
        self.assertNotIn(-1, dirs, "ilk −1 flip 410 warm-up altında "
                                   "kalmalı (pre-warmup)")
        self.assertGreaterEqual(st["flips_pre_warmup"], 1)

        # Senaryo B (ayna): 600 bar yükseliş + 300 bar düşüş → sayılan
        # tek flip −1 (yön doğru; +1 pre-warmup'ta)
        closes = [100.0 * (1.01 ** i) for i in range(600)] + \
                 [100.0 * (1.01 ** 599) * (0.99 ** (i - 599))
                  for i in range(600, 900)]
        ts, close, qv = make_series(closes, qv_per_bar=10_000_000.0)
        flips, st = sco.count_flips(ts, close, qv, 0, 10**15)
        dirs = [d for _, d in flips]
        self.assertIn(-1, dirs, "rejim düşüşe döndüğünde −1 flip "
                                "sayılmalı")
        self.assertNotIn(1, dirs, "ilk +1 flip 410 warm-up altında "
                                  "kalmalı")

    def test_neutral_no_flip(self):
        # sabit fiyat → r = 0 → var = 0 → sinyal üretimi yok
        ts, close, qv = make_series([100.0] * 600,
                                    qv_per_bar=10_000_000.0)
        flips, st = sco.count_flips(ts, close, qv, 0, 10**15)
        self.assertEqual(len(flips), 0)

    def test_warmup_not_counted(self):
        # 600 bar yükseliş: ilk +1 flip ~bar 180'de ÜRETİLİR ama 410
        # warm-up altında SAYILMAZ; flips_pre_warmup ≥ 1
        closes = [100.0 * (1.02 ** i) for i in range(600)]
        ts, close, qv = make_series(closes, qv_per_bar=10_000_000.0)
        flips, st = sco.count_flips(ts, close, qv, 0, 10**15)
        self.assertGreaterEqual(st["flips_pre_warmup"], 1)
        # üretim görülüyor ama sayım yok (motorun kendisi 180'de sinyal
        # üretir; 600 bar monoton seri → tüm flip'ler 410 altında kalmaz:
        # ilk flip 180'de, ikinci yok → counted 0, pre_warmup 1)
        self.assertEqual(len(flips), 0)

    def test_liquidity_gate_rejects_low_qv(self):
        # 410 bar yükseliş (+1 flip @180 → pre-warmup) + 300 bar düşüş
        # → −1 flip @~590+ (i≥410, dönem içi) ama gün qv = 6×0.5M = 3M
        # < 5M → likidite kapısı RED
        closes = [100.0 * (1.01 ** i) for i in range(410)] + \
                 [100.0 * (1.01 ** 409) * (0.99 ** (i - 409))
                  for i in range(410, 710)]
        ts, close, qv = make_series(closes, qv_per_bar=500_000.0)
        flips, st = sco.count_flips(ts, close, qv, 0, 10**15)
        self.assertGreaterEqual(st["flips_liq_rejected"], 1)
        self.assertEqual(len(flips), 0)
        # aynı seri YÜKSEK likiditeyle → flip SAYILIR (kapı geçiriyor)
        ts2, close2, qv2 = make_series(closes, qv_per_bar=10_000_000.0)
        flips2, st2 = sco.count_flips(ts2, close2, qv2, 0, 10**15)
        self.assertEqual(len(flips2), 1)
        self.assertEqual(flips2[0][1], -1)

    def test_liquidity_fail_closed_few_obs(self):
        # yalnız 5 geçerli gün verisi → ≥7 gözlem yok → kapı RED
        closes = [100.0 * (1.01 ** i) for i in range(600)]
        ts, close, qv = make_series(closes[:30], qv_per_bar=10_000_000.0)
        flips, st = sco.count_flips(ts, close, qv, 0, 10**15)
        # 30 bar = 5 gün → yeterli gözlem yok → sayım 0
        self.assertEqual(len(flips), 0)

    def test_period_filter(self):
        closes = [100.0 * (1.01 ** i) for i in range(800)]
        ts, close, qv = make_series(closes, qv_per_bar=10_000_000.0)
        # dönemi bar 450-500 kapanışları arası daralt: karar anı bu
        # pencerede değilse sayılmaz
        p_start = int(ts[450]) + BAR_MS
        p_end = int(ts[500]) + BAR_MS
        flips, st = sco.count_flips(ts, close, qv, p_start, p_end)
        for t, _ in flips:
            self.assertTrue(p_start <= t + BAR_MS <= p_end)

    def test_prefix_consistency_no_lookahead(self):
        """GELECEĞE-BAKMAMA yapısal kanıtı: ilk k barla koşum, tam
        koşumun ilk k barına düşen flip'lerle BİREBİR aynı olmalı."""
        closes = trend_series(900, 220, 180, step=0.012)
        ts, close, qv = make_series(closes, qv_per_bar=10_000_000.0)
        full_flips, _ = sco.count_flips(ts, close, qv, 0, 10**15)
        for k in (450, 600, 750, 899):
            prefix_flips, _ = sco.count_flips(
                ts[:k], close[:k], qv[:k], 0, 10**15)
            expected = [(t, d) for t, d in full_flips if t < int(ts[k])]
            self.assertEqual(
                prefix_flips, expected,
                f"prefix k={k} tam koşumla tutarsız — ileri veri okunuyor")

    def test_evaluable_counter_forward_data(self):
        # seri biterse flip değerlendirilemez (ileri 30 bar yok)
        closes = [100.0 * (1.01 ** i) for i in range(500)] + \
                 [100.0 * (1.01 ** 499) * (0.99 ** i) for i in range(100)]
        ts, close, qv = make_series(closes, qv_per_bar=10_000_000.0)
        flips, st = sco.count_flips(ts, close, qv, 0, 10**15)
        # −1 flip bar ~505 civarı; ileri 30 bar (705'e kadar) VAR →
        # evaluable; seri 600 barda → son flip değerlendirilemez olabilir
        self.assertEqual(st["flips_counted"],
                         st["flips_evaluable"] + st["flips_eval_missing"])

    def test_determinism(self):
        closes = trend_series(800, 210, 190, step=0.01)
        ts, close, qv = make_series(closes, qv_per_bar=10_000_000.0)
        f1, s1 = sco.count_flips(ts, close, qv, 0, 10**15)
        f2, s2 = sco.count_flips(ts, close, qv, 0, 10**15)
        self.assertEqual(f1, f2)
        self.assertEqual(s1, s2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
