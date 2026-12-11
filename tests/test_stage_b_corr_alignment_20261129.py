"""CANARY MASTER EK AŞAMA B (K2) 2026-11-29 — KORELASYON ZAMAN
HİZALAMASI testleri.

Dış inceleme K2: eski _corr adayın TAM closes (~410 bar) serisini
tutulanın son 181 barıyla DİZİN 0'dan zip'liyordu → adayın en eski
180 getirisi tutulanın pencere-i en eski 180 getirisiyle eşleşiyordu
(farklı dönemler). Düzeltme: corr_aligned — ortak bar timestamp'lerine
göre hizalama, getiri yalnız Δts==BAR_MS ardışık ortak barlar arasında,
eksik bar örnek üretmez, NaN/∞/duplicate-ts None, <60 örnek None
(korelasyon=0 VARSAYILMAZ — sizing None'u 1.0 konservatif sayar).

Yalnızca BU aşamanın YENİ senaryoları. unshare -Urn; ağ YOK.
"""
import math
import os
import random
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_brain_runner import BAR_MS, MIN_CORR_SAMPLES, corr_aligned

T0 = 1_790_000_000_000 // BAR_MS * BAR_MS


def _ts(n, start=T0):
    return [start + i * BAR_MS for i in range(n)]


def _series_from_returns(returns, base=100.0):
    """Getiri listesinden close serisi üret."""
    out = [base]
    for r in returns:
        out.append(out[-1] * math.exp(r))
    return out


def _rand_returns(n, seed):
    rng = random.Random(seed)
    return [rng.gauss(0.0, 0.01) for _ in range(n)]


def _corr_old_index_zip(a_closes, b_closes):
    """ESKİ hatalı yaklaşımın birebir taklidi (kanıtlama için) — dizin
    0'dan zip, min uzunluğa göre. Yalnızca bu test dosyasında yaşar."""

    n = min(len(a_closes), len(b_closes)) - 1
    if n < 60:
        return None
    ra = [math.log(a_closes[i + 1] / a_closes[i]) for i in range(n)]
    rb = [math.log(b_closes[i + 1] / b_closes[i]) for i in range(n)]
    ma, mb = sum(ra) / n, sum(rb) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = sum((x - ma) ** 2 for x in ra)
    vb = sum((y - mb) ** 2 for y in rb)
    if va <= 0 or vb <= 0:
        return None
    return cov / math.sqrt(va * vb)


