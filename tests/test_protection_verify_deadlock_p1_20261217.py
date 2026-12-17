"""CANARY P1 2026-12-17 — ASTER KORUMA DOĞRULAMA ÖLÜ KİLİDİ DÜZELTMESİ.

Kök neden (2026-12-17 VPS sağlık taraması, ASTERUSDT pos SHORT):
  1. _upsert_order'ın ON CONFLICT maddesi params'ı ASLA güncellemiyordu →
     koruma yeniden yerleştirildiğinde (deterministik C281P{pos_id} cid'i
     satır YENİLEMEZ) borsanın kabul ettiği yeni triggerPrice/algo kimliği
     eski kayıtta DONUYORDU (params 0.46 ↔ borsa 0.4602, tick 0.0001).
  2. Yeniden yerleşim sonrası emir satırı durumu borsadan "NEW" gelir;
     periyodik retry kümesi (INTENT/UNKNOWN/SUBMITTED) NEW'İ DIŞLADIĞINDAN
     doğrulama HİÇ çalışmıyordu → PROTECTION_PENDING sonsuza dek, F-c
     global latch tüm girişleri bloke, HİÇBİR hata olayı üretilmiyordu.

Düzeltme bileşenleri ve bu dosyadaki kanıtları:
  A. tick_grid_equal (canary_stop_risk) — Decimal + gerçek tickSize ile
     grid-noktası eşitliği; float 1e-12 birebir kontrol YOK.
  B. Yeniden yerleşim → borsanın KABUL ETTİĞİ fiyat + algo kimliği
     params'a ATOMİK yazılır (echo birleştirme, tek INSERT..ON CONFLICT).
  C. NEW retry kümesinde; terminal durumlar DIŞIDA.
  D. Uyuşmazlıkta: görünür PROTECTION_TRIGGER_MISMATCH olayı + stop-risk
     sözleşmesi borsa trigger'ıyla yeniden sınanır; sözleşme TUTUYORSA
     kayıt borsa gerçeğine TAZelenİR (PROTECTION_TRIGGER_RESYNC — K1:
     borsa SL otoritesi), tutmuyorsa mevcut fail-closed çıkış.
  E. Yerleşim öncesi İMZALI GET koruması — yaşayan algo bulunursa
     mükerrer stop ÜRETİLMEZ.
  F. Belirsizlik/API hatası/gerçek uyuşmazlıkta protection_unverifiable
     kilidi KORUNUR (fail-closed davranış değişmez).

Tüm testler FakeExchange + izole TemporaryDirectory DB (AĞ ÇAĞRISI YOK,
gerçek emir YOK). ASTER sayısal çapası: tickSize 0.0001 (gerçek
Binance exchangeInfo, 2026-12-17 sorgulandı).
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_live import P_PENDING, P_VERIFIED       # noqa: E402
from canary_stop_risk import tick_grid_equal        # noqa: E402
from tests.blok28_1_fake import (FakeClock, FakeExchange,  # noqa: E402
                                 make_canary, open_one, prime)

BAR = 4 * 3600 * 1000
SYM = "ETHUSDT"          # tick 0.01, mark 100, stop 95.05 (fixture matematiği)
CID = "C281P1"


class P1Base(unittest.TestCase):
    """Kurulum: doğrulanmış korumalı LONG pozisyon (pos_id=1)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.lc = make_canary(self.tmp.name, self.ex)
        prime(self.lc)

    def tearDown(self):
        self.tmp.cleanup()

    def _algo_posts(self):
        return [c for c in self.ex.post_calls
                if c["method"] == "new_algo_order"]

    def _events(self, kind):
        rows = self.lc.rm.db.execute(
            "SELECT detail FROM risk_events WHERE kind=?", (kind,)).fetchall()
        return [r[0] for r in rows]

    def _params(self, cid=CID):
        o = self.lc._order_row(cid)
        return o, (json.loads(o["params"]) if o and o.get("params") else {})

    def _corrupt_trigger_record(self, db_trigger):
        """ASTER tarzı donuk kayıt üret: params'taki triggerPrice FARKLI
        grid noktasına çekilir (yeniden yerleşim params'ı güncellememiş
        vakasının birebir taklidi), emir satırı NEW, pozisyon PENDING."""
        o, want = self._params()
        want["triggerPrice"] = db_trigger
        self.lc._db_execute(
            "UPDATE live_orders SET params=?, status='NEW' WHERE client_id=?",
            (json.dumps(want), CID))
        self.lc.db.commit()
        self.lc._update_live_pos(1, protection_status=P_PENDING)

    def _tick(self):
        self.clock.advance(60_000)          # 30s koruma kadansını aş
        self.lc.risk_tick()


