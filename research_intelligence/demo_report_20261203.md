# DEMO RAPORU — Görev 12 FAZ 5 (2026-12-03)

ETİKET: **SENTETİK / DEMO_ONLY — DEVELOPMENT_SET / EXPLORATORY**.
Bu demo kârlılık, edge veya gerçek OOS kanıtı olarak SUNULAMAZ.
Gerçek borsa bağlantısı YOK; yalnızca tohumlu sentetik fixture.

## 1. Koşum

| Öğe | Değer |
|---|---|
| Betik | `research_intelligence/demo_run_20261203.py` |
| Ham çıktı | `/tmp/canary-task12/demo_final_run3_20261203.txt` (SHA256 `3f330e02e8b5…78478`) |
| Makine çıktıları | `/tmp/canary-task12/demo_final/` (artefaktlar, karar günlükleri, demo_output.json) |
| Ortam | Python 3.12.3, tek iş parçacığı, `nice -n 19 ionice -c3`, `env -i`, ağ YOK |
| İzolasyon | ProductionSandbox aktif (socket/subprocess/canlı-yol/izin-dışı-yazma engelli); **0 ihlal** |
| Protokol | `research_protocol_20261203.json`, SHA256 `7b7c156e…389b` (dondurulmuş) |
| Fixture | 10 sembol × 600 bar (4h), tohum 20261203, tohumlu random walk (drift blokları) |

Not: üç kayıtlı koşum yapıldı — (1) birinci koşum, pipeline'da tek işlemli
`(symbol, direction)` anahtarında `posterior_sd=inf` → kanonik JSON
`NaN/Inf yasak` fail-closed hatasını YAKALADI (kanıt:
`demo_final_run_20261203.txt`, SHA256 `28276f4f…69db`); kök neden
`pipeline._posterior_sd_map` düzeltmesiyle giderildi ve regresyon testi
`test_posterior_sd_map_single_trade_key_is_none` eklendi; (2) ikinci
koşum başarılı (`demo_final_run2_…`, SHA256 `10484561…1ff9`); (3) lint
düzeltmeleri sonrası kanonik koşum (yukarıdaki tablodaki).

## 2. Sonuçlar — (A) çevrimdışı döngü

**A0 — veri YOK yolu (fail-closed kanıtı):** `run_offline_pipeline(None)`
→ `status=INSUFFICIENT_DATA`; boş girdili artefakt üretildi
(`artifact_insufficient.json`). Uydurma veri YOK. Bu, mevcut gerçek
durumdur: `klines_long.json` silindi; canlı DB ve borsa erişimi görev
kurallarıyla yasak.

**A1 — sentetik fixture:** `status_global=LCB_BELOW_COST`.

| Deneme | n_trades | LCB(net) | durum |
|---|---|---|---|
| V0_PROD_L180 | 8 | yok (<10 işlem) | INSUFFICIENT |
| V1_L90 | 6 | yok | INSUFFICIENT |
| V2_L270 | 3 | yok | INSUFFICIENT |
| V3_STOPI25 | 8 | yok | INSUFFICIENT |

Demoda hiçbir varyant 10 kapalı işleme ulaşamadı → hiçbirinde LCB
hesaplanmadı, hiçbiri OK olmadı → `LCB_BELOW_COST` global durumu.
Bu DÜRÜST sonuçtur: sentetik fixture'da kanıt yoktur ve pipeline bunu
uydurmaz. (Ekonomik yorum YAPILMAZ — veri sentetiktir.)

## 3. Sonuçlar — (B) SHADOW karar döngüsü

Karar anı: son sentetik bar kapanışı + 60 sn (üretim hizası). Emir/entry
intent ÜRETİLMEDİ; kayıtlar yalnız karar günlüğüne (hash zincirli) yazıldı.

| Çevrim | Kapılar | Karar | Red kodları |
|---|---|---|---|
| 1 | Üretim gerçeği: STRATEGY_NO_GO=1, ENTRY_PAUSE=1 | **NO_TRADE** | STRATEGY_NO_GO:1, ENTRY_PAUSE:1, LCB_BELOW_COST:13 |
| 2 | Varsayımsal açık kapılar (yalnız mekanik demo) | **NO_TRADE** | LCB_BELOW_COST:13 |
| 3 | Çevrim 2'nin idempotent tekrarı | **NO_TRADE** | idempotent_replay=True; YENİ kayıt YOK |

Gerekçeler: 13 artefakt girdisinin TAMAMI `status != OK` (hepsi
INSUFFICIENT — yetersiz işlem sayısı) olduğundan hiçbiri aday olmadı;
near-miss listesi boş (near-miss yalnız LCB≤0 / etkin-N / kapasite
yollarında üretilir). Çevrim 1'de sert üst kapılar ek olarak
STRATEGY_NO_GO + ENTRY_PAUSE redleri üretti (üretim gerçeğinde karar
her koşulda NO_TRADE).

Karar zinciri doğrulaması: her iki günlük de `valid=True`
(kapalı-kapılar günlüğü 1 kayıt, açık-kapılar günlüğü 1 kayıt —
idempotent tekrar kayıt eklemedi).

## 4. Performans (DEMO_ONLY)

| Metrik | Değer |
|---|---|
| Çevrimdışı pipeline (10 sembol × 600 bar, 4 varyant, B=2000 bootstrap) | 53,7 sn |
| Karar çevrimi (hafif döngü) | ~1,4 ms/çevrim |
| Toplam duvar saati | 53,8 sn |
| Tepe RSS | ~138 MB |
| Sandbox ihlali | 0 |

Önbellek başarısı / yeniden hesaplanan feature sayısı: UYGULANAMAZ —
pipeline özellik önbelleği kullanmaz (her deneme replay üzerinden
yeniden hesaplar; önbellek katmanı protokolde YOKTUR). 519 sembol /
41–60 sn tarihsel kıyaslaması TEKRARLANMADI (görev kuralı; yalnızca
kaynak olarak anılır [O]).

## 5. Hüküm

Pipeline mekanik olarak uçtan uca ÇALIŞIYOR (fail-closed yolları,
idempotency, hash zinciri, izolasyon dahil). Ekonomik sonuç YOKTUR ve
OLMAMASI beklenir: veri sentetik, gerçek tarihsel veri YOK. Karar
çıktısı her yolda NO_TRADE. STRATEGY_NO_GO değişmedi.
