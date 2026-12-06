"""harness.py — rastgele-giriş koşusu + Monte Carlo toplulaştırma.

Talimat 2026-12-06 §6/§11:
  - SimulationExecution ÜRETİM yolu DEĞİŞMEDEN kullanılır; yalnız aday
    kaynağı (sim.source) RandomCandidateSource ile değiştirilir. Beyin
    zinciri (BrainRunner) ÇALIŞTIRILMAZ — null kolda sinyal değerlendirmesi
    YOKTUR; kapı/çıkış/maliyet/risk zinciri üretim kodudur.
  - Koşum sayısı ve tohum ÖNCEDEN SABİT (tasarım: 5.000; RandomEntryConfig).
  - Monte Carlo kuantilleri ölçülür (§6).
  - Bu modül OTOMATİK SİNYAL/CANLI EMİR ÜRETMEZ; performans keşif koşusu
    yalnız MME/μ_alt dondurulduktan ve operatör başlattıktan sonra
    çalıştırılır (§11) — run_monte_carlo burada SAĞLANIR, çağrılmaz.

BrainDecisionSource kurulumu: SimulationExecution __init__'inde bir
BrainDecisionSource ÖRNEĞİ kurulur ama asla OKUNMAZ (source hemen
değiştirilir; db_path var olmayan dosyaya işaret eder — bağlantı tembel,
açılışta hata vermez).
"""

import json
import os
import shutil

from brain_replay import (SimulationExecution, ReplayResultStore,
                          HistoricalMarketData, KLINES_LIMIT,
                          decision_now_ms, strategy_code_hash,
                          trade_accounting)
from canary_research.random_entry.schedule import (
    RandomCandidateSource, RANDOM_MODEL_VERSION)


class RandomEntryHarness:
    """Tek simülasyon koşusu (bir tohum). ReplayEngine'den FARKLARI:
    BrainRunner yok (beyin DB'si yazılmaz), aday kaynağı rastgele plan."""

    def __init__(self, data: HistoricalMarketData, *, work_dir: str,
                 schedule, params_meta: dict):
        os.makedirs(work_dir, exist_ok=True)
        self.data = data
        self.work_dir = work_dir
        self.store_path = os.path.join(work_dir, "replay_results.db")
        self.sim_ledger_path = os.path.join(work_dir, "replay_sim_ledger.db")
        for p in (self.store_path, self.sim_ledger_path):
            if os.path.exists(p):
                os.remove(p)          # taze koşu — determinizm (ReplayEngine)
        self.store = ReplayResultStore(self.store_path)
        meta = dict(params_meta)
        meta.update({"mode": "random_entry_matched",
                     "model_version": RANDOM_MODEL_VERSION,
                     "symbols": len(data.symbols),
                     "grid_bars": len(data.grid),
                     "limitations": data.limitations,
                     "engine": "SimulationExecution (ÜRETİM, DEĞİŞMEDİ); "
                               "aday kaynağı: RandomCandidateSource"})
        self.run_id = self.store.start_run(meta, strategy_code_hash())
        # geçici, asla okunmayan beyin DB yolu (source hemen değiştirilir)
        self.sim = SimulationExecution(
            data, sim_ledger_path=self.sim_ledger_path,
            brain_db_path=os.path.join(work_dir, "_unused_brain.db"),
            store=self.store, run_id=self.run_id)
        self.sim.source = RandomCandidateSource(schedule)

    def run(self, start_bar_index: int, end_bar_index: int):
        """Karar barları [start, end) — ReplayEngine.run sözleşmesiyle aynı
        (start >= KLINES_LIMIT; warm-up performansa GİRMEZ)."""
        if start_bar_index < KLINES_LIMIT:
            raise ValueError(
                f"start_bar_index ({start_bar_index}) < KLINES_LIMIT "
                f"({KLINES_LIMIT}) — warm-up performansa GİRMEMELİ")
        n_entries = n_blocked = n_exits = 0
        grid = self.data.grid
        for i in range(start_bar_index,
                       min(end_bar_index, len(grid))):
            bar_ts = grid[i]
            now = decision_now_ms(bar_ts)
            events = self.sim.on_bar(bar_ts, now)
            n_entries += len(events["entries"])
            n_blocked += len(events["blocked"])
            n_exits += len(events["exits"])
        return {"entries": n_entries, "blocked": n_blocked,
                "exits": n_exits}

    def finish(self, end_bar_index: int):
        """Run sonu: açık pozisyonlar sansürlü (OPEN_AT_END) — ReplayEngine
        ile aynı sözleşme."""
        idx = min(max(end_bar_index, 0), len(self.data.grid)) - 1
        if idx < 0:
            return               # boş koşu — sansürlenecek bar yok
        bar_ts = self.data.grid[idx]
        self.sim.mark_open_at_end(bar_ts, decision_now_ms(bar_ts))

    def accounting(self):
        return trade_accounting(self.store, self.run_id)

    def close(self):
        self.store.close()


