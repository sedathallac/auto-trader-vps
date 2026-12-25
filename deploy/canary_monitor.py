#!/usr/bin/env python3
"""canary_monitor.py — CANARY 15 dakikalık güvenlik gözetimi (VPS).

P0-A (2026-12-10): bu dosya ARTIK Git yönetimli CANARY release kapsamında
(deploy/canary_monitor.py). VPS'te /opt/futures-canary/deploy/canary_monitor.py
üzerinden çalışır; yapılandırma (baseline.json, alert.env, kilit, events)
/opt/futures-canary-monitor/ altında KALIR. Beklenen release commit'i
KAYNAK KODDAKİ SABİTTEN (eski EXPECT_COMMIT=8f52527… — kök neden: her
deploy'da bayatlıyordu ve geçerli release'i 15 dk'da bir re-pause ediyordu)
TEK SÜRÜR MANİFESTİNE taşındı: /var/lib/futures-canary/release_manifest.json
(deploy aracınca atomik yazılır; deploy/release_manifest.py şeması).
Monitor ve CANARY AYNI release kimliğini bu manifestten doğrular.
Bilinmeyen/onaysız commit yine CRITICAL üretir — kontrol KALDIRILMADI.

Bot sürecinden BAĞIMSIZ systemd timer ile çalışır (futures-canary-monitor.timer,
OnCalendar=*:0/15, Persistent=true). Yalnızca YENİ GİRİŞLERİ durdurabilir:
kritik ihlalde canary_control.py pause + entry-auth revoke çağırır. Açık
pozisyonların stop/exit/protection akışına ASLA dokunmaz (§6/§7).

Tasarım kuralları (görev 2026-12-05):
  - Salt-okunur kontroller (DB mode=ro); Binance API'sine doğrudan çağrı
    YOK — erişim tazeliği botun yazdığı verilerin yağından dolaylı kanıt.
  - Alınamayan değer için tahmin ÜRETİLMEZ → "UNKNOWN".
  - flock ile aynı anda tek süreç; her çalışmada benzersiz run_id.
  - Kalıcı kayıt: /var/log/futures-canary-monitor/events.jsonl
    (+ last_success_ts dosyası — stale heartbeat bu dosyanın yaşıyla
    bir sonraki çalışmada raporlanır).
  - Loglarda secret/kişisel bilgi YOK (API anahtarına dokunulmaz).
  - Baseline sapması: pause/auth/halt/yönler kurulum anındaki operatör
    duruşuyla karşılaştırılır — beklenmedik değişim alarm üretir.
    (baseline.json "commit" alanı ARTIK KULLANILMAZ — tek sürüm kaynağı
    release manifestidir.)
Kullanım:
  python canary_monitor.py [--check-only] [--json]
    --check-only : kritik ihlal olsa bile durdurma YAPMA (yalnız rapor)
Çıkış kodu: 0=HEALTHY, 1=DEGRADED, 2=CRITICAL(durdurma yapıldı)

Test edilebilirlik: yollar CANARY_MONITOR_* env değişkenleriyle
aşılır (varsayılanlar üretim değerleri; testler tmpdir kullanır).
"""
import argparse
import fcntl
import json
import os
import sqlite3
import subprocess
import sys
import time
import uuid

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)      # release_manifest import'u için

from release_manifest import expected_commit  # noqa: E402

REPO = os.environ.get("CANARY_MONITOR_REPO", "/opt/futures-canary")
DB = os.environ.get("CANARY_MONITOR_DB",
                    "/var/lib/futures-canary/canary_live.db")
BRAIN_DB = os.environ.get("CANARY_MONITOR_BRAIN_DB",
                          "/var/lib/futures-canary-brain/brain.db")
LOG_DIR = os.environ.get("CANARY_MONITOR_LOG_DIR",
                         "/var/log/futures-canary-monitor")
EVENTS = os.path.join(LOG_DIR, "events.jsonl")
LAST_OK = os.path.join(LOG_DIR, "last_success_ts")
BASELINE = os.environ.get(
    "CANARY_MONITOR_BASELINE", "/opt/futures-canary-monitor/baseline.json")
LOCK = os.environ.get(
    "CANARY_MONITOR_LOCK", "/opt/futures-canary-monitor/monitor.lock")
ALERT_ENV = os.environ.get(
    "CANARY_MONITOR_ALERT_ENV",
    "/opt/futures-canary-monitor/alert.env")   # operatör doldurur
BOT_LOG = os.environ.get(
    "CANARY_MONITOR_BOT_LOG", "/var/log/futures-canary/live_orders.jsonl")
# 2026-12-24 (P3-1): runner'ın RUNNER_START aynası — canary_runner her
# başlangıçta canlı DB ile AYNI dizine atomik yazar; monitor buradan
# okur (log pencere taraması yalnız yedek yol — ayna yoksa/bozuksa).
RUNNER_STATE = os.environ.get(
    "CANARY_MONITOR_RUNNER_STATE",
    "/var/lib/futures-canary/runner_start.json")
