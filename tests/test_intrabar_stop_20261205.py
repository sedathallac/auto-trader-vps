"""K3 — intrabar SL: MARK tetikleyici ↔ SÖZLEŞME dolgu AYRIMI
(zarar kök-nedenleri düzeltmesi, 2026-12-05; plan §1 test listesi).

  (1)  sözleşme OHLC parse + tutarlılık + ValueError (fail-closed)
  (2)  mark seri parse + izgara hizasızlığı → ValueError
  (3)  asof gelecek-guard (sözleşme + mark erişiciler)
  (4)  mark tetik + sözleşme kapanışı toparlar → SL_EXIT/INTRABAR_MARK,
       fill=stop düzeyi; SL çıkış barında funding tahakkuk ETMEZ
  (5)  gap-through → fill=SÖZLEŞME açılışı (mark açılışı DEĞİL)
  (6)  SHORT mark-high tetik
  (7)  mark veri yok (global/bar) → CLOSE vekili + k3_partial=1
  (8)  INTRABAR_SL_ENABLED=False → close-only (legacy; mark YOK SAYILIR)
  (9)  determinizm (aynı girdi + mark → özdeş işlem satırları)
  (10) SL, flip'ten ÖNCE işler (öne kayıtlı konservatif sıralama)
  (11) MFE/MAE bar ekstremlerinden (OHLC; close-only değil)
  (12) kline satır alanları DEĞİŞMEDİ + assert_no_future_data
  (13) mark−sözleşme sapma alanı (mark_contract_gap_pct)
  (14) şema additifliği: eski sütun seçimi + eski close_trade imzası

Ağ YOK; canlı DB YOK; emir YOK. Bütün veri sentetik/deterministik.
Pozisyon açma deseni: test_18 (tests/test_brain_replay_shadow_20261202.py)
ile birebir — yalnız test defterine elle işlem satırı.
"""
import math
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import brain_replay  # noqa: E402
from brain_replay import (BAR_MS, HistoricalMarketData, ReplayEngine,  # noqa: E402
                          SimulationExecution, ReplayResultStore,
                          decision_now_ms, trade_accounting)
from canary_brain_runner import BrainDB  # noqa: E402

BASE_TS = 1781812800000
SYM = "AAAUSDT"


def _bar(close, *, high=None, low=None, open_=None, qv=2e7):
    """6 alanlı sözleşme satırı: [close, bv, qv, high, low, open]."""
    high = high if high is not None else close
    low = low if low is not None else close
    open_ = open_ if open_ is not None else close
    return [close, qv, round(qv * close, 4), high, low, open_]


def _flat(n=500, close=100.0):
    """Sabit fiyatlı, OHLC'si tutarlı seri (mekanik testler için)."""
    return {BASE_TS + i * BAR_MS: _bar(close) for i in range(n)}


def _mk_sim(data, mark_data=None):
    """test_18 deseni: boş beyin DB + sonuç deposu + sim yürütmesi."""
    hmd = HistoricalMarketData(dict(data), mark_data=mark_data)
    work = tempfile.mkdtemp(prefix="k3_")
    bdb = BrainDB(os.path.join(work, "brain.db"))
    bdb.close()
    store = ReplayResultStore(os.path.join(work, "r.db"))
    sim = SimulationExecution(
        hmd, sim_ledger_path=os.path.join(work, "ledger.db"),
        brain_db_path=os.path.join(work, "brain.db"), store=store,
        run_id=1)
    return hmd, store, sim


def _open_pos(sim, hmd, store, bar_idx, *, direction=1, px=100.0,
              stop_pct=2.0, dec_id="BRK3"):
    e_bar = hmd.grid[bar_idx]
    now = decision_now_ms(e_bar)
    sim.rm.update_mark(SYM, px, now)
    pos_id = sim.rm.submit_order(SYM, direction, 50.0, px, now)
    sim._open_meta[pos_id] = {
        "decision_id": dec_id, "entry_ref_px": px, "notional": 50.0,
        "entry_bar_ts": e_bar, "stop_distance_pct": stop_pct}
    store.open_trade(1, dec_id, SYM, direction, None, e_bar, now,
                     px, px, 50.0, 50.0 / px, stop_pct)
    return pos_id


