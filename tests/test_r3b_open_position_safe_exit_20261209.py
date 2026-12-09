"""R3B-P0 ONARIM TESTLERİ (2026-12-09) — koruma döngüsü arızasında AÇIK
POZİSYONLARIN GÜVENLİ ÇIKIŞI (S6b kapanışı).

Görev: fix/r3b-open-position-safe-exit-20261209 (a017e59 üzerinden). R3
onarımı yeni ENTRY'yi kilitlemişti ancak rm.enforce arızalandığında açık
pozisyonun onaylı -5 zarar limiti ihlali değerlendirilemiyor, SAFE_EXIT /
POSITION_LOSS_LIMIT üretilmiyor ve çıkış emri gönderilmiyordu (denetim
S6b). R3B: risk_tick, enforce başarısız olduğunda mevcut onaylı politikanın
parçalarını (open_positions + position_net_loss + MAX_POSITION_NET_LOSS +
initiate_risk_exit) bağımsız değerlendirmede yeniden kullanır.

HER senaryo FakeExchange ÜZERİNDEKİ GERÇEK gönderim çağrısını denetler
(yalnız fonksiyon dönüş değeri KANIT SAYILMAZ): reduce_posts = new_order &&
reduce_only=True çağrıları; entry_posts = reduce_only OLMAYAN new_order.

Tüm senaryolar mock/fixture (FakeExchange, tempfile DB) — ağ YOK, canlı DB
YOK, gerçek emir YOK.
"""
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.blok28_1_fake import (make_canary, prime, open_one,  # noqa: E402
                                 loss_mark)
from tests.test_r3_protection_fail_closed_20261209 import (  # noqa: E402
    NOW, SYM, boom, entry_posts, reduce_posts, events, latch_value,
    try_direct_entry)
from canary_live import EntryNotAuthorized  # noqa: E402
from canary_exchange import BinanceApiError  # noqa: E402


def no_stop(lc, pos_id):
    """Borsa tarafı STOP korumasını kaldır (koruma kaybı senaryosu) — çıkış
    emrinin fallback değerlendirmesinden geldiğini izole etmek için."""
    lp = lc._live_pos_row(pos_id)
    cid = lp["protection_client_id"]
    del lc.exchange.algos[cid]
    return cid


def breach(lc, pos_id, loss=6.0):
    """Onaylı -5 limitini AŞAN (varsayılan -6) GÜNCEL mark fiyatı kur.
    position_net_loss = -(dir·units·(mark-entry)) + entry_comm → yön
    duyarlı (SHORT için mark entry'nin ÜZERİNDE olmalı)."""
    pos = lc.rm._pos(pos_id)
    if pos["direction"] > 0:
        px = loss_mark(lc, pos_id, loss)
    else:
        px = pos["entry_px"] + (loss - pos["entry_comm"]) / pos["units"]
    lc.exchange.set_mark(SYM, px)


def pll(lc):
    """POSITION_LOSS_LIMIT olay sayısı."""
    return len(events(lc, "POSITION_LOSS_LIMIT"))


def unverified(lc):
    """PROTECTION_EXIT_UNVERIFIED (veri güvenilmez) olay sayısı."""
    return len(events(lc, "PROTECTION_EXIT_UNVERIFIED"))


def open_breached_no_stop(case):
    """Ortak kurulum: açık LONG + stop'suz + limit aşımı. Dönen: pos_id."""
    open_one(case.lc, SYM, 1)
    pos_id = case.lc.rm.open_positions()[0]["pos_id"]
    no_stop(case.lc, pos_id)
    breach(case.lc, pos_id, 6.0)
    return pos_id


class R3BBase(unittest.TestCase):
    """Ortak kurulum: doğrulanmış koruma + sağlıklı başlangıç (prime)."""

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.lc = make_canary(self._td.name)
        self.ex = self.lc.exchange
        prime(self.lc)
        self.base = len(self.ex.post_calls)