# P0 ULTRA (BÖLÜM F/§7.7): beyin döngü kaydı (brain_cycles.jsonl).
# OPERATÖR KARARI 2026-12-23: v2 kaynağı arşive kaldırıldı —
# V2_SOURCE_UNAVAILABLE denetimi emekli; sabit gelecekteki beyin
# döngü denetimleri için kalır.
BRAIN_CYCLE_LOG = os.environ.get(
    "CANARY_MONITOR_BRAIN_CYCLE_LOG",
    "/var/log/futures-canary-brain/brain_cycles.jsonl")
# P0-A: onaylı release commit'i TEK sürüm manifestinden (eski EXPECT_COMMIT
# sabiti KALDIRILDI — deploy'da atomik güncellenir; bilinmeyen commit
# davranışı DEĞİŞMEDİ).
RELEASE_MANIFEST = os.environ.get(
    "CANARY_RELEASE_MANIFEST",
    "/var/lib/futures-canary/release_manifest.json")
SERVICES = ["futures-canary.service", "futures-brain.service"]
MARKS_STALE_MS = 10 * 60 * 1000        # bot borsa verisi bu kadar eskiyse akış sorunu
BRAIN_STALE_MS = 5 * 3600 * 1000       # canary_brain_adapter.DEFAULT_MAX_AGE_MS ile aynı
STALE_HEARTBEAT_MS = 45 * 60 * 1000    # 3 periyot — monitorün kendisi bayatsa
UNCLEAR_ORDER_AGE_MS = 10 * 60 * 1000  # INTENT/SUBMITTED/UNKNOWN bu kadar beklerse belirsiz
UNKNOWN = "UNKNOWN"
# Son RUNNER_START kaydını bulma stratejisi (2026-12-24 P3-1 düzeltmesi):
#   1. runner'ın başlangıçta atomik yazdığı durum aynası (rotasyon-dayanıklı;
#      canary_runner._write_runner_start_mirror — log rotasyonu kaydı silse
#      bile ayna kalır),
#   2. yoksa BOT_LOG'ta GERİYE DOĞRU parça tarama (aşağıda).
# Eski sabit 512KB ileri-pencere KANITLANMIŞ yetersizdi: RUNNER_START'ın
# liq_verified sözlüğü TEK SATIRI ~500KB ve günlük trafik kaydı saatlerde
# pencere dışına taşıyordu → kronik runner:release UNKNOWN (2026-12-24
# kanıtı; 2026-12-14'ten beri biliniyordu).
_BOT_LOG_BACKWARD_CHUNK = 4 * 1024 * 1024


def _ro(path):
    return sqlite3.connect(f"file:{path}?mode=ro", uri=True, timeout=10)


def _svc_active(name):
    r = subprocess.run(["systemctl", "is-active", name],
                       capture_output=True, text=True, timeout=20)
    return r.stdout.strip() == "active"


def _git_head():
    r = subprocess.run(["git", "-C", REPO, "rev-parse", "HEAD"],
                       capture_output=True, text=True, timeout=20)
    return r.stdout.strip() if r.returncode == 0 else None


def _pid_alive(pid):
    try:
        os.kill(int(pid), 0)
        return True
    except (ValueError, ProcessLookupError, PermissionError):
        return False


def _read_runner_state():
    """Runner'ın başlangıçta atomik yazdığı RUNNER_START aynası
    (canary_runner._write_runner_start_mirror). Okunamazsa/bozuksa
    None — tahmin ÜRETİLMEZ, geriye dönük log taramasına düşülür."""
    try:
        with open(RUNNER_STATE) as f:
            rec = json.load(f)
    except (OSError, ValueError):
        return None
    return rec if isinstance(rec, dict) else None


def _parse_runner_start_line(line):
    """Tek jsonl satırı → RUNNER_START kaydı | None (eşleşme yoksa
    ya da satır bozuksa None; arama daha eski satırlarla sürer)."""
    if b'"RUNNER_START"' not in line:
        return None
    try:
        rec = json.loads(line)
    except ValueError:
        return None
    return rec if rec.get("kind") == "RUNNER_START" else None


def _scan_bot_log_last_runner_start():
    """BOT_LOG'u BAŞTAN SONA geriye doğru parça parça tarayıp son
    RUNNER_START kaydını döndürür (bulunamazsa None).

    Sabit boyutlu ileri pencere yerine tam geriye tarama: dosya ne
    kadar büyüse de SON kayıt bulunur (çöküş modu yok). Kayıt satırı
    4MB'lık parça sınırını AŞABİLDİĞİNDEN (liq_verified ~500KB; güvenlik
    payı) eksik satır kuyruğu (`carry`) bir sonraki — dosyanın başına
    doğru — parçayla birleştirilir. Yalnız okunur; hata → None."""
    carry = b""
    try:
        with open(BOT_LOG, "rb") as f:
            f.seek(0, os.SEEK_END)
            pos = f.tell()
            while pos > 0:
                n = min(_BOT_LOG_BACKWARD_CHUNK, pos)
                pos -= n
                f.seek(pos)
                data = f.read(n) + carry
                i = data.find(b"\n")
                if i < 0:
                    # parça tek satırın ortasında — tamamı kuyruğa
                    carry = data
                    continue
                # data[:i] hâlâ eksik satırın KUYRUĞU (başı daha geride);
                # data[i+1:] ise TAM satırlar (eski→yeni sıra)
                carry = data[:i]
                for line in reversed(data[i + 1:].splitlines()):
                    rec = _parse_runner_start_line(line)
                    if rec is not None:
                        return rec
            # dosyanın en başındaki (başı kesilmemiş) ilk satır
            return _parse_runner_start_line(carry)
    except OSError:
        return None


