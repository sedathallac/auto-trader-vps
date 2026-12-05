"""GÖREV 9 §11 (2026-12-02) — imleç-sıfırlama YARIŞI regresyon testleri.

KÖK NEDEN (kanıt: ~/canary-task9-analysis/stress_test06_repro.py, 800
iterasyon, düzeltme ÖNCESİ 2 istisna; tam suit 1. koşuşunda
test_06 worker'ında KeyError 'protection_status'):
  LiveCanary._db_execute kilidi yalnız execute sırasında tutuyor,
  fetchone/fetchall çağrıcıda KİLİTSİZ çalışıyordu; self.db.commit()/
  rollback() de kilidi tamamen baypas ediyordu. Eşzamanlı commit/rollback
  açık imleci SIFIRLAR → fetchone None/kısa sonuç döndürür:
    - SELECT COUNT(*) ... .fetchone()[0] → TypeError 'NoneType' not
      subscriptable (COUNT her zaman tam satır döndürür — None İMKÂNSIZ,
      gördüysen imleç sıfırlanmıştır);
    - _live_pos_row: dict(zip(keys, kısa_satır)) → KeyError.
  RiskManager (canary_risk.py) bu deseni ZATEN doğru kullanıyor
  (execute+fetch+commit tek RLock atomu); hata yalnız canary_live'taydı.

DÜZELTME: _db_fetchone/_db_fetchall (execute+fetch TEK kilik atomda) +
_db_commit/_db_rollback (aynı kilit). Bu dosya düzeltmenin KANITINI
deterministik olarak üretir:
  1. karşılıklı dışlama — commit kilidi TUTARKEN fetch BLOKLANMALI;
  2. execute kilit ALTINDA çağrılmalı (yapısal);
  3. senaryo döngüsü — gerçek 3-worker yarışı tekrar tekrar, istisnasız.
"""
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.blok28_1_fake import T0, FakeClock, FakeExchange, make_canary, prime


class DbCursorRaceBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.lc = make_canary(self.tmp.name, self.ex)
        prime(self.lc)

    def tearDown(self):
        self.tmp.cleanup()


class TestMutualExclusion(DbCursorRaceBase):
    """DÜZELTMENİN ÇEKİRDEK KANITI: commit ile fetch aynı kilidi paylaşır."""

    def test_commit_holding_lock_blocks_fetch(self):
        entered = threading.Event()
        release = threading.Event()
        real_db = self.lc.db

        class CommitSpy:
            """Gerçek bağlantı vekili: commit girince MANUEL duraklar."""

            def commit(self):
                entered.set()
                release.wait(10)
                real_db.commit()

            def __getattr__(self, name):
                return getattr(real_db, name)

        self.lc.db = CommitSpy()
        try:
            t = threading.Thread(target=self.lc._db_commit)
            t.start()
            self.assertTrue(entered.wait(5), "commit başlamadı")
            # commit ŞU AN self._lock'u TUTUYOR → fetch kilide takılmalı
            fetched = threading.Event()

            def do_fetch():
                row = self.lc._db_fetchone(
                    "SELECT COUNT(*) FROM live_orders")
                self.assertIsNotNone(row)   # COUNT hiçbir koşulda None olamaz
                fetched.set()

            t2 = threading.Thread(target=do_fetch)
            t2.start()
            self.assertFalse(fetched.wait(0.3),
                             msg="fetch, commit kilidini tutarken SERBEST "
                                 "koştu — karşılıklı dışlama YOK (yarış "
                                 "geri döndü)")
            release.set()
            t.join(10)
            t2.join(10)
            self.assertTrue(fetched.is_set())
        finally:
            self.lc.db = real_db

    def test_rollback_holding_lock_blocks_fetch(self):
        entered = threading.Event()
        release = threading.Event()
        real_db = self.lc.db

        class RollbackSpy:
            def rollback(self):
                entered.set()
                release.wait(10)
                real_db.rollback()

            def __getattr__(self, name):
                return getattr(real_db, name)

        self.lc.db = RollbackSpy()
        try:
            t = threading.Thread(target=self.lc._db_rollback)
            t.start()
            self.assertTrue(entered.wait(5))
            fetched = threading.Event()

            def do_fetch():
                self.lc._db_fetchall(
                    "SELECT pos_id FROM live_positions")
                fetched.set()

            t2 = threading.Thread(target=do_fetch)
            t2.start()
            self.assertFalse(fetched.wait(0.3),
                             msg="fetchall rollback kilidini tutarken "
                                 "serbest koştu")
            release.set()
            t.join(10)
            t2.join(10)
            self.assertTrue(fetched.is_set())
        finally:
            self.lc.db = real_db


