"""canary_entry_auth.py — AŞAMA 5.5: bağımsız ENTRY yetkilendirmesi.

YENİ güvenlik katmanı (R2/R4/R6/R10/R11/R13). Mevcut kapıların
(ENTRY_PAUSE, HALT, yön kilitleri, risk/strateji son kapıları) ÜSTÜNE
pozitif yetki modeli ekler: yeni pozisyon açmak için operatörün AÇIK,
TTL sınırlı, süreç-örnekli GRANT'i gereklidir. EXIT/REDUCE/PROTECT/
EMERGENCY yolları bu depoya BAĞLI DEĞİLDİR (R7).

Tasarım sözleşmeleri:
  - GLOBAL_ENTRY_AUTHORIZED varsayılan DAİMA OFF: tablo yok / satır yok /
    şema yanlış / DB bozuk / okuma hatası / bütünlük uyuşmazlığı /
    instance eşleşmez / TTL geçmiş / iptal marker'ı var → OFF (R6).
  - Yetkiyi ON yapabilen TEK yol operatör CLI grant'ıdır (EntryAuthStore.
    grant). Startup/migration/config/env/brain ON YAPAMAZ (R6; migration
    satır ÜRETMEZ — R12).
  - TTL üst sınırı MAX_ENTRY_AUTH_TTL_SECONDS=7200; daha uzun KABUL
    EDİLMEZ (R6).
  - Grant süreç örneğine (boot_ms:pid) bağlıdır; runner restart'ı eski
    grant'i GEÇERSİZ kılar (R6).
  - Bütünlük: durum satırı HMAC-SHA256 etiketi taşır (stdlib hmac);
    anahtar DB'den AYRI dosyada (0600), Binance API anahtarıyla İLİŞKİSİZ
    (os.urandom ile üretilir). Anahtar yok/okunamaz → OFF (R6).
  - Revoke asimetrisi (R6): grant audit yazımı + integrity + atomik
    commit GEREKTİRİR (audit yazılamazsa RED); revoke önce OFF yazar,
    DB'ye bağımlı DEĞİLDİR — DB kilitliyse bağımsız iptal marker dosyası
    (<db>.entry-auth.revoke; atomik yazım + fsync). Marker her kararda
    kontrol edilir; revoke grant'ten ÖNCE gelirse grant iptal edilmiş
    sayılır (yeni grant yalnız YENİ operatör kararıyla mümkün).
  - Zaman güvenliği (R6): issued_at gelecekte (tolerans üstü) → RED;
    expires_at geçmiş → RED; now < issued_at - tolerans (saat geri
    sıçraması) → RED. Yalnız duvar saati kullanılabilir (süreçler arası
    monotonic karşılaştırılabilir değildir) — tolerans sabiti
    EA_CLOCK_TOLERANCE_MS.
  - Katı parser (R13): "0"/"1" dışındaki her değer (boş/boşluk/"true"/
    "false"/yanlış tip/None-olmayan-default) otomatik dönüştürülMEZ —
    UNKNOWN → RED. GLOBAL_ENTRY_AUTHORIZED için env/config/CLI flag ile
    ON yolu YOKTUR.
  - Audit (R10): append-only tablo + SQLite UPDATE/DELETE trigger'ları +
    SHA-256 hash zinciri. Grant satırları integrity etiketli. ENTRY
    kararları kapı vektörüyle kayda geçer (live_orders.jsonl + karar
    audit satırı). Secret LOGLANMAZ.

Emir sınıflandırma (R4): çağıran etiketine DEĞİL emir PARAMETRELERİNE
göre — closePosition=true → PROTECT; reduceOnly=true → REDUCE; ikisi de
yok → ENTRY (one-way modda reduce-only olmayan BUY/SELL exposure
artırabilir/ters geçebilir → konservatif ENTRY). Bilinmeyen → ENTRY.
"""

import fcntl
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
import time
import contextlib
from dataclasses import dataclass, field
from typing import Optional

# ---- R6 sabitleri ------------------------------------------------------------
MAX_ENTRY_AUTH_TTL_SECONDS = 7200          # üst sınır — daha uzun kabul edilmez
EA_CLOCK_TOLERANCE_MS = 300_000            # ±5dk saat toleransı (duvar saati)
EA_MIN_TTL_SECONDS = 1

# ---- durum kodları (EA_ = entry auth) ----------------------------------------
EA_AUTHORIZED = "AUTHORIZED"
EA_OFF_DEFAULT = "OFF_DEFAULT"             # satır yok / tablo yok → OFF
EA_REVOKED = "REVOKED"                     # iptal marker'ı / revoke yazımı
EA_TTL_EXPIRED = "TTL_EXPIRED"
EA_INSTANCE_MISMATCH = "INSTANCE_MISMATCH"
EA_INTEGRITY_FAIL = "INTEGRITY_FAIL"
EA_KEY_MISSING = "KEY_MISSING"
EA_DB_ERROR = "DB_ERROR"
EA_CLOCK_SKEW = "CLOCK_SKEW"               # issued_at gelecekte / saat geri
EA_SCHEMA_INVALID = "SCHEMA_INVALID"

# ---- R13 katı parser sonuçları -----------------------------------------------
FLAG_TRUE = "TRUE"
FLAG_FALSE = "FALSE"
FLAG_UNKNOWN = "UNKNOWN"


def parse_flag_strict(raw, *, missing=FLAG_FALSE):
    """R13: live_state tarzı '0'/'1' bayraklarının KATİ ayrıştırması.

    Yalnızca TAM OLARAK "0" ve "1" geçerlidir. None → missing (çağıranın
    belirttiği güvenli varsayılan); diğer HER değer (boş, boşluklu, "true",
    "True", "1.0", 1 sayısı, bool, ...) → UNKNOWN (otomatik dönüştürme YOK —
    karar tarafında RED)."""
    if raw is None:
        return missing
    if not isinstance(raw, str):
        return FLAG_UNKNOWN
    if raw == "1":
        return FLAG_TRUE
    if raw == "0":
        return FLAG_FALSE
    return FLAG_UNKNOWN


# ---- R4: emir sınıflandırıcısı ------------------------------------------------
ORDER_CLASS_ENTRY = "ENTRY"        # exposure artırabilir → yetki kapısına tabi
ORDER_CLASS_REDUCE = "REDUCE"      # reduceOnly çıkış/küçültme → bağımsız
ORDER_CLASS_PROTECT = "PROTECT"    # closePosition koruma → bağımsız


