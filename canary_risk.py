"""canary_risk.py — BLOK27.3: bağımsız, merkezî Canary RiskManager.

Operatör onaylı KESİN sınırlar (2026-11-23 görev metni; BLOK29.1 güncellemesi
2026-11-25: pozisyon başına notional 50 → 100 USDT, diğerleri DEĞİŞMEDİ):
  MAX_OPEN_POSITIONS      = 2      # eş zamanlı açık pozisyon
  MAX_POSITION_NOTIONAL   = 100.0  # USDT, pozisyon NOTIONAL değeri (marjin DEĞİL)
  MAX_TOTAL_NOTIONAL      = 100.0  # USDT, toplam açık notional
  MAX_POSITION_NET_LOSS   = 5.0    # -5 USDT: o pozisyon için yeni risk YOK + güvenli çıkış
  MAX_CANARY_NET_LOSS     = 10.0   # -10 USDT: CANARY_RISK_HALTED (yalnız operatör sıfırlar)

Net zarar tanımı (görev §2): gerçekleşmiş PnL + gerçekleşmemiş PnL (Mark) +
açılış/kapanış komisyonları + funding ödemeleri.

Davranış kuralları (görev §2, 1-10):
  1. üçüncü pozisyon KESİNLİKLE reddedilir
  2-3. notional sınırları atomik ön-kontrolle uygulanır
  4. pozisyon net zararı -5'e ulaşınca o pozisyon için yeni risk durur,
     SAFE_EXIT bayrağı kalıcı olur (risk AZALTAN kapanışa izin verilir)
  5. toplam -10 → CANARY_RISK_HALTED; yeni pozisyon AÇILMAZ
  6. HALT otomatik sıfırlanamaz; yalnız operatör_onayı() ile
  7. restart/crash/DB hatası sayaçları SIFIRLAYAMAZ (durum SQLite'ta kalıcı)
  8. risk hesabı yapılamıyorsa emir YOK (fail-closed)
  9. risk azaltan kapanış, yeni pozisyon yasağından BAĞIMSIZ olarak devam eder
  10. kontroller emir öncesi ATOMİK olarak tekrar uygulanır (kilitle)

Mark fiyatı: REST_SAMPLED_MARK_PRICE (premiumIndex 5s örnekleme); stale
eşik MARK_STALE_S saniyedir — aşılırsa yeni emir reddedilir (fail-closed).
"""
import hashlib
import json
import os
import sqlite3
import threading
import time
from typing import Optional

MAX_OPEN_POSITIONS = 2
MAX_POSITION_NOTIONAL = 100.0       # BLOK29.1 (2026-11-25): 50 → 100
MAX_TOTAL_NOTIONAL = 100.0
# F3 (2026-12-25 — operatör onayı): risk bütçesi limitleri env ile
# ayarlanabilir (operatör kararı: HYP-031 arm'inde 5/10 → 10/20).
# Varsayılan DEĞİŞMEZ (5.0/10.0) — env yoksa legacy davranış birebir.
# Sapma belgesi: results/operator_waiver_hyp031_f1_f5b_f3_20261225.json.
MAX_POSITION_NET_LOSS = float(
    os.environ.get("CANARY_MAX_POSITION_NET_LOSS", "5.0"))
MAX_CANARY_NET_LOSS = float(
    os.environ.get("CANARY_MAX_CANARY_NET_LOSS", "10.0"))
MARK_STALE_S = 30.0          # REST örneklemesi için önceden belgelenmiş eşik

# SON DOĞRULAMA 2026-12-02 (P0): pozisyon zarar eşiklerinde kayan nokta
# temsil toleransı. position_net_loss() uPnL + komisyon + funding toplamı
# IEEE-754 ile hesaplanır; matematiksel olarak TAM -5,00 olan bir kayıp
# bazı boyutlarda (örn. 0.49 birim + 0.0245 komisyon) 4.999999999999999
# olarak temsil edilir ve düz `>= MAX_POSITION_NET_LOSS` karşılaştırması
# eşiği kaçırırdı (SAFE_EXIT ve aynı-sembol yeni risk yasağı tetiklenmezdi
# — kanıt: tests/test_position_loss_threshold_exact_20261202.py, düzeltme
# öncesi FAIL). Eşik DEĞERİ ve kayıp hesabı politikası DEĞİŞMEZ; yalnız
# karşılaştırma 1e-9 USDT toleransla yapılır: tam eşik her boyutta tetiklenir,
# tetikleme en fazla 1e-9 USDT ERKEN olabilir (temkinli yön — çıkış hiçbir
# koşulda geçleşmez; -4,99 gibi belirgin eşik-altı değerler etkilenmez).
_LOSS_EPS = 1e-9

# 2026-12-25 (sağlık taraması D5 — risk_events gürültüsü): operasyonel
# tekrar-gürültüsü üreten TÜRLERE ÖZEL (kind, detail) imza bastırması.
# Yalnız bu listedeki türler etkilenir; denetim/operatör türleri
# (ENTRY_PAUSED/RESUMED, PROTECTION_*, ENTRY_FILLED, OPERATOR_RESET…)
# her oluşumda yazılmaya DEVAM EDER. Bastırılan tekrarlar sayılır ve
# kalp atışında "(+N benzer olay bastırıldı)" özetiyle yazılır — bilgi
# kaybı YOK, yalnız satır hacmi azalır. Kalıp, kanıtlanmış
# POSITION_DRIFT imza+kalp-atışı deseninin (2026-11-29) genelleşmesi.
# Durum süreç belleğindedir: restartta ilk olay yine yazılır (güvenli
# yön — gözlemlenebilirlik asla kalıcı olarak kısılıp kalmaz).
# Ölçüm (2026-12-25): ENTRY_BLOCKED 41.729 / TF_GATE_PROVIDER_ERROR
# 53.958 / ENTRY_SOURCE_MISMATCH 2.656 / HYP031_WEEK_SLOT_SKIP ~375/gün
# satır üretiyordu; hepsi fail-closed blok notlarıdır, ses değil gürültü.
_EVENT_DEDUP_HEARTBEAT_S = {
    "ENTRY_BLOCKED": 1800,           # kapı blokları — 30 dk'da bir özet
    "HYP031_WEEK_SLOT_SKIP": 3600,   # churn koruması notu — 1 saatte bir
    "TF_GATE_PROVIDER_ERROR": 600,   # sağlayıcı hatası — 10 dk'da bir
    "ENTRY_SOURCE_MISMATCH": 600,    # kaynak uyumsuzluğu — 10 dk'da bir
}

STATUS_ACTIVE = "ACTIVE"
STATUS_HALTED = "CANARY_RISK_HALTED"

