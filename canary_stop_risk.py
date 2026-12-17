"""canary_stop_risk.py — AŞAMA 5.4: TEK doğrulanmış stop-risk sözleşmesi.

KÖK NEDEN (görev §2, kanıtlı): sistemde İKİ BAĞIMSIZ stop tanımı vardı —
  A. sizing (Aşama 5.3): sigma tabanlı stop_pct; risk = notional ×
     (stop% + maliyet%) — YÜZDE sözleşmesi;
  B. koruma (BLOK28.1'den beri): _place_protection'ın −MAX_POSITION_NET_LOSS
     USDT NET bütçe mesafesinden trigger'lı STOP_MARKET (closePosition=true,
     workingType=MARK_PRICE) — USDT-BÜTÇE sözleşmesi.
İkisi hiçbir yerde birleştirilmedi; _brain_entry yalnız GÖRÜNÜRLÜK notu
yazıyordu (rec["stop_consistency_note"], S5-C). Aşama 5.4 bu ikisini TEK
sözleşmede birleştirir:

  1. `protection_usable_budget` — koruma stop'unun bütçe matematiği
     (BURADAN taşındı; _place_protection artık BUNU çağırır — FIXED mod
     davranışı BİREBİR aynı kalır).
  2. `stop_trigger_price` — trigger hesabı + tick yuvarlaması
     (toward_entry: loss KÜÇÜLÜR — güvenli yön).
  3. `stop_loss_estimate` — §3 gerçek stop riski: borsaya gönderilecek
     tetik fiyatından hesaplanan teorik zarar (fiyat riski + komisyon +
     funding; slippage tetik-fill farkı ayrıca etiketlenir).
  4. `stop_applicable` — stop'un mark'ın doğru tarafında/uygulanabilir
     olduğu kontrolü (entry-öncesi ön kontrol + yerleşim doğrulaması).

DİNAMİK MOD BÜTÜNLEŞMESİ: sizing (Aşama 5.3) `effective_risk_usdt`
üretir → pozisyona `stop_risk_usdt` olarak yazılır → _place_protection
bütçesi BU değer olur (üst sınır MAX_POSITION_NET_LOSS — mevcut operatör
sözleşmesi AŞILMAZ). Böylece teorik sizing riski = fiili koruma stop
riski. FIXED modda stop_risk_usdt YOK → bütçe MAX_POSITION_NET_LOSS
(öncekiyle birebir).

Saf fonksiyonlar — ağ/durum YOK; NaN/±Infinity RED (Aşama 5.1 sözleşmesi).
Yeni stop STRATEJİSİ İCAD EDİLMEZ: mevcut −5 USDT bütçe formülü ve
STOP_MARKET/closePosition/MARK_PRICE emir sözleşmesi DEĞİŞMEZ.
"""
import math
from decimal import Decimal, InvalidOperation, ROUND_FLOOR
from typing import Optional

from canary_liquidation import round_to_tick
from canary_risk import MAX_POSITION_NET_LOSS

# ---- ret kodları (ST_ = stop) ------------------------------------------------
ST_OK = "ST_OK"
ST_INVALID_INPUT = "ST_INVALID_INPUT"       # NaN/±inf/boyut/işaret hatası
ST_NO_BUDGET = "ST_NO_BUDGET"               # bütçe komisyon/funding'e gitti
ST_TRIGGER_UNCOMPUTABLE = "ST_TRIGGER_UNCOMPUTABLE"   # tick/price hesaplanamıyor
ST_WRONG_SIDE_OF_MARK = "ST_WRONG_SIDE_OF_MARK"       # stop mark'ı geçmiş
ST_NOT_APPLICABLE = "ST_NOT_APPLICABLE"     # mark yok → kanıt yok
ST_CONTRACT_MISMATCH = "ST_CONTRACT_MISMATCH"  # yerleşen trigger ≠ sözleşme


def _finite(v) -> bool:
    """Sonlu gerçek sayı (bool hariç)."""
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(float(v)))


