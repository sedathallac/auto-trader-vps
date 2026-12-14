"""P0 ULTRA 2026-12-14 (operatör Cumali, BÖLÜM B6) — BEŞ ZAMAN DİLİMİ
(5m+15m+1h+4h+1d) OYBİRLİK KAPISI HEDEFLİ KABUL TESTLERİ.

Operatör kuralı (BÖLÜM B2 — mutlak): LONG için 5m=15m=1h=4h=1d=LONG;
SHORT için beşi de SHORT. 4/5 çoğunluk YOK; eksik TF için telafi YOK;
3-TF fallback YOK; asimetrik hoşgörü YOK. Hiçbir yol (legacy / V2
adaptör / başka) B4'teki TEK ve MERKEZİ son kontrolü atlayamaz.

B6 senaryoları (12):
  S1   beş TF LONG → PASS
  S2   beş TF SHORT → PASS
  S3a  4 LONG + 4h çelişkisi → BLOCK
  S3b  4 LONG + 1d çelişkisi → BLOCK
  S4   herhangi TF NEUTRAL → BLOCK
  S5   TF kanıtı eksik (DATA_INSUFFICIENT) → BLOCK
  S6   TF verisi bayat (STALE) → BLOCK
  S7   günlük mum kapanmamışsa SON TAMAMLANMIŞ günlük mum kullanılır
  S8   legacy 3-TF denemesi → BLOCK (karma kapı YOK; v1 manifest RED)
  S9   V2/atlama denemesi → BLOCK (jeton yok → gönderim kapısı RED)
  S10  paralel ENTRY yarışı → TEK intent (jeton tek kullanım)
  S11  EXIT/STOP/REDUCE beşli ENTRY kapısından BAĞIMSIZ

Kanıt sözleşmesi: ENTRY yalnız FakeExchange.post_calls üzerinde kanıt
(gerçek Binance emri YOK — operatör B6 kuralı; ağ YOK; geçici DB).
"""
import os
import sys
import tempfile
import threading
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_entry_auth import EntryNotAuthorized                     # noqa: E402
from canary_tf_gate import (TF_5M, TF_15M, TF_1H, TF_4H, TF_1D,    # noqa: E402
                            TF_INTERVALS, INTERVAL_MS, make_tf_evidence,
                            tf_gate_token_key, TF_GATE_REQUIRED,
                            FIVE_TF_UNANIMOUS_PASS, FIVE_TF_UNANIMOUS_BLOCK,
                            TF_CONFLICT_CODE, TF_NEUTRAL_CODE,
                            TF_STALE_CODE, TF_DATA_INSUFFICIENT_CODE,
                            TF_WARMUP_INCOMPLETE_CODE,
                            TF_CANDLE_NOT_CLOSED_CODE,
                            TF_VERSION_MISMATCH_CODE)
from canary_tf_provider import TfEvidenceProvider, TfParamsError   # noqa: E402
from tests.blok28_1_fake import FakeExchange, FakeClock, make_canary, \
    prime                                                            # noqa: E402
from tests.test_tf_provider_20261210 import write_manifest, make_rows, \
    TEST_PARAMS                                                      # noqa: E402

T0B = 1_735_000_000_000
BAR = 4 * 3600 * 1000
# 4h hizalı ortak mum sınırı: beş TF'nin son TAMAMLANMIŞ mumu B'de kapanır
B = T0B + 60 * INTERVAL_MS[TF_4H]
NOW = B + 30_000
CUTOFF = B + 10_000
SYM = "ETHUSDT"


def tf5(dirs, cycle="SC1", cutoff=CUTOFF):
    """Beş TF kanıt seti — dirs: {tf: yön} (TAM UYUM varsayılanı +1)."""
    out = {}
    for tf in TF_INTERVALS:
        d = dirs.get(tf, 1)
        close = cutoff - 1_000
        out[tf] = make_tf_evidence(
            tf, d, close - INTERVAL_MS[tf], close, quality=80.0,
            signal_ts=cutoff, series_continuous=True,
            decision_cycle_id=cycle, decision_cutoff=cutoff)
    return out


def tf3_legacy(cycle="SC1", cutoff=CUTOFF):
    """YALNIZ üç TF'li (15m/1h/4h) legacy kanıt — beşli kapıda RED
    edilmek ÜZERE (S8)."""
    out = {}
    for tf in (TF_15M, TF_1H, TF_4H):
        close = cutoff - 1_000
        out[tf] = make_tf_evidence(
            tf, 1, close - INTERVAL_MS[tf], close, quality=80.0,
            signal_ts=cutoff, series_continuous=True,
            decision_cycle_id=cycle, decision_cutoff=cutoff)
    return out


