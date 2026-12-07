# CANARY — C1: 11 KIRMIZI TESTİN KÖK NEDEN TEŞHİSİ (Talimat D §3 C1)

Tarih: 2026-12-07 · Görev: Talimat D §3 C1 (salt-okunur kök neden teşhisi)
Depo: `/home/reisfurkan/canary-lossfix-20261205` (worktree, dal
`fix/loss-root-causes-20261205` @ `f86b6fc`; köken main@`153afb6`)
Kısıt: kod DEĞİŞTİRİLMEDİ, push/merge/deploy YOK, ağ çağrısı YOK, gerçek
anahtar/.env OKUNMADI. Yalnızca yerel offline test koşumları + statik okuma.

---

## 1. YÖNTEM VE KANIT KAYNAKLARI

**Kanıt kaynakları (sırayla):**

1. **Geçmiş loglar:** `~/canary-realdata-20261205/logs/` altında suit koşum
   logu YOK — önceki lossfix oturumu (2026-12-05/06, oturum kaydı
   `~/.claude/projects/-home-reisfurkan/5d11f273-….jsonl`) çıktıyı `tail`
   borusuyla tüketmiş, dosyaya yazmamıştır (önceki denetim raporu
   `CANARY_COSTGATE_UNIVERSE_AUDIT_20261206.md` §8.3 aynı eksikliği kaydeder).
2. **Önceki koşum komutu**, oturum kaydından geri çıkarıldı (VERIFIED):
   `cd /home/reisfurkan/canary-lossfix-20261205 && python3 -m pytest tests/ tests_intelligence/ --ignore=tests/test_inc5_multiexec.py -q --tb=short`
   → `1796 passed, 11 failed, 98 skipped, 5 subtests passed in 19:14`.
