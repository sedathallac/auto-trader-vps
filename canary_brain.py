"""canary_brain.py — CANARY AI BRAIN çekirdeği: tam evren tarama motoru.

GÖREV (2026-11-26): mevcut canary yalnızca 8 sabit sembolü analiz ediyor
(SYMBOLS). Bu modül Binance USDⓈ-M uygun evreninin TAMAMINI (519 canlı
uygun sembol, keşif anı itibarıyla; sınır YOK — Top 10/20/50 tavanı YOK)
taranabilir hale getirir. Saf mantık: ağ YOK, durum YOK — tüm veri
parametre olarak enjekte edilir (contract_discovery deseni).

KATMANLAR:
  1. Evren: contract_discovery.discover_contracts → LIVE_ELIGIBLE semboller
     (PERPETUAL + USDT quote + USDT margin + TRADING). Entegrasyon — WIP
     modül KORUNDU, değiştirilmedi.
  2. Piyasa kalitesi kapıları (sembol başına, fail-closed):
       - 24h quoteVolume likidite tabanı (veri yok → RED)
       - anlık spread (bookTicker; veri yok → RED)
       - veri güncelliği (premiumIndex/24hr zaman damgası)
  3. Sinyal: mevcut donmuş H1 motoru (L=180 TSMom 4h) + BLOK32 kalite
     modeli (canary_quality.QualityModel) YENİDEN KULLANILIR — yeni sinyal
     matematiği İCAT EDİLMEZ. LONG ve SHORT BAĞIMSIZ değerlendirilir.
  4. Maliyet modeli: komisyon + slippage (spread'den) + funding — pozitif
     sinyal ancak NET beklenti > 0 ise ilan edilir.
  5. Karar: CANDIDATE / NO_TRADE / REJECTED + makinece okunabilir BR_*
     kodları. Sinyal yoksa NO_TRADE (yapay sinyal ÜRETİLMEZ).

KALİBRASYON DURUMU (dürüst etiket — §3/§4):
  Kalite eşikleri ve beklenti tahminleri 8 sembollük train(≤2023)/val(2024)
  verisinden geldi; OOS (2025-2026) nokta tahminleri pozitif AMA bootstrap
  %95 CI sıfırı içeriyor (LONG [−3.29,+7.26], SHORT [−2.89,+5.01]) →
  EDGE_NOT_PROVEN. 519 sembollük evrende YENİ kalibrasyon YAPILMADI →
  her PredictionRecord probability_is_calibrated=False ve
  calibration_domain='8_SYMBOLS' taşır. Tam evren kalibrasyonu ayrı
  operatör onaylı araştırma görevidir.

EMRİ YOKTUR: bu modül (ve tüm brain yığını) canlı giriş zincirine,
canary_live'a, canlı DB'ye DOKUNMAZ — gölge/prediction katmanıdır.
"""
import math
from dataclasses import dataclass, field
from typing import Optional, Tuple

from contract_discovery import (DiscoveryResult, LIVE_ELIGIBLE,
                                VENUE_FAPI)

# ---- model kimliği -----------------------------------------------------------
# v1.1 (2026-12-05, K1+K2): momentum-tükenmesi ve volatilite-tavan sert
# kapıları eklendi (aşağıda). Davranış değişikliği yalnızca RED tarafında:
# yeni kapılar aday ÜRETEMEZ, yalnızca eler.
MODEL_VERSION = ("CANARY_BRAIN_v1.1:H1_TSMOM_4H_L180+BLOK32_QUALITY"
                 "+CostGate+EXH_VOLCAP")

# ---- karar etiketleri ---------------------------------------------------------
DECISION_CANDIDATE = "CANDIDATE"     # bütün kapılar + net edge pozitif
DECISION_NO_TRADE = "NO_TRADE"       # değerlendirildi; kenar YOK (sinyal yok)
DECISION_REJECTED = "REJECTED"       # kapı başarısızlığı (veri/likidite/skor)

# ---- P0-B (2026-12-13): analiz/execution ayrımı — sembol durum etiketleri ------
# Operatör talimatı: likidite/spread/aşırı funding ANALİZ ÖNCESİ eleme nedeni
# olamaz; bunlar yalnız GERÇEK EMİR öncesi işlem engelidir. Durum etiketleri:
#   DATA_INSUFFICIENT        — veri bütünlüğü/tazelik/geçmiş yetersiz (skor YOK;
#                              eksik veri ASLA sıfır skor/sahte sinyal olmaz)
#   SCORED_EXECUTION_BLOCKED — strateji analizi + skor ÜRETİLDİ, işlem engellendi
#   EXECUTION_ELIGIBLE       — skorlandı ve işlem yapılabilir
#   INELIGIBLE_CONTRACT      — PERPETUAL/USDT/TRADING dışı (analiz evreni DIŞI;
#                              yalnız sayım — canary_scanner stats)
EXECUTION_STATUS_ELIGIBLE = "EXECUTION_ELIGIBLE"
EXECUTION_STATUS_BLOCKED = "SCORED_EXECUTION_BLOCKED"
DATA_STATUS_INSUFFICIENT = "DATA_INSUFFICIENT"
CONTRACT_STATUS_INELIGIBLE = "INELIGIBLE_CONTRACT"

# ---- ret kodları (makinece okunabilir; BR_ = brain reject) --------------------
BR_NOT_IN_UNIVERSE = "BR_NOT_IN_UNIVERSE"
BR_DATA_FETCH_ERROR = "BR_DATA_FETCH_ERROR"
BR_STALE_MARKET_DATA = "BR_STALE_MARKET_DATA"
BR_INSUFFICIENT_HISTORY = "BR_INSUFFICIENT_HISTORY"
BR_ILLIQUID_24H = "BR_ILLIQUID_24H"
BR_SPREAD_TOO_WIDE = "BR_SPREAD_TOO_WIDE"
BR_NEUTRAL_MOMENTUM = "BR_NEUTRAL_MOMENTUM"
BR_QUALITY_BELOW_THRESHOLD = "BR_QUALITY_BELOW_THRESHOLD"
BR_COSTS_EXCEED_EXPECTED_EDGE = "BR_COSTS_EXCEED_EXPECTED_EDGE"
BR_INTERNAL_ERROR = "BR_INTERNAL_ERROR"