# ---------------------------------------------------------------------------
# R3B-01..07: çekirdek matris (normal akış + arıza türleri)
# ---------------------------------------------------------------------------
class TestMatrixCore(R3BBase):

    def test_r3b_01_normal_no_breach_no_exit(self):
        """R3B-01: normal koruma, ihlal YOK → SAFE_EXIT yok, çıkış yok."""
        open_one(self.lc, SYM, 1)
        pos_id = self.lc.rm.open_positions()[0]["pos_id"]
        cyc = self.lc.risk_tick(self.lc._now())
        self.assertEqual(self.lc.rm._pos(pos_id)["status"], "OPEN")
        self.assertEqual(pll(self.lc), 0)
        self.assertEqual(len(reduce_posts(self.ex, self.base)), 0)
        self.assertNotIn("SAFE_EXIT", [a.get("action")
                                       for a in cyc["risk_actions"]])

    def test_r3b_02_healthy_breach_single_correct_exit(self):
        """R3B-02: normal koruma, limit AŞILIYOR → bir doğru SAFE_EXIT
        (mevcut enforce yolu — R3B öncesi davranış birebir korunur)."""
        pos_id = open_breached_no_stop(self)
        cyc = self.lc.risk_tick(self.lc._now())
        # MARKET çıkış FakeExchange'te anında dolar → işaretten sonra
        # finalize ÇALIŞIR; ara durum (SAFE_EXIT) ile terminal (CLOSED)
        # aynı tick içinde geçilebilir
        self.assertIn(self.lc.rm._pos(pos_id)["status"],
                      ("SAFE_EXIT", "CLOSED"))
        self.assertEqual(self.lc.rm._pos(pos_id)["status"], "CLOSED",
                         "çıkış doldu → pozisyon kapandı")
        self.assertEqual(pll(self.lc), 1)
        rp = reduce_posts(self.ex, self.base)
        self.assertEqual(len(rp), 1, "tekil çıkış emri")
        acts = [a.get("action") for a in cyc["risk_actions"]]
        self.assertIn("SAFE_EXIT", acts)
        self.assertNotIn("ENFORCE_ERROR", acts)

    def test_r3b_03_enforce_error_below_limit_no_exit(self):
        """R3B-03: enforce istisnası, zarar limitin ALTINDA → ENTRY yok,
        EXIT yok (aşım yoksa çıkış ÜRETİLMEZ)."""
        open_one(self.lc, SYM, 1)
        pos_id = self.lc.rm.open_positions()[0]["pos_id"]
        no_stop(self.lc, pos_id)
        breach(self.lc, pos_id, 2.0)                # -2 < -5: ihlal YOK
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        self.assertEqual(latch_value(self.lc), "1")
        self.assertTrue(try_direct_entry(self.lc))
        self.assertEqual(self.lc.rm._pos(pos_id)["status"], "OPEN")
        self.assertEqual(len(reduce_posts(self.ex, self.base)), 0)
        self.assertEqual(pll(self.lc), 0)
        self.assertEqual(unverified(self.lc), 0,
                         "veri güvenilir — uyarı olayı YOK")

    def test_r3b_04_enforce_error_breach_single_correct_exit(self):
        """R3B-04 (ÇEKİRDEK): enforce istisnası + limit AŞIMI + veri GÜVENİLİR
        → ENTRY yok, BİR doğru SAFE_EXIT (işaret + olay + tekil çıkış)."""
        pos_id = open_breached_no_stop(self)
        self.lc.rm.enforce = boom
        cyc = self.lc.risk_tick(NOW)
        # ENTRY yok (R3 kilidi korunur — fallback kilidi AÇMAZ)
        self.assertEqual(latch_value(self.lc), "1")
        self.assertTrue(try_direct_entry(self.lc))
        self.assertEqual(len(entry_posts(self.ex, self.base)), 1,
                         "yalnız hatadan önceki normal giriş")
        # SAFE_EXIT üretildi (bağımsız değerlendirme) — MARKET çıkış
        # FakeExchange'te anında dolar: işaret + dolum aynı tick'te
        self.assertIn(self.lc.rm._pos(pos_id)["status"],
                      ("SAFE_EXIT", "CLOSED"))
        self.assertEqual(pll(self.lc), 1)
        acts = cyc["risk_actions"]
        self.assertIn("ENFORCE_ERROR", [a.get("action") for a in acts])
        fb = [a for a in acts if a.get("source") == "fallback"]
        self.assertEqual(len(fb), 1, f"tek fallback eylemi: {acts}")
        self.assertEqual(fb[0].get("action"), "SAFE_EXIT")
        self.assertEqual(fb[0].get("pos_id"), pos_id)
        # tekil DOĞRU çıkış emri (gönderimin GERÇEK kaydı)
        rp = reduce_posts(self.ex, self.base)
        self.assertEqual(len(rp), 1, "tekil reduce-only çıkış")
        self.assertEqual(rp[0]["symbol"], SYM)
        self.assertEqual(rp[0]["side"], "SELL")     # LONG → SELL
        self.assertTrue(rp[0]["reduce_only"])
        self.assertAlmostEqual(float(rp[0]["quantity"]), 0.99, places=6)
        self.assertTrue(rp[0]["client_order_id"].startswith("C281X"))
        # emir doldu → pozisyon kapandı, exposure kalmadı
        self.assertEqual(self.ex.positions[SYM]["positionAmt"], 0.0)
        self.assertEqual(self.lc.rm._pos(pos_id)["status"], "CLOSED")

    def test_r3b_05_halt_flag_off_exit_still_works(self):
        """R3B-05: HALT bayrağı KAPALI + limit ihlali → ENTRY yok,
        SAFE_EXIT mevcut politikaya göre çalışır (bayrağa bağlı değil)."""
        open_breached_no_stop(self)
        self.lc._set_state("enforce_fail_halt_enabled", "0")
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        from canary_risk import STATUS_HALTED
        self.assertNotEqual(self.lc.rm.status, STATUS_HALTED)
        self.assertEqual(latch_value(self.lc), "1")
        self.assertTrue(try_direct_entry(self.lc))
        self.assertEqual(len(reduce_posts(self.ex, self.base)), 1)

    def test_r3b_06_halt_flag_on_halts_and_exit_still_works(self):
        """R3B-06: HALT bayrağı AÇIK → mevcut HALT politikası korunur;
        risk AZALTAN çıkış HALT'ta da çalışır (kural 9)."""
        pos_id = open_breached_no_stop(self)
        self.lc._set_state("enforce_fail_halt_enabled", "1")
        self.lc.rm.enforce = boom
        for _ in range(3):
            self.lc.risk_tick(NOW)
        from canary_risk import STATUS_HALTED
        self.assertEqual(self.lc.rm.status, STATUS_HALTED,
                         "mevcut HALT sayaç politikası değişmedi")
        self.assertTrue(try_direct_entry(self.lc))
        self.assertEqual(len(reduce_posts(self.ex, self.base)), 1,
                         "HALT risk-azaltan çıkışı ENGELLEMEZ")
        self.assertEqual(self.lc.rm._pos(pos_id)["status"], "CLOSED")

    def test_r3b_07_broken_result_variants(self):
        """R3B-07: enforce eksik/hatalı sonuç döndürüyor → ENTRY yok;
        veri uygunsa bağımsız zarar kontrolü ÇALIŞIR."""
        bad_results = [None, "junk", [{"action": 42}],
                       [{"action": "SAFE_EXIT"}]]      # pos_id'siz
        for i, bad in enumerate(bad_results):
            with self.subTest(variant=i, bad=repr(bad)[:40]):
                td = tempfile.TemporaryDirectory()
                self.addCleanup(td.cleanup)
                lc = make_canary(td.name)
                ex = lc.exchange
                prime(lc)
                open_one(lc, SYM, 1)
                pos_id = lc.rm.open_positions()[0]["pos_id"]
                no_stop(lc, pos_id)
                breach(lc, pos_id, 6.0)
                lc.rm.enforce = lambda now_ms=None, _b=bad: _b
                base = len(ex.post_calls)
                lc.risk_tick(NOW)
                self.assertEqual(latch_value(lc), "1")
                self.assertTrue(try_direct_entry(lc))
                self.assertIn(lc.rm._pos(pos_id)["status"],
                              ("SAFE_EXIT", "CLOSED"))
                self.assertEqual(
                    len([c for c in ex.post_calls[base:]
                         if c["method"] == "new_order"
                         and c.get("reduce_only")]), 1)


