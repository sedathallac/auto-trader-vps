"""AŞAMA 5.3 (2026-12-04) — dinamik pozisyon büyüklüğü ve portföy risk
motoru testleri (görev §6 senaryo bataryası + §7 muhasebe entegrasyonu).

GÖREV §6 SENARYO EŞLEMESİ (22 madde — sırasıyla):
  1-2   düşük/yüksek equity           → test_03, test_04 (ölçekleme)
  3-4   dar/geniş stop                 → test_05, test_06
  5-6   yüksek/düşük volatilite        → test_07 (sigma→stop hattı),
                                         test_05 dar stop varyantı
  7     yüksek spread                  → test_08
  8     yüksek slippage                → test_09 (maliyet tek-kez sözleşmesi)
  9     funding yükselmesi             → test_10
  10    düşük sinyal güvenilirliği     → test_11, test_12 (yalnız kesinti)
  11    geniş güven aralığı            → test_13 (gerçek OOS kalibrasyonu)
  12    yüksek korelasyonlu pozisyonlar→ test_14, test_15, test_16
  13    marj yetersizliği              → test_18
  14    min notional                   → test_19
  15    step/tick size                 → test_20
  16    stale equity                   → test_21
  17    eksik stop fiyatı              → test_22
  18    stop doğrulanamaması           → test_22 (geçersiz stop)
  19    NaN/Infinity                   → test_23
  20    aynı sermaye farklı koşullar   → test_04 (üç farklı notional)
  21    aynı bütçe farklı stop         → test_06
  22    kalan portföy bütçesi azalması → test_24
  Ek    likidasyon mesafesi            → test_25 (çok yakın), test_26
        (likide edilemez = güvenli geçiş — üretim cross koşulu)
  Ek    parametre fail-closed (§5)     → test_01, test_02, test_32

KANIT İDDİASI (görev §6): pozisyon büyüklüğü aynı sabit USDT miktarını
her koşulda ÜRETMEZ — risk bütçesi, stop mesafesi, maliyet, kanıt gücü,
korelasyon ve kalan portföy bütçesine mantıksal olarak uyar.

Entegrasyon (FakeExchange + FakeTransport — ağ çağrısı YOK, gerçek emir
YOK): varsayılan mod davranışı DEĞİŞMEZ; DYNAMIC_RISK yalnız operatör
onayıyla (canary_state) + operatör env parametreleriyle çalışır; eksik
parametre/stale veri → BLOCKED (sabit boyuta sessiz dönüş YOK).
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_dynamic_sizing import (  # noqa: E402
    DynamicSizingParams, dynamic_size, validate_params,
    DS_PARAMS_UNCONFIGURED, DS_PARAM_INVALID, DS_EQUITY_UNAVAILABLE,
    DS_EQUITY_STALE, DS_EQUITY_INVALID, DS_STOP_UNAVAILABLE,
    DS_STOP_INVALID, DS_STOP_BELOW_COSTS, DS_COSTS_UNAVAILABLE,
    DS_NO_PORTFOLIO_BUDGET, DS_SYMBOL_CONCENTRATION, DS_MARGIN_UNVERIFIED,
    DS_LIQUIDATION_TOO_CLOSE, DS_FILTER_MIN_NOTIONAL)
from canary_brain import (calibration_confidence, roundtrip_cost_pct,
                          CALIBRATION_8SYM)  # noqa: E402
from canary_brain_sizing import SizingBrain  # noqa: E402

# ---- ortak test sabitleri (motor — saf fonksiyon) ---------------------------
PARAMS = DynamicSizingParams(risk_fraction_per_trade=0.001,
                             portfolio_risk_fraction=0.002,
                             equity_max_age_ms=30_000,
                             min_liquidation_stop_ratio=2.0)
BRACKETS = [{"bracket": 1, "floor": 0.0, "cap": 250_000.0, "ratio": 0.004,
             "cum": 0.0, "max_leverage": 20}]
FILTERS = {"stepSize": "0.001", "minQty": "0.001", "minNotional": "5",
           "quantityPrecision": 3}


def _ds(**kw):
    """Varsayılan senaryo: equity 3500, risk %0.1 → 3.5 USDT bütçe,
    stop %4 + maliyet %1 → notional 70 (tavan DEĞİL — serbest matematik)."""
    common = dict(symbol="ETHUSDT", direction=1, price=100.0, stop_pct=4.0,
                  roundtrip_cost_pct=1.0, cost_source="TAKER_ESTIMATE",
                  equity=3500.0, equity_age_ms=1_000, params=PARAMS,
                  confidence=1.0, held_positions=[],
                  available_balance=3000.0, brackets=BRACKETS,
                  filters=FILTERS, wallet_eff=50.0)  # noqa: C408
    common.update(kw)
    return dynamic_size(**common)


class TestParamsFailClosed(unittest.TestCase):
    """§5: operatör onaylı zorunlu parametre eksik/geçersiz → hesap YOK."""

    def test_01_params_unconfigured(self):
        out = _ds(params=None)
        self.assertFalse(out["ok"])
        self.assertEqual(out["reasons"], [DS_PARAMS_UNCONFIGURED])

    def test_02_param_invalid(self):
        # kesir > 1, float yaş, < 1 likidasyon oranı — hepsi RED
        bad = DynamicSizingParams(1.5, 0.002, 30_000, 2.0)
        self.assertTrue(any(r.startswith(DS_PARAM_INVALID)
                            for r in validate_params(bad)))
        out = _ds(params=bad)
        self.assertFalse(out["ok"])
        self.assertTrue(any(r.startswith(DS_PARAM_INVALID)
                            for r in out["reasons"]))
        bad2 = DynamicSizingParams(0.001, 0.002, 30_000.5, 2.0)  # float yaş
        self.assertTrue(validate_params(bad2))
        bad3 = DynamicSizingParams(0.001, 0.002, 30_000, 0.5)    # oran < 1
        self.assertTrue(validate_params(bad3))


class TestDynamicSizingMotor(unittest.TestCase):
    """§6 senaryoları — saf motor (ağ/durum YOK)."""

    def test_03_equity_scales_position(self):
        """Düşük/yüksek equity → notional orantılı (sabit USDT DEĞİL)."""
        lo = _ds(equity=500.0)
        hi = _ds(equity=3500.0)
        self.assertTrue(lo["ok"] and hi["ok"])
        self.assertAlmostEqual(lo["notional"], 10.0, places=6)
        self.assertAlmostEqual(hi["notional"], 70.0, places=6)
        self.assertAlmostEqual(hi["notional"] / lo["notional"], 7.0)

    def test_04_same_equity_different_conditions(self):
        """Aynı sermaye, farklı risk koşulları → ÜÇ FARKLI notional
        (görev §6 kanıt maddesi: sabit miktar her koşulda ÜRETİLMEZ)."""
        base = _ds()
        wide_stop = _ds(stop_pct=8.0)                 # per_unit %9
        costly = _ds(roundtrip_cost_pct=2.5)          # per_unit %6.5
        self.assertTrue(all(o["ok"] for o in (base, wide_stop, costly)))
        n = {round(o["notional"], 4) for o in (base, wide_stop, costly)}
        self.assertEqual(len(n), 3)
        self.assertAlmostEqual(base["notional"], 70.0, places=6)
        # stepSize 0.001 floor'u: 0.001×100 = 0.1 USDT tanecikliği
        self.assertAlmostEqual(wide_stop["notional"],
                               3.5 / 0.09, delta=0.11)
        self.assertAlmostEqual(costly["notional"], 3.5 / 0.065, delta=0.11)

    def test_05_narrow_stop_hits_policy_cap(self):
        """Dar stop (%2) → serbest notional 116.67 politika tavanı 100'e
        KISILIR; etkin risk bütçenin ALTINDA kalır (tavan = guardrail)."""
        out = _ds(stop_pct=2.0)
        self.assertTrue(out["ok"])
        self.assertAlmostEqual(out["audit"]["notional_uncapped"],
                               3.5 / 0.03, places=6)
        self.assertAlmostEqual(out["notional"], 100.0)
        self.assertTrue(any(c.startswith("POLICY_NOTIONAL_CAP")
                            for c in out["capped_by"]))
        # etkin risk = 100 × %3 = 3.0 < bütçe 3.5 — tavan riski BÜYÜTMEZ
        self.assertAlmostEqual(out["effective_risk_usdt"], 3.0, places=6)
        self.assertLess(out["effective_risk_usdt"], 3.5)

    def test_06_same_budget_different_stop_distances(self):
        """Aynı risk bütçesi, farklı stop mesafeleri → notional stop'a
        TERS orantılı (geniş stop = küçük pozisyon)."""
        s2, s4, s8, s12 = (_ds(stop_pct=s) for s in (2.0, 4.0, 8.0, 12.0))
        self.assertTrue(all(o["ok"] for o in (s2, s4, s8, s12)))
        self.assertGreater(s2["notional"], s4["notional"])
        self.assertGreater(s4["notional"], s8["notional"])
        self.assertGreater(s8["notional"], s12["notional"])
        self.assertAlmostEqual(s8["notional"], 3.5 / 0.09, delta=0.11)
        self.assertAlmostEqual(s12["notional"], 3.5 / 0.13, delta=0.11)

    def test_07_volatility_enters_via_sigma_stop(self):
        """Yüksek/düşük volatilite → SizingBrain sigma stop'u genişler →
        dinamik notional DARALIR (stop-önce hattının uçtan uca kanıtı)."""
        sb = SizingBrain(stop_sigma_mult=2.0)
        lo = sb.size(price=100.0, sigma_bar=0.01,   # stop %2
                     roundtrip_cost_pct=1.0,
                     position_budget_remaining=5.0,
                     total_budget_remaining=10.0, confidence=1.0,
                     held_positions=[], notional_hard_cap=None)
        hi = sb.size(price=100.0, sigma_bar=0.06,   # stop %12
                     roundtrip_cost_pct=1.0,
                     position_budget_remaining=5.0,
                     total_budget_remaining=10.0, confidence=1.0,
                     held_positions=[], notional_hard_cap=None)
        d_lo = _ds(stop_pct=lo["stop_distance_pct"])
        d_hi = _ds(stop_pct=hi["stop_distance_pct"])
        self.assertTrue(d_lo["ok"] and d_hi["ok"])
        self.assertGreater(d_lo["notional"], d_hi["notional"])
        # yüksek volatilite aynı bütçeyi DAHA KÜÇÜK pozisyona çevirir
        self.assertAlmostEqual(d_hi["notional"], 3.5 / 0.13, delta=0.11)

    def test_08_high_spread_shrinks_position(self):
        """Yüksek spread → roundtrip maliyet büyür → notional küçülür."""
        lo = _ds(roundtrip_cost_pct=1.0)
        hi = _ds(roundtrip_cost_pct=3.0)
        self.assertTrue(lo["ok"] and hi["ok"])
        self.assertAlmostEqual(hi["notional"], 3.5 / 0.07, delta=0.11)
        self.assertLess(hi["notional"], lo["notional"])

    def test_09_costs_counted_exactly_once(self):
        """§7: komisyon+slippage+funding birim başı riskte TEK KEZ
        toplanır — per_unit = stop + maliyet, etkin risk = notional ×
        per_unit (ikinci kez düşülme YOK)."""
        out = _ds(roundtrip_cost_pct=1.7)
        self.assertTrue(out["ok"])
        self.assertAlmostEqual(out["audit"]["per_unit_risk_pct"], 5.7)
        self.assertAlmostEqual(out["audit"]["notional_final"],
                               3.5 / 0.057, delta=0.11)
        self.assertAlmostEqual(out["effective_risk_usdt"],
                               out["notional"] * 0.057, places=9)
        # etkin risk ASLA risk bütçesini aşamaz
        self.assertLessEqual(out["effective_risk_usdt"], 3.5)

    def test_10_funding_surge_rejects_uneconomic_stop(self):
        """Funding yükselmesi maliyeti büyütür; maliyet stop'u aşarsa
        mekanik zarar → RED (stop-önce sözleşmesi)."""
        out = _ds(roundtrip_cost_pct=4.5)     # stop %4 <= maliyet %4.5
        self.assertFalse(out["ok"])
        self.assertTrue(any(r.startswith(DS_STOP_BELOW_COSTS)
                            for r in out["reasons"]))

    def test_11_low_confidence_scales_down(self):
        """Düşük sinyal güvenilirliği → risk orantılı küçülür."""
        base = _ds(confidence=1.0)
        low = _ds(confidence=0.25)
        self.assertTrue(base["ok"] and low["ok"])
        self.assertAlmostEqual(low["notional"], base["notional"] * 0.25,
                               delta=0.11)

    def test_12_confidence_never_scales_up(self):
        """Kanıt gücü ASLA riski artıramaz: > 1 kırpılır (1.0), None ise
        kesinti yok + uyarı (operatör oranı sınırı geçerli kalır)."""
        base = _ds(confidence=1.0)
        over = _ds(confidence=1.7)
        self.assertAlmostEqual(over["notional"], base["notional"])
        self.assertEqual(over["audit"]["confidence"], 1.0)
        none_c = _ds(confidence=None)
        self.assertAlmostEqual(none_c["notional"], base["notional"])
        self.assertTrue(any("confidence verilmedi" in w
                            for w in none_c["warnings"]))

    def test_13_wide_ci_real_calibration_shrinks(self):
        """Geniş güven aralığı → gerçek OOS kalibrasyon kanıt gücü
        (LONG: 1.604/7.26 ≈ 0.221) → notional ~%22'ye iner."""
        conf = calibration_confidence(1)
        self.assertLess(conf, 0.25)            # CI üst ≫ beklenti
        out = _ds(confidence=conf)
        self.assertTrue(out["ok"])
        self.assertAlmostEqual(out["notional"], 70.0 * conf, delta=0.11)

    def test_14_high_correlation_haircut(self):
        """Yüksek korelasyonlu açık pozisyon → harcırah: risk bütçesi
        1/(1+Σ|corr|×risk/portföy bütçesi) ile kısılır."""
        out = _ds(held_positions=[{"symbol": "BTCUSDT", "corr": 0.8,
                                   "risk_usdt": 3.0,
                                   "comm_status": "CONFIRMED"}])
        self.assertTrue(out["ok"])
        # factor = 1/(1 + 0.8×3/7) = 0.744680...
        self.assertAlmostEqual(out["audit"]["portfolio_factor"],
                               1.0 / (1.0 + 0.8 * 3.0 / 7.0), places=9)
        self.assertAlmostEqual(out["notional"],
                               70.0 / (1.0 + 0.8 * 3.0 / 7.0), delta=0.11)

    def test_15_unknown_correlation_is_conservative(self):
        """Korelasyon hesaplanamadıysa 1.0 sayılır (konservatif) + uyarı."""
        out = _ds(held_positions=[{"symbol": "BTCUSDT", "corr": None,
                                   "risk_usdt": 3.0,
                                   "comm_status": "CONFIRMED"}])
        self.assertTrue(out["ok"])
        self.assertAlmostEqual(out["audit"]["portfolio_factor"],
                               1.0 / (1.0 + 3.0 / 7.0), places=9)
        self.assertTrue(any("korelasyon" in w for w in out["warnings"]))

    def test_16_unconfirmed_comm_status_flagged(self):
        """§7: UNKNOWN/ESTIMATED komisyon kaydı doğrulanmış gibi
        değerlendirilMEZ — denetim kaydına uyarı olarak taşınır."""
        unk = _ds(held_positions=[{"symbol": "BTCUSDT", "corr": 0.0,
                                   "risk_usdt": 1.0,
                                   "comm_status": "UNKNOWN"}])
        est = _ds(held_positions=[{"symbol": "BTCUSDT", "corr": 0.0,
                                   "risk_usdt": 1.0,
                                   "comm_status": "ESTIMATED"}])
        conf = _ds(held_positions=[{"symbol": "BTCUSDT", "corr": 0.0,
                                    "risk_usdt": 1.0,
                                    "comm_status": "CONFIRMED"}])
        for out in (unk, est):
            self.assertTrue(out["ok"])
            self.assertTrue(any("entry_comm_status" in w
                                for w in out["warnings"]))
            self.assertEqual(out["audit"]["comm_status_held"],
                             ["UNKNOWN" if out is unk else "ESTIMATED"])
        self.assertFalse(any("entry_comm_status" in w
                              for w in conf["warnings"]))

    def test_17_symbol_concentration_rejects(self):
        out = _ds(held_positions=[{"symbol": "ETHUSDT", "corr": 0.0,
                                   "risk_usdt": 1.0,
                                   "comm_status": "CONFIRMED"}])
        self.assertFalse(out["ok"])
        self.assertTrue(any(r.startswith(DS_SYMBOL_CONCENTRATION)
                            for r in out["reasons"]))

    def test_18_margin_insufficiency_caps_not_inflates(self):
        """Marj yetersizliği → notional availableBalance×kaldıraç'a
        KISILIR; kaldıraç izin verilen zarar bütçesini BÜYÜTMEZ (etkin
        risk bütçe altında kalır)."""
        out = _ds(available_balance=0.4)      # im = 70/20 = 3.5 > 0.4
        self.assertTrue(out["ok"], out["reasons"])
        self.assertAlmostEqual(out["notional"], 0.4 * 20, places=6)
        self.assertTrue(any(c.startswith("AVAILABLE_BALANCE_CAP")
                            for c in out["capped_by"]))
        self.assertLessEqual(out["effective_risk_usdt"], 3.5)

    def test_19_min_notional_rejects(self):
        out = _ds(equity=60.0)                # notional 1.2 < minNotional 5
        self.assertFalse(out["ok"])
        self.assertTrue(any(r.startswith(DS_FILTER_MIN_NOTIONAL)
                            for r in out["reasons"]))

    def test_20_step_size_floor(self):
        """qty stepSize katına AŞAĞI yuvarlanır — tavan ASLA aşmaz."""
        out = _ds(price=103.0)                # qty 0.6796 → 0.679
        self.assertTrue(out["ok"])
        self.assertAlmostEqual(out["qty"], 0.679, places=9)
        self.assertAlmostEqual(out["notional"], 0.679 * 103.0, places=6)
        self.assertLessEqual(out["notional"],
                             out["audit"]["notional_uncapped"] + 1e-9)
        self.assertEqual(out["qty_str"], f"{out['qty']:.3f}")

    def test_21_stale_equity_rejects(self):
        """Stale equity → RED (yaş bilinmiyor ya da eşik üstü)."""
        none_age = _ds(equity_age_ms=None)
        self.assertFalse(none_age["ok"])
        self.assertTrue(any(r.startswith(DS_EQUITY_STALE)
                            for r in none_age["reasons"]))
        stale = _ds(equity_age_ms=60_000)     # > 30_000 eşik
        self.assertFalse(stale["ok"])
        self.assertTrue(any(r.startswith(DS_EQUITY_STALE)
                            for r in stale["reasons"]))
        # equity hiç yok → UNAVAILABLE
        missing = _ds(equity=None)
        self.assertFalse(missing["ok"])
        self.assertIn(DS_EQUITY_UNAVAILABLE, missing["reasons"])

    def test_22_missing_and_invalid_stop(self):
        """Eksik stop (H1 yolu stop üretmez) → RED; geçersiz stop → RED."""
        none_s = _ds(stop_pct=None)
        self.assertFalse(none_s["ok"])
        self.assertIn(DS_STOP_UNAVAILABLE, none_s["reasons"])
        for bad in (0.0, -1.0, float("nan"), float("inf")):
            out = _ds(stop_pct=bad)
            self.assertFalse(out["ok"], bad)
            self.assertTrue(any(r.startswith(DS_STOP_INVALID)
                                for r in out["reasons"]), bad)

    def test_23_nan_infinity_fail_closed(self):
        """NaN/±Infinity girdileri REDDEDİLİR (Aşama 5.1 sözleşmesi)."""
        nan_eq = _ds(equity=float("nan"))
        self.assertFalse(nan_eq["ok"])
        self.assertTrue(any(r.startswith(DS_EQUITY_INVALID)
                            for r in nan_eq["reasons"]))
        inf_px = _ds(price=float("inf"))
        self.assertFalse(inf_px["ok"])
        self.assertTrue(any("DS_INVALID_INPUT:price" in r
                            for r in inf_px["reasons"]))
        nan_avail = _ds(available_balance=float("nan"))
        self.assertFalse(nan_avail["ok"])
        self.assertTrue(any("DS_INVALID_INPUT:available_balance" in r
                            for r in nan_avail["reasons"]))
        nan_cost = _ds(roundtrip_cost_pct=float("nan"))
        self.assertFalse(nan_cost["ok"])
        self.assertIn(DS_COSTS_UNAVAILABLE, nan_cost["reasons"])

    def test_24_portfolio_budget_depletion(self):
        """Kalan portföy risk bütçesi azaldıkça notional KÜÇÜLÜR; bütçe
        tükenince RED (portföy üst sınırı equity kesrinin çarpanı)."""
        free = _ds()
        partly = _ds(held_positions=[{"symbol": "BTCUSDT", "corr": 0.0,
                                      "risk_usdt": 4.0,
                                      "comm_status": "CONFIRMED"}])
        # kalan = 7−4 = 3 < risk 3.5 → risk_final 3 → notional 60
        self.assertTrue(partly["ok"])
        self.assertAlmostEqual(partly["notional"], 60.0, places=6)
        self.assertLess(partly["notional"], free["notional"])
        exhausted = _ds(held_positions=[{"symbol": "BTCUSDT", "corr": 0.0,
                                         "risk_usdt": 7.0,
                                         "comm_status": "CONFIRMED"}])
        self.assertFalse(exhausted["ok"])
        self.assertTrue(any(r.startswith(DS_NO_PORTFOLIO_BUDGET)
                            for r in exhausted["reasons"]))

    def test_25_liquidation_too_close_rejects(self):
        """Likidasyon mesafesi stop×oran altındaysa RED (stop, likidasyon
        tarafından UÇTAN yakalanmış olurdu)."""
        out = _ds(wallet_eff=3.0)             # liq ≈ 96 → mesafe ≈ %3.9
        self.assertFalse(out["ok"])
        self.assertTrue(any(r.startswith(DS_LIQUIDATION_TOO_CLOSE)
                            for r in out["reasons"]))

    def test_26_unliquidatable_is_safe_pass(self):
        """Üretim cross koşulu: cüzdan (≈3.5k) notional'ı (≤100) aşıyor →
        pozitif fiyatta likidasyon İMKÂNSIZ → likidasyon kapısı GEÇER
        (audit notuyla görünür; 'doğrulanamadı' REDDİ değil)."""
        out = _ds(wallet_eff=None)            # wallet = equity 3500
        self.assertTrue(out["ok"], out["reasons"])
        self.assertIsNone(out["audit"]["liquidation_px"])
        self.assertIn("UN_LIQUIDATABLE", out["audit"]["liquidation_note"])

    def test_27_margin_unverified_rejects(self):
        """availableBalance/bracket kanıtsız → RED (SizingBrain uyarısından
        DAHA KATI bilinçli seçim — canlı risk modu marjı kanıtsız geçmez)."""
        no_avail = _ds(available_balance=None)
        self.assertFalse(no_avail["ok"])
        self.assertTrue(any(r.startswith(DS_MARGIN_UNVERIFIED)
                            for r in no_avail["reasons"]))
        no_br = _ds(brackets=None)
        self.assertFalse(no_br["ok"])
        self.assertTrue(any(r.startswith(DS_MARGIN_UNVERIFIED)
                            for r in no_br["reasons"]))

    def test_32_runner_env_missing_params_fail_closed(self):
        """Runner bağlama deseni: env yok → alanlar None → validate_params
        geçersiz → params BAĞLANMAZ (dinamik mod kullanılamaz)."""
        empty = DynamicSizingParams(None, None, None, None)
        self.assertTrue(validate_params(empty))
        self.assertIn(DS_PARAMS_UNCONFIGURED, validate_params(None))


