"""GÖREV 2026-11-27 (devam) — iki canlı blokerin kaynak düzeltmelerinin
YALNIZCA YENİ davranış testleri (mevcut kapsamın tekrarı DEĞİL; ağ çağrısı
YOK — FakeExchange/FakeTransport + izole fixture DB).

KUSUR 1 — ENA manuel-kapanış uzlaştırması (canlı vaka: ENAUSDT pos 1):
  kök neden (canlıda teşhis 2026-11-27):
    a) _resolve_unexpected_flat'in userTrades dalı prot_cid VARLIĞINA
       bağlıydı — koruma hiç yerleşmediğinde (PROTECTION_NO_POSITION →
       P_FAILED) manuel kapanış kalıcı FLAT_UNRESOLVED kalıyordu;
    b) benimsenen pozisyonun entry_ts değeri REAL fill zamanı değil
       BENİMSEME zamanıydı → manuel kapanış fill'i pencere DIŞINDA
       filtreleniyordu (fill 08:06, benimseme 17:45).
  düzeltme: _match_close_fills_from_history (giriş emri provenance +
  userTrades TAM-kapanış kanıtı, prot_cid GEREKMEZ) + _entry_fill_ts
  (defter entry_ts = gerçek fill zamanı).

KUSUR 2b — V3 account parser entryPrice (canlıda doğrulandı):
  gerçek /fapi/v3/account positions[] satırı entryPrice (ve leverage)
  TAŞIMAZ → eski parser MISSING_REQUIRED_FIELD → AG_BASELINE_INCOMPLETE
  ile hesap kapısı TÜM girişleri reddediyordu. Düzeltme: V3 kaynağında
  entryPrice Optional (None = BİLİNMEYOR); positionRisk zorunlu KALIR;
  bilinmezlik kapı denetiminde GÖRÜNÜR.
"""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.blok28_1_fake import FakeExchange, FakeClock, make_canary, prime, T0

from canary_exchange import ExchangeUnavailable
from canary_live import CLIENT_PREFIX, X_CONFIRMED
from canary_account_model import InvalidFieldError, parse_account_positions
from canary_account_risk_gate import AccountRiskGate
from tests.test_canary_account_adapter import FakeTransport, _full_responses
from tests.test_canary_account_model import (
    FIX_ACCOUNT_V3, T_REQ, EP_V3_ACCOUNT, _meta)

BAR = 4 * 3600 * 1000
STRIP_KEYS = ("executedQty", "avgPrice", "cumQuote", "fills")

# ENA vakası zaman çizgisi (canlı: fill 08:06 → manuel kapanış →
# benimseme 17:45; burada +3h / +9h olarak izole yeniden üretilir)
T_ENTRY = T0 + 100 * BAR           # gerçek giriş fill anı
DT_CLOSE = 3 * 3600 * 1000         # operatör manuel kapanış gecikmesi
DT_ADOPT = 9 * 3600 * 1000         # çözümleme/benimseme gecikmesi


# ---------------------------------------------------------------------------
# KUSUR 1 — ENA manuel-kapanış uzlaştırması
# ---------------------------------------------------------------------------