# ---------------------------------------------------------------------------
# A — tick_grid_equal: Decimal + gerçek tickSize (saf fonksiyon)
# ---------------------------------------------------------------------------
class TestTickGridEqual(unittest.TestCase):

    def test_a1_aster_anchor_not_equal(self):
        """ASTER çapası: 0.46 ↔ 0.4602, tick 0.0001 → FARKLI grid noktası
        (4600 ≠ 4602). Keyfî toleransla eşit KABUL EDİLMEZ."""
        r = tick_grid_equal("0.4602", "0.46", "0.0001")
        self.assertTrue(r["ok"])
        self.assertFalse(r["equal"])
        self.assertEqual(r["grid_index_a"], "4602")
        self.assertEqual(r["grid_index_b"], "4600")

    def test_a2_same_grid_point_equal(self):
        """Aynı grid noktasının farklı yazımları eşittir (0.46 ↔ 0.4600)."""
        r = tick_grid_equal("0.4600", "0.46", "0.0001")
        self.assertTrue(r["ok"])
        self.assertTrue(r["equal"])

    def test_a3_binance_tick_string_format(self):
        """Gerçek Binance tickSize biçimi ("0.0001000" — sondaki sıfırlar)
        Decimal ile doğru ayrıştırılır."""
        r = tick_grid_equal(0.4602, 0.46, "0.0001000")
        self.assertTrue(r["ok"])
        self.assertFalse(r["equal"])

    def test_a4_missing_or_invalid_tick_fail_closed(self):
        """tick yok/0/negatif → karşılaştırma KANITLANAMAZ (ok=False) —
        çağıran fail-closed davranır, eşitlik yazılamaz."""
        for bad_tick in (None, 0, "0", "-0.0001", "", "abc"):
            r = tick_grid_equal(0.46, 0.46, bad_tick)
            self.assertFalse(r["ok"], repr(bad_tick))
            self.assertFalse(r["equal"], repr(bad_tick))

    def test_a5_non_numeric_price_fail_closed(self):
        """Fiyat None/boş/NaN → ok=False (kanıt yok)."""
        for bad in (None, "", "abc", float("nan")):
            r = tick_grid_equal(bad, "0.46", "0.0001")
            self.assertFalse(r["ok"], repr(bad))