# ---- K1: momentum tükenmesi sert kapısı (2026-12-05) --------------------------
# KÖKEN: canary_quality_refs.json 'mom_t' tablosu [950]. quantile = TRAIN
# (≤2023, 8 sembol, 1001 nokta) P95 = 2.0642096729535884 → 4 onaya
# yuvarlandı. |mom_t| bu eşiği AŞAN sinyal tükenmiş momentum kabul edilir
# ve RED edilir (katı >; eşik değeri KENDİSİ geçer). Eşik koşudan ÖNCE
# donduruldu (geliştirme penceresine bakılmadan). mom_t None → ret YOK
# (fail-closed: değer hesaplanamayan metrik uydurulmaz; kalite-None yolu
# zaten eler).
BR_MOMENTUM_EXHAUSTED = "BR_MOMENTUM_EXHAUSTED"
MOMENTUM_EXHAUSTION_MAX_MOM_T = 2.0642

# ---- K2: volatilite tavanı sert kapısı (2026-12-05) ---------------------------
# KÖKEN: canary_quality_refs.json 'vol_reg' tablosu [950]. quantile = TRAIN
# (≤2023) P95 = 1.8014319843610167 → 4 onaya yuvarlandı. vol_reg (sigma_bar
# / 500-bar medyan) bu eşiği AŞAN rejim RED edilir (katı >). vol_reg None →
# ret YOK (fail-closed). NOT: σ_bar mutlak tavanı (0.025 önerisi) AYRI bir
# kapıdır ve OPERATÖR ONAYI BEKLER — burada UYGULANMADI.
BR_VOL_TOO_HIGH = "BR_VOL_TOO_HIGH"
VOLATILITY_CEILING_MAX_VOL_REG = 1.8014

# ---- maliyet parametreleri (KAYNAK: BLOK32 kalibrasyonu — operatör onaylı) ----
# BİRİM: bütün *_pct değerleri YÜZDE-NOKTADIR (0.05 = %0.05 = notional'in
# 5e-4'ü). Kalibrasyon değerleriyle (result.json %-nokta) tutarlıdır.
TAKER_FEE_PCT = 0.05            # %0.05/yön (BLOK32 kalibrasyon varsayımı)
SLIPPAGE_FLOOR_PCT = 0.03       # %0.03/yön taban (kalibre; spread üstüne eklenir)
FUNDING_FLOOR_PER_BAR = 0.005   # %0.005/4h-bar (konservatif; kalibrasyon)

# ---- likidite/spread önerilen varsayılanları (operatör env ile değiştirilebilir;
#      gölge tarayıcı kapılarıdır — canlı giriş kapısı DEĞİL) -------------------
DEFAULT_MIN_QUOTE_VOLUME_24H = 5_000_000.0    # USDT
DEFAULT_MAX_SPREAD_PCT = 0.10                 # %0.10 anlık spread

# EK AŞAMA A (K7) 2026-11-29: premiumIndex time doğrulama sınırları.
# Eski kod data_t<=0'da age=None üretip tazelik kontrolünü ATLIYORDU
# (fail-open). Artık timestamp ZORUNLU: eksik/0/negatif/saniye-birimli/
# gelecek değer RED. PREMIUM_TIME_MIN_MS altındaki değer ms-birim makul
# aralığın (>= 2001-09) dışındadır — saniye-birim sözleşme sapması burada
# yakalanır, otomatik birim çevrimi YAPILMAZ (sapmayı maskelemek istemeyiz).
PREMIUM_TIME_MIN_MS = 100_000_000_000
# Borsa/yerel saat kayması toleransı: bu kadar gelecek yönlü fark kabul
# edilir; fazlası 'time_future' ile RED (provenance şüphesi).
PREMIUM_TIME_FUTURE_TOL_MS = 60_000

# ---- 8 sembollük kalibrasyon alanı (~/blok32-calibration/result.json, OOS) ---
# Değerler 2026-11-25 kalibrasyonundan sabitlendi (dosya repo dışı; provenans
# yorumda). CI'lar bootstrap %95. confidence = exp / CI_upper (veri türevli;
# icat edilmiş sabit DEĞİL — OOS kanıt gücünün nokta tahmine oranı).
CALIBRATION_DOMAIN = "8_SYMBOLS"
CALIBRATION_8SYM = {
    1: {   # LONG
        "oos_expectancy_pct": 1.604,     # işlem başına net % (maliyet dahil)
        "oos_win_rate": 0.341,
        "oos_avg_win_pct": 20.303,
        "oos_avg_loss_pct": -8.068,
        "oos_ci_pct": (-3.29, 7.26),
        "oos_hold_bars": 174.3,
    },
    -1: {  # SHORT
        "oos_expectancy_pct": 0.989,
        "oos_win_rate": 0.480,
        "oos_avg_win_pct": 13.899,
        "oos_avg_loss_pct": -10.928,
        "oos_ci_pct": (-2.89, 5.01),
        "oos_hold_bars": 162.2,
    },
}

# EK AŞAMA E (S4) 2026-11-29 — getiri tabanı sözleşmesi (KANITLI, gizli
# varsayım DEĞİL): ~/blok32-calibration/calibrate.py üretim formülü
#     net_usdt = (gross - (2*COST_SIDE + COST_FUND_BAR*hold)) * 99
#     metrics()['exp'] = mean(net_usdt)
# yani 'exp' alanı KOMİSYON+SLIPPAGE+FUNDING SONRASI (NET) değerdir; sayısal
# kanıt: exp*n = net (ör. OOS LONG 44*1.604=70.58=result.json 'net'). Canary
# maliyet parametreleri kalibrasyonunkiyle BİREBİR ÖRTÜŞÜR (TAKER_FEE_PCT
# 0.05 + SLIPPAGE_FLOOR_PCT 0.03 = COST_SIDE 0.08%/yön; FUNDING_FLOOR_PER_BAR
# 0.005 = COST_FUND_BAR) → eski evaluate() aynı maliyeti İKİNCİ KEZ
# düşüyordu (LONG OOS: 1.604-1.0315=0.5725). GÖREV 9 §4 (2026-12-02) bu
# çifte kesinti DÜZELTTİ: artık net_edge_pct() yalnızca sembol-bazlı
# maliyetin gömülü varsayımı AŞAN kısmını bir kez düşer (bkz.
# ~/canary-stage-s4-calibration-return-basis-20261129.md ve Görev 8 raporu
# §5).
CALIBRATION_RETURN_BASIS = "NET_OF_COSTS"