class TestExecuteUnderLock(DbCursorRaceBase):
    """Yapısal kanıt: _db_fetchone/_db_fetchall/_db_commit/_db_rollback
    içindeki execute/commit çağrısı self._lock TUTULURKEN yapılır."""

    def test_execute_happens_with_lock_held(self):
        real_db = self.lc.db
        seen = {}

        class ExecSpy:
            def execute(self, sql, params=()):
                seen["execute_locked"] = self.lc_lock()._is_owned()
                return real_db.execute(sql, params)

            def lc_lock(self):
                return lock_ref[0]

            def __getattr__(self, name):
                return getattr(real_db, name)

        lock_ref = [self.lc._lock]
        spy = ExecSpy()
        self.lc.db = spy
        try:
            self.lc._db_fetchone("SELECT COUNT(*) FROM live_orders")
            self.assertTrue(seen["execute_locked"])
            seen.clear()
            self.lc._db_fetchall("SELECT pos_id FROM live_positions")
            self.assertTrue(seen["execute_locked"])
        finally:
            self.lc.db = real_db

    def test_count_never_none_under_concurrent_commits(self):
        """Eski hata sınıfının doğrudan avcısı: commit yağmuru ALTINDA
        COUNT(*) fetchone'u ASLA None dönmemeli (imleç sıfırlanması)."""
        stop = threading.Event()
        errors = []

        def committer():
            while not stop.is_set():
                try:
                    self.lc._db_commit()
                except Exception as e:      # pragma: no cover
                    errors.append(e)
                    return

        t = threading.Thread(target=committer)
        t.start()
        try:
            for _ in range(300):
                row = self.lc._db_fetchone(
                    "SELECT COUNT(*) FROM live_orders")
                self.assertIsNotNone(row)
                self.assertEqual(len(row), 1)
        finally:
            stop.set()
            t.join(10)
        self.assertEqual(errors, [])


class TestRaceScenarioLoop(DbCursorRaceBase):
    """test_06'nın gerçek senaryosu (1 doğrulanmış açık + 3 yarışan
    worker) tekrar tekrar — stresin küçük, süit-içi hâli."""

    def test_three_worker_race_repeated_clean(self):
        H = 3600_000
        for it in range(25):
            # her tur BENZERSİZ bar_ts (sinyal dedup'u turlar arası
            # reddetmesin) + temiz slotlar
            base = T0 + it * 20 * H
            rec = self.lc.try_entry("ETHUSDT", 1, 100.0,
                                    base + 4 * H, self.clock(),
                                    notional=50)[0]
            self.assertEqual(rec["result"], "FILLED")
            self.clock.t = self.clock() + 60_000
            for s in self.ex.symbols:
                self.ex.set_mark(s, 100.0)
                self.lc.rm.update_mark(s, 100.0, self.clock())
            self.lc.risk_tick()
            barrier = threading.Barrier(3)
            results = {}

            def worker(symbol, bar_ts, key):
                barrier.wait()
                try:
                    results[key] = self.lc.try_entry(
                        symbol, 1, 100.0, bar_ts, self.clock(),
                        notional=25 if symbol != "BNBUSDT" else 20)[0]
                except Exception as e:      # pragma: no cover
                    results[key] = {"__EXC__": repr(e)}

            specs = [("SOLUSDT", base + 5 * H, "sol"),
                     ("LINKUSDT", base + 6 * H, "link"),
                     ("BNBUSDT", base + 7 * H, "bnb")]
            threads = [threading.Thread(target=worker, args=s)
                       for s in specs]
            for th in threads:
                th.start()
            for th in threads:
                th.join(30)
            for r in results.values():
                self.assertNotIn("__EXC__", r,
                                 msg=f"yarış istisnası: {r}")
            filled = [r for r in results.values()
                      if r["result"] == "FILLED"]
            self.assertEqual(len(filled), 1)
            self.assertEqual(len(results), 3)
            # temizlik: pozisyonları kapat, sonraki tur boş slotla başlasın
            self.lc.rm.db.execute(
                "DELETE FROM positions")
            self.lc.rm.db.commit()
            self.lc._db_execute("DELETE FROM live_orders")
            self.lc._db_execute("DELETE FROM live_positions")
            self.lc._db_commit()
            self.lc._set_state("first_position_verified", "0")
            for s in self.ex.symbols:      # clear() DEĞİL: anahtarlar kalmalı
                self.ex.positions[s]["positionAmt"] = 0.0
            self.clock.t = T0


if __name__ == "__main__":
    unittest.main()
