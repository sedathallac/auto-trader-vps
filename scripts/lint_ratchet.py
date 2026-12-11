#!/usr/bin/env python3
"""CANARY flake8 RATCHET kapısı (2026-12-11).

Sorun: G1 flake8 taraması 670 legacy ihlalle kalıcı kırmızı; toplam sayım
tek başına baseline değildir — yeni ihlal, eski ihlalin gölgesinde kalır.

Bu araç ihlalleri (dosya, flake8-kodu) ANAHTAR bazında sayar ve
scripts/lint_baseline.json'a bağlar. Kurallar (talimat 2026-12-11 §2):

  1. YENİ anahtar ya da sayı ARTIŞI            → FAIL (regresyon).
  2. Baseline sayısından AZalma                 → FAIL; baseline küçültülmeli
     (--update çalıştır, commit et) — silinen borç geri gelemez.
  3. Sayılar birebir eşitse                     → PASS.
  4. flake8 / eklenti sürümü baseline'la farklı → FAIL (suruçman sürüm
     sapması üretemez; CI flake8== pinler).

Dosya taşıma / silme / kod değişimi: eski anahtar "azalma", yeni anahtar
"yeni ihlal" olarak FAIL üretir — bilinçli. Taşıma meşruysa `--update`
baseline'ı yeniden yazar; diff'te eklenen her anahtar satırı incelemeye
görünür. Toplam sayıya bakarak PASS ÜRETİLMEZ.

Kullanım:
    python3 scripts/lint_ratchet.py --check    # CI kapısı (exit 0/1)
    python3 scripts/lint_ratchet.py --update   # baseline'ı yeniden yaz
    python3 scripts/lint_ratchet.py --report   # yalnız sayım dökümü

Ağ yok, yalnız stdlib + flake8. G1 ile AYNI yapılandırma kullanılır
(max-line-length=100, aynı yol listesi — ci_gate.sh G1 ile senkron).
"""
import argparse
import json
import os
import subprocess
import sys
from collections import Counter

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASELINE = os.path.join(REPO, "scripts", "lint_baseline.json")
SCHEMA = 1

# ci_gate.sh G1 ile birebir aynı hedef kümesi — ikisi senkron kalmalı.
MAX_LINE_LENGTH = 100
TARGETS = [
    "canary_live.py", "canary_brain.py", "canary_brain_runner.py",
    "canary_risk.py", "canary_exchange.py", "canary_entry_auth.py",
    "brain_replay.py", "canary_research/", "tests/", "scripts/",
]


def _tool_versions():
    """flake8 ve kilitli eklenti sürümlerini 'modül:sürüm' sözlüğü olarak döndür."""
    out = subprocess.run(
        [sys.executable, "-m", "flake8", "--version"],
        capture_output=True, text=True, check=True,
    ).stdout
    # "7.5.0 (mccabe: 0.7.0, pycodestyle: 2.15.0, pyflakes: 4.1.0) CPython ..."
    ver = out.split()[0]
    plugins = {}
    inside = out.split("(", 1)[1].split(")", 1)[0] if "(" in out else ""
    for part in inside.split(", "):
        if ":" in part:
            name, v = part.split(": ", 1)
            plugins[name] = v
    return {"flake8": ver, **plugins}


def run_flake8():
    """G1 hedef kümesinde flake8 koş; (dosya, kod) → adet sayaç döndür."""
    cmd = ([sys.executable, "-m", "flake8",
            f"--max-line-length={MAX_LINE_LENGTH}",
            "--format=default", "--jobs=1"] + TARGETS)
    proc = subprocess.run(cmd, capture_output=True, text=True, cwd=REPO)
    counts = Counter()
    for line in proc.stdout.splitlines():
        # format: path:line:col: CODE message
        parts = line.split(":", 3)
        if len(parts) >= 4:
            path = os.path.relpath(parts[0], REPO) if os.path.isabs(parts[0]) else parts[0]
            code = parts[3].strip().split(" ", 1)[0]
            if code:
                counts[f"{path}::{code}"] += 1
    return counts


def build_baseline(counts, versions):
    return {
        "schema": SCHEMA,
        "comment": "flake8 ratchet baseline — dosya::kod -> adet. "
                   "Yeniden üretme: python3 scripts/lint_ratchet.py --update",
        "tool_versions": versions,
        "config": {"max_line_length": MAX_LINE_LENGTH, "targets": TARGETS},
        "counts": dict(sorted(counts.items())),
    }