# ---------------------------------------------------------------------------
# R3B-08/09 + veri güvenilirliği (§5.C)
# ---------------------------------------------------------------------------
class TestDataReliability(R3BBase):

    def test_r3b_08_evaluation_read_error(self):
        """R3B-08: değerlendirme sırasında okuma hatası → ENTRY yok; uydurma
        EXIT yok; kalıcı kritik olay."""
        pos_id = open_breached_no_stop(self)

        def fail_loss(pos, now_ms):
            raise RuntimeError("db okuma hatası")
        self.lc.rm.position_net_loss = fail_loss
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        self.assertEqual(latch_value(self.lc), "1")
        self.assertTrue(try_direct_entry(self.lc))
        self.assertEqual(len(reduce_posts(self.ex, self.base)), 0,
                         "uydurma EXIT YOK")
        self.assertGreaterEqual(unverified(self.lc), 1,
                                "kritik durum kalıcı olarak kaydedilmeli")
        self.assertEqual(self.lc.rm._pos(pos_id)["status"], "OPEN")

    def test_r3b_09a_stale_mark(self):
        """R3B-09: fiyat STALE → ENTRY yok; uydurma EXIT yok; kritik olay."""
        open_one(self.lc, SYM, 1)
        pos_id = self.lc.rm.open_positions()[0]["pos_id"]
        no_stop(self.lc, pos_id)
        # ihlal fiyatı ama 120 sn BAYAT zaman damgası
        self.ex.set_mark(SYM, loss_mark(self.lc, pos_id, 6.0),
                         ts=NOW - 120_000)
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        self.assertEqual(latch_value(self.lc), "1")
        self.assertTrue(try_direct_entry(self.lc))
        self.assertEqual(len(reduce_posts(self.ex, self.base)), 0)
        self.assertGreaterEqual(unverified(self.lc), 1)
        self.assertEqual(self.lc.rm._pos(pos_id)["status"], "OPEN")

    def test_r3b_09b_nan_mark(self):
        """R3B-09: NaN zarar değeri → sonlu-olmayan sonuç veri
        GÜVENİLMEZLİĞİDİR: uydurma EXIT yok, kritik olay, ENTRY kilidi.
        (Not: NaN mark SQLite'a yazılamaz — üretimde mark yazımı NOT NULL
        ihlaliyle reddedilir; değerlendirici düzeyinde NaN savunması için
        position_net_loss doğrudan NaN döndürülüyor.)"""
        open_one(self.lc, SYM, 1)
        pos_id = self.lc.rm.open_positions()[0]["pos_id"]
        no_stop(self.lc, pos_id)

        def nan_loss(pos, now_ms):
            return float("nan")
        self.lc.rm.position_net_loss = nan_loss
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        self.assertEqual(latch_value(self.lc), "1")
        self.assertEqual(len(reduce_posts(self.ex, self.base)), 0)
        self.assertGreaterEqual(unverified(self.lc), 1)
        self.assertEqual(self.lc.rm._pos(pos_id)["status"], "OPEN")

    def test_r3b_12_partial_entry_real_remaining_only(self):
        """R3B-12: kısmi pozisyon dolumu → yalnız GERÇEK kalan miktar için
        güvenli EXIT (defter 0.99, borsa 0.5 → çıkış 0.5)."""
        open_one(self.lc, SYM, 1)
        pos_id = self.lc.rm.open_positions()[0]["pos_id"]
        no_stop(self.lc, pos_id)
        breach(self.lc, pos_id, 6.0)
        # borsada pozisyonun yalnız yarısı kalmış (kısmi dış kapanış)
        self.ex.set_position(SYM, 0.5, 100.0)
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        rp = reduce_posts(self.ex, self.base)
        self.assertEqual(len(rp), 1)
        self.assertAlmostEqual(float(rp[0]["quantity"]), 0.5, places=6,
                               msg="yalnız gerçek kalan miktar")
        self.assertEqual(self.ex.positions[SYM]["positionAmt"], 0.0,
                         "ters pozisyona çevirilmez")


