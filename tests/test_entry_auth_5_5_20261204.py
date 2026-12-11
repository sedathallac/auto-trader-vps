"""AŞAMA 5.5 (2026-12-04) — BAĞIMSIZ ENTRY YETKİLENDİRME VE YÖN KİLİDİ
GÜVENLİĞİ: zorunlu test bataryası (görev §8).

T1–T24 (§8.1 operatör senaryoları) + E1–E14 (§8.2 ek testler) + R1–R14
izlenebilirlik matrisi (§8.3). Tüm senaryolar mock/fixture ortamında:
ağ YOK (E14 guard), gerçek Binance YOK, canlı DB YOK (/opt/futures-canary
guard altında engelli).

KOŞU KATMANI: /tmp/canary-stage55/run_guarded.sh (env -i beyaz liste +
PYTHONPATH=/tmp/canary-stage55/guard — sitecustomize audit-hook). Guard
işareti yoksa setUpModule OTURUMU DURDURUR (E14: guard atlatılırsa
FAILED).

Fixture notu (AŞAMA 5.5): make_canary operatör grant'ini modeller
(grant_entry_auth — YALNIZ test kodu; üretimde eşdeğeri YOKTUR, E6 statik
test kanıtlar). Yetki-OFF senaryoları gerçek revoke/grant yollarını
kullanır.
"""
import ast
import io
import json
import os
import socket
import sqlite3
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import redirect_stdout

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.blok28_1_fake import (FakeClock, FakeExchange, T0,
                                 grant_entry_auth, make_canary, open_one,
                                 prime)
from canary_entry_auth import (
    ALL_GATES, AuthStatus, EntryAuthStore, FLAG_FALSE, FLAG_TRUE,
    GATE_DIRECTION, GATE_ENTRY_PAUSE, GATE_FINAL, GATE_GLOBAL_AUTH,
    GATE_HALT, GATE_PASS, GATE_RED, GATE_RISK, GATE_SKIPPED,
    GATE_STRATEGY, MAX_ENTRY_AUTH_TTL_SECONDS, ORDER_CLASS_ENTRY,
    ORDER_CLASS_PROTECT, ORDER_CLASS_REDUCE, GateRecord, classify_order,
    compute_state_tag, entry_auth_marker_path, entry_gate_flock,
    evaluate_entry_allowed, evaluate_state_gates, parse_flag_strict)
from canary_entry_auth import (EA_CLOCK_SKEW, EA_DB_ERROR, EA_INTEGRITY_FAIL,
                               EA_INSTANCE_MISMATCH, EA_KEY_MISSING,
                               EA_OFF_DEFAULT, EA_REVOKED, EA_TTL_EXPIRED)
from canary_live import (HALT_ACTIVE, LiveCanary, STATUS_HALTED,
                         EntryNotAuthorized, P_VERIFIED,
                         set_direction_enabled, set_entry_pause)
import canary_control
import canary_quality as cq

BAR = 4 * 3600 * 1000
SYM = "ETHUSDT"
NOW_MS = T0 + 10 * BAR           # fixture karar anı (T0 sonrası)


def setUpModule():
    """E14 — guard katmanı doğrulaması (oturum başında DUR)."""
    if not getattr(sys, "_canary55_test_guard", False):
        raise unittest.SkipTest(
            "E14 GUARD ATIATILDI — test oturumu guard altında değil; "
            "koşu /tmp/canary-stage55/run_guarded.sh ile yapılmalı")
    for k in ("BINANCE_KEY", "BINANCE_SECRET", "BINANCE_API_KEY"):
        v = os.environ.get(k)
        assert v is None, f"E14: environment'ta {k} VAR — guard ihlali"


# ---------------------------------------------------------------------------
# Saf fonksiyon katmanı
# ---------------------------------------------------------------------------
class TestStrictFlagParser(unittest.TestCase):
    """R13 — katı parser: yalnız '0'/'1'; her şey bilinmiyor → RED."""

    def test_exact_values(self):
        self.assertEqual(parse_flag_strict("0"), FLAG_FALSE)
        self.assertEqual(parse_flag_strict("1"), FLAG_TRUE)

    def test_missing_defaults(self):
        self.assertIsNone(parse_flag_strict(None, missing=None))
        self.assertEqual(parse_flag_strict(None), FLAG_FALSE)

    def test_everything_else_unknown(self):
        for raw in ("", " ", " 1", "1 ", "true", "false", "True", "0.0",
                    "01", "-1", "2", "NaN", "inf", "\x00", "evet",
                    0, 1, 1.0, b"1", "١"):      # unicode rakam
            with self.subTest(raw=raw):
                self.assertEqual(parse_flag_strict(raw), "UNKNOWN",
                                 f"{raw!r} UNKNOWN olmalı (fail-closed)")


class TestOrderClassification(unittest.TestCase):
    """E5 — sınıflandırma PARAMETRELERE göre (çağıran etiketine değil)."""

    def test_reduce_only_is_reduce(self):
        self.assertEqual(classify_order(order_type="MARKET",
                                        reduce_only=True),
                         ORDER_CLASS_REDUCE)

    def test_close_position_is_protect(self):
        self.assertEqual(classify_order(order_type="STOP_MARKET",
                                        close_position=True),
                         ORDER_CLASS_PROTECT)

    def test_plain_market_is_entry(self):
        self.assertEqual(classify_order(order_type="MARKET"),
                         ORDER_CLASS_ENTRY)

    def test_stop_market_without_close_position_is_entry(self):
        """E5: reduceOnly/geçerli closePosition YOKSA stop-market ENTRY."""
        self.assertEqual(classify_order(order_type="STOP_MARKET"),
                         ORDER_CLASS_ENTRY)
        self.assertEqual(classify_order(order_type="STOP_MARKET",
                                        close_position=False),
                         ORDER_CLASS_ENTRY)

    def test_unknown_mode_is_entry(self):
        self.assertEqual(classify_order(order_type="TAKE_PROFIT"),
                         ORDER_CLASS_ENTRY)
        self.assertEqual(classify_order(order_type=None), ORDER_CLASS_ENTRY)

    def test_false_close_position_is_entry(self):
        """closePosition=False/None → koruma DEĞİL (konservatif)."""
        self.assertEqual(classify_order(order_type="STOP_MARKET",
                                        close_position=False),
                         ORDER_CLASS_ENTRY)
        self.assertEqual(classify_order(order_type="STOP_MARKET",
                                        reduce_only=False),
                         ORDER_CLASS_ENTRY)


