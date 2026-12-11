"""Canlı faz limitleri — AŞAMA 2 madde 8 (2026-12-11).

Operatörün üç değeri (faz bitiş tarihi / azami yeni işlem sayısı / azami
kümülatif net kayıp) grant mekanizmasına bağlanır:

  1. entry-auth grant (CLI; E6 statik garanti) require_live_phase=True ile
     çağrılır — limitler TANIMSIZ/okunamıyor/süresi dolmuşsa grant RED.
  2. Çalışma zamanında iki katman: _entry_blockers görünür engel +
     _entry_submission_guard NİHAİ kapı (TOCTOU-koruyucu).
  3. Faz aşımı yalnız YENİ GİRİŞİ durdurur — EXIT/REDUCE/PROTECT bağımsız.

Bu dosya şu bileşenleri kapsar: evaluate_live_phase (saf karar),
set_live_phase/live_phase_status (depo), grant require_live_phase
önkoşulu, canary_risk.phase_usage (muhasebe), _live_phase_block (canlı
entegrasyon) ve canary_control live-phase CLI (onay dizesi sözleşmesi).
"""
import datetime
import os
import sqlite3
import sys
import tempfile
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.blok28_1_fake import (FakeClock, FakeExchange, T0,  # noqa: E402
                                 make_canary, open_one, prime)
from canary_live import BAR_MS  # noqa: E402
from canary_entry_auth import (  # noqa: E402
    EntryAuthStore, evaluate_live_phase,
    LP_EXPIRED, LP_MAX_ENTRIES, LP_MAX_LOSS, LP_DB_ERROR,
    LP_INTEGRITY_FAIL, LP_LIMITS_MISSING)
import canary_control  # noqa: E402

SYM = "ETHUSDT"
DAY = 24 * 3600 * 1000


def _limits(**kw):
    d = {"phase_start_ms": T0, "phase_end_ms": T0 + 30 * DAY,
         "max_new_entries": 10, "max_cum_net_loss_usdt": 100.0}
    d.update(kw)
    return d


# ---------------------------------------------------------------------------
# evaluate_live_phase — saf karar işlevi (tüm dönüş kodları)
# ---------------------------------------------------------------------------
class TestEvaluateLivePhase(unittest.TestCase):

    def test_undefined_phase_is_silent_pass(self):
        """Faz tanımsız → kapı sessiz (grant katmanı limitleri zorunlu kılar)."""
        self.assertEqual(evaluate_live_phase(None, T0, 0, 0.0),
                         (True, None, None))

    def test_within_limits_passes(self):
        ok, code, detail = evaluate_live_phase(_limits(), T0 + DAY, 3, 50.0)
        self.assertTrue(ok)
        self.assertIsNone(code)

    def test_expired_after_end(self):
        ok, code, _ = evaluate_live_phase(_limits(), T0 + 31 * DAY, 0, 0.0)
        self.assertFalse(ok)
        self.assertEqual(code, LP_EXPIRED)

    def test_start_in_future_is_red(self):
        ok, code, _ = evaluate_live_phase(
            _limits(phase_start_ms=T0 + DAY), T0, 0, 0.0)
        self.assertFalse(ok)
        self.assertEqual(code, LP_EXPIRED)

    def test_entries_or_loss_none_is_db_error(self):
        """Muhasebe hesaplanamıyor → fail-closed (uydurulan değer YOK)."""
        for eu, nl in ((None, 0.0), (0, None), (None, None)):
            with self.subTest(entries=eu, loss=nl):
                ok, code, _ = evaluate_live_phase(_limits(), T0 + DAY, eu, nl)
                self.assertFalse(ok)
                self.assertEqual(code, LP_DB_ERROR)

    def test_max_entries_boundary_inclusive(self):
        ok, _, _ = evaluate_live_phase(
            _limits(max_new_entries=5), T0 + DAY, 4, 0.0)
        self.assertTrue(ok, "4 < 5 → geçer")
        ok, code, _ = evaluate_live_phase(
            _limits(max_new_entries=5), T0 + DAY, 5, 0.0)
        self.assertFalse(ok, "5 >= 5 → RED (sınır dahil)")
        self.assertEqual(code, LP_MAX_ENTRIES)

    def test_max_loss_boundary_inclusive(self):
        ok, _, _ = evaluate_live_phase(
            _limits(max_cum_net_loss_usdt=10.0), T0 + DAY, 0, 9.9999)
        self.assertTrue(ok)
        ok, code, _ = evaluate_live_phase(
            _limits(max_cum_net_loss_usdt=10.0), T0 + DAY, 0, 10.0)
        self.assertFalse(ok, "net kayıp == sınır → RED (sınır dahil)")
        self.assertEqual(code, LP_MAX_LOSS)

    def test_missing_or_corrupt_fields_is_integrity_fail(self):
        for bad in ({}, {"phase_end_ms": "x", "max_new_entries": 1,
                         "max_cum_net_loss_usdt": 1.0, "phase_start_ms": 0},
                    {"phase_end_ms": T0}):
            with self.subTest(bad=bad):
                ok, code, _ = evaluate_live_phase(bad, T0, 0, 0.0)
                self.assertFalse(ok)
                self.assertEqual(code, LP_INTEGRITY_FAIL)


