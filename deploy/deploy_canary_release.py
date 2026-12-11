#!/usr/bin/env python3
"""deploy_canary_release.py — CANARY release deploy prosedürü (VPS, P0-A).

KÖK NEDEN (2026-12-10): eski deploy akışı release commit'ini VPS'e taşıyor
ama monitörün beklediği commit'i (kaynak koddaki sabit / baseline.json)
GÜNCELLEMİYORDU → monitör geçerli release'i "beklenmeyen" bulup 15 dk'da
bir ENTRY_PAUSED + entry-auth revoke tetikliyordu.

BU PROSEDÜR (her deploy'da OTOMATİK ve ATOMİK):
  1. Preflight  : hedef commit 40-hex; çalışma ağacı temiz; hedef mevcut
                  HEAD'in İLERİSİNDE (yalnız fast-forward — force YOK).
  2. Monitör    : futures-canary-monitor.timer DURDURULUR (deploy penceresinde
                  geçici HEAD/manifest uyuşmazlığı re-pause ÜRETMEZ).
  3. Merge      : git fetch + merge --ff-only <hedef>.
  4. Manifest   : release manifesti ATOMİK yazılır (os.replace) — onaylı
                  release commit'i tek sürüm kaynağı olur.
  5. Restart    : futures-canary.service restart (kod değiştiyse).
  6. Grant      : YALNIZ --renew-grant bayrağıyla — canary-grant-renew
                  servisi anında tetiklenir (grant yeni süreç örneğine
                  bağlanır). Operatör talimatı v2 §4: grant üretme/
                  yenileme AYRI operatör onayı ister → varsayılan KAPALI;
                  bayraksız çalıştırmada yalnız operatör notu basılır.
  7. Doğrulama  : monitor --check-only ÇALIŞTIRILIR; RELEASE ile ilgili
                  bir CRITICAL varsa timer yeniden başlatılmaz ve rapor
                  RED döner (yalnız monitör-öz heartbeat/unresolved CRIT
                  deploy penceresi artefaktıdır — kendini iyileştirir).
  8. Timer      : monitor timer yeniden başlatılır.

GÜVENLİK SINIRLARI (değişmez):
  - Pozisyon kapatma / emir iptali / yeni emir YOK (bot kendi reconcile
    ve koruma akışıyla yönetir).
  - Secret/env DEĞİŞTİRİLMEZ (canary.env'e DOKUNULMAZ).
  - fast-forward DIŞI merge RED; kirli ağaç RED; bilinmeyen hedef RED.
  --dry-run (varsayılan): planı basar, HİÇBİR şey yapmaz. Uygulama
  yalnız --execute ile ve adım adım raporla.

Kullanım (VPS):
  python3 deploy/deploy_canary_release.py --target <40-hex>            # plan
  python3 deploy/deploy_canary_release.py --target <40-hex> --execute  # uygula
  python3 deploy/deploy_canary_release.py --verify                     # sadece doğrula
"""
import argparse
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from release_manifest import (ReleaseManifestError, expected_commit,  # noqa: E402
                              git_head, validate_manifest,
                              write_manifest_atomic)

REPO = os.environ.get("CANARY_MONITOR_REPO", "/opt/futures-canary")
MANIFEST_PATH = os.environ.get(
    "CANARY_RELEASE_MANIFEST",
    "/var/lib/futures-canary/release_manifest.json")
CANARY_SVC = "futures-canary.service"
BRAIN_SVC = "futures-brain.service"
MONITOR_TIMER = "futures-canary-monitor.timer"
GRANT_SVC = "canary-grant-renew.service"
MONITOR_SCRIPT = os.path.join(REPO, "deploy", "canary_monitor.py")
VENV_PY = os.path.join(REPO, "venv", "bin", "python")
# AŞAMA 2 madde 5: deploy 6. adım kapısında göz ardı edilen monitör-öz
# denetimleri — heartbeat/unresolved monitorün KENDİ geçmişine bakar;
# deploy penceresinde (timer durdurulmuş, önceki koşular CRITICAL)
# bayat olmaları yeni release'in bir kusuru DEĞİLDİR ve bu koşunun
# LAST_OK yazmasıyla kendiliğinden düzelir. Release kimliği (git:commit,
# runner:release), servis, DB, pozisyon/emir/risk denetimleri KAPI DIŞI
# BIRAKILMAZ — onlardan herhangi biri CRIT ise deploy RED kalır.
MONITOR_SELF_CHECKS = {"monitor:heartbeat", "monitor:unresolved"}


