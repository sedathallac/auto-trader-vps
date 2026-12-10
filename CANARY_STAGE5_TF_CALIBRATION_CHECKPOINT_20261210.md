# CANARY AŞAMA 5 — TF KALİBRASYON CHECKPOINT (2026-12-10)

Etiketler: **VERIFIED** (kod+test kanıtlı) / **PARTIAL** / **INSUFFICIENT** /
**NOT IMPLEMENTED**. Tüm çalışma YEREL: VPS/canlı hesap/emir/DB'ye DOKUNULMADI;
push/merge/deploy YAPILMADI.

---

## 0. Özet

Aşama 5'in üç eksik parçası kapatıldı:

1. **v2 TF jeton güvenliği (§4.5)** — VERIFIED (commit b9875c1)
2. **Üretim TF kanıt sağlayıcısı + runner bağlantısı (§4.2)** — VERIFIED
   (commit 931e01e)
3. **15m/1h lookback kalibrasyonu (§4.3, gerçek veri, walk-forward)** —
   VERIFIED (araştırma altyapısı) / **EDGE_NOT_PROVEN** (istatistiksel
   sonuç — dürüst etiket)

Kalibrasyon sonucu: seçilen çift **(L15m=288, L1h=336)** üç dilimde de
donmuş 4h-only tabanını İYİLEŞTİRİYOR (train 0,465 / val 0,708 / OOS 0,318
Sharpe; taban 0,302 / 0,374 / 0,122) — ancak OOS bootstrap %95 CI sıfırı
içeriyor → **edge KANITLANMAMIŞ**. Manifest **PROPOSED** olarak teslim
edildi; üretim aktivasyonu OPERATÖR onayına kilitli.

---

## 1. v2 TF jeton güvenliği (§4.5) — VERIFIED

