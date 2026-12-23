"""canary_oms_fencing.py — §3.6 OMS leader fencing / epoch
karar katmanı (G5-B1).

GÖREV 2026-12-23 (G5 kapatma planı, BÖLÜM B): risk_oms_integrity_matrix.json
gate_assessment.blocking_gaps #1 — "epoch/lease fencing (R-03 yarısı) —
kilit kaybı sonrası havadaki emrin geçersiz kılınması".

Bu modül SAF KATMANDIR: ağ YOK, DB YOK, yan etki YOK, saat YOK.
Yalnız toplanmış KANIT girdilerini ve sayısal parametreleri değerlendirir;
`ACTIVE_EPOCH` / `PERMIT_ACCEPTED` / `SIGNER_DENIED` kararını döndürür.
Borsaya emir GÖNDERMEZ; yalnız karar verir.

Normatif kaynak: spec/inputs/SOURCE_2.10_IMMUTABLE.md
  §3.6 satır 319-323: "Aynı hesap için aynı anda yalnızca bir OMS signer
    lideri olabilir. Tek hostta process lock + PID/start identity +
    monoton epoch; çok hostta consensus/lease ve eski liderin kesin
    fencing'i gerekir. Eski leader'ın lease süresi dolmuş olsa bile yeni
    epoch geçerli hale gelmeden signer emir gönderemez."
  §3.4 satır 305: fencing_epoch: REQUIRED (mesaj zarfı)
  §3.3 satır 285,287: RiskPermit "monotonic fencing epoch taşır";
    "OMS gönderim öncesi ... fencing epoch ... tekrar doğrular.
    Parametre değişmiş, permit süresi dolmuş veya exposure değişmişse
    emir gönderilmez; yeni permit gerekir."
  §12.1 satır 829: "OMS leader fencing epoch geçerli mi?"
  §23.2 satır 2073: fencing REQ testi

SAYISAL/POLİTİKA ALANLARI operatör manifestindedir (REQUIRED):
  oms_fencing_method, leader_lease_ttl_ms, fencing_epoch_source.
  Bu modül değer UYDURMAZ; eksik/geçersiz manifest → fail-closed.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Tuple

# Karar durumları
EPOCH_ACCEPTED = "EPOCH_ACCEPTED"
EPOCH_STALE = "EPOCH_STALE"
SIGNER_DENIED = "SIGNER_DENIED"
SIGNER_ALLOWED = "SIGNER_ALLOWED"

# Neden kodları
FE_MANIFEST_INVALID = "FE_MANIFEST_INVALID"
FE_EPOCH_NOT_MONOTONIC = "FE_EPOCH_NOT_MONOTONIC"
FE_EPOCH_MISSING = "FE_EPOCH_MISSING"
FE_PERMIT_EPOCH_MISMATCH = "FE_PERMIT_EPOCH_MISMATCH"
FE_PERMIT_EPOCH_MISSING = "FE_PERMIT_EPOCH_MISSING"
FE_LEASE_EXPIRED_NO_NEW_EPOCH = "FE_LEASE_EXPIRED_NO_NEW_EPOCH"
FE_LEASE_EXPIRED_FENCED = "FE_LEASE_EXPIRED_FENCED"
FE_ACTIVE_EPOCH_MISSING = "FE_ACTIVE_EPOCH_MISSING"
FE_LEASE_TTL_INVALID = "FE_LEASE_TTL_INVALID"

# Manifest REQUIRED alanları (§3.4/§3.6 + manifest s.1765-1766)
REQUIRED_FENCING_MANIFEST_FIELDS = (
    "oms_fencing_method",
    "leader_lease_ttl_ms",
    "fencing_epoch_source",
)


@dataclass(frozen=True)
class FencingDecision:
    ok: bool
    state: str
    reasons: Tuple[str, ...] = ()
    detail: dict = field(default_factory=dict)


def validate_fencing_manifest(manifest: dict) -> Tuple[bool, Tuple[str, ...]]:
    """Manifest'in fencing için REQUIRED alanlarını doğrular.

    Sayı UYDURMAZ: leader_lease_ttl_ms pozitif int olmalı; oms_fencing_method
    ve fencing_epoch_source boş olmayan str olmalı. Eksik/geçersiz → (False,
    reasons). Tümü geçerli → (True, ()).
    """
    reasons = []
    if not isinstance(manifest, dict):
        return False, (FE_MANIFEST_INVALID,)
    for f in REQUIRED_FENCING_MANIFEST_FIELDS:
        if f not in manifest or manifest[f] in (None, ""):
            reasons.append(f"{FE_MANIFEST_INVALID}:{f}")
    ttl = manifest.get("leader_lease_ttl_ms")
    if not (isinstance(ttl, int) and not isinstance(ttl, bool) and ttl > 0):
        reasons.append(FE_LEASE_TTL_INVALID)
    for f in ("oms_fencing_method", "fencing_epoch_source"):
        v = manifest.get(f)
        if not (isinstance(v, str) and v.strip()):
            reasons.append(f"{FE_MANIFEST_INVALID}:{f}")
    return (not reasons), tuple(dict.fromkeys(reasons))


def check_epoch_monotonic(prev_epoch, new_epoch) -> FencingDecision:
    """Monoton artan epoch kuralı (§3.6): yeni epoch önceki epoch'tan
    KESİN büyük olmalı (eşit veya küçük → stale/red). Eksik → red."""
    if not isinstance(prev_epoch, int) or not isinstance(new_epoch, int):
        return FencingDecision(False, EPOCH_STALE,
                               reasons=(FE_EPOCH_MISSING,))
    if new_epoch <= prev_epoch:
        return FencingDecision(False, EPOCH_STALE,
                               reasons=(FE_EPOCH_NOT_MONOTONIC,))
    return FencingDecision(True, EPOCH_ACCEPTED)


def check_permit_epoch(permit_epoch, active_epoch) -> bool:
    """§3.3 satır 287: OMS gönderim öncesi permit fencing epoch'unu
    aktif epoch ile karşılaştırır. Eşleşme zorunlu; eksik/uyumsuz → False
    (fail-closed)."""
    if not isinstance(permit_epoch, int) or not isinstance(active_epoch, int):
        return False
    return permit_epoch == active_epoch


def permit_epoch_decision(permit_epoch, active_epoch) -> FencingDecision:
    """check_permit_epoch'un gerekçeli hali."""
    if not isinstance(permit_epoch, int):
        return FencingDecision(False, EPOCH_STALE,
                               reasons=(FE_PERMIT_EPOCH_MISSING,))
    if not isinstance(active_epoch, int):
        return FencingDecision(False, EPOCH_STALE,
                               reasons=(FE_ACTIVE_EPOCH_MISSING,))
    if permit_epoch != active_epoch:
        return FencingDecision(False, EPOCH_STALE,
                               reasons=(FE_PERMIT_EPOCH_MISMATCH,),
                               detail={"permit_epoch": permit_epoch,
                                       "active_epoch": active_epoch})
    return FencingDecision(True, EPOCH_ACCEPTED)