class EnaFlatReconcileBase(unittest.TestCase):
    """Ortak kurulum: ENA vakasının izole yeniden üretimi.

    1. giriş POST yanıtı fill alanlarından soyulur (C281E1 vakası) +
       sorgu geçici başarısız → FILL_UNCONFIRMED, emir FILLED+pos_id'siz,
       borsada pozisyon AÇIK;
    2. _install_real_order_timestamps: fake emir kayıtlarına updateTime
       (≈fill anı) ekler — gerçek Binance davranışı; benimseme-saatli
       entry_ts hatası ancak böyle test edilebilir;
    3. operatör pozisyonu manuel kapatır (borsa flat + userTrades'e gerçek
       yabancı fill);
    4. saatler SONRA risk döngüsü benimseme + uzlaştırmayı çalıştırır."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.clock = FakeClock(T_ENTRY)
        self.ex = FakeExchange(clock_ms=self.clock)
        self.lc = make_canary(self.tmp.name, self.ex)
        prime(self.lc)
        self.query_fail = True
        self._install_real_order_timestamps()
        self._install_strip()
        self._install_query_override()

    # -- kurulum yardımcıları ------------------------------------------------

    def _install_real_order_timestamps(self):
        orig = self.ex.new_order

        def new_order(symbol, side, type_, *a, **kw):
            orig(symbol, side, type_, *a, **kw)
            cid = kw.get("client_order_id")
            if cid and cid in self.ex.orders:
                self.ex.orders[cid]["updateTime"] = str(int(self.clock()))
            return dict(self.ex.orders.get(cid, {}))

        self.ex.new_order = new_order

    def _install_strip(self):
        orig = self.ex.new_order

        def new_order(symbol, side, type_, *a, **kw):
            resp = orig(symbol, side, type_, *a, **kw)
            cid = kw.get("client_order_id")
            if cid and cid.startswith(f"{CLIENT_PREFIX}E"):
                resp = {k: v for k, v in resp.items() if k not in STRIP_KEYS}
            return resp

        self.ex.new_order = new_order

    def _install_query_override(self):
        orig = self.ex.query_order

        def query_order(symbol, order_id=None, client_order_id=None):
            if self.query_fail:
                raise ExchangeUnavailable("simüle geçici sorgu hatası")
            resp = orig(symbol, order_id, client_order_id)
            # gerçek GET /fapi/v1/order fills[] DÖNDÜRMEZ
            return {k: v for k, v in resp.items() if k != "fills"}

        self.ex.query_order = query_order

    # -- senaryo adımları ----------------------------------------------------

    def _lost_entry(self, symbol="ETHUSDT", direction=-1):
        """Giriş fill'i kaybolur: FILL_UNCONFIRMED; emir FILLED+pos_id'siz;
        borsada pozisyon AÇIK (gerçek miktar positionAmt'ten okunur)."""
        recs = self.lc.try_entry(symbol, direction, 100.0,
                                 T0 + 400 * BAR, self.lc._now())
        return recs[0]

    def _open_qty(self, symbol="ETHUSDT"):
        return abs(self.ex.positions[symbol]["positionAmt"])

    def _manual_close(self, qty, px, comm=0.031, buyer=True,
                      symbol="ETHUSDT", ts=None):
        """Operatör manuel kapanışı: borsayı flat yap + userTrades'e GERÇEK
        fill kaydı (canary emri DEĞİL — orderId yabancı). GÖREV 2026-11-28
        katı alan düzeltmesi fixture onarımı: gerçek userTrades yanıtı
        positionSide'ı HER ZAMAN taşır — kurulum pozisyonu SHORT (hedge
        tarafı; SELL+SHORT short ekler, BUY+SHORT short kapatır)."""
        self.ex.positions[symbol] = {"positionAmt": 0.0, "entryPrice": 0.0}
        self.ex.trades.append({
            "time": int(ts if ts is not None else self.clock()),
            "symbol": symbol, "side": "BUY" if buyer else "SELL",
            "price": str(px), "qty": str(qty), "commission": str(comm),
            "buyer": buyer, "orderId": 990001, "positionSide": "SHORT"})

    def _adopt_tick(self):
        """Saatler sonra çözümleme döngüsü: sorgu düzeldi; yeni emir POST
        sayısı öncesi/sonrası karşılaştırma için kaydedilir."""
        self.query_fail = False
        self.posts_before = [dict(c) for c in self.ex.post_calls]
        return self.lc.risk_tick()

    def _pos_events(self, kind):
        return self.lc._db_execute(
            "SELECT detail FROM risk_events WHERE kind=?", (kind,)).fetchall()


class TestManualCloseReconcile(EnaFlatReconcileBase):
    """Ana senaryo: manuel kapanış, prot_cid YOKKEN provenance + tam-kapanış
    kanıtıyla defterde çözülür; gerçek fill zamanı / VWAP / komisyon /
    realized PnL / zaman gerçek kayıtlardan; YENİ EMİR POST YOK."""

    def test_full_close_resolved_with_real_fill_ts_and_vwap(self):
        rec = self._lost_entry()
        self.assertIn("FILL_UNCONFIRMED", rec["result"])
        qty = self._open_qty()
        self.assertGreater(qty, 0)
        entry_px = self.ex.orders["C281E1"]["avgPrice"]   # gerçek fill fiyatı
        # operatör pozisyonu İKİ gerçek fill ile manuel kapatır
        self.clock.advance(DT_CLOSE)
        t_close_1 = self.clock()
        q1, q2 = qty / 2, qty - qty / 2
        self._manual_close(q1, 99.0, comm=0.020)
        self.clock.advance(30_000)
        t_close_2 = self.clock()
        self._manual_close(q2, 100.0, comm=0.011)
        # saatler sonra çözümleme
        self.clock.advance(DT_ADOPT)
        self._adopt_tick()
        # yeni emir POST YOK (yalnız salt-okunur sorgu + userTrades GET)
        self.assertEqual(self.ex.post_calls, self.posts_before)
        pos = self.lc.rm._pos(1)
        self.assertEqual(pos["status"], "CLOSED")
        # kök neden b: defter entry_ts GERÇEK fill zamanı (benimseme DEĞİL)
        self.assertEqual(pos["entry_ts"], T_ENTRY)
        # çıkış değeri gerçek kayıtlardan: VWAP + komisyon toplamı + son zaman
        vwap = (q1 * 99.0 + q2 * 100.0) / qty
        self.assertAlmostEqual(pos["exit_px"], vwap, places=9)
        self.assertAlmostEqual(pos["exit_comm"], 0.031, places=9)
        self.assertEqual(pos["exit_ts"], t_close_2)
        # realized PnL gerçek fiyatlarla: SHORT → yön*(exit−entry)
        self.assertAlmostEqual(pos["realized"],
                               -1.0 * qty * (vwap - float(entry_px)),
                               places=9)
        # koruma hiç yerleşmedi (prot_cid None) — çözüm YİNE çalıştı
        lp = self.lc._live_pos_row(1)
        self.assertIsNone(lp["protection_client_id"])
        self.assertEqual(lp["exit_status"], X_CONFIRMED)
        # denetim izi: tek POSITION_CLOSED, kanıt kaynağı belli
        closed = self._pos_events("POSITION_CLOSED")
        self.assertEqual(len(closed), 1)
        self.assertIn("user_trades_provenance", closed[0][0])
        # giriş kilidi temiz (drift yok)
        self.assertEqual(self.lc._get_state("unowned_position_seen"), "0")
        self.assertEqual(self.lc.rm.open_positions(), [])

    def test_repeated_reconciliation_no_double_booking(self):
        """Aynı kapanış tekrar işlenmez: ikinci/üçüncü döngü çift kayıt ya
        da çift PnL üretmez (idempotency)."""
        self._lost_entry()
        qty = self._open_qty()
        self.clock.advance(DT_CLOSE)
        self._manual_close(qty, 99.0)
        self.clock.advance(DT_ADOPT)
        self._adopt_tick()
        pos = self.lc.rm._pos(1)
        self.assertEqual(pos["status"], "CLOSED")
        first_realized, first_exit_px = pos["realized"], pos["exit_px"]
        self.lc.risk_tick()
        self.lc.risk_tick()
        pos = self.lc.rm._pos(1)
        self.assertEqual(pos["status"], "CLOSED")          # üzerine yazılmaz
        self.assertEqual(pos["realized"], first_realized)
        self.assertEqual(pos["exit_px"], first_exit_px)
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 1)
        self.assertEqual(self.ex.post_calls, self.posts_before)


