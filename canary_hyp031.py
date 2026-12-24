"""canary_hyp031.py — HYP-031 (haftalık kesitsel momentum: mom+max+turn
kompozit, kartil long/short) DONMUŞ SPEC hesaplama modülü.

KAYNAK — kilitli prereg (operatör onayı 2026-12-23):
  research/prereg_hyp031_mommax_turn_20261223.json
  (sha256 e884cae…, kilit 2026-12-23T11:30Z)
  lookback_L=336h, holding_H=168h, rebalance_step=168h; faktörler:
  mom  = close(t)/close(t−336h) − 1        (pozitif dönüşümlü DEĞİL —
        ham oran; spec'te "positive" = faktör yönü long-taraflı)
  max  = lookback içinde 24h aralıklı ardışık getiri dizisinin en büyüğü
  turn = qv(son 168h) / qv(önceki 168h penceresi)
  composite = z(mom)+z(max)+z(turn)  (kesitsel, örneklem stdev)
  kartil q=0.25: üst kartil LONG, alt kartil SHORT; kesit ≥ 5 sembol.

REFERANS UYGULAMA (semantik birebir — üretim ızgarası):
  tools/hyp006/forward_eval_hyp031.py. Üretim, saat-dizin aritmetiğini
  MUTLAK zaman damgası aritmetiğiyle eşler (kayıt verisi saatlik düzgün
  ızgaradadır; i ↔ t birebir). BİLİNÇLİ ASİMETRİ (referans satır:
  qv1 = range(i−167, i+1) → 168 bar; qv0 = range(i−LOOK, i−167) →
  169 bar) BURADA DA BİREBİR KORUNUR — "düzeltmek" spec sapması olur.

ÜRETİM ZAMANLAMA (forward değerlendirici ızgarasıyla hizalı):
  ANCHOR_EPOCH_MS = OOS_START = 2026-12-23T00:00Z (birebir). Hafta
  R = floor((now−A)/168h); çapa barı T_R = A+R·168h açılışlı 1h bardır
  ve KAPANMIŞ olmalı (now ≥ T_R+1h — PIT). İlk geçerli hafta R=2
  (referans: ilk kesit i=LOOK → tL=A; T_R−336h ≥ A). R<2 →
  INSUFFICIENT_HISTORY; çapa kapanmamışsa (haftanın ilk saati) →
  ANCHOR_NOT_CLOSED (bekle — en erken giriş anı open(t+1) spec'i).

EMİR/BOYUTLAMA YOKTUR — bu modül saf hesap kitabıdır; kayıt üretimi
(canary_brain_runner hyp031 arm'i) ve risk katmanı (canary_live) bu
değerleri TÜKETİR. Parametre icat edilMEZ; buradaki her sabit prereg
sabitidir.
"""
from __future__ import annotations

import math
import statistics

# ---- donmuş sabitler (prereg; DEĞİŞTİRİLMEZ) --------------------------------
HOUR_MS = 3_600_000
# 2026-12-23T00:00:00Z — forward değerlendiricinin OOS_START'ı ile BİREBİR
# (datetime(2026,12,23,0,0,tzinfo=utc).timestamp()*1000).
ANCHOR_EPOCH_MS = 1_797_984_000_000
LOOK_H = 336            # lookback_L (saat)
HOLD_H = 168            # holding_H (saat) — üretimde çıkış RİSK KATMANINDA
STEP_H = 168            # rebalance_step (saat)
QUANTILE = 0.25
MIN_CROSS_SECTION = 5   # kesit alt sınırı (spec)
MIN_POINTS = 6          # 24h aralıklı nokta alt sınırı (referans)
MIN_RETS = 4            # ardışık getiri alt sınırı (referans)
# ilk geçerli hafta: R=2 → tL = T_R−336h = A (referans ilk kesit i=LOOK)
# OPERATÖR KARARI 2026-12-24: forward-only prereg yasağı KALDIRILDI
# ("prereg yasağını kaldır, gerçek para ile işlem aç"). MIN_WEEK 2→0:
# R=0 çapası (A=2026-12-23T00:00Z) kapanmış ve lookback tL=A−336h
# (2026-12-09 00:00Z) 600-bar (25 gün) penceresinde MEVCUT olduğundan
# kesit hesaplanabilir. Prereg dosyası/sha'sı DEĞİŞTİRİLMEDİ — sapma
# results/operator_waiver_hyp031_minweek_20261224.json'da kayıtlı.
MIN_WEEK = 0
# 1h kline istek limiti: 336h lookback + 168h içinde-hafta payı = 505 bar
# gereken; 600 bar (ağırlık 5) rahatça örter ve tek istekte kalır.
KLINES_LIMIT_1H = 600
HYP031_MODEL_ID = "hyp031-mommaxturn-20261223"
HYP031_REGIME = "HYP031"

# ---- hafta çözümü (saf — birim test edilir) ---------------------------------
HYP031_STATUS_OK = "OK"
HYP031_STATUS_INSUFFICIENT_HISTORY = "INSUFFICIENT_HISTORY"
HYP031_STATUS_ANCHOR_NOT_CLOSED = "ANCHOR_NOT_CLOSED"


def week_index(now_ms: int) -> int:
    """Zaman damgasının içinde bulunduğu HYP-031 haftası (A'dan itibaren
    168h'lik ızgara; A öncesi → negatif → geçersiz)."""
    return (now_ms - ANCHOR_EPOCH_MS) // (STEP_H * HOUR_MS)


def anchor_open_ms(week: int) -> int:
    """Haftanın çapa barı AÇILIŞ zamanı (1h bar, T_R = A + R·168h)."""
    return ANCHOR_EPOCH_MS + week * STEP_H * HOUR_MS


