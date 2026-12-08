# VARYANS-ONLY PİLOT RAPORU — Talimat F §3

- **Yetki:** TALİMAT F §3 (2026-12-08) — "gerçek canlı aday epizotları
  temel alınarak DEV-only varyans pilotu"
- **Tarih:** 2026-12-08 (UTC)
- **Ön-kayıt:** `variance_pilot_preregistration_20261208.md`
  (sha256 56fd5258…707f) — koşumdan ÖNCE donduruldu
- **Kayıt:** TC013 (deneme 1: EXIT=1, kodlama uyuşmazlığı — dürüst
  kayıt) → TC014 (düzeltilmiş koşum, COMPLETED_VERIFIED)
- **Kanıt dizini:** `~/canary-realdata-20261205/pipeline_full/
  variance_pilot_20261208/` — `variance_pilot_20261208_v2.json`
  (sha256 94833142…67ba), koşum logu (sha256 4ddc1423…e44c,
  **EXIT=0**, 45,2 s); deneme-1 logu (sha256 1511240d…04d7, EXIT=1)
- **Veri:** TC006 DEV DB'leri (hash'ler TC012/TC013/TC014 kayıtlarında;
  holdout mühürlü)
- **Sınıflandırma: VERIFIED (kestirim yöntemi ve koşum) / PROPOSED
  (sayısal σ_yeni kestirimi — benimsenme YOK)**

## 0. Deneme-1 hatası ve düzeltme (dürüst kayıt)

Sansürlü işlemlerin (OPEN_AT_END, 2 adet) veri kodlaması:
`exit_bar_ts` grid sonuna TARANMIŞ olarak dolu, `net_pnl` NULL.
Uygulama sansürlülüğü "exit NULL" koşuluyla kodlamıştı → TypeError,
EXIT=1. Kural metni değişmedi ("OPEN_AT_END → hariç"); tespit koşulu
`exit_reason` ile düzeltildi; testlere gerçek kodlama durumu eklendi
(22/22). Aynı düzeltme §2 modülünde TC012A olarak ayrıca koşuldu
(bkz. candidate_episode_report ek bölümü).

## 1. Birim ve seri

- Birim: FILLED Candidate Episode; sonuç `r_i = 100·net_pnl/notional`
  (%; senaryo maliyetleri NET).
- **n = 268 kapalı işlem-episode** (270 dolgudan 2 sansürlü hariç;
  §2 sayımıyla tutarlı: FILLED 268 + FILLED_CENSORED 2).
- Exit bileşimi: SL_EXIT 206 (k3_partial close-vekil payı %76,9 tüm
  seri üzerinde), QUALITY_TARGET_FLIP_EXIT 62.

## 2. Merkez-dışı dağılım kestirimleri (ortalama RAPORLANMADI)

| Kestirim | Değer |
|---|---|
| s² (ddof=1) | **4.630,4 (%/işlem)²** |
| s | **68,05 %/işlem** |
| MAD ölçeği (1,4826×) | **4,27 %/işlem** |
| σ² ki-kare CI (normallik varsayımı) | [3.935,3; 5.528,4] |

**s ↔ MAD uç farkı (68,0 vs 4,3) = ağır kuyruk kanıtı:** serinin
merkez kütlesi dar, uç değerler s'yi domine ediyor. Kök neden
(ölçülebilir, sayım-düzeyi): notional değişkenliği — küçük notional'lı
dolgularda (≈8-40 USDT) yüzdeli getiri mekanik olarak büyür. Bu
nedenle **σ_yeni'nin σ_eski ile karşılaştırması BİRİM-KOŞULLUDUR**
(ön-kayıt §1 uyarısı gerçekleşti; Görev C V0'un 12 işlemi muhtemelen
farklı getiri tabanı kullandı — bu pilotten doğrulanamaz).

## 3. Bağımlılık yapısı

### 3.1 Seri (zaman sırasına göre; n=268)

- **ACF(1) = 0,307; ACF(2) = 0,174** — Bartlett bandı ±0,120 DIŞINDA
  (ilk iki gecikme anlamlı); gecikme 3-19 bant içi.
- **Ljung-Box:** Q(5)=36,2 > krit 11,0; Q(10)=37,6 > krit 18,3;
  Q(20)=41,3 > krit 31,4 → seri bağımlılık RED (beyaz gürültü
  reddedilir).
- **Etkin örneklem (Newey-West/Bartlett):** K5/K10/K20 pencereleriyle
  **n_eff = 155,3 / 145,0 / 151,8** — ham n'nin %54-58'i. Pencere
  duyarlılığı sınırlı (keçirgen).

### 3.2 Sembol kümelemesi

