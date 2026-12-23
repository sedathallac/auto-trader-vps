"""canary_operator_policy.py — §3.8/§17.2 A8 operatör-yanıt-yok sayısal
politika doğrulayıcı (G5-B3).

GÖREV 2026-12-23 (G5 kapatma planı, BÖLÜM B): risk_oms_integrity_matrix.json
gate_assessment.blocking_gaps #3 — "A8 operatör-yanıt-yok sayısal politikası
kodda yok".

Bu modül SAF KATMANDIR: ağ YOK, DB YOK, yan etki YOK, saat YOK (zaman
parametre olarak alınır). Yalnız manifest doğrular ve toplanmış girdilere
göre karar döndürür. Borsaya emir GÖNDERMEZ; yalnız karar verir.

Normatif kaynak: spec/inputs/SOURCE_2.10_IMMUTABLE.md
  §3.8 satır 347: "Operatör yanıt vermezse sistem risk büyütmez; entry
    disabled kalır, exchange-side protection izlenir ve önceden
    belirlenmiş acil durum prosedürü uygulanır. Watchdog kendi başına
    trade key ile emir göndermez."
  §17.2 satır 1349: "Operatörün yanıtsız kalma süresi preregister edilir;
    otomatik risk artırma hiçbir zaman fallback değildir."
  §12.1 satır 830: "Watchdog heartbeat taze, ENTRY_DISABLED latch yok mu?"
  §20.5 satır 1964: pilot sınırları kilitli; operatör onayı olmadan
    artırılmaz.
  Manifest satır 1778-1779: operator_response_sla_seconds: REQUIRED,
    alarm_escalation_sequence: REQUIRED.

SAYISAL ALANLAR operatör manifestindedir (REQUIRED):
  operator_unreachable_policy.max_accepted_loss_usdt,
  operator_unreachable_policy.treat_as,
  operator_response_sla_seconds,
  alarm_escalation_sequence.
Bu modül değer UYDURMAZ; eksik/geçersiz → fail-closed (ValueError/red).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Tuple

# Karar durumları
SLA_OK = "SLA_OK"
SLA_BREACHED = "SLA_BREACHED"
LOSS_THRESHOLD_BREACHED = "LOSS_THRESHOLD_BREACHED"

# Neden kodları
OP_MANIFEST_INVALID = "OP_MANIFEST_INVALID"
OP_SLA_BREACH = "OP_SLA_BREACH"
OP_LOSS_THRESHOLD_BREACH = "OP_LOSS_THRESHOLD_BREACH"
OP_RISK_INCREASE_FORBIDDEN = "OP_RISK_INCREASE_FORBIDDEN"

REQUIRED_OPERATOR_POLICY_FIELDS = (
    "max_accepted_loss_usdt",
    "treat_as",
)
REQUIRED_MANIFEST_TOP_FIELDS = (
    "operator_response_sla_seconds",
    "alarm_escalation_sequence",
)


@dataclass(frozen=True)
class PolicyCheck:
    ok: bool
    reasons: Tuple[str, ...] = ()
    detail: dict = field(default_factory=dict)


@dataclass(frozen=True)
class UnreachableDecision:
    ok: bool
    state: str
    entry_disabled: bool
    risk_increase_allowed: bool = False
    reasons: Tuple[str, ...] = ()
    detail: dict = field(default_factory=dict)


def validate_operator_unreachable_policy(manifest: dict) -> PolicyCheck:
    """Manifest'in operator_unreachable_policy alt şemasını doğrular.

    Zorunlu:
      - manifest.operator_response_sla_seconds: pozitif int (saniye)
      - manifest.alarm_escalation_sequence: boş olmayan list[str]
      - manifest.operator_unreachable_policy.max_accepted_loss_usdt:
        pozitif sayı (int/float, bool değil)
      - manifest.operator_unreachable_policy.treat_as: boş olmayan str
    Eksik/geçersiz → PolicyCheck(ok=False, reasons).
    Sayı UYDURULMAZ; operatör alanı boşsa doğrulama RED.
    """
    if not isinstance(manifest, dict):
        return PolicyCheck(False, reasons=(OP_MANIFEST_INVALID,))
    reasons = []
    for f in REQUIRED_MANIFEST_TOP_FIELDS:
        if f not in manifest or manifest[f] in (None, "", []):
            reasons.append(f"{OP_MANIFEST_INVALID}:{f}")
    sla = manifest.get("operator_response_sla_seconds")
    if not (isinstance(sla, int) and not isinstance(sla, bool) and sla > 0):
        reasons.append(f"{OP_MANIFEST_INVALID}:operator_response_sla_seconds")
    seq = manifest.get("alarm_escalation_sequence")
    if not (isinstance(seq, list) and seq
            and all(isinstance(x, str) and x.strip() for x in seq)):
        reasons.append(f"{OP_MANIFEST_INVALID}:alarm_escalation_sequence")
    pol = manifest.get("operator_unreachable_policy")
    if not isinstance(pol, dict):
        reasons.append(f"{OP_MANIFEST_INVALID}:operator_unreachable_policy")
    else:
        for f in REQUIRED_OPERATOR_POLICY_FIELDS:
            if f not in pol or pol[f] in (None, ""):
                reasons.append(f"{OP_MANIFEST_INVALID}:{f}")
        mal = pol.get("max_accepted_loss_usdt")
        if not (isinstance(mal, (int, float)) and not isinstance(mal, bool)
                and mal > 0):
            reasons.append(f"{OP_MANIFEST_INVALID}:max_accepted_loss_usdt")
        ta = pol.get("treat_as")
        if not (isinstance(ta, str) and ta.strip()):
            reasons.append(f"{OP_MANIFEST_INVALID}:treat_as")
    return PolicyCheck(ok=(not reasons),
                       reasons=tuple(dict.fromkeys(reasons)),
                       detail={"manifest_keys_checked":
                               list(REQUIRED_MANIFEST_TOP_FIELDS)})


def on_operator_unreachable(now_ms: int, last_response_ms: int,
                            manifest: dict) -> UnreachableDecision:
    """§3.8 satır 347 + §17.2 satır 1349: operatör yanıt vermezse sistem
    risk BÜYÜTMEZ; entry disabled kalır.

    SLA = manifest.operator_response_sla_seconds × 1000 ms.
    now - last_response > SLA → SLA_BREACHED (entry_disabled=True,
    risk_increase_allowed=False). Aksi halde SLA_OK (entry_disabled=False).
    Manifest geçersiz → fail-closed: entry_disabled=True, risk artırma YOK.
    """
    check = validate_operator_unreachable_policy(manifest)
    ok = check.ok
    if not ok:
        return UnreachableDecision(
            ok=False, state=SLA_BREACHED, entry_disabled=True,
            risk_increase_allowed=False, reasons=check.reasons)
    if not isinstance(now_ms, int) or not isinstance(last_response_ms, int):
        raise ValueError("now_ms ve last_response_ms int olmalı")
    sla_ms = manifest["operator_response_sla_seconds"] * 1000
    elapsed = now_ms - last_response_ms
    if elapsed > sla_ms:
        return UnreachableDecision(
            ok=True, state=SLA_BREACHED, entry_disabled=True,
            risk_increase_allowed=False,
            reasons=(OP_SLA_BREACH,),
            detail={"elapsed_ms": elapsed, "sla_ms": sla_ms})
    return UnreachableDecision(
        ok=True, state=SLA_OK, entry_disabled=False,
        risk_increase_allowed=False,
        detail={"elapsed_ms": elapsed, "sla_ms": sla_ms})


def loss_threshold_breach(realized_loss_usdt, manifest: dict) -> bool:
    """§3.8 + §20.5: max_accepted_loss_usdt eşiği aşıldı mı?

    Eşik manifest.operator_unreachable_policy.max_accepted_loss_usdt.
    Aşım (gerçekleşen kayıp > eşik) → True (entry kilitli kalmalı,
    exchange-side protection izlenir). Manifest geçersiz veya değer
    sayı değilse → True (fail-closed: güvenli tarafta kal)."""
    ok = validate_operator_unreachable_policy(manifest).ok
    if not ok:
        return True
    if not isinstance(realized_loss_usdt, (int, float)) \
            or isinstance(realized_loss_usdt, bool):
        return True
    threshold = manifest["operator_unreachable_policy"][
        "max_accepted_loss_usdt"]
    return realized_loss_usdt > threshold


def evaluate_operator_unreachable(manifest: dict, *, now_ms: int,
                                  last_response_ms: int,
                                  realized_loss_usdt=0.0
                                  ) -> UnreachableDecision:
    """Birleşik kapı: SLA + kayıp eşiği."""
    base = on_operator_unreachable(now_ms, last_response_ms, manifest)
    if not base.ok:
        return base
    if loss_threshold_breach(realized_loss_usdt, manifest):
        return UnreachableDecision(
            ok=True, state=LOSS_THRESHOLD_BREACHED, entry_disabled=True,
            risk_increase_allowed=False,
            reasons=base.reasons + (OP_LOSS_THRESHOLD_BREACH,),
            detail={**base.detail, "realized_loss_usdt": realized_loss_usdt})
    return base