SCHEMA = """
CREATE TABLE IF NOT EXISTS canary_state (
    key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS positions (
    pos_id INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol TEXT NOT NULL, direction INTEGER NOT NULL,
    units REAL NOT NULL, entry_px REAL NOT NULL, entry_ts INTEGER NOT NULL,
    entry_comm REAL NOT NULL DEFAULT 0,
    -- AŞAMA 5.2 (GÖREV 8 P0 2026-12-02'den taşındı) — giriş komisyonu
    -- KAYNAK durumu:
    --   CONFIRMED : gerçek fill'lerden (entry_fills) doğrulandı, kesin değer
    --   UNKNOWN   : henüz doğrulanmadı; sayısal değer muhafazakâr TAHMİN
    --               (taker oranı × notional) — 0 YAZILMAZ (zarar alkalanmaz)
    --   ESTIMATED : doğrulama terminal olarak başarısız (USDT dışı komisyon
    --               varlığı / geçmiş bulunamadı) — tahmin kalıcı, emekli
    status TEXT NOT NULL DEFAULT 'OPEN',       -- OPEN / CLOSED / SAFE_EXIT
    exit_px REAL, exit_ts INTEGER, exit_comm REAL,
    exit_comm_status TEXT NOT NULL DEFAULT 'UNKNOWN',
    realized REAL NOT NULL DEFAULT 0,
    entry_comm_status TEXT NOT NULL DEFAULT 'UNKNOWN',
    -- AŞAMA 5.4: dinamik boyutlama (5.3) sözleşmesinin İCRA stop'una
    -- bağlandığı pozisyon-başı net stop-risk bütçesi (USDT). NULL = FIXED
    -- mod / eski satır → _place_protection MAX_POSITION_NET_LOSS kullanır
    -- (önceki davranış birebir). Dinamik modda = sizing'in
    -- effective_risk_usdt'si; HARD SINIR MAX_POSITION_NET_LOSS (aşılamaz).
    stop_risk_usdt REAL);
-- AŞAMA 5.2 (GÖREV 8 P0 2026-12-02'den taşındı) — fill kimliği üzerinden
-- idempotent giriş fill defteri: (order_id, trade_id) birincil anahtar →
-- aynı fill yeniden işlendiğinde İKİNCİ KEZ komisyon EKLENMEZ.
-- positions.entry_comm bu defterden HESAPLANAN tek değerle yazılır (net
-- zarara yalnız bir kez düşer — çift sayım kapalı).
CREATE TABLE IF NOT EXISTS entry_fills (
    order_id TEXT NOT NULL, trade_id TEXT NOT NULL,
    symbol TEXT, price REAL, qty REAL,
    commission REAL, commission_asset TEXT, ts INTEGER,
    PRIMARY KEY (order_id, trade_id));
CREATE TABLE IF NOT EXISTS funding (
    pos_id INTEGER NOT NULL, ts INTEGER NOT NULL, amount REAL NOT NULL,
    PRIMARY KEY (pos_id, ts));
CREATE TABLE IF NOT EXISTS exit_audit (
    pos_id INTEGER NOT NULL,
    exit_client_id TEXT NOT NULL,
    symbol TEXT,
    side TEXT,
    exit_reason TEXT,
    exchange_order_id TEXT,
    requested_qty REAL,
    executed_qty REAL,
    remaining_qty REAL,
    avg_exit_price REAL,
    realized_pnl REAL,
    commission REAL,
    funding REAL,
    net_realized_pnl REAL,
    created_at INTEGER,
    submitted_at INTEGER,
    confirmed_at INTEGER,
    final_state TEXT,
    PRIMARY KEY (pos_id, exit_client_id));
CREATE TABLE IF NOT EXISTS entry_comm_probe (
    pos_id INTEGER PRIMARY KEY,
    next_retry_at INTEGER NOT NULL DEFAULT 0,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    last_error_class TEXT,
    last_attempt_at INTEGER,
    terminal_status TEXT,
    terminal_reason TEXT,
    terminal_at INTEGER,
    claim_owner TEXT,
    claim_until INTEGER NOT NULL DEFAULT 0,
    last_success_at INTEGER);
CREATE TABLE IF NOT EXISTS entry_comm_probe_ip_budget (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts_ms INTEGER NOT NULL,
    weight INTEGER NOT NULL,
    owner TEXT,
    purpose TEXT);
CREATE INDEX IF NOT EXISTS ix_probe_ip_budget_ts
    ON entry_comm_probe_ip_budget(ts_ms);
CREATE TABLE IF NOT EXISTS entry_comm_probe_ip_meta (
    key TEXT PRIMARY KEY, value TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS marks (
    symbol TEXT PRIMARY KEY, mark_px REAL NOT NULL, ts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS risk_events (
    ts INTEGER NOT NULL, kind TEXT NOT NULL, detail TEXT);
"""


class OrderRejected(Exception):
    """Fail-closed ret — reason alanı insan-okur."""