# AŞAMA 5.1 (2026-12-04): aday kayıtlarında taşıyan şeffaflık notu.
# 'expected_gross_return_pct' alan adı yanıltıcıdır: değer KALİBRASYON NET
# beklentisidir (maliyetler kalibrasyonda zaten düşüldü — S4 kanıtı);
# 'expected_net_return_pct' ise sembol maliyetlerinin İKİNCİ kez düşülmesi
# (bilinçli ek konservatif tampon, tekilleştirme operatör kararı bekler).
# Aşama 4 denetiminde alan '1bp edge' olarak YANLIŞ okundu — kayıtta
# görünür not yanlış okumayı engeller. Alan adlarının değiştirilmesi şema
# kırılımıdır → operatör kararı, bu aşamada YAPILMADI.
COST_BASIS_NOTE = (
    "getiri_tabani: expected_gross_return_pct=kalibrasyon NET beklentisi "
    "(maliyetler kalibrasyonda dusuldu, S4 kaniti); "
    "expected_net_return_pct=ayni sembol maliyetlerinin IKINCI kez "
    "dusulmesi (S4 konservatif tampon; tekillestirme operator karari)")
CALIBRATION_SOURCE = {
    "path": "~/blok32-calibration/result.json",
    "sha256": "ae9bc3924b81d7f2363bc2c06c8b49dbbc5fdd56a0de5ab1bfaee4310e873df9",
    "generated_utc": "2026-11-25",
    "formula": "exp = mean((gross - (2*COST_SIDE + COST_FUND_BAR*hold)) * 99)",
    "return_basis": CALIBRATION_RETURN_BASIS,
    "units": "USDT/islem @ 99 USDT notional (~%-nokta)",
    "cost_scope": "2*(komisyon 0.05% + slippage 0.03%) + funding 0.005%/bar * hold",
}


def calibration_confidence(direction: int) -> float:
    """OOS kanıt gücü ölçeği [0,1] = nokta beklenti / CI üst sınırı.
    CI sıfırı içerdiğinden < 1 çıkar — OOS kanıtı olmayan sinyale yüksek
    sermaye tahsisini yapısal olarak engeller (§5)."""
    c = CALIBRATION_8SYM[direction]
    upper = c["oos_ci_pct"][1]
    if upper <= 0:
        return 0.0
    return max(0.0, min(1.0, c["oos_expectancy_pct"] / upper))


def calibration_uncertainty_pct(direction: int) -> float:
    """Tahmin belirsizliği = bootstrap %95 CI yarı genişliği (%-puan)."""
    lo, hi = CALIBRATION_8SYM[direction]["oos_ci_pct"]
    return (hi - lo) / 2.0


# ---- rejim etiketi (kalite bileşenlerinden türetilir; icat yok) ---------------
def regime_label(momentum_positive: Optional[bool],
                 vol_reg: Optional[float]) -> str:
    """vol_reg = sigma_bar / son 500 barın sigma medyanı (<1 düşük vol).
    momentum None → veri eksik → '?'. Etiket yalnız İZLEME amaçlıdır;
    sinyal matematiğinde KULLANILMAZ (kalite skoru kendi bileşenini içerir)."""
    vol = ("LOW_VOL" if (vol_reg is not None and vol_reg < 1.0)
           else "HIGH_VOL" if vol_reg is not None else "VOL_UNKNOWN")
    trend = ("UP" if momentum_positive else "DOWN"
             if momentum_positive is not None else "?")
    return f"{vol}_{trend}_TREND"


