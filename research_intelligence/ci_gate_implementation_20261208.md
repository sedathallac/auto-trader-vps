# C2 — CI VE DEPLOY KAPISI UYGULAMA RAPORU (Talimat E §5)

- **Yetki:** MASTER TALİMAT E §5 (2026-12-07) — "ci_deploy_gate_design_
  20261207.md tasarımının UYGULAMASI; talimat E §5 operatör uygulama
  onayıdır"
- **Tarih:** 2026-12-08 (UTC)
- **Ortam:** worktree `canary-pointintime-20261206`, dal
  `release/canary-live-readiness-20261207`
- **Kanıt dizini:** `~/canary-realdata-20261205/pipeline_full/ci_gate_20261208/`

## 1. Teslim edilen bileşenler

| Bileşen | Konum | Commit |
|---|---|---|
| Kapı zinciri G0-G7 | `scripts/ci_gate.sh` | caf3f62 (+0bebed6 G3 listesi düzeltmesi) |
| G2 import tarayıcı | `scripts/import_all.py` | caf3f62 |
| G6 güvenlik/invariant tarayıcı | `scripts/gate_scan.py` | caf3f62 |
| G7 rapor/hash üreteci | `scripts/gate_report.py` | caf3f62 |
| Kapı-kendisi testleri | `tests/test_ci_gate_20261208.py` | caf3f62 (+bf2d282 self-trip düzeltmesi) |
| Gerçek constructor testleri | `tests/test_real_constructors_ci_20261208.py` | caf3f62 |

Zincir: G0 py_compile → G1 lint → G2 import → G3 hedefli testler →
G4 TAM paket → G5 gerçek constructor → G6 güvenlik/invariant →
G7 rapor/hash. `set -euo pipefail`; PY=/usr/bin/python3; main/VPS'e
BAĞLANMAZ; ağ YASAK.

## 2. Koşumlar (üç deneme, hepsi kanıtlandı)

| Deneme | Commit | Sonuç | Kanıt |
|---|---|---|---|
| 1 | 0bebed6 | **RED exit 9** — kirli ortam: BINANCE_KEY set (değer ASLA okunmadı; yalnız değişken ADI görüldü) | `ci_gate_attempt1_dirty_env_exit9.log` |
| 2 | 0bebed6 | G0 PASS / G1 INSUFFICIENT / G2 PASS / G3 PASS (101p/90s) / G4 FAIL (1 known-red) / G5 PASS (4) / **G6 FAIL (self-trip)** / **RED exit 1** | `ci_gate_attempt2_g6_selftrip_red.log` |
| 3 (FİNAL) | bf2d282 | G0 PASS / G1 INSUFFICIENT / G2 PASS / G3 PASS (102p/90s) / G4 FAIL (1 known-red) / G5 PASS (4) / **G6 PASS (0 ihlal)** / **RED exit 1** | `ci_gate_run.log` |

## 3. Deneme 2'de bulunan ve giderilen kusur: G6 self-trip

**Kök neden:** kapı-kendisi testi `test_planted_bypass_detected`, geçici
dizine yazdığı fixture dizesinde `LiveCanary.__new__(LiveCanary)`
literalini içeriyordu; G6 metin taraması repo `tests/` dizinini
taradığı için kapının KENDİ test dosyası kendini RED yapıyordu
(`tests/test_ci_gate_20261208.py:38`).

**Düzeltme (commit bf2d282, test-tarafı; tarayıcı ZAYIFLATILMADI):**
- planted kalıbı f-string değişkeniyle üretilir — repo kaynağında
  bitişik kalıp YOK; geçici fixture dosyasında kalıp hâlâ TAM
  (yakalama testi hâlâ geçiyor: 12/12 PASS).
- YENİ `test_repo_tests_dir_clean`: repo tests/ dizininin G6'yı
  tetiklemediğini her koşumda doğrular (regression kapısı).
- allowlist GENİŞLETİLMEDİ (zayıflatma yoluna gidilmedi).

**Kanıt:** pytest 12 passed EXIT=0; `scripts/gate_scan.py` direkt:
`__new__ ihlali: 0; secret ihlali: 0` EXIT=0.

## 4. Aşama durumları (deneme 2 → 3 ortak)

- **G0 py_compile PASS** — tüm repo .py söz-dizimi.
- **G1 lint INSUFFICIENT (exit 77)** — flake8 bu ortamda kurulu DEĞİL.
  Talimat E §5: "flake8 yokluğu INSUFFICIENT" — zincir durmaz, sarı
  taşınır. İhlal taraması YAPILAMADI (dürüst kayıt).
- **G2 import PASS** — 272 modül import edildi, 0 hata; 3 BELGELİ
  muafiyet (test_c3.py, test_fixes.py — VPS ad-hoc betikleri;
  BOT_KNOWLEDGE_BASE/EVIDENCE/rc/bash_guard.py — kanıt artefaktı).
  Muafiyetler kodda yorum + bu raporda gerekçeli.
