#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""scripts/gate_report.py — Talimat E §5 CI kapısı G7 (rapor/hash).

Aşama exit dosyalarından gate_report.json üretir ve deploy önkoşul
denetimi için doğrulama fonksiyonu sağlar (ci_deploy_gate_design §E):
kapı TAMAM olmadan deploy YOK; raporun commit SHA'sı deploy edilecek
ağaçla eşleşmelidir (yanlış ağaçtan alınan yeşil rapor saldırısı).

Saf fonksiyonlar birim testlidir (tests/test_ci_gate_20261208.py).
"""
import json
import os
import subprocess
import sys

STAGES = [
    ("G0_py_compile", 10),
    ("G1_lint", 11),
    ("G2_import", 12),
    ("G3_targeted_tests", 13),
    ("G4_full_suite", 14),
    ("G5_real_constructors", 15),
    ("G6_security_invariant", 16),
]
# INSUFFICIENT statüsü alabilen aşamalar (araç YOK — talimat E §5:
# flake8 yokluğu INSUFFICIENT; ihlal VARSA yine RED)
INSUFFICIENT_CAPABLE = {"G1_lint"}


def stage_status(exit_code, stage):
    """Exit kodu → PASS/FAIL/INSUFFICIENT (aşama adıyla)."""
    if exit_code == 0:
        return "PASS"
    if stage in INSUFFICIENT_CAPABLE and exit_code == 77:
        return "INSUFFICIENT"
    return "FAIL"


def gate_verdict(stages):
    """Genel kapı kararı: herhangi bir FAIL → RED; INSUFFICIENT varsa
    YELLOW (INSUFFICIENT — 'ready' etiketi YASAK); değilse GREEN."""
    statuses = [s["status"] for s in stages]
    if "FAIL" in statuses:
        return "RED"
    if "INSUFFICIENT" in statuses:
        return "YELLOW_INSUFFICIENT"
    return "GREEN"


def sha_matches(report, commit_sha):
    """Deploy bağlama denetimi: rapor SHA'sı ağaç SHA'sıyla eşleşiyor
    mu (yanlış-ağaç yeşil rapor saldırısı)."""
    return (isinstance(report, dict)
            and report.get("commit_sha") == commit_sha
            and report.get("verdict") == "GREEN")


def build_report(artifacts_dir, repo_root):
    stages = []
    for name, code in STAGES:
        p = os.path.join(artifacts_dir, f"{name}.exit")
        ec = None
        if os.path.exists(p):
            with open(p) as fh:
                ec = int(fh.read().strip() or -1)
        stages.append({"stage": name, "exit_code": ec,
                       "status": stage_status(ec, name) if ec is not None
                       else "FAIL"})
    commit_sha = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo_root,
        capture_output=True, text=True).stdout.strip()
    summary_p = os.path.join(artifacts_dir, "full_suite_summary.txt")
    summary = ""
    if os.path.exists(summary_p):
        with open(summary_p) as fh:
            summary = fh.read().strip()
    report = {
        "authority": "Talimat E §5 — CI kapı zinciri (ci_gate.sh)",
        "verdict": gate_verdict(stages),
        "commit_sha": commit_sha,
        "stages": stages,
        "full_suite_summary": summary,
        "deploy_rule": "kapı GREEN olsa bile deploy AYRICA operatör ELLE "
                       "kararıdır — kapı gerekli koşul, yeterli koşul "
                       "DEĞİLDİR (ci_deploy_gate_design §E)",
    }
    out = os.path.join(artifacts_dir, "gate_report.json")
    with open(out, "w") as fh:
        json.dump(report, fh, ensure_ascii=False, indent=1)
    return report, out


def main():
    repo_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    artifacts = os.path.join(repo_root, "artifacts", "gate")
    report, out = build_report(artifacts, repo_root)
    print(json.dumps({"verdict": report["verdict"],
                      "commit_sha": report["commit_sha"],
                      "stages": [(s["stage"], s["status"])
                                 for s in report["stages"]]},
                     ensure_ascii=False, indent=1))
    print(f"[G7] rapor: {out}")
    return 0 if report["verdict"] != "RED" else 1


if __name__ == "__main__":
    sys.exit(main())
