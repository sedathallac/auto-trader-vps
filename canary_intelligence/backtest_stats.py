"""backtest_stats.py — işlem/portföy metrikleri (maliyet etiketli).

GÖREV 12 §7.6(g): her metrik güven aralığı, etkin N ve MALİYET
ETİKETİYLE (MEASURED/CALIBRATED/ASSUMED) raporlanır. Brüt→net tek
yönlü; maliyet iki kez düşülmez. OPEN_AT_END ayrı sayılır (net PnL
üretilmez). Sharpe/Sortino düşük N'de yalnız PSR/DSR bağlamında.
"""
from __future__ import annotations

import math
from collections.abc import Sequence

from .bootstrap import bootstrap_ci_mean
from .effn import eff_n_autocorr
from .stats_core import mean, sd


def trade_metrics(trades: Sequence[dict], *, cost_label: str = "CALIBRATED",
                  rng=None, replicates: int = 1000) -> dict:
    """İşlem kayıtlarından metrik seti.

    trades: her biri {net_return_pct, gross_return_pct, direction,
    holding_bars, exit_reason, symbol} içeren dict listesi.
    OPEN_AT_END kayıtları (exit_reason) NET ANALİZE GİRMEZ — ayrı sayılır.

    Dönüş: metrik sözlüğü + CI (rng verilirse) + etkin N.
    """
    closed = [t for t in trades if t.get("exit_reason") not in
              (None, "OPEN_AT_END")]
    open_end = [t for t in trades if t.get("exit_reason") == "OPEN_AT_END"]
    if not closed:
        return {"n_closed": 0, "n_open_at_end": len(open_end),
                "status": "INSUFFICIENT — kapanmis islem yok",
                "cost_label": cost_label}
    nets = [float(t["net_return_pct"]) for t in closed]
    gross = [float(t.get("gross_return_pct", 0.0)) for t in closed]
    longs = [float(t["net_return_pct"]) for t in closed
             if t.get("direction", 0) > 0]
    shorts = [float(t["net_return_pct"]) for t in closed
              if t.get("direction", 0) < 0]
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x <= 0]
    eff = eff_n_autocorr(nets)
    out = {
        "n_closed": len(closed),
        "n_open_at_end": len(open_end),
        "cost_label": cost_label,
        "net_expectancy_pct": round(mean(nets), 6),
        "gross_expectancy_pct": round(mean(gross), 6),
        "win_rate": round(len(wins) / len(nets), 6),
        "profit_factor": round(
            (sum(wins) / -sum(losses)) if losses and sum(losses) < 0 else
            (float("inf") if wins else 0.0), 6),
        "avg_win_pct": round(mean(wins), 6) if wins else None,
        "avg_loss_pct": round(mean(losses), 6) if losses else None,
        "net_total_pct": round(sum(nets), 6),
        "eff_n": round(eff["eff_n"], 3),
        "eff_n_method": eff["method"],
        "long": {"n": len(longs), "net_expectancy_pct":
                 round(mean(longs), 6) if longs else None},
        "short": {"n": len(shorts), "net_expectancy_pct":
                  round(mean(shorts), 6) if shorts else None},
        "holding_bars_mean": round(mean([float(t.get("holding_bars", 0))
                                         for t in closed]), 3),
        "cost_items_pct": _cost_items(closed),
    }
    if rng is not None and len(nets) >= 10:
        ci = bootstrap_ci_mean(rng, nets, replicates=replicates,
                               level=0.95)
        out["net_expectancy_ci95"] = {"lo": round(ci["lo"], 6),
                                      "hi": round(ci["hi"], 6),
                                      "lcb_one_sided": round(
                                          ci["lcb_one_sided"], 6),
                                      "block": ci["block"],
                                      "replicates": ci["replicates"]}
    # maksimum düşüş (kümülatif net getiri üzerinden)
    eq, peak, mdd = 0.0, 0.0, 0.0
    for x in nets:
        eq += x
        peak = max(peak, eq)
        mdd = min(mdd, eq - peak)
    out["max_drawdown_pct"] = round(mdd, 6)
    return out


