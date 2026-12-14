#!/usr/bin/env python3
"""canary_v2_engine.py — ACADEMIC V2 donmuş faktör formüllerinin ÜRETİM portu.

Kaynak (donmuş): canary_research/academic_v2/features.py @ research dalı
ff57667 ("academic_v2: arşiv indirici, loader, features, labels, IC,
placebo (Ö2-Ö6)") — prereg §4'te DONDURULMUŞ 28 faktör (A1-F4). Bu modül
o formülleri KAPALI 4h bar serisinden, araştırma dizinine/DB'lerine
HİÇBİR bağımlılık olmadan (saf stdlib; canary_research importu YOK)
üretim için yeniden uygular. Formüller BİREBİR portlanmıştır; herhangi
bir davranış farkı testlerde altın-değer kilidiyle yakalanır
(tests/test_canary_v2_adapter.py — donmuş kodla karşılaştırmalı kanıt).

PİT SÖZLEŞMESİ (hazırlık belgesi §4; araştırma R2 kesme testiyle
doğrulanmış sözleşmenin aynısı):
  - Faktör değeri sinyal barının KAPANIŞINDA (ts + BAR_MS − 1) bilinir.
    Motor yalnız KENDİSİNE VERİLEN barları okur; çağıran taraf
    barları kapanmış (close_time <= now) filtreler. asof_ms verilirse
    motor yalnız ts + BAR_MS − 1 <= asof_ms barlarını kullanır —
    sonradan gelen barlar değeri DEĞİŞTİRMEZ (ileri-veri erişimi
    konstrüksiyonla imkânsız).
  - <181 çubuk geçmiş VEYA son 181 çubuk 4h ızgarası deliksiz değilse
    faktör YOK (araştırma sözleşmesi: HIST_BARS=181, grid_gap).
  - E ailesi: settlement ts <= sinyal barı close_time olan funding
    olayları (bisect — pencere dışı YOK).
  - F1/F2/F4: BTC getirileri sembolle AYNI 4h ızgarasından; F3: evren
    kesit ortalamasının sembol DIŞINDAKİ hali.

KONTROLLER (CMKT/CSMB/LOGP/MAXR) BİLİNÇLİ OLARAK PORLANMADI: canlı
kompozit yalnız SUPPORTED FAKTÖRLERDEN oluşur (canary_v2_weights.json);
kontroller araştırma tarafında sınıflandırma/FM içindir, canlı skora
GİRMEZ. Kompozit kuralı: eşit ağırlıklı işaret-düzeltmeli z (prereg
§7.2 SHADOW sözleşmesi — canary_v2_adapter).

Girdi biçimleri:
  bars      : [(ts, open, high, low, close, quote_volume), ...] — KAPALI
              4h barlar, artan ts, tekrarsız (üretim: Binance klines).
  funding   : [(ts, rate), ...] — settlement anları artan (E ailesi;
              verilmezse E1/E2/E3 = None + 'no_funding').
  btc_bars  : [(ts, close), ...] — BTCUSDT KAPALI 4h barları (F1/F2/F4;
              verilmezse None + 'no_btc_overlap').
  market_cs : {ts: (toplam_log_getiri, sembol_sayısı)} — analiz evreninin
              TAMAMININ kesit toplamı (sembol kendisi DAHİL; motor F3 için
              kendisini çıkartır — donmuş mkt_sum/mkt_cnt sözleşmesi).
  cols      : hesaplanacak faktör alt kümesi (varsayılan: 28'in tamamı).
"""
from __future__ import annotations

import bisect
import math
import statistics
from typing import Optional, Sequence

BAR_MS = 4 * 3600 * 1000
DAY_MS = 24 * 3600 * 1000
HIST_BARS = 181                 # ≥181 çubuk geçmiş (prereg §2.2 — donmuş)
ANN_4H = math.sqrt(6 * 365)     # 4h bar → yıllıklandırma
MIN_VALID_DAYS = 7              # D ailesi asgari bitmiş gün (donmuş)
MIN_PAIRS_BTC = 120             # F ailesi minimum çift sayısı (donmuş)
MIN_CS_WIDTH = 5                # F3 minimum kesit genişliği (donmuş)

