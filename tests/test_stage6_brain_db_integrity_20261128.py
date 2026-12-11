"""CANARY MASTER AŞAMA 6 (P1) 2026-11-28 — BEYİN DB BÜTÜNLÜĞÜ testleri:
`_last_cycled_data_bar` okuma-hatası yönü + commit-başarısız işaretleme.

Yalnızca BU aşamanın YENİ senaryoları (önceki paketler TEKRAR
ÇALIŞTIRILMAZ — Aşama 10 tam suite istisnası):

S6-A — `_last_cycled_data_bar` DB okuma hatasında barı TARANMIŞ sayma:
  eski except dalı ŞU ANKİ veri barını döndürüyordu → serve() az önce
  kapanan barı 'taranmış' görüp sessizce ATLIYORDU. Beyin birincil
  sinyal kaynağıdır (canary brain.db'yi okur) → atlanan bardaki gerçek
  flip HİÇ üretilmezdi. Yeniden tarama ise Aşama 3 karar kimliği (bar
  açılışı) + canary brainsig yaşam döngüsüyle mükerrer-GÜVENLİDİR.
  Düzeltme: okuma hatasında −1 (fail-toward-scan — bar asla atlanmaz;
  en kötü durum aynı veri barı bir kez yeniden taranır) + hata kayda
  yazılır (log yazımı başarısızsa yutulur — işaretleme kararı bozulmaz).

S6-B — commit-başarısız işaretleme (serve bar-işaretleme ↔ commit):
  run_cycle'ın SON işlemi write_cycle (DB commit) DEĞİL, onun SONRASINDA
  gelen jsonl _log çağrısıdır. Log yazımı başarısız olursa (disk dolu
  vb.) döngü serve() except'ine DÜŞER → bar 'taranmadı' işaretlenir →
  aynı veri barı yeniden taranır → brain_cycles + prediction_records
  MÜKERRER işlenir (commit BAŞARILI olmasına rağmen). Düzeltme: commit
  sonrası log hatası döngüyü başarısız YAPMAZ (stderr'e düşer; işaretleme
  kalıcı kayıtla = DB commit ile hizalanır). S6-B2: serve hata-dalındaki
  _log da başarısız olursa döngü ÖLMEMELİ (retry işaretlemesi kaybolur).

Düzenek: BrainRunner + enjekte edilebilir saat/uyku (test_brain_serve_fix
kalıbı); gerçek run_cycle AĞ YOK — yalnız _universe/_market_snapshots
instance yamaları (boş evren; hesap anahtarsız → None; canary_db yok →
not). Ağ izolasyonu koşu katmanında: unshare -Urn (bkz. aşama raporu).
"""
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from types import SimpleNamespace

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_brain_runner import (  # noqa: E402
    BAR_MS, MARKET_SNAPSHOT_DELAY_S, BrainRunner, serve_next_action)

