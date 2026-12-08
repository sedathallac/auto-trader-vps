#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""dev_holdout_split_20261207.py — Talimat C Aşama 2 §6: geliştirme/holdout
bölünme TASLAĞI (manifest üreticisi).

KULLANILAN BİLGİLER (yalnız veri kapsamı — performans/sinyal/getiri
HİÇBİR şey hesaplanmaz ve okunmaz):
  - pilot_ranges_20261206.json: sembol başına first/last ts, bar sayısı
  - dosya hash'leri (kaynak veri sabitleme)

KURALLAR (ön-tanımlı):
  ZAMAN:
    - DEV: veri başlangıcı → 2024-12-31 23:59:59.999 UTC
    - EMBARGO: 2025-01-01 → 2025-01-31 (31 gün ≥ ileri ufuk 30 bar=5g
      + tampon; purge her iki yanda)
    - HOLDOUT: 2025-02-01 00:00 UTC → pencere sonu (2026-12-05)
    - pencere sonu kaynaklı yapay bitişler (last_ts ≥ pencere sonu − 35g)
      GERÇEK DELİST SAYILMAZ → 'censored_at_window_end'
  SEMBOL:
    - temel varlık grubu: USDT son-eki at, öndeki '1000' önekini at
      (1000CATUSDT ≡ CATUSDT aynı grupta)
    - deterministik atama: sha256("{SEED}:{base}") ilk 8 heks → %1000
      < 700 → DEV grubu, değilse HOLDOUT grubu (seed 20261207)
    - post-split listelenen (first_ts ≥ holdout başı) → doğrulayıcı
      hücrelerden DIŞLANIR ('post_split_listing')
    - embargo penceresinde listelenen → doğrulayıcı hücrelerden DIŞLANIR
    - delikli veri (n_bars < süreklilik beklenenı) → HOLDOUT'tan
      DIŞLANIR, DEV'de bayrakla kalır
    - holdout değerlendirmesi için warm-up: first_ts ≤ DEV sonu

  SEÇENEKLER:
    - Seçenek 1: kronolojik holdout (dev semboller × holdout dönem) +
      sembol holdout (holdout semboller × TAM zaman çizgisi)
    - Seçenek 2 (ÖNERİLEN): kesişim nihai holdout — holdout semboller ×
      holdout dönem; çapraz hücreler (dev×holdout-dönem, holdout×dev-
      dönem) yalnız İKİNCİL doğrulama için
    - Gerekçe: Seçenek 2'de nihai holdout hücresi, dev analizlerinin
      dokunduğu (sembol, dönem) uzayının tamamının DIŞINDADIR — yapısal
      sızıntı önleme; Seçenek 1'in sembol-holdout'u tam zaman çizgisi
      okumalarıyla sızıntı riski taşır.

