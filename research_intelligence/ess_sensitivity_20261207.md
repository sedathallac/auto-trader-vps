# ESS Duyarlılık Paketi — Talimat E §2.2

**Tarih:** 2026-12-08 (koşum) / 2026-12-07 (talimat)
**Yetki:** MASTER TALİMAT E §2.2 — "ESS duyarlılık paketi"
**Sınıflandırma:** bakınız bölüm başına etiketler (aşağıda)
**Deneme kaydı:** TC007 (`trial_registry_ext_20261207.csv`)
**Kod:** `canary_research/random_entry/ess_sensitivity_20261207.py` (deterministik; SEED=20261208)
**Testler:** `tests/test_ess_sensitivity_20261207.py` — 11/11 PASS (`/usr/bin/python3 -m unittest`)
**Çıktı:** `~/canary-realdata-20261205/pipeline_full/ess_sensitivity_20261207.json`
**Log:** `~/canary-realdata-20261205/logs/ess_sensitivity_20261207.log` — EXIT=0

---

## 0. Amaç ve bağlam

Görev 1 (TC005) dev_core flip serisinin blok bağımlılığını ölçtü ve
**k_eff = 205** raporladı (1580 belirgin gün / (1+2·Σρ̂), Σρ̂=3.3547, günlük
seri, yıl-detrend, ilk-negatif kesim, lag 14). Talimat E §2.2 bu sayının
**kesin bir sayı gibi kullanılmasını yasaklar** ve yöntem-duyarlılığını
ölçmemizi ister: k_eff, çekirdek (kernel), lag, agregasyon ve
yeniden-örnekleme (bootstrap) seçimlerine göre ne kadar oynar?

**Anahtar bulgu (özet):** k_eff yöntem-duyarlıdır — ızgara boyunca
**128.9 ile 1939.4** arasında değişir. ANCAK talimatın asıl kilitlenen
sonucu yöntem-ROBUSTtur: **test B gücü yetersizliği, ızgaradaki EN
İYİMSER k_eff'te bile sürer** (C1 gücü ≤ 0.199, C2 ≤ 0.507 — kabul
eşiklerinin çok altında). Güç yetersizliği kararı hiçbir makul ESS
yöntemi seçimiyle tersine dönmez.

---

## 1. Girdi ve yeniden üretim kapıları — VERIFIED

- Flip kaynağı: Aşama A çıktısı
  `~/canary-realdata-20261205/pipeline_full/live_chain_gap_flips_devcore_20261207.json`
  (sha256 `d02b75322b8b4fbfb5d13271694b25f0ae42e80c2862856e7a326b788895e420`)
  — donmuş K2 sayım motorundan (sha256 `6fef8577...07ea`), 31.857 flip,
  yalnız dev_core (holdout MÜHÜRLÜ — yükleme katmanında kesildi).
- **İleri-getiri OKUNMADI** (kod seviyesinde doğrulandı: `build_series`
  yalnız flip zaman damgalarını sayar; forward-return erişimi yok).
- Görev 1 yeniden üretim kapısı (script içi, fail-closed):
  `daily|first_negative|lag14 → k_eff = 204.9`, |204.9 − 205| = 0.1 ≤ 0.5 → **PASS**.
  Görev 1'in 205 sayısı bu scriptte birebir yeniden üretilir.
- Seriler: TB_bars=11.215; takvim günü 1.870; **belirgin gün 1.580**;
  tam hafta 267 (belirgin hafta 248).

## 2. Izgara: agregasyon × çekirdek × lag — VERIFIED

Tam ızgara (45 hücre; 3 agregasyon × 3 çekirdek × 5 lag ∈ {7,14,21,28,42})
deterministik otokorelasyon-toplamı hesabıyla üretildi. Payda HER ZAMAN
o agregasyonun **belirgin blok sayısıdır** (gün=1580, bar=7332, hafta=248;
takvim uzunluğu DEĞİL — Görev 1 tanımıyla hizalı).

**k_eff özet aralıkları (yıl-detrend):**

| Agregasyon | k_eff aralığı | Not |
|---|---|---|
| günlük | **204.9 – 644.8** | Görev 1 noktası = alt uç (ilk-negatif/lag14: 204.9); dikdörtgen/lag42: 644.8 |
| 4h (bar) | 376.8 – 1939.4 | gün-içi eşzamanlılık bar serisinde görünür kalmaz (aşağıda not) |
| haftalık | 128.9 – 1782.5 | 5 hücrede Σρ̂ < 0 → k_eff tanımsız/negatif; 1 hücre güç dışında bırakıldı (dürüst alan: `n_grid_cells_nonpositive_keff_excluded=1`; en uç: weekly\|rectangular\|lag14 Σρ̂=−0.50) |

**Ham (detrend YOK) karşılaştırması:** günlük ham seri Σρ̂=10.18 → k_eff=74.0.
Yıl-detrend OLMADAN k_eff 3 kat küçük görünür — mevsimsel/yıllık trend
otokorelasyonu şişirir. Görev 1'in yıl-detrend seçimi korundu; ham sayılar
yalnız duyarsızlık kanıtı olarak raporlanır.

**4h agregasyon yorumu (rapor notu):** bar-serisi k_eff'i (377–1939)
günlükten büyüktür çünkü aynı günün 6 barı ortak piyasa faktörünü
taşır — bar seviyesinde "blok" gerçek bağımlılık birimini (gün)
temsil etmez. Talimatın "gün içi piyasa faktörünü koruyan blok
örnekleme" gereği bu yüzden bootstrap'lerde blok = tam gün veya
tam hafta (6/42 bar) olarak tanımlandı.

## 3. Durağan blok bootstrap (Politis-Romano) — VERIFIED

