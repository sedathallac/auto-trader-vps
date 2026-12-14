# CANARY ACADEMIC V2 — PREREG V3 (FORWARD-ONLY OOS, DÜZELTİLMİŞ KONTROLLER)

**Sürüm**: 3.0 (yeni kayıt — V2 prereg'inin DEVAMI/DEĞİŞTİRİLMESİ DEĞİL)
**Durum**: PROPOSED → dondurma = git commit + SHA256 (aşağıda §11)
**Tarih**: 2026-12-14
**Operatör**: Cumali (P0 ULTRA talimatı, BÖLÜM C3)
**İlgili talimat kuralı**: "Confirmatory test için görülmemiş OOS (mümkünse
yalnız forward), önceden belirtilmiş kontroller, önceden sabitlenmiş örnek
büyüklüğü/deneme sayısı/kabul kriterleri. Yeni araştırma dönemi
başlamadan confirmatory başarı ilanı yapılmaz."

---

## 0. V2 ile ilişki (değişmez)

1. **V2 RESEARCH_ACCEPTANCE = RED kararı GERİYE DÖNÜK DEĞİŞMEZ.** V2
   döngüsünün placebo kritik FAIL'i, 28/28 NOT_PROVEN sınıflandırması ve
   0 SUPPORTED sonucu aynen korunur; hiçbir kayıt yeniden etiketlenmez.
2. Bu belge **YENİ bir confirmatory döngünün ön kaydıdır**. V2'de sonradan
   geliştirilen düzeltmeler (sembol-takas placebo, ayrık negatif kaydırma,
   iki-aşamalı FM, kesme sızıntı testi) ancak BU kayıtla confirmatory
   statü kazanır — geçmiş veri üzerinde sonradan geliştirilmiş model
   confirmatory sonuç gibi SUNULMAZ.
3. V2 döngüsünde yanmış OOS (P_VAL_END=2026-09-02 sonrası, geliştirme
   sırasında tekrar tekrar incelendi) bu döngüde KULLANILMAZ (§2).

## 1. Hipotezler (donmuş — yeniden seçim YOK)

- **Faktör seti**: V2'nin donmuş 28 faktörü (A1–F4; `factor_meta` /
  `features.py ALL_COLS` dönüşümleriyle BİREBİR). Yeni faktör eklenmez,
  dönüşüm değişmez, parametre ayarı yapılmaz (model-seçim borcu yaratmamak
  için). Yön beklentileri `factor_meta`'daki prereg işaretleriyle aynı.
- **Etiketler**: birincil H1D LONG-net (V2 sözleşmesi); H4/H5D ikincil
  (raporlanır, kabul KAPISI değildir). Komisyon/spread/slippage maliyet
  modeli V2 donmuş tanımlarıyla (labels.py §3) aynı.
- **Evren**: Binance USDⓈ-M USDT perpetual; PIT evren v2 sözleşmesi
  (520 dinamik sembol, delist_return kuralları) — V2 donmuş haliyle.
- **Kapsam dışı**: MEXC ve diğer borsalar (Görev 13 sınırı).

## 2. Veri penceresi (forward-only — kesin kural)

- **OOS_START = bu preregin dondurulma anı (commit zamanı, UTC)**.
  Dondurma anından ÖNCE diskte var olan hiçbir veri satırı OOS sayılmaz —
  2026-11-25T20:00Z (donmuş pipeline veri sonu) ile dondurma anı arası
  dahil. Bu aralık incelememiş olsa bile katı forward-only tasarım gereği
  DIŞLANIR (muhafazakâr yön).
- OOS verisi yalnız dondurma SONRASI toplanan klines/funding verisinden,
  V2 donmuş features.py/labels.py sözleşmeleriyle (HIST_BARS=181,
  SIGNAL pencere filtreleri, funding bisect sözleşmesi, grid_gap denetimi)
  üretilir. Kod değişikliği yapılmaz; yapılmak zorunda kalınırsa (bug
  onarımı) değişiklik kayda geçer ve bu prereg YENİDEN kayıt gerektirir.
