#!/usr/bin/env python3
"""install_tf_manifest.py — TF parametre manifesti aktivasyon aracı (P0-C).

KÖK NEDEN (2026-12-10): üçlü TF kapısının REQUIRED modda çalışması için
/var/lib/futures-canary/tf_params_manifest.json kurulmalı; repodaki aday
(canary_research/tf_consensus/tf_params_manifest_proposed_20261210.json)
durum=PROPOSED ve etiketi EDGE_NOT_PROVEN. "Öneri niteliğindeki manifest
otomatik olarak onaylanmış KABUL EDİLMEZ" — aktivasyon AÇIK operatör
onayı ister (grant disipliniyle aynı desen: açık onay dizesi).

AKTİVASYON SÖZLEŞMESİ:
  1. Kaynak manifest KATI doğrulanır (canary_tf_provider.load_tf_params:
     sürüm/durum/beş TF [5m/15m/1h/4h/1d]/lookback/halflife/min_bars —
     bozuksa RED). Sürüm 2 (P0 ULTRA 2026-12-14): eski üç-TF (v1)
     kaynaklar RED edilir — karma kapı yok.
  2. status=PROPOSED → yalnız --approve-proposed + doğru --confirm dizesi
     ile aktive edilir. Onay dizesi kaynak dosyanın sha256'ini içerir:
         AKTIVE <sha256[:12]> OPERATOR <ad>
     (yanlış/etkileşimsiz dize RED — uydurma onay YOK).
  3. Üretime yazım ATOMİKTİR (tmp + os.replace). Yazılan dosya:
       - version: TF_PARAMS_MANIFEST_VERSION (2 — beş TF), status: FROZEN,
         params: kaynakla BİREBİR
       - provenance: kaynak yolu + kaynak sha256 + params kanonik sha256
         + aktivasyon zamanı/kararı + release commit'i (izlenebilirlik)
  4. Kurulum SONRASI doğrulama: yazılan dosya load_tf_params'ten TEKRAR
     yüklenir (hash dahil) ve params raporlanır. Sağlayıcı STARTUP'TA
     bağlanır — aktivasyon sonrası futures-canary.service restart gerekir
     (restart operatör kararı/deploy prosedürüyle).

FAIL-CLOSED (ENTRY tarafı — değişmez):
  - manifest YOK/bozuk/sürüm sapması/hash uyuşmazlığı → TfEvidenceProvider
    KURULAMAZ → REQUIRED TF kapısı tüm yeni ENTRY'leri bloklar
    (canary_runner._build_tf_provider + TF_PROVIDER_NOT_CONFIGURED olayı).
  - Bu araç ÜRETİM dosyasını yalnız geçerli kaynak + açık onayla yazar;
    parametre DEĞİŞTİRMEZ, UYDURMAZ — birebir kopyalar.

Kullanım (VPS):
  python3 deploy/install_tf_manifest.py --source <yol>          # incele
  python3 deploy/install_tf_manifest.py --source <yol> \
      --approve-proposed --confirm "AKTIVE <sha12> OPERATOR <ad>"
"""
import argparse
import hashlib
import json
import os
import sys
import tempfile
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_tf_provider import (TfParamsError, load_tf_params,          # noqa: E402
                                TF_PARAMS_MANIFEST_VERSION)
from release_manifest import expected_commit, git_head        # noqa: E402

DEFAULT_SOURCE = os.path.join(
    "canary_research", "tf_consensus",
    "tf_params_manifest_5tf_proposed_20261214.json")
DEFAULT_OUT = os.environ.get(
    "CANARY_TF_PARAMS_MANIFEST",
    "/var/lib/futures-canary/tf_params_manifest.json")
RELEASE_MANIFEST = os.environ.get(
    "CANARY_RELEASE_MANIFEST",
    "/var/lib/futures-canary/release_manifest.json")


