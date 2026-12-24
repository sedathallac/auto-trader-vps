"""canary_margin_call_response.py — §14.1/§14.2/§12.6 MARGIN_CALL response
merdiveni (G5-B2).

GÖREV 2026-12-23 (G5 kapatma planı, BÖLÜM B): risk_oms_integrity_matrix.json
gate_assessment.blocking_gaps #2 — "üretim margin_call_response merdiveni
(A3)".

Bu modül SAF KATMANDIR: ağ YOK, DB YOK, yan etki YOK, saat YOK (zaman
parametre olarak alınır). Yalnız toplanmış KANIT girdilerini değerlendirir
ve sonraki eylemi (RETRY / EMERGENCY_REDUCTION / PROTECTION_FAILED /
DONE) döndürür. Borsaya emir GÖNDERMEZ; yalnız karar verir.

Normatif kaynak: spec/inputs/SOURCE_2.10_IMMUTABLE.md
  §12.6 satır 910: "MARGIN_CALL | Disabled | Emergency risk reduction;
    no auto top-up"
  §14.1 satır 1056: MARGIN_CALL_RESPONSE tanımı
  §14.2 satır 1102: "any open state | margin call | MARGIN_CALL_RESPONSE
    | Disable entry, immediate risk review"
  §14.2 satır 1109-1111:
    "MARGIN_CALL_RESPONSE | risk-reduction order accepted |
       EMERGENCY_REDUCTION | Accepted is not filled; ..."
    "MARGIN_CALL_RESPONSE | reduce succeeds |
       CLOSE_PARTIAL / CLOSED_PENDING_RECON"
    "MARGIN_CALL_RESPONSE | reduce rejected/overloaded |
       PROTECTION_FAILED or degraded escalation | No assumption..."
  §14.6 satır 1220: reduce-only emirler reddedilebilir; otomatik margin
    top-up YOK; red → latch kalır + operatör UI prosedürü acil eskalasyon.
  §12.2 satır 854: (stres modeli bağı)

SAYISAL ALANLAR operatör manifestindedir (REQUIRED):
  margin_call_response.max_attempts, retry_interval_ms, total_deadline_ms,
  exhaustion_target. Bu modül değer UYDURMAZ; eksik/geçersiz → fail-closed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Optional, Tuple

# Eylem türleri (saf karar sonuçları)
ACTION_RETRY = "RETRY"
ACTION_EXHAUSTED = "EXHAUSTED"
ACTION_DONE = "DONE"
ACTION_PROTECTION_FAILED = "PROTECTION_FAILED"

# Hop durumları (§14.2 satır 1109-1111)
STATE_MARGIN_CALL_RESPONSE = "MARGIN_CALL_RESPONSE"
STATE_EMERGENCY_REDUCTION = "EMERGENCY_REDUCTION"
STATE_PROTECTION_FAILED = "PROTECTION_FAILED"
STATE_CLOSE_PARTIAL = "CLOSE_PARTIAL"
STATE_CLOSED_PENDING_RECON = "CLOSED_PENDING_RECON"

# Neden kodları
MC_MANIFEST_INVALID = "MC_MANIFEST_INVALID"
MC_NOT_MARGIN_CALL = "MC_NOT_MARGIN_CALL"
MC_ATTEMPTS_EXHAUSTED = "MC_ATTEMPTS_EXHAUSTED"
MC_DEADLINE_EXCEEDED = "MC_DEADLINE_EXCEEDED"
MC_REDUCE_ACCEPTED = "MC_REDUCE_ACCEPTED"
MC_REDUCE_REJECTED = "MC_REDUCE_REJECTED"
MC_REDUCE_UNKNOWN = "MC_REDUCE_UNKNOWN"
MC_REDUCE_FILLED = "MC_REDUCE_FILLED"

REQUIRED_MARGIN_CALL_FIELDS = (
    "max_attempts", "retry_interval_ms", "total_deadline_ms",
    "exhaustion_target",
)


@dataclass(frozen=True)
class MarginCallDecision:
    ok: bool
    next_action: str
    state: str
    reasons: Tuple[str, ...] = ()
    detail: dict = field(default_factory=dict)


def validate_margin_call_manifest(
        manifest: dict) -> Tuple[bool, Tuple[str, ...]]:
    """Manifest'in margin_call_response alt şemasını doğrular (REQUIRED).

    max_attempts (pozitif int), retry_interval_ms (pozitif int),
    total_deadline_ms (pozitif int), exhaustion_target (boş olmayan str).
    Eksik/geçersiz → (False, reasons). Sayı UYDURULMAZ.
    """
    if not isinstance(manifest, dict):
        return False, (MC_MANIFEST_INVALID,)
    mc = manifest.get("margin_call_response")
    if not isinstance(mc, dict):
        return False, (f"{MC_MANIFEST_INVALID}:margin_call_response",)
    reasons = []
    for f in REQUIRED_MARGIN_CALL_FIELDS:
        if f not in mc or mc[f] in (None, ""):
            reasons.append(f"{MC_MANIFEST_INVALID}:{f}")
    for f in ("max_attempts", "retry_interval_ms", "total_deadline_ms"):
        v = mc.get(f)
        if not (isinstance(v, int) and not isinstance(v, bool) and v > 0):
            reasons.append(f"{MC_MANIFEST_INVALID}:{f}")
    if not (isinstance(mc.get("exhaustion_target"), str)
            and mc["exhaustion_target"].strip()):
        reasons.append(f"{MC_MANIFEST_INVALID}:exhaustion_target")
    return (not reasons), tuple(dict.fromkeys(reasons))


class MarginCallResponder:
    """§14.2 MARGIN_CALL_RESPONSE merdiveni (saf durum makinesi).

    Durum: open state + margin call → MARGIN_CALL_RESPONSE, entry disabled.
    Her `next_action(now_ms)` çağrısı, henüz gönderilmemiş bir reduce-only
    risk-azaltma denemesi için RETRY kuralı ya da tükenme kararı verir.
    Deneme sonuçları `on_reduce_accepted/rejected/filled` ile işlenir.
    Zaman anı dışarıdan verilir (saat YOK).
    """

    def __init__(self, max_attempts: int, retry_interval_ms: int,
                 total_deadline_ms: int):
        if not (isinstance(max_attempts, int) and max_attempts > 0):
            raise ValueError("max_attempts pozitif int olmalı")
        if not (isinstance(retry_interval_ms, int)
                and retry_interval_ms > 0):
            raise ValueError("retry_interval_ms pozitif int olmalı")
        if not (isinstance(total_deadline_ms, int)
                and total_deadline_ms > 0):
            raise ValueError("total_deadline_ms pozitif int olmalı")
        self.max_attempts = max_attempts
        self.retry_interval_ms = retry_interval_ms
        self.total_deadline_ms = total_deadline_ms
        self.state = STATE_MARGIN_CALL_RESPONSE
        self.entry_disabled = True
        self.attempts = 0
        self.started_ms: Optional[int] = None
        self.last_attempt_ms: Optional[int] = None
        self.terminal = False

    def on_margin_call(self, now_ms: int) -> MarginCallDecision:
        """§14.2 satır 1102: herhangi bir açık durumda margin call →
        MARGIN_CALL_RESPONSE, entry disabled."""
        if not isinstance(now_ms, int):
            raise ValueError("now_ms int olmalı")
        if self.started_ms is None:
            self.started_ms = now_ms
        self.state = STATE_MARGIN_CALL_RESPONSE
        self.entry_disabled = True
        return MarginCallDecision(
            ok=True, next_action=self._next_action(now_ms),
            state=self.state, reasons=(),
            detail={"entry_disabled": True})

    def next_action(self, now_ms: int) -> str:
        """Şu anda hangi eylem (RETRY / EXHAUSTED / DONE / PROTECTION_FAILED)
        bekleniyor?"""
        if not isinstance(now_ms, int):
            raise ValueError("now_ms int olmalı")
        return self._next_action(now_ms)

    def _next_action(self, now_ms: int) -> str:
        if self.terminal:
            if self.state == STATE_PROTECTION_FAILED:
                return ACTION_PROTECTION_FAILED
            return ACTION_DONE
        if self.started_ms is not None \
                and now_ms - self.started_ms > self.total_deadline_ms:
            return ACTION_EXHAUSTED
        if self.attempts >= self.max_attempts:
            return ACTION_EXHAUSTED
        if self.last_attempt_ms is not None \
                and now_ms - self.last_attempt_ms \
                < self.retry_interval_ms:
            return ACTION_DONE
        return ACTION_RETRY

    def record_attempt(self, now_ms: int) -> None:
        """Bir reduce-only denemesi GÖNDERİLDİğini kaydeder (emir
        gönderilmiyor; sadece sayaç/zaman)."""
        self.attempts += 1
        self.last_attempt_ms = now_ms

    def on_reduce_accepted(self) -> MarginCallDecision:
        """§14.2 satır 1109: risk-reduction emri kabul → EMERGENCY_REDUCTION.
        'Accepted is not filled' — dolum beklenir."""
        self.state = STATE_EMERGENCY_REDUCTION
        return MarginCallDecision(ok=True, next_action=ACTION_DONE,
                                  state=self.state,
                                  reasons=(MC_REDUCE_ACCEPTED,))

    def on_reduce_rejected(self) -> MarginCallDecision:
        """§14.2 satır 1111 + §14.6 satır 1220: red/overload →
        PROTECTION_FAILED (veya degraded escalation); kapatma garantisi YOK;
        latch kalır; operatör UI prosedürü acil eskalasyon."""
        self.state = STATE_PROTECTION_FAILED
        self.terminal = True
        return MarginCallDecision(
            ok=False, next_action=ACTION_PROTECTION_FAILED,
            state=self.state,
            reasons=(MC_REDUCE_REJECTED,),
            detail={"manual_escalation": True})

    def on_reduce_filled(self, partial: bool) -> MarginCallDecision:
        """§14.2 satır 1110: reduce başarılı → CLOSE_PARTIAL (kalan varsa)
        veya CLOSED_PENDING_RECON (tam kapandı, mutabakat beklenir)."""
        if partial:
            self.state = STATE_CLOSE_PARTIAL
        else:
            self.state = STATE_CLOSED_PENDING_RECON
            self.terminal = True
        return MarginCallDecision(ok=True, next_action=ACTION_DONE,
                                  state=self.state,
                                  reasons=(MC_REDUCE_FILLED,),
                                  detail={"partial": partial})


def evaluate_margin_call(manifest: dict, *, open_state: bool,
                         margin_call: bool) -> MarginCallDecision:
    """Birleşik kapı: manifest doğrulama + margin call varlığı.

    Manifest eksik/geçersiz → fail-closed. Margin call yoksa 'not
    triggered' döner (ok=True, state=STATE_MARGIN_CALL_RESPONSE değil).
    """
    ok, mreasons = validate_margin_call_manifest(manifest)
    if not ok:
        return MarginCallDecision(False, ACTION_PROTECTION_FAILED,
                                  STATE_PROTECTION_FAILED, reasons=mreasons)
    if not margin_call:
        return MarginCallDecision(True, ACTION_DONE,
                                  state="NO_MARGIN_CALL",
                                  reasons=(MC_NOT_MARGIN_CALL,))
    return MarginCallDecision(
        True, ACTION_RETRY, STATE_MARGIN_CALL_RESPONSE,
        detail={"open_state": bool(open_state),
                "entry_disabled": True})
