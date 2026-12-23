# CANARY V2 — Gerçek Para Hazırlık Görevi FİNAL KANIT RAPORU (BÖLÜM 6, 2026-12-23)

Görev: "CANARY V2 — gerçek para hazırlık planı + tüm eksik/test kapatma".
Worktree: `~/canary-v2-strategy-p0-closure-20261220-worktree`, dal
`spec/strategy-p0-closure-20261220`, taban `1208297`. Push YOK.
Canlı emir / private API / VPS erişimi YOK (görev 2.10 §29.1 gereği
"hazırlık + test" kapsamı).

---

## 6.1 — Commit zinciri (git show --stat)

| Commit | İçerik | Değişiklik |
|---|---|---|
| `0cda3a5` | BÖLÜM 1-2: boşluk matrisi + koruma test denetimi + R-03/A3/A8 testleri | 6 dosya, +909 |
| `b7c82c5` | BÖLÜM 3: HYP-001-NET prereg + ön çalışma; HYP-002 maliyet duvarı | 7 dosya, +1177 |
| `fdb849b` | BÖLÜM 4: §12.6 kapsamı + tatbikatlar + G5 hükmü | 2 dosya, +142 |
| `1cac30e` | BÖLÜM 5: canlı geçiş kapı kontrol listesi | 1 dosya, +129 |
| (bu commit) | BÖLÜM 6: regresyon kanıtı + bu final rapor | 2 dosya |

**Toplam (kanıt: `git diff --shortstat 1208297..2e6cd29`):**

```
 18 files changed, 2465 insertions(+)
```

18 dosya = 14 rapor/JSON (`reports/` 6 + `results/` 6 + `research/prereg_*` 2)
+ 2 test dosyası (`tests/test_a3_a8_operator_drills_20261222.py`,
`tests/test_r03_fencing_drill_20261222.py`) + 2 araç
(`tools/hyp001/net_prelim.py`, `tools/hyp002/second_scale_costwall.py`).
Commit bazlı toplam: 6+7+2+1+2 = 18 dosya; 909+1177+142+129+108 = 2465 satır.
Mevcut hiçbir dosya değiştirilmedi (tamamı YENİ dosya).

## 6.2 — sha256 kanıt zinciri (diskten, 2026-12-23)

| Dosya | sha256 (ilk 16) |
|---|---|
| results/readiness_gap_matrix.json | 8eea4db0dc51cbe0 |
| reports/CANARY_V2_READINESS_GAP_20261222.md | 477a48392a9139d7 |
| results/protection_test_matrix.json | bde962ac895d6574 |
| reports/CANARY_V2_PROTECTION_TEST_AUDIT_20261222.md | ff1f222439ccb97a |
| tests/test_r03_fencing_drill_20261222.py | 6d9a38f78a1e3fd7 |
| tests/test_a3_a8_operator_drills_20261222.py | ce44090eb4612699 |
| tools/hyp001/net_prelim.py | e085a5c0157e1c42 |
| results/hyp001_net_prelim.json | c048b248fb024843 |
| research/prereg_hyp001_net_20261222.json | ba2c9f35278027f0 |
| research/prereg_hyp002_second_scale_20261223.json | 6ebc79bb9190cd0b |
| tools/hyp002/second_scale_costwall.py | c0e6fdc98ab89bb5 |
| results/hyp002_second_scale_prelim.json | 0186106fc934dfa7 |
| reports/CANARY_V2_HYP001_NET_PREREG_PRELIM_20261223.md | 35c8776a3bd21af8 |
| results/risk_oms_integrity_matrix.json | 3ae4be0a66803174 |
| reports/CANARY_V2_RISK_OMS_INTEGRITY_20261223.md | 552067f6548192ef |
| reports/CANARY_V2_LIVE_READINESS_CHECKLIST_20261222.md | b9862444ec50dced |
| results/regression_g6.txt | 5d100f15545e6af7 |

**Kilitli prereg koruması:** `prereg_w21_w24.json` sha256
`9def2de8ffbdd906…` — görev başında verilen değerle AYNI (değişmedi);
research worktree temiz (HEAD `3fabd39`). Holdout HİÇ okunmadı.

## 6.3 — Tam regresyon (kabul kriteri): GEÇTİ

`python3 -m pytest tests/ -q` → **2636 passed, 118 skipped, 1 xfailed,
33 subtests passed, 861,88 sn, EXIT=0.** Kapsam: tests/ tam dizin
(takipsiz test_market_data_recorder_*.py dahil — kapsam gerekçesi
results/regression_g6.txt içinde). Silinen/gevşetilen test: 0.
BÖLÜM 2'de yazılan 13 yeni test bu sayının içinde (izole koşumda da
13 passed in 2,10 sn doğrulandı).

### 6.3.1 — Test sayısı farkı açıklaması (2636 vs 2669): KAPSAM_FARKI

Önceki G5 koşumu (`~/canary-v2-research-w21-w24-20261221/results/regression_g5.txt`,
2026-12-22) **2669 passed** idi; bu koşum (BÖLÜM 6, 2e6cd29, 2026-12-23)
**2636 passed**. Fark **33 test**'tir. Etiket: **KAPSAM_FARKI** (kayıp YOK).

Kanıt (git + dosya sayımı, 2026-12-23):