# ---------------------------------------------------------------------------
# B+D — ASTER senaryosu: donuk params + NEW satır → uyuşmazlık görünür,
# sözleşme tutuyor → kayıt borsa gerçeğine tazelenir → ölü kilit AÇILIR
# ---------------------------------------------------------------------------
class TestTriggerMismatchResync(P1Base):

    def test_b1_aster_stale_db_price_detected_then_resynced(self):
        """REGRESYON (kabul 1): eski DB fiyatı (95.04) ile borsanın kabul
        ettiği fiyat (95.05) farkı yakalanır — ama sessiz ölüm DEĞİL:
        uyuşmazlık olayı + sözleşme sınaması + kaydın tazelenmesi."""
        rec = open_one(self.lc, SYM, 1)
        self.assertEqual(rec["pos_id"], 1)
        self.assertEqual(float(self.ex.algos[CID]["triggerPrice"]), 95.05)
        self._corrupt_trigger_record(95.04)     # farklı grid noktası
        self._tick()
        # ölü kilit AÇILDI: pozisyon doğrulandı
        self.assertEqual(self.lc._live_pos_row(1)["protection_status"],
                         P_VERIFIED)
        # uyuşmazlık GÖRÜNÜR + yapılandırılmış (db/exchange trigger + grid)
        mm = self._events("PROTECTION_TRIGGER_MISMATCH")
        self.assertGreaterEqual(len(mm), 1)
        d = json.loads(mm[-1])
        self.assertEqual(d["db_trigger"], 95.04)
        self.assertEqual(float(d["exchange_trigger"]), 95.05)
        self.assertEqual(d["cid"], CID)
        # kayıt borsanın kabul ettiği fiyatla TAZELLENDİ
        rs = self._events("PROTECTION_TRIGGER_RESYNC")
        self.assertGreaterEqual(len(rs), 1)
        dr = json.loads(rs[-1])
        self.assertEqual(dr["old_trigger"], 95.04)
        self.assertEqual(float(dr["new_trigger"]), 95.05)
        o, want = self._params()
        self.assertEqual(float(want["triggerPrice"]), 95.05)
        self.assertEqual(want["triggerPriceSource"], "exchange_resync")
        self.assertEqual(o["status"], "NEW")
        # F-c latch kendiliğinden GEVŞEMEDİ — tüm pozisyonlar doğrulandığı
        # için topluluk kararıyla temizlendi (tek pozisyon → 0)
        self.assertEqual(
            self.lc._get_state("protection_unverifiable"), "0")

    def test_b2_mismatch_contract_violated_fails_closed(self):
        """GERÇEK fiyat uyuşmazlığı + sözleşme İHLALİ (bütçe aşıldı) →
        resync YOK: P_FAILED + STOP_CONTRACT_MISMATCH + risk çıkışı
        (fail-closed korunur)."""
        open_one(self.lc, SYM, 1)
        o, want = self._params()
        want["triggerPrice"] = 95.04        # donuk kayıt
        # borsa 95.05 stop'u bu küçük bütçeyi AŞIYOR
        want["stopBudget"] = 0.01
        self.lc._db_execute(
            "UPDATE live_orders SET params=?, status='NEW' WHERE client_id=?",
            (json.dumps(want), CID))
        self.lc.db.commit()
        self.lc._update_live_pos(1, protection_status=P_PENDING)
        self._tick()
        lp = self.lc._live_pos_row(1)
        self.assertNotEqual(lp["protection_status"], P_VERIFIED)
        self.assertIsNotNone(lp["exit_client_id"])
        self.assertEqual(lp["exit_reason"], "STOP_CONTRACT_MISMATCH")
        self.assertGreaterEqual(
            len(self._events("STOP_CONTRACT_MISMATCH")), 1)
        self.assertGreaterEqual(
            len(self._events("PROTECTION_TRIGGER_MISMATCH")), 1)
        # resync OLMAZ
        self.assertEqual(len(self._events("PROTECTION_TRIGGER_RESYNC")), 0)

    def test_b3_mismatch_without_context_fails_closed(self):
        """Uyuşmazlık + 5.4-öncesi kayıt (sözleşme bağlamı YOK) → sözleşme
        KANITLANAMAZ → tazeleme YOK, doğrulama başarısız (belirsizlikte
        fail-closed), kilit KALIR."""
        open_one(self.lc, SYM, 1)
        o, want = self._params()
        want["triggerPrice"] = 95.04        # donuk kayıt
        for k in ("contractQty", "stopBudget", "entryComm", "estExitComm",
                  "tickSize"):
            want.pop(k, None)                # bağlamı SİL (eski kayıt)
        self.lc._db_execute(
            "UPDATE live_orders SET params=?, status='NEW' WHERE client_id=?",
            (json.dumps(want), CID))
        self.lc.db.commit()
        self.lc._update_live_pos(1, protection_status=P_PENDING)
        self._tick()
        self.assertNotEqual(
            self.lc._live_pos_row(1)["protection_status"], P_VERIFIED)
        self.assertEqual(len(self._events("PROTECTION_TRIGGER_RESYNC")), 0)
        fails = self._events("PROTECTION_VERIFY_FAILED")
        self.assertGreaterEqual(len(fails), 1)
        self.assertIn("trigger_mismatch_no_context", fails[-1])
        self.assertEqual(
            self.lc._get_state("protection_unverifiable"), "1")