def classify_order(*, order_type=None, reduce_only=None, close_position=None,
                   algo=False):
    """Emir sınıfı YALNIZ parametrelerden (R4 — çağıran etiketine güvenme).

    closePosition=true → PROTECT (quantity/reduceOnly ASLA birlikte
    gönderilmez — Binance dokümante çakışma). reduceOnly=true → REDUCE.
    İkisi de yok → ENTRY: one-way modda reduce-only olmayan BUY/SELL
    mevcut pozisyonu azaltsa bile exposure ARTIRABİLİR veya ters geçebilir
    → konservatif ENTRY (yetki kapısına tabi). Bilinmeyen/yetersiz parametre
    → ENTRY (fail-closed). Algo (STOP_MARKET...) emri reduceOnly/
    closePosition TAŞIMIYORSA yine ENTRY kabul edilir (parametresiz
    STOP_MARKET yeni pozisyon açabilir)."""
    if close_position is True:
        return ORDER_CLASS_PROTECT
    if reduce_only is True:
        return ORDER_CLASS_REDUCE
    return ORDER_CLASS_ENTRY


# ---- R2: kapı vektörü ---------------------------------------------------------

GATE_ENTRY_PAUSE = "ENTRY_PAUSE_CLEAR"
GATE_GLOBAL_AUTH = "GLOBAL_ENTRY_AUTHORIZED"
GATE_DIRECTION = "DIRECTION_ENABLED"
GATE_HALT = "HALT_CLEAR"
GATE_RISK = "RISK_GATE_PASS"
GATE_STRATEGY = "STRATEGY_GATE_PASS"
GATE_FINAL = "FINAL_ENTRY_GATE_PASS"
ALL_GATES = (GATE_ENTRY_PAUSE, GATE_GLOBAL_AUTH, GATE_DIRECTION, GATE_HALT,
             GATE_RISK, GATE_STRATEGY, GATE_FINAL)

GATE_PASS = "PASS"
GATE_RED = "RED"
GATE_SKIPPED = "NOT_REACHED"       # yukarı akış RED'i nedeniyle değerlendirme


@dataclass
class GateRecord:
    gate: str
    result: str                     # PASS / RED / NOT_REACHED
    raw: object = None              # ham kaynak değeri
    source: str = ""                # okuma yeri (tablo/anahtar/satır)
    read_ts_ms: Optional[int] = None
    reason: str = ""


@dataclass
class GateDecision:
    allowed: bool
    records: list = field(default_factory=list)

    def reasons(self):
        return [f"{r.gate}:{r.reason}" for r in self.records
                if r.result == GATE_RED]

    def vector(self):
        """Denetim kaydı için kompakt vektör (ham değer + sonuç)."""
        return [{"gate": r.gate, "result": r.result, "raw": r.raw,
                 "reason": r.reason} for r in self.records]


def evaluate_state_gates(*, entry_pause_raw, auth_authorized, auth_code,
                         dir_enabled_raw, halt_state_raw, rm_status,
                         halt_active_value, now_ms, read_ts_ms=None,
                         dir_gate_applies=True):
    """R2: 4 durum kapısının KISA DEVRESİZ değerlendirilmesi.

    ENTRY_PAUSE_CLEAR, GLOBAL_ENTRY_AUTHORIZED, DIRECTION_ENABLED,
    HALT_CLEAR — biri RED olsa bile DİĞERLERİ DEĞERLENDİRİLİR ve vektöre
    yazılır (operatör tüm kapı durumunu tek kararda görür). Bilinmeyen/
    bozuk değer RED'dir (R13). risk/strateji/son kapılar yapısal olarak
    sıralıdır (boyutlama sonrası) — vektöre çağıran tarafça eklenir.

    dir_gate_applies=False: FLIP_ONLY kanonik politikada yön kilidi
    uygulanmaz (BLOK32 sözleşmesi — legacy davranış DEĞİŞMEZ); kapı
    kaydı bu durumda PASS + açıklama ile yazılır. GLOBAL_AUTH ve diğer
    kapılar YİNE uygulanır (yetki kapısı politika bayrağıyla atlanamaz)."""
    recs = []
    # 1) ENTRY_PAUSE — katı parser; eksik anahtar = "0" (BLOK30 varsayılanı)
    p = parse_flag_strict(entry_pause_raw, missing=FLAG_FALSE)
    recs.append(GateRecord(
        GATE_ENTRY_PAUSE,
        GATE_RED if p != FLAG_FALSE else GATE_PASS,
        raw=entry_pause_raw, source="live_state:entry_paused",
        read_ts_ms=read_ts_ms,
        reason=("ENTRY_PAUSED (operatör giriş duraklatması — mevcut "
                "pozisyon yönetimi ve çıkışlar çalışır)" if p == FLAG_TRUE
                else f"ENTRY_PAUSED (değer BİLİNMEYOR: {entry_pause_raw!r}"
                     " — RED)" if p == FLAG_UNKNOWN else "")))
    # 2) GLOBAL_ENTRY_AUTHORIZED — pozitif yetki; her RED kodu görünür
    recs.append(GateRecord(
        GATE_GLOBAL_AUTH,
        GATE_PASS if auth_authorized else GATE_RED,
        raw=auth_code, source="entry_auth_state",
        read_ts_ms=read_ts_ms,
        reason="" if auth_authorized else f"yetki YOK ({auth_code})"))
    # 3) DIRECTION_ENABLED — katı parser; eksik/"0"/bozuk = KAPALI
    if not dir_gate_applies:
        recs.append(GateRecord(
            GATE_DIRECTION, GATE_PASS, raw=None, source="policy:FLIP_ONLY",
            read_ts_ms=read_ts_ms,
            reason="FLIP_ONLY kanonik politika — yön kilidi uygulanmaz"))
    else:
        d = parse_flag_strict(dir_enabled_raw, missing=FLAG_FALSE)
        recs.append(GateRecord(
            GATE_DIRECTION,
            GATE_PASS if d == FLAG_TRUE else GATE_RED,
            raw=dir_enabled_raw, source="live_state:dir_enabled_*",
            read_ts_ms=read_ts_ms,
            reason=("" if d == FLAG_TRUE else
                    "DIRECTION_DISABLED (yön kilidi: canlı giriş KAPALI — "
                    "dir_enabled_* anahtarı '1' değil, fail-closed)"
                    if d == FLAG_FALSE else
                    f"DIRECTION_DISABLED (değer BİLİNMEYOR: "
                    f"{dir_enabled_raw!r} — RED)")))
    # 4) HALT_CLEAR — halt_state bilinmeyen değer ≠ aktif → RED (mevcut
    #    fail-closed semantiği korunur); rm.status HALTED → RED
    halt_red = (rm_status == "CANARY_RISK_HALTED"
                or halt_state_raw != halt_active_value)
    recs.append(GateRecord(
        GATE_HALT,
        GATE_RED if halt_red else GATE_PASS,
        raw={"halt_state": halt_state_raw, "rm_status": rm_status},
        source="live_state:halt_state + canary_state:status",
        read_ts_ms=read_ts_ms,
        reason="" if not halt_red else f"HALT ({rm_status}/{halt_state_raw})"))
    allowed = all(r.result == GATE_PASS for r in recs)
    return GateDecision(allowed, recs)


