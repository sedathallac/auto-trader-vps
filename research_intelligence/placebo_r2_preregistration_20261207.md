# ÖN-KAYIT — Gerçek-Veri Placebo Kalibrasyonu r2 (Talimat D / K1)

Tarih: 2026-12-07 (koşumdan ÖNCE yazıldı ve hash'lendi).
Yetki: operatör Talimat D §1 K1, seçenek (a) — yeni kabul kuralıyla
yeniden koşum izni. Bu belge koşum başlamadan commit edilir; sonuç
görüldükten sonra değiştirilemez.

## 1. Hipotez (H0) ve amaç

Placebo = rastgele giriş (gerçek strateji hipotezi YOK). H0 altında
gözlem, kontrollerle değişebilir → p üstte-tekdüze (exact). Amaç:
Holm aile-zinciri (α=0,05, 4 varyant) gerçek piyasa verisi yapısıyla
(fat tails, eşzamanlı hareket, volatilite kümelenmesi, delist sansürü)
FWER'i nominalin üstüne taşıyorsa RED. Bu bir NULL kalibrasyonudur —
gerçek stratejiye PASS/FAIL vermez, performans keşfi değildir.

## 2. Yöntem — DEĞİŞMEDİ

Önceki modülün aynen yeniden kullanımı (import; kod değişikliği YOK):
`tests/test_realdata_placebo_calibration_20261207.py` içindeki
`prepare()` / `run_calibration()` / `_holm()` / `wilson_ci()`.

- Veri: YALNIZ dev_core 274 sembol × dev dönemi (2019-09 →
  2024-12-31). Sonuç hesapları yalnız `ts <= DEV_END_MS` barlarını
  kullanır (giriş + 30 bar ileri ufuk dahi dev içinde). HOLDOUT
  DOKUNULMAZ. Delist arşivi dahil (aynı yükleyici).
- Yuva kuralları: geçerli gün = 6 tamamlanmış 4h bar; günlük qv
  toplamı; likidite kapısı = önceki ≤30 geçerli günün medyanı ≥ 7
  gözlemle ≥ 5.000.000 USDT (fail-closed); warm-up ≥ 410 kapalı bar;
  ileri ufuk 30 bar; net = yön × ileri getiri − 0,323 % (p'de iptal).
- Aile yapısı: havuz = 20 ardışık takvim günü (≥4 geçerli gün);
  varyant = 4; çekim = 4 gün × 3 yuva = 12 sinyal; gözlem = çekim 0;
  kontrol = 4.999 yeniden çekim (aynı havuz); yön = çekim başına
  rastgele ±1; p = (1 + #{kontrol ≥ gözlem}) / 5000 → Holm step-down.

## 3. Değişen parametreler (yalnızca bunlar)

| Parametre | Eski koşum (TC001) | Yeni koşum (bu ön-kayıt) |
|---|---|---|
| Aile sayısı R | 10.000 | **50.000** |
| Seed | 20261210 | **20261211** (yeni) |
| Kabul kuralı | FWER_nokta ∈ [0,020; 0,050] VE Wilson_üst ≤ 0,055 VE yarı-genişlik ≤ 0,0045 | **YALNIZCA Wilson_üst ≤ 0,055** (nokta tahmini koşulu operatörce KALDIRILDI; yarı-genişlik yalnız raporlanır) |

## 4. Wilson hesaplama yöntemi (kesin tanım)

`wilson_ci(k, n)` — k = aile-red sayısı, n = R = 50.000, z = 1,959963985
(%95 iki-taraflı normal kuantili):

    p̂ = k/n;  d = 1 + z²/n
    merkez = (p̂ + z²/(2n)) / d
    yarı = z·√(p̂(1−p̂)/n + z²/(4n²)) / d
    CI = [merkez − yarı, merkez + yarı]

KABUL (TEK KAPI): **CI üst sınırı ≤ 0,055**.
FWER nokta değeri ve yarı-genişlik RAPORLANIR, kapı DEĞİLDİR.

## 5. Tek-atış ve kayıt disiplini

- TEK koşu. Rerun veya sonuç-sonrası yöntem/parametre ayarı YASAK.
- Eski 10.000-aile FAIL koşumu (TC001) değiştirilmeden deneme kaydında
  saklanır; yeni koşum ayrı kayıt (TC003) olur.
- Koşum komutu `set -o pipefail` ile; gerçek exit code ve ham çıktı
  log dosyasında saklanır; simülasyon sayısı (R × aile içi çekim),
  aile-red sayısı ve Wilson aralığı raporlanır.

## 6. Sonuç yorumu (önceden bağlanmış)

- Wilson_üst ≤ 0,055 → placebo kalibrasyonu r2 KABUL: Holm zinciri
  gerçek-veri null kontrolünde benimsenir. Bu, gerçek stratejiye PASS
  vermez; keşif koşusu ayrıca K1-K4 tamamlanmadan ve operatör açık
  onayı olmadan açılamaz (A4).
- Wilson_üst > 0,055 → r2 FAIL: Test A/B v2 nihai benimsenmiş
  sayılmaz; strateji keşif koşusu KAPALI kalır; yeni koşum için yeni
  operatör kararı gerekir (üçüncü otomatik koşum YOK).

## 7. Kimlikler

- Ön-kayıt test dosyası: `tests/test_realdata_placebo_r2_calibration_
  20261207.py` — sha256:
  `019a91857525e82b9ebf4f9af78599444bb7f47d6477fbeffe077b3dc9b5c19c`
- Veri manifesti: `dev_holdout_split_manifest_v2_20261207.json` —
  sha256: `14fdd89a86e526f4a891ffd26fadd6e1bd90c2a874cd58ccddc5082db03f8b26`
- Eski koşum (TC001) artifact logu sha256:
  `9517670bce57943ec70fdda7a28d57db2528b1a29ec525d21d3e6ccfbabff4de`
- Bu dokümanın sha256'ı commit mesajında ve deneme kaydında raporlanır.