# ---------------------------------------------------------------------------
# R3B-10/11/14/20: yön, miktar, partial fill, aşım reddi
# ---------------------------------------------------------------------------
class TestDirectionAndQuantity(R3BBase):

    def test_r3b_10_long_exit_side_and_qty(self):
        """R3B-10: LONG ihlal → doğru EXIT tarafı (SELL) ve miktarı."""
        pos_id = open_breached_no_stop(self)
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        rp = reduce_posts(self.ex, self.base)
        self.assertEqual(len(rp), 1)
        self.assertEqual(rp[0]["side"], "SELL")
        self.assertAlmostEqual(float(rp[0]["quantity"]), 0.99, places=6)
        self.assertEqual(self.lc.rm._pos(pos_id)["status"], "CLOSED")

    def test_r3b_11_short_exit_side_and_qty(self):
        """R3B-11: SHORT ihlal → doğru EXIT tarafı (BUY) ve miktarı."""
        open_one(self.lc, SYM, -1)
        pos = self.lc.rm.open_positions()[0]
        no_stop(self.lc, pos["pos_id"])
        breach(self.lc, pos["pos_id"], 6.0)
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        rp = reduce_posts(self.ex, self.base)
        self.assertEqual(len(rp), 1)
        self.assertEqual(rp[0]["side"], "BUY")      # SHORT → BUY
        self.assertAlmostEqual(float(rp[0]["quantity"]), 0.99, places=6)
        self.assertEqual(self.ex.positions[SYM]["positionAmt"], 0.0)
        self.assertEqual(self.lc.rm._pos(pos["pos_id"])["status"], "CLOSED")

    def test_r3b_14_exit_partial_fill_remainder(self):
        """R3B-14: EXIT partial fill → kalan miktar DOĞRU hesaplanıyor
        (0.4 dolar → kalan 0.59 için YENİ doğrulanmış intent). Partial
        çözümü aynı tick'in adım 6'sında (sorgu → kalan intent) ilerler;
        kanıt gönderim kayıtları + borsa defteridir."""
        pos_id = open_breached_no_stop(self)
        self.ex.partial_fill_qty["C281X1n1"] = 0.4
        self.lc.rm.enforce = boom
        # çıkış 0.99 gönderilir → 0.4 dolar; kalan 0.59 için yeni intent
        self.lc.risk_tick(NOW)
        rp = reduce_posts(self.ex, self.base)
        self.assertEqual(len(rp), 2, "kalan için ikinci (tekil) çıkış")
        self.assertAlmostEqual(float(rp[0]["quantity"]), 0.99, places=6)
        self.assertAlmostEqual(float(rp[1]["quantity"]), 0.59, places=6)
        self.assertNotEqual(rp[0]["client_order_id"], rp[1]["client_order_id"])
        # borsa defteri: ilk emir GERÇEKTEN 0.4 dolar (partial kanıtı)
        self.assertEqual(
            self.ex.orders[rp[0]["client_order_id"]]["executedQty"], "0.4")
        self.assertEqual(self.ex.positions[SYM]["positionAmt"], 0.0)
        self.assertEqual(self.lc.rm._pos(pos_id)["status"], "CLOSED")

    def test_r3b_20_oversized_exit_rejected(self):
        """R3B-20: açık pozisyonu AŞAN çıkış miktarı güvenle REDDEDİLİR
        (reduceOnly -2022: aşım/ters çevirme borsa tarafında yasak) ve
        sistem yolu asla aşan miktar ÜRETMEZ (gerçek borsa miktarı)."""
        pos_id = open_breached_no_stop(self)
        # pozisyon HÂLÂ AÇIKKEN doğrudan aşım denemesi: borsa reddeder
        with self.assertRaises(BinanceApiError) as cm:
            self.lc._submit_exchange_order(SYM, "SELL", "MARKET",
                                           quantity="5.0", reduce_only=True)
        self.assertEqual(cm.exception.code, -2022)
        # sistem yolu: gerçek borsa miktarı (0.99) — aşım ÜRETMEZ
        # (reddedilen aşım denemesi de post_calls'a düşer → baz kaydır)
        base = len(self.ex.post_calls)
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        rp = reduce_posts(self.ex, base)
        self.assertEqual(len(rp), 1)
        self.assertAlmostEqual(float(rp[0]["quantity"]), 0.99, places=6,
                               msg="gerçek borsa miktarı kadar — ASLA aşım")
        self.assertEqual(self.ex.positions[SYM]["positionAmt"], 0.0)
        self.assertEqual(self.lc.rm._pos(pos_id)["status"], "CLOSED")


