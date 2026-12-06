"""pipeline.py — çevrimdışı araştırma döngüsü orkestrasyonu (ağır).

GÖREV 12 §7.1(A): (1) veri doğrulama (2) point-in-time evren (3) veri
manifesti (4) nedensel feature (5) parity (6) önceden kayıtlı denemeler
(7) replay/backtest (8) nested walk-forward (9) etkin N ve kümelenme
(10) hiyerarşik shrinkage (11) çoklu test (12) maliyet ve ruin (13)
seçim prosedürünün OOS değerlendirmesi (14) sürümlü hash'li artefakt.

Üretim zinciri brain_replay.ReplayEngine ile ÇAĞRILIR (strateji kopyası
YOK). Varyantlar (V1 L90 / V2 L270 / V3 stop 2.5σ) yalnızca ARAŞTIRMA
sandbox'ında çalışma-zamanı sabit geçersiz kılmasıyla uygulanır:
h1_adapter.LOOKBACK ve canary_brain_sizing.DEFAULT_STOP_SIGMA_MULT —
dosya DEĞİŞMEZ; her denemeden ÖNCE ayarlanır ve SONRA geri yüklenir
(try/finally). Bu geçersiz kılma yalnız bu sürecin belleğinde geçerlidir.

Veri yoksa (mevcut durum — klines_long.json silindi): pipeline çalışmaz,
INSUFFICIENT artefaktı üretilir (status_global=INSUFFICIENT_DATA) ve
tüm girdi status'ları INSUFFICIENT olur — UYDURMA YOK.
"""
from __future__ import annotations

import hashlib
import math
import os
import random
import time

from . import artifact as artifact_mod
from . import backtest_stats
from . import multiple_testing as mt
from . import ruin as ruin_mod
from .bootstrap import bootstrap_ci_mean
from .effn import eff_n_autocorr
from .shrinkage import hierarchical_shrinkage
from .stats_core import mean

PROTOCOL_SEED = 20261203
COST_SIDE_PCT = 0.05 + 0.03          # komisyon + slippage (%/yön)
COST_UPPER_MULT = 1.5                # protokol: maliyet üst sınırı


def data_manifest(data: dict) -> dict:
    """Veri manifesti — {symbol: {ts: [close, .., qv]}} girdisinden.

    Dönüş: {n_symbols, n_bars_grid, first_ts, last_ts, sha256,
    limitations} — sha256 kanonik içerik üzerinden.
    """
    h = hashlib.sha256()
    n_bars_total = 0
    first_ts = last_ts = None
    for sym in sorted(data):
        h.update(sym.encode())
        for ts in sorted(data[sym]):
            h.update(f"{ts}:{data[sym][ts]}".encode())
            n_bars_total += 1
            if first_ts is None or ts < first_ts:
                first_ts = ts
            if last_ts is None or ts > last_ts:
                last_ts = ts
    grid = sorted({ts for m in data.values() for ts in m})
    return {"n_symbols": len(data), "n_bars_grid": len(grid),
            "n_bars_total": n_bars_total, "first_ts": first_ts,
            "last_ts": last_ts, "sha256": h.hexdigest()}


