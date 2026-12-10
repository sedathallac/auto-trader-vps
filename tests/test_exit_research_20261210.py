"""TALİMAT (kalan işler) §6 — AŞAMA 7 çıkış araştırması HARNESS testleri.

Araştırma betiği (canary_research/exit_models/research_exit_models_
20261210.py) çevrimdışıdır — canlı emir ÜRETEMEZ. Bu testler simülatörün
sözleşmelerini sentetik veriyle sabitler:

  X1  taban: 4h reversal çıkışı (flip'te çık + ters giriş)
  X2  sabit TP seviyesinde doluş (long); mum açılışı seviyeyi aşarsa
      AÇILIŞ fiyatı (gap doluşu)
  X3  aynı mumda TP+stop çakışması → STOP önce (köşümser kural)
  X4  flip-once guard: katman çıkışı sonrası AYNI 4h kovasında
      yeniden giriş YOK (flip bayrağı kovanın 16 mumu boyunca doğru
      kalır — churn hatası koruması)
  X5  partial: iki bacak TEK işlem kaydında birleşir; net = bacak
      getiri toplamı − giriş+çıkış maliyetleri − fonlama
  X6  re-entry modu: pozisyon yokken her tamamlanan 4h kovada aynı
      yönde yeniden giriş (üretim semantiği duyarlılığı)
  X7  eşlenik fark: aynı (sym, t_in) girişlerinde varyant−taban net
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import numpy as np

from canary_research.exit_models.research_exit_models_20261210 import (
    SymData, simulate, paired_diff, BAR15, BAR4, L4, COST_SIDE,
    FUND_PER_15M)


def make_sd(rows, symbol="TESTUSDT"):
    """Sentetik SymData — 15m OHLCV satırlarından (gerçek dosya YOK).

    rows: [(open_ts, o, h, l, c), ...] — süreklilik (tekdüze ts) şart."""
    sd = SymData.__new__(SymData)
    sd.symbol = symbol
    sd.n = len(rows)
    ts = [r[0] for r in rows]
    sd.ts = ts
    sd.o = [r[1] for r in rows]
    sd.h = [r[2] for r in rows]
    sd.l = [r[3] for r in rows]
    sd.c = [r[4] for r in rows]
    sd.atr = [1.0] * sd.n                     # sabit ATR (test)
    sd.rvol = [0.01] * sd.n
    sd.d15 = [0.0] * sd.n
    sd.d1 = [0.0] * sd.n
    sd.j1 = [0] * sd.n
    # 4h yönleri: her tamamlanan kova için testin kendisi belirler
    # (j4 → d4[jj]); d4 dizisini kova sayısına göre kur
    nbuckets = ts[-1] // BAR4 + 1
    sd.d4 = [0.0] * (nbuckets + 1)
    sd.d4_prev = [0.0] + sd.d4[:-1]
    sd.mom_t4 = [5.0] * (nbuckets + 1)        # kalite eşiği hep geçer
    sd.j4 = [t // BAR4 - 1 for t in ts]       # TAMAMLANMIŞ kova (look-
    return sd                                 # ahead korumalı biçim)


def set_dirs(sd, dirs_by_bucket):
    """{kova_endeksi: yön} — d4'ü kur (warmup sonrası)."""
    for j, d in dirs_by_bucket.items():
        sd.d4[j] = d
    sd.d4_prev = [0.0] + sd.d4[:-1]


def flat_rows(n, start=BAR4 * 200, px=100.0):
    """Sabit fiyatlı n adet 15m mum (o=h=l=c)."""
    return [(start + i * BAR15, px, px, px, px) for i in range(n)]


def fill(i, start, px=100.0):
    return start + i * BAR15, px, px, px, px


