# API ANAHTARI POLİTİKASI — V2 (kanıt-tabanlı; Talimat E §9)

Tarih: 2026-12-07 · Worktree: `/home/reisfurkan/canary-pointintime-20261206`
(dal `release/canary-live-readiness-20261207`)
Yerine geçtiği belge: `api_key_policy_20261207.md` (V1, Talimat D §3 C6).
Durum: **POLİTİKA METNİ — PANEL/ROTASYON/İPTAL UYGULAMALARI OPERATÖR
ONAYI BEKLER; HİÇBİRİ YÜRÜRLÜĞE KONMADI.** Bu belge anahtar OLUŞTURMAZ,
saklamaz, okumaz, döndürmez.

Kanıt etiketi sözlüğü:
- **VERIFIED** — bu worktree'de kod satır kanıtıyla doğrulandı (dosya:satır verilir).
- **PROPOSED** — politika kuralı; uygulama operatör eylemi, kanıt henüz yok.
- **UNRESOLVED** — kanıtlanması için gerekli test/süreç YAZILMADI/KOŞULMADI.

**Kapsam sınırı (bağlayıcı):** bu belge anahtarın VARLIĞI ve İZİNLERİ
hakkındadır. Ajan hiçbir gerçek anahtar/.env/secret dosyası OKUMAZ;
kanıtlar yalnız (a) kod mekanizması (salt-okunur satır incelemesi) veya
(b) operatör beyanı/panel kaydı olabilir. Bu belgenin hazırlanması
sırasında hiçbir anahtar dosyası açılmadı; repo kökünde `.env`/secret
adlı dosya YOK (dizin listesiyle doğrulandı — yalnız dosya ADI kontrolü).

---

## 0. Madde-etiket özeti

