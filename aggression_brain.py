# -*- coding: utf-8 -*-
"""AGGRESSION BRAIN — kanıt-kademeli agresif mod risk sözleşmesi.

Tasarım: 2026-12-18 operatör oturumu (rapor:
~/canary-v2-analysis-20261218/
TUM_SISTEM_HARITASI_VE_AGRESIF_BOT_ANALIZI_20261218.md §5).
Eski "100 USDT + %5/%10 zarar" düzeninin yerine geçen, 1000 USDT bütçe için
kanıt-kademeli risk merdiveni + anti-martingale düşüş çarpanı + günlük/
haftalık/toplam durdurucular.

İLKELER (kanıt repodan):
- Kaldıraç ÇIKTIdır, hedef değil (leverage_engine felsefesi): stop=k×σ →
  notional=risk/stop; izin verilen kaldıraç likidasyon-güvenli cap ile sınırlı.
- Kelly: kenar kanıtı yokken optimal bahis 0'dır → kanıt_çarpanı LCB'ye
  orantılı, okunamayan kanıt = 0 (fail-closed).
- Operatör düzeltmesi 2026-12-18: terfi eşikleri GÜÇLÜ (yüzlerce bağımsız
  işlem + kümeli güven aralığı); kenar kanıtlanana dek yalnız Kademe A.

BU MODÜL SAFTIR: canlı emir/DB/servis YOK; hiçbir canlı yola bağlı DEĞİLDİR
(wiring ayrı ve operatör onaylı bir adımdır). Tüm girdiler parametre;
tüm çıktılar dict + karar dizgisi. Geçersiz/okunamayan girdi → RED
(fail-closed; hiçbir varsayılan uydurulmaz — BLOK25 kültürü).
"""
from __future__ import annotations

import math
from typing import Optional

# ---------------------------------------------------------------------------
# DONUK SÖZLEŞME SABİTLERİ (operatör onayına sunulan öneri — değiştirme
# izinsiz; her değişiklik prereg güncellemesi gerektirir)
# ---------------------------------------------------------------------------

BASE_RISK_PCT = 0.01          # işlem başı taban risk: %1 × equity
NET_FLOOR_BP = 8.0            # kanıt tabanı: NET (tüm maliyetler sonrası) bp

# Anti-martingale düşüş çarpanı bantları: (dd_eşiği, çarpan)
# dd < %5 → 1.0; %5-10 → 0.5; %10-15+ → 0.25; dd >= %15 → TAM HALT
# (stop_state'te ayrı tetiklenir; çarpan 0.25'te kalır)
DD_BANDS = ((0.05, 0.5), (0.10, 0.25))
TOTAL_DD_HALT = 0.15

RECOVERY_UPGRADE_PCT = 0.03   # tepe'den %3 toparlanma olmadan çarpan YÜKSELMEZ

# Durdurucular
# günlük zarar → gün kilidi (ertesi gün otomatik reset)
DAILY_LOSS_PCT = 0.03
# haftalık zarar → hafta kilidi (operatör incelemesi, manuel reset)
WEEKLY_LOSS_PCT = 0.06

# Ardışık kayıp degradasyonu (agresif modda "3→halt" çok sert — yumuşak)
CONSEC_LOSS_HALF = 4          # 4 ardışık kayıp → risk yarıya
CONSEC_LOSS_DAY_LOCK = 6      # 6 ardışık kayıp → gün kilidi

# Boyut-kaldıraç sözleşmesi
STOP_K = 2.0                  # stop = k × σ(ufuk)
LEV_MIN, LEV_MAX = 1.0, 8.0   # kaldıraç bandı (LCB>+8bp'ye dek 1-5)
MAINT_MARGIN_FLOOR = 0.005    # liq-güvenli cap paydası: 1/(2·stop+m)

