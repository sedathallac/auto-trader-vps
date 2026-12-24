"""forward_recorder.py — Ö2 Aşama 3: V3 ileri (forward-only) veri kaydedici.

Tasarım kaynağı (DONMUŞ, değiştirilmez):
  FORWARD_RECORDER_DESIGN.md (commit 9b62eb0) + CANARY_ACADEMIC_V2_PREREG_V3.md
  (freeze commit 03657ce @ 2026-12-14T02:28:41Z, dosya SHA256
  31a7a94a91b3d602ab1876ec07e7bea21c9c0c879a9dd77f82f865f24f456bd7).

Amaç: V3 prereg §2 gereği OOS verisi YALNIZ dondurma anından SONRA
toplanan klines/funding verisinden üretilir. Bu kaydedici o birikimi
başlatır; ≥120 günlük kesit olgunluğu (~2027-04-13) öncesi HİÇBİR OOS
sorgusu/IC/placebo/FM hesabı ÇALIŞTIRILMAZ (peeking yasağı — prereg §3).
Kaydedici hiçbir analiz yapmaz, hiçbir eşik/hipotez içermez.

Kaydedilen seriler (donmuş sözleşme):
  bars            — 4h KAPALI klines (loader.py sözleşmesi: sym, ts=open_time
                    ms, o/h/l/c/qv; ts % 4h == 0 denetimi; yalnız tamamlanmış
                    barlar) — V2 donmuş features.py/labels.py girdisi.
  funding         — yerleşmiş funding (ts=calc_time ms, rate, interval_h).
  oi_hist         — /futures/data/openInterestHist   (A2-oy serileri; gelecek
  taker_ratio     — /futures/data/takerlongshortRatio  geçişler için — bu
  top_trader_ratio— /futures/data/topLongShortAccountRatio geçişin 28 donmuş
  basis           — /futures/data/basis                faktöründe YOK).
  universe        — exchangeInfo PIT anlık görüntüsü (TRADING USDT perp).
  funding_info    — fundingIntervalHours anlık görüntüsü.

PIT sözleşmesi (FORWARD_RECORDER_DESIGN §2 — ihlal edilemez):
  - Her satır fetch_ts (çekim anı, UTC ms) taşır. Analiz kodu YALNIZ
    ts ≤ fetch_ts satırlarını girdi olarak kullanabilir ve aynı (sym, ts)
    için EN İLK fetch'i seçer (sonradan düzeltilmiş veri geriye YAZMAZ):
      SELECT b.* FROM bars b WHERE b.fetch_ts = (SELECT MIN(fetch_ts)
        FROM bars x WHERE x.sym=b.sym AND x.ts=b.ts)
  - Eksik/gecikmiş çekim UYDURULMAZ — boş gün kalır; kapsam (ilk_ts,
    son_ts) dürüstçe bildirilir (collect_log).
  - Aynı (sym, ts) için ÇAKIŞAN (farklı değerli) çekim farklı fetch_ts'le
    saklanır; özdeş çekim yeniden yazılmaz (disk kontrolü).

Protokol saflığı: yalnız ts > OOS_START_MS satırları KAYDEDİLİR (donma
öncesi/aralık verisi — 2026-11-25T20:00Z..donma dahil — prereg §2 gereği
katı biçimde dışlanır; kayda bile girmez).

Yalıtım (design §4 / Ö9, import_check.py kapsamında):
  - canary_live / canary_runner / canary_entry_auth IMPORT ETMEZ.
  - Canlı bot DB'sine YAZMAZ; ayrı süreç, ayrı DB, ayrı systemd unit.
  - Binance KİMLİK BİLGİSİ KULLANMAZ — yalnız genel (public) uçlar.

Bütünlük (design §3.4): her UTC günü kapanışında günün satırları için
SHA256 zincir kaydı (chain(day, prev_hash, rows_hash)) — kesinti sonrası
eksik günler yakalanır; sonradan değiştirilme kanıtlanabilir görünür.

Kullanım (systemd: futures-forward-recorder.service):
  python3 -I forward_recorder.py
Ortam: FORWARD_DB, FORWARD_PASS_SLEEP_S, FORWARD_REQ_SLEEP_S,
  FORWARD_KLINE_LIMIT, FORWARD_FUNDING_LIMIT, FORWARD_METRIC_LIMIT,
  FORWARD_MAX_DB_BYTES, FORWARD_SYMBOLS (yalnız test), FORWARD_ONCE.

SÜRÜM KONTROLÜ (2026-12-24): bu dosya üretim kopyasının TEK kaynak
kodudur (deploy/forward_recorder.py). VPS dağıtımı
/opt/futures-forward-recorder/forward_recorder.py — deploy'da bu
dosyayla BİREBİR eş tutulur (md5 karşılaştırması deploy adımında
doğrulanır; unit dosyası deploy/futures-forward-recorder.service).
2026-12-24 P2-1 düzeltmesi: dict-satır bekleyen uçlarda şekil denetimi
(_get_dict_rows/_get_kline_rows) + except demetlerinin genişletilmesi —
basis hata gövdesi AttributeError ile tüm geçişi çökertiyordu.
"""
from __future__ import annotations

