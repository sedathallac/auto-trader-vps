"""§8.6/§8.8 — portföy farkındalığı, rejim etiketleri, drift, uygunluk."""
import math
import random

import pytest

from canary_intelligence import drift as dr
from canary_intelligence import portfolio as pf
from canary_intelligence import regime as rg
from canary_intelligence.eligibility import (
    GATES,
    check_data_quality,
    check_symbol_gates,
    cost_resilience,
)

BAR = 4 * 3600 * 1000


# ---- uygunluk kapıları (§7.3) -------------------------------------------------

def _ok_sym(**kw):
    base = dict(symbol="AAAUSDT", quote_volume_24h=2e7, spread_pct=0.05,
                closed_bars=500, contract_type="PERPETUAL",
                quote_asset="USDT", status="TRADING")
    base.update(kw)
    return check_symbol_gates(**base)


def test_gates_pass():
    r = _ok_sym()
    assert r["eligible"] is True and r["rejections"] == []


def test_gates_each_rejection():
    assert "INELIGIBLE_LIQUIDITY" in _ok_sym(quote_volume_24h=4e6)["rejections"]
    assert "SPREAD_TOO_WIDE" in _ok_sym(spread_pct=0.11)["rejections"]
    assert "INSUFFICIENT_HISTORY" in _ok_sym(closed_bars=409)["rejections"]
    assert "UNIVERSE_UNKNOWN" in _ok_sym(contract_type="DELIVERING")["rejections"]


def test_gates_none_fail_closed():
    """Ölçülemeyen kapı = GEÇMİŞ SAYILMAZ (fail-closed)."""
    r = _ok_sym(quote_volume_24h=None, spread_pct=None, closed_bars=None,
                contract_type=None)
    assert r["eligible"] is False
    assert any(x.startswith("INSUFFICIENT_GATES") for x in r["rejections"])
    assert set(r["insufficient_gates"]) == {"liquidity", "spread",
                                            "history", "contract"}


def test_gates_thresholds_are_protocol_values():
    assert GATES["liquidity_quote_volume_24h_min"] == 5_000_000.0
    assert GATES["spread_pct_max"] == 0.10
    assert GATES["min_history_bars"] == 410


def _bars(n, now_close):
    """n kapanmış bar, izgaraya hizalı, son bar now_close anında kapanır."""
    return [((now_close - (n - i) * BAR), 100.0 + i, 1e6)
            for i in range(n)]


def test_data_quality_ok():
    now = 1781812800000
    r = check_data_quality(_bars(50, now), bar_ms=BAR, now_ms=now)
    assert r["ok"] is True and r["problems"] == []
    assert r["high_low_check"].startswith("NOT_APPLICABLE")


def test_data_quality_gap_duplicate_stale():
    now = 1781812800000
    bars = _bars(50, now)
    bars.append((bars[-1][0] + 2 * BAR, 101.0, 1e6))   # 1 bar delik
    bars[10] = (bars[9][0], 110.0, 1e6)                # duplicate ts
    r = check_data_quality(bars, bar_ms=BAR, now_ms=now)
    assert any("DATA_GAP" in p for p in r["problems"])
    assert any("duplicate" in p for p in r["problems"])
    # bayatlık: son kapanıştan 3 bar sonraysa
    r2 = check_data_quality(_bars(50, now), bar_ms=BAR,
                            now_ms=now + 3 * BAR)
    assert "DATA_STALE" in r2["problems"]
    # hizasız ts
    r3 = check_data_quality([(123, 1.0, 1e6)], bar_ms=BAR, now_ms=now)
    assert any("hizali degil" in p for p in r3["problems"])


def test_data_quality_invalid_close():
    now = 1781812800000
    bars = _bars(10, now)
    bars[3] = (bars[3][0], -5.0, 1e6)
    r = check_data_quality(bars, bar_ms=BAR, now_ms=now)
    assert any("gecersiz close" in p for p in r["problems"])


def test_cost_resilience_gate():
    ok = cost_resilience(0.30, 0.24)
    assert ok["pass"] is True
    bad = cost_resilience(0.20, 0.24)
    assert bad["pass"] is False and bad["code"] == "LCB_BELOW_COST"
    ins = cost_resilience(None, 0.24)
    assert ins["pass"] is False and "INSUFFICIENT" in ins["reason"]


# ---- portföy (§7.7) -------------------------------------------------------------

def test_btc_beta_known_answer():
    btc = [math.sin(i / 5.0) * 0.01 for i in range(60)]
    alt = [2.0 * b for b in btc]
    assert pf.btc_beta(alt, btc) == pytest.approx(2.0, abs=1e-9)
    assert pf.btc_beta([0.0] * 10, btc) is None      # n<20


def test_correlation_check_thresholds():
    rng = random.Random(1)
    btc = [rng.gauss(0, 0.01) for _ in range(200)]
    same = [0.9 * b + rng.gauss(0, 0.004) for b in btc]
    indep = [rng.gauss(0, 0.01) for _ in range(200)]
    r_hi = pf.correlation_check(same, btc)
    r_lo = pf.correlation_check(indep, btc)
    assert r_hi["correlated"] is True and r_hi["correlation"] > 0.6
    assert r_lo["correlated"] is False and r_lo["correlation"] < 0.3
    assert pf.correlation_check(indep[:10], btc[:10])["status"].startswith(
        "INSUFFICIENT")