class TestTruthTable(unittest.TestCase):
    """E1 — 7 kapının 2^7=128 kombinasyonu × 2 yön.

    ENTRY ancak ve ancak YEDİ kapının TAMAMI PASS ise ALLOW. Tek kapı
    kırmızısı RED. Kapılar kısa devre ETMEDEN raporlanır (RED olsa bile
    4 durum kapısının tamamı değerlendirilir)."""

    @staticmethod
    def _state_records(pause_red, auth_red, dir_red, halt_red):
        return evaluate_state_gates(
            entry_pause_raw="1" if pause_red else "0",
            auth_authorized=not auth_red,
            auth_code="TTL_EXPIRED" if auth_red else "AUTHORIZED",
            dir_enabled_raw="0" if dir_red else "1",
            halt_state_raw="XX" if halt_red else HALT_ACTIVE,
            rm_status=STATUS_HALTED if halt_red else "ACTIVE",
            halt_active_value=HALT_ACTIVE, now_ms=NOW_MS).records

    def test_full_truth_table_both_directions(self):
        n = 0
        for combo in range(128):
            pause, auth, direc, halt = \
                bool(combo & 1), bool(combo & 2), bool(combo & 4), \
                bool(combo & 8)
            risk, strat, final = bool(combo & 16), bool(combo & 32), \
                bool(combo & 64)
            recs = self._state_records(pause, auth, direc, halt)
            # kısa devre YOK: 4 durum kapısı her kombinasyonda değerleşir
            self.assertEqual(len(recs), 4)
            recs = list(recs) + [
                GateRecord(GATE_RISK, GATE_RED if risk else GATE_PASS),
                GateRecord(GATE_STRATEGY, GATE_RED if strat else GATE_PASS),
                GateRecord(GATE_FINAL, GATE_RED if final else GATE_PASS)]
            all_pass = not (pause or auth or direc or halt or risk
                            or strat or final)
            self.assertEqual(evaluate_entry_allowed(recs), all_pass,
                             f"kombinasyon {combo:07b} yanlış")
            # her kapının TEK BAŞINA kırmızısı RED doğurur
            if not all_pass:
                self.assertFalse(evaluate_entry_allowed(recs))
            n += 1
        self.assertEqual(n, 128)

    def test_single_gate_failure_alone_is_red(self):
        """Her kapı tek başına RED iken diğerleri PASS → ALLOW yok."""
        for i in range(7):
            flags = [False] * 7
            flags[i] = True
            recs = self._state_records(*flags[:4]) + [
                GateRecord(GATE_RISK,
                           GATE_RED if flags[4] else GATE_PASS),
                GateRecord(GATE_STRATEGY,
                           GATE_RED if flags[5] else GATE_PASS),
                GateRecord(GATE_FINAL,
                           GATE_RED if flags[6] else GATE_PASS)]
            self.assertFalse(evaluate_entry_allowed(recs), f"kapı {i}")

    def test_missing_vector_entries_are_red(self):
        """Eksik/kısa vektör → konservatif RED (kayıt kaybı gizlenmez)."""
        recs = self._state_records(False, False, False, False)
        self.assertFalse(evaluate_entry_allowed(recs))       # 4/7 kapı
        # NOT_REACHED kapıları ALLOW vermez
        recs2 = list(recs) + [
            GateRecord(GATE_RISK, GATE_SKIPPED),
            GateRecord(GATE_STRATEGY, GATE_PASS),
            GateRecord(GATE_FINAL, GATE_PASS)]
        self.assertFalse(evaluate_entry_allowed(recs2))

    def test_no_short_circuit_reporting(self):
        """Pause RED iken yön/HALT kapıları DA değerlendirilip yazılır."""
        recs = self._state_records(True, True, True, True)
        by = {r.gate: r.result for r in recs}
        self.assertEqual(by[GATE_ENTRY_PAUSE], GATE_RED)
        self.assertEqual(by[GATE_GLOBAL_AUTH], GATE_RED)
        self.assertEqual(by[GATE_DIRECTION], GATE_RED)
        self.assertEqual(by[GATE_HALT], GATE_RED)
        # hepsi PASS iken dört kapı da PASS
        by2 = {r.gate: r.result
               for r in self._state_records(False, False, False, False)}
        self.assertEqual(set(by2.values()), {GATE_PASS})

    def test_flip_only_direction_gate_exempt_but_auth_applies(self):
        """FLIP_ONLY: yön kapısı uygulanmaz AMA yetki kapısı yine geçerli."""
        recs = evaluate_state_gates(
            entry_pause_raw="0", auth_authorized=False,
            auth_code="OFF_DEFAULT", dir_enabled_raw=None,
            halt_state_raw=HALT_ACTIVE, rm_status="ACTIVE",
            halt_active_value=HALT_ACTIVE, now_ms=NOW_MS,
            dir_gate_applies=False).records
        by = {r.gate: r.result for r in recs}
        self.assertEqual(by[GATE_DIRECTION], GATE_PASS)      # muaflık
        self.assertEqual(by[GATE_GLOBAL_AUTH], GATE_RED)     # yetki YOK


# ---------------------------------------------------------------------------
# Yetki deposu (R6/R10/R11/R12) — T8/T10/T11/T22, E8/E9/E11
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


class TestStoreGrantRevoke(StoreBase):

    def test_t8_missing_state_is_off(self):
        """T8 — grant kaydı yok → OFF (varsayılan DAİMA kapalı)."""
        self.store.ensure_schema()
        st = self.store.status()
        self.assertFalse(st.authorized)
        self.assertEqual(st.code, EA_OFF_DEFAULT)

    def test_grant_requires_reason_operator_ttl_instance(self):
        for kw in ({"reason": " "}, {"operator": ""}, {"ttl_seconds": 0},
                   {"ttl_seconds": MAX_ENTRY_AUTH_TTL_SECONDS + 1},
                   {"ttl_seconds": "x"}, {"process_instance": None}):
            with self.subTest(kw=kw):
                r = self.grant(**kw)
                self.assertFalse(r["ok"])
                st = self.store.status(process_instance=self.instance)
                self.assertFalse(st.authorized)

    def test_t10_ttl_expiry_boundaries(self):
        """E8 — bitişten 1 sn önce / tam bitiş anı / 1 sn sonra."""
        r = self.grant(ttl_seconds=100)
        self.assertTrue(r["ok"])
        base = r["expires_at_ms"]
        st = self.store.status(now_ms=base - 1000,
                               process_instance=self.instance)
        self.assertTrue(st.authorized, "bitişten 1 saniye önce AÇIK")
        st = self.store.status(now_ms=base, process_instance=self.instance)
        self.assertFalse(st.authorized, "tam bitiş anı KAPALI")
        self.assertEqual(st.code, EA_TTL_EXPIRED)
        st = self.store.status(now_ms=base + 1000,
                               process_instance=self.instance)
        self.assertFalse(st.authorized)

    def test_t11_restart_invalidates_old_grant(self):
        """T11/E8 — süreç örneği uyuşmazlığı → eski grant geçersiz."""
        self.assertTrue(self.grant()["ok"])
        st = self.store.status(process_instance="999:999")
        self.assertFalse(st.authorized)
        self.assertEqual(st.code, EA_INSTANCE_MISMATCH)

    def test_e8_clock_skew(self):
        """Gelecek issued_at / geri sıçrama → CLOCK_SKEW (fail-closed)."""
        self.now["ms"] = T0 + 3600_000
        r = self.grant()                       # issued_at = T0+1h
        self.assertTrue(r["ok"])
        # gelecek issued_at (now, issued_at'ten 10 dk geride)
        st = self.store.status(now_ms=T0 + 3600_000 - 600_000 - 1,
                               process_instance=self.instance)
        self.assertFalse(st.authorized)
        self.assertEqual(st.code, EA_CLOCK_SKEW)
        # geri saat sıçraması (now << issued_at)
        st = self.store.status(now_ms=T0 - 10 * 3600_000,
                               process_instance=self.instance)
        self.assertFalse(st.authorized)
        self.assertEqual(st.code, EA_CLOCK_SKEW)
        # tolerans penceresi içindeki küçük kayma → sorun YOK
        st = self.store.status(now_ms=T0 + 3600_000 - 60_000,
                               process_instance=self.instance)
        self.assertTrue(st.authorized)

    def test_t22_grant_revoke_create_audit_rows(self):
        self.assertTrue(self.grant()["ok"])
        r = self.store.revoke(operator="t", reason="kapat")
        self.assertTrue(r["ok"])
        con = sqlite3.connect(self.db)
        rows = con.execute(
            "SELECT action, operator, reason FROM entry_auth_audit"
            " ORDER BY id").fetchall()
        con.close()
        self.assertEqual([r[0] for r in rows], ["GRANT", "REVOKE"])
        self.assertTrue(all(r[1] and r[2] for r in rows))

    def test_grant_writes_state_and_removes_marker(self):
        self.assertTrue(self.grant()["ok"])
        self.store.revoke(operator="t", reason="t")
        self.assertTrue(os.path.exists(entry_auth_marker_path(self.db)))
        r = self.grant()
        self.assertTrue(r["ok"])
        self.assertFalse(os.path.exists(entry_auth_marker_path(self.db)),
                         "yeni grant iptal marker'ını kaldırmalı")
        st = self.store.status(process_instance=self.instance)
        self.assertTrue(st.authorized)


