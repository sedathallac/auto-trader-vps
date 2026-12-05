# AŞAMA 5.5 RAPORU — BAĞIMSIZ ENTRY YETKİLENDİRME VE YÖN KİLİDİ GÜVENLİĞİ

**Tarih:** 2026-12-04/05 · **Dal:** `stage-5.5-entry-authorization` ·
**Base:** 2748702 (AŞAMA 5.4) · **Son commit:** 6760a69
**Kanıt etiketleri:** [T] test ile kanıtlandı · [R] kod incelemesi/ARAÇ çıktısıyla
kanıtlandı · VERIFIED / PARTIAL / INSUFFICIENT / NO EVIDENCE

---

## 1. Yönetici özeti

AŞAMA 5.5 tamamlandı. Futures canary'nin yeni pozisyon açma yetkisi
bağımsız, pozitif ve süreli bir operatör grant'ine bağlandı
(GLOBAL_ENTRY_AUTHORIZED); tüm ENTRY yolları tek bir exchange gönderim
geçidinde birleşti; EXIT, reduce-only, koruma ve acil çıkış bu yetkiye
bağımlı olmaktan çıkarıldı (aslında hiç olmadı — bağımsızlık korundu ve
testle sabitlendi).

Başarı ölçütü (§12): tek bir hata, yanlış komut, eski Brain kararı,
state bozulması veya zamanlama yarışı sonucunda sistemin izinsiz yeni
pozisyon açamayacağını kanıtlamak.

**Sonuç:**

- Zorunlu test bataryası T1–T24 + E1–E14: **90 test + 61 subtest,
  TAMAMI GEÇTİ** [T].
- Tam paket: **1625 passed / 8 skipped** = baseline 1535/8 + 90 yeni
  test; baseline'a göre **yeni başarısızlık YOK** [T].
- Emir çağrı siteleri: base'te 3 dağınık nokta → **tek zorunlu geçit**
  (`_submit_exchange_order`) [T, E6-AST].
- Ana depo çalışma ağacı başlangıç/bitiş hashleri **birebir eşleşti**;
  `/opt/futures-canary`'ye hiçbir erişim yapılmadı; ağ bağlantısı
  kurulmadı [R].

**Nihai hüküm: `READY_FOR_OPERATOR_REVIEW`** (bkz. bölüm 27 — 12/12
zorunlu şart karşılandı; tek eksik kalite kalemi flake8 kurulu değil →
INSUFFICIENT olarak raporlandı, 12 şarttan biri değil).

Üretim birleştirme, deploy ve gerçek giriş yetkilendirmesi operatörün
ayrı kararıdır. Bu raporda "üretime hazır" ifadesi kullanılmaz.

---

## 2. Komut çelişkileri

Çelişki bulunanmadı. Belirsizlik yorumları (en kısıtlayıcı güvenlik
yorumu seçildi):

1. **"Resting ENTRY iptali"** (R7) — görev hem "BU AŞAMADA Binance
   iptali YOK, yalnız kod politikası + mock test + runbook" diyor hem
   politika gerektiriyor. Yorum: iptal KODU yazıldı ve mock ile test
   edildi (opt-in `resting_entry_cancel_enabled`); canlı iptal
   koşulmadı. [VERIFIED]
2. **Tam paket koşu sayısı** — "baseline bir kez, değişiklik sonrası
   bir kez". Ara koşular (fixture senkronu sırasındaki teşhis koşuları)
   ayrıca yapıldı ve dosyalandı; RESMİ karşılaştırma koşuları:
   baseline (1535/8) ve nihai (1625/8). [VERIFIED]
3. **flake8** — kurulu değil; kurulum (pip) yasak → INSUFFICIENT
   raporlandı (bölüm 21). [INSUFFICIENT]

---

## 3. Depo keşfi ve commit zinciri

Worktree: `/home/reisfurkan/canary-stage55-worktree`, dal
`stage-5.5-entry-authorization` @ 2748702'den branşlandı.

Doğrulanan zincir (AŞAMA 5.1→5.4): 624fd3b → 8086cdd → 46049c9 →
c1890e8 → 2748702. [VERIFIED, R]

Bu aşamanın commit'leri (`5.5:` önekli, küçük mantıksal parçalar):

| Commit | İçerik |
|---|---|
| 87ec9f1 | canary_entry_auth modülü (R2/R4/R6/R10–R14) |
| a14de30 | canary_live entegrasyonu (R2/R3/R5/R7/R8) |
| bb9abd9 | operatör CLI entry-auth status/grant/revoke (R9) |
| 28327af | R8 beyin tazeliği + test fixture saat/grant uyumu |
| 6760a69 | T1–T24 + E1–E14 test bataryası |

Hiçbir push/merge/rebase/amend/reset/clean/gc yapılmadı; 5.1–5.4
commit'lerine dokunulmadı. [VERIFIED, R — git log]

---

## 4. Ön kontrol, araçlar ve baseline

- **Guard (FAZ 0, E14):** `sys.addaudithook` — dış ağ (loopback hariç)
  RuntimeError; `/opt/futures-canary` open/sqlite3.connect/os.open
  RuntimeError; `sys._canary55_test_guard = True`. Koşu katmanı
  `run_guarded.sh`: bash ön kontrol (BINANCE_KEY/SECRET varsa exit 99)
  + `env -i` beyaz liste + `PYTHONPATH=/tmp/canary-stage55/guard`.
  [VERIFIED, T — E14 testleri + guard geliştirme koşuları
  (baseline_run0/run1) dosyalandı]