def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def params_sha256(params):
    """Parametre bloğunun KANONİK sha256'i (load_tf_params ile AYNI şekil)."""
    canon = json.dumps(params, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def confirm_string(source_sha, operator):
    return f"AKTIVE {source_sha[:12]} OPERATOR {operator}"


def install(source, out_path, operator=None, approve_proposed=False,
            confirm=None):
    """Aktivasyon → (yazılan manifest | None, rapor dict'i)."""
    report = {"source": source, "out": out_path}
    if not os.path.exists(source):
        report["error"] = f"kaynak manifest YOK: {source}"
        return None, report
    source_sha = file_sha256(source)
    report["source_sha256"] = source_sha
    try:
        with open(source, encoding="utf-8") as f:
            src = json.load(f)
    except (OSError, ValueError) as e:
        report["error"] = f"kaynak okunamadı: {e}"
        return None, report
    # 1 — katı doğrulama (aynı yükleyici üretim de kullanır)
    try:
        params = load_tf_params(source)
    except TfParamsError as e:
        report["error"] = f"kaynak manifest GEÇERSİZ: {e}"
        return None, report
    report["params"] = params
    status = src.get("status")
    report["source_status"] = status
    # 2 — PROPOSED → açık operatör onayı ŞART
    if status == "PROPOSED":
        if not approve_proposed:
            report["error"] = (
                "kaynak PROPOSED — otomatik onay YOK. Operatör açık onayı: "
                "--approve-proposed --confirm "
                f"\"{confirm_string(source_sha, '<operator>')}\"")
            return None, report
        if not operator or not confirm:
            report["error"] = ("--operator ve --confirm ZORUNLU "
                               "(PROPOSED aktivasyonu)")
            return None, report
        expected_confirm = confirm_string(source_sha, operator)
        if confirm.strip() != expected_confirm:
            report["error"] = (f"onay dizesi yanlış. Beklenen: "
                               f"\"{expected_confirm}\"")
            return None, report
        report["approved_by"] = operator
    elif status != "FROZEN":
        report["error"] = f"bilinmeyen durum: {status!r}"
        return None, report
    # 3 — üretim manifesti (params BİREBİR; provenance zenginleştirilmiş)
    rel_commit, _ = expected_commit(RELEASE_MANIFEST)
    prov = dict(src.get("provenance") or {})
    prov.update({
        "activation": {
            "source_path": os.path.abspath(source),
            "source_sha256": source_sha,
            "params_sha256": params_sha256(params),
            "original_status": status,
            "activated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                              time.gmtime()),
            "activated_by": operator or "unattended-frozen-source",
            "release_commit_at_activation": rel_commit or git_head(
                os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            "note": "P0-C aktivasyonu: params kaynakla BİREBİR; hash "
                    "load_tf_params tarafından her kurulumda doğrulanır",
        }
    })
    out = {"version": TF_PARAMS_MANIFEST_VERSION, "status": "FROZEN",
           "params": params, "provenance": prov}
    d = os.path.dirname(os.path.abspath(out_path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".tf_manifest.", suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(out, f, indent=1, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, out_path)
    except OSError as e:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        report["error"] = f"yazım hatası: {e}"
        return None, report
    # 4 — kurulum sonrası doğrulama (hash dahil TEKRAR yükle)
    try:
        reloaded = load_tf_params(out_path)
    except TfParamsError as e:
        report["error"] = f"KURULUM DOĞRULAMASI BAŞARISIZ: {e}"
        return None, report
    if reloaded != params:
        report["error"] = "kurulum doğrulaması: params uyuşmazlığı"
        return None, report
    report["installed"] = out_path
    report["verify"] = "OK — load_tf_params geçti (hash dahil)"
    report["restart_required"] = (
        "TfEvidenceProvider startup'ta bağlanır — futures-canary.service "
        "restart'ı deploy prosedürüyle (deploy_canary_release.py) yapılır")
    return out, report


def main():
    ap = argparse.ArgumentParser(
        description="TF parametre manifesti aktivasyonu (P0-C)")
    ap.add_argument("--source", default=DEFAULT_SOURCE,
                    help=f"kaynak manifest (varsayılan: {DEFAULT_SOURCE})")
    ap.add_argument("--out", default=DEFAULT_OUT,
                    help=f"üretim yolu (varsayılan: {DEFAULT_OUT})")
    ap.add_argument("--approve-proposed", action="store_true",
                    help="PROPOSED kaynağı açık operatör onayıyla aktive et")
    ap.add_argument("--operator", default=None,
                    help="onay veren operatör etiketi (audit)")
    ap.add_argument("--confirm", default=None,
                    help="onay dizesi: AKTIVE <sha12> OPERATOR <ad>")
    args = ap.parse_args()
    obj, report = install(args.source, args.out,
                          operator=args.operator,
                          approve_proposed=args.approve_proposed,
                          confirm=args.confirm)
    print(json.dumps(report, indent=1, ensure_ascii=False, default=str))
    if obj is None:
        return 2
    print("RESULT: OK — TF manifesti kuruldu ve doğrulandı")
    return 0


if __name__ == "__main__":
    sys.exit(main())
