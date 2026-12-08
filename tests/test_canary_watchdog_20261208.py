"""canary_watchdog birim testleri (onarım görevi §4F — Talimat F §6 C3
kapanışının İZOLE UYGULAMASI).

GÜVENLİK SÖZLEŞMESİ testleri:
  - bot DB'sine yazma DENEMESİ sqlite3.OperationalError üretir (mode=ro)
  - config yok/eksik/onaysız → UNARMED (fail-closed)
  - ARMED yalnız operator_approval + pozitif limitlerle
  - terminal durumdan çıkış yalnız operatör reset'iyle
  - modül SİNYAL GÖNDERMEZ (kill eylemi kodda yok — karar üretir)
Tüm senaryolar tempfile/fixture — ağ YOK, canlı DB YOK.
"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import canary_watchdog as cw  # noqa: E402
from canary_watchdog import (  # noqa: E402
    WatchdogConfig, WatchdogState, process_liveness, reconcile_positions,
    run_cycle)

T0 = 1733640000000


def _bot_db(td, with_pos=True):
    """Küçük bir canary-şemalı defter DB'si (yalnız izlenen tablolar)."""
    p = os.path.join(td, "bot.db")
    db = sqlite3.connect(p)
    db.executescript(
        "CREATE TABLE positions (pos_id INTEGER PRIMARY KEY, symbol TEXT,"
        " direction INTEGER, units REAL, entry_px REAL, status TEXT);"
        "CREATE TABLE canary_state (key TEXT PRIMARY KEY, value TEXT);"
        "CREATE TABLE live_state (key TEXT PRIMARY KEY, value TEXT);")
    if with_pos:
        db.execute("INSERT INTO positions VALUES (1,'ETHUSDT',1,0.5,"
                   "2000.0,'OPEN')")
    db.commit()
    db.close()
    return p


def _live_state_db(td, pid):
    p = os.path.join(td, "live.db")
    db = sqlite3.connect(p)
    db.executescript("CREATE TABLE live_state (key TEXT PRIMARY KEY,"
                     " value TEXT);")
    db.execute("INSERT INTO live_state VALUES ('worker_pid', ?)",
               (str(pid),))
    db.commit()
    db.close()
    return p


class TestReadOnlyEnforcement(unittest.TestCase):
    """Bot DB'sine yazma fiziksel olarak reddedilmeli (mode=ro)."""

    def test_write_rejected(self):
        with tempfile.TemporaryDirectory() as td:
            p = _bot_db(td)
            db = cw._connect_ro(p)
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("INSERT INTO positions VALUES "
                           "(99,'X',1,1,1,'OPEN')")
            db.close()

    def test_missing_db_raises(self):
        with self.assertRaises(FileNotFoundError):
            cw._connect_ro("/nonexistent/bot.db")


class TestProcessLiveness(unittest.TestCase):
    def test_self_alive(self):
        r = process_liveness(os.getpid())
        self.assertTrue(r["alive"])
        self.assertIsNotNone(r["state"])

    def test_invalid_pid(self):
        for bad in (0, -1, None, "x"):
            r = process_liveness(bad)
            self.assertFalse(r["alive"])

    def test_dead_pid(self):
        # PID 1 root'a aittir; yüksek görünmeyen bir PID seç ve süreç
        # yokluğunu doğrula (gerçek bir zombi yaratmadan)
        r = process_liveness(2 ** 22 + 7)   # 4M+ — çekirdek PID alanı dışı
        # /proc/{pid} yok → alive False (state None)
        self.assertFalse(r["alive"])