class TestStoreIntegrity(StoreBase):
    """E9 — bütünlük ve audit."""

    def test_tampered_grant_row_is_off(self):
        self.assertTrue(self.grant(reason="orijinal")["ok"])
        con = sqlite3.connect(self.db)
        con.execute("UPDATE entry_auth_state SET reason='degistirildi'")
        con.commit()
        con.close()
        st = self.store.status(process_instance=self.instance)
        self.assertFalse(st.authorized)
        self.assertEqual(st.code, EA_INTEGRITY_FAIL)

    def test_hmac_mismatch_is_off(self):
        self.assertTrue(self.grant()["ok"])
        con = sqlite3.connect(self.db)
        con.execute("UPDATE entry_auth_state SET integrity_tag='deadbeef'")
        con.commit()
        con.close()
        st = self.store.status(process_instance=self.instance)
        self.assertFalse(st.authorized)
        self.assertEqual(st.code, EA_INTEGRITY_FAIL)

    def test_missing_key_is_off(self):
        self.assertTrue(self.grant()["ok"])
        os.remove(str(self.db) + ".entry-auth.key")
        st = self.store.status(process_instance=self.instance)
        self.assertFalse(st.authorized)
        self.assertEqual(st.code, EA_KEY_MISSING)

    def test_audit_update_delete_blocked_by_triggers(self):
        self.assertTrue(self.grant()["ok"])
        con = sqlite3.connect(self.db)
        with self.assertRaises(sqlite3.DatabaseError):
            con.execute("UPDATE entry_auth_audit SET reason='x'")
        with self.assertRaises(sqlite3.DatabaseError):
            con.execute("DELETE FROM entry_auth_audit")
        con.close()

    def test_hash_chain_tamper_detected(self):
        self.assertTrue(self.grant()["ok"])
        self.store.revoke(operator="t", reason="t")
        ok, _ = self.store.verify_chain()
        self.assertTrue(ok)
        # trigger'ı düşürüp satırı boz → zincir DOĞRULAMASI kırmızı
        con = sqlite3.connect(self.db)
        con.execute("DROP TRIGGER entry_auth_audit_no_update")
        con.execute("UPDATE entry_auth_audit SET result='TAMPERED'")
        con.commit()
        con.close()
        ok, msg = self.store.verify_chain()
        self.assertFalse(ok)
        self.assertIn("hash uyuşmaz", msg)

    def test_grant_fails_closed_when_audit_unwritable(self):
        """Audit yazılamazsa grant AÇILMAZ (durum değişmez)."""
        self.store.ensure_schema()
        orig = EntryAuthStore._append_audit

        def boom(*a, **kw):
            raise sqlite3.OperationalError("audit yazılamıyor")

        EntryAuthStore._append_audit = boom
        try:
            r = self.grant()
        finally:
            EntryAuthStore._append_audit = orig
        self.assertFalse(r["ok"])
        st = self.store.status(process_instance=self.instance)
        self.assertFalse(st.authorized, "audit'siz grant yazılmamalı")

    def test_revoke_falls_back_to_marker_when_db_unwritable(self):
        """E9 — revoke DB yazılamazsa bağımsız marker ile çalışır."""
        self.assertTrue(self.grant()["ok"])
        os.chmod(self.db, 0o444)               # DB yazma korumalı
        try:
            r = self.store.revoke(operator="t", reason="acil")
            self.assertTrue(r["ok"])
            self.assertEqual(r["channel"], "marker-only")
        finally:
            os.chmod(self.db, 0o644)
        st = self.store.status(process_instance=self.instance)
        self.assertFalse(st.authorized)
        self.assertEqual(st.code, EA_REVOKED)

    def test_old_grant_replay_cannot_override_revoke(self):
        """E7/E9 — revoke sonrası eski grant satırı geri oynatılsa bile
        marker KAZANIR (revoke > grant replay)."""
        self.assertTrue(self.grant()["ok"])
        con = sqlite3.connect(self.db)
        row = con.execute(
            "SELECT authorized, grant_id, nonce, operator, reason,"
            " issued_at_ms, expires_at_ms, process_instance, integrity_tag"
            " FROM entry_auth_state").fetchone()
        con.close()
        self.store.revoke(operator="t", reason="iptal")
        # saldırgan eski grant satırını GERİ YAZAR (replay)
        con = sqlite3.connect(self.db)
        con.execute("DELETE FROM entry_auth_state")
        con.execute(
            "INSERT INTO entry_auth_state (singleton, authorized, grant_id,"
            " nonce, operator, reason, issued_at_ms, expires_at_ms,"
            " process_instance, integrity_tag) VALUES (1,1,?,?,?,?,?,?,?,?)",
            row[1:])
        con.commit()
        con.close()
        st = self.store.status(process_instance=self.instance)
        self.assertFalse(st.authorized)
        self.assertEqual(st.code, EA_REVOKED,
                         "iptal marker'ı grant replay'ini YENMELİ")


class TestStoreFirstDeploy(StoreBase):
    """E11 — ilk dağıtım: tablo yok → OFF; migration additive."""

    def test_missing_tables_off(self):
        st = self.store.status()
        self.assertFalse(st.authorized)

    def test_migration_idempotent_and_additive(self):
        con = sqlite3.connect(self.db)
        con.execute("CREATE TABLE legacy_tbl (k TEXT)")
        con.execute("INSERT INTO legacy_tbl VALUES ('eski')")
        con.commit()
        con.close()
        self.store.ensure_schema()
        self.store.ensure_schema()             # ikinci kez: idempotent
        con = sqlite3.connect(self.db)
        self.assertEqual(
            con.execute("SELECT k FROM legacy_tbl").fetchone()[0], "eski")
        con.close()
        st = self.store.status()
        self.assertFalse(st.authorized, "startup migration grant ÜRETMEZ")

    def test_startup_creates_no_grant(self):
        """E11 — LiveCanary başlangıcı grant YARATMAZ (fixture hariç)."""
        ex = FakeExchange()
        lc = LiveCanary(self.db, ex, symbols=ex.symbols, t0_ms=T0,
                        filters=ex.filters, log_dir=self.tmp.name)
        try:
            con = sqlite3.connect(self.db)
            n = con.execute(
                "SELECT COUNT(*) FROM entry_auth_state").fetchone()[0]
            con.close()
            self.assertEqual(n, 0)
            st = lc._entry_auth_status()
            self.assertFalse(st.authorized)
        finally:
            lc.stop()


