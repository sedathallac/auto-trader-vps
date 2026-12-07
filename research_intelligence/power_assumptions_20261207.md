# Güç Varsayım Denetimi — Talimat E §2.3

**Tarih:** 2026-12-08
**Yetki:** MASTER TALİMAT E §2.3 — güç varsayım denetimi + k_eff duyarlılıklı
güç tablosu + blok-bootstrap güç simülasyonu + FAIL/INSUFFICIENT öncelik
çakışmayan karar ağacı
**Deneme kaydı:** TC008 (`trial_registry_ext_20261207.csv`)
**Kod:** `canary_research/random_entry/power_assumptions_20261207.py`
(deterministik; senaryo başına sabit seed; SEED=20261208)
**Testler:** `tests/test_power_assumptions_20261207.py` — 21/21 PASS
**Çıktı:** `~/canary-realdata-20261205/pipeline_full/power_assumptions_20261207.json`
**Log:** `~/canary-realdata-20261205/logs/power_assumptions_20261207.log` —
EXIT=0, 0 uyarı

**YASAK (bağlayıcı, uyuldu):** σ, δ, korelasyon, n, aile (family) ve MME
parametreleri düşürülmedi/değiştirilmedi. Bu bölüm güç ARTIRMA girişimi
değildir; donmuş A2 rapor sayıları korunur. Resmi GO/NO-GO ÜRETİLMEDİ.

---

## 0. Özet

1. Donmuş Test B güç formülü A2/A2.1 değerleriyle **birebir yeniden
   üretildi** (sd(102,34)=1.890; C1@1580=0.1655; C1@205=0.0383).
2. **Güç yetersizliği kararı yöntem-robust:** C1 tüm k_eff noktalarında
   < 0.50 (maks. 0.1991); C2 tüm **yöntem-geçerli** (gün-birim) noktalarda
   < 0.50 (maks. 0.1827). Tek eşik aşımı, blok birimi gün OLMAYAN 4h
   agregasyonunun uç noktasında (k=1939.4 → C2=0.5065) — yöntem-geçersiz
   üst sınır, karar dışı (§2.2 raporuyla tutarlı).
3. Simülasyon (SIMULATED): **k_eff=205 düzeltmesi gereklidir ve gün-
   ortalamalı tahminciyle birlikte yeterlidir** (S1b/S4 kalibrasyonu);
   işlem-ortalamalı tahminci + ampirik eşitsiz gün boyutları altında
   test **anti-muhafazakâr** olur (H0 boyutu nominalin 2,5 katı) — bu
   hücrelerdeki yüksek 'güç' yanlış-pozitif şişmesidir, gerçek güç değil.