def stale_leader_cannot_sign(lease_expired: bool,
                             new_epoch_active: bool) -> bool:
    """§3.6 satır 321: "Eski leader'ın lease süresi dolmuş olsa bile yeni
    epoch geçerli hale gelmeden signer emir gönderemez."

    Bu fonksiyon bir GÜVENLİK SORUSUDUR: stale lider sign edebilir mi?
    Dönüş True → eski lider imzalayamaz (deny bekleniyor); False → şu anda
    eski lider değil (taze lease sahibi) ya da yeni epoch zaten aktif
    (yani bu lider artık 'eski' değildir).

    Mantık:
      - lease_expired False → bu lider hâlâ lease sahibi; sorusu geçersiz
        (False: 'stale leader' değil).
      - lease_expired True ve new_epoch_active False → ESKİ lider imzalayamaz
        (True: fence uygulanmalı).
      - lease_expired True ve new_epoch_active True → yeni epoch aktif;
        eski lider imzalayamaz (True) — ancak asıl ayrım yeni epoch'un
        hangi signer'da olduğudur. Bu sorgu yalnız 'stale leader sign
        edebilir mi' evet/hayırını verir; her iki halde de True döner.
    """
    if not lease_expired:
        return False
    return True


def signer_submit(epoch, active_epoch, lease_valid: bool) -> FencingDecision:
    """§3.6 satır 321 + §3.3 satır 287: signer emir gönderim kararı.

    Emir gönderilebilir (SIGNER_ALLOWED) YALNIZ:
      - lease geçerli (lease_valid is True),
      - epoch aktif epoch'a eşit (check_permit_epoch),
      - epoch/active_epoch int.
    Aksi halde SIGNER_DENIED (fail-closed).
    """
    reasons = []
    if not (lease_valid is True):
        reasons.append(FE_LEASE_EXPIRED_NO_NEW_EPOCH)
    if not isinstance(epoch, int):
        reasons.append(FE_PERMIT_EPOCH_MISSING)
    if not isinstance(active_epoch, int):
        reasons.append(FE_ACTIVE_EPOCH_MISSING)
    if isinstance(epoch, int) and isinstance(active_epoch, int) \
            and epoch != active_epoch:
        reasons.append(FE_PERMIT_EPOCH_MISMATCH)
    if reasons:
        return FencingDecision(False, SIGNER_DENIED,
                               reasons=tuple(dict.fromkeys(reasons)),
                               detail={"epoch": epoch,
                                       "active_epoch": active_epoch,
                                       "lease_valid": lease_valid})
    return FencingDecision(True, SIGNER_ALLOWED,
                           detail={"epoch": epoch,
                                   "active_epoch": active_epoch})


def evaluate_signer_gate(manifest: dict, *, permit_epoch, active_epoch,
                         lease_valid: bool) -> FencingDecision:
    """Tek birleşik kapı: manifest doğrulama + signer_submit.

    Manifest eksik/geçersiz → SIGNER_DENIED (fail-closed). Manifest geçerli
    olsa bile signer_submit gerekçeleri belirleyicidir.
    """
    ok, mreasons = validate_fencing_manifest(manifest)
    if not ok:
        return FencingDecision(False, SIGNER_DENIED, reasons=mreasons)
    return signer_submit(permit_epoch, active_epoch, lease_valid)