@dataclass(frozen=True)
class PredictionRecord:
    """§3 karar kaydı — her sembol ve yön için denetlenebilir kayıt.
    (frozen dataclass: kayıt yazıldıktan sonra değiştirilemez.)"""
    symbol: str
    direction: int                      # +1 LONG / -1 SHORT
    ts: int                             # UTC epoch ms (değerlendirme anı)
    cycle_id: int
    decision: str                       # CANDIDATE / NO_TRADE / REJECTED
    regime: str
    signal_score: Optional[float]       # kalite skoru 0-100 (None = hesaplanamadı)
    quality_threshold: Optional[float]
    quality_pass: Optional[bool]
    calibrated_probability: Optional[float]    # P(işlem net pozitif) tahmini
    probability_is_calibrated: bool           # False → alan dışı türev
    expected_gross_return_pct: Optional[float]
    expected_net_return_pct: Optional[float]
    expected_transaction_costs_pct: Optional[float]
    funding_estimate_pct: Optional[float]
    slippage_estimate_pct: Optional[float]
    prediction_uncertainty_pct: Optional[float]
    stop_distance_pct: Optional[float]        # boyutlama beyni (canary_brain_sizing)
    expected_holding_bars: Optional[float]
    expected_holding_hours: Optional[float]
    rejection_reasons: Tuple[str, ...] = ()
    model_version: str = MODEL_VERSION
    calibration_domain: str = CALIBRATION_DOMAIN
    # GÖREV 9 §9: denetlenebilirlik — beklenen getiri hangi maliyet
    # sözleşmesiyle hesaplandı (NET_OF_COSTS → net_edge_pct tek-çıkarım;
    # GROSS → tam maliyet) ve hangi kalibrasyon dosyasından (sha256
    # öneki). Değer uydurma YOK — modül sabitlerinden gelir.
    expected_return_basis: str = CALIBRATION_RETURN_BASIS
    calibration_version: str = CALIBRATION_SOURCE["sha256"][:12]
    # bağlam (denetim izi)
    price: Optional[float] = None
    spread_pct: Optional[float] = None
    quote_volume_24h: Optional[float] = None
    last_funding_rate: Optional[float] = None
    # GÖREV 9 §9: karar anında piyasa verisinin yaşı (ms) — veri damgası
    # denetimi (None = kapı yaş kanıtı taşımıyor; evaluate REDder)
    market_data_age_ms: Optional[int] = None
    momentum: Optional[float] = None
    mom_t: Optional[float] = None
    trend_confirmation: Optional[float] = None
    volatility_context: Optional[float] = None
    volume_confirmation: Optional[float] = None
    sigma_annualized: Optional[float] = None
    sigma_bar: Optional[float] = None
    sizing: Optional[dict] = None             # SizingBrain çıktısı (adaylar)
    notes: Tuple[str, ...] = ()
    # P0-B (2026-12-13): analiz/execution ayrımı — skor ÜRETİLDİKTEN sonra
    # belirlenen işlem yapılabilirlik durumu (None = eski akış/uyumluluk).
    execution_status: Optional[str] = None
    # P0 ULTRA (BÖLÜM F) 2026-12-14: ENTRY karar kaynağı etiketi + Academic
    # V2 denetim izi. source="v2" kayıtları yalnız CANARY_ENTRY_SOURCE=v2
    # arm'indeyken beyin üretir; canary_live guard'ı v2 arm iken başka
    # kaynaklı adayı V2_SOURCE_MISMATCH ile REDder. v2_composite_z bu
    # KAYDIN YÖNÜNE göre yön-skorudur (dir_long_z / dir_short_z).
    source: str = "legacy"
    v2_model_version: Optional[str] = None
    v2_composite_z: Optional[float] = None
    v2_factor_z: Optional[dict] = None
    # OPERATÖR TALİMATI 2026-12-15 §1: V2 çalışma modu denetim izi —
    # yalnız unweighted_experimental arm'indeyken beyin doldurur
    # (V2_UNWEIGHTED_EXPERIMENTAL); weighted/legacy kayıtlarında None.
    # v2_votes: oyuncu başına oy ({col: ±1}) — oy dağılımı denetlenebilir.
    # Bu modda v2_composite_z alanı yön-margin'i taşır (oy farkı/n; mod
    # etiketiyle birlikte okunur — ağırlıklı z DEĞİLDİR).
    v2_mode: Optional[str] = None
    v2_votes: Optional[dict] = None

    def to_dict(self) -> dict:
        d = {"symbol": self.symbol, "direction": self.direction,
             "ts": self.ts, "cycle_id": self.cycle_id,
             "decision": self.decision, "regime": self.regime,
             "signal_score": self.signal_score,
             "quality_threshold": self.quality_threshold,
             "quality_pass": self.quality_pass,
             "calibrated_probability": self.calibrated_probability,
             "probability_is_calibrated": self.probability_is_calibrated,
             "expected_gross_return_pct": self.expected_gross_return_pct,
             "expected_net_return_pct": self.expected_net_return_pct,
             "expected_transaction_costs_pct":
                 self.expected_transaction_costs_pct,
             "funding_estimate_pct": self.funding_estimate_pct,
             "slippage_estimate_pct": self.slippage_estimate_pct,
             "prediction_uncertainty_pct": self.prediction_uncertainty_pct,
             "stop_distance_pct": self.stop_distance_pct,
             "expected_holding_bars": self.expected_holding_bars,
             "expected_holding_hours": self.expected_holding_hours,
             "rejection_reasons": list(self.rejection_reasons),
             "model_version": self.model_version,
             "calibration_domain": self.calibration_domain,
             "expected_return_basis": self.expected_return_basis,
             "calibration_version": self.calibration_version,
             "price": self.price, "spread_pct": self.spread_pct,
             "quote_volume_24h": self.quote_volume_24h,
             "last_funding_rate": self.last_funding_rate,
             "market_data_age_ms": self.market_data_age_ms,
             "momentum": self.momentum, "mom_t": self.mom_t,
             "trend_confirmation": self.trend_confirmation,
             "volatility_context": self.volatility_context,
             "volume_confirmation": self.volume_confirmation,
             "sigma_annualized": self.sigma_annualized,
             "sigma_bar": self.sigma_bar,
             "sizing": self.sizing, "notes": list(self.notes),
             "execution_status": self.execution_status,
             "source": self.source,
             "v2_model_version": self.v2_model_version,
             "v2_composite_z": self.v2_composite_z,
             "v2_factor_z": self.v2_factor_z,
             "v2_mode": self.v2_mode,
             "v2_votes": self.v2_votes}
        return d


# ---- maliyet modeli -----------------------------------------------------------
def roundtrip_cost_pct(spread_pct: Optional[float],
                       last_funding_rate: Optional[float],
                       hold_bars: float) -> Optional[float]:
    """Gidiş-dönüş toplam işlem maliyeti (YÜZDE-NOKTA, notional üzerinden).

      komisyon : 2 × TAKER_FEE_PCT (giriş+çıkış taker — kalibrasyon varsayımı)
      slippage : 2 × max(SLIPPAGE_FLOOR_PCT, spread/2)  (gerçek anlık spread
                 tabanın ALTINA düşemez — kalibrasyonun konservatif tabanı)
      funding  : hold_bars × max(FUNDING_FLOOR_PER_BAR, |rate|%×100/2)
                 (lastFundingRate kesir olduğu için %-noktaya çevrilir; 4h bar
                 başına 8h'lik oranın yarısı; konservatif: funding her zaman
                 MALİYET sayılır — BLOK32 kalibrasyon semantiği)

    spread/funding None veya hold_bars <= 0 → None (fail-closed: maliyet
    hesaplanamıyansa pozitif sinyal İLAN EDİLMEZ).

    AŞAMA 5.1 (2026-12-04): NaN/±inf girişleri de None (fail-closed). Eski
    kodda NaN spread/rate CPython'da max(taban, nan) → taban sıralamasıyla
    SESSİZCE tabana dönüşüyordu (fail-open) ve ±inf `spread_pct < 0`
    filtresini geçiyordu. Artık bütün girişler ve SONUÇ finite
    doğrulanır; finite olmayan maliyet 'hesaplanamadı' sayılır → RED."""
    if spread_pct is None or last_funding_rate is None:
        return None
    if not (math.isfinite(spread_pct) and spread_pct >= 0
            and math.isfinite(last_funding_rate)
            and math.isfinite(hold_bars) and hold_bars > 0):
        return None
    slip_side = max(SLIPPAGE_FLOOR_PCT, spread_pct / 2.0)
    fund_bar = max(FUNDING_FLOOR_PER_BAR, abs(last_funding_rate) * 100.0 / 2.0)
    costs = 2.0 * (TAKER_FEE_PCT + slip_side) + fund_bar * hold_bars
    return costs if math.isfinite(costs) else None