# ---------------------------------------------------------------------------
# C — yeniden yerleşim DB kaydını günceller (borsanın kabul ettiği değerle)
# ---------------------------------------------------------------------------
class TestReplacedProtectionUpdatesRecord(P1Base):

    def test_c1_replacement_writes_exchange_accepted_price_and_algo_id(self):
        """REGRESYON (kabul 2): koruma kaybolur + funding değişir → yeniden
        yerleşim FARKLI trigger üretir; DB kaydı borsanın KABUL ETTİĞİ
        fiyat/algo kimliğiyle GÜNCELLENİR (eski kodda params donuk kalırdı
        → doğrulama sonsuza dek RED)."""
        rec = open_one(self.lc, SYM, 1)
        self.assertEqual(rec["pos_id"], 1)
        old_trig = float(self.ex.algos[CID]["triggerPrice"])
        self.assertAlmostEqual(old_trig, 95.05, places=6)
        o0, want0 = self._params()
        old_algo_id = o0["exchange_id"]
        # borsada kayıp (GTE_GTC tarzı)
        del self.ex.algos[CID]
        # funding ALINDI (+2 USDT) → usable büyür → yeni stop DAHA UZAK
        self.lc.rm.note_funding(1, self.clock(), 2.0)
        self._tick()
        # yeniden yerleşti + doğrulandı
        self.assertIn(CID, self.ex.algos)
        self.assertEqual(self.lc._live_pos_row(1)["protection_status"],
                         P_VERIFIED)
        new_trig = float(self.ex.algos[CID]["triggerPrice"])
        self.assertNotEqual(new_trig, old_trig)   # 95.05 → ~93.03
        self.assertAlmostEqual(new_trig, 93.03, places=6)
        # DB kaydı YENİ sözleşmeyi taşır (eski değer DONMADI)
        o, want = self._params()
        self.assertEqual(float(want["triggerPrice"]), new_trig)
        self.assertEqual(want["triggerPriceSource"], "exchange_echo")
        self.assertEqual(want["fundingAtPlace"], 2.0)
        # algo kimliği de güncellendi (atomik tek yazım — alanlar aynı satırda)
        self.assertEqual(o["exchange_id"],
                         str(self.ex.algos[CID]["algoId"]))
        self.assertEqual(want["exchangeAlgoId"],
                         str(self.ex.algos[CID]["algoId"]))
        self.assertNotEqual(o["exchange_id"], old_algo_id)
        self.assertEqual(o["status"], "NEW")
        # mükerrer stop YOK: toplam 2 algo POST (ilk + yeniden yerleşim)
        self.assertEqual(len(self._algo_posts()), 2)