# ---------------------------------------------------------------------------
# R3B-13/15/16/17/18: tekrarlı işlem, restart, yarış (§5.E)
# ---------------------------------------------------------------------------
class TestIdempotencyAndRaces(R3BBase):

    def test_r3b_13_unknown_result_no_duplicate(self):
        """R3B-13: EXIT cevabı kayboluyor (uygulanmış + UnknownResult) →
        mükerrer kapanış emri YOK; client id ile sorgulanarak çözülür
        (çözüm aynı tick'in adım 6'sında ilerler — EXIT_UNKNOWN olayı ve
        gönderim sayısı kanıttır)."""
        pos_id = open_breached_no_stop(self)
        self.ex.timeout_client_ids.add("C281X1n1")  # uygulanır + bilinmez
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        # UnknownResult alındı (emir UYGULANDI, sonuç bilinmiyor)
        self.assertGreaterEqual(
            len(events(self.lc, "EXIT_UNKNOWN")), 1)
        self.assertEqual(len(reduce_posts(self.ex, self.base)), 1)
        self.lc.risk_tick(NOW + 5000)               # çözüm: sorgu ile
        self.assertEqual(len(reduce_posts(self.ex, self.base)), 1,
                         "mükerrer pozisyon kapama emri YOK")
        self.assertEqual(self.lc.rm._pos(pos_id)["status"], "CLOSED")

    def test_r3b_15_restart_preserves_state(self):
        """R3B-15: EXIT sırasında restart → durum ve idempotency korunur
        (aynı DB + aynı borsa; yeni süreç çözümü TAMAMLAR, emir tekrarı
        YOK). UnknownResult yolu EXIT_UNKNOWN olayıyla kanıtlanır; restart
        sonrası toplam exit gönderimi 1 kalır."""
        pos_id = open_breached_no_stop(self)
        self.ex.timeout_client_ids.add("C281X1n1")
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        self.assertGreaterEqual(
            len(events(self.lc, "EXIT_UNKNOWN")), 1)
        # restart: aynı DB + aynı borsa, YENİ süreç
        lc2 = make_canary(self._td.name, ex=self.ex)
        lc2.rm.enforce = boom
        lc2.risk_tick(NOW + 5000)
        self.assertEqual(len([c for c in self.ex.post_calls
                              if c["method"] == "new_order"
                              and c.get("reduce_only")]), 1,
                         "restart sonrası İKİNCİ exit YOK")
        self.assertEqual(lc2.rm._pos(pos_id)["status"], "CLOSED")

    def test_r3b_16_concurrent_ticks_no_duplicate(self):
        """R3B-16: eşzamanlı risk tick'leri → duplicate EXIT yok (OPEN→
        SAFE_EXIT işaretleme atomik rowcount guard'lı; tek eylem üretilir)."""
        open_one(self.lc, SYM, 1)
        pos = self.lc.rm.open_positions()[0]
        no_stop(self.lc, pos["pos_id"])
        breach(self.lc, pos["pos_id"], 6.0)
        self.lc.rm.enforce = boom
        errors = []

        def ticker():
            for _ in range(4):
                try:
                    self.lc.risk_tick(NOW)
                except Exception as e:              # pragma: no cover
                    errors.append(f"{type(e).__name__}: {e}")
        threads = [threading.Thread(target=ticker) for _ in range(3)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(60)
        self.assertFalse(any(t.is_alive() for t in threads))
        self.assertEqual(errors, [], "yarışta istisna OLMAMALI")
        # mükerrer kapama emri YOK: post_calls reddedilen denemeleri de
        # kaydeder (borsa -2022 ile durdurur) — UYGULANMIŞ (borsa
        # defterine geçen) exit emirleri sayılır
        rp = reduce_posts(self.ex, self.base)
        applied = {c["client_order_id"] for c in rp
                   if c["client_order_id"] in self.ex.orders}
        self.assertEqual(
            len(applied), 1,
            "tekil dolan çıkış: "
            f"{[(c['client_order_id'], c['quantity']) for c in rp]}")
        self.assertEqual(self.ex.positions[SYM]["positionAmt"], 0.0)
        self.assertEqual(pll(self.lc), 1, "tek POSITION_LOSS_LIMIT olayı")

    def test_r3b_17_open_exit_no_second_decision(self):
        """R3B-17: EXIT emri zaten açık (UNKNOWN) → aynı pozisyon için
        gereksiz İKİNCİ EXIT kararı/emri yok (fallback re-kick atlar)."""
        open_breached_no_stop(self)
        self.ex.timeout_client_ids.add("C281X1n1")
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)                     # X_UNKNOWN
        cyc = self.lc.risk_tick(NOW + 1000)        # hâlâ arızalı
        self.assertEqual(len(reduce_posts(self.ex, self.base)), 1)
        rekicks = [a for a in cyc["risk_actions"]
                   if a.get("source") == "fallback_rekick"]
        self.assertEqual(rekicks, [], "çıkış akışı zaten başladı")

    def test_r3b_18_closed_position_old_event_replay(self):
        """R3B-18: pozisyon tamamen KAPANDIKTAN sonra eski olay yeniden
        gelirse → YENİ emir yok."""
        pos_id = open_breached_no_stop(self)
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        self.assertEqual(self.lc.rm._pos(pos_id)["status"], "CLOSED")
        n_posts = len(self.ex.post_calls)
        for _ in range(3):                          # eski olayın yeniden oynanması
            self.lc.risk_tick(NOW + 10_000)
        self.assertEqual(len(self.ex.post_calls), n_posts, "yeni emir YOK")
        self.assertEqual(pll(self.lc), 1)

    def test_r3b_19_lock_active_exit_not_blocked(self):
        """R3B-19: koruma kilidi AKTİF + güvenli EXIT gerekiyor → EXIT
        yanlışlıkla ENGELLENMİYOR (R3 kabul C'nin risk-exit uzantısı):
        kilitliyken fallback SAFE_EXIT gönderilir, ENTRY engelli kalır,
        reduce-olmayan gönderim yetki geçidinde reddedilir."""
        pos_id = open_breached_no_stop(self)
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        self.assertEqual(latch_value(self.lc), "1")
        # kilit AKTİF iken SAFE_EXIT gönderildi (engellenmedi)
        self.assertEqual(len(reduce_posts(self.ex, self.base)), 1)
        self.assertEqual(self.ex.positions[SYM]["positionAmt"], 0.0)
        self.assertEqual(self.lc.rm._pos(pos_id)["status"], "CLOSED")
        # ENTRY hâlâ engelli: yanlış etiketli (reduce olmayan) gönderim
        # yetki geçidinde reddedilir (kabul C ile aynı sözleşme)
        with self.assertRaises(EntryNotAuthorized):
            self.lc._submit_exchange_order(SYM, "BUY", "MARKET",
                                           quantity=0.1)