def calibration_embedded_cost_pct(hold_bars: float) -> Optional[float]:
    """Kalibrasyon 'exp' değerine GÖMÜLÜ maliyet (YÜZDE-NOKTA, notional).

    ~/blok32-calibration/calibrate.py: net = gross − (2×COST_SIDE +
    COST_FUND_BAR×hold); COST_SIDE = komisyon 0.05 + slippage tabanı 0.03
    (%-nokta/yön), COST_FUND_BAR = funding tabanı 0.005 (%-nokta/bar).
    Yani kalibrasyon exp'i bu maliyeti ZATEN düşmüştür — üretim tarafında
    tekrar düşülmesi ÇİFTE KESİNTİ olur (Görev 8 §5 kanıtı)."""
    if not (hold_bars > 0):
        return None
    return 2.0 * (TAKER_FEE_PCT + SLIPPAGE_FLOOR_PCT) \
        + FUNDING_FLOOR_PER_BAR * hold_bars


def net_edge_pct(gross_pct: float,
                 costs_pct: Optional[float],
                 hold_bars: float) -> Optional[float]:
    """Görev 9 §4 — maliyet TEKİKLEŞTİRME kuralı (tek çıkarım garantisi).

    NET_OF_COSTS : kalibrasyon getirisi maliyet SONRASI ise tam maliyet
                   tekrar düşülMEZ; yalnızca sembol-bazlı gerçek maliyetin
                   kalibrasyonun gömülü varsayımını AŞAN kısmı bir kez
                   düşülür (excess < 0 → geri EKLENMEZ: icat edilmiş edge
                   yok, konservatif).
    GROSS        : kalibrasyon getirisi maliyet ÖNCESİ ise tam maliyet
                   bir kez düşülür.
    bilinmeyen   : None (fail-closed — belirsiz tabanla otomatik işlem
                   beklentisi ÜRETİLMEZ)."""
    basis = CALIBRATION_RETURN_BASIS
    if basis == "NET_OF_COSTS":
        if costs_pct is None:
            return None
        embedded = calibration_embedded_cost_pct(hold_bars)
        if embedded is None:
            return None
        excess = costs_pct - embedded
        return gross_pct - max(0.0, excess)
    if basis == "GROSS":
        return (gross_pct - costs_pct) if costs_pct is not None else None
    return None


def slippage_estimate_pct(spread_pct: Optional[float]) -> Optional[float]:
    """Yön başına slippage tahmini (YÜZDE-NOKTA): taban ile anlık yarı-spread'in
    büyüğü. Spread yok → None.

    AŞAMA 5.1 (2026-12-04): NaN/±inf spread de None (fail-closed) — eski
    kodda max(taban, nan) sırası NaN'i sessizce tabana çeviriyordu."""
    if spread_pct is None or not (math.isfinite(spread_pct)
                                   and spread_pct >= 0):
        return None
    return max(SLIPPAGE_FLOOR_PCT, spread_pct / 2.0)


# ---- evren kapısı --------------------------------------------------------------
@dataclass
class UniverseGateResult:
    """Bir tarama döngüsü için sembol başına piyasa-veri kapısı çıktısı."""
    symbol: str
    eligible: bool
    reasons: Tuple[str, ...] = ()
    price: Optional[float] = None
    spread_pct: Optional[float] = None
    quote_volume_24h: Optional[float] = None
    last_funding_rate: Optional[float] = None
    market_data_age_ms: Optional[int] = None


def eligible_symbols(discovery: DiscoveryResult) -> list:
    """Keşif sonucundan USDT-M LIVE_ELIGIBLE semboller (sıralı, tekrarsız)."""
    seen = []
    for coin in discovery.coins:
        if coin.category != LIVE_ELIGIBLE:
            continue
        for c in coin.contracts:
            if c.venue == VENUE_FAPI and c.category == LIVE_ELIGIBLE:
                if c.symbol not in seen:
                    seen.append(c.symbol)
                break
    return sorted(seen)


