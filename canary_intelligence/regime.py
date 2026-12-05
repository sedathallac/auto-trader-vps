"""regime.py — nedensel rejim etiketleri (YALNIZ SHADOW).

GÖREV 12 §7.8: BTC/ETH referanslı, ölçülebilir ve NEDENSEL filtreleme.
Gelecek bilgisi kullanan smoothing/Viterbi YASAK — t anındaki etiket
yalnız t'e kadar KAPANMIŞ barlarla hesaplanır (pürüzsüzleştirme yok).

Etiketler (protokol §regime_policy): STRONG_BULL, STRONG_BEAR,
SIDEWAYS, HIGH_VOL, LOW_VOL, RISK_ON, RISK_OFF, MARKET_SHOCK,
BTC_LED_ALT_MOVE, CORRELATION_SPIKE, LIQUIDITY_STRESS.

KANITLANMAMIŞ REJİM HİÇBİR ADAYI ELEMEZ — bu modül YALNIZ etiket
üretir; eleme kararı decision_loop'ta REGIME_UNSUPPORTED koduyla VE
yalnız ileri OOS doğrulaması varsa olur (bu görevde YOKTUR).
Veri yoksa INSUFFICIENT döner.
"""
from __future__ import annotations

from collections.abc import Sequence

from .stats_core import mean, sd


def classify_regime(btc_closes: Sequence[float],
                    alt_closes: dict[str, Sequence[float]] | None = None,
                    *, lookback: int = 30, vol_hi_pct: float = 0.04,
                    vol_lo_pct: float = 0.008, shock_bar_pct: float = -0.08,
                    trend_strong_pct: float = 0.10
                    ) -> dict:
    """t anındaki rejim — yalnız son `lookback` KAPANMIŞ barla.

    btc_closes: t-lookback..t-1'e kadar kapanışlar (t dahil DEĞİL —
    karar t barının kapanışından SONRA verilir; çağıran kapanmış
    barları verir: son öğe karar barının kendisi OLABİLİR çünkü karar
    anında o bar kapanmıştır).
    Dönüş: {labels: [...], features: {...}, confidence: float,
    insufficient: [..]}.

    Kural tablosu (protokolde sabit; sonuçlara bakılmadan):
      trend = son kapanış / lookback önceki kapanış - 1
      vol   = bar getirilerinin sd'si (per bar)
      shock = son bar getirisi
      labels: |trend| >= trend_strong_pct → STRONG_BULL/STRONG_BEAR
              yoksa SIDEWAYS; vol >= vol_hi_pct → HIGH_VOL;
              vol <= vol_lo_pct → LOW_VOL; shock <= shock_bar_pct →
              MARKET_SHOCK; BTC-led alt: alt ortalama |korelasyon değil
              beta| ile tespit (veri varsa)
    """
    labels = []
    insufficient = []
    if len(btc_closes) < lookback + 1:
        return {"labels": [], "features": {},
                "insufficient": ["btc_history"], "confidence": 0.0}
    window = list(btc_closes[-(lookback + 1):])
    trend = window[-1] / window[0] - 1.0
    rets = [(window[i] / window[i - 1] - 1.0)
            for i in range(1, len(window))]
    vol = sd(rets) if len(rets) > 2 else None
    shock = rets[-1] if rets else None
    if trend >= trend_strong_pct:
        labels.append("STRONG_BULL")
    elif trend <= -trend_strong_pct:
        labels.append("STRONG_BEAR")
    else:
        labels.append("SIDEWAYS")
    if vol is None:
        insufficient.append("vol")
    else:
        if vol >= vol_hi_pct:
            labels.append("HIGH_VOL")
            labels.append("RISK_OFF")
        elif vol <= vol_lo_pct:
            labels.append("LOW_VOL")
            labels.append("RISK_ON")
    if shock is not None and shock <= shock_bar_pct:
        labels.append("MARKET_SHOCK")
    # BTC-led altcoin hareketi: BTC trend güçlüyse ve alt verisi varsa
    features = {"trend_pct": round(trend * 100, 4),
                "vol_per_bar_pct": round(vol * 100, 4) if vol else None,
                "last_bar_ret_pct": round(shock * 100, 4) if shock else None,
                "lookback_bars": lookback}
    if alt_closes:
        alt_trends = []
        for sym, closes in alt_closes.items():
            if len(closes) >= lookback + 1:
                w = list(closes[-(lookback + 1):])
                alt_trends.append(w[-1] / w[0] - 1.0)
            else:
                insufficient.append(f"alt_history:{sym}")
        if alt_trends and abs(trend) >= trend_strong_pct:
            alt_mean = mean(alt_trends)
            if (trend > 0 and alt_mean >= trend) or \
                    (trend < 0 and alt_mean <= trend):
                labels.append("BTC_LED_ALT_MOVE")
        # korelasyon sıçraması: alt getirileri ile BTC getirilerinin
        # son pencere korelasyonu — ortalaması 0.8 üstü ise
        if len(alt_closes) >= 3:
            from .stats_core import pearson
            rhos = []
            for sym, closes in alt_closes.items():
                if len(closes) >= lookback + 1 and len(btc_closes) >= lookback + 1:
                    w = list(closes[-(lookback + 1):])
                    ar = [(w[i] / w[i - 1] - 1.0) for i in range(1, len(w))]
                    rhos.append(pearson(ar, rets))
            if rhos and mean(rhos) >= 0.8:
                labels.append("CORRELATION_SPIKE")
    else:
        insufficient.append("alt_data")
    # güven: kaç özellik ölçülebildi
    n_feat = 3 + (1 if alt_closes else 0)
    conf = round(1.0 - len(set(insufficient)) / max(n_feat, 1), 3)
    return {"labels": labels, "features": features,
            "insufficient": sorted(set(insufficient)),
            "confidence": conf,
            "note": "kanitlanmamis rejim aday ELEMEZ (§7.8)"}


def regime_supported_filter_enabled() -> bool:
    """İleri OOS doğrulaması var mı? Bu görevde: HAYIR."""
    return False
