#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/gate_scan.py — Talimat E §5 CI kapısı G6 (güvenlik/invariant
taraması). Saf fonksiyonlar — birim testlidir (tests/test_ci_gate_
20261208.py).

Katman 1 (__new__ taraması): test dosyalarında korunan üretim sınıfları
için `__new__` bypass'ı aranır (ci_deploy_gate_design §D). İki alt
katman: (a) metin taraması — allowlist dışı `__new__` eşleşmesi;
(b) AST taraması — `__new__` sonucunun korunan sınıf tipine atanması.

Katman 2 (secret taraması): izlenen dosyalarda Binance API anahtarı
kalıpları (64 hex'lik literal + anahtar bağlamı) aranır; .env dosyası
izlenmişse RED.
"""
import ast
import os
import re

PROTECTED_CLASSES = ("LiveCanary", "RiskManager", "EntryAuthStore",
                     "BinanceFuturesClient")
# fixture amaçlı, üretim sınıfı OLMAYAN bilinen örnek (tasarım §D)
ALLOWLIST = ("tests/test_blok32_quality_entry.py",)
HEX64 = re.compile(r"['\"][0-9a-fA-F]{64}['\"]")
KEY_CONTEXT = re.compile(r"key|secret|api", re.IGNORECASE)


def scan_new_bypass(tests_dir):
    """(a) metin + (b) AST taraması. Dönen: ihlal listesi
    [(dosya, satır, ayrıntı)] — (dosya, satır) bazında tekilleştirilmiş
    (ayın örneğin iki katman tarafından çift raporlanması önlenir)."""
    seen = {}
    violations = []

    def _add(rel, line, detail):
        if (rel, line) not in seen:
            seen[(rel, line)] = True
            violations.append((rel, line, detail))
    for dirpath, dirnames, filenames in os.walk(tests_dir):
        dirnames[:] = [d for d in dirnames if d != "__pycache__"]
        for fn in sorted(filenames):
            if not fn.endswith(".py"):
                continue
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, os.path.dirname(tests_dir))
            rel = rel.replace(os.sep, "/")
            if rel in ALLOWLIST:
                continue
            with open(full, encoding="utf-8") as fh:
                src = fh.read()
            # (a) metin: korunan sınıf + __new__ aynı dosyada VE
            #     atama kalıbı
            for m in re.finditer(
                    r"(\w+)\.__new__\s*\(\s*(\w+)\s*\)", src):
                target, cls = m.group(1), m.group(2)
                if target in PROTECTED_CLASSES or cls in PROTECTED_CLASSES:
                    line = src[:m.start()].count("\n") + 1
                    _add(rel, line, f"__new__ bypass: {m.group(0)}")
            # (b) AST: __new__ çağrısının sonucu korunan tipe atanıyor mu
            try:
                tree = ast.parse(src)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if (isinstance(node, ast.Assign)
                        and isinstance(node.value, ast.Call)
                        and isinstance(node.value.func, ast.Attribute)
                        and node.value.func.attr == "__new__"):
                    for t in node.targets:
                        names = set()
                        if isinstance(t, ast.Name):
                            names = {t.id}
                        elif isinstance(t, ast.Tuple):
                            names = {e.id for e in t.elts
                                     if isinstance(e, ast.Name)}
                        # atanan ad korunan sınıf adıyla ÇAKIŞIYORSA
                        # (tip karıştırma) veya çağrılan sınıf korumalıysa
                        called = node.value.func.value
                        called_name = (called.id if isinstance(
                            called, ast.Name) else "")
                        if names & set(PROTECTED_CLASSES) or \
                                called_name in PROTECTED_CLASSES:
                            _add(rel, node.lineno,
                                 "AST: __new__ sonucu korunan sınıf adına "
                                 "atanıyor")
    return violations


def scan_secrets(repo_root, tracked_files):
    """İzlenen dosyalarda anahtar kalıbı + .env izlenme denetimi."""
    violations = []
    for rel in tracked_files:
        if rel.endswith(".env") or os.path.basename(rel).startswith(".env"):
            violations.append((rel, 0, ".env dosyası izleniyor"))
            continue
        full = os.path.join(repo_root, rel)
        if not rel.endswith((".py", ".sh", ".json", ".md", ".yml", ".yaml")):
            continue
        try:
            with open(full, encoding="utf-8", errors="replace") as fh:
                for i, line in enumerate(fh, 1):
                    if HEX64.search(line) and KEY_CONTEXT.search(line):
                        violations.append(
                            (rel, i, "64-hex anahtar kalıbı + anahtar "
                                     "bağlamı"))
        except OSError:
            continue
    return violations


def main():
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    tests_dir = os.path.join(repo_root, "tests")
    new_viol = scan_new_bypass(tests_dir)
    # izlenen dosya listesi (git ls-files; git yoksa boş — kapı üst
    # betiği doldurur)
    tracked = []
    list_file = os.path.join(repo_root, "artifacts", "gate",
                             "tracked_files.txt")
    if os.path.exists(list_file):
        with open(list_file, encoding="utf-8") as fh:
            tracked = [ln.strip() for ln in fh if ln.strip()]
    sec_viol = scan_secrets(repo_root, tracked)
    print(f"[G6] __new__ ihlali: {len(new_viol)}; secret ihlali: "
          f"{len(sec_viol)}")
    for rel, line, detail in new_viol + sec_viol:
        print(f"[G6-RED] {rel}:{line} {detail}")
    return 1 if (new_viol or sec_viol) else 0


if __name__ == "__main__":
    raise SystemExit(main())
