"""canary_capital_release.py — §14.7 CAPITAL_RELEASED close-proof guard.

GÖREV 2026-12-23 (G5 kapatma planı, BÖLÜM B): risk_oms_integrity_matrix.json
gate_assessment.blocking_gaps #4 — "CAPITAL_RELEASED close-proof zinciri
(§14.7) kodda hiç yok".

Bu modül SAF KATMANDIR: ağ YOK, DB YOK, yan etki YOK, saat YOK. Yalnız
toplanmış KANIT girdilerini §14.7'nin altı guard'ına karşı değerlendirir ve
`CAPITAL_RELEASED` iznini (RELEASE_REQUESTED) ya da gerekçeli RED'ini
(RELEASE_BLOCKED) döndürür. Borsaya emir GÖNDERMEZ; yalnız karar verir.

Normatif kaynak: spec/inputs/SOURCE_2.10_IMMUTABLE.md §14.7 satır 1224-1237.

§14.7 `CAPITAL_RELEASED` requires all (satır 1230-1235):
  1. Exchange position amount is zero from fresh reconciliation.        (s.1230)
  2. All normal open entry/exit orders for cycle are terminal/absent
     with proof.                                                        (s.1231)
  3. All Algo open conditional orders linked to cycle are terminal/
     canceled with proof.                                               (s.1232)
  4. All fills/trades are reconciled and no late fill remains
     unresolved.                                                        (s.1233)
  5. No protection/orphan order can reopen exposure.                    (s.1234)
  6. OMS emitted close proof; RiskService accepted same idempotent
     release event and updated its reservation ledger.                  (s.1235)

Ayrıca §14.7 satır 1237: fee/funding geçmişi PROVISIONAL kalabilir; bu
durumda margin rezervi pozisyon ve emirler güvenle flat iken serbest
bırakılabilir, ancak PnL PROVISIONAL kalır; geçici POZİTİF PnL risk
bütçesini BÜYÜTEMEZ; geçici NEGATİF PnL ihtiyatlı biçimde risk bütçesini
azaltır. `capital_release` ile `pnl_finalization` ORTOGONALDIR (§14.2
region A/B, satır 1116-1144): sermaye bırakma PnL kesinleşmeden bitebilir.

Fail-closed ilke: kanıt alanı eksik/None/belirsizse guard GEÇMEZ (RED);
girdi eksiği "varsayılan olarak geçti" sayılmaz. Bir RED, hangi guard'ın
kaldığını listeleyen makine-okunur reason kodları döndürür.

Kullanım (salt değerlendirme; çağıran malikaneyi kendi saga'sında yürütür):
    d = evaluate_capital_release(evidence)
    if d.ok:  # tüm §14.7 guard'ları geçti → RELEASE_REQUESTED
        ...
"""
from dataclasses import dataclass, field
from typing import Tuple

# Reason kodları — §14.7 altı guard'ı (satır 1230-1235) + idempotency (s.1235)
CR_POSITION_NOT_FLAT = "CR_POSITION_NOT_FLAT"                  # guard 1
CR_POSITION_RECON_STALE = "CR_POSITION_RECON_STALE"            # guard 1
CR_NORMAL_ORDERS_UNRESOLVED = "CR_NORMAL_ORDERS_UNRESOLVED"    # guard 2
CR_ALGO_ORDERS_UNRESOLVED = "CR_ALGO_ORDERS_UNRESOLVED"        # guard 3
CR_LATE_FILL_UNRESOLVED = "CR_LATE_FILL_UNRESOLVED"            # guard 4
CR_ORPHAN_CAN_REOPEN = "CR_ORPHAN_CAN_REOPEN"                  # guard 5
CR_CLOSE_PROOF_MISSING = "CR_CLOSE_PROOF_MISSING"              # guard 6
CR_RISK_RELEASE_NOT_ACCEPTED = "CR_RISK_RELEASE_NOT_ACCEPTED"  # guard 6
CR_IDEMPOTENCY_KEY_MISSING = "CR_IDEMPOTENCY_KEY_MISSING"      # s.1235
CR_EVIDENCE_INCOMPLETE = "CR_EVIDENCE_INCOMPLETE"              # fail-closed

# Karar durumları (region A §14.2 satır 1116-1131 ile tutarlı)
RELEASE_REQUESTED = "RELEASE_REQUESTED"
RELEASE_BLOCKED = "RELEASE_BLOCKED"

# PnL bölgesi (region B §14.2 satır 1133-1144) etiketleri
PNL_PROVISIONAL = "PROVISIONAL"
PNL_FINAL = "PNL_FINAL"


@dataclass(frozen=True)
class CapitalReleaseDecision:
    ok: bool
    state: str                       # RELEASE_REQUESTED | RELEASE_BLOCKED
    reasons: Tuple[str, ...] = ()
    guard_results: dict = field(default_factory=dict)


