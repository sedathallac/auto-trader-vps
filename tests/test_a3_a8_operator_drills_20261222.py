"""BÖLÜM 2 — A3 MARGIN-CALL TÜKENME + A8 OPERATÖR-YANIT-YOK TATBİKATLARI
(2026-12-23).

CANARY V2 gerçek-para hazırlık görevi, BÖLÜM 2.2'nin iki eksik
senaryosu:

A8 (operatör yanıt vermiyor) — GERÇEK ÜRETİM KODU (canary_watchdog)
  üzerinde tatbikat: operatör onaylı ARMED config ile mutabakat drift'i
  çevrim sayısını doldurur → RECONCILE_FAIL terminal durumu + P0
  OPERATOR_KILL_DECISION kararı üretilir; modül SİNYAL GÖNDERMEZ ve
  RESTART ETMEZ; operatör sıfırlamadığı sürece durum terminalde kalır
  (yanıt yokluğunda sistem kendi kendine 'iyileşmez' — fail-closed).
  Bu, A8'in mevcut kodda UYGULANMIŞ kısmıdır. Sayısal A8 alanı
  (operator_unreachable_policy.max_accepted_loss_usdt) kodda YOKTUR —
  uydurma sayı yazılmaz; readiness matrisinde PARTIAL kalır.

A3 (margin-call yanıt tükenmesi) — SÖZLEŞME TATBİKATI (SPEC DRILL):
  D1_D7 paketi Bölüm 2'de önerilen margin_call_response alt şemasının
  (max_attempts / retry_interval_ms / total_deadline_ms /
  exhaustion_target — hepsi REQUIRED) YÜRÜTÜLEBİLİR özetidir. ÜRETİM
  KODU DEĞİLDİR; üretim uygulanmadığı için tatbikat, sözleşme
  semantiğinin (denemeler tavana/son tarihe kadar; tükenme tam-pozisyon
  acil azaltmayı TAM BİR KEZ tetikler ve kilitlenir; REQUIRED alan
  boş/geçersiz → ValueError) deterministik kanıtını üretir. Sahte
  saatle zamana bağlılık YOK; rastgelelik YOK.
"""
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import canary_watchdog  # noqa: E402


# ---------------------------------------------------------------------------
# A3 — margin_call_response sözleşme tatbikatı (SPEC DRILL; üretim değil)
# ---------------------------------------------------------------------------
class MarginCallResponseDrill:
    """D1_D7 paketi Bölüm 2 alt şemasının sözleşme modeli.

    Sözlük (hepsi REQUIRED; eksik/geçersiz → ValueError):
      max_attempts       : normal retry denemesi tavanı (>=1)
      retry_interval_ms  : denemeler arası minimum bekleme (>0)
      total_deadline_ms  : toplam son tarih (>0); dolarsa retry YOK
      exhaustion_target  : tükenme anındaki azaltma hedefi (0,1];
                           1.0 = tam pozisyon azaltma (A4 varsayımı)

    Durumlar: RETRY / EXHAUSTED (latch) / DONE. Sahte saat: çağıran
    her adımda now_ms verir; gerçek zaman kullanılmaz.
    """

    def __init__(self, max_attempts, retry_interval_ms,
                 total_deadline_ms, exhaustion_target):
        if not isinstance(max_attempts, int) or isinstance(max_attempts,
                                                           bool) \
                or max_attempts < 1:
            raise ValueError("max_attempts REQUIRED (>=1 tam sayı)")
        if not isinstance(retry_interval_ms, (int, float)) \
                or retry_interval_ms <= 0:
            raise ValueError("retry_interval_ms REQUIRED (>0)")
        if not isinstance(total_deadline_ms, (int, float)) \
                or total_deadline_ms <= 0:
            raise ValueError("total_deadline_ms REQUIRED (>0)")
        if not isinstance(exhaustion_target, (int, float)) \
                or not (0 < exhaustion_target <= 1):
            raise ValueError("exhaustion_target REQUIRED ((0,1]; "
                             "1.0 = tam pozisyon azaltma)")
        self.max_attempts = max_attempts
        self.retry_interval_ms = retry_interval_ms
        self.total_deadline_ms = total_deadline_ms
        self.exhaustion_target = exhaustion_target
        self.attempts = 0
        self.start_ms = None
        self.exhausted = False
        self.emergency_reductions = 0

    def next_action(self, now_ms):
        """Bir sonraki eylem kararı. now_ms: sahte saat (ms).
        Dönüş: {'action': 'RETRY'|'EXHAUSTED'|'DONE', ...}"""
        if self.start_ms is None:
            self.start_ms = now_ms
        if self.exhausted:
            return {"action": "DONE",
                    "attempts": self.attempts,
                    "reason": "tükenme kilidi (latch)"}
        if now_ms - self.start_ms >= self.total_deadline_ms:
            return self._exhaust("total_deadline_ms doldu")
        if self.attempts >= self.max_attempts:
            return self._exhaust("max_attempts doldu")
        if self.attempts > 0 and \
                now_ms - self.start_ms < self.attempts * \
                self.retry_interval_ms:
            return {"action": "WAIT",
                    "attempts": self.attempts,
                    "reason": "retry_interval_ms bekleniyor"}
        self.attempts += 1
        return {"action": "RETRY", "attempts": self.attempts,
                "reason": f"deneme {self.attempts}/{self.max_attempts}"}

    def _exhaust(self, reason):
        self.exhausted = True
        self.emergency_reductions += 1
        return {"action": "EXHAUSTED", "attempts": self.attempts,
                "reason": reason,
                "reduce_target": self.exhaustion_target,
                "emergency_reductions": self.emergency_reductions}


