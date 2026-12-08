"""tests/test_c4_execution_audit_20261207.py — TALİMAT E §7 (C4):
BAĞIMSIZ YÜRÜTME (EXECUTION) DENETİMİ — property-tabanlı testler.

C4 kapsamı (talimat E §7): emir yuvarlaması ve borsa filtre sözleşmesi —
step/tick/minNotional, yuvarlamanın riski ASLA büyütmemesi, long-short
simetrisi, aşırı küçük stop reddi, maksimum boyut cap'i. Hypothesis
kurulu DEĞİL → TOHUMLU rastgele vaka süpürmeleri (deterministik: aynı
tohum → aynı vakalar; seed=20261208).

Denetlenen üretim yüzeyleri (kod DEĞİŞTİRİLMEDEN, mevcut davranış):
  - LiveCanary._sizing        (canary_live.py:1765)  — giriş qty'si
  - LiveCanary._submit_exit   (canary_live.py:3241)  — çıkış qty'si
  - stop_trigger_price / protection_usable_budget / position_stop_budget /
    stop_loss_estimate / contract_tolerance_usdt (canary_stop_risk.py)
  - round_to_tick             (canary_liquidation.py:207)
  - canary_runner._build_filters — exchangeInfo → filtre eşlemesi

Kanıt dosyası ( gerçek Binance public exchangeInfo, API anahtarsız curl,
2026-12-08, EXIT=0; sha256 2318398c…f6467):
  ~/canary-realdata-20261205/pipeline_full/c4_execution_audit_20261207/
  binance_fapi_exchangeInfo_20261208.json
Evidence-gated sınıf dosya yoksa SKIP edilir (CI ortamında dosya
taşınmadıkça kırmızıya düşmesin diye); denetim koşusu kanıt diziniyle
aynı makinede yapılır ve raporda kayıt altına alınır.

Ağ YOK; gerçek anahtar YOK; canlı sistem etkisi YOK (tmp dizin).
"""
import json
import math
import os
import random
import sys
import tempfile
import unittest
from decimal import Decimal

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_live import LiveCanary  # noqa: E402
from canary_risk import MAX_POSITION_NET_LOSS, MAX_POSITION_NOTIONAL  # noqa: E402
from canary_stop_risk import (  # noqa: E402
    contract_tolerance_usdt, position_stop_budget,
    protection_usable_budget, stop_loss_estimate, stop_trigger_price)
from tests.blok28_1_fake import (  # noqa: E402
    FakeExchange, FakeClock, make_canary, open_one)

SEED = 20261208
N_SWEEP = 300                      # süpürme boyutu (deterministik tohumla)
EVIDENCE = os.path.join(
    os.path.expanduser(
        "~/canary-realdata-20261205/pipeline_full/"
        "c4_execution_audit_20261207/binance_fapi_exchangeInfo_20261208.json"))

NAN = float("nan")
INF = float("inf")


def dec_places(s):
    """Ondalık basamak sayısı ('0.0010' → 4; '1' → 0)."""
    s = str(s).strip()
    if "." not in s:
        return 0
    return len(s.split(".", 1)[1].rstrip()) or 0


def is_multiple(value_str, step_str, tol=Decimal("1e-9")):
    """Decimal olarak value, step'in tam katı mı (yuvarlama kaynaklı
    1e-9 payı dışında). Her iki taraf da string (biçimlendirilmiş)."""
    v, s = Decimal(str(value_str)), Decimal(str(step_str))
    if s == 0:
        return False
    return abs(v % s) <= tol


