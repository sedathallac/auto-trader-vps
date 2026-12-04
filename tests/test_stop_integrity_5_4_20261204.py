"""test_stop_integrity_5_4_20261204.py — AŞAMA 5.4 / STOP-LOSS, DİNAMİK
RİSK VE BORSADA POZİSYON KORUMA BÜTÜNLÜĞÜ.

Görev §6'nın 24 kesinti/hata senaryosu + §8'in bağımsız matematik
doğrulamaları + long/short simetri kanıtı. TÜM testler mock/fixture
ortamında (FakeExchange/FakeClock — AĞ ÇAĞRISI YOK, gerçek emir YOK).

SENARYO EŞLEMESİ (§6 no → bu dosyadaki test / mevcut kapsam):
  1  entry fill sonrası stop başarısız      → i4/i5 (ret kodları) +
                                               mevcut test_blok28_1_protection
  2  partial fill (stop gerçek qty'yı izler)→ i2
  3  stop POST timeout (uygulandı)          → i3 (P_PENDING → çözülme)
  4  stop POST UNKNOWN (uygulanmadı)        → mevcut test_blok28_1_outage
                                               (no_apply_timeouts), i3 aynı yol
  5  borsa kabul + DB kayıt başarısız        → mevcut test_blok28_1_outage
                                               (crash-window transaction)
  6  DB kaydı var / borsa emri yok          → i6 (yeniden yerleştirme)
  7  stop qty eksik (closePosition=toplar)  → i1 + i2
  8  stop qty fazla (closePosition=yeni açmaz) → i1 (quantity GÖNDERİLMEZ)
  9  stop emir kimliği kayıp                → mevcut test_actual_orderid_cas /
                                               test_algo_filled_verification
 10  duplicate stop                          → i10 (sabit cid idempotent;
                                               mevcut test_blok25_fc)
 11  exit sonrası eski stop kalması          → mevcut test_blok28_1_risk_exit
                                               (P_CLEANUP doğrulamalı iptal)
 12  cancel/replace başarısız                → mevcut test_blok28_1_outage
 13  restart'ta korumasızlık                 → mevcut startup_reconcile
                                               testleri + i6 (kayıp→yerleştir)
 14  LONG stop tetikleme                     → i12 (simetri kanıtı)
 15  SHORT stop tetikleme                    → i12 (simetri kanıtı)
 16  tick-size değişimi                      → i7 (yeni grid'de yeniden yerleşim)
 17  min qty/notional                        → mevcut test_dynamic_sizing_5_3
 18  mark/contract price farkı               → i1 (workingType=MARK_PRICE) + s8
 19  API -1003                               → i4
 20  API -2015                               → i5
 21  stale snapshot                          → mevcut test_blok25_fg_stale (F-g)
 22  stop fiyatı olmayan pozisyon            → i8 (tick yok → fail-closed) + s6
 23  NaN/Infinity stop                       → s3/s7/s12 (fail-closed)
 24  sizing/execution stop farkı             → i10 (sözleşme bağlama) +
                                               i11 (mismatch → çıkış) +
                                               i14 (giriş öncesi ön kontrol)
"""
import json
import sys
import tempfile
import unittest

sys.path.insert(0, "/home/reisfurkan/canary-costgate-5.1-20261204")

from canary_account_risk_gate import AccountRiskGate
from canary_dynamic_sizing import DynamicSizingParams
from canary_exchange import BinanceApiError
from canary_live import P_FAILED, P_PENDING, P_VERIFIED, SIZING_MODE_DYNAMIC
from canary_risk import MAX_POSITION_NET_LOSS
from canary_stop_risk import (
    ST_NO_BUDGET,
    ST_NOT_APPLICABLE,
    ST_TRIGGER_UNCOMPUTABLE,
    ST_WRONG_SIDE_OF_MARK,
    contract_tolerance_usdt,
    position_stop_budget,
    protection_usable_budget,
    stop_applicable,
    stop_loss_estimate,
    stop_trigger_price,
)
from tests.blok28_1_fake import (
    T0,
    FakeClock,
    FakeExchange,
    make_canary,
    prime,
    stop_trigger,
)
from tests.test_canary_account_adapter import FakeTransport
from tests.test_dynamic_sizing_5_3_20261204 import _flat_account_responses

BAR = 4 * 3600 * 1000
AGE_HUGE = 10 ** 15
ETH_TICK = 0.01


