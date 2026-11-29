"""FORENSİK 2026-11-29/30 — son iki blokerin kaynak düzeltmelerinin YALNIZCA
YENİ davranış testleri (ağ çağrısı YOK — FakeExchange/FakeClock + izole
fixture DB; mevcut kapsamın tekrarı DEĞİL).

DÜZELTME 1 — _check_flat_and_finalize kanıt yükseltmesi (canlı bulgu):
  eski gevşek fallback userTrades penceresini DEFTER entry_ts'ine göre
  kuruyordu. 9d46508 canlı DB'sindeki ENA pos 1 vakasında entry_ts
  BENİMSEME saatiydi (fill 11:06, benimseme 20:45) — kapanış fill'i
  (15:29) pencere DIŞINDA kalır, nötr fiyatla (realized 0) YANLIŞ
  muhasebe yazılırdı. Yeni sıra: ENTRY kaydı varsa strict matcher
  (tam-kapanış kanıtı + VWAP); gevşek fallback de GERÇEK fill zamanı
  penceresiyle (_entry_window_start); nötr fiyat son çare (korunur).

DÜZELTME 2 — POSITION_DRIFT kayıt gazlaması (canlı ölçüm):
  sürekli drift her tick (~5 sn) AYNI kaydı basıyordu — canlıda
  17.280 satır/gün, risk_events sınırsız büyüme. Kayıt artık İLK
  oluşumda + 10 dk'da bir kalp atışında; GİRİŞ KİLİDİ (latch) her tick
  yeniden set edilir — güvenlik KISILMAZ.

DÜZELTME 3 — RUNNER_START git_head (provenance):
  env CANARY_COMMIT deploy NİYETİDİR, tek başına kanıt DEĞİL (canlıda 3
  katman STALE bulundu). _git_head() çalışma ağacının GERÇEK HEAD'ini
  okur; git yoksa/hata verirse "unavailable" — uydurma SHA YAZILMAZ.
"""
import os
import re
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.blok28_1_fake import FakeClock, FakeExchange, make_canary, prime, T0
from tests.test_flat_reconcile_v3_entryprice_20261127 import (
    EnaFlatReconcileBase, T_ENTRY, DT_CLOSE, DT_ADOPT)

import canary_runner
from canary_runner import _git_head
from canary_live import X_CONFIRMED

BAR = 4 * 3600 * 1000


# ---------------------------------------------------------------------------
# DÜZELTME 1 — _check_flat_and_finalize: benimseme-saatli entry_ts vakasında
# GERÇEK kapanış kanıtı (strict matcher / gerçek fill penceresi)
# ---------------------------------------------------------------------------

class LegacyAdoptedPositionBase(EnaFlatReconcileBase):
    """9d46508 canlı DB'sindeki ENA pos 1 durumunun izole yeniden üretimi:
    pozison deftere BENİMSEME saatiyle (fill'den saatler SONRA) yazılmış,
    ENTRY emri pos_id'lenmiş, borsa flat, kapanış userTrades'te."""

    def _legacy_adopt(self, symbol="ETHUSDT"):
        """Eski (kusurlu) benimseme: entry_ts = benimseme anı. Canlı DB
        sadakati: emir satırının result'ı TAM borsa sorgu yanıtıdır
        (restart'ta yeniden sorgulanıp upsert edilmiş gibi)."""
        self.query_fail = False
        resp = self.ex.query_order(symbol, client_order_id="C281E1")
        self.lc._upsert_order("C281E1", "ENTRY", symbol, resp["status"],
                              exchange_id=str(resp["orderId"]), result=resp)
        # miktar/fiyat EMİR YANITINDAN (borsa zaten flat — positionAmt 0)
        qty = float(resp["executedQty"])
        entry_px = float(resp["avgPrice"])
        now = int(self.clock())
        cur = self.lc._db_execute(
            "INSERT INTO positions (symbol, direction, units, entry_px,"
            " entry_ts, entry_comm) VALUES (?,?,?,?,?,?)",
            (symbol, -1, qty, entry_px, now, 0.0))
        pos_id = cur.lastrowid
        self.lc._db_execute(
            "INSERT INTO live_positions (pos_id, symbol, protection_status,"
            " exit_status, updated_ts) VALUES (?,?,?,?,?)",
            (pos_id, symbol, "PROTECTION_FAILED_EXIT_PENDING", "NONE", now))
        self.lc._db_execute(
            "UPDATE live_orders SET pos_id=? WHERE client_id='C281E1'",
            (pos_id,))
        self.lc.db.commit()
        return pos_id, qty, entry_px