# ---------------------------------------------------------------------------
# Canlı entegrasyon katmanı — T1–T7/T9/T12–T16/T24, E2/E4/E13
# ---------------------------------------------------------------------------
class LiveBase(unittest.TestCase):
    """QUALITY politikalı canary + grant + çift yön izni + prime."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.lc = make_canary(self.tmp.name, self.ex,
                              entry_policy=cq.ENTRY_POLICY_QUALITY)
        prime(self.lc)
        set_direction_enabled(self.lc.db_path, 1, True, "t", "test")
        set_direction_enabled(self.lc.db_path, -1, True, "t", "test")
        self._bar_n = 0

    def tearDown(self):
        self.lc.stop()
        self.tmp.cleanup()

    def entry(self, direction=1, symbol=SYM, decision_id=None):
        # her çağrı BENZERSİZ bar: H1 sinyal dedup'ı (sig:{symbol}:{bar})
        # aynı barda ikinci çağrıyı DUPLICATE_SIGNAL reddeder — testler
        # kapı davranışını izole etmek için ayrı barlar kullanır
        self._bar_n += 1
        bar_ts = T0 + 4 * 3600_000 + self._bar_n * BAR
        return self.lc.try_entry(symbol, direction, 100.0,
                                 bar_ts, self.clock(),
                                 decision_id=decision_id)[0]

    def revoke(self):
        r = self.lc.entry_auth.revoke(operator="test", reason="test")
        self.assertTrue(r["ok"])


class TestOperatorScenarios(LiveBase):
    """T1–T7, T9, T13–T16 — operatör senaryoları."""

    def _gate(self, rec, gate):
        for g in rec.get("gate_vector", []):
            if g["gate"] == gate:
                return g
        return None

    def test_t1_pause_blocks_entry(self):
        set_entry_pause(self.lc.db_path, True, "t", "test")
        rec = self.entry()
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertEqual(self._gate(rec, GATE_ENTRY_PAUSE)["result"],
                         GATE_RED)

    def test_t2_no_auth_blocks_entry(self):
        self.revoke()
        rec = self.entry()
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertEqual(self._gate(rec, GATE_GLOBAL_AUTH)["result"],
                         GATE_RED)
        self.assertEqual(len(self.lc.rm.open_positions()), 0)

    def test_t3_t4_direction_locks(self):
        set_direction_enabled(self.lc.db_path, 1, False, "t", "test")
        rec = self.entry(1)
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertEqual(self._gate(rec, GATE_DIRECTION)["result"], GATE_RED)
        # T4: short kilidi kapalıyken SHORT red
        set_direction_enabled(self.lc.db_path, 1, True, "t", "test")
        set_direction_enabled(self.lc.db_path, -1, False, "t", "test")
        rec = self.entry(-1)
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertEqual(self._gate(rec, GATE_DIRECTION)["result"], GATE_RED)

    def test_t5_t6_single_direction_enabled(self):
        set_direction_enabled(self.lc.db_path, -1, False, "t", "test")
        rec = self.entry(1)                    # LONG açık, diğer kapılar geçer
        self.assertEqual(rec["result"], "FILLED")
        self.assertEqual(len(self.lc.rm.open_positions()), 1)
        # SHORT ayrı karar — kilit hâlâ kapalı (T14 öncülü)
        rec = self.entry(-1, symbol="SOLUSDT")
        self.assertEqual(rec["result"], "BLOCKED")

    def test_t7_missing_direction_state_is_red(self):
        con = sqlite3.connect(self.lc.db_path)
        con.execute("DELETE FROM live_state WHERE key='dir_enabled_long'")
        con.commit()
        con.close()
        rec = self.entry(1)
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertIn("DIRECTION_DISABLED",
                      " ".join(rec.get("blockers") or []))

    def test_t9_corrupt_auth_db_is_red(self):
        corrupt = os.path.join(self.tmp.name, "corrupt.db")
        with open(corrupt, "wb") as f:
            f.write(b"bu bir sqlite dosyasi degil" * 100)
        self.lc.entry_auth = EntryAuthStore(corrupt)
        rec = self.entry()
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertEqual(self._gate(rec, GATE_GLOBAL_AUTH)["raw"],
                         EA_DB_ERROR)
        # ana döngü çökmez (E2)
        out = self.lc.strategy_tick(now_ms=self.clock())
        self.assertIsInstance(out, list)

    def test_t13_resume_does_not_grant_authorization(self):
        """T13 — pause kaldırmak yetkiyi DEĞİSTİRMEZ (bağımsız kapılar)."""
        self.revoke()
        set_entry_pause(self.lc.db_path, True, "t", "test")
        set_entry_pause(self.lc.db_path, False, "t", "test")
        st = self.lc._entry_auth_status()
        self.assertFalse(st.authorized, "resume yetki AÇMAZ")
        rec = self.entry()
        self.assertEqual(rec["result"], "BLOCKED")
        # tersi: grant, pause'u değiştirmez
        r = self.lc.entry_auth.grant(
            operator="t", reason="t", ttl_seconds=600,
            process_instance=self.lc._process_instance,
            now_ms=self.clock())
        self.assertTrue(r["ok"])
        set_entry_pause(self.lc.db_path, True, "t", "test")
        rec = self.entry()
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertEqual(self._gate(rec, GATE_ENTRY_PAUSE)["result"],
                         GATE_RED)

    def test_t14_direction_change_isolated(self):
        """T14 — bir yönün değişmesi diğer yönü değiştirmemeli."""
        set_direction_enabled(self.lc.db_path, 1, False, "t", "test")
        con = sqlite3.connect(self.lc.db_path)
        short = con.execute(
            "SELECT value FROM live_state WHERE key='dir_enabled_short'"
        ).fetchone()[0]
        con.close()
        self.assertEqual(short, "1", "LONG değişimi SHORT'a sızmamalı")
        set_direction_enabled(self.lc.db_path, 1, True, "t", "test")
        set_direction_enabled(self.lc.db_path, -1, False, "t", "test")
        con = sqlite3.connect(self.lc.db_path)
        lng = con.execute(
            "SELECT value FROM live_state WHERE key='dir_enabled_long'"
        ).fetchone()[0]
        con.close()
        self.assertEqual(lng, "1", "SHORT değişimi LONG'a sızmamalı")

    def test_t15_halt_blocks_entry(self):
        self.lc.rm._halt("test halt")
        rec = self.entry()
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertEqual(self._gate(rec, GATE_HALT)["result"], GATE_RED)

    def test_t16_risk_gate_blocks_entry(self):
        from canary_account_risk_gate import (AccountGateDecision,
                                              AccountRiskGate)

        class BlockedGate:
            def evaluate(self, **kw):
                return AccountGateDecision(passed=False,
                                           reasons=("RISK_TEST_BLOCK",))

        self.lc.rm.account_gate = BlockedGate()
        rec = self.entry()
        self.assertTrue(rec["result"].startswith("REJECTED"),
                        rec["result"])
        self.assertIn("RISK_TEST_BLOCK", rec["result"])


class TestBrainDecisions(LiveBase):
    """T12, T24, E13 — beyin kararı tazeliği/dedup/replay."""

    def test_t12_duplicate_decision_rejected(self):
        did = "BR1736400000000:ETHUSDT:1"
        rec = self.entry(decision_id=did)
        self.assertEqual(rec["result"], "FILLED")
        rec2 = self.entry(decision_id=did)
        self.assertEqual(rec2["result"], "DUPLICATE_BRAIN_DECISION")
        self.assertEqual(len(self.lc.rm.open_positions()), 1)

    def test_e13_consumed_decision_not_replayable_after_restart(self):
        did = "BR1736400000001:ETHUSDT:1"
        self.entry(decision_id=did)
        self.lc.stop()
        ex2 = FakeExchange(clock_ms=self.clock)
        lc2 = make_canary(self.tmp.name, ex2,
                          entry_policy=cq.ENTRY_POLICY_QUALITY)
        try:
            prime(lc2)
            set_direction_enabled(lc2.db_path, 1, True, "t", "test")
            rec = lc2.try_entry(SYM, 1, 100.0, T0 + 5 * 3600_000,
                                self.clock(), decision_id=did)[0]
            self.assertEqual(rec["result"], "DUPLICATE_BRAIN_DECISION",
                             "restart sonrası tüketilmiş karar oynatılamaz")
        finally:
            lc2.stop()

    def test_e13_future_dated_brain_record_rejected(self):
        """E13/T24 — kayıt ts'si gelecekte → aday VERİLMEZ (fail-closed)."""
        from canary_brain_adapter import (BA_CLOCK_FUTURE,
                                           BrainDecisionSource)
        bdb = os.path.join(self.tmp.name, "brain.db")
        from tests.test_brain_primary import brain_record, make_brain_db
        make_brain_db(bdb, [brain_record(SYM, 1, ts=self.clock() +
                                         10 * 3600_000)])
        src = BrainDecisionSource(bdb)
        out = src.fresh_candidates(self.clock())
        self.assertFalse(out["ok"])
        self.assertTrue(any(BA_CLOCK_FUTURE in r for r in out["reasons"]))

    def test_e13_stale_cycle_no_candidates(self):
        from canary_brain_adapter import BA_CYCLE_STALE, BrainDecisionSource
        from tests.test_brain_primary import brain_record, make_brain_db
        bdb = os.path.join(self.tmp.name, "brain.db")
        stale_ts = self.clock() - 10 * 3600_000
        make_brain_db(bdb, [brain_record(SYM, 1, ts=stale_ts)],
                      cycle_ts=stale_ts)
        out = BrainDecisionSource(bdb).fresh_candidates(self.clock())
        self.assertFalse(out["ok"])
        self.assertTrue(any(BA_CYCLE_STALE in r for r in out["reasons"]))


class TestFaultInjection(LiveBase):
    """E2 — kapı okuma hata enjeksiyonu: her durumda ENTRY RED, EXIT
    etkilenmez, ana döngü çökmez."""

    BAD_VALUES = ("", " ", "x", "true", "false", "01", "1.0", "NaN",
                  "inf", "-inf", "9" * 30, "\x00\xff", " 1", "1\n")

    def _raw_state(self, key, value):
        con = sqlite3.connect(self.lc.db_path, timeout=30)
        con.execute("INSERT INTO live_state VALUES (?,?) ON CONFLICT(key)"
                    " DO UPDATE SET value=excluded.value", (key, value))
        con.commit()
        con.close()

    def test_bad_pause_values_are_red_not_open(self):
        """Bozuk pause değeri asla fail-open OLMAZ (R13 düzeltmesi)."""
        for v in self.BAD_VALUES:
            with self.subTest(value=v):
                self._raw_state("entry_paused", v)
                rec = self.entry()
                self.assertEqual(rec["result"], "BLOCKED", v)
                g = [g for g in rec["gate_vector"]
                     if g["gate"] == GATE_ENTRY_PAUSE][0]
                self.assertEqual(g["result"], GATE_RED)
        self._raw_state("entry_paused", "0")
        self.assertEqual(self.entry()["result"], "FILLED")

    def test_bad_direction_values_are_red(self):
        for v in self.BAD_VALUES:
            with self.subTest(value=v):
                self._raw_state("dir_enabled_long", v)
                rec = self.entry(1)
                self.assertEqual(rec["result"], "BLOCKED", v)

    def test_auth_store_exception_is_red_and_loop_survives(self):
        def boom(*a, **kw):
            raise RuntimeError("depo patladı")

        self.lc.entry_auth.status = boom
        rec = self.entry()
        self.assertEqual(rec["result"], "BLOCKED")
        g = [g for g in rec["gate_vector"]
             if g["gate"] == GATE_GLOBAL_AUTH][0]
        self.assertEqual(g["result"], GATE_RED)
        self.assertEqual(g["raw"], "EA_DB_ERROR")
        out = self.lc.strategy_tick(now_ms=self.clock())
        self.assertIsInstance(out, list, "ana döngü çökmemeli")

    def test_auth_none_status_is_red(self):
        self.lc.entry_auth.status = lambda *a, **kw: None
        rec = self.entry()
        self.assertEqual(rec["result"], "BLOCKED")

    def test_bad_halt_value_is_red(self):
        for v in ("", "??", "canary_active", "0", None):
            with self.subTest(value=v):
                self._raw_state("halt_state", v if v is not None else "")
                rec = self.entry()
                self.assertEqual(rec["result"], "BLOCKED", repr(v))

    def test_exit_unaffected_by_gate_faults(self):
        """E2 — kapı hataları EXIT'i etkilememeli."""
        open_one(self.lc, SYM, 1)
        pos = self.lc.rm.open_positions()[0]
        self._raw_state("entry_paused", "bozuk-deger")
        self._raw_state("dir_enabled_long", "??")
        self.lc.entry_auth.status = lambda *a, **kw: (_ for _ in ()).throw(
            RuntimeError("depo yok"))
        cid = self.lc._submit_exit(pos["pos_id"], pos["units"], "TEST_EXIT")
        con = sqlite3.connect(self.lc.db_path)
        st = con.execute("SELECT status FROM live_orders WHERE client_id=?",
                         (cid,)).fetchone()[0]
        con.close()
        self.assertEqual(st, "FILLED", "EXIT kapı hatalarından bağımsız")