# Sermaye merdiveni (1000 USDT): kademe → (sermaye payı, notional tavanı USDT)
STAGES = ("A", "B", "C", "D")
STAGE_EQUITY_SHARE = {"A": 0.20, "B": 0.50, "C": 0.80, "D": 1.00}
STAGE_NOTIONAL_CAP_USDT = {"A": 75.0, "B": 125.0, "C": 175.0, "D": 250.0}

# Terfi ölçütleri (operatör düzeltmesi: GÜÇLÜ eşikler; n = ESS/bağımsız işlem)
STAGE_PROMOTION = {
    "A->B": {"n_trades": 200, "lcb_net_bp": 0.0, "dd_max": 0.10},
    "B->C": {"n_trades": 400, "lcb_net_bp": 4.0, "dd_max": 0.10},
    "C->D": {"n_trades": 600, "lcb_net_bp": 8.0, "dd_max": 0.10,
             "sharpe_min": 0.5},
}

# Kill kriterleri
K1_N_TRADES = 100             # 100 işlem sonunda LCB<=0 → Kademe A'ya dön
K2_WINDOW = 30                # 30 işlemlik pencere
K2_NET_BP = -15.0             # pencere başına net ≤ −15bp → dur + inceleme
K3_SLIPPAGE_MULT = 2.0        # gerçekleşen slipaj tahminin 2×'ini aşarsa
K3_TRIGGER_COUNT = 3          # ... 3 kez → boyut yarıya bayrağı


# ---------------------------------------------------------------------------
# Yardımcılar — kanıt çarpanı
# ---------------------------------------------------------------------------

def _finite(x) -> bool:
    try:
        return math.isfinite(float(x))
    except (TypeError, ValueError):
        return False


def evidence_multiplier(lcb_net_bp: Optional[float],
                        floor_bp: float = NET_FLOOR_BP) -> float:
    """Kanıt çarpanı = clamp(LCB_net / floor, 0, 1).

    LCB = net (tüm maliyetler sonrası) işlem başı beklentinin %95 alt
    güven sınırı (bp). Kanıt YOK / okunamıyor / negatif → 0.0 → işlem YOK.
    Bu dürüst kapıdır: agresiflik ORANI değil KADEMESİ büyür.
    """
    if lcb_net_bp is None or not _finite(lcb_net_bp) or floor_bp <= 0:
        return 0.0
    return max(0.0, min(1.0, float(lcb_net_bp) / floor_bp))


# ---------------------------------------------------------------------------
# Düşüş / ardışık kayıp / korelasyon
# ---------------------------------------------------------------------------

def dd_multiplier(dd_pct: Optional[float],
                  max_dd_pct: Optional[float] = None,
                  recovered: bool = False) -> float:
    """Anti-martingale düşüş çarpanı.

    dd_pct     = tepe equity'den GÜNCEL düşüş (kesir).
    max_dd_pct = mevcut bölümün (son tam toparlanmadan beri) EN DERİN
                 düşüşü. Verilmezse dd_pct ile aynı kabul edilir.
    recovered  = çağıranın hesapladığı toparlanma kanıtı: True yalnız
                 equity dip'ten tepeye doğru >= RECOVERY_UPGRADE_PCT
                 puan toparladıysa VE dd < %5 ise konur.

    Kural: çarpan, toparlanma KANITI gelene dek bölümün en derin
    bandında KALIR (dd küçülmüş olsa bile yükselmez — salınım engeli);
    çarpanın DÜŞMESİ anında geçerlidir. recovered=True ise bant güncel
    dd'den okunur.
    """
    if dd_pct is None or not _finite(dd_pct) or dd_pct < 0:
        # Düşüş ölçülemiyorsa/veri hatasıysa en muhafazakâr çarpan
        # (fail-closed eğilimli ama HALT değil — HALT stop_state'te
        # yalnız ÖLÇÜLMÜŞ dd >= %15'te tetiklenir).
        return 0.25
    eff = float(dd_pct)
    if not recovered and max_dd_pct is not None and _finite(max_dd_pct):
        eff = max(eff, float(max_dd_pct))
    mult = 1.0
    for thresh, m in DD_BANDS:
        if eff >= thresh:
            mult = m
    return mult