- **Araçlar:** ruff 0.17.4, bandit 1.9.4, mypy 2.4.1, py_compile OK;
  **flake8 KURULU DEĞİL** (kurulum yasak → INSUFFICIENT).
- **Python:** `/home/reisfurkan/.local/share/bot-tooling/venv/bin/python3`
- **Baseline (guard altında, değişiklik öncesi):**
  **1535 passed / 8 skipped** (`baseline_test_output.txt`).
- Guard geliştirme süreçi: run0 (guard'sız → 5 hatalı fail, geçersiz),
  run1 (AF_UNIX hatası → 1 fail), düzeltme → geçerli baseline.
  [VERIFIED, R]

---

## 5. Eski kapı mimarisi ve envanter (FAZ 1)

Base (2748702) giriş zinciri: `try_entry` → sinyal/brainsig dedup →
`_entry_blockers` (feed/mutabakat/mark/drift) + durum kapıları
(entry_paused, dir_enabled_*, halt/rm.status) → boyutlama → entry-gate
flock → `_final_entry_gate` → `rm.check_order` (hesap risk kapısı) →
INTENT kaydı → exchange POST.

| # | Kapı | Base'te değerlendirme yeri | Not |
|---|---|---|---|
| 1 | entry_paused | try_entry | flag; eksik = 0 |
| 2 | dir_enabled_long/short | try_entry (yalnız QUALITY) | FLIP_ONLY'da yok |
| 3 | halt_state + rm.status | try_entry | `or HALT_ACTIVE` varsayımı |
| 4 | T0/barslama kapısı | try_entry (brain) | |
| 5 | brainsig/sig dedup | try_entry | yaşam döngüsü |
| 6 | _entry_blockers (feed/marks/drift/mutabakat) | try_entry | |
| 7 | hesap risk kapısı | rm.check_order | |
| 8 | boyutlama/sermaye | try_entry | |
| 9 | _final_entry_gate | flock altında | |
| 10 | exchange POST | 3 ayrı çağrı sitesi | bkz. bölüm 6 |

**Eksikler (5.5'in gerekçesi):** (a) kapılar KISA DEVRE ediyordu —
İLK RED'de diğerleri değerlendirilmiyordu; (b) pozitif yetki YOKTU —
pause kaldırılmış + kilitler açılmış bir sistemde hiçbir bağımsız
"anahtar" kalmıyordu; (c) değer yorumları katı değildi (ör. boş
halt_state `or` ile varsayılıyordu). [VERIFIED, R]

---

## 6. Bütün emir çağrı siteleri

AST taraması (`self.exchange.new_order` / `new_algo_order`):

- **BASE 2748702 — 3 site:** try_entry (new_order @1970),
  _place_protection (new_algo_order @2567), _submit_exit (new_order
  @2826).
- **5.5 SONRASI — 2 site, İKİSİ DE `_submit_exchange_order` içinde**
  (@1876 new_algo_order, @1882 new_order).

Diğer üretim modülleri (canary_control, canary_runner, canary_exchange,
canary_account_adapter, canary_brain_adapter, canary_risk) emir
gönderemez — E6 AST testi ve elle grep. [VERIFIED, T+E6, R]

---

## 7. Bypass analizi

8 sorunun özeti (tam liste §6 görev metni):

1. Yeni emir çağrı noktası eklenebilir mi? → E6-AST testi KIRILIR
   (siteler `_submit_exchange_order` dışına çıkarsa test düşer). [T]
2. ENTRY çağıran etiketle ("intent=EXIT") sınıfı atlatır mı? →
   HAYIR: classify_order YALNIZ parametrelere bakar (E5). [T]
3. Config/env ile yetki açılır mı? → HAYIR: E6-AST `os.environ`/
   `getenv`/`CANARY_ENTRY_AUTH` yasak; yalnız grant satırı+HMAC+
   instance+TTL zinciri. [T]
4. Politika bayrağı yetkiyi atlatır mı? → HAYIR: FLIP_ONLY'da yön
   kapısı muaflık alır ama GLOBAL_AUTH her politikada geçerli (E1). [T]
5. Eski grant restart sonrası geçerli mi? → HAYIR: instance mismatch
   (T11). [T]
6. revoke ile grant replay yarışır mı? → revoke marker'ı kazanır
   (E7/E9). [T]
7. Bozuk state fail-open üretir mi? → HAYIR: 15 çöp değerin tamamı RED
   (E2); boş halt_state artık varsayıma dönüşmez. [T]
8. EXIT yolları yetkiye bağımlı mı? → HAYIR (E3: patlayan depo stub'ı
   altında REDUCE/PROTECT/EMERGENCY çalışır). [T]

**Açık ENTRY bypass KALMADI.** [VERIFIED]

---

## 8. Tehdit modeli

**Korunan riskler (hepsi test kapsamında):** yanlış komutla toplu
giriş; pause kaldırma tek başına giriş açar; yön kilidi tek başına;
başlangıç varsayılanı (grant yok → OFF); bozuk/bayat state; eski/
duplicate Brain kararı; tek kapı kaldırma; yanlış etiketli emir;
eşzamanlılık/TOCTOU; grant replay; yetki kaydı tahrizi; restart sonrası
eski yetki. [VERIFIED, T]

**Korunmayanlar (rapor yükümlülüğü):** root/aynı OS kullanıcısının
bilinçli kötü niyeti (HMAC anahtarı ve DB aynı makinede — bu tehdit
modelinin dışı); borsa tarafı hataları (Binance'in kendi reddi/
doldurması); OS güvenliğini aşan saldırgan. Bu sınırlar 5.5'i etkilemez
— fail-closed varsayım bu tehditlerde de ENTRY kapalıdır.

---

## 9. Yeni güvenlik mimarisi

```
try_entry
  → dedup (brainsig yaşam döngüsü / sig:sembol:bar)
  → 4 durum kapısı KISA DEVRESİZ + strateji blocker'ları HER durumda
      (evaluate_state_gates — canary_entry_auth, R2)
  → boyutlama → entry-gate flock (canary_live.entry-gate ile ORTAK)
  → _final_entry_gate → rm.check_order → INTENT
  → _submit_exchange_order  ← TEK ZORUNLU GEÇİT (R3)
        classify_order (R4): PROTECT/REDUCE → serbest
                             ENTRY → _entry_submission_guard (R2/R5/R7)
                                      auth→pause→yön→HALT anlık YENİDEN okur
```

- **7 kapı:** ENTRY_PAUSE_CLEAR, GLOBAL_ENTRY_AUTHORIZED,
  DIRECTION_ENABLED, HALT_CLEAR, RISK_GATE_PASS, STRATEGY_GATE_PASS,
  FINAL_ENTRY_GATE_PASS. ENTRY = TAMAMI PASS (kısa devre YOK;
  `evaluate_entry_allowed` vektör uzunluğu ≥ 7 şarttır). [T, E1]
- **Yeni modül:** `canary_entry_auth.py` (R14 — güvenlik mantığı ayrı
  modülde; canary_live yalnız çağırır, auth tablolarına doğrudan
  dokunmaz — E6-AST). [T]
- Görev zinciriyle uyum: dedup → kapılar → blockers → sizing → final →
  INTENT → submission guard. Guard INTENT'TEN SONRA state'i YENİDEN
  okur (TOCTOU). [T, E7]

---

## 10. Emir sınıflandırma semantiği (R4)

`classify_order(order_type, reduce_only, close_position, algo)`:
- closePosition=true → PROTECT; reduceOnly=true → REDUCE;
- ikisi de yok/bilinmeyen → **ENTRY** (konservatif — one-way modda
  reduce-only olmayan emir exposure artırabilir veya ters çevirebilir).
- Çağıranın `intent` etiketi ASLA sınıf belirlemez (E5: "intent=EXIT"
  yalanı reduce_only'süz emri yine ENTRY sınıfına sokar → yetki ister).
- closePosition=false/None → PROTECT DEĞİL (parametrik doğruluk). [T, E5]

Tasarım kararı: ters çevirme (flip) = exposure artırma potansiyeli →
ENTRY sınıfı; borsa parametreleri sınıfın TEK kaynağı.

---

## 11. ENTRY/EXIT bağımsızlığı (R7)

- `_submit_exit` → reduce_only=True → REDUCE → guard'sız.
- `_place_protection` → STOP_MARKET closePosition=true → PROTECT →
  guard'sız (aynı TEK geçitten geçer ama sınıf muafiyetiyle).
- `initiate_risk_exit` (acil) → SAFE_EXIT → reduce-only → bağımsız.
- EXIT yolları entry-gate flock'una da bağımlı değildir (T21: flock
  tutulurken EXIT çalışır, ENTRY "kilidi meşgul" ile BLOCKED).
- Kanıt yöntemi: auth deposunu her çağrıda PATLATAN stub altında üç
  yolun da çalışması (E3) — çağrı olsaydı AssertionError düşerdi. [T]

---

## 12. Global authorization tasarımı (R6)

- `entry_auth_state` singleton tablosu: authorized/grant_id/nonce/
  operator/reason/issued_at/expires_at/process_instance/integrity_tag.
- **Varsayılan DAİMA OFF** (satır yok/DB bozuk/anahtar yok/tahriz →
  OFF; E11 ilk dağıtım).
- Grant şartları: operator+reason (boş değil), TTL ∈ [1, 7200] s,
  süreç örneği biliniyor (live_state:entry_auth_instance), şema+HMAC
  anahtarı üretilebilir, audit yazılabilir; hepsi flock + BEGIN
  IMMEDIATE altında atomik.
- HMAC-SHA256 (stdlib), anahtar `<db>.entry-auth.key` 0600, DB'den
  ayrı dosya.
- Yetkiyi ON yapabilen TEK fonksiyon `EntryAuthStore.grant`; üretim
  çağrıcısı YALNIZCA canary_control (operatör CLI) — E6-AST. [T]

---

## 13. Grant/revoke/TTL/replay davranışı

- **TTL:** bitişten 1 sn önce AÇIK, tam bitiş anı KAPALI (TTL_EXPIRED),
  1 sn sonra KAPALI (T10/E8). Cap 7200 s yalnız grant'ta uygulanır —
  status() cap denetlemez (test fixture'ı 400 günlük satır yazar;
  üretimde grant dışında satır üretemez — E6-AST).
- **Restart:** grant süreç örneğine bağlı; uyuşmazlık →
  INSTANCE_MISMATCH (T11). Örnek = "{boot_ms}:{pid}".
- **Saat güvenliği:** issued_at gelecekte / now << issued_at →
  CLOCK_SKEW (tolerans ±300 s; E8).
- **Replay:** revoke sonrası eski grant satırı geri yazılsa bile iptal
  marker'ı KAZANIR (E9). Grant nonce'u tekil; brainsig defteri
  restart-dayanıklı (SQLite kalıcı anahtar).
- **Revoke asimetrisi:** DB kilitli/yazılamaz → bağımsız marker
  dosyası (`<db>.entry-auth.revoke`, tmp+rename+fsync, 0600);
  status() marker'ı İLK okur. DB yazılamaz (chmod 0444) durumunda
  revoke marker-only kanalıyla başarılı (E9). [T]

---

## 14. Integrity ve audit (R10)

- `entry_auth_audit` append-only; `no_update`/`no_delete` trigger'ları
  RAISE(ABORT) (E9).
- Hash zinciri: `_audit_hash(prev_hash, ts, action, grant_id,
  new_value_json, result)` — SHA-256, prev_hash zincirleme.
  **Bu oturumda bulunan ve düzeltilen üretim hatası:** hash Python
  `repr`'i üzerinden hesaplanıp DB'ye `json.dumps` yazılıyordu →
  verify_chain HER satırda uyuşmazlık üretiyordu. Düzeltme: hash DB'ye
  YAZILAN json serileştirmesi üzerinden hesaplanır. Kanıt: GRANT+
  decision+REVOKE zinciri doğrulandı. [VERIFIED, T]
- Grant satırı tahrizi → INTEGRITY_FAIL; HMAC etiket değişimi →
  INTEGRITY_FAIL; anahtar silinmesi → KEY_MISSING (hepsi OFF).
- Audit yazılamazsa grant AÇILMAZ, durum değişmez (fail-closed).
- `audit_decision`: karar kayıtları best-effort (ENTRY güvenliğine
  girmeyen telemetri; hata kararı değiştirmez — tasarım kararı).
- **Bilinen sınır:** hash `operator`/`reason` sütunlarını KAPSAMAZ
  (yetki veren alanlar state satırında HMAC ile korunur; audit
  zinciri karar alanlarını kapsar). Operatör/Reason metninin audit
  tahrizine karşı zincir koruması YOK — bölüm 24'te listelendi. [R]

---

## 15. TOCTOU ve eşzamanlılık (R11)

- Paylaşılan DB cursor YOK (her okuma kendi bağlantısı, mode=ro).
- Yazma yolları: ortak flock + BEGIN IMMEDIATE.
- **Karar-sonrası yarış:** guard, gönderim ANINDA auth/pause/yön/HALT
  state'ini YENİDEN okur — karar anından sonra basılan pause/revoke
  emri GÖNDERMEZ (E7). [T]
- **Kilit altında revoke:** giriş zinciri flock'u tutarken revoke
  timeout'la marker-only yazılır; sonraki ENTRY RED (revoke beklemek
  zorunda değil — kazanır). [T]
- **Thread yarışı:** 2 iş parçacığı × 20 grant/revoke — status() asla
  exception üretmez, satır hep well-formed, zincir sağlam. [T]

---

## 16. Brain karar tazeliği (R8)

- `decision_id = "BR{bar_open}:{symbol}:{direction}"`; brainsig kalıcı
  anahtar; tüketim yaşam döngüsü (RESERVED-INTENT/SUBMITTED/UNKNOWN/
  FILLED/PERMANENT_REJECT = tüketilmiş; RETRYABLE_BLOCK = yeniden
  değerlendirilebilir).
- **Yeni (R8):** döngü ts'si gelecekte → BA_CLOCK_FUTURE, aday YOK;
  KAYIT ts'si gelecekte olan adaylar döngü taze olsa bile ELENİR.
- Restart sonrası tüketilmiş karar tekrar oynatılamaz (E13 — kalıcı
  defter). Duplicate → DUPLICATE_BRAIN_DECISION (T12). [T]

---

## 17. Resting ENTRY iptal politikası (R7)

`_resting_entry_policy`: auth OFF veya pause iken kind=ENTRY ve status
IN (INTENT, SUBMITTED, UNKNOWN, PARTIALLY_FILLED) emirler:
- Varsayılan: YALNIZ görünür alarm (`ENTRY_RESTING_POLICY` eventi).
- İptal YALNIZ operatör açık bayrağıyla (`live_state:
  resting_entry_cancel_enabled` TAM OLARAK '1').
- PROTECT emirleri ASLA iptal edilmez; partial dolan kısım korunur.
- İptal teyidi yoksa (UnknownResult/BinanceApiError) → giriş kapısı
  kapalı kalır + `ENTRY_RESTING_CANCEL_UNCONFIRMED` alarmı.
- **Bu aşamada Binance'e iptal KOŞULMADI** (mock/FakeExchange ile
  test: E10). [T]

