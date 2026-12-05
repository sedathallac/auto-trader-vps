"""production_adapter.py — sandbox'lı üretim modülü yükleyici.

GÖREV 12 §7.4/§1.5: üretim modülleri (canary_brain, canary_brain_runner,
canary_risk, brain_replay, brain_shadow, ...) YALNIZ bu adaptör
arkasında, temizlenmiş ortamda yüklenir. Üretim koduna kanca/hook
UYGULANMAZ; kod değişmez.

Sandbox (sys.addaudithook):
  - socket.connect / socket.create_connection → İSTİSNA (ağ YOK)
  - subprocess.Popen → İSTİSNA
  - sqlite3.connect → yalnız izinli (sandbox) yollar; canlı DB yolu ve
    /opt/futures-canary altı YASAK
  - open (yazma modları) → yalnız izinli yazma dizinleri (work_dir,
    tmp); canlı yollar YASAK
  - import olayları serbest (üretim modül zinciri gerekli)

NOT: audit hook PROCESS-GENELDİR — bu adaptör connect() ile takılır,
disconnect() ile kaldırılır; tek iş parçacıklı kullanım varsayılır
(§1.8). Ağ zaten kapalıdır; hook, yanlışlıkla eklenmiş herhangi bir
istemciyi sessiz bırakmaz (fail-closed).
"""
from __future__ import annotations

import os
import sys

FORBIDDEN_LIVE_PREFIXES = (
    "/opt/futures-canary",
    "/opt/futures-canary-finalize-20261203",
    "/opt/futures-canary-recovery-20261203",
    "/opt/gridc0",
)

# yasak import adları (§8.7: yeni paketin doğrudan importları)
FORBIDDEN_IMPORTS = (
    "ccxt", "requests", "httpx", "aiohttp", "websocket", "websockets",
    "socket", "urllib3", "binance",
)


class SandboxViolation(RuntimeError):
    """Sandbox kuralı ihlali — ağ/canlı-yol erişimi engellendi."""


class ProductionSandbox:
    """Audit-hook tabanlı izolasyon (connect/disconnect ile takılır)."""

    def __init__(self, *, repo_dir: str, allowed_write_dirs=(),
                 allowed_db_paths=(), allow_sockets: bool = False):
        self.repo_dir = os.path.abspath(repo_dir)
        self.allowed_write_dirs = [os.path.abspath(d)
                                   for d in allowed_write_dirs]
        self.allowed_db_paths = {os.path.abspath(p)
                                 for p in allowed_db_paths}
        self.allow_sockets = bool(allow_sockets)
        self.violations = []
        self._hook = None
        self._active = False

    # ---- kural motoru -------------------------------------------------------
    def _check_event(self, event, args):
        if not self._active:
            return                  # disconnect: kurallar pasif (bkz. docstring)
        if event == "socket.connect" or event == "socket.create_connection" \
                or event == "socket.getaddrinfo":
            if not self.allow_sockets:
                self.violations.append((event, str(args)[:200]))
                raise SandboxViolation(
                    f"AĞ ENGELLENDİ: {event} {args!r}")
        elif event == "subprocess.Popen":
            self.violations.append((event, str(args)[:200]))
            raise SandboxViolation(f"ALT SUREC ENGELLENDI: {args!r}")
        elif event == "sqlite3.connect":
            db = args[0] if args else ""
            db_str = str(db)
            if db_str.startswith("file:"):
                db_str = db_str[5:].split("?")[0]
            ap = os.path.abspath(db_str)
            # izinli DB veya salt-okunur mod erişimi kontrolü:
            # mode=ro bağlantılar YALNIZ izinli yollarda
            allowed = (ap in self.allowed_db_paths
                       or ap.startswith(tuple(self.allowed_write_dirs)))
            if not allowed or any(ap.startswith(p)
                                  for p in FORBIDDEN_LIVE_PREFIXES):
                self.violations.append((event, db_str[:200]))
                raise SandboxViolation(
                    f"DB YOLU ENGELLENDI (canlı yollar veya izinsiz yol): "
                    f"{db_str}")
        elif event == "open":
            path, mode = args[0], args[1]
            p_str = str(path)
            if any(p_str.startswith(pref) for pref in
                   FORBIDDEN_LIVE_PREFIXES):
                self.violations.append((event, p_str[:200]))
                raise SandboxViolation(
                    f"CANLI YOL ENGELLENDI (okuma dahil): {p_str}")
            writes = {"w", "a", "x", "+"}
            if any(ch in str(mode or "") for ch in writes):
                ap = os.path.abspath(p_str)
                if not ap.startswith(tuple(self.allowed_write_dirs)):
                    self.violations.append((event, ap[:200]))
                    raise SandboxViolation(
                        f"YAZMA ENGELLENDI (izinli dizin disi): {ap}")

    def connect(self):
        if self._active:
            return self
        self._hook = lambda event, args: self._check_event(event, args)
        sys.addaudithook(self._hook)
        self._active = True
        return self

    def disconnect(self):
        """Hook kaldırılamaz (CPython kısıtı) — bu nedenle disconnect,
        kural motorunu pasifleştirir (aktif bayrak). Tek iş parçacıklı
        kullanımda eşdeğer güvenlik sağlar; kısıt raporda beyan edilir."""
        self._active = False

    def is_active(self) -> bool:
        return self._active


def load_production_module(module_name: str, *, repo_dir: str,
                           sandbox: ProductionSandbox) -> object:
    """Üretim modülünü repo dizininden sandbox altında yükler.

    import zinciri (transitif) da audit-hook kapsamındadır: import
    sırasında dosya yazma/soket olursa SandboxViolation → PARITY_ADAPTER
    değildir, PARITY_BLOCKED değerlendirilir.
    """
    if not sandbox.is_active():
        raise RuntimeError("load_production_module: sandbox aktif değil")
    if repo_dir not in sys.path:
        sys.path.insert(0, repo_dir)
    import importlib
    mod = importlib.import_module(module_name)
    return mod


def audit_new_package_imports(source_file: str) -> list:
    """§8.7 AST kontrolü: yeni paketin doğrudan import'ları yasak
    istemciler içermemeli. Dönüş: ihlal listesi (boş = temiz)."""
    import ast
    with open(source_file, "r", encoding="utf-8") as f:
        tree = ast.parse(f.read())
    bad = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for a in node.names:
                root = a.name.split(".")[0]
                if root in FORBIDDEN_IMPORTS:
                    bad.append(f"import {a.name} ({node.lineno})")
        elif isinstance(node, ast.ImportFrom):
            if node.module:
                root = node.module.split(".")[0]
                if root in FORBIDDEN_IMPORTS:
                    bad.append(f"from {node.module} import ... ({node.lineno})")
    return bad
