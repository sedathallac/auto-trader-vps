# CANARY — R3 P0 ONARIM TESLİM RAPORU
## RİSK KORUMASI SAĞLIKSIZKEN ENTRY FAIL-CLOSED

- **Dal:** `fix/r3-protection-fail-closed-20261208` (88391d1 üzerinden; commit
  bu raporun sonunda)
- **Tarih:** 2026-12-09
- **Düzeltilen bulgu:** 2026-12-08 bağımsız kabul denetimi R3 = OPEN/P0
  (`CANARY_P0P1_ACCEPTANCE_AUDIT_20261208.md`; denetim S6a-c/S6b/S3a/S4d)
- **Dokunulmayanlar:** main@153afb6, 88391d1 ve önceki commitler, VPS, üretim,
  canlı DB, canlı konfigürasyon, push/merge/deploy/restart, gerçek emir,
  gerçek Binance API. ENTRY_PAUSE, global authorization, yön kilitleri, risk
  miktarları, kaldıraç, `enforce_fail_halt_enabled` VARSAYANI değişmedi.

---

## 1. Bulgu ve kök neden

**Bulgu ID:** R3-P0 (denetim kodu R3; senaryolar S6a-c, S6b, S3a, S4d)

**Dosya/fonksiyon:** `canary_live.py` — `_entry_submission_guard`
(L2041), `_final_entry_gate` (L2518), `_entry_blockers` (L1711),
`risk_tick` enforce bloğu (L~4689).

**Önceki kusurlu davranış:** giriş kapıları yalnız
ENTRY_AUTH/ENTRY_PAUSE/yön/HALT-slot-feed kontrolleri yapıyordu; koruma
döngüsünün (risk_tick → rm.enforce) sağlığını HİÇ kontrol etmiyordu.
`enforce_fail_halt_enabled=0` iken (varsayılan) N ardışık koruma hatası
sırasında guard GEÇİYOR, `_final_entry_gate` boş dönüyor,
`_submit_exchange_order` ENTRY emrini FİZİKİSEL gönderiyordu (denetim
S6a-c) ve limit ihlali uygulanmıyordu (S6b: SAFE_EXIT/POSITION_LOSS_LIMIT
yok). Ek kusur (S3a): rm.enforce None/bozuk sonuç döndürünce risk_tick
TypeError ile PATLIYORDU (döngü ölür).

**Kök neden:** HALT tetiği operatör bayrağına bağlı bırakılınca güvenli
giriş engeli de isteğe bağlı hâle gelmişti; koruma döngüsü sağlığı için
bağımsız, kalıcı ve fail-closed bir giriş kilidi YOKTU. Sonuç
sözleşmesi doğrulaması da yoktu (enforce dönüş tipi/içeriği
denetlenmiyordu).

## 2. Yeni fail-closed davranış (§3 tasarım A-D karşılığı)

### A — Bağımsız koruma sağlığı durumu (tek doğruluk kaynağı)
`LiveCanary._protection_health() → (durum, neden)`:
- `HEALTHY` — latch temiz + bu süreçte ≥1 başarılı koruma değerlendirmesi
  (duvar saati yaşı ≤ 60 sn; `PROTECTION_STALE_S=60.0` = 12× 5 sn risk
  döngüsü; sessizce ölmüş thread de yakalanır)
- `PROTECTION_UNHEALTHY` — kalıcı latch aktif (DB `protection_entry_lock='1'`
  veya süreç-içi bellek yedeği)
- `PROTECTION_STATE_UNKNOWN` — latch DB'den okunamıyor / değeri geçersiz /
  bu süreçte hiç doğrulama yok / son doğrulama bayat (>60 sn)

Fail-closed tetikleyicileri (latch set — İLK hatada, 3 beklemeden):
- rm.enforce istisnası (mevcut ENFORCE_ERROR + sayaç zincirine latch eklendi)
- Sonuç bozuk/eksik/beklenmeyen tip — yeni `_validate_enforce_actions`:
  liste değil / eleman dict değil / 'action' eksik / SAFE_EXIT pos_id'siz →
  görünür ENFORCE_ERROR + latch; **çökme YOK** (S3a düzeldi)
- risk_tick'in tamamen patlaması (RISK_TICK_FAIL yolu)
- `_finalize_close` kural-9 enforce hatası (aşağıda)