import calendar
import hashlib
import json
import os
import sqlite3
import sys
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request

# ------------------------------------------------------------ donmuş sabitler
OOS_START_MS = 1797215321000      # freeze commit 03657ce, 2026-12-14T02:28:41Z
PREREG_SHA256 = ("31a7a94a91b3d602ab1876ec07e7bea21c9c0c879a9dd77f82f8f"
                 "82f865f24f456bd7")
BAR_MS = 4 * 3600 * 1000          # loader.py sözleşmesi
DAY_MS = 24 * 3600 * 1000
BASE = "https://fapi.binance.com"

DEFAULT_DB = "/var/lib/futures-forward-recorder/forward_collect.db"
PASS_SLEEP_S = float(os.environ.get("FORWARD_PASS_SLEEP_S", "1800"))
REQ_SLEEP_S = float(os.environ.get("FORWARD_REQ_SLEEP_S", "0.5"))
KLINE_LIMIT = int(os.environ.get("FORWARD_KLINE_LIMIT", "50"))
FUNDING_LIMIT = int(os.environ.get("FORWARD_FUNDING_LIMIT", "1000"))
METRIC_LIMIT = int(os.environ.get("FORWARD_METRIC_LIMIT", "3"))
MAX_DB_BYTES = int(os.environ.get("FORWARD_MAX_DB_BYTES",
                                  str(10 * 1024 ** 3)))
SYMBOLS_OVERRIDE = os.environ.get("FORWARD_SYMBOLS", "")   # yalnız test
ONCE = os.environ.get("FORWARD_ONCE", "") == "1"

# tablo → (değer kolonları, seçim sırası, sıralama) — zincir kanonik formu
TABLES = {
    "bars": (("o", "h", "l", "c", "qv"),
             "sym,ts,o,h,l,c,qv,fetch_ts", "sym,ts,fetch_ts"),
    "funding": (("rate", "interval_h"),
                "sym,ts,rate,interval_h,fetch_ts", "sym,ts,fetch_ts"),
    "oi_hist": (("sum_open_interest", "notional"),
                "sym,ts,sum_open_interest,notional,fetch_ts",
                "sym,ts,fetch_ts"),
    "taker_ratio": (("ratio",), "sym,ts,ratio,fetch_ts",
                    "sym,ts,fetch_ts"),
    "top_trader_ratio": (("ratio",), "sym,ts,ratio,fetch_ts",
                         "sym,ts,fetch_ts"),
    "basis": (("basis_rate", "annualized_basis_rate"),
              "sym,ts,basis_rate,annualized_basis_rate,fetch_ts",
              "sym,ts,fetch_ts"),
    "universe": (("status",), "sym,fetch_ts,status", "sym,fetch_ts"),
    "funding_info": (("interval_h",), "sym,interval_h,fetch_ts",
                     "sym,fetch_ts"),
}
DATA_TABLES = tuple(TABLES)

