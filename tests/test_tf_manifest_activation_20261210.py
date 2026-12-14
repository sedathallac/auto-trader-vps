"""GÖREV 2026-12-10/11 (P0-C) + P0 ULTRA 2026-12-14 — TF PARAMETRE
MANİFESTİ AKTİVASYON VE BÜTÜNLÜK KAPISI TESTLERİ (beş TF).

P0-C kök nedeni: TF kapısı REQUIRED modda çalışmak için
/var/lib/futures-canary/tf_params_manifest.json kurulmalı; repodaki aday
(canary_research/tf_consensus/tf_params_manifest_5tf_proposed_20261214.json)
durum=PROPOSED ve etiketi EDGE_NOT_PROVEN. "Öneri niteliğindeki manifest
otomatik olarak onaylanmış KABUL EDİLMEZ."

P0 ULTRA (BÖLÜM B): sürüm 2 sözleşmesi — manifest BEŞ TF
(5m/15m/1h/4h/1d) içermek zorunda; üç-TF (v1) kaynak RED (karma kapı
YOK); kurulum aracı version=TF_PARAMS_MANIFEST_VERSION yazar.

Aktivasyon sözleşmesi (deploy/install_tf_manifest.py):
  1. PROPOSED kaynak yalnız --approve-proposed + DOĞRU onay dizesiyle
     (AKTIVE <sha12> OPERATOR <ad> — kaynak dosyanın sha256'ini içerir)
     aktive edilir; yanlış/eksik dize RED.
  2. Üretim yazımı ATOMİKTİR; params kaynakla BİREBİR; provenance.
     activation.params_sha256 mührü yazılır.
  3. Kurulum SONRASI load_tf_params TEKRAR yüklenerek doğrulanır.
  4. Mühür sonrası oynama: params değiştirilirse kanonik hash uyuşmaz →
     TfParamsError → TfEvidenceProvider KURULAMAZ → REQUIRED TF kapısı
     tüm yeni ENTRY'leri fail-closed BLOKLAR (blok davranışının kendisi
     tests/test_tf_gate_token_security_20261210.py +
     test_tf_provider_20261210.py kapsamındadır — burada mekanizma
     zinciri kanıtlanır).

Test izolasyonu (v2 §4): tüm yollar tmp_path altında; canlı yol reddi
(CANARY_TF_PARAMS_MANIFEST ve CANARY_RELEASE_MANIFEST env'leri tmp'e
yönlendirilir ve üretim öneklerine işaret etmediği doğrulanır). Gerçek
Binance emri YOK; ağ YOK.
"""
import importlib.util
import json
import os
import sys

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
LIVE_PREFIXES = ("/var/lib/futures-canary", "/opt/futures-canary")

# gerçek PROPOSED 5TF manifestinin parametre değerleri (birebir —
# uydurma yok; 5m/1d = P0 ULTRA tanımlı genişletme, optimize DEĞİL)
PARAMS = {
    "5m": {"lookback_bars": 288, "halflife_bars": 2016, "min_bars": 289},
    "15m": {"lookback_bars": 288, "halflife_bars": 672, "min_bars": 289},
    "1h": {"lookback_bars": 336, "halflife_bars": 168, "min_bars": 337},
    "4h": {"lookback_bars": 180, "halflife_bars": 42, "min_bars": 181},
    "1d": {"lookback_bars": 60, "halflife_bars": 7, "min_bars": 61},
}


