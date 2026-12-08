# CANARY — KRİTİK RİSK, HATA VE EKSİKLİK TESPİTİ / ONARIM GÖREVİ RAPORU (2026-12-08)

Dal: `fix/p0-p1-audit-repair-20261208` (izole onarım dalı; başlangıç a7311b8)
Worktree: `~/canary-pointintime-20261206`
Bu rapor §7 formatındadır; her bulgu kanıt-zincirli (§6 10 adım).

---

## §0 YÖNETİCİ ÖZETİ

- **Dört kanıtlanmış yazılım kusuru** bulundu, yeniden üretildi (düzeltme
  öncesi 12 FAIL) ve izole dalda düzeltildi (sonrası 18/18 PASS):
  **R1** halt_state özelliği bozuk değerde gevşeme (P1, savunma-derinliği);
  **R2** istisna metinlerine imzalı URL sızması (P2, hijyen);
  **R3** rm.enforce/risk_tick hatalarının yutulması — risk-limit
  çıkışlarının sessiz devre dışı kalması (P1; HALT tetiği operatör
  bayrağıyla opt-in);
  **R4** read_entry_pause fail-open görünüm (P2).
- **§4F watchdog**: bağımsız `canary_watchdog.py` (UNARMED varsayılan,
  salt-okunur, sinyal YOK) + 35 test — C3 kapanış tasarımının izole
  uygulaması; üretimde etkinleştirilmedi.
- **§4H skip sınıflandırması**: 98 skip = 5 çevre + 90 E14-guard + 3
  opsiyonel veri; 90 yetkilendirme testi BU DALDA guard altında
  **90/90 PASS** — emir güvenliği testleri atlanmıyor, koşuluyor.
- **G (C4 sizing)**: 13/13 test; canlı hatta entegre DEĞİL — ayrı bulgu
  (GAP-1), dokümantasyon.
- **Bilinen engeller (görev §5) kapanmadı** — kod değişikliğiyle
  kapatılmış gibi GÖSTERİLMEDİ (aşağıda ayrı başlık).
- Karar: **CANLI İŞLEME HAZIR DEĞİL** (bu rapor vermez; §5 engelleri ve
  P0 secret istisnası açık).

---

## §1 BAŞLANGIÇ DURUMU (görev §3 — ham çıktılarla)