def sh(cmd, timeout=120, check=True, **kw):
    """Alt süreç çalıştır → (rc, stdout, stderr). check=True ise hata yükselt."""
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout,
                       **kw)
    if check and r.returncode != 0:
        raise RuntimeError(
            f"komut başarısız ({' '.join(cmd[:4])}…): rc={r.returncode} "
            f"err={(r.stderr or '').strip()[:300]}")
    return r


def step(msg):
    print(f"[{time.strftime('%H:%M:%S')}] {msg}", flush=True)


def parse_blocking_crits(stdout_text):
    """monitor --check-only --json çıktısından RELEASE ile ilgili CRIT
    adlarını döndürür. Yalnız monitör-öz denetimleri (MONITOR_SELF_CHECKS)
    filtrelenir; JSON okunamıyorsa None (fail-closed: bilinemez → engel)."""
    try:
        rec = json.loads((stdout_text or "").strip().splitlines()[-1])
        return sorted(c["name"] for c in rec.get("checks", [])
                      if c.get("status") == "CRIT"
                      and c.get("name") not in MONITOR_SELF_CHECKS)
    except (ValueError, IndexError, KeyError, TypeError):
        return None


def preflight(target):
    """Hedef commit + ağaç + ff uygunluğu. Sorun varsa SystemExit(2)."""
    if not (isinstance(target, str) and len(target) == 40
            and all(c in "0123456789abcdef" for c in target)):
        print(f"RED: hedef commit 40-hex değil: {target!r}")
        raise SystemExit(2)
    head = git_head(REPO)
    if head is None:
        print("RED: mevcut HEAD okunamadı")
        raise SystemExit(2)
    st = sh(["git", "-C", REPO, "status", "--porcelain"], check=False)
    dirty = [l for l in (st.stdout or "").splitlines()
             if l and not l.startswith("??")]
    if dirty:
        print(f"RED: çalışma ağacı kirli ({len(dirty)} değişiklik) — "
              "önce temizlenmeli")
        raise SystemExit(2)
    if target == head:
        print(f"BİLGİ: HEAD zaten hedefte ({target[:12]}) — merge atlanır")
        return head, True
    # ff uygunluğu: hedef, HEAD'i içeriyor mu?
    r = sh(["git", "-C", REPO, "merge-base", "--is-ancestor", head, target],
           check=False)
    if r.returncode != 0:
        print(f"RED: {target[:12]} mevcut HEAD {head[:12]}'in ilerisi değil "
              "(fast-forward mümkün DEĞİL — force/merge YASAK)")
        raise SystemExit(2)
    return head, False