# Donmuş FACTORS envanteri (features.py) — (ad, aile, beklenen işaret).
# Beklenen işaretler LONG-net H1D etiketi sözleşmesiyledir (SHORT için
# mekanik ayna; bkz. canary_v2_adapter.dir_short_z).
FACTORS = [
    ("A1", "trend", +1), ("A2", "trend", +1), ("A3", "trend", +1),
    ("A4", "trend", +1), ("A5", "trend", +1), ("A6", "trend", +1),
    ("B1", "mr", -1), ("B2", "mr", -1), ("B3", "mr", -1), ("B4", "mr", -1),
    ("C1", "vol", -1), ("C2", "vol", -1), ("C3", "vol", -1),
    ("C4", "vol", -1), ("C5", "vol", -1), ("C6", "vol", -1),
    ("D1", "volume", -1), ("D2", "volume", +1), ("D3", "volume", +1),
    ("D4", "volume", -1), ("D5", "volume", -1),
    ("E1", "futures", -1), ("E2", "futures", -1), ("E3", "futures", -1),
    ("F1", "rel", -1), ("F2", "rel", +1), ("F3", "rel", 0), ("F4", "rel", -1),
]
FACTOR_NAMES = [f[0] for f in FACTORS]
EXPECTED_SIGN = {name: sign for name, _, sign in FACTORS}


# ---------------------------------------------------------------- yardımcılar
# (donmuş features.py'den birebir — altın-değer testi farkı yakalar)

def ema_series(vals, n):
    """EMA(n); tohum = ilk n değerin SMA'sı (dondurulmuş)."""
    if len(vals) < n:
        return [None] * len(vals)
    k = 2.0 / (n + 1)
    out = [None] * len(vals)
    s = sum(vals[:n]) / n
    out[n - 1] = s
    for i in range(n, len(vals)):
        s = vals[i] * k + s * (1 - k)
        out[i] = s
    return out


def wilder_smooth(vals, n):
    """Wilder yumuşatma; ilk değer = ilk n toplamı (RSI/ATX bölensiz)."""
    if len(vals) < n:
        return [None] * len(vals)
    out = [None] * len(vals)
    s = sum(vals[:n])
    out[n - 1] = s
    for i in range(n, len(vals)):
        s = s - s / n + vals[i]
        out[i] = s
    return out


def rsi_wilder(closes, n=14):
    if len(closes) < n + 1:
        return [None] * len(closes)
    gains, losses = [], []
    for i in range(1, len(closes)):
        d = closes[i] - closes[i - 1]
        gains.append(max(d, 0.0))
        losses.append(max(-d, 0.0))
    ag = wilder_smooth(gains, n)
    al = wilder_smooth(losses, n)
    out = [None] * len(closes)
    for i in range(n, len(closes)):
        g, l = ag[i - 1], al[i - 1]
        if g is None or l is None:
            continue
        out[i] = 100.0 if l == 0 else 100.0 - 100.0 / (1.0 + g / l)
    return out


def adx_di(highs, lows, closes, n=14):
    """Wilder ADX(14), +DI, −DI. Dönüş: (adx, pdi, mdi) — bar indeksli."""
    m = len(closes)
    adx = [None] * m
    pdi_s = [None] * m
    mdi_s = [None] * m
    if m < 2 * n + 1:
        return adx, pdi_s, mdi_s
    tr, pdm, mdm = [], [], []
    for i in range(1, m):
        h, l, pc = highs[i], lows[i], closes[i - 1]
        tr.append(max(h - l, abs(h - pc), abs(l - pc)))
        up, dn = h - highs[i - 1], lows[i - 1] - l
        pdm.append(up if (up > dn and up > 0) else 0.0)
        mdm.append(dn if (dn > up and dn > 0) else 0.0)
    atr = wilder_smooth(tr, n)
    spdm = wilder_smooth(pdm, n)
    smdm = wilder_smooth(mdm, n)
    dx = []
    for i in range(len(tr)):
        if atr[i] in (None, 0) or spdm[i] is None:
            dx.append(None)
            continue
        pdi = 100.0 * spdm[i] / atr[i]
        mdi = 100.0 * smdm[i] / atr[i]
        pdi_s[i + 1] = pdi
        mdi_s[i + 1] = mdi
        s = pdi + mdi
        dx.append(100.0 * abs(pdi - mdi) / s if s > 0 else None)
    first = next((i for i, v in enumerate(dx) if v is not None), None)
    if first is None or first + n > len(dx):
        return adx, pdi_s, mdi_s
    s = sum(dx[i] for i in range(first, first + n))
    adx[first + n] = s / n
    # dx[i−1] = bar i'nin DX'i; özyineleme son barı (len(dx)) kapsar
    for i in range(first + n + 1, len(dx) + 1):
        d = dx[i - 1]
        adx[i] = adx[i - 1] if d is None else (
            (adx[i - 1] * (n - 1) + d) / n)
    return adx, pdi_s, mdi_s