class TestUnresolvedFailClosed(EnaFlatReconcileBase):
    """Kanıt eksik/çelişkili → pozisyon CLOSED YAPILMAZ; UNRESOLVED + giriş
    kilidi korunur; kör kapatma/ yeni POST YOK (fail-closed sözleşme)."""

    def _assert_unresolved(self):
        pos = self.lc.rm._pos(1)
        self.assertEqual(pos["status"], "OPEN")            # CLOSED yazılmaz
        self.assertIsNone(pos["exit_px"])
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 0)
        # kör kapatma yok: yeni emir POST edilmedi
        self.assertEqual(self.ex.post_calls, self.posts_before)
        # drift alarmı + giriş kilidi korunur
        self.assertEqual(self.lc._get_state("unowned_position_seen"), "1")
        drift = self.lc._db_execute(
            "SELECT detail FROM risk_events WHERE kind='POSITION_DRIFT' "
            "ORDER BY rowid DESC LIMIT 1").fetchone()
        self.assertIn("FLAT_UNRESOLVED", drift[0])

    def test_partial_close_stays_unresolved(self):
        """KISMİ kapanış tam kapanış SAYILMAZ (miktar kanıtı şart)."""
        self._lost_entry()
        qty = self._open_qty()
        self.clock.advance(DT_CLOSE)
        self._manual_close(qty * 0.4, 99.0)                # eksik miktar
        self.clock.advance(DT_ADOPT)
        self._adopt_tick()
        self._assert_unresolved()

    def test_overclose_contradiction_stays_unresolved(self):
        """Ters fill toplamı girişi AŞIYOR → çelişki → kanıt YOK."""
        self._lost_entry()
        qty = self._open_qty()
        self.clock.advance(DT_CLOSE)
        self._manual_close(qty * 1.5, 99.0)                # fazla miktar
        self.clock.advance(DT_ADOPT)
        self._adopt_tick()
        self._assert_unresolved()

    def test_wrong_side_close_not_matched(self):
        """Girişle AYNI yönlü fill kapanış sayılmaz (side kanıtı)."""
        self._lost_entry()
        qty = self._open_qty()
        self.clock.advance(DT_CLOSE)
        self._manual_close(qty, 99.0, buyer=False)         # SELL — SHORT
        self.clock.advance(DT_ADOPT)                       # kapanışı değil
        self._adopt_tick()
        self._assert_unresolved()

    def test_missing_trade_history_stays_unresolved(self):
        """Borsa flat AMA userTrades'te kapanış kaydı YOK → geçmiş eksik →
        CLOSED YAZILMAZ (uydurma fiyat/PnL YOK)."""
        self._lost_entry()
        self.clock.advance(DT_CLOSE)
        # trade kaydı düşülmeden borsa flat yapılır (geçmiş eksik)
        self.ex.positions["ETHUSDT"] = {"positionAmt": 0.0,
                                        "entryPrice": 0.0}
        self.clock.advance(DT_ADOPT)
        self._adopt_tick()
        self._assert_unresolved()