def _last_runner_start_record():
    """Son RUNNER_START kaydı — önce durum aynası (rotasyon-dayanıklı),
    yoksa BOT_LOG geriye taraması. İkisi de boşsa None (tahmin YOK)."""
    rec = _read_runner_state()
    if rec is not None:
        return rec
    return _scan_bot_log_last_runner_start()


def _last_runner_release():
    """Botun son RUNNER_START kaydındaki release kimliği (git_head).

    Monitor ve CANARY'nin AYNI release kimliğini doğrulaması (P0-A):
    çalışmakta olan sürecin bildirdiği HEAD, manifestteki onaylı commit
    ile karşılaştırılır. Kayıt okunamazsa None (tahmin YOK)."""
    rec = _last_runner_start_record()
    return rec.get("git_head") if rec else None


def _last_runner_entry_source():
    """Son RUNNER_START kaydındaki giriş karar kaynağı etiketi.

    P0 ULTRA (BÖLÜM F/§8.2): entry_source etiketi botun KENDİ
    bildiriminden okunur (env tahmini YOK). OPERATÖR KARARI 2026-12-23:
    "v2" arşive kaldırıldı — bu okuma yalnızca eski-env tespiti için
    kaldı (entry:v2_source WARN uyarısı)."""
    rec = _last_runner_start_record()
    return rec.get("entry_source") if rec else None


# ---- operatör e-posta alarm kanalı (onaylı 2026-12-05; kimlik
# bilgisi OPERATÖR tarafından alert.env'e yazılır — monitor yalnız
# okur; değerler ASLA loga/events'e yazılmaz) ---------------------------
def _parse_env_file(path):
    """KEY=VALUE dosyası → dict; okunamazsa None (yorum satırları atlanır)."""
    cfg = {}
    try:
        with open(path) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if "=" in line:
                    k, v = line.split("=", 1)
                    cfg[k.strip()] = v.strip()
    except OSError:
        return None
    return cfg


def load_alert_env():
    """alert.env → dict | None. Eksik/boş anahtar → None (kanal pasif)."""
    cfg = _parse_env_file(ALERT_ENV)
    if cfg is None:
        return None
    need = ("ALERT_SMTP_HOST", "ALERT_SMTP_PORT", "ALERT_SMTP_USER",
            "ALERT_SMTP_PASS", "ALERT_TO")
    if all(cfg.get(k) for k in need):
        return cfg
    return None


def alert_channel_cancelled():
    """Operatör kararı: alarm kanalı tamamen İPTAL mü?

    2026-12-11 operatör talimatı: SMTP kurulmayacak, parola istenmeyecek,
    kanal eksikliği canlı işlem için ZORUNLU KAPI DEĞİL. Karar alert.env
    içinde ALERT_CHANNEL=CANCELLED işaretiyle belirtilir — işaret YOKSA
    eski davranış (kimlik bekleniyor → UNKNOWN) korunur; gerçek bir sistem
    arızası bu tercihle GİZLENMEZ (diğer denetimler değişmeden kalır)."""
    cfg = _parse_env_file(ALERT_ENV) or {}
    return cfg.get("ALERT_CHANNEL", "").strip().upper() == "CANCELLED"


def send_alert(cfg, subject, body):
    """CRITICAL olayda e-posta. Dönen değer loga yazılır — secret YOK.

    Dönüş: {"sent": bool, "err": str|None} — hata mesajında kimlik
    bilgisi PARÇASI bulunmaz (genel SMTP hata sınıfı adı kullanılır).
    """
    import smtplib
    from email.message import EmailMessage
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg["ALERT_SMTP_USER"]
    msg["To"] = cfg["ALERT_TO"]
    msg.set_content(body)
    try:
        with smtplib.SMTP(cfg["ALERT_SMTP_HOST"],
                          int(cfg["ALERT_SMTP_PORT"]), timeout=30) as s:
            s.starttls()
            s.login(cfg["ALERT_SMTP_USER"], cfg["ALERT_SMTP_PASS"])
            s.send_message(msg)
        return {"sent": True, "err": None}
    except Exception as e:              # noqa: BLE001 — genel güvenli rapor
        return {"sent": False, "err": type(e).__name__}


class Check:
    def __init__(self):
        self.results = []   # (ad, durum, detay) durum: OK/WARN/CRIT/UNKNOWN/NA

    def add(self, name, status, detail=""):
        self.results.append((name, status, str(detail)))
        return status

    @property
    def criticals(self):
        return [r for r in self.results if r[1] == "CRIT"]

    @property
    def verdict(self):
        if self.criticals:
            return "CRITICAL"
        if any(r[1] in ("WARN", "UNKNOWN") for r in self.results):
            return "DEGRADED"
        return "HEALTHY"


