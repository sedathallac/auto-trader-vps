# CANARY CANLI-ÖNCESİ KONTROL LİSTESİ — V2 (Talimat E §10)

Tarih: 2026-12-07 · Worktree: `/home/reisfurkan/canary-pointintime-20261206`
(dal `release/canary-live-readiness-20261207`)
Yerine geçtiği belge: `prelive_checklist_20261207.md` (V1, Talimat D §3 C7).

**Kurallar (V1'den aynen devralınır, V2'de sertleştirilir):**
1. Doldurma OPERATÖRÜN işidir; ajan madde işaretleyemez, öneri yazamaz,
   "evet" üretmez. Bu belge hiçbir süreci başlatmaz/durdurmaz.
2. **HER maddenin ZORUNLU KANIT sütunu vardır**: hangi dosya / test /
   koşum logu / hash o maddenin kanıtı OLACAK belirtilir. Soyut "evet"
   KABUL DEĞİLDİR; kanıt = yol + tarih-saat + ilgili satır/alan/exit kodu.
   Kanıtsız madde = BOŞ = kapı KAPALI kalır.
3. Etiketler: **VERIFIED** (kanıt bu belge bağlamında mevcut — kod satır
   kanıtıyla bu oturumda doğrulananlar) / **FAIL** (kanıtlanmış şekilde
   KARŞILANMAYAN durum) / **UNRESOLVED** (kanıt henüz ÜRETİLEMEDİ —
   testnet koşusu, MME, edge, alarm, panel kaydı vb.).
4. Kanıt referansı yazım kuralı: `[KANIT]: <dosya-yolu> @ <tarih-saat>
   — <ne görüldüğü>` (operatör doldurur; boş bırakılan satır dolu
   SAYILMAZ).