---

## 18. CLI komut tasarımı (R9)

`canary_control.py entry-auth {status|grant|revoke}` — pause/yön/
grant AYRI komutlar (toplu açma yolu yok; E12):

- **status:** salt-okunur birleşik görünüm; borsa API'si çağrılmaz.
- **grant:** `--reason` + `--ttl` ZORUNLU; açık onay dizesi
  `GRANT <instance> EXPIRES <UTC>` (çalışma zamanında hesaplanır);
  etkileşimsiz/yanlış dize → rc 3 (EXIT_USAGE), durum DEĞİŞMEZ.
  TTL cap aşımı → grant RED.
- **revoke:** `--reason` ZORUNLU; kanal raporu (db+marker /
  marker-only / marker-lock-timeout).
- Audit operator alanı `cli:pid=<pid>@<host>` — OS kullanıcı/oturum
  izlenebilirliği. [T, E12]

---

## 19. R1–R14 izlenebilirlik matrisi

Batarya içinde `R_MATRIX` sabiti + `TestTraceabilityMatrix` testi
(her R en az bir T/E'ye bağlı; bölüm 20 tablosuyla çapraz kontrol):

| Gereksinim | Test kanıtı |
|---|---|
| R1 envanter | FAZ 1 (bölüm 5) + TestOperatorScenarios |
| R2 7-kapı kısa devresiz | TestTruthTable (128 komb. × 2 yön) |
| R3 tek gönderim geçidi | TestConcurrency + E6-AST + T21 |
| R4 parametrik sınıflandırma | TestOrderClassification + E5 |
| R5 yön kilidi pozisyon yönüne | E4 (test_e4_*) |
| R6 pozitif yetki tasarımı | TestStoreGrantRevoke + TestCLI |
| R7 EXIT bağımsızlığı | TestExitIndependence (T17–T21, E3) |
| R8 brain tazeliği | TestBrainDecisions + E8 saat testleri |
| R9 CLI | TestCLI (E12, T23) |
| R10 audit/integrity | TestStoreIntegrity + T22 |
| R11 eşzamanlılık | TestConcurrency (thread yarışı) |
| R12 ilk dağıtım | TestStoreFirstDeploy + E11 izole kanıt |
| R13 katı parser | TestStrictFlagParser + E2 enjeksiyon |
| R14 ayrı modül | TestStaticBypass (AST) |

[VERIFIED, T]

---

## 20. T1–T24 ve E1–E14 testleri

`tests/test_entry_auth_5_5_20261204.py` — **90 test + 61 subtest,
TAMAMI GEÇTİ** (guard altında; E14 setUpModule guard yoksa oturumu
durdurur).

| Grup | Testler | Durum |
|---|---|---|
| T1–T7 | pause/auth/yön/halt/durum senaryoları | GEÇTİ |
| T8, T10, T11 | state yok→OFF, TTL sınırları, restart | GEÇTİ |
| T9 | bozuk auth DB → DB_ERROR RED | GEÇTİ |
| T12, T24 | duplicate/eski Brain kararı | GEÇTİ |
| T13, T14 | resume yetki vermez; yön izolasyonu | GEÇTİ |
| T15, T16 | HALT ve risk kapısı engeli | GEÇTİ |
| T17–T21 | EXIT/reduce/stop/emergency/eşzamanlılık | GEÇTİ |
| T22, T23 | audit kaydı; yetkisiz CLI grant reddi | GEÇTİ |
| E1 | 2^7 kombinasyon × 2 yön, kısa devre yok | GEÇTİ |
| E2 | 15 çöp değer + depo exception/None → RED; EXIT/döngü etkilenmez | GEÇTİ |
| E3 | REDUCE/PROTECT/EMERGENCY depoya dokunmaz | GEÇTİ |
| E4 | yön semantiği (pozisyon yönü; flip=ENTRY) | GEÇTİ |
| E5 | parametrik sınıflandırma + etiket yalanı | GEÇTİ |
| E6 | AST: tek geçit; grant yalnız CLI; env yolu yok | GEÇTİ |
| E7 | TOCTOU; kilit altında revoke; thread yarışı | GEÇTİ |
| E8 | TTL ±1 sn; gelecek issued_at; sıçramalar | GEÇTİ |
| E9 | tahriz; trigger'lar; marker fallback; replay | GEÇTİ |
| E10 | slot sızmaz; resting opt-in; PROTECT korunur | GEÇTİ |
| E11 | ilk dağıtım OFF; idempotent; startup grant üretmez; **eski kod yeni şemayla çalışır** (izole kanıt: `/tmp/canary-stage55/e11_old_code_new_schema.py` → E11-OK) | GEÇTİ |
| E12 | CLI rc'ler; onay dizesi; TTL cap; tek-state; audit operator | GEÇTİ |
| E13 | decision_id/stale/duplicate/restart replay/yanlış model | GEÇTİ |
| E14 | guard: /opt, dış ağ, anahtar yok, alt süreç kalıtımı; loopback serbest | GEÇTİ |

[VERIFIED, T]

---

## 21. Tam test ve kalite sonuçları

| Kapı | Sonuç | Kanıt dosyası |
|---|---|---|
| Baseline (öncesi) | 1535 passed / 8 skipped | baseline_test_output.txt |
| Fixture senkronu sonrası (ara) | 1535 / 8 | full_suite_after_fixture_sync.txt |
| Bataryalı tam paket (ara) | 1625 / 8 | full_suite_after_5_5.txt |
| **NİHAİ (commit 6760a69)** | **1625 passed / 8 skipped** (tam paket) + **90/90 batarya** | full_suite_final_5_5.txt, battery_final_5_5.txt |
| py_compile (13 dosya) | OK | py_compile_5_5.txt |
| ruff | 150 bulgu — mevcut dosyalarda net +2 (canary_live BLE001, dosyanın 13 mevcut deyimiyle uyumlu); yeni dosyalarda 45 stil bulgusu (Optional→X|None, import sırası); repo'da ruff yapılandırması yok, base de aynı kurallarla flag'li (base 65) | ruff_5_5.txt, ruff_per_file_5_5.txt |
| bandit | 5 bulgu: High 0; B105 'PASS' sabiti (yanlış pozitif), B110 ×2 (revoke fallback best-effort cleanup — kasıtlı), B608 ×2 canary_live (parametreli f-string SQL, base'te de var) | bandit_5_5.txt |
| mypy | canary_entry_auth: 0 hata; canary_brain_adapter: 0 hata (base 10 → 0); canary_live: 19 (base 26 — DÜŞÜŞ) | mypy_5_5.txt |
| flake8 | **KURULU DEĞİL → INSUFFICIENT** (kurulum yasak) | flake8_5_5.txt |
| git diff --check | Temiz | git_diff_check_5_5.txt |

Baseline ayrımı: 1625 = 1535 + 90 yeni test; yeni başarısızlık YOK.
[VERIFIED, T+R] — flake8 hariç.

---

## 22. Değişen dosyalar ve tam Git diff

Değişen 13 dosya (bkz. bölüm 23 stat); tam diff:
`/tmp/canary-stage55/full_diff_5_5.diff` (3253 satır; SHA256 bölüm 23).

Üretim: canary_entry_auth.py (YENİ, 798 satır), canary_live.py (+298/−9),
canary_control.py (+169/−1), canary_brain_adapter.py (+27).
Test: batarya (YENİ, 1457 satır) + 9 fixture/uyum dosyası.

---

## 23. diff --stat ve SHA256

```
 canary_brain_adapter.py                            |   27 +-
 canary_control.py                                  |  170 ++-
 canary_entry_auth.py                               |  798 +++++++++++
 canary_live.py                                      |  307 +++-
 tests/blok28_1_fake.py                              |   63 +-
 tests/test_blok28_1_loops.py                        |    2 +
 tests/test_blok28_1_outage.py                       |    2 +
 tests/test_blok28_1_total_halt.py                   |    2 +
 tests/test_brain_primary.py                         |   63 +-
 tests/test_entry_auth_5_5_20261204.py               | 1457 ++++++++++
 tests/test_master_universe_e2e.py                   |     4 +-
 ...t_stage3_brain_identity_idempotency_20261128.py |     8 +-
 tests/test_stage5_sizing_stop_risk_20261128.py      |     4 +-
 13 files changed, 2874 insertions(+), 33 deletions(-)
```

Dosya SHA256'leri: `changed_files_sha256_5_5.txt` (worktree'deki
son haller). Commit'ler: 87ec9f1 → a14de30 → bb9abd9 → 28327af →
6760a69.

---

## 24. Kalan güvenlik açıkları ve sınırlar

1. **Audit zinciri operator/reason sütunlarını kapsamaz** (bölüm 14) —
   yetki VEREN alanlar state satırında HMAC'li; audit metinleri
   tahrizde zincir alarmı vermez. Kritik değil; izlenebilirlik amaçlı.
2. **flake8 çalıştırılamadı** (kurulu değil, kurulum yasak) →
   INSUFFICIENT.
3. **Resting ENTRY iptali canlıda KOŞULMADI** (tasarım+mock;
   runbook m.13 operatör prosedürü).
4. **HMAC anahtarı DB ile aynı makinede** — root/OS kullanıcı tehdidi
   model dışı (bölüm 8).
5. ruff: canary_live'e +2 BLE001 (fail-closed except Exception —
   dosyanın mevcut deyimi); yeni dosyalarda stil bulguları repo
   stilinde.
