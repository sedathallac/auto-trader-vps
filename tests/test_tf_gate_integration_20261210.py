"""GÖREV 2026-12-10 (P1, Aşama 5) + P0 ULTRA 2026-12-14 — BEŞLİ YÖN
KAPISI ENTEGRASYON TESTLERİ (5m/15m/1h/4h/1d).

Talimat 10.2 sırası: sinyal testleri (test_tf_gate_signals_20261210.py)
→ aday seçimi (Aşama 6) → ENTRY ENTEGRASYONU (bu dosya).

Kanıt sözleşmesi: ENTRY gönderimi yalnız FakeExchange.post_calls üzerinde
kanıttır (gerçek borsa çağrısı YOK; ağ YOK; geçici DB).

Kapsam (talimat §5 + §5.5 bypass yasağı + P0 ULTRA BÖLÜM B4):
  - REQUIRED + kanıt yok/sağlayıcı yok → fail-closed BLOKE, POST YOK
  - REQUIRED + beşli TAM uyum → FILLED (jeton yazılır, §5.5 kanıt zinciri)
  - REQUIRED + yön uyuşmazlığı → BLOKE (geri alınabilir; yeni döngüde
    yeni kanıtla TEKRAR değerlendirilebilir)
  - tf_evidence_provider sözleşmesi (çağrı imzası + hata → fail-closed
    + TF_GATE_PROVIDER_ERROR olayı)
  - NİHAİ gönderim kapısı jetonu: yok / yön uyuşmaz / TTL aşımı →
    EntryNotAuthorized("TF_GATE"); geçerli jeton → POST çıkAR
  - legacy çağıran (decision_cycle_id YOK) REQUIRED'ı BYPASS EDEMEZ
  - eski H1 strateji döngüsü (strategy_tick) TF kanıtsız giriş AÇAMAZ
  - üretim varsayılanı: LiveCanary tf_gate_mode geçmezse REQUIRED
    (canary_runner tf_gate_mode geçirmez — statik kaynak kanıtı);
    kapatma bayrağı üretimde YOK (yalnız test fabrikası make_canary OFF)
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.blok28_1_fake import (FakeExchange, FakeClock, make_canary,  # noqa: E402
                                 prime, T0)

from canary_tf_gate import (make_tf_evidence, tf_gate_token_key,  # noqa: E402
                            INTERVAL_MS, TF_5M, TF_15M, TF_1H, TF_4H,
                            TF_1D, TF_INTERVALS,
                            TF_GATE_REQUIRED, TF_GATE_OFF,
                            TF_GATE_TOKEN_TTL_MS,
                            TFG_MISSING_TF, TFG_DIRECTION_MISMATCH)
from canary_entry_auth import EntryNotAuthorized  # noqa: E402

BAR = 4 * 3600 * 1000
RUNNER = os.path.join(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))), "canary_runner.py")


def tf5(d5m, d15, d1h, d4h, d1d, cycle, cutoff):
    """Beş TF için TAM UYUMLU-varsayılan kanıt seti: her mum cutoff'tan
    hemen önce kapanmış, iyi biçimli, taze, seri süreklilik kanıtlı,
    döngü damgalı (test_tf_gate_signals_20261210.ev ile aynı şema)."""
    out = {}
    for tf, d in ((TF_5M, d5m), (TF_15M, d15), (TF_1H, d1h), (TF_4H, d4h),
                  (TF_1D, d1d)):
        close = cutoff - 1_000
        out[tf] = make_tf_evidence(
            tf, d, close - INTERVAL_MS[tf], close, quality=80.0,
            signal_ts=cutoff, series_continuous=True,
            decision_cycle_id=cycle, decision_cutoff=cutoff)
    return out


# Tarihsel ad (üçlü dönemden) — beşli sözleşme: 15m değeri 5m'ye,
# 1h değeri 1d'ye yansıtılır (yalnız TAM UYUM senaryolarında kullanılır)
def tf3(d15, d1h, d4h, cycle, cutoff):
    return tf5(d15, d15, d1h, d4h, d1h, cycle, cutoff)


class TFGateIntegrationTests(unittest.TestCase):
    """REQUIRED modda try_entry zinciri + NİHAİ kapı jetonu."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.lc = make_canary(self.tmp.name, self.ex,
                              tf_gate_mode=TF_GATE_REQUIRED)
        prime(self.lc)

    def tearDown(self):
        self.lc.stop()
        self.tmp.cleanup()

    # ---- yardımcılar -----------------------------------------------------

    def _cutoff(self):
        return self.clock() - 60_000

    def _entry_posts(self):
        return [c for c in self.ex.post_calls
                if c["method"] == "new_order" and not c["reduce_only"]]

    def _risk_events(self, kind):
        return [r[0] for r in self.lc.rm.db.execute(
            "SELECT kind FROM risk_events WHERE kind=?", (kind,)
        ).fetchall()]

    def _try(self, symbol, direction, bar_ts, evidence=None, cycle="SC1",
             now=None):
        now = now if now is not None else self.clock()
        recs = self.lc.try_entry(symbol, direction, 100.0, bar_ts, now,
                                 tf_evidence=evidence,
                                 decision_cycle_id=cycle,
                                 decision_cutoff=self._cutoff())
        return recs[0]

    # ---- §5: fail-closed / TAM uyum / uyuşmazlık --------------------------

    def test_required_no_evidence_no_provider_fail_closed(self):
        """Kanıt YOK + sağlayıcı YOK → BLOKE (ret üflemek değil KANIT
        beklemek); ENTRY POST fiziksel olarak ÇIKMAZ."""
        rec = self._try("ETHUSDT", 1, T0 + 4 * 3600_000, evidence=None)
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertIn("tf_gate", rec)
        self.assertFalse(rec["tf_gate"]["ok"])
        self.assertIn(TFG_MISSING_TF, " | ".join(rec["tf_gate"]["reasons"]))
        self.assertEqual(self._entry_posts(), [])

    def test_required_triple_match_fills_and_writes_token(self):
        """Beşli TAM uyum + LONG adayı → FILLED; POST kanıtı + jeton
        TÜKETİMİ (v2: tek kullanım — başarılı gönderimden sonra jeton
        KALMAZ) + §5.5 kanıt zinciri (audit TF başına anlık görüntü
        taşır)."""
        ev = tf5(1, 1, 1, 1, 1, "SC1", self._cutoff())
        rec = self._try("ETHUSDT", 1, T0 + 4 * 3600_000, evidence=ev)
        self.assertEqual(rec["result"], "FILLED")
        self.assertEqual(len(self._entry_posts()), 1)
        # v2 (§4.5): jeton gönderim anında ATOMİK tüketilir — başarılı
        # POST sonrası sembolde jeton KALMAMALIDIR (kalıcı yetki yok)
        tok = self.lc._get_state(tf_gate_token_key("ETHUSDT"))
        self.assertFalse(tok, f"jeton tüketilmeli, kalan: {tok!r}")
        # §5.5: karar kaydı TAM TF kanıtı taşır (beşi de)
        audit = rec["tf_gate"]["audit"]
        self.assertEqual(audit["symbol"], "ETHUSDT")
        self.assertEqual(audit["decision_cycle_id"], "SC1")
        for tf in TF_INTERVALS:
            self.assertEqual(audit["tf"][tf]["direction"], 1)

    def test_required_mismatch_blocks_then_new_cycle_match_fills(self):
        """LLS → BLOKE (geri alınabilir); YENİ döngüde yeni kanıtla
        (LLL) değerlendirilir ve FILLED — ret kararı kalıcı tüketim
        DEĞİLDİR (BD_RETRYABLE_BLOCK sözleşmesi)."""
        rec = self._try("ETHUSDT", 1, T0 + 4 * 3600_000,
                        evidence=tf5(1, 1, 1, 1, -1, "SC1", self._cutoff()))
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertIn(TFG_DIRECTION_MISMATCH,
                      " | ".join(rec["tf_gate"]["reasons"]))
        self.assertEqual(self._entry_posts(), [])
        # sonraki döngü: yeni kanıt + yeni sinyal barı (H1 dedup: bar_ts)
        rec2 = self._try("ETHUSDT", 1, T0 + 5 * 3600_000,
                         evidence=tf3(1, 1, 1, "SC2", self._cutoff()),
                         cycle="SC2")
        self.assertEqual(rec2["result"], "FILLED")
        self.assertEqual(len(self._entry_posts()), 1)

    # ---- sağlayıcı sözleşmesi ---------------------------------------------

    def test_required_provider_supplies_evidence(self):
        """tf_evidence_provider çağıranın yerine kanıt üretir — imza
        (symbol, direction, now_ms, cycle_id, cutoff) doğru aktarılır."""
        calls = []

        def provider(symbol, direction, now_ms, cycle_id, cutoff):
            calls.append((symbol, direction, now_ms, cycle_id, cutoff))
            return tf3(direction, direction, direction, cycle_id, cutoff)

        self.lc.tf_evidence_provider = provider
        rec = self._try("ETHUSDT", 1, T0 + 4 * 3600_000)
        self.assertEqual(rec["result"], "FILLED")
        self.assertEqual(len(calls), 1)
        self.assertEqual(calls[0][0], "ETHUSDT")
        self.assertEqual(calls[0][1], 1)
        self.assertEqual(calls[0][3], "SC1")
        self.assertEqual(calls[0][4], self._cutoff())

    def test_required_provider_error_fail_closed(self):
        """Sağlayıcı İSTİSNASI → fail-closed BLOKE + kalıcı olay
        (TF_GATE_PROVIDER_ERROR); POST YOK."""
        def provider(*a):
            raise RuntimeError("veri kaynağı düştü")

        self.lc.tf_evidence_provider = provider
        rec = self._try("ETHUSDT", 1, T0 + 4 * 3600_000)
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertFalse(rec["tf_gate"]["ok"])
        self.assertEqual(self._entry_posts(), [])
        self.assertGreaterEqual(
            len(self._risk_events("TF_GATE_PROVIDER_ERROR")), 1)

    # ---- §5.5 bypass yasağı ------------------------------------------------

    def test_required_legacy_caller_without_cycle_blocked(self):
        """decision_cycle_id YOL (eski H1-only/legacy çağıran) geçerli
        kanıtla bile REQUIRED'ı BYPASS EDEMEZ — döngü kimliği yok →
        BLOKE (döngüler arası taşıma/birleştirme kanıtsız)."""
        ev = tf3(1, 1, 1, "SC1", self._cutoff())
        now = self.clock()
        recs = self.lc.try_entry("ETHUSDT", 1, 100.0,
                                 T0 + 4 * 3600_000, now, tf_evidence=ev)
        self.assertEqual(recs[0]["result"], "BLOCKED")
        self.assertFalse(recs[0]["tf_gate"]["ok"])
        self.assertEqual(self._entry_posts(), [])

    def test_required_h1_strategy_tick_blocked_without_evidence(self):
        """Eski H1 strateji döngüsü GERÇEK flip sinyali üretse bile TF
        kanıtı olmadan giriş AÇAMAZ (strategy_tick artık karar döngüsü
        kimliğini üretir ve geçirir; kanıtsız → fail-closed)."""
        # BLOK31 beyaz-kutu flip fixture'ı: 200 bar düşen seri (warmup,
        # momentum −1) → +1 flip enjeksiyonu → tek kapalı bar
        now = T0
        kl = {s: [(now - 200 * BAR + i * BAR, 100.0, 30.0 - 0.1 * i, 1.0)
                  for i in range(200)] for s in self.ex.symbols}
        self.lc.strategy_tick(now_ms=now, klines_by_sym=kl)
        now = T0 + BAR + 60_000
        self.clock.t = now
        for s in self.ex.symbols:
            self.ex.set_mark(s, 100.0)
            self.lc.rm.update_mark(s, 100.0, now)
        S = self.lc.engine._state("ETHUSDT")
        S["pend"] = 1
        S["pend_vol"] = 0.15
        S["pend_bar_ts"] = now - BAR - BAR
        S["pend_price"] = 100.0
        out = self.lc.strategy_tick(
            now_ms=now, klines_by_sym={"ETHUSDT": [(now - BAR, 100.0,
                                                    101.0, 1.0)]})
        # giriş DENENDİ (flip sinyali gerçek) ama TF kapısı BLOKEdi
        self.assertTrue(out, "flip sinyali giriş denemesi üretmeli")
        rec = out[0]
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertIn("tf_gate", rec)
        self.assertFalse(rec["tf_gate"]["ok"])
        self.assertIn(TFG_MISSING_TF,
                      " | ".join(rec["tf_gate"]["reasons"]))
        self.assertEqual(self._entry_posts(), [])

    # ---- NİHAİ kapı jetonu (_entry_submission_guard) ------------------------

    def _direct_submit(self, side):
        """try_entry zincirini atlayıp DOĞRUDAN gönderim kapısını çağırır
        (legacy/fallback/gelecek kod yollarının fiziksel garantisi)."""
        return self.lc._submit_exchange_order("ETHUSDT", side, "MARKET",
                                              quantity=0.5)

    def test_guard_without_token_blocks_submission(self):
        """Jeton YOK → ENTRY sınıfı emir _submit_exchange_order'da bile
        ÇIKMAZ (EntryNotAuthorized "TF_GATE") — POST YOK."""
        with self.assertRaises(EntryNotAuthorized) as cm:
            self._direct_submit("BUY")
        self.assertEqual(cm.exception.code, "TF_GATE")
        self.assertEqual(self._entry_posts(), [])

    def test_guard_token_direction_scoped(self):
        """LONG jetonu SHORT gönderimi için KULLANILAMAZ (sembol+yön
        kapsamlı — yanlış yön fiziksel olarak çıkamaz)."""
        ev = tf3(1, 1, 1, "SC1", self._cutoff())
        rec = self._try("ETHUSDT", 1, T0 + 4 * 3600_000, evidence=ev)
        self.assertEqual(rec["result"], "FILLED")
        with self.assertRaises(EntryNotAuthorized) as cm:
            self._direct_submit("SELL")
        self.assertEqual(cm.exception.code, "TF_GATE")

    def test_guard_token_ttl_expiry(self):
        """Jeton TTL (120 sn) aşınca geçersiz — eski döngünün kanıtı
        yeni gönderim için KULLANILAMAZ."""
        ev = tf3(1, 1, 1, "SC1", self._cutoff())
        self.assertEqual(
            self._try("ETHUSDT", 1, T0 + 4 * 3600_000, evidence=ev)[
                "result"], "FILLED")
        self.clock.advance(TF_GATE_TOKEN_TTL_MS + 60_000)
        # Mark tazele: saat ilerletmesi markları bayatlatır; canlı faz
        # kapısı mark eksikliğinde LP_DB_ERROR ile RED verip TF_GATE
        # nedenini gölgelerdi. Bu test TF kapısını İZOLE eder (mark
        # bayatlığı etkileşimi test_blok28_1_risk_exit'te ayrıca
        # kanıtlanır).
        now = self.clock()
        for s in self.ex.symbols:
            self.ex.set_mark(s, 100.0)
            self.lc.rm.update_mark(s, 100.0, now)
        with self.assertRaises(EntryNotAuthorized) as cm:
            self._direct_submit("BUY")
        self.assertEqual(cm.exception.code, "TF_GATE")

    def test_guard_valid_token_passes(self):
        """v2 (§4.5): taze + yön+döngü+intent uyumlu jeton → gönderim
        kapısı POST'a İZİN VERİR ve jetonu TÜKETİR. Jeton ancak
        _mint_tf_gate_token ile (yön+döngü+cutoff+cid bağlı) üretilir;
        aynı cid ile ikinci gönderim jeton TÜKETİLDİĞİ için RED olur."""
        from canary_tf_gate import make_tf_gate_token_value
        cid = "C281E99"
        self.lc._mint_tf_gate_token("ETHUSDT", 1, "SC1", self._cutoff(),
                                    cid, self.clock())
        n_before = len(self._entry_posts())
        self.lc._submit_exchange_order("ETHUSDT", "BUY", "MARKET",
                                       quantity=0.5,
                                       client_order_id=cid)   # istisna YOK
        self.assertEqual(len(self._entry_posts()), n_before + 1)
        # jeton tüketildi → AYNI cid ile ikinci POST ÇIKAMAZ
        with self.assertRaises(EntryNotAuthorized) as cm:
            self.lc._submit_exchange_order("ETHUSDT", "BUY", "MARKET",
                                           quantity=0.5,
                                           client_order_id=cid)
        self.assertEqual(cm.exception.code, "TF_GATE")

    def test_mint_uses_wall_clock_not_stale_cycle_now(self):
        """2026-12-15 regresyonu (cycle 111): mint damgası GERÇEK mint anı.

        try_entry'e taşınan now_ms strateji döngüsünün BAŞINDA yakalanır;
        140 adaylı V2 deneysel döngüde sıralı değerlendirme (5TF kanıtı +
        fiyat + hesap kapıları + -1003 geri çekilmeleri) o damgayı TTL'in
        (120 sn) ötesinde bayatlattı → jeton 'yaşlı doğdu' → 39/40 giriş
        "yetki geçidi: TF_GATE — jeton TTL aşımı (160244 ms)" ile BLOKE.
        Düzeltme: _mint_tf_gate_token artık self._now() (duvar saati)
        basar. Bağlar (yön+döngü+cutoff+intent), tek-kullanım ve cutoff-yaş
        bütçesi (600 sn, döngü başından) DEĞİŞMEDİ."""
        # döngü-başı now'un faz başlangıcından (T0) SONRA kalması için
        # saati ilerlet + markları tazele (üretimde döngü zaten faz içinde;
        # test_guard_token_ttl_expiry ile aynı mark-tazeleme deseni)
        self.clock.advance(300_000)
        now = self.clock()
        for s in self.ex.symbols:
            self.ex.set_mark(s, 100.0)
            self.lc.rm.update_mark(s, 100.0, now)
        stale_now = self.clock() - 160_000    # TTL (120s) aşmış bayat now
        cutoff = stale_now - 60_000           # kanıt döngü-başı kesitiyle uyumlu
        ev = tf3(1, 1, 1, "SC1", cutoff)
        recs = self.lc.try_entry(
            "ETHUSDT", 1, 100.0, T0 + 4 * 3600_000, stale_now,
            tf_evidence=ev, decision_cycle_id="SC1",
            decision_cutoff=cutoff)
        self.assertEqual(recs[0]["result"], "FILLED")
        self.assertTrue(self._entry_posts())   # POST fiziksel olarak çıktı

    # ---- mod sözleşmesi -----------------------------------------------------

    def test_off_mode_preserves_legacy_behavior(self):
        """OFF (YALNIZ test fabrikası): TF kapısı devrede DEĞİL — kanıt
        olmadan FILLED (eski suit senaryolarının davranış kanıtı)."""
        tmp = tempfile.TemporaryDirectory()
        try:
            lc = make_canary(tmp.name, self.ex)     # varsayılan OFF
            try:
                prime(lc)
                recs = lc.try_entry("ETHUSDT", 1, 100.0, T0 + 4 * 3600_000,
                                    self.clock())
                self.assertEqual(recs[0]["result"], "FILLED")
                self.assertNotIn("tf_gate", recs[0])
            finally:
                lc.stop()
        finally:
            tmp.cleanup()


