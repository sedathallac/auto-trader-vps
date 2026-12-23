"""canary_fee_funding_gate.py — §12.6 satır 6 fee/funding-unknown fail-closed.

GÖREV 2026-12-23 (G5 kapatma planı, BÖLÜM B): risk_oms_integrity_matrix.json
gate_assessment.blocking_gaps #5 — "fee/funding-unknown fail-closed
politikası (§12.6 satır 6) testi/süreci yok".

Normatif kaynak: spec/inputs/SOURCE_2.10_IMMUTABLE.md

  §12.6 fail-closed matrisi, satır 906:
      | Fee/funding unknown | Disabled affected symbol |
      | Continue protected management; conservative reserve |

  §12.1 pre-trade kontrolü, satır 833:
      "- Fee tier, feeBurn state ve funding input biliniyor mu?"

  §8.1 satır 589/591: sabit komisyon oranı kod içine GÖMÜLMEZ;
      `/fapi/v1/commissionRate` okunur.

  §8.2 satır 595: feeBurn beklenen `false` değilse entry kapalı kalır ve
      operatör müdahalesi istenir.

  §8.6 satır 633-635: funding belirsizse güvenli stres üst sınırı sembolün
      exchange cap/floor veya doğrulanmış tarihsel extreme bandından alınır;
      bunlar bulunamazsa sabit sayı uydurulmaz, entry ilgili sembolde
      kapatılır.

  §11.7 satır 810: ReservedEquity = IsolatedInitialMargin + FeeReserve +
      FundingReserve + ExecutionRiskBuffer.

Bu modül SAF KATMANDIR: ağ YOK, DB YOK, saat YOK, sabit ücret/funding
sayısı YOK. Yalnız KANIT durumunu §12.6 satır 6'nın iki koluna çevirir:
  - New entry: bilinmeyen varsa "Disabled" (affected symbol)
  - Existing position: "Continue protected management; conservative reserve"

Sayısal rezerv, çağıranın verdiği doğrulanmış üst-sınır oranlardan HESAPLANIR;
üst sınır yoksa None döner (fail-closed; sabit sayı üretilmez).
"""
import math
from dataclasses import dataclass, field
from typing import Optional, Tuple

# Reason kodları (§12.6 satır 906 + §12.1 s.833 + §8.2 s.595 + §8.6 s.635)
FF_FEE_TIER_UNKNOWN = "FF_FEE_TIER_UNKNOWN"
FF_FEE_BURN_NOT_FALSE = "FF_FEE_BURN_NOT_FALSE"
FF_FUNDING_INPUT_UNKNOWN = "FF_FUNDING_INPUT_UNKNOWN"
FF_FUNDING_BOUND_UNKNOWN = "FF_FUNDING_BOUND_UNKNOWN"
FF_CONSERVATIVE_RESERVE_UNAVAILABLE = "FF_CONSERVATIVE_RESERVE_UNAVAILABLE"
FF_EVIDENCE_INCOMPLETE = "FF_EVIDENCE_INCOMPLETE"

# §12.6 satır 906 iki kol
NEW_ENTRY_DISABLED = "Disabled"
NEW_ENTRY_ALLOWED = "Allowed"
EXISTING_CONTINUE_PROTECTED = (
    "Continue protected management; conservative reserve")


@dataclass(frozen=True)
class FeeFundingDecision:
    """§12.6 satır 6 kararı — iki kol + makine-okunur nedenler + rezerv."""
    new_entry: str                         # Disabled | Allowed
    existing_position: str                 # §12.6 satır 906 metni
    affected_symbol: bool                  # bilinmeyen bu sembolü etkiliyor mu
    conservative_reserve_usdt: Optional[float]
    reasons: Tuple[str, ...] = ()
    audit: dict = field(default_factory=dict)

    @property
    def new_entry_disabled(self) -> bool:
        return self.new_entry == NEW_ENTRY_DISABLED


def _positive_finite(x) -> bool:
    """Pozitif, sonsuz-olmayan sayı mı (bool dışlanır)."""
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return False
    return math.isfinite(x) and x > 0.0


def _fee_known(evidence: dict) -> bool:
    """Fee biliniyor mu: fee tier bilgisi + feeBurn kesin false (§12.1 s.833,
    §8.2 s.595). feeBurn True ya da bilinmiyorsa → bilinmiyor sayılmaz;
    burada 'known' yalnız feeBurn == False ve tier bilgisi açıkça var ise."""
    fee_tier = evidence.get("fee_tier_bps")
    fee_burn = evidence.get("fee_burn")
    # feeBurn beklenen false (§8.2 s.595) — False değilse entry kapalı.
    if fee_burn is not False:
        return False
    # fee tier: iki taraflı oran (maker/taker) pozitif sonlu sayı olmalı.
    if isinstance(fee_tier, dict):
        maker = fee_tier.get("maker")
        taker = fee_tier.get("taker")
        return _positive_finite(maker) and _positive_finite(taker)
    return False