class C4SizingPropertyTests(unittest.TestCase):
    """GİRİŞ boyutlaması (_sizing) — tohumlu süpürme.

    Özellikler (kabul edilen her qty için):
      P1 stepSize katı (Decimal, dize düzeyinde)
      P2 qty ≥ minQty; qty×fiyat ≥ minNotional (borsa -4014/-4164 YOK)
      P3 qty×fiyat ≤ MAX_POSITION_NOTIONAL (maks boyut cap'i)
      P4 qty×fiyat ≤ hedef notional (floor ASLA yukarı yuvarlamaz)
      P5 dize tam quantityPrecision basamaklı (biçim kaybı YOK)
      P6 cap YUVARLAMA SONRASI değere uygulanır: notional > MAX isteği,
        floor actual'i MAX altına indiriyorsa KABUL edilir (üretim
        sözleşmesi — denetim bulgusu olarak raporlanır); kabul edilen
        her emrin actual'i yine de ≤ MAX (P3)
      P7 NaN/±inf/≤0 girdi → daima red (fail-closed)
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.ex = FakeExchange(symbols=["TESTUSDT"])
        self.lc = LiveCanary(db_path=os.path.join(self.tmp.name, "c.db"),
                             exchange=self.ex, symbols=["TESTUSDT"],
                             log_dir=self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _random_filter(self, rng):
        step = rng.choice(["1", "0.1", "0.01", "0.001", "0.0001",
                           "0.000001", "0.5", "0.25"])
        k = rng.choice([1, 2, 5, 10])
        min_qty = Decimal(step) * k
        return {"stepSize": step,
                "minQty": format(min_qty, "f"),
                "minNotional": str(rng.choice([0, 5, 20, 50, 100])),
                "quantityPrecision": dec_places(step),
                "pricePrecision": 8,
                "tickSize": "0.0001"}

    def test_sizing_sweep_properties(self):
        rng = random.Random(SEED)
        accepted = rejected = 0
        for _ in range(N_SWEEP):
            f = self._random_filter(rng)
            self.lc.filters = {"TESTUSDT": f}
            ref_px = 10 ** rng.uniform(-4, 4)
            notional = rng.uniform(0.0, 250.0)
            qty, err = self.lc._sizing("TESTUSDT", ref_px, notional)
            if qty is None:
                # red: neden dolu olmalı
                self.assertTrue(err)
                rejected += 1
                continue
            accepted += 1
            q = Decimal(qty)
            # P1 — step katı
            self.assertTrue(is_multiple(q, f["stepSize"]),
                            f"step katı değil: {qty} step {f['stepSize']}")
            # P2 — minQty / minNotional
            self.assertGreaterEqual(q, Decimal(f["minQty"]))
            actual = float(q) * ref_px
            self.assertGreaterEqual(actual, float(f["minNotional"]) - 1e-9)
            # P3 — maks boyut cap'i
            self.assertLessEqual(actual, MAX_POSITION_NOTIONAL + 1e-9)
            # P4 — floor yukarı yuvarlamaz
            self.assertLessEqual(actual, notional + 1e-9)
            # P5 — basamak sayısı birebir
            self.assertEqual(dec_places(qty),
                             int(f["quantityPrecision"]))
        # süpürme iki yolu da gördü mü (kabul + red)?
        self.assertGreater(accepted, 20)
        self.assertGreater(rejected, 20)

    def test_sizing_invalid_inputs_fail_closed(self):
        self.lc.filters = {"TESTUSDT": {"stepSize": "0.001", "minQty": "0.001",
                                        "minNotional": "5",
                                        "quantityPrecision": 3}}
        for bad_px in (NAN, INF, -INF, 0.0, -1.0):
            qty, err = self.lc._sizing("TESTUSDT", bad_px, 80.0)
            self.assertIsNone(qty, f"px={bad_px}")
            self.assertTrue(err)
        for bad_not in (NAN, INF, -INF, 0.0, -5.0):
            qty, err = self.lc._sizing("TESTUSDT", 100.0, bad_not)
            self.assertIsNone(qty, f"notional={bad_not}")
            self.assertTrue(err)


class C4StopTriggerPropertyTests(unittest.TestCase):
    """Koruma stop tetik fiyatı — tohumlu süpürme (saf fonksiyonlar).

    Özellikler:
      P8 trigger tick katı (yuvarlama borsa filtresine uygun)
      P9 |trigger−entry| ≤ dist — yuvarlama riski ASLA büyütmez
        (toward_entry; LONG yukarı, SHORT aşağı → loss küçülür)
      P10 long-short simetrisi: dist eşit, iki yönün fiyat riski de ≤ dist
      P11 yuvarlanmış trigger'ın toplam kaybı ≤ ham fiyatın kaybı +
        kanıtlı tolerans (tick×qty) — sözleşme bütünlüğü
      P12 aşırı küçük stop: usable ≤ 0 → ST_NO_BUDGET (fail-closed);
        dist < tick → fiyat riski ≤ tick×qty (tolerans sözleşmesi)
      P13 geçersiz girdi (NaN/≤0/tick yok) → hesaplanamaz, uydurma YOK
    """

    def _case(self, rng):
        """(entry, usable, qty, tick_str, on_tick). Üretimde gerçek fill
        daima tick katıdır (borsa yalnız tick düzeyinde doldurur) — vakaların
        yarısı on-tick (üretim-gerçekçi), yarısı off-tick (stres)."""
        tick_s = rng.choice(["1", "0.1", "0.01", "0.001", "0.0001"])
        tick = float(tick_s)
        on_tick = rng.random() < 0.5
        if on_tick:
            entry = tick * rng.randint(10, 100_000)
        else:
            entry = tick * rng.uniform(10, 100_000)
        return (entry, rng.uniform(0.01, 10.0),        # usable
                10 ** rng.uniform(-3, 2), tick_s, on_tick)  # qty

    def test_trigger_sweep_properties(self):
        rng = random.Random(SEED)
        n_ok = n_on_tick = 0
        for _ in range(N_SWEEP):
            entry, usable, qty, tick_s, on_tick = self._case(rng)
            tick = float(tick_s)
            for direction in (1, -1):
                tr = stop_trigger_price(direction, entry, usable, qty, tick)
                raw_dist = usable / qty
                # LONG: raw = entry − dist ≤ 0 → hesaplanamaz (fail-closed);
                # SHORT: raw = entry + dist daima > 0
                if direction > 0 and entry - raw_dist <= 0:
                    self.assertFalse(tr["ok"])
                    continue
                self.assertTrue(tr["ok"], tr)
                n_ok += 1
                if on_tick:
                    n_on_tick += 1
                trig = tr["trigger"]
                # P8 — tick katı (1e-6 görece pay: round(...,12) artefaktı)
                self.assertLessEqual(abs(trig / tick - round(trig / tick)),
                                     1e-6,
                                     f"tick katı değil: {trig} tick {tick}")
                # P9 — yuvarlama riski büyütmez. On-tick giriş (ÜRETİM
                # durumu): trigger asla entry'yi geçmez, |Δ| ≤ dist.
                # Off-tick sentetik giriş: yuvarlama en çok 1 tick kaydırır
                # → |Δ| ≤ max(dist, tick).
                if on_tick:
                    self.assertLessEqual(abs(trig - entry),
                                         raw_dist + 1e-9)
                else:
                    self.assertLessEqual(abs(trig - entry),
                                         max(raw_dist, tick) + 1e-9)
                if direction > 0:
                    self.assertGreaterEqual(trig, tr["raw"] - 1e-9)
                else:
                    self.assertLessEqual(trig, tr["raw"] + 1e-9)
                # P10 — simetri (karşı yön aynı girdiyle)
                tr2 = stop_trigger_price(-direction, entry, usable, qty, tick)
                if tr2["ok"]:
                    self.assertAlmostEqual(tr2["dist"], tr["dist"],
                                           places=9)
                    bound = raw_dist if on_tick else max(raw_dist, tick)
                    self.assertLessEqual(
                        abs(tr2["trigger"] - entry), bound + 1e-9)
                # P11 — sözleşme bütünlüğü (tolerans = tick×qty, kanıtlı üst
                # sınır; entry_comm/exit_comm/funding = 0 → yalın fiyat riski)
                tol = contract_tolerance_usdt(qty, tick)
                self.assertIsNotNone(tol)
                loss_round = stop_loss_estimate(direction, qty, entry, trig,
                                                0.0, 0.0, 0.0)
                loss_raw = stop_loss_estimate(direction, qty, entry,
                                              tr["raw"], 0.0, 0.0, 0.0)
                self.assertLessEqual(loss_round["loss_usdt"],
                                     loss_raw["loss_usdt"] + tol + 1e-9)
        self.assertGreater(n_ok, 100)

    def test_tiny_stop_budget_fail_closed(self):
        rng = random.Random(SEED + 1)
        for _ in range(60):
            entry, usable, qty, tick_s, _on = self._case(rng)
            tick = float(tick_s)
            # P12 — bütçe komisyon/funding'e gitti → stop YOK
            ub = protection_usable_budget(usable, usable + rng.uniform(
                0.001, 1.0), 0.0, 0.0)
            self.assertFalse(ub["ok"])
            self.assertIn("ST_NO_BUDGET", ub["reason"])
            # P12 — genel değişmez: yuvarlanmış trigger'ın fiyat riski
            # ≤ bütçe (usable) + kanıtlı tolerans (tick×qty); dist < tick
            # durumunda daha güçlü bağ: ≤ yalnız tolerans
            tr = stop_trigger_price(1, entry, usable, qty, tick)
            if tr["ok"]:
                tol = contract_tolerance_usdt(qty, tick)
                price_risk = qty * abs(tr["trigger"] - entry)
                self.assertLessEqual(price_risk, usable + tol + 1e-9)
                if usable / qty < tick:
                    self.assertLessEqual(price_risk, tol + 1e-9)

    def test_invalid_trigger_inputs(self):
        # P13 — NaN/≤0/tick yok → uydurma trigger YOK
        for direction in (1, -1):
            for entry, usable, qty, tick in ((NAN, 1, 1, 0.01),
                                             (100, NAN, 1, 0.01),
                                             (100, 1, 0, 0.01),
                                             (-100, 1, 1, 0.01),
                                             (100, 1, 1, 0.0),
                                             (100, 1, 1, None),
                                             (100, 1, 1, NAN)):
                tr = stop_trigger_price(direction, entry, usable, qty, tick)
                self.assertFalse(tr["ok"], f"{entry},{usable},{qty},{tick}")
                self.assertIsNone(tr["trigger"])


class C4BudgetCapPropertyTests(unittest.TestCase):
    """Koruma bütçesi cap'i — risk ASLA MAX_POSITION_NET_LOSS üstüne çıkmaz.

      P14 position_stop_budget: geçerli sr → sr; geçersiz/aşan sr →
        MAX_POSITION_NET_LOSS (fallback) — sonuç daima (0, MAX]
    """

    def test_budget_cap_sweep(self):
        rng = random.Random(SEED + 2)
        for _ in range(N_SWEEP):
            sr = rng.choice([rng.uniform(-5, 50), rng.uniform(0, 5), 0.0,
                             NAN, INF, None])
            b = position_stop_budget({"stop_risk_usdt": sr})
            self.assertGreater(b, 0.0)
            self.assertLessEqual(b, MAX_POSITION_NET_LOSS + 1e-12)
            if isinstance(sr, float) and math.isfinite(sr) \
                    and 0 < sr <= MAX_POSITION_NET_LOSS:
                self.assertEqual(b, sr)
            if sr is not None and (not isinstance(sr, float)
                                   or sr > MAX_POSITION_NET_LOSS
                                   or sr <= 0 or not math.isfinite(sr)):
                self.assertEqual(b, MAX_POSITION_NET_LOSS)


class C4LiveExitRoundingTests(unittest.TestCase):
    """ÇIKIŞ emri yolu (_submit_exit) — canlı-dikiş süpürmesi (FakeExchange;
    ağ YOK). Borsa -2022 (reduceOnly aşımı) ve -4014 (minQty) reddi
    fake'te GERÇEK sözleşme olarak uygulanır — reddedilen denemeler de
    POST edilen dize üzerinden denetlenir.

      P15 POST edilen qty dizesi stepSize katı, istenenin ÜSTÜNDE değil,
        tam quantityPrecision basamaklı
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.lc = make_canary(self.tmp.name, self.ex)
        from tests.blok28_1_fake import prime
        prime(self.lc)

    def tearDown(self):
        self.tmp.cleanup()

    def test_exit_qty_rounding_sweep(self):
        rng = random.Random(SEED + 3)
        f = self.ex.filters["ETHUSDT"]
        prec = int(f["quantityPrecision"])
        rec = open_one(self.lc)                   # TEK pozisyon; ilk çağrı
        pos_id = rec["pos_id"]                    # kısmen kapatır, sonrakiler
        for _ in range(15):                       # -2022 reddedilir (flat/
            self.ex.post_calls.clear()            # aşım) — POST yine denetlenir
            units = abs(self.lc.rm._pos(pos_id)["units"])
            # istenen miktar: pozisyonun altında, rastgele fazlalıklı
            # (step katı OLMAYAN — yuvarlamanın işe düştüğü yer)
            requested = units * rng.uniform(0.05, 0.999) \
                + rng.choice([0.0001, 0.0007, 0.0019])
            self.lc._submit_exit(pos_id, requested, "c4_sweep")
            posts = [c for c in self.ex.post_calls
                     if c["method"] == "new_order" and c["reduce_only"]]
            self.assertEqual(len(posts), 1)       # tek gönderim kapısı
            q = Decimal(posts[0]["quantity"])
            # P15 — üçlü sözleşme
            self.assertTrue(is_multiple(q, f["stepSize"]),
                            f"step katı değil: {q}")
            self.assertLessEqual(q, Decimal(str(requested))
                                 + Decimal("1e-9"))
            self.assertEqual(dec_places(posts[0]["quantity"]), prec)


