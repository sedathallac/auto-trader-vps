#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""canary_watchdog.py — BAĞIMSIZ WATCHDOG (Talimat F §6 C3 kapanışının
İZOLE UYGULAMASI; onarım görevi §4F).

TASARIM KAYNAĞI: research_intelligence/c3_watchdog_closure_20261208.md
(watchdog_design_20261207.md + c3_watchdog_closure_20261208.md).

GÜVENLİK SÖZLEŞMESİ (değişmez):
  - Bot DB'sine YALNIZ `mode=ro` ile bağlanır (sqlite URI) — yazma
    denemesi sqlite3.OperationalError ile REDDEDİLİR (test güvencesi).
  - Bot sürecine HİÇBİR SİNYAL GÖNDERMEZ. Kill (K1) eylemi kodda
    VAR ama UNARMED varsayılanında ulaşılamaz: ARMED olmak, config
    dosyasında operatör onaylı risk limitlerini GEREKTİRİR
    (`operator_approval` alanı boşsa kapı RED — fail-closed).
  - Kendi durum DB'si (bot DB'sinden AYRI dosya) ve kalp atışı
    dosyası DIŞINDA hiçbir yan etki YOKTUR.
  - Ağ/REST/credential YOK (v1: yalnız dosya-tabanlı gözlem).
  - Watchdog ASLA botu yeniden başlatmaz (restart operatör kararı).

UNARMED: config yok / eksik / onaysız → yalnız GÖZLEM + alarm çıktısı;
kill eşikleri PASİF. ARMED geçişi yalnız operatör config'iyle.

Bu modül CANLIYA BAĞLANMAZ — hiçbir servis/süreç başlatmaz; yalnız
kütüphane + tek-atımlık CLI (--once).
"""
import argparse
import json
import os
import sqlite3
import time
from dataclasses import dataclass
from pathlib import Path

WATCHDOG_SCHEMA_VERSION = 1

# ---- durum makinesi (c3_watchdog_closure §2/§3) ---------------------------
STATES = ("UNARMED", "HEALTHY", "SOFT_ALARM", "PROCESS_DEAD",
          "HEARTBEAT_STALE", "DEAD_WITH_DRIFT", "RECONCILE_FAIL",
          "DAILY_STOP", "WEEKLY_STOP", "KILLED")
# Terminal durumlar — sıfırlama YALNIZ operatör (kendi durum DB'sine
# elle müdahale / --operator-reset bayrağı) ile.
TERMINAL_STATES = ("RECONCILE_FAIL", "DAILY_STOP", "WEEKLY_STOP", "KILLED")


def _connect_ro(db_path):
    """Bot DB'sine salt-okunur bağlantı (mode=ro; dosya yoksa hata)."""
    p = Path(db_path)
    if not p.exists():
        raise FileNotFoundError(f"bot DB yok: {db_path}")
    return sqlite3.connect(f"file:{p}?mode=ro", uri=True, timeout=5)


def _last_cycles_log_ts(path):
    """live_cycles.jsonl'in SON kaydındaki 't' (ms). Okunamadıysa None
    (fail-closed — 'yoksa taze' varsayımı ÜRETİLMEZ)."""
    try:
        with open(path, "rb") as fh:
            fh.seek(0, os.SEEK_END)
            size = fh.tell()
            fh.seek(max(0, size - 8192))
            tail = fh.read().decode("utf-8", "replace")
        for line in reversed([x for x in tail.splitlines() if x.strip()]):
            try:
                rec = json.loads(line)
                t = rec.get("t")
                if isinstance(t, int) and t > 0:
                    return t
            except (ValueError, AttributeError):
                continue
    except OSError:
        return None
    return None