def _load_by_path(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def tools(tmp_path, monkeypatch):
    # canlı yol reddi: her iki üretim env'i de tmp'e yönlenir
    out_manifest = tmp_path / "tf_params_manifest.json"
    rel_manifest = tmp_path / "release_manifest.json"
    rel_manifest.write_text(json.dumps({
        "manifest_version": 1, "release_commit": "a" * 40,
        "release_label": "test", "deployed_at_utc": "2026-12-10T00:00:00Z",
        "deployed_by": "pytest", "source": "pytest"}))
    monkeypatch.setenv("CANARY_TF_PARAMS_MANIFEST", str(out_manifest))
    monkeypatch.setenv("CANARY_RELEASE_MANIFEST", str(rel_manifest))
    for k in ("CANARY_TF_PARAMS_MANIFEST", "CANARY_RELEASE_MANIFEST"):
        assert not os.environ[k].startswith(LIVE_PREFIXES)
    im = _load_by_path("install_tf_manifest_test_p0c",
                       os.path.join(_REPO_ROOT, "deploy",
                                    "install_tf_manifest.py"))
    sys.path.insert(0, _REPO_ROOT)
    from canary_tf_provider import (TfEvidenceProvider, TfParamsError,
                                    load_tf_params)
    return {"im": im, "out": str(out_manifest), "tmp": tmp_path,
            "provider_cls": TfEvidenceProvider, "err": TfParamsError,
            "load": load_tf_params}


def _write_source(tmp, status="PROPOSED", params=None, version=2,
                  name=None):
    src = tmp / (name or f"source_{status}.json")
    src.write_text(json.dumps({
        "version": version, "status": status,
        "params": params or PARAMS,
        "provenance": {"source": "pytest", "label": "EDGE_NOT_PROVEN"}},
        ensure_ascii=False))
    return str(src)


class TestProposedActivation:
    def test_proposed_without_approval_rejected(self, tools):
        src = _write_source(tools["tmp"])
        obj, rep = tools["im"].install(src, tools["out"])
        assert obj is None and "otomatik onay YOK" in rep["error"]
        assert not os.path.exists(tools["out"])   # üretime YAZILMADI

    def test_wrong_confirm_rejected(self, tools):
        src = _write_source(tools["tmp"])
        sha = tools["im"].file_sha256(src)
        obj, rep = tools["im"].install(
            src, tools["out"], operator="op",
            approve_proposed=True, confirm="YANLIŞ DİZE")
        assert obj is None and "onay dizesi yanlış" in rep["error"]
        assert not os.path.exists(tools["out"])

    def test_confirm_of_other_file_rejected(self, tools):
        """Başka dosyanın sha'sıyla kurulan onay dizesi GEÇMEZ."""
        src = _write_source(tools["tmp"])
        other = _write_source(tools["tmp"], name="source_other.json",
                              params={
            "5m": {"lookback_bars": 100, "halflife_bars": 50,
                   "min_bars": 101},
            "15m": {"lookback_bars": 100, "halflife_bars": 50,
                    "min_bars": 101},
            "1h": {"lookback_bars": 100, "halflife_bars": 50,
                   "min_bars": 101},
            "4h": {"lookback_bars": 100, "halflife_bars": 50,
                   "min_bars": 101},
            "1d": {"lookback_bars": 100, "halflife_bars": 50,
                   "min_bars": 101}})
        other_sha = tools["im"].file_sha256(other)
        obj, rep = tools["im"].install(
            src, tools["out"], operator="op", approve_proposed=True,
            confirm=tools["im"].confirm_string(other_sha, "op"))
        assert obj is None and "onay dizesi yanlış" in rep["error"]

    def test_correct_confirm_installs_frozen(self, tools):
        src = _write_source(tools["tmp"])
        sha = tools["im"].file_sha256(src)
        confirm = tools["im"].confirm_string(sha, "test-operator")
        obj, rep = tools["im"].install(
            src, tools["out"], operator="test-operator",
            approve_proposed=True, confirm=confirm)
        assert obj is not None, rep
        assert rep["verify"].startswith("OK")
        # üretim dosyası FROZEN + params BİREBİR + mühür doğru
        disk = json.load(open(tools["out"]))
        assert disk["status"] == "FROZEN"
        assert disk["version"] == 2, "P0 ULTRA: sürüm 2 (beş TF) yazılmalı"
        assert disk["params"] == PARAMS
        act = disk["provenance"]["activation"]
        assert act["source_sha256"] == sha
        assert act["activated_by"] == "test-operator"
        assert act["params_sha256"] == tools["im"].params_sha256(PARAMS)
        assert act["release_commit_at_activation"] == "a" * 40
        # kurulum sonrası doğrulama: aynı params geri yüklendi
        assert tools["load"](tools["out"]) == PARAMS

    def test_frozen_source_installs_without_approval(self, tools):
        src = _write_source(tools["tmp"], status="FROZEN")
        obj, rep = tools["im"].install(src, tools["out"])
        assert obj is not None and rep["verify"].startswith("OK")
        assert json.load(open(tools["out"]))["status"] == "FROZEN"


class TestInvalidSources:
    def test_bad_version_rejected(self, tools):
        src = _write_source(tools["tmp"], version=99)
        obj, rep = tools["im"].install(src, tools["out"])
        assert obj is None and "GEÇERSİZ" in rep["error"]

    def test_missing_tf_rejected(self, tools):
        params = {"15m": PARAMS["15m"], "1h": PARAMS["1h"]}
        src = _write_source(tools["tmp"], params=params)
        obj, rep = tools["im"].install(src, tools["out"])
        assert obj is None and "GEÇERSİZ" in rep["error"]

    def test_v1_three_tf_source_rejected(self, tools):
        """P0 ULTRA B2: sürüm 1 (üç-TF) kaynak RED — karma kapı YOK;
        geçiş fail-closed (eski v1 üretim manifesti yeni kodla kurulamaz)."""
        three_tf = {tf: PARAMS[tf] for tf in ("15m", "1h", "4h")}
        src = _write_source(tools["tmp"], params=three_tf, version=1)
        obj, rep = tools["im"].install(src, tools["out"])
        assert obj is None and "GEÇERSİZ" in rep["error"]

    def test_min_bars_below_lookback_rejected(self, tools):
        params = {tf: dict(p) for tf, p in PARAMS.items()}
        params["4h"]["min_bars"] = 10
        src = _write_source(tools["tmp"], params=params)
        obj, rep = tools["im"].install(src, tools["out"])
        assert obj is None and "GEÇERSİZ" in rep["error"]

    def test_missing_source_rejected(self, tools):
        obj, rep = tools["im"].install(
            str(tools["tmp"] / "yok.json"), tools["out"])
        assert obj is None and "YOK" in rep["error"]


class TestIntegritySeal:
    def _install(self, tools):
        src = _write_source(tools["tmp"])
        sha = tools["im"].file_sha256(src)
        obj, rep = tools["im"].install(
            src, tools["out"], operator="op", approve_proposed=True,
            confirm=tools["im"].confirm_string(sha, "op"))
        assert obj is not None, rep

    def test_tampered_params_hash_mismatch(self, tools):
        self._install(tools)
        disk = json.load(open(tools["out"]))
        # kurulum sonrası oynama — yapısal olarak hâlâ GEÇERLİ bir değer
        # (hash kapısının kendisi test edilsin; yapısal kapı ayrı testte)
        disk["params"]["4h"]["halflife_bars"] = 43
        json.dump(disk, open(tools["out"], "w"))
        with pytest.raises(tools["err"]) as ei:
            tools["load"](tools["out"])
        assert "hash uyuşmazlığı" in str(ei.value)

    def test_tampered_manifest_blocks_provider_construction(self, tools):
        """Mühür bozuldu → sağlayıcı KURULAMAZ (TfParamsError) —
        canary_runner._build_tf_provider (None, neden) döner → REQUIRED
        TF kapısı yeni ENTRY'leri fail-closed bloklar."""
        self._install(tools)
        disk = json.load(open(tools["out"]))
        disk["params"]["1h"]["halflife_bars"] = 7
        json.dump(disk, open(tools["out"], "w"))
        with pytest.raises(tools["err"]):
            tools["provider_cls"](
                lambda s, i, l: [], tools["out"])

    def test_valid_installed_manifest_provider_constructs(self, tools):
        self._install(tools)
        prov = tools["provider_cls"](
            lambda s, i, l: [], tools["out"])
        assert prov.params == PARAMS

    def test_missing_production_manifest_fail_closed(self, tools):
        with pytest.raises(tools["err"]):
            tools["load"](str(tools["tmp"] / "yok.json"))