class C4ProtectionContractTests(unittest.TestCase):
    """Koruma (STOP_MARKET) emir sözleşmesi — canlı dikiş, tek vaka.

      P16 trigger tick katı; STOP_MARKET + MARK_PRICE + closePosition;
        uzun pozisyona SELL (yön sözleşmesi)
    """

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.lc = make_canary(self.tmp.name, self.ex)
        from tests.blok28_1_fake import prime
        prime(self.lc)

    def tearDown(self):
        self.tmp.cleanup()

    def test_protection_order_contract(self):
        open_one(self.lc)                         # FILLED + PROTECTED
        posts = [c for c in self.ex.post_calls
                 if c["method"] == "new_algo_order"]
        self.assertEqual(len(posts), 1)
        tick = Decimal(self.ex.filters["ETHUSDT"]["tickSize"])
        trig = Decimal(str(posts[0]["trigger_price"]))
        # P16 — tetik tick katı
        self.assertTrue(is_multiple(trig, tick),
                        f"trigger {trig} tick {tick} katı değil")
        algo = self.ex.algos[posts[0]["client_algo_id"]]
        self.assertEqual(algo["type"], "STOP_MARKET")
        self.assertEqual(algo["workingType"], "MARK_PRICE")
        self.assertTrue(algo["closePosition"])
        self.assertEqual(posts[0]["side"], "SELL")     # uzun → SELL stop


