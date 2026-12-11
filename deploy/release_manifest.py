"""release_manifest.py — CANARY tek sürüm manifesti (P0-A, 2026-12-10).

KÖK NEDEN: VPS monitörü (canary_monitor.py) beklenen release commit'ini
KAYNAK KODDA SABİT bir sabitten (EXPECT_COMMIT=8f52527…) okuyordu. Her
deploy'da bu sabit güncellenmediğinden monitör GEÇERLİ yeni release'i
"beklenmeyen commit" sayıp 15 dakikada bir ENTRY_PAUSED + entry-auth
revoke tetikliyordu (2026-12-10 d50fec2 deploy'unda 3+ kez kanıtlandı).

ÇÖZÜM (operatör talimatı P0-A): onaylı release commit'i TEK bir sürüm
manifestinden okunur. Manifest, deploy aracınca (deploy_canary_release.py)
ATOMİK olarak (tmp + os.replace) yazılır; monitor ve CANARY AYNI release
kimliğini bu dosyadan doğrular. Bilinmeyen/onaysız commit yine CRITICAL
üretir — güvenlik kontrolü KALDIRILMADI, yalnızca "yanlış sürümü bekleme"
hatası düzeltildi.

Manifest şeması (JSON, /var/lib/futures-canary/release_manifest.json):
  {
    "manifest_version": 1,
    "release_commit": "<40-hex küçük harf>",   # onaylı release SHA'sı
    "release_label":  "<opsiyonel etiket>",    # insan-okur (tarih/açıklama)
    "deployed_at_utc": "YYYY-MM-DDTHH:MM:SSZ",
    "deployed_by":     "<kim/araç yazdı>",
    "source":          "<yazan araç>"
  }

FAIL-CLOSED SÖZLEŞMESİ (test edildi — tests/test_release_monitor_20261210.py):
  - manifest YOK / bozuk JSON / şema sapması / commit 40-hex değil
    → expected_commit() (None, neden) döner → monitor git:commit CRIT
      ("release manifesti yok/bozuk") — bilinmeyen commit ile AYNI güvenli
      davranış; tahmin/varsayılan ÜRETİLMEZ.
  - HEAD == release_commit → OK. HEAD != release_commit → CRIT (eski
    davranışın aynısı — onaysız kod çalıştırılamaz).

Bu modül EMİR YOKTUR, ağ YOKTUR, borsa API'si ÇAĞIRMAZ; yalnız dosya
okuma/yazma. Deploy dışında hiçbir süreç manifest YAZMAZ.
"""
import json
import os
import re
import tempfile
import time

MANIFEST_VERSION = 1
DEFAULT_MANIFEST_PATH = "/var/lib/futures-canary/release_manifest.json"

_COMMIT_RE = re.compile(r"^[0-9a-f]{40}$")


class ReleaseManifestError(Exception):
    """Manifest eksik/bozuk/şema sapması — fail-closed."""


def validate_manifest(obj):
    """Manifest nesnesini şemaya göre doğrular. (ok, neden) döner."""
    if not isinstance(obj, dict):
        return False, "manifest dict değil"
    if obj.get("manifest_version") != MANIFEST_VERSION:
        return False, (f"manifest_version {obj.get('manifest_version')!r}"
                       f" != {MANIFEST_VERSION}")
    commit = obj.get("release_commit")
    if not isinstance(commit, str) or not _COMMIT_RE.match(commit):
        return False, f"release_commit geçersiz: {commit!r} (40-hex olmalı)"
    return True, ""


def read_manifest(path):
    """Manifesti okur → (obj | None, neden | None).

    Dosya yok/bozuk/şema sapması → (None, neden). Tahmin ÜRETİLMEZ."""
    if not path or not os.path.exists(path):
        return None, f"manifest YOK: {path!r}"
    try:
        with open(path, encoding="utf-8") as f:
            obj = json.load(f)
    except (OSError, ValueError) as e:
        return None, f"manifest okunamadı/bozuk: {e}"
    ok, reason = validate_manifest(obj)
    if not ok:
        return None, reason
    return obj, None


def expected_commit(path):
    """Onaylı release commit'i → (commit | None, neden | None).

    Monitörün git:commit kontrolünün TEK girdisi. Fail-closed: herhangi
    bir sapma (None, neden) — çağıran CRIT üretir."""
    obj, reason = read_manifest(path)
    if obj is None:
        return None, reason
    return obj["release_commit"], None


def build_manifest(release_commit, *, release_label=None, deployed_by=None,
                   source=None, now=None):
    """Yazılmadan ÖNCE doğrulanmış manifest nesnesi üretir (saf)."""
    obj = {
        "manifest_version": MANIFEST_VERSION,
        "release_commit": release_commit,
        "release_label": release_label or "",
        "deployed_at_utc": time.strftime(
            "%Y-%m-%dT%H:%M:%SZ", time.gmtime(now if now is not None
                                              else time.time())),
        "deployed_by": deployed_by or "unknown",
        "source": source or "unknown",
    }
    ok, reason = validate_manifest(obj)
    if not ok:
        raise ReleaseManifestError(reason)
    return obj