def _funding_known(evidence: dict) -> bool:
    """Funding input biliniyor mu (§12.1 s.833): current rate + next funding
    time + interval/cap/floor bandı eksiksiz ve sonlu olmalı."""
    funding = evidence.get("funding")
    if not isinstance(funding, dict):
        return False
    rate = funding.get("current_rate")
    next_ts = funding.get("next_funding_time_ms")
    interval = funding.get("interval_ms")
    cap = funding.get("cap")
    floor = funding.get("floor")
    rate_ok = (isinstance(rate, (int, float)) and not isinstance(rate, bool)
               and math.isfinite(rate))
    int_ok = isinstance(next_ts, int) and next_ts > 0 and \
        isinstance(interval, int) and interval > 0
    band_ok = _positive_finite(cap) and isinstance(floor, (int, float)) and \
        not isinstance(floor, bool)
    return rate_ok and int_ok and band_ok


def _conservative_reserve(evidence: dict) -> Optional[float]:
    """§11.7 s.810 konservatif rezerv: (notional × fee_üst_sınır) +
    (notional × |funding_üst_sınır|). Üst sınır alanı yoksa None →
    fail-closed (sabit sayı uydurulmaz, §8.6 s.635).

    Beklenen kanıt alanları:
      notional_usdt               : pozitif sonlu sayı
      conservative_fee_rate       : iki-taraflı üst-sınır oran (taker vb.)
      conservative_funding_rate   : |funding| üst-sınır oranı (cap veya
                                    tarihsel extreme band)
    """
    notional = evidence.get("notional_usdt")
    fee_rate = evidence.get("conservative_fee_rate")
    fund_rate = evidence.get("conservative_funding_rate")
    if not (_positive_finite(notional) and _positive_finite(fee_rate)
            and isinstance(fund_rate, (int, float))
            and not isinstance(fund_rate, bool)
            and math.isfinite(fund_rate) and fund_rate >= 0):
        return None
    total = notional * fee_rate + notional * abs(fund_rate)
    if not math.isfinite(total) or total <= 0:
        return None
    return round(total, 8)


def evaluate_fee_funding(evidence: dict) -> FeeFundingDecision:
    """§12.6 satır 6: fee/funding bilinmiyorsa → yeni giriş DİSABLED
    (etkilenen sembol), mevcut pozisyon §12.6 metniyle korumalı yönetime
    devam eder + muhafazakâr rezerv.

    Beklenen kanıt anahtarları (hepsi fail-closed: eksik/None → unknown):
      fee_tier_bps : {"maker": ..., "taker": ...} — §8.1 s.591
      fee_burn     : False beklenir (§8.2 s.595) — True/bilinmiyor → kapalı
      funding      : {"current_rate", "next_funding_time_ms", "interval_ms",
                      "cap", "floor"} — §8.6 s.633
      notional_usdt / conservative_fee_rate / conservative_funding_rate —
                      §11.7 s.810 rezerv için

    Dönüş:
      - new_entry: Disabled (herhangi bir bilinmeyen) | Allowed (tümü kanıtlı)
      - existing_position: §12.6 satır 906 ikinci kol metni (her durumda
        "Continue protected management; conservative reserve")
      - affected_symbol: True — bilinmeyen bir sembolde entry'yi kapatır
      - conservative_reserve_usdt: hesaplanabildiyse sayı, yoksa None
        (fail-closed — sabit sayı üretilmez)
    """
    if not isinstance(evidence, dict):
        return FeeFundingDecision(
            NEW_ENTRY_DISABLED, EXISTING_CONTINUE_PROTECTED, True, None,
            reasons=(FF_EVIDENCE_INCOMPLETE,), audit={})

    reasons = []
    fee_ok = _fee_known(evidence)
    if not fee_ok:
        # ayrıntılı reason: feeBurn açıkça False değilse onu ayır
        if evidence.get("fee_burn") is not False:
            reasons.append(FF_FEE_BURN_NOT_FALSE)
        reasons.append(FF_FEE_TIER_UNKNOWN)
    funding_ok = _funding_known(evidence)
    if not funding_ok:
        reasons.append(FF_FUNDING_INPUT_UNKNOWN)
        # band/üst-sınır yoksa rezerv de hesaplanamaz (§8.6 s.635)
        reasons.append(FF_FUNDING_BOUND_UNKNOWN)

    reserve = _conservative_reserve(evidence)
    # Not: rezerv hesaplanamazsa alan None kalır (fail-closed, §11.7 s.810)
    # ve audit'te işaretlenir; "new entry disabled" nedeni DEĞİLDİR (o kol
    # yalnız fee/funding bilinmiyorluğuna bağlıdır, §12.6 satır 906).

    unknown = (not fee_ok) or (not funding_ok)
    new_entry = NEW_ENTRY_DISABLED if unknown else NEW_ENTRY_ALLOWED
    return FeeFundingDecision(
        new_entry=new_entry,
        existing_position=EXISTING_CONTINUE_PROTECTED,
        affected_symbol=unknown,
        conservative_reserve_usdt=reserve,
        reasons=tuple(reasons),
        audit={
            "fee_known": fee_ok,
            "funding_known": funding_ok,
            "conservative_reserve_available": reserve is not None,
            "conservative_reserve_reason": (
                None if reserve is not None
                else FF_CONSERVATIVE_RESERVE_UNAVAILABLE),
            "spec_row": "SOURCE_2.10 §12.6 satır 906 (Fee/funding unknown)",
        },
    )
