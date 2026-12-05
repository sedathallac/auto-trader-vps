"""drift.py — dağılım kayması (drift) izleme.

GÖREV 12 §7.10: feature dağılımı PSI/KS, kalibrasyon kayması, artefakt
yaşı, veri gecikmesi. Sınırlar protokolde (§decision_loop.drift_limits):
PSI ≤ 0.25, KS p ≥ 0.01, artefakt yaşı ≤ 365 gün, gecikme ≤ 2 bar.
Aşım → DRIFT_ALERT + NO_TRADE (fail-closed).

KS testi: saf-Python iki örneklem Kolmogorov-Smirnov (asimptotik p).
"""
from __future__ import annotations

import math
from collections.abc import Sequence

from .stats_core import mean

DRIFT_LIMITS = {"psi_max": 0.25, "ks_p_min": 0.01,
                "artifact_max_age_days": 365, "data_max_staleness_bars": 2}


def psi(expected: Sequence[float], actual: Sequence[float],
        *, bins: int = 10) -> float | None:
    """Population Stability Index — eşit frekanslı `bins` dilimle.

    Referans (expected) dağılımdan dilim sınırları türetilir; her iki
    dağılımın dilim oranları karşılaştırılır. Sınırlarda gözlem yoksa
    None (INSUFFICIENT).
    """
    if len(expected) < 10 or len(actual) < 10:
        return None
    srt = sorted(expected)
    edges = []
    for k in range(1, bins):
        pos = k * len(srt) / bins
        lo = int(math.floor(pos))
        frac = pos - lo
        lo = min(lo, len(srt) - 1)
        hi = min(lo + 1, len(srt) - 1)
        edges.append(srt[lo] * (1 - frac) + srt[hi] * frac)
    edges = sorted(set(edges))
    if not edges:
        return None

    def _proportions(xs):
        counts = [0] * (len(edges) + 1)
        for x in xs:
            placed = False
            for i, e in enumerate(edges):
                if x <= e:
                    counts[i] += 1
                    placed = True
                    break
            if not placed:
                counts[len(edges)] += 1
        return [max(c / len(xs), 1e-6) for c in counts]

    pe = _proportions(expected)
    pa = _proportions(actual)
    return sum((pa[i] - pe[i]) * math.log(pa[i] / pe[i])
               for i in range(len(pe)))


def ks_2sample(xs: Sequence[float], ys: Sequence[float]) -> dict:
    """İki örneklem KS istatistiği + asimptotik p-değeri."""
    n1, n2 = len(xs), len(ys)
    if n1 < 5 or n2 < 5:
        return {"d": None, "p": None, "reason": "INSUFFICIENT — n<5"}
    xs_s, ys_s = sorted(xs), sorted(ys)
    all_vals = sorted(set(xs_s) | set(ys_s))
    i = j = 0
    d_max = 0.0
    for v in all_vals:
        while i < n1 and xs_s[i] <= v:
            i += 1
        while j < n2 and ys_s[j] <= v:
            j += 1
        d_max = max(d_max, abs(i / n1 - j / n2))
    ne = n1 * n2 / (n1 + n2)
    lam = (math.sqrt(ne) + 0.12 + 0.11 / math.sqrt(ne)) * d_max
    p = 2.0 * sum((-1) ** (k - 1) * math.exp(-2.0 * k * k * lam * lam)
                  for k in range(1, 101))
    return {"d": round(d_max, 6), "p": round(max(0.0, min(1.0, p)), 6)}


def calibration_drift(predicted: Sequence[float],
                      realized: Sequence[float]) -> dict:
    """Tahmin–gerçekleşen kalibrasyon kayması.

    Dönüş: {mean_error, calibration_ratio, n} — ratio = mean(realized)/
    mean(predicted) (predicted ortalaması 0'a yakınsa None).
    """
    n = min(len(predicted), len(realized))
    if n < 10:
        return {"status": "INSUFFICIENT — n<10"}
    mp = mean(predicted[:n])
    mr = mean(realized[:n])
    return {"status": "OK", "n": n,
            "mean_error": round(mr - mp, 8),
            "calibration_ratio": round(mr / mp, 4) if abs(mp) > 1e-12 else None}


def check_drift(*, psi_value: float | None, ks_p: float | None,
                artifact_age_days: float | None,
                data_staleness_bars: float | None) -> dict:
    """Tüm drift sınırları → {drift: bool, alerts: [..]}."""
    alerts = []
    if psi_value is not None and psi_value > DRIFT_LIMITS["psi_max"]:
        alerts.append(f"DRIFT_ALERT: PSI {psi_value:.3f} > "
                      f"{DRIFT_LIMITS['psi_max']}")
    if ks_p is not None and ks_p < DRIFT_LIMITS["ks_p_min"]:
        alerts.append(f"DRIFT_ALERT: KS p {ks_p:.4f} < "
                      f"{DRIFT_LIMITS['ks_p_min']}")
    if artifact_age_days is not None and artifact_age_days > \
            DRIFT_LIMITS["artifact_max_age_days"]:
        alerts.append("ARTIFACT_STALE: yAS > 365 gun")
    if data_staleness_bars is not None and data_staleness_bars > \
            DRIFT_LIMITS["data_max_staleness_bars"]:
        alerts.append("DATA_STALE: gecikme > 2 bar")
    return {"drift": bool(alerts), "alerts": alerts,
            "limits": DRIFT_LIMITS}