class FiveTfUnanimousGateB6Tests(unittest.TestCase):
    """BÖLÜM B6 — 12 hedefli kabul senaryosu (REQUIRED mod)."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.clock.t = NOW
        self.ex = FakeExchange(clock_ms=self.clock)
        self.lc = make_canary(self.tmp.name, self.ex,
                              tf_gate_mode=TF_GATE_REQUIRED)
        prime(self.lc)
        self.manifest = write_manifest(self.tmp.name)
        # mark taze (risk kapısı >30s bayat markta fail-closed)
        for s in self.ex.symbols:
            self.ex.set_mark(s, 100.0)
            self.lc.rm.update_mark(s, 100.0, NOW)

    def tearDown(self):
        self.lc.stop()
        self.tmp.cleanup()

    # ---- yardımcılar -----------------------------------------------------

    def _entry_posts(self):
        return [c for c in self.ex.post_calls
                if c["method"] == "new_order" and not c["reduce_only"]]

    def _try(self, direction=1, evidence=None, cycle="SC1"):
        recs = self.lc.try_entry(
            SYM, direction, 100.0, T0B + BAR, NOW,
            tf_evidence=evidence, decision_cycle_id=cycle,
            decision_cutoff=CUTOFF)
        return recs[0]

    def _load_provider_rows(self, drift=0.5, unclosed_extra=None):
        """Beş TF kline verisi; unclosed_extra={(symbol,tf): n} verildiyse
        son n mum ŞİMDİDEN SONRA kapanır (kapanmamış mum senaryosu)."""
        for tf in TF_INTERVALS:
            n = TEST_PARAMS[tf]["min_bars"] + 6
            rows = make_rows(INTERVAL_MS[tf], n, boundary=B, drift=drift)
            extra = (unclosed_extra or {}).get(tf)
            if extra:
                for k in range(extra):
                    open_ts = B + k * INTERVAL_MS[tf]
                    c = 100.0 + drift * (n + k)
                    rows.append([open_ts, str(c), str(c), str(c), str(c),
                                 "1.0", open_ts + INTERVAL_MS[tf]])
            self.ex.kline_data_tf[(SYM, tf)] = rows

    def _attach_provider(self):
        self.lc.tf_evidence_provider = TfEvidenceProvider(
            self.ex.klines, self.manifest, extra_bars=2)

    # ---- S1/S2: beşli TAM uyum → PASS -------------------------------------

    def test_s1_bes_tf_long_pass(self):
        """S1: 5m=15m=1h=4h=1d=LONG + LONG adayı → FIVE_TF_UNANIMOUS_PASS,
        jeton basılır, FILLED; denetim kaydı BEŞ TF'yi taşır."""
        rec = self._try(1, evidence=tf5({}))
        self.assertEqual(rec["result"], "FILLED")
        self.assertEqual(rec["tf_gate"]["verdict"], FIVE_TF_UNANIMOUS_PASS)
        self.assertTrue(rec["tf_gate"]["ok"])
        self.assertEqual(rec["tf_gate"]["reason_codes"], [])
        self.assertEqual(len(self._entry_posts()), 1)
        audit = rec["tf_gate"]["audit"]
        self.assertEqual(sorted(audit["tf"]), sorted(TF_INTERVALS))
        for tf in TF_INTERVALS:
            self.assertEqual(audit["tf"][tf]["direction"], 1)

    def test_s2_bes_tf_short_pass(self):
        """S2: beşi de SHORT + SHORT adayı → PASS + FILLED."""
        rec = self._try(-1, evidence=tf5({tf: -1 for tf in TF_INTERVALS}))
        self.assertEqual(rec["result"], "FILLED")
        self.assertEqual(rec["tf_gate"]["verdict"], FIVE_TF_UNANIMOUS_PASS)
        self.assertEqual(len(self._entry_posts()), 1)

    # ---- S3: 4+1 çelişki → BLOCK (çoğunluk YOK) ---------------------------

    def test_s3a_dort_long_4h_celiskisi_block(self):
        """S3a: 4 TF LONG + 4h SHORT → BLOCK; kod TF_4H_CONFLICT; POST YOK."""
        rec = self._try(1, evidence=tf5({TF_4H: -1}))
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertEqual(rec["tf_gate"]["verdict"], FIVE_TF_UNANIMOUS_BLOCK)
        self.assertIn(TF_CONFLICT_CODE[TF_4H],
                      rec["tf_gate"]["reason_codes"])
        self.assertNotIn(TF_CONFLICT_CODE[TF_1H],
                         rec["tf_gate"]["reason_codes"],
                         "yalnız ÇELİŞEN TF kodlanmalı")
        self.assertEqual(self._entry_posts(), [])

    def test_s3b_dort_long_1d_celiskisi_block(self):
        """S3b: 4 TF LONG + 1d SHORT → BLOCK; kod TF_1D_CONFLICT; POST YOK."""
        rec = self._try(1, evidence=tf5({TF_1D: -1}))
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertIn(TF_CONFLICT_CODE[TF_1D],
                      rec["tf_gate"]["reason_codes"])
        self.assertEqual(self._entry_posts(), [])

    # ---- S4: NEUTRAL → BLOCK ----------------------------------------------

    def test_s4_notr_block(self):
        """S4: herhangi TF nötr → BLOCK; kod TF_NEUTRAL; 4/4 kalan TF
        uyumlu olsa bile (telafi YOK)."""
        rec = self._try(1, evidence=tf5({TF_15M: 0}))
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertIn(TF_NEUTRAL_CODE, rec["tf_gate"]["reason_codes"])
        self.assertEqual(self._entry_posts(), [])

    # ---- S5: DATA_INSUFFICIENT → BLOCK ------------------------------------

    def test_s5_kanit_eksik_block(self):
        """S5: 5m kanıtı HİÇ verilmedi (yalnız 4 TF) → BLOCK; kod
        TF_DATA_INSUFFICIENT; sağlayıcı da YOK (telafi/varsayım YOK)."""
        ev = tf5({})
        del ev[TF_5M]
        rec = self._try(1, evidence=ev)
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertIn(TF_DATA_INSUFFICIENT_CODE,
                      rec["tf_gate"]["reason_codes"])
        self.assertEqual(self._entry_posts(), [])

    def test_s5b_saglayici_hata_block(self):
        """S5b: sağlayıcı klines hatası → kanıt YOK → fail-closed BLOCK
        (kısmi kanıt KISMİ GEÇİŞ üretmez)."""
        self._load_provider_rows()
        self.ex.kline_data_tf[(SYM, TF_1D)] = RuntimeError("veri yok")
        self._attach_provider()
        rec = self._try(1, evidence=None)
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertFalse(rec["tf_gate"]["ok"])
        self.assertEqual(self._entry_posts(), [])

    # ---- S6: STALE → BLOCK --------------------------------------------------

    def test_s6_stale_block(self):
        """S6: 15m son mumu izin verilen yaşı aşmış → BLOCK; kod
        TF_STALE."""
        ev = tf5({})
        stale_close = NOW - (3 * INTERVAL_MS[TF_15M] + 60_000)
        ev[TF_15M]["bar_close_ts"] = stale_close
        ev[TF_15M]["bar_open_ts"] = stale_close - INTERVAL_MS[TF_15M]
        rec = self._try(1, evidence=ev)
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertIn(TF_STALE_CODE, rec["tf_gate"]["reason_codes"])
        self.assertEqual(self._entry_posts(), [])

    # ---- S7: kapanmamış günlük mum → SON TAMAMLANAN kullanılır --------------

    def test_s7_kapanmamis_gunluk_mum_son_tamamlanan(self):
        """S7: 1d serisinin son mumu HENÜZ kapanmadıysa (gün içi —
        Binance o anki oluşumda olan mumu son satır olarak döner) kanıt
        SON TAMAMLANMIŞ UTC günlük mumdan üretilir (kapanmamış mum asla
        kanıt OLMAZ); kapı beşli uyumla GEÇER."""
        self._load_provider_rows(unclosed_extra={TF_1D: 1})
        self._attach_provider()
        rec = self._try(1, evidence=None)
        self.assertEqual(rec["result"], "FILLED", rec)
        audit = rec["tf_gate"]["audit"]
        # 1d kanıtı B'de kapanan (son TAMAMLANMIŞ) mumdan — B+1g/B+2g'deki
        # kapanmamış mumlardan DEĞİL
        self.assertEqual(audit["tf"][TF_1D]["bar_close_ts"], B)
        self.assertEqual(len(self._entry_posts()), 1)

    # ---- S8: legacy 3-TF denemesi → BLOCK -----------------------------------

    def test_s8_legacy_uc_tf_kaniti_block(self):
        """S8a: 15m/1h/4h kanıtıyla (legacy üçlü) giriş denemesi →
        5m/1d eksik → BLOCK (3-TF fallback YOK)."""
        rec = self._try(1, evidence=tf3_legacy())
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertFalse(rec["tf_gate"]["ok"])
        codes = rec["tf_gate"]["reason_codes"]
        self.assertIn(TF_DATA_INSUFFICIENT_CODE, codes)
        self.assertEqual(self._entry_posts(), [])

    def test_s8b_v1_manifest_red(self):
        """S8b: v1 (üç-TF) parametre manifesti sürüm sözleşmesiyle RED —
        sağlayıcı KURULAMAZ (karma kapı fiziksel olarak mümkün DEĞİL)."""
        v1 = os.path.join(self.tmp.name, "v1_manifest.json")
        import json
        with open(v1, "w") as f:
            json.dump({"version": 1, "status": "FROZEN", "params":
                       {tf: TEST_PARAMS[tf]
                        for tf in (TF_15M, TF_1H, TF_4H)}}, f)
        with self.assertRaises(TfParamsError):
            TfEvidenceProvider(self.ex.klines, v1)

    # ---- S9: V2/atlama denemesi → BLOCK -------------------------------------

    def test_s9_hicbir_yol_kapiyi_atlamaz(self):
        """S9: try_entry zinciri atlanıp DOĞRUDAN gönderim kapısı
        çağrılırsa (legacy/V2/gelecek kod yolu fark ETMEZ) jetonsuz ENTRY
        POST fiziksel olarak ÇIKMAZ."""
        self._set_current_cycle("SC1")
        with self.assertRaises(EntryNotAuthorized) as cm:
            self.lc._submit_exchange_order(SYM, "BUY", "MARKET",
                                           quantity=0.5,
                                           client_order_id="C9A")
        self.assertEqual(cm.exception.code, "TF_GATE")
        # bayat döngü jetonuyla da RED (eski kanıt taşınmaz)
        self.lc._mint_tf_gate_token(SYM, 1, "SC0", CUTOFF, "C9B", NOW)
        self._set_current_cycle("SC1")
        with self.assertRaises(EntryNotAuthorized) as cm:
            self.lc._submit_exchange_order(SYM, "BUY", "MARKET",
                                           quantity=0.5,
                                           client_order_id="C9B")
        self.assertEqual(cm.exception.code, "TF_GATE")
        self.assertEqual(self._entry_posts(), [])

    # ---- S10: paralel ENTRY yarışı → TEK intent ------------------------------

    def test_s10_paralel_yaris_tek_intent(self):
        """S10: AYNI jetonla N paralel gönderim denemesi → tam olarak
        BİR POST (compare-and-delete tek kullanım); kalanı RED; kalıntı
        yok."""
        self.lc._mint_tf_gate_token(SYM, 1, "SC1", CUTOFF, "C10", NOW)
        self._set_current_cycle("SC1")
        n = 8
        results = [None] * n

        def worker(i):
            try:
                self.lc._submit_exchange_order(SYM, "BUY", "MARKET",
                                               quantity=0.5,
                                               client_order_id="C10")
                results[i] = "OK"
            except EntryNotAuthorized as e:
                results[i] = f"REJECTED:{e.code}"

        threads = [threading.Thread(target=worker, args=(i,))
                   for i in range(n)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=30)
        self.assertEqual(results.count("OK"), 1,
                         f"tam olarak BİR gönderim: {results}")
        self.assertEqual([r for r in results if r != "OK"],
                         ["REJECTED:TF_GATE"] * (n - 1))
        self.assertEqual(len(self._entry_posts()), 1)
        # jeton tüketildi — kalıntı yetki YOK
        self.assertFalse(self.lc._get_state(tf_gate_token_key(SYM)))

    # ---- S11: EXIT/STOP/REDUCE bağımsızlığı -----------------------------------

    def test_s11_exit_stop_reduce_bagimsiz(self):
        """S11: beşli kapı YALNIZ yeni ENTRY'ye uygulanır — REDUCE ve
        PROTECT (closePosition stop) sınıfı emirler jetonsuz da çıkar
        (EXIT/STOP/REDUCE/koruma zinciri kapıdan bağımsız)."""
        # önce geçerli beşli kanıtla BİR pozisyon aç (jeton tüketilir)
        rec = self._try(1, evidence=tf5({}))
        self.assertEqual(rec["result"], "FILLED", rec)
        self.assertFalse(self.lc._get_state(tf_gate_token_key(SYM)),
                         "ENTRY jetonu tüketilmiş olmalı")
        # jeton YOKKEN yeni ENTRY hâlâ bloke — kontrol amacı
        with self.assertRaises(EntryNotAuthorized):
            self.lc._submit_exchange_order(SYM, "BUY", "MARKET",
                                           quantity=0.5,
                                           client_order_id="C11A")
        # REDUCE: reduce-only çıkış — TF kapısına tabi DEĞİL
        self.lc._submit_exchange_order(SYM, "SELL", "MARKET",
                                       quantity=0.5, reduce_only=True,
                                       client_order_id="C11R")
        # PROTECT: closePosition stop emri — TF kapısına tabi DEĞİL
        self.lc._submit_exchange_order(
            SYM, "SELL", "STOP_MARKET", trigger_price=90.0,
            close_position=True, client_algo_id="C11P")
        posts = [c for c in self.ex.post_calls
                 if c["method"] in ("new_order", "new_algo_order")]
        kinds = {(c["method"], bool(c.get("reduce_only"))) for c in posts}
        self.assertIn(("new_order", True), kinds,
                      "REDUCE çıkış emri çıkmalı")
        self.assertIn("C11P",
                      [c.get("client_algo_id") for c in posts],
                      "PROTECT stop emri çıkmalı")
        # jeton YOKKEN yeni ENTRY POST'u ÇIKMAZ (kapı yalnız ENTRY'ye)
        self.assertEqual(len(self._entry_posts()), 1,
                         "yalnız ilk (yetkili) ENTRY POST çıkmalı")

    # ---- yardımcı: döngü anahtarı -------------------------------------------

    def _set_current_cycle(self, cycle):
        from canary_tf_gate import TF_GATE_CURRENT_CYCLE_KEY
        self.lc._set_state(TF_GATE_CURRENT_CYCLE_KEY, cycle)