class _EvidenceExchange:
    """Kanıt dosyasını sunan minimal exchange (yalnız exchange_info)."""

    def __init__(self, info):
        self._info = info

    def exchange_info(self):
        return self._info


@unittest.skipUnless(os.path.exists(EVIDENCE),
                     "kanıt dosyası yok (exchangeInfo çekimi ayrı kanıt "
                     "dizininde; CI'da SKIP — talimat E §7 raporda kayıtlı)")
class C4ExchangeInfoContractTests(unittest.TestCase):
    """GERÇEK Binance exchangeInfo kanıtına karşı filtre sözleşmesi.

    _build_filters eşlemesi + tüm TRADING sembollerde:
      P17 tickSize/stepSize/minQty pozitif sonlu ondalık
      P18 stepSize basamakları ≤ quantityPrecision; tickSize ≤ pricePrecision
        (biçimlendirme `f"{qty:.{prec}f}"` hiçbir step katını
        yuvarlayıp bozamaz — -4014 precision reddi kaynağı YOK)
      P19 minQty, stepSize'ın tam katı
      P20 minNotional ≥ 0; filtreler eksiksiz (PRICE_FILTER/LOT_SIZE)
    """

    @classmethod
    def setUpClass(cls):
        with open(EVIDENCE, encoding="utf-8") as fh:
            cls.info = json.load(fh)
        cls.symbols = [s for s in cls.info.get("symbols", [])
                       if s.get("status") == "TRADING"]
        cls.filters = None           # alt sınıfta doldurulur

    def test_mapping_builds_filters_for_all_trading_symbols(self):
        from canary_runner import _build_filters
        wanted = [s["symbol"] for s in self.symbols]
        filters = _build_filters(_EvidenceExchange(self.info), wanted)
        self.assertEqual(set(filters), set(wanted))
        self.filters = filters
        for sym, f in filters.items():
            for key in ("tickSize", "stepSize", "minQty", "minNotional",
                        "quantityPrecision", "pricePrecision"):
                self.assertIn(key, f)

    def test_real_filter_contract_sweep(self):
        from canary_runner import _build_filters
        wanted = [s["symbol"] for s in self.symbols]
        filters = _build_filters(_EvidenceExchange(self.info), wanted)
        n = 0
        for s in self.symbols:
            f = filters[s["symbol"]]
            # P17
            tick, step, min_qty = (Decimal(f["tickSize"]),
                                   Decimal(f["stepSize"]),
                                   Decimal(f["minQty"]))
            self.assertGreater(tick, 0)
            self.assertGreater(step, 0)
            self.assertGreater(min_qty, 0)
            # P18 — biçimlendirme kaybı imkânsız
            self.assertLessEqual(dec_places(f["stepSize"]),
                                 int(f["quantityPrecision"]),
                                 f"{s['symbol']} step {f['stepSize']} prec "
                                 f"{f['quantityPrecision']}")
            self.assertLessEqual(dec_places(f["tickSize"]),
                                 int(f["pricePrecision"]),
                                 f"{s['symbol']} tick {f['tickSize']} pprec "
                                 f"{f['pricePrecision']}")
            # P19 — minQty step katı
            self.assertTrue(is_multiple(min_qty, step),
                            f"{s['symbol']} minQty {min_qty} step {step}")
            # P20 — minNotional negatif olamaz
            self.assertGreaterEqual(Decimal(f["minNotional"]), 0)
            n += 1
        self.assertGreater(n, 200)              # gerçek evren büyüklüğü


if __name__ == "__main__":
    unittest.main()
