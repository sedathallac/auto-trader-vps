# MME Güvenlik Marjı Kuralı — Talimat D / K3

Tarih: 2026-12-07. Yetki: operatör Talimat D §1 K3 kararı.
Durum: **PROPOSED (kural kaydı) — MME sayısal değeri UNRESOLVED.**

## 1. Başlangıç güvenlik marjı kuralı (operatör kararı)

- Başlangıç güvenlik marjı (SM) = **0,5 × C2** (C2 = 0,4887 %/işlem
  PROPOSED üst-tahmini maliyet-model hatası payı → başlangıç SM =
  0,2444 %/işlem, YALNIZ kural olarak; benimsenmiş MME değeri ÜRETMEZ).
- Revizyon yönü: **YALNIZCA YUKARI.** Shadow (canlı-gözlem) verisiyle
  gözlemlenen gerçek maliyet-model hatası, SM'yi yalnızca ARTIRabilir.
  Azaltma = bağımsız kanıt + yeni protokol sürümü (Aşama 2.1 §5
  monotonluk kuralıyla aynı).

## 2. MME durumu: UNRESOLVED

- C2'nin gerçek maliyet-model belirsizliğini temsil ettiği
  KANITLANAMAZ (INSUFFICIENT — slippage senaryo sınırları + funding
  P90 üst-tahmin kurulumu; gerçek dağılım ölçülmedi, canlı-replay
  fark verisi YOK).
- Bu koşulda MME için SAYI ÜRETİLMEZ (talimat D yürütme eki:
  "C2 yetersizse sayı üretme, MME UNRESOLVED bırak").
- Sayısal ızgara YALNIZ duyarlılık tablosu olarak geçerli
  (Aşama 2.1 §5: SM 0/0,5/1,0×C2 → MME 2,4394/2,6837/2,9281
  %/işlem — PROPOSED, benimsenmedi).

## 3. Benchmark ölçüsü (A1 güncellemesi)

- Benchmark hurdle artık RİSK-EŞLEŞTİRİLMİŞ ölçekte raporlanır
  (Talimat D §2 A1): BTC B&H 51,35 %/yıl → eşit-maruziyet
  0,1588 %/yıl (equity) → işlem-başı eşdeğer 0,7029 %/işlem
  (λ = 0,3604 maruziyet düzeltmesiyle; "getiri ÷ işlem sayısı"
  yöntemi İPTAL). ETH: 84,76 %/yıl → 0,2621 %/yıl → 1,1603 %/işlem.
- Seçim kuralı değişmez: hurdle = max(nakit, BTC B&H) — dev dönemi.
- Boğa rejimi bağımlılığı: BTC yıllık kırılım −64,2 % (2022) ile
  +302,7 % (2020) arasında — hurdle rejime BAĞLIDIR (bkz.
  benchmark_hurdle_risk_matched_20261207.json).

## 4. Operatör risk beyanı alanları (BOŞ — bilinçli)

Resmi MME benimseme aşaması, aşağıdaki alanlar DOLU olmadan
BLOKE kalır (talimat D K3):

- [OPERATÖR: minimum yıllık net getiri = ______________]
- [OPERATÖR: maksimum kabul edilebilir düşüş = ______________]
- [OPERATÖR: öğrenme bütçesi = ______________]

Bu alanların boşluğu bu belgede KAYIT altındadır; doldurulmaları
operatörün yazılı beyanıyla olur ve MME benimseme kapısını açar.

## 5. Kanıt zinciri

- C2 türetimi: `mme_mu_alt.py` L162-171 (slip üst 0,12 + funding
  0,3687); kayıt `mme_mu_alt_20261206.json`.
- Duyarlılık ızgarası: `mme_c2_sensitivity_20261207.py` /
  `mme_c2_sensitivity_20261207.json` (Aşama 2.1 §5).
- Risk-eşleştirilmiş benchmark: `benchmark_hurdle_risk_matched_
  20261207.py` / `.json` (Talimat D A1).