class FiveTfGateContractPins(unittest.TestCase):
    """Sözleşme pin'leri — kod seviyesinde mutlak kurallar (B2)."""

    def test_no_majority_logic_behavioral(self):
        """B2 (davranışsal pin): 5 TF'den HER HANGİ BİRİ çelişirse —
        4/5 uyum DAHA — verdict BLOCK. Çoğunluk/weighted/telafi mantığı
        davranışta YOK (kaynak taraması değil, karar noktası kanıtı)."""
        from canary_tf_gate import evaluate_unanimous_direction, \
            TF_DIRECTION_LONG
        for conflict_tf in TF_INTERVALS:
            ev = tf5({conflict_tf: -1})
            v = evaluate_unanimous_direction(
                evidence_by_tf=ev, symbol=SYM, direction=TF_DIRECTION_LONG,
                now_ms=NOW, decision_cycle_id="SC1", decision_cutoff=CUTOFF)
            self.assertFalse(v["ok"],
                             f"4/5 uyum GEÇMEMELİ (çelişen: {conflict_tf})")
            self.assertEqual(v["verdict"], FIVE_TF_UNANIMOUS_BLOCK)
            self.assertIn(TF_CONFLICT_CODE[conflict_tf], v["reason_codes"])
        # TAM uyum → PASS (tek geçiş yolu)
        v = evaluate_unanimous_direction(
            evidence_by_tf=tf5({}), symbol=SYM, direction=TF_DIRECTION_LONG,
            now_ms=NOW, decision_cycle_id="SC1", decision_cutoff=CUTOFF)
        self.assertTrue(v["ok"])
        self.assertEqual(v["verdict"], FIVE_TF_UNANIMOUS_PASS)

    def test_bes_tf_sabitleri(self):
        self.assertEqual(TF_INTERVALS, (TF_5M, TF_15M, TF_1H, TF_4H, TF_1D))
        self.assertEqual(TF_CONFLICT_CODE[TF_5M], "TF_5M_CONFLICT")
        self.assertEqual(TF_CONFLICT_CODE[TF_15M], "TF_15M_CONFLICT")
        self.assertEqual(TF_CONFLICT_CODE[TF_1H], "TF_1H_CONFLICT")
        self.assertEqual(TF_CONFLICT_CODE[TF_4H], "TF_4H_CONFLICT")
        self.assertEqual(TF_CONFLICT_CODE[TF_1D], "TF_1D_CONFLICT")
        self.assertEqual(TF_NEUTRAL_CODE, "TF_NEUTRAL")
        self.assertEqual(TF_STALE_CODE, "TF_STALE")
        self.assertEqual(TF_DATA_INSUFFICIENT_CODE, "TF_DATA_INSUFFICIENT")
        self.assertEqual(TF_WARMUP_INCOMPLETE_CODE,
                         "TF_WARMUP_INCOMPLETE")
        self.assertEqual(TF_CANDLE_NOT_CLOSED_CODE, "TF_CANDLE_NOT_CLOSED")
        self.assertEqual(TF_VERSION_MISMATCH_CODE, "TF_VERSION_MISMATCH")


if __name__ == "__main__":
    unittest.main()
