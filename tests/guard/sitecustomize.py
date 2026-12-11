"""E14 test guard'ı — KALICI, Git yönetimli sürüm (2026-12-11).

MENŞE (dürüst kayıt): Aşama 5.5'in ÖNCEKİN /tmp/canary-stage55 guard
betikleri hiçbir commit'e girmemişti ve /tmp ömrüyle kayboldu. Bu dosya,
repoda commit'lenmiş TEK güvenilir kaynaktan — STAGE_5_5_
ENTRY_AUTHORIZATION_REPORT.md §FAZ 0/§20-E14 sözleşmesi ve 6760a69 commit
mesajından — yeniden türetildi ve tests/test_entry_auth_5_5_20261204.py
TestGuardInfrastructure matrisiyle (alt süreç kalıtımı dahil) doğrulanır.
Bundan böyle bu dosya kanonik E14 guard'ıdır; /tmp kopyalarına güvenilemez.

Sözleşme (belgelenmiş orijinalle birebir):
  1) sys._canary55_test_guard = True — alt süreçler PYTHONPATH üzerinden
     sitecustomize'i yeniden yükleyerek işareti MİRAS ALIR.
  2) RuntimeError: /opt/futures-canary yollarına open / os.open /
     sqlite3.connect (OKUMA DAHİL engelli).
  3) RuntimeError: socket.connect dış ağ adreslerine (loopback serbest —
     testlerin sahte sunucuları çalışır).
  4) BINANCE_KEY / BINANCE_SECRET / BINANCE_API_KEY / BINANCE_API_SECRET
     ortamdan temizlenir.

Yalnızca test koşusu içindir; üretim/VPS koduna dokunmaz.
"""
import os
import sys

sys._canary55_test_guard = True

for _k in ("BINANCE_KEY", "BINANCE_SECRET",
           "BINANCE_API_KEY", "BINANCE_API_SECRET"):
    os.environ.pop(_k, None)

_LOOPBACK = {"127.0.0.1", "::1", "localhost", ""}
_BLOCKED_PREFIX = "/opt/futures-canary"


def _canary55_guard_hook(event, args):
    # 1) /opt/futures-canary yolları — dosya ve SQLite erişimi (okuma dahil)
    if event in ("open", "os.open", "sqlite3.connect"):
        if not args:
            return
        path = args[0]
        if isinstance(path, os.PathLike):
            try:
                path = os.fspath(path)
            except TypeError:
                return
        if isinstance(path, bytes):
            path = path.decode("utf-8", "replace")
        if isinstance(path, str) and path.startswith(_BLOCKED_PREFIX):
            raise RuntimeError(
                f"E14 GUARD: {event} -> {_BLOCKED_PREFIX} engelli")
        return
    # 2) dış ağ — socket.connect (loopback serbest; testlerin sahte
    #    sunucuları çalışmaya devam eder)
    if event == "socket.connect":
        if len(args) < 2:
            return
        addr = args[1]
        if isinstance(addr, tuple) and addr:
            host = str(addr[0])
            if host not in _LOOPBACK and not host.startswith("127."):
                raise RuntimeError(
                    f"E14 GUARD: dış ağ bağlantısı engelli: {addr!r}")


sys.addaudithook(_canary55_guard_hook)
