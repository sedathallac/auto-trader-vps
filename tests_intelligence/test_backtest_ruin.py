"""§8.4 — backtest/ruin BİLİNEN CEVAPLI testleri.

  - OPEN_AT_END sansürü: net analize GİRMEZ, ayrı sayılır
  - LONG/SHORT ayrımı, maliyet kalemleri, MDD, kazanma oranı
  - ruin: kesin yıkım inşası → ufkuna göre 0/1; <30 işlem INSUFFICIENT
  - maliyet belirsizliği çarpanı net beklentiyi düşürür
  - PSR/cost_sensitivity bilinen cevaplar
"""
import random

import pytest

from canary_intelligence import backtest_stats as bs
from canary_intelligence.ruin import ruin_probability


def _trades(n, net, gross=None, direction=1, **kw):
    return [{"net_return_pct": net, "gross_return_pct":
             gross if gross is not None else net,
             "direction": direction, "holding_bars": 3,
             "exit_reason": "STOP", "symbol": "AAAUSDT", **kw}
            for _ in range(n)]


# ---- trade_metrics -----------------------------------------------------------

def test_open_at_end_censored():
    trades = _trades(10, 0.5)
    trades += [{"net_return_pct": 99.0, "gross_return_pct": 99.0,
                "direction": 1, "holding_bars": 2,
                "exit_reason": "OPEN_AT_END", "symbol": "AAAUSDT"}]
    m = bs.trade_metrics(trades)
    assert m["n_closed"] == 10
    assert m["n_open_at_end"] == 1
    assert m["net_expectancy_pct"] == 0.5      # 99.0 SIZMAZ
    assert m["net_total_pct"] == 5.0


def test_exit_reason_none_also_censored():
    """exit_reason=None (kapanmamış) da net analize GİRMEZ."""
    trades = _trades(5, 1.0)
    trades += [{"net_return_pct": -50.0, "gross_return_pct": -50.0,
                "direction": 1, "holding_bars": 1, "exit_reason": None,
                "symbol": "AAAUSDT"}]
    m = bs.trade_metrics(trades)
    assert m["n_closed"] == 5
    assert m["net_expectancy_pct"] == 1.0


def test_long_short_split_and_win_rate():
    trades = _trades(6, 1.0, direction=1) + _trades(4, -0.5, direction=-1)
    m = bs.trade_metrics(trades)
    assert m["long"]["n"] == 6 and m["long"]["net_expectancy_pct"] == 1.0
    assert m["short"]["n"] == 4 and \
        m["short"]["net_expectancy_pct"] == -0.5
    assert m["win_rate"] == 0.6
    assert m["profit_factor"] == pytest.approx(6.0 / 2.0)


def test_cost_items_reported():
    trades = _trades(4, 0.1, gross=0.3, commission_cost=0.05,
                     slippage_cost=0.06, funding_cost=0.02)
    m = bs.trade_metrics(trades)
    assert m["cost_items_pct"] == {"commission_cost": 0.05,
                                   "slippage_cost": 0.06,
                                   "funding_cost": 0.02}
    assert m["gross_expectancy_pct"] == 0.3
    assert m["net_expectancy_pct"] == 0.1
    assert m["cost_label"] == "CALIBRATED"


def test_max_drawdown_known_answer():
    trades = _trades(1, 5.0) + _trades(1, -3.0) + _trades(1, 1.0) + \
        _trades(1, -2.0)
    m = bs.trade_metrics(trades)
    # eşitlik: 5 (tepe) → 2 → 3 → 1; MDD = 1 - 5 = -4
    assert m["max_drawdown_pct"] == -4.0


def test_ci_present_with_rng():
    m = bs.trade_metrics(_trades(30, 0.2, gross=0.4),
                         rng=random.Random(5), replicates=200)
    assert "net_expectancy_ci95" in m
    ci = m["net_expectancy_ci95"]
    assert ci["lo"] <= 0.2 <= ci["hi"]
    assert ci["lcb_one_sided"] <= 0.2


def test_insufficient_when_no_closed():
    m = bs.trade_metrics([{"net_return_pct": 1.0, "gross_return_pct": 1.0,
                           "direction": 1, "holding_bars": 1,
                           "exit_reason": "OPEN_AT_END",
                           "symbol": "A"}])
    assert m["n_closed"] == 0
    assert "INSUFFICIENT" in m["status"]


