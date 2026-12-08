# MME Günlük Net Portföy Getirisi Biriminde Yeniden Kurulum — Talimat E §3

**Tarih:** 2026-12-08
**Yetki:** MASTER TALİMAT E §3
**Deneme kaydı:** TC009 (`trial_registry_ext_20261207.csv`)
**Kod:** `canary_research/random_entry/mme_daily_units_20261208.py`
(deterministik; raslantı YOK; donmuş girdi kapıları fail-closed)
**Testler:** `tests/test_mme_daily_units_20261208.py` — 7/7 PASS
**Çıktı:** `~/canary-realdata-20261205/pipeline_full/mme_daily_units_20261208.json`
**Log:** `~/canary-realdata-20261205/logs/mme_daily_units_20261208.log` — EXIT=0

**Bağlayıcı sonuç:** MME'nin sayısal DEĞERİ ÜRETİLMEDİ (UNRESOLVED
korunur — §0/14). Resmi PASS/GO ÜRETİLMEDİ.

---

## 1. Birim dönüşüm zinciri (sembolik)

```
İşlem-uzayı (donmuş):    MME_pt = H_pt + C2_pt + SM_pt      [%/işlem]
Günlük portföy uzayı:    MME_gün = H_gün + (C2_pt + SM_pt)·τ·f
Yıllık equity uzayı:     MME_yıl = MME_gün × 365,25
```

- **H_gün** = risk-eşleştirilmiş benchmark yıllık equity getirisi ÷ 365,25
- **τ** = net giriş hızı [işlem/gün] — **UNRESOLVED**
- **f** = işlem başına equity kesri — Görev C yapısal ölçüm (PROPOSED)
- **SM = 0,5 × C2** (K3 başlangıç kuralı; revizyon yalnız YUKARI)

## 2. Çözülmüş bileşenler — VERIFIED (dönüşüm) / PROPOSED (benimseme)

| Bileşen | Değer | Durum |
|---|---|---|
| H_gün | 0,00043466 %/gün (equity) | VERIFIED dönüşüm; **PROPOSED** benimseme |
| H_yıl (risk-eşleştirilmiş) | 0,158761 %/yıl | donmuş A1 JSON (kapıyla doğrulandı) |
| H_pt | 0,7029 %/işlem | donmuş A1 (Little yasası λ=0,3604) |
| C2_pt | 0,4887 %/işlem | donmuş (mme_mu_alt; kapıyla doğrulandı) |
| SM_pt | 0,2444 %/işlem | K3 kuralı (0,5×C2) |
| MME_pt (sembolik) | 1,4360 %/işlem | **PROPOSED — benimsenmedi** |
| f (Görev C) | 0,008586 (29,95/3490 USDT) | 12 dolguluk örnek — PROPOSED |

**Tutarlılık notu:** H_pt, Görev C'nin Little-yasası parametreleriyle
türetilmiş işlem-uzayı karşılıktır. τ çözüldüğünde hurdle'ın işlem-uzayı
karşılığı AYNI τ ile yeniden türetilmelidir (çift sayım önlemi); bu
belge günlük-uzay H_gün'unu doğrudan kullanır.

## 3. UNRESOLVED girdiler (sayı ÜRETİLMEDİ)

| Girdi | Durum | Gerekçe |
|---|---|---|
| **τ (net giriş/gün)** | UNRESOLVED | §2.1 tam-zincir aggregate bekleniyor; flip hızı (20,163/gün) giriş DEĞİL (üst sınır bağlamı); Görev C gerçekleşeni (0,0721/gün) 12 dolguluk örnek |
| C2'nin gerçek belirsizliği | INSUFFICIENT | üst-tahmin kurulumu; gerçek dağılım ölçülmedi |
| Operatör risk beyanı | EMPTY | K3 üç alanı boş → MME benimseme kapısı BLOKE |
| Benchmark benimsemesi | PROPOSED | rejim bağımlılığı sürüyor |

## 4. Koşullu duyarlılık ızgarası — KOŞULLU (eşik DEĞİL)

"**EĞER** τ=x ve f=y **olsaydı**" hücreleri — τ UNRESOLVED olduğu için
hiçbiri eşik olarak KULLANILAMAZ (mme_c2_sensitivity deseniyle aynı):

| τ (işlem/gün) | f=0,86% | f=2% | f=5% |
|---|---|---|---|
| 0,072 (Görev C) | 0,000888 %/gün | 0,001491 | 0,003076 |
| 0,5 | 0,003580 | 0,007765 | 0,018761 |
| 1,0 | 0,006725 | 0,015096 | 0,037087 |
| 5,0 | 0,031884 | 0,073740 | 0,183697 |
| 20,163 (flip üst sınırı) | 0,127257 | 0,296044 | 0,739459 |

**Okuma (yorum, kural değil):** MME_gün, τ ve f ile DOĞRUSAL büyür —
yani giriş hızı düşük kaldıkça aynı işlem-uzayı üstünlüğü günlük
portföy ölçeğinde hurdle'ı zorlamaz. Görev C gerçekleşen hızıyla
(τ=0,072, f=0,86%) MME_gün ≈ 0,0009 %/gün ≈ 0,32 %/yıl — risk-eşleştirilmiş
hurdle'ın (0,159 %/yıl) üzerindedir; bu KOŞULLU bir gözlemdir, eşik değil.

## 5. Karar kuralı bağlantısı (değişmedi)

`decision_rule_mme_unresolved_20261207.md` §2 kuralları (PASS ⇔ LCB >
MME ∧ n ≥ n_min ∧ k ≥ k_min; INVALID ⇔ MME koşumdan sonra beyan /
UNRESOLVED girdi) aynen sürer. MME beyanı koşumdan ÖNCE operatör
yazılı kararıyla; bu belge yalnızca birim çerçevesini kurar.

## 6. Sonuç

| Bulgu | Etiket |
|---|---|
| Birim dönüşüm zinciri + çözülmüş bileşenler | **VERIFIED** (dönüşüm) |
| MME sayısal değeri | **UNRESOLVED — ÜRETİLMEDİ** |
| τ (net giriş hızı) | **UNRESOLVED** (§2.1 bekleniyor) |
| Koşullu duyarlılık ızgarası | **PROPOSED** (eşik değil) |
| Resmi PASS/GO | **ÜRETİLMEDİ** (talimat yasağı) |

Talimat E §3 teslim edildi. σ/δ/n/family değişmedi; holdout'a
erişilmedi; forward-return okunmadı; emir/canlı sistem etkisi yok.

---

## EK — τ çözümü (2026-12-08, §2.1 sonrası tarihli ek; formül/eşik
DEĞİŞMEDİ)

§2.1 tam-zincir replay (TC006) tamamlandı: **τ = 0,1442 işlem/gün**
(270 dolgu / 1.873 gün; dev_core; senaryo maliyetleri; SL close-vekil
tetik — tamamı `live_chain_gap_report_20261208.md` §5'te etiketli).
Sınıflandırma: **MEASURED**. Kıyas bağlamı korunur: Görev C
gerçekleşeni 0,0721/gün (12 dolguluk OOS örneği); flip hızı giriş
DEĞİL. **MME sayısal değeri hâlâ ÜRETİLMEDİ** — K3 operatör risk
beyanı boş; benimseme anında hurdle'ın işlem-uzayı karşılığı AYNI τ
ile yeniden türetilir (§2 tutarlılık notu).
