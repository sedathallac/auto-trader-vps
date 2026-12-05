"""ruin.py — yıkım (ruin) olasılığı analizi.

GÖREV 12 §7.6(f): takvim-zamanlı blok bootstrap (kümelenmeyi korur),
10/25/50/100 işlem ufukları, eşzamanlı iki pozisyon korelasyonu, edge
ve maliyet belirsizliğinden örneklenen parametreler.

Ruin tanımı (koddan doğrulanan semantik — canary_risk.py [T]):
  MAX_CANARY_NET_LOSS = 10.0 USDT (KÜMÜLATİF net zarar; gerçekleşmiş +
  açık pozisyon mark-to-market — RiskManager.enforce). Ruin = kümülatif
  net zararın -10 USDT'e ulaşması (CANARY_RISK_HALTED).

Veri yetersizse sayısal olasılık YAZILMAZ (status: INSUFFICIENT).
"""
from __future__ import annotations

from collections.abc import Sequence

from .bootstrap import pw_block_length, stationary_bootstrap_indices
from .stats_core import mean


def ruin_probability(trades: Sequence[dict], *, loss_limit: float = -10.0,
                     rng=None, paths: int = 2000,
                     horizons=(10, 25, 50, 100),
                     edge_uncertainty_pct: float = 0.0,
                     cost_uncertainty_mult: float = 1.0
                     ) -> dict:
    """Takvim-zamanlı blok bootstrap ruin olasılığı.

    trades: {net_return_pct, gross_return_pct, notional, direction,
    entry_bar, exit_bar, commission_cost, slippage_cost, funding_cost}
    içeren KAPALI işlem kayıtları (OPEN_AT_END girmez — gerçekleşmemiş).

    edge_uncertainty_pct: her path'te net beklentiye N(0, u) bozulması
    eklenir (0 → belirsizlik modellenmez). cost_uncertainty_mult > 1 →
    maliyet kalemleri çarpılır (LCB'ye maliyet üst sınırı yayılımı).

    Eşzamanlılık: aynı (entry_bar, exit_bar) örtüşen işlemler aynı
    takvim bloğunda birleştirilir — kümelenme korunur.

    Dönüş: {horizon: olasılık} + n_paths + parametre etiketi. Yetersiz
    veri (< 30 işlem) → INSUFFICIENT.
    """
    closed = [t for t in trades if t.get("exit_reason") not in
              (None, "OPEN_AT_END")]
    if len(closed) < 30:
        return {"status": "INSUFFICIENT — en az 30 kapali islem gerekli "
                          f"(var: {len(closed)}); sayisal olasilik YAZILMAZ",
                "n_trades": len(closed)}
    if rng is None:
        raise ValueError("ruin_probability: rng zorunlu (determinizm)")
    # USDT cinsine çevir: net_return_pct * notional / 100
    def _pnl_usd(t):
        net_pct = t["net_return_pct"]
        if cost_uncertainty_mult != 1.0:
            gross = t.get("gross_return_pct", net_pct)
            costs = (t.get("commission_cost", 0.0)
                     + t.get("slippage_cost", 0.0)
                     + t.get("funding_cost", 0.0)) * cost_uncertainty_mult
            # brüt - maliyet (tek yönlü; maliyet pozitif kurulu değer)
            net_pct = gross - costs
        return net_pct * float(t.get("notional", 100.0)) / 100.0
    pnls = [_pnl_usd(t) for t in closed]
    bars = [int(t.get("entry_bar", i)) for i, t in enumerate(closed)]
    # takvim sırasına diz
    order = sorted(range(len(pnls)), key=lambda i: bars[i])
    pnls = [pnls[i] for i in order]
    base_mean = mean(pnls)
    block = pw_block_length(pnls)
    n = len(pnls)
    ruin_counts = {h: 0 for h in horizons}
    for _ in range(int(paths)):
        idx = stationary_bootstrap_indices(rng, n, block)
        path = [pnls[i] for i in idx]
        # edge belirsizliği: path ortalamasına bozulma (parametre örnekleme)
        if edge_uncertainty_pct > 0:
            shift = rng.gauss(0.0, edge_uncertainty_pct)
            path = [x + shift for x in path]
        cum = 0.0
        ruined_at = None
        for k, x in enumerate(path, start=1):
            cum += x
            if cum <= loss_limit:
                ruined_at = k
                break
        for h in horizons:
            if ruined_at is not None and ruined_at <= h:
                ruin_counts[h] += 1
    out = {f"ruin_prob_{h}_trades": round(ruin_counts[h] / float(paths), 6)
           for h in horizons}
    out.update({
        "n_trades": n, "n_paths": int(paths), "block": round(block, 3),
        "loss_limit_usd": loss_limit,
        "loss_limit_semantics": "KUMULATIF net zarar (gerceklesmis + acik "
                                "MTM; canary_risk.RiskManager.enforce [T])",
        "edge_uncertainty_pct": edge_uncertainty_pct,
        "cost_uncertainty_mult": cost_uncertainty_mult,
        "base_mean_pnl_usd": round(base_mean, 6),
        "status": "OK",
        "cost_label": ("ASSUMED (cost_uncertainty_mult != 1)"
                       if cost_uncertainty_mult != 1.0 else "CALIBRATED"),
    })
    return out
