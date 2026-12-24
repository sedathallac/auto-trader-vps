"""2026-12-24 P3-1 — MONITOR RUNNER_START OKUMA ZİNCİRİ TESTLERİ.

Kök neden (kanıt 2026-12-24): monitor son RUNNER_START kaydını
live_orders.jsonl'nin son 512KB'lık penceresinde arıyordu. Kaydın
liq_verified sözlüğü TEK SATIRI ~500KB ve günlük trafik kaydı saatlerde
pencere dışına taşıyordu → kronik runner:release UNKNOWN (birim
exit 1 "FAILED" görünümü; 2026-12-14'ten beri bilinen artefakt). Log
rotasyonu (P3-2) kaydı pencereden değil dosyadan TAMAMEN silerdi.

Düzeltilen davranış:
  1. runner her başlangıçta RUNNER_START kaydının küçük aynasını
     canlı DB dizinine atomik yazar (canary_runner.
     _write_runner_start_mirror → runner_start.json);
  2. monitor önce aynayı okur (rotasyon-dayanıklı), yoksa BOT_LOG'ta
     GERİYE DOĞRU parça tarama yapar (4MB parçalar; kayıt satırı parça
     sınırını aşabildiğinden eksik satır kuyruğu birleştirilir);
  3. hiçbiri yoksa None → UNKNOWN (tahmin ÜRETİLMEZ).

Test izolasyonu: monitor env'i tamamen tmp_path'e yönlendirilir
(eklenen CANARY_MONITOR_RUNNER_STATE dahil — canlı yol reddi);
canary_runner yalnız ayna yazıcı fonksiyonu üzerinden sınanır
(borsa/DB bağlantısı KURULMAZ).
"""
import importlib.util
import json
import os
import sys

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIVE_PREFIXES = ("/var/lib/futures-canary", "/opt/futures-canary",
                 "/var/log/futures-canary", "/opt/futures-canary-monitor")

_ENV_KEYS = ("CANARY_MONITOR_REPO", "CANARY_MONITOR_DB",
             "CANARY_MONITOR_BRAIN_DB", "CANARY_MONITOR_LOG_DIR",
             "CANARY_MONITOR_BASELINE", "CANARY_MONITOR_LOCK",
             "CANARY_MONITOR_ALERT_ENV", "CANARY_MONITOR_BOT_LOG",
             "CANARY_MONITOR_BRAIN_CYCLE_LOG",
             "CANARY_MONITOR_RUNNER_STATE",
             "CANARY_RELEASE_MANIFEST")