# ---- entegrasyon: try_entry dikişi (FakeExchange + FakeTransport) -----------

from canary_account_risk_gate import AccountRiskGate  # noqa: E402
from canary_live import SIZING_MODE_DYNAMIC, SIZING_MODE_FIXED  # noqa: E402
from tests.blok28_1_fake import (FakeExchange, FakeClock, make_canary,  # noqa: E402
                                 prime, T0)
from tests.test_canary_account_adapter import (  # noqa: E402
    FakeTransport, _full_responses)

BAR = 4 * 3600 * 1000
# FakeTransport ölçüm zamanları T_REQ(1.7e12)+~1050'de; canary saati
# T0(1.735e12)+... → REST yaşı ≈ 3.5e10 ms. Tazelik yalnız DEV boyunca
# (stale senaryosu küçük eşikle, pass senaryosu dev eşikle) kontrol edilir.
AGE_HUGE = 10 ** 15


def _flat_account_responses():
    """Hesap kapısının PASS olması için: borsada pozisyon/emir YOK
    (sahiplik çelişkisi olmasın), bileşenler tam."""
    resp = _full_responses()
    resp["/fapi/v2/positionRisk"] = [
        dict(r) for r in resp["/fapi/v2/positionRisk"]
        if float(r.get("positionAmt", 0) or 0) == 0.0]
    resp["/fapi/v1/openOrders"] = []
    resp["/fapi/v1/openAlgoOrders"] = []
    return resp