### B — Kalıcı giriş kilidi (HALT'tan bağımsız)
- DB `live_state.protection_entry_lock` + süreç-içi `_protection_lock_memory`
  (DB yazımı başarısızsa bellek yedeği; restart sonrası DB okunamıyorsa
  guard UNKNOWN ile engeller)
- `enforce_fail_halt_enabled=0` iken de etkin; başarılı risk tick'i kilidi
  AÇMAZ (yalnız sayaç sıfırlar + güncellik işaretler); restart'ta kilit
  DB'de kalıcı; yeni süreç `_protection_last_ok_wall=None` ile başlar →
  ilk başarılı risk tick'ine kadar UNKNOWN (üretim run() sırası:
  startup_reconcile → İLK risk_tick → döngü thread'leri → strateji)
- Kurtarma YALNIZ `operator_protection_recovery(operator, reason)` ile —
  İZOLE metot: canary_control/canary_runner/canary_watchdog'da çağrı YOK
  (statik test + AST test ile kanıtlandı); koşullar: enforce ŞİMDİ istisnasız
  + sonuç geçerli + FAIL_CLOSED_NO_DATA yok; HALT'a DOKUNMAZ; SAFE_EXIT
  aksiyonlarını işler; PROTECTION_RECOVERY denetim olayı yazar

### C — Tüm giriş kapıları (tek huni)
- `_entry_submission_guard` (NİHAİ sınır; gönderime en yakın): sağlık ≠
  HEALTHY → `EntryNotAuthorized(pstate, preason)` + ENTRY_PROTECTION_BLOCKED
  olayı. Emir sınıfı PARAMETRE tabanlı (`classify_order`: closePosition →
  PROTECT, reduceOnly → REDUCE, yok → ENTRY) — "EXIT" etiketiyle yalan
  söyleyen çağıran ENGELLENİR (M17)
- `_final_entry_gate` (flock altında) + `_entry_blockers` (erken görünür
  engel; retryable — karar tüketilmez)
- E6 statik test (mevcut) kanıtlar: `exchange.new_order/new_algo_order`
  canary_live içinde YALNIZCA `_submit_exchange_order`'dan → retry /
  fallback / restart-kurtarma / brain yeniden değerlendirme yollarının
  TAMAMI bu huniye düşer

### D — Açık pozisyon güvenliği (S6b) — kapsam VE kalan risk
- Koruma SAĞLIKLIYKEN mevcut zincir birebir çalışır (M1/M15b kanıtı:
  -5/-10 ihlalinde SAFE_EXIT + POSITION_LOSS_LIMIT + reduce-only POST)
- Koruma KIRIKKEN (enforce = değerlendiricinin kendisi kırık) SAFE_EXIT
  üretilemez — **bu onarımın kapsamı YENİ risk girişini kilitlemektir**;
  kırık döngüdeki açık pozisyonlar için ek koruma (ör. watchdog tetikli
  operatör eylemi) AYRI onay gerektiren AÇIK P0 olarak raporlanır
  (görev §3.D: yeni kapatma politikası icat EDİLMEDİ)
- BULUNAN VE DÜZELTİLEN ek kusur: `_finalize_close` içindeki kural-9
  `rm.enforce` çağrısı korumasızdı — enforce kırıkken kapanış muhasebesi
  commit edildikten SONRA istisna tüm EXIT akışını düşürüyor, POSITION_CLOSED
  olayını ve koruma temizliğini kaybettiriyordu. Artık istisna korumalı:
  hata `_note_protection_loop_failure` ile görünür not edilir (latch set),
  kapanış akışı TAMAMLANIR. İlgili iki mevcut test yeni (daha güçlü)
  sözleşmeye güncellendi (aşağıda)

### Bilinçli kapsam dışı (belgelendi, R3_DESIGN_20261209.md)
- `FAIL_CLOSED_NO_DATA` latchlemez — veri durumudur; check_order kural 8 +
  feed kapıları zaten fail-closed
- Watchdog'a latch izlemesi EKLENMEDİ (R5 kodu değişmedi; öneri olarak
  rapor)
- `enforce_fail_halt_enabled` varsayanı DEĞİŞMEDİ (kusur örtülmedi)

## 3. Zorunlu test matrisi (§4) — 17/17 senaryo + kabul A/B/C