# ---------------------------------------------------------------------------
# Depo: set_live_phase / live_phase_status
# ---------------------------------------------------------------------------
class StoreBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "canary_live.db")
        self.now = {"ms": T0}
        self.store = EntryAuthStore(self.db,
                                    now_ms=lambda: self.now["ms"])
        self.instance = "1700000000000:111"

    def tearDown(self):
        self.tmp.cleanup()

    def grant(self, **kw):
        kw.setdefault("operator", "test")
        kw.setdefault("reason", "test grant")
        kw.setdefault("ttl_seconds", 600)
        kw.setdefault("process_instance", self.instance)
        kw.setdefault("now_ms", self.now["ms"])
        return self.store.grant(**kw)

    def set_phase(self, **kw):
        kw.setdefault("phase_end_ms", self.now["ms"] + 7 * DAY)
        kw.setdefault("max_new_entries", 5)
        kw.setdefault("max_cum_net_loss_usdt", 25.0)
        kw.setdefault("operator", "test")
        kw.setdefault("reason", "test faz")
        kw.setdefault("now_ms", self.now["ms"])
        return self.store.set_live_phase(**kw)


class TestSetLivePhaseValidation(StoreBase):

    def test_missing_db_file_is_undefined(self):
        """DB dosyası yok → limitler hiç yazılmamış → TANIMSIZ (None)."""
        self.assertIsNone(self.store.live_phase_status())

    def test_no_row_is_undefined(self):
        self.store.ensure_schema()
        self.assertIsNone(self.store.live_phase_status())

    def test_past_end_rejected(self):
        r = self.set_phase(phase_end_ms=T0 - 1000)
        self.assertFalse(r["ok"])
        self.assertIsNone(self.store.live_phase_status())

    def test_max_entries_below_one_rejected(self):
        r = self.set_phase(max_new_entries=0)
        self.assertFalse(r["ok"])
        r = self.set_phase(max_new_entries=-3)
        self.assertFalse(r["ok"])

    def test_non_positive_loss_rejected(self):
        r = self.set_phase(max_cum_net_loss_usdt=0.0)
        self.assertFalse(r["ok"])
        r = self.set_phase(max_cum_net_loss_usdt=-1.0)
        self.assertFalse(r["ok"])

    def test_missing_operator_or_reason_rejected(self):
        self.assertFalse(self.set_phase(operator="")["ok"])
        self.assertFalse(self.set_phase(reason=" ")["ok"])

    def test_non_numeric_values_rejected(self):
        self.assertFalse(self.set_phase(max_new_entries="x")["ok"])
        self.assertFalse(self.set_phase(max_cum_net_loss_usdt="x")["ok"])
        self.assertFalse(self.set_phase(phase_end_ms="soon")["ok"])

    def test_success_writes_row_and_status(self):
        r = self.set_phase(phase_end_ms=T0 + 3 * DAY, max_new_entries=2,
                           max_cum_net_loss_usdt=11.5)
        self.assertTrue(r["ok"])
        lp = self.store.live_phase_status()
        self.assertEqual(lp["phase_start_ms"], T0)
        self.assertEqual(lp["phase_end_ms"], T0 + 3 * DAY)
        self.assertEqual(lp["max_new_entries"], 2)
        self.assertEqual(lp["max_cum_net_loss_usdt"], 11.5)
        self.assertEqual(lp["set_by"], "test")
        self.assertEqual(lp["reason"], "test faz")

    def test_second_set_replaces_singleton(self):
        self.assertTrue(self.set_phase()["ok"])
        self.assertTrue(self.set_phase(max_new_entries=9)["ok"])
        con = sqlite3.connect(self.db)
        n = con.execute(
            "SELECT COUNT(*) FROM live_phase_limits").fetchone()[0]
        con.close()
        self.assertEqual(n, 1, "singleton — eski satır DEĞİŞTİRİLİR")
        self.assertEqual(
            self.store.live_phase_status()["max_new_entries"], 9)

    def test_set_writes_audit_and_keeps_chain(self):
        self.assertTrue(self.set_phase()["ok"])
        con = sqlite3.connect(self.db)
        rows = con.execute(
            "SELECT action, operator, reason FROM entry_auth_audit"
            " ORDER BY id").fetchall()
        con.close()
        self.assertEqual(rows, [("LIVE_PHASE_SET", "test", "test faz")])
        ok, detail = self.store.verify_chain()
        self.assertTrue(ok, detail)

    def test_set_does_not_grant(self):
        """Faz limiti yazmak YETKİ VERMEZ — grant ayrı operatör kararı."""
        self.assertTrue(self.set_phase()["ok"])
        st = self.store.status(process_instance=self.instance)
        self.assertFalse(st.authorized)


