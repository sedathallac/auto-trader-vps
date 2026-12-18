"""CANARY P0 2026-12-18 — -2013 NO_SUCH_ORDER + cid'siz PENDING ÖLÜ KİLİDİ.

Kök neden (VPS kanıtı, SOONUSDT pos13, 12-17 18:50Z):
  1. _place_protection guard'ı query_algo_order ile mevcut korumayı
     sorgular; Binance SORGU uçları emir yokken -2013 NO_SUCH_ORDER
     ("Order does not exist") döndürür. is_unknown_order() yalnız -2011
     (cancel/amend reddi) tanıdığından -2013 "bilinmeyen API hatası"
     sınıfına düştü → P_PENDING yazıldı ama cid YAZILMADI (cid yalnız
     POST başarısında yazılır) → PROTECTION_PLACE_GUARD_ERROR.
  2. cid'siz PENDING için kurtarma yolu YOKTU: _recover_lost_protection
     cid ister, _verify_protections_one'in PENDING dalı da cid'siz
     atlanıyordu → pozisyon ömür boyu doğrulanamaz → F-c global latch
     protection_unverifiable=1 → 12-17 18:50Z'den beri TÜM girişler bloklu.

Düzeltme bileşenleri ve bu dosyadaki kanıtları:
  S1. is_unknown_order: -2011 VE -2013 "emir borsada yok" kümesi;
      -2015 (kimlik) / -1003 (rate) / -2021 kümenin DIŞINDA.
  S2. pos13 durumunun (PENDING + cid=NULL + emir kaydı yok) birebir
      enjeksiyonu → doğrulama turu yeniden yerleştirir (imzalı GET
      korumasıyla — mükerrer stop YOK), PROTECTION_RETRY_NO_CID görünür
      olayı yazar, cid yazılır; SONRAKİ tur normal akışla doğrular ve
      global latch TEMİZLENİR. Eski kodda bu test FAIL ederdi (dal yok).
  S2b. Aynı durum CANLI YOLDAN da üretilir (open sırasında guard -2015)
      ve aynı kurtarma yolu açılır — uçtan uca kanıt.
  S3. Guard -2013 artık yerleşimi ENGELLEMEZ (existing=None → POST).
  S4. Kalıcı guard hatasında fail-closed korunur: körlemesine POST YOK,
      istisna YOK, pozisyon PENDING kalır, latch 1 kalır, olay görünür.

Tüm testler FakeExchange + izole TemporaryDirectory DB (AĞ ÇAĞRISI YOK,
gerçek emir YOK). FakeExchange sorgu uçları bu düzeltmeyle üretim
gerçeğine hizalandı: query_order/query_algo_order not-found → -2013;
cancel_order/cancel_algo_order → -2011 (bkz. blok28_1_fake.py).
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_exchange import BinanceApiError          # noqa: E402
from canary_live import P_PENDING, P_VERIFIED        # noqa: E402
from tests.blok28_1_fake import (FakeClock, FakeExchange,  # noqa: E402
                                 make_canary, open_one, prime)

SYM = "ETHUSDT"          # tick 0.01, mark 100 (fixture matematiği)
CID = "C281P1"


class P0Base(unittest.TestCase):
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

    def _lp(self):
        return self.lc._live_pos_row(1)

    def _latch(self):
        return int(self.lc._get_state("protection_unverifiable") or 0)

    def _tick(self):
        self.clock.advance(60_000)          # 30s koruma kadansını aş
        return self.lc.risk_tick()

    def _inject_pos13_state(self):
        """pos13 birebir durumu: PENDING + cid=NULL + emir kaydı yok +
        borsada algo yok (guard hatası POST'tan ÖNCE düştü)."""
        del self.ex.algos[CID]                       # borsada algo yok
        self.lc._db_execute("DELETE FROM live_orders WHERE client_id=?",
                            (CID,))
        self.lc._db_commit()
        self.lc._update_live_pos(1, protection_client_id=None,
                                 protection_status=P_PENDING)

    def _patch_guard_error(self, code, msg):
        """Guard sorgusunu kalıcı API hatasına zorla (pos13 üretim
        koşulunun taklidi: bilinmeyen sınıf hatası)."""
        orig = self.ex.query_algo_order

        def raise_err(*a, **k):
            raise BinanceApiError(code, msg)
        self.ex.query_algo_order = raise_err
        return orig

    def _restore_guard(self, orig):
        self.ex.query_algo_order = orig


# ---------------------------------------------------------------------------
# S1 — hata kodu eşlemesi (saf)
# ---------------------------------------------------------------------------
class TestS1CodeMapping(unittest.TestCase):

    def test_s1_unknown_order_set(self):
        """-2011 (cancel reddi) VE -2013 (sorgu: NO_SUCH_ORDER) ikisi de
        'emir borsada yok' kümesinde."""
        self.assertTrue(BinanceApiError(-2011, "Unknown order sent.")
                        .is_unknown_order())
        self.assertTrue(BinanceApiError(-2013, "Order does not exist.")
                        .is_unknown_order())

    def test_s1_other_codes_not_unknown_order(self):
        """-2015 (kimlik/IP/izin — GEÇİCİ DEĞİL), -1003 (rate), -2021
        (immediately trigger) kümenin DIŞINDA kalır."""
        for code in (-2015, -1003, -2021):
            self.assertFalse(
                BinanceApiError(code, "x").is_unknown_order(),
                f"code {code} unknown-order OLMAMALI")


# ---------------------------------------------------------------------------
# S2 — pos13 ölü kilidi: cid'siz PENDING kurtarma yolu
# ---------------------------------------------------------------------------
class TestS2SoonDeadlockRecovery(P0Base):

    def test_s2a_pos13_state_retries_then_verifies(self):
        """REGRESYON (kabul): PENDING + cid=NULL pozisyon artık sessizce
        ATLANMAZ — yeniden yerleşim denenir, olay görünür, cid yazılır;
        SONRAKİ tur doğrular ve global latch TEMİZLENİR. Eski kodda bu
        test FAIL ederdi (dal yok → pos ömür boyu PENDING)."""
        rec = open_one(self.lc, SYM, 1)
        self.assertEqual(rec["pos_id"], 1)
        self._inject_pos13_state()
        lp = self._lp()
        self.assertEqual(lp["protection_status"], P_PENDING)
        self.assertIsNone(lp["protection_client_id"])
        self.assertEqual(self._latch(), 0)

        # 1. tur: yeniden yerleşim — POST sonrası satır-içi doğrulama
        # durumu doğrudan P_VERIFIED yapabilir (yerleşim yolunun normal
        # sözleşmesi); ama BU TUR doğrulanmış SAYILMAZ (dal fail-closed
        # False döner → latch bu turda 1 kalır)
        self._tick()
        lp = self._lp()
        self.assertEqual(lp["protection_client_id"], CID,
                         "cid yazılmalı — yoksa kurtarma yolu yine ölü")
        self.assertTrue(self._algo_posts(),
                        "koruma yeniden POST edilmeli")
        self.assertTrue(self._events("PROTECTION_RETRY_NO_CID"),
                        "cid'siz retry görünür olayla kayda geçmeli")
        self.assertEqual(self._latch(), 1,
                         "bu tur fail-closed: latch temizlenmez")

        # 2. tur: normal akış — cid üzerinden doğrula, latch TEMİZLE
        self._tick()
        lp = self._lp()
        self.assertEqual(lp["protection_status"], P_VERIFIED)
        self.assertEqual(self._latch(), 0,
                         "tüm pozisyonlar doğrulandı → latch açılır")
        self.assertIn(CID, self.ex.algos,
                      "borsada yaşayan koruma emri var (mükerrer yok)")

    def test_s2b_state_reachable_from_live_path_then_recovers(self):
        """Uçtan uca: open sırasında guard kalıcı hatayla düşer (pos13'in
        üretimde oluştuğu yol) → PENDING + cid'siz; hata geçince doğrulama
        turu AYNI kurtarma yoluyla iyileşir."""
        orig = self._patch_guard_error(
            -2015, "Invalid API-key, IP, or permissions for action.")
        try:
            open_one(self.lc, SYM, 1)
        finally:
            self._restore_guard(orig)
        lp = self._lp()
        self.assertEqual(lp["protection_status"], P_PENDING)
        self.assertIsNone(lp["protection_client_id"],
                          "guard hatasında cid YAZILMAZ (pos13 koşulu)")
        self.assertFalse(self._algo_posts(),
                         "guard hatasında körlemesine POST yok")
        self.assertTrue(self._events("PROTECTION_PLACE_GUARD_ERROR"))

        # hata geçti → doğrulama turu yeniden yerleştirir
        self._tick()
        lp = self._lp()
        self.assertEqual(lp["protection_client_id"], CID)
        self.assertTrue(self._algo_posts())
        self.assertTrue(self._events("PROTECTION_RETRY_NO_CID"))

        # sonraki tur: doğrula + latch temizle
        self._tick()
        self.assertEqual(self._lp()["protection_status"], P_VERIFIED)
        self.assertEqual(self._latch(), 0)

    def test_s2c_retry_does_not_duplicate_live_algo(self):
        """İmzalı GET koruması korunur: borsada YAŞAYAN algo varken
        cid'siz PENDING retry'ı mükerrer stop ÜRETMEZ (guard emri bulur,
        POST edilmez, kayıt tazelenir).

        P1-1 REGRESYON (bağımsız inceleme 2026-12-18): 'algo canlı +
        live_positions.cid=NULL' durumunda skip-existing yolu cid
        YAZMADIĞINDAN sonraki turlar PENDING↔VERIFIED sonsuz salınımı
        üretiyordu (latch hiç açılmaz). Artık cid yazılır + params
        yerleşim bağlamından yeniden inşa edilir (no_recorded_trigger
        kalıcı-PENDING varyantı da kapanır) → tam iyileşme."""
        open_one(self.lc, SYM, 1)
        # pos13 durumu ÜRET ama borsadaki algo DURUYOR (silme):
        # cid kaydı silinmiş olsa bile guard imzalı GET ile bulmalı.
        self.lc._db_execute("DELETE FROM live_orders WHERE client_id=?",
                            (CID,))
        self.lc._db_commit()
        self.lc._update_live_pos(1, protection_client_id=None,
                                 protection_status=P_PENDING)
        n_posts_before = len(self._algo_posts())
        self._tick()
        self.assertEqual(len(self._algo_posts()), n_posts_before,
                         "yaşayan algo varken yeni POST üretilmez")
        self.assertIn(CID, self.ex.algos)
        # bulunan emrin kaydı tazelenir ve doğrulama devralır
        o = self.lc._order_row(CID)
        self.assertIsNotNone(o)
        self.assertEqual(o["status"], "NEW")
        # P1-1: cid YAZILDI mı? (yazılmazsa sonsuz salınım)
        self.assertEqual(self._lp()["protection_client_id"], CID)
        # P1-1: ikinci tur — salınım YOK, doğrulama KALICI, latch AÇILIR
        self._tick()
        lp = self._lp()
        self.assertEqual(lp["protection_client_id"], CID)
        self.assertEqual(lp["protection_status"], P_VERIFIED)
        self.assertEqual(self._latch(), 0)
        # üçüncü tur: kararlı durum (yeniden yerleşim/olay tekrarı yok)
        ev_before = len(self._events("PROTECTION_RETRY_NO_CID"))
        self._tick()
        self.assertEqual(lp["protection_status"], P_VERIFIED)
        self.assertEqual(self._latch(), 0)
        self.assertEqual(len(self._events("PROTECTION_RETRY_NO_CID")),
                         ev_before,
                         "doğrulanmış pozisyon için retry olayı üretilmez")


# ---------------------------------------------------------------------------
# S3 — guard -2013: yerleşim ENGELLENMEZ
# ---------------------------------------------------------------------------
class TestS3GuardNoSuchOrderProceeds(P0Base):

    def test_s3_minus2013_in_guard_proceeds_to_post(self):
        """Guard sorgusunda -2013 (borsada emir YOK) → yerleşim sürer:
        guard hatası olayı YOK, koruma POST edilir, pozisyon korunur.
        (Eski eşlemede bu, pos13'ü üreten P_PENDING düşüşüydü.)"""
        calls = []

        orig = self.ex.query_algo_order

        def raise_2013(*a, **k):
            calls.append(1)
            raise BinanceApiError(-2013, "Order does not exist.")
        self.ex.query_algo_order = raise_2013
        try:
            open_one(self.lc, SYM, 1)
        finally:
            self.ex.query_algo_order = orig
        self.assertTrue(calls, "guard sorgusu gerçekleşmeli")
        self.assertFalse(self._events("PROTECTION_PLACE_GUARD_ERROR"),
                         "-2013 guard hatası DEĞİL — emir borsada yok")
        lp = self._lp()
        self.assertEqual(lp["protection_client_id"], CID)
        self.assertIn(CID, self.ex.algos)
        self.assertEqual(lp["protection_status"], P_VERIFIED)


# ---------------------------------------------------------------------------
# S4 — kalıcı guard hatası: fail-closed korunur
# ---------------------------------------------------------------------------
class TestS4PersistentGuardErrorFailClosed(P0Base):

    def test_s4_no_blind_post_no_raise_latch_holds(self):
        """Guard hatası KALICIYKEN: her tur retry DENENİR ama POST
        üretilmez, istisna yükselmez, pozisyon PENDING kalır, latch 1
        kalır — körlemesine emir ve sessiz ölüm YOK."""
        orig = self._patch_guard_error(
            -2015, "Invalid API-key, IP, or permissions for action.")
        try:
            open_one(self.lc, SYM, 1)
            self.assertIsNone(self._lp()["protection_client_id"])
            for _ in range(3):
                cyc = self._tick()          # PATLAMAMALI
                self.assertIsInstance(cyc, dict)
            lp = self._lp()
            self.assertEqual(lp["protection_status"], P_PENDING)
            self.assertIsNone(lp["protection_client_id"])
            self.assertFalse(self._algo_posts(),
                             "kalıcı guard hatasında körlemesine POST yok")
            self.assertEqual(self._latch(), 1)
            self.assertTrue(self._events("PROTECTION_RETRY_NO_CID"),
                            "retry denemeleri görünür olayla kayıtlı")
        finally:
            self._restore_guard(orig)
        # hata geçti → aynı makine kendini iyileştirir
        self._tick()
        self.assertEqual(self._lp()["protection_client_id"], CID)
        self._tick()
        self.assertEqual(self._lp()["protection_status"], P_VERIFIED)
        self.assertEqual(self._latch(), 0)


# ---------------------------------------------------------------------------
# S5 — -2013 "hiç yerleştirilmedi" demek DEĞİL: stop tetiklenmiş /
#      pozisyon başka yoldan kapanmış olabilir → yeniden yerleştirme YOK,
#      düzgün finalize (ters pozisyon AÇILMAZ)
# ---------------------------------------------------------------------------
class TestS5FlatPositionNoReplay(P0Base):
    """Operatör denetim noktası (a): -2013 yalnız 'emir borsada yok'
    demektir — emir TETİKLENMİŞ ve pozisyonu KAPATMIŞ olabilir. Bu
    durumda yeniden stop POST edilmez, körlemesine çıkış emri
    GÖNDERİLMEZ; pozisyon positionRisk kanıtıyla flat doğrulanır ve
    deftere CLOSED işlenir (initiate_risk_exit :4348 — amt≈0 →
    _resolve_unexpected_flat; _place_protection :3829 — amt≈0 →
    P_FAILED + PROTECTION_NO_POSITION)."""

    def test_s5_flat_position_finalizes_no_stop_no_reverse(self):
        open_one(self.lc, SYM, 1)
        self._inject_pos13_state()
        # pozisyon borsada BAŞKA YOLDAN kapandı (manuel kapatma ya da
        # elle konan stop tetiklendi) — kanıt: tam-miktar ters fill.
        # (KANITSIZ flat CLOSED YAZMAZ — fail-closed; matcher şartları:
        # tek orderId, positionSide=BOTH, buyer=False, qty==units.)
        pos = self.lc.rm._pos(1)
        qty = abs(pos["units"])
        self.clock.advance(30_000)     # kapanış fill'i girişten SONRA
        self.ex.trades.append({
            "time": self.clock(), "symbol": SYM, "side": "SELL",
            "price": "99.50", "qty": str(qty), "commission": "0.0099",
            "buyer": False, "orderId": 987001, "positionSide": "BOTH"})
        self.ex.set_position(SYM, 0.0)
        n_posts_before = len(self._algo_posts())   # open_one'ın ilki hariç

        self._tick()
        # yeniden stop POST EDİLMEDİ (pozisyon yok → yerleşilecek şey yok)
        self.assertEqual(len(self._algo_posts()), n_posts_before,
                         "flat pozisyon için stop POST edilmez")
        # pozisyon düzgün finalize edildi
        pos = self.lc.rm._pos(1)
        self.assertEqual(pos["status"], "CLOSED",
                         "flat kanıtlandı → deftere CLOSED yazılır")
        # TERS pozisyon açılmadı (çıkış reduce-only; flat'ta emir yok)
        self.assertEqual(
            float(self.ex.positions[SYM]["positionAmt"]), 0.0)
        # açık pozisyon kalmadı → sonraki tur latch'i temizler
        self._tick()
        self.assertEqual(self._latch(), 0)


# ---------------------------------------------------------------------------
# S6 — ELLE konan (bizim cid'imizi taşımayan) stop: benimsenmez, iptal
#      edilmez, kendi stop'umuz yerleşir; çift stop reverse riski TAŞIMAZ
# ---------------------------------------------------------------------------
class TestS6ForeignManualStop(P0Base):
    """Operatör denetim noktası (b): mükerrer-stop koruması 'sembolde
    herhangi bir algo var' ölçütüyle ÇALIŞMAZ — guard DETERMİNİSTİK
    cid (C281P{pos_id}) ile sorgular; doğrulama alan-birebir sözleşme
    ister (yön, STOP_MARKET, MARK_PRICE, closePosition=true, zarar
    tarafı, tick-grid trigger eşitliği — _verify_protection_order_
    detailed :4117-4131). Yabancı (elle konmuş) stop NE benimsenir NE
    iptal edilir; bot KENDİ stop'unu yerleştirir. İkisi de
    closePosition=true (reduce-only) olduğundan çakışma ters pozisyon
    AÇAMAZ. Bot'un elle konan stopu BENİMSEMESİ tek yol: API üzerinden
    clientAlgoId=C281P{pos_id} ile VE sözleşmeye uygun konması
    (S2c bu benimseme yolunu kanıtlar)."""

    FOREIGN = "MANUAL001"

    def test_s6_foreign_stop_not_adopted_not_cancelled(self):
        open_one(self.lc, SYM, 1)
        self._inject_pos13_state()
        # operatör panelinden/API'den kendi cid'iyle elle stop koydu
        # (giriş 100; bizim stop ~95.05 — yabancı 96.0 = DAHA SIKI)
        self.ex.new_algo_order(SYM, "SELL", "STOP_MARKET",
                               trigger_price=96.0,
                               close_position=True,
                               client_algo_id=self.FOREIGN)
        self.assertIn(self.FOREIGN, self.ex.algos)

        self._tick()
        # bot KENDİ deterministik cid'li stop'unu yerleştirdi
        lp = self._lp()
        self.assertEqual(lp["protection_client_id"], CID)
        self.assertIn(CID, self.ex.algos)
        self.assertTrue(any(e for e in self._events(
            "PROTECTION_RETRY_NO_CID")))
        # yabancı stop DOKUNULMADI: iptal edilmedi, benimsenmedi
        self.assertIn(self.FOREIGN, self.ex.algos)
        self.assertEqual(self.ex.algos[self.FOREIGN]["status"], "NEW")
        self.assertNotEqual(lp["protection_client_id"], self.FOREIGN)
        # doğrulama kendi cid'i üzerinden yapılır → latch açılır
        self._tick()
        self.assertEqual(self._lp()["protection_status"], P_VERIFIED)
        self.assertEqual(self._latch(), 0)
        # yabancı stop hâlâ duruyor (bot onu yönetmez — operatörün kararı)
        self.assertEqual(self.ex.algos[self.FOREIGN]["status"], "NEW")


# ---------------------------------------------------------------------------
# S7 — retry tükenme alarmı: kalıcı hatada sınırsız SESSİZ retry yok
# ---------------------------------------------------------------------------
class TestS7RetryExhaustionAlarm(P0Base):
    """İnceleme P2-2 / operatör şartı: yeniden deneme sayacı sınırlı
    görünür olmalı. Kalıcı guard hatasında retry DEVAM EDER (koruma
    eksikken bırakmak güvenli değil) ama her 20. ardışık başarısızlıkta
    PROTECTION_RETRY_EXHAUSTED alarmı yazılır; başarıda sayaç sıfırlanır."""

    def test_s7_exhaustion_alarm_every_20_attempts(self):
        orig = self._patch_guard_error(
            -2015, "Invalid API-key, IP, or permissions for action.")
        try:
            open_one(self.lc, SYM, 1)
            for _ in range(21):           # 21 ardışık başarısız tur
                self._tick()
            exhausted = self._events("PROTECTION_RETRY_EXHAUSTED")
            self.assertEqual(len(exhausted), 1,
                             "20. denemede TAM BİR alarm (sessiz değil, "
                             "sel de değil)")
            self.assertIn('"attempts": 20', exhausted[0])
            retries = self._events("PROTECTION_RETRY_NO_CID")
            self.assertEqual(len(retries), 21,
                             "her deneme görünür olayla kayıtlı")
        finally:
            self._restore_guard(orig)
        # başarıda sayaç sıfırlanır: iyileşme sonrası yeni tükenme YOK
        self._tick()
        self.assertEqual(self._lp()["protection_client_id"], CID)
        for _ in range(5):
            self._tick()
        self.assertEqual(len(self._events("PROTECTION_RETRY_EXHAUSTED")), 1)


if __name__ == "__main__":
    unittest.main()