def _check_entry_v2_source(ck):
    """V2 giriş kaynağı guard denetimi — OPERATÖR KARARI 2026-12-23 ile
    KALDIRILDI: "v2" (Academic V2) arşive alındı (archive/v2/); canlı
    kod artık v2 arm'i içermez ve kurulumda "v2" etiketi reddedilir
    (canary_entry_source.validate_entry_source — fail-closed).

    Kod seviyesi guard (_brain_tick V2_SOURCE_MISMATCH) ve bu ikinci
    gözlemci katmanı birlikte emekli edildi. Yalnızca savunma amaçlı
    bırakılan uyarı: günlük kuyrukta hâlâ v2 DÖNEMİNDEN kalma eski
    RUNNER_START(entry_source="v2") kaydı görünüyorsa (yeni release
    deploy edilmiş ama env güncellenmemiş) operatöre görünür kılınır —
    yanlış alarm YOK, sessiz geri düşüş de YOK."""
    _esrc = _last_runner_entry_source()
    if _esrc == "v2":
        ck.add("entry:v2_source", "WARN",
               "son RUNNER_START hala entry_source='v2' bildiriyor — "
               "v2 arsive kaldirildi (2026-12-23); CANARY_ENTRY_SOURCE "
               "guncellenmeli ya da yeni release deploy edilmeli")
    else:
        ck.add("entry:v2_source", "NA",
               (f"v2 kaynagi arsive kaldirildi (entry_source="
                f"{_esrc!r}) — V2 guard emekli" if _esrc is not None
                else "v2 kaynagi arsive kaldirildi — V2 guard emekli "
                     "(RUNNER_START kaydinda entry_source alani yok)"))


def _check_hyp031_funnel(ck):
    """F8 (2026-12-25): HYP-031 son döngü aday/uygulanabilir/sizing-atama
    satırı — BİLGİLENDİRİCİ (OK/NA; verdict etkisi YOK). Brain funnel'ından
    (brain_cycles.funnel_json) okunur; brain DB yoksa UNKNOWN."""
    try:
        b = _ro(BRAIN_DB)
        try:
            row = b.execute(
                "SELECT cycle_id, decision, funnel_json FROM brain_cycles"
                " ORDER BY cycle_id DESC LIMIT 1").fetchone()
        finally:
            b.close()
    except sqlite3.Error:
        ck.add("brain:hyp031", "UNKNOWN", "brain DB okunamadı")
        return
    if row is None:
        ck.add("brain:hyp031", "NA", "cycle yok")
        return
    cid, dec, fj = row
    try:
        f = json.loads(fj or "{}")
    except (TypeError, ValueError):
        f = {}
    h = f.get("hyp031")
    if not isinstance(h, dict):
        ck.add("brain:hyp031", "NA",
               f"cycle {cid}: hyp031 arm aktif değil")
        return
    rc = f.get("rejection_reason_counts") or {}
    ck.add("brain:hyp031", "OK",
           f"cycle {cid} {dec}: aday={f.get('candidates')} "
           f"({f.get('long_candidates')}L/{f.get('short_candidates')}S) "
           f"kartil={len(h.get('long_quartile') or [])}+"
           f"{len(h.get('short_quartile') or [])} "
           f"sizing-atama={rc.get('SR_NO_RISK_BUDGET', 0)} "
           f"yon-simetri={rc.get('HYP031_DIRECTION_OCCUPIED', 0)} "
           f"spread={rc.get('BR_SPREAD_TOO_WIDE', 0)}")