def evaluate_entry_allowed(records):
    """R2: nihai ENTRY_ALLOWED = TÜM kapılar PASS (kısa devre YOK —
    kayıtlar zaten hepsini içerir; NOT_REACHED kapılar RED sayılır)."""
    if len(records) < len(ALL_GATES):
        # eksik vektör → konservatif RED (kayıt kaybı gizlenMEZ)
        return False
    by = {r.gate: r for r in records}
    for g in ALL_GATES:
        if by.get(g) is None or by[g].result != GATE_PASS:
            return False
    return True


class EntryNotAuthorized(Exception):
    """Zorunlu submission geçidi reddi (R3) — emir GÖNDERİLMEZ."""

    def __init__(self, code, detail=""):
        self.code = code
        self.detail = detail
        super().__init__(f"ENTRY_NOT_AUTHORIZED {code} {detail}"[:300])


# ---- R6/R10/R11: yetkilendirme deposu -----------------------------------------

# Additive migration (R12): mevcut tablolar DEĞİŞMEZ; yeni tablolar
# CREATE IF NOT EXISTS; startup migration GRANT ÜRETMEZ (satır yazılmaz —
# satır yokluğu = OFF). Eski kod yeni şemayı görmez (sütunlarına dokunmaz).
AUTH_SCHEMA = """
CREATE TABLE IF NOT EXISTS entry_auth_state (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    authorized INTEGER NOT NULL DEFAULT 0,
    grant_id TEXT,
    nonce TEXT,
    operator TEXT,
    reason TEXT,
    issued_at_ms INTEGER,
    expires_at_ms INTEGER,
    process_instance TEXT,
    integrity_tag TEXT);
CREATE TABLE IF NOT EXISTS entry_auth_audit (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_ms INTEGER NOT NULL,
    action TEXT NOT NULL,
    operator TEXT,
    reason TEXT,
    grant_id TEXT,
    nonce TEXT,
    process_instance TEXT,
    old_value TEXT,
    new_value TEXT,
    result TEXT,
    gate_vector TEXT,
    prev_hash TEXT NOT NULL,
    hash TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS entry_auth_audit_no_update
BEFORE UPDATE ON entry_auth_audit
BEGIN SELECT RAISE(ABORT, 'entry_auth_audit append-only (UPDATE yasak)'); END;
CREATE TRIGGER IF NOT EXISTS entry_auth_audit_no_delete
BEFORE DELETE ON entry_auth_audit
BEGIN SELECT RAISE(ABORT, 'entry_auth_audit append-only (DELETE yasak)'); END;
CREATE TABLE IF NOT EXISTS live_phase_limits (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    phase_start_ms INTEGER NOT NULL,
    phase_end_ms INTEGER NOT NULL,
    max_new_entries INTEGER NOT NULL,
    max_cum_net_loss_usdt REAL NOT NULL,
    set_by TEXT,
    set_at_ms INTEGER,
    reason TEXT,
    integrity_tag TEXT);
CREATE TRIGGER IF NOT EXISTS live_phase_limits_no_delete
BEFORE DELETE ON live_phase_limits
BEGIN SELECT RAISE(ABORT, 'live_phase_limits DELETE yasak (P1 2026-12-11)'); END;
"""

STATE_COLS = ("authorized", "grant_id", "nonce", "operator", "reason",
              "issued_at_ms", "expires_at_ms", "process_instance",
              "integrity_tag")

# ---- canlı faz limitleri (Aşama 2 madde 8, 2026-12-11) ---------------------
# Operatörün ÜÇ değerini (talimat Aşama 7: bitiş tarihi, azami yeni işlem,
# azami kümülatif net kayıp) grant mekanizmasına bağlayan sözleşme.
# Limitler girilmeden grant RED (canary_control require_live_phase=yolu);
# faz aşımı yalnız YENİ GİRİŞİ durdurur — EXIT/REDUCE/PROTECT bağımsız.
LP_COLS = ("phase_start_ms", "phase_end_ms", "max_new_entries",
           "max_cum_net_loss_usdt", "set_by", "set_at_ms", "reason",
           "integrity_tag")

LP_NOT_SET = "LIVE_PHASE_NOT_SET"
LP_EXPIRED = "LIVE_PHASE_EXPIRED"
LP_MAX_ENTRIES = "LIVE_PHASE_MAX_ENTRIES"
LP_MAX_LOSS = "LIVE_PHASE_MAX_LOSS"
LP_DB_ERROR = "LIVE_PHASE_DB_ERROR"
LP_INTEGRITY_FAIL = "LIVE_PHASE_INTEGRITY_FAIL"
# P1 (bağımsız kabul denetimi 2026-12-11): grant AKTİFKEN limit satırının
# tanımsız olması (silme/DROP/kayıp) fail-open'di — kapı artık RED verir.
LP_LIMITS_MISSING = "LIVE_PHASE_LIMITS_MISSING"


def live_phase_fields_repr(*, phase_start_ms, phase_end_ms, max_new_entries,
                           max_cum_net_loss_usdt, set_by, set_at_ms, reason):
    """Canlı faz satırının kanonik temsili (integrity etiketi tek kaynağı)."""
    return json.dumps(
        [int(phase_start_ms), int(phase_end_ms), int(max_new_entries),
         float(max_cum_net_loss_usdt), str(set_by), int(set_at_ms),
         str(reason)],
        ensure_ascii=True, sort_keys=False, separators=(",", ":"))