# =============================================================================
# BÖLÜM A — SAF MODÜL (canary_stop_risk): bağımsız matematik (§8)
# =============================================================================
class TestStopRiskPure(unittest.TestCase):
    """Formüller ELLE hesaplanmış örneklerle doğrulanır (§8: teorik zarar
    hesabı bağımsız matematiksel örneklerle)."""

    def test_s1_budget_formula_parity(self):
        """usable = budget − entry_comm − est_exit_comm + funding (birebir
        özgün _place_protection matematiği — elle):
        5 − 0.05 − 0.05 + 0.02 = 4.92."""
        r = protection_usable_budget(5.0, 0.05, 0.05, 0.02)
        self.assertTrue(r["ok"])
        self.assertAlmostEqual(r["usable"], 4.92, places=9)
        # ödenmiş funding zarara EKLENİR: 5 − 0.05 − 0.05 − 0.03 = 4.87
        r2 = protection_usable_budget(5.0, 0.05, 0.05, -0.03)
        self.assertTrue(r2["ok"])
        self.assertAlmostEqual(r2["usable"], 4.87, places=9)

    def test_s2_budget_no_budget_fail_closed(self):
        """Bütçe komisyon/funding'e gittiyse stop YERLEŞTİRİLEMEZ
        (fail-closed): 5 − 3 − 3 = −1."""
        r = protection_usable_budget(5.0, 3.0, 3.0, 0.0)
        self.assertFalse(r["ok"])
        self.assertTrue(r["reason"].startswith(ST_NO_BUDGET))

    def test_s3_budget_nan_inf_rejected(self):
        """Senaryo 23 — NaN/±Infinity girdi RED (Aşama 5.1 sözleşmesi)."""
        for bad in (float("nan"), float("inf"), float("-inf"), None, "5"):
            r = protection_usable_budget(bad, 0.05, 0.05, 0.0)
            self.assertFalse(r["ok"], bad)
            r2 = protection_usable_budget(5.0, bad, 0.05, 0.0)
            self.assertFalse(r2["ok"], bad)

    def test_s4_trigger_long_math(self):
        """LONG trigger — elle: dist = 4.92/0.99 = 4.969697;
        raw = 100 − 4.969697 = 95.030303; toward_entry ceil(tick 0.01)
        → 95.04 (loss KÜÇÜLÜR: 0.99×4.96 = 4.9104 ≤ 4.92)."""
        r = stop_trigger_price(1, 100.0, 4.92, 0.99, ETH_TICK)
        self.assertTrue(r["ok"], r)
        self.assertAlmostEqual(r["dist"], 4.9696969697, places=9)
        self.assertAlmostEqual(r["raw"], 95.0303030303, places=9)
        self.assertAlmostEqual(r["trigger"], 95.04, places=9)
        self.assertLessEqual(0.99 * (100.0 - r["trigger"]), 4.92)

    def test_s5_trigger_short_symmetry(self):
        """SHORT trigger — ayna: raw = 100 + 4.969697 = 104.969697;
        toward_entry floor(tick 0.01) → 104.96 (loss yine KÜÇÜLÜR)."""
        r = stop_trigger_price(-1, 100.0, 4.92, 0.99, ETH_TICK)
        self.assertTrue(r["ok"], r)
        self.assertAlmostEqual(r["trigger"], 104.96, places=9)
        self.assertLessEqual(0.99 * (r["trigger"] - 100.0), 4.92)

    def test_s6_trigger_tick_missing_fails_closed(self):
        """Senaryo 22 — tick yok/0 → trigger HESAPLANAMAZ (uydurma tick
        YOK); qty/entry/usable geçersiz de aynı yol."""
        for tick in (None, 0, -0.01, float("nan")):
            r = stop_trigger_price(1, 100.0, 4.92, 0.99, tick)
            self.assertFalse(r["ok"], tick)
            self.assertTrue(r["reason"].startswith(ST_TRIGGER_UNCOMPUTABLE),
                            r["reason"])
        for qty in (0, -1, float("nan")):
            r = stop_trigger_price(1, 100.0, 4.92, qty, ETH_TICK)
            self.assertFalse(r["ok"], qty)

    def test_s7_trigger_nan_inf_rejected(self):
        """Senaryo 23 — NaN/±inf entry/usable → RED."""
        r = stop_trigger_price(1, float("nan"), 4.92, 0.99, ETH_TICK)
        self.assertFalse(r["ok"])
        r2 = stop_trigger_price(1, 100.0, float("inf"), 0.99, ETH_TICK)
        self.assertFalse(r2["ok"])
        r3 = stop_trigger_price(0, 100.0, 4.92, 0.99, ETH_TICK)
        self.assertFalse(r3["ok"])

    def test_s8_stop_applicable_sides(self):
        """Senaryo 18 — LONG trigger<mark, SHORT trigger>mark; mark yok →
        kanıt YOK (ST_NOT_APPLICABLE)."""
        self.assertTrue(stop_applicable(1, 100.0, 95.0, 99.0)["ok"])
        self.assertFalse(stop_applicable(1, 100.0, 95.0, 94.0)["ok"])
        self.assertTrue(stop_applicable(-1, 100.0, 105.0, 101.0)["ok"])
        r = stop_applicable(-1, 100.0, 105.0, 106.0)
        self.assertFalse(r["ok"])
        self.assertTrue(r["reason"].startswith(ST_WRONG_SIDE_OF_MARK))
        r2 = stop_applicable(1, 100.0, 95.0, None)
        self.assertFalse(r2["ok"])
        self.assertTrue(r2["reason"].startswith(ST_NOT_APPLICABLE))

    def test_s9_stop_loss_estimate_long_math(self):
        """§8 bağımsız matematik — LONG: qty=2, entry=50, trigger=48,
        comm 0.1+0.1, funding +0.05 → fiyat riski 2×2=4; maliyet
        0.1+0.1−0.05=0.15; TOPLAM 4.15."""
        r = stop_loss_estimate(1, 2.0, 50.0, 48.0, 0.1, 0.1, 0.05)
        self.assertTrue(r["ok"], r)
        self.assertAlmostEqual(r["price_risk_usdt"], 4.0, places=9)
        self.assertAlmostEqual(r["costs_usdt"], 0.15, places=9)
        self.assertAlmostEqual(r["loss_usdt"], 4.15, places=9)

    def test_s10_stop_loss_estimate_short_math(self):
        """§8 bağımsız matematik — SHORT: qty=3, entry=20, trigger=21.5,
        comm 0.06+0.06, funding ÖDENMİŞ −0.02 → fiyat riski 3×1.5=4.5;
        maliyet 0.06+0.06+0.02=0.14; TOPLAM 4.64."""
        r = stop_loss_estimate(-1, 3.0, 20.0, 21.5, 0.06, 0.06, -0.02)
        self.assertTrue(r["ok"], r)
        self.assertAlmostEqual(r["price_risk_usdt"], 4.5, places=9)
        self.assertAlmostEqual(r["costs_usdt"], 0.14, places=9)
        self.assertAlmostEqual(r["loss_usdt"], 4.64, places=9)

    def test_s11_long_short_symmetry_proof(self):
        """§8 simetri kanıtı — aynı büyüklükler AYNA yönlerde ÖZDEŞ kayıp
        üretir (yön yalnız işareti değiştirir, kayıp fonksiyonu çifttir)."""
        long_r = stop_loss_estimate(1, 3.0, 20.0, 18.5, 0.06, 0.06, -0.02)
        short_r = stop_loss_estimate(-1, 3.0, 20.0, 21.5, 0.06, 0.06, -0.02)
        self.assertTrue(long_r["ok"] and short_r["ok"])
        self.assertAlmostEqual(long_r["loss_usdt"], short_r["loss_usdt"],
                               places=12)
        self.assertAlmostEqual(long_r["loss_usdt"], 4.64, places=9)

    def test_s12_position_stop_budget_modes(self):
        """FIXED (yok/None/geçersiz) → MAX_POSITION_NET_LOSS; geçerli
        dinamik değer → kendisi; >5 / NaN / ≤0 → hard sınıra düş."""
        self.assertEqual(position_stop_budget({}), MAX_POSITION_NET_LOSS)
        self.assertEqual(position_stop_budget({"stop_risk_usdt": None}),
                         MAX_POSITION_NET_LOSS)
        self.assertAlmostEqual(position_stop_budget({"stop_risk_usdt": 3.07}),
                               3.07, places=9)
        self.assertEqual(position_stop_budget({"stop_risk_usdt": 7.0}),
                         MAX_POSITION_NET_LOSS)     # hard sınır AŞILMAZ
        self.assertEqual(position_stop_budget({"stop_risk_usdt": float("nan")}),
                         MAX_POSITION_NET_LOSS)
        self.assertEqual(position_stop_budget({"stop_risk_usdt": 0.0}),
                         MAX_POSITION_NET_LOSS)
        self.assertEqual(position_stop_budget(None), MAX_POSITION_NET_LOSS)

    def test_s13_contract_tolerance(self):
        """Tolerans = tick×qty (toward_entry yuvarlamasının KANITLI üst
        sınırı); geçersiz girdi → None (fail-closed çağıran)."""
        self.assertAlmostEqual(contract_tolerance_usdt(0.99, ETH_TICK),
                               0.0099, delta=1e-8)
        self.assertIsNone(contract_tolerance_usdt(0.99, None))
        self.assertIsNone(contract_tolerance_usdt(0.99, 0))
        self.assertIsNone(contract_tolerance_usdt(-1, ETH_TICK))