6. **Rollback dürüstlüğü** — bölüm 26.

Bu maddelerin hiçbiri açık ENTRY bypass değildir.

---

## 25. Runbook (YALNIZ TASARIM — hiçbir komut uygulanmadı)

Genel sözleşme: pause / yön / grant AYRI komutlar; her komut tek state
değiştirir; grant etkileşimsiz RED'dir. Tüm komutlarda `--db`
alt komuttan SONRA verilir (argparse parents davranışı).

### m.1 Birleştirme ve sürüm kararı
- **Amaç:** 5.5 dalını üretime alma kararı.
- **Ön koşul:** bu raporun operatör onayı; canary servisinin durduğu
  pencere.
- **Komut taslağı:** `git merge stage-5.5-entry-authorization`
  (operatör; bu görevde yapılmaz).
- **Beklenen çıktı:** fast-forward/merge commit; test süiti yeşil.
- **Doğrulama:** tam paket koşusu.
- **Geri dönüş:** bölüm 26.

### m.2 Migration
- **Amaç:** auth tablolarının ilk kurulumu.
- **Ön koşul:** yeni kod dağıtılmış.
- **Komut taslağı:** — (otomatik: LiveCanary/EntryAuthStore
  ensure_schema; additive + idempotent).
- **Beklenen çıktı:** entry_auth_state/entry_auth_audit tabloları;
  GRANT satırı YOK.
