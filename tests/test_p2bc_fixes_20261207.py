#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_p2bc_fixes_20261207.py — Talimat C Aşama 2 §1: P2-B/P2-C düzeltme
testleri (hedefli, deterministik, ağ YOK).

P2-B (kolektör): var-dosya yapısal ihlalinde {sym}.json diskte geçerli
veri adıyla kalıyordu. Düzeltme: ihlal eden dosya _quarantine/ altına
taşınır + {sym}.EXCLUDED.json işaretleyicisi atomik yazılır. Ayrıca
taze indirme yolu atomik yazmaya (tmp+replace) çevrildi ve var-dosya
JSON aykırılığı karantinaya girer.

P2-C (pipeline): v1 öntanımlı dizinler → v2; eligible_symbols artık
_catalog.json ile sha256 doğrulaması yapar (fail-closed; dosya-varlığı
başarı sayılmaz — Görev C ok=482 mekanizmasının engeli).
"""
import importlib.util
import json
import os
import sys
import tempfile
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COL_PATH = os.path.join(REPO, "research_intelligence", "realdata_tools",
                        "collect_ohlc_mark_20261205.py")
PIPE_PATH = os.path.join(REPO, "research_intelligence", "realdata_tools",
                         "run_realdata_pipeline.py")


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def series_ok(n=50, start=0):
    return {start + i * 3600 * 4000: [100.0, 1.0, 100.0, 101.0, 99.0,
                                      100.0]
            for i in range(n)}


class _Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="p2bc_test_")
        self.col = _load("col_mod_under_test", COL_PATH)
        # test yazıları repo logs/ dizinine gitmesin
        self.col.ROOT = self.tmp.name
        self.col.LOG = os.path.join(self.tmp.name, "test.log")
        self.out_dir = os.path.join(self.tmp.name, "klines_4h_ohlc_v2")
        os.makedirs(self.out_dir)
        self.BAR_MS = self.col.BAR_MS

    def tearDown(self):
        self.tmp.cleanup()

    def _collect(self, symbols, fetch_map=None):
        """collect() koşusu — evren ve fetcher stub'lanmış (ağ YOK)."""
        col = self.col

        class Args:
            symbol = None
            limit = 0
            force = False
            out_dir = self.out_dir

        class FakeRest:
            used_weight = 0

        col.eligible_universe = lambda rest: [
            {"symbol": s, "onboardDate": i}
            for i, s in enumerate(symbols)]
        default = series_ok()

        def fake_fetch(rest, sym):
            return (fetch_map or {}).get(sym, default)

        col.fetch_contract_ohlc = fake_fetch
        return col.collect("ohlc", Args(), FakeRest())

    @staticmethod
    def _write_bars(path, bars):
        with open(path, "w") as f:
            json.dump({str(ts): v for ts, v in bars.items()}, f)