def deploy(target, execute, restart_brain=False, renew_grant=False):
    head, already = preflight(target)
    cur_manifest, _ = expected_commit(MANIFEST_PATH)
    print(f"HEAD        : {head[:12]}")
    print(f"hedef       : {target[:12]}")
    print(f"manifest    : {(cur_manifest or 'YOK')[:12]}")
    if not execute:
        print("\nDRY-RUN — plan (hiçbir şey yapılmadı):")
        print(f"  1. systemctl stop {MONITOR_TIMER}")
        if not already:
            print(f"  2. git -C {REPO} fetch origin && "
                  f"git -C {REPO} merge --ff-only {target}")
        print(f"  3. release manifesti atomik yaz → {MANIFEST_PATH}")
        print(f"  4. systemctl restart {CANARY_SVC}"
              + (f" {BRAIN_SVC}" if restart_brain else ""))
        if renew_grant:
            print(f"  5. systemctl start {GRANT_SVC} (grant yeni örneğe — "
                  "OPERATÖR ONAYLI --renew-grant)")
        else:
            print("  5. GRANT YENİLENMEZ (v2 §4: ayrı operatör onayı) — "
                  "istiyorsanız --renew-grant")
        print(f"  6. {VENV_PY} {MONITOR_SCRIPT} --check-only (CRITICAL RED)")
        print(f"  7. systemctl start {MONITOR_TIMER}")
        return 0

    # 1 — monitor timer durdur (deploy penceresinde re-pause YOK)
    step(f"1/7 monitor timer durduruluyor ({MONITOR_TIMER})…")
    sh(["systemctl", "stop", MONITOR_TIMER])
    try:
        # 2 — ff-merge
        if not already:
            step(f"2/7 fast-forward merge → {target[:12]}…")
            sh(["git", "-C", REPO, "fetch", "origin"], timeout=300)
            sh(["git", "-C", REPO, "merge", "--ff-only", target], timeout=120)
        else:
            step("2/7 HEAD zaten hedefte — merge atlandı")
        new_head = git_head(REPO)
        if new_head != target:
            raise RuntimeError(f"merge sonrası HEAD {new_head} != {target}")
        # 3 — manifest atomik yaz (tek sürüm kaynağı)
        step(f"3/7 release manifesti yazılıyor → {MANIFEST_PATH}")
        try:
            write_manifest_atomic(
                MANIFEST_PATH, target,
                release_label=f"deploy {time.strftime('%Y-%m-%d %H:%M:%SZ')}",
                deployed_by=f"deploy_canary_release.py:pid={os.getpid()}",
                source="deploy_canary_release.py")
        except ReleaseManifestError as e:
            raise RuntimeError(f"manifest yazılamadı: {e}") from e
        obj, reason = expected_commit(MANIFEST_PATH)
        if obj != target:
            raise RuntimeError("manifest doğrulaması başarısız "
                               f"({obj!r} != {target!r}; {reason})")
        # 4 — restart (kod değişikliğini çalıştıran süreç)
        svcs = [CANARY_SVC] + ([BRAIN_SVC] if restart_brain else [])
        step(f"4/7 restart: {', '.join(svcs)}…")
        for s in svcs:
            sh(["systemctl", "restart", s], timeout=180)
        # 5 — grant yenileme: YALNIZ açık --renew-grant bayrağıyla (v2 §4:
        # grant üretme/yenileme ayrı operatör onayı ister — varsayılan KAPALI)
        if renew_grant:
            step(f"5/7 grant yenileme servisi tetikleniyor ({GRANT_SVC} — "
                 "OPERATÖR ONAYLI --renew-grant)…")
            r = sh(["systemctl", "start", GRANT_SVC], check=False, timeout=180)
            if r.returncode != 0:
                print(f"UYARI: {GRANT_SVC} rc={r.returncode} — grant "
                      "yenilenmedi; monitor auth:grant CRIT üretebilir "
                      "(timer 45 dk içinde tekrar dener); entry bu sürede "
                      "fail-closed kapalı kalır")
        else:
            step("5/7 grant yenileme ATLANDI (v2 §4: grant üretme/yenileme "
                 "ayrı operatör onayı ister — --renew-grant bayrağı gerekir)")
            print("     NOT: restart sonrası eski süreç örnekli grant monitor "
                  "auth:grant CRIT üretebilir → entry fail-closed kalır; "
                  "grant yenileme OPERATÖR kararıdır (canary-grant-renew "
                  "servisi / canary_control.py entry-auth grant)")
        # 6 — monitor --check-only ile doğrulama
        # AŞAMA 2 madde 5 (2026-12-11): kapı ARTIK check-only JSON'undan
        # okunur ve MONİTÖR-ÖZ-DENETİMLERİ (heartbeat/unresolved) deploy
        # penceresi artefaktı sayılır — bunlar yeni kodun ilk koşusunda
        # kendini iyileştirir (LAST_OK artık HER tamamlanan koşuda yazılır;
        # bkz. canary_monitor.py P0-B düzeltmesi). RELEASE kimliğiyle
        # ilgisi OLAN her CRIT yine RED'dir — denetim ATLANMAZ.
        step("6/7 monitor --check-only doğrulaması…")
        r = sh([VENV_PY, MONITOR_SCRIPT, "--check-only", "--json"],
               check=False, timeout=300)
        print((r.stdout or "").strip())
        blocking_crits = parse_blocking_crits(r.stdout)
        if r.returncode == 2 and blocking_crits is None:
            print("RED: monitor --check-only CRITICAL (JSON okunamadı — "
                  "fail-closed) — monitor timer YENİDEN BAŞLATILMADI; "
                  "sorun çözülünce elle başlatın: "
                  f"systemctl start {MONITOR_TIMER}")
            return 2
        if blocking_crits:
            print(f"RED: monitor --check-only blocking CRITICAL — "
                  f"{', '.join(blocking_crits)} — monitor timer YENİDEN "
                  "BAŞLATILMADI; sorun çözülünce elle başlatın: "
                  f"systemctl start {MONITOR_TIMER}")
            return 2
        if r.returncode == 2:
            print("NOT: yalnız monitör-öz denetimleri (heartbeat/"
                  "unresolved) CRITICAL çıktı — deploy penceresi "
                  "artefaktı; bu koşu LAST_OK yazdı, timer ilk turda "
                  "kendini iyileştirir")
        # 7 — monitor timer geri başlat
        step(f"7/7 monitor timer başlatılıyor ({MONITOR_TIMER})…")
        sh(["systemctl", "start", MONITOR_TIMER])
        step(f"Tamam: HEAD={target[:12]}, manifest güncel, servisler "
             "çalışıyor, monitor timer aktif")
        return 0
    except Exception as e:
        print(f"HATA: {type(e).__name__}: {e}")
        print(f"monitor timer DURUK durumda — elle kontrol edin: "
              f"systemctl start {MONITOR_TIMER}")
        return 3