def evaluate_capital_release(evidence: dict) -> CapitalReleaseDecision:
    """§14.7 altı guard'ı kanıt sözlüğüne karşı değerlendirir.

    Beklenen anahtarlar (hepsi fail-closed: eksik/None → red):
      position_amt_zero_fresh     : bool  — guard 1: taze mutabakattan
                                            pozisyon sıfır (s.1230)
      normal_orders_terminal_proof: bool  — guard 2: tüm normal entry/exit
                                            emirleri terminal/absent + kanıt
                                            (s.1231)
      algo_orders_terminal_proof  : bool  — guard 3: tüm Algo koşullu
                                            emirleri terminal/cancel + kanıt
                                            (s.1232)
      fills_reconciled_no_late    : bool  — guard 4: tüm fill'ler uzlaştı,
                                            çözümsüz geç fill yok (s.1233)
      no_orphan_can_reopen        : bool  — guard 5: yetim/koruma emri
                                            yeniden exposure açamaz (s.1234)
      close_proof_id              : str   — guard 6: OMS kapanış kanıtı
                                            kimliği (boş/None → RED) (s.1235)
      risk_release_accepted       : bool  — guard 6: RiskService aynı
                                            idempotent olayı kabul etti ve
                                            rezerv defterini güncelledi
                                            (s.1235)
      idempotency_key             : str   — §14.2 region A / §3.2: aynı
                                            reservation idempotency key
                                            (boş/None → RED)

    Dönüş: CapitalReleaseDecision(ok, state, reasons, guard_results).
    Ok=True YALNIZ tüm guard'lar açık True ve kimlikler doluysa.
    """
    if not isinstance(evidence, dict):
        return CapitalReleaseDecision(
            False, RELEASE_BLOCKED,
            reasons=(CR_EVIDENCE_INCOMPLETE,), guard_results={})

    position_flat = (evidence.get("position_amt_zero_fresh") is True)
    normal_ok = (evidence.get("normal_orders_terminal_proof") is True)
    algo_ok = (evidence.get("algo_orders_terminal_proof") is True)
    fills_ok = (evidence.get("fills_reconciled_no_late") is True)
    no_orphan = (evidence.get("no_orphan_can_reopen") is True)
    close_proof_id = evidence.get("close_proof_id")
    close_proof_ok = isinstance(close_proof_id, str) and bool(close_proof_id.strip())
    risk_accepted = (evidence.get("risk_release_accepted") is True)
    idem_key = evidence.get("idempotency_key")
    idem_ok = isinstance(idem_key, str) and bool(idem_key.strip())

    reasons = []
    if not position_flat:
        reasons.append(CR_POSITION_NOT_FLAT)
    if not normal_ok:
        reasons.append(CR_NORMAL_ORDERS_UNRESOLVED)
    if not algo_ok:
        reasons.append(CR_ALGO_ORDERS_UNRESOLVED)
    if not fills_ok:
        reasons.append(CR_LATE_FILL_UNRESOLVED)
    if not no_orphan:
        reasons.append(CR_ORPHAN_CAN_REOPEN)
    if not close_proof_ok:
        reasons.append(CR_CLOSE_PROOF_MISSING)
    if not risk_accepted:
        reasons.append(CR_RISK_RELEASE_NOT_ACCEPTED)
    if not idem_ok:
        reasons.append(CR_IDEMPOTENCY_KEY_MISSING)

    ok = not reasons
    return CapitalReleaseDecision(
        ok=ok,
        state=RELEASE_REQUESTED if ok else RELEASE_BLOCKED,
        reasons=tuple(reasons),
        guard_results={
            "g1_position_zero_fresh": position_flat,
            "g2_normal_orders_terminal_proof": normal_ok,
            "g3_algo_orders_terminal_proof": algo_ok,
            "g4_fills_reconciled_no_late": fills_ok,
            "g5_no_orphan_can_reopen": no_orphan,
            "g6_close_proof": close_proof_ok,
            "g6_risk_release_accepted": risk_accepted,
            "idempotency_key_present": idem_ok,
        },
    )


def pnl_provisional_allows_capital_release(pnl_state: str) -> bool:
    """§14.7 satır 1237 + §8.5 satır 623-629 + region A/B (s.1116-1144):
    fee/funding geçmişi PROVISIONAL kalsa bile margin rezervi pozisyon ve
    emirler güvenle flat iken serbest bırakılabilir. Bu fonksiyon yalnız
    'sermaye bırakma PnL-finalizasyonundan bağımsızdır' kuralını taşır:
    PROVISIONAL → True (bırakma engellenmez), PNL_FINAL → True,
    bilinmeyen/etiket dışı değer → False (fail-closed)."""
    if pnl_state == PNL_PROVISIONAL:
        return True
    if pnl_state == PNL_FINAL:
        return True
    return False


def provisional_positive_pnl_creditable(pnl_state: str) -> bool:
    """§14.7 satır 1237 + §8.5 satır 629: PROVISIONAL POZİTİF PnL risk
    bütçesini BÜYÜTEMEZ. Yalnız PNL_FINAL'de olumlu kredi (True); PROVISIONAL
    ve bilinmeyen → False (fail-closed)."""
    return pnl_state == PNL_FINAL