class TestMatcherProvenanceDefense(EnaFlatReconcileBase):
    """Savunma derinliği: benimseme SONRASI saklanan ENTRY kanıtı
    bozulursa/rowsa matcher RED der — kanıt zinciri birebir doğrulanır.
    (Benimseme anındaki provenance reddi ayrıca mevcut
    TestProvenanceMismatch testleriyle kanıtlı — tekrarlanmaz.)"""

    def _adopted_open_pos(self):
        """Kısmi kapanış senaryosu: pozisyon OPEN kalır (benimseme tam,
        uzlaştırma kanıtsız) — matcher'ı izole test etmek için zemin."""
        self._lost_entry()
        qty = self._open_qty()
        self.clock.advance(DT_CLOSE)
        self._manual_close(qty * 0.4, 99.0)
        self.clock.advance(DT_ADOPT)
        self._adopt_tick()
        pos = self.lc.rm._pos(1)
        self.assertEqual(pos["status"], "OPEN")
        return pos

    def test_corrupted_entry_provenance_rejected(self):
        """Saklanan ENTRY sonucunun clientOrderId'i bozuldu → kanıt RED."""
        self._adopted_open_pos()
        row = self.lc._db_execute(
            "SELECT client_id, result FROM live_orders WHERE kind='ENTRY' "
            "AND pos_id=1").fetchone()
        r = json.loads(row[1])
        r["clientOrderId"] = "NOT-OUR-ORDER"
        self.lc._db_execute(
            "UPDATE live_orders SET result=? WHERE client_id=?",
            (json.dumps(r), row[0]))
        self.lc.db.commit()
        self.assertIsNone(
            self.lc._match_close_fills_from_history(self.lc.rm._pos(1)))

    def test_entry_order_row_missing_rejected(self):
        """pos_id'li ENTRY emri defterde YOK → kanıt kaynağı yok → RED."""
        pos = self._adopted_open_pos()
        self.lc._db_execute(
            "UPDATE live_orders SET pos_id=NULL WHERE kind='ENTRY' "
            "AND pos_id=1")
        self.lc.db.commit()
        self.assertIsNone(
            self.lc._match_close_fills_from_history(pos))


# ---------------------------------------------------------------------------
# KUSUR 2b — V3 account parser entryPrice
# ---------------------------------------------------------------------------

# Canlı gözlem (2026-11-27, /fapi/v3/account positions[0] gerçek yanıtı):
# alanlar: initialMargin, isolatedMargin, isolatedWallet, maintMargin,
# notional, positionAmt, positionSide, symbol, unrealizedProfit,
# updateTime — entryPrice/leverage/breakEvenPrice YOK.
V3_ROW_REAL = {
    "symbol": "1000BONKUSDT", "positionSide": "BOTH",
    "positionAmt": "-11752", "updateTime": T_REQ,
    "notional": "-25.19", "initialMargin": "1.26",
    "maintMargin": "0.05", "isolatedMargin": "0",
    "isolatedWallet": "0", "unrealizedProfit": "-0.11"}