class DynamicSizingIntegrationBase(unittest.TestCase):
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

    def _attach_gate(self):
        g = AccountRiskGate(
            FakeTransport(_flat_account_responses()),
            brackets_by_symbol=self.lc.liq.brackets,
            max_age_ms=AGE_HUGE, margin_buffer_usdt=50.0,
            clock_ms=self.clock)
        self.lc.rm.account_gate = g
        return g

    def _entry(self, now, bar_ts, stop_pct=4.0):
        return self.lc.try_entry("ETHUSDT", 1, 100.0, bar_ts, now,
                                 stop_pct=stop_pct)


class TestDynamicSizingIntegration(DynamicSizingIntegrationBase):

    def test_28_default_mode_behavior_unchanged(self):
        """sizing_mode anahtarı YOK → kanonik sabit boyutlama (99→98.9
        USDT) — mevcut davranış DEĞİŞMEZ, dynamic_sizing kaydı YOK."""
        now = T0 + 2 * BAR
        self._warmup(now)
        self._fresh_marks(now)
        out = self._entry(now, T0 + BAR)
        self.assertEqual(out[0]["result"], "FILLED")
        self.assertNotIn("dynamic_sizing", out[0])
        pos = self.lc.rm._pos(out[0]["pos_id"])
        # kanonik sabit boyut: CANARY_NOTIONAL(100)×(1−ENTRY_SIZE_BUFFER
        # 0.01) = 99 USDT hedef → qty 0.99 → 99.0 USDT pozisyon
        self.assertAlmostEqual(pos["units"] * pos["entry_px"], 99.0,
                               places=6)

    def test_29_dynamic_mode_without_params_blocks(self):
        """DYNAMIC_RISK + operatör parametresi YOK → DS_PARAMS_UNCONFIGURED
        ile BLOCKED (sabit boyuta sessiz dönüş YOK — fail-closed)."""
        self._attach_gate()
        self.lc._set_state("sizing_mode", SIZING_MODE_DYNAMIC)
        self.lc.sizing_params = None
        now = T0 + 2 * BAR
        self._warmup(now)
        self._fresh_marks(now)
        out = self._entry(now, T0 + BAR)
        self.assertEqual(out[0]["result"], "BLOCKED")
        self.assertIn(DS_PARAMS_UNCONFIGURED,
                      " ".join(out[0]["blockers"]))
        self.assertEqual(self.lc.rm.open_positions(), [])
        self.assertEqual(self.ex.orders, {})

    def test_30_dynamic_mode_sizes_by_risk(self):
        """DYNAMIC_RISK + parametreler + hesap kapısı → notional
        equity×oran×kanıt/(stop+maliyet) — sabit 98.9 DEĞİL."""
        self._attach_gate()
        self.lc._set_state("sizing_mode", SIZING_MODE_DYNAMIC)
        # %0.4 işlem riski / %0.8 portföy — DEĞERLER TEST SENARYOSUDUR
        # (üretim için operatör onayı gerekir; koda yazılmaz)
        self.lc.sizing_params = DynamicSizingParams(
            0.004, 0.008, AGE_HUGE, 2.0)
        now = T0 + 2 * BAR
        self._warmup(now)
        self._fresh_marks(now)
        out = self._entry(now, T0 + BAR)
        self.assertEqual(out[0]["result"], "FILLED", out[0].get("blockers"))
        dyn = out[0]["dynamic_sizing"]
        self.assertTrue(dyn["ok"])
        # beklenen: equity 3479.12 × 0.004 × conf(LONG≈0.2209)
        #           / (stop %4 + maliyet %1.0315)
        equity = 3491.46 - 12.34
        conf = calibration_confidence(1)
        costs = roundtrip_cost_pct(
            0.04, 0.0001, CALIBRATION_8SYM[1]["oos_hold_bars"])
        expected = equity * 0.004 * conf / ((4.0 + costs) / 100.0)
        pos = self.lc.rm._pos(out[0]["pos_id"])
        actual = pos["units"] * pos["entry_px"]
        self.assertAlmostEqual(actual, expected, delta=1.0)
        self.assertLess(actual, 98.9)          # sabit politika boyutu DEĞİL
        self.assertGreater(actual, 20.0)       # ETHUSDT minNotional üstü
        self.assertLessEqual(dyn["effective_risk_usdt"],
                             equity * 0.004)

    def test_31_dynamic_mode_stale_equity_blocks(self):
        """DYNAMIC_RISK + equity yaşı eşik üstü → DS_EQUITY_STALE ile
        BLOCKED (geri alınabilir ret — veri geçiciliği)."""
        self._attach_gate()
        self.lc._set_state("sizing_mode", SIZING_MODE_DYNAMIC)
        self.lc.sizing_params = DynamicSizingParams(
            0.004, 0.008, 30_000, 2.0)         # dar güncellik eşiği
        now = T0 + 2 * BAR
        self._warmup(now)
        self._fresh_marks(now)
        out = self._entry(now, T0 + BAR)
        self.assertEqual(out[0]["result"], "BLOCKED")
        self.assertTrue(any(r.startswith(DS_EQUITY_STALE)
                            for r in out[0]["blockers"]),
                        out[0]["blockers"])
        self.assertEqual(self.ex.orders, {})

    def test_31b_dynamic_mode_missing_stop_blocks(self):
        """DYNAMIC_RISK + stop yok (H1 yolu stop üretmez) →
        DS_STOP_UNAVAILABLE ile BLOCKED."""
        self._attach_gate()
        self.lc._set_state("sizing_mode", SIZING_MODE_DYNAMIC)
        self.lc.sizing_params = DynamicSizingParams(
            0.004, 0.008, AGE_HUGE, 2.0)
        now = T0 + 2 * BAR
        self._warmup(now)
        self._fresh_marks(now)
        out = self._entry(now, T0 + BAR, stop_pct=None)
        self.assertEqual(out[0]["result"], "BLOCKED")
        self.assertIn(DS_STOP_UNAVAILABLE, " ".join(out[0]["blockers"]))

    def test_31c_unknown_mode_falls_back_to_fixed(self):
        """Bilinmeyen sizing_mode değeri → FIXED (fail-safe: dinamik mod
        yalnız AÇIK onayla çalışır)."""
        self.lc._set_state("sizing_mode", "GEÇERSİZ_DEĞER")
        self.assertEqual(self.lc._sizing_mode(), SIZING_MODE_FIXED)


if __name__ == "__main__":
    unittest.main()