# ---------------------------------------------------------------------------
# Kabul ölçütleri A-F (§7) — ham FakeExchange kayıtlarıyla
# ---------------------------------------------------------------------------
class TestAcceptanceABCDEF(R3BBase):

    def test_acceptance_A_entry_zero_during_protection_error(self):
        """A: koruma döngüsü hata verirken FakeExchange'e yeni ENTRY = 0."""
        open_breached_no_stop(self)
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        self.assertTrue(try_direct_entry(self.lc))
        try:
            self.lc._submit_exchange_order(SYM, "BUY", "MARKET",
                                           quantity=0.1, intent="EXIT")
            self.fail("yanlış etiket geçmemeli")
        except EntryNotAuthorized:
            pass
        self.assertEqual(len(entry_posts(self.ex, self.base)), 1,
                         "yalnız hatadan önceki normal giriş")

    def test_acceptance_B_halt_off_entry_zero(self):
        """B: HALT bayrağı kapalı + koruma kilidi aktifken ENTRY = 0."""
        open_breached_no_stop(self)
        self.lc._set_state("enforce_fail_halt_enabled", "0")
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        self.assertTrue(try_direct_entry(self.lc))
        self.assertEqual(len(entry_posts(self.ex, self.base)), 1)

    def test_acceptance_C_reduce_not_blocked(self):
        """C: koruma kilidi varken güvenli EXIT/REDUCE_ONLY engellenmiyor."""
        open_one(self.lc, SYM, 1)
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        self.assertEqual(latch_value(self.lc), "1")
        self.lc._submit_exchange_order(SYM, "SELL", "MARKET",
                                       quantity="0.99", reduce_only=True)
        self.assertEqual(len(reduce_posts(self.ex, self.base)), 1)

    def test_acceptance_D_verified_breach_correct_exit(self):
        """D: onaylı zarar limiti GERÇEKTEN aşıldığında + güvenilir veri →
        DOĞRU ve TEKİL SAFE_EXIT (alan düzeyinde kanıt)."""
        pos_id = open_breached_no_stop(self)
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        rp = reduce_posts(self.ex, self.base)
        self.assertEqual(len(rp), 1)
        c = rp[0]
        self.assertEqual(c["symbol"], SYM)
        self.assertEqual(c["side"], "SELL")
        self.assertTrue(c["reduce_only"])
        self.assertAlmostEqual(float(c["quantity"]), 0.99, places=6)
        self.assertTrue(str(c["client_order_id"]).startswith("C281X1n"))
        self.assertEqual(self.lc.rm._pos(pos_id)["status"], "CLOSED")
        self.assertEqual(pll(self.lc), 1)

    def test_acceptance_E_unreliable_data_no_fake_exit(self):
        """E: veri güvenilir değilse sahte/yanlış miktarlı EXIT YOK; kritik
        durum kayıtlı; ENTRY engeli korunuyor."""
        open_one(self.lc, SYM, 1)
        pos_id = self.lc.rm.open_positions()[0]["pos_id"]
        no_stop(self.lc, pos_id)
        self.ex.set_mark(SYM, loss_mark(self.lc, pos_id, 6.0),
                         ts=NOW - 120_000)          # bayat
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        self.assertEqual(len(reduce_posts(self.ex, self.base)), 0)
        self.assertGreaterEqual(unverified(self.lc), 1)
        self.assertEqual(latch_value(self.lc), "1")
        self.assertTrue(try_direct_entry(self.lc))

    def test_acceptance_F_no_duplicate_restart_concurrency(self):
        """F: retry/restart/eşzamanlılık sırasında duplicate EXIT yok
        (bilinmeyen sonuç + restart + ekstra tick'ler → toplam 1 emir)."""
        pos_id = open_breached_no_stop(self)
        self.ex.timeout_client_ids.add("C281X1n1")
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)                     # UnknownResult
        lc2 = make_canary(self._td.name, ex=self.ex)
        lc2.rm.enforce = boom
        lc2.risk_tick(NOW + 5000)                  # restart + çözüm
        lc2.risk_tick(NOW + 10_000)                # ekstra retry
        self.assertEqual(len([c for c in self.ex.post_calls
                              if c["method"] == "new_order"
                              and c.get("reduce_only")]), 1)
        self.assertEqual(lc2.rm._pos(pos_id)["status"], "CLOSED")


