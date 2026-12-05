# PERFORMANS RAPORU — Görev 12 (2026-12-03)

ETİKET: ölçümler SENTETİK fixture üzerinde DEMO_ONLY; üretim yükü
iddiası DEĞİL. Kaynak kuralları: `nice -n 19`, `ionice -c3`, tek iş
parçacığı, `env -i` temiz ortam.

## 1. Çevrimdışı araştırma döngüsü (ağır)

| Senaryo | Süre | Tepe RSS |
|---|---|---|
| 10 sembol × 600 bar, 4 varyant, stationary bootstrap B=2000, PBO 8-bölme, Romano-Wolf B=1000, ruin simülasyonu | 53,7 sn | 138,3 MB |

Ölçek notu: süre yaklaşık doğrusal (sembol sayısı × bar), bootstrap
çoğaltmaları sabit. 519 sembollük tarihsel kıyaslama (41–60 sn)
TEKRARLANMADI (görev kuralı; yalnız tarihsel benchmark olarak anılır).
Bu paket 519 sembol için replay tabanlı olduğundan tarihsel sayıyla
karşılaştırılabilirlik SINIRLIDIR (farklı ölçüm tanımı — beyan edilir).

## 2. Çevrimiçi SHADOW karar döngüsü (hafif)

| Metrik | Değer |
|---|---|
| Tek çevrim (10 sembollük anlık görüntü, artefakt tüketimi, kapılar, drift, kapasite) | ~1,4 ms |
| Aynı çevrimin idempotent tekrarı (günlük taraması dahil) | kayıt eklemez |

Karar döngüsü backtest ÇALIŞTIRMAZ — yalnız hazır artefaktı okur;
bu nedenle süre sembol sayısıyla sınırlı büyür (O(n sembol kapı
kontrolü) + O(k artefakt girdisi)).

## 3. Test paketi

| Öğe | Değer |
|---|---|
| 128 test, tam mod (kalibrasyon N_H0=1000, N_COV=500, B=400 iç) | 708,1 sn |
| 127 test, tam mod (regresyon testi öncesi koşum) | 700,7 sn |
| FAST mod (CANARY_TASK12_FAST=1) | ~39 sn (yalnız test_pipeline_e2e) |
| Kayıtlı ham çıktılar | `/tmp/canary-task12/test_run_full{,2,3_final}_20261203.txt` |

## 4. Önbellek / yeniden hesaplama beyanı

Özellik önbelleği YOKTUR (protokolde tanımlı değil); her deneme
replay ile yeniden hesaplar. "Önbellek başarısı" metriği bu nedenle
UYGULANAMAZ — INSUFFICIENT olarak raporlanır (uydurma yok).

## 5. Kaynak kuralına uygunluk

Tüm kayıtlı koşumlar `nice -n 19 ionice -c3 env -i` altında, tek iş
parçacığında yürütüldü; yazmalar yalnız teslimat dizinleri ve
`/tmp/canary-task12/` altına yapıldı; ağ YOK (sandbox + conftest
audit-hook). Demo koşumunda sandbox ihlali: 0.
