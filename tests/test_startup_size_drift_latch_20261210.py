"""GÖREV 2026-12-10 (P0, Aşama 4 madde 4) — STARTUP SIZE_MISMATCH LATCH.

Denetim bulgusu: startup_reconcile'ün SIZE_MISMATCH dalı (canary_live.py)
yalnızca rec["drift"] KAYDI yazıyordu — latch YOKTU. Giriş kilidi ilk
_drift_check (~5 sn) çalışana dek YOKTU; oysa aynı fonksiyonun diğer tüm
anomalileri (unowned pozisyon, state_unknown, unowned emir) anında
latch'liydi. Sürekli denetim (_drift_check) SIZE_MISMATCH'ta
unowned_position_seen=1 yazıyor — startup artık AYNI latch'i AYNI
toleransla yazıyor.

Senaryolar (S1-S4; tümü mock — ağ YOK, canlı DB YOK, gerçek emir YOK;
giriş gönderim kanıtı FakeExchange.post_calls üzerinde):
- S1: startup'ta boyut sapması → latch ANINDA 1 + rec kaydı + NİHAİ kapı
  fiziksel POST'u engeller (risk_tick ÇAĞRILMADAN).
- S2: float gürültüsü (tolerans içi) → latch AÇILMAZ (eski tam-eşitlik
  karşılaştırması bunu yanlış kaydederdi; latch'e bağlanınca yanlış
  blok üretirirdi).
- S3: temiz startup kanıtı önceden set edilmiş latch'i ÇÖZER (kanıtla
  çözülme sözleşmesi korunur).
- S4: startup latch'i ile sürekli denetim AYNI kilidi paylaşır — borsa
  tutarı düzelince temiz _drift_check kanıtıyla açılır.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.blok28_1_fake import (make_canary, prime, open_one,  # noqa: E402
                                 FakeClock, FakeExchange, T0)
from canary_live import EntryNotAuthorized  # noqa: E402

SYM = "ETHUSDT"


class StartupSizeDriftLatchTests(unittest.TestCase):

    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.clock = FakeClock(T0)
        self.ex = FakeExchange(clock_ms=self.clock)
        self.lc = make_canary(self._td.name, ex=self.ex, t0=T0)
        prime(self.lc)
        self.base = len(self.ex.post_calls)
        rec = open_one(self.lc, SYM, 1)
        self.pos_id = rec["pos_id"]
        self.base = len(self.ex.post_calls)    # open_one POST'ları sonrası
        self.ledger_signed = self.lc.rm._pos(self.pos_id)["direction"] * \
            self.lc.rm._pos(self.pos_id)["units"]

    # -- yardımcılar -------------------------------------------------------

    def _set_exchange_amt(self, amt):
        self.ex.positions[SYM]["positionAmt"] = amt

    def _try_entry_post(self):
        """NİHAİ kapı üzerinden doğrudan giriş denemesi → EntryNotAuthorized
        bekleniyorsa True (bloklandı)."""
        try:
            self.lc._submit_exchange_order(SYM, "BUY", "MARKET",
                                           quantity=0.5)
        except EntryNotAuthorized:
            return True
        return False

    def _entry_posts(self):
        return [c for c in self.ex.post_calls[self.base:]
                if c["method"] == "new_order" and not c.get("reduce_only")]

    # -- S1 -----------------------------------------------------------------

    def test_s1_startup_size_mismatch_latches_immediately(self):
        """S1: startup SIZE_MISMATCH → latch ANINDA (ilk _drift_check'İ
        BEKLEMEDEN) + NİHAİ kapı fiziksel POST'u keser."""
        self._set_exchange_amt(self.ledger_signed * 0.5)   # %50 sapma
        rec = self.lc.startup_reconcile()
        # kayıt: aşama + tür etiketli
        drift = rec.get("drift") or []
        self.assertTrue(any(d.get("symbol") == SYM and
                            d.get("kind") == "SIZE_MISMATCH" for d in drift),
                        f"SIZE_MISMATCH kaydı gerekli: {drift}")
        # latch: unowned_position_seen (sürekli denetimle AYNI kilit)
        self.assertEqual(self.lc._get_state("unowned_position_seen"), "1",
                         "startup SIZE_MISMATCH anında latch'lemeli")
        # fiziksel kanıt: risk_tick HİÇ çağrılmadan giriş bloke
        self.assertTrue(self._try_entry_post())
        self.assertEqual(len(self._entry_posts()), 0)

    # -- S2 -----------------------------------------------------------------

    def test_s2_float_noise_within_tolerance_no_latch(self):
        """S2: tolerans içi float gürültüsü latch ÜRETMEZ (yanlış blok
        yok; eski tam-eşitlik karşılaştırması bunu kaydederdi)."""
        self._set_exchange_amt(self.ledger_signed * (1 + 1e-9))
        rec = self.lc.startup_reconcile()
        self.assertFalse(rec.get("drift"),
                         f"tolerans içi sapma kayıt ÜRETMEMELİ: "
                         f"{rec.get('drift')}")
        self.assertEqual(self.lc._get_state("unowned_position_seen"), "0")
        self.assertFalse(self._try_entry_post(),
                         "latch yoksa doğrudan gönderim kapıya takılmamalı")

    # -- S3 -----------------------------------------------------------------

    def test_s3_clean_startup_clears_preexisting_latch(self):
        """S3: önceden set edilmiş latch temiz startup kanıtıyla ÇÖZÜLÜR
        (kanıtla çözülme sözleşmesi; sonsuz blok yok)."""
        self.lc._set_state("unowned_position_seen", 1)
        rec = self.lc.startup_reconcile()     # tutarlar EŞİT
        self.assertFalse(rec.get("drift"))
        self.assertEqual(self.lc._get_state("unowned_position_seen"), "0",
                         "temiz kanıt latch'i çözmelidir")

    # -- S4 -----------------------------------------------------------------

    def test_s4_continuous_check_shares_latch_and_clears_on_fix(self):
        """S4: startup latch'i sürekli denetimle AYNI kilit — borsa tutarı
        düzelince temiz _drift_check kanıtıyla açılır (ortak kilit sözleşmesi)."""
        self._set_exchange_amt(self.ledger_signed * 0.5)
        self.lc.startup_reconcile()
        self.assertEqual(self.lc._get_state("unowned_position_seen"), "1")
        # borsa düzelir (ör. partial fill deftere işlendi) → temiz tick açar
        self._set_exchange_amt(self.ledger_signed)
        self.clock.advance(61_000)
        self.ex.set_mark(SYM, 100.0)
        self.lc.risk_tick(self.lc._now())
        self.assertEqual(self.lc._get_state("unowned_position_seen"), "0",
                         "temiz _drift_check kanıtı latch'i çözmelidir")


if __name__ == "__main__":
    unittest.main()