def _trade_row(store):
    cols = [d[0] for d in store.db.execute(
        "SELECT * FROM replay_trades LIMIT 1").description]
    rows = store.db.execute("SELECT * FROM replay_trades").fetchall()
    assert rows, "işlem satırı yok"
    return dict(zip(cols, rows[0]))


class ParseValidationTests(unittest.TestCase):
    """(1)-(2): veri ayrıştırma fail-closed."""

    def test_contract_ohlc_parse_and_inconsistency(self):
        hmd = HistoricalMarketData({SYM: _flat(3)})
        self.assertEqual(hmd.close_asof(SYM, BASE_TS, None), 100.0)
        self.assertEqual(hmd.high_asof(SYM, BASE_TS, None), 100.0)
        self.assertEqual(hmd.low_asof(SYM, BASE_TS, None), 100.0)
        self.assertEqual(hmd.open_asof(SYM, BASE_TS, None), 100.0)
        self.assertTrue(hmd.limitations["ohlc"])
        # 3'lü demet geriye dönük uyumlu: OHLC None, kapanış yaşar
        h3 = HistoricalMarketData({SYM: {BASE_TS: [100.0, 2e7, 2e8]}})
        self.assertIsNone(h3.high_asof(SYM, BASE_TS, None))
        self.assertEqual(h3.close_asof(SYM, BASE_TS, None), 100.0)
        self.assertFalse(h3.limitations["ohlc"])
        # tutarsız OHLC → ValueError (uydurulmaz, sessiz geçilmez)
        with self.assertRaises(ValueError):
            HistoricalMarketData({SYM: {
                BASE_TS: _bar(100.0, high=99.0, low=98.0)}})   # high<close
        with self.assertRaises(ValueError):
            HistoricalMarketData({SYM: {
                BASE_TS: _bar(100.0, low=101.0)}})             # low>close
        with self.assertRaises(ValueError):
            HistoricalMarketData({SYM: {
                BASE_TS: [100.0, 2e7, 2e8, float("nan"), 99.0, 100.0]}})

    def test_mark_parse_and_grid_misalignment(self):
        mark = {SYM: {BASE_TS: [100.5, 99.5, 100.0]}}
        hmd = HistoricalMarketData({SYM: _flat(3)}, mark_data=mark)
        self.assertEqual(hmd.mark_high_asof(SYM, BASE_TS, None), 100.5)
        self.assertEqual(hmd.mark_low_asof(SYM, BASE_TS, None), 99.5)
        self.assertEqual(hmd.mark_open_asof(SYM, BASE_TS, None), 100.0)
        self.assertTrue(hmd.limitations["mark_price"])
        # izgaraya hizasız mark ts → ValueError
        with self.assertRaises(ValueError):
            HistoricalMarketData(
                {SYM: _flat(3)},
                mark_data={SYM: {BASE_TS + 1234: [100.5, 99.5, 100.0]}})
        # tutarsız mark OHLC → ValueError (m_open > m_high)
        with self.assertRaises(ValueError):
            HistoricalMarketData(
                {SYM: _flat(3)},
                mark_data={SYM: {BASE_TS: [99.0, 99.5, 100.0]}})


class AsOfFutureGuardTests(unittest.TestCase):
    """(3): gelecek veri OKUNAMAZ — sözleşme ve mark erişiciler."""

    def test_future_guard_all_accessors(self):
        data = {SYM: _flat(500)}
        mark = {SYM: {ts: [100.1, 99.9, 100.0] for ts in data[SYM]}}
        hmd = HistoricalMarketData(dict(data), mark_data=mark)
        now = decision_now_ms(hmd.grid[480])
        future = hmd.grid[481]
        for fn in (hmd.close_asof, hmd.high_asof, hmd.low_asof,
                   hmd.open_asof, hmd.mark_high_asof, hmd.mark_low_asof,
                   hmd.mark_open_asof):
            self.assertIsNone(fn(SYM, future, now))
            self.assertIsNotNone(fn(SYM, hmd.grid[480], now))
        # yok olan sembol → None (uydurma yok)
        self.assertIsNone(hmd.mark_low_asof("NOPEUSDT", future, now))