class TestLivePhaseIntegrity(StoreBase):

    def test_tampered_reason_is_schema_invalid(self):
        self.assertTrue(self.set_phase()["ok"])
        con = sqlite3.connect(self.db)
        con.execute("UPDATE live_phase_limits SET reason='tahrif'")
        con.commit()
        con.close()
        self.assertEqual(self.store.live_phase_status(),
                         "SCHEMA_INVALID")

    def test_tampered_tag_is_schema_invalid(self):
        self.assertTrue(self.set_phase()["ok"])
        con = sqlite3.connect(self.db)
        con.execute("UPDATE live_phase_limits SET integrity_tag='deadbeef'")
        con.commit()
        con.close()
        self.assertEqual(self.store.live_phase_status(),
                         "SCHEMA_INVALID")

    def test_tampered_limit_value_is_schema_invalid(self):
        """HMAC tüm alanları kapsar — limit değerini tahrif etmek yakalanır."""
        self.assertTrue(self.set_phase(max_new_entries=5)["ok"])
        con = sqlite3.connect(self.db)
        con.execute("UPDATE live_phase_limits SET max_new_entries=999")
        con.commit()
        con.close()
        self.assertEqual(self.store.live_phase_status(),
                         "SCHEMA_INVALID")

    def test_direct_delete_aborted_by_trigger(self):
        """P1 (bağımsız kabul denetimi 2026-12-11): doğrudan DELETE
        trigger ile ABORT — satır DB'den silinemez (yalnız
        set_live_phase yazar; silme sessiz fail-open'in ana yoluydu)."""
        self.assertTrue(self.set_phase()["ok"])
        con = sqlite3.connect(self.db)
        with self.assertRaises(sqlite3.IntegrityError):
            con.execute("DELETE FROM live_phase_limits")
        con.close()
        self.assertIsNotNone(self.store.live_phase_status(),
                             "satır trigger sayesinde yerinde duruyor")

    def test_set_twice_upserts_single_row(self):
        """P1: set_live_phase upsert yazar — meşru yeniden yazım
        trigger tarafından engellenmez, satır sayısı 1 kalır."""
        self.assertTrue(self.set_phase(max_new_entries=3)["ok"])
        self.assertTrue(self.set_phase(max_new_entries=7)["ok"])
        lp = self.store.live_phase_status()
        self.assertEqual(lp["max_new_entries"], 7)
        con = sqlite3.connect(self.db)
        n = con.execute(
            "SELECT COUNT(*) FROM live_phase_limits").fetchone()[0]
        con.close()
        self.assertEqual(n, 1)