3. **README'deki komut (`python3 -m pytest -v`, depo kökü) KIRIK** — toplama
   (collection) aşamasında 4 hatayla durur, exit code 2 (bu teşhiste yeniden
   üretildi):
   - `test_c3.py` → `PermissionError: '/root/tmp_…'` (eski/VPS-dönemi kök
     script; import anında çalışır, `/root`'a yazar);
   - `test_fixes.py` → import anında `TypeError: '>' not supported between
     'None' and '25.0'` (risk motoru `/root` DB'sini okuyamadığından
     `notional=None` döner);
   - `test_k4_open_coin_sl_intent.py` → `k4/` kopyasıyla modül adı çakışması
     (import file mismatch);
   - `tests/test_inc5_multiexec.py` → `ModuleNotFoundError: test_inc5_review`
     (`tests/` bir paket — `__init__.py` var — iken `from test_inc5_review
     import …` üst-düzey modül arar).
   Bu 4 dosya suit kapsamının DIŞINDADIR; kırmızı 11 ile ilgisi yoktur
   (yan bulgu, §6 Öneri 7).
4. **Kesin koşum (bu teşhis):** önceki oturumla AYNI kapsamla:

   ```
   cd /home/reisfurkan/canary-lossfix-20261205 && \
     python3 -m pytest tests/ tests_intelligence/ \
       --ignore=tests/test_inc5_multiexec.py -v --tb=long
   ```

   Sonuç: **`11 failed, 1796 passed, 98 skipped, 5 subtests passed in
   1113.29s (0:18:33)` — `EXIT_CODE=1`** (önceki koşumla sayısal ve
   ID-düzeyinde BİREBİR).
   Ham çıktı: `/home/reisfurkan/canary-realdata-20261205/logs/c1_redtests_diagnosis_20261207.log`
   (2156 satır; başlangıç 2026-12-07T11:54:59+03:00, bitiş
   2026-12-07T12:13:33+03:00)
   **sha256: `fa529a6111e7837f7ff7cea1d885baa9cf49857d21af5fb3628f45568e3eb5e9`**
5. **Hedefli koşumlar + yeniden-üretim teşhisleri:** üç şüpheli dosya tek
   başına koşuldu (ret mesajları/traceback için); iki salt-okunur teşhis
   betiği yazıldı — `/tmp/c1_diag_ordering.py` (BRAIN_TICK kaydının
   `brain_reasons` alanını açığa çıkarır) ve `/tmp/c1_diag_mp.py`
   (multiprocess yarışını bir kez koşup çocuk süreçlerin ret
   `blockers`/kapı vektörlerini yakalar). Betikler yalnız geçici dizinlere
   yazar; üretim/depо dosyalarına dokunmaz.
6. **Baseline (önceden-var) kanıtı — bu teşhiste yeniden üretildi:**
   `/home/reisfurkan/canary-baseline-20261205` @ `153afb6` (dokunulmamış)
   üzerinde aynı 3 dosya → **aynı 11 başarısızlık, aynı ret imzaları**
   (`11 failed, 27 passed`). lossfix C1–C5 değişiklikleri bu 11'i
   etkilemiyor; kırmızılıklar main@153afb6'dan geliyor.

---

## 2. 11 TEST TABLOSU

| # | Test ID | Dosya:satır | Ret mesajı (özet) | Kök neden (üretim kodu) | Kategori |
|---|---|---|---|---|---|
| 1 | `test_brain_candidate_ordering_20261202.py::TestCandidateOrdering::test_01_alphabetical_priority_ends` | tests/…:145 | `Lists differ: [] != ['MMMUSDT','ZZZUSDT','AAAUSDT']` | Aşama 5.5 R8 gelecek-saat reddi: `BA_CLOCK_FUTURE` (`canary_brain_adapter.py:250-255`) | Bayat test (fixture saat uyumu) |
| 2 | …`::test_02_two_valid_candidates_selectable_third_blocked` | tests/…:155 | `[] != ['MMMUSDT','ZZZ']` | aynı | aynı |
| 3 | …`::test_03_idempotency_preserved` | tests/…:171 | `False is not true` (`_brain_sig_consumed`) | aynı (aday hiç değerlendirilmedi → tüketim yazılmadı) | aynı |
| 4 | …`::test_04_missing_metrics_demoted_not_silent` | tests/…:203 | `[] != ['ZZZUSDT','AAAUSDT']` | aynı | aynı |
| 5 | `test_costgate_5_1_20261204.py::CostGateDecisionTests::test_r1_r2_return_below_costs_red` | tests/…:200 | `'CANDIDATE' != 'REJECTED'` | Görev 9 §4 tek-düşürme: `net_edge_pct` NET_OF_COSTS (`canary_brain.py:342-367`) | Bayat test (maliyet semantiği) |
| 6 | …`::test_notes_absent_on_rejected` | tests/…:233 | `'CANDIDATE' != 'REJECTED'` | aynı | aynı |
| 7 | `…::UnitConversionTests::test_r9_huma_production_example_reproduced` | tests/…:307 | `0.989 != 0.018 within 3 places (0.971 difference)` | aynı (embedded=costs → excess=0 → net=gross) | aynı |
| 8 | …`::test_r11_double_cost_contract` | tests/…:339 | `0.989 != 0.018 within 4 places` | aynı | aynı |
| 9 | `test_multiprocess_two_slot_atomicity_20261202.py::…::test_three_separate_processes_max_two_reservations` SUBFAILED(iteration=0) | tests/…:203 | `AssertionError: 0 != 1` (filled) | Aşama 5.5 yetki kapısı: `GLOBAL_ENTRY_AUTHORIZED:yetki YOK (INSTANCE_MISMATCH)` (`canary_entry_auth.py:532-536`) | Bayat test (fixture grant uyumu) — canlı sözleşme kanıtı |
| 10 | aynı SUBFAILED(iteration=1) | tests/…:203 | `0 != 1` | aynı | aynı |
| 11 | aynı SUBFAILED(iteration=2) | tests/…:203 | `0 != 1` | aynı | aynı |

Not: pytest bu testte 3 subtest başarısızlığını ayrı sayar → suit özeti
"11 failed" = 8 düz test + 3 subfailure (önceki koşumla aynı sayım).

---

## 3. KÖK NEDEN AYRINTILARI

### 3.1 #1–#4 (aday sıralama) — `BA_CLOCK_FUTURE`: test saati ile beyin kaydı saati uyumsuz

Zincir (koşusal kanıt, `/tmp/c1_diag_ordering.py` yeniden üretimi):

- Test, beyin kayıtlarını `NOW = T0 + 100×BAR` zamanıyla yazar
  (`tests/test_brain_primary.py:53-56`; `T0 = 1_735_000_000_000`,
  `tests/blok28_1_fake.py:467`) ama LiveCanary'yi `FakeClock ≈ T0` anında
  tick'ler (`self._tick()` → `strategy_tick(now_ms=self.clock())`).
- `BrainDecisionSource.fresh_candidates` (canary_live.py:4676 üzerinden)
  döngü yaşını `age = now − cycle_ts = −1_440_000_000 ms` hesaplar →
  Aşama 5.5 R8 kontrolü **"cycle ts gelecekte"** reddi
  (`canary_brain_adapter.py:250-255`, tolerans `BA_CLOCK_TOLERANCE_MS =
  300_000`, :81) → `ok=False`.
- `_brain_tick` fail-closed: taze aday yoksa BRAIN_TICK boş `evaluated`
  listesiyle loglanır, aday DEĞERLENDİRİLMEZ (`canary_live.py:4688-4692`).
- Sonuç: `tl["evaluated"] == []` → dört kabul iddiası da ilk adımda düşer.

**Doğum noktası:** commit `28327af` ("5.5: beyin kararı tazeliği (R8) +
test fixture saat/grant uyumu", 2026-12-05; main'e `15555dc`→`153afb6`
birleşmesiyle girdi). Aynı commit `test_brain_primary.py` dahil 8 test
dosyasının fixture'ını saat uyumuna güncelledi (orada saat idempotent
NOW'a atlar) ama `test_brain_candidate_ordering_20261202.py`'yi
GÜNCELLEMEDİ (git --stat kanıtı). Üretim davranışı kasıtlı fail-closed
(gelecek tarihli beyin döngüsü = bozuk/sahte kayıt); kusur TEST
fixture'ındadır. Yetki/pause rolü YOKTUR: `make_canary` bu testlerde
geçerli grant verir (`tests/blok28_1_fake.py:526-527`) ve aynı fixture
desenini kullanan `test_brain_primary.py` testleri suitte GEÇİYOR.

### 3.2 #5–#8 (CostGate) — Görev 9 tek-düşürme semantiği vs 5.1 testlerinin eski çifte-düşürme beklentisi

- Üretim (kasıtlı): `CALIBRATION_RETURN_BASIS = "NET_OF_COSTS"`
  (`canary_brain.py:149`); `net_edge_pct` yalnızca sembol maliyetinin
  kalibrasyona GÖMÜLÜ varsayımı AŞAN kısmını bir kez düşürür:
  `net = gross − max(0, costs − embedded)` (`canary_brain.py:342-367`;
  `embedded = calibration_embedded_cost_pct` :328-339). Bu, Görev 8 §5
  S4 çifte-maliyet düzeltmesidir (commit `0c0fe8c`, 2026-12-02).
- Testler (eski semantik): `net = gross − costs` TAM düşürme bekler
  (5.1 dalı `8086cdd` bu semantiği içermiyordu; testler o dalda yazılıp
  geçiyordu). `153afb6` birleşmesi Görev 9 semantiğini getirdi, 5.1
  testleri güncellenmedi → 4 kırmızı BİRLEŞTİRMEDOĞDU (önceki denetim
  `CANARY_COSTGATE_UNIVERSE_AUDIT_20261206.md` §3 aynı sonuca statik
  analizle varmıştı; burada koşusal olarak doğrulandı).
- Sayısal kanıt (fixture değerleriyle, koşumdan):
  - HUMA örneği (#7/#8): spread %0.0152, rate −7.431e-05, hold 162.2 bar
    → `costs = 0.971` ve `embedded = 0.971` → `excess = 0` →
    `net = 0.989`. Test `0.018` (= 0.989 − 0.971, eski semantik) bekler.
  - R1/R2 (#5/#6): rate 0.0002 → `costs ≈ 1.782`, `embedded ≈ 0.971` →
    `excess ≈ 0.811` → `net ≈ +0.178 > 0` → **CANDIDATE**. Test
    REJECTED bekler (eski semantikte net = 0.989 − 1.782 < 0).
- **Aşama 5.1'in kendi düzeltmesi (NaN/inf fail-closed) sağlam:**
  `NonfiniteCostModelTests`/`NonfiniteGateTests`/`NonfiniteSizingTests`
  ve `test_r9_unit_conversions`, `test_r10`, `test_r5/r6/r7`,
  `AdapterPassThroughTests` — hepsi GEÇİYOR. Kırmızı 4 test NaN
  düzeltmesiyle DEĞİL, eski çifte-düşürme beklentisiyle ilgilidir.

### 3.3 #9–#11 (multiprocess iki-slot atomikliği) — `GLOBAL_ENTRY_AUTHORIZED: INSTANCE_MISMATCH`

Zincir (koşusal kanıt, `/tmp/c1_diag_mp.py` yeniden üretimi — önceki
denetimin "blockers geçici dizinde silindi" evidenci KAPANDI):

- Ana süreç `make_canary` ile kurulur → fixture grant yazar
  (`grant_entry_auth`, `tests/blok28_1_fake.py:531-577`) ama grant
  **`process_instance`'a bağlıdır** (ana sürecin örneği).
- 3 çocuk süreç, LiveCanary'yi DOĞRUDAN kurar (`_make_child_canary`,
  tests/…:72-92 — `make_canary` DIŞI yol) → her biri YENİ
  `process_instance` alır.
- `EntryAuthStore.status()` adım 4: grant satırındaki örnek ≠ çalışan
  örnek → `AuthStatus(False, EA_INSTANCE_MISMATCH)` fail-closed OFF
  (`canary_entry_auth.py:532-536`).
- Çocuk `try_entry` → `_evaluate_state_gate_records`
  (`canary_live.py:1943-1962`) kapı vektörü (logdan aynen):
  `ENTRY_PAUSE_CLEAR: PASS`, `GLOBAL_ENTRY_AUTHORIZED: RED
  (INSTANCE_MISMATCH)`, `DIRECTION_ENABLED: PASS`, `HALT_CLEAR: PASS`.
- Üç çocuk da `BLOCKED`, `blockers =
  ["GLOBAL_ENTRY_AUTHORIZED:yetki YOK (INSTANCE_MISMATCH)"]`,
  `entry_posts=0`, `reconcile=OK` → `filled == 0 ≠ 1`.

**Doğum noktası:** `28327af` "elle kurulan LiveCanary'lere (loops/
outage/total_halt) açık grant_entry_auth eklenir (make_canary dışı
yollar)" — ama `test_multiprocess_two_slot_atomicity_20261202.py`'nin
`_make_child_canary`'sine grant EKLENMEDİ (dosyanın tek commit'i
`0c0fe8c`; 5.5 zinciri dokunmamış). Üretim davranışı kasıtlı ve DOĞRU
(restart sonrası eski grant geçersiz — R2 süreç-örneği bağlaması;
yetkilendirme başka sürecin grant'ini KULLANAMAZ). Kusur TEST
fixture'ındadır. Ayrıca önceki oturumun "sandbox/çevre şüphesi"
çürütüldü: fork + Barrier + sonuç dosyaları sorunsuz çalıştı, çocuklar
mutabakatı OK üretti; başarısızlık deterministik yetki kontrolüdür,
ortam değil.

---

## 4. HİPOTEZ DEĞERLENDİRMESİ

Operatör hipotezi: *"authorization / ENTRY_PAUSE varsayılanları
testlerde girişleri bloke ediyor… gerçek bir kusur değil."*

**Sonuç: KISMEN DOĞRULANDI.**

- **#9–#11 için DOĞRULANDI (özü):** girişleri bloke eden canlı emir
  güvenliği fail-closed varsayanıdır — küresel giriş yetkilendirmesi.
  ANCAK mekanizma hipotezden farklı: ENTRY_PAUSE DEĞİL (kapı vektöründe
  `ENTRY_PAUSE_CLEAR: PASS`), yetki de "varsayılan OFF" değil —
  fixture grant VERİLMİŞTİR ama `INSTANCE_MISMATCH` (grant süreç-örneğine
  bağlı, çocuklar yeni örnek) nedeniyle çocuklarda geçersizdir.
- **#1–#4 için ÇÜRÜTÜLDÜ:** yetki ve pause sorunsuz (grant mevcut,
  `test_brain_primary` aynı desenle geçiyor); blok beyin ADAPTÖRÜNDEKİ
  R8 gelecek-saat fail-closed kontrolüdür (`BA_CLOCK_FUTURE`) — test
  fixture'ı beyin kayıtlarını tick saatinden ~16.7 gün İLERİ tarihlidir.