class IntrabarMechanicsTests(unittest.TestCase):
    """(4)-(8), (10), (11), (13): tetik/dolgu mekanikleri."""

    def _run_exit(self, bar481, mark481, *, mark_global=True,
                  intrabar=True, direction=1, stop_pct=2.0):
        data = {SYM: _flat(500)}
        data[SYM][BASE_TS + 481 * BAR_MS] = bar481
        # mark serisi ÇIKIŞ barı (481) HARİÇ tüm barlarda var — mark481
        # verilirse 481'e yazılır; "mark var ama bu barın markı eksik"
        # durumu (kısmi kapsam) böyle kurulur
        mark = {SYM: {ts: [100.0, 100.0, 100.0] for ts in data[SYM]
                      if ts != BASE_TS + 481 * BAR_MS}}
        if mark_global and mark481 is not None:
            mark[SYM][BASE_TS + 481 * BAR_MS] = mark481
        elif not mark_global:
            mark = None
        hmd, store, sim = _mk_sim(data, mark_data=mark)
        old = brain_replay.INTRABAR_SL_ENABLED
        brain_replay.INTRABAR_SL_ENABLED = intrabar
        try:
            _open_pos(sim, hmd, store, 480, direction=direction,
                      stop_pct=stop_pct)
            sim.on_bar(hmd.grid[481], decision_now_ms(hmd.grid[481]))
        finally:
            brain_replay.INTRABAR_SL_ENABLED = old
        return hmd, store, sim

    def test_04_mark_touch_close_recovers_intrabar_exit(self):
        # mark low 97.5 stop'un (98.0) altına iner; sözleşme kapanışı
        # 99.5'e toparlar → YİNE SL_EXIT (borsa stop'u geri alınamaz);
        # dolgu = stop düzeyi (kontrat açılışı 99.8 > 98 → gap YOK)
        bar = _bar(99.5, high=100.2, low=99.0, open_=99.8)
        mk = [100.1, 97.5, 99.9]
        hmd, store, sim = self._run_exit(bar, mk)
        t = _trade_row(store)
        self.assertEqual(t["exit_reason"], "SL_EXIT")
        self.assertEqual(t["sl_trigger"], "INTRABAR_MARK")
        self.assertAlmostEqual(t["fill_ref"], 98.0, places=9)
        self.assertAlmostEqual(t["exit_ref_px"], 98.0, places=9)
        self.assertAlmostEqual(t["mark_trigger_price"], 98.0, places=9)
        self.assertAlmostEqual(t["contract_open"], 99.8, places=9)
        self.assertEqual(t["k3_partial"], 0)
        self.assertAlmostEqual(t["mark_contract_gap_pct"], 0.0, places=9)
        # öne kayıtlı sıra: SL çıkış barında funding tahakkuk ETMEZ
        # (entry 480, çıkış 481 → funding satırı 0)
        n_fund = sim.rm.db.execute(
            "SELECT COUNT(*) FROM funding").fetchone()[0]
        self.assertEqual(n_fund, 0)
        # dolgu fiyatı stop düzeyinden senaryo slippage'ıyla türetilir
        # (SLIPPAGE_SIDE_PCT = %0,03/yön)
        self.assertAlmostEqual(
            t["exit_fill_px"], 98.0 * (1 - 0.0003), places=9)

    def test_05_gap_through_fills_at_contract_open(self):
        # kontrat açılışı 97.0 stop'un altında → fill = SÖZLEŞME açılışı
        # (mark açılışı 99.0 DEĞİL — iddia edilen ayırım)
        bar = _bar(97.5, high=99.0, low=96.5, open_=97.0)
        mk = [99.2, 96.8, 99.0]
        hmd, store, sim = self._run_exit(bar, mk)
        t = _trade_row(store)
        self.assertEqual(t["exit_reason"], "SL_EXIT")
        self.assertEqual(t["sl_trigger"], "INTRABAR_MARK")
        self.assertAlmostEqual(t["fill_ref"], 97.0, places=9)
        self.assertAlmostEqual(t["contract_open"], 97.0, places=9)
        # mark open (99.0) fill DEĞİL
        self.assertNotAlmostEqual(t["fill_ref"], 99.0, places=6)
        # (13) sapma alanı: (97/98 − 1)×100 ≈ −1.0204 (LONG gap aşağı)
        self.assertAlmostEqual(t["mark_contract_gap_pct"],
                               (97.0 / 98.0 - 1.0) * 100.0, places=6)

    def test_06_short_mark_high_trigger(self):
        # SHORT: stop = 102.0 (girişin ÜSTÜ); mark high 102.8 dokunur;
        # kontrat açılışı 101.8 < 102 → gap YOK → dolgu stop düzeyi
        bar = _bar(102.5, high=103.0, low=101.5, open_=101.8)
        mk = [102.8, 101.5, 102.0]
        hmd, store, sim = self._run_exit(bar, mk, direction=-1)
        t = _trade_row(store)
        self.assertEqual(t["exit_reason"], "SL_EXIT")
        self.assertEqual(t["sl_trigger"], "INTRABAR_MARK")
        self.assertAlmostEqual(t["fill_ref"], 102.0, places=9)
        self.assertAlmostEqual(t["mark_trigger_price"], 102.0, places=9)
        # SHORT dolgu: stop düzeyinin ÜSTÜNDEN satış
        self.assertAlmostEqual(
            t["exit_fill_px"], 102.0 * (1 + 0.0003), places=9)

    def test_07_mark_missing_close_fallback(self):
        # (a) mark verisi HİÇ yok → kapanış vekili
        bar = _bar(97.5, high=99.5, low=97.0, open_=99.0)  # kapanış −2.5%
        hmd, store, sim = self._run_exit(bar, None, mark_global=False)
        t = _trade_row(store)
        self.assertEqual(t["exit_reason"], "SL_EXIT")
        self.assertEqual(t["sl_trigger"], "CLOSE")
        self.assertEqual(t["k3_partial"], 1)
        self.assertAlmostEqual(t["exit_ref_px"], 97.5, places=9)
        self.assertAlmostEqual(t["fill_ref"], 97.5, places=9)
        self.assertIsNone(t["mark_trigger_price"])
        # (b) mark verisi VAR ama bu barın markı eksik (kısmi kapsam)
        # → yine close vekili + k3_partial
        hmd2, store2, sim2 = self._run_exit(bar, None, mark_global=True)
        t2 = _trade_row(store2)
        self.assertEqual(t2["sl_trigger"], "CLOSE")
        self.assertEqual(t2["k3_partial"], 1)

    def test_07b_mark_untouched_close_beyond_stays_open(self):
        # mark tetikleMEDİ (low 99.0 > 98.0) ama kapanış −2.5% →
        # üretim workingType=MARK_PRICE: kapanış bazlı SL ÇALIŞMAZ —
        # pozisyon AÇIK kalır (close-only semantiğinden ayrışma kanıtı)
        bar = _bar(97.5, high=99.5, low=97.2, open_=99.0)
        mk = [99.6, 99.0, 99.2]
        hmd, store, sim = self._run_exit(bar, mk)
        self.assertEqual(len(sim.rm.open_positions()), 1)
        t = _trade_row(store)
        self.assertIsNone(t["exit_reason"])

    def test_08_flag_off_close_only_legacy(self):
        # INTRABAR_SL_ENABLED=False (V5): mark YOK SAYILIR; yalnız bar
        # kapanışı eşiği geçerse SL. Mark dokunsa bile çıkış YOK.
        bar = _bar(99.0, high=99.5, low=97.5, open_=99.2)  # kapanış −1%
        mk = [99.6, 97.5, 99.2]                            # mark low dokunur
        hmd, store, sim = self._run_exit(bar, mk, intrabar=False)
        t = _trade_row(store)
        self.assertIsNone(t["exit_reason"])     # kapanış eşiği altı → açık
        # kapanış eşiği GEÇERSE: close-only SL (eski semantik) çalışır
        bar2 = _bar(97.5, high=99.5, low=97.0, open_=99.0)   # kapanış −2.5%
        hmd2, store2, sim2 = self._run_exit(bar2, mk, intrabar=False)
        t2 = _trade_row(store2)
        self.assertEqual(t2["exit_reason"], "SL_EXIT")
        self.assertEqual(t2["sl_trigger"], "CLOSE")
        self.assertAlmostEqual(t2["exit_ref_px"], 97.5, places=9)

    def test_08b_contract_open_missing_touch_falls_to_stop(self):
        # mark tetiklendi ama sözleşme verisi 3'lü demet (open YOK) →
        # dolgu stop düzeyine düşer → INTRABAR_CONTRACT_FALLBACK +
        # k3_partial=1
        data = {SYM: _flat(500)}
        data[SYM][BASE_TS + 481 * BAR_MS] = [99.5, 2e7, 2e8]  # 3'lü demet
        mark = {SYM: {ts: [100.0, 100.0, 100.0] for ts in data[SYM]}}
        mark[SYM][BASE_TS + 481 * BAR_MS] = [100.1, 97.5, 99.9]
        hmd, store, sim = _mk_sim(data, mark_data=mark)
        _open_pos(sim, hmd, store, 480, stop_pct=2.0)
        sim.on_bar(hmd.grid[481], decision_now_ms(hmd.grid[481]))
        t = _trade_row(store)
        self.assertEqual(t["exit_reason"], "SL_EXIT")
        self.assertEqual(t["sl_trigger"], "INTRABAR_CONTRACT_FALLBACK")
        self.assertAlmostEqual(t["fill_ref"], 98.0, places=9)
        self.assertEqual(t["k3_partial"], 1)
        self.assertIsNone(t["contract_open"])

    def test_10_sl_fires_before_flip(self):
        # bekleyen flip var + aynı barda mark stop dokunur → SL ÖNCE
        # (öne kayıtlı konservatif sıralama; bosta stop'u geri alınamaz)
        data = {SYM: _flat(500)}
        data[SYM][BASE_TS + 481 * BAR_MS] = _bar(
            97.5, high=99.5, low=97.0, open_=99.0)
        mark = {SYM: {ts: [100.0, 100.0, 100.0] for ts in data[SYM]}}
        mark[SYM][BASE_TS + 481 * BAR_MS] = [99.6, 97.5, 99.2]
        hmd, store, sim = _mk_sim(data, mark_data=mark)
        pos_id = _open_pos(sim, hmd, store, 480, direction=1,
                           stop_pct=2.0)
        sim._pending_flip[SYM] = pos_id     # flip bu barda tüketilecek
        ev = sim.on_bar(hmd.grid[481], decision_now_ms(hmd.grid[481]))
        reasons = [e["reason"] for e in ev["exits"]]
        self.assertIn("SL_EXIT", reasons)
        self.assertNotIn("QUALITY_TARGET_FLIP_EXIT", reasons)
        t = _trade_row(store)
        self.assertEqual(t["exit_reason"], "SL_EXIT")

    def test_11_mfe_mae_from_ohlc_extremes(self):
        # MFE/MAE bar ekstremlerinden: high 101 (+1%), low 97.5 (−2.5%)
        # — close-only yol (−1.5% kapanış) bu değerleri ÜRETEMEZ
        data = {SYM: _flat(500)}
        data[SYM][BASE_TS + 481 * BAR_MS] = _bar(
            98.5, high=101.0, low=97.5, open_=99.0)
        data[SYM][BASE_TS + 482 * BAR_MS] = _bar(98.5)
        mark = {SYM: {ts: [100.0, 100.0, 100.0] for ts in data[SYM]}}
        mark[SYM][BASE_TS + 481 * BAR_MS] = [101.1, 97.9, 99.0]
        hmd, store, sim = _mk_sim(data, mark_data=mark)
        _open_pos(sim, hmd, store, 480, stop_pct=2.0)
        sim.on_bar(hmd.grid[481], decision_now_ms(hmd.grid[481]))
        t = _trade_row(store)
        self.assertEqual(t["exit_reason"], "SL_EXIT")
        self.assertAlmostEqual(t["mfe_pct"], 1.0, places=6)
        self.assertAlmostEqual(t["mae_pct"], -2.5, places=6)