def run_checks(ck, now_ms):
    # kod sabitleri (yalnız okuma; başarısızsa muhafazakâr varsayılan)
    try:
        sys.path.insert(0, REPO)
        from canary_live import (MAX_TOTAL_NOTIONAL,
                                 MAX_POSITION_NET_LOSS,
                                 OPERATIONAL_MAX_OPEN_POSITIONS)
    except Exception:
        MAX_TOTAL_NOTIONAL = None
        MAX_POSITION_NET_LOSS = 5.0
        OPERATIONAL_MAX_OPEN_POSITIONS = 2
    # 1 — servisler
    for s in SERVICES:
        ck.add(f"service:{s}", "OK" if _svc_active(s) else "CRIT",
               "" if _svc_active(s) else "servis active DEĞİL")
    # 2 — commit (P0-A: onaylı release TEK manifestten — sabit YOK)
    head = _git_head()
    expected, manifest_reason = expected_commit(RELEASE_MANIFEST)
    if head is None:
        ck.add("git:commit", "UNKNOWN", "git rev-parse başarısız")
    elif expected is None:
        # manifest yok/bozuk → bilinmeyen commit ile AYNI güvenli davranış
        ck.add("git:commit", "CRIT",
               f"release manifesti yok/bozuk: {manifest_reason}")
    elif head == expected:
        ck.add("git:commit", "OK", head[:12])
    else:
        ck.add("git:commit", "CRIT",
               f"beklenmeyen commit {head[:12]} != {expected[:12]}")
    # 2b — çalışan SÜRECİN release kimliği (monitor + CANARY aynı kimlik)
    if head is None or expected is None:
        ck.add("runner:release", "NA",
               "HEAD/manifest belirsiz — git:commit sonucu esas")
    else:
        runner_head = _last_runner_release()
        if not runner_head:
            ck.add("runner:release", "UNKNOWN",
                   "RUNNER_START kaydı okunamadı/git_head yok")
        elif runner_head == expected:
            ck.add("runner:release", "OK", runner_head[:12])
        else:
            ck.add("runner:release", "CRIT",
                   f"çalışan süreç {str(runner_head)[:12]} != onaylı "
                   f"release {expected[:12]} (restart gerekli)")
    st = subprocess.run(["git", "-C", REPO, "status", "--porcelain"],
                        capture_output=True, text=True, timeout=20)
    try:
        known = set(json.load(open(BASELINE)).get("known_deleted", []))
    except Exception:
        known = set()
    dirty = [l for l in (st.stdout or "").splitlines()
             if l and not l.startswith("??")
             and l[3:].strip() not in known]
    ck.add("git:tree", "OK" if not dirty else "CRIT",
           f"bilinmeyen {len(dirty)} ağaç değişikliği: "
           f"{[l[3:].strip() for l in dirty][:3]}" if dirty else "temiz")
    # 3 — DB bütünlüğü
    try:
        con = _ro(DB)
        ic = con.execute("PRAGMA integrity_check").fetchone()[0]
        ck.add("db:integrity", "OK" if ic == "ok" else "CRIT", ic)
    except sqlite3.Error as e:
        ck.add("db:integrity", "CRIT", f"DB erişilemiyor: {e}")
        ck.add("db:state", "CRIT", "DB okunamadı")
        return None
    try:
        # 4/11 — Binance veri akışı tazeliği (marks botun borsa okuması)
        last_mark = con.execute("SELECT MAX(ts) FROM marks").fetchone()[0]
        if last_mark is None:
            ck.add("api:market_data", "UNKNOWN", "marks boş")
        else:
            age = now_ms - last_mark
            ck.add("api:market_data",
                   "OK" if age <= MARKS_STALE_MS else "CRIT",
                   f"son mark {age/60000:.1f} dk önce")
        # 5 — equity: doğrudan bakiye okuması tasarım gereği YOK (secret'a
        # dokunulmaz) — bot döngüsü + taze veri akışı dolaylı kanıttır
        ck.add("api:equity", "NA",
               "doğrudan okuma yok (tasarım); dolaylı kanıt: servisler + "
               "api:market_data tazeliği")
        # 6 — pozisyonlar okunuyor
        pos = con.execute("SELECT pos_id, symbol, direction, units, entry_px,"
                          " status, stop_risk_usdt FROM positions"
                          " WHERE status IN ('OPEN','SAFE_EXIT')").fetchall()
        ck.add("positions:read", "OK", f"{len(pos)} açık pozisyon")
        # 9/10 — koruma durumları (pozisyon varsa)
        if pos:
            lp = con.execute("SELECT pos_id, protection_status, exit_status"
                             " FROM live_positions").fetchall()
            prot = {r[0]: r[1] for r in lp}
            bad = [p for p in pos if prot.get(p[0]) not in
                   ("PROTECTED", "PROTECTION_PENDING")]
            ck.add("protection:status", "OK" if not bad else "CRIT",
                   f"{len(bad)} pozisyonun koruması belirsiz" if bad
                   else "tümü PROTECTED/PENDING")
        else:
            ck.add("protection:status", "NA", "açık pozisyon yok")
        # 13 — duplicate aktif giriş rezervasyonu (aynı sembol+yön)
        act = con.execute(
            "SELECT symbol, kind, status FROM live_orders WHERE status IN"
            " ('INTENT','SUBMITTED','UNKNOWN','NEW','PARTIALLY_FILLED')"
            " AND kind='ENTRY'").fetchall()
        # sembol+yönü params'tan alamıyoruz (ro) — sembol bazlı çift
        syms = [r[0] for r in act]
        dup = [s for s in set(syms) if syms.count(s) > 1]
        ck.add("orders:duplicate_entry", "OK" if not dup else "CRIT",
               f"çift giriş rezervasyonu: {dup}" if dup
               else f"{len(act)} aktif giriş emri")
        # 14 — belirsiz/bekleyen emir yaşı
        unc = con.execute(
            "SELECT client_id, kind, updated_ts FROM live_orders WHERE"
            " status IN ('INTENT','SUBMITTED','UNKNOWN')").fetchall()
        old = [u for u in unc if now_ms - (u[2] or 0) > UNCLEAR_ORDER_AGE_MS]
        ck.add("orders:unclear", "OK" if not old else "CRIT",
               f"{len(old)} emir 10dk+ belirsiz durumda" if old
               else f"{len(unc)} belirsiz (taze)")
        # 16 — cap + notional (kod sabitleriyle — yalnız okuma)
        cap, maxn = OPERATIONAL_MAX_OPEN_POSITIONS, MAX_TOTAL_NOTIONAL
        ck.add("risk:position_cap",
               "OK" if len(pos) <= cap else "CRIT",
               f"{len(pos)}/{cap}")
        if pos and maxn is not None:
            tot = sum(p[3] * p[4] for p in pos)
            ck.add("risk:total_notional",
                   "OK" if tot <= maxn + 1e-9 else "CRIT",
                   f"{tot:.2f}/{maxn} USDT")
        else:
            ck.add("risk:total_notional", "NA" if not pos else "UNKNOWN",
                   "açık pozisyon yok" if not pos else "sabit okunamadı")
        # 15 — açık pozisyon zarar bütçesi (5.4 stop-risk sözleşmesi)
        if pos:
            marks = dict(con.execute(
                "SELECT symbol, mark_px FROM marks WHERE ts ="
                " (SELECT MAX(ts) FROM marks)").fetchall())
            over = []
            for p in pos:
                m = marks.get(p[1])
                if not m:
                    continue
                u = p[3] * (m - p[4]) * p[2]     # işareti yönle düzeltilmiş PnL
                budget = p[6] if p[6] else MAX_POSITION_NET_LOSS
                if -u > budget + 1e-9:
                    over.append(p[1])
            ck.add("risk:loss_budget", "OK" if not over else "CRIT",
                   f"bütçe aşımı: {over}" if over else "sınır içi")
        else:
            ck.add("risk:loss_budget", "NA", "açık pozisyon yok")
        # 18/19 + 17 — duruş anahtarları + baseline sapması
        keys = {}
        for k in ("entry_paused", "halt_state", "dir_enabled_long",
                  "dir_enabled_short"):
            r = con.execute("SELECT value FROM live_state WHERE key=?",
                            (k,)).fetchone()
            keys[k] = r[0] if r else None
        try:
            base = json.load(open(BASELINE))
        except Exception:
            base = None
        if base:
            for k, v in keys.items():
                if v != base.get(k):
                    if k == "entry_paused":
                        # 2026-12-09 düzeltme: pause GÜVENLİ yöndür; CRIT
                        # sayılması pause→sapma→pause döngüsü yaratıyordu.
                        # 2026-12-11 operatör talimatı: BİLİNÇLİ duruş
                        # (pause) sistem arızası ile KARIŞTIRILMAZ — pause
                        # OK raporlanır (yeni giriş yok = güvenli duruş;
                        # monitor safe_stop'u tetikleyen CRIT'ler zaten
                        # kendi denetimlerinde görünür kalır). Beklenmeyen
                        # RESUME (baseline pause iken açılma) görünür
                        # kalır: WARN.
                        if str(v) == "1":
                            ck.add(f"state:{k}", "OK",
                                   "ENTRY pause aktif — güvenli duruş (yeni "
                                   "giriş yok); resume operatör kararı")
                        else:
                            ck.add(f"state:{k}", "WARN",
                                   f"baseline sapması: {base.get(k)!r} → "
                                   f"{v!r} (ENTRY resume — operatör kararı "
                                   "değilse İNCELEYİN)")
                    else:
                        ck.add(f"state:{k}", "CRIT",
                               f"baseline sapması: {base.get(k)!r} → {v!r}")
                else:
                    ck.add(f"state:{k}", "OK", v)
        else:
            ck.add("state:baseline", "UNKNOWN", "baseline.json okunamadı")
        # 17 — authorization (bizim duruşumuz: grant YOK)
        try:
            rows = con.execute("SELECT authorized, process_instance,"
                               " expires_at_ms FROM entry_auth_state"
                               " ORDER BY issued_at_ms DESC LIMIT 1").fetchall()
            if not rows or not rows[0][0]:
                ck.add("auth:grant", "OK", "grant yok (OFF duruşu)")
            else:
                pi = rows[0][1] or ""
                pid = pi.split(":")[-1] if ":" in pi else None
                alive = _pid_alive(pid) if pid and pid.isdigit() else False
                exp_ok = (rows[0][2] or 0) > now_ms
                ck.add("auth:grant",
                       "OK" if (alive and exp_ok) else "CRIT",
                       f"grant VAR (pid={pid}, süreç ayakta={alive},"
                       f" TTL geçerli={exp_ok})")
                # P1 (bağımsız kabul denetimi 2026-12-11): grant AKTİFken
                # canlı faz limit satırı YOKSA sessiz fail-open kapanır —
                # canary_live NİHAİ kapısı zaten RED verir; burada 15 dk'lık
                # görünürlük. Derece audit kanıtına göre: LIVE_PHASE_SET
                # YAZILMIŞSA satır silme/tahrif (CRIT); hiç yazılmamışsa
                # canlı faz öncesi beklenen durum (WARN — safe_stop YOK).
                lp_missing = False
                try:
                    lp_missing = con.execute(
                        "SELECT singleton FROM live_phase_limits"
                        " WHERE singleton=1").fetchone() is None
                except sqlite3.Error:
                    lp_missing = True      # tablo yok → satır yok demektir
                if lp_missing:
                    ever_set = False
                    try:
                        ever_set = con.execute(
                            "SELECT 1 FROM entry_auth_audit WHERE"
                            " action='LIVE_PHASE_SET' LIMIT 1"
                        ).fetchone() is not None
                    except sqlite3.Error:
                        ever_set = False
                    if ever_set:
                        ck.add("auth:live-phase", "CRIT",
                               "grant AKTİF ama faz limit satırı YOK — "
                               "silme/tahrif şüphesi (audit'te LIVE_PHASE_SET"
                               " var; canary_live kapısı da RED verir)")
                    else:
                        ck.add("auth:live-phase", "WARN",
                               "grant AKTİF ama faz limitleri hiç"
                               " yazılmamış (canlı faz öncesi beklenen"
                               " durum; grant yenilemesi limit ister)")
        except sqlite3.Error as e:
            ck.add("auth:grant", "CRIT", f"auth tablosu okunamadı: {e}")
        con.close()
    except sqlite3.Error as e:
        ck.add("db:state", "CRIT", f"DB sorgusu hatası: {e}")
        return None
    # 12 — brain tazeliği
    try:
        b = _ro(BRAIN_DB)
        r = b.execute("SELECT ts FROM brain_cycles ORDER BY cycle_id DESC"
                      " LIMIT 1").fetchone()
        b.close()
        if not r:
            ck.add("brain:freshness", "UNKNOWN", "cycle yok")
        else:
            age = now_ms - r[0]
            ck.add("brain:freshness",
                   "OK" if age <= BRAIN_STALE_MS else "CRIT",
                   f"son cycle {age/3600000:.1f}h önce")
    except sqlite3.Error:
        ck.add("brain:freshness", "UNKNOWN", "brain DB okunamadı")
    # 12b — HYP-031 aday/sizing gözlemlenebilirliği (F8; bilgilendirici)
    _check_hyp031_funnel(ck)
    # 13 — V2 giriş kaynağı guard denetimi (v2 arşive kaldırıldı
    # 2026-12-23; yalnızca eski-env WARN tespiti kaldı).
    _check_entry_v2_source(ck)
    # 20 — önceki çözülmemiş kritik
    try:
        last = None
        with open(EVENTS) as f:
            for line in f:
                try:
                    last = json.loads(line)
                except ValueError:
                    pass
        if last and last.get("verdict") == "CRITICAL":
            ck.add("monitor:unresolved", "WARN",
                   f"önceki çalışma CRITICAL (run {last.get('run_id','?')[:8]})")
        else:
            ck.add("monitor:unresolved", "OK", "çözülmemiş kritik yok")
    except OSError:
        ck.add("monitor:unresolved", "UNKNOWN", "events.jsonl yok")
    # monitor kendi staleness'i
    try:
        ts = int(open(LAST_OK).read().strip())
        age = now_ms - ts
        ck.add("monitor:heartbeat",
               "OK" if age <= STALE_HEARTBEAT_MS else "CRIT",
               f"son HEALTHY {age/60000:.0f} dk önce")
    except (OSError, ValueError):
        ck.add("monitor:heartbeat", "UNKNOWN", "last_success_ts yok (ilk çalışma)")
    # 21 — operatör e-posta alarm kanalı (onaylı kurulum; kimlik operatör
    # eliyle girilene kadar pasif — uydurulmaz, tahmin üretilmez).
    # 2026-12-11 operatör kararı: SMTP TAMAMEN İPTAL — iptal işareti
    # (ALERT_CHANNEL=CANCELLED) varsa kanal eksikliği arıza DEĞİLDİR (NA);
    # işaret yoksa ve kimlik yoksa UNKNOWN görünür kalır (kurulum bekleniyor).
    if alert_channel_cancelled():
        ck.add("alert:kanal", "NA",
               "operatör kararı: alarm kanalı İPTAL (SMTP kurulmayacak) — "
               "gerçek arızalar diğer denetimlerden görünür")
    elif load_alert_env():
        ck.add("alert:kanal", "OK", "SMTP kanal AKTİF")
    else:
        ck.add("alert:kanal", "UNKNOWN",
               "INACTIVE — alert.env kimlik bekleniyor (operatör)")
    return keys