def verify():
    """Sadece doğrula (deploy yapmaz): HEAD ↔ manifest ↔ servis durumu."""
    head = git_head(REPO)
    commit, reason = expected_commit(MANIFEST_PATH)
    print(f"HEAD             : {head}")
    print(f"manifest commit  : {commit}  ({reason or 'ok'})")
    print("uyum             : "
          + ("OK" if head and commit and head == commit else "CRIT"))
    r = sh(["systemctl", "is-active", CANARY_SVC], check=False)
    print(f"{CANARY_SVC:16}: {r.stdout.strip()}")
    r = sh([VENV_PY, MONITOR_SCRIPT, "--check-only"], check=False,
           timeout=300)
    print(f"monitor check-only exit={r.returncode}")
    print((r.stdout or "").strip())
    return 0


def main():
    ap = argparse.ArgumentParser(description="CANARY release deploy (VPS)")
    ap.add_argument("--target", help="hedef release commit (40-hex)")
    ap.add_argument("--execute", action="store_true",
                    help="planı UYGULA (varsayılan dry-run)")
    ap.add_argument("--restart-brain", action="store_true",
                    help="futures-brain.service'yi de yeniden başlat "
                         "(beyin kodu değiştiyse)")
    ap.add_argument("--renew-grant", action="store_true",
                    help="deploy sonrası grant yenileme servisini tetikle "
                         "(v2 §4: grant üretme/yenileme AYRI operatör "
                         "onayı ister — bayrak bu onayın kanıtıdır)")
    ap.add_argument("--verify", action="store_true",
                    help="deploy yapmadan durum doğrula")
    args = ap.parse_args()
    if args.verify:
        return verify()
    if not args.target:
        ap.print_help()
        return 2
    return deploy(args.target, args.execute,
                  restart_brain=args.restart_brain,
                  renew_grant=args.renew_grant)


if __name__ == "__main__":
    sys.exit(main())