# ---------------------------------------------------------------------------
# grant require_live_phase önkoşulu
# ---------------------------------------------------------------------------
class TestGrantRequiresLivePhase(StoreBase):

    def test_grant_red_when_limits_undefined(self):
        r = self.grant(require_live_phase=True)
        self.assertFalse(r["ok"])
        self.assertIn("TANIMSIZ", r["error"])
        st = self.store.status(process_instance=self.instance)
        self.assertFalse(st.authorized, "başarısızlıkta durum DEĞİŞMEZ")

    def test_grant_red_when_limits_corrupt(self):
        self.assertTrue(self.set_phase()["ok"])
        con = sqlite3.connect(self.db)
        con.execute("UPDATE live_phase_limits SET integrity_tag='x'")
        con.commit()
        con.close()
        r = self.grant(require_live_phase=True)
        self.assertFalse(r["ok"])
        self.assertIn("SCHEMA_INVALID", r["error"])

    def test_grant_red_when_phase_expired(self):
        self.now["ms"] = T0
        self.assertTrue(self.set_phase(phase_end_ms=T0 + DAY)["ok"])
        self.now["ms"] = T0 + 2 * DAY
        r = self.grant(require_live_phase=True)
        self.assertFalse(r["ok"])
        self.assertIn(LP_EXPIRED, r["error"])

    def test_grant_ok_when_limits_valid(self):
        self.assertTrue(self.set_phase()["ok"])
        r = self.grant(require_live_phase=True)
        self.assertTrue(r["ok"], r.get("error"))
        st = self.store.status(process_instance=self.instance)
        self.assertTrue(st.authorized)

    def test_default_flag_keeps_mechanical_grants(self):
        """E14 mekanik grant koşuları önkoşul KULLANMAZ (varsayılan False)."""
        r = self.grant()
        self.assertTrue(r["ok"], r.get("error"))
        st = self.store.status(process_instance=self.instance)
        self.assertTrue(st.authorized)


