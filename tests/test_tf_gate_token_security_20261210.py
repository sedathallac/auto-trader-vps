"""TALİMAT (kalan işler) §4.5 — v2 TF KAPISI JETONU GÜVENLİK TESTLERİ.

v1 jetonun kanıtlanmış açıkları (§4.5 mandatory hedefler):
  - guard decision_cycle_id parçasını karşılaştırmıyordu
  - jeton tek kullanım tüketilmiyordu (aynı jetonla ikinci ENTRY POST)
  - jeton intent/client id kapsamına bağlı değildi
  - risk kapısı reddinde jeton kalıntı yetki bırakıyordu

ZORUNLU 9 TEST (talimat §4.5 "Yeni testler" 1-9):
  T1  jeton döngü uyuşmazlığı → ret
  T2  jeton decision_cutoff sapması (gelecek cutoff / bayat kanıt) → ret
  T3  jeton gelecekteki mint timestamp → ret
  T4  jeton TTL aşımı → ret
  T5  jeton başka sembol/yön/intent → ret
  T6  aynı jetonla İLK ENTRY POST → en fazla BİR kez izin
  T7  aynı jetonla İKİNCİ ENTRY POST → ret (compare-and-delete)
  T8  aynı client id UNKNOWN recovery → mükerrer POST yok (mevcut
      idempotency sözleşmesi korunur — çözümleme SORGU ile)
  T9  legacy/fallback doğrudan _submit_exchange_order → geçerli,
      tüketilmemiş kanıt olmadan POST yok
  T10 (ek) yetki geçidi mint-sonrası reddederse jeton kalıntısı YOK

Koşum: bot-tooling venv (numpy GEREKMEZ); FakeExchange — ağ YOK.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_entry_auth import EntryNotAuthorized
from canary_tf_gate import (TF_5M, TF_15M, TF_1H, TF_4H, TF_1D,
                            INTERVAL_MS,
                            make_tf_evidence, make_tf_gate_token_value,
                            parse_tf_gate_token, tf_gate_token_key,
                            tf_gate_token_verdict, TF_GATE_REQUIRED,
                            TF_GATE_TOKEN_TTL_MS,
                            DEFAULT_MAX_CYCLE_AGE_MS,
                            TF_GATE_CURRENT_CYCLE_KEY)
from tests.blok28_1_fake import FakeExchange, FakeClock, make_canary, prime

T0 = 1_735_000_000_000
BAR = 4 * 3600 * 1000


def tf3(d15, d1h, d4h, cycle, cutoff):
    """Beş TF TAM UYUMLU kanıt seti (integration testiyle aynı şema;
    P0 ULTRA: 5m/1d ek — verilen üç değer tam-uyum senaryolarında
    yansıtılır)."""
    out = {}
    for tf, d in ((TF_5M, d15), (TF_15M, d15), (TF_1H, d1h), (TF_4H, d4h),
                  (TF_1D, d1h)):
        close = cutoff - 1_000
        out[tf] = make_tf_evidence(
            tf, d, close - INTERVAL_MS[tf], close, quality=80.0,
            signal_ts=cutoff, series_continuous=True,
            decision_cycle_id=cycle, decision_cutoff=cutoff)
    return out


class TfGateTokenSecurityTests(unittest.TestCase):

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.lc = make_canary(self.tmp.name, self.ex,
                              tf_gate_mode=TF_GATE_REQUIRED)
        prime(self.lc)
        self.now = self.clock()
        self.cutoff = self.now - 60_000

    def tearDown(self):
        self.lc.stop()
        self.tmp.cleanup()

    # ---- yardımcılar -----------------------------------------------------

    def _entry_posts(self):
        return [c for c in self.ex.post_calls
                if c["method"] == "new_order" and not c["reduce_only"]]

    def _mint(self, symbol="ETHUSDT", direction=1, cycle="SC7",
              cutoff=None, cid="C281E42", minted=None):
        self.lc._mint_tf_gate_token(
            symbol, direction, cycle,
            self.cutoff if cutoff is None else cutoff,
            cid, self.now if minted is None else minted)

    def _submit(self, symbol="ETHUSDT", side="BUY", cid="C281E42"):
        return self.lc._submit_exchange_order(symbol, side, "MARKET",
                                              quantity=0.5,
                                              client_order_id=cid)

    def _set_current_cycle(self, cycle):
        self.lc._set_state(TF_GATE_CURRENT_CYCLE_KEY, cycle)

    def _token(self, symbol="ETHUSDT"):
        return self.lc._get_state(tf_gate_token_key(symbol))

    # ---- T1: döngü uyuşmazlığı ---------------------------------------------

    def test_t1_token_cycle_mismatch_rejected(self):
        """Jeton SC7 için basılmış; aktif döngü SC8 → RED (eski döngünün
        jetonu yeni döngüye TAŞINAMAZ)."""
        self._mint(cycle="SC7")
        self._set_current_cycle("SC8")
        with self.assertRaises(EntryNotAuthorized) as cm:
            self._submit()
        self.assertEqual(cm.exception.code, "TF_GATE")
        self.assertIn("döngü", str(cm.exception))
        self.assertEqual(self._entry_posts(), [])
        # jeton tüketilmemiş olmalı (reddin nedeni döngü — silme YOK;
        # try_entry'in hata yolu silmesi BURADA devreye girmez, doğrudan
        # submit çağrısıdır) — ama POST asla çıkmadı
        self.assertIsNotNone(self._token())

    def test_t1b_no_current_cycle_state_fail_closed(self):
        """Aktif döngü anahtarı YOK → fail-closed ret (bilgi eksikliği
        geçiş DEĞİLDİR)."""
        self._mint(cycle="SC7")
        self.lc._set_state(TF_GATE_CURRENT_CYCLE_KEY, "")
        with self.assertRaises(EntryNotAuthorized) as cm:
            self._submit()
        self.assertEqual(cm.exception.code, "TF_GATE")
        self.assertEqual(self._entry_posts(), [])

    # ---- T2: decision_cutoff sapması ----------------------------------------

    def test_t2a_future_cutoff_rejected(self):
        """Jetonun cutoff'u şimdiki zamandan İLERİDE → RED."""
        self._mint(cutoff=self.now + 30_000)
        self._set_current_cycle("SC7")
        with self.assertRaises(EntryNotAuthorized) as cm:
            self._submit()
        self.assertEqual(cm.exception.code, "TF_GATE")
        self.assertIn("cutoff", str(cm.exception))

    def test_t2b_stale_cutoff_rejected(self):
        """Kanıt kesiti max döngü yaşını AŞMIŞ → RED (eski döngü kanıtı)."""
        self._mint(cutoff=self.now - DEFAULT_MAX_CYCLE_AGE_MS - 1_000)
        self._set_current_cycle("SC7")
        with self.assertRaises(EntryNotAuthorized) as cm:
            self._submit()
        self.assertEqual(cm.exception.code, "TF_GATE")
        self.assertIn("yaşlı", str(cm.exception))

    # ---- T3: gelecekteki mint timestamp -------------------------------------

    def test_t3_future_mint_timestamp_rejected(self):
        self._mint(minted=self.now + 60_000)
        self._set_current_cycle("SC7")
        with self.assertRaises(EntryNotAuthorized) as cm:
            self._submit()
        self.assertEqual(cm.exception.code, "TF_GATE")
        self.assertIn("gelecekte", str(cm.exception))
        self.assertEqual(self._entry_posts(), [])

    # ---- T4: TTL aşımı --------------------------------------------------------

    def test_t4_ttl_expired_rejected(self):
        self._mint(minted=self.now - TF_GATE_TOKEN_TTL_MS - 1_000)
        self._set_current_cycle("SC7")
        with self.assertRaises(EntryNotAuthorized) as cm:
            self._submit()
        self.assertEqual(cm.exception.code, "TF_GATE")
        self.assertIn("TTL", str(cm.exception))
        self.assertEqual(self._entry_posts(), [])

    # ---- T5: başka sembol / yön / intent --------------------------------------

    def test_t5a_wrong_symbol_rejected(self):
        """ETHUSDT jetonu BTCUSDT gönderimini yetkilendireMEZ (depolama
        anahtarı sembol kapsamlı)."""
        self._mint(symbol="ETHUSDT")
        self._set_current_cycle("SC7")
        with self.assertRaises(EntryNotAuthorized):
            self._submit(symbol="BTCUSDT", cid="C281E42")
        self.assertEqual(self._entry_posts(), [])

    def test_t5b_wrong_direction_rejected(self):
        self._mint(direction=1)
        self._set_current_cycle("SC7")
        with self.assertRaises(EntryNotAuthorized) as cm:
            self._submit(side="SELL")
        self.assertEqual(cm.exception.code, "TF_GATE")
        self.assertIn("yön", str(cm.exception))

    def test_t5c_wrong_intent_rejected(self):
        """Jeton C281E42'ye bağlı; farklı cid'li gönderim RED."""
        self._mint(cid="C281E42")
        self._set_current_cycle("SC7")
        with self.assertRaises(EntryNotAuthorized) as cm:
            self._submit(cid="C281E43")
        self.assertEqual(cm.exception.code, "TF_GATE")
        self.assertIn("intent", str(cm.exception))

    def test_t5d_v1_legacy_token_rejected(self):
        """v1 biçimi (yön|döngü|zaman) bilinçli RED — yükseltme anında
        eski jeton geçersizdir."""
        self.lc._set_state(tf_gate_token_key("ETHUSDT"),
                           f"1|SC7|{self.now}")
        self._set_current_cycle("SC7")
        with self.assertRaises(EntryNotAuthorized) as cm:
            self._submit()
        self.assertEqual(cm.exception.code, "TF_GATE")
        self.assertEqual(self._entry_posts(), [])

    # ---- T6/T7: tek kullanım (ilk izin, ikinci ret) ---------------------------

    def test_t6_t7_one_time_consumption(self):
        """Geçerli jeton → İLK POST çıkar; AYNI jetonla İKİNCİ POST RED
        (compare-and-delete rowcount=0)."""
        self._mint(cid="C281E42")
        self._set_current_cycle("SC7")
        n0 = len(self._entry_posts())
        self._submit(cid="C281E42")                      # istisna YOK
        self.assertEqual(len(self._entry_posts()), n0 + 1)
        with self.assertRaises(EntryNotAuthorized) as cm:
            self._submit(cid="C281E42")                  # İKİNCİ → RED
        self.assertEqual(cm.exception.code, "TF_GATE")
        # ret nedeni: jeton tüketilmiş (depodan silinmiş → biçim reddi)
        # veya compare-and-delete yarışı — her ikisi de tek-kullanım sözleşmesi
        self.assertEqual(len(self._entry_posts()), n0 + 1,
                         "ikinci POST fiziksel olarak ÇIKMAZ")
        # jeton depodan silinmiş
        self.assertFalse(self._token())

    # ---- T8: UNKNOWN recovery — idempotency korunur ---------------------------

    def test_t8_unknown_entry_recovery_no_duplicate_post(self):
        """ENTRY POST zaman aşımı (UnknownResult) → O_UNKNOWN; çözümleme
        SORGU ile (client id) — mükerrer POST yok. Jeton ilk gönderimde
        tüketildiği için UNKNOWN penceresinde ikinci POST da ÇIKAMAZ."""
        ev = tf3(1, 1, 1, "SC1", self.cutoff)
        self.ex.timeout_client_ids.add("C281E1")   # UYGULANIR + timeout
        recs = self.lc.try_entry("ETHUSDT", 1, 100.0, T0 + BAR, self.now,
                                 tf_evidence=ev, decision_cycle_id="SC1",
                                 decision_cutoff=self.cutoff)
        rec = recs[0]
        self.assertIn("UNKNOWN", str(rec.get("result")))
        self.assertEqual(len(self._entry_posts()), 1, "tek POST — kanıt")
        # çözümleme döngüsü: SORGU ile çözer, YENİ POST YOK
        self.clock.advance(10_000)
        self.lc.risk_tick()
        o = self.lc._order_row("C281E1")
        self.assertIn(o["status"], ("FILLED", "SUBMITTED", "PARTIALLY_FILLED"))
        self.assertEqual(len(self._entry_posts()), 1,
                         "UNKNOWN recovery mükerrer POST üretmez")
        # jeton tüketildi → aynı sembolde 120 sn içinde jeton YENİDEN
        # KULLANILAMAZ (kalıntı yok)
        self.assertFalse(self._token())

    # ---- T9: legacy/fallback doğrudan gönderim ---------------------------------

    def test_t9_direct_submit_without_valid_token_no_post(self):
        """Geçerli TÜKETİLMEMİŞ kanıt olmadan doğrudan _submit_exchange_order
        ENTRY POST'u ÇIKARAMAZ (cid verilse bile)."""
        self._set_current_cycle("SC7")
        with self.assertRaises(EntryNotAuthorized) as cm:
            self._submit(cid="C281E77")            # jeton YOK
        self.assertEqual(cm.exception.code, "TF_GATE")
        # tüketilmiş jeton da yetkilendirMEZ
        self._mint(cid="C281E78")
        self._submit(cid="C281E78")                # tüketti
        with self.assertRaises(EntryNotAuthorized):
            self._submit(cid="C281E78")            # yeniden → RED
        self.assertEqual(len([c for c in self._entry_posts()]), 1)

    # ---- T10: mint-sonrası yetki reddi kalıntı bırakmaz -------------------------

    def test_t10_authorization_reject_after_mint_no_residual_token(self):
        """try_entry jeton basıp gönderim kapısı yetki reddederse (ör.
        PAUSE kapı altında yeniden okunur) jeton GERİ SİLİNİR — kalıcı
        yetki kalmaz; INTENT REJECTED; POST çıkmaz."""
        ev = tf3(1, 1, 1, "SC1", self.cutoff)
        orig = self.lc._submit_exchange_order

        def reject_like_guard(*a, **k):
            raise EntryNotAuthorized("PAUSED", "kapı altı yeniden okuma reddi")
        self.lc._submit_exchange_order = reject_like_guard
        try:
            recs = self.lc.try_entry("ETHUSDT", 1, 100.0, T0 + BAR,
                                     self.now, tf_evidence=ev,
                                     decision_cycle_id="SC1",
                                     decision_cutoff=self.cutoff)
        finally:
            self.lc._submit_exchange_order = orig
        rec = recs[0]
        self.assertIn("BLOCKED", str(rec.get("result")))
        self.assertFalse(self._token(),
                         "yetki reddi sonrası jeton KALMAMALI")
        o = self.lc._order_row("C281E1")
        self.assertEqual(o["status"], "REJECTED")
        self.assertEqual(self._entry_posts(), [])