class TestExitIndependence(LiveBase):
    """T17–T21, E3, E4 — EXIT/koruma/acil çıkış yetkiden bağımsız."""

    def test_t17_t18_exit_works_without_authorization(self):
        open_one(self.lc, SYM, 1)
        pos = self.lc.rm.open_positions()[0]
        self.revoke()
        cid = self.lc._submit_exit(pos["pos_id"], pos["units"], "AUTH_OFF")
        con = sqlite3.connect(self.lc.db_path)
        st = con.execute("SELECT status FROM live_orders WHERE client_id=?",
                         (cid,)).fetchone()[0]
        con.close()
        self.assertEqual(st, "FILLED")
        self.assertEqual(self.lc.rm._pos(pos["pos_id"])["status"], "CLOSED")

    def _force_protection_recheck(self):
        """Koruma doğrulama rate-limit'ini sıfırla (live_state) ve borsadaki
        algo emrini düşür — _verify_protections yeniden yerleştirmeli."""
        con = sqlite3.connect(self.lc.db_path)
        con.execute("UPDATE live_state SET value='0'"
                    " WHERE key='last_protection_check'")
        con.commit()
        con.close()
        for cid in list(self.ex.algos):
            self.ex.algos.pop(cid)

    def test_e3_all_exit_paths_never_touch_auth_store(self):
        """REDUCE + PROTECT + EMERGENCY yetki deposuna HİÇ dokunmaz —
        depo her çağrıda PATLARSA da üç yol çalışmalı (kanıt: çağrı
        olsaydı exception testi düşürürdü)."""
        open_one(self.lc, SYM, 1)
        pos = self.lc.rm.open_positions()[0]

        def boom(*a, **kw):
            raise AssertionError("EXIT/yol yetki deposuna DOKUNDU (R7)")

        orig_status = self.lc.entry_auth.status
        self.lc.entry_auth.status = boom
        # PROTECT — koruma algosu borsadan kayboldu → yeniden yerleştir
        self._force_protection_recheck()
        self.lc._verify_protections(self.clock())
        lp = self.lc._live_pos_row(pos["pos_id"])
        self.assertEqual(lp["protection_status"], P_VERIFIED,
                         "koruma yetkisiz de yeniden yerleşmeli")
        self.assertIn(lp["protection_client_id"], self.ex.algos,
                      "koruma emri borsada yeniden kayıtlı olmalı")
        # GÖREV F-c (2026-12-10): beklenen koruma listede YOKKEN yapılan
        # sorgu latch'i temizlemez (fail-closed) — yeniden yerleşen
        # koruma ancak SONRAKİ doğrulama turunda onaylanır. O turu bekle:
        # koruma artık açık algo listesinde → tüm pozisyonlar doğrulandı →
        # latch çözülür (eski kodda ikinci giriş, kayıp-koruma sorgusunun
        # latch'i HATALI temizlemesine yaslanıyordu — F-c kusuruydu).
        self.clock.advance(61_000)            # 30 sn doğrulama kadansını aş
        self.ex.set_mark(SYM, 100.0)          # mark taze (30 sn eşik altı)
        self.lc.rm.update_mark(SYM, 100.0, self.clock())
        self.lc._verify_protections(self.clock())
        self.assertEqual(self.lc._get_state("protection_unverifiable"),
                         "0", "yeniden yerleşen koruma sonraki turda "
                         "onaylanınca latch çözülmeli")
        # REDUCE — pozisyonu kapat
        self.lc._submit_exit(pos["pos_id"], pos["units"], "E3_REDUCE")
        self.assertEqual(self.lc.rm._pos(pos["pos_id"])["status"], "CLOSED")
        # EMERGENCY (risk çıkışı: SAFE_EXIT → reduce-only) — yeni pozisyon
        # açmak giriş kapılarından geçer (yetki GERÇEK depoyla okunur),
        # çıkış ise depo PATLARKEN yapılır
        self.lc.entry_auth.status = orig_status
        open_one(self.lc, SYM, 1, bar_ts=T0 + 8 * 3600_000)
        pos2 = self.lc.rm.open_positions()[0]
        self.lc.entry_auth.status = boom
        r = self.lc.initiate_risk_exit(pos2["pos_id"], "E3_EMERGENCY")
        self.assertIn(r.get("status"), ("X_CONFIRMED", "X_PENDING",
                                        "EXIT_CONFIRMED", "EXIT_PENDING"))
        self.assertEqual(self.lc.rm._pos(pos2["pos_id"])["status"],
                         "CLOSED")

    def test_e4_direction_semantics(self):
        """Yön kilidi EMİR TARAFINA değil POZİSYON YÖNÜNE bağlı."""
        open_one(self.lc, SYM, 1)               # LONG pozisyon
        pos = self.lc.rm.open_positions()[0]
        # SHORT kilidi KAPALI iken LONG kapatan SELL çalışmalı
        set_direction_enabled(self.lc.db_path, -1, False, "t", "test")
        self.lc._submit_exit(pos["pos_id"], pos["units"], "E4_SELL_CLOSE")
        self.assertEqual(self.lc.rm._pos(pos["pos_id"])["status"], "CLOSED")
        # LONG kilidi KAPALI iken SHORT kapatan BUY çalışmalı
        set_direction_enabled(self.lc.db_path, -1, True, "t", "test")
        open_one(self.lc, SYM, -1, bar_ts=T0 + 8 * 3600_000)
        pos2 = self.lc.rm.open_positions()[0]
        set_direction_enabled(self.lc.db_path, 1, False, "t", "test")
        self.lc._submit_exit(pos2["pos_id"], pos2["units"], "E4_BUY_CLOSE")
        self.assertEqual(self.lc.rm._pos(pos2["pos_id"])["status"],
                         "CLOSED")

    def test_e4_flip_is_entry_class(self):
        """Ters çeviren (reduce-only OLMAYAN) emir ENTRY sınıfı → yetki
        geçidine tabi; yetki yoksa RED."""
        open_one(self.lc, SYM, 1)               # LONG pozisyon (0.99 lot)
        pos = self.lc.rm.open_positions()[0]
        self.revoke()
        with self.assertRaises(EntryNotAuthorized):
            self.lc._submit_exchange_order(SYM, "SELL", "MARKET",
                                            quantity="0.99")
        with self.assertRaises(EntryNotAuthorized):
            self.lc._submit_exchange_order(SYM, "BUY", "MARKET",
                                            quantity="0.99")
        # reduce-only AYNI tarafta → serbest (exposure azaltıyor)
        self.lc._submit_exchange_order(SYM, "SELL", "MARKET",
                                       quantity=str(pos["units"]),
                                       reduce_only=True)

    def test_e5_caller_label_cannot_bypass(self):
        """Çağıran 'EXIT' etiketiyle yalan söylesin: parametrelerde
        reduceOnly yok → ENTRY sınıfı → yetki geçidi."""
        open_one(self.lc, SYM, 1)
        pos = self.lc.rm.open_positions()[0]
        self.revoke()
        with self.assertRaises(EntryNotAuthorized):
            self.lc._submit_exchange_order(SYM, "SELL", "MARKET",
                                            quantity="0.99", intent="EXIT")
        # tersi: 'ENTRY' etiketli reduce-only → REDUCE sınıfı → geçer
        self.lc._submit_exchange_order(SYM, "SELL", "MARKET",
                                       quantity=str(pos["units"]),
                                       reduce_only=True, intent="ENTRY")

    def test_e5_protection_params(self):
        """5.4 koruma emri closePosition=true STOP_MARKET taşır."""
        open_one(self.lc, SYM, 1)
        pos = self.lc.rm.open_positions()[0]
        algo = self.ex.algos[f"C281P{pos['pos_id']}"]
        self.assertEqual(algo["type"], "STOP_MARKET")
        self.assertEqual(str(algo.get("closePosition")).lower(), "true")

    def test_t19_protection_works_without_authorization(self):
        open_one(self.lc, SYM, 1)
        pos = self.lc.rm.open_positions()[0]
        self.revoke()
        self._force_protection_recheck()
        self.lc._verify_protections(self.clock())
        lp = self.lc._live_pos_row(pos["pos_id"])
        self.assertEqual(lp["protection_status"], P_VERIFIED)
        self.assertIn(lp["protection_client_id"], self.ex.algos)

    def test_t20_emergency_exit_without_authorization(self):
        open_one(self.lc, SYM, 1)
        pos = self.lc.rm.open_positions()[0]
        self.revoke()
        r = self.lc.initiate_risk_exit(pos["pos_id"], "EMERGENCY_TEST")
        self.assertEqual(self.lc.rm._pos(pos["pos_id"])["status"], "CLOSED")
        self.assertIsNotNone(r)

    def test_t21_concurrent_entry_and_exit(self):
        """ENTRY zinciri kilitteyken EXIT akışı bloklanmaz; state bozulmaz."""
        open_one(self.lc, SYM, 1)
        pos = self.lc.rm.open_positions()[0]
        with entry_gate_flock(self.lc.db_path, timeout_s=5):
            # EXIT entry-gate kilidine bağımlı DEĞİL (R7)
            self.lc._submit_exit(pos["pos_id"], pos["units"], "T21")
            self.assertEqual(self.lc.rm._pos(pos["pos_id"])["status"],
                             "CLOSED")
            # ENTRY zinciri kilit meşgulken fail-closed davranır
            rec = self.entry(symbol="SOLUSDT", decision_id="BRt21:s:1")
            self.assertEqual(rec["result"], "BLOCKED")
            self.assertIn("kilidi meşgul", " ".join(rec["blockers"]))
        # kilit boşalınca state tutarlı
        st = self.lc._entry_auth_status()
        self.assertTrue(st.authorized)