def compute_live_phase_tag(key, *, phase_start_ms, phase_end_ms,
                           max_new_entries, max_cum_net_loss_usdt, set_by,
                           set_at_ms, reason):
    """Canlı faz satırı HMAC-SHA256 etiketi (grant durumuyla aynı anahtar)."""
    return hmac.new(
        key,
        live_phase_fields_repr(
            phase_start_ms=phase_start_ms, phase_end_ms=phase_end_ms,
            max_new_entries=max_new_entries,
            max_cum_net_loss_usdt=max_cum_net_loss_usdt, set_by=set_by,
            set_at_ms=set_at_ms, reason=reason).encode(),
        hashlib.sha256).hexdigest()


def evaluate_live_phase(limits, now_ms, entries_used, net_loss):
    """Saf karar işlevi — canlı faz limiti aşılırsa (False, kod, detay).

    limits: live_phase_status() dönüşü (dict) veya None (faz tanımsız).
    Tanımsız faz → (True, None, None): bu kapı sessiz (grant katmanı
    limitleri ZORUNLU kılar). Tanımlı fazda her değer eksikse RED
    (fail-closed — uydurulan değer YOK).
    """
    if limits is None:
        return True, None, None
    try:
        end = int(limits["phase_end_ms"])
        max_entries = int(limits["max_new_entries"])
        max_loss = float(limits["max_cum_net_loss_usdt"])
        start = int(limits["phase_start_ms"])
    except (KeyError, TypeError, ValueError):
        return False, LP_INTEGRITY_FAIL, "faz limit alanları eksik/bozuk"
    if now_ms > end:
        return False, LP_EXPIRED, (
            f"canlı faz son tarihi geçti (now {now_ms} > end {end})")
    if entries_used is None or net_loss is None:
        return False, LP_DB_ERROR, (
            "faz kullanımı hesaplanamıyor (mark/veri eksik) — fail-closed")
    if entries_used >= max_entries:
        return False, LP_MAX_ENTRIES, (
            f"faz işlem limiti: {entries_used} >= {max_entries}")
    if net_loss >= max_loss:
        return False, LP_MAX_LOSS, (
            f"faz kümülatif net kayıp sınırı: {net_loss:.4f} >= "
            f"{max_loss:.4f} USDT")
    if now_ms < start:
        return False, LP_EXPIRED, (
            f"faz başlangıcı gelecekte (now {now_ms} < start {start})")
    return True, None, None


def entry_auth_key_path(db_path):
    return str(db_path) + ".entry-auth.key"


def entry_auth_marker_path(db_path):
    return str(db_path) + ".entry-auth.revoke"


def entry_gate_lock_path(db_path):
    """canary_live.entry_gate ile AYNI kilit dosyası (dairesel import
    olmadan ortak flock protokolü — R3/R11 ortak süreçler arası kilit)."""
    return str(db_path) + ".entry-gate.lock"


@contextlib.contextmanager
def entry_gate_flock(db_path, timeout_s=None):
    """canary_live.entry_gate ile ÖZDEŞ protokol: aynı dosyaya flock.
    timeout dolarsa EntryNotAuthorized(EA_GATE_BUSY benzeri) DEĞİL —
    çağıranın yakalayacağı TimeoutError (grant/revoke tarafı); ENTRY
    zinciri zaten canary_live.entry_gate'i kullanır."""
    path = entry_gate_lock_path(db_path)
    f = open(path, "w")
    deadline = None if timeout_s is None else time.monotonic() + timeout_s
    try:
        while True:
            try:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if deadline is not None and time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"entry-gate kilidi {timeout_s}s içinde alınamadı: "
                        f"{path}")
                time.sleep(0.02)
        try:
            yield f
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    finally:
        f.close()


def _canonical_state_row(row):
    """HMAC etiketinin kanonik serileştirmesi (alan sırası sabit).

    integrity_tag KENDİSİ etiketin girdisi DEĞİLDİR (döngüsel) — yalnız
    8 değer alanı serileştirilir. grant() ile status() AYNI bu fonksiyonu
    kullanır (iki serileştirme birbirinden sapamaz)."""
    d = dict(zip(STATE_COLS, row))
    return state_fields_repr(d["authorized"], d["grant_id"], d["nonce"],
                             d["operator"], d["reason"], d["issued_at_ms"],
                             d["expires_at_ms"], d["process_instance"])


def state_fields_repr(authorized, grant_id, nonce, operator, reason,
                      issued_at_ms, expires_at_ms, process_instance):
    """Durum satırının etiketlenebilir kanonik temsili (tek kaynak)."""
    return json.dumps([authorized, grant_id, nonce, operator, reason,
                       issued_at_ms, expires_at_ms, process_instance],
                      ensure_ascii=True, sort_keys=False,
                      separators=(",", ":"))


def compute_state_tag(key, *, authorized, grant_id, nonce, operator, reason,
                      issued_at_ms, expires_at_ms, process_instance):
    """Durum satırı HMAC-SHA256 etiketi (stdlib; Binance anahtarından
    bağımsız os.urandom anahtarıyla)."""
    return hmac.new(
        key,
        state_fields_repr(authorized, grant_id, nonce, operator, reason,
                          issued_at_ms, expires_at_ms,
                          process_instance).encode(),
        hashlib.sha256).hexdigest()


def _audit_hash(prev_hash, ts_ms, action, grant_id, new_value, result):
    """SHA-256 hash zinciri adımı (R10) — alanlar kanonik sırayla."""
    payload = "|".join(str(x) for x in
                       (prev_hash, ts_ms, action, grant_id, new_value,
                        result))
    return hashlib.sha256(payload.encode()).hexdigest()


@dataclass
class AuthStatus:
    authorized: bool
    code: str
    detail: str = ""
    grant_id: Optional[str] = None
    expires_at_ms: Optional[int] = None
    remaining_ms: Optional[int] = None
    process_instance: Optional[str] = None