**MANUEL-ONLY işaretlemesi (Talimat E):** K bölümündeki iki değişiklik —
**authorization ON** ve **ENTRY_PAUSE OFF** — YALNIZCA MANUEL OPERATÖR
EYLEMİDİR; OTOMATİKLEŞTİRİLEMEZ (kod tarafında da imkânsız kılınmıştır:
`canary_entry_auth.py:13-16` — startup/migration/config/env ON YAPAMAZ;
`canary_live.py:511-524` — pause bayrağı yalnız operatör CLI'sı yazar).

**Mevcut güvenlik duruşu (değişmedi):** STRATEGY_NO_GO · canlı emir
KAPALI (5 koşul + yazılı onay) · ENTRY_PAUSE ON · global authorization
OFF · gerçek anahtar kullanılmadı · VPS'e dokunulmadı.

---

## A. KOD ve MEKANİZMA

### 1. Risk limitleri — KOD tarafı
- Şart: RiskManager sözleşme sabitleri doğru: kapasite 2, pozisyon
  notional 100 USDT, toplam notional 100, pozisyon zarar kesici −5,
  toplam halt −10.
- **ZORUNLU KANIT:** kod satırlarının güncel commit'te okunması
  (`canary_risk.py:35-39`) + ilgili testlerin tam-suit yeşil koşum
  çıktısı (madde 8 ile birlikte).
- `[KANIT]:` ________
- Etiket: **VERIFIED** (kod satırı bu oturumda okundu: `canary_risk.py:35`
  MAX_OPEN_POSITIONS=2, `:36` MAX_POSITION_NOTIONAL=100.0, `:37`
  MAX_TOTAL_NOTIONAL=100.0, `:38` MAX_POSITION_NET_LOSS=5.0, `:39`
  MAX_CANARY_NET_LOSS=10.0; halt uygulaması `:456`, sayı `:467`, notional
  `:471`) — koşum kanıtı ayrıca madde 8'de istenir.

### 2. Entry yetkilendirmesi fail-closed — KOD tarafı
- Şart: GLOBAL_ENTRY_AUTHORIZED varsayılan OFF; ON yapabilen tek yol
  operatör CLI grant'ı; TTL ≤ 7200 s; restart eski grant'i düşürür;
  revoke marker'ı DB'den bağımsız çalışır.
- **ZORUNLU KANIT:** kod satırları + `tests/test_entry_auth_5_5_20261204.py`
  tam koşumunun yeşil çıktısı (exit 0; test adları logda görünür).
- `[KANIT]:` ________
- Etiket: **VERIFIED** (kod: `canary_entry_auth.py:13-16` tek yol grant,
  `:62` TTL üst sınırı 7200, `:532-536` INSTANCE_MISMATCH, `:704-755`
  marker-kanalı revoke; test dosyası mevcut — son bilinen yeşil koşum
  `STAGE_5_5_ENTRY_AUTHORIZATION_REPORT.md:25-28` [1625 passed/8 skipped,
  90 yeni test]; BU worktree'de koşum YAPILMADI → taze koşum kanıtı
  madde 8 şartıdır).

### 3. API anahtarı yükleme mekanizması — KOD tarafı
- Şart: anahtar yalnız env'den okunur; yoksa süreç çıkış yapar; anahtar
  hiçbir log/istisna/rapor dizisine girmez; maskeleme katmanı çalışır.
- **ZORUNLU KANIT:** kod satırları + `tests/test_canary_account_adapter.py`
  yeşil koşumu (redact testleri :300-303) + sahte-anahtarlı bağımsız
  tarama testi (politika v2 §9 — HENÜZ YAZILMADI).
- `[KANIT]:` ________
- Etiket: **VERIFIED** (kod: `canary_runner.py:229-233` env-okuma+FATAL,
  `canary_exchange.py:91-97, 186-236` hata dizeleri anahtarsız,
  `canary_account_adapter.py:76-78, 91-113` redact, `canary_account_uds.py:494`
  ws_url maskeli) — bağımsız masking-tarama testi **UNRESOLVED**
  (politika v2 §9.2/§9.4; bağımsız tarama kanıtı madde 17(b)'dir —
  o dolmadan gizlilik kapısı kapanmış kalır).

## B. TEST

### 4. Test paketi TAM yeşil
- Şart: `pytest tests/ tests_intelligence/ -q` TAM koşu, 0 başarısız;
  geçen/toplam sayı kanıtta görünür. Tek dosya/seçili koşu KABUL DEĞİL.
- **ZORUNLU KANIT:** tam koşumun log dosyası (yol + tarih-saat + exit
  kodu + özet satırı) — deploy edilecek ağacın commit SHA'sıyla birlikte.
- `[KANIT]:` ________
- Etiket: **FAIL** (son bilinen tam koşum: `1796 passed / 11 failed /
  98 skipped` — `research_intelligence/c1_redtests_diagnosis_20261207.md:22, 46`).
  11 kırmızı test teşhis edildi (test borcu; üretim kusuru DEĞİL) ama
  DÜZELTİLMEDİ → madde 5.
  **GÜNCELLEME 2026-12-07 (Talimat E §4/C1):** 11 kırmızı testin tamamı
  KAPATILDI (test tarafı; commits b2c5c9c/428376b/9b7c460; kapanış
  raporu `research_intelligence/c1_redtests_closure_20261207.md` —
  hedefli koşum `35 passed, EXIT=0`). Bu maddedeki FAIL etiketi TAM
  PAKET tek-koşum kanıtı eksikliğinden sürer (madde 5 + Talimat E §13
  final koşumu gereği); 11-fail durumu ARTIK GÜNCEL DEĞİLDİR.

### 5. Kırmızı test borcu düzeltildi (C1 teşhisinin 11 testi)
- Şart: C1 teşhisindeki 11 başarısız testin tamamı düzeltildi; tam suit
  0 fail (madde 4 ile birlikte kanıtlanır).
  **GÜNCELLEME 2026-12-07:** 11/11 düzeltildi (bkz. madde 4 güncellemesi;
  kapanış raporu VERIFIED). Tam-paket tek-koşum kanıtı Talimat E §13'te
  üretilecek — o koşuma kadar bu madde koşullu açıktır.
- **ZORUNLU KANIT:** `c1_redtests_diagnosis_20261207.md`'de listelenen
  test dosyalarının düzeltilmiş hali + madde 4'ün tam-koşum kanıtı.
- `[KANIT]:` ________
- Etiket: **UNRESOLVED** (hiçbir düzeltme uygulanmadı — Talimat D §9
  C1: "Hiçbir düzeltme UYGULANMADI (talimat gereği)").

## C. CI / DEPLOY

### 6. CI/deploy kapısı uygulandı ve GEÇTİ
- Şart: `ci_deploy_gate_design_20261207.md` §E'deki kapı betiği
  YAZILDI ve koştu: tüm aşamalar (G0-G4) exit 0;
  `artifacts/gate/gate_report.json` üretildi; `__new__` taraması 0 eşleşme.
- **ZORUNLU KANIT:** `gate_report.json` (yol + SHA) + koşum logu
  (exit kodları) + raporun listelediği commit SHA'sı.
- `[KANIT]:` ________
- Etiket: **UNRESOLVED** (kapı betiği YAZILMADI — Talimat D §9 C2
  "PROPOSED (tasarım)").

### 7. Deploy ağacı = kanıtlanmış ağaç
- Şart: VPS'e giden bundle'ın her dosyasının SHA-256'i, testleri geçen
  ve kapı raporuna yazılan commit ağacıyla EŞLEŞİYOR (bundle yöntemi —
  canary sürüm 2026-12-05 kaydı).
- **ZORUNLU KANIT:** bundle manifest (SHA-256 listesi) + hedef makinede
  alınan karşılık özet çıktısı + `CANARY_COMMIT`/`git_head` değerinin
  bot başlangıç kaydında görünmesi (`canary_runner.py` RUNNER_START
  kaydı — `commit` alanı).
- `[KANIT]:` ________
- Etiket: **UNRESOLVED** (bu sürüm için deploy yapılmadı; push/merge YOK).

## D. WATCHDOG / İZLEME / MUTABAKAT

### 8. Tam suit + mekanizma testlerinin koşum kanıtı (canlı-öncesi son)
- Şart: madde 1-3'ün koşum yarısı: risk/entry-auth/adapter testleri
  dahil tam suit yeşil + (canlı öncesi) `rm.status()` çıktısında
  ACTIVE durumu.
- **ZORUNLU KANIT:** tam koşum logu + `rm.status()` çıktısı (tarih-saat).
- `[KANIT]:` ________
- Etiket: **UNRESOLVED** (bu worktree'de hiçbir test KOŞULMADI — güvenlik
  kısıtı; son bilinen koşum madde 4'teki FAIL etiketli koşumdur).

### 9. Watchdog uygulandı ve ÇALIŞIYOR
- Şart: `watchdog_design_20261207.md` operatör onayıyla uygulandı;
  süreç ayakta; kalıcı durum dosyası güncel; kill-switch tatbikatı
  (testnet, C5 Aşama 5) yapıldı.
- **ZORUNLU KANIT:** watchdog sürecinin `ps` dökümü (pid + başlangıç
  saati) + kalıcı durum dosyası (yol, son yazım zamanı) + C5 Aşama 5
  kanıt paketi (alarm kaydı + öncesi/sonrası pid dökümü).
- `[KANIT]:` ________
- Etiket: **UNRESOLVED** (tasarım PROPOSED — Talimat D §9 C3; kod YOK).

### 10. İzleme sağlığı: son koşumda HEALTHY
- Şart: monitor/watchdog son çevriminde HEALTHY (veya OK) durumu ve
  timestamp. Salt-okunur izleyici referansı: `monitor_live.py` (çıkış
  kodları 0/1/2 — `monitor_live.py:7, 15-16`; DB'ler mode=ro).
- **ZORUNLU KANIT:** son koşum çıktısı (zaman damgalı) + exit kodu.
- `[KANIT]:` ________
- Etiket: **UNRESOLVED** (mevcut watchdog kanıtı toplanmadı; 15dk monitor
  timer kaydı eski kurulumdan — bu worktree'de KANIT YOK).

### 11. Mutabakat (borsa ↔ defter) VERIFIED + restart yeniden-kanıtı
- Şart: `canary_account_reconcile` çıktısı VERIFIED; REST baseline ile
  yerel pozisyon tablosu uyuşuyor; restart sonrası `reconciled_ok` BU
  süreçte yeniden kanıtlanmış (önceki sürecin değeri MİRAS ALINMAZ —
  `canary_live.py:655-657`). Drift sınıfları: MISSING_ON_EXCHANGE /
  UNOWNED_POSITION / SIZE_MISMATCH (`canary_risk.py:555-576`).
- **ZORUNLU KANIT:** reconcile araç çıktısı (JSON/log, tarih-saat) +
  restart sonrası `live_state:reconciled_ok=1` yazımını gösteren
  `live_orders.jsonl` satırı.
- `[KANIT]:` ________
- Etiket: **UNRESOLVED** (canlı süreç kanıtı bu worktree'de YOK).

## E. SIZING / MUHASEBE

### 12. Dinamik boyutlandırma (Aşama 5.3) konfigüre + koşumda doğrulandı
- Şart: operatör env parametreleri (`CANARY_SIZING_*`) AYARLI ve geçerli
  (eksikse DYNAMIC_RISK girişleri DS_PARAMS_UNCONFIGURED ile engellenir —
  fail-closed, `canary_runner.py:268-292`); bir girişte sizing zincirinin
  çalıştığının koşum kanıtı.
- **ZORUNLU KANIT:** env parametrelerinin DEĞERLERİ DEĞİL ayarlandığına
  dair kayıt (maskeleme: değer gizli kalabilir) + SIZING_PARAMS_ATTACHED
  kaydı (`live_orders.jsonl`) + `tests/test_dynamic_sizing_5_3_20261204.py`
  yeşil koşumu + stres fonksiyon testleri
  (`tests/test_position_sizing_stressed_20261207.py`, C4 — 13/13 OK
  kaydı Talimat D'de; taze koşum şart).
- `[KANIT]:` ________
- Etiket: **UNRESOLVED** (kod+test VAR — Talimat D C4 VERIFIED etiketli;
  canlı/taze koşum kanıtı ve operatör parametre onayı YOK).

### 13. Stop bütünlüğü (Aşama 5.4) + fill muhasebesi (Aşama 5.2)
- Şart: tek stop-risk sözleşmesi canlı koşumda doğrulandı; entry_comm=0
  düzeltmesi sonrası fill defterinde komisyon kaydı GERÇEKÇE alınıyor
  (doluş başına entry_comm > 0).
- **ZORUNLU KANIT:** testnet doluş kaydı (order id → trade id → fill
  satırı, `entry_comm` alanı dolu) + `tests/test_stage5_sizing_stop_risk_20261128.py`
  ve `tests/test_fill_accounting_5_2_20261204.py` yeşil koşum çıktıları.
- `[KANIT]:` ________
- Etiket: **UNRESOLVED** (testler VAR; testnet doluş kanıtı YOK —
  credential kapısı).

## F. TESTNET

### 14. Testnet uçtan uca akış (C5 planı Aşama 1-7)
- Şart: `binance_testnet_plan_20261207.md` Aşama 1-6'nın TAMAMININ kabul
  kriterleri geçti: salt-okunur bağlantı → tek emir aç/kapa →
  ENTRY_PAUSE/authorization kapı davranışları (kapalıyken emir İZİ YOK)
  → SL/flip/HALT akışı → watchdog mutabakat tatbikatı → alarm tatbikatı;
  Aşama 9 genel kabul (kanıt paketleri SHA-256 manifest'li).
- **ZORUNLU KANIT:** her aşama için kanıt paketi (günlük + exit kodu +
  borsa-tarafı döküm + order/trade id zinciri) + SHA-256 manifest.
- `[KANIT]:` ________
- Etiket: **UNRESOLVED** (testnet credential kapısı AÇIK — FAZ9/Görev C
  kaydı; hiçbir aşama KOŞULMADI; planın kendisi PROPOSED).

### 15. Testnet/mainnet anahtar ayrımı kanıtı
- Şart: testnet anahtarı ayrı env adlarıyla yükleniyor; mainnet süreci
  testnet anahtarını OKUMUYOR (ve tersi); yanlış modda kurulum RED
  (gerekli kod/control YAZILDI ve test edildi — politika v2 §7).
- **ZORUNLU KANIT:** ayrım kodunun satır kanıtı + yanlış-mod RED
  davranışının test çıktısı + iki modun loglarında MODE etiketi.
- `[KANIT]:` ________
- Etiket: **UNRESOLVED** (kodda `BINANCE_TESTNET_*` / mod etiketi /
  RED kontrolü YOK — grep 0 eşleşme; politika v2 §7 UNRESOLVED).

## G. API ANAHTARI POLİTİKASI

### 16. Anahtar politikası v2 — panel kanıtı
- Şart: `api_key_policy_v2_20261207.md` §2/§3 karşılandı: trade-only,
  withdraw KAPALI, IP whitelist aktif, gereksiz izinler kapalı; kanıt =
  operatörün Binance panel ekran kaydı (anahtar değeri maskeli, tarih
  saatli) — **ajan anahtarı ASLA okumaz, kanıt operatör kaydıdır.**
- **ZORUNLU KANIT:** panel ekran görüntüsü/kaydı (arşiv yolu + tarih) —
  politika v2 §2.3'te tanımlı biçimde.
- `[KANIT]:` ________
- Etiket: **UNRESOLVED** (politika YÜRÜRLÜKTE DEĞİL; panel kaydı YOK).

### 17. Gizlilik taraması — 0 eşleşme
- Şart: (a) `tests/test_canary_account_adapter.py` redact testleri
  yeşil; (b) sahte-anahtarlı masking testi (politika v2 §9.2) yazıldı ve
  yeşil; (c) koşum loglarında gerçek anahtarın ilk 8 karakteri
  `grep -F` ile ARANDI, 0 eşleşme; (d) operatör shell geçmişinde
  `BINANCE_KEY=<değer>` kalıbı YOK.
- **ZORUNLU KANIT:** tarama komut çıktıları (tarih-saatli, hangi log
  dizinlerinde arandığıyla) + test koşum logları.
- `[KANIT]:` ________
- Etiket: **UNRESOLVED** ((a) test VAR ama bu worktree'de koşulmadı;
  (b) YAZILMADI; (c)-(d) operatör prosedürü, kayıt YOK).

## H. STRATEJİ / MME / HOLDOUT / RİSK BEYANI

### 18. Strateji kapıları çözülmüş (STRATEGY_NO_GO kaldırıldı)
- Şart: STRATEGY_NO_GO duruşunun KALDIRILDIĞINA dair tarihli operatör
  yazısı + dayandığı kanıt raporu (edge/LCB sonuçları). Kapı çözülmeden
  canlıya geçiş SÖZ KONUSU DEĞİL (karar zinciri:
  `canary_intelligence/decision_loop.py:190-197` — `strategy_no_go` →
  `_rej("STRATEGY_NO_GO")`).
- **ZORUNLU KANIT:** operatör yazısı (tarih) + edge/LCB kanıt raporu
  (dosya + SHA) + `strategy_no_go` kontrol kaydının kapalı olduğu
  koşum log satırı.
- `[KANIT]:` ________
- Etiket: **FAIL** (mevcut duruş STRATEGY_NO_GO AKTİF — Talimat D §12;
  gerçek-veri koşuları LCB_BELOW_COST; edge kanıtı YOK).

### 19. MME benimsendi (sayısal değer + güvenlik marjı)
- Şart: operatör risk beyanı alanları DOLU olduktan sonra MME
  benimsenmesine dair yazılı operatör kararı; benimsenmiş sayısal MME
  değeri + SM kuralı (`mme_safety_margin_rule_20261207.md` — başlangıç
  SM = 0,5 × C2 = 0,2444 %/işlem YALNIZ kural olarak donduruldu).
- **ZORUNLU KANIT:** operatör kararı (tarih) + MME değerinin yazıldığı
  donmuş belge (SHA-256).
- `[KANIT]:` ________
- Etiket: **UNRESOLVED** (MME sayısal değeri ÜRETİLMEDİ — Talimat D §6
  K3 "UNRESOLVED"; benimseme kapısı madde 20'ye bağlı).

### 20. Operatör risk beyanı ALANLARI DOLU
- Şart: üç sayısal alan operatörçe ELLE doldurulmuş; boş/"bilmiyorum"
  KABUL DEĞİL: (1) min. yıllık net getiri beklentisi, (2) maks. kabul
  edilebilir düşüş, (3) öğrenme/batılma bütçesi (USDT). Bu beyanlar
  dolmadan MME benimseme kapısı BLOKE (Talimat D §6).
- **ZORUNLU KANIT:** doldurulmuş beyan belgesi (alanlar + operatör
  imzası/tarih) — `mme_safety_margin_rule_20261207.md:40-50`'deki
  şablondan türetilmiş operatör kopyası.
- `[KANIT]:` ________
- Etiket: **UNRESOLVED** (alanlar bilinçli BOŞ bırakıldı —
  `mme_safety_margin_rule_20261207.md` §4).

### 21. Holdout bütünlüğü korunuyor
- Şart: dev/holdout bölünmesi (split v2: 274/113) donmuş manifeste
  uygun; keşif/ değerlendirme koşuları holdout sembollerine
  DOKUNMADI; final doğrulama yalnız holdout üzerinde, TEK SEFER.
- **ZORUNLU KANIT:** donmuş manifest
  (`research_intelligence/dev_holdout_split_manifest_v2_20261207_FROZEN_COPY.json`
  — mevcut; K4 dondurması sha256 `14fdd89a…`, bayt-bayt doğrulanmış,
  Talimat D §7) + OTS damgasının VERIFIED raporu (şu an PENDING) +
  keşif koşum loglarında holdout dışlama kanıtı.
- `[KANIT]:` ________
- Etiket: **UNRESOLVED** (manifest VAR ve donmuş — kanıt kısmen mevcut;
  ANCAK OTS damgası PENDING ve keşif koşusu hiç yapılmadığından
  "sızılmadı" kanıtı üretilemedi; final doğrulama da YOK).

## I. ALARM

### 22. Alarm kanalı çalışıyor
- Şart: alarm kanalına (e-posta/SMTP veya eşdeğeri) gönderilen TEST
  mesajının ALICI tarafında teslim kanıtı; halt/pause/risk/heartbeat
  olaylarında kanalın tetiklendiğine dair örnek log; kimlik bilgisi
  log'a SIZMIYOR.
- **ZORUNLU KANIT:** alınan e-posta başlıkları + gönderim günlüğü
  (kimlik YOK — `binance_testnet_plan_20261207.md` §8) + alarm tetik
  log satırı.
- `[KANIT]:` ________
- Etiket: **UNRESOLVED** (SMTP kimlik bilgisi BEKLİYOR — Görev C kaydı;
  alarm KODU da YOK — `watchdog_design_20261207.md`: "SMTP alarm kanalı:
  planlanmış, kimlik bekliyor (henüz kod YOK)").

## J. DOKÜMANTASYON

### 23. Dokümantasyon güncel + operatör onayı
- Şart: canlı-öncesi dokümantasyon seti mevcut ve dağıtılacak ağaca
  dahil: politika v2, kontrol listesi v2 (bu belge), testnet planı,
  CI/watchdog tasarımları, protokol r3/r3.1 + split dondurma, MME
  kuralı; operatör bunları İNCELEDİĞİNİ onayladı.
- **ZORUNLU KANIT:** belge listesi + SHA-256 manifest + operatör onay
  kaydı (tarih).
- `[KANIT]:` ________
- Etiket: **UNRESOLVED** (belgeler VAR — bu v2 dahil; operatör onay
  kaydı YOK; Talimat D §11.5'te C1-C7 uygulama onayları AÇIK).

---

## K. MANUEL OPERATÖR EYLEMLERİ — SON KAPI (OTOMATİKLEŞTİRİLEMEZ)

> Bu bölümdeki değişiklikler YALNIZCA OPERATÖR ELLE yapabilir. Ajan
> önerebilir, YAPAMAZ. Kod tarafında da otomatik yolu YOKTUR (bkz.
> başlıktaki satır kanıtları). Aşağıdaki iki madde, A-J arasındaki TÜM
> maddelerin kanıtlı olmasından ÖNCE uygulanamaz.

### 24. ENTRY_PAUSE OFF (giriş duraklatmanın kaldırılması)
- Şart: maddeler 1-23 tamamen kanıtlı olduktan sonra operatör, duraklatmayı
  YALNIZ elle kaldırır: `python canary_control.py resume --confirm`
  (`canary_control.py:160`; PAUSE bayrağını yalnız CLI yazar —
  `canary_live.py:458, 511-524`). Resume yalnız PAUSE bayrağını kaldırır;
  HALT/yön kilitleri/mutabakat kapıları AYNEN sürer.
- **ZORUNLU KANIT:** komutu çalıştıran operatörün kimliği, zaman, kullandığı
  komut + --confirm dizesi + sonrasındaki `canary_control.py status`
  çıktısı + live_state yazımını gösteren log satırı.
- `[KANIT]:` ________
- Etiket: **UNRESOLVED** (UYGULANMADI; uygulanması ancak 1-23 kanıtlıyken
  mümkün — bu belge otomatikleştirilemez, madde YALNIZ MANUEL OPERATÖR
  eylemidir).

### 25. Global authorization ON (ENTRY yetkisi grant'ı)
- Şart: madde 24'ten SONRA, YALNIZ elle: `python canary_control.py
  entry-auth grant --reason "..." --ttl S --confirm "GRANT <süreç-örneği>
  EXPIRES <UTC süre>"` (`canary_control.py:17-18, 312`; TTL üst sınırı
  7200 s — `canary_entry_auth.py:62`; grant'sız durum OFF —
  `canary_entry_auth.py:13-16`; restart grant'i düşürür — `:532-536`;
  revoke marker kanalı DB'den bağımsız — `:704-755`).
- **ZORUNLU KANIT:** grant komutunu çalıştıran operatör, zaman, TTL,
  reason, --confirm dizesi + `entry_auth_audit` GRANT satırı (hash
  zincirli — `canary_entry_auth.py:558-586`) + grant_id.
- `[KANIT]:` ________
- Etiket: **UNRESOLVED** (UYGULANMADI; mekanizma zaten imkânsız kılıyor —
  bu madde süreci değil KARAR KAYDINI şart koşar; YALNIZ MANUEL
  OPERATÖR eylemidir).

---

## Etiket dağılımı (özet)

| Etiket | Maddeler | Sayı |
|---|---|---|
| VERIFIED | 1, 2, 3 (kod-satır kanıtı; koşum yarısı ayrıca 4/8/17'de istenir) | 3 |
| FAIL | 4 (test paketi 11 failed), 18 (STRATEGY_NO_GO aktif) | 2 |
| UNRESOLVED | 5-17, 19-25 | 20 |

**Sonuç kuralı:** A-J arasındaki TÜM maddeler kanıtlı DEĞİLSE canlıya
geçiş YOK; K bölümündeki manuel eylemler yalnız tam kanıt sonrasında
mümkündür. Bu liste dolduruldu diye hiçbir kapı OTOMATİK açılmaz — son
söz operatöründür (madde 24-25).

**RAPOR SONU.**
