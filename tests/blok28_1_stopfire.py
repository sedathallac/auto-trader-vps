"""BLOK28.1 fixture onarımı (AŞAMA 10, 2026-11-29) — borsa-tarafı stop
tetiklenmesinin gerçek Binance sözleşme alanları.

FakeExchange (tests/blok28_1_fake.py — ek talimat gereği DOKUNULMAZ)
borsa-tarafı stop tetiklenmesini gerçek endpoint sözleşmelerinden üç
alanda sapar:
  1. tetiklenme sonrası Query Algo Order yanıtı actualOrderId TAŞIMAZ
     (gerçek yanıtta tetiklenen normal emrin kimliği bu alandadır;
     plain "orderId" alanı YOKTUR);
  2. tetiklenen GERÇEK normal emir oluşmaz (GET /fapi/v1/order ile
     sorgulanabilir FILLED kayıt);
  3. userTrades kayıtları orderId/positionSide taşımaz (gerçek yanıt
     her ikisini HER ZAMAN taşır).
AŞAMA 1/2 kanıt zincirleri bu alanları ZORUNLU kılar:
  - `_finalize_algo_terminal` → actualOrderId → `_verify_linked_order`
    (P_TRIGGERED yazımı bağlı emrin SORGULU doğrulamasına bağlı);
  - `_select_close_trades` orderId tek-emir + positionSide disiplini
    (userTrades'ten kapanış kanıtı).
Bu modül sahne eksiklerini TEST tarafında tamamlar; FakeExchange'e
yazmaz, onun davranışını değiştirmez. Tüm değerler borsa kayıtlarından
okunur (giriş emrinin executedQty'si, algo'nun triggerPrice'ı) —
uydurma fiyat/miktar YOK.
"""


def enrich_user_trades(ex):
    """`user_trades` çıktısını gerçek Binance şekline tamamla: her işlem
    kaydına positionSide="BOTH" (one-way mod) ve üretici emrin orderId'si
    eklenir. Üretici emir ex.orders içinde (symbol, side, executedQty,
    avgPrice) birebir eşleşmesiyle bulunur; eşleşmeyen kayıt orderId
    ALMAZ — strict matcher fail-closed kalır (varsayım üretilmez)."""
    orig = ex.user_trades

    def wrapped(symbol, start_ms=None, limit=100):
        out = []
        for t in orig(symbol, start_ms, limit):
            t = dict(t)
            t.setdefault("positionSide", "BOTH")
            if "orderId" not in t:
                for o in ex.orders.values():
                    if o.get("symbol") == t.get("symbol") and \
                            o.get("side") == t.get("side") and \
                            str(o.get("executedQty")) == t.get("qty") and \
                            str(o.get("avgPrice")) == t.get("price"):
                        t["orderId"] = o["orderId"]
                        break
            out.append(t)
        return out

    ex.user_trades = wrapped


def arm_triggered_stop(ex, cid):
    """Tetiklenmiş/tetiklenecek closePosition stop'unun borsa tarafını
    gerçek sözleşmeyle tamamla: algo kaydına actualOrderId ve ex.orders'a
    tetiklenen FILLED normal emir. closePosition stop TAM pozisyonu
    trigger fiyatından kapatır: qty = giriş emrinin executedQty'si,
    fiyat = algo'nun triggerPrice'ı (uydurma YOK). Fire zaten test
    senaryosunda gerçekleşir (auto_trigger / _check_triggers /
    premium_index) — bu yardımcı yalnız KİMLİK kaydını tamamlar, yeni
    fill ÜRETMEZ."""
    algo = ex.algos[cid]
    symbol = algo["symbol"]
    entry_side = "BUY" if algo["side"] == "SELL" else "SELL"
    qty = None
    for o in ex.orders.values():
        if o.get("symbol") == symbol and o.get("side") == entry_side \
                and not o.get("reduceOnly") \
                and o.get("status") == "FILLED":
            qty = str(o["executedQty"])
            break
    if qty is None:
        raise AssertionError(
            f"arm_triggered_stop: {symbol} giriş emri bulunamadı ({cid})")
    px = str(algo["triggerPrice"])
    oid = 900000 + int(algo["algoId"])
    algo["actualOrderId"] = oid
    key = f"ALGOFIRE{oid}"
    ex.orders[key] = {
        "orderId": oid, "symbol": symbol, "side": algo["side"],
        "type": "STOP_MARKET", "status": "FILLED",
        "executedQty": qty, "avgPrice": px,
        "cumQuote": str(float(qty) * float(px)),
        "clientOrderId": key, "reduceOnly": True, "positionSide": "BOTH",
    }