def compare(current, baseline):
    """( hatalar, eksiklikler ) — anahtar bazlı mutabakat.

    hata   : yeni anahtar veya baseline'ı aşan sayı (regresyon).
    eksiklik: baseline sayısı güncelden büyük (baseline küçültülmeli).
    """
    base = baseline["counts"]
    errors, shrinks = [], []
    for key, n in sorted(current.items()):
        b = base.get(key, 0)
        if n > b:
            errors.append((key, b, n))
    for key, b in sorted(base.items()):
        n = current.get(key, 0)
        if b > n:
            shrinks.append((key, b, n))
    return errors, shrinks


def main():
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    mode = ap.add_mutually_exclusive_group(required=True)
    mode.add_argument("--check", action="store_true", help="baseline'a karşı denetle (CI)")
    mode.add_argument("--update", action="store_true", help="baseline'ı güncel sayımla yeniden yaz")
    mode.add_argument("--report", action="store_true", help="yalnız sayım dökümü")
    args = ap.parse_args()

    versions = _tool_versions()
    current = run_flake8()
    total = sum(current.values())

    if args.report:
        print(f"[ratchet] sürüm: {versions}")
        print(f"[ratchet] toplam ihlal: {total}, anahtar: {len(current)}")
        for key, n in sorted(current.items()):
            print(f"  {n:4d}  {key}")
        return 0

    if args.update:
        old = {}
        if os.path.exists(BASELINE):
            with open(BASELINE) as f:
                old = json.load(f)["counts"]
        baseline = build_baseline(current, versions)
        with open(BASELINE, "w") as f:
            json.dump(baseline, f, indent=1, ensure_ascii=False, sort_keys=False)
            f.write("\n")
        new_keys = sorted(set(current) - set(old))
        grown = [(k, old[k], current[k]) for k in current
                 if k in old and current[k] > old[k]]
        shrunk = [(k, old[k], current[k]) for k in current
                  if k in old and current[k] < old[k]]
        print(f"[ratchet] baseline yazıldı: {total} ihlal / {len(current)} anahtar"
              f" (önceki {sum(old.values())} → {total})")
        for k in new_keys:
            print(f"[ratchet]  YENİ ANAHTAR  +{current[k]:4d}  {k}")
        for k, b, n in grown:
            print(f"[ratchet]  ARTIŞ         +{n - b:4d}  {k} ({b}→{n})")
        for k, b, n in shrunk:
            print(f"[ratchet]  azalma        -{b - n:4d}  {k} ({b}→{n})")
        if new_keys or grown:
            print("[ratchet] UYARI: baseline'a yeni borç eklendi — diff'i inceleyin.")
        return 0

    # --check
    if not os.path.exists(BASELINE):
        print("[ratchet] FAIL: baseline yok (scripts/lint_baseline.json) — "
              "önce --update ile üretin ve commit edin")
        return 1
    with open(BASELINE) as f:
        baseline = json.load(f)
    if baseline.get("schema") != SCHEMA:
        print(f"[ratchet] FAIL: baseline şema sürümü {baseline.get('schema')} "
              f"≠ beklenen {SCHEMA}")
        return 1
    bv, cv = baseline.get("tool_versions", {}), versions
    if bv != cv:
        print("[ratchet] FAIL: araç sürümü sapması")
        for k in sorted(set(bv) | set(cv)):
            if bv.get(k) != cv.get(k):
                print(f"  {k}: baseline={bv.get(k)}  şu an={cv.get(k)}")
        print("  CI flake8== pinler; yerelde aynı sürümü kullanın ya da "
              "baseline'ı bilinçli güncelleyin.")
        return 1

    errors, shrinks = compare(current, baseline)
    btot = sum(baseline["counts"].values())
    if errors:
        print(f"[ratchet] FAIL: {len(errors)} anahtarda YENİ/ARTAN ihlal "
              f"(toplam {btot}→{total}):")
        for key, b, n in errors:
            print(f"  +{n - b:4d}  {key}  (baseline {b}, şu an {n})")
        print("[ratchet] Yeni ihlal kabul edilmez; kodu düzeltin.")
        return 1
    if shrinks:
        print("[ratchet] FAIL: baseline güncel borçtan BÜYÜK — küçültülmeli "
              "(silinen borç geri gelmez):")
        for key, b, n in shrinks:
            print(f"  -{b - n:4d}  {key}  (baseline {b}, şu an {n})")
        print("[ratchet] Çözüm: python3 scripts/lint_ratchet.py --update "
              "ve commit.")
        return 1
    print(f"[ratchet] PASS: {total} ihlal / {len(current)} anahtar — "
          f"baseline ile birebir aynı ({btot}). Yeni borç YOK.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
