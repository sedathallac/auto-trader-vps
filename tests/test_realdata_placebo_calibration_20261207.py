#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_realdata_placebo_calibration_20261207.py — Aşama 2.1 §4:
GERÇEK VERİYLE PLACEBO KALİBRASYONU (Test A v2'nin gerçek-veri doğrulaması).

ÖN-KAYITLI PARAMETRELER (bu dosyanin commit'i koşumdan ÖNCE yapılır;
sonuç görülmeden değiştirilemez):

  AMAÇ: sentetik Test A v2 kalibrasyonunun (FWER 0,0472) gerçek piyasa
  verisi yapısıyla (fat tails, eşzamanlı hareket, volatilite
  kümelenmesi, delist sansürü) bozulup bozulmadığını ölçmek. Placebo =
  rastgele giriş (gerçek strateji hipotezi YOK); H0 altında gözlem
  kontrollerle değişebilir → p üstte-tekdüze; Holm aile α=0,05.

  VERİ: YALNIZ GELİŞTİRME çekirdeği (dev_core 274 sembol × dev dönemi,
  2019-09 → 2024-12-31). HOLDOUT DOKUNULMAZ: sonuç hesapları yalnız
  ts ≤ DEV_END barlarını kullanır (giriş + 30 bar ileri ufuk dahi dev
  içinde kalmalı — bölünme sınırı purge'u).

  SLOT TANIMI (veri-kapsamı kuralları, performans YOK):
    - geçerli gün = 6 tamamlanmış 4h bar; günlük qv = qv toplamı
    - likidite kapısı: önceki ≤30 geçerli günün medyanı ≥ 7 gözlemle
      ≥ 5.000.000 USDT (protokol v1 §2.2 — karar anı dondurulmuş)
    - warm-up: günden önce ≥410 kapalı bar
    - giriş = günün ilk barı kapanışı; sonuç = 30 bar ileri kapanış
    - net = yön × ileri getiri − 0,323 % sabit maliyet (p'de iptal
      olur; gerçekçilik için)

  AİLE YAPISI (Test A v2 ile aynı zincir):
    - havuz = 20 ardışık takvim günü (≥4 geçerli gün; pencere dev
      içinde); her aile kendi havuzunu çeker (rejim çeşitliliği)
    - varyant = 4; çekim = 4 gün × 3 yuva = 12 sinyal (Test A yapısı)
    - gözlem = çekim 0; kontrol = 4.999 yeniden çekim (aynı havuz)
    - gün seçimi geri-koymalı (Test A v2 idx semantiği); yuva seçimi
      gün içinde geri-koymalı (gerçek yuvadan; belgelenmiş sadeleştirme
      — gözlem ve kontrollerde AYNEN simetrik → değiştirilebilirlik
      korunur)
    - yön = çekim başına rastgele ±1 (yön-çifti aynası)
    - p = (1 + #{kontrol ≥ gözlem}) / 5000 → Holm step-down

  TEKRAR/SAYILAR: R = 10.000 aile, seed 20261210, TEK ATIŞ.
    (10.000 aile: Wilson yarı-genişlik hedefi p=0,05'te ≈0,0043)

  KABUL: FWER_nokta ∈ [0,020; 0,050] VE Wilson_üst ≤ 0,055 VE
  yarı-genişlik ≤ 0,0045. Başarısızsa Test A/B v2 NİHAİ BENİMSENMİŞ
  SAYILMAZ ve strateji keşif koşusu KAPALI kalır. Başarılı olması
  gerçek stratejiye PASS vermez.

BU ÇALIŞMA PLACEBO/RASTGELE-GİRİŞ KALİBRASYONUDUR — strateji
performans keşfi DEĞİLDİR; holdout verisi OKUNMAZ; sonuçlar canlı
başarı kanıtı DEĞİLDİR.

Koşum: /usr/bin/python3 -m unittest tests.test_realdata_placebo_
calibration_20261207 -v  (numpy 1.26; venv'te numpy YOK).
"""
import datetime
import json
import math
import os
import unittest
from collections import defaultdict

import numpy as np
import pytest

# ---- önceden sabitlenmiş parametreler (yukarıdaki ön-kayıt) --------------
ALPHA_FAMILY = 0.05
N_VARIANTS = 4
M_CONTROLS = 4999
DRAWS = M_CONTROLS + 1
K_DAYS = 4                    # çekim başına gün-kümesi sayısı
SLOTS_PER_DAY = 3             # küme başına yuva (Test A: 3'lü kümeler)
POOL_WINDOW_DAYS = 20
MIN_VALID_DAYS_IN_POOL = 4
HORIZON_BARS = 30
WARMUP_BARS = 410
LIQ_WINDOW_DAYS = 30
LIQ_MIN_OBS = 7
LIQ_MIN_QV = 5_000_000.0
COST_PCT = 0.323

R_FAMILIES = 10_000
SEED = 20261210
FWER_POINT_RANGE = (0.020, 0.050)
FWER_WILSON_UPPER_MAX = 0.055
WILSON_HALFWIDTH_TARGET = 0.0045

DAY_MS = 86_400_000
BAR_MS = 4 * 3600 * 1000
DEV_END_MS = int(datetime.datetime(
    2024, 12, 31, 23, 59, 59, 999000, tzinfo=datetime.timezone.utc
).timestamp() * 1000)

DATA_V2 = os.path.expanduser(
    "~/canary-realdata-20261205/data/klines_4h_ohlc_v2")
DATA_DELIST = os.path.expanduser(
    "~/canary-realdata-20261205/data/delist_archive_v1/ohlc_4h")
MANIFEST = os.path.expanduser(
    "~/canary-realdata-20261205/pipeline_full/"
    "dev_holdout_split_manifest_v2_20261207.json")


def wilson_ci(k, n, z=1.959963985):
    p = k / n
    denom = 1.0 + z * z / n
    centre = (p + z * z / (2.0 * n)) / denom
    half = z * math.sqrt(p * (1.0 - p) / n + z * z / (4.0 * n * n)) / denom
    return centre - half, centre + half


def _holm(p):
    """Holm step-down, aile alfa. Dönüş: (aile_red, varyant_başı_red)."""
    m = p.shape[1]
    order = np.argsort(p, axis=1)
    ps = np.take_along_axis(p, order, axis=1)
    thr = ALPHA_FAMILY / (m - np.arange(m))
    ok = ps <= thr
    nrej = np.cumprod(ok, axis=1).sum(axis=1)
    fam = nrej > 0
    rank = np.empty_like(order)
    rows = np.arange(p.shape[0])[:, None]
    rank[rows, order] = np.arange(m)[None, :]
    per = rank < nrej[:, None]
    return fam, per


# ---- veri hazırlığı (yalnız dev; holdout barları sonuca GİRMEZ) ----------

def load_symbol(sym):
    for d in (DATA_V2, DATA_DELIST):
        p = os.path.join(d, sym + ".json")
        if os.path.exists(p):
            with open(p) as f:
                raw = json.load(f)
            items = sorted((int(k), v) for k, v in raw.items())
            ts = np.array([t for t, _ in items], dtype=np.int64)
            close = np.array([v[0] for _, v in items], dtype=float)
            qv = np.array([v[2] for _, v in items], dtype=float)
            return ts, close, qv
    return None


def symbol_slots(ts, close, qv, counters):
    """Geçerli (gün, ileri-getiri) yuvaları + kapsam sayaçları.

    counters: warmup_excluded / fwd_excluded (likidite kapısını geçen
    günlerden) — 'eksik veri nedeniyle değerlendirilemeyen' sayımı.
    """
    day_id = ts // DAY_MS
    uniq, inv = np.unique(day_id, return_inverse=True)
    counts = np.bincount(inv)
    qvsum = np.bincount(inv, weights=qv)
    valid = counts == 6                       # 6 tamamlanmış bar
    vd = uniq[valid]
    vq = qvsum[valid]
    # yalnız dev dönemi günleri (dev-sonu SONRASI günler yuva olamaz;
    # sayaçlar da yalnız dev günlerini saysın — holdout dokunulmaz)
    in_dev = vd * DAY_MS <= DEV_END_MS
    vd, vq = vd[in_dev], vq[in_dev]
    n = len(vd)
    if n == 0:
        return []
    # likidite: önceki ≤30 geçerli günün medyanı (≥7 gözlem)
    med = np.full(n, np.nan)
    for j in range(LIQ_MIN_OBS, n):
        lo = max(0, j - LIQ_WINDOW_DAYS)
        med[j] = np.median(vq[lo:j])
    gate = med >= LIQ_MIN_QV                  # nan → False (fail-closed)
    # giriş = günün ilk barı
    entry_idx = np.searchsorted(ts, vd * DAY_MS)
    ok_warm = entry_idx >= WARMUP_BARS
    counters["warmup_excluded"] += int((gate & ~ok_warm).sum())
    fwd_idx = entry_idx + HORIZON_BARS
    has_fwd = fwd_idx < len(ts)
    ok_fwd = np.zeros(n, bool)
    ok_fwd[has_fwd] = ts[fwd_idx[has_fwd]] <= DEV_END_MS   # purge sınırı
    counters["fwd_excluded"] += int((gate & ok_warm & ~ok_fwd).sum())
    ok = gate & ok_warm & ok_fwd
    if not ok.any():
        return []
    rets = (close[fwd_idx[ok]] / close[entry_idx[ok]] - 1.0) * 100.0
    return list(zip(vd[ok].tolist(), rets.tolist()))


def prepare():
    """dev_core yuvaları + havuz başlangıçları + kapsanım istatistikleri."""
    with open(MANIFEST) as f:
        dev_core = json.load(f)["cells"]["dev_core"]["symbols"]
    day_slots = defaultdict(list)
    counters = {"warmup_excluded": 0, "fwd_excluded": 0,
                "missing_data": [], "loaded": 0,
                "invalid_days": 0}
    slot_year = defaultdict(int)
    for sym in dev_core:
        loaded = load_symbol(sym)
        if loaded is None:
            counters["missing_data"].append(sym)
            continue
        counters["loaded"] += 1
        ts, close, qv = loaded
        day_id = ts // DAY_MS
        uniq, inv = np.unique(day_id, return_inverse=True)
        counters["invalid_days"] += int((np.bincount(inv) != 6).sum())
        for day, ret in symbol_slots(ts, close, qv, counters):
            day_slots[day].append(ret)
            slot_year[int(datetime.datetime.fromtimestamp(
                day * DAY_MS / 1000, datetime.timezone.utc
            ).year)] += 1
    day_arr = {d: np.array(v) for d, v in day_slots.items()}
    valid_days = sorted(d for d, v in day_slots.items()
                        if len(v) >= SLOTS_PER_DAY)
    day_set = set(valid_days)
    dev_end_day = DEV_END_MS // DAY_MS
    first_day = min(day_slots) if day_slots else 0
    good_starts = []
    for s in range(int(first_day), int(dev_end_day) - POOL_WINDOW_DAYS + 1):
        cnt = sum(1 for d in range(s, s + POOL_WINDOW_DAYS) if d in day_set)
        if cnt >= MIN_VALID_DAYS_IN_POOL:
            good_starts.append(s)
    stats = {
        "n_dev_symbols": len(dev_core),
        "n_loaded": counters["loaded"],
        "n_missing_data": len(counters["missing_data"]),
        "n_total_slots": sum(len(v) for v in day_slots.values()),
        "n_valid_days_ge3slots": len(valid_days),
        "n_good_pool_starts": len(good_starts),
        "warmup_excluded_slots": counters["warmup_excluded"],
        "fwd_excluded_slots": counters["fwd_excluded"],
        "invalid_partial_days": counters["invalid_days"],
        "slots_by_year": dict(sorted(slot_year.items())),
    }
    return day_arr, good_starts, stats


def build_pool(start, day_arr, day_set):
    days = [d for d in range(start, start + POOL_WINDOW_DAYS)
            if d in day_set]
    rets = np.concatenate([day_arr[d] for d in days])
    counts = np.array([len(day_arr[d]) for d in days], dtype=np.int64)
    offsets = np.zeros(len(days), dtype=np.int64)
    offsets[1:] = np.cumsum(counts)[:-1]
    return counts, offsets, rets


def run_calibration(rng, n_families, day_arr, good_starts, day_set):
    """(n_families, 4) p-değerleri → Holm. (Ayrı fonksiyon: /tmp duman
    testi küçük parametreyle çağırabilir — hüküm vermez.)"""
    pvals = np.empty((n_families, N_VARIANTS))
    pool_cache = {}
    for fam in range(n_families):
        start = int(good_starts[rng.integers(0, len(good_starts))])
        if start not in pool_cache:
            pool_cache[start] = build_pool(start, day_arr, day_set)
        counts, offsets, rets = pool_cache[start]
        m = len(counts)
        day_pick = rng.integers(0, m, (N_VARIANTS, DRAWS, K_DAYS))
        c = counts[day_pick]                                  # (V,D,K)
        u = rng.random((N_VARIANTS, DRAWS, K_DAYS, SLOTS_PER_DAY))
        s_idx = (u * c[..., None]).astype(np.int64)
        flat = offsets[day_pick][..., None] + s_idx
        r = rets[flat]                                        # (V,D,K,S)
        dirs = rng.integers(0, 2, r.shape) * 2.0 - 1.0
        stat = (dirs * r).mean(axis=(2, 3)) - COST_PCT        # (V,D)
        obs = stat[:, 0]
        ge = (stat[:, 1:] >= obs[:, None]).sum(axis=1)
        pvals[fam] = (1.0 + ge) / DRAWS
    return pvals


class TestRealDataPlaceboFWER(unittest.TestCase):
    """Gerçek dev verisiyle placebo aile-FWER kalibrasyonu (tek atış)."""

    # TC001 (trial_registry_ext_20261207.csv, result_status=FAIL,
    # değişmez kayıt — Talimat F §5): gerçek-veri placebo kalibrasyonu
    # marjinal red aldı (FWER Wilson CI'ı nominali içeriyor → Test A/B
    # v2 benimsenmez). Bu test BİLİNÇLİ kırmızıdır: iddialar, seed ve
    # eşikler DOKUNULMAZ (silme/gevşetme yasak). strict xfail yalnız
    # süit sayımında dürüst etiketleme sağlar; XPASS (beklenmedik geçiş)
    # yine başarısız sayılır.
    @pytest.mark.xfail(
        strict=True,
        reason="TC001 immutable FAIL — placebo gerçek-veri kalibrasyonu "
               "marjinal red; düzeltme/gevşetme yasak (§5)")
    def test_placebo_fwer_single_shot(self):
        day_arr, good_starts, stats = prepare()
        print(f"\n[PLACEBO veri] {json.dumps(stats, indent=1,
              ensure_ascii=False)}")
        self.assertGreaterEqual(stats["n_good_pool_starts"], 100,
                                "havuz başlangıcı yok denecek kadar az")
        # ---- TEK ATIŞ (ön-kayıtlı seed; PASS hükmü yalnız burada) -----
        rng = np.random.default_rng(SEED)
        p = run_calibration(rng, R_FAMILIES, day_arr, good_starts,
                            set(day_arr))
        fam, per = _holm(p)
        n_fam_rej = int(fam.sum())
        n_hyp_rej = int(per.sum())
        fwer = n_fam_rej / R_FAMILIES
        fpr = n_hyp_rej / (R_FAMILIES * N_VARIANTS)
        lo, hi = wilson_ci(n_fam_rej, R_FAMILIES)
        half = (hi - lo) / 2.0
        print(f"\n[PLACEBO DOĞRULAMA] aile={R_FAMILIES} "
              f"kontrol/çekim={DRAWS} varyant={N_VARIANTS} "
              f"Holm alfa={ALPHA_FAMILY} seed={SEED}")
        print(f"  aile-red: {n_fam_rej}; varyant-red: {n_hyp_rej}")
        print(f"  FWER={fwer:.4f}  Wilson95=[{lo:.4f}, {hi:.4f}] "
              f"yarı-genişlik={half:.4f} (hedef <= "
              f"{WILSON_HALFWIDTH_TARGET})")
        print(f"  varyant-başı FPR={fpr:.4f}")
        print(f"  kabul: FWER ∈ {FWER_POINT_RANGE}, "
              f"Wilson_üst <= {FWER_WILSON_UPPER_MAX}")
        self.assertGreaterEqual(fwer, FWER_POINT_RANGE[0],
                                "placebo prosedürü aşırı-konservatif")
        self.assertLessEqual(fwer, FWER_POINT_RANGE[1],
                             "placebo FWER nominal alfa üzeri: gerçek "
                             "veride kontrol YOK — Test A/B v2 nihai "
                             "benimsenemez")
        self.assertLessEqual(hi, FWER_WILSON_UPPER_MAX,
                             "Wilson üst sınırı kabul eşiğini aşıyor")
        self.assertLessEqual(half, WILSON_HALFWIDTH_TARGET,
                             "MC belirsizliği hedefi aşıyor")


if __name__ == "__main__":
    unittest.main(verbosity=2)