class TestV3EntryPriceOptional(unittest.TestCase):
    """Gerçek şekilli V3 satırı parse EDİLİR; entryPrice/leverage None
    (BİLİNMEYOR); alan VARSA katı doğrulama sürer. (positionRisk
    zorunluluğu test_ena_remediation TestOtherMandatoryFieldsFailClosed
    test_missing_entry_price_raises'ta GÜNCELLENEREK korunur — tekrar
    yazılmaz.)"""

    def test_v3_real_shape_parses_entry_price_and_leverage_none(self):
        snap = parse_account_positions(
            {"positions": [dict(V3_ROW_REAL)]},
            _meta("account", EP_V3_ACCOUNT))
        self.assertEqual(len(snap.entries), 1)
        e = snap.entries[0]
        self.assertIsNone(e.entryPrice)      # BİLİNMEYOR (uydurma YOK)
        self.assertIsNone(e.leverage)        # BİLİNMEYOR (önceki düzeltme)
        self.assertAlmostEqual(e.positionAmt, -11752.0)
        self.assertEqual(e.symbol, "1000BONKUSDT")
        self.assertAlmostEqual(e.notional, -25.19)

    def test_v3_entry_price_present_but_invalid_still_strict(self):
        """Alan VARSA katı doğrulama sürer: negatif fiyat RED (None'a
        düşmez — 'eksik' ile 'geçersiz' farklı şeydir)."""
        bad = dict(V3_ROW_REAL, entryPrice="-1.0")
        with self.assertRaises(InvalidFieldError):
            parse_account_positions(
                {"positions": [bad]}, _meta("account", EP_V3_ACCOUNT))


class TestGateV3EntryPriceRealShape(unittest.TestCase):
    """Canlı blokerin kapı düzeyinde kanıtı: gerçek şekilli V3 satırları
    (entryPrice/leverage YOK) baseline'i BOZMAZ → AG_BASELINE_INCOMPLETE
    YOK; bilinmezlik denetimde GÖRÜNÜR (sessiz geçiş yok)."""

    NOW = T_REQ + 2_000
    BRACKETS = {"BTCUSDT": [
        {"bracket": 1, "floor": 0.0, "cap": 50_000.0, "ratio": 0.004,
         "cum": 0.0, "max_leverage": 20}]}

    def _gate(self, v3_positions):
        resp = _full_responses()
        resp["/fapi/v3/account"] = dict(
            FIX_ACCOUNT_V3, positions=v3_positions)
        # açık emirler C281 sahipliğinde (AG_UNKNOWN_OWNER_ORDER hariç tut)
        resp["/fapi/v1/openOrders"] = [
            {"orderId": 1001, "symbol": "BTCUSDT", "status": "NEW",
             "clientOrderId": "C281x1", "price": "220.0", "avgPrice": "0",
             "origQty": "0.5", "executedQty": "0", "cumQuote": "0",
             "timeInForce": "GTC", "type": "LIMIT", "side": "BUY",
             "stopPrice": "0", "updateTime": T_REQ,
             "workingType": "CONTRACT_PRICE", "reduceOnly": False,
             "closePosition": False, "positionSide": "BOTH"}]
        resp["/fapi/v1/openAlgoOrders"] = [
            {"algoId": 9001, "symbol": "BTCUSDT", "algoType": "CONDITIONAL",
             "side": "SELL", "algoStatus": "NEW", "clientAlgoId": "C281a1",
             "triggerPrice": "61234.5", "totalAmt": "0",
             "workingType": "MARK_PRICE", "positionSide": "BOTH",
             "updateTime": T_REQ}]
        return AccountRiskGate(
            FakeTransport(resp), brackets_by_symbol=self.BRACKETS,
            max_age_ms=5_000, margin_buffer_usdt=50.0,
            clock_ms=lambda: self.NOW)

    def test_v3_real_shape_no_parse_error_gate_passes(self):
        d = self._gate([dict(V3_ROW_REAL)]).evaluate(
            symbol="BTCUSDT", direction=1, notional=100.0,
            rm=None, now_ms=self.NOW)
        # canlı bloker kök nedeni: PARSE_ERROR ÜRETMEMELİ
        self.assertNotIn("AG_BASELINE_INCOMPLETE", " ".join(d.reasons))
        self.assertTrue(d.passed, d.reasons)
        # bilinmezlik DENETİMDE GÖRÜNÜR (fail-closed sözleşme korunur)
        self.assertEqual(d.audit.get("positions_with_unknown_entry_price"),
                         ["1000BONKUSDT"])
        self.assertTrue(any("AG_UNKNOWN_ENTRY_PRICE" in w for w in d.warnings))


if __name__ == "__main__":
    unittest.main()
