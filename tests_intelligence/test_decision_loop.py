"""§7.9/§8.3/§8.9 — SHADOW karar döngüsü: idempotency, DATA_REVISION,
fail-closed, enum güvencesi, sert kapılar, histerezis, kapasite."""
import math
import os

from canary_intelligence import artifact as artifact_mod
from canary_intelligence.decision_log import verify_chain
from canary_intelligence.decision_loop import (
    DECISION_NO_TRADE,
    DECISION_SHADOW_CANDIDATE,
    REJECTION_CODES,
    ShadowDecisionLoop,
    decision_timeframe_ms,
)

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BAR = 4 * 3600 * 1000
NOW = 1781812800000 + 500 * BAR      # 500. bar kapanışı sonrası

PROTO_HASH = "protohash01"


def _mk_artifact(tmp_path, entries=None, status="OK",
                 manifest="m1", ttl_days=365):
    art = artifact_mod.build_artifact(
        protocol_hash=PROTO_HASH, strategy_hash="sh1",
        data_manifest_hash=manifest, universe_version="u1",
        entries=entries or {
            "AAAUSDT|1|V0_PROD_L180": {
                "shrunk_mean": 0.3, "posterior_sd": 0.1, "lcb": 0.05,
                "lcb_type": "bootstrap", "bootstrap_ci": None,
                "n_trades": 50, "eff_n": 40.0, "status": "OK"},
            "BBBUSDT|1|V0_PROD_L180": {
                "shrunk_mean": 0.2, "posterior_sd": 0.1, "lcb": 0.01,
                "lcb_type": "bootstrap", "bootstrap_ci": None,
                "n_trades": 50, "eff_n": 40.0, "status": "OK"},
            "CCCUSDT|-1|V0_PROD_L180": {
                "shrunk_mean": -0.1, "posterior_sd": 0.1, "lcb": -0.2,
                "lcb_type": "bootstrap", "bootstrap_ci": None,
                "n_trades": 50, "eff_n": 40.0, "status": "OK"}},
        cost_label="CALIBRATED",
        generated_at_utc="2026-12-03T00:00:00Z", ttl_days=ttl_days,
        status_global=status)
    p = str(tmp_path / "artifact.json")
    artifact_mod.write_artifact(art, p)
    return p