def _cost_items(closed: Sequence[dict]) -> dict:
    keys = ("commission_cost", "slippage_cost", "funding_cost")
    out = {}
    for k in keys:
        vals = [float(t.get(k, 0.0)) for t in closed]
        out[k] = round(mean(vals), 6) if vals else 0.0
    return out


def portfolio_series_metrics(bar_pnl: Sequence[float], *,
                             periods_per_year: int = 6 * 365,
                             cost_label: str = "CALIBRATED") -> dict:
    """Karar-bar-portföy serisi (tek zaman serisi) metrikleri.

    bar_pnl: her karar barında portföy net PnL (USDT veya % — çağıran
    belirtir; burada birim-agnostik). HAC çapraz kontrol dahil.
    """
    n = len(bar_pnl)
    if n == 0:
        return {"status": "INSUFFICIENT — bos seri", "cost_label": cost_label}
    m = mean(bar_pnl)
    out = {"n_bars": n, "mean_bar_pnl": round(m, 8),
           "total_pnl": round(sum(bar_pnl), 8),
           "cost_label": cost_label}
    if n >= 2:
        s = sd(bar_pnl)
        out["sd_bar_pnl"] = round(s, 8)
        if s > 0:
            out["sharpe_annualized"] = round(
                m / s * math.sqrt(periods_per_year), 6)
            # HAC (Newey-West) uzun-run varyans ile çapraz kontrol
            from .stats_core import hac_variance
            hv = hac_variance(bar_pnl)
            out["sharpe_annualized_hac"] = round(
                m / math.sqrt(hv) * math.sqrt(periods_per_year)
                if hv > 0 else None, 6)
        # düşüş
        eq = peak = mdd = 0.0
        for x in bar_pnl:
            eq += x
            peak = max(peak, eq)
            mdd = min(mdd, eq - peak)
        out["max_drawdown"] = round(mdd, 8)
    # alt dönem kararlılığı (yarıya bölme — keşifsel etiketli)
    if n >= 20:
        h = n // 2
        out["subperiod_halves_mean"] = [round(mean(bar_pnl[:h]), 8),
                                        round(mean(bar_pnl[h:]), 8)]
        out["subperiod_note"] = "KESIFSEL — konfirmatuvar degil"
    return out


def psr(sharpe_period: float, n_obs: int, *, skew: float = 0.0,
        kurtosis: float = 0.0, benchmark_sr: float = 0.0) -> float:
    """Probabilistic Sharpe Ratio (Bailey & López de Prado 2012).

    PSR = Φ( (SR - SR*) * sqrt(n-1) / sqrt(1 - skew*SR + (k/4)SR²) ).
    Dönüş: olasılık [0,1].
    """
    from .stats_core import normal_cdf
    denom = math.sqrt(max(1.0 - skew * sharpe_period
                          + (kurtosis / 4.0) * sharpe_period ** 2, 1e-12))
    z = (sharpe_period - benchmark_sr) * math.sqrt(max(n_obs - 1, 1)) / denom
    return normal_cdf(z)


def cost_sensitivity(gross_expectancy: float, cost_side_pct: float,
                     *, multipliers=(1.0, 1.5, 2.0)) -> dict:
    """Maliyet duyarlılığı + break-even (§7.5).

    gross_expectancy: %/işlem (brüt). cost_side_pct: yön başına senaryo
    maliyeti (%) — çarpılanlar ASSUMED etiketi taşır.
    """
    out = {}
    for mlt in multipliers:
        round_trip = 2.0 * cost_side_pct * mlt
        out[f"x{mlt}"] = {"round_trip_cost_pct": round(round_trip, 6),
                          "net_pct": round(gross_expectancy - round_trip, 6)}
    out["break_even_cost_side_pct"] = round(gross_expectancy / 2.0, 6)
    out["label"] = "ASSUMED carpanlar — MEASURED degil"
    return out