DELAY_MS = MARKET_SNAPSHOT_DELAY_S * 1000
# bar sınırına HİZALI taban (tüm testlerde ortak)
BASE = (1_795_000_000_000 // BAR_MS + 1) * BAR_MS


class _Stop(Exception):
    """serve() döngüsünü sonlandırmak için imleç (test_brain_serve_fix
    kalıbı — sleep_fn saati ilerletir ve stop_after aşılınca fırlatır)."""


def _runner(tmp, state):
    """Enjekte edilebilir saat/uyku ile BrainRunner (ağ YOK)."""
    def clock():
        return state["now"]

    def sleep_fn(s):
        state["now"] += int(s * 1000)
        if state.get("stop_after") is not None and \
                state["now"] > state["stop_after"]:
            raise _Stop()

    return BrainRunner(db_path=os.path.join(tmp, "brain.db"),
                       log_dir=tmp, sleep=sleep_fn, now_ms=clock)


def _summary(ts, cycle_id=1):
    return {"cycle_id": cycle_id, "ts": ts, "decision": "NO_TRADE",
            "universe_eligible": 0, "market_data_covered": 0, "liquid": 0,
            "history_warm": 0, "scored": 0, "candidates": 0,
            "long_candidates": 0, "short_candidates": 0, "rejected": 0,
            "no_trade_symbols": 0, "model_version": "m",
            "funnel": {}, "notes": []}


def _bad_log(name, obj):
    raise OSError("disk full (sahte)")


# ---------------------------------------------------------------------------
# S6-A — _last_cycled_data_bar: okuma hatası barı ATLANMAZ
# ---------------------------------------------------------------------------

class TestLastCycledDataBar(unittest.TestCase):

    # REGRESYON — sağlıklı boş DB → −1 (ilk fırsatta tarar)
    def test_healthy_empty_db_returns_minus_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            r = _runner(tmp, {"now": BASE + 3 * 3600 * 1000,
                              "stop_after": None})
            try:
                self.assertEqual(r._last_cycled_data_bar(), -1)
            finally:
                r.db.close()

    # REGRESYON — sağlıklı DB: son döngü ts'inden doğru veri barı
    def test_healthy_db_after_cycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            ts = BASE + 3 * 3600 * 1000
            r = _runner(tmp, {"now": ts, "stop_after": None})
            try:
                r.db.write_cycle(_summary(ts), [])
                self.assertEqual(r._last_cycled_data_bar(),
                                 ts // BAR_MS - 1)
            finally:
                r.db.close()

    # S6-A — okuma hatasında ŞU ANKİ veri barı DEĞİL −1 döner
    # (eski davranış: barı taranmış sayıp sessizce atlıyordu)
    def test_read_error_returns_minus_one_not_current_bar(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = BASE + 3 * 3600 * 1000
            r = _runner(tmp, {"now": now, "stop_after": None})
            try:
                r.db.db.close()      # execute → sqlite3.ProgrammingError
                self.assertEqual(r._last_cycled_data_bar(), -1)
            finally:
                r.db.close()

    # S6-A — okuma hatası GÖRÜNÜR olur (brain_cycles.jsonl kaydı)
    def test_read_error_logged(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = BASE + 3 * 3600 * 1000
            r = _runner(tmp, {"now": now, "stop_after": None})
            try:
                r.db.db.close()
                r._last_cycled_data_bar()
                with open(os.path.join(tmp, "brain_cycles.jsonl")) as f:
                    entries = [json.loads(line) for line in f if line]
                self.assertTrue(any(
                    e.get("kind") == "BRAIN_DB_READ_ERROR"
                    for e in entries))
            finally:
                r.db.close()

    # S6-A — hata kaydı YAZILAMAZSA bile işaretleme kararı bozulmaz
    # (log hatası yutulur; −1 döner, fırlamaz)
    def test_read_error_log_failure_swallowed(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = BASE + 3 * 3600 * 1000
            r = _runner(tmp, {"now": now, "stop_after": None})
            try:
                r.db.db.close()
                r._log = _bad_log
                self.assertEqual(r._last_cycled_data_bar(), -1)
            finally:
                r.db.close()

    # S6-A (serve düzeyi) — başlangıçta okuma hatası: bar ATLANMAZ,
    # döngü BU veri barı için atılır (eski davranış: sleep'a dalardı)
    def test_serve_cycles_after_startup_read_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = BASE + DELAY_MS + 5_000
            state = {"now": now, "calls": 0,
                     "stop_after": now + 2_000_000}
            r = _runner(tmp, state)

            def run_cycle():
                state["calls"] += 1
                state["now"] += 50_000

            r.run_cycle = run_cycle
            r.db.db.close()         # başlangıç okuma hatası
            with self.assertRaises(_Stop):
                r.serve()
            self.assertEqual(state["calls"], 1)   # bar tarandı (atlanmadı)


# ---------------------------------------------------------------------------
# S6-B — commit-başarısız işaretleme (işaretleme ↔ kalıcı kayıt hizası)
# ---------------------------------------------------------------------------

class TestCommitMarking(unittest.TestCase):

    def _offline_runner(self, tmp, state):
        """Gerçek run_cycle, ağ YOK: boş evren + boş anlık görüntüler."""
        r = _runner(tmp, state)
        r._universe = lambda: ([], SimpleNamespace(coins=[]), None)
        r._market_snapshots = lambda: ({}, {}, {})
        return r

    # S6-B — commit SONRASI log hatası döngüyü başarısız YAPMAZ:
    # write_cycle DB'ye işlendi (kanıtı aşağıda), run_cycle döner
    def test_log_failure_after_commit_cycle_still_succeeds(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = BASE + DELAY_MS + 5_000
            r = self._offline_runner(tmp, {"now": now, "stop_after": None})
            r._log = _bad_log
            err, buf = None, io.StringIO()
            try:
                with redirect_stderr(buf):
                    summary = r.run_cycle()
            except Exception as e:          # BUGÜN: OSError (log, commit'ten
                summary, err = None, e      # SONRA) — döngü başarısız sayılır
            self.assertIsNone(err)
            self.assertEqual(summary["decision"], "NO_TRADE")
            # kalıcı kayıt işlendi (commit BAŞARILI — kusurun özü)
            n = r.db.db.execute(
                "SELECT COUNT(*) FROM brain_cycles").fetchone()[0]
            self.assertEqual(n, 1)
            # görünürlük stderr'e düştü
            self.assertIn("BRAIN_CYCLE_LOG_ERROR", buf.getvalue())
            r.db.close()

    # S6-B (serve düzeyi) — yalnız log bozukken aynı veri barı YENİDEN
    # taranmaz: her veri barı bir döngü (mükerrer brain_cycles YOK)
    def test_serve_no_rescan_when_only_log_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = BASE + DELAY_MS + 5_000
            state = {"now": now,
                     "stop_after": BASE + BAR_MS + DELAY_MS + 200_000}
            r = self._offline_runner(tmp, state)
            r._log = _bad_log

            real_run_cycle = r.run_cycle
            calls = {"n": 0}

            def counting_run_cycle():
                calls["n"] += 1
                return real_run_cycle()

            r.run_cycle = counting_run_cycle
            buf = io.StringIO()
            with self.assertRaises(_Stop):
                with redirect_stderr(buf):
                    r.serve()
            # 2 veri barı = 2 döngü (üçüncüsü YOK — aynı bar yeniden
            # taranmadı; BUGÜN: ilk _log hatası serve dışına taşar)
            self.assertEqual(calls["n"], 2)
            n = r.db.db.execute(
                "SELECT COUNT(*) FROM brain_cycles").fetchone()[0]
            self.assertEqual(n, 2)
            r.db.close()

    # S6-B2 — hata-dalı kaydı yazılamazsa serve ÖLMEZ: retry sürer
    # (BUGÜN: except içindeki _log hatası serve'ı öldürür)
    def test_serve_error_log_failure_does_not_kill_loop(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = BASE + DELAY_MS + 5_000
            state = {"now": now, "fails": 0, "oks": 0,
                     "stop_after": now + 2_000_000}
            r = _runner(tmp, state)

            def run_cycle():
                if state["fails"] < 2:
                    state["fails"] += 1
                    raise RuntimeError("sahte ag hatasi")
                state["oks"] += 1

            r.run_cycle = run_cycle
            r._log = _bad_log          # hata kaydı da yazılamıyor
            buf = io.StringIO()
            with self.assertRaises(_Stop):
                with redirect_stderr(buf):
                    r.serve()
            self.assertEqual(state["fails"], 2)
            self.assertEqual(state["oks"], 1)    # retry aynı veri barında
            self.assertIn("BRAIN_CYCLE_ERROR_LOG_ERROR", buf.getvalue())
            r.db.close()

    # REGRESYON — döngü hatası kayda geçer + aynı veri barında retry
    def test_cycle_error_logged_and_retried(self):
        with tempfile.TemporaryDirectory() as tmp:
            now = BASE + DELAY_MS + 5_000
            state = {"now": now, "fails": 0, "oks": 0,
                     "stop_after": now + 2_000_000}
            r = _runner(tmp, state)

            def run_cycle():
                if state["fails"] < 1:
                    state["fails"] += 1
                    raise RuntimeError("sahte ag hatasi")
                state["oks"] += 1

            r.run_cycle = run_cycle
            with self.assertRaises(_Stop):
                r.serve()
            self.assertEqual(state["fails"], 1)
            self.assertEqual(state["oks"], 1)
            with open(os.path.join(tmp, "brain_cycles.jsonl")) as f:
                entries = [json.loads(line) for line in f if line]
            self.assertTrue(any(
                e.get("kind") == "BRAIN_CYCLE_ERROR" and
                "sahte ag hatasi" in e.get("error", "")
                for e in entries))
            r.db.close()


if __name__ == "__main__":
    unittest.main()