class TestCheckFlatEvidenceUpgrade(LegacyAdoptedPositionBase):
    """Tam manuel kapanış + benimseme-saatli entry_ts → strict matcher:
    VWAP + gerçek komisyon + gerçek zaman + gerçek realized (nötr DEĞİL)."""

    def test_full_close_uses_strict_matcher_not_neutral_price(self):
        self._lost_entry()
        qty = self._open_qty()
        self.clock.advance(DT_CLOSE)
        t_close = int(self.clock())
        self._manual_close(qty, 99.0, comm=0.011)
        self.clock.advance(DT_ADOPT)
        pos_id, _, entry_px = self._legacy_adopt()
        # kapanış fill'i defter entry_ts'inden (benimseme saati) ÖNCE
        self.assertLess(t_close, int(self.clock()))
        self.assertTrue(self.lc._check_flat_and_finalize(pos_id))
        pos = self.lc.rm._pos(pos_id)
        self.assertEqual(pos["status"], "CLOSED")
        # nötr fiyat DEĞİL — gerçek kapanış fiyatı (VWAP)
        self.assertAlmostEqual(pos["exit_px"], 99.0, places=9)
        self.assertNotAlmostEqual(pos["exit_px"], entry_px, places=9)
        self.assertAlmostEqual(pos["exit_comm"], 0.011, places=9)
        self.assertEqual(pos["exit_ts"], t_close)
        # realized gerçek fiyatlarla: SHORT → yön*(exit−entry)*units
        self.assertAlmostEqual(pos["realized"],
                               -1.0 * qty * (99.0 - entry_px), places=9)
        # denetim izi
        closed = self._pos_events("POSITION_CLOSED")
        self.assertEqual(len(closed), 1)
        self.assertIn("flat_verified", closed[0][0])
        self.assertEqual(self.lc._live_pos_row(pos_id)["exit_status"],
                         X_CONFIRMED)

    def test_partial_close_loose_fallback_uses_real_fill_window(self):
        """Strict matcher kısmi kapanışta kanıt YOK der (tam-kapanış şartı);
        gevşek fallback GERÇEK fill penceresiyle çalışır → son kapanış
        fiyatı (benimseme-saatli pencerenin DIŞINDAKİ fill'den)."""
        self._lost_entry()
        qty = self._open_qty()
        self.clock.advance(DT_CLOSE)
        t_close = int(self.clock())
        self._manual_close(qty * 0.5, 99.0, comm=0.011)   # KISMİ kapanış
        self.clock.advance(DT_ADOPT)
        pos_id, _, _ = self._legacy_adopt()
        self.assertTrue(self.lc._check_flat_and_finalize(pos_id))
        pos = self.lc.rm._pos(pos_id)
        self.assertEqual(pos["status"], "CLOSED")
        # eski kod: pencere dışı → nötr entry_px; yeni: gerçek fiyat
        self.assertAlmostEqual(pos["exit_px"], 99.0, places=9)
        self.assertAlmostEqual(pos["exit_comm"], 0.011, places=9)