- **Doğrulama:** `entry-auth status` → GLOBAL_ENTRY_AUTHORIZED KAPALI
  (OFF_DEFAULT).
- **Geri dönüş:** tablolar bırakılabilir (E11 kanıtı: eski kod yeni
  şemayla çalışır).

### m.3 Deploy sonrası status doğrulaması
- **Amaç:** sistem sağlığı.
- **Komut:** `canary_control.py entry-auth status --db <db>`.
- **Beklenen:** süreç örneği görünür; audit zinciri DOĞRULANDI.
- **Doğrulama:** rm_status ACTIVE; kapılar tek görünümde.
- **Geri dönüş:** anormal durumda m.12.

### m.4 Global authorization OFF doğrulaması
- **Amaç:** varsayılanın kapalı olduğu kanıtı.
- **Komut:** `entry-auth status`.
- **Beklenen:** `GLOBAL_ENTRY_AUTHORIZED: KAPALI (code=OFF_DEFAULT)`.
- **Doğrulama:** marker yok; grant_id yok.

### m.5 ENTRY_PAUSE ON doğrulaması
- **Amaç:** ikinci bağımsız kapının kapalı olduğu.
- **Komut:** `canary_control.py status --db <db>`.
- **Beklenen:** `entry_paused: 1 (YENİ GİRİŞLER DURDURULDU)`.