def consecutive_loss_state(n_consec_losses: Optional[int]) -> dict:
    """Ardışık kayıp degradasyonu: 4 → yarı risk; 6 → gün kilidi."""
    n = int(n_consec_losses or 0)
    return {
        "multiplier": 0.5 if n >= CONSEC_LOSS_HALF else 1.0,
        "day_lock": n >= CONSEC_LOSS_DAY_LOCK,
    }


def correlation_factor(abs_corr_sum: Optional[float] = 0.0,
                       risk_j_sum: Optional[float] = 0.0,
                       total_budget: Optional[float] = None) -> float:
    """Korelasyon harcırahi: 1/(1+Σ|corr_j|·risk_j/toplam_bütçe)."""
    if total_budget is None or not _finite(total_budget) or total_budget <= 0:
        return 0.0
    s = float(abs_corr_sum or 0.0) * float(risk_j_sum or 0.0)
    return 1.0 / (1.0 + s / total_budget)


# ---------------------------------------------------------------------------
# Durdurucular
# ---------------------------------------------------------------------------

def stop_state(day_pnl_pct: Optional[float] = None,
               week_pnl_pct: Optional[float] = None,
               dd_pct: Optional[float] = None,
               n_consec_losses: Optional[int] = None) -> dict:
    """Günlük/haftalık/toplam DD durdurucuları + ardışık kayıp kilidi.

    Dönüş: {blocked, reasons[]} — blocked=True ise yeni giriş YOK.
    Ölçülemeyen (None) bileşen blok ÜRETMEZ (fail-closed boyutlamada
    yakalanır); yalnız ÖLÇÜLMÜŞ ihlal bloklar.
    """
    reasons = []
    if day_pnl_pct is not None and _finite(day_pnl_pct) \
            and day_pnl_pct <= -DAILY_LOSS_PCT:
        reasons.append(
            f"GÜNLÜK_ZARAR {day_pnl_pct:.2%} <= -{DAILY_LOSS_PCT:.0%}")
    if week_pnl_pct is not None and _finite(week_pnl_pct) \
            and week_pnl_pct <= -WEEKLY_LOSS_PCT:
        reasons.append(f"HAFTALIK_ZARAR {week_pnl_pct:.2%} <= "
                       f"-{WEEKLY_LOSS_PCT:.0%} (operatör incelemesi)")
    if dd_pct is not None and _finite(dd_pct) and dd_pct >= TOTAL_DD_HALT:
        reasons.append(f"TOPLAM_DD {dd_pct:.2%} >= {TOTAL_DD_HALT:.0%} — "
                       "TAM HALT (yalnız operatör kaldırır)")
    cl = consecutive_loss_state(n_consec_losses)
    if cl["day_lock"]:
        reasons.append(f"ARDISIK_KAYIP {n_consec_losses} >= "
                       f"{CONSEC_LOSS_DAY_LOCK} — gün kilidi")
    return {"blocked": bool(reasons), "reasons": reasons,
            "consec_multiplier": cl["multiplier"]}


# ---------------------------------------------------------------------------
# Sermaye merdiveni
# ---------------------------------------------------------------------------

def stage_equity(stage: str, total_budget: float) -> float:
    """Kademenin risk girebileceği sermaye (pay × toplam bütçe)."""
    share = STAGE_EQUITY_SHARE.get(stage)
    if share is None or not _finite(total_budget) or total_budget <= 0:
        return 0.0
    return share * total_budget


