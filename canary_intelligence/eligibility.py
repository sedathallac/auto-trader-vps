"""eligibility.py — sert uygunluk kapıları (binary PASS/FAIL).

GÖREV 12 §7.3: likidite, spread, veri kalitesi, kontrat durumu, tarihsel
veri yeterliliği, maliyet dayanıklılığı. Eşikler protokolde sabit
(§eligibility_gates); sonuçlara bakılarak değiştirilmez.

Ölçülemeyen kriter → SKORLAMA YOK, INSUFFICIENT. Keyfi ağırlıklı
bileşik puan ÜRETİLMEZ. Sıralama yalnız OOS tahmin gücü kanıtlanmış
ölçütlerle; kanıt yoksa varsayılan sıralama artefakt LCB'sidir
(decision_loop uygular).
"""
from __future__ import annotations

from collections.abc import Sequence

# protokol §eligibility_gates eşikleri (değiştirilemez)
GATES = {
    "liquidity_quote_volume_24h_min": 5_000_000.0,   # USDT
    "spread_pct_max": 0.10,                            # %
    "min_history_bars": 410,                           # bar
    "contract_filter": ("PERPETUAL", "USDT", "TRADING"),
}

REJECTION_CODES = {
    "INELIGIBLE_LIQUIDITY": "24h quote volume < 5.000.000 USDT",
    "SPREAD_TOO_WIDE": "spread > %0,10",
    "INSUFFICIENT_HISTORY": "kapanmis bar < 410 (KLINES_LIMIT warm-up)",
    "DATA_STALE": "son bar beklenenden eski (bayatlik TTL asildi)",
    "DATA_GAP": "evren 4h izgarasi delikli",
    "DATA_INCONSISTENT": "gecersiz fiyat/hacim veya duplicate bar",
    "UNIVERSE_UNKNOWN": "PIT evren bilgisi yok (contractType/status)",
    "LIVE_ONLY_FEATURE_UNAVAILABLE": "tarihsel yeniden uretilemeyen "
                                     "ozellik modele girdi OLAMAZ",
}


def check_symbol_gates(*, symbol: str, quote_volume_24h: float | None,
                       spread_pct: float | None, closed_bars: int | None,
                       contract_type: str | None = None,
                       quote_asset: str | None = None,
                       status: str | None = None) -> dict:
    """Tek sembolün sert kapıları → {eligible: bool, rejections: [kod]}.

    None girdi = ölçülemedi → ilgili kapı INSUFFICIENT olarak döner ve
    sembol ELENİR (fail-closed: ölçülemeyen kapı geçmiş SAYILMAZ).
    """
    rejections = []
    insufficient = []
    if quote_volume_24h is None:
        insufficient.append("liquidity")
    elif quote_volume_24h < GATES["liquidity_quote_volume_24h_min"]:
        rejections.append("INELIGIBLE_LIQUIDITY")
    if spread_pct is None:
        insufficient.append("spread")
    elif spread_pct > GATES["spread_pct_max"]:
        rejections.append("SPREAD_TOO_WIDE")
    if closed_bars is None:
        insufficient.append("history")
    elif closed_bars < GATES["min_history_bars"]:
        rejections.append("INSUFFICIENT_HISTORY")
    if contract_type is None or quote_asset is None or status is None:
        insufficient.append("contract")
        rejections.append("UNIVERSE_UNKNOWN")
    else:
        ct, qa, st = GATES["contract_filter"]
        if contract_type != ct or quote_asset != qa or status != st:
            rejections.append("UNIVERSE_UNKNOWN")
    if insufficient:
        rejections.append("INSUFFICIENT_GATES:" + ",".join(insufficient))
    return {"symbol": symbol, "eligible": not rejections,
            "rejections": rejections,
            "insufficient_gates": insufficient}


def check_data_quality(bars: Sequence[tuple[int, float, float]], *,
                       bar_ms: int, now_ms: int,
                       max_stale_bars: int = 2) -> dict:
    """Bar dizisi kalite kontrolleri (§7.2).

    bars: (open_ts, close, quote_volume) — artan zaman sırasında.
    Kontroller: hizalama, delik, duplicate, geçersiz fiyat/hacim,
    sıfır/negatif close, high/low tutarsızlığı (close-only veride
    uygulanamaz — NOT_APPLICABLE), bayatlık.
    """
    problems = []
    if not bars:
        return {"ok": False, "problems": ["DATA_GAP: bar yok"],
                "n_bars": 0}
    seen = set()
    prev_ts = None
    for ts, close, qv in bars:
        if ts in seen:
            problems.append("DATA_INCONSISTENT: duplicate bar")
        seen.add(ts)
        if ts % bar_ms != 0:
            problems.append(f"DATA_INCONSISTENT: ts {ts} izgaraya hizali degil")
        if prev_ts is not None and ts - prev_ts != bar_ms:
            problems.append("DATA_GAP: bar eksik")
        prev_ts = ts
        if not isinstance(close, (int, float)) or not close > 0:
            problems.append("DATA_INCONSISTENT: gecersiz close")
        if close != close:  # NaN
            problems.append("DATA_INCONSISTENT: NaN close")
        if qv is not None and (not isinstance(qv, (int, float))
                               or qv < 0):
            problems.append("DATA_INCONSISTENT: negatif hacim")
    last_ts = bars[-1][0]
    last_close_ms = last_ts + bar_ms - 1
    if now_ms - last_close_ms > max_stale_bars * bar_ms:
        problems.append("DATA_STALE")
    # yinelenen sorunları tekilleştir (sıra korunur)
    uniq = []
    for p in problems:
        if p not in uniq:
            uniq.append(p)
    return {"ok": not uniq, "problems": uniq, "n_bars": len(bars),
            "high_low_check": "NOT_APPLICABLE — close-only veri",
            "last_bar_ts": last_ts}


def cost_resilience(gross_expectancy_pct: float | None,
                    cost_round_trip_upper_pct: float) -> dict:
    """Maliyet dayanıklılığı kapısı: brüt beklenti > maliyet üst sınırı.

    gross None → INSUFFICIENT (fail-closed).
    """
    if gross_expectancy_pct is None:
        return {"pass": False, "reason": "INSUFFICIENT — brut beklenti olculmedi",
                "code": "LCB_BELOW_COST"}
    ok = gross_expectancy_pct > cost_round_trip_upper_pct
    return {"pass": ok,
            "gross_expectancy_pct": gross_expectancy_pct,
            "cost_upper_pct": cost_round_trip_upper_pct,
            "code": None if ok else "LCB_BELOW_COST",
            "reason": None if ok else
                      "brut beklenti maliyet ust sinirinin altinda"}