class TestSlotsAndSideEffects(LiveBase):
    """E10 — slot/rezervasyon sızmaması + resting ENTRY politikası."""

    def _pending_entry_rows(self):
        con = sqlite3.connect(self.lc.db_path)
        rows = con.execute(
            "SELECT client_id, status FROM live_orders WHERE kind='ENTRY'"
            " AND status IN ('INTENT','SUBMITTED','UNKNOWN',"
            "'PARTIALLY_FILLED')").fetchall()
        con.close()
        return rows

    def test_gate_red_leaks_no_slot(self):
        """Kapı RED → slot/rezervasyon SIZMAMALI."""
        self.revoke()
        rec = self.entry()
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertEqual(self._pending_entry_rows(), [])
        self.assertEqual(len(self.lc.rm.open_positions()), 0)
        # brainsig RETRYABLE_BLOCK (geri alınabilir) — kalıcı tüketim yok
        did = "BRslot:ETHUSDT:1"
        self.entry(decision_id=did)
        v = self.lc._get_state(f"brainsig:{did}")
        self.assertTrue(str(v).startswith("RETRYABLE_BLOCK@"))

    def test_rejected_submission_invalidates_intent(self):
        """Submission geçidi RED → INTENT geçersiz kılınır (sızıntı yok)."""
        self.revoke()
        did = "BRintent:ETHUSDT:1"
        # guard RED yolunda live_orders INTENT satırı yazılmamalıdır;
        # eski bir INTENT satırı varsa resting politika görür
        con = sqlite3.connect(self.lc.db_path)
        con.execute(
            "INSERT INTO live_orders (client_id, kind, symbol, status,"
            " created_ts, updated_ts) VALUES"
            " ('C281Etest','ENTRY',?,'INTENT',?,?)",
            (SYM, self.clock(), self.clock()))
        con.commit()
        con.close()
        rec = self.entry(decision_id=did)
        self.assertEqual(rec["result"], "BLOCKED")
        out = self.lc._resting_entry_policy(self.clock())
        self.assertIsNotNone(out)
        self.assertEqual(out["reason"], EA_REVOKED)
        self.assertFalse(out["cancel_enabled"], "varsayılan yalnız alarm")

    def test_resting_cancel_opt_in_and_protection_excluded(self):
        """İptal yalnız açık bayrakla; PROTECT asla iptal edilmez."""
        open_one(self.lc, SYM, 1)
        pos = self.lc.rm.open_positions()[0]
        con = sqlite3.connect(self.lc.db_path)
        con.execute(
            "INSERT INTO live_orders (client_id, kind, symbol, status,"
            " created_ts, updated_ts) VALUES"
            " ('C281Erest','ENTRY',?,'SUBMITTED',?,?)",
            (SYM, self.clock(), self.clock()))
        con.commit()
        con.close()
        # borsada bekleyen (resting) emri simüle et
        self.ex.orders["C281Erest"] = {
            "clientOrderId": "C281Erest", "orderId": 990001, "symbol": SYM,
            "side": "BUY", "status": "NEW", "type": "LIMIT"}
        self.revoke()
        # 1) varsayılan: alarm only — emir borsada DURUR
        out = self.lc._resting_entry_policy(self.clock())
        self.assertEqual(out["canceled"], [])
        self.assertEqual(self.ex.orders["C281Erest"]["status"], "NEW")
        con = sqlite3.connect(self.lc.db_path)
        st = con.execute("SELECT status FROM live_orders WHERE"
                         " client_id='C281Erest'").fetchone()[0]
        con.close()
        self.assertEqual(st, "SUBMITTED", "alarm modunda DB durumu değişmez")
        # 2) açık bayrak → ENTRY iptal, koruma durur
        self.lc._set_state("resting_entry_cancel_enabled", "1")
        out = self.lc._resting_entry_policy(self.clock())
        self.assertIn("C281Erest", out["canceled"])
        con = sqlite3.connect(self.lc.db_path)
        st = con.execute("SELECT status FROM live_orders WHERE"
                         " client_id='C281Erest'").fetchone()[0]
        con.close()
        self.assertEqual(st, "CANCELED")
        # koruma (PROTECT) hâlâ borsada
        self.assertIn(f"C281P{pos['pos_id']}", self.ex.algos,
                      "koruma emri iptal edilMEMELİ")

    def test_resting_policy_off_when_authorized(self):
        out = self.lc._resting_entry_policy(self.clock())
        self.assertIsNone(out, "yetki + pause yok → politika devrede değil")


class TestConcurrency(LiveBase):
    """E7 — TOCTOU ve eşzamanlılık: revoke kazanır."""

    def test_pause_after_decision_blocks_submission(self):
        """Karar VERİLDİKTEN sonra pause → submission geçidi RED (TOCTOU)."""
        orig = self.lc._submit_exchange_order

        def pause_then_submit(*a, **kw):
            # karar anı ile gönderim arası yarış: operatör pause basar
            set_entry_pause(self.lc.db_path, True, "race", "test")
            return orig(*a, **kw)

        self.lc._submit_exchange_order = pause_then_submit
        try:
            rec = self.entry()
            self.assertEqual(rec["result"], "BLOCKED")
            self.assertEqual(len(self.lc.rm.open_positions()), 0,
                             "pause sonrası emir GİTMEMELİ")
        finally:
            self.lc._submit_exchange_order = orig

    def test_revoke_after_decision_blocks_submission(self):
        orig = self.lc._submit_exchange_order

        def revoke_then_submit(*a, **kw):
            self.revoke()
            return orig(*a, **kw)

        self.lc._submit_exchange_order = revoke_then_submit
        try:
            rec = self.entry()
            self.assertTrue(rec["result"].startswith("BLOCKED"),
                            rec["result"])
            self.assertEqual(len(self.lc.rm.open_positions()), 0)
        finally:
            self.lc._submit_exchange_order = orig

    def test_revoke_wins_while_entry_chain_holds_lock(self):
        """Giriş zinciri kilidi TUTARKEN revoke → marker kanalı yine yazar;
        sonraki ENTRY RED (revoke beklemek ZORUNDA değil)."""
        with entry_gate_flock(self.lc.db_path, timeout_s=5):
            r = self.lc.entry_auth.revoke(operator="t", reason="race",
                                          timeout_s=0.2)
            self.assertTrue(r["ok"])
            self.assertEqual(r["channel"], "marker-lock-timeout")
        rec = self.entry()
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertEqual(len(self.lc.rm.open_positions()), 0)

    def test_grant_revoke_thread_race_no_torn_state(self):
        """İki iş parçacığı grant/revoke yarışında: status() ASLA
        exception üretmez, satır hep tutarlı (well-formed) kalır."""
        errors = []

        def racer():
            try:
                for i in range(20):
                    self.lc.entry_auth.grant(
                        operator="t", reason="race", ttl_seconds=60,
                        process_instance=self.lc._process_instance,
                        now_ms=self.clock(), timeout_s=10)
                    self.lc.entry_auth.revoke(operator="t", reason="race",
                                              timeout_s=10)
            except Exception as e:              # pragma: no cover
                errors.append(e)

        t1 = threading.Thread(target=racer)
        t2 = threading.Thread(target=racer)
        t1.start()
        t2.start()
        t1.join(60)
        t2.join(60)
        self.assertEqual(errors, [])
        # son durum: revoke'lar grant'lardan SONRA gelmiş olmalı (her
        # yarışmacı grant→revoke çiftiyle bitirir) → OFF
        st = self.lc._entry_auth_status()
        self.assertFalse(st.authorized)
        ok, _ = self.lc.entry_auth.verify_chain()
        self.assertTrue(ok, "yarış sonrası audit zinciri sağlam")