- Eğitim/doğrulama (TRAINVAL) penceresi: V2 donmuş penceresiyle sınırlı
  (P_VAL_END=2026-09-02'ye kadar) — yalnızca referans istatistikler için;
  kabul kararı OOS üzerinden verilir (§6 C5).

## 3. Örnek büyüklüğü (önceden sabit)

- OOS değerlendirmesi YALNIZCA şu asgari koşullar sağlandığında
  çalıştırılır: **≥ 120 geçerli UTC günlük kesit** (her kesitte ≥ 150
  geçerli segment; H1D etiketi tamamlanmış) — dondurma sonrası ~4-5 ay
  birikim. Koşul sağlanmadan ÖNCE hiçbir OOS sorgusu/IC/placebo
  hesabı ÇALIŞTIRILMAZ (peeking yasağı; ihlal = prereg iptali).
- Tek seferlik değerlendirme: koşul ilk sağlandığında OOS penceresinin
  TAMAMI tek seferde değerlendirilir. Ara bakma/yeniden koşum yok.
- Üst sınır: dondurma + 12 ay içinde koşul sağlanmazsa prereg süresi
  dolar → yeniden kayıt gerekir (sonuç "ZAMAN AŞIMI — DEĞERLENDİRİLMEDİ").
- Güç notu (bilgi amaçlı, kriter DEĞİL): 120 kesitte IC≥|0,02|
  tespiti için yaklaşık %80 güç (kesit içi bağımlılık düzeltmeli).

## 4. Deneme muhasebesi (N_trials — önceden sabit)

- V2 envanteri (114 = 108 faktör/kontrol + 3 replikasyon + 1 SHADOW + 2
  replay planı) GEÇMİŞ borç olarak muhafaza edilir; V3 DSR hesabında
  **toplam = 114 + V3 fiili denemeleri**.
- V3 planlı denemeleri (şimdiden kayıtlı): 28 faktör × 3 ufuk = 84
  faktör testi + 8 kontrol kolonu × 3 ufuk = 24 kontrol testi + 3
  replikasyon (CSMB/CMOM/CMKT) + 1 SHADOW kompozit = **112 planlı**.
  Fiilen yürüyen sayı koşum sonrası raporlanır; hiçbir deneme envanter
  dışı bırakılamaz; başarısız/eksik slotlar "yürümedi" olarak sayılır.
- V3 süresince ek analiz (alt-pencere, parametre taraması, yeni kontrol)
  yapılırsa HER BİRİ envantere eklenir ve N_trials ARTAR (p-değerleri
  buna göre düzeltilir — gizli çoklu test yok).

## 5. Kontroller (önceden belirtilmiş — placebo_v2 donmuş tasarımı)

Tüm kontroller `placebo_v2.py` donmuş tasarımıyla (tohum kuralı
zlib.crc32 dahil deterministik; B=200) çalışır; kod değişikliği yok.

| Kapı | Test | Kriter (PASS) |
|------|------|----------------|
| G-kanarya | sözleşme dedektörü (FAKE_FUTURE REJECT + 28 faktör ACCEPT) | kabul |
| G-zaman | feat ts > signal_end = 0; funding pencere dışı = 0 (DB'ye YAZILIR) | 0/0 |
| G-pit | feat kayıtları segment bars aralığında | 0 ihlal |
| G-sızıntı | üç-koşu kesme testi (tam/ts-bar/ts-girdi) | 0 fark |
| G-placebo | **R1 sembol-takas blok placebo** (30d blok içinde faktör değerleri rastgele başka sembollere atanır; seri otokorelasyonu + blok yapısı korunur) | fwer ≤ 0,07 (α=0,05 + 0,02 tolerans; B=200) |
| G-FM | iki-aşamalı Fama-MacBeth (PIT β aşaması W=90; kesitsel prim aşaması; tekil/tanılanabilirlik muhasebesi; HAC t) | C3 kriteri (§6) |

- **R3 ayrık negatif kaydırma (Δ=32 gün)**: BETİMSEL — kapı DEĞİLDİR.
  Yorum kuralı (önceden sabit): anlamlı t kalıcı karakteristiklerde
  ötümleme (kalıcılık × gerçek etki) aracılığıyla meşru olabilir;
  içerme mekanik olarak imkânsızdır (pencereler ayrık). Sonuç raporlanır,
  kabul/red ÜRETMEZ.
- R5: herhangi bir kapı FAIL → süreç exit 1 + sonuç kaydı RED.

## 6. Kabul kriterleri (önceden sabit — V2 sınıflandırıcı sözleşmesi)

Faktör başına (V2 `classify_factors.py` C1-C8 mekanik kuralı, YALNIZ
düzeltılmış C3/C7 tanımlarıyla):

- **C3 (FM)**: iki-aşamalı FM artımlı bilgi — TRAINVAL β aşaması işaret
  uyumu + OOS kesitsel prim HAC t, aile düzeltmeli q < 0,10.
- **C7 (placebo)**: G-placebo fwer ≤ 0,07 (sembol-takas tasarımı) —
  V2'nin tautolojik blok rotasyonu ve pencere-içi negatif kontrol
  tanımları KULLANILMAZ.
- C1/C2/C4/C5/C6/C8 tanımları V2 ile birebir (C5 OOS işaret + RW
  p_adj < 0,05; C8 DSR + tam deneme envanteri).
- **SUPPORTED = 8/8** (V2 tavanları korunur: REPLICATION_FAILED →
  NOT_PROVEN; yönsüz faktör C3'ten muaf ama 8/8'de sayılır).
- **RESEARCH_ACCEPTANCE = GREEN** ancak ve ancak: TÜM kapılar (§5) PASS
  VE en az BİR faktör SUPPORTED. Tek kritik FAIL → RED (V2 kuralı).
- Replay/canlı-V2 yetkisi YALNIZ GREEN ile açılır; kısmi başarı
  (ör. placebo PASS ama 0 SUPPORTED) GREEN DEĞİLDİR.

## 7. İstatistik yöntemleri (donmuş)

Spearman IC, ICIR, Romano-Wolf stepdown (aile yapısı V2 ile aynı),
Newey-West/HAC (lag = pencere/4 yukarı yuvarlama), blok bootstrap
(B=200, blok 30 gün), DSR (n_trials = §4 toplamı), PBO/CSCV ve ablation
yalnız RAPORLANIR (seçim aracı DEĞİL — V2 kuralı). Post-cost net
getiri V2 maliyet modeliyle.

## 8. Çoklu-test aileleri

Aileler V2 ile birebir: 28 faktör × {H4, H1D, H5D} + kontrol ailesi
(8 kolon × 3 ufuk). Aile içi RW stepdown, aileler arası raporlama.
Yeni aile (V3 ek analizi) açılırsa §4 envanterine eklenir.

## 9. Sonuç kaydı ve bütünlük

- Tüm koşumlar gerçek exit code + log + DB kaydıyla (`placebo_v3.db`
  adlı ayrı çıktı; donmuş V2 DB'lerine YAZMA YOK).
- OOS veri bütünlüğü: feature/label satır sayıları, PK/NULL denetimleri,
  ts > OOS_START sözleşmesi koşum öncesi doğrulanır ve rapora yazılır.
- Sonuç raporu: `CANARY_ACADEMIC_V2_PREREG_V3_RESULT_<tarih>.md` —
  karar alanları RESEARCH_ACCEPTANCE, FACTOR_CLASSIFICATION (SUPPORTED
  listesi), N_trials fiili, tüm kapı sonuçları.

## 10. Yorum yasakları

- Bu prereg dondurulmadan ÖNCE hiçbir OOS sonucu "confirmatory" olarak
  sunulamaz (V2 düzeltme çıktıları EXPLORATORY etiketiyle kalır).
- GREEN çıksa bile V2 RED kaydı değişmez; V3 sonucu YENİ döngünün
  sonucudur.
- Destekleyici olmayan bulgu (FAIL/null) gizlenemez; tüm 28 faktör
  raporlanır.

## 11. Dondurma (freeze)

- Bu dosya git'e commit edilir; commit SHA'sı + dosyanın SHA256'i
  sonuç raporuna ve operatör kaydına yazılır.
- Dondurma sonrası §1-§8'de HERHANGİ BİR değişiklik = prereg iptali +
  yeniden kayıt (değişiklik gerekçesiyle birlikte version 3.1).
- OOS_START = dondurma commit'inin UTC zaman damgası (komutla kayda
  geçirilir; aşağıdaki alan koşum anında doldurulur):

```
FREEZE_COMMIT_SHA : ____________________
FREEZE_COMMIT_UTC : ____________________
FILE_SHA256       : ____________________
```