class RiskManager:
    """Merkezî risk kapısı. Tüm emirler check_order()'dan geçer.

    thread-safe: tek process içinde eşzamanlı iki emir yarışı kilitle
    çözülür; kalıcılık SQLite (WAL) ile sağlanır.
    """

    def __init__(self, db_file: str):
        self._lock = threading.RLock()
        # _event imza-bastırma durumu (bkz _EVENT_DEDUP_HEARTBEAT_S) —
        # süreç belleği; restartta temiz başlar (ilk olay yine yazılır)
        self._event_dedup = {}
        self.db_file = db_file
        self.db = sqlite3.connect(db_file, check_same_thread=False)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(SCHEMA)
        self.db.commit()
        # AŞAMA 5.2 (GÖREV 8 P0'dan taşındı) — eski DB'ler için geçiş:
        # positions tablosu entry_comm_status sütununu taşımıyorsa ekle
        # (varsayılan UNKNOWN — eski satırların 0'lık entry_comm'i YENİDEN
        # YAZILMAZ/değiştirilMEZ; yalnız etiketlenir: kaynak bilinmiyor).
        # Yeni tablo entry_fills SCHEMA ile zaten oluşur (IF NOT EXISTS).
        try:
            self.db.execute("ALTER TABLE positions ADD COLUMN "
                            "entry_comm_status TEXT NOT NULL "
                            "DEFAULT 'UNKNOWN'")
            self.db.commit()
        except sqlite3.OperationalError:
            pass                      # sütun zaten var — değişiklik yok
        try:
            self.db.execute("ALTER TABLE positions ADD COLUMN "
                            "exit_comm_status TEXT NOT NULL "
                            "DEFAULT 'UNKNOWN'")
            self.db.commit()
        except sqlite3.OperationalError:
            pass                      # sütun zaten var — değişiklik yok
        # AŞAMA 5.4 — eski DB'ler için geçiş: positions tablosu
        # stop_risk_usdt sütununu taşımıyorsa ekle (NULL = FIXED mod;
        # eski satırlar DEĞİŞTİRİLMEZ — koruma bütçeleri özgün −5 sözleşmesi
        # ile kalır, yalnız dinamik modda açılan YENİ pozisyonlar değer yazar).
        try:
            self.db.execute("ALTER TABLE positions ADD COLUMN "
                            "stop_risk_usdt REAL")
            self.db.commit()
        except sqlite3.OperationalError:
            pass                      # sütun zaten var — değişiklik yok
        if self._get_state("status") is None:
            self._set_state("status", STATUS_ACTIVE)
        # B.1 İŞ 4: hesap-seviyesi CROSS risk kapısı (canary_account_risk_gate.
        # AccountRiskGate). None → kapı bağlı DEĞİL → check_order davranışı
        # DEĞİŞMEZ (geriye uyumlu). Runner kurulumda bağlar (operatör konfigi
        # yoksa kapı güvenli varsayılan BLOCK üretir).
        self.account_gate = None

    # ---- kalıcı durum -----------------------------------------------------
    def _get_state(self, key):
        # okuma yolları da kilide bağlı: risk+strateji thread'leri aynı
        # sqlite bağlantısını paylaşır (§4/§8 — eşzamanlı execute imleç
        # bozulması üretir); RLock reentrant → iç içe çağrı güvenli
        with self._lock:
            row = self.db.execute(
                "SELECT value FROM canary_state WHERE key=?",
                (key,)).fetchone()
            return row[0] if row else None

    def _set_state(self, key, value):
        with self._lock:
            self.db.execute("INSERT INTO canary_state VALUES (?,?) "
                            "ON CONFLICT(key) DO UPDATE "
                            "SET value=excluded.value",
                            (key, value))
            self.db.commit()

    @property
    def status(self):
        return self._get_state("status")

    def operator_reset(self):
        """HALT yalnızca AÇIK operatör onayıyla sıfırlanır (kural 6).
        Kod bu metodu otomatik ÇAĞIRMAZ; operatör aracıdır."""
        with self._lock:
            self._set_state("status", STATUS_ACTIVE)
            self._event("OPERATOR_RESET", "HALT operatör onayıyla sıfırlandı")

    def _event(self, kind, detail):
        now_ms = int(time.time() * 1000)
        dedup_s = _EVENT_DEDUP_HEARTBEAT_S.get(kind)
        if dedup_s is not None:
            # imza = tür + özgün detay özeti (bastırma eki imzayı bozmaz)
            sig = f"{kind}:{hashlib.sha256(str(detail).encode()).hexdigest()[:16]}"
            with self._lock:
                prev = self._event_dedup.get(sig)
                if prev is not None and (now_ms - prev[0]) < dedup_s * 1000:
                    self._event_dedup[sig] = (prev[0], prev[1] + 1)
                    return               # bastırıldı — sayıldı, yazılmadı
                suppressed = prev[1] if prev is not None else 0
                self._event_dedup[sig] = (now_ms, 0)
            if suppressed:
                detail = f"{detail} (+{suppressed} benzer olay bastırıldı)"
        with self._lock:
            self.db.execute("INSERT INTO risk_events VALUES (?,?,?)",
                            (now_ms, kind, detail))
            self.db.commit()

    # ---- piyasa verisi ----------------------------------------------------
    def update_mark(self, symbol, mark_px, ts_ms):
        with self._lock:
            self.db.execute(
                "INSERT INTO marks VALUES (?,?,?) ON CONFLICT(symbol) "
                "DO UPDATE SET mark_px=excluded.mark_px, ts=excluded.ts",
                (symbol, mark_px, ts_ms))
            self.db.commit()

    def _mark(self, symbol, now_ms):
        """Mark yoksa/stale ise None — hesap YAPILAMIYOR (fail-closed)."""
        with self._lock:
            row = self.db.execute(
                "SELECT mark_px, ts FROM marks WHERE symbol=?",
                (symbol,)).fetchone()
            if row is None:
                return None
            if (now_ms - row[1]) / 1000 > MARK_STALE_S:
                return None
            return row[0]

    # ---- pozisyon muhasebesi ----------------------------------------------
    def open_position(self, symbol, direction, notional, entry_px, now_ms,
                      entry_comm=0.0, entry_comm_status="UNKNOWN",
                      stop_risk_usdt=None):
        """check_order ile onaylanmış emrin sonucunu kaydeder.

        AŞAMA 5.2 (GÖREV 8 P0'dan taşındı): entry_comm artık KAYNAK
        etiketiyle yazılır (CONFIRMED/UNKNOWN/ESTIMATED — bkz. SCHEMA
        yorumu). Gerçek fill verisi yoksa çağıran 0 DEĞİL muhafazakâr
        tahmin yazar; 0 yazmak yasaklandı (zarar alkalanamaz).

        AŞAMA 5.4: stop_risk_usdt — dinamik boyutlama sözleşmesinin icra
        stop'una bağlanacağı pozisyon-başı net stop-risk bütçesi (USDT).
        None (varsayılan) = FIXED mod → _place_protection yalnız
        MAX_POSITION_NET_LOSS kullanır (önceki davranış birebir)."""
        with self._lock:
            units = notional / entry_px
            cur = self.db.execute(
                "INSERT INTO positions (symbol, direction, units, entry_px,"
                " entry_ts, entry_comm, entry_comm_status, stop_risk_usdt) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (symbol, direction, units, entry_px, now_ms, entry_comm,
                 entry_comm_status, stop_risk_usdt))
            self.db.commit()
            return cur.lastrowid

    def close_position(self, pos_id, exit_px, now_ms, exit_comm=0.0):
        """Risk AZALTAN işlem — HALT'ta da çağrılabilir (kural 9).

        AŞAMA 5.2 (GÖREV 8 P0'dan taşındı): kapanışta hâlâ UNKNOWN olan
        giriş komisyonu ESTIMATED'a emekli edilir (doğrulama penceresi
        kapandı — açık pozisyon döngüsü artık sorgulamaz; tahmin kalıcı
        ve ETİKETLİ kalır, sayısal değer DEĞİŞMEZ)."""
        with self._lock:
            pos = self._pos(pos_id)
            realized = (pos["direction"] * pos["units"] *
                        (exit_px - pos["entry_px"]))
            self.db.execute(
                "UPDATE positions SET status='CLOSED', exit_px=?, exit_ts=?,"
                " exit_comm=?, realized=?, "
                "entry_comm_status=CASE WHEN entry_comm_status='UNKNOWN' "
                "THEN 'ESTIMATED' ELSE entry_comm_status END "
                "WHERE pos_id=?",
                (exit_px, now_ms, exit_comm, realized, pos_id))
            self.db.commit()
            self.enforce(now_ms)
            return realized

    def note_entry_fill(self, order_id, trade_id, symbol=None, price=None,
                        qty=None, commission=None, commission_asset=None,
                        ts=None):
        """Fill kimliğiyle idempotent giriş fill kaydı (AŞAMA 5.2 — GÖREV
        8 P0'dan taşındı). (order_id, trade_id) birincil anahtar → INSERT
        OR IGNORE: aynı fill yeniden işlendiğinde İKİNCİ KEZ komisyon
        eklenmez. Dönüş: yeni satır yazıldıysa 1, zaten varsa 0."""
        with self._lock:
            # NOT: bu derlemede (Python 3.12.3/sqlite 3.45.1) INSERT
            # imlecinin rowcount'u -1 döner — güvenilir ayrım connection
            # total_changes deltasıyla kurulur (UPDATE rowcount güvenlidir)
            before = self.db.total_changes
            self.db.execute(
                "INSERT OR IGNORE INTO entry_fills (order_id, trade_id,"
                " symbol, price, qty, commission, commission_asset, ts) "
                "VALUES (?,?,?,?,?,?,?,?)",
                (str(order_id), str(trade_id), symbol, price, qty,
                 commission, commission_asset, ts))
            n = self.db.total_changes - before
            self.db.commit()
            return n

    def entry_fill_totals(self, order_id):
        """Emrin doğrulanmış fill toplamları: komisyon toplamı, miktar
        toplamı, satır sayısı, USDT-dışı varlık var mı."""
        with self._lock:
            row = self.db.execute(
                "SELECT COALESCE(SUM(commission),0), COALESCE(SUM(qty),0),"
                " COUNT(*), SUM(CASE WHEN commission_asset IS NOT NULL AND"
                " commission_asset!='USDT' THEN 1 ELSE 0 END) "
                "FROM entry_fills WHERE order_id=?",
                (str(order_id),)).fetchone()
            return {"commission": row[0], "qty": row[1], "fills": row[2],
                    "non_usdt": (row[3] or 0) > 0}

    def set_entry_comm(self, pos_id, comm, status, force=False):
        """Giriş komisyonunu kaynağıyla yazar (AŞAMA 5.2 — GÖREV 8 P0'dan
        taşındı). Korumalar:
          - CONFIRMED değer/konu ASLA ezilmez (force=False'ta) — yeniden
            doğrulama döngüsü kesin değeri bozamaz;
          - force=True yalnız kısmi-fill BÜYÜMESİ için: eski kesin kısım +
            yeni tahmin karışımı → UNKNOWN'a düşer, sonraki doğrulama
            döngüsü tüm fill'leri yeniden toplar."""
        with self._lock:
            if not force:
                cur = self.db.execute(
                    "UPDATE positions SET entry_comm=?, entry_comm_status=? "
                    "WHERE pos_id=? AND (entry_comm_status IS NULL OR "
                    "entry_comm_status!='CONFIRMED')",
                    (comm, status, pos_id))
            else:
                cur = self.db.execute(
                    "UPDATE positions SET entry_comm=?, entry_comm_status=? "
                    "WHERE pos_id=?", (comm, status, pos_id))
            self.db.commit()
            return cur.rowcount == 1

    def set_exit_comm(self, pos_id, comm, status, force=False):
        """Çıkış komisyonu KAYNAK durumuyla yaz (exit_comm_status):
        CONFIRMED = userTrades/yanıt kanıtı; UNKNOWN = taker tahmini;
        ESTIMATED = terminal tahmin (USDT dışı varlık/geçmiş yok).
        CONFIRMED değer force=False'ta ezilmez."""
        with self._lock:
            if not force:
                cur = self.db.execute(
                    "UPDATE positions SET exit_comm=?, exit_comm_status=? "
                    "WHERE pos_id=? AND (exit_comm_status IS NULL OR "
                    "exit_comm_status!='CONFIRMED')",
                    (comm, status, pos_id))
            else:
                cur = self.db.execute(
                    "UPDATE positions SET exit_comm=?, exit_comm_status=? "
                    "WHERE pos_id=?", (comm, status, pos_id))
            self.db.commit()
            return cur.rowcount == 1

    def note_exit_audit(self, pos_id, exit_client_id, **fields):
        """EXIT yaşam döngüsü audit satırını idempotent yaz (PK
        pos_id+exit_client_id). Yalnız verilen alanlar güncellenir —
        sonraki çağrılar önceki alanları silmez."""
        allowed = ("symbol", "side", "exit_reason", "exchange_order_id",
                   "requested_qty", "executed_qty", "remaining_qty",
                   "avg_exit_price", "realized_pnl", "commission", "funding",
                   "net_realized_pnl", "created_at", "submitted_at",
                   "confirmed_at", "final_state")
        vals = {k: fields[k] for k in allowed if k in fields}
        with self._lock:
            row = self.db.execute(
                "SELECT * FROM exit_audit WHERE pos_id=? AND "
                "exit_client_id=?", (pos_id, exit_client_id)).fetchone()
            if row is None:
                cols = ["pos_id", "exit_client_id"] + list(vals)
                self.db.execute(
                    "INSERT INTO exit_audit (" + ",".join(cols) + ") VALUES ("
                    + ",".join("?" * len(cols)) + ")",
                    (pos_id, exit_client_id, *vals.values()))
            elif vals:
                sets = ", ".join(f"{k}=?" for k in vals)
                self.db.execute(
                    f"UPDATE exit_audit SET {sets} WHERE pos_id=? AND "
                    "exit_client_id=?",
                    (*vals.values(), pos_id, exit_client_id))
            self.db.commit()

    def get_exit_audit(self, pos_id):
        with self._lock:
            self.db.row_factory = sqlite3.Row
            rows = self.db.execute(
                "SELECT * FROM exit_audit WHERE pos_id=? ORDER BY created_at",
                (pos_id,)).fetchall()
            return [dict(r) for r in rows]

    # ---- entry_comm_probe: kalici retry state + DB claim (2026-12-26) ------
    ENTRY_COMM_PROBE_CLAIM_TTL_MS = 120_000
    ENTRY_COMM_PROBE_BASE_RETRY_MS = 60_000
    ENTRY_COMM_PROBE_MAX_RETRY_MS = 6 * 3600_000

    def _probe_conn(self):
        import sqlite3 as _sq
        c = _sq.connect(self.db_file, timeout=30, isolation_level=None)
        c.row_factory = _sq.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA busy_timeout=30000")
        return c

    def probe_get(self, pos_id):
        with self._lock:
            self.db.row_factory = sqlite3.Row
            r = self.db.execute(
                "SELECT * FROM entry_comm_probe WHERE pos_id=?",
                (pos_id,)).fetchone()
            return dict(r) if r else None

    def probe_all(self):
        with self._lock:
            self.db.row_factory = sqlite3.Row
            return [dict(r) for r in self.db.execute(
                "SELECT * FROM entry_comm_probe ORDER BY pos_id")]

    def _probe_ensure(self, conn, pos_id, now_ms):
        conn.execute(
            "INSERT OR IGNORE INTO entry_comm_probe (pos_id, next_retry_at, "
            "attempt_count) VALUES (?,?,0)", (pos_id, int(now_ms)))

    def probe_claim(self, pos_id, owner, now_ms,
                    claim_ttl_ms=None):
        """Atomik DB claim (BEGIN IMMEDIATE — coklu proses guvenli).
        Kosullar: status UNKNOWN/ESTIMATED (CONFIRMED terminal; UNRECONCILABLE
        terminal); next_retry_at <= now; claim suresi dolmus.  Claim
        alinirsa {"claimed": True, "attempt_count": n}; degilse
        {"claimed": False, "reason": ...}.  expires_at gecince recovery
        mumkun (claim_until <= now yeniden claim edilebilir)."""
        ttl = (self.ENTRY_COMM_PROBE_CLAIM_TTL_MS
               if claim_ttl_ms is None else int(claim_ttl_ms))
        conn = self._probe_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            self._probe_ensure(conn, pos_id, now_ms)
            p = conn.execute(
                "SELECT * FROM entry_comm_probe WHERE pos_id=?",
                (pos_id,)).fetchone()
            pos = conn.execute(
                "SELECT entry_comm_status, status FROM positions WHERE pos_id=?",
                (pos_id,)).fetchone()
            if pos is None:
                conn.execute("ROLLBACK")
                return {"claimed": False, "reason": "no_position"}
            st = pos["entry_comm_status"] or "UNKNOWN"
            if st == "CONFIRMED":
                conn.execute("ROLLBACK")
                return {"claimed": False, "reason": "confirmed"}
            if p["terminal_status"]:
                conn.execute("ROLLBACK")
                return {"claimed": False,
                        "reason": "terminal:" + str(p["terminal_status"])}
            if int(p["next_retry_at"] or 0) > int(now_ms):
                conn.execute("ROLLBACK")
                return {"claimed": False, "reason": "not_due"}
            if p["claim_owner"] and int(p["claim_until"] or 0) > int(now_ms):
                conn.execute("ROLLBACK")
                return {"claimed": False, "reason": "claimed_by_other"}
            n = int(p["attempt_count"] or 0) + 1
            conn.execute(
                "UPDATE entry_comm_probe SET claim_owner=?, claim_until=?, "
                "attempt_count=?, last_attempt_at=? WHERE pos_id=?",
                (owner, int(now_ms) + ttl, n, int(now_ms), pos_id))
            conn.execute("COMMIT")
            return {"claimed": True, "attempt_count": n}
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            conn.close()

    def probe_cancel_claim(self, pos_id, owner, now_ms):
        """review fix: bir claim BUDGET DEFERRED nedeniyle hic islenmeyecekse
        claim'i geri al ve attempt_count'u ARTIRMAMA (basarisiz deneme
        sayilmaz — backoff uzamaz; pozisyon sonraki pass'te yeniden due)."""
        conn = self._probe_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            p = conn.execute(
                "SELECT * FROM entry_comm_probe WHERE pos_id=?",
                (pos_id,)).fetchone()
            if p is None or p["claim_owner"] != owner:
                conn.execute("ROLLBACK")
                return
            n = max(0, int(p["attempt_count"] or 0) - 1)
            conn.execute(
                "UPDATE entry_comm_probe SET claim_owner=NULL, "
                "claim_until=0, attempt_count=?, next_retry_at=?, "
                "last_error_class='BUDGET_DEFERRED' WHERE pos_id=?",
                (n, int(now_ms) - 1, pos_id))
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            conn.close()

    def probe_release(self, pos_id, owner, now_ms, error_class=None,
                      retry_delay_ms=None, terminal_status=None,
                      terminal_reason=None):
        """Claim'i bitir. error_class yoksa (basarili yol) claim serbest
        kalir; retry gerekirse next_retry_at = now + backoff yazilir.
        terminal_status verilirse terminal isaretlenir (UNRECONCILABLE)."""
        conn = self._probe_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            p = conn.execute(
                "SELECT * FROM entry_comm_probe WHERE pos_id=?",
                (pos_id,)).fetchone()
            if p is None:
                conn.execute("ROLLBACK")
                return
            if terminal_status:
                conn.execute(
                    "UPDATE entry_comm_probe SET claim_owner=NULL, "
                    "claim_until=0, terminal_status=?, terminal_reason=?, "
                    "terminal_at=?, last_error_class=? WHERE pos_id=?",
                    (terminal_status, terminal_reason, int(now_ms),
                     error_class, pos_id))
            else:
                att = int(p["attempt_count"] or 0)
                base = (self.ENTRY_COMM_PROBE_BASE_RETRY_MS
                        if retry_delay_ms is None else retry_delay_ms)
                delay = min(base * (2 ** max(0, att - 1)),
                            self.ENTRY_COMM_PROBE_MAX_RETRY_MS)
                conn.execute(
                    "UPDATE entry_comm_probe SET claim_owner=NULL, "
                    "claim_until=0, next_retry_at=?, last_error_class=?, "
                    "last_success_at=? WHERE pos_id=?",
                    (int(now_ms) + int(delay), error_class, int(now_ms)
                     if error_class is None else p["last_success_at"],
                     pos_id))
            conn.execute("COMMIT")
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            conn.close()

    def probe_due_ids(self, now_ms, limit=None):
        """next_retry_at <= now (veya hic satir yok) olan, terminal OLMAYAN
        ve CONFIRMED olmayan pozisyonlar; CLOSED-first, pos_id siralı."""
        q = ("SELECT p.pos_id FROM positions p LEFT JOIN entry_comm_probe "
             "e ON e.pos_id = p.pos_id WHERE "
             "(p.entry_comm_status IS NULL OR p.entry_comm_status IN "
             "('UNKNOWN','ESTIMATED')) AND e.terminal_status IS NULL "
             "AND COALESCE(e.next_retry_at, 0) <= ? "
             "ORDER BY CASE WHEN p.status='CLOSED' THEN 0 ELSE 1 END, "
             "p.pos_id")
        with self._lock:
            rows = self.db.execute(q, (int(now_ms),)).fetchall()
            return [r[0] for r in rows][:limit] if limit else [r[0] for r in rows]

    def probe_stats(self):
        with self._lock:
            self.db.row_factory = sqlite3.Row
            r = self.db.execute(
                "SELECT COUNT(*) n, SUM(attempt_count) att, "
                "SUM(CASE WHEN terminal_status IS NOT NULL THEN 1 ELSE 0 END) "
                "term FROM entry_comm_probe").fetchone()
            return dict(r) if r else {"n": 0, "att": 0, "term": 0}

    # ---- global (shared-IP) userTrades weight budget (2026-12-26) --------
    # Per-process livestate window was NOT atomic across processes: two
    # workers each kept their own window -> combined weight could exceed
    # the shared IP budget. These methods use a DB table + BEGIN IMMEDIATE
    # so ALL workers on the same IP/DB share ONE rolling window.
    def probe_ip_budget_state(self, now_ms, window_ms=60_000):
        with self._lock:
            self.db.row_factory = sqlite3.Row
            rows = self.db.execute(
                "SELECT ts_ms, weight FROM entry_comm_probe_ip_budget "
                "WHERE ts_ms > ? ORDER BY ts_ms",
                (int(now_ms) - int(window_ms),)).fetchall()
            used = sum(int(r["weight"]) for r in rows)
            meta = {r["key"]: r["value"] for r in self.db.execute(
                "SELECT key, value FROM entry_comm_probe_ip_meta")}
            return {"used": used, "rows": len(rows), "meta": meta}

    def probe_ip_used_weight_header(self, now_ms, window_ms=60_000):
        """Last X-MBX-USED-WEIGHT-1M header (if fresh) — shared IP telemetry.
        Returns int or None. None -> header unavailable/old (safe: budget
        rules still apply; see probe_ip_budget_state)."""
        with self._lock:
            self.db.row_factory = sqlite3.Row
            r = self.db.execute(
                "SELECT value FROM entry_comm_probe_ip_meta WHERE key=?",
                ("last_used_weight_1m",)).fetchone()
            t = self.db.execute(
                "SELECT value FROM entry_comm_probe_ip_meta WHERE key=?",
                ("last_used_weight_ts_ms",)).fetchone()
            if r is None or t is None:
                return None
            try:
                ts = int(t["value"])
                if int(now_ms) - ts > int(window_ms):
                    return None
                return int(r["value"])
            except (TypeError, ValueError):
                return None

    def probe_ip_note_used_weight(self, used_weight_1m, now_ms):
        if used_weight_1m is None:
            return
        with self._lock:
            self.db.execute(
                "INSERT INTO entry_comm_probe_ip_meta (key, value) VALUES "
                "(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                ("last_used_weight_1m", str(int(used_weight_1m))))
            self.db.execute(
                "INSERT INTO entry_comm_probe_ip_meta (key, value) VALUES "
                "(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                ("last_used_weight_ts_ms", str(int(now_ms))))
            self.db.commit()

    def probe_ip_reserve(self, now_ms, weight, owner,
                         budget_60s, window_ms=60_000,
                         header_weight=None, header_hard_cap=None):
        """Atomically reserve `weight` from the SHARED rolling-60s window.
        All workers on this DB/IP serialise via BEGIN IMMEDIATE -> combined
        weight never exceeds budget_60s. Header telemetry (X-MBX-USED-WEIGHT-1M)
        if >= header_hard_cap defers (safe). Returns {"reserved": bool,
        "used": n, "reason": ...}."""
        conn = self._probe_conn()
        try:
            conn.execute("BEGIN IMMEDIATE")
            lo = int(now_ms) - int(window_ms)
            conn.execute(
                "DELETE FROM entry_comm_probe_ip_budget WHERE ts_ms <= ?",
                (lo,))
            used = conn.execute(
                "SELECT COALESCE(SUM(weight),0) FROM entry_comm_probe_ip_budget "
                "WHERE ts_ms > ?", (lo,)).fetchone()[0]
            # review fix: re-read the shared header telemetry inside the
            # exclusive transaction (a concurrent worker may have written a
            # fresh high X-MBX-USED-WEIGHT-1M since pass start).
            if header_hard_cap is not None:
                try:
                    rw = conn.execute(
                        "SELECT value FROM entry_comm_probe_ip_meta WHERE "
                        "key='last_used_weight_1m'").fetchone()
                    rt = conn.execute(
                        "SELECT value FROM entry_comm_probe_ip_meta WHERE "
                        "key='last_used_weight_ts_ms'").fetchone()
                    if rw is not None and rt is not None and \
                            int(now_ms) - int(rt[0]) <= int(window_ms):
                        header_weight = int(rw[0])
                except (TypeError, ValueError):
                    pass
            if header_weight is not None and header_hard_cap is not None \
                    and int(header_weight) >= int(header_hard_cap):
                conn.execute("ROLLBACK")
                return {"reserved": False, "used": int(used),
                        "reason": "header_high"}
            if int(used) + int(weight) > int(budget_60s):
                conn.execute("ROLLBACK")
                return {"reserved": False, "used": int(used),
                        "reason": "budget_exhausted"}
            conn.execute(
                "INSERT INTO entry_comm_probe_ip_budget (ts_ms, weight, "
                "owner, purpose) VALUES (?,?,?,?)",
                (int(now_ms), int(weight), owner, "userTrades"))
            conn.execute("COMMIT")
            return {"reserved": True, "used": int(used) + int(weight),
                    "reason": None}
        except Exception:
            try:
                conn.execute("ROLLBACK")
            except Exception:
                pass
            raise
        finally:
            conn.close()

    def probe_ip_reset(self):
        with self._lock:
            self.db.execute("DELETE FROM entry_comm_probe_ip_budget")
            self.db.execute(
                "DELETE FROM entry_comm_probe_ip_meta WHERE key IN "
                "('last_used_weight_1m','last_used_weight_ts_ms')")
            self.db.commit()

    def note_funding(self, pos_id, ts_ms, amount):
        with self._lock:
            self.db.execute("INSERT OR REPLACE INTO funding VALUES (?,?,?)",
                            (pos_id, ts_ms, amount))
            self.db.commit()

    def _pos(self, pos_id):
        with self._lock:
            self.db.row_factory = sqlite3.Row
            return dict(self.db.execute(
                "SELECT * FROM positions WHERE pos_id=?",
                (pos_id,)).fetchone())

    def open_positions(self):
        with self._lock:
            self.db.row_factory = sqlite3.Row
            return [dict(r) for r in self.db.execute(
                "SELECT * FROM positions WHERE status IN "
                "('OPEN','SAFE_EXIT')")]

    # ---- zarar hesabı (görev §2: tamamı dahil) ------------------------------
    def position_net_loss(self, pos, now_ms):
        """Pozisyon net zararı (pozitif = zarar):
        realized(0 iken yok) + uPnL(Mark) + komisyonlar + funding.
        Mark yoksa/stale ise None → hesap YAPILAMIYOR."""
        with self._lock:
            loss = 0.0
            if pos["status"] == "CLOSED":
                loss += -pos["realized"]
                loss += pos["entry_comm"] + (pos["exit_comm"] or 0)
            else:
                mark = self._mark(pos["symbol"], now_ms)
                if mark is None:
                    return None
                loss += -(pos["direction"] * pos["units"] *
                          (mark - pos["entry_px"]))
                loss += pos["entry_comm"]
            fund = self.db.execute(
                "SELECT COALESCE(SUM(amount),0) FROM funding "
                "WHERE pos_id=?", (pos["pos_id"],)).fetchone()[0]
            loss += -fund      # funding ödemesi (negatif cf = ödenmiş)
            return loss

    def total_net_loss(self, now_ms):
        """Toplam canary net zararı: kapalı realized + açık uPnL + tüm
        komisyon + tüm funding. Herhangi biri hesaplanamıyorsa None
        (fail-closed)."""
        with self._lock:
            total = 0.0
            self.db.row_factory = sqlite3.Row
            for pos in self.db.execute("SELECT * FROM positions"):
                l = self.position_net_loss(dict(pos), now_ms)
                if l is None:
                    return None
                total += l
            return total

    def phase_usage(self, phase_start_ms, now_ms):
        """Canlı faz kullanımı (Aşama 2 madde 8, 2026-12-11): faz
        başlangıcından beri AÇILAN pozisyonların sayısı ve net zararı
        (pozitif = zarar; realized + uPnL + komisyon + funding —
        position_net_loss ile AYNI muhasebe). Herhangi bir pozisyonun
        zararı hesaplanamıyorsa (None, None) — fail-closed, uydurulan
        değer YOK. EXIT/REDUCE/PROTECT akışını etkilemez; yalnızca
        yeni-giriş kapısının faz denetimine girdi."""
        with self._lock:
            self.db.row_factory = sqlite3.Row
            rows = [dict(r) for r in self.db.execute(
                "SELECT * FROM positions WHERE entry_ts >= ?",
                (int(phase_start_ms),))]
            count = len(rows)
            total = 0.0
            for pos in rows:
                net = self.position_net_loss(pos, now_ms)
                if net is None:
                    return None, None
                total += net
            return count, total

    def position_notional(self, pos, now_ms):
        """Güncel fiyatla notional (görev §5: güncel fiyattan yeniden)."""
        if pos["status"] == "CLOSED":
            return 0.0
        mark = self._mark(pos["symbol"], now_ms)
        if mark is None:
            return None
        return abs(pos["units"]) * mark

    def total_notional(self, now_ms):
        total = 0.0
        for pos in self.open_positions():
            n = self.position_notional(pos, now_ms)
            if n is None:
                return None
            total += n
        return total

    # ---- ATOMİK emir-öncesi kontrol (kural 10) ------------------------------
    def check_order(self, symbol, direction, notional, now_ms=None):
        """Yeni/açıcı emir için atomik kapı. İzin → dict; ret → OrderRejected.
        Risk AZALTAN (kapanış) işlemler bu kapıdan GEÇMEZ (kural 9):
        close_position doğrudan çağrılır.

        B.1 İŞ 4: account_gate bağlıysa hesap-seviyesi CROSS kontrolü
        KİLİT DIŞINDA yapılır (ağ çağrısı rm kilidini bloklamaz;
        RLock reentrant olduğundan submit_order içinden de güvenli).
        Kapı BLOCK → OrderRejected(AG_* nedenleri) — denetim izi
        try_entry tarafından live_orders.jsonl'ye yazılır.
        AŞAMA 4 (S4-B) 2026-11-28: kapı kararının TAM denetim kaydı
        (bakiye/bracket/envanter/güncellik kanıtı) artık kalıcıdır —
        risk_events tablosuna ACCOUNT_GATE_BLOCK / ACCOUNT_GATE_PASS
        olarak katı JSON ile yazılır (NaN/Infinity etiketlenir; kimlik
        bilgisi içermez — canary_account_risk_gate.safe_json).

        EK AŞAMA C (K3) 2026-11-29 — sıralama YEREL-ÖNCE: eski kod
        hesap kapısının 7 isteklik REST baseline'ını YEREL kontrollerden
        ÖNCE çekiyordu; yerel koşullardan zaten reddedilecek her aday
        için gereksiz REST ağırlığı harcanıyordu. Yeni akış: (1) ucuz
        yerel kontroller (kilit altında, ağ YOK), (2) AccountGate — SON
        güvenlik kapısı (fail-closed; kilit dışında), (3) REST
        gecikmesi boyunca yerel durum değişmiş olabilir → yerel
        kontroller YENİDEN uygulanır (TOCTOU). Kapı ATLANMAZ, fail-open
        YOK; risk limitleri değişmedi. Snapshot cache bilinçli
        eklenmedi (gerekçe: aşama raporu
        ~/canary-stage-k3-account-gate-request-budget-20261129.md)."""
        now_ms = now_ms or int(time.time() * 1000)
        # 1) ucuz yerel kontroller — ağ YOK (K3: reddedilecek aday için
        # REST harcaması engellenir)
        with self._lock:
            self._check_order_local(symbol, direction, notional, now_ms)
        # 2) AccountGate — SON güvenlik kapısı (kilit dışında, fail-closed)
        if self.account_gate is not None:
            decision = self.account_gate.evaluate(
                symbol=symbol, direction=direction, notional=notional,
                rm=self, now_ms=now_ms)
            self._event("ACCOUNT_GATE_BLOCK" if not decision.passed
                        else "ACCOUNT_GATE_PASS", decision.safe_json())
            if not decision.passed:
                raise OrderRejected(
                    "ACCOUNT_GATE " + " | ".join(decision.reasons))
        # 3) REST süresi boyunca defter değişebilir (başka giriş/fill) —
        # yerel kontroller nihai olarak YENİDEN uygulanır (TOCTOU:
        # stale ara durumla ikinci emir gönderilmez)
        with self._lock:
            return self._check_order_local(symbol, direction, notional,
                                           now_ms)

    def _check_order_local(self, symbol, direction, notional, now_ms):
        """check_order'ın ucuz, salt-YEREL kontrolleri. KİLİT ALTINDA
        çağrılmalıdır (RLock reentrant). EK AŞAMA C (K3) 2026-11-29:
        eski check_order gövdesinden ayrıştırıldı — davranış birebir
        korundu, yalnızca çağrılma sırası değişti (yerel-önce)."""
        # 8: hesap yapılamıyorsa emir YOK — her None rettir
        total_loss = self.total_net_loss(now_ms)
        if total_loss is None:
            raise OrderRejected("FAIL_CLOSED: zarar hesabı yapılamıyor "
                                "(mark yok/stale veya veri eksik)")
        total_notional = self.total_notional(now_ms)
        if total_notional is None:
            raise OrderRejected("FAIL_CLOSED: notional hesaplanamıyor "
                                "(mark yok/stale)")
        # 5: toplam zarar sınırı (GÖREV 2026-12-02 §5: -10 eşiğine de
        # _LOSS_EPS — matematiksel tam -10,00 IEEE-754'te 9.999999999999998
        # olarak temsil edilebiliyor ve düz >= HALT'ı kaçırıyordu; kanıt:
        # tests/test_total_loss_threshold_minus10_20261202.py test_02/test_05
        # düzeltme öncesi FAILED. Eşik DEĞERİ ve kayıp semantiği DEĞİŞMEDİ.)
        if total_loss >= MAX_CANARY_NET_LOSS - _LOSS_EPS:
            self._halt(f"toplam net zarar {total_loss:.4f} >= "
                       f"{MAX_CANARY_NET_LOSS}")
            raise OrderRejected("CANARY_RISK_HALTED: toplam net zarar "
                                f"-{total_loss:.4f} USDT (sınır -10)")
        if self.status == STATUS_HALTED:
            raise OrderRejected("CANARY_RISK_HALTED (kalıcı; yalnız "
                                "operatör onayıyla sıfırlanır)")
        # 1: pozisyon sayısı
        opens = self.open_positions()
        existing = [p for p in opens if p["symbol"] == symbol]
        if not existing and len(opens) >= MAX_OPEN_POSITIONS:
            raise OrderRejected(f"pozisyon sınırı: {len(opens)} açık, "
                                "üçüncü pozisyona izin YOK")
        # 2: pozisyon notional (100 USDT notional — marjin değil)
        if notional > MAX_POSITION_NOTIONAL + 1e-9:
            raise OrderRejected(f"pozisyon notional {notional:.2f} > "
                                f"{MAX_POSITION_NOTIONAL} USDT")
        # 3: toplam notional — güncel fiyatla (yeni/açıcı notional
        # her durumda eklenir: yeni sembol VE mevcut pozisyon büyütme)
        proj = total_notional + notional
        if proj > MAX_TOTAL_NOTIONAL + 1e-9:
            raise OrderRejected(f"toplam notional {proj:.2f} > "
                                f"{MAX_TOTAL_NOTIONAL} USDT")
        # 4: hedef pozisyonun kendi zarar sınırı (yeni risk alma yasağı)
        for p in existing:
            l = self.position_net_loss(p, now_ms)
            if l is None:
                raise OrderRejected("FAIL_CLOSED: mevcut pozisyon zararı "
                                    "hesaplanamıyor")
            if l >= MAX_POSITION_NET_LOSS - _LOSS_EPS:
                raise OrderRejected(f"{symbol} pozisyon net zararı "
                                    f"-{l:.4f} ≥ -5: bu pozisyon için "
                                    "yeni risk YOK (SAFE_EXIT)")
        # mark freshness bu sembol için de şart (fill fiyatı doğrulaması)
        if self._mark(symbol, now_ms) is None:
            raise OrderRejected(f"FAIL_CLOSED: {symbol} mark yok/stale "
                                f">{MARK_STALE_S:.0f}s")
        return {"allowed": True, "open_positions": len(opens),
                "total_notional": round(total_notional, 4),
                "total_net_loss": round(total_loss, 4)}

    def submit_order(self, symbol, direction, notional, entry_px, now_ms=None,
                     entry_comm=0.0):
        """ATOMİK emir gönderimi (kural 10): check_order + pozisyon yazımı
        TEK kilitle. İki eşzamanlı submit yarışı üçüncü pozisyon
        oluşturamaz ve toplam notionalı aşamaz. Ret → OrderRejected."""
        now_ms = now_ms or int(time.time() * 1000)
        with self._lock:
            self.check_order(symbol, direction, notional, now_ms)
            pos_id = self.open_position(symbol, direction, notional,
                                        entry_px, now_ms, entry_comm)
            self._event("ORDER_ACCEPTED",
                        f"{symbol} dir={direction} notional={notional:.2f} "
                        f"pos_id={pos_id}")
            return pos_id

    def _halt(self, reason):
        """Kural 5: kalıcı HALT — otomatik sıfırlama YOK."""
        self._set_state("status", STATUS_HALTED)
        self._set_state("halted_at", str(int(time.time() * 1000)))
        self._set_state("halt_reason", reason)
        self._event("CANARY_RISK_HALTED", reason)

    # ---- sürekli uygulama (döngüden çağrılır) --------------------------------
    def enforce(self, now_ms=None):
        """Pozisyon -5 ve toplam -10 sınırlarını izler; SAFE_EXIT işaretler
        ve gerekirse HALT eder. Risk azaltan kapanışa ENGEL OLMAZ."""
        now_ms = now_ms or int(time.time() * 1000)
        with self._lock:
            actions = []
            for pos in self.open_positions():
                l = self.position_net_loss(pos, now_ms)
                if l is None:
                    actions.append({"pos_id": pos["pos_id"], "action":
                                    "FAIL_CLOSED_NO_DATA"})
                    continue
                if (l >= MAX_POSITION_NET_LOSS - _LOSS_EPS
                        and pos["status"] == "OPEN"):
                    self.db.execute("UPDATE positions SET status='SAFE_EXIT' "
                                    "WHERE pos_id=?", (pos["pos_id"],))
                    self.db.commit()
                    self._event("POSITION_LOSS_LIMIT",
                                f"pos {pos['pos_id']} {pos['symbol']} net "
                                f"zarar -{l:.4f} → SAFE_EXIT (yeni risk yok, "
                                "güvenli çıkış uygulanır)")
                    actions.append({"pos_id": pos["pos_id"], "action":
                                    "SAFE_EXIT"})
            total = self.total_net_loss(now_ms)
            # GÖREV 2026-12-02 §5: -10 eşiğinde aynı kayan nokta koruması
            # (yukarıda check_order kural 5 ile aynı gerekçe; kanıt:
            # tests/test_total_loss_threshold_minus10_20261202.py)
            if total is not None and \
                    total >= MAX_CANARY_NET_LOSS - _LOSS_EPS and \
                    self.status != STATUS_HALTED:
                self._halt(f"toplam net zarar {total:.4f}")
                actions.append({"action": "CANARY_RISK_HALTED"})
            return actions

    # ---- mutabakat -----------------------------------------------------------
    def reconcile(self, live_positions, now_ms=None):
        """Salt-okunur canlı durumla karşılaştırma (shadow/reconcile aracı).
        live_positions: [{symbol, positionAmt, entryPrice, ...}] (signed GET).
        Dönüş: drift raporu — YENİ EMİR BU FONKSİYONLA AÇILMAZ."""
        now_ms = now_ms or int(time.time() * 1000)
        with self._lock:
            ours = {p["symbol"]: p for p in self.open_positions()}
        theirs = {p["symbol"]: p for p in live_positions
                  if float(p.get("positionAmt", 0)) != 0}
        drift = []
        for s in set(ours) | set(theirs):
            if s in ours and s not in theirs:
                drift.append({"symbol": s, "kind": "MISSING_ON_EXCHANGE"})
            elif s not in ours and s in theirs:
                drift.append({"symbol": s, "kind": "UNOWNED_POSITION"})
            else:
                if ours[s]["direction"] * ours[s]["units"] != \
                        float(theirs[s]["positionAmt"]):
                    drift.append({"symbol": s, "kind": "SIZE_MISMATCH"})
        return {"drift": drift, "ok": not drift}