- **#5–#8 için ÇÜRÜTÜLDÜ:** canlı emir güvenlik varsayılanlarıyla hiçbir
  ilgisi yok; birim-düzey maliyet muhasebesi semantiği test borcu
  (Görev 9 tek-düşürme vs eski çifte-düşürme beklentisi).
- **"Gerçek bir kusur değil" kısmı:** 11'in ÜÇ grubunda da üretim
  davranışı KASITLI ve doğru (fail-closed güvenlik / bilinçli maliyet
  semantiği); kırmızılıklar TEST tarafında doğdu. ANCAK iki nüans:
  (a) #9–#11 testi, cap=2 süreçler-arası atomiklik SÖZLEŞMESİNİN kanıt
  testidir — yetki bloğu testin amacını (yarış/atomiklik) tamamen
  gölgeliyor; canlı emir yetkisi açılmadan önce ONARILMASI zorunludur
  (önceki denetimle aynı duruş). (b) #1–#4 de sıralama sözleşmesinin
  kabul kanıtlarıdır; onarılmadan "sıralama düzeltmesi kanıtlanmış"
  sayılamaz.

---

## 5. COSTGATE BAYAT TESTLERİ (Talimat D: güncelleme önerisi)

Değişen üretim davranışı: `0c0fe8c` (Görev 8/9, 2026-12-02) —
`net_edge_pct` artık NET_OF_COSTS tabanında TEK düşürme yapar
(`canary_brain.py:342-367`): kalibrasyon beklentisi zaten maliyet
SONRASIdır; yalnız sembol maliyetinin gömülü varsayımı AŞAN kısmı
(`excess = costs − embedded`, `embedded` = :328-339) bir kez düşülür,
`excess < 0` geri EKLENMEZ. 5.1 testleri (`8086cdd` semantiği:
`net = gross − costs`) bu sözleşmeden önce yazıldı; `153afb6`
birleşmesinde kırmızıya döndüler. NaN/inf fail-closed düzeltmesi
(Aşama 5.1'in asıl düzeltmesi) testleriyle birlikte GEÇİYOR —
güncellenmesi gereken yalnızca eski çifte-düşürme beklentileridir:

| Test | Güncelleme yönü |
|---|---|
| `test_r1_r2_return_below_costs_red` | Fixture'ı yeni sözleşme altında gerçekten RED üretecek şekilde güçlendir: `excess > gross` gerekir → örn. `lastFundingRate="0.0003"` (fund_bar %0.015/bar → costs ≈ 2.593, excess ≈ 1.622 > 0.989 → net ≈ −0.63 → REJECTED + `BR_COSTS_EXCEED_EXPECTED_EDGE`). Mevcut 0.0002 değeri yeni semantikte bilinçli CANDIDATE üretir. Alternatif: iddiayı "excess-in-red" sözleşmesine çevir. |
| `test_notes_absent_on_rejected` | Aynı fixture düzeltmesi; karar REJECTED olduğunda `notes == ()` iddiası aynen kalabilir. |
| `test_r9_huma_production_example_reproduced` | Beklenen net `0.018` → `0.989` (embedded == costs → excess = 0; karar CANDIDATE ve `expected_transaction_costs_pct = 0.971` iddiaları DEĞİŞMEDEN geçerli). Yorumdaki "net = 0.989 − 0.971" anlatısı eski semantiktir — yeni sözleşmeyle not düşülmeli. |
| `test_r11_double_cost_contract` | İddia yeni sözleşmeye çevrilmeli: `net == expectancy − round(max(0, costs − embedded), 4)` (tek-düşürme SÖZLEŞMESİ; `CALIBRATION_RETURN_BASIS == "NET_OF_COSTS"` iddiası zaten geçiyor). Test adı/metni "çifte düşürme sözleşmesi" ifadesini Görev 9 sonrası anlamda güncellemeli (bilinçli TEK düşürme). |

Ayrıca adlandırma borcu notu (önceki denetim Soru 8 ile tutarlı):
`expected_net_return_pct` üretimde "kalibrasyon-NET beklenti − aşan
maliyet"tir; "brüt − tüm maliyetler" DEĞİLDİR — güncellenen testlerde
bu `COST_BASIS_NOTE` şeffaflığıyla birlikte yazılmalı.

---

## 6. DÜZELTME ÖNERİLERİ

**HİÇBİRİ UYGULANMADI — her biri AYRI OPERATÖR ONAYI GEREKTİRİR.**

1. **[AYRI ONAY] #1–#4 fixture saat uyumu:** test setup'ında
   FakeClock'u beyin kayıtlarının `NOW`'una ilerletmek (test_brain_primary'ın
   `28327af` sonrası deseni) YA DA kayıtları tick saatine tarihlemek.
   Üretim kodu DEĞİŞMEMELİ (R8 gelecek-saat reddi doğru fail-closed).
   Yön: TEST güncellemesi.
2. **[AYRI ONAY] #9–#11 çocuk grant:** `_make_child_canary` içinde her
   çocuk için `grant_entry_auth(lc)` çağırmak (28327af'ın loops/outage/
   total_halt dosyalarına uyguladığı desenin aynısı). Böylece yetki
   kapısı geçilir ve test ASIL amacına (3 süreç yarışı, TAM 1 FILLED,
   flock altında cap=2 atomikliği) döner. Üretim kodu DEĞİŞMEMELİ
   (INSTANCE_MISMATCH süreç-örneği bağlaması doğru güvenlik davranışı).
   Yön: TEST güncellemesi. Not: test onarıldığında atomiklik sözleşmesi
   yeniden KANITLANMIŞ olur — canlı emir yetkisi öncesi zorunlu adım.
3. **[AYRI ONAY] #5–#8 CostGate test güncellemeleri:** §5 tablosundaki
   dört güncelleme (fixture değeri + beklenen değerler + sözleşme
   metni). Üretim kodu DEĞİŞMEMELİ (Görev 9 tek-düşürme kasıtlı; replay
   muhasebesi CostGate'ten bağımsız — önceki denetim A1 kararı).
4. **[AYRI ONAY] (yan) README koşum kapsamı:** README'deki `python3 -m
   pytest -v` talimatı kök eski scriptler yüzünden toplamada kırılıyor;
   gerçek suit kapsamı (`tests/ tests_intelligence/ --ignore=tests/
   test_inc5_multiexec.py`) dokümante edilmeli. Yön: DOKÜMANTASYON.
5. **[AYRI ONAY] (yan) `tests/test_inc5_multiexec.py`:** import
   (`from test_inc5_review import …`) `tests/` paket yapısıyla uyumsuz;
   önceki oturumda ayrı koşumu zaten BEKLEMEDEydi. Suit kapsamı dışında
   tutulmaya devam edilebilir ya da import `tests.test_inc5_review`
   olarak düzeltilir (testin kendisi 5 test — 11'in parçası DEĞİL).
   Yön: TEST altyapısı.

---

## 7. ETİKET

**VERIFIED** — 11 başarısızlığın kimlikleri, ret mesajları ve kök
nedenleri koşusal kanıtla (tam suit + hedefli koşumlar + iki bağımsız
yeniden-üretim + baseline@153afb6 üzerinde birebir tekrar) doğrulandı;
hipotez değerlendirmesi kapı vektörü kanıtına dayanıyor. Tek açık nokta
(minör, sonucu etkilemiyor): 5.5 zincirinin ARA kompozisyonundaki
"1625/8" sayımının hangi 8'i içerdiği bu teşhiste açılmadı — 11'in
tamamının main@153afb6'da mevcut olduğu hem önceki oturumun baseline
koşumuyla hem bugünkü baseline yeniden-üretimiyle kanıtlı.

---

*Bu rapor salt-okunur teşhisle üretildi; depoda hiçbir dosya
değiştirilmedi (lossfix worktree `git status` temiz — yalnız önceden-var
izlenmeyen denetim raporu), hiçbir düzeltme uygulanmadı, ağ/gerçek
anahtar erişimi yapılmadı.*