# ---------------------------------------------------------------------------
# D — algoStatus=NEW retry kapsamında; terminal durumlar DIŞIDA
# ---------------------------------------------------------------------------
class TestNewStatusRetrySet(P1Base):

    def test_d1_new_status_verified_not_deadlocked(self):
        """REGRESYON (kabul 3): PENDING + emir satırı NEW → doğrulama
        ÇALIŞARAK çözer (eski kodda NEW küme dışı → ölü kilit, hiçbir
        olay yoktu)."""
        open_one(self.lc, SYM, 1)
        # emir satırı zaten NEW (borsa algoStatus yanıtı); PENDING'e çek
        self.lc._update_live_pos(1, protection_status=P_PENDING)
        self._tick()
        self.assertEqual(self.lc._live_pos_row(1)["protection_status"],
                         P_VERIFIED)
        self.assertGreaterEqual(
            len(self._events("PROTECTION_VERIFIED")), 1)

    def test_d2_new_status_absent_algo_replaced(self):
        """NEW + borsada emri YOK (yeniden yerleşim sonra GTE_GTC ile
        söndü) → sorguyla kanıtlanan yokluk → yeniden yerleşir (eskiden
        ölü kilit)."""
        open_one(self.lc, SYM, 1)
        del self.ex.algos[CID]
        self.lc._update_live_pos(1, protection_status=P_PENDING)
        self._tick()
        self.assertEqual(self.lc._live_pos_row(1)["protection_status"],
                         P_VERIFIED)
        self.assertIn(CID, self.ex.algos)
        self.assertGreaterEqual(len(self._events("PROTECTION_RETRY")), 1)
        self.assertEqual(len(self._algo_posts()), 2)

    def test_d3_terminal_order_status_not_retried(self):
        """(kabul 4) terminal emir satırı durumları yeniden denenmez:
        CANCELED satırı → doğrulama/yerleşim ÇAĞRILMAZ."""
        open_one(self.lc, SYM, 1)
        for terminal in ("CANCELED", "TRIGGERED", "FILLED", "EXPIRED"):
            self.lc._db_execute(
                "UPDATE live_orders SET status=? WHERE client_id=?",
                (terminal, CID))
            self.lc.db.commit()
            self.lc._update_live_pos(1, protection_status=P_PENDING)
            self._tick()
            self.assertEqual(len(self._algo_posts()), 1,
                             f"{terminal}: yeniden yerleşim YOK")
            self.assertNotEqual(
                self.lc._live_pos_row(1)["protection_status"], P_VERIFIED,
                f"{terminal}: doğrulanmış SAYILMAZ")
            self.assertEqual(len(self._events("PROTECTION_RETRY")), 0)
            self.assertEqual(
                self.lc._get_state("protection_unverifiable"), "1")
            # sonraki terminal durum için kadansı sıfırla
            self.lc._set_state("last_protection_check", 0)


# ---------------------------------------------------------------------------
# E — mükerrer stop koruması: önce imzalı GET
# ---------------------------------------------------------------------------
class TestNoDuplicateProtection(P1Base):

    def test_e1_live_algo_found_by_get_no_second_post(self):
        """(kabul 5) open listesi bayat/boş dönerken (sayfalama hatası
        tarzı) pozisyon kayıp sayılır → yerleşim ÖNCE imzalı GET ile
        mevcut algo'yu bulur → YENİ stop ÜRETİLMEZ."""
        open_one(self.lc, SYM, 1)
        posts_before = len(self._algo_posts())
        self.assertEqual(posts_before, 1)
        orig_open = self.ex.open_algo_orders

        def stale_listing(symbol=None):
            return []                        # bayat/eksik sayfa

        self.ex.open_algo_orders = stale_listing
        try:
            self._tick()
        finally:
            self.ex.open_algo_orders = orig_open
        # mükerrer POST YOK — mevcut emir kullanıldı
        self.assertEqual(len(self._algo_posts()), posts_before)
        self.assertEqual(len([a for a in self.ex.algos.values()]), 1)
        self.assertGreaterEqual(
            len(self._events("PROTECTION_PLACE_SKIPPED_EXISTING")), 1)
        # mevcut emir sorgu-kanıtıyla doğrulandı
        self.assertEqual(self.lc._live_pos_row(1)["protection_status"],
                         P_VERIFIED)
        # borsadaki stop DEĞİŞMEDİ
        self.assertEqual(float(self.ex.algos[CID]["triggerPrice"]), 95.05)