# ---------------------------------------------------------------------------
# Re-kick heal: SAFE_EXIT işaretli ama çıkış akışı hiç başlamamış
# ---------------------------------------------------------------------------
class TestRekickHeal(R3BBase):

    def test_safe_exit_marked_exit_never_started_gets_kicked(self):
        """Kural-9 penceresi: pozisyon SAFE_EXIT işaretli + exit_status
        X_NONE (işaretleme ile tüketim arası çökme) → fallback yeniden
        tetikler; TEKİL emir; ikinci deneme tekrarlamaz."""
        open_one(self.lc, SYM, 1)
        pos = self.lc.rm.open_positions()[0]
        no_stop(self.lc, pos["pos_id"])
        breach(self.lc, pos["pos_id"], 6.0)
        # enforce işaretledi ama eylem kayboldu (dönüş değeri atıldı)
        self.lc.rm.enforce = lambda now_ms=None: []
        self.lc.rm.db.execute(
            "UPDATE positions SET status='SAFE_EXIT' WHERE pos_id=?",
            (pos["pos_id"],))
        self.lc.rm.db.commit()
        self.lc.rm.enforce = boom
        cyc = self.lc.risk_tick(NOW)
        kicks = [a for a in cyc["risk_actions"]
                 if a.get("source") == "fallback_rekick"]
        self.assertEqual(len(kicks), 1)
        self.assertEqual(len(reduce_posts(self.ex, self.base)), 1)
        self.assertEqual(self.lc.rm._pos(pos["pos_id"])["status"], "CLOSED")
        # tekrar: pozisyon kapandı → yeni eylem/emir YOK
        cyc2 = self.lc.risk_tick(NOW + 5000)
        self.assertEqual([a for a in cyc2["risk_actions"]
                          if a.get("source") == "fallback_rekick"], [])
        self.assertEqual(len(reduce_posts(self.ex, self.base)), 1)

    def test_rekick_once_per_position(self):
        """pos_id başına en fazla BİR re-kick denemesi (flat+çözümsüz
        durumda her tick initiate çağırmaz)."""
        open_one(self.lc, SYM, 1)
        pos = self.lc.rm.open_positions()[0]
        no_stop(self.lc, pos["pos_id"])
        self.lc.rm.db.execute(
            "UPDATE positions SET status='SAFE_EXIT' WHERE pos_id=?",
            (pos["pos_id"],))
        self.lc.rm.db.commit()
        # borsa flat + çözümsüz → initiate no-op döner, akış başlamaz
        self.ex.set_position(SYM, 0.0, 0.0)
        self.lc.rm.enforce = boom
        self.lc.risk_tick(NOW)
        self.assertIn(pos["pos_id"], self.lc._fallback_rekick_seen)
        cyc = self.lc.risk_tick(NOW + 5000)
        self.assertEqual([a for a in cyc["risk_actions"]
                          if a.get("source") == "fallback_rekick"], [],
                         "ikinci tick tekrar denemez")


if __name__ == "__main__":    # pragma: no cover
    unittest.main()