# =============================================================================
# BÖLÜM B — ENTEGRASYON (FakeExchange; gerçek emir YOK)
# =============================================================================
class StopIntegrityBase(unittest.TestCase):
    """Ortak harness: FLIP_ONLY canary + ısınma + taze marklar."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.lc = make_canary(self.tmp.name, self.ex)
        prime(self.lc)

    def tearDown(self):
        self.lc.stop()
        self.tmp.cleanup()

    def _warmup(self, now, bars=200):
        kl = {s: [(now - bars * BAR + i * BAR, 100.0, 30.0 - 0.1 * i, 1.0)
                  for i in range(bars)] for s in self.ex.symbols}
        return self.lc.strategy_tick(now_ms=now, klines_by_sym=kl)

    def _fresh_marks(self, now, px=100.0):
        self.clock.t = now
        for s in self.ex.symbols:
            self.ex.set_mark(s, px)
            self.lc.rm.update_mark(s, px, now)

    def _open(self, now, direction=1, symbol="ETHUSDT", stop_pct=None):
        recs = self.lc.try_entry(symbol, direction, 100.0, T0 + BAR, now,
                                 stop_pct=stop_pct)
        return recs[0]

    def _protection_order(self, pos_id):
        cid = f"C281P{pos_id}"
        o = self.lc._order_row(cid)
        self.assertIsNotNone(o, cid)
        return cid, (json.loads(o["params"]) if o.get("params") else {})

    def _dynamic_setup(self):
        g = AccountRiskGate(
            FakeTransport(_flat_account_responses()),
            brackets_by_symbol=self.lc.liq.brackets,
            max_age_ms=AGE_HUGE, margin_buffer_usdt=50.0,
            clock_ms=self.clock)
        self.lc.rm.account_gate = g
        self.lc._set_state("sizing_mode", SIZING_MODE_DYNAMIC)
        self.lc.sizing_params = DynamicSizingParams(0.004, 0.008, AGE_HUGE,
                                                    2.0)

    def _events(self, kind):
        rows = self.lc._db_execute(
            "SELECT detail FROM risk_events WHERE kind=?", (kind,)).fetchall()
        return [r[0] for r in rows]


class TestProtectionOrderContract(StopIntegrityBase):

    def test_i1_protection_post_contract(self):
        """Senaryo 7/8/18 — koruma emri SÖZLEŞMESİ: STOP_MARKET +
        closePosition=true (quantity VE reduceOnly GÖNDERİLMEZ — eksik/fazla
        qty imkânsız, yanlışlıkla yeni pozisyon AÇILAMAZ) +
        workingType=MARK_PRICE (mark/contract farkı — tetik mark'tan)."""
        now = T0 + 2 * BAR
        self._warmup(now)
        self._fresh_marks(now)
        rec = self._open(now)
        self.assertEqual(rec["result"], "FILLED")
        pos_id = rec["pos_id"]
        posts = [p for p in self.ex.post_calls
                 if p["method"] == "new_algo_order"]
        self.assertEqual(len(posts), 1)
        p = posts[0]
        self.assertEqual(p["symbol"], "ETHUSDT")
        self.assertEqual(p["side"], "SELL")          # LONG kapanışı
        algo = self.ex.algos[f"C281P{pos_id}"]
        self.assertEqual(algo["type"], "STOP_MARKET")
        self.assertEqual(algo["workingType"], "MARK_PRICE")
        self.assertEqual(algo["closePosition"], "true")
        # quantity/reduceOnly hiç gönderilmedi (closePosition çelişkisi -
        # FakeExchange -1106 reddederdi)
        self.assertNotIn("quantity", algo)
        self.assertNotIn("reduceOnly", algo)

    def test_i2_stop_follows_actual_qty(self):
        """Senaryo 2 — pozisyon miktarı değişse (partial/ek kapanış)
        closePosition=true stop TÜM GERÇEK pozisyonu kapatır; eksik/fazla
        kalma YOK."""
        now = T0 + 2 * BAR
        self._warmup(now)
        self._fresh_marks(now)
        rec = self._open(now)
        pos_id = rec["pos_id"]
        trig = stop_trigger(self.ex, pos_id)
        # pozisyonun bir kısmı başka yolla kapandı (0.99 → 0.40)
        self.ex.set_position("ETHUSDT", 0.40, entry_px=100.0)
        self.ex.auto_trigger = True
        self.ex.set_mark("ETHUSDT", trig - 1.0)      # tetik geçildi
        self.assertEqual(self.ex.positions["ETHUSDT"]["positionAmt"], 0.0)
        self.assertEqual(self.ex.algos[f"C281P{pos_id}"]["status"],
                         "TRIGGERED")
        # tetik fill fiyatı = trigger (slippage'siz fake)
        self.assertAlmostEqual(float(self.ex.trades[-1]["price"]), trig,
                               places=9)

    def test_i3_timeout_unknown_then_resolved(self):
        """Senaryo 3 — stop POST timeout (UYGULANDI + UnknownResult) →
        P_PENDING; çözümleme döngüsü sorguyla doğrular → P_VERIFIED."""
        now = T0 + 2 * BAR
        self._warmup(now)
        self._fresh_marks(now)
        self.ex.timeout_client_ids.add("C281P1")     # ilk pozisyon pos_id=1
        rec = self._open(now)
        self.assertEqual(rec["result"], "FILLED")
        self.assertEqual(rec["protection"]["status"], P_PENDING)
        lp = self.lc._live_pos_row(1)
        self.assertEqual(lp["protection_status"], P_PENDING)
        # çözümleme: sonraki risk tick (30s cadence) doğrular
        now2 = now + 31_000
        self._fresh_marks(now2)
        self.lc.risk_tick(now2)
        lp2 = self.lc._live_pos_row(1)
        self.assertEqual(lp2["protection_status"], P_VERIFIED)

    def test_i4_api_1003_rejected_exits(self):
        """Senaryo 19 — API -1003 (rate limit) → P_FAILED + risk çıkışı
        (kontrolsüz retry YOK)."""
        now = T0 + 2 * BAR
        self._warmup(now)
        self._fresh_marks(now)
        self.ex.algo_fail["C281P1"] = BinanceApiError(-1003,
                                                      "Too many requests.")
        rec = self._open(now)
        self.assertEqual(rec["protection"]["status"], P_FAILED)
        self.assertEqual(rec["protection"]["code"], -1003)
        lp = self.lc._live_pos_row(1)
        self.assertIsNotNone(lp["exit_client_id"])   # acil çıkış başladı
        self.assertEqual(lp["exit_reason"], "PROTECTION_-1003")
        self.assertNotEqual(lp["protection_status"], P_VERIFIED)

    def test_i5_api_2015_rejected_exits(self):
        """Senaryo 20 — API -2015 (yetki) → P_FAILED + risk çıkışı."""
        now = T0 + 2 * BAR
        self._warmup(now)
        self._fresh_marks(now)
        self.ex.algo_fail["C281P1"] = BinanceApiError(-2015,
                                                      "Invalid API-key.")
        rec = self._open(now)
        self.assertEqual(rec["protection"]["status"], P_FAILED)
        lp = self.lc._live_pos_row(1)
        self.assertIsNotNone(lp["exit_client_id"])
        self.assertEqual(lp["exit_reason"], "PROTECTION_-2015")

    def test_i6_lost_stop_replaced(self):
        """Senaryo 6/13 — borsada stop YOK + pozisyon AÇIK → 30s
        doğrulama cadence'ında YENİDEN yerleştirilir (taze positionRisk)."""
        now = T0 + 2 * BAR
        self._warmup(now)
        self._fresh_marks(now)
        rec = self._open(now)
        pos_id = rec["pos_id"]
        self.assertEqual(self.lc._live_pos_row(pos_id)["protection_status"],
                         P_VERIFIED)
        del self.ex.algos[f"C281P{pos_id}"]          # borsa tarafında kayıp
        now2 = now + 31_000
        self._fresh_marks(now2)
        self.lc.risk_tick(now2)
        # yeniden yerleşti + doğrulandı (aynı cid — idempotent, senaryo 10)
        self.assertIn(f"C281P{pos_id}", self.ex.algos)
        self.assertEqual(self.lc._live_pos_row(pos_id)["protection_status"],
                         P_VERIFIED)

    def test_i7_tick_size_change_regrid(self):
        """Senaryo 16 — tickSize değişirse yeniden yerleşen stop YENİ
        grid'e oturur (eski gridde kalmaz)."""
        now = T0 + 2 * BAR
        self._warmup(now)
        self._fresh_marks(now)
        rec = self._open(now)
        pos_id = rec["pos_id"]
        del self.ex.algos[f"C281P{pos_id}"]
        # operatör/borsa filtresi değişikliği: tick 0.01 → 0.05
        # (iç sözlük KOPYALANIR — REAL_FILTERS modül-seviyesinde paylaşılır)
        self.ex.filters["ETHUSDT"] = {**self.ex.filters["ETHUSDT"],
                                      "tickSize": "0.05"}
        now2 = now + 31_000
        self._fresh_marks(now2)
        self.lc.risk_tick(now2)
        self.assertIn(f"C281P{pos_id}", self.ex.algos)
        trig = float(self.ex.algos[f"C281P{pos_id}"]["triggerPrice"])
        self.assertAlmostEqual(trig / 0.05, round(trig / 0.05), places=7)
        self.assertEqual(self.lc._live_pos_row(pos_id)["protection_status"],
                         P_VERIFIED)

    def test_i8_missing_tick_fails_closed(self):
        """Senaryo 22 — tickSize YOK → stop fiyatı HESAPLANAMAZ →
        fail-closed (uydurma tick YOK) → PROTECTION_LOST çıkışı."""
        now = T0 + 2 * BAR
        self._warmup(now)
        self._fresh_marks(now)
        rec = self._open(now)
        pos_id = rec["pos_id"]
        del self.ex.algos[f"C281P{pos_id}"]
        self.ex.filters["ETHUSDT"] = {**self.ex.filters["ETHUSDT"],
                                      "tickSize": None}
        now2 = now + 31_000
        self._fresh_marks(now2)
        self.lc.risk_tick(now2)
        lp = self.lc._live_pos_row(pos_id)
        # P_FAILED → acil çıkış → temizlik zinciri anında tamamlanabilir
        # (fake MARKET anında dolar) — NİHAİ kanıt: çıkış başladı + nedeni
        self.assertIsNotNone(lp["exit_client_id"])
        self.assertEqual(lp["exit_reason"], "STOP_FIYATI_HESAPLANAMADI")
        self.assertNotEqual(lp["protection_status"], P_VERIFIED)

    def test_i9_fixed_mode_budget_is_canonical_five(self):
        """FIXED mod — stop_risk_usdt YOK; koruma bütçesi MAX_POSITION_NET_
        LOSS (önceki davranış); yerleşen trigger sözleşmeyi tutar
        (bağımsız yeniden hesap: kayıp ≤ bütçe + tick×qty)."""
        now = T0 + 2 * BAR
        self._warmup(now)
        self._fresh_marks(now)
        rec = self._open(now)
        pos_id = rec["pos_id"]
        pos = self.lc.rm._pos(pos_id)
        self.assertIsNone(pos["stop_risk_usdt"])
        cid, want = self._protection_order(pos_id)
        self.assertAlmostEqual(want["stopBudget"], MAX_POSITION_NET_LOSS,
                               places=9)
        trig = float(self.ex.algos[cid]["triggerPrice"])
        est = stop_loss_estimate(pos["direction"], want["contractQty"],
                                 pos["entry_px"], trig, want["entryComm"],
                                 want["estExitComm"],
                                 want.get("fundingAtPlace") or 0)
        self.assertTrue(est["ok"], est)
        tol = contract_tolerance_usdt(want["contractQty"],
                                      want["tickSize"])
        self.assertLessEqual(est["loss_usdt"],
                             want["stopBudget"] + tol + 1e-9)

    def test_i15_stop_budget_exhausted_exits(self):
        """§3 fail-closed — bütçe komisyonlara gittiyse (yüksek komisyon
        oranı: 5 − 4.95 − 4.95 < 0) stop YERLEŞTİRİLEMEZ → STOP_BUDGET_YOK
        + anında risk çıkışı."""
        now = T0 + 2 * BAR
        self._warmup(now)
        self._fresh_marks(now)
        self.ex.commission_rate = 0.05               # %5 → usable < 0
        rec = self._open(now)
        self.assertEqual(rec["protection"]["status"], P_FAILED)
        self.assertIn("ST_NO_BUDGET", rec["protection"].get("note", ""))
        lp = self.lc._live_pos_row(1)
        self.assertIsNotNone(lp["exit_client_id"])


class TestDynamicContractBinding(StopIntegrityBase):
    """Senaryo 24 — sizing ↔ execution TEK stop sözleşmesi."""

    def test_i10_dynamic_mode_binds_contract(self):
        """Dinamik mod: effective_risk → positions.stop_risk_usdt → koruma
        bütçesi (≤5 hard sınır); echo trigger bağımsız yeniden hesapla
        kayıp ≤ bütçe + tolerans; doğrulama GEÇER."""
        self._dynamic_setup()
        now = T0 + 2 * BAR
        self._warmup(now)
        self._fresh_marks(now)
        rec = self._open(now, stop_pct=4.0)
        self.assertEqual(rec["result"], "FILLED", rec.get("blockers"))
        pos_id = rec["pos_id"]
        eff = rec["dynamic_sizing"]["effective_risk_usdt"]
        self.assertIsNotNone(eff)
        self.assertLessEqual(eff, MAX_POSITION_NET_LOSS)   # motor hard cap
        pos = self.lc.rm._pos(pos_id)
        self.assertAlmostEqual(pos["stop_risk_usdt"],
                               min(eff, MAX_POSITION_NET_LOSS), places=9)
        cid, want = self._protection_order(pos_id)
        self.assertAlmostEqual(want["stopBudget"],
                               pos["stop_risk_usdt"], places=9)
        # bağımsız yeniden hesap (senaryo 24: teorik = fiili)
        trig = float(self.ex.algos[cid]["triggerPrice"])
        est = stop_loss_estimate(pos["direction"], want["contractQty"],
                                 pos["entry_px"], trig, want["entryComm"],
                                 want["estExitComm"],
                                 want.get("fundingAtPlace") or 0)
        self.assertTrue(est["ok"], est)
        tol = contract_tolerance_usdt(want["contractQty"], want["tickSize"])
        self.assertLessEqual(est["loss_usdt"], want["stopBudget"] + tol)
        # koruma stop'u sigma stop'undan DAAR olabilir ama ASLA sözleşme
        # riskinden GENİŞ değildir (tutarlılık yönü)
        self.assertTrue(self.lc._verify_protection_order(pos_id, cid))
        self.assertEqual(self.lc._live_pos_row(pos_id)["protection_status"],
                         P_VERIFIED)

    def test_i11_contract_mismatch_fails_closed(self):
        """Senaryo 24 — yerleşen stop sözleşme riskini AŞIYORsa (burada:
        kayıt bütçesi bozuldu) doğrulama BAŞARISIZ → STOP_CONTRACT_MISMATCH
        alarmı + P_FAILED + risk çıkışı (fail-closed, §7)."""
        self._dynamic_setup()
        now = T0 + 2 * BAR
        self._warmup(now)
        self._fresh_marks(now)
        rec = self._open(now, stop_pct=4.0)
        pos_id = rec["pos_id"]
        cid, want = self._protection_order(pos_id)
        self.assertTrue(self.lc._verify_protection_order(pos_id, cid))
        # SÖZLEŞME BOZULMASI enjeksiyonu: bütçe kaydı küçültülür →
        # yerleşen trigger'ın taşıdığı kayıp sözleşmeyi aşıyor
        want["stopBudget"] = 0.01
        self.lc._db_execute(
            "UPDATE live_orders SET params=? WHERE client_id=?",
            (json.dumps(want), cid))
        self.lc.db.commit()
        self.assertFalse(self.lc._verify_protection_order(pos_id, cid))
        self.assertGreaterEqual(len(self._events("STOP_CONTRACT_MISMATCH")),
                                1)
        lp = self.lc._live_pos_row(pos_id)
        self.assertIsNotNone(lp["exit_client_id"])
        self.assertEqual(lp["exit_reason"], "STOP_CONTRACT_MISMATCH")
        self.assertNotEqual(lp["protection_status"], P_VERIFIED)

    def test_i14_precheck_blocks_wrong_side_mark(self):
        """Senaryo 24 (giriş öncesi) — sigma stop mesafesi mark'ın yanlış
        tarafındaysa pozisyon AÇMA kararı ENGELLENİR (fill-sonrası acil
        çıkış maliyetinden önce)."""
        self._dynamic_setup()
        now = T0 + 2 * BAR
        self._warmup(now)
        # mark 95 → LONG stop tahmini 96 (=100×(1−%4)) mark'ın ÜSTÜNDE
        self._fresh_marks(now, px=95.0)
        rec = self._open(now, stop_pct=4.0)
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertTrue(any(b.startswith("STOP_PRECHECK")
                            for b in rec["blockers"]), rec["blockers"])
        self.assertEqual(self.ex.orders, {})         # emir HİÇ gönderilmedi
        self.assertEqual(self.lc.rm.open_positions(), [])

    def test_i13_held_stop_through_risk_labels(self):
        """§4 — held risk: koruma trigger'ından stop-through tahmini
        (protection_trigger etiketi); bağlam yoksa konservatif bütçe
        (budget_fallback etiketi — risk SIFIR SAYILMAZ)."""
        now = T0 + 2 * BAR
        self._warmup(now)
        self._fresh_marks(now)
        rec = self._open(now)
        pos = self.lc.rm._pos(rec["pos_id"])
        r1, note1 = self.lc._held_stop_through_risk(pos)
        self.assertEqual(note1, "protection_trigger")
        self.assertGreater(r1, 0)
        self.assertLessEqual(r1, MAX_POSITION_NET_LOSS
                             + contract_tolerance_usdt(0.99, ETH_TICK))
        # bağlamı boz → konservatif fallback
        cid, _ = self._protection_order(rec["pos_id"])
        self.lc._db_execute(
            "UPDATE live_orders SET params='{}' WHERE client_id=?", (cid,))
        self.lc.db.commit()
        r2, note2 = self.lc._held_stop_through_risk(pos)
        self.assertEqual(note2, "budget_fallback(konservatif ust sinir)")
        self.assertAlmostEqual(r2, MAX_POSITION_NET_LOSS, places=9)


class TestLongShortStopSymmetry(StopIntegrityBase):
    """Senaryo 14/15 + §8 — long/short tetikleme simetrisi (entegrasyon).

    Her yön TEMİZ bir örnekte (ayrı FakeExchange/canary) ölçülür: giriş →
    doğrulanmış koruma → mark'ı trigger'a götür → borsa stop'u pozisyonu
    kapatır → yerleşim bağlamından stop-through kayıp bağımsız hesaplanır."""

    def _scenario(self, direction):
        tmp = tempfile.TemporaryDirectory()
        try:
            clock = FakeClock()
            ex = FakeExchange(clock_ms=clock)
            lc = make_canary(tmp.name, ex)
            prime(lc)
            now = T0 + 2 * BAR
            kl = {s: [(now - 200 * BAR + i * BAR, 100.0, 30.0 - 0.1 * i, 1.0)
                      for i in range(200)] for s in ex.symbols}
            lc.strategy_tick(now_ms=now, klines_by_sym=kl)
            clock.t = now
            for s in ex.symbols:
                ex.set_mark(s, 100.0)
                lc.rm.update_mark(s, 100.0, now)
            rec = lc.try_entry("ETHUSDT", direction, 100.0, T0 + BAR,
                               now)[0]
            self.assertEqual(rec["result"], "FILLED", rec.get("blockers"))
            pid = rec["pos_id"]
            trig = stop_trigger(ex, pid)
            ex.auto_trigger = True
            ex.set_mark("ETHUSDT",
                        trig - 1.0 if direction > 0 else trig + 1.0)
            self.assertEqual(ex.positions["ETHUSDT"]["positionAmt"], 0.0)
            self.assertEqual(ex.algos[f"C281P{pid}"]["status"], "TRIGGERED")
            o = lc._order_row(f"C281P{pid}")
            w = json.loads(o["params"])
            est = stop_loss_estimate(direction, w["contractQty"],
                                     lc.rm._pos(pid)["entry_px"], trig,
                                     w["entryComm"], w["estExitComm"],
                                     w.get("fundingAtPlace") or 0)
            self.assertTrue(est["ok"], est)
            return (est["loss_usdt"], w["stopBudget"],
                    contract_tolerance_usdt(w["contractQty"], w["tickSize"]))
        finally:
            lc.stop()
            tmp.cleanup()

    def test_i12_long_short_symmetry_integration(self):
        """LONG ve SHORT koruma stop'ları ÖZDEŞ sözleşme riski taşır:
        her ikisinde stop-through kayıp = bütçe (tolerans içinde) ve
        yönler arası fark yalnız yuvarlama kadardır (simetri kanıtı)."""
        loss_l, budget_l, tol_l = self._scenario(1)
        loss_s, budget_s, tol_s = self._scenario(-1)
        # her yön kendi bütçesini tolerans içinde taşır
        self.assertLessEqual(loss_l, budget_l + tol_l)
        self.assertLessEqual(loss_s, budget_s + tol_s)
        self.assertGreaterEqual(loss_l, budget_l - tol_l)
        self.assertGreaterEqual(loss_s, budget_s - tol_s)
        # yönler arası fark yalnız yuvarlama (tick×qty)
        self.assertLessEqual(abs(loss_l - loss_s), max(tol_l, tol_s) + 1e-9)
        self.assertAlmostEqual(budget_l, budget_s, places=9)


if __name__ == "__main__":
    unittest.main()