class VariantOverride:
    """Çalışma-zamanı varyant sabiti (yalnız araştırma süreci belleği).

    Kural: dosya DEĞİŞMEZ; override try/finally ile geri yüklenir.

    Varyantlar (K1+K2+K3 zarar kök-nedeni düzeltmesi, 2026-12-05):
      V0_PROD_L180  — üretim (K1+K2+K3 dahil her şey AÇIK)
      V1_L90 / V2_L270 / V3_STOPI25 — önceki kayıtlı varyantlar
      V4_INTRABAR_ONLY — yalnız K3 (intrabar SL); K1/K2 kapalı (None)
      V5_FILTERS_ONLY  — yalnız K1+K2; intrabar SL kapalı (close-only)
    """

    def __init__(self, repo_dir: str, variant_id: str):
        self.repo_dir = repo_dir
        self.variant_id = variant_id
        self._saved = None

    def __enter__(self):
        import importlib
        h1 = importlib.import_module("h1_adapter")
        siz = importlib.import_module("canary_brain_sizing")
        br = importlib.import_module("canary_brain")
        rp = importlib.import_module("brain_replay")
        self._saved = (h1.LOOKBACK, siz.DEFAULT_STOP_SIGMA_MULT,
                       h1.STRATEGY_ID,
                       br.MOMENTUM_EXHAUSTION_MAX_MOM_T,
                       br.VOLATILITY_CEILING_MAX_VOL_REG,
                       rp.INTRABAR_SL_ENABLED)
        if self.variant_id == "V0_PROD_L180":
            pass                          # üretim — değişiklik YOK
        elif self.variant_id == "V1_L90":
            h1.LOOKBACK = 90
            h1.STRATEGY_ID = "H1_TSMOM_4H_L90"
        elif self.variant_id == "V2_L270":
            h1.LOOKBACK = 270
            h1.STRATEGY_ID = "H1_TSMOM_4H_L270"
        elif self.variant_id == "V3_STOPI25":
            siz.DEFAULT_STOP_SIGMA_MULT = 2.5
        elif self.variant_id == "V4_INTRABAR_ONLY":
            # yalnız K3: K1/K2 kapalı (eşik None → kapı devre dışı)
            br.MOMENTUM_EXHAUSTION_MAX_MOM_T = None
            br.VOLATILITY_CEILING_MAX_VOL_REG = None
        elif self.variant_id == "V5_FILTERS_ONLY":
            # yalnız K1+K2: intrabar SL kapalı → close-only (eski semantik)
            rp.INTRABAR_SL_ENABLED = False
        else:
            raise ValueError(f"bilinmeyen varyant: {self.variant_id}")
        return self

    def __exit__(self, *exc):
        h1 = __import__("h1_adapter")
        siz = __import__("canary_brain_sizing")
        br = __import__("canary_brain")
        rp = __import__("brain_replay")
        (h1.LOOKBACK, siz.DEFAULT_STOP_SIGMA_MULT, h1.STRATEGY_ID,
         br.MOMENTUM_EXHAUSTION_MAX_MOM_T,
         br.VOLATILITY_CEILING_MAX_VOL_REG,
         rp.INTRABAR_SL_ENABLED) = self._saved
        return False


def _n_trials_eff(protocol: dict, fallback: int) -> int:
    """Çoklu-test aile büyüklüğü — KAYITLI deneme ailesinden (plan §3,
    2026-12-05): protokol amendment'ının n_trials_eff alanı (registry
    T001–T014 = LONG/SHORT ayrı hipotezler; ALT SINIR). Alan yoksa
    koşudaki geçerli hipotez sayısına düşer (eski davranış — hiçbir
    durumda koşudan KÜÇÜK sayı seçilerek kayıp serbestlik gizlenemez)."""
    for amd in (protocol.get("amendments") or []):
        v = amd.get("n_trials_eff")
        if isinstance(v, int) and v > 0:
            return v
    return max(1, fallback)


def run_trial(data, work_dir: str, *, repo_dir: str, variant_id: str,
              start_bar: int, end_bar: int,
              spread_scenario: str = "base",
              mark_data: dict | None = None) -> dict:
    """Tek deneme: ReplayEngine ile üretim zinciri replay'i.

    mark_data (K3): {symbol: {ts: [m_high, m_low, m_open]}} — intrabar SL
    tetikleyicisi (dolgu tahmini kontrat verisinden). None → close vekili.

    Dönüş: {variant_id, trades: [...], accounting, cycle_summaries,
    strategy_hash}. trades: replay_trades tablosundan kapalı işlemler
    (net_return_pct vb. alanlarla).
    """
    import sys
    if repo_dir not in sys.path:
        sys.path.insert(0, repo_dir)
    from brain_replay import HistoricalMarketData, ReplayEngine, trade_accounting
    hmd = HistoricalMarketData(data, spread_scenario=spread_scenario,
                               mark_data=mark_data)
    with VariantOverride(repo_dir, variant_id):
        eng = ReplayEngine(hmd, work_dir=work_dir)
        eng.run(start_bar, end_bar)
        eng.finish(end_bar)
        acc = trade_accounting(eng.store, eng.run_id)
        strategy_hash = eng.run_id and _fetch_strategy_hash(eng.store)
        trades = _fetch_trades(eng.store, eng.run_id)
    return {"variant_id": variant_id, "trades": trades,
            "accounting": acc, "strategy_hash": strategy_hash,
            "spread_scenario": spread_scenario}


def _fetch_strategy_hash(store) -> str | None:
    row = store.db.execute(
        "SELECT code_hash FROM replay_runs ORDER BY run_id"
        " DESC LIMIT 1").fetchone()
    return row[0] if row else None