class TestA3MarginCallExhaustionContract(unittest.TestCase):
    """Sözleşme: denemeler sınırlı, son tarih bağlayıcı, tükenme tek
    atımlık acil azaltma ve latch."""

    def test_required_fields_validated(self):
        """REQUIRED alan boş/geçersiz → ValueError (sayı uydurma yok,
        varsayılan üretme yok)."""
        with self.assertRaises(ValueError):
            MarginCallResponseDrill(0, 1000, 60000, 1.0)
        with self.assertRaises(ValueError):
            MarginCallResponseDrill(3, 0, 60000, 1.0)
        with self.assertRaises(ValueError):
            MarginCallResponseDrill(3, 1000, 0, 1.0)
        with self.assertRaises(ValueError):
            MarginCallResponseDrill(3, 1000, 60000, 0.0)
        with self.assertRaises(ValueError):
            MarginCallResponseDrill(None, 1000, 60000, 1.0)

    def test_retry_never_exceeds_max_attempts(self):
        d = MarginCallResponseDrill(max_attempts=3, retry_interval_ms=100,
                                    total_deadline_ms=1_000_000,
                                    exhaustion_target=1.0)
        actions = []
        t = 0
        for _ in range(50):
            a = d.next_action(t)
            actions.append(a["action"])
            t += 100          # interval her seferinde dolmuş
        self.assertEqual(d.attempts, 3, "deneme tavanı aşıldı")
        self.assertEqual(actions.count("RETRY"), 3)
        self.assertEqual(actions.count("EXHAUSTED"), 1)
        # tükenmeden sonraki tüm eylemler latch içinde: DONE
        self.assertEqual(set(actions[actions.index("EXHAUSTED") + 1:]),
                         {"DONE"})

    def test_deadline_cuts_retries_before_max_attempts(self):
        d = MarginCallResponseDrill(max_attempts=100, retry_interval_ms=50,
                                    total_deadline_ms=120,
                                    exhaustion_target=1.0)
        a = d.next_action(0)
        t = 0
        while a["action"] in ("RETRY", "WAIT"):
            t += 50
            a = d.next_action(t)
        self.assertEqual(a["action"], "EXHAUSTED")
        self.assertIn("total_deadline_ms", a["reason"])
        self.assertLess(d.attempts, 100,
                        "son tarih dolmadan tavana ulaşılmamalıydı")

    def test_exhaustion_fires_once_and_latches(self):
        d = MarginCallResponseDrill(max_attempts=1, retry_interval_ms=10,
                                    total_deadline_ms=1_000_000,
                                    exhaustion_target=1.0)
        first = d.next_action(0)                     # RETRY (deneme 1)
        self.assertEqual(first["action"], "RETRY")
        second = d.next_action(10)                   # tavan doldu
        self.assertEqual(second["action"], "EXHAUSTED")
        self.assertEqual(second["reduce_target"], 1.0,
                         "A4 varsayımı: tam pozisyon azaltma")
        for t in (20, 30, 1000):
            after = d.next_action(t)
            self.assertEqual(after["action"], "DONE",
                             "tükenme sonrası yeni deneme/acil azaltma "
                             "YOK (latch)")
        self.assertEqual(d.emergency_reductions, 1,
                         "acil azaltma TAM BİR KEZ tetiklenmeli")

    def test_interval_enforced_between_retries(self):
        d = MarginCallResponseDrill(max_attempts=5, retry_interval_ms=1000,
                                    total_deadline_ms=1_000_000,
                                    exhaustion_target=1.0)
        self.assertEqual(d.next_action(0)["action"], "RETRY")
        early = d.next_action(500)                   # interval dolmadı
        self.assertEqual(early["action"], "WAIT")
        self.assertEqual(d.attempts, 1, "interval dolmadan deneme ATILMAZ")
        self.assertEqual(d.next_action(1000)["action"], "RETRY")
        self.assertEqual(d.attempts, 2)