- 127 sembol; ortalama küme boyutu 2,11; maks 11 işlem/sembol.
- **ICC = −0,380 (negatif)** — sembol-içi varyans semboller-arasını
  aşıyor; tasarım etkisi 0,58 (kümelenme varyansı AZALTIR yönünde;
  pozitif paylaşımlı sembol etkisi KANITLANAMADI).
- **Bartlett varyans homojenliği: RED** (K²=538,1 > krit 79,1; df=60)
  — semboller arası getiri-varyans heterojen.

### 3.3 Zaman kümelemesi

- 226 farklı giriş günü; maks 4 işlem/gün; dispersiyon indeksi 0,158
  (günler arası UNDERSPREAD — kapasite 2 slot işlemleri zaman içinde
  yayar).
- Örtüşen işlem çifti: 98/267 (%36,7 — aynı anda açık pozisyon
  çakışması); ardışık aynı-sembol çifti 17/267.

### 3.4 Blok-bootstrap s² CI'ları (blok uzunluğu duyarlılığı)

| L | CI (yüzde 2,5-97,5) |
|---|---|
| 1 | [857; 10.207] |
| 5 | [461; 11.306] |
| 10 | [409; 11.999] |
| 20 | [375; 12.629] |
| 40 | [290; 12.736] |

CI'lar GENİŞ ve blok uzunluğuyla alt sınır düşer — ağır kuyruk +
bağımlılık altında s² nokta kestirimi belirsiz. Ki-kare CI'ı
(normallik) bu veride geçersizdir (heteroskedastisite + kuyruk);
yalnızca başvuru amacıyla raporlandı.

## 4. Episode akışı (TÜM 21.031 episode; sayım düzeyi)

- **k_eff_gün (episode) = 576,6** (1.550 gün episode üretti) — flip
  akımının k_eff_gün=205'ine kıyasla episode'lar gün düzeyinde DAHA
  AZ kümeli (tekrarların tek episode'a inmesi kümelenmeyi azalttı).
- Etkin sembol sayısı (Herfindahl tersi): **142,7** (240 sembolden).
- Günlük episode sayısı dispersiyon indeksi **22,9** (aşırı-
  yayılım — episode patlamaları var; k_eff düzeltmesi gerekli kılıyor).

## 5. Eski/yeni σ ayrımı (talimat: ayrı göster, birleştirme YOK)

| | Değer | n | Durum |
|---|---|---|---|
| σ_eski (donmuş) | 16,737 %/işlem | 12 | Görev C V0 / A2.1 — DEĞİŞTİRİLMEDİ |
| σ_yeni (kestirim) | 68,05 %/işlem (s; MAD 4,27) | 268 | PROPOSED — benimsenmedi |

- Oran ≈ 4,1× — ancak birim-koşullu (getiri tabanları farklı olabilir)
  ve σ_yeni ağır kuyruk + notional değişkenliği etkisi taşıyor.
- **Hiçbir benimseme/ortalama/güç güncellemesi yapılmadı** (talimat
  §4: pilot + episode örneklem büyüklüğü doğrulanmadan kesin σ/δ/güç
  iddiası üretme).

## 6. §4'ye taşınacak çıkarımlar (iddia DEĞİL)

1. İşlem-episode getirileri bağımlı (ACF1 anlamlı; LB RED) →
   bağımsızlık varsayımlı güç hesapları iyimserdir; n_eff ≈ 0,55·n.
2. s² kestirimi ağır kuyruk nedeniyle kararsız (bootstrap CI geniş) —
   σ için tek nokta iddiası üretilemez; MAD-tabanlı merkez-kütle
   kestirimi (4,27) ile s (68,0) arasında 16× fark rapor düzeyinde
   korunmalı.
3. Getiri tabanı (notional vs eşit-risk) standardizasyonu olmadan
   σ_eski/σ_yeni karşılaştırması anlamlı DEĞİLDİR — operatör kararı
   gerekir.

## 7. Sınırlamalar

- Yalnız kapasite-bulan 268 episode (seçim: kapasite politikası);
  20.761 kapasite-engelli episode'un karşı-olgusal sonucu üretilmedi.
- Kestirim DEV-dilimli; holdout'a uygulanmadı.
- SL çıkışlarının %76,9'u close-vekil (k3_partial) — SL gerçek mark
  fiyatından tetiklenmedi; bu σ_yeni kestirimine yakın-vekil kaynaklı
  belirsizlik ekler (K3 lossfix planı bağlamında).
- Ortalama getiri, toplam kâr, PF, isabet oranı, Sharpe, sıralama
  ÜRETİLMEDİ (kod + test garantisi; çıktı anahtarı taraması 22/22).

**§3 Sınıflandırması: VERIFIED (yöntem/koşum) + PROPOSED (σ_yeni
kestirimi; benimsenme YOK).**