Çıktı: manifest TASLAĞI (PROPOSED_NOT_FROZEN — operatör onayı olmadan
dondurulmaz). Holdout performansı/sinyali HİÇBİR şekilde hesaplanmaz.
"""
import argparse
import datetime
import hashlib
import json
import os

BAR_MS = 4 * 3600 * 1000
DAY_MS = 86_400_000

SEED = 20261207
DEV_PCT = 70                      # temel-varlık yüzdesi DEV grubuna
DEV_END_MS = None                 # aşağıda UTC'den hesaplanır
EMBARGO_DAYS = 31
HOLDOUT_START_ISO = "2025-02-01T00:00:00Z"
ARTIFICIAL_END_GRACE_DAYS = 35    # pencere sonu − 35g ≥ last_ts → yapay


def _utc_ms(iso):
    return int(datetime.datetime.fromisoformat(
        iso.replace("Z", "+00:00")).timestamp() * 1000)


DEV_END_MS = _utc_ms("2024-12-31T23:59:59.999Z")
HOLDOUT_START_MS = _utc_ms(HOLDOUT_START_ISO)


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def base_asset(sym):
    b = sym[:-4] if sym.endswith("USDT") else sym
    return b[4:] if b.startswith("1000") else b


def group_of(sym):
    x = int(hashlib.sha256(f"{SEED}:{base_asset(sym)}".encode()
                           ).hexdigest()[:8], 16) % 1000
    return "dev" if x < DEV_PCT * 10 else "holdout"


def classify(sym, r, window_end_ms):
    """Sembol sınıflaması (yalnız veri-kapsamı kuralları)."""
    first, last, n_bars = r["first_ts"], r["last_ts"], r["n_bars"]
    expected = (last - first) // BAR_MS + 1
    end_class = ("censored_at_window_end"
                 if last >= window_end_ms - ARTIFICIAL_END_GRACE_DAYS * DAY_MS
                 else "true_delist")
    start_class = ("pre_split_listing" if first < HOLDOUT_START_MS
                   else "post_split_listing")
    integrity = "contiguous" if n_bars >= expected else "has_gaps"
    return end_class, start_class, integrity


def bars_in(r, a, b):
    """[a,b] dönemine düşen yaklaşık bar sayısı (delikler yok sayılır)."""
    lo = max(r["first_ts"], a)
    hi = min(r["last_ts"], b)
    return max(0, (hi - lo) // BAR_MS + 1) if hi >= lo else 0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ranges", required=True)
    ap.add_argument("--hash-files", action="append", default=[],
                    help="manifest'e hash'i yazılacak dosyalar")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    with open(args.ranges) as f:
        ranges = json.load(f)
    syms = ranges["symbols"]
    window_end_ms = ranges["window_end_ts"]

    manifest = {
        "date": "2026-12-07",
        "status": "PROPOSED_NOT_FROZEN — operatör onayı beklenir",
        "seed": SEED,
        "time_axis": {
            "dev_end_utc": "2024-12-31T23:59:59.999Z",
            "embargo": ["2025-01-01T00:00:00Z",
                        "2025-01-31T23:59:59.999Z"],
            "embargo_days": EMBARGO_DAYS,
            "holdout_start_utc": HOLDOUT_START_ISO,
            "window_end_utc": datetime.datetime.fromtimestamp(
                window_end_ms / 1000, datetime.timezone.utc).isoformat(),
            "purge_rule": "ileri ufuk 30 bar (5 gün) + tampon; embargo "
                          "her iki sınırda uygulanır",
            "artificial_end_rule": f"last_ts >= pencere sonu − "
                                   f"{ARTIFICIAL_END_GRACE_DAYS}g → "
                                   f"censored_at_window_end (delist DEĞİL)",
        },
        "symbol_axis": {
            "grouping": "temel varlık (USDT eki ve 1000 öneki atılır)",
            "assignment": f"sha256('{SEED}:' + base) ilk 8 heks % 1000 "
                          f"< {DEV_PCT * 10} → dev",
            "exclusion_rules": {
                "post_split_listing": "first_ts >= holdout başı → "
                                      "doğrulayıcı hücreler DIŞI",
                "embargo_window_listing": "dev sonu < first_ts < holdout "
                                          "başı → doğrulayıcı hücreler DIŞI",
                "has_gaps": "n_bars < süreklilik beklentisi → HOLDOUT "
                            "DIŞI, DEV'de bayraklı",
                "warmup": "holdout değerlendirmesi first_ts <= dev sonu "
                          "gerektirir"},
        },
        "source_hashes": {os.path.basename(p): _sha256_file(p)
                          for p in [args.ranges] + args.hash_files},
    }

    cells = {"dev_core": [], "final_holdout": [],
             "secondary_time": [], "secondary_symbol": [],
             "excluded": []}
    detail = {}
    for sym, r in sorted(syms.items()):
        end_c, start_c, integ = classify(sym, r, window_end_ms)
        grp = group_of(sym)
        rec = {"group": grp, "end_class": end_c, "start_class": start_c,
               "integrity": integ}
        detail[sym] = rec
        if start_c == "post_split_listing":
            rec["exclusion"] = "post_split_listing"
            cells["excluded"].append(sym)
        elif r["first_ts"] > DEV_END_MS:
            rec["exclusion"] = "embargo_window_listing"
            cells["excluded"].append(sym)
        elif grp == "dev":
            # geliştirme çekirdeği: dev semboller × dev dönemi
            rec["cells"] = ["dev_core", "secondary_time"]
            cells["dev_core"].append(sym)
        else:   # holdout grubu
            if integ != "contiguous":
                rec["exclusion"] = "has_gaps_holdout_excluded"
                # yalnız dev-dönemi ikincil hücrede kalabilir
                rec["cells"] = ["secondary_symbol"]
                cells["secondary_symbol"].append(sym)
            else:
                rec["cells"] = ["final_holdout", "secondary_symbol"]
                cells["final_holdout"].append(sym)

    dev_a, dev_b = 0, DEV_END_MS
    ho_a, ho_b = HOLDOUT_START_MS, window_end_ms
    stats = {}
    for name, symlist, (a, b) in [
            ("dev_core(dev sembol×dev dönem)", cells["dev_core"],
             (dev_a, dev_b)),
            ("final_holdout(holdout sembol×holdout dönem)",
             cells["final_holdout"], (ho_a, ho_b)),
            ("secondary_time(dev sembol×holdout dönem)",
             cells["dev_core"], (ho_a, ho_b)),
            ("secondary_symbol(holdout sembol×dev dönem)",
             cells["secondary_symbol"] + cells["final_holdout"],
             (dev_a, dev_b))]:
        stats[name] = {
            "n_symbols": len(symlist),
            "approx_bars": sum(bars_in(syms[s], a, b) for s in symlist)}

    counts = {}
    for sym, rec in detail.items():
        for key in ("group", "end_class", "start_class", "integrity"):
            counts[f"{key}:{rec[key]}"] = counts.get(
                f"{key}:{rec[key]}", 0) + 1

    manifest["split"] = {
        "dev_symbols": sorted(cells["dev_core"]),
        "holdout_symbols": sorted(cells["final_holdout"]),
        "secondary_symbol_holdout_symbols": sorted(
            set(cells["secondary_symbol"] + cells["final_holdout"])),
        "excluded_symbols": sorted(cells["excluded"]),
        "per_symbol_detail": detail,
        "cell_stats": stats,
        "class_counts": counts,
        "options_comparison": {
            "option_1": "ayrı holdoutlar: dev×holdout-dönem VE holdout-"
                        "semboller×tam-çizgi (tam-çizgi okuması sızıntı "
                        "riski taşır)",
            "option_2_RECOMMENDED": "kesişim nihai holdout: holdout-sembol "
                                    "× holdout-dönem; çapraz hücreler yalnız "
                                    "ikincil doğrulama; dev uzayı ile "
                                    "YAPISAL ayrık",
            "sample_loss_note": "Seçenek 2, holdout sembollerinin dev-"
                                "dönem verisini nihai hüküm için kullanmaz "
                                "(yalnız ikincil hücre) — bu bir 'kayıp' "
                                "değil, sızıntı-önleme marjıdır."},
    }

    with open(args.out, "w") as f:
        json.dump(manifest, f, indent=1, sort_keys=True,
                  ensure_ascii=False)
    print(json.dumps({k: manifest[k] for k in
                      ("status", "seed", "time_axis", "source_hashes")},
                     indent=1, ensure_ascii=False))
    print("cell_stats:", json.dumps(stats, indent=1))
    print("class_counts:", json.dumps(counts, indent=1))
    print(f"dev={len(cells['dev_core'])} holdout="
          f"{len(cells['final_holdout'])} excluded="
          f"{len(cells['excluded'])}")


if __name__ == "__main__":
    main()
