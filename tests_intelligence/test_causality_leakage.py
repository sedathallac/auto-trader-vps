"""§8.2 — NEDENSELLİK/SIZINTI testleri.

  - walk-forward kat planı purge/embargo ayrığını KORUR
  - FutureAccessDetector: gelecek bar erişimi YAKALANIR (kanarya)
  - perturbation invariance: geleceği bozunca t anındaki karar DEĞİŞMEZ
  - karar döngüsü uçtan uca: yalnız kapanmış bar okunur
"""
import os
import random

from canary_intelligence.walkforward import (
    FutureAccessDetector,
    future_leak_canary,
    nested_walk_forward,
    perturbation_invariance,
    purge_ok,
    run_nested_selection,
)

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BAR = 4 * 3600 * 1000


# ---- kat planı ---------------------------------------------------------------

def test_walkforward_plan_purge_embargo_gap():
    """train_end + purge + embargo <= test_start — her katta."""
    folds = nested_walk_forward(2000, warmup=410, purge=180,
                                test_block=50, min_train=200)
    assert len(folds) >= 2
    for f in folds:
        assert f["test_start"] - f["train_end"] == 2 * 180  # purge+embargo
        assert purge_ok(f["train_end"], f["test_start"], purge=180)
        assert f["test_end"] - f["test_start"] == 50
        assert f["train_start"] == 410                # genişleyen pencere
    # katlar çakışmaz ve artan sırada
    for a, b in zip(folds, folds[1:]):
        assert b["train_end"] > a["train_end"]
        assert b["test_start"] >= a["test_end"] - 50  # kayan test bloğu


def test_walkforward_plan_honest_no_folds_when_short():
    """Veri yetersizse kat ÜRETİLMEZ (sessiz uydurma yok)."""
    assert nested_walk_forward(500, warmup=410, purge=180, test_block=50,
                               min_train=200) == []


def test_run_nested_selection_fail_closed_per_fold():
    """Bir kat hata verirse sessiz geçiştirme YOK — failures'a girer."""
    folds = [{"fold": 0, "train_start": 0, "train_end": 10,
              "test_start": 20, "test_end": 30},
             {"fold": 1, "train_start": 0, "train_end": 20,
              "test_start": 30, "test_end": 40}]

    def boom(chosen, te):
        raise RuntimeError("kat 1 patladi")
    res = run_nested_selection(
        folds, fit_fn=lambda tr: ["a"], select_fn=lambda c, tr: c[0],
        eval_fn=lambda ch, te: 1.0 if te[0] == 20 else boom(ch, te))
    assert res["n_folds_ok"] == 1
    assert len(res["failures"]) == 1
    assert "kat 1" in res["failures"][0]["error"]


# ---- sızıntı dedektörü (kanarya) ---------------------------------------------

def _store(now_bar_idx=500, n_future=50):
    """{sym: {ts: (close, qv)}} — bar 0..499 geçmiş, 500+ gelecek."""
    st = {}
    for sym in ("AAAUSDT", "BBBUSDT"):
        st[sym] = {}
        for i in range(now_bar_idx + n_future):
            st[sym][i * BAR] = (100.0 + i * 0.1, 1e6)
    return st


def test_detector_serves_only_closed_bars():
    det = FutureAccessDetector(_store())
    out = det.bars_closed("AAAUSDT", now_ms=500 * BAR - 1, limit=500)
    assert len(out) == 500
    assert all(ts <= 500 * BAR - 1 for ts, _ in out)
    assert det.leaks(500 * BAR - 1) == []          # temiz okuma → sızıntı yok


def test_future_leak_canary_catches_leaky_reader():
    """Kasıtlı sızıntı enjeksiyonu DEDÖKTÖR TARAFINDAN YAKALANMALI.

    Karar anı 400. bar; leaky okuyucu İLERİ bir zaman iddia ederek
    (now=600. bar) karar anından sonra kapanan barları okur."""
    def leaky(det):
        det.bars_closed("AAAUSDT", now_ms=600 * BAR, limit=600)
    r = future_leak_canary(leaky, _store(), now_ms=400 * BAR)
    assert r["leak_detected"] is True
    assert r["leaks"]                 # en az bir (sym, ts) kaydı


def test_future_leak_canary_clean_reader_negative_control():
    def clean(det):
        det.bars_closed("AAAUSDT", now_ms=400 * BAR, limit=100)
    r = future_leak_canary(clean, _store(), now_ms=400 * BAR)
    assert r["leak_detected"] is False


# ---- perturbation invariance ---------------------------------------------------

def test_perturbation_invariance_future_immune():
    """Gelecek barları bozunca karar DEĞİŞMEMELİ."""
    def decision_fn(data):
        # yalnız kapanmış barları kullanan karar (son 10 kapanışın ortalaması)
        closes = [v for ts, v in sorted(data["bars"].items())
                  if ts <= data["now"]]
        return round(sum(closes[-10:]) / 10.0, 6)

    def perturb(data, rng, trial):
        for ts in list(data["bars"]):
            if ts > data["now"]:
                data["bars"][ts] = data["bars"][ts] * (1.0 + rng.random())
        return data

    base = {"now": 400 * BAR,
            "bars": {i * BAR: 100.0 + i * 0.1 for i in range(500)}}
    r = perturbation_invariance(decision_fn, base, future_perturb=perturb,
                                trials=5, rng=random.Random(1))
    assert r["invariant"] is True and r["mismatches"] == []