def _fetch_trades(store, run_id) -> list:
    rows = store.db.execute(
        "SELECT symbol, direction, entry_bar_ts, exit_bar_ts, notional,"
        " gross_pnl_ref, commission_cost, slippage_cost, funding_cost,"
        " net_pnl, exit_reason, hold_bars, mfe_pct, mae_pct,"
        " unrealized_pnl_mark, sl_trigger, mark_contract_gap_pct,"
        " k3_partial FROM replay_trades"
        " WHERE run_id=? ORDER BY entry_bar_ts", (run_id,)).fetchall()
    out = []
    for (sym, direction, entry_bar, exit_bar, notional, gross, comm,
         slip, fund, net, reason, hold_bars, mfe, mae, unreal,
         sl_trigger, gap_pct, k3_partial) in rows:
        if reason in (None, "OPEN_AT_END"):
            continue                      # sansür — net analize GİRMEZ
        notional = float(notional or 100.0)
        out.append({
            "symbol": sym, "direction": int(direction or 0),
            "entry_bar": entry_bar, "exit_bar": exit_bar,
            "notional": notional,
            "gross_return_pct": round(float(gross or 0.0)
                                      / notional * 100.0, 8),
            "net_return_pct": round(float(net or 0.0)
                                    / notional * 100.0, 8),
            "commission_cost": float(comm or 0.0),
            "slippage_cost": float(slip or 0.0),
            "funding_cost": float(fund or 0.0),
            "exit_reason": reason,
            "hold_bars": hold_bars,
            "mfe_pct": mfe, "mae_pct": mae,
            "sl_trigger": sl_trigger,
            "mark_contract_gap_pct": gap_pct,
            "k3_partial": k3_partial,
        })
    return out


def _posterior_sd_map(obs: dict, shrink: dict) -> dict:
    """Coin başına posterior sd haritası — NaN/Inf'siz.

    n<2 coin'de posterior_sd=inf döner; artefakta NaN/Inf YASAK
    (canonical_json fail-closed) — tek işlemli anahtar None yazılır.
    """
    from .shrinkage import posterior_sd as _post_sd
    out = {}
    for k in obs:
        v = _post_sd(obs, shrink, k)
        out[k] = round(v, 8) if math.isfinite(v) else None
    return out


def analyze_trial(trades: list, *, rng: random.Random,
                  replicates: int = 2000) -> dict:
    """Deneme istatistikleri: metrikler + LCB + etkin N + maliyet
    duyarlılığı (protokol karar kuralı)."""
    metrics = backtest_stats.trade_metrics(
        trades, cost_label="CALIBRATED", rng=rng,
        replicates=replicates)
    nets = [t["net_return_pct"] for t in trades]
    gross = [t["gross_return_pct"] for t in trades]
    lcb = None
    lcb_gross = None
    if len(nets) >= 10:
        ci = bootstrap_ci_mean(rng, nets, replicates=replicates,
                               level=0.95)
        lcb = ci["lcb_one_sided"]
        cig = bootstrap_ci_mean(rng, gross, replicates=replicates,
                                level=0.95)
        lcb_gross = cig["lcb_one_sided"]
    cost_upper = 2.0 * COST_SIDE_PCT * COST_UPPER_MULT
    # protokol karar kuralı: net LCB > 0 VE brut LCB > maliyet ust siniri
    if lcb is None:
        status = "INSUFFICIENT"
    elif lcb > 0.0 and (lcb_gross or -1.0) > cost_upper:
        status = "OK"
    else:
        status = "LCB_BELOW_COST"
    return {"metrics": metrics, "lcb_net": lcb, "lcb_gross": lcb_gross,
            "cost_upper_round_trip_pct": cost_upper, "status": status,
            "cost_sensitivity": backtest_stats.cost_sensitivity(
                mean(gross) if gross else 0.0, COST_SIDE_PCT)}


