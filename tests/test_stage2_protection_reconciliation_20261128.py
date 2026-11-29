"""CANARY MASTER AŞAMA 2 (P0) 2026-11-28 — STOP KORUMASI DOĞRULAMASI,
ALGO KANIT ZİNCİRİ VE KAPANIŞ MUTABAKATI testleri.

Yalnızca BU aşamanın YENİ senaryoları (önceki paketler TEKRAR
ÇALIŞTIRILMAZ — Aşama 10 tam suite istisnası):

S2-A — `_verify_protection_order` katılığı:
  - yalnız ÇALIŞAN (NEW) algo emri P_VERIFIED olabilir; TRIGGERED /
    FILLED / CANCELED terminal algo HÂLÂ AKTİF STOP SAYILMAZ;
  - durum alanı okunamıyorsa (eksik/None) kanıt YOK (fail-closed);
  - emir TİPİ (STOP_MARKET), workingType (MARK_PRICE) ve closePosition
    sözleşmesi de doğrulanır — yanlış alanlı emir PROTECTION_VERIFIED
    SAYILMAZ (query fallback terminal algo kabulünü kapatır).

S2-B — direction tip kontrolü (ek talimat madde 4): Python'da
  True == 1 olduğundan `direction not in (-1, 1)` boolean'ları (ve
  1.0 float'ı) REDDETMEZ. `_direction_ok` GERÇEK tam sayı zorunlu
  kılar; üç fonksiyonda (`_select_close_trades`,
  `_match_close_via_protection_order`, `_verify_linked_order`)
  uygulanır. SQLite bool'u 1 olarak sakladığından bool senaryoları
  DİREKT fonksiyon çağrısıyla test edilir (DB üzerinden imkânsız).

S2-C — `_select_close_trades` işlem sembolü provenance: endpoint
  sembol filtresine güvenilmez; kayıt pozisyon sembolüyle uyuşmazsa
  kanıt YOK (fail-closed).

LONG GERÇEK SETUP (ek talimat madde 4): mevcut 12-test legacy paketi
tamamen SHORT kurulumuydu — burada LONG pozisyon (direction +1, BUY
giriş, SELL koruma, hedge tarafı LONG, kapanış buyer=False + SELL)
gerçek düzenekle kurulur.

Düzenek: FakeExchange + izole TemporaryDirectory DB; gerçek Binance
bağlantısı YOK; koruma-testlerinde sorgular sahte borsa üzerinden.
Ağ izolasyonu koşu katmanında: unshare -Urn (bkz. aşama raporu).
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_flat_reconcile_v3_entryprice_20261127 import (
    EnaFlatReconcileBase, DT_CLOSE)
from tests.test_legacy_trade_matcher_strict_20261128 import LegacyMatcherBase
from canary_live import (
    _direction_ok, P_PENDING, P_VERIFIED, P_TRIGGERED)

SYM = "ETHUSDT"


# ---------------------------------------------------------------------------
# S2-B — direction tip kontrolü (direkt çağrı; DB bool test edilemez)
# ---------------------------------------------------------------------------

class TestDirectionTypeStrict(EnaFlatReconcileBase):
    """`True == 1` ve `1.0 in (-1, 1)` Python gerçeklikleri — eski
    `not in (-1, 1)` kontrolü bu değerleri REDDETMİYORDU."""

    def _valid_long_trade(self):
        t = int(self.clock())
        return {"time": t, "symbol": SYM, "side": "SELL",
                "price": "97.0", "qty": "0.99", "commission": "0.02",
                "buyer": False, "orderId": 990003,
                "positionSide": "LONG"}, t - 1

    # 1) yalnız GERÇEK tam sayı -1/+1 kabul
    def test_direction_ok_accepts_real_ints_only(self):
        self.assertTrue(_direction_ok(1))
        self.assertTrue(_direction_ok(-1))
        self.assertFalse(_direction_ok(2))
        self.assertFalse(_direction_ok(0))
        self.assertFalse(_direction_ok(None))

    # 2) bool / float / string RED — eski kontrolün kaçırdıkları
    def test_direction_ok_rejects_bool_float_string(self):
        for bad in (True, False, 1.0, -1.0, 0.0, "1", "-1", [1]):
            self.assertFalse(_direction_ok(bad), repr(bad))

    # 3) `_select_close_trades` direction=True → None (eski kod True'yu
    #    SHORT gibi işliyordu: True == 1 == pozitif yön!)
    def test_select_close_trades_rejects_bool_direction(self):
        trade, ws = self._valid_long_trade()
        pos = {"direction": True, "symbol": SYM}
        self.assertIsNone(
            self.lc._select_close_trades(pos, [trade], ws))
        pos = {"direction": False, "symbol": SYM}
        self.assertIsNone(
            self.lc._select_close_trades(pos, [trade], ws))

    # 4) direction=1.0 (float) → None — `1.0 in (-1, 1)` True'dur
    def test_select_close_trades_rejects_float_direction(self):
        trade, ws = self._valid_long_trade()
        pos = {"direction": 1.0, "symbol": SYM}
        self.assertIsNone(
            self.lc._select_close_trades(pos, [trade], ws))
        pos = {"direction": -1.0, "symbol": SYM}
        self.assertIsNone(
            self.lc._select_close_trades(pos, [trade], ws))

    # 5) kontrol: GERÇEK tam sayı yön → geçerli trade kabul edilir
    def test_select_close_trades_accepts_real_int_direction(self):
        trade, ws = self._valid_long_trade()
        pos = {"direction": 1, "symbol": SYM}
        closes = self.lc._select_close_trades(pos, [trade], ws)
        self.assertEqual(closes, [trade])

    # 6) `_match_close_via_protection_order` direction=True → kanıt YOK
    def test_match_close_via_protection_rejects_bool_direction(self):
        pos = {"direction": True, "symbol": SYM, "entry_ts": 0,
               "units": 0.99}
        self.assertIsNone(
            self.lc._match_close_via_protection_order(pos, "C281P1"))
        pos["direction"] = 1.0
        self.assertIsNone(
            self.lc._match_close_via_protection_order(pos, "C281P1"))

    # 7) `_verify_linked_order` direction=True/1.0 → None; GERÇEK tam
    #    sayı + doğru alanlı emir → KABUL (kontrol)
    def test_verify_linked_order_rejects_bool_and_float_direction(self):
        self.query_fail = False
        self.ex.orders["ALGOLINK990003"] = {
            "orderId": 990003, "symbol": SYM, "side": "SELL",
            "type": "STOP_MARKET", "status": "FILLED",
            "clientOrderId": "ALGOLINK990003", "positionSide": "LONG",
            "executedQty": "0.99", "avgPrice": "97.0"}
        # bool/float yön → kimlik doğrulaması YAPILMAZ (fail-closed)
        self.assertIsNone(self.lc._verify_linked_order(
            SYM, 990003, direction=True))
        self.assertIsNone(self.lc._verify_linked_order(
            SYM, 990003, direction=1.0))
        # kontrol: gerçek tam sayı + LONG kapanışı SELL/LONG → KABUL
        o = self.lc._verify_linked_order(SYM, 990003, direction=1)
        self.assertIsNotNone(o)
        self.assertEqual(o["orderId"], 990003)


# ---------------------------------------------------------------------------
# LONG GERÇEK SETUP — legacy koruma-kanıtı yolu (ek talimat madde 4)
# ---------------------------------------------------------------------------

class LongLegacyBase(EnaFlatReconcileBase):
    """LONG (direction +1) legacy düzeneği: BUY giriş, SELL koruma,
    hedge tarafı LONG, kapanış buyer=False + side SELL. side ile buyer
    BAĞIMSIZ verilir (buyer=None/eksik senaryolarında side DOĞRU kapanış
    yönünde kalır — red NEDENİ buyer alanı olsun)."""

    def _long_legacy_setup(self):
        rec = self._lost_entry(SYM, 1)
        self.assertIn("FILL_UNCONFIRMED", rec["result"])
        qty = self._open_qty(SYM)
        self.assertGreater(qty, 0)
        self._adopt_tick()
        pos = self.lc.rm._pos(1)
        self.assertEqual(pos["status"], "OPEN")
        self.assertEqual(pos["direction"], 1)
        lp = self.lc._live_pos_row(1)
        prot_cid = lp["protection_client_id"]
        self.assertTrue(prot_cid)
        # koruma LONG pozisyonda SELL tarafında olmalı
        self.assertEqual(self.ex.algos[prot_cid]["side"], "SELL")
        # legacy senaryo: pos_id'li ENTRY satırı yok → koruma-kanıtı yolu
        self.lc._db_execute(
            "DELETE FROM live_orders WHERE kind='ENTRY' AND pos_id=1")
        self.lc.db.commit()
        # koruma TETİKLENDİ; tetiklenen normal emir actualOrderId ile bağlı
        a = self.ex.algos[prot_cid]
        a["algoStatus"] = "TRIGGERED"
        a["status"] = "TRIGGERED"
        a["actualOrderId"] = "990003"
        self.posts_before = [dict(c) for c in self.ex.post_calls]
        return pos, qty, prot_cid

    def _long_close_trade(self, qty, px=97.0, comm=0.025, order_id=990003,
                          buyer=False, side="SELL", position_side="LONG",
                          symbol=SYM, include_buyer=True,
                          include_position_side=True, include_symbol=True):
        """Kapanış fill'ini userTrades'e yaz (borsayı flat yap)."""
        t = int(self.clock())
        self.ex.positions[SYM] = {"positionAmt": 0.0, "entryPrice": 0.0}
        rec = {"time": t, "side": side, "price": str(px),
               "qty": str(qty), "commission": str(comm)}
        if include_symbol:
            rec["symbol"] = symbol
        if include_buyer:
            rec["buyer"] = buyer
        if include_position_side:
            rec["positionSide"] = position_side
        if order_id is not None:
            rec["orderId"] = order_id
        self.ex.trades.append(rec)
        return t

    def _long_linked_order(self, qty):
        """Tetiklenen normal emrin borsadaki kaydı (LONG kapanışı:
        SELL + hedge tarafı LONG; gerçek GET /fapi/v1/order yanıtı
        positionSide taşır)."""
        self.ex.orders["ALGOLINK990003"] = {
            "orderId": 990003, "symbol": SYM, "side": "SELL",
            "type": "STOP_MARKET", "status": "FILLED",
            "clientOrderId": "ALGOLINK990003", "positionSide": "LONG",
            "executedQty": str(qty), "avgPrice": "97.0"}

    def _assert_unresolved(self):
        """Kanıt YOK → pozisyon OPEN kalır; muhasebe/event/işaret YOK;
        yeni emir POST YOK (fail-closed)."""
        self.assertFalse(
            self.lc._resolve_unexpected_flat(self.lc.rm._pos(1), {}))
        row = self.lc.rm._pos(1)
        self.assertEqual(row["status"], "OPEN")
        self.assertIsNone(row["exit_px"])
        self.assertIsNone(row["exit_ts"])
        self.assertEqual(len(self._pos_events("POSITION_CLOSED")), 0)
        self.assertEqual(self.ex.post_calls, self.posts_before)


class TestLongMatcherRealSetup(LongLegacyBase):
    """LONG pozisyonun kapanış eşleştirmesi — gerçek LONG düzenekle."""

    # 1) KONTROL: geçerli LONG kapanışı (buyer=False + SELL +
    #    positionSide LONG + actualOrderId bağlı) → CLOSED
    def test_long_valid_close_resolves(self):
        pos, qty, prot_cid = self._long_legacy_setup()
        self.clock.advance(DT_CLOSE)
        t = self._long_close_trade(qty)
        self._long_linked_order(qty)
        self.assertTrue(
            self.lc._resolve_unexpected_flat(self.lc.rm._pos(1), {}))
        row = self.lc.rm._pos(1)
        self.assertEqual(row["status"], "CLOSED")
        self.assertAlmostEqual(row["exit_px"], 97.0, places=9)
        self.assertAlmostEqual(row["exit_comm"], 0.025, places=9)
        self.assertEqual(row["exit_ts"], t)
        # LONG realized = +1 * qty * (exit − entry)
        realized = 1 * qty * (97.0 - pos["entry_px"])
        self.assertAlmostEqual(row["realized"], realized, places=9)
        events = self._pos_events("POSITION_CLOSED")
        self.assertEqual(len(events), 1)
        self.assertIn("protection_trigger_provenance", events[0][0])
        self.assertEqual(
            self.lc._live_pos_row(1)["protection_status"], P_TRIGGERED)
        # tetiklenmiş emir iptal EDİLMEDİ; yeni POST YOK
        self.assertEqual(self.ex.post_calls, self.posts_before)

    # 2) LONG buyer EKSİK (alan yok) → eski kod False VARSAYIYORDU:
    #    LONG kapanışında buyer=False BEKLENİR → varsayım yanlışlıkla
    #    KABUL üretirdi → şimdi kanıt YOK
    def test_long_buyer_missing_unresolved(self):
        pos, qty, prot_cid = self._long_legacy_setup()
        self.clock.advance(DT_CLOSE)
        self._long_close_trade(qty, include_buyer=False)
        self._assert_unresolved()

    # 3) LONG buyer=None → RED (boolean DEĞİL)
    def test_long_buyer_none_unresolved(self):
        pos, qty, prot_cid = self._long_legacy_setup()
        self.clock.advance(DT_CLOSE)
        self._long_close_trade(qty, buyer=None)
        self._assert_unresolved()

    # 4) LONG buyer string "false" → RED (boolean DEĞİL)
    def test_long_buyer_string_false_unresolved(self):
        pos, qty, prot_cid = self._long_legacy_setup()
        self.clock.advance(DT_CLOSE)
        self._long_close_trade(qty, buyer="false")
        self._assert_unresolved()

    # 5) LONG kapanışında buyer=True (BUY = aynı yön) → aday değil →
    #    unresolved
    def test_long_buyer_wrong_direction_unresolved(self):
        pos, qty, prot_cid = self._long_legacy_setup()
        self.clock.advance(DT_CLOSE)
        self._long_close_trade(qty, buyer=True, side="BUY")
        self._assert_unresolved()

    # 6) positionSide TERS (LONG pozisyonda SHORT tarafı) → RED
    def test_long_position_side_short_unresolved(self):
        pos, qty, prot_cid = self._long_legacy_setup()
        self.clock.advance(DT_CLOSE)
        self._long_close_trade(qty, position_side="SHORT")
        self._assert_unresolved()

    # 7) positionSide EKSİK → RED
    def test_long_position_side_missing_unresolved(self):
        pos, qty, prot_cid = self._long_legacy_setup()
        self.clock.advance(DT_CLOSE)
        self._long_close_trade(qty, include_position_side=False)
        self._assert_unresolved()

    # 8) S2-C: işlem sembolü YABANCI (BTCUSDT) — endpoint filtresine
    #    güvenilmez; provenance uyuşmaz → kanıt YOK
    def test_long_foreign_symbol_trade_unresolved(self):
        pos, qty, prot_cid = self._long_legacy_setup()
        self.clock.advance(DT_CLOSE)
        self._long_close_trade(qty, symbol="BTCUSDT")
        self._assert_unresolved()

    # 9) S2-C: symbol alanı HİÇ YOK → kanıt YOK (fake'in userTrades
    #    erişimi symbol anahtarını zorunlu tuttuğundan DİREKT çağrıyla
    #    test edilir — gerçek Binance yanıtı symbol'ü her zaman taşır,
    #    eksik ancak bozuk katman/veri kirliliğinde oluşur)
    def test_long_symbol_missing_unresolved(self):
        pos, qty, prot_cid = self._long_legacy_setup()
        t = int(self.clock())
        trade = {"time": t, "side": "SELL", "price": "97.0",
                 "qty": str(qty), "commission": "0.025", "buyer": False,
                 "orderId": 990003, "positionSide": "LONG"}  # symbol YOK
        self.assertIsNone(self.lc._select_close_trades(
            {"direction": 1, "symbol": SYM}, [trade], t - 1))


class TestShortBuyerNone(LegacyMatcherBase):
    """SHORT kapanışında buyer=None (side DOĞRU kapanış yönü BUY iken)
    → red NEDENİ buyer alanının kendisi olmalı."""

    def test_short_buyer_none_unresolved(self):
        pos, qty, prot_cid = self._legacy_setup()
        self.clock.advance(DT_CLOSE)
        t = int(self.clock())
        self.ex.positions[SYM] = {"positionAmt": 0.0, "entryPrice": 0.0}
        # side BUY (SHORT kapanışı) ama buyer=None — boolean kanıt YOK
        self.ex.trades.append({
            "time": t, "symbol": SYM, "side": "BUY", "price": "97.0",
            "qty": str(qty), "commission": "0.025", "buyer": None,
            "orderId": 990003, "positionSide": "SHORT"})
        self._assert_unresolved()


# ---------------------------------------------------------------------------
# S2-A — `_verify_protection_order` katılığı
# ---------------------------------------------------------------------------

class ProtectionVerifyBase(EnaFlatReconcileBase):
    """Kurulum: benimsenmiş SHORT pozisyon + yerleşmiş/doğrulanmış
    koruma (P_VERIFIED). Senaryolar algoyu bozar, doğrulamayı PENDING'e
    geri çekip YENİDEN çalıştırır — yanlış/terminal algo P_VERIFIED
    YAPILMAMALI."""

    def _protected_position(self):
        self._lost_entry()
        self._adopt_tick()
        lp = self.lc._live_pos_row(1)
        self.assertEqual(lp["protection_status"], P_VERIFIED)
        self.prot_cid = lp["protection_client_id"]
        self.verified_events = len(self._pos_events("PROTECTION_VERIFIED"))
        self.assertGreaterEqual(self.verified_events, 1)
        return lp

    def _reverify_rejected(self):
        """P_PENDING'e geri çek + yeniden doğrula → RED beklenir."""
        self.lc._update_live_pos(1, protection_status=P_PENDING)
        self.assertFalse(self.lc._verify_protection_order(1, self.prot_cid))
        lp = self.lc._live_pos_row(1)
        self.assertEqual(lp["protection_status"], P_PENDING)
        # yeni PROTECTION_VERIFIED event YOK
        self.assertEqual(
            len(self._pos_events("PROTECTION_VERIFIED")),
            self.verified_events)

    def _mutate_algo(self, **kw):
        a = self.ex.algos[self.prot_cid]
        a.update(kw)
        return a