| Ölçüm | Bu worktree (2e6cd29) | research worktree (3fabd39) | Fark |
|---|---|---|---|
| `git ls-files 'tests/*.py' \| wc -l` | 174 (173 üst-düzey + `guard/sitecustomize.py`) | 190 (189 + `guard/sitecustomize.py`) | 16 |
| diskte `ls tests/*.py \| wc -l` (üst düzey) | 187 (173 izlenen + 14 takipsiz mdr) | 189 (tamamı izlenen) | 2 |
| `def test_` tüm diskteki tests/*.py | 2755 (2626 izlenen + 129 takipsiz mdr) | 2788 (tamamı izlenen) | 33 |
| izlenen `def test_` | 2626 | 2788 | 162 |
| `git ls-files 'tests/'` toplam | 175 (174 .py + `run_guarded.sh`) | 190 .py | — |

Fark dosya bazında (research-only 4 dosya vs bu-dal-only 2 dosya):

- Research-only **4 dosya** (bu worktree'de YOK — takipsiz mdr dosyaları
  HARİÇ): `test_hyp001_gross_ceiling_20261222.py` (7), `test_w21_audit_recompute_20261221.py` (13),
  `test_w22_leader_robustness_20261222.py` (11), `test_w23_run_families_20261221.py` (15)
  = **46 test** (`pytest --collect-only` → `46 tests collected`).
- Bu-dal-only **2 dosya** (research worktree'de YOK): `test_a3_a8_operator_drills_20261222.py` (9),
  `test_r03_fencing_drill_20261222.py` (4) = **13 test** (`--collect-only` → `13 tests collected`).
- 46 − 13 = **33 test** — fark tam olarak budur: araştırma dalındaki 4
  W21-W24 araştırma test dosyası bu worktree'nin taban dalında (1208297 +
  bu görevin 4 commit'i) yoktur; bu dalda yazılan 13 yeni drill testi de
  research worktree'de yoktur.

Test kaybı kontrolü (base 1208297 → HEAD 2e6cd29):
`git diff --diff-filter=D --name-only 1208297..HEAD -- tests/` → **0 dosya**;
`git diff --diff-filter=A` → yalnız 2 dosya (yukarıdaki drill dosyaları).
`git ls-tree -r --name-only 1208297 tests/ | grep '\.py$' | wc -l` = 172;
HEAD = 174. Takipsiz 14 mdr test dosyası (129 `def test_`) her iki koşumda
da kapsama dahildir (research worktree'de izlenen 14 mdr dosyası ile aynı
14 dosya; `comm -12` = 14).

Not: 2669 satırındaki "G4 2660 + 9 yeni" açıklaması research worktree'nin
kendi dal geçmişine aittir (W21-W24 araştırma dalı, `regression_g5.txt` satır 12);
bu worktree'nin dal hattının sayımı değildir. Kayıp yok; kapsam farkı var.

## 6.4 — Geri dönüş planı

```
git revert <bu-commit> 1cac30e fdb849b b7c82c5 0cda3a5
```

Commit'ler yalnızca YENİ dosya ekler; hiçbir mevcut dosyayı
değiştirmez → revert çakışmasız. Takipsiz dosyalar
(market_data_recorder/, .venv-bench/, spec/, test_market_data_recorder_*.py)
bu görevin değildir; commit edilmedi, dokunulmadı.

## 6.5 — Sonuç özeti (bölüm bazlı)

- **B1:** 49 madde — 28 FIXED / 19 PARTIAL / 1 OPEN / 1 NA;
  operatör kararları (D1-D7 + A3/A4/A7/A8) hepsi BEKLİYOR.
- **B2:** 10 koruma senaryosu — 6 VAR / 4 KISMİ / 0 YOK;
  13 yeni deterministik test, tamamı geçti.
- **B3:** 2 prereg PROPOSED (kilit operatörde); HYP-001-NET keşif
  net −9,7831 bps CI95 [−17,6367; −1,9294] → FALSIFIED_IN_SAMPLE;
  HYP-002 1s tam-öngörü payı 0/4 sembol → INCONCLUSIVE_DATA
  (işaret aleyhte; maker/D4 tek yaşayan alternatif).
- **B4:** §12.6 — 7 VAR / 4 KISMİ / 1 YOK (fee-unknown kanıtsız);
  G5 hükmü FAIL, 5 bloklayıcı açık.
- **B5:** G1-G8 hepsi AÇIK; 7 mutlak bloklayıcıdan **0/7 geçildi**
  → canlı emir YASAK; "canlıya hazır" ifadesi hiçbir çıktıda yok.
- **B6:** regresyon GEÇTİ (bu bölüm); kanıt zinciri yukarıda.

## DOĞRULANMADI

- Kapı durumları ve §12.6 eşleşmeleri bu görevin okuma/ölçümleriyle
  yazıldı; bağımsız reviewer doğrulaması YOK.
- Ücret sabiti 5 bps/taraf PROVISIONAL (hesap-specific kanıt B5).
- Prereg'ler kilitli değil → tüm strateji hükümleri keşif düzeyinde.
- HYP-002 kayıtları ~10 dk / tek rejim; doğrulayıcı koşum ≥7 gün
  kayıt + fee kanıtı gerektirir.