class CorrAlignedTests(unittest.TestCase):
    """K2 zorunlu sentetik vaka listesi."""

    # 1) aynı tarihli özdeş seriler → +1
    def test_identical_series_same_dates_corr_plus_one(self):
        rets = _rand_returns(200, 1)
        closes = _series_from_returns(rets)
        c = corr_aligned(_ts(201), closes, _ts(201), list(closes))
        self.assertIsNotNone(c)
        self.assertGreater(c, 0.999)

    # 2) aynı tarihli zıt seriler → -1
    def test_opposite_series_corr_minus_one(self):
        rets = _rand_returns(200, 2)
        a = _series_from_returns(rets)
        b = _series_from_returns([-r for r in rets])
        c = corr_aligned(_ts(201), a, _ts(201), b)
        self.assertIsNotNone(c)
        self.assertLess(c, -0.999)

    # 3) aday uzun, tutulan kısa → ortak pencerede +1
    def test_candidate_longer_held_shorter(self):
        rets = _rand_returns(400, 3)
        full = _series_from_returns(rets)                     # 401 bar
        held = full[-181:]                                    # son 181
        c = corr_aligned(_ts(401), full, _ts(181, T0 + 220 * BAR_MS),
                         held)
        self.assertIsNotNone(c)
        self.assertGreater(c, 0.999)

    # 4) tutulan uzun, aday kısa → ortak pencerede +1
    def test_held_longer_candidate_shorter(self):
        rets = _rand_returns(400, 4)
        full = _series_from_returns(rets)
        cand = full[-181:]
        c = corr_aligned(_ts(181, T0 + 220 * BAR_MS), cand,
                         _ts(401), full)
        self.assertIsNotNone(c)
        self.assertGreater(c, 0.999)

    # 5) farklı başlangıç tarihleri → yine ortak pencere doğru eşleşir
    def test_different_start_dates_align_on_overlap(self):
        rets = _rand_returns(300, 5)
        a = _series_from_returns(rets)                        # T0'dan
        # b, a'nın son 200 barının AYNISI ama 100 bar sonra başlıyor
        # (farklı sembol, farklı listeleme tarihi senaryosu)
        b = a[100:]
        c = corr_aligned(_ts(301), a, _ts(201, T0 + 100 * BAR_MS), b)
        self.assertIsNotNone(c)
        self.assertGreater(c, 0.999)

    # 6) ortak tarih sayısı yetersiz → None (0 VARSAYILMAZ)
    def test_insufficient_overlap_returns_none(self):
        rets = _rand_returns(200, 6)
        closes = _series_from_returns(rets)
        # yalnız 50 bar örtüşür
        c = corr_aligned(_ts(201), closes,
                         _ts(51, T0 + 150 * BAR_MS), closes[-51:])
        self.assertIsNone(c)

    # 7a) arada eksik bar (her iki seride aynı boşluk) → +1 korunur
    def test_gap_in_both_series_still_correlates(self):
        rets = _rand_returns(200, 7)
        closes = _series_from_returns(rets)
        ts = _ts(201)
        # ortadaki bir barı her iki seriden de çıkar (ortak eksik bar)
        ts_a = ts[:100] + ts[101:]
        cl_a = closes[:100] + closes[101:]
        c = corr_aligned(ts_a, cl_a, list(ts_a), list(cl_a))
        self.assertIsNotNone(c)
        self.assertGreater(c, 0.999)

    # 7b) boşluk GEÇİŞ getiri üretmez: 61 ortak bar + 1 boşluk →
    #     ardışık çift 59 < 60 → None (boşluğu örnek saysaydı 60 olurdu)
    def test_gap_does_not_produce_cross_gap_return(self):
        rets = _rand_returns(61, 8)
        closes = _series_from_returns(rets)                   # 62 close
        ts = _ts(62)
        ts_g = ts[:30] + ts[31:]                              # 1 bar eksik
        cl_g = closes[:30] + closes[31:]
        # ortak 61 bar; ardışık-çift 60; boşluk 1 çifti düşer → 59 örnek
        self.assertIsNone(corr_aligned(ts_g, cl_g, list(ts_g), list(cl_g)))

    # 8) timestamp sırası karışık giriş → aynı sonuç (içte sıralanır)
    def test_shuffled_timestamps_same_result(self):
        rets = _rand_returns(200, 9)
        closes = _series_from_returns(rets)
        ts = _ts(201)
        pairs = list(zip(ts, closes))
        random.Random(10).shuffle(pairs)
        sh_ts = [p[0] for p in pairs]
        sh_cl = [p[1] for p in pairs]
        c_ord = corr_aligned(ts, closes, list(ts), list(closes))
        c_shf = corr_aligned(sh_ts, sh_cl, list(ts), list(closes))
        self.assertEqual(c_ord, c_shf)

    # 9) duplicate timestamp → None
    def test_duplicate_timestamp_returns_none(self):
        rets = _rand_returns(200, 11)
        closes = _series_from_returns(rets)
        ts = _ts(201)
        ts_dup = ts[:100] + [ts[99]] + ts[100:]
        cl_dup = closes[:100] + [closes[99]] + closes[100:]
        self.assertIsNone(corr_aligned(ts_dup, cl_dup, ts, closes))
        self.assertIsNone(corr_aligned(ts, closes, ts_dup, cl_dup))

    # 10) NaN / Infinity kapanış → None
    def test_nan_infinity_closes_return_none(self):
        rets = _rand_returns(200, 12)
        closes = _series_from_returns(rets)
        ts = _ts(201)
        for bad in (float("nan"), float("inf"), 0.0, -1.0):
            cl = list(closes)
            cl[150] = bad
            self.assertIsNone(corr_aligned(ts, cl, ts, closes),
                              f"bad={bad}")

    # 11) gerçekten bağımsız seriler → ±1'e yakın DEĞİL, [-1,1] içinde
    def test_independent_series_not_degenerate(self):
        a = _series_from_returns(_rand_returns(300, 13))
        b = _series_from_returns(_rand_returns(300, 14))
        c = corr_aligned(_ts(301), a, _ts(301), b)
        self.assertIsNotNone(c)
        self.assertLess(abs(c), 0.5)
        self.assertTrue(-1.0 <= c <= 1.0)

    # 12) zamanı kaydırılmış ama sayısal değerleri benzer seriler:
    #     YENİ yaklaşım yüksek korelasyon RAPOR ETMEZ; ESKİ (dizin-0
    #     zip) ediyordu — kök neden kanıtı
    def test_time_shifted_similar_values_not_correlated_new_approach(self):
        rets = _rand_returns(400, 15)
        full = _series_from_returns(rets)
        held = full[-181:]
        # b: held'in DEĞERLERİYLE aynı seri ama bambaşka döneme (tarihsel
        # olarak kaydırılmış) yerleştirilmiş — sayısal benzer, zaman FARKLI
        shifted_ts = [t - 500 * BAR_MS for t in _ts(181)]
        c = corr_aligned(_ts(401), full, shifted_ts, list(held))
        # ortak timestamp YOK → None (farklı dönemler asla eşleşmez)
        self.assertIsNone(c)

    def test_old_index_zip_approach_matches_wrong_periods(self):
        """K2 kök nedeni: eski dizin-0 yaklaşımı farklı dönemleri
        eşleştirip YÜKSEK korelasyon üretiyor; corr_aligned üretmiyor."""
        rets = _rand_returns(400, 16)
        full = _series_from_returns(rets)
        # held = full'ün İLK 181 barı (tarihsel olarak farklı dönem;
        # sayısal olarak full'ün başı → eski zip dizin 0'dan tam örtüşür)
        held = full[:181]
        old = _corr_old_index_zip(full, held)
        self.assertGreater(old, 0.999,
                           "eski yaklaşım burada yanlış dönemleri "
                           "eşleştirmeliydi (kanıt)")
        # yeni yaklaşım: aynı ts'ler kullanılsaydı held'in DÖNEMİ
        # farklıydı — ortak timestamp yok → None
        held_ts = [t - 300 * BAR_MS for t in _ts(181)]
        self.assertIsNone(corr_aligned(_ts(401), full, held_ts, held))

    # 13) sınır: tam min_samples örneği → değer; bir eksiği → None
    def test_boundary_min_samples(self):
        rets = _rand_returns(MIN_CORR_SAMPLES, 17)
        closes = _series_from_returns(rets)   # 61 close → 60 getiri
        ts = _ts(MIN_CORR_SAMPLES + 1)
        self.assertIsNotNone(corr_aligned(ts, closes, ts, closes))
        # 59 getiri → None
        rets59 = _rand_returns(MIN_CORR_SAMPLES - 1, 18)
        cl59 = _series_from_returns(rets59)
        ts59 = _ts(MIN_CORR_SAMPLES)
        self.assertIsNone(corr_aligned(ts59, cl59, ts59, cl59))

    # 14) ts/close uzunluk çelişkisi → None
    def test_length_mismatch_returns_none(self):
        rets = _rand_returns(200, 19)
        closes = _series_from_returns(rets)
        self.assertIsNone(corr_aligned(_ts(180), closes, _ts(201), closes))

    # 15) sabit seri → None (varyans 0)
    def test_constant_series_returns_none(self):
        flat = [100.0] * 201
        rets = _rand_returns(200, 20)
        closes = _series_from_returns(rets)
        self.assertIsNone(corr_aligned(_ts(201), flat, _ts(201), closes))


