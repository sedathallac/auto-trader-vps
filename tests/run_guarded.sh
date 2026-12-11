#!/usr/bin/env bash
# E14 guard'lı test koşucusu — KALICI, Git yönetimli sürüm (2026-12-11).
#
# Kullanım:
#   bash tests/run_guarded.sh <pytest-dosya-ya-da-args...>
#   örn. bash tests/run_guarded.sh tests/test_entry_auth_5_5_20261204.py -q
#
# İki katman (Aşama 5.5 sözleşmesi; menşe için tests/guard/sitecustomize.py
# başlığına bakın):
#   0) bash ön kontrol — ortamda Binance anahtarı VARSA exit 99 (koşu
#      başlamaz; guard'a gerek kalmadan reddet).
#   1) env -i beyaz liste — yalnız PATH/HOME/LANG/TMPDIR/PYTHONPATH taşınır;
#      PYTHONPATH'e tests/guard eklenir → sitecustomize yüklenir (anahtar
#      temizliği + /opt/futures-canary + dış ağ audit-hook'ları; işaret
#      alt sürece miras kalır).
#
# Çıkış kodları: pytest'in kodu; anahtar ihlalinde 99.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
GUARD_DIR="$REPO_ROOT/tests/guard"

# ---- 0) anahtar ön kontrolü (değerler ASLA basılmaz) ----------------------
for k in BINANCE_KEY BINANCE_SECRET BINANCE_API_KEY BINANCE_API_SECRET; do
    if [ -n "${!k:-}" ]; then
        echo "E14 GUARD: ortamda $k VAR — guard'lı koşu REDDİLDİ (exit 99)" >&2
        exit 99
    fi
done

if [ $# -eq 0 ]; then
    echo "kullanım: bash tests/run_guarded.sh <pytest-dosya-ya-da-args...>" >&2
    exit 3
fi

PYTHON="${CANARY_GUARD_PYTHON:-python3}"

# ---- 1) izole ortam + guard yüklemesi -------------------------------------
exec env -i \
    PATH="$PATH" \
    HOME="${HOME:-/tmp}" \
    LANG="${LANG:-C.UTF-8}" \
    TMPDIR="${TMPDIR:-/tmp}" \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONPATH="$GUARD_DIR" \
    "$PYTHON" -m pytest "$@"