| § | Madde | Etiket |
|---|---|---|
| 1 | Anahtar yalnız env'den yüklenir; ajan ortamında anahtar yok | VERIFIED (kod) + PROPOSED (operatör tarafı) |
| 2 | Trade-only; withdraw KAPALI | PROPOSED (operatör panel kanıtı) |
| 3 | IP whitelist ZORUNLU | PROPOSED |
| 4 | Gereksiz izinler (transfer vb.) YASAK | PROPOSED |
| 5 | Gizlilik: log/repr/rapor maskeleme mekanizması | VERIFIED (kod + 1 test) |
| 6 | Gizlilik: exchange istemcisi hata dizelerinde anahtar YOK | VERIFIED (kod okuma) / bağımsız tarama testi UNRESOLVED |
| 7 | Shell geçmişi/ajan bağlamına sızmama | PROPOSED (prosedür) |
| 8 | Rotasyon prosedürü (90 gün) | PROPOSED |
| 9 | İptal (revoke) prosedürü | PROPOSED (destek mekanizmaları VERIFIED) |
| 10 | Testnet/mainnet ayrımı — baseURL | VERIFIED (kod mainnet'e sabit) |
| 11 | Testnet/mainnet ayrımı — ayrı env adları + yanlış modda RED | UNRESOLVED (kod tarafında YOK) |
| 12 | Sızıntı şüphesinde acil iptal | PROPOSED |

---

## 1. Temel ilke: anahtar AJAN ORTAMINDA YOK — VERIFIED (kod) + PROPOSED (operatör)

**Kod mekanizması (VERIFIED):**
- Anahtar YALNIZ ortam değişkeninden okunur: `canary_runner.py:229-230`
  (`os.environ.get("BINANCE_KEY")` / `BINANCE_SECRET`); ikisi yoksa süreç
  `FATAL` ile ÇIKAR (`canary_runner.py:231-233`, exit 2) — dosyadan/.env'den
  okuma yolu YOK; repoda `dotenv`/`.env` yükleyici KULLANILMAMIŞ
  (canary*.py taraması: yalnız `os.environ` kalıbı).
- Anahtar yalnız iki nesneye parametre olarak geçer:
  `BinanceFuturesClient(key, secret)` — `canary_runner.py:237` →
  `canary_exchange.py:112-121` (saklanır: `self.api_key`/`self.api_secret`,
  :115-116); ve `BinanceHttpTransport(key, secret)` —
  `canary_runner.py:311-312` → `canary_account_adapter.py:143-147`.
- `LiveCanary` anahtarı HİÇ GÖRMEZ: `canary_live.py` kurulu istemciyi (`ex`)
  alır; dosyada `api_key`/`secret` geçmiyor (grep: 0 eşleşme).
- Eski yüzey (bilgi notu): `auto_trader.py:2028-2033` de aynı
  `BINANCE_KEY`/`BINANCE_SECRET` env kalıbını kullanır (legacy faz9 hattı;
  canary kapsamı DIŞI ama aynı politikaya tabi tutulmalı).

**Operatör tarafı (PROPOSED):** anahtarlar operatör ortamında tutulur —
VPS deseni: root sahipli `/etc/<servis>/<servis>.env` dosyası, süreçe
`set -a; . dosya; set +a` ile yüklenir (mekanizma kanıtı:
`deploy/faz9_gridc0_deploy.sh:78, 117-118` — yalnız betik satırları
okundu, env dosya İÇERİĞİ okunMADI). Kalıcı kural: **ajan .env/gizli
dosya/gerçek anahtar OKUYAMAZ; her görev talimatında yasak yazılı olmasa
da varsayılan davranış RED'dir.**

## 2. Yetki kapsamı — trade-only, withdraw KAPALI — PROPOSED

1. Anahtar YALNIZCA **işlem (trade)** yetkisi taşır: emir gönderme/iptal,
   pozisyon/hesap OKUMA.
2. **Para çekme (withdraw) yetkisi KAPALI olmalıdır.** Mevcut anahtarda
   açık bulunursa anahtar DERHAL iptal edilip yenisi alınır.
3. **Doğrulama yolu (operatör kanıtı; ajan asla anahtarı okumaz):**
   operatör Binance arayüzündeki API Management sayfasını açar ve
   anahtarın izin satırlarını (Enable Reading / Enable Futures /
   Enable Withdrawals / IP access restrictions) gösterir şekilde
   **ekran görüntüsü veya ekran kaydı** alır; kayıt tarih-saatlidir,
   anahtarın TAM DEĞERİ görünmeyecek şekilde (ilk karakterler
   maskeyerek) arşivlenir. Bu kayıt prelive kontrol listesi v2 madde
   13'ün ZORUNLU KANITIDIR (`prelive_checklist_v2_20261207.md`).
   Alternatif ek kanıt: anahtarla denenmiş başarısız withdraw isteği
   YOKSAYILAMAZ — tek başına yeterli kanıt DEĞİLDİR; panel kaydı esastır.
4. **Gereksiz izinler YASAK (§4):** universal transfer, margin transfer,
   vanilla options, internal transfer — hiçbiri GEREKMEZ → KAPALI.
   Gerekçe: `BinanceFuturesClient` docstring'i hesap ayarı DEĞİŞTİREN
   endpoint içermez (`canary_exchange.py:108-110`: "Hesap ayarı
   DEĞİŞTİREN endpoint ... bu istemcide YOKTUR — salt-okunur + emir
   gönderimi"); `BinanceHttpTransport` emir gönderemez, yalnız GET +
   listenKey POST/PUT ve BEYAZ LİSTE endpoint'ler
   (`canary_account_adapter.py:60-69` SAFE_GET_ENDPOINTS, :135-136
   "Emir YOK"). Kod tarafının kısıtlı olması anahtar izinlerini
   İKAME ETMEZ — ikisi birlikte gereklidir (derinlemesine savunma).

## 3. IP whitelist — ZORUNLU — PROPOSED

- Anahtar yalnızca bot sürecinin çalıştığı VPS çıkış IP'sine bağlanır.
  IP'siz ("Unrestricted") anahtar politikaya AYKIRIDIR, KULLANILAMAZ.
- Doğrulama yolu: §2.3'teki panel kaydında "IP access restrictions"
  alanının VPS IP'sini listelediği görünür olmalıdır (ekran
  görüntüsü/kayıt; operatör eylemi).
- Testnet anahtarı için IP kısıtı koşum makinesine bağlanır (bkz.
  `binance_testnet_plan_20261207.md` §2).

## 4. Gizlilik — log/repr/rapor maskeleme — VERIFIED (kod + test)

**Kod kanıtları:**
- `BinanceApiError` mesaj kalıbı yalnız `BINANCE {code}: {msg}`
  içerir (`canary_exchange.py:91-97`) — anahtar/secret/imza geçmez.
- Transport hata dizeleri yalnız `http_method + path + HTTP kodu +
  client-id` içerir (`canary_exchange.py:186-236`); imzalı URL
  (`...?...&signature=...`, :192) hiçbir istisna mesajına KOPYALANMAZ;
  `UnknownResult` yalnız method/path/cid taşır (`canary_exchange.py:206-209,
  219-221`). Anahtar yalnız HTTP başlığında gider
  (`X-MBX-APIKEY`, `canary_exchange.py:197`;
  `canary_account_adapter.py:171`).
- `canary_account_adapter.py:15-16` (docstring sözleşme): "API
  anahtarı/secret/listenKey/imza HİÇBİR kayda, loga veya repr'e
  yazılmaz" — mekanizma: `redact()` (`canary_account_adapter.py:91-113`)
  SENSITIVE_KEYS (`:76-78`: listenkey/apikey/api_secret/secret/signature/
  x-mbx-apikey) değerlerini `<redacted>` ile değiştirir; URL içindeki
  `signature=` ve `/ws/` listenKey değerlerini de maskeler (`:106-112`).
  Kullanım: WS URL kaydı `canary_account_uds.py:494`
  (`ws_url=redact(url)`).
- **Test güvencesi (VERIFIED):** `tests/test_canary_account_adapter.py:300-303`
  — `redact({"listenKey": ..., "api_key": ...})` çıktısının
  `<redacted>` olduğunu savunur (account-adapter katmanı için).

**Eksik — bağımsız tarama testi UNRESOLVED:** `BinanceFuturesClient`
tarafında sahte anahtarla tüm istisna/log dizelerini üretip anahtar alt
dizisi tarayan test YAZILMADI (v1 §G önerisi `test_exchange_error_masking`
devralınıyor). Ayrıca kanıt denetimi prosedürü (PROPOSED): herhangi bir
log dosyasında gerçek anahtarın İLK 8 karakteri `grep -F` ile ARANIR;
eşleşme = SIZINTI = acil iptal (§12). Bu tarama prelive kontrol listesi
v2 madde 14'ün kanıtıdır.

**Shell geçmişi / ajan bağlamı (PROPOSED):** anahtar asla komut satırı
argümanı olarak VERİLMEZ (env yolu dışında); operatör anahtarı
terminal'e YAPIŞTIRMAZ (env dosyası editöründe yazılır; `history`
kaydında anahtar parçası görünmemeli — kanıt: `history` çıktısında
`BINANCE_KEY=<değer>` kalıbının YOKLUĞU). Ajan bağlamına sızma riski
§1'deki "ajan okuyamaz" kuralıyla yapısal olarak kesilir: anahtar ajana
hiç geçmezse ajan loglarında/context'inde görünmesi mümkün değildir.