# ---------------------------------------------------------------------------
# canary_risk.phase_usage — faz muhasebesi
# ---------------------------------------------------------------------------
class TestPhaseUsage(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.lc = make_canary(self.tmp.name, self.ex)
        prime(self.lc)

    def tearDown(self):
        self.lc.stop()
        self.tmp.cleanup()

    def test_no_positions_zero_usage(self):
        count, loss = self.lc.rm.phase_usage(T0, self.lc._now())
        self.assertEqual(count, 0)
        self.assertEqual(loss, 0.0)

    def test_entry_after_start_counted_with_commission(self):
        rec = open_one(self.lc, SYM, 1)
        self.assertEqual(rec["result"], "FILLED")
        count, loss = self.lc.rm.phase_usage(T0 - 1000, self.lc._now())
        self.assertEqual(count, 1)
        self.assertIsNotNone(loss)
        self.assertGreater(loss, 0.0,
                           "giriş komisyonu net zararı pozitif yapmalı")

    def test_entry_before_start_not_counted(self):
        rec = open_one(self.lc, SYM, 1)
        self.assertEqual(rec["result"], "FILLED")
        count, loss = self.lc.rm.phase_usage(
            self.lc._now() + 1000, self.lc._now())
        self.assertEqual(count, 0)
        self.assertEqual(loss, 0.0)


# ---------------------------------------------------------------------------
# Canlı entegrasyon — _live_phase_block / giriş kapısı / EXIT bağımsızlığı
# ---------------------------------------------------------------------------
class LivePhaseGateBase(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.lc = make_canary(self.tmp.name, self.ex)
        prime(self.lc)
        self._bar_n = 0

    def tearDown(self):
        self.lc.stop()
        self.tmp.cleanup()

    def set_phase(self, **kw):
        kw.setdefault("phase_end_ms", self.lc._now() + 30 * DAY)
        kw.setdefault("max_new_entries", 10)
        kw.setdefault("max_cum_net_loss_usdt", 100.0)
        kw.setdefault("operator", "test")
        kw.setdefault("reason", "test faz")
        kw.setdefault("now_ms", self.lc._now())
        return self.lc.entry_auth.set_live_phase(**kw)

    def entry(self, direction=1):
        """Her çağrı BENZERSİZ bar (sinyal dedup'ı izole etmek için)."""
        self._bar_n += 1
        bar_ts = T0 + 4 * 3600_000 + self._bar_n * BAR_MS
        return self.lc.try_entry(SYM, direction, 100.0,
                                 bar_ts, self.lc._now())[0]

    def _events(self, kind):
        con = sqlite3.connect(self.lc.db_path)
        rows = con.execute(
            "SELECT detail FROM risk_events WHERE kind=?", (kind,)).fetchall()
        con.close()
        return [r[0] for r in rows]


class TestLivePhaseGate(LivePhaseGateBase):

    def test_undefined_phase_is_silent(self):
        """Faz tanımsız → kapı sessiz-geçer (mevcut test sözleşmesi)."""
        self.assertIsNone(self.lc._live_phase_block())
        rec = self.entry()
        self.assertEqual(rec["result"], "FILLED")

    def test_max_entries_blocks_second_entry(self):
        self.assertTrue(self.set_phase(max_new_entries=1)["ok"])
        rec = self.entry()
        self.assertEqual(rec["result"], "FILLED",
                         "ilk giriş faz limiti içinde")
        rec = self.entry()
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertTrue(any(LP_MAX_ENTRIES in b
                            for b in rec.get("blockers", [])),
                        rec.get("blockers"))

    def test_submission_guard_is_final_word(self):
        """Görünür engeller GEÇİCİ olduğundan NİHAİ kapıya ulaşılamayabilir;
        guard doğrudan çağrıldığında faz aşımı EntryNotAuthorized üretir ve
        ENTRY_LIVE_PHASE_BLOCKED olayı risk_events'e YAZILIR (TOCTOU katmanı).
        """
        from canary_entry_auth import EntryNotAuthorized
        self.assertTrue(self.set_phase(max_new_entries=1)["ok"])
        rec = self.entry()
        self.assertEqual(rec["result"], "FILLED")
        with self.assertRaises(EntryNotAuthorized) as cm:
            self.lc._entry_submission_guard(SYM, 1)
        self.assertIn(LP_MAX_ENTRIES, str(cm.exception.code))
        self.assertTrue(any(LP_MAX_ENTRIES in d
                            for d in self._events(
                                "ENTRY_LIVE_PHASE_BLOCKED")),
                        "NİHAİ kapı olayı risk_events'e yazılmalı")

    def test_loss_limit_blocks_new_entry(self):
        """Giriş komisyonu (> 0) küçük kayıp sınırını aşar → LP_MAX_LOSS."""
        self.assertTrue(self.set_phase(max_new_entries=10,
                                       max_cum_net_loss_usdt=0.001)["ok"])
        rec = self.entry()
        self.assertEqual(rec["result"], "FILLED")
        rec = self.entry()
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertTrue(any(LP_MAX_LOSS in b
                            for b in rec.get("blockers", [])),
                        rec.get("blockers"))

    def test_exit_independent_of_phase_limit(self):
        """Faz limiti YENİ GİRİŞİ durdurur; açık pozisyonun ÇIKIŞI bağımsız."""
        self.assertTrue(self.set_phase(max_new_entries=1)["ok"])
        rec = self.entry()
        self.assertEqual(rec["result"], "FILLED")
        pos = self.lc.rm.open_positions()[0]
        blocked = self.entry()
        self.assertEqual(blocked["result"], "BLOCKED")
        cid = self.lc._submit_exit(pos["pos_id"], pos["units"],
                                   "PHASE_LIMITED")
        con = sqlite3.connect(self.lc.db_path)
        st = con.execute("SELECT status FROM live_orders WHERE client_id=?",
                         (cid,)).fetchone()[0]
        con.close()
        self.assertEqual(st, "FILLED", "EXIT faz limitinden etkilenmez")
        self.assertEqual(self.lc.rm._pos(pos["pos_id"])["status"], "CLOSED")

    def test_tampered_limits_block_entry_fail_closed(self):
        self.assertTrue(self.set_phase()["ok"])
        con = sqlite3.connect(self.lc.db_path)
        con.execute("UPDATE live_phase_limits SET reason='tahrif'")
        con.commit()
        con.close()
        rec = self.entry()
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertTrue(any(LP_INTEGRITY_FAIL in b
                            for b in rec.get("blockers", [])),
                        rec.get("blockers"))

    def test_grant_active_and_limits_missing_blocks_entry(self):
        """P1 (bağımsız kabul denetimi 2026-12-11): grant AKTİFken limit
        satırı YOKSA (DROP/silme) kapı RED — sessiz fail-open kapatıldı.
        (Trigger düz DELETE'i engeller; DROP TABLE bu testle yakalanır.)"""
        con = sqlite3.connect(self.lc.db_path)
        con.execute("DROP TABLE live_phase_limits")
        con.commit()
        con.close()
        rec = self.entry()
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertTrue(any(LP_LIMITS_MISSING in b
                            for b in rec.get("blockers", [])),
                        rec.get("blockers"))
        # NİHAİ kapı (görünür katman yeterli olsa bile guard RED verir):
        from canary_entry_auth import EntryNotAuthorized
        with self.assertRaises(EntryNotAuthorized) as cm:
            self.lc._entry_submission_guard(SYM, 1)
        self.assertIn(LP_LIMITS_MISSING, str(cm.exception.code))
        self.assertTrue(any(LP_LIMITS_MISSING in d
                            for d in self._events(
                                "ENTRY_LIVE_PHASE_BLOCKED")),
                        "NİHAİ kapı olayı risk_events'e yazılmalı")

    def test_expired_phase_blocks_entry(self):
        self.assertTrue(self.set_phase(
            phase_end_ms=self.lc._now() + 1)["ok"])
        self.clock.advance(3600_000)             # faz bitişi geçti
        self.ex.set_mark(SYM, 100.0)
        self.lc.rm.update_mark(SYM, 100.0, self.clock())
        rec = self.entry()
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertTrue(any(LP_EXPIRED in b
                            for b in rec.get("blockers", [])),
                        rec.get("blockers"))


# ---------------------------------------------------------------------------
# canary_control live-phase CLI — onay dizesi sözleşmesi
# ---------------------------------------------------------------------------
class TestLivePhaseCLI(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "canary_live.db")

    def tearDown(self):
        self.tmp.cleanup()

    def _set_argv(self, end_ms_iso, entries, loss, confirm, reason="cli t"):
        argv = ["live-phase", "set", "--db", self.db,
                "--end", end_ms_iso, "--max-entries", str(entries),
                "--max-loss", str(loss), "--reason", reason]
        if confirm is not None:
            argv += ["--confirm", confirm]
        return argv

    def test_status_undefined_exits_ok(self):
        rc = canary_control.main(["live-phase", "status", "--db", self.db])
        self.assertEqual(rc, canary_control.EXIT_OK)
        self.assertFalse(os.path.exists(self.db),
                         "salt-okunur status DB YARATMAZ")

    def test_set_without_confirm_rejected(self):
        end = (datetime.datetime.now(datetime.timezone.utc)
               + datetime.timedelta(days=2))
        rc = canary_control.main(
            self._set_argv(end.strftime("%Y-%m-%dT%H:%M"), 3, 15.5, None))
        self.assertEqual(rc, canary_control.EXIT_USAGE)
        store = EntryAuthStore(self.db)
        # P3 (denetim 2026-12-11): eski iddia ölüydü (dict ÖRNEĞİ asla dict
        # SINIFINA eşit olamaz) — anlamlı iddia: satır YAZILMADI (tanımsız).
        self.assertIsNone(store.live_phase_status(),
                          "RED durumunda limit satırı YAZILMAZ")

    def test_set_with_wrong_confirm_rejected(self):
        end = (datetime.datetime.now(datetime.timezone.utc)
               + datetime.timedelta(days=2))
        iso = end.strftime("%Y-%m-%dT%H:%M")
        rc = canary_control.main(
            self._set_argv(iso, 3, 15.5, "WRONG-STRING"))
        self.assertEqual(rc, canary_control.EXIT_USAGE)
        con_exists = os.path.exists(self.db)
        store = EntryAuthStore(self.db)
        if con_exists:
            self.assertIsNone(store.live_phase_status(),
                              "yanlış dize → satır YAZILMAZ")

    def test_set_with_correct_confirm_writes_limits(self):
        end = (datetime.datetime.now(datetime.timezone.utc)
               + datetime.timedelta(days=2))
        iso = end.strftime("%Y-%m-%dT%H:%M")
        end_ms = int(datetime.datetime.strptime(
            iso, "%Y-%m-%dT%H:%M").replace(
                tzinfo=datetime.timezone.utc).timestamp() * 1000)
        rc = canary_control.main(
            self._set_argv(iso, 3, 15.5,
                           f"LIVE-PHASE {end_ms} ISLEM 3 KAYIP 15.5"))
        self.assertEqual(rc, canary_control.EXIT_OK)
        store = EntryAuthStore(self.db)
        lp = store.live_phase_status()
        self.assertIsNotNone(lp)
        self.assertEqual(lp["phase_end_ms"], end_ms)
        self.assertEqual(lp["max_new_entries"], 3)
        self.assertEqual(lp["max_cum_net_loss_usdt"], 15.5)
        self.assertIn("cli", lp["set_by"])

    def test_set_with_bad_date_rejected(self):
        rc = canary_control.main(
            self._set_argv("not-a-date", 3, 15.5, "x"))
        self.assertEqual(rc, canary_control.EXIT_USAGE)

    def test_grant_requires_limits_via_cli_precondition(self):
        """Limitler YOKKEN grant (require_live_phase) RED — madde 8 özü."""
        store = EntryAuthStore(self.db, now_ms=lambda: int(
            time.time() * 1000))
        r = store.grant(operator="t", reason="t", ttl_seconds=600,
                        process_instance="1700000000000:111",
                        require_live_phase=True)
        self.assertFalse(r["ok"])
        self.assertIn("TANIMSIZ", r["error"])

    def test_cli_grant_red_without_limits_e2e(self):
        """P2 (bağımsız kabul denetimi 2026-12-11): cmd_entry_auth_grant'ın
        require_live_phase=True kablosu UÇTAN UCA — limitler YOKKEN CLI
        grant DOĞRU onay dizesiyle bile RED (kablo koparsa bu test kırılır)."""
        from unittest import mock
        inst = "1797000000000:4242"
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE IF NOT EXISTS live_state ("
                    "key TEXT PRIMARY KEY, value TEXT NOT NULL)")
        con.execute("INSERT OR REPLACE INTO live_state (key, value)"
                    " VALUES ('entry_auth_instance', ?)", (inst,))
        con.commit()
        con.close()
        fixed = 1797000000.0            # deterministik onay dizesi için
        with mock.patch("time.time", return_value=fixed):
            expires = int(fixed * 1000) + 600 * 1000
            confirm = (f"GRANT {inst} EXPIRES "
                       f"{canary_control._fmt_ts(expires)}")
            rc = canary_control.main(
                ["entry-auth", "grant", "--reason", "t", "--ttl", "600",
                 "--db", self.db, "--confirm", confirm])
        self.assertNotEqual(
            rc, canary_control.EXIT_OK,
            "limitsiz CLI grant RED olmalı (require_live_phase kablosu)")
        st = EntryAuthStore(self.db).status(process_instance=inst)
        self.assertFalse(st.authorized, "limitsiz CLI grant yetki vermez")


if __name__ == "__main__":
    unittest.main()