def gate_market_data_integrity(symbol: str, *, ticker: Optional[dict],
                               book: Optional[dict], premium: Optional[dict],
                               now_ms: int,
                               max_age_ms: int) -> UniverseGateResult:
    """P0-B (2026-12-13) İŞLEV 1: veri bütünlüğü + tazelik kontrolü.

    Bu kapı YALNIZCA veri sorunlarını belirler (eksik uç, parse hatası,
    ±inf/NaN fiyat-oran-hacim, geçersiz/gelecek/bayat timestamp). Sonuç
    `eligible=False` ise sembol o taramada ANALİZ EDİLEMEZ (veri yoksa
    skor ÜRETİLMEZ — sıfır skor / sahte sinyal YOK). Likidite ve spread
    burada KONTROL EDİLMEZ (P0-B: bunlar execution engelidir, analiz
    engeli değildir).

    Dönen sonuç başarı durumunda ayrıştırılmış price/spread_pct/
    quote_volume_24h/last_funding_rate/market_data_age_ms taşır —
    execution kontrolü (gate_execution_reasons) bunların ÜZERİNDE
    çalışır.
    """
    reasons = []
    if ticker is None or book is None or premium is None:
        # hangi bileşen eksikse görünür; hiçbiri sıfır VARSAYILMAZ
        missing = [n for n, v in (("24hr", ticker), ("bookTicker", book),
                                  ("premiumIndex", premium)) if v is None]
        reasons.append(f"{BR_STALE_MARKET_DATA}:missing={','.join(missing)}")
        return UniverseGateResult(symbol, False, tuple(reasons))

    try:
        last = float(ticker["lastPrice"])
        bid = float(book["bidPrice"])
        ask = float(book["askPrice"])
        qv = float(ticker["quoteVolume"])
        rate = float(premium["lastFundingRate"])
        raw_t = premium.get("time")
        # None ayrı yakalanır (eksik alan ≠ parse hatası; nedeni görünür)
        data_t = int(raw_t) if raw_t is not None else None
    except (KeyError, TypeError, ValueError) as e:
        return UniverseGateResult(
            symbol, False, (f"{BR_STALE_MARKET_DATA}:parse={type(e).__name__}",))

    # AŞAMA 5.1 (2026-12-04): ±inf fiyatlar `> 0` filtresini geçiyordu
    # (fail-open) — isfinite doğrulaması eklendi. NaN zaten `> 0`
    # karşılaştırmalarında False döndüğü için elenir; ±inf elenmiyordu.
    if not (math.isfinite(last) and math.isfinite(bid)
            and math.isfinite(ask)):
        return UniverseGateResult(
            symbol, False, (f"{BR_STALE_MARKET_DATA}:nonfinite_prices",))
    if not (last > 0 and bid > 0 and ask > 0 and ask >= bid):
        return UniverseGateResult(
            symbol, False, (f"{BR_STALE_MARKET_DATA}:invalid_prices",))
    # AŞAMA 5.1 (2026-12-04): funding oranı ve 24h hacim finite değilse RED.
    # Eski kodda NaN qv `qv < min` karşılaştırmasını False yaparak likidite
    # kapısını SESSİZCE geçiyordu; NaN rate aşağı akışta maliyet modelinde
    # tabana dönüşüyordu. İkisi de artık görünür ret nedenidir (fail-closed).
    if not math.isfinite(rate):
        reasons.append(f"{BR_STALE_MARKET_DATA}:nonfinite_funding_rate")
    if not math.isfinite(qv):
        reasons.append(f"{BR_STALE_MARKET_DATA}:nonfinite_quote_volume")
    # EK AŞAMA A (K7) 2026-11-29: timestamp ZORUNLU ve doğrulanmış —
    # age=None üzerinden güvenli kabul YOK (eski davranış fail-open'di).
    age = None
    if data_t is None:
        reasons.append(f"{BR_STALE_MARKET_DATA}:time_missing")
    elif data_t <= 0:
        reasons.append(f"{BR_STALE_MARKET_DATA}:time_invalid={data_t}")
    elif data_t < PREMIUM_TIME_MIN_MS:
        reasons.append(f"{BR_STALE_MARKET_DATA}:time_unit_suspect={data_t}")
    else:
        age = now_ms - data_t
        if age < -PREMIUM_TIME_FUTURE_TOL_MS:
            reasons.append(f"{BR_STALE_MARKET_DATA}:time_future="
                           f"{-age}ms>+{PREMIUM_TIME_FUTURE_TOL_MS}ms")
            age = None
        elif age > max_age_ms:
            reasons.append(f"{BR_STALE_MARKET_DATA}:age={age}ms>"
                           f"{max_age_ms}ms")

    spread_pct = (ask - bid) / last * 100.0 if last > 0 else None
    return UniverseGateResult(
        symbol, not reasons, tuple(reasons), price=last,
        spread_pct=spread_pct, quote_volume_24h=qv,
        last_funding_rate=rate, market_data_age_ms=age)


def gate_execution_reasons(gate: UniverseGateResult, *,
                           min_quote_volume_24h: float,
                           max_spread_pct: float) -> Tuple[str, ...]:
    """P0-B (2026-12-13) İŞLEV 2: işlem yapılabilirlik kontrolü (SAF).

    Likidite (24h qv) ve spread kontrolü — strateji skorlaması TAMAMLANIP
    global sıralamaya GİRDİKTEN SONRA çağrılır; sonucu kaydın
    SCORED_EXECUTION_BLOCKED / EXECUTION_ELIGIBLE durumunu belirler.
    Bu işlev strateji analizini ASLA engellemez (analiz tarafı bu
    işlevin çıktısını skora DEĞİL, yalnızca emir öncesi engele bağlar).

    Veri bütünlüğü zaten gate içinde doğrulanmış varsayılır; bütünlük
    RED ise metrikler None olabilir → işlev sessizce boş döner (analiz
    tarafı o sembolü zaten DATA_INSUFFICIENT olarak işaretlemiştir).
    """
    reasons = []
    qv = gate.quote_volume_24h
    spread = gate.spread_pct
    if qv is not None and qv < min_quote_volume_24h:
        reasons.append(f"{BR_ILLIQUID_24H}:qv={qv:.0f}<"
                       f"{min_quote_volume_24h:.0f}")
    if spread is not None and spread > max_spread_pct:
        reasons.append(f"{BR_SPREAD_TOO_WIDE}:spread={spread:.5f}>"
                       f"{max_spread_pct:.5f}")
    return tuple(reasons)


def gate_market_data(symbol: str, *, ticker: Optional[dict],
                     book: Optional[dict], premium: Optional[dict],
                     now_ms: int, max_age_ms: int,
                     min_quote_volume_24h: float,
                     max_spread_pct: float) -> UniverseGateResult:
    """Piyasa kalitesi kapısı — P0-B (2026-12-13) ile İKİ işlevin bileşimi.

    = gate_market_data_integrity (veri bütünlüğü/tazelik)
    + gate_execution_reasons     (likidite/spread — execution engeli)

    Üretim analiz akışı artık bu bileşimi KULLANMAZ: tarayıcı ve beyin
    önce bütünlük kapısıyla ANALİZ evrenini belirler, strateji skorunu
    üretir, execution nedenlerini SKORLAMADAN SONRA uygular (operatör
    talimatı P0-B 2026-12-13). Bu sarmalayıcı, bileşik semantiğe bağlı
    eski çağıranlar (test/replay uyumluluğu) için korunur; neden sırası
    eski davranışla aynıdır (veri → likidite → spread).
    """
    g = gate_market_data_integrity(
        symbol, ticker=ticker, book=book, premium=premium, now_ms=now_ms,
        max_age_ms=max_age_ms)
    exec_reasons = gate_execution_reasons(
        g, min_quote_volume_24h=min_quote_volume_24h,
        max_spread_pct=max_spread_pct)
    reasons = tuple(g.reasons) + exec_reasons
    return UniverseGateResult(
        symbol, g.eligible and not exec_reasons, reasons,
        price=g.price, spread_pct=g.spread_pct,
        quote_volume_24h=g.quote_volume_24h,
        last_funding_rate=g.last_funding_rate,
        market_data_age_ms=g.market_data_age_ms)