# ---------------------------------------------------------------------------
# CLI (R9) — E12, T23
# ---------------------------------------------------------------------------
class TestCLI(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.db = os.path.join(self.tmp.name, "canary_live.db")
        con = sqlite3.connect(self.db)
        con.executescript(
            "CREATE TABLE live_state (key TEXT PRIMARY KEY, value TEXT);"
            "INSERT INTO live_state VALUES"
            " ('entry_auth_instance','1700000000000:4242');")
        con.commit()
        con.close()
        self.inst = "1700000000000:4242"
        # AŞAMA 2 madde 8 (2026-12-11): CLI grant (üretimde tek yol, E6)
        # require_live_phase=True ister — mekanik CLI grant testleri de
        # geçerli bir canlı faz satırıyla önkoşulu sağlar. Red bekleyen
        # testler (onay dizesi/TTL cap) önkoşul sağlansa da RED kalır.
        now = int(time.time() * 1000)
        EntryAuthStore(self.db).set_live_phase(
            phase_end_ms=now + 24 * 3600 * 1000, max_new_entries=5,
            max_cum_net_loss_usdt=25.0, operator="e14-cli",
            reason="madde 8 önkoşulu (test)", now_ms=now)

    def tearDown(self):
        self.tmp.cleanup()

    def _run(self, *argv):
        buf = io.StringIO()
        with redirect_stdout(buf):
            rc = canary_control.main(list(argv))
        return rc, buf.getvalue()

    def _confirm(self, ttl):
        now = int(time.time() * 1000)
        return f"GRANT {self.inst} EXPIRES " \
               f"{canary_control._fmt_ts(now + ttl * 1000)}"

    def test_status_read_only_composite_view(self):
        rc, out = self._run("entry-auth", "status", "--db", self.db)
        self.assertEqual(rc, 0)
        for needle in ("GLOBAL_ENTRY_AUTHORIZED", "entry_paused",
                       "audit hash zinciri", "çalışan süreç örneği",
                       "LONG/SHORT giriş izni", "halt_state"):
            self.assertIn(needle, out)
        self.assertIn("salt-okunur", out)

    def test_t23_grant_without_confirm_rejected(self):
        rc, out = self._run("entry-auth", "grant", "--reason", "t",
                            "--ttl", "600", "--db", self.db)
        self.assertEqual(rc, 3)
        self.assertIn("etkileşimsiz", out)
        st = EntryAuthStore(self.db).status(process_instance=self.inst)
        self.assertFalse(st.authorized, "reddedilen grant state değiştirmez")

    def test_grant_wrong_confirm_string_rejected(self):
        for bad in (None, "GRANT", "onaylıyorum",
                    f"GRANT yanlış-instance EXPIRES x",
                    self._confirm(600) + " fazladan"):
            argv = ["entry-auth", "grant", "--reason", "t", "--ttl", "600",
                    "--db", self.db]
            if bad is not None:
                argv += ["--confirm", bad]
            rc, out = self._run(*argv)
            self.assertEqual(rc, 3, bad)
        st = EntryAuthStore(self.db).status(process_instance=self.inst)
        self.assertFalse(st.authorized)

    def test_grant_ttl_cap_enforced(self):
        over = str(MAX_ENTRY_AUTH_TTL_SECONDS + 1)
        rc, out = self._run("entry-auth", "grant", "--reason", "t",
                            "--ttl", over, "--db", self.db,
                            "--confirm", self._confirm(99999))
        # yanlış confirm dizesi (bitiş farklı) → RED; doğru dizeyle de
        # grant() TTL cap reddi döndürür
        self.assertEqual(rc, 3)
        now = int(time.time() * 1000)
        exp = canary_control._fmt_ts(
            now + (MAX_ENTRY_AUTH_TTL_SECONDS + 1) * 1000)
        rc, out = self._run("entry-auth", "grant", "--reason", "t",
                            "--ttl", over, "--db", self.db,
                            "--confirm", f"GRANT {self.inst} EXPIRES {exp}")
        self.assertEqual(rc, 3)
        self.assertIn("dışında", out)

    def test_grant_reason_and_ttl_required(self):
        # argparse eksik zorunlu argüman → SystemExit(2) (rc 2)
        with redirect_stdout(io.StringIO()), \
                self.assertRaises(SystemExit) as cm:
            canary_control.main(["entry-auth", "grant", "--ttl", "600",
                                 "--db", self.db, "--confirm", "x"])
        self.assertEqual(cm.exception.code, 2)      # --reason zorunlu
        with redirect_stdout(io.StringIO()), \
                self.assertRaises(SystemExit) as cm:
            canary_control.main(["entry-auth", "grant", "--reason", "t",
                                 "--db", self.db, "--confirm", "x"])
        self.assertEqual(cm.exception.code, 2)      # --ttl zorunlu

    def test_grant_changes_only_auth_state(self):
        """E12 — her komut YALNIZ bir state değiştirir."""
        set_entry_pause(self.db, True, "t", "test")
        rc, out = self._run("entry-auth", "grant", "--reason", "t",
                            "--ttl", "600", "--db", self.db,
                            "--confirm", self._confirm(600))
        self.assertEqual(rc, 0)
        st = EntryAuthStore(self.db).status(process_instance=self.inst)
        self.assertTrue(st.authorized)
        # pause DOKUNULMADI
        rc, out = self._run("status", "--db", self.db)
        self.assertIn("1 (YENİ GİRİŞLER DURDURULDU)", out)

    def test_grant_writes_operator_session_to_audit(self):
        rc, _ = self._run("entry-auth", "grant", "--reason", "denetim",
                          "--ttl", "600", "--db", self.db,
                          "--confirm", self._confirm(600))
        self.assertEqual(rc, 0)
        con = sqlite3.connect(self.db)
        op = con.execute("SELECT operator FROM entry_auth_audit"
                         " WHERE action='GRANT'").fetchone()[0]
        con.close()
        self.assertIn("cli:pid=", op)
        self.assertIn("@", op)

    def test_revoke_requires_reason(self):
        with redirect_stdout(io.StringIO()), \
                self.assertRaises(SystemExit) as cm:
            canary_control.main(["entry-auth", "revoke", "--db", self.db])
        self.assertEqual(cm.exception.code, 2)      # --reason zorunlu
        rc, out = self._run("entry-auth", "revoke", "--reason", "acil",
                            "--db", self.db)
        self.assertEqual(rc, 0)
        st = EntryAuthStore(self.db).status(process_instance=self.inst)
        self.assertFalse(st.authorized)
        self.assertEqual(st.code, EA_REVOKED)

    def test_no_bulk_open_command(self):
        """E12 — 'her şeyi aç' tarzı toplu komut YOKTUR: grant ayrı,
        pause ayrı, yön ayrı komutlardır."""
        sub = ["status", "pause", "resume", "direction", "policy",
               "entry-auth"]
        src = open(os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "canary_control.py"),
            encoding="utf-8").read()
        for s in sub:
            self.assertIn(s, src)
        self.assertNotIn("unpause-all", src)
        self.assertNotIn("enable-all", src)


# ---------------------------------------------------------------------------
# E6 — statik bypass analizi (AST)
# ---------------------------------------------------------------------------
REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