def protection_usable_budget(budget_usdt, entry_comm, est_exit_comm,
                             funding_amount) -> dict:
    """Koruma stop'u için KULLANILABİLİR fiyat-riski bütçesi (USDT).

    _place_protection'ın ÖZGÜN formülünün birebir taşıması (tek kaynak):
        usable = budget − entry_comm − est_exit_comm + funding
    funding_amount: rm funding tablosundaki SUM(amount) işaretiyle —
    pozitif = ALINMIŞ (zararı azaltır), negatif = ÖDENMİŞ (zarara ekler).

    Dönüş: {ok, usable, reason} — usable ≤ 0 → ST_NO_BUDGET (fail-closed:
    bütçe maliyetlere gittiyse stop YERLEŞTİRİLEMEZ, çağıran mevcut
    çıkış mekanizmasını tetikler)."""
    for name, v in (("budget_usdt", budget_usdt), ("entry_comm", entry_comm),
                    ("est_exit_comm", est_exit_comm),
                    ("funding_amount", funding_amount)):
        if not _finite(v):
            return {"ok": False, "usable": None,
                    "reason": f"{ST_INVALID_INPUT}:{name}={v!r}"}
    usable = budget_usdt - entry_comm - est_exit_comm + funding_amount
    if not _finite(usable):
        return {"ok": False, "usable": None,
                "reason": f"{ST_INVALID_INPUT}:usable={usable!r}"}
    if usable <= 0:
        return {"ok": False, "usable": usable,
                "reason": f"{ST_NO_BUDGET}:usable={usable:.6f} — bütçe "
                          "komisyon/funding'e gitti"}
    return {"ok": True, "usable": usable, "reason": ST_OK}


def stop_trigger_price(direction, entry_px, usable, qty, tick) -> dict:
    """Koruma stop tetik fiyatı (ÖZGÜN formülün taşıması).

        dist = usable / qty
        raw  = entry − dist (LONG) / entry + dist (SHORT)
        trigger = round_to_tick(raw, tick, toward_entry=True)

    toward_entry yuvarlaması loss'u KÜÇÜLTÜR (güvenli yön) — riski
    ARTIRAN yuvarlama YOK. tick bilinmiyorsa/0 ise trigger hesaplanamaz
    (ST_TRIGGER_UNCOMPUTABLE — uydurma tick YOK)."""
    if direction not in (1, -1) or isinstance(direction, bool):
        return {"ok": False, "trigger": None,
                "reason": f"{ST_INVALID_INPUT}:direction={direction!r}"}
    for name, v in (("entry_px", entry_px), ("usable", usable), ("qty", qty)):
        if not _finite(v) or v <= 0:
            return {"ok": False, "trigger": None,
                    "reason": f"{ST_INVALID_INPUT}:{name}={v!r}"}
    if tick is None or not _finite(tick) or tick <= 0:
        return {"ok": False, "trigger": None,
                "reason": f"{ST_TRIGGER_UNCOMPUTABLE}:tick={tick!r}"}
    dist = usable / qty
    raw = entry_px - dist if direction > 0 else entry_px + dist
    if not _finite(raw) or raw <= 0:
        return {"ok": False, "trigger": None,
                "reason": f"{ST_TRIGGER_UNCOMPUTABLE}:raw={raw!r}"}
    trigger = round_to_tick(raw, tick, toward_entry=True,
                            is_long=direction > 0)
    if trigger is None or not _finite(trigger) or trigger <= 0:
        return {"ok": False, "trigger": None,
                "reason": f"{ST_TRIGGER_UNCOMPUTABLE}:trigger={trigger!r}"}
    return {"ok": True, "trigger": trigger, "raw": raw,
            "dist": dist, "reason": ST_OK}


