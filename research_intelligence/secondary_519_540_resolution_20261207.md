# 519/540 Sembol Uyuşmazlığının Çözümü — 2026-12-07

Durum: **VERIFIED (kök neden kanıtlandı)**. Operatör sorusu: split
manifesti v2'de `secondary_sealed_519_post_split` hücresi 540 sembol
taşıyor; ad 519 diyor — hangisi doğru, neden?

## 1. Kök neden (kanıt zinciri)

1. **v1 manifesti** (`dev_holdout_split_manifest_20261207.json`,
   hash `f30a0f0f…`): 930 sembolden **540'ı `excluded_symbols`** listesinde.
   `per_symbol_detail` üzerinden hariç tutma gerekçe dağılımı:
   - `post_split_listing`: **519** sembol (bölünme noktasından SONRA
     listelenenler — dev dönemine veri katkısı mümkün değil)
   - `embargo_window_listing`: **21** sembol (2025-01 embargo penceresi
     içinde listelenenler)
   - 519 + 21 = **540**
2. **v2 bölünme scripti** (`dev_holdout_split_v2_20261207.py` L102-117):
   ikincil mühürlü hücre, v1'de hariç tutulan sembollerden **her İKİ
   gerekçeyi de** alarak kurulur:
   `if d1.get("exclusion") not in ("post_split_listing",
   "embargo_window_listing"): continue` → 540 kayıt.
3. **Hücre ADI** ve script içi değişken adı (`secondary_519`), v1'in
   `start_class:post_split_listing` sınıf sayısından (**519**) gelir;
   v2 tasarımı kapsamı 21 embargo-pencere sembolüyle genişletti ama adı
   korudu.

## 2. Sayısal mutabakat (tümü yeniden doğrulandı)

| Büyüklük | Değer | Kayıt |
|---|---|---|
| v2 hücre `n_symbols` alanı | 540 | manifest |
| v2 `per_symbol` sözlüğü | 540 | manifest |
| v2 secondary ∩ v1 excluded | 540/540 (birebir eş küme) | yeniden hesap |
| `n_with_data` | 540 | manifest summary |
| `n_evaluable_after_warmup` | 498 | manifest summary |
| `by_v1_exclusion_reason` | 519 + 21 | manifest summary |
| `by_listing_year` | 2025: 246, 2026: 294 | manifest summary |
| `by_data_source` | delist 287, v2 253 | manifest summary |
| K2 sayımında yüklenen | 540 | sayım JSON `n_loaded` |
| K2 sayımında aktif (flip üreten) | 319 | sayım JSON |

## 3. Sonuç ve sınıflandırma

- **Veri hatası YOK**: hücre içeriği (540) ile tüm sayısal kayıtlar
  tutarlı; 540'ın bileşimi (519 + 21) manifestte AÇIKÇA kayıtlıydı
  (`by_v1_exclusion_reason`).
- **Uyuşmazlık YALNIZCA İSİMLENDİRME borcudur**: hücre adı
  `secondary_sealed_519_post_split` v1'in sınıf sayısını (519) taşır;
  gerçek kapsam 540. Ad, donmuş manifestin hash'ine gömülü olduğundan
  (`14fdd89a…`, K4 OTS damgalı) **değiştirilmez** — bu belge çözüm
  kaydıdır; ileride yeni manifest sürümünde ad düzeltilebilir
  (örn. `secondary_sealed_post_split_540`), bu ayrı operatör kararıdır.
- **Sonuç etkisi**: sayım/analizlerde bu hücre hep 540 sembolle
  işlendi (K2 `n_loaded=540`); 519'la çalışan HİÇBİR koşum yok →
  geçmiş sonuçlarda düzeltme gerektiren bir durum YOKTUR.
- Kısıt hatırlatması: bu hücre İKİNCİL MÜHÜRLÜDÜR — keşif/öğrenme
  amaçlı KULLANILMAZ; bu belge yalnız idari/metadata incelemesidir
  (holdout getiri verisi OKUNMADI).