- **G3 hedefli testler PASS** — 101 passed / 90 skipped in 21.90s
  (9 dosya: gerçek constructor, canlı-zincir gap, ESS, güç, MME, kapı
  kendisi, C4 denetim, entry-auth 5.5, stop-integrity 5.4).
- **G4 TAM paket** — 1 FAIL: bilinen Aşama 2.1 kanıt-kırmızı placebo
  testi (TC001: FWER=0.0508 > 0.05 nokta eşiği; Wilson CI nominali
  içeriyor; seed=20261210 deterministik; regresyon DEĞİL — NO-GO
  duruşuyla TASARIM GEREĞİ kırmızı). [Deneme 3 kesin sayıları
  bittiğinde tabloya]
- **G5 gerçek constructor PASS** — LiveCanary gerçek `__init__`
  (tmp + FakeExchange), `__new__` bypass YOK.
- **G6 güvenlik/invariant** — deneme 2'de self-trip RED (§3); bf2d282
  sonrası 0 ihlal. Secret taraması: 0 ihlal; .env izlenmiyor.
- **G7 rapor/hash** — `artifacts/gate/gate_report.json` üretildi;
  kanıt kopyası `~/canary-realdata-20261205/pipeline_full/
  ci_gate_20261208/` altına alınır.

## 5. Karar mantığı

`gate_verdict`: herhangi bir aşama FAIL → **RED**; INSUFFICIENT varsa
ve FAIL yoksa **YELLOW_INSUFFICIENT**; aksi **GREEN**. "CI başarılı
olmadan release adayı 'ready' etiketi alamaz" (talimat E §5).

## 6. Sonuç — FİNAL KOŞUM (deneme 3, commit bf2d282; registry TC011)

**KAPI KARARI: RED (GATE_EXIT=1).**

| Aşama | Durum | Kanıt |
|---|---|---|
| G0 py_compile | PASS (exit 0) | `gate_artifacts/G0_py_compile.exit` |
| G1 lint | **INSUFFICIENT** (exit 77 — flake8 kurulu değil) | `G1_lint.exit` |
| G2 import | PASS (272 modül / 0 hata / 3 belgeli muafiyet) | `G2_import.log` |
| G3 hedefli | PASS — 102 passed / 90 skipped in 22.67s | `G3_targeted_tests.log` |
| G4 TAM paket | **FAIL** — 1 failed, 1950 passed, 98 skipped, 8 subtests in 2331.83s (0:38:51) | `G4_full_suite.log` |
| G5 gerçek constructor | PASS (4 passed) | `G5_real_constructors.log` |
| G6 güvenlik/invariant | **PASS** — `__new__` ihlali: 0; secret ihlali: 0 | `G6_security_invariant.log` |
| G7 rapor/hash | rapor üretildi (exit 1 — RED karar zinciri) | `gate_report.json` |

- G4'ün TEK kırmızısı: `test_placebo_fwer_single_shot` — bilinen
  Aşama 2.1 kanıt-kırmızı testi (TC001; deterministik seed=20261210;
  NO-GO duruşuyla TASARIM GEREĞİ kırmızı; KOD REGRESYONU DEĞİL).
- G6 self-trip düzeltmesi (bf2d282) doğrulandı: 0 ihlal, yeni
  regression testi `test_repo_tests_dir_clean` G3'te geçiyor
  (102 = 101 + 1).
- gate_report.json: verdict RED; commit_sha 06a5dad (RAPOR ZAMANINDAKİ
  HEAD); deploy_rule: "kapı GREEN olsa bile deploy AYRICA operatör
  ELLE kararıdır".
- **Dürüst kayıt — koşum sırası:** kapı bf2d282'de başlatıldı; G4'ün
  uzun süren bölümü sırasında 3 araştırma-döküman commit'i gerçekleşti
  (d2378cf, 822e770, 06a5dad — `git diff bf2d282..06a5dad --name-only`
  ile doğrulandı: YALNIZ .md ve .csv; HİÇBİR .py değişmedi). Test yüzeyi
  koşum boyunca bf2d282 ile özdeş kaldı; commit_sha rapor zamanındaki
  HEAD'i yansıtır.

**Kanıt dosyaları** (`~/canary-realdata-20261205/pipeline_full/
ci_gate_20261208/`): `ci_gate_run.log` (sha256 74c04312…3007),
`gate_artifacts/gate_report.json` (sha256 90b509e7…095),
`gate_artifacts/G4_full_suite.log` (sha256 29804573…db53) + tüm aşama
log/exit dosyaları; deneme 1-2 logları aynı dizinde saklı.

**§5 Sınıflandırması: VERIFIED (kapı uygulaması ve koşumu) / RED
(kapı kararı).** Kapı doğru çalışıyor: kirli ortamda koşmayı reddediyor
(deneme 1), kendi testindeki self-trip'i yakalıyor (deneme 2),
düzeltme sonrası temiz (deneme 3), ve bilinen kanıt-kırmızı testi
yüzünden RED kalıyor — §12 push yasağıyla tutarlı.