SCHEMA = ""
for _t, (_cols, _order, _sort) in TABLES.items():
    _decl = ", ".join(f"{c} REAL" for c in _cols)
    SCHEMA += (f"CREATE TABLE IF NOT EXISTS {_t} ("
               "sym TEXT NOT NULL, ts INTEGER NOT NULL DEFAULT 0, "
               f"{_decl}, fetch_ts INTEGER NOT NULL, "
               "PRIMARY KEY (sym, ts, fetch_ts));\n"
               f"CREATE INDEX IF NOT EXISTS ix_{_t}_fetch ON"
               f" {_t}(fetch_ts);\n")
SCHEMA += """
CREATE TABLE IF NOT EXISTS collect_log (
    pass_ts INTEGER NOT NULL, endpoint TEXT NOT NULL,
    n_symbols INTEGER, n_rows_new INTEGER, n_conflicts INTEGER,
    n_errors INTEGER, duration_s REAL, note TEXT,
    PRIMARY KEY (pass_ts, endpoint));
CREATE TABLE IF NOT EXISTS chain (
    day TEXT PRIMARY KEY, prev_hash TEXT NOT NULL,
    rows_hash TEXT NOT NULL, n_rows INTEGER NOT NULL,
    last_ts INTEGER, written_ts INTEGER NOT NULL);
"""


def log(msg: str) -> None:
    """UTC damgalı günlük satırı (stdout → journald)."""
    print(f"{time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())} {msg}",
          flush=True)


