#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/import_all.py — Talimat E §5 CI kapısı G2 (import testi).

Repo kökündeki her .py modülünü importlib ile yükler. Kırmızı koşullar:
  (1) ImportError / SyntaxError / import anında istisna;
  (2) KİRİLİ ORTAM: BINANCE_KEY / BINANCE_SECRET (veya yaygın anahtar
      değişkenleri) set ise kapı çalışmaz — RED (ci_deploy_gate_design
      §B ağ-anahtar yasası).

Yan etki denetimi: import öncesi/sonra geçici dizin dosya sayısı ve
cwd içeriği karşılaştırılmaz (modüller __pycache__ yazar) — bunun
yerine ağ erişimi yapan modüller import anında istisna üretirse
yakalanır. Anahtar OKUMASI (os.environ) ayrıca yakalanmaz — ortam
temizliği (2) bunu gereksiz kılar.

Kullanım: python3 scripts/import_all.py   (exit 0 = TAMAM)
"""
import importlib
import os
import sys
import traceback

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
KEY_ENV_VARS = ("BINANCE_KEY", "BINANCE_SECRET", "BINANCE_API_KEY",
                "BINANCE_API_SECRET")

# import edilmeyecek dosyalar (betiklerin kendileri / araç dosyaları
# argüman bekler ya da bilinçli olarak sys.exit yapar)
SKIP_PREFIXES = ("scripts/",)
SKIP_NAMES = {"setup.py", "conftest.py"}

# Belgeli muafiyetler (modül DEĞİL — import edilebilirlik sözleşmesi
# dışıdır; her biri 2026-12-08 G2 koşumunda KANITLANDI):
#   test_c3.py, test_fixes.py — VPS dönemi ad-hoc betikleri: /root
#     yoluna hardcoded, import ANINDA çalışır (temp dosya + DB kurar);
#     bu depoda modül olarak tasarlanmadılar (tests/ paketi gerçek
#     test evdir).
#   BOT_KNOWLEDGE_BASE/EVIDENCE/rc/bash_guard.py — kanıt artefaktı
#     (kopya): PreToolUse hook'u, tasarımı gereği hook bağlamı dışında
#     exit(2) yapar; repo KODU değildir.
EXEMPT = {
    "test_c3.py": "VPS ad-hoc betiği (/root hardcoded, import'ta çalışır)",
    "test_fixes.py": "VPS ad-hoc betiği (import'ta çalışır, /root DB bekler)",
    "BOT_KNOWLEDGE_BASE/EVIDENCE/rc/bash_guard.py":
        "kanıt artefaktı — PreToolUse hook kopyası, tasarım gereği exit(2)",
}


def main():
    for var in KEY_ENV_VARS:
        if os.environ.get(var):
            print(f"[G2-RED] kirli ortam: {var} set — anahtar varken "
                  "kapı çalışmaz")
            return 2
    sys.path.insert(0, REPO_ROOT)
    os.chdir(REPO_ROOT)

    failures = []
    imported = 0
    exempted = []
    for dirpath, dirnames, filenames in os.walk(REPO_ROOT):
        dirnames[:] = [d for d in dirnames
                       if d not in (".git", "__pycache__", "artifacts",
                                    "node_modules", ".venv", "venv")]
        for fn in sorted(filenames):
            if not fn.endswith(".py") or fn in SKIP_NAMES:
                continue
            full = os.path.join(dirpath, fn)
            rel = os.path.relpath(full, REPO_ROOT).replace(os.sep, "/")
            if rel.startswith(SKIP_PREFIXES):
                continue
            if rel in EXEMPT:
                exempted.append(rel)
                continue
            mod = rel[:-3].replace(os.sep, ".")
            try:
                importlib.import_module(mod)
                imported += 1
            except SystemExit as exc:            # modül düzeyinde sys.exit
                failures.append((rel, f"SystemExit({exc.code})"))
            except Exception:
                failures.append((rel, traceback.format_exc().splitlines()[-1]))
    print(f"[G2] import edilen modül: {imported}; hata: {len(failures)}; "
          f"belgeli muafiyet: {len(exempted)}")
    for rel in sorted(exempted):
        print(f"[G2-muaf] {rel}: {EXEMPT[rel]}")
    for rel, err in failures:
        print(f"[G2-RED] {rel}: {err}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