def test_correlation_tail_cooccurrence():
    """Eş-zamanlı çöküş: kuyruk birlikte-oluşum oranı 1'in üstünde."""
    rng = random.Random(2)
    a = [rng.gauss(0, 0.01) for _ in range(300)]
    b = [x + rng.gauss(0, 0.001) for x in a]    # neredeyse aynı
    r = pf.correlation_check(a, b)
    assert r["tail_cooccurrence_excess"] > 1.0


def test_drawdown_contribution_known_answer():
    rows = [{"symbol": "A", "pnl": 5.0}, {"symbol": "B", "pnl": -3.0},
            {"symbol": "A", "pnl": -1.0}]
    r = pf.drawdown_contribution(rows)
    # eşitlik: 5 (tepe, dd değil) → 2 (dd) → 1 (dd); toplam düşüş 4
    # katkı payları: B -3/4 = -0.75, A -1/4 = -0.25
    assert r["status"] == "OK"
    assert r["drawdown_bars"] == 2
    assert r["contributions"]["B"] == pytest.approx(-0.75)
    assert r["contributions"]["A"] == pytest.approx(-0.25)


def test_capacity_check_semantics():
    opens = [{"symbol": "X", "notional": 60.0},
             {"symbol": "Y", "notional": 30.0}]
    assert pf.capacity_check(opens, new_notional=10.0)["reasons"] == \
        ["CAPACITY_FULL"]                       # 2 açık → kapasite dolu
    r = pf.capacity_check([{"symbol": "X", "notional": 60.0}],
                          new_notional=50.0)
    assert "POSITION_NOTIONAL_CAP" not in r["reasons"]
    assert "TOTAL_NOTIONAL_CAP" in r["reasons"]  # 60+50 > 100
    r2 = pf.capacity_check([{"symbol": "X", "notional": 10.0}],
                           new_notional=50.0, same_symbol="X")
    assert "SAME_SYMBOL_OPEN" in r2["reasons"]
    assert pf.capacity_check([], new_notional=50.0)["ok"] is True


# ---- rejim (§7.8) ----------------------------------------------------------------

def test_regime_labels_known_answers():
    bull = [100.0 * (1.005 ** i) for i in range(31)]     # ~%16 trend
    r = rg.classify_regime(bull)
    assert "STRONG_BULL" in r["labels"]
    bear = [100.0 * (0.995 ** i) for i in range(31)]
    assert "STRONG_BEAR" in rg.classify_regime(bear)["labels"]
    flat = [100.0] * 31
    assert "SIDEWAYS" in rg.classify_regime(flat)["labels"]
    assert "LOW_VOL" in rg.classify_regime(flat)["labels"]


def test_regime_shock_label():
    closes = [100.0] * 30 + [90.0]                   # son bar -%10
    r = rg.classify_regime(closes)
    assert "MARKET_SHOCK" in r["labels"]


def test_regime_insufficient_history():
    r = rg.classify_regime([100.0, 101.0])
    assert r["labels"] == [] and "btc_history" in r["insufficient"]


def test_regime_never_eliminates():
    """Kanıtsız rejim filtresi KAPALI — etiket yalnız bilgi."""
    assert rg.regime_supported_filter_enabled() is False


# ---- drift (§7.10) ----------------------------------------------------------------

def test_psi_stable_and_shifted():
    rng = random.Random(3)
    base = [rng.gauss(0, 1) for _ in range(500)]
    same = [rng.gauss(0, 1) for _ in range(500)]
    shifted = [rng.gauss(1.5, 1) for _ in range(500)]
    assert dr.psi(base, same) is not None and dr.psi(base, same) < 0.10
    assert dr.psi(base, shifted) > 0.25
    assert dr.psi(base[:5], same[:5]) is None       # n<10 → INSUFFICIENT


def test_ks_2sample_same_and_different():
    rng = random.Random(4)
    a = [rng.gauss(0, 1) for _ in range(300)]
    b = [rng.gauss(0, 1) for _ in range(300)]
    c = [rng.gauss(2, 1) for _ in range(300)]
    assert dr.ks_2sample(a, b)["p"] > 0.05
    r = dr.ks_2sample(a, c)
    assert r["p"] < 0.01 and r["d"] > 0.5


def test_check_drift_alerts():
    ok = dr.check_drift(psi_value=0.10, ks_p=0.50, artifact_age_days=10,
                        data_staleness_bars=1)
    assert ok["drift"] is False
    bad = dr.check_drift(psi_value=0.40, ks_p=0.001, artifact_age_days=400,
                         data_staleness_bars=5)
    assert bad["drift"] is True and len(bad["alerts"]) == 4


def test_calibration_drift_ratio():
    r = dr.calibration_drift([0.5] * 20, [0.25] * 20)
    assert r["status"] == "OK"
    assert r["mean_error"] == -0.25
    assert r["calibration_ratio"] == 0.5
    assert "INSUFFICIENT" in dr.calibration_drift([1.0], [1.0])["status"]