# ---- süreç liveness (§2: /proc tabanlı; lease tazeliği sinyal DEĞİL) -------
def process_liveness(pid):
    """/proc tabanlı süreç gözlemi. Dönüş:
    {"pid", "alive": bool, "state": str|None, "threads": int|None,
     "cpu_ticks": int|None}
    lease_ts NOT EDİLMEZ (worker_lease_ts yalnız açılışta yazılır —
    canary_live.py L769-770; tazelik sinyali olamaz)."""
    out = {"pid": pid, "alive": False, "state": None,
           "threads": None, "cpu_ticks": None}
    if not isinstance(pid, int) or pid <= 0:
        return out
    stat = Path(f"/proc/{pid}/stat")
    if not stat.exists():
        return out
    try:
        raw = stat.read_text()
        # alan 3 = state (parantez sonrası ilk token); cpu = utime+stime
        rparen = raw.rfind(")")
        fields = raw[rparen + 2:].split()
        out["state"] = fields[0]
        out["cpu_ticks"] = int(fields[11]) + int(fields[12])
        out["threads"] = int(fields[17])
        out["alive"] = out["state"] not in ("Z", "X")
    except (OSError, IndexError, ValueError):
        # okunamıyorsa ÖLÜ sayma — belirsizlik ayrı raporlanır
        out["alive"] = stat.exists()
    return out


# ---- mutabakat (§4: stepSize-kuantalı tolerans; fail-closed) ---------------
def reconcile_positions(ours, theirs, step_sizes=None):
    """Defter (ours) ↔ borsa (theirs) mutabakat sınıflandırması.

    ours:  [{symbol, direction, units}]  (defter; units>0, direction ±1)
    theirs: [{symbol, positionAmt}]      (borsa; İŞARETLİ miktar)
    step_sizes: {symbol: step} — sembol YOKSA tolerans UYGULANMAZ
    (tam eşitlik + EXCHANGE_FILTER_UNKNOWN bayrağı — fail-closed).

    Tolerans kuralı (C3 kapanış §4): her iki miktar stepSize ızgarasına
    kuantalanır; drift iff |q(ours) − q(theirs)| > step/2. Yön işareti
    toleranssızdır (işaret farkı her zaman drift).
    """
    step_sizes = step_sizes or {}
    ours_m = {}
    for p in ours or []:
        amt = float(p.get("units", 0)) * int(p.get("direction", 1))
        ours_m[p["symbol"]] = ours_m.get(p["symbol"], 0.0) + amt
    theirs_m = {}
    for p in theirs or []:
        amt = float(p.get("positionAmt", 0))
        if amt != 0:
            theirs_m[p["symbol"]] = theirs_m.get(p["symbol"], 0.0) + amt

    drift, unknown_filter = [], []
    for s in sorted(set(ours_m) | set(theirs_m)):
        o, t = ours_m.get(s, 0.0), theirs_m.get(s, 0.0)
        if s not in ours_m:
            drift.append({"symbol": s, "kind": "UNOWNED_POSITION"})
            continue
        if s not in theirs_m:
            drift.append({"symbol": s, "kind": "MISSING_ON_EXCHANGE"})
            continue
        # işaret toleranssız: LONG↔SHORT her zaman drift
        if (o > 0) != (t > 0):
            drift.append({"symbol": s, "kind": "SIZE_MISMATCH",
                          "ours": o, "theirs": t,
                          "note": "yön işareti farkı"})
            continue
        step = step_sizes.get(s)
        if step is None:
            unknown_filter.append(s)
            if abs(o - t) > 0:      # filtre bilinmiyor → tam eşitlik
                drift.append({"symbol": s, "kind": "SIZE_MISMATCH",
                              "ours": o, "theirs": t,
                              "note": "EXCHANGE_FILTER_UNKNOWN"})
            continue
        if step <= 0:
            unknown_filter.append(s)
            continue
        q_o = round(abs(o) / step) * step
        q_t = round(abs(t) / step) * step
        if abs(q_o - q_t) > step / 2:
            drift.append({"symbol": s, "kind": "SIZE_MISMATCH",
                          "ours": o, "theirs": t,
                          "note": f"ızgara farkı > step/2 (step={step})"})
    return {"drift": drift, "ok": not drift,
            "exchange_filter_unknown": sorted(set(unknown_filter))}


