# MME VE TEST B GÜCÜ DUYARLILIK RAPORU — Talimat F §4

- **Yetki:** TALİMAT F §4 (2026-12-08) — MME ve Test B gücü: bileşen
  ayrımı, ETH benchmark senaryosu, operatör-alıntısı değerlerin durumu
- **Tarih:** 2026-12-08 (UTC)
- **Kayıt:** trial_registry TC015 (REGISTERED → COMPLETED_VERIFIED;
  sonuç görülmeden önce kaydedildi)
- **Kanıt dizini:** `~/canary-realdata-20261205/pipeline_full/
  mme_power_sensitivity_20261208/` — `mme_power_sensitivity_20261208.json`
  (sha256 10fae830…d3f1), koşum logu (sha256 5a9fdf6b…9cff,
  **EXIT=0**)
- **Uygulama:** `canary_research/random_entry/
  mme_power_sensitivity_20261208.py` (sha256 ef98c9a7…4d73f) +
  `tests/test_mme_power_sensitivity_20261208.py` (sha256 bab3c232…
  9616) — **testler 24/24 PASS**
- **Sınıflandırma: VERIFIED (donmuş formül replikasyonu + koşum) /
  PROPOSED (tüm bileşen ve duyarlılık değerleri — benimsenme YOK) /
  UNRESOLVED (MME sayısal değeri ve δ)**

## 1. Donmuş formül birebir doğrulaması (VERIFIED)

A2.1 formülü değiştirilmeden replike edildi ve `testb_power_realistic_
20261207.json` donmuş değerleriyle **birebir** doğrulandı:

- sd(102, 34) = **1,8902** (σ=16,737 %/işlem donmuş)
- Güç (Holm ilk adım, z0=2,2414): δ=0,3023 → **0,0187**; δ=0,4887 →
  **0,0237**; δ=5,0 (sentetik) → **0,6568** — JSON değerleriyle aynı.

## 2. ETH benchmark senaryosu (PROPOSED — ayrı raporlanır)

Talimat §4'ün istediği ETH senaryosu, A1 risk-eşleştirilmiş ölçüden
(benchmark_hurdle_risk_matched_20261207.json, kapılarla doğrulandı):

| | BTC (seçim kuralı) | ETH (senaryo) |
|---|---|---|
| Dev dönemi yıllık net | 51,35 % | 84,76 % |
| Risk-eşleştirilmiş (equity) | 0,1588 %/yıl | 0,2621 %/yıl |
| İşlem-başı eşdeğer | 0,7029 %/işlem | **1,1603 %/işlem** |

- Maruziyet düzeltmesi: λ = 0,3604 (Little yasası), ε = 0,3092 %; "getiri
  ÷ işlem sayısı" yöntemi İPTAL edildiği yapının içinde korundu.
- **Rejim bağımlılığı:** ETH yıllık kırılım −72,6 % ile +468,9 % arasında
  — hurdle rejime bağlı; ayı yıllarda negatif (nakit seçim kuralı).
- Seçim kuralı değişmedi: hurdle = max(nakit, BTC B&H). ETH yalnız
  senaryo; benimsenmedi.

## 3. C2 ve 0,5×C2 ayrı bileşenler (PROPOSED / INSUFFICIENT)

| Bileşen | Değer [%/işlem] | Durum |
|---|---|---|
| C1 (benchmark marjı) | 0,3023 | PROPOSED |
| **C2 (maliyet-model yedeği)** | **0,4887** | PROPOSED üst-tahmin; gerçek belirsizlik temsili INSUFFICIENT |
| **SM = 0,5×C2** | **0,2444** | K3 kuralı (yalnız yukarı revizyon); benimsenmiş MME üretmez |
| C2 alternatif %50 senaryo | 0,1512 | operatör onayı olmadan nihai DEĞİL |
| C3 (rejim/canlı marjı) | 0,791 | PROPOSED (C1+C2'nin %100'ü) |

- **İki farklı donmuş MME bileşimi vardır ve İKİSİ DE benimsenmedi:**
  mme_mu_alt (C1+C2+C3) = 1,5821 %/işlem; mme_daily_units sembolik
  (H_pt+C2+SM) = 1,4360 %/işlem. K3 operatör risk beyanı alanları BOŞ
  olduğu için **MME sayısal değeri UNRESOLVED kalır** (sayı ÜRETİLMEDİ).

## 4. Operatör-alıntısı değerler (talimat §4 metninden)

| Alıntı | Zorunlu etiket | Repo içi kaynak |
|---|---|---|
| "1,89335 %/işlem" | **yalnız PROPOSED** | **INSUFFICIENT** — repo (research_intelligence, canary_research) ve kanıt dizinlerinde birebir eşleşme YOK; en yakın donmuş değer sd(102,34)=1,8902 (KOŞULLU sd — eşik veya σ DEĞİL) |
| "~%2,6" | eşik olarak KULLANILMAZ | INSUFFICIENT — birebir eşleşme YOK; en yakın SM ızgara hücresi MME(SM=0,5×C2)=2,6837 (PROPOSED, benimsenmedi) |
| "%3,88" | eşik olarak KULLANILMAZ | INSUFFICIENT — karşılık YOK |

Bunlar **önceden benimsenmiş eşik olarak KULLANILMADI**; hiçbir ızgara
hücresine δ veya σ olarak girmedi (test güvencesi: 24/24 içinden
`test_operator_quoted_values_not_in_grids`). Talimat gereği yeni veriye
ve protokoldeki bağımlılık modeline göre yeniden hesap gereklidir.

