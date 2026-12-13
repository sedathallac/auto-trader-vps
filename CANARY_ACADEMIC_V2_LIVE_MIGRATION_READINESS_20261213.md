# CANARY ACADEMIC V2 LIVE MIGRATION READINESS — 2026-12-13

**Talimat**: Operatör (Cumali) — Akademik V2 canlı geçiş hızlandırma P0 (paralel hazırlık).
**Hazırlık dalı**: `feat/academic-v2-live-engine-20261213` @ `cdd34d3` (= canlı HEAD = GitHub main; ayrı
git worktree — araştırma dizini ve araştırma DB'sinden tamamen bağımsız).
**Kapsam**: Yalnız TASARIM ve PLAN. Bu dalda henüz üretim kodu YOK; araştırma sınıflandırması
bitmeden adapter implementasyonu yazılmadı (aşağıda §13'teki eksik kararlar).
**Nihai hedef**: `ACADEMIC_V2_LIVE` — yeni gerçek-para ENTRY kararlarının TEK karar kaynağı
Akademik V2 faktör motoru.

---

## 0. Özet

| Bileşen | Durum |
|---|---|
| Mevcut ENTRY mimarisi | Tam haritalandı (§1 — 4 katman, dosya:satır kanıtlı) |
| Entegrasyon noktası | Belirlendi (§2 — aday üretimi/sıralaması; yürütme zinciri DOKUNULMAZ) |
| V2 üretim şeması aktarımı | Tasarlandı (§3 — sürümlü weights artefaktı, sha-pin) |
| V2 adapter tasarımı | Tam arayüz sözleşmesi (§4 — küçük/bağımsız/sürümlü) |
| Tam evren L/S global sıralama | Tasarlandı (§5 — 520 sembol, execution kapıları ayrık) |
| TF oybirimi + risk kapıları entegrasyonu | Değişiklik YOK (§6) |
| Fail-closed davranış | 7 kural (§7) |
| Legacy yeniden-kaynak guard'ı | 3 katman (§8) |
| Legacy EXIT/STOP bağımsızlığı | Doğrulandı + güncel pozisyon durumu (§9) |
| Hedefli test planı | 8 test (§11 — geniş paket YOK) |
| Deploy / geri dönüş | Merdiven planı (§12) |
| Araştırmadan beklenen kararlar | 6 madde (§13 — biri BUGÜN BULUNDU: FM spanning) |

Canlı pozisyonlar (salt-okunur, 2026-12-13 ~19:40Z): **pos 7 ETHFIUSDT SHORT −64,4 @ 0,3557**
(PROTECTED, C281P7) + **pos 8 ONDOUSDT SHORT −72,8 @ 0,2135** (PROTECTED, C281P8); servisler
active; VPS HEAD cdd34d3. Aktivasyon bu pozisyonların DOĞAL sıfırlanmasını bekler (§9).

---

## 1. Mevcut ENTRY karar zinciri — tam başlangıç ve bitiş noktaları

**Başlangıç**: `futures-canary-scanner.timer` tick'i (15 dk). **Bitiş**: fill sonrası exchange SL
korumasının borsada `PROTECTED` olarak doğrulanması (`PROTECTION_VERIFIED` risk olayı).

| # | Katman | Dosya:satır | İş |
|---|---|---|---|
| 1 | Scanner | `canary_scanner.py` `run_scan()` :540 → `scan_universe` :126 → `rank_rows` :267 → `build_artifact` :348 / `validate_artifact` :367 / `write_artifact_atomic` :458 | FAPI exchangeInfo/ticker/book/premium okur; her sembole `analysis` (veri bütünlüğü) + `execution_eligible` (likidite/spread/funding/filtre) bayrakları; kalite sıralaması; atomik artefakt `/var/lib/futures-canary/scanner_ranking.json` (schema 3; 520 analysis universe) |
| 2 | Brain (`futures-brain.service`) | `canary_brain_runner.py` `run_cycle()` :524; `_universe()` :361 (artefakt yükler — geçersiz → `scanner_red` → fail-closed aday YOK) | Kapalı 4h kline + market snapshot + hesap + açık pozisyon + bütçe defteri; **`canary_quality.QualityModel`** feed/compute → quality dict (quality_score/threshold/pass…); aday yönlerde maliyet+boyutlama; `canary_brain.py evaluate()` :590 (quality TÜKETİR) → kayıt; `CANDIDATE` kayıtları `BRAIN_DB`'ye (`brain_cycles` + `prediction_records`; `decision_id = BR{cycle}:{sym}:{dir}`) |
| 3 | Live runner (`futures-canary.service`) | `canary_runner.py` :263 `BrainDecisionSource` kurulumu; `canary_live.py` `_brain_tick` :6299 | `fresh_candidates()` (`canary_brain_adapter.py` :221 — BRAIN_DB salt-okunur, max_age 5h, MODEL_VERSION doğrulaması; bayat/model uyuşmaz → fail-closed aday YOK); `_brain_candidate_order_key` :6289 (expected_net_return_pct desc → signal_score desc → decision_id) ile GLOBAL sıralama; her aday `try_entry`'ye |
| 4 | ENTRY yürütme zinciri | `canary_live.py` `try_entry()` :2716 (§5 adım 1-9) | brainsig dedup (idempotency) → **4 durum kapısı** (ENTRY pause / grant yetkisi / yön kilidi / HALT — kısa devresiz tam vektör) + strateji blocker'ları → **üçlü TF kapısı** (15m+1h+4h oybirimi; `decision_cycle_id`/`decision_cutoff` kesiti; `canary_tf_gate.py`) → boyutlama (borsa filtreleri + sizing modu) → **CROSS risk kapısı** (`rm.check_order` + `AccountRiskGate`) → **faz limitleri** (40 işlem / 150 USDT / 2027-03-11; `live_phase_limits`) → emir POST → fill doğrulama → **exchange SL koruması** (reduceOnly + closePosition, `protection_client_id`) → komisyon mutabakatı |

**Legacy stratejinin karara katkısı (V2'nin replacing edeceği KISIM)**: QualityModel skoru
(`quality_pass` eşiği) + `evaluate()` içindeki sinyal mantığı → CANDIDATE üretimi; ve
`signal_score`/`expected_net_return_pct` → aday sıralama ölçütleri. **Bunlar aday SEÇİMİDİR;
yürütme/koruma kapıları DEĞİLDİR ve dokunulmaz.**

---

## 2. Entegrasyon noktası — eski stratejinin yeni ENTRY kararından çıkarılması

- **Değişen**: aday ÜRETİMİ (quality → CANDIDATE hattı, katman 2) ve aday SIRALAMA ölçütü
  (katman 3'ün order key'i). Yerine V2 kompozit skoru geçer.
- **Değişmeyen**: `try_entry` ve sonrasının TAMAMI (katman 4): TF kapısı, durum kapıları, risk
  kapıları, faz limitleri, koruma, exit.
- **Mekanizma (kanıtlanmış precedent)**: `signal_source` anahtarı — `canary_live.py:689-694`
  BRAIN_PRIMARY modu `brain_source` olmadan başlamayı REDDER; `:1777-1780` eski H1 motoru
  BRAIN_PRIMARY'de emir ÜRETEMEZ (savunma derinliği). Aynı kalıp `entry_source=v2` için
  uygulanır: v2 arm iken quality kaynaklı CANDIDATE üretimi kod yoluyla KESİLİR (§8).

---

## 3. Akademik V2 sonuçlarının üretim veri şemasına aktarımı

**Araştırma tarafı (donmuş)**: `ic_results.db` → `factor_classification` tablosu
(classify_factors.py, prereg §10 mekanik) → SUPPORTED listesi; kompozit kuralı prereg §7.2
(SHADOW kompoziti: TRAINVAL RW q<0,10 faktörlerin **işaret-düzeltmeli z-skorlarının eşit
ağırlıklı ortalaması** — keyfi ağırlık YOK).

**Köprü — `canary_v2_weights.json` (sürümlü üretim artefaktı)**:
```json
{
  "schema_version": 1,
  "v2_model_version": "canary-v2-<tarih>",
  "provenance": {"prereg_sha256": "...", "classification_run_utc": "...",
                  "ic_results_summary_sha256": "...", "factors_supported_n": N},
  "factors": [{"col": "A2", "expected_sign": 1, "z_ref": {"mean": ..., "sd": ...}}],
  "composite_rule": "equal_weight_sign_corrected_z",
  "min_bars": 181,
  "self_sha256": "..."
}
```
- `z_ref`: TRAIN dönemi donmuş normalizasyon referansları (canary_quality'ün
  `canary_quality_refs.json` deseninin aynısı — üretime özgü, araştırma DB'sine bağımlılık YOK).
- Araştırma tarafında `export_v2_weights.py` üretir (yalnız SUPPORTED; sha-pin; elle düzenleme
  YOK). Üretim tarafı adapter yalnız bu artefaktı okur — **araştırma modülleri ve araştırma
  DB'leri canlı süreçlere import/erişilmez** (talimat kuralı).

---

## 4. V2 üretim adapter tasarımı (küçük, bağımsız, sürümlü)

**`canary_v2_engine.py`** — faktör hesabı:
- Donmuş prereg formülleri (A1-F4), kapalı 4h bar serisinden; PIT sözleşmesi: faktör değeri
  sinyal barı KAPANIŞINDA (ts+BAR_MS−1) bilinir; `<181` bar → faktör YOK (araştırma tasarımıyla
  birebir). Saf stdlib; `canary_research` importu YOK.

**`canary_v2_adapter.py`** — arayüz sözleşmesi:
```python
V2_MODEL_VERSION = "canary-v2-20261213"   # brain MODEL_VERSION deseninin aynısı

class V2SourceState:   # READY | UNAVAILABLE(reason)

def load_weights(path, *, now_ms) -> tuple[Weights|None, V2SourceState]
    # doğrulama: şema sürümü, self_sha256, v2_model_version eşleşmesi,
    # factors >= 1 (SUPPORTED), z_ref tam, artefakt yaşı <= MAX_STALE

def score_universe(weights, closes_by_symbol) -> V2Scores
    # her sembol: {dir_long_z, dir_short_z, factor_z: {...}, n_bars}
    # kompozit = sign-corrected z eşit ağırlık ortalaması (weights artefaktından)
```
**Brain runner entegrasyonu** (`canary_brain_runner.run_cycle`, tek if yolu):
`CANARY_ENTRY_SOURCE=v2` (operatör env'i, systemd) ikin quality aday-üretim yolu KAPALI;
adaylar V2 skorundan üretilir; kayıtlara `source="v2"`, `v2_model_version`,
`v2_composite_z`, faktör z'leri yazılır (denetim izi — `prediction_records` şemasına ek alanlar).

---

## 5. Tam evren LONG/SHORT global sıralaması

- V2 skoru scanner `analysis_universe`'in TAMAMINA (520 sembol), LONG ve SHORT AYRI hesaplanır.
- `execution_eligible` scanner artefaktından gelir — V2 bunu EZMEZ (skor üretir; yürütme
  engelli sembol skoru kayda girer, aday olamaz — P0-B funnel sözleşmesi aynen korunur).
- Global sıralama = `v2_composite_z` (araştırma-doğrulaması tek ölçüt). `_brain_candidate_order_key`'in
  V2 varyantı: eksik metrik → demote + kayıt (mevcut deterministik desen :6289 aynen).

---

## 6. Üçlü TF oybirimi ve mevcut execution/risk kapılarıyla entegrasyon

**HİÇBİR kapı değişmez.** V2 yalnız aday SEÇER; yürütmez. V2 kaynaklı her aday aynı `try_entry`
zincirinden geçer: 15m+1h+4h oybirimi (`decision_cycle_id`/`decision_cutoff` kesit sözleşmesi
aynen), ENTRY pause/grant/yön kilidi/HALT durum kapıları, funding/komisyon/spread/slippage
maliyet kapıları (scanner execution_eligible + roundtrip maliyet), `AccountRiskGate` +
`canary_risk` CROSS risk kapısı, faz limitleri (40/150 USDT/2027-03-11), maks 2 pozisyon,
exchange SL koruması.

---

## 7. Fail-closed davranış (V2 veri sağlayıcısı çalışmazsa)

1. Weights artefaktı yok/bozuk/sha uyuşmaz/sürüm uyuşmaz/SUPPORTED=0/stale → `UNAVAILABLE`
   → döngü kararı `NO_TRADE` + `V2_SOURCE_UNAVAILABLE` olayı (aday YOK; sessiz çalışma YOK).
2. Sembol bazında yetersiz bar/veri → o sembol skorlanmaz, reason kayda girer (globale eklenmez).
3. **Legacy'ye geri düşüş YOK** — fallback kalitesiz skora = yasak (§8 guard'ı bunu denetler).
4. Motor istisnası → yakalanır → `UNAVAILABLE` + olay (exception sertleştirme dersi: hiçbir
   istisna sessiz geçmez; 2026-12-10 tam denetim P0'sı).
5. V2 adayı `v2_model_version` uyuşmazlığıyla gelirse `_brain_tick` reddeder (§8).
6. Brain→live tazelik sözleşmesi aynen: `BRAIN_DECISION_MAX_AGE_MS` (5h) — bayat döngü aday VERMEZ.
7. Monitor, `V2_SOURCE_UNAVAILABLE` tekrarını CRIT olarak gösterir (§8).

---

## 8. Legacy ENTRY motorunun yanlışlıkla yeniden karar kaynağı olmasını önleme (guard)

1. **Kod seviyesi**: `_brain_tick` — `entry_source=v2` arm iken `source != "v2"` VEYA
   `v2_model_version` beklentiyle uyuşmayan aday → RET (RETRYABLE_BLOCK) +
   `V2_SOURCE_MISMATCH` olayı. (Precedent: `signal_source` zorlaması `canary_live.py:689-694`.)
2. **Monitor**: `deploy/canary_monitor.py run_checks` :230 desenine yeni kontrol
   `entry:v2_source` — arm iken son LIVE_ENTRY_ATTEMPT'lerin kaynağı v2 DEĞİLSE **CRIT**.
3. **Kabul testi** (§11 T4): v2 arm + legacy kaynaklı aday → emir GÖNDERİLMEZ, olay yazılır.
4. QualityModel kod tabanında kalabilir (gözlemlenebilirlik/karşılaştırma) ama aday üretim
   yolundan KOPARILIR — arm iken `if` yolu kapalıdır.

---

## 9. Eski pozisyonların legacy EXIT/STOP bağımsızlığı

- EXIT/REDUCE/STOP yolları giriş kaynağından TAMAMEN bağımsız ve DOKUNULMAZ: protection
  döngüsü (`protection_client_id`, exchange SL reduceOnly+closePosition), `BRAIN_H1_EXIT_TICK`
  (5 dk), close coordinator, RiskManager TIK'leri, HALT fallback.
- **Güncel durum (salt-okunur, ~19:40Z)**: pos 7 ETHFIUSDT SHORT −64,4 @ 0,3557 PROTECTED
  (C281P7) · pos 8 ONDOUSDT SHORT −72,8 @ 0,2135 PROTECTED (C281P8) · cap 2/2 · servisler
  active · HEAD cdd34d3.
- **Aktivasyon koşulu**: her iki pozisyonun DOĞAL kapanışı (stop/exit yoluyla); hiçbir pozisyon
  zorla kapatılmaz, hiçbir stop silinmez/değiştirilmez. Hazırlık/testler bu bekleme sırasında
  tamamlanır (talimat §5).

---

## 10. Değiştirilecek / dokunulmayacak dosyalar

| Tür | Dosya | Değişiklik |
|---|---|---|
| YENİ | `canary_v2_engine.py` | faktör hesabı (donmuş formüller, PIT) |
| YENİ | `canary_v2_adapter.py` | weights yükleme/doğrulama + skorlama + durum |
| YENİ | `tests/test_canary_v2_adapter.py` (+ kaynak guard testi) | §11 testleri |
| YENİ (deploy artefaktı) | `deploy/canary_v2_weights.json` | araştırma çıktısından üretilir (§3) |
| YENİ (araştırma tarafı) | `canary_research/academic_v2/export_v2_weights.py` | SUPPORTED → artefakt (sha-pin) |
| DEĞİŞEN | `canary_brain_runner.py` | `run_cycle`'e `CANARY_ENTRY_SOURCE=v2` yolu; kayıt şemasına v2 alanları |
| DEĞİŞEN | `canary_live.py` | `_brain_tick` kaynak guard'ı + V2 order key varyantı |
| DEĞİŞEN | `deploy/canary_monitor.py` | `entry:v2_source` kontrolü |
| DEĞİŞEN (muhtemel) | `canary_brain_adapter.py` | `BrainDecision`'a `source`/`v2_model_version` alanları |
| **DOKUNULMAZ** | `canary_risk.py`, `canary_account_risk_gate.py`, `try_entry` gövdesi, `canary_tf_gate.py`, `canary_tf_provider.py`, `canary_stop_risk.py`, faz limitleri (`live_phase_limits`), exit/close zinciri, `canary_quality.py` (yalnız okunur gözlemlenebilirlik) | — |

---

## 11. Hedefli test planı (yalnız kritik kabul davranışları — geniş/tekrarlı paket YOK)

| # | Test | Davranış |
|---|---|---|
| T1 | weights fail-closed | artefakt yok / sha bozuk / sürüm uyuşmaz / factors=0 / stale → `UNAVAILABLE`, skor YOK |
| T2 | kompozit doğruluğu | sign-corrected eşit ağırlık z; bilinen girdiyle eldeki beklenen değer |
| T3 | PIT/bar sözleşmesi | son bar kapanmadan faktör hesaplanmaz; <181 bar → faktör YOK |
| T4 | kaynak guard (§8) | v2 arm + `source!="v2"` aday → RET + `V2_SOURCE_MISMATCH`; emir GÖNDERİLMEZ |
| T5 | order key determinizmi | `v2_composite_z` sıralaması; eksik metrik demote (mevcut desen) |
| T6 | exit bağımsızlığı | v2 modunda açık pozisyon exit tick + protection döngüsü çalışır |
| T7 | tazelik/model sözleşmesi | bayat döngü / model uyuşmazlığı → aday YOK (mevcut adapter testlerinin v2 varyantı) |
| T8 | export bütünlüğü | export_v2_weights yalnız SUPPORTED yazar; sha-pin doğrulanır |

---

## 12. Deploy ve geri dönüş planı

**İleri sıra** (araştırma sınıflandırması ≥1 SUPPORTED ise):
1. Bu dalda adapter implementasyonu + §11 testleri → PR → 3 CI job (test / e14-guard / lint)
   → merge (operatör onayı).
2. **Pozisyonların doğal sıfırlanmasını bekle** (§9 koşulu).
3. Bundle deploy (`deploy_canary_release.py` — önceki release yöntemi) + iki servis restart +
   yeni PID grant + monitor HEALTHY doğrulaması.
4. ENTRY resume → `CANARY_ENTRY_SOURCE=v2` arm (systemd env) → `V2_SOURCE_ATTACHED` olayı +
   monitor `entry:v2_source` OK → ilk V2 kaynaklı aday gözlemi.
5. Nihai kabul: `CANARY_ACADEMIC_V2_LIVE_RELEASE_REPORT.md` (8 kriter).

**Geri dönüş merdiveni** (her adım operatör kararı; pozisyon açıkken restart/deploy YOK kuralı
rollback için de geçerli):
1. ENTRY pause (yeni emir YOK; exit/koruma DEVAM EDER) — en güvenli anında geri alma.
2. `CANARY_ENTRY_SOURCE` arm'ini geri al (kod aynı kalır; legacy aday üretimi geri gelir).
3. Kod rollback (önceki onaylı commit + yeniden deploy) — yalnız doğal sıfır anında.

---

## 13. Araştırmadan beklenen tek eksik kararlar

1. **SUPPORTED listesi** (`classify_factors.py` çıktısı). Boşsa V2 canlıya ALINMAZ; bulgu
   açıkça raporlanır; STRATEGY_NO_GO korunur ("hiçbir faktör SUPPORTED değilse akademik V2'yi
   başarılı ilan etme").
2. **Kompozit ağırlık teyidi**: prereg §7.2 eşit ağırlık işaret-düzeltmeli z (yalnız TRAINVAL
   RW q<0,10 faktörleri) — araştırma çıktısından otomatik; keyfi ağırlık üretilemez.
3. **SHADOW vs BASELINE replay + DSR** (n_trials=114 — donmuş; azaltılmaz).
4. **YENİ BULGU (2026-12-13, IC doğrulaması)**: `fm_spanning` tablosu BOŞ — CMKT kontrolü kesit
   içinde sabit (piyasa-geneli faktör; z≡0) → kontrol Gram matrisi tekil → FM spanning hiç
   hesaplanamadı; CMKT replikasyonu INSUFFICIENT; RW ailesi 96→93. Prereg §10.3 (C3) bu
   durumda HİÇBİR faktör için değerlendirilemez → **operatör kararı**: (a) fail-closed: tüm
   faktörler C3 eksikliğiyle NOT_PROVEN, veya (b) ön kayıt değişikliği (CMKT kontrol setinden
   çıkar + yeniden FM). **Ben hiçbirini UYGULAMADIM** — donmuş pipeline'a sonuç görüldükten
   sonra müdahale yasak.
5. **Placebo kapısı** sonucu (koşuyor — Ö5 ön koşul; tek kritik FAIL → replay çalıştırılmaz).
6. **Aktivasyon zamanlaması**: pozisyon doğal sıfır + operatör yazılı onayı.

---

## 14. Değiştirilemeyen canlı risk sınırları (teyit)

40 işlem faz limiti · 150 USDT kümülatif net kayıp tavanı · 2027-03-11 faz bitişi · maks 2
pozisyon · mevcut stop ve tasfiye korumaları · 15m+1h+4h oybirliği · mevcut funding/komisyon/
spread/slippage kapıları. Yeni faz veya genişletilmiş risk yetkisi OLUŞTURULMAZ.

---

*2026-12-13 ~20:00 UTC · Claude Code · hazırlık dalı
`feat/academic-v2-live-engine-20261213` @ cdd34d3 — araştırma süreci ve canlı sistem bu
hazırlık sırasında hiçbir şekilde etkilenmedi (ic_analysis.py kesilmedi; placebo bağımsız
koşuyor; tüm canlı okumalar salt-okunur).*
