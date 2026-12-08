#!/usr/bin/env bash
# Talimat E §5 — CANARY CI KAPI ZİNCİRİ (ci_deploy_gate_design_20261207
# tasarımının UYGULAMASI; talimat E §5 operatör uygulama onayıdır).
#
# Sıralı aşamalar (talimat E §5 sırası):
#   G0 py_compile → G1 lint → G2 import → G3 hedefli testler →
#   G4 TAM paket → G5 gerçek constructor → G6 güvenlik/invariant →
#   G7 rapor/hash
#
# Fail-closed: aşama atlanamaz; "uyarıyla geç" YOK. G1'in ARAÇ YOK
# durumu exit 77 → INSUFFICIENT (talimat E §5: "flake8 yokluğu
# INSUFFICIENT"; zincir durmaz, raporda sarı taşınır).
# Ağ YASAK; gerçek anahtar YASAK (BINANCE_KEY/BINANCE_SECRET set ise
# RED). main/VPS'e BAĞLANMAZ — yalnız bu worktree.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PY="/usr/bin/python3"           # numpy + pytest user-site (venv'te numpy yok)
ART="$REPO_ROOT/artifacts/gate"
mkdir -p "$ART"
cd "$REPO_ROOT"

# ---- kirli ortam denetimi (tasarım §B) -------------------------------------
for var in BINANCE_KEY BINANCE_SECRET BINANCE_API_KEY BINANCE_API_SECRET; do
    if [ -n "${!var:-}" ]; then
        echo "[GATE-RED] kirli ortam: $var set — anahtar varken kapı çalışmaz"
        exit 9
    fi
done

run_stage() {  # $1=aşama adı  $2..=komut
    local name="$1"; shift
    local log="$ART/$name.log"
    local ec=0
    "$@" > "$log" 2>&1 || ec=$?
    echo "$ec" > "$ART/$name.exit"
    tail -n 3 "$log" | sed "s/^/[$name] /"
    return 0   # exit kodu DOSYADA taşınır; zincir set -e ile DURMAZ
}

echo "[gate] commit: $(git rev-parse HEAD)"

# ---- G0 py_compile: tüm .py söz-dizimi --------------------------------------
PY_FILES=$(find . -name "*.py" -not -path "./.git/*" \
    -not -path "*/__pycache__/*" -not -path "./artifacts/*")
run_stage G0_py_compile $PY -m py_compile $PY_FILES

# ---- G1 lint: flake8 (araç yoksa INSUFFICIENT=77) ---------------------------
if $PY -m flake8 --version > /dev/null 2>&1; then
    run_stage G1_lint $PY -m flake8 --max-line-length=100 \
        canary_live.py canary_brain.py canary_brain_runner.py \
        canary_risk.py canary_exchange.py canary_entry_auth.py \
        brain_replay.py canary_research/ tests/ scripts/
    # ihlal VARSA exit ≠ 0 → FAIL (raporlamada işlenir)
else
    echo 77 > "$ART/G1_lint.exit"
    echo "[G1_lint] INSUFFICIENT: flake8 bu ortamda kurulu DEĞİL " \
         "(talimat E §5: araç yokluğu INSUFFICIENT; ihlal taraması YAPILAMADI)"
    echo "flake8 kurulu değil — lint kanıtı ÜRETİLEMEDİ (INSUFFICIENT)" \
        > "$ART/G1_lint.log"
fi

# ---- G2 import testi (anahtar korumalı) -------------------------------------
run_stage G2_import $PY scripts/import_all.py

# ---- G3 hedefli testler (hazırlık-kritik seçim) -----------------------------
run_stage G3_targeted_tests $PY -m pytest -q --tb=short -p no:cacheprovider \
    tests/test_real_constructors_ci_20261208.py \
    tests/test_live_chain_gap_20261207.py \
    tests/test_ess_sensitivity_20261207.py \
    tests/test_power_assumptions_20261207.py \
    tests/test_mme_daily_units_20261208.py \
    tests/test_ci_gate_20261208.py \
    tests/test_c4_execution_audit_20261207.py \
    tests/test_entry_auth_5_5_20261204.py \
    tests/test_stop_integrity_5_4_20261204.py

# ---- G4 TAM paket ------------------------------------------------------------
run_stage G4_full_suite $PY -m pytest tests/ tests_intelligence/ \
    -q --tb=line -p no:cacheprovider
tail -n 1 "$ART/G4_full_suite.log" > "$ART/full_suite_summary.txt" || true

# ---- G5 gerçek constructor (G3 içinde de var — AYRI koşum: bağımsız kanıt) --
run_stage G5_real_constructors $PY -m pytest -q --tb=short \
    -p no:cacheprovider tests/test_real_constructors_ci_20261208.py

# ---- G6 güvenlik/invariant (__new__ + secret taraması) -----------------------
git ls-files > "$ART/tracked_files.txt"
run_stage G6_security_invariant $PY scripts/gate_scan.py

# ---- G7 rapor/hash ------------------------------------------------------------
run_stage G7_report $PY scripts/gate_report.py

# ---- sonuç --------------------------------------------------------------------
$PY - <<'PYEOF'
import json, sys
with open("artifacts/gate/gate_report.json") as f:
    r = json.load(f)
print(f"[gate] KARAR: {r['verdict']}")
for s in r["stages"]:
    print(f"[gate]   {s['stage']:26s} {s['status']}")
sys.exit(0 if r["verdict"] in ("GREEN", "YELLOW_INSUFFICIENT") else 1)
PYEOF
