"""§8.3/§8.7 — PARİTE ve İZOLASYON testleri.

  - ProductionSandbox audit-hook: canlı yollar/DB/ağ/alt-süreç ENGELLENİR
  - izinli yazma dizinleri çalışır; disconnect kuralları pasifleştirir
  - üretim modülleri sandbox altında yüklenir (parite: sabitler aynı)
  - yeni paketin import'ları AST denetiminden geçer (istemci YOK)
"""
import glob
import os
import sqlite3

import pytest

from canary_intelligence.production_adapter import (
    FORBIDDEN_IMPORTS,
    ProductionSandbox,
    SandboxViolation,
    audit_new_package_imports,
    load_production_module,
)

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _sbx(tmp_path):
    return ProductionSandbox(
        repo_dir=REPO, allowed_write_dirs=[str(tmp_path)],
        allowed_db_paths=[str(tmp_path / "work.db")])


def test_sandbox_blocks_live_prefix_reads(tmp_path):
    sbx = _sbx(tmp_path)
    sbx.connect()
    try:
        with pytest.raises(SandboxViolation):
            open("/opt/futures-canary/state/canary.db", "r")
        with pytest.raises(SandboxViolation):
            open("/opt/gridc0/anything", "rb")
    finally:
        sbx.disconnect()


def test_sandbox_blocks_writes_outside_allowed(tmp_path):
    sbx = _sbx(tmp_path)
    sbx.connect()
    try:
        with pytest.raises(SandboxViolation):
            open(os.path.join(os.path.dirname(str(tmp_path)), "y.txt"), "w")
    finally:
        sbx.disconnect()


def test_sandbox_allows_write_inside_allowed(tmp_path):
    sbx = _sbx(tmp_path)
    sbx.connect()
    try:
        p = tmp_path / "ok.txt"
        with open(p, "w") as f:
            f.write("izinli dizin")
        assert p.read_text() == "izinli dizin"
    finally:
        sbx.disconnect()


def test_sandbox_blocks_live_db_connect(tmp_path):
    sbx = _sbx(tmp_path)
    sbx.connect()
    try:
        with pytest.raises(SandboxViolation):
            sqlite3.connect("/opt/futures-canary/state/canary.db")
        # canlı DB'ye mode=ro bile YASAK (§1.4)
        with pytest.raises(SandboxViolation):
            sqlite3.connect("file:/opt/futures-canary/state/canary.db?mode=ro",
                            uri=True)
    finally:
        sbx.disconnect()


def test_sandbox_allows_workdir_db(tmp_path):
    sbx = _sbx(tmp_path)
    sbx.connect()
    try:
        con = sqlite3.connect(str(tmp_path / "work.db"))
        con.execute("CREATE TABLE t(x)")
        con.close()
    finally:
        sbx.disconnect()


def test_sandbox_socket_subprocess_rules_direct(tmp_path):
    """Kural motoru birim testi (test conftest'i kendi hook'unu taktığı
    için olay düzeyinde ayrım burada yapılır)."""
    sbx = _sbx(tmp_path)
    sbx.connect()
    try:
        with pytest.raises(SandboxViolation):
            sbx._check_event("socket.connect", (("1.2.3.4", 443),))
        with pytest.raises(SandboxViolation):
            sbx._check_event("socket.getaddrinfo", ("api.binance.com",))
        with pytest.raises(SandboxViolation):
            sbx._check_event("subprocess.Popen", (["/bin/ls"],))
        assert len(sbx.violations) == 3
    finally:
        sbx.disconnect()


def test_sandbox_disconnect_deactivates_rules(tmp_path):
    """disconnect → kurallar pasif (CPython hook kaldırma kısıtı; tek
    iş parçacıklı kullanımda eşdeğer güvenlik — modül belgesinde beyan)."""
    sbx = _sbx(tmp_path)
    sbx.connect()
    sbx.disconnect()
    out = os.path.join(os.path.dirname(str(tmp_path)), "serbest.txt")
    with open(out, "w") as f:          # kural pasif → engellenmez
        f.write("x")
    os.remove(out)
    assert not sbx.is_active()


def test_load_production_module_under_sandbox(tmp_path):
    """Parite: üretim modülleri sandbox altında YÜKLENİR ve sabitler
    ÜRETİM DEĞERLERİYLE aynı okunur (kopya/çeviri YOK)."""
    sbx = _sbx(tmp_path)
    sbx.connect()
    try:
        risk = load_production_module("canary_risk", repo_dir=REPO,
                                       sandbox=sbx)
        runner = load_production_module("canary_brain_runner", repo_dir=REPO,
                                         sandbox=sbx)
        assert risk.MAX_OPEN_POSITIONS == 2
        assert risk.MAX_POSITION_NOTIONAL == 100.0
        assert risk.MAX_TOTAL_NOTIONAL == 100.0
        assert risk.MAX_CANARY_NET_LOSS == 10.0
        assert runner.BAR_MS == 4 * 3600 * 1000
        assert runner.KLINES_LIMIT == 410
        assert not sbx.violations       # yükleme sırasında ihlal YOK
    finally:
        sbx.disconnect()


def test_audit_new_package_imports_all_clean():
    """§8.7: yeni paketin TÜM dosyalarında yasak istemci import'u YOK."""
    files = sorted(glob.glob(os.path.join(REPO, "canary_intelligence",
                                          "*.py")))
    assert len(files) >= 12
    for f in files:
        bad = audit_new_package_imports(f)
        assert bad == [], (f, bad)


def test_audit_new_package_imports_flags_violations(tmp_path):
    p = tmp_path / "kotu.py"
    p.write_text("import requests\nfrom ccxt import binance\n"
                 "import socket\nx = 1\n")
    bad = audit_new_package_imports(str(p))
    assert len(bad) == 3
    assert any("requests" in b for b in bad)
    assert any("ccxt" in b for b in bad)
    assert any("socket" in b for b in bad)


def test_forbidden_import_list_contents():
    """Yasak liste §8.7'deki istemci ailelerini kapsar."""
    need = {"ccxt", "requests", "httpx", "aiohttp", "websocket",
            "websockets", "socket", "urllib3", "binance"}
    assert need.issubset(set(FORBIDDEN_IMPORTS))