class TestReconcilePositions(unittest.TestCase):
    def test_exact_match_ok(self):
        r = reconcile_positions(
            [{"symbol": "ETHUSDT", "direction": 1, "units": 0.5}],
            [{"symbol": "ETHUSDT", "positionAmt": 0.5}])
        self.assertTrue(r["ok"])
        self.assertEqual(r["drift"], [])

    def test_missing_on_exchange(self):
        r = reconcile_positions(
            [{"symbol": "ETHUSDT", "direction": 1, "units": 0.5}], [])
        self.assertFalse(r["ok"])
        self.assertEqual(r["drift"][0]["kind"], "MISSING_ON_EXCHANGE")

    def test_unowned_position(self):
        r = reconcile_positions(
            [], [{"symbol": "ETHUSDT", "positionAmt": 0.5}])
        self.assertFalse(r["ok"])
        self.assertEqual(r["drift"][0]["kind"], "UNOWNED_POSITION")

    def test_direction_flip_is_drift(self):
        r = reconcile_positions(
            [{"symbol": "ETHUSDT", "direction": 1, "units": 0.5}],
            [{"symbol": "ETHUSDT", "positionAmt": -0.5}])
        self.assertFalse(r["ok"])
        self.assertEqual(r["drift"][0]["kind"], "SIZE_MISMATCH")
        self.assertIn("yön", r["drift"][0]["note"])

    def test_step_quantization_tolerance(self):
        """stepSize ızgarası içindeki fark drift DEĞİLDİR (C3 §4)."""
        r = reconcile_positions(
            [{"symbol": "ETHUSDT", "direction": 1, "units": 0.5004}],
            [{"symbol": "ETHUSDT", "positionAmt": 0.5}],
            {"ETHUSDT": 0.001})
        self.assertTrue(r["ok"])

    def test_beyond_half_step_is_drift(self):
        r = reconcile_positions(
            [{"symbol": "ETHUSDT", "direction": 1, "units": 0.51}],
            [{"symbol": "ETHUSDT", "positionAmt": 0.5}],
            {"ETHUSDT": 0.001})
        self.assertFalse(r["ok"])

    def test_unknown_filter_strict_equality(self):
        """stepSize bilinmiyorsa tolerans UYGULANMAZ (fail-closed)."""
        r = reconcile_positions(
            [{"symbol": "ETHUSDT", "direction": 1, "units": 0.5001}],
            [{"symbol": "ETHUSDT", "positionAmt": 0.5}])
        self.assertFalse(r["ok"])
        self.assertIn("ETHUSDT", r["exchange_filter_unknown"])
        self.assertEqual(r["drift"][0]["kind"], "SIZE_MISMATCH")

    def test_zero_exchange_amount_ignored(self):
        r = reconcile_positions(
            [], [{"symbol": "ETHUSDT", "positionAmt": 0}])
        self.assertTrue(r["ok"])


class TestWatchdogConfig(unittest.TestCase):
    def test_empty_is_unarmed(self):
        self.assertFalse(WatchdogConfig().armed)

    def test_missing_file_unarmed(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = WatchdogConfig.load(os.path.join(td, "yok.json"))
            self.assertFalse(cfg.armed)

    def test_limits_without_approval_unarmed(self):
        """Operatör onayı YOKSA limitler NE OLURSA OLSUN UNARMED."""
        cfg = WatchdogConfig(daily_loss_limit_usdt=10,
                             weekly_loss_limit_usdt=50,
                             max_open_positions=2)
        self.assertFalse(cfg.armed)

    def test_approval_with_limits_armed(self):
        cfg = WatchdogConfig(operator_approval="operatör onayı 2026-12-08",
                             daily_loss_limit_usdt=10,
                             weekly_loss_limit_usdt=50,
                             max_open_positions=2)
        self.assertTrue(cfg.armed)

    def test_approval_without_limits_unarmed(self):
        cfg = WatchdogConfig(operator_approval="onay")
        self.assertFalse(cfg.armed)

    def test_invalid_config_rejected(self):
        with self.assertRaises(ValueError):
            WatchdogConfig.from_dict({"daily_loss_limit_usdt": "x"})
        with self.assertRaises(ValueError):
            WatchdogConfig.from_dict({"max_open_positions": -1})
        with self.assertRaises(ValueError):
            WatchdogConfig.from_dict({"reconcile_confirm_cycles": 0})
        with self.assertRaises(ValueError):
            WatchdogConfig.from_dict({"heartbeat_stale_s": -5})
        with self.assertRaises(ValueError):
            WatchdogConfig.from_dict("dize değil")


class TestWatchdogState(unittest.TestCase):
    def _st(self, td):
        return WatchdogState(os.path.join(td, "wd.db"))

    def test_initial_state_unarmed(self):
        with tempfile.TemporaryDirectory() as td:
            self.assertEqual(self._st(td).get()["state"], "UNARMED")

    def test_transition(self):
        with tempfile.TemporaryDirectory() as td:
            st = self._st(td)
            t = st.transition("PROCESS_DEAD", "pid ölü")
            self.assertTrue(t["applied"])
            self.assertEqual(st.get()["state"], "PROCESS_DEAD")

    def test_terminal_requires_operator(self):
        with tempfile.TemporaryDirectory() as td:
            st = self._st(td)
            st.transition("RECONCILE_FAIL", "drift")
            t = st.transition("HEALTHY", "kendi kendine")
            self.assertFalse(t["applied"])      # terminal → çıkış YOK
            t2 = st.operator_reset()
            self.assertTrue(t2["applied"])
            self.assertEqual(st.get()["state"], "UNARMED")

    def test_state_survives_reopen(self):
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "wd.db")
            WatchdogState(p).transition("PROCESS_DEAD", "x")
            self.assertEqual(WatchdogState(p).get()["state"],
                             "PROCESS_DEAD")