class TFGateModeContractTests(unittest.TestCase):
    """Üretim varsayılanı + bilinmeyen mod reddi (canary_runner kanıtı)."""

    def test_live_canary_default_is_required(self):
        """LiveCanary tf_gate_mode GEÇMEZSE REQUIRED ile kurulur —
        canary_runner parametre geçirmediğinden ÜRETİM REQUIRED'dır
        (kapatma bayrağı üretimde YOK)."""
        import canary_live
        from canary_liquidation import (LiquidationModel,
                                        parse_leverage_brackets,
                                        POSITION_MODE_ONEWAY)
        tmp = tempfile.TemporaryDirectory()
        try:
            ex = FakeExchange()
            liq = LiquidationModel(
                brackets_by_symbol=parse_leverage_brackets(ex.brackets_raw),
                margin_modes=ex.margin_modes, leverages=ex.leverages,
                position_mode=POSITION_MODE_ONEWAY, wallet_usdt=ex.wallet)
            lc = canary_live.LiveCanary(
                os.path.join(tmp.name, "canary_live.db"), ex,
                symbols=ex.symbols, t0_ms=T0, filters=ex.filters,
                liq_model=liq, clock_ms=ex._clock, log_dir=tmp.name)
            try:
                self.assertEqual(lc.tf_gate_mode, TF_GATE_REQUIRED)
                self.assertTrue(lc._tf_gate_required())
            finally:
                lc.stop()
        finally:
            tmp.cleanup()

    def test_canary_runner_does_not_pass_tf_gate_mode(self):
        """Statik kaynak kanıtı: üretim kurulumu (canary_runner)
        tf_gate_mode ADI GEÇMEZ → LiveCanary varsayılanı (REQUIRED)
        yürürlüktedir; üretimde kapıyı kapatacak bayrak YOKTUR."""
        with open(RUNNER, encoding="utf-8") as f:
            src = f.read()
        self.assertIn("LiveCanary(", src)
        self.assertNotIn("tf_gate_mode", src)

    def test_make_canary_default_is_off(self):
        """Test fabrikası varsayılanı OFF (eski suit senaryoları) —
        REQUIRED senaryoları AÇIKÇA ister (bu dosyanın üst sınıfı)."""
        tmp = tempfile.TemporaryDirectory()
        try:
            ex = FakeExchange()
            lc = make_canary(tmp.name, ex)
            try:
                self.assertEqual(lc.tf_gate_mode, TF_GATE_OFF)
                self.assertFalse(lc._tf_gate_required())
            finally:
                lc.stop()
        finally:
            tmp.cleanup()

    def test_unknown_mode_rejected(self):
        """Bilinmeyen mod → ValueError (sessiz yok sayma YOK)."""
        tmp = tempfile.TemporaryDirectory()
        try:
            with self.assertRaises(ValueError):
                make_canary(tmp.name, tf_gate_mode="MAYBE")
        finally:
            tmp.cleanup()


if __name__ == "__main__":
    unittest.main()