def stop_applicable(direction, entry_px, trigger, mark_px) -> dict:
    """Stop, güncel mark'ın DOĞRU tarafında mı? (değilse borsa -2021 reddi)

    LONG: trigger < mark olmalı; SHORT: trigger > mark. mark bilinmiyorsa
    (None/NaN) kanıt YOK → ST_NOT_APPLICABLE (fail-closed)."""
    if direction not in (1, -1) or isinstance(direction, bool):
        return {"ok": False, "reason": f"{ST_INVALID_INPUT}:direction="
                                       f"{direction!r}"}
    for name, v in (("entry_px", entry_px), ("trigger", trigger)):
        if not _finite(v) or v <= 0:
            return {"ok": False,
                    "reason": f"{ST_INVALID_INPUT}:{name}={v!r}"}
    if mark_px is None or not _finite(mark_px) or mark_px <= 0:
        return {"ok": False, "reason": ST_NOT_APPLICABLE +
                ":mark yok/ geçersiz — kanıt YOK"}
    if direction > 0 and trigger >= mark_px:
        return {"ok": False, "reason": f"{ST_WRONG_SIDE_OF_MARK}:LONG "
                                       f"trigger {trigger} >= mark {mark_px}"}
    if direction < 0 and trigger <= mark_px:
        return {"ok": False, "reason": f"{ST_WRONG_SIDE_OF_MARK}:SHORT "
                                       f"trigger {trigger} <= mark {mark_px}"}
    return {"ok": True, "reason": ST_OK}


def stop_loss_estimate(direction, qty, entry_px, trigger_px, entry_comm,
                       est_exit_comm, funding_amount) -> dict:
    """§3 GERÇEK STOP RİSKİ — borsaya gönderilecek tetik fiyatından
    hesaplanan teorik zarar (toplam net kayıp tahmini):

        fiyat riski = qty × |trigger − entry|          (tetik seviyesine kadar)
        toplam      = fiyat riski + entry_comm + est_exit_comm − funding

    Bu, sizing'ın `effective_risk_usdt`'siyle AYNI semantiktedir (stop +
    komisyon + funding dahil TOPLAM kayıp) — ikisi karşılaştırılabilir
    (sözleşme bütünlüğü). exit_comm TAHMİNİDİR (taker oranı, giriş
    fiyatı üzerinden); gerçek fill kayması (slippage) ayrıca AŞAR —
    `slippage_note` alanı bu sınırı etiketler (sayısal slippage ICAT
    EDİLMEZ). funding işareti: pozitif = alınmış.

    Dönüş: {ok, loss_usdt, price_risk_usdt, costs_usdt, slippage_note,
    reason}."""
    if direction not in (1, -1) or isinstance(direction, bool):
        return {"ok": False, "loss_usdt": None,
                "reason": f"{ST_INVALID_INPUT}:direction={direction!r}"}
    for name, v in (("qty", qty), ("entry_px", entry_px),
                    ("trigger_px", trigger_px)):
        if not _finite(v) or v <= 0:
            return {"ok": False, "loss_usdt": None,
                    "reason": f"{ST_INVALID_INPUT}:{name}={v!r}"}
    for name, v in (("entry_comm", entry_comm), ("est_exit_comm", est_exit_comm),
                    ("funding_amount", funding_amount)):
        if not _finite(v):
            return {"ok": False, "loss_usdt": None,
                    "reason": f"{ST_INVALID_INPUT}:{name}={v!r}"}
    price_risk = qty * abs(trigger_px - entry_px)
    costs = entry_comm + est_exit_comm - funding_amount
    loss = price_risk + costs
    if not _finite(loss):
        return {"ok": False, "loss_usdt": None,
                "reason": f"{ST_INVALID_INPUT}:loss={loss!r}"}
    return {"ok": True, "loss_usdt": loss, "price_risk_usdt": price_risk,
            "costs_usdt": costs, "reason": ST_OK,
            "slippage_note": "exit_comm tahminidir (giris fiyati uzerinden "
                             "taker); gercek stop-fill kaymasi (slippage) bu "
                             "tahmini ASABILIR — ust sinar degil"}


