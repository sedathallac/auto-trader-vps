# CANARY v2 — BAĞIMSIZ DENETİM BULGULARININ DÜZELTİLMESİ (2026-12-11)

Kaynak: bağımsız kabul denetimi (diff `8b2aa8e..8fad0a6`, görevler A-E).
Verdict: **ACCEPT_WITH_CONDITIONS** (P0 YOK). Bu belge koşulların
karşılanmasını ve aynı final-suit koşumunun açığa çıkardığı test
regresyonunun düzeltilmesini kaydeder. Amend YOK — düzeltmeler yeni
commit'tir.

## 1. P1 — live_phase_limits satır SİLİNMESİ sessiz fail-open (KAPANDI)

**Bulgu:** HMAC yalnız DEĞİŞTİRMEYİ yakalıyordu; `DELETE FROM
live_phase_limits` (veya DROP TABLE) → `live_phase_status()=None` → kapı
sessiz geçiyordu. Grant zinciri `require_live_phase=True` ile yalnız
limitler VARKEN grant verdiğinden, "grant AKTİF + limit tanımsız" yalnız
silme/kayıp/legacy-grant durumunda oluşabilir — bu durumda kapı artık RED.

**Düzeltme (üç katman):**
1. **Trigger:** `live_phase_limits_no_delete` (BEFORE DELETE → ABORT);
   `set_live_phase` artık DELETE+INSERT yerine **upsert** yazıyor
   (meşru yeniden yazım trigger'a takılmaz).
2. **NİHAİ kapı:** `canary_live._live_phase_block` — grant AKTİFken
   `lp is None` → `LP_LIMITS_MISSING` ile RED (DROP TABLE'ı da yakalar).
3. **Monitor:** `deploy/canary_monitor.py` yeni `auth:live-phase`
   denetimi — grant AKTİF + satır YOK: audit'te `LIVE_PHASE_SET` VARSA
   **CRIT** (tahrif alarmı), hiç yoksa **WARN** (canlı faz öncesi
   beklenen durum; deploy geçiş penceresinde yanlış safe_stop üretmez).
   `safe_stop` zaten yalnız yeni girişleri durdurur (EXIT/koruma bağımsız).

**Testler:** trigger DELETE ABORT; upsert tek satır; grant aktif +
tablo DROP → görünür katman blocker'ı + NİHAİ guard
`EntryNotAuthorized(LP_LIMITS_MISSING)` + risk_events olayı; monitor
4 senaryo (CRIT/WARN/denetimsiz×2).

## 2. P2 — require_live_phase kablosu uçtan uca test EDİLMEMİŞ (KAPANDI)

**Düzeltme:** `test_cli_grant_red_without_limits_e2e` —
`canary_control.main(["entry-auth","grant",…])` GERÇEK CLI yolu,
deterministik onay dizesi (`time.time` mock'lu), limitler YOKKEN RED +
state değişmez. Bayrak yanlışlıkla düşerse bu test KIRILIR.

## 3. P3'ler

| Bulgu | Durum |
|---|---|
| canary_scanner docstring'i RED'de "tutulan semboller işlenmeye devam eder" diyordu (gerçek: evren BOŞ) | **DÜZELTİLDİ** (docstring) |
| Ölü test iddiası (`assertNotEqual(status(), dict)`) | **DÜZELTİLDİ** (`assertIsNone`) |
| Artefakt integrity_tag anahtarsız plain SHA256 | ERTELENDİ — etkisi yalnız aday seçimi; `UNIVERSE_SYMBOL_NOT_TRADABLE` NİHAİ kapısı tahrif sembolü zaten reddeder; DB HMAC yaklaşımıyla parite sonraki bakım penceresi |
| release_manifest CLI önce-yaz-sonra-doğrula | ERTELENDİ — yön fail-closed (monitor CRIT + rc=2), testli |
| Scanner unit'i canary.env yüklüyor | ERTELENDİ — hijyen; kimlik kullanılmıyor (yalnız public GET) |
| Deploy adım 6'da monitor rc≠2 kenarı | ERTELENDİ — eski davranışla birebir parite (regresyon değil) |

## 4. Final suitin açığa çıkardığı REGRESYON (883d171, bu oturumda düzeltildi)

FİNAL tam suit (blxqvbjgh, ağaç `8fad0a6`): **19 failed / 2324 passed** —
koşum çıktısı `tail -3`'e pipe'landığından görev çıkış kodu 0 görünmüştü
(derleme hatası DEĞİL, örtme; ders kayda geçti).

**Kök neden:** Aşama 3'te `_universe()` arayüzü 2'lü → 3'lü demete
çıktı; 5 eski test dosyası özel `_universe` mock'u ESKİ imzayla
yazıyordu → `run_cycle` unpack hatası. Hedefli testler (42+37+85) bu
dosyaları kapsamıyordu; tam suit yakaladı.

**Düzeltme:** 6 mock noktası 3'lüye güncellendi
(test_stage6_brain_db_integrity, test_stage8_brain_funnel_visibility,
test_stage_a_premium_freshness, test_stage_b_corr_alignment,
test_scanner_observability ×1). İzole koşum: **123+9 = 132 passed**.

Not: 19 başarısızlığın 14'ü bu mock'lardandır; kalan ~5'in listesi
`tail -3` nedeniyle kayboldu — FİNAL koşum tam çıktıyla yeniden
yürütülür (bu commit'in ardından) ve 0 failed kanıtlanmadan push YOK.

## 5. Test fixture sözleşme güncellemesi (P1'in gereği)

`tests/blok28_1_fake.grant_entry_auth` artık grant ile birlikte CÖMERT
bir canlı faz da yazıyor (GERÇEK `set_live_phase` yolu: doğrulama+HMAC+
audit). Gerekçe: üretim sözleşmesi "grant yalnız limitler VARKEN" —
fixture limitsiz grant yazsaydı yeni P1 kuralı tüm giriş testlerini
bloklardı. Sınır senaryoları kendi `set_phase` değeriyle üzerine yazar
(upsert). Giriş-yoğun 6 dosya dumanı: **61 passed**.

## 6. Lint

flake8 ratchet (baseline `8b2aa8e`, kod-kümesi normalizasyonu):
değişen 12 dosyada **YENİ uyarı 0** (ilk koşumda 1 yeni E501 — trigger
satırı — tespit edilip mesaj kısaltılarak giderildi).
