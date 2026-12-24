# archive/v2 — Academic V2 giriş karar kaynağı (EMEKLİ)

**Operatör kararı, 2026-12-23:** V2 (Academic V2 kompozit) giriş karar
kaynağı canlı bottan kaldırıldı ve bu dizine arşivlendi.

## Neden arşive alındı (kanıt zinciri)

- **Araştırma kabulü RED** (`canary-akademik-son-kabul-20261214`):
  placebo kritik FAIL — negatif kontrol pozitif kontrolle aynı tasarımı
  paylaşıyordu; SUPPORTED faktör **0/28**.
- **Weights artefaktı üretilemez** (`canary-v2-weights-engeli-20261214`):
  C3 (fm_spanning donmuş, 0 satır) + C7 (placebo 28/28 FAIL) —
  `export_v2_weights.py` exit 1 (fail-closed).
- Bunun üzerine canlıda `unweighted_experimental` modu (27 faktör eşit-oy)
  çalıştırılmıştı (2026-12-15 talimatı); o da araştırma-doğrulamalı bir
  kenar taşımıyordu. Operatör 2026-12-23'te V2'yi tamamen arşive kaldırdı.

## Bu dizindekiler

| Dosya | Rol (arşiv öncesi) |
|---|---|
| `canary_v2_adapter.py` | weights artefaktı sözleşmesi + kompozit skor + kaynak etiketleri |
| `canary_v2_engine.py` | donmuş 28 faktör hesaplama motoru (PIT/bar sözleşmeleri) |
| `export_v2_weights.py` | SUPPORTED faktörler → weights artefaktı (offline operatör aracı) |
| `test_canary_v2_adapter.py` | kabul testleri T1-T8 (hazırlık §11) — **tarihsel** |
| `test_v2_unweighted_20261215.py` | deneysel mod kabul testleri M1-M5 — **tarihsel** |

Test dosyaları module-level `SkipTest` ile işaretlendi: canlı suitte
toplanmazlar; canlı koddan v2 arm'i kaldırıldığı için yeni kodla
**çalışmazlar** — yalnızca arşivledikleri davranışın referans kaydıdır.

## Canlı koddaki izler (bilinçli)

- `canary_entry_source.py` (yeni): giriş kaynağı sözleşmesinin tek noktası;
  `validate_entry_source("v2")` bilinçli REDder (legacy'ye sessiz geri
  düşüş YOK — fail-closed). VPS env'inde `CANARY_ENTRY_SOURCE=v2` kalırsa
  bot başlangıçta FATAL ile durur.
- `canary_brain.py` `PredictionRecord` alanları (`source`, `v2_model_version`,
  `v2_composite_z`, `v2_factor_z`, `v2_mode`, `v2_votes`): tarihsel BRAIN_DB
  kayıtlarının deserializasyonu için KORUNUR (şema sözleşmesi).
- `deploy/canary_monitor.py` `entry:v2_source`: v2 denetimi emekli; yalnızca
  eski-env tespiti (son RUNNER_START hâlâ `entry_source="v2"` diyorsa WARN).

## Canlıya alma yolu

Yok. Yeni bir giriş karar kaynağı (ör. HYP-031 haftalık kesitsel momentum)
`canary_entry_source.py` sözleşmesine AÇIKÇA eklenmelidir; bu dizindeki
kod otomatik olarak geri yüklenMEZ.