def tick_grid_equal(price_a, price_b, tick) -> dict:
    """P1 2026-12-17 — iki fiyatın AYNI tick grid NOKTASI olduğunu Decimal
    ile KESİN doğrula (float 1e-12 birebir karşılaştırmanın yerine).

    Eşitlik tanımı: her iki fiyat da AYNI tick katına (grid indeksine)
    düşüyor. Bu keyfî bir tolerans DEĞİLDİR — tick, borsanın kendi fiyat
    kuantumuudur; iki fiyat ancak aynı grid noktasındaysa aynı korumayı
    temsil eder. Örnek (ASTERUSDT, tickSize 0.0001): 0.46 → grid 4600,
    0.4602 → grid 4602 → FARKLI (eşit DEĞİL); 0.46 ↔ 0.4600 → eşit.

    Dönüş: {ok, equal, grid_index_a, grid_index_b, reason}. ok=False →
    karşılaştırma KANITLANAMADI (girdi NaN/tip hatası, tick yok/≤0) —
    çağıran fail-closed davranır (eşit sayılamaz)."""
    def _dec(v):
        # float'lar str() ile girdiğinden Decimal gösterimi TEMİZDİR
        # (0.4602 → "0.4602"); string borsa değerleri doğrudan ayrıştırılır.
        return Decimal(str(v))

    try:
        da, db, dt = _dec(price_a), _dec(price_b), _dec(tick)
    except (InvalidOperation, TypeError, ValueError):
        return {"ok": False, "equal": False, "grid_index_a": None,
                "grid_index_b": None,
                "reason": f"ST_INVALID_INPUT:price/tik Decimal'a "
                          f"çevrilemedi: {price_a!r}/{price_b!r}/{tick!r}"}
    nonfinite = [v for v in (price_a, price_b)
                 if isinstance(v, (int, float)) and not isinstance(v, bool)
                 and not math.isfinite(float(v))]
    if nonfinite or dt.is_nan() or dt <= 0:
        return {"ok": False, "equal": False, "grid_index_a": None,
                "grid_index_b": None,
                "reason": f"ST_INVALID_INPUT:tick={tick!r} geçersiz "
                          "(≤0 / NaN) veya fiyat sonlu değil"}
    ia = (da / dt).to_integral_value(rounding=ROUND_FLOOR)
    ib = (db / dt).to_integral_value(rounding=ROUND_FLOOR)
    return {"ok": True, "equal": ia == ib, "grid_index_a": format(ia, "f"),
            "grid_index_b": format(ib, "f"), "reason": ST_OK}


def contract_tolerance_usdt(qty, tick) -> Optional[float]:
    """Sözleşme karşılaştırma toleransı — YUVARLAMA kaynaklı fark üst sınırı.

    toward_entry tick yuvarlaması en fazla 1 tick kaydırır → USDT etkisi
    en fazla tick × qty. Bu KANITLI deterministik sınırdır (eşik icat
    EDİLMEZ); None → tolerans hesaplanamıyor (çağıran fail-closed davranır)."""
    if not _finite(qty) or qty <= 0 or tick is None or not _finite(tick) \
            or tick <= 0:
        return None
    return tick * qty + 1e-9


def position_stop_budget(pos) -> float:
    """Pozisyonun koruma bütçesi — dinamik mod sözleşmesi (canary_live).

    pos['stop_risk_usdt'] GEÇERLİ (sonlu, (0, MAX_POSITION_NET_LOSS]) ise
    onu döndürür; yoksa/geçersizse MAX_POSITION_NET_LOSS (FIXED mod —
    özgün davranış). Dinamik risk hard limiti ASLA AŞAMAZ (mevcut operatör
    sözleşmesi korunur)."""
    sr = (pos or {}).get("stop_risk_usdt")
    if _finite(sr) and 0 < float(sr) <= MAX_POSITION_NET_LOSS:
        return float(sr)
    return float(MAX_POSITION_NET_LOSS)