class CorrRunnerIntegrationTests(unittest.TestCase):
    """K2 'sonuç correlation haircut'a doğru aktarılmalı' — gerçek
    run_cycle düzeyi: _held_positions → corr_aligned → SizingBrain.size
    held_positions girdisi. Ağ YOK (instance yamaları, Aşama 8 kalıbı)."""

    def _run(self, klines, symbols, held):
        from types import SimpleNamespace
        import tempfile
        from canary_brain_runner import BrainRunner
        now = (1_795_000_000_000 // BAR_MS + 1) * BAR_MS \
            + 3 * 3600 * 1000
        tickers = {s: {"lastPrice": "100", "quoteVolume": "10000000"}
                   for s in symbols}
        books = {s: {"bidPrice": "99.95", "askPrice": "100.05"}
                 for s in symbols}
        premium = {s: {"markPrice": "100", "lastFundingRate": "0.0001",
                       "time": now - 1000} for s in symbols}
        with tempfile.TemporaryDirectory() as tmp:
            r = BrainRunner(db_path=os.path.join(tmp, "brain.db"),
                            log_dir=tmp, now_ms=lambda: now)
            try:
                r._universe = lambda: (symbols, SimpleNamespace(coins=[]), None)
                r._market_snapshots = lambda: (tickers, books, premium)
                r._klines_closed = lambda symbol, now_ms: klines[symbol]
                r._held_positions = lambda: (held, None)
                captured = []
                orig = r.sizing.size

                def spy(**kw):
                    captured.append(kw.get("held_positions"))
                    return orig(**kw)
                r.sizing.size = spy
                r.run_cycle()
            finally:
                r.db.close()
        return captured

    def test_aligned_corr_reaches_sizing_haircut(self):
        """AAA 301 bar; HHH aynı DEĞERLERİN son 221'i, 80 bar sonra
        başlıyor (farklı listeleme tarihi). Yeni hizalama → AAA'nın
        sizing çağrısında corr≈+1; eski dizin-0 yaklaşımı aynı veride
        farklı dönemleri eşleştirip düşük korelasyon üretirdi."""
        rng = random.Random(42)
        rets = [0.002 + rng.gauss(0, 0.01) for _ in range(300)]
        closes = _series_from_returns(rets)                  # 301 close
        t0 = T0
        klines = {
            "AAAUSDT": [(t0 + i * BAR_MS, closes[i], 1_000_000.0)
                        for i in range(301)],
            "HHHUSDT": [(t0 + (80 + i) * BAR_MS, closes[80 + i],
                         1_000_000.0) for i in range(221)],
        }
        captured = self._run(klines, ["AAAUSDT", "HHHUSDT"], ["HHHUSDT"])
        self.assertTrue(captured)                            # sizing çağrıldı
        # AAA'nın çağrısı: (corr, risk) — hizalı korelasyon ≈ +1
        aaa = [hp for hp in captured if hp and hp[0][0] is not None]
        self.assertEqual(len(aaa), 1, f"captured={captured}")
        corr = aaa[0][0][0]
        self.assertGreater(corr, 0.95)
        # HHH'nin KENDİ çağrısı: self-korelasyon yok → None (konservatif;
        # sizing 1.0 sayar — bilinçli)
        self.assertIn(None, [hp[0][0] for hp in captured if hp])
        # kök neden kanıtı: ESKİ yaklaşım aynı veride farklı dönemleri
        # eşleştiriyordu (düşük/negatif korelasyon üretirdi)
        old = _corr_old_index_zip(closes, closes[-221:][-181:])
        self.assertLess(old, 0.5,
                        "eski dizin-0 yaklaşımı bu veride yanlış dönem "
                        "eşleşmesini hâlâ üretiyor olmalı (kanıt)")


if __name__ == "__main__":
    unittest.main()
