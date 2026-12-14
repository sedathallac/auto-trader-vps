"""TALİMAT (kalan işler) §4.2 + P0 ULTRA 2026-12-14 (BÖLÜM B) — ÜRETİM
TF KANIT SAĞLAYICISI TESTLERİ (beş TF: 5m/15m/1h/4h/1d).

canary_tf_provider.py sözleşmeleri (§4.2 kuralları 1-10 + §4.3):
  M1  manifest fail-closed: yok/bozuk/sürüm/sapma → TfParamsError
      (kodda varsayılan parametre İCAT EDİLMEZ); sürüm 2 = BEŞ TF
      sözleşmesi — üç-TF (v1) manifest RED (karma kapı YOK)
  V1  seri doğrulama: tekdüzelik, gap, son TAMAMLANMIŞ mum, stale,
      yetersiz bar, cutoff look-ahead koruması
  S1  sinyal ailesi: TSMOM yön (yükselen/düşen/notr/yetersiz),
      mom_t kalite işareti + yetersizlik → None
  P1  sağlayıcı: beş TF kanıtı üretir; döngü damgası taşır;
      yön-bağımsız + (symbol, cycle) önbellek — tek çekim
  P2  sağlayıcı hatası (klines istisnası / seri reddi) → None
      (fail-closed — kısmi kanıt KISMİ GEÇİŞ üretmez)
  P3  notr momentum → hatalı kanıt (error set) → tf gate RED
  I1  ENTEGRASYON: REQUIRED modda tf_evidence_provider = gerçek
      TfEvidenceProvider → try_entry FILLED (sağlayıcıdan kanıtla)
  I2  ENTEGRASYON: stale seri → sağlayıcı None → BLOKE + POST YOK

Koşum: /usr/bin/python3 (numpy gerekmez); FakeExchange — ağ YOK.
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_tf_gate import (TF_5M, TF_15M, TF_1H, TF_4H, TF_1D,  # noqa: E402
                            TF_INTERVALS, INTERVAL_MS,
                            TF_DIRECTION_LONG, TF_DIRECTION_SHORT,
                            evaluate_unanimous_direction, TFG_NEUTRAL,
                            TFG_SIGNAL_ERROR, TFG_MISSING_TF,
                            TF_GATE_REQUIRED)
from canary_tf_provider import (TfEvidenceProvider, TfParamsError,  # noqa: E402
                                load_tf_params, validate_kline_series,
                                tsmom_direction, momentum_quality,
                                TF_PARAMS_MANIFEST_VERSION)
from tests.blok28_1_fake import (FakeExchange, FakeClock, make_canary,  # noqa: E402
                                 prime, T0)

# Test manifesti: KÜÇÜK lookback'ler (birim test hızı; kalibrasyon
# değerleri gerçek veri üzerinden ayrıca dondurulur — burada şema)
TEST_PARAMS = {
    TF_5M: {"lookback_bars": 10, "halflife_bars": 5, "min_bars": 11},
    TF_15M: {"lookback_bars": 8, "halflife_bars": 5, "min_bars": 9},
    TF_1H: {"lookback_bars": 6, "halflife_bars": 5, "min_bars": 7},
    TF_4H: {"lookback_bars": 4, "halflife_bars": 5, "min_bars": 5},
    TF_1D: {"lookback_bars": 3, "halflife_bars": 5, "min_bars": 4},
}

B = T0 + 40 * INTERVAL_MS[TF_4H]     # 4h hizalı ortak mum sınırı


def write_manifest(dirpath, params=TEST_PARAMS, version=None, status=None):
    path = os.path.join(dirpath, "tf_params_manifest.json")
    m = {"version": TF_PARAMS_MANIFEST_VERSION if version is None
         else version,
         "status": status or "PROPOSED",
         "params": params}
    with open(path, "w") as f:
        json.dump(m, f)
    return path


def make_rows(interval_ms, n, boundary=B, base=100.0, drift=0.5):
    """Binance biçimli kline satırları: [open_ts, o, h, l, c, v, close_ts].
    Son mum 'boundary' anında KAPANIR; closes = base + drift*i."""
    rows = []
    for i in range(n):
        open_ts = boundary - (n - i) * interval_ms
        close = base + drift * i
        rows.append([open_ts, str(close), str(close), str(close),
                     str(close), "1.0", open_ts + interval_ms])
    return rows


def klines_fn_factory(symbols=("ETHUSDT",), interval_rows=None, calls=None):
    """(symbol, interval, limit) → satırlar; kayıt + istisna enjeksiyonu."""
    interval_rows = interval_rows or {}

    def fn(symbol, interval, limit):
        if calls is not None:
            calls.append((symbol, interval, limit))
        rows = interval_rows.get((symbol, interval))
        if isinstance(rows, Exception):
            raise rows
        return list(rows) if rows is not None else []
    return fn


class ManifestTests(unittest.TestCase):
    """M1 — parametre manifesti KATI doğrulama (§4.3 uydurma YOK)."""

    def test_missing_manifest_raises(self):
        with self.assertRaises(TfParamsError):
            load_tf_params("/yok/biryer/manifest.json")

    def test_wrong_version_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = write_manifest(d, version=99)
            with self.assertRaises(TfParamsError):
                load_tf_params(p)

    def test_invalid_status_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = write_manifest(d, status="TASLAK")
            with self.assertRaises(TfParamsError):
                load_tf_params(p)

    def test_non_int_params_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            bad = {k: dict(v) for k, v in TEST_PARAMS.items()}
            bad[TF_15M]["lookback_bars"] = 8.5        # float → RED
            p = write_manifest(d, params=bad)
            with self.assertRaises(TfParamsError):
                load_tf_params(p)

    def test_min_bars_below_lookback_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            bad = {k: dict(v) for k, v in TEST_PARAMS.items()}
            bad[TF_1H]["min_bars"] = 3                 # < L+1 → RED
            p = write_manifest(d, params=bad)
            with self.assertRaises(TfParamsError):
                load_tf_params(p)

    def test_missing_tf_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            bad = {k: v for k, v in TEST_PARAMS.items() if k != TF_4H}
            p = write_manifest(d, params=bad)
            with self.assertRaises(TfParamsError):
                load_tf_params(p)

    def test_v1_three_tf_manifest_rejected(self):
        """P0 ULTRA B2: üç-TF (v1) manifest RED — karma kapı YOK (üç TF
        kanıtla beş TF kapısı açılamaz); geçiş fail-closed."""
        with tempfile.TemporaryDirectory() as d:
            three_tf = {tf: TEST_PARAMS[tf] for tf in
                        (TF_15M, TF_1H, TF_4H)}
            p = write_manifest(d, params=three_tf, version=1)
            with self.assertRaises(TfParamsError):
                load_tf_params(p)
        # eski (donmuş v1) üretim PROPOSED dosyası da RED edilmeli
        with self.assertRaises(TfParamsError):
            load_tf_params(os.path.join(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                "canary_research", "tf_consensus",
                "tf_params_manifest_proposed_20261210.json"))

    def test_valid_manifest_loads(self):
        with tempfile.TemporaryDirectory() as d:
            p = write_manifest(d)
            out = load_tf_params(p)
            self.assertEqual(out[TF_15M]["lookback_bars"], 8)
            self.assertEqual(set(out), set(TF_INTERVALS))


class ValidateSeriesTests(unittest.TestCase):
    """V1 — kline seri bütünlüğü (§4.2 kuralları 2-7)."""

    def _rows(self, n=12, interval_ms=900_000, **kw):
        return make_rows(interval_ms, n, **kw)

    def test_ok_series_uses_last_completed_bar(self):
        rows = self._rows()
        ok, reason, idx, meta = validate_kline_series(
            rows, 900_000, B + 1_000, 9)
        self.assertTrue(ok, reason)
        self.assertEqual(idx, len(rows) - 1)
        self.assertEqual(meta["last_bar_close_ts"], B)

    def test_unclosed_last_bar_dropped(self):
        rows = self._rows()
        rows.append([B, "106", "106", "106", "106", "1.0",
                     B + 900_000])                     # kapanmamış
        ok, reason, idx, meta = validate_kline_series(
            rows, 900_000, B + 1_000, 9)
        self.assertTrue(ok, reason)
        self.assertEqual(meta["last_bar_close_ts"], B,
                         "kapanmamış mum KULLANILMAZ")

    def test_gap_rejected(self):
        rows = self._rows()
        del rows[5]                                    # 1 mum eksik → gap
        ok, reason, _, _ = validate_kline_series(rows, 900_000,
                                                 B + 1_000, 9)
        self.assertFalse(ok)
        self.assertIn("gap", reason)

    def test_non_monotonic_rejected(self):
        rows = self._rows()
        rows[6][0] = rows[5][0]                        # duplicate open_ts
        ok, reason, _, _ = validate_kline_series(rows, 900_000,
                                                 B + 1_000, 9)
        self.assertFalse(ok)
        self.assertIn("tekdüze", reason)

    def test_stale_rejected(self):
        rows = self._rows()
        ok, reason, _, _ = validate_kline_series(
            rows, 900_000, B + 3 * 900_000, 9)         # 3×15m sonra
        self.assertFalse(ok)
        self.assertIn("stale", reason)

    def test_insufficient_bars_rejected(self):
        rows = self._rows(n=5)
        ok, reason, _, _ = validate_kline_series(rows, 900_000,
                                                 B + 1_000, 9)
        self.assertFalse(ok)
        self.assertIn("yetersiz", reason)

    def test_cutoff_lookahead_protection(self):
        """Cutoff B-2×15m iken B'de kapanan mum KULLANILMAZ — kanıt
        cutoff'tan önce kapanan son muma iner (look-ahead yasası)."""
        rows = self._rows()
        cutoff = B - 2 * 900_000
        ok, reason, idx, meta = validate_kline_series(
            rows, 900_000, B + 1_000, 9, decision_cutoff=cutoff)
        self.assertTrue(ok, reason)
        self.assertLessEqual(meta["last_bar_close_ts"], cutoff)

    def test_cutoff_before_all_bars_rejected(self):
        rows = self._rows()
        ok, reason, _, _ = validate_kline_series(
            rows, 900_000, B + 1_000, 9,
            decision_cutoff=B - 20 * 900_000)
        self.assertFalse(ok)
        self.assertIn("cutoff", reason)


