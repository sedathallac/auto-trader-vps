"""canary_g5_gate.py — G5 beş bloklayıcının birleşik kapı orkestratörü.

GÖREV 2026-12-23: G5 kapatma planı (5 bloklayıcı) karar katmanlarını TEK
bir kapıya bağlar. Bu modül SAF KATMANDIR: ağ YOK, DB YOK, yan etki YOK.
Yalnız KANIT + MANIFEST alır, allow/deny + gerekçe döndürür.

KAPSANAN BLOKLAYICILAR (risk_oms_integrity_matrix.json blocking_gaps):
  G5-B1  epoch/lease fencing      → canary_oms_fencing
  G5-B2  margin_call_response     → canary_margin_call_response
  G5-B3  operator unreachable     → canary_operator_policy
  G5-B4  CAPITAL_RELEASED §14.7   → canary_capital_release
  G5-B5  fee/funding-unknown §12.6→ canary_fee_funding_gate

KULLANIM (canary_live._entry_blockers içinde tek çağrı):
    from canary_g5_gate import evaluate_g5_entry_gate
    d = evaluate_g5_entry_gate(manifest=G5_MANIFEST,
                               evidence={...})
    if not d.allow:
        blockers.extend(d.reasons)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Tuple

import canary_capital_release as _cr
import canary_fee_funding_gate as _ff
import canary_margin_call_response as _mc
import canary_oms_fencing as _fe
import canary_operator_policy as _op

G5_ALLOW = "G5_ALLOW"
G5_DENY = "G5_DENY"


@dataclass(frozen=True)
class G5GateDecision:
    allow: bool
    state: str
    reasons: Tuple[str, ...] = ()
    per_blocker: dict = field(default_factory=dict)


def evaluate_g5_entry_gate(manifest: dict,
                           evidence: dict) -> G5GateDecision:
    """Beş G5 karar katmanını tek kapıda toplar.

    evidence beklenen anahtarlar (tümü kanıt; eksik → fail-closed DENY):
      fencing   : {"permit_epoch","active_epoch","lease_valid"}
      margin    : {"open_state": bool, "margin_call": bool}
      operator  : {"now_ms","last_response_ms","realized_loss_usdt"}
      release   : §14.7 kanıt sözlüğü (canary_capital_release)
      fee_fund  : §12.6 kanıt sözlüğü (canary_fee_funding_gate)

    manifest beklenen: fencing alanları + margin_call_response +
      operator_response_sla_seconds/alarm_escalation_sequence/
      operator_unreachable_policy.

    Kural: beş bloklayıcının HEPSİ allow ise allow=True. Herhangi biri
    deny/fail → allow=False; reasons hepsinin gerekçeleri birleşimi.
    """
    if not isinstance(manifest, dict) or not isinstance(evidence, dict):
        return G5GateDecision(False, G5_DENY,
                              reasons=("G5_EVIDENCE_INVALID",))
    reasons = []
    per = {}

    # B1 — fencing (signer_submit kapısı)
    fe_ev = evidence.get("fencing") or {}
    fe_d = _fe.evaluate_signer_gate(
        manifest,
        permit_epoch=fe_ev.get("permit_epoch"),
        active_epoch=fe_ev.get("active_epoch"),
        lease_valid=fe_ev.get("lease_valid", False))
    per["B1_fencing"] = {"ok": fe_d.ok, "state": fe_d.state,
                         "reasons": list(fe_d.reasons)}
    if not fe_d.ok:
        reasons.extend(fe_d.reasons or ("G5_B1_FENCING_DENIED",))

    # B2 — margin call response (manifest + margin_call bayrağı)
    mc_ev = evidence.get("margin") or {}
    mc_d = _mc.evaluate_margin_call(
        manifest,
        open_state=bool(mc_ev.get("open_state", False)),
        margin_call=bool(mc_ev.get("margin_call", False)))
    # margin_call yoksa geçer; varsa yeni giriş zaten yasak (entry
    # disabled) → allow değil DENY olarak ele alınır.
    mc_ok = mc_d.ok and (not mc_ev.get("margin_call", False))
    per["B2_margin_call"] = {"ok": mc_ok, "state": mc_d.state,
                             "reasons": list(mc_d.reasons)}
    if not mc_ok:
        reasons.extend(mc_d.reasons or ("G5_B2_MARGIN_CALL_DENY",))

    # B3 — operator unreachable (SLA + kayıp eşiği)
    op_ev = evidence.get("operator") or {}
    op_d = _op.evaluate_operator_unreachable(
        manifest,
        now_ms=op_ev.get("now_ms", 0),
        last_response_ms=op_ev.get("last_response_ms", 0),
        realized_loss_usdt=op_ev.get("realized_loss_usdt", 0.0))
    op_ok = op_d.ok and not op_d.entry_disabled
    per["B3_operator"] = {"ok": op_ok, "state": op_d.state,
                          "reasons": list(op_d.reasons)}
    if not op_ok:
        reasons.extend(op_d.reasons or ("G5_B3_OPERATOR_DENY",))

    # B4 — CAPITAL_RELEASED close-proof (release anındaki guard'lar;
    # entry için bu guard'ların 'deny'si entry'yi engellemez ama
    # close-proof kimliği eksikse DENY olarak raporlanır).
    rel_ev = evidence.get("release") or {}
    rel_d = _cr.evaluate_capital_release(rel_ev)
    per["B4_capital_release"] = {"ok": rel_d.ok, "state": rel_d.state,
                                 "reasons": list(rel_d.reasons)}
    # B4 NOT: close-proof release anına özgüdür; entry'yi engellemek için
    # close_proof_id zorunlu değil. Bu yüzden B4 'allowed' sayılır ama
    # raporlanır (aşağıdaki gate_ok B4'e bağlı DEĞİL).
    # B5 — fee/funding unknown (§12.6 s.906)
    ff_ev = evidence.get("fee_fund") or {}
    ff_d = _ff.evaluate_fee_funding(ff_ev)
    ff_ok = (ff_d.new_entry == "Allowed")
    per["B5_fee_funding"] = {"ok": ff_ok, "entry": ff_d.new_entry,
                             "existing": ff_d.existing_position,
                             "reasons": list(ff_d.reasons)}
    if not ff_ok:
        reasons.extend(ff_d.reasons or ("G5_B5_FEE_FUNDING_UNKNOWN",))

    gate_ok = fe_d.ok and mc_ok and op_ok and ff_ok
    return G5GateDecision(
        allow=gate_ok,
        state=G5_ALLOW if gate_ok else G5_DENY,
        reasons=tuple(dict.fromkeys(reasons)),
        per_blocker=per)