# ------------------------------------------------------------------- ağ katmanı
def _get(path: str, params: dict) -> object:
    """Genel uçtan JSON al — 3 deneme, üstel bekleme. Kimlik YOK."""
    # sembol adları ASCII dışı olabilir (ör. 币安人生USDT) → yüzde-kodla
    qs = "&".join(
        f"{k}={urllib.parse.quote(str(v), safe='')}"
        for k, v in params.items())
    url = f"{BASE}{path}?{qs}"
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(
                url, headers={"User-Agent": "canary-forward-recorder/1.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.loads(r.read().decode("utf-8"))
        except (urllib.error.URLError, OSError, ValueError) as e:
            last = e
            time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"GET {path} başarısız: {last}")


def _get_dict_rows(path: str, params: dict) -> list:
    """dict satır listesi beklenen genel uçlar için ŞEKİL DENETİMİ.

    2026-12-24 P2-1 kök nedeni: /futures/data/basis bazı sembollerde
    hata gövdesi döndürdü (dict {"code":…,"msg":…} ya da düz metin) —
    `for r in rows` dict ANAHTARLARI (str) üzerinde döndü ve
    r.get("contractType") AttributeError ile TÜM geçişi çökertti
    (journal kanıtı: 2026-12-24 07:03/09:03/18:06Z; uç-başı except
    demeti RuntimeError/ValueError/KeyError/TypeError içeriyordu,
    AttributeError DEĞİL). Bu yardımcı beklenen biçim gelmezse
    RuntimeError üretir → uç-başı hata sayacı artar, geçiş DEVAM EDER
    (kalan semboller atlanmaz)."""
    payload = _get(path, params)
    if (not isinstance(payload, list)
            or not all(isinstance(r, dict) for r in payload)):
        raise RuntimeError(
            f"GET {path}: beklenmeyen yanıt biçimi "
            f"({type(payload).__name__}) — hata gövdesi olabilir")
    return payload


def _get_kline_rows(path: str, params: dict) -> list:
    """klines için şekil denetimi (satırlar dict DEĞİL, list'tir)."""
    payload = _get(path, params)
    if (not isinstance(payload, list)
            or not all(isinstance(r, list) for r in payload)):
        raise RuntimeError(
            f"GET {path}: beklenmeyen yanıt biçimi "
            f"({type(payload).__name__}) — hata gövdesi olabilir")
    return payload


# ------------------------------------------------------------------- depolama
class Store:
    def __init__(self, db_path: str):
        d = os.path.dirname(db_path)
        if d:
            os.makedirs(d, exist_ok=True)
        self.con = sqlite3.connect(db_path)
        self.con.executescript(SCHEMA)
        self.con.execute("PRAGMA journal_mode=WAL")
        self.con.execute("PRAGMA synchronous=NORMAL")
        self.con.commit()

    def put(self, table: str, sym: str, ts: int, values: tuple,
            fetch_ts: int) -> str:
        """PIT kuralı: özdeş (sym, ts) atlanır; ÇAKIŞAN değer yeni
        fetch_ts satırı olarak saklanır (ilk fetch analizde kazanır)."""
        cols = TABLES[table][0]
        cur = self.con.execute(
            f"SELECT {','.join(cols)} FROM {table}"
            " WHERE sym=? AND ts=? ORDER BY fetch_ts LIMIT 1", (sym, ts))
        first = cur.fetchone()
        if first is not None and tuple(first) == tuple(values):
            return "dup"
        self.con.execute(
            f"INSERT OR IGNORE INTO {table} (sym, ts,"
            f" {','.join(cols)}, fetch_ts)"
            f" VALUES (?,?,{','.join('?' * len(cols))},?)",
            (sym, ts, *values, fetch_ts))
        return "conflict" if first is not None else "new"

    def commit(self) -> None:
        self.con.commit()


# ------------------------------------------------------------------- uçlar
def fetch_universe() -> list:
    """exchangeInfo → TRADING USDT perp sembolleri (PIT anlık görüntü)."""
    info = _get("/fapi/v1/exchangeInfo", {})
    if not isinstance(info, dict) or "symbols" not in info:
        # 2026-12-24 (P2-1 savunma): beklenmedik gövde / hata dict'i →
        # temiz RuntimeError (ana döngü yakalar; sonraki geçiş dener)
        raise RuntimeError("GET /fapi/v1/exchangeInfo: beklenmeyen yanıt "
                           f"(biçim {type(info).__name__}, symbols alanı "
                           "yok — hata gövdesi olabilir)")
    out = []
    for s in info.get("symbols", []):
        if (s.get("contractType") == "PERPETUAL"
                and s.get("quoteAsset") == "USDT"
                and s.get("status") == "TRADING"):
            out.append(s["symbol"])
    return sorted(out)


def fetch_funding_info() -> dict:
    """/fapi/v1/fundingInfo → {sym: interval_h} (listede yoksa 8 saat)."""
    try:
        rows = _get_dict_rows("/fapi/v1/fundingInfo", {})
    except RuntimeError:
        return {}
    return {r["symbol"]: float(r["fundingIntervalHours"]) for r in rows}


def collect_symbol(store: Store, sym: str, interval_h: float,
                   fetch_ts: int, now_ms: int) -> dict:
    """Bir sembolün 6 serisini çek → PIT filtreleriyle kaydet."""
    stats = {"new": 0, "dup": 0, "conflict": 0, "err": 0}

    def _rec(table: str, ts: int, values: tuple) -> None:
        try:
            stats[store.put(table, sym, ts, values, fetch_ts)] += 1
        except sqlite3.Error as e:
            stats["err"] += 1
            log(f"DB hatası {table} {sym}@{ts}: {e}")

    # --- 4h klines (loader sözleşmesi: ts % BAR_MS == 0, tamamlanmış bar)
    try:
        rows = _get_kline_rows("/fapi/v1/klines",
                               {"symbol": sym, "interval": "4h",
                                "limit": KLINE_LIMIT})
        for r in rows:
            ts = int(r[0])
            if ts % BAR_MS != 0:
                stats["err"] += 1
                log(f"KRİTİK hizasız bar RED (fail-closed): {sym}@{ts}")
                continue
            if ts + BAR_MS > now_ms or ts <= OOS_START_MS:
                continue          # kapanmamış bar / donma öncesi (prereg §2)
            _rec("bars", ts,
                 (float(r[1]), float(r[2]), float(r[3]), float(r[4]),
                  float(r[7])))
    except (RuntimeError, ValueError, TypeError, IndexError) as e:
        stats["err"] += 1
        log(f"klines {sym}: {e}")
    time.sleep(REQ_SLEEP_S)

    # --- funding (yerleşmiş: fundingTime < şimdi; ts > OOS_START)
    try:
        rows = _get_dict_rows("/fapi/v1/fundingRate",
                              {"symbol": sym, "limit": FUNDING_LIMIT})
        for r in rows:
            ts = int(r["fundingTime"])
            if ts >= now_ms or ts <= OOS_START_MS:
                continue
            _rec("funding", ts, (float(r["fundingRate"]), interval_h))
    except (RuntimeError, ValueError, TypeError, KeyError) as e:
        stats["err"] += 1
        log(f"funding {sym}: {e}")
    time.sleep(REQ_SLEEP_S)

    # --- 4 metrik serisi (period=1d; yalnız TAMAMLANMIŞ gün satırları)
    for table, path, cols, extra, fn in (
        ("oi_hist", "/futures/data/openInterestHist",
         ("sum_open_interest", "notional"), {},
         lambda r: (float(r["sumOpenInterest"]),
                    float(r["sumOpenInterestValue"]))),
        ("taker_ratio", "/futures/data/takerlongshortRatio",
         ("ratio",), {}, lambda r: (float(r["buySellRatio"]),)),
        ("top_trader_ratio", "/futures/data/topLongShortAccountRatio",
         ("ratio",), {}, lambda r: (float(r["longShortRatio"]),)),
        ("basis", "/futures/data/basis",
         ("basis_rate", "annualized_basis_rate"),
         {"contractType": "PERPETUAL"},
         lambda r: (float(r["basisRate"]),
                    float(r["annualizedBasisRate"])
                    if r.get("annualizedBasisRate") not in ("", None)
                    else None)),
    ):
        try:
            key = "pair" if table == "basis" else "symbol"
            rows = _get_dict_rows(path, {**{key: sym}, **extra,
                                         "period": "1d",
                                         "limit": METRIC_LIMIT})
            for r in rows:
                if table == "basis" and r.get("contractType") != "PERPETUAL":
                    continue
                ts = int(r["timestamp"])
                if ts + DAY_MS > now_ms or ts <= OOS_START_MS:
                    continue
                _rec(table, ts, fn(r))
        # AttributeError (2026-12-24 P2-1): _get_dict_rows doğrulamasına
        # rağmen beklenmeyen bir alan tipi gelirse uç başına düşer —
        # geçişin tamamı ASLA çökmesin (savunma katmanı)
        except (RuntimeError, ValueError, KeyError, TypeError,
                AttributeError) as e:
            stats["err"] += 1
            log(f"{table} {sym}: {e}")
        time.sleep(REQ_SLEEP_S)
    return stats


# ------------------------------------------------------------------- zincir
def _day_to_ms(day: str) -> int:
    return calendar.timegm(time.strptime(day, "%Y-%m-%d")) * 1000


def write_chain(store: Store, now_ms: int) -> None:
    """Tamamlanmış her UTC günü için SHA256 zincir kaydı (design §3.4).
    Zincirdeki son günden (veya en eski fetch gününden) bugüne kadar
    eksik günleri yakalar; her gün yalnız İLK kez yazılır."""
    con = store.con
    today_start = now_ms - (now_ms % DAY_MS)
    row = con.execute("SELECT day FROM chain ORDER BY day DESC"
                      " LIMIT 1").fetchone()
    if row:
        day_start_ms = _day_to_ms(row[0]) + DAY_MS
    else:
        first = None
        for t in DATA_TABLES:
            r = con.execute(f"SELECT MIN(fetch_ts) FROM {t}").fetchone()
            if r and r[0] is not None and (first is None or r[0] < first):
                first = r[0]
        if first is None:
            return
        day_start_ms = first - (first % DAY_MS)
    while day_start_ms < today_start:
        day_end_ms = day_start_ms + DAY_MS
        day = time.strftime("%Y-%m-%d", time.gmtime(day_start_ms // 1000))
        if not con.execute("SELECT 1 FROM chain WHERE day=?",
                           (day,)).fetchone():
            parts, n_rows, last_ts = [], 0, None
            for t, (_cols, order, sort) in TABLES.items():
                for r in con.execute(
                        f"SELECT {order} FROM {t} WHERE fetch_ts>=? AND"
                        " fetch_ts<? ORDER BY " + sort,
                        (day_start_ms, day_end_ms)):
                    parts.append(t + "|" + "|".join(repr(x) for x in r))
                    n_rows += 1
                    v = r[1] if len(r) > 2 and isinstance(r[1], int) else None
                    if v is not None and (last_ts is None or v > last_ts):
                        last_ts = v
            digest = hashlib.sha256(
                "\n".join(parts).encode("utf-8")).hexdigest()
            prev_row = con.execute(
                "SELECT rows_hash FROM chain WHERE day<? ORDER BY day DESC"
                " LIMIT 1", (day,)).fetchone()
            con.execute("INSERT OR IGNORE INTO chain VALUES (?,?,?,?,?,?)",
                        (day, prev_row[0] if prev_row else "GENESIS",
                         digest, n_rows, last_ts, now_ms))
            log(f"zincir: {day} n_rows={n_rows} hash={digest[:16]}…")
        day_start_ms = day_end_ms
    con.commit()


# ------------------------------------------------------------------- ana döngü
def run_pass(store: Store) -> None:
    now_ms = int(time.time() * 1000)
    fetch_ts = now_ms
    t0 = time.time()

    univ = (SYMBOLS_OVERRIDE.split(",") if SYMBOLS_OVERRIDE
            else fetch_universe())
    if not SYMBOLS_OVERRIDE:
        for s in univ:                       # PIT evren anlık görüntüsü
            store.put("universe", s, 0, ("TRADING",), fetch_ts)
        store.commit()
    log(f"evren: {len(univ)} sembol")

    fi = fetch_funding_info()
    for s, ih in fi.items():
        store.put("funding_info", s, 0, (ih,), fetch_ts)
    store.commit()

    tot = {"new": 0, "dup": 0, "conflict": 0, "err": 0}
    n_syms_ok = 0
    for i, sym in enumerate(univ):
        st = collect_symbol(store, sym, fi.get(sym, 8.0), fetch_ts, now_ms)
        for k in tot:
            tot[k] += st[k]
        if st["err"] == 0:
            n_syms_ok += 1
        if (i + 1) % 50 == 0:
            store.commit()
            log(f"  ilerleme {i + 1}/{len(univ)} yeni={tot['new']}"
                f" hata={tot['err']}")
    store.commit()
    dur = round(time.time() - t0, 1)
    con = store.con
    con.execute("INSERT OR REPLACE INTO collect_log VALUES (?,?,?,?,?,?,?,?)",
                (fetch_ts, "pass", len(univ), tot["new"], tot["conflict"],
                 tot["err"], dur, f"temiz_sembol={n_syms_ok}/{len(univ)}"))
    con.commit()
    log(f"geçiş bitti: süre={dur}s sembol={len(univ)} (temiz {n_syms_ok})"
        f" yeni={tot['new']} çakışma={tot['conflict']} hata={tot['err']}")

    if tot["err"] > max(10, len(univ) // 10):
        log(f"KRİTİK: geçiş hata oranı yüksek ({tot['err']}) — "
            "journalctl -u futures-forward-recorder ile inceleyin")


def check_disk(db_path: str) -> bool:
    try:
        size = os.path.getsize(db_path)
    except OSError:
        return True
    if size > MAX_DB_BYTES:
        log(f"KRİTİK: DB boyutu {size} > limit {MAX_DB_BYTES} — kayıt "
            "duraklatıldı (disk kontrolü, design §2)")
        return False
    return True


def main() -> int:
    db_path = os.environ.get("FORWARD_DB", DEFAULT_DB)
    log(f"forward_recorder başlıyor: db={db_path}")
    log(f"prereg V3 SHA256={PREREG_SHA256}")
    log(f"OOS_START={OOS_START_MS} (ts <= OOS_START kaydedilMEZ)")
    store = Store(db_path)
    while True:
        try:
            if check_disk(db_path):
                run_pass(store)
            write_chain(store, int(time.time() * 1000))
            store.con.execute("PRAGMA wal_checkpoint(PASSIVE)")
        except Exception:
            log("KRİTİK beklenmeyen hata:\n" + traceback.format_exc())
            time.sleep(60)
        if ONCE:
            break
        time.sleep(PASS_SLEEP_S)
    return 0


if __name__ == "__main__":
    sys.exit(main())
