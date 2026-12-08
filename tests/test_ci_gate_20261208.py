"""tests/test_ci_gate_20261208.py — Talimat E §5: KAPININ KENDİSİNİ
test eden testler (ci_deploy_gate_design §F).

Kapsam: __new__ bypass taramasının ihlali YAKALAMASI, allowlist'in
suçsuz dosyayı geçirmesi, secret taraması, aşama/verdict mantığı,
deploy SHA bağlama denetimi, import kapısının kirli-ortam RED'i,
ci_gate.sh başlığındaki pipefail.
"""
import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from scripts.gate_report import (  # noqa: E402
    gate_verdict, sha_matches, stage_status)
from scripts.gate_scan import scan_new_bypass, scan_secrets  # noqa: E402

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _write(path, content):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(content)


class NewBypassScanTests(unittest.TestCase):

    def test_planted_bypass_detected(self):
        """Korunan sınıfta __new__ bypass'ı → tarama RED üretir."""
        # SADECE GEÇİCİ dosyada kalıp bulunur; bu dosyanın KENDİSİNDE
        # kalıp YOK (kapının kendi testi G6 metin taramasını
        # tetiklememeli — bkz. test_repo_tests_dir_clean).
        cls = "LiveCanary"
        planted = (f"from canary_live import {cls}\n"
                   f"lc = {cls}.__new__({cls})\n")
        with tempfile.TemporaryDirectory() as td:
            td_tests = os.path.join(td, "tests")
            _write(os.path.join(td_tests, "test_evil.py"), planted)
            v = scan_new_bypass(td_tests)
            self.assertEqual(len(v), 1)
            self.assertIn("test_evil.py", v[0][0])

    def test_repo_tests_dir_clean(self):
        """Kapının kendi test dosyası dahil repo tests/ dizini
        G6 taramasını KENDİ KENDİNE tetiklemez (2026-12-08 koşumunda
        line-38 fixture literal'i self-trip yaptı — kök neden düzeltildi:
        kalıp yalnız geçici fixture dosyasında üretilir)."""
        v = scan_new_bypass(os.path.join(REPO_ROOT, "tests"))
        self.assertEqual(v, [])

    def test_allowlisted_fixture_passes(self):
        """Allowlist'li dosya (blok32 fixture sınıfı) RED üretmez."""
        with tempfile.TemporaryDirectory() as td:
            td_tests = os.path.join(td, "tests")
            _write(os.path.join(td_tests, "test_blok32_quality_entry.py"),
                   "class Blok32Base:\n    pass\n"
                   "b = Blok32Base.__new__(Blok32Base)\n")
            self.assertEqual(scan_new_bypass(td_tests), [])

    def test_unrelated_new_not_flagged(self):
        """Korunmayan sınıflarda __new__ (fixture kalıbı) işaretlenmez."""
        with tempfile.TemporaryDirectory() as td:
            td_tests = os.path.join(td, "tests")
            _write(os.path.join(td_tests, "test_ok.py"),
                   "class FakeThing:\n    pass\n"
                   "f = FakeThing.__new__(FakeThing)\n")
            self.assertEqual(scan_new_bypass(td_tests), [])


class SecretScanTests(unittest.TestCase):

    def test_hex64_key_context_detected(self):
        with tempfile.TemporaryDirectory() as td:
            _write(os.path.join(td, "mod.py"),
                   'API_KEY = "' + "a" * 64 + '"\n')
            v = scan_secrets(td, ["mod.py"])
            self.assertEqual(len(v), 1)

    def test_env_tracked_detected(self):
        with tempfile.TemporaryDirectory() as td:
            v = scan_secrets(td, [".env"])
            self.assertEqual(len(v), 1)

    def test_clean_files_pass(self):
        with tempfile.TemporaryDirectory() as td:
            _write(os.path.join(td, "clean.py"),
                   "x = 1234567890\n")
            self.assertEqual(scan_secrets(td, ["clean.py"]), [])


class StageVerdictTests(unittest.TestCase):

    def test_stage_status(self):
        self.assertEqual(stage_status(0, "G0_py_compile"), "PASS")
        self.assertEqual(stage_status(1, "G0_py_compile"), "FAIL")
        self.assertEqual(stage_status(77, "G1_lint"), "INSUFFICIENT")
        self.assertEqual(stage_status(77, "G0_py_compile"), "FAIL")

    def test_gate_verdict_precedence(self):
        def st(status):
            return {"status": status}
        self.assertEqual(gate_verdict([st("PASS")]), "GREEN")
        self.assertEqual(gate_verdict([st("PASS"), st("INSUFFICIENT")]),
                         "YELLOW_INSUFFICIENT")
        self.assertEqual(gate_verdict([st("INSUFFICIENT"), st("FAIL")]),
                         "RED")

    def test_sha_binding(self):
        rep = {"commit_sha": "abc123", "verdict": "GREEN"}
        self.assertTrue(sha_matches(rep, "abc123"))
        self.assertFalse(sha_matches(rep, "other"))       # yanlış ağaç
        self.assertFalse(sha_matches(
            {"commit_sha": "abc123", "verdict": "RED"}, "abc123"))
        self.assertFalse(sha_matches(None, "abc123"))


class ImportGateTests(unittest.TestCase):

    def test_dirty_env_is_red(self):
        """BINANCE_KEY set iken import_all RED (exit 2) döner — anahtar
        varken kapı çalışmaz (kirli ortam)."""
        env = dict(os.environ)
        env["BINANCE_KEY"] = "x" * 16
        env.pop("BINANCE_SECRET", None)
        r = subprocess.run(
            [sys.executable, os.path.join(REPO_ROOT, "scripts",
                                          "import_all.py")],
            env=env, capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 2)


class GateScriptHeaderTests(unittest.TestCase):

    def test_pipefail_in_header(self):
        """ci_gate.sh başlığı set -euo pipefail İÇERİR — pipefail olmadan
        `cmd | tee` exit kodunu maskeler (tasarım §B)."""
        with open(os.path.join(REPO_ROOT, "scripts", "ci_gate.sh"),
                  encoding="utf-8") as fh:
            head = fh.read(2000)
        self.assertIn("set -euo pipefail", head)


if __name__ == "__main__":
    unittest.main()