# ---------------------------------------------------------------------------
# F — fail-closed: kilit korunur (API hatası / eksik alan / gerçek uyuşmazlık)
# ---------------------------------------------------------------------------
class TestLatchPreserved(P1Base):

    def test_f1_api_error_keeps_latch(self):
        """(kabul 6) Binance API hatası → latch 1 kalır (kendiliğinden
        gevşemez)."""
        open_one(self.lc, SYM, 1)
        self.ex.api_error = (-2015, "Invalid API-key, IP, or permissions.")
        self._tick()
        self.assertEqual(
            self.lc._get_state("protection_unverifiable"), "1")

    def test_f2_missing_field_keeps_latch_and_fails_visible(self):
        """(kabul 6) eksik alan (workingType) → doğrulama başarısız +
        GÖRÜNÜR yapılandırılmış olay + kilit 1."""
        open_one(self.lc, SYM, 1)
        self.ex.algos[CID]["workingType"] = None
        self.lc._update_live_pos(1, protection_status=P_PENDING)
        self._tick()
        self.assertNotEqual(
            self.lc._live_pos_row(1)["protection_status"], P_VERIFIED)
        self.assertEqual(
            self.lc._get_state("protection_unverifiable"), "1")
        fails = self._events("PROTECTION_VERIFY_FAILED")
        self.assertGreaterEqual(len(fails), 1)
        self.assertIn("field_mismatch:workingType", fails[-1])

    def test_f3_genuine_price_mismatch_with_violation_keeps_latch(self):
        """(kabul 6) gerçek fiyat uyuşmazlığı (sözleşme ihlali) → kilit 1
        (b2 senaryosunun kilit kanıtı)."""
        open_one(self.lc, SYM, 1)
        o, want = self._params()
        want["triggerPrice"] = 95.04
        want["stopBudget"] = 0.01
        self.lc._db_execute(
            "UPDATE live_orders SET params=?, status='NEW' WHERE client_id=?",
            (json.dumps(want), CID))
        self.lc.db.commit()
        self.lc._update_live_pos(1, protection_status=P_PENDING)
        self._tick()
        self.assertEqual(
            self.lc._get_state("protection_unverifiable"), "1")


# ---------------------------------------------------------------------------
# G — başarı/başarısızlık olayları AYRI ve izlenebilir
# ---------------------------------------------------------------------------
class TestVerificationEventsDistinct(P1Base):

    def test_g1_success_and_failure_events_separate_and_traceable(self):
        """(kabul 7) PROTECTION_VERIFIED (başarı) ile PROTECTION_VERIFY_
        FAILED (başarısızlık) AYRI türler; her ikisi pos/cid taşır ve
        aynı senaryo zincirinde ayrıştırılabilir."""
        open_one(self.lc, SYM, 1)
        # başarı olayı
        ok_events = self._events("PROTECTION_VERIFIED")
        self.assertGreaterEqual(len(ok_events), 1)
        self.assertIn("pos 1", ok_events[-1])
        self.assertIn(CID, ok_events[-1])
        # başarısızlık olayı: alan bozulur + yeniden doğrulanır
        self.ex.algos[CID]["workingType"] = "CONTRACT_PRICE"
        self.lc._update_live_pos(1, protection_status=P_PENDING)
        self._tick()
        fail_events = self._events("PROTECTION_VERIFY_FAILED")
        self.assertGreaterEqual(len(fail_events), 1)
        d = json.loads(fail_events[-1])
        self.assertEqual(d["pos_id"], 1)
        self.assertEqual(d["cid"], CID)
        self.assertIn("field_mismatch", d["reason"])
        # türler AYRI — başarısızlık başarı olayı ÜRETMEZ
        self.assertIn("PROTECTION_VERIFIED",
                      [r[0] for r in self.lc.rm.db.execute(
                          "SELECT DISTINCT kind FROM risk_events")])
        n_ok = len(self._events("PROTECTION_VERIFIED"))
        self.ex.algos[CID]["workingType"] = "MARK_PRICE"
        self.lc._set_state("last_protection_check", 0)
        self._tick()
        self.assertGreater(len(self._events("PROTECTION_VERIFIED")), n_ok)
        self.assertEqual(self.lc._live_pos_row(1)["protection_status"],
                         P_VERIFIED)


if __name__ == "__main__":
    unittest.main()