class SignalTests(unittest.TestCase):
    """S1 — donmuş TSMOM ailesi (§4.3: uydurma YOK, yalnız close)."""

    def test_rising_is_long(self):
        closes = [100.0 + i for i in range(10)]
        self.assertEqual(tsmom_direction(closes, 8), TF_DIRECTION_LONG)

    def test_falling_is_short(self):
        closes = [100.0 - i for i in range(10)]
        self.assertEqual(tsmom_direction(closes, 8), TF_DIRECTION_SHORT)

    def test_flat_is_none(self):
        closes = [100.0] * 10
        self.assertIsNone(tsmom_direction(closes, 8),
                          "notr momentum → yön YOK (kapı RED eder)")

    def test_insufficient_is_none(self):
        self.assertIsNone(tsmom_direction([100.0, 101.0], 8))

    def test_quality_sign_follows_direction(self):
        up = [100.0 + i for i in range(12)]
        down = [100.0 - i for i in range(12)]
        self.assertGreater(momentum_quality(up, 8, 5), 0.0)
        self.assertLess(momentum_quality(down, 8, 5), 0.0)

    def test_quality_insufficient_is_none(self):
        self.assertIsNone(momentum_quality([100.0, 101.0, 102.0], 8, 5))


class ProviderUnitTests(unittest.TestCase):
    """P1-P3 — sağlayıcı çekim, önbellek, yön bağımsızlığı, fail-closed."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.manifest = write_manifest(self.tmp.name)
        self.calls = []
        rows = {}
        for tf in TF_INTERVALS:
            n = TEST_PARAMS[tf]["min_bars"] + 6
            rows[("ETHUSDT", tf)] = make_rows(INTERVAL_MS[tf], n)
        self.rows = rows
        self.fn = klines_fn_factory(interval_rows=rows, calls=self.calls)
        self.provider = TfEvidenceProvider(self.fn, self.manifest,
                                           extra_bars=2)
        self.now = B + 30_000
        self.cutoff = B + 10_000

    def tearDown(self):
        self.tmp.cleanup()

    def _call(self, symbol="ETHUSDT", direction=1, cycle="SC1",
              now=None, cutoff=None):
        return self.provider(
            symbol, direction, self.now if now is None else now,
            cycle, self.cutoff if cutoff is None else cutoff)

    def test_p1_produces_five_tf_evidence_with_cycle_stamp(self):
        ev = self._call()
        self.assertIsNotNone(ev, self.provider.last_error)
        self.assertEqual(set(ev), set(TF_INTERVALS))
        for tf, e in ev.items():
            self.assertEqual(e["direction"], TF_DIRECTION_LONG,
                             f"{tf} yükselen seride LONG olmalı")
            self.assertTrue(e["series_continuous"])
            self.assertEqual(e["decision_cycle_id"], "SC1")
            self.assertEqual(e["decision_cutoff"], self.cutoff)
            self.assertEqual(e["bar_close_ts"], B,
                             f"{tf} son tamamlanmış mum B'de kapanır")
            self.assertIsNone(e["error"])
            self.assertIsInstance(e["quality"], float)
        # her TF için tam olarak BİR çekim
        self.assertEqual([c[1] for c in self.calls],
                         [TF_5M, TF_15M, TF_1H, TF_4H, TF_1D])

    def test_p1b_short_series_direction(self):
        """Düşen seri → beşi de SHORT kanıtı."""
        for tf in TF_INTERVALS:
            n = TEST_PARAMS[tf]["min_bars"] + 6
            self.rows[("ETHUSDT", tf)] = make_rows(
                INTERVAL_MS[tf], n, drift=-0.5)
        ev = self._call()
        for tf, e in ev.items():
            self.assertEqual(e["direction"], TF_DIRECTION_SHORT)

    def test_p1c_direction_independent_cache_single_fetch(self):
        """Kanıt istenen yönden BAĞIMSIZ — aynı döngüde LONG+SHORT
        değerlendirmesi ve ikinci çağrı TEK çekimle beslenir."""
        first = self._call(direction=1)
        n_calls = len(self.calls)
        second = self._call(direction=-1)             # yön DEĞİŞTİ
        self.assertIs(second, first)
        self.assertEqual(len(self.calls), n_calls,
                         "aynı (symbol, cycle) → yeni ağ çekimi YOK")

    def test_p1d_new_cycle_new_fetch(self):
        self._call(cycle="SC1")
        n_calls = len(self.calls)
        ev2 = self._call(cycle="SC2")                 # yeni döngü
        self.assertIsNotNone(ev2)
        self.assertEqual(len(self.calls), n_calls + len(TF_INTERVALS),
                         "farklı döngü → kanıt TAŞINMAZ, yeni çekim")
        self.assertEqual(ev2[TF_15M]["decision_cycle_id"], "SC2")

    def test_p2_klines_error_returns_none(self):
        self.rows[("ETHUSDT", TF_1H)] = RuntimeError("borsa düştü")
        ev = self._call()
        self.assertIsNone(ev, "istisna → kanıt YOK (fail-closed)")
        self.assertIn("klines hatası", self.provider.last_error)

    def test_p2b_series_reject_returns_none(self):
        del self.rows[("ETHUSDT", TF_15M)][5]         # gap
        ev = self._call()
        self.assertIsNone(ev)
        self.assertIn("seri reddi", self.provider.last_error)

    def test_p2c_missing_cycle_id_returns_none(self):
        self.assertIsNone(self._call(cycle=""))
        self.assertIn("decision_cycle_id", self.provider.last_error)

    def test_p3_neutral_momentum_evidence_blocks_gate(self):
        """Notr momentum → kanıt ÜRETİLİR ama error taşır → beşli kapı
        RED (nötr = elenme, §5.3)."""
        for tf in TF_INTERVALS:
            n = TEST_PARAMS[tf]["min_bars"] + 6
            self.rows[("ETHUSDT", tf)] = make_rows(
                INTERVAL_MS[tf], n, drift=0.0)        # düz seri
        ev = self._call()
        self.assertIsNotNone(ev)
        v = evaluate_unanimous_direction(ev, "ETHUSDT", 1, self.now,
                                         "SC1", self.cutoff)
        self.assertFalse(v["ok"])
        reasons = " | ".join(v["reasons"])
        self.assertIn(TFG_SIGNAL_ERROR, reasons)


class ProviderIntegrationTests(unittest.TestCase):
    """I1-I2 — REQUIRED modda GERÇEK sağlayıcı ile try_entry zinciri."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.manifest = write_manifest(self.tmp.name)
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.lc = make_canary(self.tmp.name, self.ex,
                              tf_gate_mode=TF_GATE_REQUIRED)
        prime(self.lc)
        self.now = B + 30_000
        self.cutoff = B + 10_000
        self.clock.t = self.now
        # saat ileri alındı — mark'ları bu ana tazele (risk kapısı
        # >30s bayat markta fail-closed)
        for s in self.ex.symbols:
            self.ex.set_mark(s, 100.0)
            self.lc.rm.update_mark(s, 100.0, self.now)

    def tearDown(self):
        self.lc.stop()
        self.tmp.cleanup()

    def _load_tf_rows(self, drift=0.5):
        for tf in TF_INTERVALS:
            n = TEST_PARAMS[tf]["min_bars"] + 6
            self.ex.kline_data_tf[("ETHUSDT", tf)] = make_rows(
                INTERVAL_MS[tf], n, drift=drift)

    def _entry_posts(self):
        return [c for c in self.ex.post_calls
                if c["method"] == "new_order" and not c["reduce_only"]]

    def _try(self, direction=1, cycle="SC1"):
        recs = self.lc.try_entry(
            "ETHUSDT", direction, 100.0, B, self.now,
            decision_cycle_id=cycle, decision_cutoff=self.cutoff)
        return recs[0]

    def test_i1_real_provider_five_tf_match_fills(self):
        """Yükselen beş seri + gerçek TfEvidenceProvider → kapı GEÇER,
        jeton basılır, FILLED. Kanıt SAĞLAYICIDAN gelir (tf_evidence
        parametresi YOK)."""
        self._load_tf_rows(drift=0.5)
        self.lc.tf_evidence_provider = TfEvidenceProvider(
            self.ex.klines, self.manifest, extra_bars=2)
        rec = self._try(1)
        self.assertEqual(rec["result"], "FILLED", rec)
        self.assertEqual(len(self._entry_posts()), 1)
        audit = rec["tf_gate"]["audit"]
        for tf in TF_INTERVALS:
            self.assertEqual(audit["tf"][tf]["direction"], 1)
            self.assertEqual(audit["tf"][tf]["bar_close_ts"], B)

    def test_i1b_direction_mismatch_via_real_provider(self):
        """Düşen beş seri + LONG adayı → sağlayıcı gerçek SHORT kanıtı
        üretir → kapı yön uyuşmazlığından RED."""
        self._load_tf_rows(drift=-0.5)
        self.lc.tf_evidence_provider = TfEvidenceProvider(
            self.ex.klines, self.manifest, extra_bars=2)
        rec = self._try(1)
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertIn("yon_uyusmazligi",
                      " | ".join(rec["tf_gate"]["reasons"]))
        self.assertEqual(self._entry_posts(), [])

    def test_i2_stale_series_blocks(self):
        """Seriler bayat → sağlayıcı None → BLOKE; POST YOK
        (fail-closed — kısmi/eksik kanıt geçiş DEĞİLDİR)."""
        self._load_tf_rows(drift=0.5)
        # saati ileri al: son 15m mumu 45 dk bayat (izin 30 dk)
        self.now = B + 46 * 60_000
        self.cutoff = self.now - 20_000
        self.clock.t = self.now
        self.lc.tf_evidence_provider = TfEvidenceProvider(
            self.ex.klines, self.manifest, extra_bars=2)
        rec = self._try(1)
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertFalse(rec["tf_gate"]["ok"])
        self.assertEqual(self._entry_posts(), [])

    def test_i2b_provider_error_event_recorded(self):
        """Sağlayıcı None dönerse (seri reddi) kalıcı olay görünür olmalı
        — sessiz fail YOK."""
        self._load_tf_rows(drift=0.5)
        # 4h serisinde gap → seri reddi → None (gap, sağlayıcının
        # çektiği pencerenin İÇİNDE olmalı: son min_bars+extra barlar)
        rows = self.ex.kline_data_tf[("ETHUSDT", TF_4H)]
        del rows[-3]
        self.lc.tf_evidence_provider = TfEvidenceProvider(
            self.ex.klines, self.manifest, extra_bars=2)
        rec = self._try(1)
        self.assertEqual(rec["result"], "BLOCKED")
        n = self.lc.rm.db.execute(
            "SELECT COUNT(*) FROM risk_events WHERE kind=?",
            ("TF_GATE_PROVIDER_ERROR",)).fetchone()[0]
        self.assertGreaterEqual(n, 1, "sağlayıcı hatası olayı yazılmalı")