class RandomEntryConfig:
    """Koşum sayısı ve tohum ÖNCEDEN SABİT (§6 — tasarım 5.000).

    base_seed sabittir; sim i tohumu = base_seed + i (kayda geçer).
    Değiştirilmesi yeni bir taslak kimliği gerektirir.
    """

    base_seed = 20261206
    n_simulations = 5000
    quantiles = (0.05, 0.50, 0.95)


def _pctile(sorted_vals, q):
    if not sorted_vals:
        return None
    pos = q * (len(sorted_vals) - 1)
    lo = int(pos)
    hi = min(lo + 1, len(sorted_vals) - 1)
    frac = pos - lo
    return round(sorted_vals[lo] * (1 - frac) + sorted_vals[hi] * frac, 8)


def monte_carlo_summary(per_sim_metrics):
    """Sim başına metrik listesi → kuantil belirsizliği (§6).

    per_sim_metrics: [{"mean_net_per_trade", "total_net", "n_trades", ...}]
    """
    out = {"n_sims": len(per_sim_metrics),
           "quantiles": {}, "mins_maxs": {}}
    for key in ("mean_net_per_trade", "total_net", "n_trades"):
        vals = sorted(m[key] for m in per_sim_metrics if m.get(key)
                      is not None)
        out["quantiles"][key] = {str(q): _pctile(vals, q)
                                 for q in RandomEntryConfig.quantiles}
        out["mins_maxs"][key] = {"min": vals[0] if vals else None,
                                 "max": vals[-1] if vals else None}
    return out


def run_monte_carlo(data, *, pools, attempts, work_root,
                    start_bar_index, end_bar_index,
                    n_simulations=None, base_seed=None,
                    keep_work_dirs=False):
    """N simülasyonluk rastgele-giriş keşif koşusu (§11: MME/μ_alt
    dondurulmadan ÇAĞRILMAMALIDIR — sağlanır, otomatik çağrılmaz).

    Havuzlar sim-bağımsızdır (bir kez kurulur, paylaşılır); her sim kendi
    tohumuyla plan üretir. Dönüş: (monte_carlo_summary, per_sim_metrics).
    """
    import tempfile

    from canary_research.random_entry.schedule import \
        RandomScheduleBuilder

    n = (RandomEntryConfig.n_simulations if n_simulations is None
         else int(n_simulations))
    seed0 = (RandomEntryConfig.base_seed if base_seed is None
             else int(base_seed))
    if keep_work_dirs:
        os.makedirs(work_root, exist_ok=True)
    per_sim = []
    tmp_root = tempfile.mkdtemp(prefix="random_entry_mc_")
    try:
        for i in range(n):
            sched, _stats = RandomScheduleBuilder(
                pools, attempts, seed=seed0 + i).build()
            work_dir = os.path.join(tmp_root, f"sim_{i:05d}")
            h = RandomEntryHarness(data, work_dir=work_dir,
                                   schedule=sched,
                                   params_meta={"sim_index": i,
                                                "seed": seed0 + i,
                                                "n_simulations": n})
            h.run(start_bar_index, end_bar_index)
            h.finish(end_bar_index)
            acc = h.accounting()
            trades = acc["realized_exits"]
            n_tr = sum(v["n"] for v in trades.values())
            tot = acc["realized_total_net_pnl"]
            per_sim.append({
                "sim_index": i, "seed": seed0 + i,
                "n_trades": n_tr, "total_net": round(tot, 8),
                "mean_net_per_trade": (round(tot / n_tr, 8)
                                       if n_tr else None),
                "n_open_at_end": acc["censored_open_at_end"]["n"]})
            h.close()
            if keep_work_dirs:
                shutil.copytree(work_dir,
                                os.path.join(work_root, f"sim_{i:05d}"))
        return monte_carlo_summary(per_sim), per_sim
    finally:
        shutil.rmtree(tmp_root, ignore_errors=True)
