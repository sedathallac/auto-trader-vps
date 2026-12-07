# Keşif Geçişi Koşul Kontrol Listesi — Talimat E §2.4

**Tarih:** 2026-12-08
**Yetki:** MASTER TALİMAT E §2.4 — "keşif geçişi koşulları raporu üret ve DUR"
**Talimatın bağlayıcı sonu:** bu rapor ÜRETİLDİ ve duruldu. **Keşif geçişi
(kalıcı sinyal sayımı / forward-return okumalı keşif koşusu) BAŞLATILMADI.**
**Sınıflandırma:** KEŞİF_GEÇİŞİ_KAPALI (aşağıdaki koşul tablosu)

---

## 0. Kapsam

"Keşif geçişi", mühürlü doğrulama işlemleri dışında forward-getiri
okuyan HERHANGİ BİR yeni koşuyu içerir (Talimat E §0/12: holdout yalnız
izinli mühürlü doğrulamalarda). Bu kontrol listesi, geçişin açılması
için nesnel koşulların TAMAMININ karşılanıp karşılanmadığını denetler.

## 1. Koşul tablosu

| # | Koşul | Durum | Kanıt |
|---|---|---|---|
| 1 | Placebo kalibrasyonu (K1): Holm zinciri gerçek-veri null'da nominal | **PASS** | TC003 (2026-12-07): R=50000, aile-FWER üst=0.0513 ≤ 0.055 |
| 2 | Bölünme (split) v2 geçerlilik: T1 tetiklenmedi, düzeltme hakkı kullanılmadı | **PASS** | TC004: 94 ≥ 10, 3859 ≥ 873; split manifest donmuş |
| 3 | K4 protokol dondurması: OTS blokzincir gömülmesi VERIFIED | **PENDING** | `protocol_freeze_k4_20261207.SHA256MANIFEST.ots`; 2026-12-07 13:50 UTC'de 3 takvime gönderildi; standart gereği gömülme öncesi VERIFIED DENMEZ (tipik 24-48 sa; doğrulama ≥48 sa sonra) |
| 4 | Test gücü: A2 gücü ≥ 0.50 | **FAIL (robust)** | §2.2 + §2.3/TC007-TC008: C1 tüm k_eff noktalarında < 0.50 (maks 0.1991); C2 tüm yöntem-geçerli noktalar < 0.50 (maks 0.1826); tek aşım yöntem-geçersiz 4h uç noktada (0.5065, karar dışı) |
| 5 | MME eşiği: MME ≥ Benchmark Hurdle + C2 + SM, girdilerin tamamı çözülmüş | **INSUFFICIENT** | girdiler UNRESOLVED (Talimat E §3; sayı ÜRETİLMEDİ — §0/14) |
| 6 | Edge kanıtı: Görev C LCB > maliyet | **FAIL** | 2026-12-05: 4/4 varyant LCB_BELOW_COST |
| 7 | §2.1 H1 ↔ tam zincir farkı ölçümü tamamlanmış | **BEKLEMEDE** | tam replay koşumu sürüyor (2026-12-08; %71+; aggregate sonrası raporlanacak) |
| 8 | A9 (gün-şok ↔ aktivite korelasyonu) ölçülebilir veya bounds dışında | **INSUFFICIENT** | forward-return okunmadan ölçülemez (TC008/S6: ihlal halinde z-testi tamamen geçersiz) |
| 9 | Operatörün keşif koşusu için yazılı onayı | **YOK** | hiçbir onay verilmemiş (bu belge onay istemez, durum raporlar) |

## 2. Sonuç kuralı

Keşif geçişi ancak TÜM koşullar PASS/VERIFIED olduğunda açılabilir.

**Mevcut durum:** 2 PASS, 1 PENDING, 2 FAIL, 2 INSUFFICIENT, 1 beklemede,
1 onay yok.

**Karar: KEŞİF GEÇİŞİ KAPALI.** FAIL koşulları (güç, edge) ve
INSUFFICIENT koşulları (MME girdileri, A9) yapısal olarak mevcut
talimatın kapsamında çözülemez (σ/δ/n/family düşürmek YASAK; MME
girdileri gerçek veri/operatör kararı gerektirir).

## 3. Yapılanlar / yapılmayanlar

- YAPILDI: koşul tablosunun üretilmesi; hiçbir yeni koşu başlatılmadı;
  holdout'a erişilmedi; forward-return OKUNMADI; sinyal sayımı donmuş
  K2 sayımının ötesine geçirilmedi.
- DURULDU: talimatın açık emriyle ("üret ve DUR").

*Emir/canlı sistem etkisi yok; §0 sınırlarının tamamı korundu.*