class P2BQuarantineTests(_Base):
    def test_var_file_violation_quarantined(self):
        """P2-B çekirdek: ihlal eden var-dosya karantinaya taşınır."""
        bars = series_ok()
        bars.pop(5 * self.BAR_MS)                  # delikli_segment
        viol = os.path.join(self.out_dir, "BADGAPUSDT.json")
        self._write_bars(viol, bars)
        stats = self._collect(["BADGAPUSDT"])
        # dosya geçerli-veri adıyla DURMAMALI
        self.assertFalse(os.path.exists(viol))
        # karantina: orijinal içerik korunmuş
        q = os.path.join(self.out_dir, "_quarantine", "BADGAPUSDT.json")
        self.assertTrue(os.path.exists(q))
        with open(q) as f:
            self.assertEqual(len(json.load(f)), 49)
        # işaretleyici: neden + orijinal sha256
        with open(os.path.join(self.out_dir,
                               "BADGAPUSDT.EXCLUDED.json")) as f:
            marker = json.load(f)
        self.assertEqual(marker["reason"], "delikli_segment")
        self.assertTrue(marker["quarantined_sha256"])
        self.assertEqual(marker["quarantine_path"],
                         "_quarantine/BADGAPUSDT.json")
        self.assertEqual(stats["excluded"][0]["symbol"], "BADGAPUSDT")
        self.assertEqual(stats["ok"], 0)

    def test_var_file_invalid_json_quarantined(self):
        """Bozuk/kısmi JSON da yapısal ihlal — karantina, çökme YOK."""
        viol = os.path.join(self.out_dir, "TRUNCUSDT.json")
        with open(viol, "w") as f:
            f.write('{"0": [100.0, 1.0, 100.0, 101.0, 99.0')  # yarım
        stats = self._collect(["TRUNCUSDT"])
        self.assertFalse(os.path.exists(viol))
        self.assertTrue(os.path.exists(
            os.path.join(self.out_dir, "_quarantine", "TRUNCUSDT.json")))
        with open(os.path.join(self.out_dir,
                               "TRUNCUSDT.EXCLUDED.json")) as f:
            self.assertEqual(json.load(f)["reason"],
                             "json_ayristirma_hatasi")
        self.assertEqual(len(stats["excluded"]), 1)

    def test_verified_archive_untouched(self):
        """Doğrulanmış arşiv DEĞİŞMEZ (yalnız ihlal eden dosya taşınır)."""
        good = os.path.join(self.out_dir, "GOODUSDT.json")
        self._write_bars(good, series_ok())
        before = os.path.getmtime(good)
        with open(good, "rb") as f:
            raw = f.read()
        stats = self._collect(["GOODUSDT"])
        self.assertEqual(stats["ok"], 1)
        with open(good, "rb") as f:
            self.assertEqual(f.read(), raw)        # içerik aynı
        self.assertGreaterEqual(os.path.getmtime(good), before)
        self.assertFalse(os.path.exists(
            os.path.join(self.out_dir, "_quarantine")))

    def test_fresh_download_atomic_no_tmp_left(self):
        """Taze indirme: .tmp kalıntısı yok, katalog sayaçları doğru."""
        stats = self._collect(["AAAUSDT", "BBBUSDT", "CCCUSDT"],
                              fetch_map={"BBBUSDT": None,
                                         "CCCUSDT": None})
        self.assertEqual(stats["ok"], 1)
        leftovers = [f for f in os.listdir(self.out_dir)
                     if f.endswith(".tmp")]
        self.assertEqual(leftovers, [])
        with open(os.path.join(self.out_dir, "_catalog.json")) as f:
            cat = json.load(f)
        self.assertEqual(cat["n_ok"], 1)
        self.assertEqual(cat["n_verified"], 1)
        self.assertEqual(cat["n_files_present"], 1)
        self.assertEqual(cat["n_fetch_error"], 2)
        self.assertEqual(cat["n_insufficient_warmup"], 1)  # 50 < 410

    def test_catalog_counter_distinctions(self):
        """P2-C: ok/verified/present/excluded/insufficient AYRI sayılır."""
        # var ihlalli + taze geçerli + fetch hatası
        bars = series_ok()
        bars.pop(3 * self.BAR_MS)
        self._write_bars(os.path.join(self.out_dir, "VIOLUSDT.json"),
                         bars)
        self._collect(["VIOLUSDT", "OKFRESHUSDT", "ERRUSDT"],
                      fetch_map={"ERRUSDT": None})
        with open(os.path.join(self.out_dir, "_catalog.json")) as f:
            cat = json.load(f)
        self.assertEqual(cat["n_excluded"], 1)     # VIOL (karantina)
        self.assertEqual(cat["n_verified"], 1)     # OKFRESH
        self.assertEqual(cat["n_files_present"], 1)  # yalnız OKFRESH.json
        self.assertEqual(cat["n_fetch_error"], 1)
        self.assertIn("OKFRESHUSDT", cat["symbols"])
        self.assertNotIn("VIOLUSDT", cat["symbols"])


class P2CPipelineTests(_Base):
    def setUp(self):
        super().setUp()
        self.pipe = _load("pipe_mod_under_test", PIPE_PATH)

    def test_defaults_are_v2(self):
        """P2-C: öntanımlı dizinler sürümlü v2 (elemeli v1 DEĞİL)."""
        self.assertTrue(self.pipe.KLINES_DIR.endswith("klines_4h_ohlc_v2"))
        self.assertTrue(self.pipe.MARK_DIR.endswith("klines_4h_mark_v2"))

    def test_eligible_fail_closed_without_catalog(self):
        """Katalog yok → SystemExit (dosya-varlığına güven YOK)."""
        d = os.path.join(self.tmp.name, "nodata")
        os.makedirs(d)
        self._write_bars(os.path.join(d, "XUSDT.json"), series_ok())
        with self.assertRaises(SystemExit):
            self.pipe.eligible_symbols(d)

    def test_eligible_verified_only(self):
        """Yalnız katalog+sha doğrulanan semboller uygun; var-kayıtsız
        ve sha-uyuşmaz olan semboller uygun SAYILMAZ (482 mekanizması)."""
        d = os.path.join(self.tmp.name, "data")
        os.makedirs(d)
        col = self.col
        good = series_ok()
        # doğrulanmış: katalog sha ile eşleşen
        self._write_bars(os.path.join(d, "VERIFIEDUSDT.json"), good)
        h = col._sha256_file(os.path.join(d, "VERIFIEDUSDT.json"))
        # sha bozuk: katalog kaydı var ama dosya değişmiş
        self._write_bars(os.path.join(d, "TAMPERUSDT.json"),
                         {**good, 0: [999.0, 1, 1, 1, 1, 1]})
        h2 = col._sha256_file(os.path.join(d, "TAMPERUSDT.json"))
        # katalogsuz: dosya var, kayıt yok
        self._write_bars(os.path.join(d, "NOCATUSDT.json"), good)
        with open(os.path.join(d, "_catalog.json"), "w") as f:
            json.dump({"n_verified": 1, "symbols": {
                "VERIFIEDUSDT": {"sha256": h, "n_bars": 50},
                "TAMPERUSDT": {"sha256": "0" * 64, "n_bars": 50}}}, f)
        eligible = self.pipe.eligible_symbols(d)
        self.assertEqual(eligible, ["VERIFIEDUSDT"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
