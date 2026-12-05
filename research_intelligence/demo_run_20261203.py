"""demo_run_20261203.py — GÖREV 12 FAZ 5 DEMO KOŞUSU (SENTETİK/DEMO_ONLY).

Amaç: iki döngünün uçtan uca çalıştığını KANITLA — ekonomik iddia YOK.
  (A) çevrimdışı araştırma döngüsü: veri YOK → INSUFFICIENT_DATA (fail-
      closed) VE sentetik fixture → sürümlü hash'li artefakt
  (B) çevrimiçi SHADOW karar döngüsü: artefaktı tüketir; üretim-gerçekli
      kapılar (STRATEGY_NO_GO+ENTRY_PAUSE) → NO_TRADE; varsayımsal açık
      kapılar → artefakt LCB'sine göre karar; idempotent tekrar.

TÜM VERİLER SENTETİK/DEMO_ONLY — piyasa iddiası DEĞİL, getirilik
iddiası DEĞİL. Emir/entry intent ÜRETİLMEZ. Kararlar yalnız
{NO_TRADE, SHADOW_CANDIDATE}.

Kaynak kuralları: nice/ionice dışarıdan; tek iş parçacığı;
sys.dont_write_bytecode; ProductionSandbox (ağ YOK, canlı yollar YOK,
yazma yalnız demo kökü + /tmp/canary-task12). Çıktılar DEMO_DIR'e.
"""
from __future__ import annotations

import hashlib
import json
import os
import random
import resource
import sys
import time

sys.dont_write_bytecode = True

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEMO_DIR = "/tmp/canary-task12/demo_final"
BAR = 4 * 3600 * 1000
BASE_TS = 1_700_000_000_000 // BAR * BAR
N_SYMBOLS = 10
N_BARS = 600
SEED = 20261203          # demo tohumu (test tohumundan farklı)

sys.path.insert(0, REPO)

from canary_intelligence.decision_log import verify_chain
from canary_intelligence.decision_loop import ShadowDecisionLoop
from canary_intelligence.pipeline import run_offline_pipeline
from canary_intelligence.production_adapter import ProductionSandbox


def _log(msg):
    print(msg, flush=True)