def _load_by_path(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def env(tmp_path, monkeypatch):
    """Monitor env'i tmp'e yönlendir + modülü yükle (canlı yol reddi)."""
    paths = {
        "CANARY_MONITOR_REPO": str(tmp_path / "repo"),
        "CANARY_MONITOR_DB": str(tmp_path / "canary_live.db"),
        "CANARY_MONITOR_BRAIN_DB": str(tmp_path / "brain.db"),
        "CANARY_MONITOR_LOG_DIR": str(tmp_path / "monitor"),
        "CANARY_MONITOR_BASELINE": str(tmp_path / "baseline.json"),
        "CANARY_MONITOR_LOCK": str(tmp_path / "monitor.lock"),
        "CANARY_MONITOR_ALERT_ENV": str(tmp_path / "alert.env"),
        "CANARY_MONITOR_BOT_LOG": str(tmp_path / "live_orders.jsonl"),
        "CANARY_MONITOR_BRAIN_CYCLE_LOG":
            str(tmp_path / "brain_cycles.jsonl"),
        "CANARY_MONITOR_RUNNER_STATE": str(tmp_path / "runner_start.json"),
        "CANARY_RELEASE_MANIFEST": str(tmp_path / "release_manifest.json"),
    }
    for k, v in paths.items():
        monkeypatch.setenv(k, v)
    for k in _ENV_KEYS:
        assert not str(os.environ[k]).startswith(LIVE_PREFIXES), \
            f"test canlı yola işaret ediyor: {k}={os.environ[k]}"
    _load_by_path("release_manifest",
                  os.path.join(_REPO_ROOT, "deploy",
                               "release_manifest.py"))
    cm = _load_by_path("canary_monitor_test_p31",
                       os.path.join(_REPO_ROOT, "deploy",
                                    "canary_monitor.py"))
    return {"cm": cm, "tmp": tmp_path}


def _write_bot_log(path, records):
    with open(path, "w") as f:
        for rec in records:
            f.write(json.dumps(rec) + "\n")


class TestRunnerStateMirror:
    """Ayna okuma önceliği + runner ayna yazıcı."""

    def test_mirror_preferred_over_log(self, env):
        cm = env["cm"]
        _write_bot_log(env["tmp"] / "live_orders.jsonl", [
            {"t": 1, "kind": "RUNNER_START", "git_head": "a" * 40,
             "entry_source": "hyp031"}])
        json.dump({"kind": "RUNNER_START", "git_head": "b" * 40,
                   "entry_source": "hyp031"},
                  open(env["tmp"] / "runner_start.json", "w"))
        assert cm._last_runner_release() == "b" * 40

    def test_corrupt_mirror_falls_back_to_scan(self, env):
        cm = env["cm"]
        (env["tmp"] / "runner_start.json").write_text("{bozuk json")
        _write_bot_log(env["tmp"] / "live_orders.jsonl", [
            {"t": 1, "kind": "NOISE"},
            {"t": 2, "kind": "RUNNER_START", "git_head": "c" * 40}])
        assert cm._last_runner_release() == "c" * 40

    def test_mirror_not_dict_ignored(self, env):
        cm = env["cm"]
        json.dump(["not", "a", "dict"],
                  open(env["tmp"] / "runner_start.json", "w"))
        _write_bot_log(env["tmp"] / "live_orders.jsonl", [
            {"t": 2, "kind": "RUNNER_START", "git_head": "d" * 40}])
        assert cm._last_runner_release() == "d" * 40

    def test_no_records_anywhere_returns_none(self, env):
        cm = env["cm"]
        _write_bot_log(env["tmp"] / "live_orders.jsonl",
                       [{"t": 1, "kind": "NOISE"}])
        assert cm._last_runner_release() is None
        assert cm._last_runner_entry_source() is None


class TestBackwardScan:
    """Geriye doğru parça taraması (eski 512KB pencerenin yerine)."""

    def test_runner_start_beyond_512kb_window(self, env):
        # ESKİ HATA SENARYOSU: kayıt dosyanın BAŞINDA, arkasında >512KB
        # trafik — sabit pencere bulamazdı, geriye tarama BULMALI
        cm = env["cm"]
        records = [{"t": 1, "kind": "RUNNER_START", "git_head": "e" * 40,
                    "entry_source": "hyp031"}]
        pad = {"t": 2, "kind": "RISK_TICK", "pad": "x" * 900}
        records += [pad] * 700          # ~630 KB dolgu
        _write_bot_log(env["tmp"] / "live_orders.jsonl", records)
        assert cm._last_runner_release() == "e" * 40
        assert cm._last_runner_entry_source() == "hyp031"

    def test_huge_line_spanning_chunks(self, env):
        # liq_verified sözlüğü gerçek üretimde ~500KB tek satır — güvenlik
        # payıyla 9MB'lık kayıt 4MB'lık parça sınırlarını AŞMALI ve yine
        # bulunmalı (eksik satır kuyruğu birleştirmesi)
        cm = env["cm"]
        huge = {"t": 1, "kind": "RUNNER_START", "git_head": "f" * 40,
                "entry_source": "hyp031",
                "liq_verified": {"SYM%04d" % i: True for i in range(60000)},
                "pad": "p" * (5 * 1024 * 1024)}
        assert len(json.dumps(huge)) > 5 * 1024 * 1024
        records = [{"t": 0, "kind": "NOISE", "pad": "y" * 5000}] * 50
        records += [huge]
        records += [{"t": 2, "kind": "RISK_TICK", "pad": "z" * 5000}] * 50
        _write_bot_log(env["tmp"] / "live_orders.jsonl", records)
        assert cm._last_runner_release() == "f" * 40

    def test_last_runner_start_wins(self, env):
        # birden çok RUNNER_START → SONDAKI esas alınır (restart sonrası
        # yeni kimlik; eski kayıt yok sayılır)
        cm = env["cm"]
        _write_bot_log(env["tmp"] / "live_orders.jsonl", [
            {"t": 1, "kind": "RUNNER_START", "git_head": "1" * 40},
            {"t": 2, "kind": "NOISE"},
            {"t": 3, "kind": "RUNNER_START", "git_head": "2" * 40}])
        assert cm._last_runner_release() == "2" * 40

    def test_corrupt_line_skipped_to_earlier_match(self, env):
        # SON kayıt bozuk JSON → eski kayıt aranmaya DEVAM edilir
        cm = env["cm"]
        with open(env["tmp"] / "live_orders.jsonl", "w") as f:
            f.write(json.dumps({"t": 1, "kind": "RUNNER_START",
                                "git_head": "3" * 40}) + "\n")
            f.write('{"t": 2, "kind": "RUNNER_START", BOZUK\n')
        assert cm._last_runner_release() == "3" * 40

    def test_missing_bot_log_returns_none(self, env):
        cm = env["cm"]
        assert cm._last_runner_release() is None

    def test_empty_bot_log_after_rotation_returns_none(self, env):
        # rotasyon sonrası boş günlük + ayna yok → UNKNOWN (tahmin YOK);
        # ayna VARSA cevap aynadan gelir (rotasyon-dayanıklılık)
        cm = env["cm"]
        (env["tmp"] / "live_orders.jsonl").write_text("")
        assert cm._last_runner_release() is None
        json.dump({"kind": "RUNNER_START", "git_head": "4" * 40},
                  open(env["tmp"] / "runner_start.json", "w"))
        assert cm._last_runner_release() == "4" * 40


class TestRunnerMirrorWriter:
    """canary_runner._write_runner_start_mirror — atomik ayna yazıcı."""

    def test_atomic_write_and_overwrite(self, tmp_path):
        import canary_runner as cr
        db = tmp_path / "canary_live.db"
        rec1 = {"kind": "RUNNER_START", "git_head": "a" * 40}
        cr._write_runner_start_mirror(str(db), rec1)
        mirror = tmp_path / "runner_start.json"
        assert json.loads(mirror.read_text()) == rec1
        # kalıntı tmp dosyası KALMAZ (atomik: tmp + os.replace)
        assert not (tmp_path / "runner_start.json.tmp").exists()
        rec2 = {"kind": "RUNNER_START", "git_head": "b" * 40}
        cr._write_runner_start_mirror(str(db), rec2)
        assert json.loads(mirror.read_text()) == rec2

    def test_write_failure_is_nonfatal(self, tmp_path, capsys):
        # yazılamaz dizin → istisna DEĞİL (stderr uyarısı; runner
        # başlangıcı ASLA engellenmez — ayna iyileştirme niteliğinde)
        import canary_runner as cr
        # os.makedirs YOK — üst dizin mevcut değil → open OSError
        cr._write_runner_start_mirror(
            str(tmp_path / "salt-okunur-baba-yok" / "db.sqlite"),
            {"kind": "RUNNER_START"})
        out = capsys.readouterr().err
        assert "UYARI" in out
