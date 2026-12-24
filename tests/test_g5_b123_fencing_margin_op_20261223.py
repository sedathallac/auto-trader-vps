import canary_oms_fencing as f
import canary_margin_call_response as m
import canary_operator_policy as o


def test_fencing_manifest_valid():
    mf = {"oms_fencing_method": "monotonic_epoch",
          "leader_lease_ttl_ms": 5000,
          "fencing_epoch_source": "sqlite_sequence"}
    ok, r = f.validate_fencing_manifest(mf)
    assert ok is True and r == ()


def test_fencing_manifest_invalid_missing():
    ok, r = f.validate_fencing_manifest({})
    assert ok is False
    assert any("oms_fencing_method" in x for x in r)


def test_fencing_epoch_monotonic():
    assert f.check_epoch_monotonic(5, 6).ok is True
    assert f.check_epoch_monotonic(5, 5).ok is False
    assert f.check_epoch_monotonic(5, 4).ok is False


def test_fencing_permit_epoch():
    assert f.check_permit_epoch(7, 7) is True
    assert f.check_permit_epoch(7, 8) is False
    assert f.check_permit_epoch(None, 8) is False


def test_fencing_stale_leader_cannot_sign():
    assert f.stale_leader_cannot_sign(True, False) is True
    assert f.stale_leader_cannot_sign(True, True) is True
    assert f.stale_leader_cannot_sign(False, True) is False


def test_fencing_signer_submit():
    d = f.signer_submit(9, 9, True)
    assert d.ok is True and d.state == f.SIGNER_ALLOWED
    d = f.signer_submit(9, 10, True)
    assert d.ok is False and d.state == f.SIGNER_DENIED
    d = f.signer_submit(9, 9, False)
    assert d.ok is False


def test_fencing_evaluate_signer_gate():
    mf = {"oms_fencing_method": "x", "leader_lease_ttl_ms": 1000,
          "fencing_epoch_source": "y"}
    assert f.evaluate_signer_gate(mf, permit_epoch=3, active_epoch=3,
                                  lease_valid=True).ok is True
    assert f.evaluate_signer_gate({}, permit_epoch=3, active_epoch=3,
                                  lease_valid=True).ok is False


def test_margin_call_manifest_valid():
    mf = {"margin_call_response": {
        "max_attempts": 3, "retry_interval_ms": 1000,
        "total_deadline_ms": 60000, "exhaustion_target": "PROTECTION_FAILED"}}
    ok, r = m.validate_margin_call_manifest(mf)
    assert ok is True and r == ()


def test_margin_call_manifest_invalid():
    ok, r = m.validate_margin_call_manifest({})
    assert ok is False


def test_margin_call_responder_retry_exhausted():
    resp = m.MarginCallResponder(2, 1000, 5000)
    resp.on_margin_call(0)
    assert resp.next_action(500) == m.ACTION_RETRY
    resp.record_attempt(500)
    assert resp.next_action(600) == m.ACTION_DONE  # interval dolmadı
    assert resp.next_action(2000) == m.ACTION_RETRY
    resp.record_attempt(2000)
    assert resp.next_action(9000) == m.ACTION_EXHAUSTED


def test_margin_call_rejected_latch():
    resp = m.MarginCallResponder(3, 1000, 60000)
    d = resp.on_reduce_rejected()
    assert d.ok is False and d.state == m.STATE_PROTECTION_FAILED
    assert d.detail["manual_escalation"] is True


def test_margin_call_filled_partial():
    resp = m.MarginCallResponder(3, 1000, 60000)
    d1 = resp.on_reduce_filled(partial=True)
    assert d1.state == m.STATE_CLOSE_PARTIAL
    d2 = resp.on_reduce_filled(partial=False)
    assert d2.state == m.STATE_CLOSED_PENDING_RECON


def test_operator_policy_manifest():
    mf = {"operator_response_sla_seconds": 300,
          "alarm_escalation_sequence": ["a", "b"],
          "operator_unreachable_policy": {
              "max_accepted_loss_usdt": 50.0, "treat_as": "degraded"}}
    c = o.validate_operator_unreachable_policy(mf)
    assert c.ok is True


def test_operator_unreachable_sla():
    mf = {"operator_response_sla_seconds": 10,
          "alarm_escalation_sequence": ["x"],
          "operator_unreachable_policy": {
              "max_accepted_loss_usdt": 100, "treat_as": "degraded"}}
    d = o.on_operator_unreachable(now_ms=5000, last_response_ms=0, manifest=mf)
    assert d.state == o.SLA_OK and d.entry_disabled is False
    d = o.on_operator_unreachable(now_ms=20000, last_response_ms=0,
                                  manifest=mf)
    assert d.state == o.SLA_BREACHED and d.entry_disabled is True
    assert d.risk_increase_allowed is False


def test_operator_loss_threshold():
    mf = {"operator_response_sla_seconds": 10,
          "alarm_escalation_sequence": ["x"],
          "operator_unreachable_policy": {
              "max_accepted_loss_usdt": 100, "treat_as": "degraded"}}
    assert o.loss_threshold_breach(50, mf) is False
    assert o.loss_threshold_breach(150, mf) is True