**Dosya:** `tests/test_r3_protection_fail_closed_20261209.py` — 34 test +
7 alt-test. HER senaryo FakeExchange ÜZERİNDEKİ GERÇEK gönderim çağrısını
ölçer (`entry_posts` = new_order && reduce_only olmayan POST'lar).

| # | Senaryo | Test | Sonuç |
|---|---|---|---|
| 1 | Normal davranış korunur (FILLED + SAFE_EXIT + POSITION_LOSS_LIMIT) | test_m1 | PASS |
| 2 | İlk hatada ENTRY yok (latch "1", sayaç "1") | test_m2 | PASS |
| 3 | Üç ardışık hata: ENTRY yok + HALT sayaç politikası ayrıca (bayrak kapalı→HALT yok; açık→HALT) | test_m3 | PASS |
| 4 | HALT bayrağı KAPALIYKEN ENTRY yok (KABUL B) | test_m4 | PASS |
| 5 | Bayrak AÇIK: HALT + kilit ikisi de engeller | test_m5 | PASS |
| 6 | Eksik/bozuk rm.enforce dönüşü (7 varyant): ENTRY yok, ÇÖKME yok | test_m6 (7 alt-test) | PASS |
| 7 | DB okuma hatası → UNKNOWN → ENTRY yok | test_m7 | PASS |
| 8 | DB yazma hatası → bellek kilidi → ENTRY yok | test_m8 | PASS |
| 9 | Restart: kilit kaybolmaz (aynı DB'de yeni süreç) | test_m9 | PASS |
| 10 | Başarılı tek tick kilidi AÇMAZ (sayaç 0, latch "1") | test_m10 | PASS |
| 11 | Fallback/retry yolları kilidi AŞAMAZ (try_entry + doğrudan + yalan-etiket + retry-pencere-sonrası) | test_m11 | PASS |
| 12 | Aynı karar tekrarı: DUPLICATE_BRAIN_DECISION, YENİ POST yok; yeni karar da kilitli | test_m12 | PASS |
| 13 | Guard geçtikten sonra hata: son sınır ENTRY'yi engeller (INTENT REJECTED) | test_m13 | PASS |
| 14 | Eşzamanlı risk tick + submission yarışı: istisna YOK, mükerrer YOK, yarış sonrası her deneme engelli | test_m14 | PASS |
| 15 | S6b: yeni ENTRY sıfır + SAFE_EXIT üretilemez (değerlendirici kırık — raporlu P0) + sağlıklıyken çalışan kanıt | test_m15 + test_m15b | PASS |
| 16 | Kilitliyken REDUCE/PROTECT/initiate_risk_exit SERBEST (KABUL C) | test_m16 | PASS |
| 17 | Bilinmeyen sınıflandırma: ENTRY lehine varsayım YOK (parametresiz algo + yalan etiket engelli) | test_m17 | PASS |

**Kabul ölçütleri (§7 değiştirilemez A/B/C) — ham POST sayılarıyla:**
- **A — koruma hatasında FakeExchange'e ENTRY gönderilebiliyor mu? HAYIR.**
  test_acceptance_A: 3 hata + try_entry + doğrudan sınır + yalan-etiket
  denemeleri → ENTRY POST sayısı **0**
- **B — HALT bayrağı kapalı olsa bile kilit ENTRY'yi engelliyor mu? EVET.**
  test_acceptance_B: bayrak "0", HALT yok, `EntryNotAuthorized
  PROTECTION_UNHEALTHY` → ENTRY POST sayısı **0**
- **C — kilit güvenli EXIT/REDUCE_ONLY'yi engelliyor mu? HAYIR.**
  test_acceptance_C: ENTRY sınıfı RED; reduce-only POST **1** (serbest)

**Kurtarma sözleşmesi testleri:** operatörsüz ret / kırık enforce ret /
bozuk sonuç ret / FAIL_CLOSED_NO_DATA ret (bayat mark) / başarı (latch "0",
HEALTHY) / HALT'ı temizleMEZ / statik izolasyon (canary_control, canary_runner,
canary_watchdog kaynaklarında `operator_protection_recovery` YOK; canary_live
içinde AST ile otomatik ÇAĞRI sayısı 0 — yalnız tanım).

**Görünürlük testleri:** final gate + blockers neden listelerinde
PROTECTION_*; PROTECTION_ENTRY_LOCK / ENFORCE_ERROR /
ENTRY_PROTECTION_BLOCKED olayları; live_cycles.jsonl kaydı; başlangıçta
doğrulama yokken blok (prime'sız lc); 120 sn bayatlık → UNKNOWN; geçersiz
latch değeri → UNKNOWN.

## 4. Önceki denetim senaryolarının yeniden koşumu (S1-S8)

`audit_B_r3_scenarios.py` (orijinal, DEĞİŞTİRİLMEDİ) onarım sonrası kodda
koşuldu: **31 PASS / 5 FAIL** (log: `audit_B_r3_scenarios_repaired.log`).

5 FAIL'in TAMAMI denetimin ESKİ-KUSURLU-davranış varsayımlarıdır — yani
düzeltmenin kanıtı:
- S6a "guard GEÇİYOR" → artık guard_blocked=True (PROTECTION_UNHEALTHY)
- S6c "ENTRY emri FİZİKİSEL GÖNDERİLDİ" → artık EntryNotAuthorized
- S6b-3 "yeni giriş yine SERBEST" → artık guard engelliyor
- S3a "bozuk sonuç risk_tick'i patlatır (TypeError)" → artık patlamıyor
  (görünür ENFORCE_ERROR)
- S4d "guard bayrak kapalıyken engellemez" → artık PROTECTION_UNHEALTHY
  ile engelliyor

Korunan PASS'ler: S1 (normal akış), S2 (tek hata görünürlük+sayaç), S5
(bayraklı HALT zinciri), S7 (sayaç artış/sıfırlama), S8 (restart kalıcılığı),
S6b-1/S6b-2 (kör korumada SAFE_EXIT üretilemez — yukarıdaki kalan-P0 notu).

## 5. Regresyon (§5)

| Koşum | Sonuç |
|---|---|
| tests/test_r3_protection_fail_closed_20261209.py + tests/test_p0_p1_repair_20261208.py (R1/R2/R4) | **52 passed** + 7 subtests (34 + 18), guardlı, EXIT=0 |
| Çekirdek döngü/çıkış/koruma bataryası (blok28_1×8, blok30/31/32, ena, actual_orderid, algo_filled) | **254 passed**, EXIT=0 (C1 sözleşme güncellemesi sonrası; güncellemesiz 253+1 FAILED) |
| multiprocess/operational/master/stage3/comm/fill/dyn/stop/cursor/c4/sl_intent | **150 passed** + 8 subtests, EXIT=0 |
| watchdog (R5, UNARMED) + fallback + ci_gate + stage1 | **103 passed**, EXIT=0 (fallback #14 güncellemesi sonrası; güncellemesiz 102+1 FAILED) |
| tests/test_entry_auth_5_5_20261204.py (E14, guardlı) | **90 passed** + 61 subtests, 277.03s, EXIT=0 |
| **G4 TAM SUİT** (ci_gate yöntemi; **2212 collected**) | **2113 passed, 0 failed, 0 errors, 98 skipped, 1 xfailed — exit 0** (§5.1 kanıt dosyası) |
| Lint (G1 kapsamı: canary_live/brain/risk/exchange/entry_auth/brain_replay/canary_research/tests/scripts, --max-line-length=100) | **629 = 629 baseline** (ci_gate_talimat_f ile dosya+ihlal-kodu düzeyinde ÖZDEŞ; canary_live.py 75=75 kod düzeyi özdeş; yeni test dosyası LINT TEMİZ) |
| Secret taraması (değişen dosyalar, redakte) | 0 aday (değerler okunmadı) |

**Not (G4 metodolojisi):** G4 kanıtı — komut, CWD, HEAD, gerçek exit code,
tam sayım dökümü, ilk başarısız koşumun korunmuş kanıtı ve production-CWD
incelemesi dahil — aşağıda **§5.1 G4 kanıt dosyasında** eksiksiz verilmiştir.

Güncellenen mevcut testler (silme/gevşetme/skip/xfail YOK — sözleşme
değişikliği nedeniyle DAHA GÜÇLÜ iddialara geçildi):
- `test_actual_orderid_cas_20261128.py` C1: eski iddia "enforce hatası
  istisna yükseltir" → yeni: istisna YOK + muhasebe kalıcı + POSITION_CLOSED
  olayı YAZILIR (eski denetim-izi gap'i kapandı) + ENFORCE_ERROR olayı +
  latch "1" + idempotency korunur
- `test_fallback_bypass_idempotency_20261128.py` #14: aynı sözleşme
  güncellemesi (muhasebe tutarlılığı + idempotency iddiaları değişmedi)
- `test_multiprocess_two_slot_atomicity_20261202.py` `_child_worker`:
  çocuk süreçlere `lc.risk_tick(now_ms)` eklendi — üretim run() sırasının
  izi (startup_reconcile → İLK risk_tick → entry); testin iddiası (3 süreç
  2 slot yarışı) değişmedi

## 5.1 G4 kanıt dosyası (8 madde)

### Madde 1 — İlk koşum: tam komut, CWD, gerçek exit code, hata logu

**Tam komut (tek satır):**

```
env -u BINANCE_KEY -u BINANCE_SECRET -u BINANCE_API_KEY -u BINANCE_API_SECRET bash /tmp/canary-repair-20261208/run_guarded.sh -q 2>&1 | tail -15; echo "G4_EXIT=$?"
```

- **CWD:** komut repo kökünden (`/home/reisfurkan/canary-pointintime-20261206`)
  verildi; koşucu betik kendi içinde `cd .../tests` yaptığı için pytest'nin
  ETKİN CWD'si `tests/` oldu. Argümansız çağrı → `pytest -q` yalnız `tests/`
  dizinini topladı (`tests_intelligence/` DAHİL DEĞİL).
- **Sonuç:** `8 failed, 2046 passed, 8 skipped, 1 xfailed, 21 errors,
  76 subtests passed in 1360.02s (0:22:40)`
- **GERÇEK pytest exit code KAYDEDİLEMEDİ** — komut `| tail -15; echo
  "G4_EXIT=$?"` biçimindeydi; `$?` pipe'taki `tail`'in kodunu (0) okudu,
  pytest'ninkini değil. Bu bir kanıt toplama hatasıdır ve gizlenmez; logdaki
  `G4_EXIT=0` satırı pytest'nin exit code'u DEĞİLDİR. (Failed+errors ≠ 0
  olduğundan pytest exit code'u 1 olmalıydı.)
- **Hata logu:** tam log `tail -15` nedeniyle yakalanamadı; yalnız son 15
  satır korunabildi → `logs/g4_first_run_guarded_tail_only.log` (VERBATİM,
  değiştirilmedi). 21 ERROR'un tamamı `test_brain_replay_shadow_20261202.py`
  koleksiyon hataları (FileNotFoundError). 8 FAILED'ın kimlikleri bu logda
  YOK.
- **Tam loglu yeniden koşum (aynı komut, tam log + GERÇEK exit code):**
  `logs/g4_first_run_guarded_full_rerun.log` —
  `8 failed, 2046 passed, 8 skipped, 1 xfailed, 21 errors, 76 subtests
  passed in 1249.77s`; **GERÇEK pytest exit code = 1** (bu kez `ec=$?`
  doğrudan pytest'ten okundu; `logs/g4_first_run_rerun_exit.txt`).
  Sonuç ilk koşumla sayı düzeyinde BİREBİR aynıdır → ilk koşumun exit
  code'u da 1 olmalıydı (yukarıdaki kayıt hatası notu). 21 ERROR'un
  tamamı `test_brain_replay_shadow_20261202.py` koleksiyon hataları.
  8 FAILED kimlikleri (ilk koşumda görünmeyen, artık belgelendi):
  - `test_brain_replay_shadow_20261202.py::test_01_replay_determinism`
  - `test_brain_replay_shadow_20261202.py::test_21_open_at_end_censoring`
  - `test_intrabar_stop_20261205.py::...::test_09_determinism_with_mark_data`
  - `test_intrabar_stop_20261205.py::...::test_12_kline_rows_unchanged_and_no_future_data`
  - `test_point_in_time_liquidity_20261206.py::...::test_engine_records_decision_ts_per_attempt`
  - `test_random_entry_calibration_20261206.py::...::test_determinism`
  - `test_random_entry_calibration_20261206.py::...::test_mirror_on_symmetric_random_walk`
  - `test_random_entry_calibration_20261206.py::...::test_production_gates_and_matching`
  Tamamı brain_replay/araştırma zinciri dosyalarıdır ve **nihai G4'te
  (repo kökü, madde 4-5) aynı testler PASS'tir** — hata CWD'ye özgüdür,
  koda değil.

### Madde 2 — run_guarded.sh neden tests/ dizininden çalışıyor?

**Beklenen davranış; G4 için KULLANIM HATASI (benim).** Kaynak
(`/tmp/canary-repair-20261208/run_guarded.sh`, 2026-12-08 onarımında
oluşturuldu):

```bash
L8:  cd /home/reisfurkan/canary-pointintime-20261206/tests || exit 98
L9:  exec env -i PATH=... HOME=... LANG=C.UTF-8 \
L13:   PYTHONPATH=/tmp/canary-repair-20261208/guard \
L14:   PYTHONDONTWRITEBYTECODE=1 \
L15:   /usr/bin/python3 -m pytest "$@"
```

Betik, Aşama 5.5 deseninin izole kopyasıdır ve **E14'ü (entry_auth
bataryası) koşturmak için** tasarlandı: (a) test dosyaları tests/ altında
olduğundan dosya-argümanları göreli verilebilsin diye tests/'e iner;
(b) `PYTHONPATH`'e guard dizinini koyar — E14'ün setUpModule'ü guard
bayrağı olmadan oturumu durdurur (ci_gate'in düz ortamında E14 SKIP olur,
guardlı ortamda KOŞAR). **G4'ün resmi koşucusu değildir** (madde 3);
G4'ü bununla koşmak benim metodoloji hatamdı. Hata üretimi ise KOŞUCU
ARTEFAKTI + ÖNCEDEN VAR OLAN CWD bağımlılığıdır: `brain_replay.py`
L138-146 `strategy_code_hash(repo_dir=".")` → göreli `./canary_brain.py`
okur; tests/ cwd'sinde dosya yok → 21 koleksiyon ERROR'u. Bu bağımlılık
88391d1'de de vardır (commit 7f436bb'den beri) — bu onarım getirmedi.
Kanıt: aynı dosya repo kökünden düz ortamda **27 passed, exit=0**
(`logs/brain_replay_repo_root_proof.log`); tek dosya guardlı tests/-cwd
koşumunda 21 ERROR.

### Madde 3 — ci_gate resmi G4 çalıştırıcısı mı? EVET

`scripts/ci_gate.sh` (Talimat E §5 ile getirilen operatör onaylı kapı
zinciri; G4 = "full suite" aşaması):

```bash
run_stage G4_full_suite $PY -m pytest tests/ tests_intelligence/ -q --tb=line -p no:cacheprovider
```

- Repo kökünden koşulur; `tests/` + `tests_intelligence/` toplar; guard
  PYTHONPATH YOK (E14'ün 90 testi bilinen şekilde SKIP olur — 98 skip'in
  90'ı; ayrıca guardlı koşumla 90/90 kanıtlanır, madde 6).
- Betik ayrıca kirli-ortam denetimi yapar: ortamda `BINANCE_*` anahtarı
  varsa exit 9 ile reddeder.

### Madde 4 — Nihai G4 koşumu: komut, CWD, HEAD, gerçek exit code

**Tam komut (tek satır, arka plan task `byxpe74jj`):**

```
env -u BINANCE_KEY -u BINANCE_SECRET -u BINANCE_API_KEY -u BINANCE_API_SECRET /usr/bin/python3 -m pytest tests/ tests_intelligence/ -q --tb=line -p no:cacheprovider > /tmp/canary-r3fix-20261209/logs/g4_full_suite.log 2>&1; ec=$?; echo "G4_EXIT=$ec" | tee /tmp/canary-r3fix-20261209/logs/g4_exit.txt; tail -2 /tmp/canary-r3fix-20261209/logs/g4_full_suite.log
```

- **CWD:** repo kökü `/home/reisfurkan/canary-pointintime-20261206`
  (ci_gate'in G4 çağrısıyla birebir kapsam: `tests/ + tests_intelligence/`)
- **Başlangıç HEAD = bitiş HEAD:** `88391d1` tam değer:
  `88391d121f1a3b0f8471491f2f068e3c7ebaf900` — koşum boyunca commit
  yapılmadı; worktree'de yalnız bu onarımın işlenmemiş dosya değişiklikleri
  vardı (4 değişen + 1 yeni test dosyası)
- **Gerçek exit code:** **0** — bu kez `ec=$?` ile doğrudan pytest
  sürecinden okundu (pipe/tee üzerinden değil); `logs/g4_exit.txt`
- **Süre:** 1973.53s (32dk 53sn); bitiş 2026-12-09 05:13:40
- **Özet satırı (logdan verbatim):**
  `2113 passed, 98 skipped, 1 xfailed, 15 subtests passed in 1973.53s (0:32:53)`

### Madde 5 — Sayım dökümü + aritmetik doğrulama

| Ölçüm | Değer | Kaynak |
|---|---|---|
| collected | **2212** | bağımsız `--collect-only -q` koşusu: "2212 tests collected in 1.29s" |
| passed | **2113** | özet satırı |
| failed | **0** | özet satırı (FAILED satırı yok; `grep -c '^FAILED'` = 0) |
| errors | **0** | özet satırı (ERROR satırı yok; `grep -c '^ERROR'` = 0) |
| skipped | **98** | özet satırı |
| xfailed | **1** | özet satırı (TC001 strict) |
| xpassed | **0** | özet satırında xpassed yok (strict xfail olsaydı raporlanırdı) |
| subtests passed | 15 | özet satırı |

**Aritmetik:** 2113 + 98 + 1 + 0 + 0 + 0 = **2212** = collected ✓

**Baseline karşılaştırması (88391d1, p0p1 onarım raporu):** 2079 passed /
98 skipped / 1 xfailed / 2178 collected → fark **+34 passed = yalnızca
yeni test dosyasının 34 testi**; skipped ve xfailed BİREBİR aynı (98/1);
hiçbir test silinmedi, gevşetilmedi, atlanmadı. 98 skip'in sınıflandırması
değişmedi (90 = E14 guard — madde 6'da guardlı koşumla 90/90; 5 = makinede
olmayan donmuş harici dosya; 3 = repo dışı opsiyonel kalibrasyon verisi).

### Madde 6 — Authorization (E14) guardlı ayrı koşum, 90/90

**Tam komut:**

```
env -u BINANCE_KEY -u BINANCE_SECRET -u BINANCE_API_KEY -u BINANCE_API_SECRET bash /tmp/canary-repair-20261208/run_guarded.sh test_entry_auth_5_5_20261204.py -v --tb=short > logs/entry_auth_guarded_verbose.log 2>&1
```

- **Sonuç:** `90 passed, 61 subtests passed in 277.24s (0:04:37)`,
  **GERÇEK exit code = 0** (`logs/item6_item8_exit.txt`: E14_EXIT=0)
- **Tam test kimlikleri:** `logs/entry_auth_guarded_verbose.log` — `-v`
  modunda 90 adet `test_entry_auth_5_5_20261204.py::<Sınıf>::<test> PASSED`
  satırı (`grep -c '::.*PASSED'` = 90). Örnek kimlikler:
  `TestStrictFlagParser::test_exact_values`,
  `TestOrderClassification::test_close_position_is_protect`,
  `TestOrderClassification::test_false_close_position_is_entry`,
  `TestGuardInfrastructure::test_sqlite_connect_to_opt_blocked`,
  `TestGuardInfrastructure::test_subprocess_inherits_guard`,
  `TestTraceabilityMatrix::test_every_requirement_has_tests`
- Koşum ortamı: guardlı koşucu (tests/ CWD + guard PYTHONPATH; env -i beyaz
  liste; dış ağ/`/opt/futures-canary` ENGEL; Binance anahtarı VARLIĞI
  reddedilir) — G4'ün düz ortamında SKIP olan 90 testin koşulabilirlik
  kanıtı budur.

### Madde 7 — İlk G4 hatasının üretimde tekrarı mümkün mü?

**Canlı bot zinciri ETKİLENMİYOR** (üretime bağlanmadan, yalnız mevcut
kaynak/başlatma yapılandırması okunarak incelendi):
- `canary_runner.py` L226+: `db_path = os.environ.get("CANARY_DB",
  "/var/lib/futures-canary/canary_live.db")` — mutlak yol; CWD bağımlılığı
  yok.
- `canary_live.py`, `canary_brain.py`, `canary_watchdog.py`,
  `canary_control.py`: CWD-göreli dosya okuma yok (deploy bundle yöntemiyle
  mutlak yollar).
- `brain_replay`'i yalnız `canary_intelligence/pipeline.py` import eder —
  ARAŞTIRMA zinciri; canlı bot süreci bu modülü yüklemez.
- Kalan teorik maruziyet: bir operatörün araştırma pipeline'ını tests/
  benzeri yanlış CWD'den elle koşması — bu durumda koleksiyon hatasıyla
  ÇÖKER (fail-loud), sessiz yanlış sonuç üretmez.

### Madde 8 — Kabul A/B/C ham FakeExchange POST sayıları

**Test kimlikleri** (`tests/test_r3_protection_fail_closed_20261209.py`):
`TestAcceptanceABC::test_acceptance_A`, `::test_acceptance_B`,
`::test_acceptance_C` (34 testlik paketin parçası; §5'teki 52 passed
koşumunda yeşil). Ek olarak aynı senaryolar test-iddialarının ÖTESİNDE ham
POST sayılarıyla bağımsız betikle kanıtlandı:
`acceptance_abc_evidence.py` → `logs/acceptance_abc_raw_posts.log`
(GERÇEK exit code = 0; ABC_EXIT=0). Logdan özet:

- **A — koruma döngüsü 3 kez hata verirken (try_entry tam zincir + doğrudan
  son sınır + yalan "EXIT" etiketi): ENTRY POST = 0, REDUCE = 0, ALGO = 0;
  RED nedenleri `PROTECTION_UNHEALTHY`** → ölçüt SAĞLANDI (ENTRY=0)
- **B — HALT bayrağı "0" (rm.status = ACTIVE, HALT YOK), koruma sağlığı
  PROTECTION_UNHEALTHY: ENTRY POST = 0** → ölçüt SAĞLANDI (kilit,
  bayrağa değil sağlığa bağlı)
- **C — latch = "1" aktifken: yeni ENTRY sınıfı RED (PROTECTION_UNHEALTHY),
  ENTRY POST = 0, REDUCE POST = 1 (serbest), ALGO = 0** → ölçüt SAĞLANDI
  (güvenli EXIT/REDUCE_ONLY engellenmiyor)

## 6. Kalıcı kilit, restart ve ENTRY/EXIT ayrımı özeti

- İLK kritik koruma hatasında latch (3 beklemeden); HALT sayaç politikası
  (3'lük eşik + operatör bayrağı) DEĞİŞMEDİ
- Restart: latch DB'de kalıcı; yeni süreç ilk başarılı risk tick'ine kadar
  UNKNOWN → kilitli
- Başarılı tick kilidi açmaz; kurtarma = izole operatör metodu, HALT'a
  dokunmaz
- ENTRY sınıfı (reduceOnly/closePosition taşımayan HER emir) kilitli;
  REDUCE (reduce-only çıkış) ve PROTECT (closePosition stop) bağımsız;
  acil çıkış akışı (initiate_risk_exit) kilitliyken çalışır (M16 kanıtı)

## 7. Kalan riskler

1. **S6b açık pozisyon koruması (AYRI onay gerektiren P0):** koruma döngüsü
   kırıkken açık pozisyonlarda limit ihlali tespiti/SAFE_EXIT ÜRETİLEMEZ
   (değerlendirici = kırık bileşenin kendisi). Bu onarım yalnız YENİ girişi
   kilitler. Öneri: watchdog'a protection_entry_lock/PROTECTION_UNHEALTHY
   izlemesi (R5'e ekleme — ayrı onay).
2. **Mikrosaniye yarış penceresi:** guard'ın sağlık okuması ile
   new_order POST'u arasındaki pencere fiziksel olarak kapatılamaz; en
   fazla UÇUŞTAKİ TEK emir. M14 kanıtı: yarışta istisna yok, mükerrer yok,
   yarış sonrası her deneme engelli.
3. **RETRYABLE_BLOCK yeniden değerlendirme sözleşmesi:** koruma bloğu da
   pause/HALT/cap gibi retryable-blocker muamelesi görür — bilinçli (mevcut
   sözleşme). Kurtarma sonrası beyin aynı kararı yeniden değerlendirebilir;
   tüm kapılar (cap/Check_order/sizing) yine işletilir.
4. `enforce_fail_halt_enabled` varsayanı hâlâ KAPALI — HALT'a geçiş yine
   operatör kararı; ancak giriş kilidi artık bayrağa bağlı DEĞİL.

## 8. Geri alma yöntemi

Dal tek commit ile 88391d1'in üzerindedir: `git revert <commit>` veya
`git checkout 88391d1 -- canary_live.py tests/...` tam geri alır. Yeni DB
anahtarları (`protection_entry_lock`, `protection_lock_reason`,
`protection_lock_ts`, `protection_last_ok_wall`, `brainsig:*`)
additive'tir; eski kod bunları yok sayar.

## 9. Son sınır (görev §8, aynen)

Bu dalın testlerden geçmesi, sistemin canlıya hazır olduğu anlamına
GELMEZ. Secret olayı, STRATEGY_NO_GO, testnet, watchdog operasyonel
hazırlığı ve operatör yetkilendirmesi ayrı engeller olarak kalır.
Push, merge, VPS ve canlı işlem YOK.