### m.6 Pause kaldırma
- **Amaç:** girişleri (yalnız pause yönünden) serbest bırakma.
- **Komut:** `canary_control.py resume --reason <gerekçe> --by <operatör> --db <db>`.
- **Beklenen:** entry_paused 0; **yetki DEĞİŞMEZ** (T13).
- **Doğrulama:** entry-auth status → yetki hâlâ KAPALI.

### m.7 Long direction değişikliği
- **Komut:** `canary_control.py direction long --enable/--disable ...`.
- **Beklenen:** yalnız dir_enabled_long değişir (T14).
- **Doğrulama:** status → LONG/SHORT satırı.

### m.8 Short direction değişikliği
- m.7'nin aynısı, short için.

### m.9 Global grant oluşturma
- **Amaç:** yeni girişlere pozitif yetki (TTL'li).
- **Ön koşul:** runner AYAKTA (süreç örneği okunabiliyor).
- **Komut:** önce status → dizeyi al; sonra
  `canary_control.py entry-auth grant --reason <gerekçe> --ttl <s≤7200> --confirm "GRANT <instance> EXPIRES <UTC>" --db <db>`.
- **Beklenen:** rc 0; grant_id + bitiş + audit GRANT satırı.
- **Doğrulama:** status → AÇIK; kalan süre görünür.
- **Geri dönüş:** m.11 revoke.

### m.10 TTL kontrolü
- **Komut:** `entry-auth status`.
- **Beklenen:** bitiş + kalan s; dolarsa TTL_EXPIRED → KAPALI.
- **Not:** grant'i hatırlatma/uzatma YOK — yeni grant yeni karardır.

### m.11 Revoke
- **Komut:** `canary_control.py entry-auth revoke --reason <gerekçe> --db <db>`.
- **Beklenen:** rc 0; kanal raporu (db+marker en sağlıklısı);
  status → KAPALI (REVOKED).
- **Acil:** DB yazılamıyorsa marker-only kanal yine OFF yapar.

### m.12 Emergency kapatma
- **Amaç:** TÜM girişleri tek adımda kapatma.
- **Komut:** `entry-auth revoke` + `pause` (İKİ ayrı komut — bilinçli).
- **Beklenen:** iki bağımsız kapı RED; EXIT/koruma çalışmaya devam.
- **Doğrulama:** status + entry-auth status.

### m.13 Resting ENTRY iptal prosedürü
- **Ön koşul:** auth OFF veya pause; bekleyen ENTRY emirleri var.
- **Komut taslağı:** `live_state resting_entry_cancel_enabled = '1'`
  (açık bayrak; CLI/genel yol operatörce kararlaştırılır) → politika
  bir sonraki döngüde iptal dener → bayrak kapatılır.
- **Beklenen:** canceled listesi + live_orders CANCELED; teyitsizse
  ENTRY_RESTING_CANCEL_UNCONFIRMED alarmı ve giriş kapısı kapalı.
- **Doğrulama:** borsa openOrders + live_orders durumu.
- **Geri dönüş:** bayrak '0'; PROTECT asla etkilenmez.

### m.14 Gate RED histogramı ve izleme
- **Amaç:** ret nedenlerinin izlenmesi.
- **Kaynak:** her giriş kararı `gate_vector` (7 kapı × sonuç/raw/
  reason) + ENTRY_AUTH_BLOCKED/ENTRY_RESTING_POLICY olayları.
- **Doğrulama:** olay akışında RED kapı dağılımı; GLOBAL_AUTH RED'lerin
  kod dağılımı (OFF_DEFAULT/TTL_EXPIRED/INSTANCE_MISMATCH/...).

---

## 26. Rollback (dürüstlük)

**Yeni kod geri alınırsa yeni authorization mekanizması da KALKAR.**
Bu durumda **eski ENTRY_PAUSE tek başına kalır** — 5.5 öncesi koruma
düzeyine DÖNÜLÜR. Rollback hiçbir zaman "yeni güvenlik kapısı korunur"
şeklinde sunulamaz.

- Auth tabloları **additive** → rollback sonrası DB'de bırakılmaları
  GÜVENLİ (testle doğrulandı: eski kod 2748702, auth tabloları önceden
  kurulmuş DB üzerinde FILLED üretti —
  `/tmp/canary-stage55/e11_old_code_new_schema.py`, E11-OK).
- `<db>.entry-auth.key` ve `.revoke` marker dosyaları kalıntı olarak
  kalır — eski kod bunları okumaz; zararsız, silinebilir.
- Rollback öncesi öneri: ENTRY_PAUSE ON + yön kilitleri kapalı
  doğrulanmalı (eski kapı düzeyine gönüllü dönüş).

---

## 27. Operatör kararları (numaralı evet/hayır)

1. 5.5 dalı üretime birleştirilsin mi? (evet/hayır)
2. flake8 kurulumu ayrı bir bakım penceresinde yapılıp kalite kapısı
   tamamlansın mı? (evet/hayır)
3. Resting ENTRY iptal bayrağı (`resting_entry_cancel_enabled`) canlıda
   HİÇ açılmasın mı, yoksa acil prosedür (m.13) tanımlansın mı?
4. TTL cap 7200 s uygun mu, farklı üst sınır mı?
5. Audit zincirine operator/reason dahil edilsin mi (bölüm 24.1)?
6. Grant ömrü bitiminde operatöre bildirim kanalı eklensin mi (m.10
   hatırlatması otomatikleşsin mi)?
7. Ana depodaki (main) birikmiş değişiklikler (main_status_start)
   bu aşamadan bağımsız mı ele alınacak?

---

## 28. Başlangıç/bitiş ana depo durum karşılaştırması

Ana depo: `/home/reisfurkan/canary-finalize-20261203` (main @ 624fd3b).

| Kanıt | Başlangıç | Bitiş | Sonuç |
|---|---|---|---|
| `git status --short` SHA256 | 3a5c1b7c…48cb63 | 3a5c1b7c…48cb63 | **EŞİT** |
| `git diff --binary` SHA256 | 0133a5c4…83f41 | 0133a5c4…83f41 | **EŞİT** |

Ana depoya hiçbir yazma yapılmadı. `/opt/futures-canary`'ye hiçbir
erişim (okuma DAHİL) yapılmadı — guard + E14 testi. [VERIFIED, R+T]

---

## 29. Worktree ve dal bilgisi

- Worktree: `/home/reisfurkan/canary-stage55-worktree`
- Dal: `stage-5.5-entry-authorization` @ **6760a69** (base 2748702)
- Çalışma ağacı TEMİZ (tüm değişiklikler 5 commit'te).
- Push/merge YAPILMADI (operatör kararı bekleniyor).

---

## 30. Ham çıktıların /tmp/canary-stage55/ envanteri

| Dosya | İçerik |
|---|---|
| baseline_test_output.txt | baseline 1535/8 |
| baseline_run0/run1*.txt | guard geliştirme koşuları (geçersiz/ksmî) |
| full_suite_after_fixture_sync.txt | ara: fixture sonrası 1535/8 |
| full_suite_after_5_5.txt | ara: bataryalı 1625/8 |
| full_suite_final_5_5.txt | **NİHAİ tam paket 1625/8** |
| battery_final_5_5.txt | **NİHAİ batarya 90/90** |
| battery_run1–6.txt | batarya geliştirme koşuları |
| ruff_5_5.txt, ruff_per_file_5_5.txt | ruff bulguları + base karşılaştırma |
| bandit_5_5.txt | bandit raporu |
| mypy_5_5.txt | mypy raporları |
| py_compile_5_5.txt | 13 dosya OK |
| flake8_5_5.txt | kurulu değil (INSUFFICIENT) |
| git_diff_check_5_5.txt | temiz |
| full_diff_5_5.diff, diff_stat_5_5.txt, changed_files_sha256_5_5.txt | diff kanıtları |
| main_status_start/end.txt, main_diff_start/end.bin | §28 karşılaştırma |
| e11_old_code_new_schema.py | E11 izole kanıt (E11-OK) |
| guard/ + run_guarded.sh | test guard katmanı |
| base-repo/ | 2748702 salt-okunur kopyası (karşılaştırma) |
| SHA256-MANIFEST.txt | tüm envanterin özet manifesti |

---

## NİHAİ HÜKÜM

**`READY_FOR_OPERATOR_REVIEW`**

12/12 zorunlu şart karşılandı (bölüm 1 listesi; kanıtlar bölümler
19–21, 28). Tek kalite eksiği flake8 (INSUFFICIENT; şart listesinde
değil, bölüm 24'te raporlandı). Üretim birleştirme, deploy, gerçek
grant ve canlı iptal operatörün ayrı kararıdır. Görev sonunda DURULDU:
push/merge/deploy/restart/servis/global authorization/ENTRY_PAUSE/
yön kilidi/HALT/risk parametresi değişikliği/Binance bağlantısı/gerçek
emir yapılmadı.
