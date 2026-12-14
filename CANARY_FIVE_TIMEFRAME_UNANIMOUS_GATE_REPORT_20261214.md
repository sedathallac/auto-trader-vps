# CANARY — 5 TIMEFRAME OYBİRLİĞİ KAPISI RAPORU (2026-12-14)

**Talimat**: P0 ULTRA (operatör Cumali), BÖLÜM B
**Dal**: `feat/academic-v2-live-engine-20261213` @ **03657ce** (push'suz; taban cdd34d3 = canlı VPS HEAD)
**Tam paket**: 2448 passed / 0 failed (2026-12-14 07:13–07:27 UTC, exit 0); 5TF paketi tek başına 16/16 (taze koşum 2026-12-14 ~04:50 UTC)

---

## KARAR ALANI

**FIVE_TF_GATE: VERIFIED** (kod + test düzeyinde; üretim aktivasyonu deploy bekler — bkz. §4)

---

## 1. Sözleşme (B1-B2)

Zorunlu zaman dilimleri: **5m + 15m + 1h + 4h + 1d** (`canary_tf_gate.TF_INTERVALS`).

- LONG emri: `5m=LONG AND 15m=LONG AND 1h=LONG AND 4h=LONG AND 1d=LONG`
- SHORT emri: `5m=SHORT AND 15m=SHORT AND 1h=SHORT AND 4h=SHORT AND 1d=SHORT`
- Her TF bağımsız yön üretir: LONG / SHORT / NEUTRAL / DATA_INSUFFICIENT / STALE / WARMUP_INCOMPLETE
- 4/5 çoğunluk, ağırlıklı oylama, ortalama yön puanı, eksik-TF telafisi, 3-TF fallback **YASAK** — kodda yok
- Tek TF ters/nötr/eksik/geçersiz → yeni ENTRY RED
- LONG ve SHORT için aynı sıkılık (aynı fonksiyon, simetrik)

## 2. Merkezi son kontrol (B4)

Kapı yalnızca aday üretiminde uygulanıp bırakılmaz: `canary_live` ENTRY
intent/reservation atomik kilidi içinde **emir gönderilmeden hemen önce**
yeniden değerlendirilir (`FIVE_TF_UNANIMOUS_PASS` / `FIVE_TF_UNANIMOUS_BLOCK`
+ jeton). Legacy motor, V2 adapter ve diğer her emir yolu bu kontrolü
atlayamaz — kontrol `try_entry` yolundadır, kaynağa bakmaz.

Reason code envanteri (tam): `TF_5M_CONFLICT`, `TF_15M_CONFLICT`,
`TF_1H_CONFLICT`, `TF_4H_CONFLICT`, `TF_1D_CONFLICT`, `TF_NEUTRAL`,
`TF_DATA_INSUFFICIENT`, `TF_STALE`, `TF_WARMUP_INCOMPLETE`,
`TF_CANDLE_NOT_CLOSED`, `TF_VERSION_MISMATCH`.

## 3. Mum kapanışı ve veri zaman sözleşmesi (B3)

- Yalnız TAMAMLANMIŞ mumlar; açık 5m/15m/1h/4h/günlük mum sinyal üretmez;
  son tamamlanmış UTC günlük mum esas alınır
- Her TF sinyal kaydı: symbol, direction, timeframe, candle_open_time,
  candle_close_time, feature_asof, source_timestamp, strategy/model version,
  data freshness, signal score, rejection reason
- `canary_tf_provider` manifest **sürüm 2 = BEŞ TF sözleşmesi**; v1 (üç-TF)
  manifest **RED** — karma kapı yok, geçiş fail-closed
- 5m/1d döngü + durum izleme eklendi; `deploy/install_tf_manifest.py`
  sürümü sabitten yazar; 5TF PROPOSED aday manifesti
  (`tf_params_manifest_5tf_proposed_20261214.json`) provenance belgeli
  (5m/1d tanımlayıcı genişletme — optimize DEĞİL)

## 4. EXIT bağımsızlığı (B5)

Beşli oybirliği YALNIZCA yeni pozisyon açılışı içindir. STOP / EXIT /
REDUCE / exchange protection / liquidation izleme / acil risk aksiyonları
5-TF onayı beklemez; mevcut koruma zinciri değişmedi. Doğrulama:
2026-12-14 04:45 UTC salt-okunur VPS okuması — **pos7 ETHFIUSDT SHORT
−64,4 @0,3557 PROTECTED (C281P7)** + **pos8 ONDOUSDT SHORT −72,8 @0,2135
PROTECTED (C281P8)**, ikisi de OPEN, stop algo emirleri yerinde.

## 5. Hedefli testler (B6 / H)

`tests/test_five_tf_unanimous_gate_20261214.py` — 16 test, B6'nın 12
senaryosunun tamamı:

| # | Senaryo | Sonuç |
|---|---------|-------|
| S1 | Beş TF LONG → PASS | ✅ |
| S2 | Beş TF SHORT → PASS | ✅ |
| S3 | 4 LONG + 1 SHORT → BLOCK | ✅ |
| S4 | 4 SHORT + 1 LONG → BLOCK | ✅ |
| S5 | Bir TF NEUTRAL → BLOCK | ✅ |
| S6 | Bir TF DATA_INSUFFICIENT → BLOCK | ✅ |
| S7 | Bir TF STALE → BLOCK | ✅ |
| S8 | Günlük mum kapanmamış → son tamamlanan günlük mum | ✅ |
| S9 | Legacy yol 3-TF ile deneme → BLOCK | ✅ |
| S10 | V2 yolunda beşli kontrol atlama denemesi → BLOCK | ✅ |
| S11 | Aynı sembol+karar anında paralel ENTRY yarışı → tek intent | ✅ |
| S12 | EXIT/STOP/REDUCE beşli ENTRY kapısından bağımsız | ✅ |

Ayrıca 6 mevcut TF test dosyası 5TF sözleşmesine geçirildi
(test_tf_gate_integration / signals / token_security / manifest_activation /
tf_provider / stage6_universe_selection). Hiçbir testte gerçek Binance emri
gönderilmedi.

## 6. Üretim durumu ve kalan kapılar

- VPS (`/opt/futures-canary`) HEAD = **cdd34d3** — 5TF kodu ÜRETİMDE DEĞİL
  (dal push'suz; deploy = operatör kararı, BÖLÜM G3 merdiveni)
- **ENTRY pause AKTİF** (`entry_paused=1`, 2026-12-14 01:10:17 UTC,
  `canary_control.py` resmî araçla; audit kayıtlı) — operatör kuralı:
  beşli sistem üretime alınıncaya kadar yeni ENTRY pause kalır
- HALT = CANARY_ACTIVE; monitor 15 dk döngüsü çalışıyor
- Aktivasyon için: PR + 3 CI job yeşil → `deploy_canary_release.py` →
  5TF manifest aktivasyonu → monitor HEALTHY → operatör ENTRY resume kararı

## 7. Kanıt konumları

- Kod: `canary_tf_gate.py` (253 satır değişiklik), `canary_tf_provider.py`,
  `canary_live.py` (beşli değerlendirme + jeton/guard), `canary_runner.py`,
  `canary_scanner.py`, `deploy/install_tf_manifest.py`
- Testler: `tests/test_five_tf_unanimous_gate_20261214.py` (413 satır) +
  6 güncellenen TF dosyası
- Commit: **03657ce** (2026-12-14 05:28:41 +0300) — BÖLÜM B tamamı

**Son operatör kuralı teyidi**: 5 TF'den herhangi biri LONG/SHORT yönünü
onaylamıyorsa hiçbir yeni işlem açılmaz — legacy ve V2, LONG ve SHORT için
istisnasız geçerlidir.