def _snapshot(now_ms):
    """Fixture pazar anlık görüntüsü — deterministik, ağ YOK."""
    rets = [math.sin(i) * 0.01 for i in range(60)]
    def sym(name):
        return {"closed_bars": 500, "quote_volume_24h": 2e7,
                "spread_pct": 0.05, "contract_type": "PERPETUAL",
                "quote_asset": "USDT", "status": "TRADING",
                "returns": rets, "last_bar_ts":
                (now_ms // BAR - 1) * BAR,
                "bars": [((now_ms // BAR - 1 - i) * BAR, 1.0, 1e6)
                         for i in range(50)]}
    return {"AAAUSDT": sym("A"), "BBBUSDT": sym("B"),
            "CCCUSDT": sym("C")}


def _ctrl(**kw):
    base = {"strategy_no_go": False, "entry_pause": False,
            "direction_locks": {"LONG": False, "SHORT": False}}
    base.update(kw)
    return base


def _loop(tmp_path, artifact_path, **kw):
    return ShadowDecisionLoop(
        repo_dir=REPO, artifact_path=artifact_path,
        protocol_hash=PROTO_HASH,
        work_dir=str(tmp_path / "work"),
        market_snapshot=_snapshot,
        control_state=lambda: kw.get("ctrl", _ctrl()),
        open_positions=lambda: kw.get("opens", []),
        btc_history=lambda now: [1.0 * (1 + 0.001 * i)
                                 for i in range(60)],
        code_commit="624fd3b", dirty_diff_hash="ddh1")


def test_timeframe_read_from_production():
    assert decision_timeframe_ms(REPO) == BAR     # 4h — üretimden okundu


def test_decision_enum_only_no_trade_or_shadow():
    """Enum'da TRADE_CANDIDATE/VALIDATED YOK — kod yolu güvencesi.
    (Belge/yorum satırlarındaki olumsuzluk beyanları sayılmaz.)"""
    from canary_intelligence import decision_loop as dl
    assert dl.VALID_DECISIONS == ("NO_TRADE", "SHADOW_CANDIDATE")
    src = open(os.path.join(os.path.dirname(dl.__file__),
                            "decision_loop.py")).read()
    # 'TRADE_CANDIDATE/VALIDATED ... YOKTUR' beyan satırlarını çıkar
    lines = [l for l in src.splitlines()
             if "TRADE_CANDIDATE/VALIDATED" not in l]
    code_only = "\n".join(lines)
    assert "TRADE_CANDIDATE" not in code_only
    assert "VALIDATED" not in code_only


def test_no_go_gate_forces_no_trade(tmp_path):
    art = _mk_artifact(tmp_path)
    lp = _loop(tmp_path, art, ctrl=_ctrl(strategy_no_go=True))
    r = lp.run_cycle(now_ms=NOW)
    assert r["final_decision"] == DECISION_NO_TRADE
    assert r["rejection_codes"].get("STRATEGY_NO_GO") == 1
    # aday KARAR KAYDINA sızmaz (near-miss telemetrisi kalabilir)
    rec = list(lp.log.read_all())[-1]["decision"]
    assert rec["candidates"] == []


def test_entry_pause_gate(tmp_path):
    art = _mk_artifact(tmp_path)
    lp = _loop(tmp_path, art, ctrl=_ctrl(entry_pause=True))
    r = lp.run_cycle(now_ms=NOW)
    assert r["final_decision"] == DECISION_NO_TRADE
    assert r["rejection_codes"].get("ENTRY_PAUSE") == 1


def test_direction_lock(tmp_path):
    art = _mk_artifact(tmp_path)
    lp = _loop(tmp_path, art, ctrl=_ctrl(
        direction_locks={"LONG": True, "SHORT": True}))
    r = lp.run_cycle(now_ms=NOW)
    assert r["final_decision"] == DECISION_NO_TRADE
    assert r["rejection_codes"].get("DIRECTION_LOCKED", 0) >= 1


def test_shadow_candidate_when_gates_open(tmp_path):
    art = _mk_artifact(tmp_path)
    lp = _loop(tmp_path, art)
    r = lp.run_cycle(now_ms=NOW)
    assert r["final_decision"] == DECISION_SHADOW_CANDIDATE
    # seçilen adaylar karar kaydına yazıldı mı kontrol et
    rec = list(lp.log.read_all())[-1]["decision"]
    assert len(rec["candidates"]) >= 1
    assert all(c["lcb"] > 0 for c in rec["candidates"])
    assert len(rec["candidates"]) <= 2      # kapasite 2


def test_capacity_two_max(tmp_path):
    art = _mk_artifact(tmp_path)
    lp = _loop(tmp_path, art, opens=[{"symbol": "ZZZUSDT",
                                      "notional": 50.0}])
    lp.run_cycle(now_ms=NOW)
    rec = list(lp.log.read_all())[-1]["decision"]
    # 1 açık + en fazla 1 yeni = 2
    assert len(rec["candidates"]) <= 1


def test_same_symbol_not_duplicated(tmp_path):
    art = _mk_artifact(tmp_path)
    lp = _loop(tmp_path, art, opens=[{"symbol": "AAAUSDT",
                                      "notional": 50.0}])
    lp.run_cycle(now_ms=NOW)
    rec = list(lp.log.read_all())[-1]["decision"]
    assert all(c["symbol"] != "AAAUSDT" for c in rec["candidates"])


def test_lcb_below_cost_rejected_with_near_miss(tmp_path):
    entries = {"AAAUSDT|1|V0_PROD_L180": {
        "shrunk_mean": -0.1, "posterior_sd": 0.1, "lcb": -0.2,
        "lcb_type": "b", "bootstrap_ci": None, "n_trades": 50,
        "eff_n": 40.0, "status": "OK"}}
    art = _mk_artifact(tmp_path, entries=entries)
    lp = _loop(tmp_path, art)
    r = lp.run_cycle(now_ms=NOW)
    assert r["final_decision"] == DECISION_NO_TRADE
    assert r["rejection_codes"].get("LCB_BELOW_COST") == 1
    assert any(nm["symbol"] == "AAAUSDT" for nm in r["near_misses"])


def test_insufficient_effective_n(tmp_path):
    entries = {"AAAUSDT|1|V0_PROD_L180": {
        "shrunk_mean": 0.3, "posterior_sd": 0.1, "lcb": 0.05,
        "lcb_type": "b", "bootstrap_ci": None, "n_trades": 5,
        "eff_n": 5.0, "status": "OK"}}
    art = _mk_artifact(tmp_path, entries=entries)
    lp = _loop(tmp_path, art)
    r = lp.run_cycle(now_ms=NOW)
    assert r["final_decision"] == DECISION_NO_TRADE
    assert r["rejection_codes"].get("INSUFFICIENT_EFFECTIVE_N") == 1


def test_artifact_missing_fail_closed(tmp_path):
    lp = _loop(tmp_path, str(tmp_path / "yok.json"))
    r = lp.run_cycle(now_ms=NOW)
    assert r["final_decision"] == DECISION_NO_TRADE
    assert r["rejection_codes"].get("ARTIFACT_MISSING") == 1


def test_artifact_stale_fail_closed(tmp_path):
    art = _mk_artifact(tmp_path, ttl_days=-1)   # süresi geçmiş
    lp = _loop(tmp_path, art)
    r = lp.run_cycle(now_ms=NOW)
    assert r["final_decision"] == DECISION_NO_TRADE
    assert r["rejection_codes"].get("ARTIFACT_STALE") == 1


def test_protocol_mismatch_fail_closed(tmp_path):
    art = _mk_artifact(tmp_path)
    lp = ShadowDecisionLoop(
        repo_dir=REPO, artifact_path=art,
        protocol_hash="BASKA_PROTO", work_dir=str(tmp_path / "w2"),
        market_snapshot=_snapshot, control_state=lambda: _ctrl(),
        open_positions=list)
    r = lp.run_cycle(now_ms=NOW)
    assert r["final_decision"] == DECISION_NO_TRADE
    assert r["rejection_codes"].get("PROTOCOL_MISMATCH") == 1


def test_broken_artifact_fail_closed(tmp_path):
    p = tmp_path / "bozuk.json"
    p.write_text('{"schema_version": "eski", "entries": {}}')
    lp = _loop(tmp_path, str(p))
    r = lp.run_cycle(now_ms=NOW)
    assert r["final_decision"] == DECISION_NO_TRADE


def test_market_snapshot_error_fail_closed(tmp_path):
    art = _mk_artifact(tmp_path)

    def boom(now_ms):
        raise RuntimeError("veri kaynagi dustu")
    lp = ShadowDecisionLoop(
        repo_dir=REPO, artifact_path=art, protocol_hash=PROTO_HASH,
        work_dir=str(tmp_path / "w3"), market_snapshot=boom,
        control_state=lambda: _ctrl(), open_positions=list)
    r = lp.run_cycle(now_ms=NOW)
    assert r["final_decision"] == DECISION_NO_TRADE
    assert r["rejection_codes"].get("LOOP_ERROR") == 1


def test_idempotency_same_cycle_key(tmp_path):
    """Aynı cycle_key → ikinci çağrı YENİ kayıt üretmez."""
    art = _mk_artifact(tmp_path)
    lp = _loop(tmp_path, art)
    r1 = lp.run_cycle(now_ms=NOW)
    r2 = lp.run_cycle(now_ms=NOW)
    assert r2.get("idempotent_replay") is True
    assert r2["cycle_id"] == r1["cycle_id"]
    n = len(list(lp.log.read_all()))
    assert n == 1                         # tek kayıt


def test_data_revision_appends_new_record(tmp_path):
    """Aynı (timeframe, bar), farklı data_manifest → ek kayıt + uyarı."""
    art1 = _mk_artifact(tmp_path, manifest="m1")
    lp1 = _loop(tmp_path, art1)
    lp1.run_cycle(now_ms=NOW)
    # aynı work_dir'de yeni artefakt (farklı manifest)
    art2 = _mk_artifact(tmp_path / "rev", manifest="m2")
    lp1.artifact_path = art2
    r = lp1.run_cycle(now_ms=NOW)
    assert r["rejection_codes"].get("DATA_REVISION") == 1
    recs = list(lp1.log.read_all())
    assert len(recs) == 2                 # üzerine yazma YOK


def test_new_bar_new_record(tmp_path):
    art = _mk_artifact(tmp_path)
    lp = _loop(tmp_path, art)
    lp.run_cycle(now_ms=NOW)
    lp.run_cycle(now_ms=NOW + BAR)        # sonraki bar
    assert len(list(lp.log.read_all())) == 2


def test_determinism_same_inputs_same_decision_block(tmp_path):
    """Aynı girdi → byte-byte aynı `decision` bloğu (telemetri hariç)."""
    outs = []
    for i in range(3):
        d = tmp_path / f"det{i}"
        art = _mk_artifact(d)
        lp = _loop(d, art)
        lp.run_cycle(now_ms=NOW)
        rec = list(lp.log.read_all())[-1]
        outs.append(rec["decision"])
    assert outs[0] == outs[1] == outs[2]


def test_chain_valid_after_cycles(tmp_path):
    art = _mk_artifact(tmp_path)
    lp = _loop(tmp_path, art)
    lp.run_cycle(now_ms=NOW)
    lp.run_cycle(now_ms=NOW + BAR)
    lp.run_cycle(now_ms=NOW + 2 * BAR)
    v = verify_chain(os.path.join(str(tmp_path / "work"),
                                  "decision_log.jsonl"))
    assert v["valid"] and v["n_records"] == 3


def test_rejection_codes_complete():
    """§7.9 red kodu listesi eksiksiz — yeni kod eklenirse listede olmalı."""
    required = {"DATA_STALE", "DATA_GAP", "DATA_INCONSISTENT",
                "DATA_REVISION", "INSUFFICIENT_HISTORY",
                "UNIVERSE_UNKNOWN", "INELIGIBLE_LIQUIDITY",
                "SPREAD_TOO_WIDE", "LIVE_ONLY_FEATURE_UNAVAILABLE",
                "NO_SIGNAL", "INSUFFICIENT_EFFECTIVE_N",
                "LCB_BELOW_COST", "ARTIFACT_STALE", "ARTIFACT_MISSING",
                "PROTOCOL_MISMATCH", "DRIFT_ALERT",
                "CORRELATED_WITH_SELECTED", "CAPACITY_FULL",
                "STRATEGY_NO_GO", "ENTRY_PAUSE", "DIRECTION_LOCKED",
                "LOOP_TIMEOUT", "LOOP_ERROR"}
    assert required.issubset(set(REJECTION_CODES))