def resolve_week(now_ms: int):
    """Üretim hafta kararı (saf). Dönüş: (status, week, t_anchor).

    OK                    — çapa barı kapanmış; kesit T_R üzerinde
                            hesaplanabilir.
                            (2026-12-24 operatör kararı: MIN_WEEK=0 —
                            R=0'dan itibaren geçerli; lookback tL
                            600-bar penceresinde.)
    INSUFFICIENT_HISTORY — R < MIN_WEEK (operatör kararıyla 0 → yalnız
                            A öncesi zaman damgaları: week negatif)
    ANCHOR_NOT_CLOSED    — haftanın ilk saati: çapa barı hâlâ oluşuyor;
                            PIT ihlali YOK (bekle; en erken giriş anı
                            open(t+1) — spec entry_timing)."""
    week = week_index(now_ms)
    if week < MIN_WEEK:
        return HYP031_STATUS_INSUFFICIENT_HISTORY, week, None
    t_anchor = anchor_open_ms(week)
    if now_ms < t_anchor + HOUR_MS:
        return HYP031_STATUS_ANCHOR_NOT_CLOSED, week, t_anchor
    return HYP031_STATUS_OK, week, t_anchor


def _finite_positive(v) -> bool:
    return isinstance(v, (int, float)) and math.isfinite(v) and v > 0


def _finite_nonneg(v) -> bool:
    return isinstance(v, (int, float)) and math.isfinite(v) and v >= 0


def compute_cross_section(bars_by_symbol: dict, t_anchor: int):
    """T_R çapa barında kesitsel faktörler + kompozit z (referans semantiği
    BİREBİR — bkz. modül docstring'i; qv pencere asimetrisi 168/169 KASITLI).

    bars_by_symbol: {symbol: {open_ts_ms: (close, quote_volume)}} — yalnız
    KAPANMIŞ 1h barlar (çağıran PIT filtresini uygular).

    Dönüş: (comp, factors)
      comp    = {symbol: composite_z} — kesit < MIN_CROSS_SECTION ise None
      factors = {symbol: {"mom","max","turn"}} — geçerlilik kurallarını
                geçen semboller (comp None olsa bile gözlemlenebilirlik
                için döner)"""
    tL = t_anchor - LOOK_H * HOUR_MS
    factors = {}
    for sym in sorted(bars_by_symbol):
        x = bars_by_symbol[sym]
        if t_anchor not in x or tL not in x:
            continue
        c_now = x[t_anchor][0]
        c_then = x[tL][0]
        if not (_finite_positive(c_now) and _finite_positive(c_then)):
            continue
        # 24h aralıklı noktalar: tL..t dahil (336/24+1 = 15 aday nokta)
        pts = [tL + k * 24 * HOUR_MS for k in range(LOOK_H // 24 + 1)]
        pts = [p for p in pts if p in x]
        if len(pts) < MIN_POINTS:
            continue
        rets = []
        for p0, p1 in zip(pts, pts[1:]):
            # referans: yalnız ÖNCEKİ kapanış > 0 (c1'in işareti serbest
            # — negatif getiri yasal); üretim sertleştirmesi: NaN/±inf
            # kapanış çifti atlanır (temiz veride referansla birebir)
            c0 = x[p0][0]
            c1 = x[p1][0]
            if _finite_positive(c0) and isinstance(c1, (int, float)) \
                    and math.isfinite(c1):
                rets.append(c1 / c0 - 1.0)
        if len(rets) < MIN_RETS:
            continue
        # qv1: [t−167h, t] → 168 bar; qv0: [t−336h, t−168h] → 169 bar
        # (referans aralıkları birebir — asimetri bilinçli, dokunulmaz)
        qv1 = sum(x[t][1] for t in
                  range(t_anchor - 167 * HOUR_MS, t_anchor + HOUR_MS,
                        HOUR_MS) if t in x)
        qv0 = sum(x[t][1] for t in
                  range(t_anchor - LOOK_H * HOUR_MS,
                        t_anchor - 167 * HOUR_MS, HOUR_MS) if t in x)
        if not _finite_nonneg(qv1) or not (_finite_positive(qv0)):
            continue
        factors[sym] = {"mom": c_now / c_then - 1.0,
                        "max": max(rets),
                        "turn": qv1 / qv0}
    if len(factors) < MIN_CROSS_SECTION:
        return None, factors
    # kompozit: kesitsel z toplamı (örneklem stdev; sd==0 → katkı 0 —
    # referans birebir). Sembol sırası sorted → deterministik toplam.
    syms = sorted(factors)
    comp = {s: 0.0 for s in syms}
    for k in ("mom", "max", "turn"):
        vals = [factors[s][k] for s in syms]
        mu = sum(vals) / len(vals)
        sd = statistics.stdev(vals) if len(vals) > 1 else 0.0
        for s, v in zip(syms, vals):
            comp[s] += (v - mu) / sd if sd > 0 else 0.0
    return comp, factors


def select_quartiles(comp: dict):
    """Kompozitten kartil bacakları (referans birebir): artan sıralama,
    kk = max(1, int(n*0.25)); alt kk SHORT, üst kk LONG.

    Dönüş: (longs, shorts) — sembol listeleri (kompozit sırasında)."""
    srt = sorted(comp.items(), key=lambda q: q[1])
    kk = max(1, int(len(srt) * QUANTILE))
    longs = [s for s, _ in srt[-kk:]]
    shorts = [s for s, _ in srt[:kk]]
    return longs, shorts