def evaluate_promotion(stage: str, n_trades: int, lcb_net_bp: float,
                       dd_pct: float,
                       sharpe: Optional[float] = None) -> dict:
    """Kademe terfi değerlendirmesi (ölçüt STAGE_PROMOTION'dan).

    Dönüş: {decision: PROMOTE|KEEP|DEMOTE, target_stage, unmet[]}.
    Geri düşüş: kanıt kaybolursa (LCB tabana altına düşerse veya DD
    aşılırsa) bir kademe GERİ.
    """
    if stage not in STAGES:
        return {"decision": "DEMOTE", "target_stage": "A",
                "unmet": [f"bilinmeyen kademe {stage!r}"]}
    idx = STAGES.index(stage)
    # Terfi
    if idx < len(STAGES) - 1:
        key = f"{stage}->{STAGES[idx + 1]}"
        crit = STAGE_PROMOTION[key]
        unmet = []
        if n_trades < crit["n_trades"]:
            unmet.append(f"n={n_trades} < {crit['n_trades']}")
        if lcb_net_bp <= crit["lcb_net_bp"]:
            unmet.append(
                f"LCB={lcb_net_bp:.1f}bp <= {crit['lcb_net_bp']:.1f}bp")
        if dd_pct > crit["dd_max"]:
            unmet.append(f"DD={dd_pct:.2%} > {crit['dd_max']:.0%}")
        if "sharpe_min" in crit:
            if sharpe is None or not _finite(sharpe) \
                    or sharpe < crit["sharpe_min"]:
                unmet.append(f"Sharpe={sharpe} < {crit['sharpe_min']}")
        if not unmet:
            return {"decision": "PROMOTE", "target_stage": STAGES[idx + 1],
                    "unmet": []}
    # Geri düşüş (kanıt kaybı): mevcut kademenin GİRİŞ ölçütü bozulduysa
    if idx > 0:
        entry_key = f"{STAGES[idx - 1]}->{stage}"
        crit = STAGE_PROMOTION[entry_key]
        broken = []
        if lcb_net_bp <= (0.0 if stage == "B" else crit["lcb_net_bp"] * 0.5) \
                and n_trades >= crit["n_trades"]:
            broken.append(f"kanıt kaybı LCB={lcb_net_bp:.1f}bp")
        if dd_pct > crit["dd_max"]:
            broken.append(f"DD={dd_pct:.2%} > {crit['dd_max']:.0%}")
        if broken:
            return {"decision": "DEMOTE", "target_stage": STAGES[idx - 1],
                    "unmet": broken}
    return {"decision": "KEEP", "target_stage": stage, "unmet": []}


# ---------------------------------------------------------------------------
# Kill kriterleri
# ---------------------------------------------------------------------------

def kill_criteria(n_trades: int, lcb_net_bp: float,
                  window_net_bp_per_trade: Optional[float] = None,
                  slippage_excess_count: int = 0,
                  protection_latch: bool = False) -> dict:
    """Önceden yazılmış kill kriterleri (K1-K4).

    K1: 100 işlemde LCB<=0 → Kademe A'ya dön, kanıt topla.
    K2: 30-işlem penceresi net <= -15bp/işlem → dur + inceleme.
    K3: gerçekleşen slipaj tahmini 2× aşımı ×3 → boyut yarıya.
    K4: koruma doğrulanamıyor (latch) → giriş kapalı.
    """
    triggered = []
    if n_trades >= K1_N_TRADES and lcb_net_bp <= 0:
        triggered.append("K1_KANIT_YOK_KADEME_A")
    if window_net_bp_per_trade is not None \
            and _finite(window_net_bp_per_trade) \
            and window_net_bp_per_trade <= K2_NET_BP:
        triggered.append("K2_PENCERE_ZARAR_DUR")
    if slippage_excess_count >= K3_TRIGGER_COUNT:
        triggered.append("K3_SLIPAJ_BOYUT_YARI")
    if protection_latch:
        triggered.append("K4_KORUMA_LATCH")
    return {"triggered": triggered,
            "size_half": any(t.startswith("K3") for t in triggered),
            "entry_closed": any(t in ("K2_PENCERE_ZARAR_DUR",
                                      "K4_KORUMA_LATCH")
                                for t in triggered)}


# ---------------------------------------------------------------------------
# Boyutlandırma (kaldıraç = ÇIKTI)
# ---------------------------------------------------------------------------

