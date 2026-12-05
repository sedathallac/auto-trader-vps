"""outcome_resolver.py — gölge sonuç çözümleyici (brain_shadow YENİDEN
KULLANIM — EXTEND; ikinci kopya YAZILMAZ).

GÖREV 12 §7.10: her SHADOW_CANDIDATE ve seçilmeyen yakın adaylar
(counterfactual) için 4h/24h/7g/30g ufuklarında SONRADAN yalnız
kapanmış barlarla sonuç: net getiri, MFE, MAE, OPEN_AT_END,
tahmin–gerçekleşen farkı, kalibrasyon; seçilen/seçilmeyen aynı anda
karşılaştırma; ufuk örtüşme bağımlılığı etiketi. Gerçek pozisyon/emir
kayıtlarından AYRI şema.

Yeniden kullanım matrisi kararı: REUSE — brain_shadow.OutcomeMeasurer,
ShadowDB, shadow_metrics, SHADOW_HORIZONS, audit_recompute doğrudan
kullanılır; bu modül yalnız seçilen/seçilmeyen karşılaştırması ve
kalibrasyon kayması için ince bir katman ekler (NEW boşluk).
"""
from __future__ import annotations

from collections.abc import Callable

from .drift import calibration_drift
from .stats_core import mean


class ShadowOutcomeResolver:
    """SHADOW adaylarının ileri sonuçlarını ölçer ve karşılaştırır.

    price_at(symbol, bar_open_ts) → close | None — çağıran sağlar
    (replay bağlamında HistoricalMarketData.close_asof veri-sonu; canlı
    bağlamda kapalı bar klines'i; bu görevde fixture).
    """

    def __init__(self, shadow_db, *, price_at: Callable,
                 last_bar_ts_fn: Callable | None = None,
                 measurer=None):
        """shadow_db: brain_shadow.ShadowDB örneği (REUSE).
        last_bar_ts_fn: () → en son KAPANMIŞ bar açılış ts (OutcomeMeasurer
        sözleşmesi; verilmezse resolve_pending çağrısındaki now_bar_ts
        kullanılır).
        measurer: brain_shadow.OutcomeMeasurer (verilmezse burada
        üretilir — aynı sınıf, kopya YOK)."""
        self.db = shadow_db
        self.price_at = price_at
        if measurer is None:
            from brain_shadow import OutcomeMeasurer
            measurer = OutcomeMeasurer(
                shadow_db, price_at=price_at,
                last_bar_ts_fn=last_bar_ts_fn or (lambda: 0))
        self.measurer = measurer

    def resolve_pending(self, *, now_bar_ts: int) -> dict:
        """PENDING ufukları ölç — yalnız ufuk barı KAPANMIŞSA
        (now_bar_ts: en son kapanmış bar açılışı)."""
        self.measurer.last_bar_ts_fn = lambda: now_bar_ts
        return self.measurer.update()

    def selected_vs_unselected(self, horizon: str = "4h") -> dict:
        """Seçilen (selected=1) ve seçilmeyen (selected=0) sinyallerin
        aynı-ufuk net getirileri — counterfactual karşılaştırma.

        Ufuk örtüşme bağımlılığı: aynı sembolden ardışık sinyallerin
        ufukları örtüşür → bağımsız DEĞİL (etiket taşınır; etkin N
        analizi pipeline'da).
        """
        rows = self.db.db.execute(
            "SELECT s.selected, o.net_return_pct, o.status FROM"
            " shadow_signals s JOIN shadow_outcomes o USING(shadow_id)"
            " WHERE o.horizon=? AND o.status='REALIZED'"
            " AND s.selected IS NOT NULL", (horizon,)).fetchall()
        sel = [r[1] for r in rows if r[0] == 1]
        unsel = [r[1] for r in rows if r[0] == 0]
        out = {"horizon": horizon,
               "selected": {"n": len(sel),
                            "mean_net_pct": round(mean(sel), 6)
                            if sel else None},
               "unselected": {"n": len(unsel),
                              "mean_net_pct": round(mean(unsel), 6)
                              if unsel else None},
               "horizon_overlap_dependency": True,
               "note": "ufuk ortusmesi — bagimli gozlemler; etkin N "
                       "ayri hesaplanir"}
        if sel and unsel:
            out["selected_minus_unselected_pct"] = round(
                mean(sel) - mean(unsel), 6)
        return out

    def calibration(self, horizon: str = "4h") -> dict:
        """Tahmin (expected_return) – gerçekleşen (net_return_pct) farkı."""
        rows = self.db.db.execute(
            "SELECT s.expected_return, o.net_return_pct FROM"
            " shadow_signals s JOIN shadow_outcomes o USING(shadow_id)"
            " WHERE o.horizon=? AND o.status='REALIZED'"
            " AND s.expected_return IS NOT NULL", (horizon,)).fetchall()
        pred = [float(r[0]) for r in rows]
        real = [float(r[1]) for r in rows]
        out = calibration_drift(pred, real)
        out["horizon"] = horizon
        return out

    def open_at_end_report(self) -> dict:
        """Ufku veri sonuna kadar kapanmamış sinyaller (sansür)."""
        rows = self.db.db.execute(
            "SELECT COUNT(*), horizon FROM shadow_outcomes WHERE"
            " status='PENDING' GROUP BY horizon").fetchall()
        return {"pending_by_horizon": {h: n for n, h in rows},
                "note": "PENDING = ufuk bari henuz kapanmadi — "
                        "gerceklesmis sayilmaz (OPEN_AT_END semantigi)"}