# ---- portfolio_series_metrics / psr / cost_sensitivity ------------------------

def test_portfolio_series_metrics_known_answer():
    pnl = [1.0, -0.5, 1.0, -0.5] * 10
    m = bs.portfolio_series_metrics(pnl)
    assert m["mean_bar_pnl"] == 0.25
    assert m["total_pnl"] == 10.0
    # alt dönem yarıları eşit → kararlı (KEŞİFSEL etiketli)
    assert m["subperiod_halves_mean"] == [0.25, 0.25]
    assert "KESIFSEL" in m["subperiod_note"]


def test_psr_known_answer():
    # SR=0 → PSR = 0.5
    assert bs.psr(0.0, 100) == 0.5
    # pozitif SR, büyük n → yüksek; negatif → düşük
    assert bs.psr(0.1, 1000) > 0.9
    assert bs.psr(-0.1, 1000) < 0.1
    # negatif çarpıklık: payda büyür → PSR düşer
    assert bs.psr(0.1, 1000, skew=-1.0, kurtosis=3.0) < \
        bs.psr(0.1, 1000)


def test_cost_sensitivity_known_answer():
    r = bs.cost_sensitivity(0.2, 0.08)
    assert r["x1.0"]["round_trip_cost_pct"] == 0.16
    assert r["x1.0"]["net_pct"] == 0.04
    assert r["x2.0"]["net_pct"] == -0.12
    assert r["break_even_cost_side_pct"] == 0.1
    assert "ASSUMED" in r["label"]


# ---- ruin ----------------------------------------------------------------------

def test_ruins_certain_construction():
    """Her işlem tam -1 USDT → 10. işlemde kesin yıkım (kümülatif -10)."""
    trades = _trades(40, -1.0, notional=100.0)   # -1% × 100 = -1 USDT
    r = ruin_probability(trades, rng=random.Random(1), paths=300,
                         horizons=(5, 10, 25))
    assert r["ruin_prob_5_trades"] == 0.0        # 5 işlemde -5 > -10
    assert r["ruin_prob_10_trades"] == 1.0       # tam sınırda yıkım
    assert r["ruin_prob_25_trades"] == 1.0
    assert r["status"] == "OK"


def test_ruin_zero_when_profitable():
    trades = _trades(40, 0.5, notional=100.0)    # +0.5 USDT/işlem
    r = ruin_probability(trades, rng=random.Random(2), paths=300)
    assert r["ruin_prob_10_trades"] == 0.0
    assert r["ruin_prob_100_trades"] == 0.0


def test_ruin_insufficient_below_30():
    r = ruin_probability(_trades(29, -1.0), rng=random.Random(3))
    assert "INSUFFICIENT" in r["status"]
    assert "ruin_prob_10_trades" not in r       # sayısal olasılık YAZILMAZ


def test_ruin_cost_uncertainty_lowers_pnl():
    """Maliyet çarpanı >1 → net daha negatif → yıkım olasılığı ARTAR."""
    base = [{"net_return_pct": -0.05, "gross_return_pct": 0.11,
             "direction": 1, "notional": 100.0, "holding_bars": 2,
             "exit_reason": "STOP", "symbol": "A",
             "commission_cost": 0.05, "slippage_cost": 0.06,
             "funding_cost": 0.05} for _ in range(40)]
    r1 = ruin_probability(base, rng=random.Random(4), paths=300,
                          horizons=(10,))
    r2 = ruin_probability(base, rng=random.Random(4), paths=300,
                          horizons=(10,), cost_uncertainty_mult=2.0)
    # çarpılmış: gross 0.11 - 2×0.16 = -0.21%/işlem → -0.21 USDT
    assert r2["base_mean_pnl_usd"] < r1["base_mean_pnl_usd"]
    assert r2["cost_label"].startswith("ASSUMED")


def test_ruin_open_at_end_excluded():
    trades = _trades(35, -1.0, notional=100.0)
    trades += [{"net_return_pct": -500.0, "gross_return_pct": -500.0,
                "direction": 1, "notional": 100.0, "holding_bars": 1,
                "exit_reason": "OPEN_AT_END", "symbol": "A"}]
    r = ruin_probability(trades, rng=random.Random(5), paths=200,
                         horizons=(10,))
    # sansürlü kayıt girmeseydi ilk işlemde -500 → anında yıkım olurdu
    assert r["ruin_prob_10_trades"] == 1.0
    assert r["n_trades"] == 35