def _synthetic_fixture():
    """{sym: {ts: [close, base_vol, quote_vol]}} — tohumlu random walk.

    SENTETİK/DEMO_ONLY: yapısal akışı göstermek içindir; piyasa
    benzerliği iddia edilmez. Drift blokları trend davranışı üretir
    (işlem oluşumu için); getiri büyüklükleri iddia DEĞİL.
    """
    rng = random.Random(SEED)
    data = {}
    for k in range(N_SYMBOLS):
        sym = f"DEMOK{k:02d}USDT"
        px = 100.0
        data[sym] = {}
        for i in range(N_BARS):
            drift = 0.0004 if (i // 60) % 2 == 0 else -0.0004
            px = max(px * (1.0 + drift + rng.gauss(0, 0.01)), 1.0)
            data[sym][BASE_TS + i * BAR] = [round(px, 8), 5e3,
                                            2e6 + k * 1e5]
    return data


def _make_snapshot(data):
    """Karar döngüsü pazar anlık görüntüsü — sentetik fixture'ten."""
    def snapshot(now_ms):
        last_ts = (now_ms // BAR - 1) * BAR
        out = {}
        for sym, bars in data.items():
            closed = [ts for ts in sorted(bars) if ts <= last_ts]
            if not closed:
                continue
            recent = closed[-61:]
            closes = [bars[ts][0] for ts in recent]
            rets = [closes[i] / closes[i - 1] - 1.0
                    for i in range(1, len(closes))]
            out[sym] = {
                "closed_bars": len(closed),
                "quote_volume_24h": sum(bars[ts][2] for ts in closed[-6:]),
                "spread_pct": 0.05,
                "contract_type": "PERPETUAL",
                "quote_asset": "USDT",
                "status": "TRADING",
                "returns": rets,
                "last_bar_ts": closed[-1],
                "bars": [(ts, bars[ts][0], bars[ts][2])
                         for ts in closed[-50:]],
            }
        return out
    return snapshot


def main():
    t0 = time.perf_counter()
    os.makedirs(DEMO_DIR, exist_ok=True)
    sandbox = ProductionSandbox(
        repo_dir=REPO,
        allowed_write_dirs=[DEMO_DIR, "/tmp/canary-task12"],
        allow_sockets=False)
    sandbox.connect()
    _log("=== GÖREV 12 DEMO — SENTETİK/DEMO_ONLY ===")
    _log(f"host={os.uname().nodename} python={sys.version.split()[0]} "
         f"tek iş parçacığı, ağ YOK (sandbox aktif)")

    # ---- protokol (dondurulmuş) + hash
    proto_path = os.path.join(REPO, "research_intelligence",
                              "research_protocol_20261203.json")
    with open(proto_path, "rb") as f:
        raw = f.read()
    protocol = json.loads(raw.decode("utf-8"))
    protocol_hash = hashlib.sha256(raw).hexdigest()
    _log(f"protokol: {os.path.basename(proto_path)} "
         f"sha256={protocol_hash[:16]}...")

    # ---- (A0) VERİ YOK yolu — fail-closed kanıtı
    _log("\n--- (A0) çevrimdışı döngü, VERİ YOK (fail-closed) ---")
    r0 = run_offline_pipeline(
        None, repo_dir=REPO, work_dir=os.path.join(DEMO_DIR, "offline_nodata"),
        protocol=protocol, protocol_hash=protocol_hash,
        demo_label="SENTETİK/DEMO_ONLY — veri yok yolu demonstrasyonu")
    _log(f"sonuç: status={r0['status']} "
         f"(uydurma YOK — INSUFFICIENT artefakt)")
    _log(f"artefakt: {r0['artifact_path']} "
         f"sha256={r0['artifact_sha256'][:16]}...")

    # ---- (A1) sentetik fixture — tam çevrimdışı döngü
    _log("\n--- (A1) çevrimdışı döngü, SENTETİK fixture "
         f"({N_SYMBOLS} sembol × {N_BARS} bar) ---")
    data = _synthetic_fixture()
    t_off = time.perf_counter()
    r1 = run_offline_pipeline(
        data, repo_dir=REPO, work_dir=os.path.join(DEMO_DIR, "offline_synth"),
        protocol=protocol, protocol_hash=protocol_hash,
        demo_label="SENTETİK/DEMO_ONLY — piyasa iddiası DEĞİL")
    offline_s = time.perf_counter() - t_off
    _log(f"sonuç: status_global={r1['status']} süre={offline_s:.1f} s")
    _log(f"manifest: sembol={r1['manifest']['n_symbols']} "
         f"bar_ızgara={r1['manifest']['n_bars_grid']} "
         f"sha256={r1['manifest']['sha256'][:16]}...")
    for tm in r1["trials"]:
        _log(f"  deneme {tm['variant_id']}: n_trades={tm['n_trades']} "
             f"lcb_net={tm['lcb_net']} status={tm['status']}")
    if r1.get("pbo"):
        _log(f"  PBO/CSCV: pbo={r1['pbo'].get('pbo')}")
    if r1.get("dsr") is not None:
        _log(f"  DSR: {r1['dsr']}")
    if r1.get("ruin"):
        _log(f"  ruin: {r1['ruin'].get('base_mean_pnl')}"
             f"/{r1['ruin'].get('prob_ruin_base')}")
    _log(f"artefakt: {r1['artifact_path']} "
         f"sha256={r1['artifact_sha256'][:16]}...")

    # ---- (B) çevrimiçi SHADOW karar döngüsü
    _log("\n--- (B) SHADOW karar döngüsü (artefaktı TÜKETİR) ---")
    snapshot = _make_snapshot(data)
    # karar anı: son sentetik barın kapanışından 60 sn sonra
    now_ms = BASE_TS + N_BARS * BAR + 60_000
    ctrl_prod = {"strategy_no_go": True, "entry_pause": True,
                 "direction_locks": {"LONG": False, "SHORT": False}}
    ctrl_open = {"strategy_no_go": False, "entry_pause": False,
                 "direction_locks": {"LONG": False, "SHORT": False}}
    ctrl_state = {"prod": lambda: ctrl_prod, "open": lambda: ctrl_open}

    loop = ShadowDecisionLoop(
        repo_dir=REPO,
        artifact_path=r1["artifact_path"],
        protocol_hash=protocol_hash,
        work_dir=os.path.join(DEMO_DIR, "shadow_work"),
        market_snapshot=snapshot,
        control_state=ctrl_state["prod"],
        open_positions=list,
        btc_history=lambda now: [data["DEMOK00USDT"][ts][0]
                                 for ts in sorted(data["DEMOK00USDT"])][-61:],
        code_commit="", dirty_diff_hash="",
        strategy_no_go_default=True)

    # Çevrim 1: ÜRETİM-GERÇEKLİ kapılar (STRATEGY_NO_GO + ENTRY_PAUSE)
    c1 = loop.run_cycle(now_ms=now_ms)
    _log(f"çevrim 1 (kapılar KAPALI — üretim gerçeği): "
         f"karar={c1['final_decision']} red={c1['rejection_codes']}")

    # Çevrim 2: VARSAYIMSAL açık kapılar (sadece döngü mekaniği demo'su).
    # AYRI work_dir: aynı cycle_key idempotency'si çevrim 1'in kaydını
    # geri döndürürdü — açık-kapı değerlendirmesi ayrı günlükte yapılır.
    loop2 = ShadowDecisionLoop(
        repo_dir=REPO, artifact_path=r1["artifact_path"],
        protocol_hash=protocol_hash,
        work_dir=os.path.join(DEMO_DIR, "shadow_work_open"),
        market_snapshot=snapshot, control_state=ctrl_state["open"],
        open_positions=list,
        btc_history=lambda now: [data["DEMOK00USDT"][ts][0]
                                 for ts in sorted(data["DEMOK00USDT"])][-61:],
        code_commit="", dirty_diff_hash="",
        strategy_no_go_default=True)
    c2 = loop2.run_cycle(now_ms=now_ms)
    _log(f"çevrim 2 (kapılar AÇIK — varsayımsal): "
         f"karar={c2['final_decision']} red={c2['rejection_codes']}")
    _log(f"  near-miss (ilk 3): "
         f"{json.dumps(c2['near_misses'][:3], ensure_ascii=False)}")

    # Çevrim 3: idempotency — aynı çevrim anahtarı, yeni kayıt YOK
    c3 = loop2.run_cycle(now_ms=now_ms)
    _log(f"çevrim 3 (idempotent tekrar): karar={c3['final_decision']} "
         f"idempotent_replay={c3.get('idempotent_replay', False)}")

    log_path = os.path.join(DEMO_DIR, "shadow_work", "decision_log.jsonl")
    v = verify_chain(log_path)
    v2 = verify_chain(os.path.join(DEMO_DIR, "shadow_work_open",
                                   "decision_log.jsonl"))
    _log(f"karar zinciri doğrulama (kapalı kapılar): valid={v['valid']} "
         f"n_records={v['n_records']}")
    _log(f"karar zinciri doğrulama (açık kapılar): valid={v2['valid']} "
         f"n_records={v2['n_records']}")

    # ---- performans özeti
    wall_s = time.perf_counter() - t0
    peak_mb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024.0
    # çevrim süreleri karar kaydı telemetrisinden (c1 + c2; c3 tekrar)
    recs = list(loop.log.read_all()) + list(loop2.log.read_all())
    cycle_s = [round(r["telemetry"]["duration_s"], 4)
               for r in recs if r["decision"]["cycle_id"].startswith("CY-")]
    perf = {"offline_pipeline_s": round(offline_s, 2),
            "decision_cycle_s": cycle_s,
            "wall_total_s": round(wall_s, 2),
            "peak_rss_mb": round(peak_mb, 1),
            "n_symbols": N_SYMBOLS, "n_bars": N_BARS}
    _log("\n--- PERFORMANS (DEMO_ONLY) ---")
    _log(json.dumps(perf, ensure_ascii=False))
    _log(f"sandbox ihlali: {len(sandbox.violations)} (0 beklenir)")

    out = {"label": "SENTETİK/DEMO_ONLY",
           "protocol_hash": protocol_hash,
           "offline_nodata": {"status": r0["status"],
                              "artifact_sha256": r0["artifact_sha256"]},
           "offline_synth": {
               "status": r1["status"],
               "artifact_sha256": r1["artifact_sha256"],
               "manifest": r1["manifest"], "trials": r1["trials"],
               "pbo": r1.get("pbo"), "dsr": r1.get("dsr"),
               "ruin": r1.get("ruin")},
           "cycles": {"c1_prod_gates": c1, "c2_open_gates": c2,
                      "c3_idempotent": {k: c3[k] for k in
                                        ("final_decision", "cycle_id",
                                         "idempotent_replay", "seq")}},
           "chain": {"closed_gates": v, "open_gates": v2},
           "performance": perf,
           "sandbox_violations": len(sandbox.violations)}
    with open(os.path.join(DEMO_DIR, "demo_output.json"), "w",
              encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1, sort_keys=True)
    _log(f"\nçıktı: {DEMO_DIR}/demo_output.json")
    _log("=== DEMO SONU — kanıt: ölçüm doğru çalışıyor; getiri iddiası YOK ===")


if __name__ == "__main__":
    main()