def corr(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if sx == 0 or sy == 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy)


def ols_beta(ys, xs):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    vx = sum((x - mx) ** 2 for x in xs)
    if vx == 0:
        return None
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / vx


def _btc_returns(btc_bars):
    """[(ts, close)] → {ts: log-getiri} (donmuş _btc_returns ile birebir)."""
    rets = {}
    prev = None
    for ts, c in btc_bars:
        if prev is not None:
            rets[ts] = math.log(c / prev)
        prev = c
    return rets


# ---------------------------------------------------------------- ana hesap

def compute_factors(bars: Sequence[Sequence[float]], *,
                    funding: Optional[Sequence[Sequence[float]]] = None,
                    btc_bars: Optional[Sequence[Sequence[float]]] = None,
                    market_cs: Optional[dict] = None,
                    cols: Optional[Sequence[str]] = None,
                    asof_ms: Optional[int] = None):
    """Sinyal barı = verilen serinin SON kapanmış barı (asof_ms ile
    kısıtlanır). Dönüş: (değerler dict, eksik-nedenleri list).

    değerler dict: istenen her kolon → float | None. HIST_BARS/ızgara
    sözleşmesi bozuksa TÜM kolonlar None döner ve neden listesi
    'insufficient_history' / 'grid_gap' taşır (fail-closed: eksik veriyle
    faktör ÜRETİLMEZ — araştırma sözleşmesi).
    """
    want = list(cols) if cols is not None else list(FACTOR_NAMES)
    unknown = [c for c in want if c not in EXPECTED_SIGN]
    if unknown:
        raise ValueError(f"bilinmeyen faktör kolon(lar)ı: {unknown}")

    # PIT kısıtı: yalnız asof_ms anında KAPANMIŞ barlar (ts+BAR_MS−1
    # sözleşmesi). Seri artan ts ve tekrarsız olmalı.
    rows = [(int(b[0]), float(b[1]), float(b[2]), float(b[3]),
             float(b[4]), float(b[5])) for b in bars]
    if asof_ms is not None:
        rows = [r for r in rows if r[0] + BAR_MS - 1 <= int(asof_ms)]
    n = len(rows)
    values = {c: None for c in want}
    if n < HIST_BARS:
        return values, ["insufficient_history"]
    ts_l = [r[0] for r in rows]
    for j in range(1, n):
        if ts_l[j] <= ts_l[j - 1]:
            return values, ["bar_series_not_ascending"]

    i = n - 1                        # sinyal barı (son kapanmış bar)
    # donmuş ızgara sözleşmesi: son 181 çubuk deliksiz 4h
    if any(ts_l[j + 1] - ts_l[j] != BAR_MS
           for j in range(i - HIST_BARS + 1, i)):
        return values, ["grid_gap"]

    o_l = [r[1] for r in rows]
    h_l = [r[2] for r in rows]
    l_l = [r[3] for r in rows]
    c_l = [r[4] for r in rows]
    qv_l = [r[5] for r in rows]

    # ---- tam-seri ön hesaplar (donmuş _segment_features ile birebir)
    rets = [None] + [math.log(c_l[k] / c_l[k - 1]) for k in range(1, n)]
    rsi = rsi_wilder(c_l, 14)
    adx, pdi, mdi = adx_di(h_l, l_l, c_l, 14)
    ema50 = ema_series(c_l, 50)
    ema12 = ema_series(c_l, 12)
    ema26 = ema_series(c_l, 26)
    macd_line = [None if (a is None or b is None) else a - b
                 for a, b in zip(ema12, ema26)]
    mf = next((k for k, v in enumerate(macd_line) if v is not None), None)
    macd_sig = [None] * n
    if mf is not None:
        for k, v in enumerate(ema_series(macd_line[mf:], 9)):
            if v is not None:
                macd_sig[mf + k] = v
    obv = [0.0] * n
    for k in range(1, n):
        s = 1.0 if c_l[k] > c_l[k - 1] else (
            -1.0 if c_l[k] < c_l[k - 1] else 0.0)
        obv[k] = obv[k - 1] + s * qv_l[k]

    # günlük seri + her bar için bitmiş-gün imleci (tek geçiş — donmuş)
    day_keys, day_o, day_h, day_l, day_c, day_qv = [], [], [], [], [], []
    day_ret = {}
    fin_idx = [0] * n          # bar k'da bitmiş gün sayısı
    cur = -1
    for k, ts in enumerate(ts_l):
        d = ts - ts % DAY_MS
        if cur >= 0 and d != day_keys[cur]:
            if cur >= 1 and day_c[cur - 1] > 0:
                day_ret[cur] = math.log(day_c[cur] / day_c[cur - 1])
            cur += 1
            day_keys.append(d)
            day_o.append(o_l[k])
            day_h.append(h_l[k])
            day_l.append(l_l[k])
            day_c.append(c_l[k])
            day_qv.append(qv_l[k])
        elif cur >= 0:
            day_h[cur] = max(day_h[cur], h_l[k])
            day_l[cur] = min(day_l[cur], l_l[k])
            day_c[cur] = c_l[k]
            day_qv[cur] += qv_l[k]
        else:
            cur = 0
            day_keys.append(d)
            day_o.append(o_l[k])
            day_h.append(h_l[k])
            day_l.append(l_l[k])
            day_c.append(c_l[k])
            day_qv.append(qv_l[k])
        fin_idx[k] = cur        # bugün (d) henüz bitmiş SAYILMAZ

    v = {}
    miss = []
    p = c_l[i]
    lo = i - 180                      # 180 bar pencere alt sınırı (donmuş)
    win_r = rets[lo + 1:i + 1]

    # --- A ailesi (trend)
    v["A1"] = math.log(p / c_l[i - 42])
    v["A2"] = math.log(p / c_l[i - 180])
    v["A3"] = (ema50[i] / ema50[i - 6] - 1.0
               if ema50[i] is not None and ema50[i - 6] else None)
    v["A4"] = ((macd_line[i] - macd_sig[i]) / p
               if macd_line[i] is not None and macd_sig[i] is not None
               else None)
    v["A5"] = adx[i]
    v["A6"] = (pdi[i] - mdi[i]
               if pdi[i] is not None and mdi[i] is not None else None)

    # --- B ailesi (mean reversion)
    v["B1"] = rsi[i]
    c20 = c_l[i - 19:i + 1]
    ma20 = sum(c20) / 20
    sd20 = math.sqrt(sum((x - ma20) ** 2 for x in c20) / 20)  # ddof=0
    v["B2"] = ((p - (ma20 - 2 * sd20)) / (4 * sd20)) if sd20 > 0 else None
    v["B3"] = ((p - ma20) / sd20) if sd20 > 0 else None
    tp_qv = sum((h_l[j] + l_l[j] + c_l[j]) / 3 * qv_l[j]
                for j in range(i - 5, i + 1))
    s_qv = sum(qv_l[i - 5:i + 1])
    v["B4"] = (p / (tp_qv / s_qv) - 1.0) if s_qv > 0 else None

    # --- C ailesi (volatilite)
    trs = [max(h_l[j] - l_l[j], abs(h_l[j] - c_l[j - 1]),
               abs(l_l[j] - c_l[j - 1])) for j in range(i - 13, i + 1)]
    s_tr = sum(trs[:14])
    for x in trs[14:]:
        s_tr = s_tr - s_tr / 14 + x
    v["C1"] = s_tr / 14 / p
    v["C2"] = (statistics.stdev(win_r) * ANN_4H
               if None not in win_r and len(win_r) == 180 else None)
    pk = [math.log(h_l[j] / l_l[j]) ** 2 for j in range(lo + 1, i + 1)]
    v["C3"] = math.sqrt(sum(pk) / len(pk)) * ANN_4H
    gk = [0.5 * math.log(h_l[j] / l_l[j]) ** 2
          - (2 * math.log(2) - 1) * math.log(c_l[j] / o_l[j]) ** 2
          for j in range(lo + 1, i + 1)]
    v["C4"] = math.sqrt(max(sum(gk) / len(gk), 0.0)) * ANN_4H
    # Yang-Zhang: σ²_o = Var(ln(O/C₋₁)), σ²_c = Var(ln(C/O)),
    # k = 0.34/(1.34+(N+1)/(N−1)), N = 180
    ko = [math.log(o_l[j] / c_l[j - 1]) for j in range(lo + 1, i + 1)]
    kc = [math.log(c_l[j] / o_l[j]) for j in range(lo + 1, i + 1)]
    kk = 0.34 / (1.34 + (len(ko) + 1) / (len(ko) - 1))
    v["C5"] = math.sqrt(max(statistics.variance(ko)
                            + kk * statistics.variance(kc), 0.0)) * ANN_4H
    neg = [r for r in win_r if r < 0]
    v["C6"] = (math.sqrt(sum(x * x for x in neg) / len(neg)) * ANN_4H
               if len(neg) >= 10 else None)

    # --- D ailesi (hacim/likidite) — son bitmiş günler
    fi = fin_idx[i]
    d_lo = max(0, fi - 30)
    dq = day_qv[d_lo:fi]
    if fi >= MIN_VALID_DAYS + 1 and dq:
        mean_qv = sum(dq) / len(dq)
        v["D1"] = dq[-1] / mean_qv if mean_qv > 0 else None
        v["D5"] = (statistics.stdev(dq) / mean_qv
                   if mean_qv > 0 and len(dq) >= 2 else None)
        pairs = [(abs(day_ret[j]), day_qv[j])
                 for j in range(d_lo, fi) if j in day_ret and day_qv[j] > 0]
        v["D4"] = (sum(r / q for r, q in pairs) / len(pairs) * 1e6
                   if pairs else None)
    else:
        v["D1"] = v["D4"] = v["D5"] = None
    sq20 = sum(qv_l[i - 19:i + 1])
    v["D2"] = ((obv[i] - obv[i - 20]) / sq20) if sq20 > 0 else None
    mfv = vol20 = 0.0
    for j in range(i - 19, i + 1):
        rng = h_l[j] - l_l[j]
        if rng > 0:
            mfv += qv_l[j] * ((c_l[j] - l_l[j]) - (h_l[j] - c_l[j])) / rng
        vol20 += qv_l[j]
    v["D3"] = (mfv / vol20) if vol20 > 0 else None

    # --- E ailesi (settled funding) — settlement ts <= sinyal close_time
    if funding is not None:
        fund_ts = [int(f[0]) for f in funding]
        fund_rate = [float(f[1]) for f in funding]
    else:
        fund_ts, fund_rate = [], []
    close_ms = ts_l[i] + BAR_MS - 1
    hi = bisect.bisect_right(fund_ts, close_ms)
    if hi >= 1:
        v["E1"] = fund_rate[hi - 1]
        v["E2"] = sum(fund_rate[max(0, hi - 9):hi]) / min(9, hi)
        lo7 = bisect.bisect_right(fund_ts, close_ms - 7 * DAY_MS)
        v["E3"] = sum(fund_rate[lo7:hi])
    else:
        v["E1"] = v["E2"] = v["E3"] = None
        miss.append("no_funding")

    # --- F ailesi (BTC bağıntısı + evren kesiti)
    btc_rets = _btc_returns(btc_bars) if btc_bars is not None else {}
    pairs = [(rets[j], btc_rets[ts_l[j]]) for j in range(lo + 1, i + 1)
             if ts_l[j] in btc_rets]
    if len(pairs) >= MIN_PAIRS_BTC:
        ys = [a for a, b in pairs]
        xs = [b for a, b in pairs]
        beta = ols_beta(ys, xs)
        if beta is not None:
            v["F1"] = beta
            e = [a - beta * b for a, b in pairs]
            v["F2"] = sum(e)
            v["F4"] = statistics.stdev(e) * ANN_4H
        else:
            v["F1"] = v["F2"] = v["F4"] = None
            miss.append("btc_zero_var")
    else:
        v["F1"] = v["F2"] = v["F4"] = None
        miss.append("no_btc_overlap")
    xs3, ys3 = [], []
    for j in range(lo + 1, i + 1):
        r = rets[j]
        t = ts_l[j]
        if r is not None and market_cs is not None \
                and market_cs.get(t, (0.0, 0))[1] >= MIN_CS_WIDTH:
            m_sum, m_cnt = market_cs[t]
            xs3.append((m_sum - r) / (m_cnt - 1))
            ys3.append(r)
    v["F3"] = corr(ys3, xs3) if len(xs3) >= MIN_PAIRS_BTC else None

    for c in want:
        values[c] = v.get(c)
    return values, (miss if miss else [])