class RunnerWiringTests(unittest.TestCase):
    """R1-R3 — §4.2 kural 8-9: üretim runner'ında AÇIK bağlama +
    TF_PROVIDER_NOT_CONFIGURED görünürlüğü."""

    RUNNER = os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "canary_runner.py")

    def test_r1_runner_binds_provider_explicitly(self):
        """Statik kaynak kanıtı: canary_runner LiveCanary'a
        tf_evidence_provider geçirir (yalnız testle kalan bağlama
        DEĞİLDİR) ve manifest yokluğu olayı yazdırır."""
        with open(self.RUNNER, encoding="utf-8") as f:
            src = f.read()
        self.assertIn("tf_evidence_provider=tf_provider", src)
        self.assertIn("TF_PROVIDER_NOT_CONFIGURED", src)
        self.assertIn("TF_PROVIDER_ATTACHED", src)
        self.assertIn("CANARY_TF_PARAMS_MANIFEST", src)

    def test_r2_build_tf_provider_valid_manifest(self):
        """Geçerli manifest → sağlayıcı KURULUR (None değil)."""
        import canary_runner
        with tempfile.TemporaryDirectory() as d:
            manifest = write_manifest(d)
            ex = FakeExchange()
            provider, reason, path = canary_runner._build_tf_provider(ex)
            # varsayılan yol yok → (None, neden); env ile GEÇERLİ yol
            os.environ["CANARY_TF_PARAMS_MANIFEST"] = manifest
            try:
                provider, reason, path = \
                    canary_runner._build_tf_provider(ex)
            finally:
                del os.environ["CANARY_TF_PARAMS_MANIFEST"]
            self.assertIsNone(reason, reason)
            self.assertIsNotNone(provider)
            self.assertEqual(path, manifest)
            self.assertEqual(provider.params[TF_15M]["lookback_bars"], 8)

    def test_r3_build_tf_provider_missing_manifest_fail_closed(self):
        """Manifest YOK → (None, neden) — sağlayıcı kurulamaz; REQUIRED
        kapı fail-closed bloklar (kurulum hatası sessiz GEÇİLMEZ)."""
        import canary_runner
        os.environ["CANARY_TF_PARAMS_MANIFEST"] = "/yok/manifest.json"
        try:
            provider, reason, path = canary_runner._build_tf_provider(
                FakeExchange())
        finally:
            del os.environ["CANARY_TF_PARAMS_MANIFEST"]
        self.assertIsNone(provider)
        self.assertIn("YOK", reason)
        self.assertEqual(path, "/yok/manifest.json")