class EngineIntegrationTests(unittest.TestCase):
    """(9), (12): motor düzeyi determinizm + kline sözleşmesi.

    Seri üretimi tests/test_brain_replay_shadow_20261202.py `_series`
    ailesiyle AYNI fiyat formülü (drift + sin modülasyonu), 6 alanlı
    OHLC uzantısı: open=önceki kapanış, high/low=max/min×(1±0.001).
    """

    @staticmethod
    def _ohlc_series(n, drift, seed, vol=0.02, qv=2e7, p0=1.0, start=0):
        out = {}
        prev = None
        for i in range(start, n):
            px = p0 * (1 + drift) ** i * (1 + vol * math.sin(i * 0.7 + seed))
            o = prev if prev is not None else px
            hi, lo = max(o, px) * 1.001, min(o, px) * 0.999
            out[BASE_TS + i * BAR_MS] = [
                round(px, 10), qv, round(qv * px, 4),
                round(hi, 10), round(lo, 10), round(o, 10)]
            prev = px
        return out

    @classmethod
    def _gappy_ohlc(cls, n, drift, seed):
        out = cls._ohlc_series(n, drift, seed)
        for i in range(300, 321):
            out.pop(BASE_TS + i * BAR_MS, None)
        return out

    @classmethod
    def _std_data(cls):
        """STD_DATA ailesi (UP/UP/DN/DN/LATE/GAPY) — 6 alanlı OHLC."""
        return {"UP1USDT": cls._ohlc_series(700, 0.0012, 1),
                "UP2USDT": cls._ohlc_series(700, 0.0012, 3),
                "DN1USDT": cls._ohlc_series(700, -0.0014, 2),
                "DN2USDT": cls._ohlc_series(700, -0.0014, 4),
                "LATEUSDT": cls._ohlc_series(700, 0.0012, 5, start=420),
                "GAPYUSDT": cls._gappy_ohlc(700, 0.0012, 6)}

    @staticmethod
    def _mark_from_ohlc(data):
        """Mark = sözleşme OHLC'si (aynı değerler — tetikleyici kanalı)."""
        return {s: {ts: [v[3], v[4], v[5]] for ts, v in bars.items()}
                for s, bars in data.items()}

    @staticmethod
    def _trade_dicts(eng):
        cols = [d[0] for d in eng.store.db.execute(
            "SELECT * FROM replay_trades LIMIT 1").description]
        return [dict(zip(cols, r)) for r in eng.store.db.execute(
            "SELECT * FROM replay_trades").fetchall()]

    def test_09_determinism_with_mark_data(self):
        data = self._std_data()
        mark = self._mark_from_ohlc(data)
        outs = []
        for tag in ("det_a", "det_b"):
            work = tempfile.mkdtemp(prefix=f"k3_{tag}_")
            eng = ReplayEngine(
                HistoricalMarketData(dict(data), mark_data=dict(mark)),
                work_dir=work)
            eng.run(410, 616)
            eng.finish(616)
            outs.append(self._trade_dicts(eng))
        # anlamlı koşu: işlem ÜRETİLDİ (boş tablo determinizmi kanıtlamaz)
        self.assertTrue(outs[0])
        self.assertEqual(outs[0], outs[1])

    def test_12_kline_rows_unchanged_and_no_future_data(self):
        data = {"UP1USDT": self._ohlc_series(700, 0.0012, 1)}
        mark = self._mark_from_ohlc(data)
        work = tempfile.mkdtemp(prefix="k3_rows_")
        eng = ReplayEngine(
            HistoricalMarketData(dict(data), mark_data=dict(mark)),
            work_dir=work)
        eng.run(410, 413)
        # /fapi/v1/klines satırları DEĞİŞMEDİ: 9 alan, [4]=close,
        # [6]=close_time, [7]=qv — OHLC servis EDİLMEZ (üretim paritesi:
        # beyin yalnız kapanışı görür; OHLC yalnız yürütme simülasyonunda)
        rows = [r for r in eng.session.request_log
                if r["path"] == "/fapi/v1/klines"
                and r["params"].get("symbol") == "UP1USDT"]
        self.assertTrue(rows)
        for req in rows:
            for row in req["kline_rows"]:
                self.assertEqual(len(row), 9)
                self.assertEqual(row[1], "0")
                self.assertEqual(row[2], "0")
                self.assertEqual(row[3], "0")
                self.assertEqual(row[5], "0")
                self.assertEqual(row[8], 0)
                float(row[4])            # close okunabilir
                self.assertEqual(int(row[6]), int(row[0]) + BAR_MS - 1)
        n = eng.session.assert_no_future_data()
        self.assertGreater(n, 0)
        # bars_closed 3'lü döner (OHLC sizMAZ — karar girdisi değil)
        bars = eng.data.bars_closed("UP1USDT", decision_now_ms(
            eng.data.grid[412]), 410)
        self.assertTrue(all(len(b) == 3 for b in bars))