def test_perturbation_invariance_flags_leaky_decision():
    """Geleceği okuyan karar fonksiyonu INVARYANT BOZAR (negatif kontrol)."""
    def leaky_decision(data):
        closes = [v for ts, v in sorted(data["bars"].items())]
        return round(sum(closes[-10:]) / 10.0, 6)   # gelecek dahil

    def perturb(data, rng, trial):
        for ts in list(data["bars"]):
            if ts > data["now"]:
                data["bars"][ts] = 1000.0 + trial
        return data

    base = {"now": 400 * BAR,
            "bars": {i * BAR: 100.0 + i * 0.1 for i in range(500)}}
    r = perturbation_invariance(leaky_decision, base,
                                future_perturb=perturb,
                                trials=3, rng=random.Random(2))
    assert r["invariant"] is False and r["mismatches"]


# ---- karar döngüsü uçtan uca nedensellik ---------------------------------------

def test_decision_loop_reads_only_closed_bars_and_is_invariant():
    """Karar döngüsü dedektör arkasından okur: (1) sızıntı YOK,
    (2) gelecek barları bozunca karar bloğu BYTE-BYTE aynı."""
    from canary_intelligence import artifact as artifact_mod
    from canary_intelligence.decision_loop import ShadowDecisionLoop

    # mutlak zaman tabanı: bar 499 NOW anında kapanır; 500+ gelecek
    NOW = 1781812800000
    assert NOW % BAR == 0
    BASE = NOW - 500 * BAR
    store = {}
    for sym in ("AAAUSDT", "BBBUSDT"):
        store[sym] = {}
        for i in range(580):
            store[sym][BASE + i * BAR] = (100.0 + i * 0.1, 1e6)
    det = FutureAccessDetector(store)

    def snapshot(now_ms):
        out = {}
        for sym in store:
            bars = det.bars_closed(sym, now_ms=now_ms, limit=500)
            closes = [c for _, (c, _qv) in bars]
            rets = [(closes[i] / closes[i - 1] - 1.0)
                    for i in range(1, len(closes))] or [0.0]
            out[sym] = {"closed_bars": len(bars),
                        "quote_volume_24h": 2e7, "spread_pct": 0.05,
                        "contract_type": "PERPETUAL", "quote_asset": "USDT",
                        "status": "TRADING", "returns": rets,
                        "last_bar_ts": bars[-1][0] if bars else None,
                        "bars": [(ts, c, qv) for ts, (c, qv) in bars]}
        return out

    def ctrl():
        return {"strategy_no_go": False, "entry_pause": False,
                "direction_locks": {"LONG": False, "SHORT": False}}

    def run(tmp_path, art_path):
        lp = ShadowDecisionLoop(
            repo_dir=REPO, artifact_path=art_path, protocol_hash="ph1",
            work_dir=os.path.join(tmp_path, "work"),
            market_snapshot=snapshot,
            control_state=ctrl, open_positions=list,
            btc_history=lambda now: [1.0 * (1 + 0.001 * i)
                                     for i in range(60)],
            code_commit="624fd3b", dirty_diff_hash="ddh1")
        lp.run_cycle(now_ms=NOW)
        return list(lp.log.read_all())[-1]["decision"]

    import tempfile
    with tempfile.TemporaryDirectory(prefix="canary-t12-") as td:
        entries = {"AAAUSDT|1|V0_PROD_L180": {
            "shrunk_mean": 0.3, "posterior_sd": 0.1, "lcb": 0.05,
            "lcb_type": "bootstrap", "bootstrap_ci": None, "n_trades": 50,
            "eff_n": 40.0, "status": "OK"}}
        art = artifact_mod.build_artifact(
            protocol_hash="ph1", strategy_hash="sh1",
            data_manifest_hash="m1", universe_version="u1",
            entries=entries, cost_label="CALIBRATED",
            generated_at_utc="2026-12-03T00:00:00Z", status_global="OK")
        art_path = os.path.join(td, "artifact.json")
        artifact_mod.write_artifact(art, art_path)

        d1 = os.path.join(td, "run1")
        os.makedirs(d1)
        dec1 = run(d1, art_path)
        # (1) sızıntı kanarya: döngü GELECEK bar okumadı
        assert det.leaks(NOW) == []
        # (2) geleceği boz → karar aynı
        for sym in store:
            for ts in store[sym]:
                if ts >= NOW:
                    c, qv = store[sym][ts]
                    store[sym][ts] = (c * 2.718, qv)
        d2 = os.path.join(td, "run2")
        os.makedirs(d2)
        dec2 = run(d2, art_path)
        assert dec1 == dec2


def test_regime_causality_depends_only_on_tail_window():
    """classify_regime yalnız son lookback+1 kapanışla — önceki geçmişi
    değiştirmek etiketi DEĞİŞTİRMEZ (pencere dışı bilgi yok)."""
    from canary_intelligence.regime import classify_regime
    closes = [100.0 * (1.0 + 0.004) ** i for i in range(31)]
    r1 = classify_regime(closes)
    padded = [50.0] * 200 + closes        # uzatılmış geçmiş
    r2 = classify_regime(padded)
    assert r1["labels"] == r2["labels"]
    assert "STRONG_BULL" in r1["labels"]  # +0.4%/bar → trend > %10