class TestCheckFlatNoEntryRowStillNeutral(unittest.TestCase):
    """ENTRY kaydı OLMAYAN legacy pozisyonda davranış değişmez: kanıt
    yoksa nötr fiyat son çare (tasarım korunur — geriye uyumluluk)."""

    def test_no_entry_row_neutral_fallback(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        clock = FakeClock(T_ENTRY)
        ex = FakeExchange(clock_ms=clock)
        lc = make_canary(tmp.name, ex)
        prime(lc)
        cur = lc._db_execute(
            "INSERT INTO positions (symbol, direction, units, entry_px,"
            " entry_ts, entry_comm) VALUES (?,?,?,?,?,?)",
            ("ETHUSDT", -1, 10.0, 100.0, T_ENTRY, 0.0))
        pos_id = cur.lastrowid
        lc._db_execute(
            "INSERT INTO live_positions (pos_id, symbol, protection_status,"
            " exit_status, updated_ts) VALUES (?,?,?,?,?)",
            (pos_id, "ETHUSDT", "P_VERIFIED", "NONE", T_ENTRY))
        lc.db.commit()
        # borsa flat (pozisyon yok), userTrades'te kapanış KANITI yok
        self.assertTrue(lc._check_flat_and_finalize(pos_id))
        pos = lc.rm._pos(pos_id)
        self.assertEqual(pos["status"], "CLOSED")
        self.assertAlmostEqual(pos["exit_px"], 100.0, places=9)  # nötr


# ---------------------------------------------------------------------------
# DÜZELTME 2 — POSITION_DRIFT kayıt gazlaması
# ---------------------------------------------------------------------------

class TestDriftEventThrottle(EnaFlatReconcileBase):
    """Sürekli aynı drift: İLK oluşumda 1 kayıt; <10 dk tekrarlar KAYIT
    ÜRETMEZ; ≥10 dk'da kalp atışı; giriş kilidi her tick korunur."""

    def _drift_events(self):
        return self.lc._db_execute(
            "SELECT detail FROM risk_events WHERE kind='POSITION_DRIFT'"
        ).fetchall()

    def test_throttle_and_heartbeat(self):
        self._lost_entry()
        qty = self._open_qty()
        self.clock.advance(DT_CLOSE)
        self._manual_close(qty * 0.4, 99.0)     # kısmi → çözümsüz drift
        self.clock.advance(DT_ADOPT)
        self._adopt_tick()                      # ilk drift kaydı
        self.assertEqual(len(self._drift_events()), 1)
        self.assertEqual(self.lc._get_state("unowned_position_seen"), "1")
        # aynı drift, <10 dk — kayıt YOK ama kilit hâlâ set
        self.lc.risk_tick()
        self.lc.risk_tick()
        self.assertEqual(len(self._drift_events()), 1)
        self.assertEqual(self.lc._get_state("unowned_position_seen"), "1")
        # pozisyon hâlâ çözümsüz (gazlama muhasebeyi değiştirmez)
        self.assertEqual(self.lc.rm._pos(1)["status"], "OPEN")
        # 10 dk sonra kalp atışı — kayıt gelir
        self.clock.advance(600_000)
        self.lc.risk_tick()
        self.assertEqual(len(self._drift_events()), 2)
        self.assertEqual(self.lc._get_state("unowned_position_seen"), "1")

    def test_signature_change_emits_immediately(self):
        self._lost_entry()
        qty = self._open_qty()
        self.clock.advance(DT_CLOSE)
        self._manual_close(qty * 0.4, 99.0)
        self.clock.advance(DT_ADOPT)
        self._adopt_tick()
        self.assertEqual(len(self._drift_events()), 1)
        # drift İMZASI değişir (yeni sembol) → bekleme yok, anında kayıt
        self.ex.positions["BTCUSDT"] = {"positionAmt": 1.0,
                                        "entryPrice": 50.0}
        self.lc.risk_tick()
        self.assertEqual(len(self._drift_events()), 2)
        self.assertIn("BTCUSDT", self._drift_events()[-1][0])

    def test_clean_state_no_event_and_latch_reset(self):
        self._lost_entry()
        qty = self._open_qty()
        self.clock.advance(DT_CLOSE)
        self._manual_close(qty, 99.0)           # TAM kapanış → çözülür
        self.clock.advance(DT_ADOPT)
        self._adopt_tick()
        # tam kapanış kanıtıyla pozisyon CLOSED → drift yok
        self.assertEqual(self.lc.rm._pos(1)["status"], "CLOSED")
        self.assertEqual(len(self._drift_events()), 0)
        self.assertEqual(self.lc._get_state("unowned_position_seen"), "0")


# ---------------------------------------------------------------------------
# DÜZELTME 3 — RUNNER_START provenans: _git_head
# ---------------------------------------------------------------------------

class TestGitHead(unittest.TestCase):

    def test_returns_real_head_in_repo(self):
        sha = _git_head()
        self.assertIsNotNone(sha)
        self.assertRegex(sha, r"^[0-9a-f]{40}$")

    def test_unavailable_on_git_failure(self):
        with mock.patch.object(canary_runner.subprocess, "run",
                               side_effect=OSError("git yok")):
            self.assertEqual(_git_head(), "unavailable")

    def test_unavailable_on_invalid_output(self):
        fake = canary_runner.subprocess.CompletedProcess(
            args=[], returncode=0, stdout="not-a-sha\n")
        with mock.patch.object(canary_runner.subprocess, "run",
                               return_value=fake):
            self.assertEqual(_git_head(), "unavailable")

    def test_never_fabricates_on_timeout(self):
        with mock.patch.object(
                canary_runner.subprocess, "run",
                side_effect=canary_runner.subprocess.TimeoutExpired(
                    cmd="git", timeout=5)):
            self.assertEqual(_git_head(), "unavailable")


if __name__ == "__main__":
    unittest.main()