class EntryAuthStore:
    """GLOBAL_ENTRY_AUTHORIZED deposu — grant/revoke/status (R6).

    Tüm okuma/yazma KISA ÖMÜRLÜ bağlantıyla (R11 — paylaşılan cursor YOK).
    Yazma işlemleri BEGIN IMMEDIATE tek transaction; grant/revoke ortak
    entry-gate flock'u ALTINDA çağrılır (çağıranın sorumluluğu — CLI ve
    canary_live aynı kilidi kullanır)."""

    def __init__(self, db_path, now_ms=None):
        self.db_path = str(db_path)
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))

    # ---- anahtar dosyası (HMAC; Binance anahtarıyla İLİŞKİSİZ) -------------
    def _load_key(self):
        """HMAC anahtarı — yok/okunamaz → None (→ OFF). Üretim YALNIZ
        grant yolunda (karar yolunda anahtar ÜRETİLMEZ)."""
        path = entry_auth_key_path(self.db_path)
        try:
            with open(path, "rb") as f:
                return f.read()
        except OSError:
            return None

    def _ensure_key(self):
        """Grant yolu: anahtar yoksa os.urandom(32) ile ÜRET (0600).
        Binance API anahtarı/secret'i bu dosyaya ASLA yazılmaz."""
        path = entry_auth_key_path(self.db_path)
        key = self._load_key()
        if key:
            return key
        key = secrets.token_bytes(32)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            os.write(fd, key)
            os.fsync(fd)
        finally:
            os.close(fd)
        os.chmod(path, 0o600)      # umask bağımsız garantili mod
        return key

    # ---- şema (additive + idempotent; grant ÜRETMEZ) ------------------------
    def ensure_schema(self):
        db = sqlite3.connect(self.db_path, timeout=30)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript(AUTH_SCHEMA)
            db.commit()
        finally:
            db.close()

    # ---- okuma (karar yolu — HER hata OFF) -----------------------------------
    def _read_state_row(self, db):
        try:
            row = db.execute(
                "SELECT authorized, grant_id, nonce, operator, reason,"
                " issued_at_ms, expires_at_ms, process_instance,"
                " integrity_tag FROM entry_auth_state WHERE singleton=1"
            ).fetchone()
        except sqlite3.Error as e:
            # E2/T9 ayrımı (AŞAMA 5.5): tablo YOKLUĞU ilk-dağıtım durumu
            # (OFF_DEFAULT); BOZUK/OKUNAMAYAN DB ve eksik sütun ayrı
            # kodlarla görünür — üçü de OFF (fail-closed), fark yalnız
            # teşhis amaçlı.
            msg = str(e)
            if "no such table" in msg:
                return None
            if "no such column" in msg:
                return "SCHEMA_INVALID"
            return "DB_ERROR"
        if row is None:
            return None
        if len(row) != len(STATE_COLS):
            return "SCHEMA_INVALID"
        return row

    def current_process_instance(self):
        """Çalışan uygulamanın süreç örneği (live_state; LiveCanary
        __init__ yazar). Okunamazsa None → grant RED / karar OFF."""
        try:
            db = sqlite3.connect(
                f"file:{self.db_path}?mode=ro", uri=True, timeout=10)
            try:
                row = db.execute(
                    "SELECT value FROM live_state WHERE"
                    " key='entry_auth_instance'").fetchone()
                return row[0] if row else None
            finally:
                db.close()
        except sqlite3.Error:
            return None

    def status(self, now_ms=None, process_instance=None):
        """Karar yolu: her başarısızlık OFF (fail-closed). Marker → OFF."""
        now = now_ms if now_ms is not None else self._now_ms()
        # 1) iptal marker'ı (DB'den bağımsız revoke kanalı)
        if os.path.exists(entry_auth_marker_path(self.db_path)):
            return AuthStatus(False, EA_REVOKED,
                              "iptal marker dosyası var (bağımsız revoke)")
        # 2) DB okuma — hata OFF
        try:
            db = sqlite3.connect(
                f"file:{self.db_path}?mode=ro", uri=True, timeout=10)
        except sqlite3.Error as e:
            return AuthStatus(False, EA_DB_ERROR, str(e)[:120])
        try:
            row = self._read_state_row(db)
        finally:
            db.close()
        if row == "SCHEMA_INVALID":
            return AuthStatus(False, EA_SCHEMA_INVALID, "şema uyuşmaz")
        if row == "DB_ERROR":
            return AuthStatus(False, EA_DB_ERROR,
                              "yetki tablosu okunamadı (DB bozuk/kilitli)")
        if row is None:
            return AuthStatus(False, EA_OFF_DEFAULT, "grant satırı yok")
        (authorized, grant_id, nonce, operator, reason, issued_at,
         expires_at, inst, tag) = row
        if authorized != 1:
            return AuthStatus(False, EA_REVOKED if authorized == 0
                              else EA_SCHEMA_INVALID,
                              f"authorized={authorized!r}", grant_id)
        # 3) bütünlük — anahtar yok/etiket uyuşmaz → OFF
        key = self._load_key()
        if not key:
            return AuthStatus(False, EA_KEY_MISSING,
                              "HMAC anahtarı yok/okunamıyor", grant_id)
        calc = compute_state_tag(
            key, authorized=authorized, grant_id=grant_id, nonce=nonce,
            operator=operator, reason=reason, issued_at_ms=issued_at,
            expires_at_ms=expires_at, process_instance=inst)
        if not hmac.compare_digest(calc, str(tag or "")):
            return AuthStatus(False, EA_INTEGRITY_FAIL,
                              "durum satırı bütünlüğü BOZUK", grant_id)
        # 4) süreç örneği — restart sonrası eski grant geçersiz
        if process_instance is not None and inst != process_instance:
            return AuthStatus(False, EA_INSTANCE_MISMATCH,
                              f"grant {inst!r} != çalışan {process_instance!r}",
                              grant_id)
        # 5) zaman güvenliği — gelecek issued_at / TTL / geri sıçrama
        if not isinstance(issued_at, int) or not isinstance(expires_at, int):
            return AuthStatus(False, EA_SCHEMA_INVALID,
                              "zaman alanları geçersiz", grant_id)
        if issued_at > now + EA_CLOCK_TOLERANCE_MS:
            return AuthStatus(False, EA_CLOCK_SKEW,
                              f"issued_at gelecekte ({issued_at} > {now})",
                              grant_id)
        if now < issued_at - EA_CLOCK_TOLERANCE_MS:
            return AuthStatus(False, EA_CLOCK_SKEW,
                              f"saat geri sıçraması (now {now} << issued_at"
                              f" {issued_at})", grant_id)
        if now >= expires_at:
            return AuthStatus(False, EA_TTL_EXPIRED,
                              f"TTL doldu ({now} >= {expires_at})",
                              grant_id, expires_at, expires_at - now, inst)
        rem = expires_at - now
        return AuthStatus(True, EA_AUTHORIZED, "", grant_id, expires_at,
                          rem, inst)

    # ---- audit (append-only hash zinciri) -------------------------------------
    def _append_audit(self, db, *, ts_ms, action, operator, reason,
                      grant_id, nonce, process_instance, old_value,
                      new_value, result, gate_vector=None):
        """Tek transaction İÇİNDE çağrılır. Başarısızlık → exception
        (grant yolunda rollback → RED; R6: audit yazılamazsa grant AÇILMAZ)."""
        prev = db.execute(
            "SELECT hash FROM entry_auth_audit ORDER BY id DESC LIMIT 1"
        ).fetchone()
        prev_hash = prev[0] if prev else "0" * 64
        # hash, DB'ye YAZILAN serileştirme üzerinden hesaplanır —
        # verify_chain aynı JSON string'i okuyup yeniden hesaplar
        # (repr ≠ json; bu düzeltme olmadan her satır uyuşmazdı)
        new_value_json = json.dumps(new_value) \
            if new_value is not None else None
        h = _audit_hash(prev_hash, ts_ms, action, grant_id, new_value_json,
                        result)
        db.execute(
            "INSERT INTO entry_auth_audit (ts_ms, action, operator, reason,"
            " grant_id, nonce, process_instance, old_value, new_value,"
            " result, gate_vector, prev_hash, hash) VALUES"
            " (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ts_ms, action, str(operator or ""), str(reason or ""),
             grant_id, nonce, str(process_instance or ""),
             json.dumps(old_value) if old_value is not None else None,
             new_value_json,
             str(result or ""),
             json.dumps(gate_vector) if gate_vector is not None else None,
             prev_hash, h))
        return h

    def verify_chain(self):
        """Tam hash zinciri doğrulaması (status/arac yolu — karar başına
        DEĞİL: performans; karar yolu durum satırı HMAC'iyle korunur)."""
        try:
            db = sqlite3.connect(
                f"file:{self.db_path}?mode=ro", uri=True, timeout=10)
        except sqlite3.Error as e:
            return False, f"DB açılamadı: {e}"
        try:
            rows = db.execute(
                "SELECT id, ts_ms, action, grant_id, new_value, result,"
                " prev_hash, hash FROM entry_auth_audit ORDER BY id"
            ).fetchall()
        except sqlite3.Error as e:
            return False, f"audit okunamadı: {e}"
        finally:
            db.close()
        prev = "0" * 64
        for (rid, ts_ms, action, grant_id, new_value, result, ph, h) in rows:
            if ph != prev:
                return False, f"satır {rid}: prev_hash kopuk"
            calc = _audit_hash(ph, ts_ms, action, grant_id, new_value,
                               result)
            if not hmac.compare_digest(calc, str(h or "")):
                return False, f"satır {rid}: hash uyuşmaz"
            prev = h
        return True, f"{len(rows)} satır doğrulandı"

    # ---- grant (R6: audit + integrity + atomik commit; hepsi ya hiç) ---------
    def grant(self, *, operator, reason, ttl_seconds, process_instance,
              now_ms=None, timeout_s=120.0, require_live_phase=False):
        """Yetkiyi ON yapabilen TEK yol. Başarı şartları: süreç örneği
        biliniyor, TTL [1, 7200], şema hazır, anahtar üretilebildi, audit
        yazılabildi, integrity etiketi hesaplandı, atomik commit. Her
        başarısızlıkta durum DEĞİŞMEZ (RED). Marker varsa bu YENİ operatör
        kararıyla kaldırılır (eski grant zaten geçersizdi).

        require_live_phase=True (operatör CLI yolu): canlı faz limitleri
        (bitiş tarihi / azami yeni işlem / azami kümülatif net kayıp)
        tanımlı ve süresi dolmamış olmalıdır — limitler girilmeden grant
        RED (Aşama 2 madde 8). Test bataryasının mekanik grant koşuları
        (E14) bu önkoşulu kullanmaz; üretimde grant'ın TEK yolu CLI'dir
        (E6 statik garanti) ve CLI bu bayrağı AÇIK geçirir."""
        now = now_ms if now_ms is not None else self._now_ms()
        if not operator or not str(reason or "").strip():
            return {"ok": False, "error": "operator ve reason ZORUNLU"}
        if require_live_phase:
            lp = self.live_phase_status(now_ms=now)
            if lp is None:
                return {"ok": False,
                        "error": "canlı faz limitleri TANIMSIZ — "
                                 "canary_control live-phase set olmadan "
                                 "grant RED (Aşama 2 madde 8)"}
            if lp == "DB_ERROR" or lp == "SCHEMA_INVALID":
                return {"ok": False,
                        "error": f"canlı faz limitleri okunamadı ({lp}) — "
                                 "grant RED"}
            ok, code, detail = evaluate_live_phase(lp, now, 0, 0.0)
            if not ok and code != LP_MAX_ENTRIES and code != LP_MAX_LOSS:
                return {"ok": False,
                        "error": f"canlı faz limiti aşıldı ({code}): "
                                 f"{detail} — grant RED"}
        try:
            ttl = int(ttl_seconds)
        except (TypeError, ValueError):
            return {"ok": False, "error": f"ttl geçersiz: {ttl_seconds!r}"}
        if ttl < EA_MIN_TTL_SECONDS or ttl > MAX_ENTRY_AUTH_TTL_SECONDS:
            return {"ok": False,
                    "error": f"ttl {ttl} saniye [1,"
                             f"{MAX_ENTRY_AUTH_TTL_SECONDS}] dışında"}
        if not process_instance:
            return {"ok": False,
                    "error": "çalışan süreç örneği bilinmiyor "
                             "(runner ayakta değil?) — grant RED"}
        grant_id = "G" + secrets.token_hex(8)
        nonce = secrets.token_hex(16)
        issued_at = now
        expires_at = now + ttl * 1000
        try:
            self.ensure_schema()
            key = self._ensure_key()
        except OSError as e:
            return {"ok": False, "error": f"anahtar dosyası: {e}"}
        try:
            with entry_gate_flock(self.db_path, timeout_s=timeout_s):
                db = sqlite3.connect(self.db_path, timeout=30)
                try:
                    db.execute("PRAGMA journal_mode=WAL")
                    db.execute("BEGIN IMMEDIATE")
                    old = self._read_state_row(db)
                    old_val = (dict(zip(STATE_COLS, old))
                               if isinstance(old, tuple) else None)
                    db.execute("DELETE FROM entry_auth_state")
                    tag = compute_state_tag(
                        key, authorized=1, grant_id=grant_id, nonce=nonce,
                        operator=str(operator), reason=str(reason),
                        issued_at_ms=issued_at, expires_at_ms=expires_at,
                        process_instance=str(process_instance))
                    db.execute(
                        "INSERT INTO entry_auth_state (singleton,"
                        " authorized, grant_id, nonce, operator, reason,"
                        " issued_at_ms, expires_at_ms, process_instance,"
                        " integrity_tag) VALUES (1,1,?,?,?,?,?,?,?,?)",
                        (grant_id, nonce, str(operator), str(reason),
                         issued_at, expires_at, str(process_instance),
                         tag))
                    self._append_audit(
                        db, ts_ms=now, action="GRANT", operator=operator,
                        reason=reason, grant_id=grant_id, nonce=nonce,
                        process_instance=process_instance,
                        old_value=old_val,
                        new_value={"authorized": 1, "grant_id": grant_id,
                                   "expires_at_ms": expires_at},
                        result="OK")
                    db.commit()
                except Exception as e:
                    db.rollback()
                    return {"ok": False,
                            "error": f"grant transaction başarısız — "
                                     f"durum DEĞİŞMEDİ: {e}"}
                finally:
                    db.close()
                # yeni grant: iptal marker'ı KALDIR (taze operatör kararı)
                try:
                    mp = entry_auth_marker_path(self.db_path)
                    if os.path.exists(mp):
                        os.remove(mp)
                except OSError:
                    return {"ok": True, "grant_id": grant_id,
                            "expires_at_ms": expires_at,
                            "warning": "grant yazıldı ANCAK iptal marker'ı "
                                       "kaldırılamadı — status'u kontrol edin"}
        except TimeoutError as e:
            return {"ok": False, "error": f"kilit timeout: {e}"}
        return {"ok": True, "grant_id": grant_id,
                "expires_at_ms": expires_at, "ttl_seconds": ttl,
                "process_instance": process_instance}

    # ---- canlı faz limitleri (Aşama 2 madde 8, 2026-12-11) ------------------
    def live_phase_status(self, now_ms=None):
        """Canlı faz limitlerini oku (karar yolu — HER hata görünür).

        Dönüş: dict | None (tanımsız) | "DB_ERROR" | "SCHEMA_INVALID".
        Bütünlük: integrity_tag yeniden hesaplanıp karşılaştırılır —
        uyuşmazlıkta "SCHEMA_INVALID" (fail-closed)."""
        _ = now_ms  # okuma zamandan bağımsız; karar evaluate_live_phase'da
        # DB dosyası yoksa limitler hiç yazılmamıştır → TANIMSIZ (None).
        # (mode=ro mevcut olmayan dosyayı yaratmaz; bağlantı hatası verir.)
        if not os.path.exists(self.db_path):
            return None
        try:
            db = sqlite3.connect(
                f"file:{self.db_path}?mode=ro", uri=True, timeout=10)
            try:
                row = db.execute(
                    "SELECT phase_start_ms, phase_end_ms, max_new_entries,"
                    " max_cum_net_loss_usdt, set_by, set_at_ms, reason,"
                    " integrity_tag FROM live_phase_limits"
                    " WHERE singleton=1").fetchone()
            finally:
                db.close()
        except sqlite3.Error as e:
            msg = str(e)
            if "no such table" in msg:
                return None
            return "DB_ERROR"
        if row is None:
            return None
        if len(row) != len(LP_COLS):
            return "SCHEMA_INVALID"
        (start, end, max_entries, max_loss, set_by, set_at, reason,
         tag) = row
        key = self._load_key()
        if not key:
            return "SCHEMA_INVALID"      # etiket doğrulanamaz → fail-closed
        expected = compute_live_phase_tag(
            key, phase_start_ms=start, phase_end_ms=end,
            max_new_entries=max_entries, max_cum_net_loss_usdt=max_loss,
            set_by=set_by, set_at_ms=set_at, reason=reason)
        if not hmac.compare_digest(str(tag or ""), expected):
            return "SCHEMA_INVALID"
        return {"phase_start_ms": int(start), "phase_end_ms": int(end),
                "max_new_entries": int(max_entries),
                "max_cum_net_loss_usdt": float(max_loss),
                "set_by": set_by, "set_at_ms": set_at, "reason": reason}

    def set_live_phase(self, *, phase_end_ms, max_new_entries,
                       max_cum_net_loss_usdt, operator, reason,
                       now_ms=None, timeout_s=120.0):
        """Canlı faz limitlerini YAZAN tek yol (operatör CLI).

        Doğrulama: bitiş gelecekte; azami işlem >= 1; azami kayıp > 0.
        Başarısızlıkta satır DEĞİŞMEZ (RED). Audit'e LIVE_PHASE_SET yazılır.
        Bu yöntem grant ÜRETMEZ; yalnızca grant'ın önkoşul verisini yazar."""
        now = now_ms if now_ms is not None else self._now_ms()
        if not operator or not str(reason or "").strip():
            return {"ok": False, "error": "operator ve reason ZORUNLU"}
        try:
            end = int(phase_end_ms)
            max_entries = int(max_new_entries)
            max_loss = float(max_cum_net_loss_usdt)
        except (TypeError, ValueError):
            return {"ok": False,
                    "error": "limit değerleri sayı değil"}
        if end <= now:
            return {"ok": False,
                    "error": f"bitiş tarihi geçmişte ({end} <= now {now})"}
        if max_entries < 1:
            return {"ok": False,
                    "error": f"azami yeni işlem >= 1 olmalı ({max_entries})"}
        if not (max_loss > 0):
            return {"ok": False,
                    "error": f"azami kümülatif net kayıp > 0 olmalı "
                             f"({max_loss})"}
        start = now
        try:
            self.ensure_schema()
            key = self._ensure_key()
        except OSError as e:
            return {"ok": False, "error": f"anahtar dosyası: {e}"}
        tag = compute_live_phase_tag(
            key, phase_start_ms=start, phase_end_ms=end,
            max_new_entries=max_entries, max_cum_net_loss_usdt=max_loss,
            set_by=str(operator), set_at_ms=now, reason=str(reason))
        try:
            with entry_gate_flock(self.db_path, timeout_s=timeout_s):
                db = sqlite3.connect(self.db_path, timeout=30)
                try:
                    db.execute("PRAGMA journal_mode=WAL")
                    db.execute("BEGIN IMMEDIATE")
                    old = db.execute(
                        "SELECT phase_start_ms, phase_end_ms,"
                        " max_new_entries, max_cum_net_loss_usdt, set_by,"
                        " set_at_ms, reason FROM live_phase_limits"
                        " WHERE singleton=1").fetchone()
                    old_val = dict(zip(LP_COLS[:-1], old)) if old else None
                    # P1 (denetim 2026-12-11): DELETE+INSERT yerine upsert —
                    # live_phase_limits_no_delete trigger'ı meşru yazımı
                    # engellemez, doğrudan DELETE tahrifi ABORT olur.
                    db.execute(
                        "INSERT INTO live_phase_limits (singleton,"
                        " phase_start_ms, phase_end_ms, max_new_entries,"
                        " max_cum_net_loss_usdt, set_by, set_at_ms, reason,"
                        " integrity_tag) VALUES (1,?,?,?,?,?,?,?,?)"
                        " ON CONFLICT(singleton) DO UPDATE SET"
                        " phase_start_ms=excluded.phase_start_ms,"
                        " phase_end_ms=excluded.phase_end_ms,"
                        " max_new_entries=excluded.max_new_entries,"
                        " max_cum_net_loss_usdt=excluded.max_cum_net_loss_usdt,"
                        " set_by=excluded.set_by, set_at_ms=excluded.set_at_ms,"
                        " reason=excluded.reason,"
                        " integrity_tag=excluded.integrity_tag",
                        (start, end, max_entries, max_loss, str(operator),
                         now, str(reason), tag))
                    self._append_audit(
                        db, ts_ms=now, action="LIVE_PHASE_SET",
                        operator=operator, reason=reason,
                        grant_id=None, nonce=None, process_instance=None,
                        old_value=old_val,
                        new_value={"phase_end_ms": end,
                                   "max_new_entries": max_entries,
                                   "max_cum_net_loss_usdt": max_loss},
                        result="OK")
                    db.commit()
                except Exception as e:
                    db.rollback()
                    return {"ok": False,
                            "error": f"live-phase transaction başarısız — "
                                     f"satır DEĞİŞMEDİ: {e}"}
                finally:
                    db.close()
        except TimeoutError as e:
            return {"ok": False, "error": f"kilit timeout: {e}"}
        return {"ok": True, "phase_start_ms": start, "phase_end_ms": end,
                "max_new_entries": max_entries,
                "max_cum_net_loss_usdt": max_loss}

    # ---- revoke (R6: grant'ten ÖNCE gelirse kazanır; DB'ye bağımlı DEĞİL) ----
    def revoke(self, *, operator, reason, now_ms=None, timeout_s=120.0):
        """Önce OFF, sonra audit. DB yazılamazsa bağımsız marker dosyası
        (atomik yazım + fsync) — revoke DB kilitliyken de ÇALIŞIR."""
        now = now_ms if now_ms is not None else self._now_ms()
        if not str(reason or "").strip():
            return {"ok": False, "error": "reason ZORUNLU"}
        try:
            with entry_gate_flock(self.db_path, timeout_s=timeout_s):
                try:
                    db = sqlite3.connect(self.db_path, timeout=30)
                except sqlite3.Error:
                    db = None
                if db is not None:
                    try:
                        db.execute("PRAGMA journal_mode=WAL")
                        db.execute("BEGIN IMMEDIATE")
                        old = self._read_state_row(db)
                        old_val = (dict(zip(STATE_COLS, old))
                                   if isinstance(old, tuple) else None)
                        db.execute("DELETE FROM entry_auth_state")
                        db.execute(
                            "INSERT INTO entry_auth_state (singleton,"
                            " authorized) VALUES (1, 0)")
                        self._append_audit(
                            db, ts_ms=now, action="REVOKE",
                            operator=operator, reason=reason,
                            grant_id=(old_val or {}).get("grant_id"),
                            nonce=None, process_instance=None,
                            old_value=old_val,
                            new_value={"authorized": 0}, result="OK")
                        db.commit()
                        db.close()
                        self._write_marker(now, operator, reason, "DB+marker")
                        return {"ok": True, "channel": "db+marker"}
                    except Exception:
                        try:
                            db.rollback()
                        except Exception:
                            pass
                        try:
                            db.close()
                        except Exception:
                            pass
                # DB yazılamadı → yalnız marker (bağımsız kanal)
                self._write_marker(now, operator, reason, "marker-only")
                return {"ok": True, "channel": "marker-only"}
        except TimeoutError:
            # kilit alınamadı (giriş zinciri uzun sürüyor) → marker YINE
            # yazılır: revoke beklemek ZORUNDA DEĞİL, giriş zincirinin
            # submission geçidi marker'ı görür (R6: revoke kazanır)
            self._write_marker(now, operator, reason, "marker-lock-timeout")
            return {"ok": True, "channel": "marker-lock-timeout"}

    def _write_marker(self, now, operator, reason, channel):
        """Bağımsız iptal marker'ı — atomik (tmp + rename) + fsync."""
        mp = entry_auth_marker_path(self.db_path)
        tmp = mp + ".tmp"
        payload = json.dumps({"ts_ms": now, "operator": str(operator or ""),
                              "reason": str(reason or ""),
                              "channel": channel})
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        try:
            os.write(fd, payload.encode())
            os.fsync(fd)
        finally:
            os.close(fd)
        os.replace(tmp, mp)

    # ---- karar audit kaydı (R10: ENTRY kararlarında kapı vektörü) ------------
    def audit_decision(self, *, allowed, gate_vector, symbol="",
                       direction=0, now_ms=None, operator=None):
        """ENTRY kararlarının kapı vektörüyle audit kaydı. Yazma hatası
        kararı DEĞİŞTİRMEZ (audit RED kaybını önlemek için best-effort —
        kararın kendisi live_orders.jsonl'a da yazılır)."""
        now = now_ms if now_ms is not None else self._now_ms()
        try:
            db = sqlite3.connect(self.db_path, timeout=30)
            try:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("BEGIN IMMEDIATE")
                self._append_audit(
                    db, ts_ms=now,
                    action="DECISION_ALLOW" if allowed else "DECISION_RED",
                    operator=operator or "engine", reason=None,
                    grant_id=None, nonce=None, process_instance=None,
                    old_value=None,
                    new_value={"symbol": symbol, "direction": direction},
                    result="ALLOW" if allowed else "RED",
                    gate_vector=gate_vector)
                db.commit()
            finally:
                db.close()
        except Exception:
            return False
        return True