def run_offline_pipeline(data: dict | None, *, repo_dir: str,
                         work_dir: str, protocol: dict,
                         protocol_hash: str,
                         variants=("V0_PROD_L180", "V1_L90", "V2_L270",
                                   "V3_STOPI25"),
                         trial_window=(410, None),
                         mark_data: dict | None = None,
                         demo_label: str = "DEVELOPMENT_SET/EXPLORATORY"
                         ) -> dict:
    """Çevrimdışı döngü — artefakt üretimi.

    data None/boş → INSUFFICIENT_DATA artefaktı (uydurma YOK).
    trial_window: (start_bar, end_bar|None) — replay karar bar aralığı.
    """
    os.makedirs(work_dir, exist_ok=True)
    rng = random.Random(PROTOCOL_SEED)
    generated_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    if not data:
        art = artifact_mod.build_artifact(
            protocol_hash=protocol_hash,
            strategy_hash="N/A",
            data_manifest_hash="NO_DATA",
            universe_version="none",
            entries={},
            cost_label="N/A",
            generated_at_utc=generated_at,
            status_global="INSUFFICIENT_DATA",
            notes={"reason": "klines_long.json silindi — gecerli tarihsel "
                             "veri YOK; analizler INSUFFICIENT",
                   "data_label": demo_label})
        path = os.path.join(work_dir, "artifact_insufficient.json")
        sha = artifact_mod.write_artifact(art, path)
        return {"artifact": art, "artifact_path": path,
                "artifact_sha256": sha, "trials": [],
                "status": "INSUFFICIENT_DATA"}

    manifest = data_manifest(data)
    n_grid = manifest["n_bars_grid"]
    start_bar = int(trial_window[0])
    end_bar = trial_window[1] or n_grid
    results = {}
    trials_meta = []
    for vid in variants:
        trial_dir = os.path.join(work_dir, f"trial_{vid}")
        trial = run_trial(data, trial_dir, repo_dir=repo_dir,
                          variant_id=vid, start_bar=start_bar,
                          end_bar=end_bar, mark_data=mark_data)
        analysis = analyze_trial(trial["trades"], rng=rng)
        results[vid] = {"trial": trial, "analysis": analysis}
        trials_meta.append({
            "variant_id": vid, "n_trades": len(trial["trades"]),
            "lcb_net": analysis["lcb_net"],
            "status": analysis["status"],
            "strategy_hash": trial["strategy_hash"]})

    # ---- deneme ailesi istatistikleri
    series_by_variant = {}
    for vid, res in results.items():
        nets = [t["net_return_pct"] for t in res["trial"]["trades"]]
        series_by_variant[vid] = nets
    # çoklu test: Romano-Wolf (eşit uzunluk gerekmez — min ortak uzunluk
    # kullanılamaz; her varyantın KENDİ serisiyle t-istatistiği)
    valid = [(vid, nets) for vid, nets in series_by_variant.items()
             if len(nets) >= 10]
    rw = None
    if len(valid) >= 2:
        from .stats_core import sd
        tstats = [mean(n) / (sd(n) / len(n) ** 0.5)
                  for _, n in valid]
        rw = mt.romano_wolf(tstats, [n for _, n in valid],
                            rng=random.Random(PROTOCOL_SEED + 1),
                            replicates=1000)
    # PBO/CSCV (deneme × dönem matrisi — dönem getiri ızgarası)
    pbo = None
    if len(valid) >= 2:
        grid_len = min(len(n) for _, n in valid)
        if grid_len >= 16:
            mat = [n[-grid_len:] for _, n in valid]
            pbo = mt.pbo_cscv(mat, n_splits=8)
    # DSR (birincil varyant) — aile büyüklüğü KAYITLI deneme ailesinden
    # (amendment n_trials_eff; plan §3: in-run len(valid) ARTIK kullanılmaz)
    dsr = None
    n_eff_trials = _n_trials_eff(protocol, len(valid))
    if series_by_variant.get("V0_PROD_L180") and \
            len(series_by_variant["V0_PROD_L180"]) >= 10:
        from .stats_core import excess_kurtosis, skewness
        v0 = series_by_variant["V0_PROD_L180"]
        sr = mean(v0) / (sd(v0) or 1e-12)
        dsr = mt.deflated_sharpe(sr, len(v0),
                                 max(1, n_eff_trials),
                                 skew=skewness(v0),
                                 kurtosis=excess_kurtosis(v0))
    # ---- shrinkage (coin ⊂ kova) — kova: sembolün ortalama quote hacmi
    # medyanına göre vol/likidite kovası (veriden; keyfi DEGIL)
    sym_qv = {}
    for sym, bars in data.items():
        qvs = [float(v[2]) for v in bars.values() if len(v) > 2]
        if qvs:
            sym_qv[sym] = mean(qvs)
    med_qv = sorted(sym_qv.values())[len(sym_qv) // 2] if sym_qv else 0.0
    obs = {}
    buckets = {}
    for t in results["V0_PROD_L180"]["trial"]["trades"] if \
            "V0_PROD_L180" in results else []:
        key = f"{t['symbol']}|{t['direction']}"
        obs.setdefault(key, []).append(t["net_return_pct"])
        qv = sym_qv.get(t["symbol"], med_qv)
        buckets[key] = "liq_hi" if qv >= med_qv else "liq_lo"
    shrink = None
    if len(obs) >= 3:
        shrink = hierarchical_shrinkage(obs, buckets)
        shrink["posterior_sd"] = _posterior_sd_map(obs, shrink)

    # ---- ruin (yalnız V0, kapalı işlem >= 30)
    ruin_res = None
    if "V0_PROD_L180" in results and \
            len(results["V0_PROD_L180"]["trial"]["trades"]) >= 30:
        ruin_res = ruin_mod.ruin_probability(
            results["V0_PROD_L180"]["trial"]["trades"],
            rng=random.Random(PROTOCOL_SEED + 2),
            cost_uncertainty_mult=COST_UPPER_MULT)

    # ---- artefakt girdileri ((symbol, direction, variant))
    # K3 mark verisi manifesti (yoksa None — close vekili dürüstçe etiketli)
    if mark_data:
        mm = data_manifest(mark_data)
        mark_note = {"sha256": mm["sha256"], "n_symbols": mm["n_symbols"]}
    else:
        mark_note = None
    entries = {}
    for vid, res in results.items():
        by_key = {}
        for t in res["trial"]["trades"]:
            by_key.setdefault((t["symbol"], t["direction"]), []).append(
                t["net_return_pct"])
        for (sym, direction), nets in by_key.items():
            key = f"{sym}|{direction}|{vid}"
            if shrink is not None and f"{sym}|{direction}" in \
                    shrink["coins"]:
                sh_row = shrink["coins"][f"{sym}|{direction}"]
                shrunk_mean = sh_row["shrunk_mean"]
                post_sd = shrink.get("posterior_sd", {}).get(
                    f"{sym}|{direction}")
            else:
                shrunk_mean = mean(nets) if nets else None
                post_sd = None
            eff = eff_n_autocorr(nets) if len(nets) >= 3 else \
                {"eff_n": float(len(nets))}
            status = res["analysis"]["status"] if vid == "V0_PROD_L180" \
                else "VARIANT_NON_PRIMARY"
            entries[key] = {
                "shrunk_mean": round(shrunk_mean, 8)
                if shrunk_mean is not None else None,
                "posterior_sd": round(post_sd, 8)
                if post_sd is not None else None,
                "lcb": res["analysis"]["lcb_net"] if vid == "V0_PROD_L180"
                else None,
                "lcb_type": "stationary_bootstrap_95_one_sided",
                "bootstrap_ci": (res["analysis"]["metrics"]
                                 .get("net_expectancy_ci95"))
                if vid == "V0_PROD_L180" else None,
                "n_trades": len(nets),
                "eff_n": round(eff["eff_n"], 3),
                "status": status,
            }

    art = artifact_mod.build_artifact(
        protocol_hash=protocol_hash,
        strategy_hash=results.get("V0_PROD_L180", {}).get("trial", {})
        .get("strategy_hash") or "N/A",
        data_manifest_hash=manifest["sha256"],
        universe_version=f"pit_{manifest['n_symbols']}sym_"
                         f"{manifest['n_bars_grid']}bar",
        entries=entries,
        cost_label="CALIBRATED (senaryo maliyetler — MEASURED degil)",
        generated_at_utc=generated_at,
        status_global=("OK" if any(
            r["analysis"]["status"] == "OK"
            for r in results.values()) else "LCB_BELOW_COST"),
        notes={"trials": trials_meta, "romano_wolf": rw and {
            "reject": rw["reject"]},
            "pbo": pbo, "dsr": dsr, "ruin": ruin_res,
            "n_trials_eff": n_eff_trials,
            "shrinkage_adopted": (shrink or {}).get("adopted"),
            "data_label": demo_label,
            "mark_data": mark_note,
            "purge_embargo_bars": protocol["walk_forward"]["purge_bars"],
            "warmup_bars": protocol["walk_forward"]["warmup_bars"]})
    path = os.path.join(work_dir, "artifact.json")
    sha = artifact_mod.write_artifact(art, path)
    return {"artifact": art, "artifact_path": path,
            "artifact_sha256": sha, "trials": trials_meta,
            "manifest": manifest, "romano_wolf": rw, "pbo": pbo,
            "dsr": dsr, "ruin": ruin_res, "shrinkage": shrink,
            "status": art["status_global"]}
