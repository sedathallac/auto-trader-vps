#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""test_realdata_placebo_r2_calibration_20261207.py — TALİMAT D / K1:
GERÇEK-VERİ PLACEBO KALİBRASYONU r2 (operatör seçeneği (a) ile yeniden koşum).

ÖN-KAYIT (bu dosyanın commit'i koşumdan ÖNCE yapılır; sonuç görülmeden
değiştirilemez):

  YETKİ: operatör Talimat D §1 K1 (2026-12-07) — önceki 10.000-aile
  koşumu (seed 20261210) FAIL oldu (FWER 0,0508; Wilson üst 0,0553 —
  marjinal, CI nominal 0,05'i içeriyordu). Operatör YENİ kabul kuralını
  sonuç görülmeden benimsedi:

    KABUL (TEK KAPI): Wilson %95 GÜVEN ARALIĞI ÜST SINIRI <= 0,055.
    NOKTA TAHMİNİ (FWER nokta değeri) KAPI DEĞİLDİR — yalnız raporlanır.
    Yarı-genişlik yalnız raporlanır (kapı değil; R=50.000 ile ≈0,0019).

  YÖNTEM: DEĞİŞMEDİ — önceki modüldeki prepare()/run_calibration()/
  _holm()/wilson_ci() oldidüğü gibi import edilir (aynı DGP, aynı
  havuz/yuva/likidite/warm-up/purge kuralları, aynı Holm zinciri).
  Değişen YALNIZCA: R = 50.000 aile (eskiden 10.000), SEED = 20261211
  (yeni), kabul kuralı (üstte).

  VERİ: YALNIZ GELİŞTİRME çekirdeği (dev_core 274 sembol × dev dönemi,
  2019-09 → 2024-12-31; sonuç hesapları yalnız ts <= DEV_END barları).
  HOLDOUT DOKUNULMAZ.

  TEK ATIŞ: Rerun veya sonuç-sonrası yöntem ayarı YASAK. Bu koşu ve
  eski FAIL koşumu ikisi de deneme kaydında saklanır.

  Başarısız olması halinde: Test A/B v2 nihai benimsenmiş sayılmaz ve
  strateji keşif koşusu kapalı kalır. Başarılı olması gerçek stratejiye
  PASS vermez (placebo/null kalibrasyonudur — performans keşfi DEĞİL).

Koşum: /usr/bin/python3 -m unittest tests.test_realdata_placebo_r2_
calibration_20261207 -v  (numpy 1.26; venv'te numpy YOK).
"""
import json
import os
import unittest

from tests.test_realdata_placebo_calibration_20261207 import (
    DATA_DELIST,
    DATA_V2,
    MANIFEST,
    N_VARIANTS,
    _holm,
    prepare,
    run_calibration,
    wilson_ci,
)

# ---- CI-hermetiklik (CI run 48746234421 RED, 2026-12-11) --------------------
# Bu test OPERATÖR LOKALİNDEKİ gerçek-veri araştırma artefaktlarını okur
# (repo dışı: klines/delist arşivi + dev/holdout bölünme manifesti).
# Artefakt yoksa (örn. GitHub runner) SKIPPED raporlanır — sahte veriyle
# PASS ÜRETİLMEZ. Bu skip OOS/placebo kalibrasyon kanıtının YERİNE
# GEÇMEZ: kanıt yalnızca gerçek artefaktlarla koşulan tek-atış koşumdur.
_REALDATA_OK = all(os.path.exists(p) for p in
                   (DATA_V2, DATA_DELIST, MANIFEST))
_SKIP_REALDATA = (
    "gerçek-veri araştırma artefaktı bu makinede yok "
    "(~/canary-realdata-20261205 data/delist arşivi + bölünme manifesti) "
    "— SKIPPED; OOS/placebo kalibrasyon kanıtının yerine GEÇMEZ")

# ---- önceden sabitlenmiş parametreler (K1; yukarıdaki ön-kayıt) -----------
R_FAMILIES = 50_000
SEED = 20261211
FWER_WILSON_UPPER_MAX = 0.055      # TEK kabul kapısı (nokta koşulu YOK)


@unittest.skipUnless(_REALDATA_OK, _SKIP_REALDATA)
class TestRealDataPlaceboR2FWER(unittest.TestCase):
    """Gerçek dev verisiyle placebo aile-FWER kalibrasyonu r2 (tek atış).
    Artefakt yerel değilse SKIPPED — sahte veriyle PASS ÜRETİLMEZ."""

    def test_placebo_r2_fwer_single_shot(self):
        day_arr, good_starts, stats = prepare()
        print(f"\n[PLACEBO-r2 veri] {json.dumps(stats, indent=1,
              ensure_ascii=False)}")
        self.assertGreaterEqual(stats["n_good_pool_starts"], 100,
                                "havuz başlangıcı yok denecek kadar az")
        # ---- TEK ATIŞ (ön-kayıtlı yeni seed; hüküm yalnız burada) --------
        rng = __import__("numpy").random.default_rng(SEED)
        p = run_calibration(rng, R_FAMILIES, day_arr, good_starts,
                            set(day_arr))
        fam, per = _holm(p)
        n_fam_rej = int(fam.sum())
        n_hyp_rej = int(per.sum())
        fwer = n_fam_rej / R_FAMILIES
        fpr = n_hyp_rej / (R_FAMILIES * N_VARIANTS)
        lo, hi = wilson_ci(n_fam_rej, R_FAMILIES)
        half = (hi - lo) / 2.0
        print(f"\n[PLACEBO-r2 DOĞRULAMA] aile={R_FAMILIES} "
              f"varyant={N_VARIANTS} seed={SEED}")
        print(f"  aile-red: {n_fam_rej}; varyant-red: {n_hyp_rej}")
        print(f"  FWER_nokta={fwer:.4f} (RAPOR — kapı DEĞİL)")
        print(f"  Wilson95=[{lo:.4f}, {hi:.4f}] yarı-genişlik={half:.4f} "
              f"(RAPOR — kapı değil)")
        print(f"  varyant-başı FPR={fpr:.4f}")
        print(f"  KABUL KAPISI (TEK): Wilson_üst <= {FWER_WILSON_UPPER_MAX}")
        # TEK kabul kuralı: Wilson üst <= 0,055 (K1; nokta koşulu
        # operatörce KALDIRILDI — yalnızca raporlanır)
        self.assertLessEqual(
            hi, FWER_WILSON_UPPER_MAX,
            "placebo FWER Wilson üst sınırı kabul eşiğini aşıyor: gerçek "
            "veride kontrol YOK — Test A/B v2 nihai benimsenemez")


if __name__ == "__main__":
    unittest.main(verbosity=2)
