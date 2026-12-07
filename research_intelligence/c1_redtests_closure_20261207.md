# C1 KAPANIŞI — 11 KIRMIZI TESTİN KAPATILMASI (Talimat E §4)

Tarih: 2026-12-07 · Dal: `release/canary-live-readiness-20261207`
(781bc49 üzerinden) · Operatör talimatı: MASTER TALİMAT E §4.

Kurallar (bağlayıcı oldu): üretim kodu yanlış davranışa ZORLANMADI,
güvenlik varsayımı zayıflatılmadı, `__new__` bypass yok, gerçek
constructor'lar kullanıldı, mock yalnız dış servis sınırında
(FakeExchange). ÜÇ DÜZELTME DE TEST TARAFINDADIR — `git diff
781bc49..HEAD -- canary_*.py` BOŞTUR (kanıt: commit zinciri).

Kanıt koşumları (ham çıktı + exit code):
- ÖNCE (yeniden üretim): `~/canary-realdata-20261205/logs/
  c1_redtests_release_branch_before_20261207.log` —
  `11 failed, 27 passed, EXIT=1` (teşhis raporundaki imzalarla birebir).
- SONRA: `~/canary-realdata-20261205/logs/
  c1_redtests_release_branch_after_20261207.log` —
  `35 passed, 3 subtests passed, EXIT=0`.
- py_compile 3 dosyada OK; flake8 bu ortamda KURULU DEĞİL
  (INSUFFICIENT — 5.5'ten bilinen durum; CI bölümünde ele alındı).

## 1. Özet tablo (11 test → kök neden → düzeltme → commit)

| # | Test | Kök neden | Düzeltme (test tarafı) | Commit |
|---|---|---|---|---|
| 1-4 | `test_brain_candidate_ordering_20261202.py` TestCandidateOrdering ×4 | Beyin kayıtları `ts=NOW` ile yazılır, `_tick()` FakeClock≈T0'da çağırıyor → cycle_ts gelecekte → 5.5 R8 `BA_CLOCK_FUTURE` fail-closed reddi; adaylar hiç değerlendirilmedi (`evaluated=[]`) | `_tick()` yardımcısına `test_brain_primary._brain_tick` deseni: idempotent NOW'a ilerletme + mark/bookTicker/premium_index tazeleme | `b2c5c9c` |
| 5-8 | `test_costgate_5_1_20261204.py` ×4 (r1_r2, notes_absent, r9, r11) | Testler eski ÇİFT-düşürme semantiği (`net = gross − costs`) bekliyor; Görev 9 §4 TEK-düşürme (`net = gross − max(0, costs − embedded)`, `CALIBRATION_RETURN_BASIS=NET_OF_COSTS`, canary_brain.py:342-367) birleşmede geldi → birleşme-doğdu test borcu | r1/r2+notes: fixture rate 0.0002→0.0003 (gerçek RED üretir); r9: beklenen net 0.018→0.989 (embedded==costs→excess=0); r11: sözleşme iddiası tek-düşürmeye çevrildi | `428376b` |
| 9-11 | `test_multiprocess_two_slot_atomicity_20261202.py` SUBFAILED ×3 | Grant süreç-örneğine bağlı VE `entry_auth_state` SİNGLETON (tek satır; `grant_entry_auth` DELETE+INSERT). 3 çocuk kendi örneğine grant yazarsa yalnız SON yazan geçerli → diğerleri `INSTANCE_MISMATCH` (yetki kapısı testin amacını gölgeler) | `_make_child_canary` fixture'ı örnek kimliğini PAYLAŞTIRIR (sabit dize + `live_state` senkron); gerçek grant yolu + status() TAM doğrulama zinciri işletilir; ölçülen yeniden flock + `OPERATIONAL_POSITION_CAP` oldu | `9b7c460` |

## 2. Önceki hata → yeni çıktı (özet)

- **#1-#4 önce:** `Lists differ: [] != ['MMMUSDT','ZZZUSDT','AAAUSDT']`
  (4 FAILED) → **sonra:** 11/11 geçti (kalite sırası [MMM, ZZZ, AAA];
  cap retleri `OPERATIONAL_POSITION_CAP` + "dolu slot 2" görünür).
- **#5-#8 önce:** `'CANDIDATE' != 'REJECTED'` ve
  `0.989 != 0.018` → **sonra:** dosya 23/23 (RED senaryosu net=−0.633
  kesin değeriyle; HUMA net=0.989 = gross; r11 tek-düşürme sözleşmesi).
- **#9-#11 önce:** `AssertionError: 0 != 1` (3 SUBFAILED) → **sonra:**
  3 yinelemenin HER birinde TAM 1 FILLED + 2 BLOCKED(cap), toplam giriş
  POST=1, DB'de 2 rezervasyon — atomiklik sözleşmesi yeniden KANITLANDI.

## 3. Kök neden derinleştirmesi (teşhis ötesi bulgu)

Teşhis raporu (§6.2) #9-#11 için "çocuk başına grant_entry_auth"
öneriyordu. Uygulandığında YETERSİZ kaldı — koşulsal kanıt (debug
koşumu, /tmp/dbg_mp_race.py; sonuç dosyaları workdir'de):
- 3 çocuk kendi örneğine grant yazdı; singleton satırda yalnız SON
  yazan (LINKUSDT, pid 541896) geçerli kaldı:
  `grant row instance: '1735000060000:541896'`.
- Sonuç: 1 FILLED + 2 `GLOBAL_ENTRY_AUTHORIZED:yetki YOK
  (INSTANCE_MISMATCH)` — yetki kapısı slot yarışını TAMAMEN gölgedi.
- Neden: `entry_auth_state` şeması singleton (`WHERE singleton=1`,
  canary_entry_auth.py:450-456) + `grant_entry_auth`
  DELETE+INSERT (tests/blok28_1_fake.py:565-573) + grant
  süreç-örneği bağlaması (canary_entry_auth.py:532-536). Üretim
  tasarımı KASITLI: bir DB'de aynı anda TEK yetkili süreç.
- Çıkarım: 5.5 sonrası "3 yetkili süreç eşzamanlı yarışır" test
  önvarsayımı üretim sözleşmesiyle TEMELDEN uyumsuz. Testin amacı
  (flock + cap=2 atomikliği) için fixture örnek kimliğini paylaştırdı;
  yetki-instance sözleşmesi kendi testinde AYRICA ve DEĞİŞTİRİLMEDEN
  kanıtlı kalır (test_entry_auth_5_5_20261204.py:289-291,
  `EA_INSTANCE_MISMATCH`).

Güvenlik değerlendirmesi: paylaşılan-örnek fixture'ı YALNIZ test
kodundadır; üretimde eşdeğeri YOKTUR (E6 statik test deseni —
grant_entry_auth üretim modüllerinde geçmez) ve canlı yolda
`_process_instance` her süreçte `f"{now}:{pid}"` ile üretilmeye
devam eder (canary_live.py:670).

## 4. Etiket

**VERIFIED** — 11/11 kapatıldı; her grup ayrı commit'te; önce/sonra
koşum logları ve sha256'leri kayıtlı; tam paket final koşumu Talimat E
§13'te TEK SEFER yapılır (bu belge hedefli koşumlarla yetinir).