def safe_stop(run_id, crits, now_ms):
    """Kritik ihlalde YALNIZCA yeni girişleri durdur (§5).
    Açık pozisyon/stop/exit akışına dokunma (§6/§7)."""
    reason = (f"monitor {run_id[:8]}: " + "; ".join(
        f"{c[0]}={c[2]}" for c in crits))[:400]
    acts = []
    for args in (["pause", "--db", DB, "--reason", reason],
                 ["entry-auth", "revoke", "--db", DB, "--reason", reason]):
        try:
            r = subprocess.run(
                [os.path.join(REPO, "venv/bin/python"),
                 os.path.join(REPO, "canary_control.py")] + args,
                capture_output=True, text=True, timeout=60, cwd=REPO)
            acts.append({"cmd": args[0], "rc": r.returncode,
                         "out": (r.stdout or "").strip()[:200]})
        except subprocess.SubprocessError as e:
            acts.append({"cmd": args[0], "rc": -1, "out": repr(e)[:120]})
    return acts


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--check-only", action="store_true",
                    help="kritik olsa bile durdurma yapma")
    ap.add_argument("--test-alert", action="store_true",
                    help="operatör test e-postası gönder (kanal doğrulama)")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    # --test-alert: kanalın operatöre ulaştığını doğrulama (kontrol
    # döngüsünden BAĞIMSIZ; yalnız operatör elle çalıştırır)
    if args.test_alert:
        if alert_channel_cancelled():
            # 2026-12-11 operatör kararı: SMTP iptal — gönderim YOK; bu
            # beklenen durum, hata DEĞİL (başarısızlık taklidi yapılmaz)
            print("TEST-ALERT: KANAL İPTAL — operatör kararı (SMTP yok); "
                  "e-posta GÖNDERİLMEDİ. Gerçek arızalar monitor "
                  "denetimlerinden ve journalctl'ten görünür.")
            return 0
        cfg = load_alert_env()
        if not cfg:
            print("TEST-ALERT: KANAL INACTIVE — alert.env kimlik bekleniyor")
            return 1
        r = send_alert(cfg, "CANARY monitor TEST bildirimi",
                       "Bu bir TEST e-postasıdır (canary_monitor "
                       "--test-alert). Kanal çalışıyor: operatöre "
                       "bildirimler ulaşacak.\n"
                       f"VPS zamanı: {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}")
        print(f"TEST-ALERT: sent={r['sent']} err={r['err']}")
        return 0 if r["sent"] else 2

    os.makedirs(LOG_DIR, exist_ok=True)
    lk = open(LOCK, "w")
    try:
        fcntl.flock(lk, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        print("MONITOR-BUSY: başka bir monitor çalışıyor — çık")
        return 0

    run_id = str(uuid.uuid4())
    now_ms = int(time.time() * 1000)
    ck = Check()
    # run_checks yan etkisiyle ck'yı doldurur; döndürdüğü duruş anahtarları
    # yalnız kendi içindeki baseline-sapma kontrollerinde kullanılır
    # (2026-12-14 lint taraması: ölü atama kaldırıldı)
    run_checks(ck, now_ms)
    verdict = ck.verdict
    actions = []
    alert_result = None
    if verdict == "CRITICAL" and not args.check_only:
        actions = safe_stop(run_id, ck.criticals, now_ms)
        # operatör e-posta bildirimi (kanal aktifse; hata ana akışı
        # etkilemez — durdurma zaten yapıldı)
        cfg = load_alert_env()
        if cfg:
            body = (f"CANARY monitor CRITICAL — {time.strftime('%Y-%m-%d %H:%M:%SZ', time.gmtime())}\n"
                    f"run: {run_id}\n\nKRİTİK KONTROLLER:\n"
                    + "\n".join(f"  - {c[0]}: {c[2]}" for c in ck.criticals)
                    + "\n\nYAPILAN GÜVENLİ DURDURMA (yalnız yeni girişler):\n"
                    + "\n".join(f"  - {a['cmd']}: rc={a['rc']}" for a in actions)
                    + "\n\nPozisyon/stop/exit akışına DOKUNULMADI. "
                      "Yeniden giriş yalnız operatör onayıyla.")
            alert_result = send_alert(
                cfg, f"[CANARY] CRITICAL — güvenli durdurma ({run_id[:8]})",
                body)

    if verdict in ("HEALTHY", "DEGRADED", "CRITICAL"):
        # P0-B düzeltmesi (AŞAMA 2 madde 5, 2026-12-11): LAST_OK artık HER
        # tamamlanan koşuda yazılır (check-only dahil). Eski davranış
        # (yalnız HEALTHY/DEGRADED) heartbeat'i "son sorunsuz koşu"ya
        # bağlayıp kendini besleyen bir kaskad üretiyordu: bir CRITICAL
        # dizisi (ör. commit-pin bayatlaması) LAST_OK'u bayatlatıyor,
        # bayat heartbeat yeni CRITICAL ekliyor, kök neden çözülse bile
        # monitor kendini asla HEALTHY'ye çıkaramıyordu ve deploy aracının
        # 6. adımı timer'ı geri başlatamıyordu. Heartbeat'in işi MONİTÖR
        # CANLILIĞIDIR (koşu tamamlanıyor mu); çözülmemiş CRITICAL ayrıca
        # ve zaten monitor:unresolved (WARN) ile görünürdür.
        with open(LAST_OK, "w") as f:
            f.write(str(now_ms))

    rec = {"run_id": run_id, "ts": now_ms, "utc": time.strftime(
        "%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
           "verdict": verdict, "check_only": args.check_only,
           "checks": [{"name": n, "status": s, "detail": d}
                      for n, s, d in ck.results],
           "actions": actions, "alert": alert_result}
    with open(EVENTS, "a") as f:
        f.write(json.dumps(rec, ensure_ascii=False) + "\n")

    if args.json:
        print(json.dumps(rec, ensure_ascii=False))
    else:
        print(f"RUN {run_id} @ {rec['utc']} → {verdict}")
        for n, s, d in ck.results:
            print(f"  [{s:7}] {n}: {d}")
        for a in actions:
            print(f"  ACTION {a['cmd']} rc={a['rc']}: {a['out']}")
    return {"HEALTHY": 0, "DEGRADED": 1, "CRITICAL": 2}[verdict]


if __name__ == "__main__":
    sys.exit(main())