# ---- config (fail-closed; UNARMED varsayılan) ------------------------------
@dataclass
class WatchdogConfig:
    """Operatör onaysız → UNARMED (aktif varsayılan OLUŞTURULMAZ)."""
    db_path: str = ""                    # bot defter DB (salt-okunur)
    state_db_path: str = ""              # watchdog KENDİ durum DB'si
    heartbeat_path: str = ""             # kalp atışı dosyası
    live_state_db_path: str = ""         # worker_pid kaynağı (ro)
    # ARMED alanları — operatör onayı olmadan HİÇBİRİ etkin değil:
    operator_approval: str = ""          # boş → UNARMED (fail-closed)
    daily_loss_limit_usdt: float = 0.0
    weekly_loss_limit_usdt: float = 0.0
    max_open_positions: int = 0
    reconcile_confirm_cycles: int = 2    # M çevrim doğrulu (flapping)
    # HEARTBEAT_STALE gözlemi (F3 tamamlayıcısı): risk_tick her çevrimde
    # live_cycles.jsonl'e kayıt yazar; süreç AYAKTA ama döngüler ölse kayıt
    # eskir. cycles_log_path + heartbeat_stale_s>0 verilirse izlenir.
    cycles_log_path: str = ""
    heartbeat_stale_s: float = 0.0       # 0 → izleme KAPALI

    @classmethod
    def from_dict(cls, d):
        if not isinstance(d, dict):
            raise ValueError("config dict değil")
        cfg = cls()
        for k in ("db_path", "state_db_path", "heartbeat_path",
                  "live_state_db_path", "operator_approval",
                  "cycles_log_path"):
            v = d.get(k, "")
            if not isinstance(v, str):
                raise ValueError(f"config[{k}] dize olmalı")
            setattr(cfg, k, v)
        for k in ("daily_loss_limit_usdt", "weekly_loss_limit_usdt",
                  "heartbeat_stale_s"):
            v = d.get(k, 0.0)
            if not isinstance(v, (int, float)) or isinstance(v, bool) \
                    or v != v or v in (float("inf"), float("-inf")) \
                    or v < 0:
                raise ValueError(f"config[{k}] geçersiz sayı")
            setattr(cfg, k, float(v))
        v = d.get("max_open_positions", 0)
        if not isinstance(v, int) or isinstance(v, bool) or v < 0:
            raise ValueError("config[max_open_positions] geçersiz")
        cfg.max_open_positions = v
        v = d.get("reconcile_confirm_cycles", 2)
        if not isinstance(v, int) or isinstance(v, bool) or v < 1:
            raise ValueError("config[reconcile_confirm_cycles] >= 1 olmalı")
        cfg.reconcile_confirm_cycles = v
        return cfg

    @classmethod
    def load(cls, path):
        p = Path(path)
        if not p.exists():
            return cls()          # config YOK → UNARMED (varsayılan)
        with open(p, encoding="utf-8") as fh:
            return cls.from_dict(json.load(fh))

    @property
    def armed(self):
        """ARMED = operatör onay dizesi DOLU VE limitler pozitif.
        Onay yoksa limit değerleri NE OLURSA OLSUN UNARMED (fail-closed)."""
        if not self.operator_approval.strip():
            return False
        return (self.daily_loss_limit_usdt > 0
                and self.weekly_loss_limit_usdt > 0
                and self.max_open_positions > 0)


