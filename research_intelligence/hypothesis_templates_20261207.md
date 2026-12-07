# Yeni Hipotez Kayıt Şablonları — Talimat D §2 A3

Tarih: 2026-12-07. Durum: **YALNIZ ŞABLON — hiçbir hipotez KAYDEDİLMEDİ,
uygulanmadı, backtest EDİLMEDİ.** Doldurulmaları = yeni protokol sürümü
(r3 zincirine ek amendment) + operatör yazılı onayı gerektirir.
Her kayıt r3.1.b parmakizine tabidir; KANARY ailesi kapatıldıysa
r3.1.f pivot kuralı yeni kayıtları da bağlar (belgeli yeni bilgi şartı).

## Şablon A — Yavaş trend takibi (slow trend-following)

```
HİPOTEZ KAYDI — [id: ______________]
hypothesis_family: slow_trend_following
kayıt tarihi (UTC): ____________  yetki: operatör onayı #__________

1. EKONOMİK GEREKÇE (belgeli yeni bilgi — r3.3):
   [NEDEN bu hipotez var? KANARY sonuçlarından/bağımsız kanıttan
    öğrenilen SOMUT şey + kaynak referansları]
2. feature_set:
   [özellik listesi + hesap pencereleri — ör. TSMom lookback L=____
    (4h bar), yardımcı özellikler: ____]
3. signal_rules:
   [giriş/çıkış kuralı tam tanımı — momentum işareti mi, eşik mi,
    flip mi; doğrulama penceresi ____]
4. parameters: {tüm sayısal parametreler — tablo halinde}
5. timeframe: 4h  (değişiklik = yeni hipotez)
6. universe: <dev/holdout split manifest sha256 — YENİ bölünme gerekirse
   yeni manifest + yeni seed; KANARY split'i YENİDEN KULLANILAMAZ
   (r3.1.f/2)>
7. stop_exit_model: [SL/SAFE/flip mekanikleri + eşikler]
8. cost_model: [senaryo sabitleri sürümü + C2 muadili belirsizlik payı]
9. direction_logic: [long/short karar kuralı]
10. FARKLILIK BEYANI (KANARY ile): [en az bir MADDE handcraft farkı:
    lookback/rejim/evren/yön mantığı — isim farkı YETERLİ DEĞİLDİR]
11. fingerprint: sha256(canonical_json(2..9)) = ____________
12. kabul/ret kuralı (değerler HESAPLANMADAN): [δ senaryosu, n/k
    gereksinimi, Test A/B muadili, placebo kalibrasyonu planı]
13. deneme kaydı: trial_registry_ext.csv'ye eklenir (r3.1.c alanları)
```

## Şablon B — Carry (funding-rate carry)

```
HİPOTEZ KAYDI — [id: ______________]
hypothesis_family: funding_carry
kayıt tarihi (UTC): ____________  yetki: operatör onayı #__________

1. EKONOMİK GEREKÇE (belgeli yeni bilgi — r3.3):
   [carry'nin varlık sınıfındaki kanıt dayanağı + KANARY sonuçlarından
    bağımsız ölçüm planı; funding verisinin point-in-time ELDE EDİLMESİ
    (şu an YOK — veri kapısı ayrıca açılmalı)]
2. feature_set: [funding oranı EWMA ____ bar; premium indeksi ____;
    momentum etkileşimi ____]
3. signal_rules: [giriş: funding ______ olduğunda yön ______;
    çıkış: funding normale döndüğünde / ____ bar sonunda]
4. parameters: {____}
5. timeframe: 4h (funding 8h — hizalama kuralı: ____)
6. universe: <manifest sha256 — Şablon A/6 notu aynen>
7. stop_exit_model: [carry'de stop mesafesi volatiliteye göre ____;
    gap riski ayrıca]
8. cost_model: [carry'de maliyet yapısı FARKLI — funding hem sinyal hem
    maliyet; çifte sayım yasak sözleşmesi]
9. direction_logic: [pozitif funding → ____; negatif → ____]
10. FARKLILIK BEYANI (KANARY ile): [____]
11. fingerprint: sha256(canonical_json(2..9)) = ____________
12. kabul/ret kuralı (değerler HESAPLANMADAN): [____]
13. deneme kaydı: trial_registry_ext.csv (r3.1.c)
```

## Bağlayıcı notlar

- Her iki şablonda da **değerler boş bırakılmıştır** — doldurma
  öncesi yazılır ve hash'lenir (ön-kayıt disiplini).
- KANARY hipotezi henüz KAPATILMADI (keşif geçişi 1 başlamadı);
  şablonlar yalnız r3.1.f/2'deki yeniden-açma/koruma çerçevesinin
  parçası olarak HAZIRLANMIŞTIR.
- Carry için funding point-in-time verisi mevcut değildir (yalnız
  P90 özet ölçümü var) — veri yoksa hipotez kaydı AÇILAMAZ
  (INSUFFICIENT_DATA kapısı).