## 5. Anahtar rotasyonu — PROPOSED (90 gün)

Adım adım (uygulayıcı: OPERATÖR; ajan ROL ALMAZ):

1. **Yeni anahtar oluştur** — §2/§3 kurallarıyla (trade-only, withdraw
   KAPALI, IP whitelist VPS IP'si). Panel ekran kaydı alınır (§2.3).
2. **Durdurma penceresi seç** — operatör saat seçer (düşük volatilite).
   Not: rotasyon sırasında pozisyonlar AÇIK KALIR; STOP_MARKET koruma
   emirleri borsa tarafında durur (`canary_live.py:18-21` sözleşme);
   bot sürecinin kapalı olduğu pencerede de koruma sürer.
3. **Botu durdur** — `systemctl stop` (VPS; operatör eylemi).
4. **Env dosyasını güncelle** — yeni anahtar değeri (dosya root sahipli,
   0600 izinli; `deploy/faz9_gridc0_deploy.sh:78` deseni). Eski değer
   dosyadan SİLİNİR (yorum satırında bırakılmaz).
5. **Süreci başlat** — başlangıçta mutabakat yeniden kanıtlanır
   (`canary_live.py:655-657`: `reconciled_ok` önceki süreçten MİRAS
   ALINMAZ); ENTRY_PAUSE ve risk durumlarının devamlılığı operatörce
   doğrulanır (`canary_control.py status`, :270 entry-auth status dahil).
6. **Eski anahtarı Binance panelinden SİL.**
7. **Kayıt:** rotasyon kaydı = tarih-saat + eski/yeni anahtarın İLK 4
   karakteri + panel silme teyidi ekran kaydı + yeni anahtar panel
   izinleri kaydı (§2.3). TAM anahtar ASLA kayda girmez. Rotasyon
   takvimi kaydı: operatör defteri (repoda YOK — açılmadı).
8. **Restart sonrası entry yetkisi kendiliğinden DÜŞER** — grant süreç
   örneğine bağlıdır, restart eski grant'i geçersiz kılar
   (`canary_entry_auth.py:532-536` INSTANCE_MISMATCH) → rotasyon sonrası
   giriş için YENİ operatör grant'ı gerekir (bkz. checklist v2 madde 22).

## 6. Anahtar iptali (planlı revoke) — PROPOSED

1. Operatör Binance panelinden anahtarı SİLER (iptal = silme; askıya
   alma yeterli DEĞİLDİR).
2. Bot tarafında giriş kapısı kapatılır: `canary_control.py pause`
   (`canary_control.py:129`) — mevcut pozisyon/çıkış/koruma DOKUNULMAZ
   (sözleşme: `canary_live.py:293-294`; ayrıntı:
   `OPERATOR_ENTRY_PAUSE.md`).
3. Gerekirse entry yetkisi `canary_control.py entry-auth revoke`
   (`canary_control.py:363`) — DB kilitliyse bile bağımsız marker
   dosyası kanalıyla ÇALIŞIR (`canary_entry_auth.py:704-755`,
   `_write_marker` :757-770 atomik + fsync + 0600). — mekanizma VERIFIED.
4. Kayıt: panel silme teyidi + `risk_events`/`entry_auth_audit` kayıtları
   (revoke audit satırı hash zincirli: `canary_entry_auth.py:558-586`).

## 7. Testnet / mainnet ayrımı

**BaseURL (VERIFIED — kod):**
- Mainnet adresi KODDA SABİT: `canary_exchange.py:48`
  (`BASE_URL = "https://fapi.binance.com"`) ve
  `canary_account_adapter.py:57` (aynı değer). `base_url` yalnız
  `__init__` PARAMETRESİ ile değiştirilebilir (`canary_exchange.py:112-114`;
  `canary_account_adapter.py:143-144`); üretim kurulumları varsayılanla
  çağırır (`canary_runner.py:237, 311-312` — URL argümanı YOK).
  Beyin tarafı public veri adresi de mainnettir
  (`canary_brain_runner.py:134`).
- Sonuç: mevcut kodda testnet'e bağlanma YOLU YOK — karışma riski
  kod tarafında YOK (fail-closed); testnet ancak operatör onaylı AYRI
  yapılandırma gereksinimiyle açılır (`binance_testnet_plan_20261207.md`
  §1: "bu belge o değişikliği TALEP ETMEZ, gereksinim olarak kaydeder").

**Ayrı anahtarlar (PROPOSED/UNRESOLVED):**
- Testnet anahtarı AYRI Binance testnet hesap/panel anahtarıdır; mainnet
  anahtarıyla KARIŞTIRILAMAZ. Planlanan ayrım: env adları ayrı
  (`BINANCE_TESTNET_KEY`/`BINANCE_TESTNET_SECRET`), dosya adları ayrı,
  loglarda `MODE=testnet` etiketi zorunlu.
- **UNRESOLVED:** `BINANCE_TESTNET_*` env adları, mod etiketi ve
  "yanlış modda kurulum RED" kontrolü KODDA YOK (grep: 0 eşleşme;
  testnet credential kapısı hâlâ açık — FAZ9/Görev C kaydı). Testnet
  uçtan uca koşu kanıtı da YOK. Bu maddeler C5 planının operatör
  onaylı uygulamasıyla açılır; uygulanana kadar testnet koşusu
  YAPILAMAZ (checklist v2 madde 12).
- Testnet anahtarı da §2/§3 kurallarını izler (trade-only, IP kısıtlı;
  withdraw testnet'te anlamsız olsa da kapalı tutulur —
  `binance_testnet_plan_20261207.md` §2).

## 8. Sızıntı şüphesinde ACİL İPTAL — PROPOSED (önce iptal, sonra soruşturma)

1. **İPTAL ÖNCE:** operatör Binance panelinden anahtarı ANINDA siler.
   Withdraw kapalıysa kalan tek risk trade yetkisinin kötüye kullanımıdır
   (sınırlı ama gerçektir).
2. **Girişleri kapat:** `canary_control.py pause` (`canary_control.py:129`)
   + `entry-auth revoke` (`canary_control.py:363`; marker kanalı DB'den
   bağımsız — `canary_entry_auth.py:747-755`). Entry yetkisi grant'sız
   zaten OFF'tur (varsayılan OFF: `canary_entry_auth.py:13-16` —
   startup/migration/config/env ON YAPAMAZ).