Kapanan açıklar (v1'in kanıtlanmış zaafları):

| Açık | Çözüm | Test |
|---|---|---|
| jeton döngü kimliğini karşılaştırmıyordu | `TF_GATE_CURRENT_CYCLE_KEY` aktif döngü çapraz kontrolü | T1/T1b |
| tek kullanım tüketilmiyordu | atomik compare-and-delete (`rowcount==1`) | T6/T7 |
| jeton intent/client id'ye bağlı değildi | v2 biçimi `v2\|yön\|döngü\|cutoff\|mint\|cid` | T5c |
| reddinde kalıntı yetki | EntryNotAuthorized yolunda jeton geri silinir | T10 |

Ek sözleşmeler: cutoff gelecek/yaş denetimi (T2), gelecek mint (T3), TTL
(T4), sembol/yön kapsamı (T5a/b), v1 biçim RED (T5d), UNKNOWN idempotency
korunur (T8), doğrudan submit yasağı (T9). Mint, cid sahipliği
(BD_RESERVED_INTENT) SONRASINA taşındı — kimlik henüz belli olmayan jeton
basılmaz.

Kanıt: `tests/test_tf_gate_token_security_20261210.py` (22 test) +
güncellenen 2 entegrasyon testi. Tam suit: **2137 passed / 98 skipped /
1 xfailed / 19 subtests, exit 0** (1168,5 sn).

## 2. Üretim TF kanıt sağlayıcısı (§4.2) — VERIFIED

`canary_tf_provider.py`:
- `validate_kline_series`: tekdüze open_ts, tam aralık (gap→RED), son
  TAMAMLANMIŞ mum (kapanmamış kullanılmaz), stale 2×aralık, cutoff
  look-ahead koruması, yetersiz geçmiş→RED
- `tsmom_direction` / `momentum_quality`: DONMUŞ sinyal ailesi (§4.3 —
  uydurma YOK; yalnız close); notr momentum → yön YOK → kapı RED
- `TfEvidenceProvider`: (symbol, direction, now, cycle, cutoff) → üç TF
  kanıtı; kısmi kanıt YOK; (symbol, cycle) yön-bağımsız tek-çekim önbellek
- `load_tf_params`: manifest KATI doğrulama; eksik/bozuk → TfParamsError
  (fail-closed; kodda varsayılan parametre İCAT EDİLMEZ)

Runner bağlantısı (`canary_runner.py`): `_build_tf_provider` —
`CANARY_TF_PARAMS_MANIFEST` env (varsayılan
`/var/lib/futures-canary/tf_params_manifest.json`); LiveCanary'a
`tf_evidence_provider=AÇIKÇA` geçilir; manifest yok →
`TF_PROVIDER_NOT_CONFIGURED` olayı + stderr (REQUIRED kapı zaten
fail-closed bloklar — sessiz çalışma YOK).

Sağlayıcı None dönerse (istisna ATMADAN seri reddi) `TF_GATE_PROVIDER_ERROR`
kalıcı olayı yazılır (iki çağrı noktası).

Kanıt: `tests/test_tf_provider_20261210.py` (38 test: manifest 7+2, seri
doğrulama 8, sinyal 6, sağlayıcı 8, entegrasyon 4, runner 3, PROPOSED
manifest 2). FakeExchange `kline_data_tf` ile (symbol, interval) bazlı
veri (eski davranış korunur).

## 3. Kalibrasyon (§4.3) — altyapı VERIFIED / sonuç EDGE_NOT_PROVEN

**Veri** (`canary_research/tf_consensus/collect_tf_klines_20261210.py`):
Binance fapi/v1/klines PUBLIC (API key YOK), 8 donmuş sembol × 15m/1h/4h,
2022-01-01..2026-12-10, **1.818.572 bar**, ağırlık tavanı 2000 + soğuma,
yeniden başlatılabilir. 15m serilerinde gap YOK (kanıtlandı). Veri repo
dışında (`tf-calibration-20261210/`, .gitignore).

**Yöntem** (`calibrate_tf_consensus_20261210.py`):
- Ön-kayıtlı grid: 15m ∈ {24,48,96,192,288,480,672,960};
  1h ∈ {12,24,48,72,168,336,504,720}; 4h=180 DONMUŞ
- Bölünme: train ≤2023 (seçim) → val 2024 (doğrulama) → OOS 2025+ (tek
  atış) — BLOK32 disipliniyle birebir
- Karar anı: her 15m mum kapanışı; her TF SON TAMAMLANMIŞ mumuyla (look-
  ahead YOK); pozisyon değişimi sonraki bar açılışı
- Maliyet: taker 0,05% + kayma 0,03% (yön başına) + funding 0,005%/4h
- İki varyant:
  - `symmetric` (konsensüs = pozisyon): araştırma bağlamı
  - `entry_filter` (ÜRETİM semantiği): hedef 4h yönü; GİRİŞ yalnız
    üçlü konsensüsteyken; ÇIKIŞ serbest (H1 reversal KORUNUR — §6)
- Seçim kuralı (ön-kayıtlı): entry_filter train net Sharpe max,
  ≥25 işlem; eşitlikte net getiri → küçük L15 → küçük L1h

**Sonuçlar** (eşit ağırlıklı 8 sembol portföyü):

| | train Sharpe | val | OOS | OOS yıllık net |
|---|---|---|---|---|
| taban (4h-only, donmuş H1) | 0,302 | 0,374 | 0,122 | +6,9% |
| SEÇİLEN (L15=288, L1h=336) | **0,465** | **0,708** | **0,318** | **+17,8%** |

- entry_filter: **49/64** çift train'de, **59/64** çift OOS'ta tabanı geçer
  (tek hücre şansı DEĞİL — komşuluk tutarlı)
- işlem sayısı: 1408 (taban 1440) — filtre işlem sayısını ARTIRMAZ
- OOS bootstrap %95 CI (yıllık): **[−60,0%, +98,3%]** → sıfırı içerir

**symmetric varyantı**: 64/64 çift NEGATİF (en iyi −0,247; 4.091–28.589
işlem — maliyet imhası). Bu, tasarımın doğrulanmasıdır: **üçlü konsensüs
zamanlama (exit) stratejisi olarak KULLANILAMAZ; yalnız ENTRY filtresi
olarak değer taşır** — uygulanan mimariyle birebir uyumlu.

**Etiket: EDGE_NOT_PROVEN.** Nokta tahminler üç dilimde de iyileşme
gösteriyor; istatistiksel kanıt yok (8 korele sembol, ~2 yıl OOS).
Proje disiplini gereği: manifest **PROPOSED**, aktivasyon OPERATÖR
onayına kilitli. `tf_params_manifest_proposed_20261210.json` (repo içinde,
testle şema-korunurlu).

## 4. Açık kapılar / operatör kararları

1. **Manifest aktivasyonu**: PROPOSED manifesti VPS'te
   `/var/lib/futures-canary/tf_params_manifest.json` yoluna koymak +
   yeniden başlatmak = OPERATÖR kararı (bu oturumda yapıLMADI).
2. **EDGE kanıtı**: daha uzun OOS veya blok-bootstrap ile bağımlılık-
   duyarlı CI — sonraki araştırma işi.
3. Runner, sağlayıcı kurulamadığında stderr + olay yazar; sağlık
   raporlaması (monitor) bu olayı gösterecek şekilde operatör tarafında
   izlenmeli.

## 5. Değişiklik listesi

- `canary_tf_gate.py` — v2 jeton (make/parse/verdict + CURRENT_CYCLE key)
- `canary_live.py` — mint/consume, guard tüketimi, mint-yeri, kalıntı
  temizliği, döngü yayını, sağlayıcı-None olayı
- `canary_tf_provider.py` — YENİ (üretim sağlayıcı)
- `canary_runner.py` — _build_tf_provider + AÇIK bağlama + olaylar
- `tests/blok28_1_fake.py` — kline_data_tf
- `tests/test_tf_gate_token_security_20261210.py` — YENİ 22 test
- `tests/test_tf_provider_20261210.py` — YENİ 38 test
- `tests/test_tf_gate_integration_20261210.py` — 2 test v2'ye güncellendi
- `canary_research/tf_consensus/` — toplayıcı + kalibrasyon + PROPOSED
  manifest
- Bu rapor

Commit'ler: b9875c1 (jeton v2 + sağlayıcı + toplayıcı), 931e01e (runner
bağlama + testler), + bu rapor. Push/merge/deploy YOK.