def write_manifest_atomic(path, release_commit, *, release_label=None,
                          deployed_by=None, source=None, now=None):
    """Manifesti ATOMİK yazar (aynı dizinde tmp + os.replace).

    Dönen: yazılan manifest nesnesi. Yazım hatası ReleaseManifestError —
    mevcut dosya ASLA yarı-yazılmış durumda kalmaz (os.replace atomik)."""
    obj = build_manifest(release_commit, release_label=release_label,
                         deployed_by=deployed_by, source=source, now=now)
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".release_manifest.",
                               suffix=".tmp", dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(obj, f, indent=1, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError as e:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise ReleaseManifestError(f"manifest yazılamadı: {e}") from e
    return obj


def git_head(repo_path):
    """Çalışma ağacının HEAD commit'i (40-hex) veya None."""
    import subprocess
    try:
        r = subprocess.run(["git", "-C", repo_path, "rev-parse", "HEAD"],
                           capture_output=True, text=True, timeout=20)
    except (OSError, subprocess.SubprocessError):
        return None
    head = (r.stdout or "").strip() if r.returncode == 0 else None
    if head and _COMMIT_RE.match(head):
        return head
    return None


def verify_release(repo_path, manifest_path):
    """HEAD ↔ manifest karşılaştırması → (durum, detay).

    durum: "OK" | "CRIT" | "UNKNOWN"
      OK      — HEAD == manifest.release_commit (onaylı release çalışıyor)
      CRIT    — HEAD okundu AMA manifest yok/bozuk VEYA commit uyuşmuyor
      UNKNOWN — HEAD okunamadı (git yok/repo bozuk)
    Monitörün git:commit kontrolüyle AYNI sözleşme; canary tarafı da
    (aynı repo üzerinde çalıştığından) aynı release kimliğini paylaşır.
    """
    head = git_head(repo_path)
    if head is None:
        return "UNKNOWN", "git rev-parse başarısız"
    commit, reason = expected_commit(manifest_path)
    if commit is None:
        return "CRIT", f"release manifesti yok/bozuk: {reason}"
    if head == commit:
        return "OK", head[:12]
    return "CRIT", f"beklenmeyen commit {head[:12]} != {commit[:12]}"


def main(argv=None):
    """Minik CLI (AŞAMA 2 madde 10, 2026-12-11): rollback runbook'unun
    manifest adımı için. Deploy aracı zaten write_manifest_atomic'i
    çağırır — bu CLI yalnız İNSAN tarafından, operatör onaylı rollback
    senaryosunda kullanılır. Emir yok, ağ yok.

    Kullanım:
      python3 release_manifest.py --write --commit <40-hex> \
          [--label "<etiket>"] [--repo /opt/futures-canary] \
          [--path /var/lib/futures-canary/release_manifest.json]
    """
    import argparse
    ap = argparse.ArgumentParser(
        description="CANARY release manifesti (oku/yaz — rollback runbook'u)")
    ap.add_argument("--write", action="store_true",
                    help="manifest YAZ (varsayılan: yalnız doğrula)")
    ap.add_argument("--commit", help="yazılacak release commit'i (40-hex)")
    ap.add_argument("--label", default="rollback",
                    help="release etiketi (varsayılan: rollback)")
    ap.add_argument("--repo", default=os.environ.get(
        "CANARY_MONITOR_REPO", "/opt/futures-canary"),
        help="repo yolu (HEAD doğrulaması için)")
    ap.add_argument("--path", default=os.environ.get(
        "CANARY_RELEASE_MANIFEST",
        "/var/lib/futures-canary/release_manifest.json"),
        help="manifest dosyası yolu")
    args = ap.parse_args(argv)
    if args.write:
        if not args.commit:
            print("RED: --write için --commit <40-hex> gerekir")
            return 2
        try:
            obj = write_manifest_atomic(
                args.path, args.commit, release_label=args.label,
                deployed_by=f"release_manifest.py:pid={os.getpid()}",
                source="release_manifest.py CLI (rollback)")
        except ReleaseManifestError as e:
            print(f"RED: manifest yazılamadı: {e}")
            return 2
        # yazılan commit HEAD ile uyuşmalı mı? (bilgi amaçlı — rollback
        # penceresinde HEAD zaten o commit'e alınmış olmalı)
        state, detail = verify_release(args.repo, args.path)
        print(f"YAZILDI: {obj['release_commit'][:12]} ({obj['release_label']})")
        print(f"HEAD uyumu: {state} ({detail})")
        return 0 if state == "OK" else 2
    state, detail = verify_release(args.repo, args.path)
    print(f"{state}: {detail}")
    return 0 if state == "OK" else 2


if __name__ == "__main__":
    import sys
    sys.exit(main())