# ---- tarayıcı ------------------------------------------------------------------
class BrainScanner:
    """Sembol+yön başına PredictionRecord üretir (saf — ağ/durum YOK).

    evaluate() girdileri:
      gate       : UniverseGateResult (piyasa kapısı geçilmiş olmalı)
      quality    : canary_quality.QualityModel.compute() çıktısı (None olabilir
                   — warmup/veri eksikliği; None → BR_INSUFFICIENT_HISTORY/
                   BR_NEUTRAL_MOMENTUM yoluna düşer)
      sigma_bar  : motorun EWMA bar volatilitesi (None olabilir)
      momentum   : motor momentum'u m (None olabilir)
      warm       : motor ısındı mı (n >= lookback ve var > 0)
    """

    def __init__(self, *,
                 min_quote_volume_24h: float = DEFAULT_MIN_QUOTE_VOLUME_24H,
                 max_spread_pct: float = DEFAULT_MAX_SPREAD_PCT):
        self.min_quote_volume_24h = min_quote_volume_24h
        self.max_spread_pct = max_spread_pct

    def evaluate(self, symbol: str, direction: int, *, cycle_id: int,
                 now_ms: int, gate: UniverseGateResult,
                 quality: Optional[dict], sigma_bar: Optional[float],
                 momentum: Optional[float], warm: bool,
                 sizing: Optional[dict] = None,
                 execution_reasons: Tuple[str, ...] = ()) -> PredictionRecord:
        assert direction in (1, -1)
        reasons = []
        cal = CALIBRATION_8SYM[direction]

        # bağlam alanları (kayıtta her zaman görünür)
        price = gate.price
        spread_pct = gate.spread_pct
        qv = gate.quote_volume_24h
        rate = gate.last_funding_rate
        score = quality.get("quality_score") if quality else None
        theta = quality.get("quality_threshold") if quality else None
        qpass = quality.get("quality_pass") if quality else None
        mom = momentum
        mom_t = quality.get("momentum_strength") if quality else None
        trend_c = quality.get("trend_confirmation") if quality else None
        vol_ctx = quality.get("volatility_context") if quality else None
        vol_conf = quality.get("volume_confirmation") if quality else None
        regime = regime_label(
            None if mom is None else (mom > 0), vol_ctx)

        hold_bars = cal["oos_hold_bars"]
        costs = roundtrip_cost_pct(spread_pct, rate, hold_bars)
        slip = slippage_estimate_pct(spread_pct)
        # GÖREV 9 §4 (P0) 2026-12-02 — S4 maliyet TEKİKLEŞTİRMESİ:
        # Eski davranış: net = gross − costs → kalibrasyon exp alanı
        # NET_OF_COSTS (sha256 kanıtlı) olduğundan aynı maliyet İKİNCİ KEZ
        # düşülüyordu (Görev 8 §5: LONG edge'in %64'ü, SHORT %98'i fazladan
        # düşülüyordu; LONG/SHORT oranı 32× şişmiş görünüyordu). Yeni
        # davranış: net_edge_pct() kalibrasyonun GÖMÜLÜ maliyetini hesaba
        # katar, yalnızca sembol-bazlı AŞAN kısmı bir kez düşer. Getiri
        # tabanı bilinmiyorsa net=None → fail-closed ret (aşağıda).
        # NOT: 'gross' yerel adı tarihsel olarak kalır — alan, tabanı
        # CALIBRATION_RETURN_BASIS ile tanımlı kalibrasyon beklentisidir.
        gross = cal["oos_expectancy_pct"]             # %-nokta (alan tahmini)
        net = net_edge_pct(gross, costs, hold_bars)
        uncertainty = calibration_uncertainty_pct(direction)
        prob = cal["oos_win_rate"]

        # --- kapılar (sıra: veri → kalite → maliyet → execution) ---
        # P0-B (2026-12-13): `gate` artık VERİ BÜTÜNLÜĞÜ sonucudur (likidite/
        # spread YOK); execution nedenleri `execution_reasons` parametresiyle
        # STRATEJİ SKORU ÜRETİLDİKTEN SONRA buraya gelir — skor her durumda
        # hesaplanır ve kayda girer, execution engeli yalnız CANDIDATE
        # olmayı ve emir öncesini etkiler.
        if not gate.eligible:
            reasons.extend(gate.reasons)
        # EK AŞAMA A (K7) 2026-11-29: provenance — eligible kapı MUTLAKA
        # doğrulanmış yaş kanıtı (market_data_age_ms) taşır. Taşımayan bir
        # kapı (gelecekteki refactor) aday ÜRETEMEZ: tazelik kontrolü bir
        # sonraki modülde atlanamaz (fail-closed).
        if gate.eligible and gate.market_data_age_ms is None:
            reasons.append(f"{BR_STALE_MARKET_DATA}:age_missing")
        if not warm:
            reasons.append(BR_INSUFFICIENT_HISTORY)
        if quality is None:
            # warm ama skor None → nötr momentum (m == 0) veya pencere eksik
            if warm and mom == 0:
                reasons.append(BR_NEUTRAL_MOMENTUM)
            elif warm:
                reasons.append(f"{BR_INSUFFICIENT_HISTORY}:quality_windows")
        elif score is not None and theta is not None and not qpass:
            # yapısal olarak: ters yön momentumu skoru %65 üst bileşensiz
            # bırakır (canary_quality dokümantasyonu) — ayrı kodla görünür
            if mom is not None and (mom > 0) != (direction > 0):
                reasons.append(BR_QUALITY_BELOW_THRESHOLD + ":momentum_opposite")
            else:
                reasons.append(f"{BR_QUALITY_BELOW_THRESHOLD}:"
                               f"score={score:.1f}<{theta:.1f}")
        # K1 (2026-12-05): momentum tükenmesi — kalite GEÇSE BİLE |mom_t|
        # TRAIN P95'i aşan sinyal RED (tükenmiş trend girişi zarar kökü).
        # mom_t None → ret YOK (fail-closed: eksik metrik uydurulmaz).
        # Eşik None → kapı kapalı (yalnız V4_INTRABAR_ONLY araştırma
        # varyantı; VariantOverride süreci belleğinde).
        if mom_t is not None and MOMENTUM_EXHAUSTION_MAX_MOM_T is not None \
                and abs(mom_t) > MOMENTUM_EXHAUSTION_MAX_MOM_T:
            reasons.append(f"{BR_MOMENTUM_EXHAUSTED}:"
                           f"mom_t={mom_t:+.3f}>"
                           f"{MOMENTUM_EXHAUSTION_MAX_MOM_T}")
        # K2 (2026-12-05): volatilite rejim tavanı — vol_reg TRAIN P95'i
        # aşan rejim RED. vol_reg None → ret YOK (fail-closed). Eşik None
        # → kapı kapalı (V4 varyantı).
        if vol_ctx is not None and VOLATILITY_CEILING_MAX_VOL_REG is not None \
                and vol_ctx > VOLATILITY_CEILING_MAX_VOL_REG:
            reasons.append(f"{BR_VOL_TOO_HIGH}:"
                           f"vol_reg={vol_ctx:.3f}>"
                           f"{VOLATILITY_CEILING_MAX_VOL_REG}")
        if costs is None:
            reasons.append(f"{BR_COSTS_EXCEED_EXPECTED_EDGE}:costs_uncomputable")
        # AŞAMA 5.1 (2026-12-04): `net <= 0` NaN'de False dönerdi (fail-open
        # — NaN net geçerli sayılıyordu). `not (net > 0)` NaN ve −inf net'i
        # de RED eder; +inf net zaten costs=None yolunda elenir.
        elif net is not None and not (net > 0):
            reasons.append(f"{BR_COSTS_EXCEED_EXPECTED_EDGE}:"
                           f"net={net:+.3f}%<=0")
        # GÖREV 9 §4: getiri tabanı sözleşmesi bilinmiyorsa otomatik işlem
        # beklentisi ÜRETİLMEZ (fail-closed — tahmini varsayımla net edge
        # icat edilmez). net_edge_pct() bu durumda None döner; ret sebebi
        # ayrıca açıktır.
        elif net is None and CALIBRATION_RETURN_BASIS not in ("NET_OF_COSTS",
                                                              "GROSS"):
            reasons.append(f"{BR_COSTS_EXCEED_EXPECTED_EDGE}:"
                           f"return_basis_unknown="
                           f"{CALIBRATION_RETURN_BASIS!r}")

        # P0-B (2026-12-13): execution engelleri STRATEJİ KAPILARINDAN SONRA
        # uygulanır — kayıt skorlanmış ve global sıralamaya girmiştir; bu
        # nedenler yalnız CANDIDATE olmayı ve gerçek emir öncesini etkiler.
        reasons.extend(execution_reasons)

        if reasons:
            decision = DECISION_REJECTED
        else:
            decision = DECISION_CANDIDATE

        # AŞAMA 5.1 (2026-12-04): aday kaydında getiri tabanı şeffaflık notu
        # (COST_BASIS_NOTE) — karar gerekçesi loglarda/kayıtta görünür.
        notes = (COST_BASIS_NOTE,) if decision == DECISION_CANDIDATE else ()

        # P0-B: skor ÜRETİLDİKTEN sonraki işlem yapılabilirlik durumu.
        # execution_reasons verilmişse (yeni akış) durum her zaman kesin;
        # verilmemişse None (eski çağıranlar — uyumluluk).
        execution_status = None
        if execution_reasons or gate.eligible:
            execution_status = (EXECUTION_STATUS_BLOCKED
                                if execution_reasons
                                else EXECUTION_STATUS_ELIGIBLE)

        return PredictionRecord(
            symbol=symbol, direction=direction, ts=now_ms, cycle_id=cycle_id,
            decision=decision, regime=regime, signal_score=score,
            quality_threshold=theta, quality_pass=qpass,
            calibrated_probability=prob, probability_is_calibrated=False,
            expected_gross_return_pct=round(gross, 4),
            expected_net_return_pct=(round(net, 4)
                                     if net is not None else None),
            expected_transaction_costs_pct=(round(costs, 4)
                                            if costs is not None else None),
            funding_estimate_pct=(round(
                hold_bars * max(FUNDING_FLOOR_PER_BAR,
                                abs(rate) * 100.0 / 2.0), 4)
                if rate is not None else None),
            slippage_estimate_pct=(round(slip, 4)
                                   if slip is not None else None),
            prediction_uncertainty_pct=uncertainty,
            stop_distance_pct=(sizing or {}).get("stop_distance_pct"),
            expected_holding_bars=hold_bars,
            expected_holding_hours=round(hold_bars * 4.0, 1),
            rejection_reasons=tuple(reasons),
            price=price, spread_pct=spread_pct, quote_volume_24h=qv,
            market_data_age_ms=gate.market_data_age_ms,
            last_funding_rate=rate, momentum=mom, mom_t=mom_t,
            trend_confirmation=trend_c, volatility_context=vol_ctx,
            volume_confirmation=vol_conf, sigma_bar=sigma_bar,
            sigma_annualized=(sigma_bar * math.sqrt(6.0 * 365.0)
                              if sigma_bar else None),
            sizing=sizing, notes=notes, execution_status=execution_status)


def cycle_decision(records) -> str:
    """Döngü kararı: aday YOK → NO_TRADE (yapay sinyal ÜRETİLMEZ)."""
    for r in records:
        if r.decision == DECISION_CANDIDATE:
            return DECISION_CANDIDATE
    return DECISION_NO_TRADE