class TestProtectionVerificationStrict(ProtectionVerifyBase):

    # 1) KONTROL: NEW + doğru alanlar → doğrulanır
    def test_new_algo_correct_fields_verified(self):
        self._protected_position()
        self.assertTrue(self.lc._verify_protection_order(1, self.prot_cid))
        self.assertEqual(
            self.lc._live_pos_row(1)["protection_status"], P_VERIFIED)

    # 2) TRIGGERED algo HÂLÂ AKTİF STOP SAYILMAZ (open listesinde de
    #    YOK — yalnız query fallback ulaşabilir)
    def test_triggered_algo_not_verified(self):
        self._protected_position()
        self._mutate_algo(algoStatus="TRIGGERED", status="TRIGGERED",
                          actualOrderId="990003")
        self._reverify_rejected()

    # 3) CANCELED terminal algo → doğrulanmaz
    def test_canceled_algo_not_verified(self):
        self._protected_position()
        self._mutate_algo(algoStatus="CANCELED", status="CANCELED")
        self._reverify_rejected()

    # 4) FILLED terminal algo → doğrulanmaz
    def test_filled_algo_not_verified(self):
        self._protected_position()
        self._mutate_algo(algoStatus="FILLED", status="FILLED")
        self._reverify_rejected()

    # 5) durum alanları OKUNAMIYOR (None — bozuk katman/veri kirliliği)
    #    → kanıt YOK (fail-closed). Alanların tamamen silinmesi fake'in
    #    open_algo_orders yinelemesini kırdığından None ile kurulur;
    #    gerçek Binance yanıtı status'ü her zaman taşır.
    def test_missing_status_fields_not_verified(self):
        self._protected_position()
        self._mutate_algo(algoStatus=None, status=None)
        self._reverify_rejected()

    # 5b) durum alanları BOŞ string → kanıt YOK (fail-closed)
    def test_empty_status_fields_not_verified(self):
        self._protected_position()
        self._mutate_algo(algoStatus="", status="")
        self._reverify_rejected()

    # 6) yanlış emir TİPİ (TAKE_PROFIT_MARKET) → doğrulanmaz
    def test_wrong_order_type_not_verified(self):
        self._protected_position()
        self._mutate_algo(type="TAKE_PROFIT_MARKET")
        self._reverify_rejected()

    # 7) yanlış workingType (CONTRACT_PRICE) → doğrulanmaz
    def test_wrong_working_type_not_verified(self):
        self._protected_position()
        self._mutate_algo(workingType="CONTRACT_PRICE")
        self._reverify_rejected()

    # 8) closePosition="false" (koruma pozisyonu kapatmıyor) →
    #    doğrulanmaz
    def test_close_position_false_not_verified(self):
        self._protected_position()
        self._mutate_algo(closePosition="false")
        self._reverify_rejected()

    # 9) closePosition alanı HİÇ YOK → doğrulanmaz
    def test_close_position_missing_not_verified(self):
        self._protected_position()
        a = self.ex.algos[self.prot_cid]
        del a["closePosition"]
        self._reverify_rejected()

    # 10) algo sembolü YABANCI (BTCUSDT) → doğrulanmaz
    def test_algo_symbol_mismatch_not_verified(self):
        self._protected_position()
        self._mutate_algo(symbol="BTCUSDT")
        self._reverify_rejected()

    # 11) bozuk kanıt sonrası DÜZELTİLDİĞİNDE doğrulama geri gelir
    #     (fail-closed kalıcı takılma DEĞİL — kanıt yolu açıktır)
    def test_verification_recovers_after_fields_restored(self):
        self._protected_position()
        self._mutate_algo(workingType="CONTRACT_PRICE")
        self._reverify_rejected()
        self._mutate_algo(workingType="MARK_PRICE")
        self.assertTrue(self.lc._verify_protection_order(1, self.prot_cid))
        self.assertEqual(
            self.lc._live_pos_row(1)["protection_status"], P_VERIFIED)


if __name__ == "__main__":
    unittest.main()