# ---- kalıcı durum (kendi DB; restart sıfırlayamaz) --------------------------
class WatchdogState:
    def __init__(self, state_db_path):
        self.path = str(state_db_path)
        new = not os.path.exists(self.path)
        self.db = sqlite3.connect(self.path)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS watchdog_state ("
            " id INTEGER PRIMARY KEY CHECK (id = 1),"
            " state TEXT NOT NULL,"
            " reason TEXT,"
            " drift_count INTEGER DEFAULT 0,"
            " updated_ms INTEGER NOT NULL)")
        if new:
            self.db.execute(
                "INSERT INTO watchdog_state (id, state, reason, "
                "drift_count, updated_ms) VALUES (1, 'UNARMED', "
                "'ilk kurulum', 0, ?)", (int(time.time() * 1000),))
            self.db.commit()

    def get(self):
        row = self.db.execute(
            "SELECT state, reason, drift_count, updated_ms "
            "FROM watchdog_state WHERE id=1").fetchone()
        return {"state": row[0], "reason": row[1],
                "drift_count": row[2], "updated_ms": row[3]}

    def transition(self, new_state, reason, drift_count=None):
        """Geçiş kuralları: terminal durumdan çıkış YALNIZ operatör
        (reset). Aksi durumda geçiş serbest ama tek-yönlü kilitler
        korunur."""
        cur = self.get()
        if cur["state"] in TERMINAL_STATES and new_state != cur["state"]:
            return {"from": cur["state"], "to": cur["state"],
                    "applied": False,
                    "reason": f"terminal durum {cur['state']} — "
                              "yalnız operatör sıfırlar"}
        self.db.execute(
            "UPDATE watchdog_state SET state=?, reason=?, "
            "drift_count=COALESCE(?, drift_count), updated_ms=? "
            "WHERE id=1",
            (new_state, reason, drift_count,
             int(time.time() * 1000)))
        self.db.commit()
        return {"from": cur["state"], "to": new_state, "applied": True,
                "reason": reason}

    def operator_reset(self):
        """Operatör sıfırlaması — terminal durumdan HEALTHY/UNARMED'ye."""
        cur = self.get()
        self.db.execute(
            "UPDATE watchdog_state SET state='UNARMED', reason="
            "'operator reset', drift_count=0, updated_ms=? WHERE id=1",
            (int(time.time() * 1000),))
        self.db.commit()
        return {"from": cur["state"], "to": "UNARMED", "applied": True}