3. **Borsa tarafı:** açık emirler panelden iptal edilir; pozisyonlar
   operatör kararıyla yönetilir (STOP_MARKET korumalar borsada durur).
4. **Soruşturma:** anahtar parçasının nerede göründüğü tespit edilir;
   kanıt toplanır (log satırı, zaman damgası, süreç adı, terminal
   geçmişi). §4'teki `grep -F` taraması tüm log dizinlerine uygulanır.
5. **Yeni anahtar** yalnız sızıntı KAYNAĞI kapatıldıktan ve kök neden
   kayda geçtikten sonra verilir (§5 rotasyon adımlarıyla).
6. **Kayıt:** olay raporu (tarih, kanıt, kök neden, alınan aksiyonlar)
   operatör defterine; olayla ilgili log arşivlenir.

## 9. Politikanın kendisini test eden öneriler — UNRESOLVED (v1 §G'den devralındı)

1. `test_key_never_in_agent_env` — ajan/CI süreç ortamında `BINANCE_KEY`
   tanımlı DEĞİLKEN testler koşmalı (ci_deploy_gate tasarımı §C ile
   ortak: `ci_deploy_gate_design_20261207.md`).
2. `test_exchange_error_masking` — sahte anahtarla üretilen tüm
   `BinanceApiError`/`ExchangeUnavailable`/`UnknownResult` dizeleri
   anahtar/secret alt dizisi İÇERMEZ (§4'teki eksik).
3. `test_runner_env_isolation` — `canary_runner` import'u ortamda
   anahtar varlığına göre davranış DEĞİŞTİRMEZ (yalnız `main()` okur;
   `canary_runner.py:229` main gövdesinde).
4. `test_no_key_in_logs` — uçtan uca koşum sonrası üretilen loglarda
   sahte anahtar ilk-8-karakter `grep -F` taraması 0 eşleşme.

Hepsi YAZILMADI — UNRESOLVED. Politika uygulaması (panel ayarları,
rotasyon takvimi) da YÜRÜRLÜĞE KONMADI: **UYGULAMA — OPERATÖR ONAYI
GEREKLİDİR, HENÜZ UYGULANMADI.**

## 10. Etiket dağılımı (özet)

- VERIFIED: §1 (kod mekanizması), §4 (maskeleme kodu + adapter testi),
  §7-baseURL, §6.3 (revoke marker mekanizması).
- PROPOSED: §1 (operatör tutma biçimi), §2, §3, §4 (tarama prosedürü +
  shell kuralı), §5, §6, §7 (ayrı anahtar kuralları), §8.
- UNRESOLVED: §4 (bağımsız masking testi), §7 (testnet env adları/RED
  kontrolü/koşu), §9 (tüm politika testleri).

**RAPOR SONU.**
