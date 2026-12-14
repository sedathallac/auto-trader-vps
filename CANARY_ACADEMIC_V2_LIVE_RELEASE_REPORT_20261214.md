# CANARY ACADEMIC V2 — CANLI SÜRÜM RAPORU (2026-12-14)

**Talimat**: P0 ULTRA (operatör Cumali), BÖLÜM F + G + H
**Dal**: `feat/academic-v2-live-engine-20261213` @ **8bd6ba9** (push'suz;
taban cdd34d3 = canlı VPS HEAD)
**Tam paket**: **2448 passed / 0 failed** (2026-12-14 07:13–07:27 UTC,
exit 0; 13 dk 37 sn) · lint ratchet 667/268 baseline birebir (yeni borç yok)
· V2 hedefli paket 46/46

---

## KARAR ALANLARI

| Alan | Değer |
|------|-------|
| **LEGACY_ENTRY_DISABLED** | **PARTIAL** (kod+monitor+test düzeyinde TAM; üretimde V2 arm'ı kapalı olduğu için henüz yürürlükte değil) |
| **ACADEMIC_V2_ENTRY_SOURCE** | **PARTIAL** (motor+tarihçe zinciri doğrulandı; üretimde aktif değil — 0 SUPPORTED → weights üretilemiyor) |
| **VPS_RELEASE** | **PARTIAL** (dal push'suz; VPS cdd34d3'te duruyor; deploy = operatör kararı) |
| **LIVE_AUTHORIZATION** | **NO** |

---

## 1. F1 — TEK KARAR KAYNAĞI: V2 ÜRETİM MOTORU (commit 8bd6ba9)

### 1.1 Bileşenler

| Bileşen | Dosya | İçerik |
|---------|-------|--------|
| Donmuş faktör motoru | `canary_v2_engine.py` | araştırma features.py'inin birebir kopyası (ff57667; 28/28 faktör) — **golden değer regresyonu rel_tol=1e-12, değerler testte gömülü** |
| Weights artefakt sözleşmesi | `canary_v2_adapter.py` | schema_version=1, `self_sha256` (kanonik JSON), `candidate_min_dir_z` ARTEFAKATTA taşınır (kodda uydurulmaz), z_ref = TRAINVAL donmuş ham değer ort/sd; `load_weights` 14 ret durumuyla fail-closed |
| Kompozit | adapter | eşit ağırlık işaret-düzeltmeli z (`composite_rule` kayıtlı); eksik faktör → None (sembol skorlanmaz); sıfır işaret → None |
| Aday üretimi | `canary_brain_runner.py` | `entry_source="v2"` yolu: TAM OHLCV çekimi, `_v2_records` (aday / sizing-RED / UNAVAILABLE üç yol), `V2_SOURCE_UNAVAILABLE` olayı + funnel v2 bilgisi |
| Kaynak guard | `canary_live.py` | v2 arm'ında `source != "v2"` veya `v2_model_version` uyşmazlığı → yarışa-güvenli `_brain_retryable_block` + `V2_SOURCE_MISMATCH` olayı (live_orders.jsonl + risk olayı); legacy'ye geri düşüş YASAK |
| Sıralama | brain runner | `_global_ranking_key_v2` AYRI staticmethod (legacy anahtar DONDU — replay testi onun statik kullanımını asserts eder): (missing, −v2_composite_z, symbol, direction) |
| Monitor çift gözlem | `deploy/canary_monitor.py` | `entry:v2_source` (arm sonrası v2-dışı giriş → CRIT) + `entry:v2_unavailable` (V2_SOURCE_UNAVAILABLE → CRIT); arm kaynağı RUNNER_START entry_source |
| Araştırma köprüsü | `canary_research/academic_v2/export_v2_weights.py` | YALNIZ SUPPORTED yazar; 0 SUPPORTED → **exit 1** (gerçek veride doğrulandı); `--candidate-min-dir-z` zorunlu CLI girdisi (operatör/karar kaydı); provenance (prereg/db sha256, sınıflandırma zamanı, z_ref tanımı) |

### 1.2 Fail-closed zinciri (V2 arm'ında)

weights yok/bozuksa/stale/gelekte → döngü **NO_TRADE** (aday yok, sessiz
değil: V2_SOURCE_UNAVAILABLE + funnel reason) → monitor CRIT. Faktör verisi
eksik → sembol skorlanmaz. İşaret uyşmazlığı → export reddeder. Hiçbir
noktada legacy aday üretilmez.

### 1.3 entry_source sözleşmesi

`CANARY_ENTRY_SOURCE` env → `canary_runner` (ENTRY_SOURCE_CONFIGURED kaydı +
RUNNER_START'a yazar) VE `canary_brain_runner` AYNI değeri okur — iki taraf
farklı arm edemez. Bilinmeyen değer → her iki tarafta derleme anında
ValueError/FATAL (fail-fast).

## 2. F2 — LEGACY'NİN KALDIRILMASI

- V2 arm'ında legacy quality aday-üretimi KAPALI (kod yolu ayrık;
  `_v2_records` ↔ legacy döngü else-dallarında)
- Legacy bypass: v2 kaynağı dışı kayıt → guard bloklar (T4 test), 3-TF
  fallback → 5TF kapısı bloklar (S9), bilinmeyen entry_source → ValueError
- `entry_source=academic_v2` kod + monitor + RUNNER_START kayıt + test
  düzeyinde doğrulanır (T4/T7 + monitor kontrolleri)
- **EXIT/STOP/protection legacy uyumluluğu KORUNDU** (T6: v2 ile açılan
  pozisyon, sonraki döngüde legacy kayıt gelse bile guard yalnız YENİ
  girişi bloklar; pozisyon PROTECTED kalır, H1 exit döngüsü çalışır)

## 3. F3 — READINESS MADDELERİ

| Madde | Durum |
|-------|-------|
| V2 adapter | ✅ `canary_v2_adapter.py` |
| Factor manifest | ✅ weights artefaktı (sha-pinned, sürümlü, kendini-doğrulayan) |
| 5TF consensus gate | ✅ BÖLÜM B (03657ce) — değişmedi |
| Merkezi son ENTRY kontrolü | ✅ mevcut atomik intent/reservation kilidi içinde (değişmedi) |
| Legacy ENTRY bypass önleyicisi | ✅ kaynak guard + env doğrulama + monitor |
| V2 fail-closed | ✅ 14 ret durumu + NO_TRADE + UNAVAILABLE olayı |
| Audit kayıtları | ✅ LIVE_ENTRY_ATTEMPT/BRAIN_DECISION entry_source, record_source, v2_model_version, v2_composite_z |
| Hedefli testler | ✅ 46 test T1-T8 |
| CI | ✅ mevcut GitHub Actions işleri test+ratchet çalıştırır (2448/0 bu dalda) |

**Canlı V2 işlem yetkisi: VERİLMEDİ** — araştırma kabul kapıları RED
(SUPPORTED 0/28, PLACEBO_V2 FAIL; bkz. nihai araştırma kabul raporu).

## 4. BÖLÜM G — CANLI GEÇİŞ KAPILARI

### G1 — Mevcut pozisyonlar (2026-12-14 04:45 UTC salt-okunur okuma)

| Pozisyon | Durum |
|----------|-------|
| pos7 ETHFIUSDT SHORT −64,4 @0,3557 | **OPEN, PROTECTED** (C281P7) |
| pos8 ONDOUSDT SHORT −72,8 @0,2135 | **OPEN, PROTECTED** (C281P8) |

- Doğal kapanış bekleniyor; stop silinmedi/değiştirilmedi; EXIT/REDUCE
  döngüleri durdurulmadı; **V2 cutover YAPILMADI**
- VPS HEAD = cdd34d3 (dal henüz push edilmedi); servis aktif (PID 56437,
  2026-12-13 06:32:21 +03'ten beri)
- **ENTRY pause AKTİF** (`entry_paused=1`, 2026-12-14 01:10:17 UTC, resmî
  `canary_control.py` ile; audit kayıtlı) — 5TF üretime alınıncaya kadar
  kalır; HALT = CANARY_ACTIVE

### G2 — Canlı faz sınırları (DEĞİŞTİRİLMEDİ)

Bitiş 2027-03-11T00:00:00Z · maks 40 yeni işlem (kullanım 2/40) · maks 150
USDT net zarar · maks 2 eşzamanlı pozisyon (2/2 dolu) · döngü başına
tek-yeni-giriş · mevcut stop/likidasyon/account-risk kontrolleri. Yeni canlı
faz veya risk yetkisi ÜRETİLMEDİ.

### G3 — Atomik deployment merdiveni (HENÜZ BAŞLAMADI — operatör kararı)

1. GitHub main SHA doğrula → 2. PR + 3 CI job yeşil → 3. release+DB yedeği
→ 4. ENTRY pause etkin tut → 5. scanner+brain aynı release → 6. V3 tam
evren artefakt şeması uyumu → 7. V2 adapter + beşli gate birlikte →
8. resmî `deploy_canary_release.py` → 9. manifest ↔ RUNNER_START SHA eşleşmesi
→ 10. PID ↔ grant eşleşmesi → 11. renew timer aktif → 12. monitor HEALTHY
→ 13. 5TF gate zorunlu+bypass'sız → 14. V2 tek yeni-ENTRY kaynağı.
Tüm kapılar geçilmeden ENTRY resume EDİLMEZ. **Hiçbir aşamada gerçek/test
emir gönderilmedi.**

## 5. BÖLÜM H — HEDEFLİ KABUL TESTLERİ

`tests/test_canary_v2_adapter.py` (46 test) + 5TF paketi (16) + tam paket:

| Senaryo | Sonuç |
|---------|-------|
| 5TF LONG/SHORT oybirliği | ✅ S1/S2 |
| 4/5 uyuşmazlıkta BLOCK | ✅ S3/S4 |
| Eksik/stale/warmup'ta BLOCK | ✅ S5-S7 |
| Açık günlük mum kullanılmaması | ✅ S8 |
| Final pre-order gate bypass edilememesi | ✅ S10/S11 (merkezi kontrol intent kilidinde) |
| Legacy ENTRY reddi | ✅ T4 (kaynak guard; v2 arm'ında legacy kayıt bloklanır) |
| EXIT/STOP bağımsızlığı | ✅ T6 + S12 |
| SUPPORTED olmayan faktörün canlıya girememesi | ✅ T1/T8 (weights yalnız SUPPORTED içerir; export 0 SUPPORTED'ta exit 1 — gerçek veride doğrulandı) |
| V2 manifest ve SHA doğrulaması | ✅ T1 (14 ret durumu: sha, şema, sürüm, el-değiştirme, gelecek zaman…) |
| Scanner/brain şema uyumu | ✅ T7 + mevcut BA_* testleri (aynı V2_MODEL_VERSION iki tarafta) |
| Mevcut pozisyon ve stop koruması | ✅ T6 + VPS canlı okuma (pos7/pos8 PROTECTED) |

## 6. Kalan kapılar (operatör kararları)

1. **Push/PR/merge** (dal @8bd6ba9 push'suz)
2. **Araştırma kabul**: PLACEBO_V2 FAIL + SUPPORTED 0/28 → weights
   artefaktı ÜRETİLEMEZ → V2 arm'ı mümkün değil (fail-closed tasarımın
   çalışması budur)
3. **Yeni prereg** (fm_spanning_v2 confirmatory + placebo_v3 tasarımı)
   istenirse ayrı talimat
4. Pozisyon doğal sıfır + emir 0 doğrulaması olmadan V2 canlı ENTRY devreye
   ALINMAYACAK
5. Deploy sonrası: 5TF manifest aktivasyonu + monitor HEALTHY + operatör
   ENTRY resume kararı

## 7. Kanıt konumları

- Kod: 12 dosya (canary_v2_engine/adapter, canary_brain,
  canary_brain_adapter, canary_brain_runner, canary_live, canary_runner,
  deploy/canary_monitor, export_v2_weights, 3 test dosyası) — commit
  **8bd6ba9** (2026-12-14 07:29:52 +0300)
- Test çıktısı: 2448 passed / 0 failed (tam paket, exit 0); ratchet
  667/268 PASS
- Runtime duman testi: `_v2_records` üç yol (aday SHORT dir_z=+19,80 ·
  sizing-RED · UNAVAILABLE olayı) — /tmp/smoke_v2_records.py (geçici)
- Canlı okuma: 2026-12-14 04:41–04:45 UTC (VPS HEAD, pause, HALT, pos7/pos8)

---

## SON OPERATÖR KURALI

Beş zaman diliminden herhangi biri LONG/SHORT yönünü onaylamıyorsa hiçbir
yeni işlem açılmaz — legacy ve V2, LONG ve SHORT için istisnasız. Beşli
onay üretime alınıncaya kadar yeni ENTRY pause kalır; mevcut pozisyonların
EXIT ve STOP koruması çalışır. Araştırma kabul kapıları geçmeden V2 başarılı
ilan EDİLMEZ; placebo FAIL gizlenmez; SUPPORTED olmayan faktör canlıya
ALINMAZ; veri/istatistik eksiği tahminle DOLDURULMAZ.

**Hedef durumu: ACADEMIC_V2_LIVE + FIVE_TF_UNANIMOUS = TRUE — henüz
ulaşılmadı; motor hazır, kapı araştırma kabulünde.**
