"""tests/test_g5_gate_orchestrator_20261223.py — canary_g5_gate birleşik
kapı sentetik testleri (deterministik, offline)."""
import canary_g5_gate as g


def _manifest():
    return {
        "oms_fencing_method": "monotonic_epoch",
        "leader_lease_ttl_ms": 5000,
        "fencing_epoch_source": "sqlite_sequence",
        "margin_call_response": {
            "max_attempts": 3, "retry_interval_ms": 1000,
            "total_deadline_ms": 60000,
            "exhaustion_target": "PROTECTION_FAILED"},
        "operator_response_sla_seconds": 300,
        "alarm_escalation_sequence": ["a"],
        "operator_unreachable_policy": {
            "max_accepted_loss_usdt": 100, "treat_as": "degraded"},
    }


def _evidence_all_good():
    return {
        "fencing": {"permit_epoch": 5, "active_epoch": 5,
                    "lease_valid": True},
        "margin": {"open_state": False, "margin_call": False},
        "operator": {"now_ms": 1000, "last_response_ms": 900,
                     "realized_loss_usdt": 0.0},
        "release": {},
        "fee_fund": {
            "fee_tier_bps": {"maker": 2.0, "taker": 5.0},
            "fee_burn": False,
            "funding": {"current_rate": 0.0001,
                        "next_funding_time_ms": 2000,
                        "interval_ms": 28800000,
                        "cap": 0.02, "floor": -0.02},
            "notional_usdt": 1000.0,
            "conservative_fee_rate": 0.0005,
            "conservative_funding_rate": 0.0005,
        },
    }


def test_g5_allow_when_all_pass():
    d = g.evaluate_g5_entry_gate(_manifest(), _evidence_all_good())
    assert d.allow is True
    assert d.state == g.G5_ALLOW
    assert d.reasons == ()


def test_g5_deny_fencing_mismatch():
    ev = _evidence_all_good()
    ev["fencing"]["permit_epoch"] = 4
    d = g.evaluate_g5_entry_gate(_manifest(), ev)
    assert d.allow is False
    assert any("EPOCH" in r for r in d.reasons)


def test_g5_deny_margin_call_active():
    ev = _evidence_all_good()
    ev["margin"]["margin_call"] = True
    d = g.evaluate_g5_entry_gate(_manifest(), ev)
    assert d.allow is False


def test_g5_deny_operator_sla_breach():
    ev = _evidence_all_good()
    ev["operator"] = {"now_ms": 1000000, "last_response_ms": 0,
                      "realized_loss_usdt": 0.0}
    d = g.evaluate_g5_entry_gate(_manifest(), ev)
    assert d.allow is False


def test_g5_deny_fee_unknown():
    ev = _evidence_all_good()
    ev["fee_fund"] = {"fee_tier_bps": None, "fee_burn": None,
                      "funding": None}
    d = g.evaluate_g5_entry_gate(_manifest(), ev)
    assert d.allow is False


def test_g5_deny_missing_or_bad_manifest():
    d = g.evaluate_g5_entry_gate({}, _evidence_all_good())
    assert d.allow is False
    d2 = g.evaluate_g5_entry_gate(None, None)
    assert d2.allow is False and d2.state == g.G5_DENY


def test_g5_per_blocker_reported():
    d = g.evaluate_g5_entry_gate(_manifest(), _evidence_all_good())
    for k in ("B1_fencing", "B2_margin_call", "B3_operator",
              "B4_capital_release", "B5_fee_funding"):
        assert k in d.per_blocker
        assert "ok" in d.per_blocker[k]
