#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""testb_power_realistic_20261207.py — TALİMAT D / §2 A2: Test B gücü
YALNIZ gerçekçi etki büyüklükleriyle (C1/C2); sayım-sonrası etkin n
güncellemesi.

KURALLAR (talimat D §2 A2):
  - Güç yalnız gerçekçi δ ile raporlanır: C1 = 0,3023 %/işlem ve
    C2 = 0,4887 %/işlem (ikisi de PROPOSED senaryo — BENİMSİNMEDİ).
  - Büyük sentetik δ = 5 %/işlem YALNIZ 'yapay ölçek' etiketiyle
    karşılaştırma amaçlı listelenir; strateji yeterliliği kanıtı
    OLARAK SUNULMAZ.
  - Sayım-sonrası etkin n güncellemesi: K2 count-only sayımının
    dev_core hücresi sonuçlarından (ham flip sayısı n, bağımsız gün
    kümesi k) koşullu sd yeniden hesaplanır.
  - C2'nin gerçek maliyet-model belirsizliğini temsil ettiği
    kanıtlanamaz → MME UNRESOLVED kalır (bu script MME ÜRETMEZ).

Analitik zincir (A2.1 §6 denetimiyle aynı formüller; koşuma dokunulmaz):
  eşleştirilmiş koşullu varyans:
      sd²(n, k) = σ² · (0,30/k + 0,40/n) + (exec/√n)²
  (piyasa payı 0,30σ² eşleştirmede iptal olur — Test A/B v2 tasarımı)
  koşullu z = δ / sd; Holm ilk-adım eşiği z₀ = Φ⁻¹(1 − 0,05/4) = 2,2414
  ilk-adım güç = Φ(z − z₀)
Yerleşim doğrulaması: (n=102, k=34) → sd = 1,890 (A2.1 §6 ile birebir).
"""
import argparse
import json
import math

PHI_INV_FIRST_STEP = 2.2414          # Φ⁻¹(1 − 0,0125)  (Holm α/4)
SIGMA_TRADE_PCT = 16.737            # Görev C V0 (n=12, düşük hassasiyet)
W_MARKET = 0.30                     # iptal olur (eşleştirme)
W_CLUSTER = 0.30
W_IDIO = 0.40
EXEC_NOISE_PCT = 0.5
DELTA_C1 = 0.3023                   # PROPOSED — benimsenmedi
DELTA_C2 = 0.4887                   # PROPOSED — benimsenmedi
DELTA_SYNTH = 5.0                   # yalnız 'yapay ölçek' karşılaştırması
POWER_TARGET = 0.80


def phi(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def cond_sd(n, k):
    var = (SIGMA_TRADE_PCT ** 2) * (W_CLUSTER / k + W_IDIO / n) + \
        (EXEC_NOISE_PCT / math.sqrt(n)) ** 2
    return math.sqrt(var)


def first_step_power(delta, n, k):
    return phi(delta / cond_sd(n, k) - PHI_INV_FIRST_STEP)


def n_required(delta, k, target=POWER_TARGET, z_t=0.8416):
    """Güç hedefi için gereken n (ilk-adım; k sabit; sayısal tarama).
    Φ⁻¹(0,80) = 0,8416."""
    n = 1
    while n < 10_000_000:
        if delta / cond_sd(n, k) - PHI_INV_FIRST_STEP >= z_t:
            return n
        n = int(n * 1.05) + 1
    return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--count-json", required=True,
                    help="K2 signal_count_only_20261207.json")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    with open(args.count_json) as f:
        counts = json.load(f)
    dev = counts["cells"]["dev_core"]
    n_count = dev["raw_flips_total"]
    k_count = dev["effective_clusters"]["distinct_decision_days"]

    setups = [
        ("TEST_B_v2_YERLESIK (n=102, k=34)", 102, 34, "yerleşik tasarım"),
        ("SAYIM_SONRASI_dev_core (n=%d, k=%d gün)" % (n_count, k_count),
         n_count, k_count,
         "K2 count-only sayım — ÜST SINIR (brain filtreleri dahil değil)"),
    ]
    deltas = [
        ("C1_0.3023_PROPOSED", DELTA_C1),
        ("C2_0.4887_PROPOSED", DELTA_C2),
        ("SENTETIK_5.0_YAPAY_OLCEK", DELTA_SYNTH),
    ]

    rows = []
    for sname, n, k, note in setups:
        for dname, d in deltas:
            sd = cond_sd(n, k)
            pw = first_step_power(d, n, k)
            rows.append({
                "setup": sname, "n": n, "k_clusters": k,
                "delta_label": dname, "delta_pct_per_trade": d,
                "conditional_sd": round(sd, 4),
                "z": round(d / sd, 4),
                "holm_first_step_threshold_z": PHI_INV_FIRST_STEP,
                "first_step_power": round(pw, 4),
                "note": note,
            })

    # yerleşim doğrulaması
    sd_legacy = cond_sd(102, 34)
    verification = {
        "legacy_check": "sd(102, 34) = %.3f (A2.1 §6: 1,890 — birebir "
                        "doğrulama)" % sd_legacy,
        "legacy_power_C1": round(first_step_power(DELTA_C1, 102, 34), 4),
        "legacy_power_C2": round(first_step_power(DELTA_C2, 102, 34), 4),
        "legacy_power_synth5": round(
            first_step_power(DELTA_SYNTH, 102, 34), 4),
    }

    # gereken n (güç 0,80; k = sayım-sonrası gün kümesi)
    req = {
        "k_assumed_days": k_count,
        "n_for_power_080_C1": n_required(DELTA_C1, k_count),
        "n_for_power_080_C2": n_required(DELTA_C2, k_count),
        "n_counted_available_upper_bound": n_count,
        "note": "gerekli n sayımdaki mevcut üst sınırla karşılaştırılır; "
                "eksikse keşif geçişi güç açısından YETERSİZ",
    }

    out = {
        "date": "2026-12-07",
        "authority": "Talimat D §2 A2 — gerçekçi-δ gücü; sayım-sonrası "
                     "etkin n güncellemesi",
        "labels": {
            "c1_c2_status": "PROPOSED — hiçbiri benimsenmedi",
            "synthetic_delta_5": "YAPAY ÖLÇEK — strateji yeterlilik "
                                 "kanıtı DEĞİL, yalnız karşılaştırma",
            "c2_representation": "INSUFFICIENT → MME UNRESOLVED (bu "
                                 "script MME üretmez)",
            "power_verdict_template": "güç < 0,50 → keşif geçişi "
                                      "yetersiz-güç raporlanır",
        },
        "formula": "sd²(n,k) = σ²(0,30/k + 0,40/n) + (0,5/√n)²; "
                   "güç = Φ(δ/sd − 2,2414)",
        "verification_against_a21": verification,
        "count_source": {
            "file": "signal_count_only_20261207.json (K2)",
            "dev_core_raw_flips": n_count,
            "dev_core_distinct_days": k_count,
            "upper_bound_caveat": "brain kalite/maliyet filtreleri ve "
                                  "kapasite-2 sayıma DAHİL DEĞİL",
        },
        "power_table": rows,
        "n_required_for_power_080": req,
    }
    with open(args.out, "w") as f:
        json.dump(out, f, indent=1, sort_keys=True, ensure_ascii=False)
    print(json.dumps(out, indent=1, sort_keys=True, ensure_ascii=False))


if __name__ == "__main__":
    main()
