"""portfolio.py — portföy farkındalığı kontrolleri.

GÖREV 12 §7.7: BTC beta, eşzamanlı getiri korelasyonu, volatilite
örtüşmesi, kuyruk korelasyonu, drawdown katkısı. Kapasite 2 DEĞİŞMEZ
(canary_risk.MAX_OPEN_POSITIONS). Yüksek çakışan ikinci aday →
CORRELATED_WITH_SELECTED.
"""
from __future__ import annotations

import math
from collections.abc import Sequence

from .stats_core import mean, pearson, quantile, sd

# protokol eşikleri (sonuçlara bakılmadan sabitlendi)
CORRELATION_MAX = 0.60          # eşzamanlı getiri korelasyonu eşiği
BETA_ABS_MAX = 1.50             # BTC beta büyüklük eşiği
TAIL_CORR_Q = 0.10              # kuyruk penceresi (en kötü %10)


def btc_beta(returns: Sequence[float], btc_returns: Sequence[float],
             *, window: int | None = None) -> float | None:
    """Nedensel rolling beta — pencere verilirse son `window` gözlemle,
    verilmezse tam seriyle (çağıran karar anına kadar kapanmış barları
    verir; gelecek YOK)."""
    n = min(len(returns), len(btc_returns))
    if n < 20:
        return None
    if window is not None:
        n = min(n, window)
    r = list(returns[-n:])
    b = list(btc_returns[-n:])
    mb, mr = mean(b), mean(r)
    sxx = math.fsum((x - mb) ** 2 for x in b)
    if sxx <= 1e-300:
        return None
    sxy = math.fsum((x - mb) * (y - mr) for x, y in zip(b, r))
    return sxy / sxx


def correlation_check(cand_returns: Sequence[float],
                      held_returns: Sequence[float]) -> dict:
    """Eşzamanlı getiri korelasyonu + kuyruk korelasyonu + vol oranı."""
    n = min(len(cand_returns), len(held_returns))
    if n < 20:
        return {"status": "INSUFFICIENT — n<20", "correlated": None}
    rho = pearson(list(cand_returns[-n:]), list(held_returns[-n:]))
    # kuyruk korelasyonu: her iki seride en kötü %10'luk dilim göstergeleri
    thr_c = quantile(list(cand_returns[-n:]), TAIL_CORR_Q)
    thr_h = quantile(list(held_returns[-n:]), TAIL_CORR_Q)
    tc = [1 if x <= thr_c else 0 for x in cand_returns[-n:]]
    th = [1 if x <= thr_h else 0 for x in held_returns[-n:]]
    both = sum(1 for a, b in zip(tc, th) if a and b)
    exp_rate = (sum(tc) / n) * (sum(th) / n)
    tail_excess = (both / n) / exp_rate if exp_rate > 0 else None
    vol_ratio = (sd(cand_returns[-n:]) / sd(held_returns[-n:])
                 if sd(held_returns[-n:]) > 0 else None)
    return {
        "status": "OK", "correlation": round(rho, 4),
        "correlated": bool(rho >= CORRELATION_MAX),
        "correlation_threshold": CORRELATION_MAX,
        "tail_cooccurrence_excess": round(tail_excess, 4)
        if tail_excess is not None else None,
        "vol_ratio": round(vol_ratio, 4) if vol_ratio else None,
    }


def drawdown_contribution(bar_pnls: Sequence[dict]) -> dict:
    """Pozisyon bazlı drawdown katkısı.

    bar_pnls: {symbol, pnl} karar-bar kayıtları (portföy serisinden).
    Dönüş: sembol başına düşüş dönemlerinde katkı payı.
    """
    if not bar_pnls:
        return {"status": "INSUFFICIENT — veri yok"}
    eq = peak = 0.0
    in_dd = []
    dd_flags = []
    for row in bar_pnls:
        eq += row["pnl"]
        peak = max(peak, eq)
        dd_flags.append(eq < peak)
        in_dd.append(row)
    dd_rows = [r for r, f in zip(bar_pnls, dd_flags) if f]
    if not dd_rows:
        return {"status": "OK", "drawdown_bars": 0, "contributions": {}}
    total_loss = -sum(r["pnl"] for r in dd_rows)
    by_sym = {}
    for r in dd_rows:
        by_sym[r["symbol"]] = by_sym.get(r["symbol"], 0.0) + r["pnl"]
    contrib = {s: round(v / total_loss if total_loss > 0 else 0.0, 4)
               for s, v in sorted(by_sym.items())}
    return {"status": "OK", "drawdown_bars": len(dd_rows),
            "contributions": contrib}


def capacity_check(open_positions: Sequence[dict], *,
                   max_open: int = 2,
                   max_position_notional: float = 100.0,
                   max_total_notional: float = 100.0,
                   new_notional: float = 0.0,
                   same_symbol: str | None = None) -> dict:
    """Kapasite 2 + notional kapıları (üretim RiskManager kurallarıyla
    AYNI semantik — burada yalniz OKUMA/karar-öncesi kontrol; emir
    üretimi YOKTUR).

    open_positions: {symbol, notional} kayıtları.
    """
    reasons = []
    if same_symbol is not None and any(
            p["symbol"] == same_symbol for p in open_positions):
        reasons.append("SAME_SYMBOL_OPEN")
    if len(open_positions) >= max_open:
        reasons.append("CAPACITY_FULL")
    total = sum(p["notional"] for p in open_positions)
    if new_notional > max_position_notional + 1e-9:
        reasons.append("POSITION_NOTIONAL_CAP")
    if total + new_notional > max_total_notional + 1e-9:
        reasons.append("TOTAL_NOTIONAL_CAP")
    return {"ok": not reasons, "reasons": reasons,
            "open_count": len(open_positions), "total_notional": total,
            "max_open": max_open,
            "note": "kapasite 2 DEGISMEZ (canary_risk.MAX_OPEN_POSITIONS)"}