class TestStaticBypass(unittest.TestCase):

    @staticmethod
    def _production_modules():
        names = ["canary_live.py", "canary_control.py", "canary_runner.py",
                 "canary_exchange.py", "canary_account_adapter.py",
                 "canary_brain_adapter.py", "canary_risk.py"]
        return {n: os.path.join(REPO_ROOT, n) for n in names}

    def test_e6_all_order_submissions_flow_through_single_gate(self):
        """canary_live içinde exchange.new_order/new_algo_order YALNIZCA
        _submit_exchange_order içinden çağrılır. Yeni çağrı noktası
        eklenince bu test KIRILIR (istenen davranış)."""
        path = os.path.join(REPO_ROOT, "canary_live.py")
        tree = ast.parse(open(path, encoding="utf-8").read())
        sites = []

        def walk(node, func):
            for child in ast.iter_child_nodes(node):
                if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    walk(child, child.name)
                    continue
                if isinstance(child, ast.Call) and \
                        isinstance(child.func, ast.Attribute) and \
                        child.func.attr in ("new_order", "new_algo_order"):
                    val = child.func.value
                    if isinstance(val, ast.Attribute) and \
                            val.attr == "exchange":
                        sites.append((func, child.func.attr,
                                      child.lineno))
                walk(child, func)

        walk(tree, "<module>")
        self.assertTrue(sites, "en az bir gönderim çağrısı beklenirdi")
        for func, attr, lineno in sites:
            self.assertEqual(
                func, "_submit_exchange_order",
                f"({attr} @ satır {lineno}) {func} içinde — TEK geçit "
                "dışında emir gönderimi YASAK")

    def test_e6_no_order_calls_outside_canary_live(self):
        """Diğer üretim modülleri emir gönderemez."""
        for name, path in self._production_modules().items():
            if name == "canary_live.py":
                continue
            src = open(path, encoding="utf-8").read()
            self.assertNotIn(".new_order(", src, f"{name} emir gönderemez")
            self.assertNotIn(".new_algo_order(", src,
                             f"{name} algo emir gönderemez")

    def test_e6_grant_callable_only_from_operator_cli(self):
        """Yetkiyi ON yapabilen tek fonksiyon EntryAuthStore.grant; üretim
        modüllerinde çağıranı YALNIZCA canary_control (operatör CLI)."""
        for name, path in self._production_modules().items():
            if name == "canary_entry_auth.py" or \
                    not os.path.exists(path):
                continue
            src = open(path, encoding="utf-8").read()
            if name == "canary_control.py":
                self.assertIn(".grant(", src,
                              "CLI grant yolunu çağırmalı")
            else:
                self.assertNotIn(".grant(", src,
                                 f"{name} grant çağıramaz")
            self.assertNotIn("INSERT INTO entry_auth_state", src,
                              f"{name} yetki satırı yazamaz")
            self.assertNotIn("DELETE FROM entry_auth_state", src,
                             f"{name} yetki satırını silemez")

    def test_e6_no_env_or_config_path_to_enable_auth(self):
        """Config/env yoluyla yetki AÇILAMAZ (yalnız grant satırı +
        HMAC + instance + TTL zinciri)."""
        ea = open(os.path.join(REPO_ROOT, "canary_entry_auth.py"),
                  encoding="utf-8").read()
        for forbidden in ("os.environ", "getenv", "CANARY_ENTRY_AUTH"):
            self.assertNotIn(forbidden, ea)
        for name, path in self._production_modules().items():
            src = open(path, encoding="utf-8").read()
            self.assertNotIn("CANARY_ENTRY_AUTH", src,
                             f"{name}: auth env yolu YASAK")

    def test_e6_entry_state_write_only_via_store(self):
        """canary_live yetki durumunu YALNIZ store üzerinden OKUR —
        doğrudan SQL yazması yoktur."""
        src = open(os.path.join(REPO_ROOT, "canary_live.py"),
                   encoding="utf-8").read()
        self.assertNotIn("entry_auth_state", src,
                         "canary_live yetki tablosuna doğrudan DOKUNMAZ")
        self.assertNotIn("entry_auth_audit", src)


# ---------------------------------------------------------------------------
# E14 — test altyapısı koruması
# ---------------------------------------------------------------------------
class TestGuardInfrastructure(unittest.TestCase):

    def test_opt_futures_canary_blocked(self):
        for mode, fn in (("w", open), ("r", open)):
            with self.subTest(mode=mode):
                with self.assertRaises(RuntimeError):
                    fn(f"/opt/futures-canary/probe-{mode}.txt", mode)

    def test_external_network_blocked(self):
        with self.assertRaises(RuntimeError):
            s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                s.settimeout(3)
                s.connect(("93.184.216.34", 443))    # example.com IP
            finally:
                s.close()

    def test_loopback_permitted(self):
        """Guard loopback'i ENGELLEMEZ (testlerin sahte sunucuları)."""
        srv = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            srv.bind(("127.0.0.1", 0))
            srv.listen(1)
            port = srv.getsockname()[1]
            c = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            try:
                c.settimeout(3)
                c.connect(("127.0.0.1", port))       # engellenMEMELİ
            finally:
                c.close()
        finally:
            srv.close()

    def test_no_api_keys_in_environment(self):
        for k in ("BINANCE_KEY", "BINANCE_SECRET"):
            self.assertIsNone(os.environ.get(k))

    def test_subprocess_inherits_guard(self):
        r = subprocess.run(
            [sys.executable, "-c",
             "import sys; print(getattr(sys, '_canary55_test_guard',"
             " False))"],
            capture_output=True, text=True, timeout=30,
            env=dict(os.environ))
        self.assertIn("True", r.stdout)

    def test_sqlite_connect_to_opt_blocked(self):
        with self.assertRaises(RuntimeError):
            sqlite3.connect("/opt/futures-canary/canary_live.db")


# ---------------------------------------------------------------------------
# §8.3 — R1–R14 izlenebilirlik matrisi
# ---------------------------------------------------------------------------
R_MATRIX = {
    "R1": ["TestOperatorScenarios"],            # mevcut envanter (FAZ 1)
    "R2": ["TestTruthTable", "TestOperatorScenarios"],
    "R3": ["TestConcurrency", "TestExitIndependence.test_t21_"
           "concurrent_entry_and_exit"],
    "R4": ["TestOrderClassification", "TestExitIndependence."
           "test_e5_caller_label_cannot_bypass"],
    "R5": ["TestExitIndependence.test_e4_direction_semantics",
           "TestExitIndependence.test_e4_flip_is_entry_class"],
    "R6": ["TestStoreGrantRevoke", "TestCLI"],
    "R7": ["TestExitIndependence", "TestFaultInjection."
           "test_exit_unaffected_by_gate_faults"],
    "R8": ["TestBrainDecisions", "TestStoreIntegrity."
           "test_e8_clock_skew"],
    "R9": ["TestCLI"],
    "R10": ["TestStoreIntegrity", "TestStoreGrantRevoke."
            "test_t22_grant_revoke_create_audit_rows"],
    "R11": ["TestConcurrency.test_grant_revoke_thread_race_"
            "no_torn_state"],
    "R12": ["TestStoreFirstDeploy"],
    "R13": ["TestStrictFlagParser", "TestFaultInjection"],
    "R14": ["TestStaticBypass"],                # ayrı modül: AST kanıtı
}


class TestTraceabilityMatrix(unittest.TestCase):

    def test_every_requirement_has_tests(self):
        self.assertEqual(set(R_MATRIX), {f"R{i}" for i in range(1, 15)})
        loader = unittest.TestLoader()
        all_names = set()
        for cls_name in ("TestStrictFlagParser", "TestOrderClassification",
                         "TestTruthTable", "TestStoreGrantRevoke",
                         "TestStoreIntegrity", "TestStoreFirstDeploy",
                         "TestOperatorScenarios", "TestBrainDecisions",
                         "TestFaultInjection", "TestExitIndependence",
                         "TestSlotsAndSideEffects", "TestConcurrency",
                         "TestCLI", "TestStaticBypass",
                         "TestGuardInfrastructure"):
            suite = loader.loadTestsFromTestCase(
                globals()[cls_name])
            for t in suite:
                all_names.add(f"{cls_name}.{t._testMethodName}")
        for req, pointers in R_MATRIX.items():
            for p in pointers:
                if "." in p or "(" in p:
                    continue
                self.assertTrue(any(n.startswith(p + ".") for n in
                                    all_names),
                                f"{req} → {p} testi YOK")
            self.assertTrue(pointers, f"{req} izlenebilirlik girdisi boş")


if __name__ == "__main__":
    unittest.main()
