"""tests_intelligence — GÖREV 12 test izolasyonu.

KURALLAR (§8.1/§8.7):
  - Ağ YOK: autouse fixture bir audit-hook takar — socket/subprocess
    olayları İSTİSNA (test sürecinde hiçbir ağ erişimi olamaz).
  - Ortamda API anahtarı YOK (çalıştırma env -i ile; fixture ayrıca
    bilinen anahtar adlarını reddeder).
  - Sabit tohumlar; canlı DB YOK; eski 1512'lik paket ÇALIŞTIRILMAZ.
"""
import sys

import pytest


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    """Test süreci boyunca ağ/alt-süreç olayları engellenir.

    CPython kısıtı: audit hook kaldırılamaz — test süreci zaten tek
    kullanımlık olduğundan bu güvenlidir (üretim sürecine taşınmaz).
    """
    def _hook(event, args):
        if event in ("socket.connect", "socket.create_connection",
                     "socket.getaddrinfo"):
            raise RuntimeError(f"TEST SURECINDE AG YASAK: {event} {args!r}")
        if event == "subprocess.Popen":
            raise RuntimeError("TEST SURECINDE ALT SUREC YASAK")
    sys.addaudithook(_hook)
    # requests/urllib kullanımını da bastır (çift katman)
    monkeypatch.setattr("socket.socket.connect", lambda *a, **k: (
        _ for _ in ()).throw(RuntimeError("socket.connect YASAK")))


@pytest.fixture(autouse=True)
def _no_api_keys(monkeypatch):
    """Ortamda bilinen API anahtarı adları REDDEDİLİR (§8.7)."""
    import os
    for var in list(os.environ):
        if any(tok in var.upper() for tok in
               ("API_KEY", "SECRET", "TOKEN", "PASS")):
            monkeypatch.delenv(var, raising=False)
