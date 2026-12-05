"""§8.9 — pipeline uçtan uca + outcome resolver testleri (SENTETİK).

  - veri YOK → INSUFFICIENT_DATA artefaktı (uydurma YOK)
  - sentetik veri → artefakt üretilir; manifest hash veriyle eşleşir
  - golden-master determinizm: iki koşu → ÖZDEŞ entries + deneme meta
  - artefakt şema/TTL doğrulaması; protokol eşleşmesi
  - outcome resolver: bilinen-cevaplı net hesap, seçilen/seçilmeyen,
    kalibrasyon, PENDING raporu
Etiket: buradaki tüm veriler SENTETİK/DEMO_ONLY — piyasa iddiası DEĞİL.
"""
import hashlib
import json
import math
import os
import random

import pytest

from canary_intelligence import artifact as artifact_mod
from canary_intelligence.outcome_resolver import ShadowOutcomeResolver
from canary_intelligence.pipeline import data_manifest, run_offline_pipeline

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BAR = 4 * 3600 * 1000
BASE_TS = 1_700_000_000_000 // BAR * BAR      # izgaraya hizalı taban


def _synthetic_data(n_symbols=8, n_bars=500, seed=99):
    """{sym: {ts: [close, base_vol, quote_vol]}} — tohumlu random walk.
    SENTETİK — §8.9 yapısal doğrulama içindir, piyasa iddiası DEĞİL."""
    rng = random.Random(seed)
    data = {}
    for k in range(n_symbols):
        sym = f"SYMK{k:02d}USDT"
        px = 100.0
        data[sym] = {}
        for i in range(n_bars):
            drift = 0.0004 if (i // 60) % 2 == 0 else -0.0004
            px = max(px * (1.0 + drift + rng.gauss(0, 0.01)), 1.0)
            data[sym][BASE_TS + i * BAR] = [round(px, 8),
                                            5e3, 2e6 + k * 1e5]
    return data


def _protocol():
    p = os.path.join(REPO, "research_intelligence",
                     "research_protocol_20261203.json")
    with open(p, "rb") as f:
        raw = f.read()
    return json.loads(raw.decode("utf-8")), hashlib.sha256(raw).hexdigest()


def test_pipeline_no_data_insufficient(tmp_path):
    proto, phash = _protocol()
    r = run_offline_pipeline(None, repo_dir=REPO,
                             work_dir=str(tmp_path / "w"),
                             protocol=proto, protocol_hash=phash)
    assert r["status"] == "INSUFFICIENT_DATA"
    assert r["artifact"]["entries"] == {}
    assert os.path.exists(r["artifact_path"])
    assert r["artifact"]["status_global"] == "INSUFFICIENT_DATA"
    # yüklenen artefakt doğrulanır (şema + content_hash + TTL)
    art = artifact_mod.load_artifact(r["artifact_path"])
    assert art["status_global"] == "INSUFFICIENT_DATA"
    assert artifact_mod.verify_protocol_match(art, phash)


def test_pipeline_synthetic_structural_and_deterministic(tmp_path):
    proto, phash = _protocol()
    data = _synthetic_data()

    r1 = run_offline_pipeline(
        data, repo_dir=REPO, work_dir=str(tmp_path / "run1"),
        protocol=proto, protocol_hash=phash,
        demo_label="SENTETIK/DEMO_ONLY — piyasa iddiasi DEGIL")
    assert r1["status"] in ("OK", "LCB_BELOW_COST")
    # manifest hash veri ile yeniden hesaplanabilir
    assert r1["manifest"]["sha256"] == data_manifest(data)["sha256"]
    # artefakt diskten doğrulanır (protokol eşleşmesi dahil)
    art = artifact_mod.load_artifact(r1["artifact_path"])
    assert artifact_mod.verify_protocol_match(art, phash)
    assert art["data_manifest_hash"] == r1["manifest"]["sha256"]
    # deneme kaydı: 4 varyant, hepsi raporlanmış
    vids = [t["variant_id"] for t in r1["trials"]]
    assert vids == ["V0_PROD_L180", "V1_L90", "V2_L270", "V3_STOPI25"]
    for t in r1["trials"]:
        assert t["status"] in ("OK", "LCB_BELOW_COST", "INSUFFICIENT")
    # girdi anahtarları (symbol|direction|variant) formatında
    for key in r1["artifact"]["entries"]:
        parts = key.split("|")
        assert len(parts) == 3
        assert parts[2] in vids
        assert parts[1] in ("1", "-1")
    # NOT: sentetik veri — ekonomik sonuç YOK (DEMO_ONLY)

    # ---- golden-master determinizm
    r2 = run_offline_pipeline(
        data, repo_dir=REPO, work_dir=str(tmp_path / "run2"),
        protocol=proto, protocol_hash=phash,
        demo_label="SENTETIK/DEMO_ONLY — piyasa iddiasi DEGIL")
    assert r1["artifact"]["entries"] == r2["artifact"]["entries"]
    assert r1["trials"] == r2["trials"]
    assert r1["artifact"]["notes"]["trials"] == \
        r2["artifact"]["notes"]["trials"]


def test_posterior_sd_map_single_trade_key_is_none():
    """REGRESYON: n<2 coin'de posterior_sd=inf → artefakta NaN/Inf YASAK.
    Demo koşusu (tohum 20261203, 10 sembol) bu yolda canonical_json
    ValueError fırlattı — tek işlemli anahtar artık None yazılır."""
    from canary_intelligence.pipeline import _posterior_sd_map
    from canary_intelligence.shrinkage import hierarchical_shrinkage
    obs = {"AUSDT|1": [0.1, 0.2, 0.3, -0.1, 0.05, 0.2],
           "BUSDT|-1": [0.4, 0.2, -0.1, 0.3, 0.1, 0.25],
           "CUSDT|1": [0.5, 0.2, -0.3, 0.1, 0.15, 0.3],
           "DUSDT|-1": [-0.2]}          # TEK işlem — inf kaynağı
    buckets = {"AUSDT|1": "liq_hi", "BUSDT|-1": "liq_lo",
               "CUSDT|1": "liq_hi", "DUSDT|-1": "liq_lo"}
    shrink = hierarchical_shrinkage(obs, buckets)
    m = _posterior_sd_map(obs, shrink)
    assert m["DUSDT|-1"] is None          # inf → None (fail-closed değil,
                                           # eksik veri dürüstçe boş)
    for k in ("AUSDT|1", "BUSDT|-1", "CUSDT|1"):
        assert m[k] is not None and math.isfinite(m[k]) and m[k] > 0
    # None içeren harita kanonik JSON'a serbestçe girer
    from canary_intelligence.decision_log import canonical_json
    canonical_json({"posterior_sd": m})   # ValueError üretMEMELİ


def test_data_manifest_deterministic_and_sensitive():
    d1 = _synthetic_data(n_symbols=3, n_bars=420, seed=5)
    d2 = _synthetic_data(n_symbols=3, n_bars=420, seed=5)
    d3 = _synthetic_data(n_symbols=3, n_bars=420, seed=6)
    assert data_manifest(d1)["sha256"] == data_manifest(d2)["sha256"]
    assert data_manifest(d1)["sha256"] != data_manifest(d3)["sha256"]
    m = data_manifest(d1)
    assert m["n_symbols"] == 3 and m["n_bars_grid"] == 420


# ---- outcome resolver -----------------------------------------------------------

def _mk_shadow_db(tmp_path):
    from brain_shadow import ShadowDB
    db = ShadowDB(str(tmp_path / "shadow.db"))
    return db


def _insert_signal(db, shadow_id, *, symbol="AAAUSDT", direction=1,
                   selected=1, expected=0.5, candle_ts=BASE_TS,
                   ref_px=100.0):
    db.db.execute(
        "INSERT INTO shadow_signals (shadow_id, decision_id, cycle_id,"
        " symbol, direction, observation_status, selected,"
        " expected_return, candle_timestamp, reference_price)"
        " VALUES (?,?,?,?,?,?,?,?,?,?)",
        (shadow_id, "D_" + shadow_id, 1, symbol, direction, "PENDING",
         selected, expected, candle_ts, ref_px))


def _insert_outcome(db, shadow_id, horizon, *, status="PENDING",
                    target_ts=None, net=None):
    db.db.execute(
        "INSERT INTO shadow_outcomes (shadow_id, horizon, status,"
        " target_bar_ts, net_return_pct) VALUES (?,?,?,?,?)",
        (shadow_id, horizon, status, target_ts, net))
    db.db.commit()


def test_outcome_resolver_known_answer_net(tmp_path):
    """Giriş 100 → çıkış 110, LONG: net = 10 − komisyon − slippage −
    funding (üretim sabitlerinden bilinen cevap)."""
    from brain_shadow import FUNDING_FLOOR_PER_BAR, SLIPPAGE_FLOOR_PCT, TAKER_FEE_PCT
    db = _mk_shadow_db(tmp_path)
    prices = {"AAAUSDT": {BASE_TS: 100.0, BASE_TS + BAR: 110.0}}
    res = ShadowOutcomeResolver(db, price_at=lambda s, ts:
                                prices.get(s, {}).get(ts))
    _insert_signal(db, "S1")
    _insert_outcome(db, "S1", "4h", target_ts=BASE_TS + BAR)
    out = res.resolve_pending(now_bar_ts=BASE_TS + BAR)
    assert out["realized"] == 1 and out["still_pending"] == 0
    row = db.db.execute("SELECT net_return_pct, gross_return_pct,"
                        " status FROM shadow_outcomes WHERE shadow_id='S1'"
                        " AND horizon='4h'").fetchone()
    gross = 10.0                                   # +%10 LONG
    net = gross - 2 * TAKER_FEE_PCT - 2 * SLIPPAGE_FLOOR_PCT \
        - FUNDING_FLOOR_PER_BAR * 1
    assert row[1] == pytest.approx(gross, abs=1e-6)
    assert row[0] == pytest.approx(net, abs=1e-6)
    assert row[2] == "REALIZED"
    db.close()


def test_outcome_resolver_pending_not_realized(tmp_path):
    """Ufuk barı henüz kapanmadı → PENDING kalır (gelecek okunmaz)."""
    db = _mk_shadow_db(tmp_path)
    prices = {"AAAUSDT": {BASE_TS: 100.0}}
    res = ShadowOutcomeResolver(db, price_at=lambda s, ts:
                                prices.get(s, {}).get(ts))
    _insert_signal(db, "S2")
    _insert_outcome(db, "S2", "4h", target_ts=BASE_TS + BAR)
    out = res.resolve_pending(now_bar_ts=BASE_TS)   # ufuk barı KAPANMADI
    assert out["realized"] == 0
    assert db.db.execute("SELECT status FROM shadow_outcomes"
                         " WHERE shadow_id='S2'").fetchone()[0] == \
        "PENDING"
    db.close()


def test_outcome_resolver_selected_vs_unselected(tmp_path):
    db = _mk_shadow_db(tmp_path)
    _insert_signal(db, "SEL", selected=1, expected=0.5)
    _insert_signal(db, "UNS", selected=0, expected=0.5)
    _insert_outcome(db, "SEL", "4h", status="REALIZED",
                    target_ts=BASE_TS, net=1.0)
    _insert_outcome(db, "UNS", "4h", status="REALIZED",
                    target_ts=BASE_TS, net=0.4)
    db.db.commit()
    res = ShadowOutcomeResolver(db, price_at=lambda s, ts: None)
    r = res.selected_vs_unselected("4h")
    assert r["selected"]["n"] == 1 and r["selected"]["mean_net_pct"] == 1.0
    assert r["unselected"]["mean_net_pct"] == 0.4
    assert r["selected_minus_unselected_pct"] == 0.6
    assert r["horizon_overlap_dependency"] is True
    db.close()


def test_outcome_resolver_calibration_and_pending_report(tmp_path):
    db = _mk_shadow_db(tmp_path)
    # kalibrasyon n>=10 ister: 10 realized çifti (0.5 → 0.25)
    for i in range(10):
        _insert_signal(db, f"C{i}", selected=1, expected=0.5)
        _insert_outcome(db, f"C{i}", "4h", status="REALIZED",
                        target_ts=BASE_TS, net=0.25)
    # ayrıca kapanmamış ufuk (PENDING raporu için)
    _insert_signal(db, "P1", selected=1, expected=0.5)
    _insert_outcome(db, "P1", "24h", status="PENDING",
                    target_ts=BASE_TS + 6 * BAR)
    db.db.commit()
    res = ShadowOutcomeResolver(db, price_at=lambda s, ts: None)
    cal = res.calibration("4h")
    assert cal["status"] == "OK"
    assert cal["calibration_ratio"] == 0.5       # 0.25/0.5
    rep = res.open_at_end_report()
    assert rep["pending_by_horizon"] == {"24h": 1}
    db.close()