class SchemaAdditivityTests(unittest.TestCase):
    """(14): yeni sütunlar additif — eski sorgu/imza çalışmaya devam."""

    def test_old_select_and_close_trade_signature(self):
        hmd, store, sim = _mk_sim({SYM: _flat(500)})
        e_bar = hmd.grid[480]
        now = decision_now_ms(e_bar)
        # eski sütun seçimi (pipeline'ın eski sorgusu) çalışır
        row = store.db.execute(
            "SELECT symbol, direction, entry_bar_ts, exit_bar_ts,"
            " notional, gross_pnl_ref, commission_cost, slippage_cost,"
            " funding_cost, net_pnl, exit_reason, hold_bars, mfe_pct,"
            " mae_pct, unrealized_pnl_mark FROM replay_trades"
            " WHERE run_id=1").fetchall()
        self.assertEqual(row, [])
        # eski imzayla close_trade (yeni alanlar NULL kalır)
        store.open_trade(1, "BROLD", SYM, 1, None, e_bar, now,
                         100.0, 100.0, 50.0, 0.5, 2.0)
        store.close_trade(
            1, "BROLD", exit_bar_ts=e_bar + BAR_MS,
            exit_now_ms=now + BAR_MS, exit_ref_px=99.0,
            exit_fill_px=98.97, exit_reason="SAFE_EXIT", hold_bars=1,
            gross_pnl_ref=-0.5, slippage_cost=0.03,
            commission_cost=0.05, funding_cost=0.0, net_pnl=-0.58,
            ledger_realized=-0.58, mfe_pct=0.1, mae_pct=-1.0)
        t = _trade_row(store)
        self.assertEqual(t["exit_reason"], "SAFE_EXIT")
        self.assertIsNone(t["sl_trigger"])
        self.assertIsNone(t["fill_ref"])
        self.assertIsNone(t["k3_partial"])

    def test_accounting_sl_trigger_breakdown(self):
        hmd, store, sim = _mk_sim({SYM: _flat(500)})
        e_bar = hmd.grid[480]
        now = decision_now_ms(e_bar)
        for i, trig in enumerate(("INTRABAR_MARK", "CLOSE")):
            did = f"BRACC{i}"
            store.open_trade(1, did, SYM, 1, None, e_bar, now,
                             100.0, 100.0, 50.0, 0.5, 2.0)
            store.close_trade(
                1, did, exit_bar_ts=e_bar + BAR_MS,
                exit_now_ms=now + BAR_MS, exit_ref_px=98.0,
                exit_fill_px=97.97, exit_reason="SL_EXIT", hold_bars=1,
                gross_pnl_ref=-1.0, slippage_cost=0.03,
                commission_cost=0.05, funding_cost=0.0, net_pnl=-1.08,
                ledger_realized=-1.08, mfe_pct=0.1, mae_pct=-2.0,
                sl_trigger=trig, mark_trigger_price=98.0,
                contract_open=99.0, fill_ref=98.0,
                mark_contract_gap_pct=0.0, k3_partial=0)
        acc = trade_accounting(store, 1)
        self.assertEqual(acc["sl_trigger_counts"],
                         {"INTRABAR_MARK": 1, "CLOSE": 1})
        self.assertEqual(acc["k3_partial_n"], 0)


if __name__ == "__main__":
    unittest.main()