4. **Kritik ölçülemez varsayım (A9):** gün şokunun aktivite (flip sayısı)
   ile korelasyonu forward-return okunmadan TAHMİN EDİLEMEZ. Simülasyonda
   corr=0.3 senaryosu testi tamamen geçersiz kılar (H0'da %96 red).
   İleride herhangi bir GO kararı bu z-testine dayanamaz.
5. Karar ağacı: her kapı TAM OLARAK bir etiket alır; FAIL ile
   INSUFFICIENT yapısal olarak aynı kapıda birleşemez. Mevcut durum:
   güç kapısı **FAIL** (robust), MME **INSUFFICIENT**, edge **FAIL**,
   testnet **INSUFFICIENT**, placebo **PASS**.

## 1. Varsayım denetimi (A1-A8) — VERIFIED (kayıt)

| No | Varsayım | Dayanak | Denetim sonucu |
|---|---|---|---|
| A1 | z-test normallik (ilk-adım, tek eşik Z0) | ASSUMPTION | istatistik fiilen gün-şok toplamı (u terimi sd 0,643; e 0,059; m 0,003) → CLT ~k_eff şok üzerinden; S5'te t(5) innovation ile denetlendi: **etkisiz** (S3 ile aynı) |
| A2 | Varyans sabitleri 0.30/0.40/0.5 | FROZEN (A2.1) | değiştirilmez (YASAK); simülasyon modeline birebir yorumlanır (PROPOSED) |
| A3 | k bilinen sabit | AUDITED (§2.2) | k_eff [128.9–1939.4] yöntem-duyarlı; güç tablosu tüm aralığı tarar |
| A4 | δ = C1/C2 (PROPOSED) | FROZEN-PROPOSED | iki δ ayrı raporlanır; hiçbiri benimsenmedi |
| A5 | Z0=2.2414; tek bakış | FROZEN | izleme düzeltmesi eklenmez (ekleyince güç daha da düşer — yön gereksiz) |
| A6 | n=31857 üst sınır | AUDITED (yön) | brain filtreleri hariç → gerçek n ≤ 31857 → gerçek güç ≤ tablo (§2.1 aggregate sonucuyla güncellenir) |
| A7 | Eşit küme boyutları | ASSUMPTION | ampirik cv=1.044 (min 1, maks 221, q50=13) — S2/S3 ile denetlendi: **ihlal testi şişirir** |
| A8 | Gün kümeleri bağımsız | AUDITED (Görev 1) | Σρ̂=3.3547 ölçüldü; AR(1) senaryosu (φ*=0.7762) ile denetlendi |

**A9 (bu denetimde eklendi):** gün-şok ↔ aktivite korelasyonu —
**ölçülemez** (forward-return YASAK). S6 senaryosu: corr=0.3 → test
tamamen geçersiz. Etiket: **INSUFFICIENT (ölçüm yok)**.

## 2. k_eff duyarlılıklı güç tablosu — VERIFIED (donmuş formül, deterministik)

| k_eff noktası | k | güç C1 | güç C2 | karar |
|---|---|---|---|---|
| ızgara minimum | 128.9 | 0.0309 | 0.0507 | YETERSIZ |
| sembol-küme q5 | 193.7 | 0.0372 | 0.0665 | YETERSIZ |
| Görev 1 noktası | 205 | 0.0383 | 0.0693 | YETERSIZ |
| gün-blok q50 (28g) | 236.2 | 0.0412 | 0.0769 | YETERSIZ |
| gün-blok q50 (14g) | 266.4 | 0.0440 | 0.0844 | YETERSIZ |
| gün-blok q50 (7g) | 336.2 | 0.0504 | 0.1019 | YETERSIZ |
| günlük ızgara maks. | 644.8 | 0.0785 | 0.1826 | YETERSIZ |
| 4h ızgara maks. (yöntem-geçersiz) | 1939.4 | 0.1991 | **0.5065** | karar DIŞI |

4h noktası, gün-içi ortak piyasa faktörünü blok SAYMAYAN agregasyondan
gelir (§2.2) — bir üst sınır olarak işaretlenir, güç kararına girmez.

## 3. Blok-bootstrap güç simülasyonu — SIMULATED

Model: `r_ij = δ + u_i + e_ij + m_ij` (u: AR(1) gün şoku, Var=σ²·0.30;
e: işlem-içi, Var=σ²·0.40; m: ölçüm, Var=0.25 — formülün üç terimiyle
birebir). Küme boyutları ampirik gün-flip dağılımından (cv=1.044);
senaryolarda Politis-Romano 14-gün blok bootstrap ile yeniden örneklenir.
φ*=0.7762 kalibrasyonu Σρ̂=3.3547'ye (k_eff=205) uyar. n_rep=4000.
**Gerçek forward-return OKUNMADI — senaryolardır, tahmin değil.**

| Senaryo | k_se=205 H0 boyutu | k_se=205 C1 'güç' | Okuma |
|---|---|---|---|
| S1 eşit boyut, bağımsız | 0.0000 | 0.0000 | aşırı-düzeltme → muhafazakâr (formül yalnız k_se=1580'de birebir: 0.0125/0.1705/0.4193) |
| S1b eşit boyut, AR(1) kalibre | 0.0140 | 0.0445 | **k_eff düzeltmesi testi kalibre eder** (formula 0.0125/0.0383); düzeltsiz k_se=1580: boyut 0.2125 (17×) |
| S2 ampirik boyut, bağımsız | 0.0000 | 0.0005 | muhafazakâr; k_se=1580'de boyut 0.0563 (4,5×) |
| S3 blok-bootstrap boyut + AR(1), trade-mean | 0.0318 | 0.0707 | **anti-muhafazakâr** (cv² şişmesi) — yüksek 'güç' yanlış-pozitif |
| S4 aynı, gün-ortalamalı tahminci | **0.0140** | **0.0385** | **kalibre** (formula 0.0125/0.0383 ile neredeyse birebir) |
| S5 aynı + t(5) innovation | 0.0323 | 0.0735 | ağır kuyruk etkisiz (CLT ~205+ şok) |
| S6 boyut-şok korelasyonu 0.3 | 0.9647 | 0.9865 | **test tamamen geçersiz** (H0'da %96 red) |

**Bulgular:**
- (a) Formülün örtük tahmincisi **gün-ortalamalı**dır: S4'te k_eff=205
  düzeltmesiyle test neredeyse tam kalibre. İşlem-ortalamalı tahminci
  (S3) eşitsiz boyutlar altında anti-muhafazakâr kalır — yüksek red
  oranları güç kanıtı DEĞİLDİR.
- (b) Ağır kuyruklar (A1) önemsiz.
- (c) A9 (boyut-oynaklık bağlantısı) ölçülemez; ihlali halinde test
  anlamsızlaşır. **Herhangi bir gelecek GO kararı bu z-testine
  dayanmamalıdır** — bu, güç FAIL kararından bağımsız bir geçerlilik
  uyarısıdır.
- (d) Hiçbir senaryoda MEŞRU (kalibre) güç 0.50'ye yaklaşmaz: kalibre
  hücrelerde C1 ≤ 0.0445, C2 ≤ 0.0745.

## 4. FAIL/INSUFFICIENT karar ağacı — PROPOSED

```
classify_gate(girdiler çözülebilir mi?, eşik sağlandı mı?, güç ≥ 0.50 mi?)
  1) girdiler çözülemez        → INSUFFICIENT   (sayı ÜRETİLMEZ — §0/14)
  2) ölçüm yok                 → INSUFFICIENT
  3) eşik sağlanmıyor          → FAIL
  4) eşik sağlandı, güç < 0.50 → PASS_INSUFFICIENT_POWER (keşif geçişi YOK)
  5) eşik + güç                → PASS
```
**Çakışmazlık kanıtı:** ağaç tek soru sırasıyla TEK etiket üretir;
FAIL yalnız değerlendirilebilir kapıda, INSUFFICIENT yalnız
değerlendirileMEyen kapıda çıkar — aynı kapıda ikisi imkânsız.
Toplama kuralı (öncelik): FAIL > INSUFFICIENT >
PASS_INSUFFICIENT_POWER > PASS (kesin negatif, "sonuçlanamıyor"dan
üstün bilgi).

**2026-12-08 uygulaması** (sınıflandırma kanıtı — resmi karar ÜRETMEZ):

| Kapı | Etiket | Dayanak |
|---|---|---|
| güç (A2 ≥ 0.50) | **FAIL** | C1 tüm noktalar < 0.50; C2 tüm yöntem-geçerli noktalar < 0.50 (ölçüldü → robust FAIL) |
| MME | **INSUFFICIENT** | girdiler UNRESOLVED (§3) |
| edge (Görev C) | **FAIL** | 4/4 varyant LCB_BELOW_COST |
| testnet (C5) | **INSUFFICIENT** | credential UNRESOLVED |
| placebo (K1) | **PASS** | TC003 (FWER üst 0.0513 ≤ 0.055) |

## 5. Sonuç

| Bulgu | Etiket |
|---|---|
| Donmuş formülün A2/A2.1 birebir yeniden üretimi | **VERIFIED** |
| k_eff duyarlılıklı güç tablosu (C1 tüm noktalar; C2 yöntem-geçerli noktalar < 0.50) | **VERIFIED** |
| 4h uç noktada C2=0.5065 eşik aşımı | **VERIFIED** (yöntem-geçersiz; karar dışı işaretlendi) |
| Simülasyon senaryoları S1-S6 | **SIMULATED** (gerçek getiri OKUNMADI) |
| k_eff düzeltmesinin gerekliliği + gün-ortalamalı tahminciyle kalibrasyonu | **SIMULATED** (S1b/S4) |
| A9 boyut-oynaklık korelasyonu ölçülemez; test geçerliliği riski | **INSUFFICIENT** |
| Karar ağacı (etiket çakışmazlığı) | **PROPOSED** |
| Güç kapısı sınıflandırması | **FAIL** (robust; resmi GO/NO-GO üretilmedi) |

Talimat §2.3 teslim edildi. σ/δ/korelasyon/n/aile/MME değişmedi;
güç artırma girişimi yapılmadı; gerçek forward-return okunmadı.

---

*Hiçbir holdout verisine erişilmedi; emir/canlı sistem etkisi yok.
Donmuş A2 raporu ve testb_power_realistic_20261207.json değiştirilmedi.*