| Öğe | Değer |
|---|---|
| pwd | `/home/reisfurkan/canary-pointintime-20261206` (git worktree) |
| Dal @ başlangıç | `release/canary-live-readiness-20261207` @ a7311b8 (temiz ağaç) |
| Onarım dalı | `fix/p0-p1-audit-repair-20261208` (a7311b8'den) |
| main | `153afb65caa…` — DOKUNULMADI (61 commit geride; push/merge YOK) |
| Araçlar | Python 3.12.3; pytest 9.2.0; flake8 7.5.0; git 2.43.0; gitleaks 8.21.2 |
| Önceki CI durumu | TC018 @370e04d: CI_GATE EXIT 1 → RED yalnız G1 (629 baseline); G4 2026 passed/98 skipped/1 xfailed |
| Son rapor | CANARY_TALIMAT_F_REPORT_20261208.md (@a7311b8) |

Çevre tuhaflıkları: `BINANCE_KEY` shell ortamında set — tüm koşular
`env -u BINANCE_KEY -u BINANCE_SECRET -u BINANCE_API_KEY -u
BINANCE_API_SECRET` ile (değer OKUNMADI); `/usr/bin/python3` (numpy+pytest
user-site; venv'te numpy yok).

---

## §2 BULGULAR

### R1 — halt_state özelliği bozuk/boş değerde sessizce ACTIVE (P1)

- **Durum:** VERIFIED-FIXED-TESTED
- **Dosya/fonksiyon:** `canary_live.py:697-711` `LiveCanary.halt_state`
  (özellik); tüketenler: `_entry_blockers` (L1662), `_entry_submission_guard`
  (L2002), `_final_entry_gate` (L2469), `risk_tick` (L4377-4382).
- **Hata/risk:** `return self._get_state("halt_state") or HALT_ACTIVE` —
  `live_state.halt_state` değeri bozuk/boş dize ("") ise falsy → özellik
  `CANARY_ACTIVE` döndürür. Katı ham-okuma yalnız
  `_evaluate_state_gate_records`'te (L1959 `halt_state_raw=HALT_ACTIVE if
  hs is None else hs`) uygulanıyordu; diğer HALT kontrol noktaları gevşek
  özelliği kullanıyordu. HALT kapatılmış/devre dışı bir bot bozuk değerle
  "aktif" görünür.
- **Yeniden üretme:** `tests/test_p0_p1_repair_20261208.py::
  TestR1HaltStateStrict` — `_set_state("halt_state","")` sonrası özellik
  HALT_ACTIVE döndürüyor; `_final_entry_gate`/`_entry_submission_guard`
  engellemiyor.
- **Ham kanıt:** düzeltme öncesi koşum `repro_before_fix.log`: 3 R1 testi
  FAILED (12 FAIL / 6 PASS, exit 1).
- **Kök neden:** Python `or` kısa-devresi — "eksik anahtar" (None) ile
  "bozuk değer" ("") aynı falsy kovasına düşüyor; katı/ham ayrımı tek
  çağrı noktasına bırakılmış.
- **Düzeltme:** özellik yalnız None'da varsayılan döndürür: `HALT_ACTIVE
  if hs is None else hs` — bozuk değer OLDUĞU GİBİ döner → `!= HALT_ACTIVE`
  kontrolleri engeller. Meşru HALT_* değerlerinin tamamı dolu dizgi
  (HALT_STATES L189-196); davranış değişimi yalnız bozuk-değer yolunda,
  fail-closed yönünde.
- **Testler:** 5 test (geçiş + engelleme + guard + varsayılan + meşru
  değerler). Komut: `/usr/bin/python3 -m pytest
  tests/test_p0_p1_repair_20261208.py -q` → **18 passed, exit 0**
  (düzeltme sonrası tüm dosya).
- **Kalan risk:** yok (bilinen); boş-dize bozulmasını yazan bir üretim
  yolu yok — savunma-derinliği kapanışı.
- **Geri alma:** commit b6c1d8d revert.

### R2 — istisna metinlerine imzalı sorgu dizgisi sızması (P2, hijyen)

- **Durum:** VERIFIED-FIXED-TESTED
- **Dosya/fonksiyon:** `canary_exchange.py` — `UnknownResult.__init__`
  (L87-88) ve `_request_once` GET hatası (L210-211 → ~L226).
- **Hata/risk:** `requests.RequestException` metni isteğin TAM URL'sini
  taşır; imzalı isteklerde sorgu dizgisinde HMAC imzası vardır. Bu
  metinler `canary_live.py` L2389/L2531-2534 üzerinden `live_orders`
  tablosuna ve `live_orders.jsonl`e kalıcı yazılır. API anahtarı
  (header'da) ve sırr ASLA istisnada bulunmaz; imza `recvWindow=5000`
  sonrası replay işe yaramaz — kalıcı loglara yazılması hijyen
  sorunudur (log okuma erişimi olan herkes görebilir).
- **Yeniden üretme:** `TestR2ExceptionRedaction` — imzalı URL'li sahte
  `requests.RequestException` ile `UnknownResult` ve `_request_once`
  GET yolu; düzeltme öncesi metin `signature=` içeriyordu.
- **Ham kanıt:** repro_before_fix.log (2 R2 FAILED).
- **Kök neden:** istemci tarafında redaksiyon katmanı yoktu
  (`canary_account_adapter.redact()` aynı ilkeyi uyguluyordu; emir
  istemcisi yolu bağımsızdı).
- **Düzeltme:** `sanitize_exception_text()` — `'?'` sonrası sorgu
  dizgisi `[QUERY-REDACTED]` ile değiştirilir, tip adı ve yol korunur
  (izlenebilirlik kaybı yok). İki yükseltme noktasına uygulandı.
- **Testler:** 3 test (bilinmeyen-sonuç, GET yolu, anahtar-yok iddiası).
- **Kalan risk:** gövde metninde imza bulunabilir mi? — imza yalnız URL
  sorgu dizgisindedir; test imzalı-URL senaryosunu kapsar.
- **Geri alma:** commit b6c1d8d revert.

### R3 — koruma döngüsü hatalarının yutulması: risk-limit çıkışlarının sessiz devre dışı kalması (P1 — OPERATÖR ONAYI GEREKLİ kısım)

- **Durum:** VERIFIED-FIXED-TESTED (HALT tetiği opt-in; varsayılan davranış
  birebir korundu — davranış-değiştiren kısım ayrı işaretli)
- **Dosya/fonksiyon:** `canary_live.py` `risk_tick` enforce bloğu
  (L4368-4371 düzeltme öncesi), `run()` risk döngüsü yakalayıcıları
  (L5525-5540 düzeltme öncesi).
- **Hata/risk:** (a) `rm.enforce(now)` istisnası
  `actions=[{"action":"ENFORCE_ERROR",…}]` ile yutuluyordu: SAFE_EXIT
  (pozisyon −5) ve HALT (toplam −10) tetikleri O çevrimde çalışmaz;
  hata yalnız live_cycles.jsonl'e düşer (risk_events'te GÖRÜNMEZ).
  (b) `risk_tick`'in TAMAMI patlarsa (enforce'a ulaşamadan) döngü
  koşucu yaka düşürüp loglar ve devam eder — süreç ayakta görünürken
  koruma zinciri süresiz çalışmıyor olabilir. Kalıcı HALT durumu ve
  giriş kapıları DB'den okunmaya devam ettiği için YENİ GİRİŞ engelli
  kalır; açık pozisyonların zarar-limit ÇIKIŞLARI tetiklenmez.
- **Yeniden üretme:** `TestR3EnforceDegradation` — `rm.enforce`
  monkeypatch → RuntimeError; düzeltme öncesi risk_events'te ENFORCE_ERROR
  YOK, sayaç YOK.
- **Ham kanıt:** repro_before_fix.log (4 R3 FAILED).
- **Kök neden:** dayanıklılık-yönlü kapsama (`except Exception` + log) hata
  GÖRÜNÜRLÜĞÜ ve sürekli-bozulma sınıflandırması olmadan kullanılmış;
  "döngü yaşasın" tasarımı "koruma zinciri süresiz ölü" durumunu
  ayırt etmiyordu.
- **Düzeltme:** `_note_protection_loop_failure()` — (1) her hata
  risk_events'e görünür olay (ENFORCE_ERROR / RISK_TICK_FAIL),
  (2) ardışık hata sayacı kalıcı (`enforce_fail_consecutive` /
  `risk_tick_fail_consecutive`; başarıda sıfır), (3) **eşik (3 ardışık)
  aşımında kalıcı risk HALT yalnız operatör bayrağıyla**
  (`enforce_fail_halt_enabled` TAM OLARAK '1'; katı parser; varsayılan
  KAPALI → mevcut davranış birebir). Watchdog HEARTBEAT_STALE gözlemi
  (aşağıda R5) tam-tick-ölümü harici olarak kapsar.
- **Testler:** 6 test (görünürlük, sayaç, bayrak-kapalı-HALT-yok,
  bayrak-açık-eşik-HALT, başarı-sıfırlama, tam-tick yardımcısı).
- **Kalan risk:** sayaç yazımı da DB'ye bağlı — DB bozuksa HALT tetiği
  yazılamaz (hata yine jsonl'de görünür; süreç yönetimi operatör).
  **Bayrağın açılması risk-davranışı değiştirir → OPERATÖR KARARI.**
- **Geri alma:** commit b6c1d8d revert (bayrak zaten kapalı).

### R4 — read_entry_pause fail-open görünüm (P2)

- **Durum:** VERIFIED-FIXED-TESTED
- **Dosya/fonksiyon:** `canary_live.py` `read_entry_pause` (L511+),
  `canary_control.py` `_print_state` + cmd görünümleri.
- **Hata/risk:** live_state tablosu olmayan/okunamayan DB'de (boş sqlite
  dosyası, bozuk dosya) `entry_paused=False` ("duraklatılmamış")
  gösteriliyordu — operatör durum aracında fail-open GÖRÜNÜM. Karar yolu
  etkilenmez (katı parser + GLOBAL_AUTH fail-closed).
- **Yeniden üretme:** `TestR4ReadEntryPauseFailClosed` — boş DB ve çöp
  dosya senaryoları.
- **Ham kanıt:** repro_before_fix.log (3 R4 FAILED).
- **Kök neden:** `_read_state_value` sqlite hatasını None'a indirgiyor;
  "anahtar yok" (meşru varsayılan 0) ile "tablo okunamadı" ayrıştırması
  yoktu.
- **Düzeltme:** sqlite_master'da tablo varlığı/doğrulanabilirlik kontrolü;
  okunamıyorsa `entry_paused=None` + `error` alanı; canary_control
  görünümleri `BİLİNEMİYOR (DB okunamadı — fail-closed görünüm)`
  etiketiyle basar.
- **Testler:** 4 test (tablo-yok, çöp-dosya, normal-DB-değişmez,
  kontrol-görünümü).
- **Kalan risk:** yok (yalnız salt-okunur görünüm aracı).
- **Geri alma:** commit b6c1d8d revert.

### R5 — C3 watchdog'un KOD olarak yokluğu (P1; §4F talimatıyla izole geliştirme)

- **Durum:** VERIFIED-FIXED-TESTED (UNARMED; üretimde etkinleştirilmedi)
- **Dosya:** `canary_watchdog.py` (yeni, izole) +
  `tests/test_canary_watchdog_20261208.py`.
- **Hata/risk:** watchdog tasarımı (c3_watchdog_closure_20261208.md) mevcut
  değildi: süreç ölümü, süreç-ayakta-ama-döngüler-ölü (R3 senaryosu),
  defter↔borsa drift algılama ve kalıcı durum makinesi YOKTU; worker_lease_ts
  yalnız açılışta yazılıyor (tazelik sinyali olamaz — kanıtlandı).
- **Düzeltme (izole modül):** mode=ro bot DB erişimi (yazma testle
  REDDEDİLİYOR); /proc süreç liveness; stepSize-kuantalanmış mutabakat
  (|Δq|>step/2 drift; yön toleranssız; filtre bilinmiyorsa tam eşitlik +
  bayrak — fail-closed); HEARTBEAT_STALE (live_cycles.jsonl son kayıt
  tazeliği); kendi durum makinesi (terminal çıkış yalnız operatör);
  ARMED = operatör onay dizgisi + pozitif limitler; **SİNYAL GÖNDERMEZ**
  (statik testle kanıt: os.kill/SIGKILL/subprocess YOK); REST YOK (borsa
  pozisyonlarını çağıran sağlar — v1).
- **Testler:** 35/35 PASS (exit 0). Komut: `/usr/bin/python3 -m pytest
  tests/test_canary_watchdog_20261208.py -q`.
- **Kalan risk:** v1 REST içermez (borsa tarafı beslemesi operatör/araç);
  ARMED geçişi + risk limitleri + alarm kanalı OPERATÖR alanı. **Üretimde
  etkinleştirilmedi.**
- **Geri alma:** ikinci commit revert.

### GAP-1 — C4 pozisyon boyutlandırma canlı hatta entegre DEĞİL (P2, dokümantasyon)

- **Durum:** VERIFIED (entegrasyon boşluğu; kod değişikliği YAPILMADI —
  görev §4G talimatı gereği ayrı bulgu olarak kayıt)
- **Kanıt:** `canary_research/position_sizing_stressed_20261207.py` saf
  fonksiyon; repo geneli grep: `size_position_stressed` canary_live/
  canary_brain/canary_risk/canary_exchange/canary_brain_sizing içinde
  YOK. 13/13 test PASS (exit 0). Üretim motoru ayrı
  `canary_brain_sizing.py` (equity-risk).
- **Sınırlama (P2):** `stop_price` yön doğrulaması yok (abs simetrik —
  çağıran sözleşmesi). **Entegrasyon kararı OPERATÖR.**

### INFO-1 — FLIP_ONLY politikasında yön kilidi atlanır (tasarım kararı)

`canary_entry_auth.py:205-209` — entry_policy != QUALITY iken yön kapısı
`dir_gate_applies=False`. Belgeli BLOK32 ürün kararı (kanonik araştırma
davranışı + legacy regresyonlar); GLOBAL_AUTH ve diğer kapılar yine
geçerli. Kusur DEĞİL.

### INFO-2 — çalışma ağacı dosya izinleri 0664/0775 (paylaşımlı konakta hijyen)

Grup-yazılabilir kod/DB. Operatör hijyen kararı (chmod + umask); kod
değişikliği kapsamı dışında tutuldu (§2 "bir riski düzeltirken başka
riski artırma" — izin değişikliği dağıtım akışını etkiler).

---

## §3 DENETLENEN VE TEMİZ ÇIKAN ALANLAR (kanıt okumaları)

- **A (emir yaşam döngüsü/çift işlem):** sinyal dedup yaşam döngüsü
  (brainsig: RETRYABLE_BLOCK yeniden değerlendirilebilir; RESERVED-INTENT/
  SUBMITTED/UNKNOWN/FILLED/PERMANENT_REJECT DUPLICATE) — L2125-2149;
  `_entry_lock` altında ikinci değerlendirme noktası L2290; entry-gate
  flock altında kapı+INTENT+POST tek kritik bölüm L2300-2365;
  INTENT-öncesi cid sahipliği L2338-2357; UnknownResult → yeniden POST YOK
  (defterden çözümleme) L2387-2396; tek emir boğumu
  `_submit_exchange_order` (new_order/new_algo_order yalnızca orada —
  grep kanıtı) + sınıflandırma parametrelere göre.
- **B (fill/koruma):** `_fill_provenance_ok` (clientOrderId+symbol+side
  hazır olmalı; eksik alan = kanıt yok) L2486-2521; kısmi fill gerçek
  durumla yazılır (FILLED normalizasyonu yok) L2860-2888; OVER_LIMIT
  notional → reduce-only çıkış; `_place_protection` taze positionRisk
  (F-g), bütçe tek kaynak (canary_stop_risk), -2021 sınıflandırması,
  kontrolsüz retry YOK L2913-3037; `_verify_protection_order` yalnız NEW
  algo doğrular + ECHO sözleşme yeniden hesabı L3039-3103; korumasız açık
  pozisyon → initiate_risk_exit (P_FAILED yolları); `_finalize_close` CAS
  (status IN OPEN,SAFE_EXIT) + X_CONFIRMED/P_CLEANUP aynı transaction +
  commit-sonrası DOĞRULAMALI temizlik L3366-3454.
- **C (risk/bakiye):** check_order yerel-önce + AccountGate + TOCTOU
  yeniden uygulama (canary_risk L388-435); total/position net loss None →
  RED (fail-closed); −10/−5 eşiklerinde kayan nokta epsilon'u;
  `_drift_check` 1e-6 göreli tolerans + unowned latch + kayıt kısma;
  mark/bakiye bayatlığı kapıları (MARK_STALE_S=30, PRICE_STALE_MS,
  DS_EQUITY_STALE).
- **D (crash/restart):** startup_reconcile sırası (önce risk+mutabakat);
  worker flock tekil (L757-770); INTENT/UNKNOWN/FILLED-pos_id'siz emirler
  restart'ta çözülür (L962-973 + risk_tick 3.5); P_CLEANUP pending
  restart-sonrası recovery; imleç-sıfırlama yarışı kapanmış
  (_db_fetchone/commit tek kilik atom).
- **E (güvenlik/fail-closed):** 5 noktalı yetki zinciri + TOCTOU kapalı;
  env/paper/debug bayrağı YOK (grep kanıtı); restart yetkiyi SIKILAŞTIRIR
  (entry_auth_instance yenilenir → grant ölür); eksik/bozuk config → FATAL
  veya BLOCK (None→kapı RED); .gitignore kapsamlı; HMAC anahtar/marker
  0600 O_EXCL.
- **G (C4):** bkz. GAP-1.

---

## §4 H — 98 SKIP SINIFLANDIRMASI

| Sınıf | Sayım | Kanıt |
|---|---|---|
| Çevre (harici dosya) | 5 | `/home/reisfurkan/futures-research/blok22/code/h1_engine.py` yok |
| Platform/koşul (E14 guard) | 90 | test_entry_auth_5_5 — **bu dalda guard altında 90/90 PASS, 61 subtests, 276.80s, exit 0** |
| Veri (opsiyonel kilit) | 3 | S4 kalibrasyon dosyası repo dışında |

**Emir güvenliği/koruma/kapanış/idempotency/authorization/fail-closed
testlerinin atlanmadığı KANITLANDI:** 90'lık blok tamamen bu testlerdir ve
koşuldu. TC001 xfail'tır (skip değil; tam pakette `1 xfailed` ayrı).
G1 baseline: lint profili değişen dosyalarda birebir (yalnız satır
kayması) — **yeni ihlal SIFIR** (ratchet korundu). G7 RED yayılımı:
ci_gate §7 sonucu (aşağıda).

Kanıt dizini: `~/canary-realdata-20261205/pipeline_full/p0p1_repair_20261208/`
(skip_classification_20261208.md + guarded_entry_auth_run.log +
skip_classification_fullsuite.log).

---

## §5 BİLİNEN ENGELLER (görev §5 — KAPANMADI; kodla kapatılmış GİBİ GÖSTERİLMEDİ)

1. CI RED (G1 629 baseline) — ratchet korundu, borç azaltılmadı (talimat
   gereği lint ihlalleri değiştirilmez kuralına uyuldu).
2. C3 canlı kanıt — watchdog KODU teslim edildi (UNARMED); canlı
   etkinleştirme/alarm kanalı OPERATÖR.
3. C5 testnet koşulmadı — credential aranmadı/bekleniyor.
4. C4 canlı entegrasyon — GAP-1.
5. σ=68,05/MAD=4,27/ACF1=0,307 uç gözlem kökeni — araştırılmadı ( kapsam
   dışı bırakıldı).
6. MME ve δ UNRESOLVED; STRATEGY_NO_GO sürer.
7. **P0 secret istisnası:** git geçmişinde gerçek-profil Binance anahtar
   materyali (ed30133; hummingbot binance_keys.env + .bash_history +
   pip cache) — blob'lar yaşıyor; push öncesi anahtar İPTALİ operatör
   kararı. Bu dalda YENİ tarama: gitleaks 8.21.2 --redact, EXIT 1, 14
   bulgu / 2 commit (ed30133 = bilinen; 96e6406 = bilinçli test fixture'i
   "admin:s3cret" parçalı yazım — secret-scanner'ın KENDİ testi; gerçek
   credential DEĞİL). Değerler hiçbir çıktıda gösterilmedi. Anahtarlar
   OKUNMADI, geçmiş yeniden yazılmadı.

---

## §6 SON TABLOLAR (§7 A-E)

### A — Düzeltilen ve testten geçen P0/P1
| ID | Öncelik | Durum | Test |
|---|---|---|---|
| R1 | P1 | VERIFIED-FIXED-TESTED | 5/5 |
| R3 | P1 | VERIFIED-FIXED-TESTED (HALT tetiği opt-in, operatör onaylı) | 6/6 |
| R5 | P1 (§4F) | DELIVERED-TESTED (UNARMED; etkinleştirilmedi) | 35/35 |

### B — Doğrulanan ama düzeltilemeyen / operatör bekleyen
| Öğe | Neden |
|---|---|
| §5-7 secret istisnası | anahtar iptali + history rewrite operatör kararı |
| R3 HALT bayrağı | risk-davranış değişikliği → operatör onayı |
| watchdog ARMED + limitler + alarm kanalı | operatör |
| GAP-1 C4 entegrasyonu | operatör |

### C — Yalnız dokümantasyon/operatör kararı
INFO-1 (FLIP_ONLY yön kilidi — belgeli tasarım), INFO-2 (dosya izinleri),
R2/R4 P2 düzeltmeleri uygulandı (kod + test) — C tablosunda değil.

### D — Çalıştırılamayan/skip testler
98 skip (sınıflandırma §4); **gerçek eksiklik YOK**. CI kapısı kirli-ortam
denemeleri bilinçli (fail-closed doğrulaması).

### E — Canlı para öncesi hâlâ zorunlu şartlar
§5 listesinin tamamı + R3 bayrağı kararı + watchdog ARMED/alarm kanalı +
testnet C5 + P0 anahtar iptali.

---

## §7 TESLİM (§8)

- **Dal:** `fix/p0-p1-audit-repair-20261208`; başlangıç **a7311b8**; bitiş:
  bu raporun commit'i (aşağıda).
- **Commit'ler:**
  1. `b6c1d8d` — fix(fail-closed): F1-F4 (canary_live.py, canary_exchange.py,
     canary_control.py, tests/test_p0_p1_repair_20261208.py)
  2. `ff3a2fb` — feat(watchdog): canary_watchdog.py +
     tests/test_canary_watchdog_20261208.py
- **Değişen dosyalar:** canary_live.py, canary_exchange.py,
  canary_control.py, canary_watchdog.py (yeni),
  tests/test_p0_p1_repair_20261208.py (yeni),
  tests/test_canary_watchdog_20261208.py (yeni), bu rapor.
- **Test komutları/çıktıları (gerçek exit code'lar):**
  - Yeniden üretim (öncesi): 12 failed / 6 passed — **exit 1**
    (repro_before_fix.log)
  - Hedefli (sonrası): 18 passed — **exit 0**
  - Watchdog: 35 passed — **exit 0**
  - Regresyon (etkilenen 15 dosya): 256 passed — **exit 0**
  - Guard'lı 90 yetkilendirme testi: 90 passed, 61 subtests — **exit 0**
  - Tam CI kapısı (G0-G7) @ff3a2fb: **CI_GATE EXIT 1 → RED yalnız G1**
    (known-red 629 baseline; yeni ihlal SIFIR). Aşama exit'leri:
    G0=0, G1=1, G2=0, G3=0 (102 passed + 90 guard-skip), **G4=0: 2079
    passed (= 2026 önceki + 18 onarım + 35 watchdog), 98 skipped,
    1 xfailed (TC001 strict), 8 subtests, 0 FAILED, 1848.55s**, G5=0,
    G6=0, G7=1 (RED'i exit koduyla taşır — tasarım).
- **gitleaks (redakte):** EXIT 1 — 14 bulgu / 2 commit (ed30133 = P0
  istisna, §5-7; 96e6406 = bilinçli test fixture'i). Redakte JSON,
  önceki Talimat F taramasıyla BİTEBİR aynı (12fc8c92…9f81) — bu dalın
  yeni commit'leri secret exposure eklemedi. Değerler gösterilmedi.
- **main/VPS/üretim dokunulmadığı kanıtı:** `git rev-parse main` =
  153afb65caa99ad68340844d1da20a739a85bd5e (değişmedi; push/merge YOK;
  worktree listesi: yalnız bu dal ilerledi); VPS'e SSH YAPILMADI;
  /opt/futures-canary ALTINA ERİŞİLMEDİ (guard koşucusu fiziksel engelledi
  ve testler geçti); servis başlatma/restart/canlı emir YOK;
  ENTRY_PAUSE/yetki/HALT/risk limitleri DEĞİŞMEDİ (R3 bayrağı yazıldı ama
  KAPALI).
- **Kanıt dizini:** `~/canary-realdata-20261205/pipeline_full/
  p0p1_repair_20261208/` — SHA256MANIFEST (7 dosya: repro_before_fix
  f6dd44e8…a4ed; guarded_entry_auth_run 36e2b5b5…ff15; skip sınıflandırma
  1dc57219…0f35 + 5fedae8e…5980; ci_gate_run deecf43f…3fb4; gitleaks
  redakte 12fc8c92…9f81 + log 016319eb…3cf7).

*Karar cümlesi yok: bu rapor "CANLI İŞLEME HAZIR" kararı VERMEZ.*