# ---------------------------------------------------------------------------
# A8 — operatör yanıt vermiyor: gerçek watchdog koduyla tatbikat
# ---------------------------------------------------------------------------
class A8OperatorAbsentBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="a8-drill-")
        # bot defter DB'si: 1 OPEN pozisyon (mutabakat drift kaynağı)
        self.db_path = os.path.join(self.tmp.name, "ledger.db")
        con = sqlite3.connect(self.db_path)
        con.execute("CREATE TABLE positions (symbol TEXT, direction "
                    "TEXT, units REAL, status TEXT)")
        con.execute("INSERT INTO positions VALUES ('ETHUSDT','1',"
                    "0.5,'OPEN')")
        con.commit()
        con.close()
        # live_state DB: çalışan (yaşayan) worker pid → PROCESS_DEAD değil
        self.live_state_path = os.path.join(self.tmp.name, "live_state.db")
        con = sqlite3.connect(self.live_state_path)
        con.execute("CREATE TABLE live_state (key TEXT PRIMARY KEY, "
                    "value TEXT)")
        con.execute("INSERT INTO live_state VALUES ('worker_pid', ?)",
                    (str(os.getpid()),))
        con.commit()
        con.close()
        self.state_db_path = os.path.join(self.tmp.name, "wd_state.db")
        self.cfg = canary_watchdog.WatchdogConfig.from_dict({
            "db_path": self.db_path,
            "state_db_path": self.state_db_path,
            "heartbeat_path": os.path.join(self.tmp.name, "hb.json"),
            "live_state_db_path": self.live_state_path,
            # ARMED: operatör onayı + pozitif limitler (fail-closed kapı)
            "operator_approval": "operatör-onay-tatbikat-20261223",
            "daily_loss_limit_usdt": 100.0,
            "weekly_loss_limit_usdt": 500.0,
            "max_open_positions": 5,
            "reconcile_confirm_cycles": 2,
        })
        self.assertTrue(self.cfg.armed)

    def tearDown(self):
        self.tmp.cleanup()

    def _cycle(self, live_positions):
        """Borsa tarafı BOŞ (pozisyon kayboldu) → ledger'daki OPEN
        pozisyon drift'tir; operatör yok (yanıt verilmiyor)."""
        return canary_watchdog.run_cycle(
            self.cfg, live_positions=live_positions, step_sizes={})


class TestA8OperatorAbsentDrill(A8OperatorAbsentBase):
    def test_drift_confirms_to_terminal_with_kill_decision(self):
        """İki çevrim drift → RECONCILE_FAIL terminal + P0
        OPERATOR_KILL_DECISION kararı (karar — otomatik uygulama değil)."""
        r1 = self._cycle(live_positions=[])
        self.assertEqual(r1["observations"]["reconcile"]["ok"], False)
        r2 = self._cycle(live_positions=[])
        states = [t["to"] for t in r2["transitions"]]
        self.assertIn("RECONCILE_FAIL", states)
        kill = [a for a in r2["actions"]
                if a.get("action") == "OPERATOR_KILL_DECISION"]
        self.assertTrue(kill, "P0 kill kararı üretilmeli")
        self.assertEqual(kill[0]["priority"], "P0")

    def test_terminal_persists_while_operator_silent(self):
        """Operatör sıfırlamadığı sürece terminal durumda KALIR —
        sistem kendi kendine iyileşmez (yanıt-yokluk fail-closed)."""
        self._cycle(live_positions=[])
        self._cycle(live_positions=[])
        st = canary_watchdog.WatchdogState(self.state_db_path)
        self.assertEqual(st.get()["state"], "RECONCILE_FAIL")
        for _ in range(5):                     # operatör hâlâ yok
            self._cycle(live_positions=[])
        self.assertEqual(st.get()["state"], "RECONCILE_FAIL",
                         "terminal durum operatörsüz terk edilmemeli")
        # pozisyon geri gelse (drift çözülse) BİLE terminal kalır:
        self._cycle(live_positions=[{"symbol": "ETHUSDT",
                                     "positionAmt": 0.5}])
        self.assertEqual(st.get()["state"], "RECONCILE_FAIL")

    def test_watchdog_takes_no_autonomous_action(self):
        """Modül sinyal göndermez / restart etmez: eylem kümesi yalnız
        ALARM ve OPERATOR_KILL_DECISION (karar) olabilir."""
        for _ in range(4):
            r = self._cycle(live_positions=[])
            for a in r["actions"]:
                self.assertIn(a["action"],
                              ("ALARM", "OPERATOR_KILL_DECISION"),
                              f"otonom eylem sızdı: {a}")
                if a["action"] == "OPERATOR_KILL_DECISION":
                    self.assertIn("operatör kararı",
                                  a["what"] + a.get("what", ""))

    def test_operator_reset_is_the_only_exit(self):
        self._cycle(live_positions=[])
        self._cycle(live_positions=[])
        st = canary_watchdog.WatchdogState(self.state_db_path)
        self.assertEqual(st.get()["state"], "RECONCILE_FAIL")
        # operatör sıfırlaması (yanıt GELDİ senaryosu) → UNARMED
        res = st.operator_reset()
        self.assertEqual(res["to"], "UNARMED")
        self.assertEqual(st.get()["state"], "UNARMED")
        # sıfırlama sonrası drift yeniden ölçülebilir (drift_count=0)
        r = self._cycle(live_positions=[])
        self.assertEqual(
            r["observations"]["reconcile"]["drift"] and True, True)


if __name__ == "__main__":
    unittest.main()