class TestRunCycle(unittest.TestCase):
    def _cfg(self, td, **kw):
        return WatchdogConfig(
            db_path=_bot_db(td), state_db_path=os.path.join(td, "wd.db"),
            heartbeat_path=os.path.join(td, "hb.json"), **kw)

    def test_unarmed_drift_alarm_only(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = self._cfg(td)
            rep = run_cycle(cfg, [{"symbol": "ETHUSDT",
                                   "positionAmt": 0.4}])
            # drift VAR ama UNARMED → yalnız alarm, kill KAPALI
            self.assertFalse(rep["armed"])
            self.assertTrue(any("UNARMED" in a["what"]
                                for a in rep["actions"]))
            self.assertFalse(any("OPERATOR_KILL_DECISION" == a["action"]
                                 for a in rep["actions"]))

    def test_armed_drift_confirm_cycles(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = self._cfg(td, operator_approval="onay",
                            daily_loss_limit_usdt=10,
                            weekly_loss_limit_usdt=50,
                            max_open_positions=2,
                            reconcile_confirm_cycles=2)
            lp = [{"symbol": "ETHUSDT", "positionAmt": 0.4}]
            rep1 = run_cycle(cfg, lp, now_ms=T0)
            # ilk gözlem: alarm, RECONCILE_FAIL YOK
            self.assertFalse(any(t["to"] == "RECONCILE_FAIL"
                                 for t in rep1["transitions"]))
            rep2 = run_cycle(cfg, lp, now_ms=T0 + 5000)
            # ikinci çevrim: M=2 doğrulandı → RECONCILE_FAIL
            self.assertTrue(any(t["to"] == "RECONCILE_FAIL"
                                for t in rep2["transitions"]))
            # kill KARARI üretilir ama modül sinyal GÖNDERMEZ
            self.assertTrue(any(
                a["action"] == "OPERATOR_KILL_DECISION"
                for a in rep2["actions"]))

    def test_drift_resolved_resets(self):
        """UNARMED: sayaç tutulmaz (yalnız gözlem); ARMED: M altı drift
        çözülürse sayaç sıfırlanır (RECONCILE_FAIL terminal KALMAZ)."""
        with tempfile.TemporaryDirectory() as td:
            # UNARMED — drift görülür ama sayaç/terminal YOK
            cfg = self._cfg(td)
            run_cycle(cfg, [{"symbol": "ETHUSDT", "positionAmt": 0.4}],
                      now_ms=T0)
            run_cycle(cfg, [{"symbol": "ETHUSDT", "positionAmt": 0.5}],
                      now_ms=T0 + 5000)
            st = WatchdogState(cfg.state_db_path)
            self.assertEqual(st.get()["drift_count"], 0)
            self.assertEqual(st.get()["state"], "UNARMED")
        with tempfile.TemporaryDirectory() as td:
            # ARMED, M=3: tek drift (doğrulama altı) → çözülünce sıfır
            cfg = self._cfg(td, operator_approval="onay",
                            daily_loss_limit_usdt=10,
                            weekly_loss_limit_usdt=50,
                            max_open_positions=2,
                            reconcile_confirm_cycles=3)
            run_cycle(cfg, [{"symbol": "ETHUSDT", "positionAmt": 0.4}],
                      now_ms=T0)
            st = WatchdogState(cfg.state_db_path)
            self.assertEqual(st.get()["drift_count"], 1)
            self.assertEqual(st.get()["state"], "HEALTHY")
            run_cycle(cfg, [{"symbol": "ETHUSDT", "positionAmt": 0.5}],
                      now_ms=T0 + 5000)
            self.assertEqual(st.get()["drift_count"], 0)

    def test_process_dead(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = self._cfg(td, live_state_db_path=_live_state_db(
                td, 2 ** 22 + 7))
            rep = run_cycle(cfg, None, now_ms=T0)
            self.assertTrue(any(a["what"].startswith("PROCESS_DEAD")
                                for a in rep["actions"]))
            self.assertEqual(rep["final_state"], "PROCESS_DEAD")

    def test_process_alive(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = self._cfg(td, live_state_db_path=_live_state_db(
                td, os.getpid()))
            rep = run_cycle(cfg, None, now_ms=T0)
            self.assertFalse(any("PROCESS_DEAD" in str(a)
                                 for a in rep["actions"]))

    def test_no_reconcile_when_not_provided(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = self._cfg(td)
            rep = run_cycle(cfg, None)
            self.assertIn("SKIP", rep["observations"]["reconcile"])

    def test_heartbeat_written(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = self._cfg(td)
            run_cycle(cfg, None, now_ms=T0)
            with open(cfg.heartbeat_path) as f:
                hb = json.load(f)
            self.assertEqual(hb["ts_ms"], T0)
            self.assertFalse(hb["armed"])

    def test_heartbeat_stale(self):
        with tempfile.TemporaryDirectory() as td:
            log = os.path.join(td, "live_cycles.jsonl")
            with open(log, "w") as f:
                f.write(json.dumps({"t": T0, "kind": "cycle"}) + "\n")
            cfg = self._cfg(td, cycles_log_path=log,
                            heartbeat_stale_s=30.0)
            rep = run_cycle(cfg, None, now_ms=T0 + 60_000)
            self.assertTrue(any(a["what"].startswith("HEARTBEAT_STALE")
                                for a in rep["actions"]))

    def test_heartbeat_fresh(self):
        with tempfile.TemporaryDirectory() as td:
            log = os.path.join(td, "live_cycles.jsonl")
            with open(log, "w") as f:
                f.write(json.dumps({"t": T0, "kind": "cycle"}) + "\n")
            cfg = self._cfg(td, cycles_log_path=log,
                            heartbeat_stale_s=30.0)
            rep = run_cycle(cfg, None, now_ms=T0 + 10_000)
            self.assertFalse(any("HEARTBEAT_STALE" in str(a)
                                 for a in rep["actions"]))

    def test_heartbeat_log_missing(self):
        with tempfile.TemporaryDirectory() as td:
            cfg = self._cfg(td,
                            cycles_log_path=os.path.join(td, "yok.jsonl"),
                            heartbeat_stale_s=30.0)
            rep = run_cycle(cfg, None, now_ms=T0)
            self.assertTrue(any("HEARTBEAT_LOG_UNREADABLE" in str(a)
                                for a in rep["actions"]))

    def test_read_ledger_positions(self):
        """run_cycle defteri (bot DB, mode=ro) gerçekten okur."""
        with tempfile.TemporaryDirectory() as td:
            cfg = self._cfg(td)
            rep = run_cycle(cfg, [{"symbol": "ETHUSDT", "positionAmt": 0.5}])
            rec = rep["observations"]["reconcile"]
            self.assertTrue(rec["ok"])   # defter 0.5 ↔ borsa 0.5


class TestNoSignalCapability(unittest.TestCase):
    def test_module_sends_no_signals(self):
        """Modül kodunda os.kill/signal.send YOK olmalı (statik garanti)."""
        import inspect
        src = inspect.getsource(cw)
        for banned in ("os.kill", "signal.raise_signal", "SIGKILL",
                       "SIGTERM", "subprocess"):
            self.assertNotIn(banned, src,
                             f"watchdog {banned} içermemeli (sinyal YOK)")


if __name__ == "__main__":
    unittest.main()