# ---- gözlem çevrimi (tek atım; yan etki: kendi state DB + heartbeat) -------
def run_cycle(cfg, live_positions=None, step_sizes=None, now_ms=None):
    """Tek gözlem çevrimi. Kill SİNYALİ GÖNDERMEZ — yalnız karar üretir;
    `actions` alanı operatörün NE YAPMASI GEREKTİĞİNİ söyler (UNARMED'de
    dahi kill eylemi OTOMATİK UYGULANMAZ; bu modül sinyal göndermez).

    live_positions: borsa pozisyonları (çağıran sağlar; v1'de REST YOK
    — operatör/araç besler). None → mutabakat atlanır (SKIP notu).
    """
    now_ms = now_ms or int(time.time() * 1000)
    report = {"ts_ms": now_ms, "armed": cfg.armed,
              "observations": {}, "actions": [], "transitions": []}
    st = WatchdogState(cfg.state_db_path) if cfg.state_db_path else None

    # (1) süreç liveness (worker_pid, salt-okunur kaynaktan)
    pid = None
    if cfg.live_state_db_path:
        try:
            with _connect_ro(cfg.live_state_db_path) as db:
                row = db.execute(
                    "SELECT value FROM live_state WHERE key="
                    "'worker_pid'").fetchone()
                pid = int(row[0]) if row else None
        except (sqlite3.Error, FileNotFoundError, ValueError, TypeError):
            pid = None
            report["observations"]["worker_pid"] = "OKUNAMADI (fail-closed)"
    if pid is not None:
        liv = process_liveness(pid)
        report["observations"]["process"] = liv
        if not liv["alive"]:
            report["actions"].append(
                {"action": "ALARM", "priority": "HIGH",
                 "what": "PROCESS_DEAD — süreç ölü; kill konusuz; "
                         "borsa-tarafı STOP_MARKET korumaları yaşıyor "
                         "olabilir — operatör doğrulamalı"})
            if st:
                t = st.transition("PROCESS_DEAD", f"pid {pid} ölü")
                report["transitions"].append(t)
        else:
            if st and st.get()["state"] == "PROCESS_DEAD":
                report["transitions"].append(
                    st.transition("HEALTHY", f"pid {pid} geri geldi"))

    # (1b) HEARTBEAT_STALE — süreç ayakta ama döngüler ölü olabilir
    # (F3 tamamlayıcısı: risk_tick her çevrimde live_cycles.jsonl'e yazar;
    # kayıt eskidiyse koruma zinciri çalışmıyor demektir — /proc liveness
    # bunu GÖREMEZ).
    if cfg.cycles_log_path and cfg.heartbeat_stale_s > 0:
        last_ts = _last_cycles_log_ts(cfg.cycles_log_path)
        if last_ts is None:
            report["observations"]["heartbeat"] = \
                "OKUNAMADI (fail-closed — dosya yok/bozuk)"
            report["actions"].append(
                {"action": "ALARM", "priority": "MEDIUM",
                 "what": "HEARTBEAT_LOG_UNREADABLE — live_cycles.jsonl "
                         "okunamadı (fail-closed; süreç-dead ayrımı "
                         "operatör doğrulamalı)"})
        elif now_ms - last_ts > cfg.heartbeat_stale_s * 1000:
            age_s = (now_ms - last_ts) / 1000.0
            report["observations"]["heartbeat"] = \
                f"STALE ({age_s:.0f}s > {cfg.heartbeat_stale_s:.0f}s)"
            report["actions"].append(
                {"action": "ALARM", "priority": "HIGH",
                 "what": f"HEARTBEAT_STALE — risk döngüsü {age_s:.0f}s'dir "
                         "kayıt yazmıyor (süreç ayakta olabilir; koruma "
                         "zinciri çalışmıyor olabilir — F3)"})
            if st:
                report["transitions"].append(
                    st.transition("HEARTBEAT_STALE",
                                  f"kayıt yaşı {age_s:.0f}s"))
        else:
            report["observations"]["heartbeat"] = \
                f"taze ({(now_ms - last_ts) / 1000.0:.0f}s)"

    # (2) mutabakat (borsa pozisyonları çağıran tarafından verilmişse)
    if live_positions is not None:
        ours = []
        if cfg.db_path:
            try:
                with _connect_ro(cfg.db_path) as db:
                    db.row_factory = sqlite3.Row
                    for r in db.execute(
                            "SELECT symbol, direction, units FROM "
                            "positions WHERE status IN "
                            "('OPEN','SAFE_EXIT')"):
                        ours.append(dict(r))
            except (sqlite3.Error, FileNotFoundError) as e:
                report["observations"]["ledger"] = f"OKUNAMADI: {e}"
        rec = reconcile_positions(ours, live_positions, step_sizes)
        report["observations"]["reconcile"] = rec
        if rec["exchange_filter_unknown"]:
            report["actions"].append(
                {"action": "ALARM", "priority": "MEDIUM",
                 "what": "EXCHANGE_FILTER_UNKNOWN — stepSize bilinmeyen "
                         "sembollerde tolerans UYGULANMADI (fail-closed)"})
        if not rec["ok"]:
            if cfg.armed and st:
                cur = st.get()
                if cur["drift_count"] + 1 >= cfg.reconcile_confirm_cycles:
                    report["transitions"].append(
                        st.transition("RECONCILE_FAIL",
                                      "drift M çevrim doğrulandı",
                                      drift_count=cur["drift_count"] + 1))
                    report["actions"].append(
                        {"action": "OPERATOR_KILL_DECISION",
                         "priority": "P0",
                         "what": "RECONCILE_FAIL (ARMED) — kill K1 "
                                 "operatör kararı; bu modül sinyal "
                                 "GÖNDERMEZ (UNARMED aksiyonu değil, "
                                 "otomatik uygulama YOK)"})
                else:
                    report["transitions"].append(
                        st.transition("HEALTHY", "drift ilk gözlem",
                                      drift_count=cur["drift_count"] + 1))
                    report["actions"].append(
                        {"action": "ALARM", "priority": "HIGH",
                         "what": f"mutabakat drift ({len(rec['drift'])} "
                                 "sembol) — onay çevrimi "
                                 f"{cur['drift_count'] + 1}/"
                                 f"{cfg.reconcile_confirm_cycles}"})
            else:
                report["actions"].append(
                    {"action": "ALARM", "priority": "HIGH",
                     "what": f"mutabakat drift ({len(rec['drift'])} "
                             "sembol) — UNARMED: yalnız alarm, kill "
                             "KAPALI (risk limitleri operatör onaylı "
                             "değil)"})
            # süreç ölü + drift → en yüksek öncelik
            if st and st.get()["state"] == "PROCESS_DEAD":
                report["transitions"].append(
                    st.transition("DEAD_WITH_DRIFT", "ölü + drift"))
                report["actions"][-1]["priority"] = "P0"
        else:
            if st and st.get()["drift_count"] > 0:
                report["transitions"].append(
                    st.transition("HEALTHY", "drift çözüldü",
                                  drift_count=0))
    else:
        report["observations"]["reconcile"] = "SKIP — borsa pozisyonları " \
                                              "sağlanmadı (REST v1'de YOK)"

    # (3) kalp atışı (watchdog'un kendisi izlenir)
    if cfg.heartbeat_path:
        try:
            with open(cfg.heartbeat_path, "w", encoding="utf-8") as fh:
                json.dump({"ts_ms": now_ms, "state": st.get()["state"]
                           if st else "UNARMED",
                           "armed": cfg.armed}, fh)
        except OSError as e:
            report["observations"]["heartbeat"] = f"YAZILAMADI: {e}"

    report["final_state"] = st.get()["state"] if st else None
    return report


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="CANARY bağımsız watchdog — tek atımlık gözlem "
                    "(UNARMED varsayılan; sinyal GÖNDERMEZ; canlıya "
                    "bağlı DEĞİL)")
    ap.add_argument("--config", required=True,
                    help="watchdog config JSON (yoksa UNARMED)")
    ap.add_argument("--live-positions", default=None,
                    help="borsa pozisyonları JSON dosyası "
                         "[{symbol, positionAmt}] (opsiyonel)")
    ap.add_argument("--step-sizes", default=None,
                    help="stepSize haritası JSON {symbol: step} "
                         "(opsiyonel)")
    ap.add_argument("--operator-reset", action="store_true",
                    help="terminal durumu operatör sıfırlaması")
    ap.add_argument("--once", action="store_true", default=True)
    args = ap.parse_args(argv)

    cfg = WatchdogConfig.load(args.config)
    live_positions = None
    if args.live_positions:
        with open(args.live_positions, encoding="utf-8") as fh:
            live_positions = json.load(fh)
    step_sizes = None
    if args.step_sizes:
        with open(args.step_sizes, encoding="utf-8") as fh:
            step_sizes = json.load(fh)

    if args.operator_reset:
        if not cfg.state_db_path:
            ap.error("--operator-reset için config'te state_db_path gerekli")
        st = WatchdogState(cfg.state_db_path)
        print(json.dumps(st.operator_reset(), ensure_ascii=False))
        return 0

    report = run_cycle(cfg, live_positions, step_sizes)
    print(json.dumps(report, ensure_ascii=False, indent=1, default=str))
    # çıkış kodu: drift/ölü süreç bulunduysa 2 (alarm); temizse 0
    has_alarm = any(a.get("priority") in ("HIGH", "P0")
                    for a in report["actions"])
    return 2 if has_alarm else 0


if __name__ == "__main__":
    raise SystemExit(main())