1.000–2.000 replika; deterministik (aynı seed birebir aynı quantile).
Bloklar gün-bütünlüğünü korur (test: `test_day_intactness`). Payda
bootstrap'te SABİT (k_days/k_bars) — yalnız Σρ̂ yeniden örneklenir;
bu, k_eff'in DAĞILIMINI ölçer, blok sayısınınkini değil.

| Bootstrap | blok anlamı | k_eff q50 | %90 aralık [q5–q95] |
|---|---|---|---|
| daily_block7d | 1 hafta | 336.2 | 249.0 – 418.0 |
| daily_block14d | 2 hafta | 266.4 | 205.5 – 336.5 |
| daily_block28d | 4 hafta | 236.2 | 191.1 – 288.5 |
| bar_block6bars | 1 gün (gün-içi faktör korunur) | 1626.7 | 1343.1 – 1861.6 |
| bar_block42bars | 1 hafta | 540.1 | 455.4 – 646.8 |
| **symbol_cluster** | semboller with-replacement; sembol-içi zaman serisi BÜTÜN | **206.0** | 193.7 – 217.8 |

**Sembol-kümeli bootstrap** (talimat gereği): çapraz-sembol aynı-gün
korelasyonu kırılır, sembol-içi zaman bağımlılığı korunur. q50=206.0,
dar aralık [193.7–217.8] — **Görev 1'in 205 noktasını içine alır**.
Sembol boyutu, zaman-blok boyutundan çok daha az belirsizlik katar:
zaman-blok seçimi (236–336) sembol seçiminden (≈206) daha büyük oynama yaratır.

## 4. Güç çapraz-referansı — PROPOSED (karar üretmez)

Donmuş Test B formülü birebir kullanıldı (σ/δ/n/family DEĞİŞMEDİ —
`ess_block_dependency_20261207.py` kaynağı):
`cond_sd(n,k) = sqrt(σ²·(0.30/k + 0.40/n) + (0.5/√n)²)`;
`power = Φ(δ/cond_sd − Z0)`; σ=16.737, Z0=2.2414, δ_C1=0.3023, δ_C2=0.4887.

| k_eff | power C1 | power C2 |
|---|---|---|
| 205 (Görev 1 noktası) | 0.0383 | 0.0693 |
| 128.9 (ızgara minimum) | 0.0309 | 0.0507 |
| 1939.4 (ızgara maximum) | 0.1991 | 0.5065 |
| 336.2 (bootstrap q50, 7g blok) | ~0.05 civarı | ~0.09 civarı |

- Görev 1'in 205 noktasındaki güçler (0.0383 / 0.0693) donmuş A2 raporuyla
  birebir eşleşir — yeniden üretildi.
- **Yorum:** ızgaradaki TÜM makul k_eff değerlerinde C1 gücü 0.20'nin,
  çoğunda 0.10'un altındadır. En uç 4h hücresi (1939.4) bile C1=0.199.
  Güç yetersizliği (A2 FAIL) ESS yöntem seçiminden bağımsız olarak sürer.
- **Bu tablo güç ARTIRMA girişimi değildir:** σ/δ/korelasyon/n/aile
  donmuş; bağımsızlık varsayımıyla (k=1580) örneklem büyütme YASAK
  (talimat §2.2). Donmuş A2 rapor sayıları değişmedi.

## 5. İki yönlü küme tasarımı — PROPOSED (tasarım only, uygulanmadı)

Cameron-Gelbach-Miller tarzı iç içe (gün-blok × sembol) yeniden
örnekleme TASARIM olarak yazıldı, uygulanmadı (JSON:
`two_way_cluster_design_PROPOSED`). Gerekçe: hesap maliyeti
(274 sembol × gün-blok replikası) + çift-sayım yorum belirsizliği;
tek yönlü iki bootstrap (zaman-blok 236–336; sembol-küme ≈206) iki
boyutu zaten AYRI ölçüyor ve aralıkları örtüşüyor. Operatör isterse
ileride ayrı deneme olarak kaydedilir (yeni TC satırı).

## 6. Sonuç

| Bulgu | Etiket |
|---|---|
| Görev 1 k_eff=205 yeniden üretimi (kapı PASS) | **VERIFIED** |
| Izgara: k_eff yöntem-duyarlılığı [128.9 – 1939.4]; günlük-detrend [204.9 – 644.8] | **VERIFIED** |
| Bootstrap'lar (gün-bütünlüklü Politis-Romano + sembol-kümeli) | **VERIFIED** |
| Sembol-kümeli k_eff q50=206.0 [193.7–217.8] — 205'i içerir | **VERIFIED** |
| Güç çapraz-referansı: güç yetersizliği k_eff duyarsızlığına karşı ROBUST | **PROPOSED** (karar üretmez; A2'nin donmuş FAIL'i değişmez) |
| İki-yönlü küme tasarımı | **PROPOSED** (uygulanmadı) |
| k_eff=205'in kesin sayı olarak kullanımı | **REDDEDİLİR** (talimat gereği; "≈205 civarı, yöntem-duyarlı" olarak anılır) |

**Talimat E §2.2 kapanış koşulu:** 205 kesin sayı olarak raporlanmıyor
(§6 tablo), bağımsızlık varsayımıyla örneklem büyütme yapılmadı, gün-içi
piyasa faktörü bootstrap blok tasarımında korundu, sembol+zaman kümeli
boyutlar ayrı ölçüldü. §2.2 teslim edildi.

---

*Hiçbir forward-return okunmadı; holdout'a erişilmedi; emir/canlı sistem
etkisi yok. σ, δ, korelasyon, n, aile ve MME parametreleri değiştirilmedi.*