def position_size(equity: Optional[float],
                  sigma: Optional[float],
                  stage: str = "A",
                  lcb_net_bp: Optional[float] = None,
                  dd_pct: Optional[float] = 0.0,
                  recovered: bool = False,
                  n_consec_losses: int = 0,
                  abs_corr_sum: float = 0.0,
                  risk_j_sum: float = 0.0,
                  total_budget: Optional[float] = None,
                  slippage_size_half: bool = False) -> dict:
    """İşlem başı risk/stop/notional/kaldıraç kararı.

    risk_i = taban(%1×E_kademe) × kanıt × DD × ardışık × korelasyon
    stop_i = k×σ ; notional_i = risk_i/stop_i (kademe tavanıyla sınırlı)
    L_izin = min(bant_max, 1/(2·stop+0.005))  ← kaldıraç ÇIKTIdır.

    Fail-closed: herhangi bir zorunlu girdi geçersizse RED döner
    (uydurma YOK). Toplam bütçe verilmezse equity kullanılır.
    """
    reasons = []
    # --- zorunlu girdi doğrulaması (fail-closed) ---
    if equity is None or not _finite(equity) or equity <= 0:
        return _red("EQUITY_GECERSIZ", reasons)
    if sigma is None or not _finite(sigma) or sigma <= 0:
        return _red("SIGMA_GECERSIZ", reasons)
    budget = total_budget if (total_budget and _finite(total_budget)
                              and total_budget > 0) else equity
    stage_eq = stage_equity(stage, budget)
    if stage_eq <= 0:
        return _red("KADEME_SERMAYE_YOK", reasons)

    # --- durdurucular ---
    st = stop_state(dd_pct=dd_pct, n_consec_losses=n_consec_losses)
    if st["blocked"]:
        return _red("; ".join(st["reasons"]), st["reasons"])

    # --- çarpanlar ---
    ev = evidence_multiplier(lcb_net_bp)
    if ev <= 0:
        return _red("KANIT_YOK_LCB", ["kanıt_çarpanı=0 — işlem yok "
                                      "(dürüst kapı)"])
    dm = dd_multiplier(dd_pct, recovered)
    cm = st["consec_multiplier"]
    corr = correlation_factor(abs_corr_sum, risk_j_sum, budget)
    mult = ev * dm * cm * corr
    if slippage_size_half:
        mult *= 0.5
    risk_i = BASE_RISK_PCT * stage_eq * mult

    # --- stop / notional / kaldıraç ---
    stop_pct = STOP_K * float(sigma)
    if stop_pct <= 0:
        return _red("STOP_GECERSIZ", reasons)
    notional_raw = risk_i / stop_pct
    cap = STAGE_NOTIONAL_CAP_USDT.get(stage)
    if cap is None:
        return _red("KADEME_BILINMEYOR", reasons)
    notional = min(notional_raw, cap)
    liq_safe_cap = 1.0 / (2.0 * stop_pct + MAINT_MARGIN_FLOOR)
    max_lev = max(LEV_MIN, min(LEV_MAX, liq_safe_cap))
    if notional <= 0:
        return _red("NOTIONAL_SIFIR", reasons)

    return {
        "decision": "GREEN",
        "risk_usdt": round(risk_i, 6),
        "stop_pct": round(stop_pct, 6),
        "notional_usdt": round(notional, 6),
        "notional_capped": notional < notional_raw - 1e-12,
        "max_leverage": round(max_lev, 4),
        "multipliers": {"evidence": round(ev, 4),
                        "dd": dm, "consec": cm,
                        "correlation": round(corr, 4)},
        "stage": stage,
        "reasons": [],
    }


def _red(reason: str, reasons) -> dict:
    return {"decision": "RED", "reason": reason,
            "reasons": reasons or [reason],
            "risk_usdt": 0.0, "notional_usdt": 0.0,
            "stop_pct": None, "max_leverage": None,
            "multipliers": None, "stage": None,
            "notional_capped": False}