class ProposedManifestTests(unittest.TestCase):
    """Teslim edilen PROPOSED 5TF manifest şeması (üretim aktivasyonu =
    operatör kararı; şema bozulması testte YAKALANMALI). P0 ULTRA
    2026-12-14: yeni aday = beş TF (5m/15m/1h/4h/1d)."""

    PATH = os.path.join(os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))), "canary_research", "tf_consensus",
        "tf_params_manifest_5tf_proposed_20261214.json")

    def test_proposed_manifest_loads(self):
        p = load_tf_params(self.PATH)
        self.assertEqual(set(p), set(TF_INTERVALS))
        self.assertEqual(p[TF_15M]["lookback_bars"], 288)
        self.assertEqual(p[TF_1H]["lookback_bars"], 336)
        self.assertEqual(p[TF_4H]["lookback_bars"], 180,
                         "4h lookback DONMUS (H1) — kalibrasyona kapalı")
        # P0 ULTRA genişletmesi: 5m/1d (walk-forward optimize EDİLMEDİ —
        # donmuş desenin zaman-esdeğer uzantısı; provenance belgeler)
        self.assertEqual(p[TF_5M]["lookback_bars"], 288)    # 24 saat
        self.assertEqual(p[TF_1D]["lookback_bars"], 60)     # 60 gün
        self.assertEqual(p[TF_5M]["halflife_bars"], 2016)   # 7 gün
        self.assertEqual(p[TF_1D]["halflife_bars"], 7)      # 7 gün
        for tf in TF_INTERVALS:
            self.assertGreaterEqual(p[tf]["min_bars"],
                                    p[tf]["lookback_bars"] + 1)

    def test_proposed_manifest_status_is_proposed(self):
        """Aktivasyon operatör onayına kilitli — teslimat FROZEN
        olamaz (edge KANITLANMADI)."""
        with open(self.PATH) as f:
            m = json.load(f)
        self.assertEqual(m["status"], "PROPOSED")
        self.assertIn("EDGE_NOT_PROVEN", json.dumps(m))
        self.assertIn("5M_1D_NOT_OPTIMIZED", json.dumps(m))


if __name__ == "__main__":
    unittest.main()
