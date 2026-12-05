"""§7.10/§8.3 — karar kayıt zinciri, kanonik JSON, determinizm."""
import json

import pytest

from canary_intelligence.decision_log import (
    DecisionLog,
    canonical_json,
    verify_chain,
)


def test_canonical_json_sorted_and_stable():
    a = {"b": 1, "a": [1.0, 2.0], "c": {"y": 1, "x": 2}}
    b = {"c": {"x": 2, "y": 1}, "a": [1.0, 2.0], "b": 1}
    assert canonical_json(a) == canonical_json(b)
    # -0.0 normalize
    assert canonical_json({"x": -0.0}) == '{"x":0.0}'
    # float sabit biçim
    assert canonical_json({"x": 0.1234567890123456789}) == \
        canonical_json({"x": 0.123456789012})
    with pytest.raises(ValueError):
        canonical_json({"x": float("nan")})
    with pytest.raises(TypeError):
        canonical_json({"x": object()})


def test_chain_append_and_verify(tmp_path):
    path = str(tmp_path / "log.jsonl")
    log = DecisionLog(path)
    d1 = {"cycle_id": "C1", "final_decision": "NO_TRADE", "x": 1.5}
    d2 = {"cycle_id": "C2", "final_decision": "SHADOW_CANDIDATE",
          "candidates": [{"symbol": "A"}]}
    r1 = log.append(d1, {"duration_s": 0.1})
    r2 = log.append(d2, {"duration_s": 0.2})
    assert r1["seq"] == 1 and r2["seq"] == 2
    log.close()
    v = verify_chain(path)
    assert v["valid"] and v["n_records"] == 2
    # telemetry hash'e GİRMEZ: telemetry değişse payload_hash aynı kalır
    log2 = DecisionLog(str(tmp_path / "log2.jsonl"))
    p1 = log2.append({"a": 1}, {"t": "x"})
    p2 = DecisionLog(str(tmp_path / "log3.jsonl"))
    p3 = p2.append({"a": 1}, {"t": "FARKLI"})
    assert p1["payload_hash"] == p3["payload_hash"]


def test_chain_detects_tampering(tmp_path):
    path = str(tmp_path / "log.jsonl")
    log = DecisionLog(path)
    log.append({"cycle_id": "C1", "final_decision": "NO_TRADE"})
    log.append({"cycle_id": "C2", "final_decision": "NO_TRADE"})
    log.close()
    # kaydı değiştir (izinsiz düzenleme simülasyonu)
    lines = open(path).read().strip().split("\n")
    rec = json.loads(lines[0])
    rec["decision"]["final_decision"] = "SHADOW_CANDIDATE"
    lines[0] = json.dumps(rec, sort_keys=True,
                          separators=(",", ":"))
    open(path, "w").write("\n".join(lines) + "\n")
    v = verify_chain(path)
    assert not v["valid"]
    assert v["first_broken_seq"] is not None


def test_find_by_cycle_key_idempotent(tmp_path):
    path = str(tmp_path / "log.jsonl")
    log = DecisionLog(path)
    ck = {"timeframe": 14400000, "last_closed_bar_time": 100,
          "strategy_hash": "s", "artifact_hash": "a",
          "protocol_hash": "p", "data_manifest_hash": "m"}
    log.append({"cycle_key": ck, "final_decision": "NO_TRADE"})
    found = log.find_by_cycle_key(ck)
    assert found is not None
    assert found["decision"]["cycle_key"] == ck
    assert log.find_by_cycle_key({**ck, "data_manifest_hash": "m2"}) \
        is None
    log.close()


def test_reopen_extends_chain(tmp_path):
    path = str(tmp_path / "log.jsonl")
    log = DecisionLog(path)
    log.append({"n": 1})
    log.close()
    log2 = DecisionLog(path)               # kurtarma: mevcut zinciri tara
    r = log2.append({"n": 2})
    assert r["seq"] == 2
    log2.close()
    assert verify_chain(path)["n_records"] == 2