## 5. δ = μ_alt − MME ayrımı (UNRESOLVED)

- mme_mu_alt'ta μ_alt = MME (piyasalanabilir en küçük avantaj; N'yi
  küçültmek için indirilmedi) → **δ = 0 yapım gereği**; bu nedenle güç
  ızgaralarında kullanılan C1/C2/ETH değerleri **bileşen senaryolarıdır,
  δ DEĞİLDİR**.
- Gerçek δ, operatörün μ_alt tanımına (benchmark/marj kararı) bağlıdır —
  bu kapı AÇIK DEĞİL, UNRESOLVED olarak korunur.

## 6. Yeni bağımlılık modeli ve koşullu güç ızgarası

**Model çeşitleri (5):** A_YERLESIK_KUME (n=102, k=34 donmuş tasarım);
A_FORMULA_NEW_COUNT (donmuş formül, TC014 sayımları n=268, k=226 gün —
bağımsızlık varsayımı pilot ACF1=0,307 tarafından çürütülmüş olsa da
formülün kendisiyle karşılaştırma için); B_NW_EFF_K5/K10/K20 (TC014
Newey-West etkin örneklem 155,3 / 145,0 / 151,8).

**σ senaryoları (3):** σ_eski 16,737 (donmuş, n=12); σ_yeni s=68,05
(PROPOSED — ağır kuyruk + birim-koşullu: notional tabanlı %; σ_eski ile
taban farkı doğrulanamıyor); σ_yeni MAD=4,27 (İLLÜSTRATİF merkez-kütle —
ortalamaya çıkarım için doğru dağılım ölçeği DEĞİL).

**δ senaryoları (3):** C1 0,3023; C2 0,4887; ETH 1,1603.

45 hücrenin tamamı KOŞULLU dur (benimsenme YOK). Temsilî hücreler:

| Model | σ | δ | sd | Güç |
|---|---|---|---|---|
| A yerleşik | 16,737 | ETH 1,1603 | 1,890 | 0,052 |
| A formül/yeni sayım | s 68,05 | C2 0,4887 | 3,614 | 0,018 |
| B NW K10 | 16,737 | C2 0,4887 | 1,390 | 0,029 |
| B NW K10 | s 68,05 | ETH 1,1603 | 5,651 | 0,021 |
| B NW K10 | MAD 4,27 | ETH 1,1603 | 0,357 | 0,843 |
| B NW K10 | MAD 4,27 | C2 0,4887 | 0,357 | 0,191 |

**Okuma (iddia DEĞİL):** σ_yeni(s) altında TÜM hücreler < 0,03 — güç
yetersizliği s-tabanlı ölçek altında yapısal görünüyor; MAD ölçeğinde
ETH senaryosu için 0,84'ye çıksa da MAD ortalamaya çıkarımın doğru
dağılım ölçeği değildir (s↔MAD 16× fark; ağır kuyruk). Bu aralık
tam olarak "kesin σ/δ/güç iddiası ÜRETİLEMEZ" sonucunun nedenidir.

## 7. Koşullu gerekli-n (güç 0,80; Model B K10, ρ=0,541)

| σ | δ=C1 | δ=C2 | δ=ETH |
|---|---|---|---|
| σ_eski 16,737 | 15.767 | 6.033 | 1.070 |
| s 68,05 | 260.614 | 99.722 | 17.690 |
| MAD 4,27 | 1.029 | 394 | 70 |

- Mevcut sonuç-taşıyan örneklem: **n=268** kapalı işlem-episode
  (kapasite politikasıyla seçilmiş); 21.031 episode SAYIMDIR (sonuç
  değişkeni YOK); 20.761 kapasite-engelli episode'un karşı-olgusu
  üretilmez; **holdout MÜHÜRLÜ**.
- Kapalı biçim (0,5/√n ölçüm-gürültü terimi hariç) — KOŞULLU hücreler,
  kesin gerekli-n iddiası DEĞİL.

## 8. Sınırlamalar ve açık kapılar (dürüst kayıt)

1. **MME UNRESOLVED** — K3 operatör risk beyanı alanları (minimum yıllık
   net getiri / maks düşüş / öğrenme bütçesi) BOŞ; doldurulmaları yazılı
   operatör beyanıyla MME benimseme kapısını açar.
2. **δ UNRESOLVED** — μ_alt operatör kararı; C1/C2/ETH hücreleri δ DEĞİL.
3. **σ birim uzlaşması** — σ_eski (n=12) ile σ_yeni (notional-%) taban
   farkı bu pilottan doğrulanamaz; operatör kararı.
4. **Ağır kuyruk** — s² bootstrap CI'ı geniş (L40 [290; 12.736]);
   tek nokta σ iddiası üretilemez (TC014 bulgusu aynen geçerli).
5. Talimat §4'ün yasakladığı şekilde hiçbir kesin σ/δ/güç iddiası
   üretilmedi; hiçbir değer benimsenmedi (`adoption: NONE`).

**§4 Sınıflandırması: VERIFIED (formül replikasyonu + koşum) + PROPOSED
(bileşenler ve koşullu duyarlılık; benimsenme YOK) + UNRESOLVED (MME ve
δ).** Sonuçlar §9 nihai raporun MME_AND_POWER_SENSITIVITY bölümüne
taşınacak.