class TestSimulator(unittest.TestCase):
    START = BAR4 * 200          # 4h hizalı; j4 = 199'dan başlar
    N_BARS = 64                 # 4 kova

    def _base_dirs(self):
        # kova 200 (j4=199 tamamlandı): LONG flip; kova 202: SHORT flip
        return {199: 1.0, 200: 1.0, 201: 1.0, 202: -1.0, 203: -1.0}

    def _rows_trend(self):
        """Yükselen sonra düşen fiyat — TP/stop tetikleri için."""
        rows = []
        for i in range(self.N_BARS):
            px = 100.0 + i * 0.5            # uzun yükseliş
            if i >= 40:
                px = 100.0 + 39 * 0.5 - (i - 39) * 1.0   # sert düşüş
            rows.append(fill(i, self.START, px))
        return rows

    def test_x1_baseline_reversal_exit(self):
        sd = make_sd(flat_rows(self.N_BARS, self.START))
        set_dirs(sd, self._base_dirs())
        tr = simulate(sd, "baseline", {})
        # kova-200 ilk mumunda LONG giriş; SHORT flip kovası 202 however
        # TAMAMLANMASI için bucket 203 başı (mum 48) beklenir — look-ahead
        # YOK (eski (ts-1)//BAR4 formülü bunu mum 33'te yapıyordu)
        self.assertEqual(len(tr), 2)
        self.assertEqual(tr[0]["dir"], 1)
        self.assertEqual(tr[1]["dir"], -1)
        # j4[0] = 199 → flip (d4p=0 → 1): giriş 0. mumda
        self.assertEqual(tr[0]["t_in"], self.START)
        # SHORT yönü kova 202'de; tamamlanması = mum 48 (bucket 203 başı)
        rev_bar = 48
        self.assertEqual(tr[1]["t_in"],
                         self.START + rev_bar * BAR15)
        # sabit fiyatta gross=0; net = -maliyetler - fonlama (48 bar)
        expect = -2 * COST_SIDE - rev_bar * FUND_PER_15M
        self.assertAlmostEqual(tr[0]["net"], expect, places=9)

    def test_x2_tp_fill_and_gap(self):
        sd = make_sd(self._rows_trend())
        set_dirs(sd, {199: 1.0, 200: 1.0, 201: 1.0, 202: 1.0,
                      203: 1.0})            # reversal yok — TP izole
        tr = simulate(sd, "tp", {"tp": 0.05})
        self.assertEqual(len(tr), 1)
        t = tr[0]
        # giriş 100.0 (mum 0); fiyat i*0.5 → 105 = +5% mum 10'da
        self.assertEqual(t["t_out"], self.START + 10 * BAR15)
        # net = 0.05 - maliyetler - fonlama (10 tam bar: 0..9; çıkış
        # barı fonlama biriktirMEZ — yarım bar taşınma sayılmaz)
        expect = 0.05 - 2 * COST_SIDE - 10 * FUND_PER_15M
        self.assertAlmostEqual(t["net"], expect, places=9)

    def test_x2b_tp_gap_fills_at_open(self):
        # mum 9 kapanışı 104.5, mum 10 açılışı 108 → TP açılışta aşılır
        rows = self._rows_trend()
        o, h, l, c = 108.0, 108.0, 104.0, 107.0
        rows[10] = (rows[10][0], o, h, l, c)
        sd = make_sd(rows)
        set_dirs(sd, {199: 1.0, 200: 1.0, 201: 1.0, 202: 1.0, 203: 1.0})
        tr = simulate(sd, "tp", {"tp": 0.05})
        # TP mum 10'da AÇILIŞ fiyatından dolar (108 → +8%)
        expect = 0.08 - 2 * COST_SIDE - 10 * FUND_PER_15M
        self.assertAlmostEqual(tr[0]["net"], expect, places=9)

    def test_x3_stop_before_tp_same_bar(self):
        # aynı mumda hem TP (+5%) hem stop (iz) seviyesine değiyor →
        # STOP önce dolar (köşümser kural)
        rows = self._rows_trend()
        rows[10] = (rows[10][0], 100.0, 106.0, 90.0, 100.0)   # geniş bar
        sd = make_sd(rows)
        set_dirs(sd, {199: 1.0, 200: 1.0, 201: 1.0, 202: 1.0, 203: 1.0})
        tr_tp = simulate(sd, "tp", {"tp": 0.05})
        # TP yalnız (stop ailesi değil) → TP dolar; şimdi ikisi birden:
        tr = simulate(sd, "atr_trail", {"mult": 2.0})   # iz mesafesi 2
        # l=90 stop'a değer; h=106 → iz AYNI mumda 104'e yükselir
        # (pik güncellemesi stop kontrolünden önce — ön-kayıtlı) →
        # l=90 ≤ 104 → stop; TP de aynı barda (h≥105): STOP KAZANIR
        t = tr[0]
        self.assertEqual(t["overlay_exit"], True)
        # stop doluşu: açılış 100 ≤ stop 104 → AÇILIŞ fiyatından (gap)
        expect = 0.0 - 2 * COST_SIDE - 10 * FUND_PER_15M
        self.assertAlmostEqual(t["net"], expect, places=9)

    def test_x4_no_reentry_within_flip_bucket(self):
        # TP mum 10'da çıkartır; flip bayrağı kova boyunca doğru kalır
        # ama yeniden giriş YAPILMAZ (jj != last_entry_jj guard'ı)
        sd = make_sd(self._rows_trend())
        set_dirs(sd, {199: 1.0, 200: 1.0, 201: 1.0, 202: 1.0, 203: 1.0})
        tr = simulate(sd, "tp", {"tp": 0.05})
        self.assertEqual(len(tr), 1,
                         "aynı 4h kovasında yeniden giriş OLMAZ")
        # reentry=True ise SONRAKİ kovada (mum 16) yeniden girer
        tr2 = simulate(sd, "tp", {"tp": 0.05}, reentry=True)
        self.assertGreater(len(tr2), 1,
                           "re-entry modunda sonraki kovada yeniden giriş")

    def test_x5_partial_single_record(self):
        sd = make_sd(self._rows_trend())
        set_dirs(sd, {199: 1.0, 200: 1.0, 201: 1.0, 202: 1.0, 203: 1.0})
        tr = simulate(sd, "partial", {"trigger": 0.02, "frac": 0.5})
        self.assertEqual(len(tr), 1)             # TEK kayıt
        t = tr[0]
        self.assertEqual(t["n_legs"], 2)
        # bacak 1: %50 @ +2% (mum 4: 102.0); bacak 2: %50 @ reversal
        # yok → seri sonu kapanışı (mum 63: 100+39*0.5-24*1 = 95.5)
        last_px = 100.0 + 39 * 0.5 - (63 - 39) * 1.0
        gross = 0.5 * 0.02 + 0.5 * (last_px / 100.0 - 1.0)
        cost = COST_SIDE + 2 * 0.5 * COST_SIDE
        expect = gross - cost - 64 * FUND_PER_15M
        self.assertAlmostEqual(t["net"], expect, places=9)

    def test_x6_reentry_each_completed_bucket(self):
        sd = make_sd(flat_rows(self.N_BARS, self.START))
        set_dirs(sd, {199: 1.0, 200: 1.0, 201: 1.0, 202: -1.0, 203: -1.0})
        # taban + reentry: reversal'da çık+yeniden giriş aynı barda
        tr = simulate(sd, "baseline", {}, reentry=True)
        self.assertEqual(len(tr), 2)     # taban için flip-only ile aynı

    def test_x7_paired_diff(self):
        import canary_research.exit_models.\
            research_exit_models_20261210 as mod
        sd = make_sd(self._rows_trend())
        set_dirs(sd, {199: 1.0, 200: 1.0, 201: 1.0, 202: 1.0, 203: 1.0})
        base = simulate(sd, "baseline", {})
        var = simulate(sd, "tp", {"tp": 0.05})
        # sentetik ts'ler VAL_END'den küçük → eşik geçici sıfırlanır
        # (yalnız bu test; üretim sabiti DEĞİŞMEZ)
        old_ve = mod.VAL_END
        mod.VAL_END = 0
        try:
            pd = paired_diff(var, base)
        finally:
            mod.VAL_END = old_ve
        self.assertEqual(pd["n_paired"], 1)
        self.assertEqual(pd["n_oos"], 1)
        self.assertAlmostEqual(pd["oos_mean_diff"],
                               var[0]["net"] - base[0]["net"],
                               places=12)


if __name__ == "__main__":
    unittest.main()