class TfGateTokenPureTests(unittest.TestCase):
    """Saf yardımcı sözleşmeleri (canary_tf_gate v2)."""

    def test_make_and_parse_roundtrip(self):
        val = make_tf_gate_token_value(1, "SC3", 123456, 999, "C281E5")
        tok = parse_tf_gate_token(val)
        self.assertEqual(tok["direction"], 1)
        self.assertEqual(tok["decision_cycle_id"], "SC3")
        self.assertEqual(tok["decision_cutoff"], 123456)
        self.assertEqual(tok["minted_ms"], 999)
        self.assertEqual(tok["client_id"], "C281E5")

    def test_make_requires_all_bindings(self):
        with self.assertRaises(ValueError):
            make_tf_gate_token_value(1, "", 123, 999, "C1")     # döngü yok
        with self.assertRaises(ValueError):
            make_tf_gate_token_value(1, "SC1", 123, 999, "")    # intent yok
        with self.assertRaises(ValueError):
            make_tf_gate_token_value(0, "SC1", 123, 999, "C1")  # geçersiz yön

    def test_parse_rejects_malformed(self):
        for bad in (None, "", "v2|1", "1|SC1|123", "v3|1|SC1|1|2|C1",
                    "v2|x|SC1|1|2|C1", "v2|1||1|2|C1", "v2|1|SC1|1|2|"):
            self.assertIsNone(parse_tf_gate_token(bad), repr(bad))

    def test_verdict_ok_path(self):
        now = 1_000_000
        val = make_tf_gate_token_value(-1, "SC2", now - 1000, now - 50,
                                       "C281E9")
        ok, reason = tf_gate_token_verdict(
            val, direction=-1, client_order_id="C281E9", now_ms=now,
            current_cycle_id="SC2")
        self.assertTrue(ok, reason)


if __name__ == "__main__":
    unittest.main()
