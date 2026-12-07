# Binance Futures Testnet Uçtan Uca Planı — V2 (Talimat D §3 C5 + Talimat E §8)

Tarih: 2026-12-07 (UTC). V1: `binance_testnet_plan_20261207.md`.
Bu V2, Talimat E §8'in v1'de eksik olan ZORUNLU senaryo bloklarını
(kısmi dolum, iptal onayı, emir durumu mutabakatı, ağ kopması, POST
timeout, clientOrderId idempotency, stop oluşturma/iptal/tetiklenme,
kısmi kapatma, borsa/defter uyuşmazlığı, SAFE_EXIT, HALT) ekler; v1'in
7 aşamalı ilerleme yapısını ve fail-closed politikasını KORUR.

## 0. Durum başlığı

- **Belge durumu: `WAITING_FOR_OPERATOR_TESTNET_CREDENTIAL`**
- Testnet API anahtarı bu görev sırasında **HİÇ ARANMADI** (talimat
  gereği hiçbir dizinde credential/key/.env araması yapılmadı; ajan
  gizli dosyaları OKUMAZ). Anahtar operatör tarafından sağlanacaktır.
- **Hiçbir koşum yapılmadı; hiçbir komut ÇALIŞTIRILMADI.** Aşağıdaki
  komut satırları yalnızca ENVANTER taslağıdır (uygulama yok).
- Tüm aşamalar ve senaryolar **PLANNED / PENDING_CREDENTIAL**
  etiketlidir; hiçbir aşama "tamamlandı" SAYILMAZ.
- **PROPOSED — TASARIM — UYGULAMA/ÇALIŞTIRMA HER AŞAMA VE HER GERÇEK
  EMİR ADIMI ÖNCESİNDE AYRI OPERATÖR ONAYI GEREKLİDİR.**

### 0.1 Değişiklik kaydı (v1 → v2)

| Konu | v1 | v2 |
|---|---|---|
| Talimat E §8 senaryo blokları | YOK (yalnız aşama düzeyinde beklenen gözlemler) | 11 ayrı senaryo bloğu (S01-S11), her biri amaç/önkoşul/adım/beklenen sonuç/geçiş kriteri/üretim kod referansı ile |
| Üretim kod referansları | Seçili satırlar | Emir yolunun TAM izlemesi (satır referanslı) + "ÜRETİMDE YOK" envanteri |
| Komut/envanter listesi | "Komut taslağı YOKTUR" | Ana hatlarıyla betik/değişken/günlük envanteri (KOŞULMAZ) |
| Testnet credential durumu | Aşama 0 içinde örtük | Belge başında açık `WAITING_FOR_OPERATOR_TESTNET_CREDENTIAL` |
| Anahtar karıştırma önlemleri | Kısa madde | Ayrı bölüm (§1.2) — env adı ayrımı, uç doğrulaması, maskeleme |

## 1. Politika ve ön koşullar

### 1.1 Genel

- **Yalnız TESTNET anahtarları.** Gerçek (mainnet) anahtar bu planda
  KULLANILMAZ; withdraw yetkili anahtar hiçbir aşamada üretilmez.
- Kapsam dışı: MEXC, spot, gerçek fon hareketi, canlı VPS süreçleri,
  üretim kodu değişikliği (bu belge YALNIZ plan/tasarımdır).
- Üretim istemcisinin REST taban adresi mainnet'e SABİTTİR
  (`canary_exchange.py` L48 `BASE_URL = "https://fapi.binance.com"`;
  koşucu `canary_runner.py` L237 `BinanceFuturesClient(key, secret)`
  çağrısında `base_url` GEÇMEZ → mainnet varsayılanı). Testnet koşumu
  için yapılandırma yolu **ÜRETİMDE YOK — ayrı geliştirme önerisi**
  (bkz. §11 E1; istemci constructor'ı `base_url` parametresi ALIR,
  `canary_exchange.py` L112-117 — yalnızca koşucunun bunu bağlaması
  gerekir; bu belge o değişikliği TALEP ETMEZ, gereksinim kaydeder).

### 1.2 Testnet/mainnet kesin ayrımı ve anahtar karıştırma önlemleri

- **Ayrı taban adresi:** Binance USDⓈ-M futures testnet REST ucu
  mainnet'ten FARKLIDIR (testnet ucu dokümante:
  `https://testnet.binancefuture.com`; koşum anında operatör güncel
  dokümandan TEYİT EDER — testnet uçları değişebilir). İstemcinin
  `base_url` parametresi (`canary_exchange.py` L112-117) bu ayrımın tek
  mekanik taşıyıcısıdır.
- **Ayrı anahtar:** testnet anahtarı mainnet anahtarından TAMAMEN ayrı
  üretilir; yalnız-oku + emir yetkili, withdraw YETKİSİZ; IP kısıtı
  yalnız koşum makinesi.
- **Env-adı ayrımı (öneri, ÜRETİMDE YOK):** testnet koşumu `BINANCE_KEY`
  / `BINANCE_SECRET` env adlarını KULLANMAZ (`canary_runner.py` L231-232
  bu adları okur — testnet koşumu için ayrı adlar, ör.
  `CANARY_TESTNET_KEY`/`CANARY_TESTNET_SECRET` + ayrı `CANARY_DB` yolu
  önerilir; bkz. §10). Amaç: aynı kabukta/unity systemd biriminde
  mainnet anahtarının testnet koşumuna SIZMASI imkânsızlaşsın.
- **Uç karıştırma tespiti (kanıt yöntemi):** yanlış uçta yanlış anahtar
  REST 4xx (imza/anahtar reddi) üretir. Aşama 1'in salt-okunur
  doğrulaması bu tespiti KANITLAR: testnet ucundan `server_time` +
  imzalı `account` çağrısı başarılı VE dönen bakiye testnet bakiyesiyle
  örtüşüyorsa doğru uç + doğru anahtar kanıtlanmış olur. Ters kanıt da
  istenir: mainnet anahtarının testnet ucundan REDDİLDİĞİ bir kez
  gösterilir (operatör notu; anahtarın KENDİSİ kanıta yazılmaz).
- **Maskeleme:** anahtar kod/ortam dökümü yerine operatör-yüklemeli
  gizli dosyada; tüm günlüklerde maskeli (politika:
  `api_key_policy_20261207.md` / `_v2_20261207.md`). Anahtar repo'ya,
  log'a, teslimat dizinine ASLA yazılmaz.
- **Geri alma:** anahtar testnet arayüzünden silinir; testnet hesabı
  pozisyonsuz/açık emirsiz bırakılır (kanıtı son positionRisk dökümü).

## 2. Aşama 0 — Testnet hesap/anahtar hazırlığı (operatör ELLE)

**Durum: PLANNED / PENDING_CREDENTIAL — `WAITING_FOR_OPERATOR_TESTNET_CREDENTIAL`**

- Operatör testnet hesabını açar, yalnız-oku + emir yetkili (withdraw
  yetkisi OLMAYAN) API anahtarı üretir; IP kısıtı yalnız koşum makinesi.
- Anahtar ayrı gizli dosyada tutulur (§1.2); ajan bu dosyayı OKUMAZ.
- Kabul: anahtar testnet bakiyesini okuyabiliyor ve emir yetkisi
  doğrulanmış. Kanıt: operatör notu + testnet hesap bakiyesi ekranı.
- **OPERATÖR ONAY KAPISI A0:** anahtar üretimi + testnet taban adresi
  yapılandırma yolunun sağlanması AYRI onay maddesidir. A0 kapısı
  açılmadan HİÇBİR sonraki aşama başlatılamaz.

## 3. Aşama 1 — Salt-okunur bağlantı doğrulaması

**Durum: PLANNED / PENDING_CREDENTIAL** — **GERÇEK AĞ ÇAĞRISI GEREKTİRİR →
KOŞUM ÖNCESİ AYRI OPERATÖR ONAYI (A1) ŞARTTIR.**

- Beklenen gözlem: imzalı `GET /fapi/v2/account` ve `GET /fapi/v2/
  positionRisk` (`canary_exchange.py` L270-275) testnet tabanından
  bakiye/boş pozisyon listesi döndürür; saat senkronu (`server_time`,
  L240-241) makul sapma içinde; GET transport retry (L153-184) ve
  -1021 taze-timestamp davranışı (L172-178) gözlemlenir.
- Kabul: bakiye okunuyor, pozisyon listesi boş/hesapla tutarlı, imza
  hatası yok, uç karıştırma tespiti (§1.2) her iki yönde kanıtlanmış.
- Ret: 4xx/5xx, imza hatası, zaman sapması > eşik, mainnet uçundan
  yanıt gelmesi (P0 — yapılandırma yanlış demektir).
- Kanıt: koşum günlüğü + çıkış kodu (monitor_live.py 0/1/2 sınıflaması
  önerilir). Geri alma: gerekmez (salt-okunur).

## 4. Aşama 2 — Tek emir açma/kapama + emir-mekaniği senaryoları

**Durum: PLANNED / PENDING_CREDENTIAL** — **GERÇEK TESTNET EMRİ GEREKTİRİR →
HER SENARYONUN EMİR ADIMI ÖNCESİ AYRI OPERATÖR ONAYI (A2-Sxx) ŞARTTIR.**

Ana zincir (v1'den): testnet sembolünde min notional'ı geçen TEK MARKET
giriş → fill onayı → reduce-only MARKET kapanış → positionRisk ile FLAT
doğrulaması (`_check_flat_and_finalize` — canary_live.py L3302-3364;
FLAT doğrulanmadan CLOSED YAZILMAZ, F-b). Bu aşama aynı zamanda
**S01-S06** senaryolarının taşıyıcısıdır (aşağıda ayrı bloklar).

Kabul (ana zincir): emir zinciri (POST → fill → kapanış → flat) uçtan
uca tamam; defter (`live_orders`/`positions`) ile REST durumu tutarlı;
komisyon kaydı (AŞAMA 5.2 fill defteri deseni) alınıyor.
Ret: bilinmeyen emir sonucu çözümsüz kalırsa, flat doğrulanamazsa,
çift pozisyon oluşursa.
Kanıt: order id / trade id / fill kayıtları + günlük + exit kodu.
Geri alma: pozisyonlar reduce-only ile elle kapatılır; açık emirler
iptal edilir; testnet defteri arşivlenip sıfırlanır.

### S01 — Kısmi dolum (partial fill) ve kalanın iptali

- **Amaç:** kısmi dolan GİRİŞ emrinin kümülatif fill'inin deftere
  işlendiğini, kalan açık miktarın İPTAL edildiğini ve pozisyonun
  korumasız bırakılmadığını testnet üzerinde kanıtlamak.
- **Önkoşul:** A0 + A1 geçildi; A2-S01 onayı (gerçek emir); seyrek
  defterli testnet sembolü seçilmiş; hata-enjeksiyon gerekmez.
- **Adımlar (taslak):** (1) bot giriş yoluyla, testnet defter
  derinliğini AŞAN miktarlı MARKET giriş emri gönderilir (üretim girişi
  yalnız MARKET — `try_entry` L2343-2345, L2362-2365); (2) kısmi fill
  ve kalanın borsa tarafından sonlandırılması beklenir (MARKET kalanı
  defter derinliği kadar dolar; IOC kalıntısı `EXPIRED_IN_MATCH`
  terminal durumudur — L2538-2540, L3807-3808); (3) risk döngüsünün
  çözümleme taramasının (L4343-4352) emri ele alması izlenir.
- **Beklenen sonuç:** kümülatif `executedQty` deftere işlenir
  (`_apply_entry_fill_growth` L3922-3980); kalan açık miktar SAHİPLİĞİ
  KANITLANMIŞ emirde iptal edilir (`_manage_partial_entry_remainder`
  L3848-3920; yalnız C281 öneki + provenance — L3872-3875); cancel/fill
  yarışında -2011 → nihai durum YENİDEN sorgulanır (L3897-3918);
  kısmi pozisyon korumasız bırakılmaz (koruma closePosition=true →
  gerçek pozisyonun tamamını kapsar, L3868-3870 açıklaması).
- **Geçiş kriteri:** borsa emir geçmişi dökümünde tek emir + kısmi fill
  + kalan iptali/sonlanması; defterde kümülatif miktar; koruma emri
  borsada açık (openAlgoOrders dökümü). Ret: kalan açık kalırsa, defter
  miktarı kümülatif executedQty'den FARKLIysa, koruma yoksa.
- **Üretim kod referansı:** VAR — `_manage_partial_entry_remainder`
  canary_live.py L3848-3920; `_apply_entry_fill_growth` L3922-3980;
  `_process_late_entry_fill` L3822-3845; `O_PARTIAL` sabiti L206;
  risk döngüsü taraması L4343-4352; startup kurtarması L962-973.

### S02 — İptal emrinin onayı (cancel confirmation)

- **Amaç:** iptal isteğinin borsa tarafından ONAYLANDIĞININ ve teyitsiz
  iptalin giriş kapısını KAPALI tuttuğunun kanıtlanması.
- **Önkoşul:** A2-S02 onayı. NOT: üretim giriş emirleri yalnız MARKET
  olduğundan "bekleyen LIMIT giriş + iptal" senaryosu bot yolundan
  üretilemez (bkz. §11 E7); iptal onayı üç gerçek yol ile sınanır:
  S01'in kalan iptali, S10/S11'in HALT giriş iptalleri, S07'nin koruma
  (algo) iptali.
- **Adımlar (taslak):** (1) S01 bağlamında kalan iptal İSTEĞİ gönderilir
  (`cancel_order` — canary_exchange.py L385-391); (2) negatif yol: zaten
  terminal olmuş bir emri iptal etme girişimi → borsa -2011 (Unknown
  order sent) döner → `is_unknown_order()` (L99-100) sinyali → nihai
  durum için emir YENİDEN SORGULANIR (L3897-3918; HALT zincirinde
  L4158-4174); (3) teyitsiz iptal yolu: iptal isteği ağ hatasıyla
  kesilirse `UnknownResult` → dokunma, giriş kapısı KAPALI kalır +
  `ENTRY_RESTING_CANCEL_UNCONFIRMED` alarmı (L2086-2092).
- **Beklenen sonuç:** başarılı iptalde borsa yanıtı CANCELED teyidi ile
  deftere yazılır (`O_CANCELED`, L2083-2085); teyitsiz iptalde asla
  "iptal edildi" VARSAYILMAZ.
- **Geçiş kriteri:** her iptal için borsa-tarafı kanıt (emir geçmişi
  dökümü CANCELED satırı) VEYA teyitsizlik durumunda alarm kaydı +
  giriş kilidi. Ret: teyitsiz iptalin başarı SAYILMASI (P0).
- **Üretim kod referansı:** VAR — `_resting_entry_policy` L2044-2093
  (iptal + teyitsizlik alarmı; iptal YALNIZ operatör bayrağıyla —
  L2069-2077); -2011 yarış çözümü L3897-3918 ve L4158-4174.

### S03 — Emir durumu mutabakatı (order status reconciliation)

- **Amaç:** defterdeki emir durumları ile borsadaki gerçek durumların
  karşılıklı mutabakatını ve UNKNOWN durumların client id ile
  çözüldüğünü kanıtlamak.
- **Önkoşul:** A1 sonrası her aşamada pasif olarak; aktif sınama için
  A2-S03 onayı (S05 sonrası en anlamlıdır).
- **Adımlar (taslak):** (1) koşum sırasında emirler açıldıktan sonra
  `live_orders` tablosu dökülür; (2) her emir için `GET /fapi/v1/order`
  (`query_order` — canary_exchange.py L291-298, orderId VEYA
  origClientOrderId) ve `openOrders`/`openAlgoOrders` (L280-289)
  dökümü alınır; (3) UNKNOWN/SUBMITTED emirlerin çözümleme taraması
  tarafından client id ile sorgulanıp çözüldüğü izlenir
  (`_resolve_entry_order` L3744-3820; risk döngüsü taraması
  L4343-4352); (4) çelişki koruması gözlemlenir: defterde FILLED iken
  sorgu terminal-olmayan durum döndürürse satır EZİLMEZ
  (FILLED_STATUS_CONTRADICTION, L3788-3796).
- **Beklenen sonuç:** her emir satırının borsa durumuyla tutarlı olduğu
  ya da tutarsızlığın GÖRÜNÜR kayıt ürettiği; provenance kontrolünün
  (clientOrderId/symbol/side ↔ defter — `_fill_provenance_ok`
  L2486-2522) geçersiz kanıtı reddettiği.
- **Geçiş kriteri:** mutabakat dökümünde açıklanamayan durum YOK;
  çözülemeyen UNKNOWN sıfır. Ret: sessiz kalıp değiştiren satır (P0).
- **Üretim kod referansı:** VAR — L3744-3820, L2486-2522,
  `_confirm_fill_from_exchange` L2523-2557.

### S04 — Ağ kopması (disconnect) ve yeniden bağlanma sonrası durum kurtarma

- **Amaç:** bağlantı kesintisi sırasında flat'ın İDDİA EDİLMEDİĞİNİ,
  körlemesine yeniden POST EDİLMEDİĞİNİ ve yeniden bağlanınca durumun
  kurtarıldığını kanıtlamak.
- **Önkoşul:** A2-S04 onayı; açık testnet pozisyonu; koşum makinesinde
  operatör kontrollü kesinti aracı (ör. testnet ana bilgisayarına giden
  paketlerin düşürülmesi — network katmanında, üretim kodunda DEĞİL).
- **Adımlar (taslak):** (1) pozisyon açıkken (tercihen EXIT_PENDING
  aşamasında) ağ kesilir; (2) bot davranışı izlenir: GET transport
  retry (canary_exchange.py L153-184, 3 deneme + backoff), 429/418
  soğuması (L131-150), imzalı GET'lerin -1021'de taze timestamp'le
  kendini iyileştirmesi (L172-178); (3) çıkış akışında
  `EXIT_PENDING_UNCONFIRMED` yazılır — kesintide flat İDDİA EDİLMEZ
  (L3220-3230; sabit L229); (4) ağ geri gelince `_progress_exit`
  X_UNCONFIRMED yolunun taze positionRisk ile devam ettiği (L4036-4049)
  ve flat doğrulamasının TAMAMLANDIĞI kanıtlanır; (5) ikincil yol:
  bot SIGTERM ile durdurulup yeniden başlatılır → `startup_reconcile`
  (L914-1013) borsa↔defter mutabakatı yapar, askıda emirleri çözer
  (L962-973), koruma temizliklerini kurtarır (L989-993).
- **Beklenen sonuç:** kesinti boyunca hiçbir "pozisyon yok" varsayımı,
  hiçbir kör POST; yeniden bağlanma/restart sonrası durum TUTARLI.
- **Geçiş kriteri:** kesinti penceresi günlüklerinde yalnız
  ExchangeUnavailable/X_UNCONFIRMED kayıtları; yeniden bağlantı sonrası
  positionRisk ↔ defter tutarlı; emir çoğaltması YOK. Ret: kesintide
  flat yazılması veya emir tekrarı (P0).
- **Üretim kod referansı:** KISMEN VAR — REST yoklaması bazlı dayanıklılık
  (canary_exchange.py L64-67, L131-184; canary_live.py L3220-3230,
  L4036-4049, L914-1013). **WebSocket/user-data-stream canlı akış
  entegrasyonu ÜRETİMDE YOK** — `canary_account_uds.py` (listenKey/WS
  istemcisi) ve `canary_account_reconcile.py` (REST↔UDS mutabakat) VAR
  ama GÖLGE/TEŞHİS modundadır; canlı emir yoluna bağlı DEĞİLDİR
  (her iki modülün başlık dokümanı: "canlı akışa bağlı değil").
  Ayrı geliştirme önerisi: §11 E2.

### S05 — POST timeout (yanıt gelmeyen emir — bilinmeyen emir sonucu)

- **Amaç:** POST yanıtının gelmemesi durumunda emrin UNKNOWN işaretlendiğini,
  KÖRLEMESİNE yeniden POST EDİLMEDİĞİNİ ve client id ile çözüldüğünü
  testnette kanıtlamak.
- **Önkoşul:** A2-S05 onayı; hata-enjeksiyon altyapısı (operatör
  kontrollü, yalnız koşum makinesinde: POST isteklerini istemci
  timeout'u aşacak şekilde geciktiren/düşüren proxy — test harness
  gereksinimi; üretim kodunda DEĞİŞİKLİK YOK).
- **Adımlar (taslak):** (1) enjeksiyon proxy'si tek bir POST
  `/fapi/v1/order` isteğini karartır; (2) bot giriş (veya çıkış) emri
  gönderir; (3) `requests.RequestException`/5xx → `UnknownResult`
  (canary_exchange.py L78-88, L203-211, L216-224) yükselir; (4) bot
  davranışı izlenir: ENTRY'de `O_UNKNOWN` + kararın tüketilmesi
  (L2387-2396), EXIT'te `EXIT_UNKNOWN` (L3275-3281), PROTECT'ta
  UNKNOWN + çözümleme sözü (L3014-3017); (5) mutating isteğin
  transport-seviyesinde ASLA yeniden denenmediği doğrulanır (L164-166);
  (6) çözümleme: client id ile sorgu (L3767-3768; `_progress_exit`
  X_UNKNOWN L4050-4088) ve/veya borsa-tarafı durum kurtarma.
- **Beklenen sonuç:** borsada EN FAZLA BİR emir (karartılan istek ya
  ulaştı ya ulaşmadı — ikisi de tek sonuç); defterde UNKNOWN satırı;
  çözümleme sonrası durum borsa gerçeğiyle değişir.
- **Geçiş kriteri:** borsa emir geçmişi dökümünde aynı intent için TEK
  emir; UNKNOWN satırı çözülmüş. Ret: çift emir (P0 — idempotency
  ihlali).
- **Üretim kod referansı:** VAR — canary_exchange.py L78-88, L164-166,
  L203-224; canary_live.py L2387-2396, L3275-3281, L3014-3017,
  L3744-3820, L4050-4088. Hata-enjeksiyon aracı ÜRETİMDE YOK (§11 E4).

### S06 — clientOrderId idempotency (aynı kimlikle tekrar gönderim)

- **Amaç:** aynı clientOrderId ile ikinci bir POST'un YENİ emir
  AÇMADIĞININ kanıtlanması (kod tarafı garanti + borsa tarafı davranış).
- **Önkoşul:** A2-S06 onayı. Kanıt iki katmanlıdır: (a) KOD KATMANI —
  üretim, intent-anchor deseniyle aynı cid'yi ASLA iki kez POST etmez;
  (b) BORSA KATMANI — aynı `newClientOrderId` ile ikinci POST'un
  reddedilmesi testnet üzerinde DENEYSEL olarak gösterilir.
- **Adımlar (taslak):** (1) kod katmanı kanıtı: giriş cid'si POST
  ÖNCESİ deftere yazılır (INTENT anchor — L2338-2357: cid =
  `C281E{seq}`, L199 `CLIENT_PREFIX="C281"`); UnknownResult'ta kör
  POST YOK (L2387-2396); çıkış cid'si deneme sayılı
  (`C281X{pos_id}n{attempt}` L3256-3259); koruma cid'si DETERMİNİSTİK
  (`C281P{pos_id}` L2983 — yeniden yerleştirmede upsert, yeni emir
  açılmadan aynı kimlik sorgulanır, L4504-4531); (2) borsa katmanı
  kanıtı (operatör deneyi, BOT YOLU DIŞINDA, ayrı onay): testnet
  API'siyle aynı `newClientOrderId` ile iki POST → ikincinin reddi
  (hata kaydı ekran görüntüsü/dökümü; kimlik örneği cid kendisi,
  anahtar DEĞİL); (3) restart katmanı: açık pozisyonla restart →
  `startup_reconcile` + `_verify_protections` aynı deterministik
  koruma cid'siyle sorgular → borsada TEK stop emri.
- **Beklenen sonuç:** tüm koşum boyunca her intent için borsada en
  fazla bir emir; deterministik cid'lerin yeniden gönderimde emir
  ÇOĞALTILMADIĞI openAlgoOrders dökümüyle kanıtlanır.
- **Geçiş kriteri:** üç katman kanıtının tümü. Ret: aynı cid'li ikinci
  emrin borsada AÇILMASI (P0).
- **Üretim kod referansı:** KISMEN VAR — intent-anchor + deterministik
  cid deseni (L199, L2338-2357, L2983, L3256-3259); **borsa-tarafı
  duplicate davranışının programatik doğrulaması ÜRETİMDE YOK — ayrı
  geliştirme/deney önerisi** (§11 E6): kod bilinçli olarak bu yolu
  hiç üretmez, bu yüzden kanıt yalnız deneylerle gelir.

## 5. Aşama 3 — ENTRY_PAUSE / authorization kapılarının gerçek davranışı

**Durum: PLANNED / PENDING_CREDENTIAL** — **kapı TESTLERİ gerçek emir
istemez; ancak açık kapıdaki TEK doğrulama emri gerçek testnet emri
GEREKTİRİR → A3 onayı şarttır.**

- Beklenen gözlem: (1) ENTRY_PAUSE=1 iken (kalıcı bayrak; pause risk
  döngüsünü etkilemez — canary_live.py L291-300 açıklaması) yeni giriş
  emri REDDEDİLİR — istek borsaya İSTEK BİLE GİTMEZ (`_entry_submission_guard`
  L1980-2004, flock altında SON KEZ okuma — L2300-2301); (2)
  GLOBAL_ENTRY_AUTHORIZED kapalıyken giriş reddedilir; (3) `entry-auth
  grant` (canary_control.py L312-351; onay dizesi "GRANT <süreç-örneği>
  EXPIRES <UTC>"; TTL üst sınırı 7200 s — canary_entry_auth.py L62)
  sonrası kapı AÇILIR; (4) grant süresi bitince tekrar KAPALI; (5)
  revoke marker dosyası kanalı DB kilitli olsa bile REVOKE kazandırır.
- Kabul: her alt durum için RED/İZİN kanıtı log satırı +
  risk_events/entry_auth_audit kaydı + borsa tarafında emir İZİ
  YOKLUĞU (testnet açık-emir/emir-geçmişi sorgusuyla çapraz doğrulama).
  Ret: kapalıyken emir borsaya ulaşırsa (P0 hatası).
- Geri alma: kapıları kapalı durumda bırak (fail-closed yön).

## 6. Aşama 4 — SL / flip çıkış akışı + koruma senaryoları

**Durum: PLANNED / PENDING_CREDENTIAL** — **GERÇEK TESTNET EMRİ GEREKTİRİR →
HER SENARYO ÖNCESİ AYRI OPERATÖR ONAYI (A4-S07/S08/S10/S11) ŞARTTIR.**

v1 ana gözlemleri korunur: (1) STOP_MARKET CONDITIONAL koruma
(closePosition=true, workingType=MARK_PRICE — başlık sözleşmesi
canary_live.py L18-21) borsada DOĞRULANANA dek pozisyon PROTECTED
SAYILMAZ; (2) −5 USDT eşik simülasyonunda SAFE_EXIT (S10); (3) ters
sinyalde (flip) ÖNCE reduce-only çıkış → flat → sonraki değerlendirmede
yeni yön (aynı sembolde ikinci pozisyon ASLA açılmaz — başlık L52-55);
(4) −10 toplamda HALT durum makinesi (S11).

### S07 — Stop-loss emri oluşturma/iptal/tetiklenme

- **Amaç:** koruma emrinin oluşturulma, borsada doğrulanma, dışarıdan
  iptal edilme (yeniden yerleştirme) ve tetiklenme (pozisyonu kapatma)
  zincirlerinin tamamının testnet kanıtı.
- **Önkoşul:** A4-S07 onayı; açık testnet pozisyonu.
- **Adımlar (taslak):** (1) **oluşturma:** giriş fill'i sonrası
  `_place_protection` (L2913-3037) STOP_MARKET CONDITIONAL gönderir
  (closePosition=true, MARK_PRICE, cid=`C281P{pos_id}` L2983); -2021
  ("immediately trigger") reddi sınıflandırılır → P_FAILED + anında
  çıkış (L3018-3030, `is_immediately_trigger` canary_exchange.py
  L104); (2) **doğrulama:** `_verify_protection_order` (L3039-3115)
  openAlgoOrders/query_algo_order ile YALNIZ ÇALIŞAN (NEW) algo emrini
  doğrular (terminal algo AKTİF STOP SAYILMAZ — L3061-3069); echo
  trigger stop-risk SÖZLEŞMESİYLE yeniden doğrulanır
  (`_stop_contract_check` L3116-3147); (3) **defter-dışı iptal:**
  operatör stop'u testnet arayüzünden İPTAL EDER → `_verify_protections`
  (L4472-4531) korumanın kaybolduğunu görür, pozisyon açıksa YENİDEN
  yerleştirir (PROTECTION_LOST yolu L4525-4531); (4) **tetiklenme:**
  fiyat (mark) trigger'ı geçer → stop market emri pozisyonu kapatır →
  bot `_resolve_unexpected_flat`/P_TRIGGERED yoluyla çözer (L1015+,
  L4514-4523) ve flat doğrulamasıyla kapatır; (5) **normal temizlik:**
  flat sonrası koruma artığı `cancel_algo_order` (canary_exchange.py
  L393-401) ile temizlenir (`_cleanup_protection_after_flat` L3456,
  `_cleanup_protection_verified` L3590,
  `recover_pending_protection_cleanups` L3685).
- **Beklenen sonuç:** her alt zincirde borsa-tarafı kanıt (algoOrder
  kimliği, döküm, fill); korumasız pencere YOK (closePosition=true).
- **Geçiş kriteri:** doğrulanmadan PROTECTED işaretlenmemesi; defter-dışı
  iptalde yeniden yerleştirme kanıtı; tetiklemede flat + kapanış
  muhasebesi. Ret: sahte PROTECTED, korumasız kalan pozisyon (P0).
- **Üretim kod referansı:** VAR (yukarıdaki satırlar).

### S08 — Pozisyonun kısmi kapatılması (partial close)

- **Amaç:** kısmi çıkış fill'i sonrası KALAN miktarın yeni idempotent
  intent ile kapatıldığını ve defter-dışı kısmi kapatmanın DRIFT
  olarak algılandığını kanıtlamak.
- **Önkoşul:** A4-S08 onayı; seyrek defterli sembolde açık pozisyon.
- **Adımlar (taslak):** (1) **bot-yollu kısmi çıkış:** SAFE_EXIT (S10)
  veya flip çıkışında reduce-only MARKET emri seyrek defterde kısmi
  dolar → `EXIT_PARTIAL` (X_PARTIAL, L3296-3297); `_progress_exit`
  (L4029-4117) kalanı takip eder; YENİ intent YALNIZ mevcut emir
  terminal + DOĞRULANMIŞ kalan miktar için açılır (L4099-4117; kör
  yeniden gönderme YOK); gerçek miktar positionRisk'ten okunur
  (L3219-3236, L4090-4097); -2022 reduceOnly reddi → pozisyon flat
  olabilir → yeniden sorgu (L3282-3289); (2) **defter-dışı kısmi
  kapatma:** operatör pozisyonun YARISINI testnet arayüzünden elle
  kapatır → `_drift_check` SIZE_MISMATCH üretir + giriş kilidi
  (L4547-4551, L4557-4558); tam kapatılırsa FLAT_UNRESOLVED/
  `_resolve_unexpected_flat` yolu (L4542-4546).
- **Beklenen sonuç:** (1)'de kalanın kapanması + flat doğrulaması;
  (2)'de drift görünür + giriş kilitli + alarm.
- **Geçiş kriteri:** partial kalanının SIFIRA inmesi kanıtlanana dek
  çıkış akışının sürmesi; defter-dışı değişikliğin sessiz kalmaması.
- **Üretim kod referansı:** VAR — L3241-3300, L4029-4117,
  L4533-4596.

### S10 — SAFE_EXIT senaryosu (−5 USDT pozisyon kesici)

- **Amaç:** −5 USDT pozisyon eşik aşımında SAFE_EXIT → reduce-only
  MARKET çıkış → flat doğrulama → CLOSED zincirinin testnet kanıtı.
- **Önkoşul:** A4-S10 onayı; küçük notional'lı pozisyon (testnette
  fiyat hareketiyle eşiğin doğal aşılması beklenir; risk limitleri
  DEĞİŞTİRİLMEZ — operatör limitleri canary_risk'te merkezî).
- **Adımlar (taslak):** (1) pozisyon açılır, −5 USDT'a yaklaşması
  izlenir; (2) `rm.enforce` SAFE_EXIT aksiyonu üretir → risk_tick
  `initiate_risk_exit` çağırır (L4367-4375); (3) `initiate_risk_exit`
  (L3200-3239) gerçek miktarı positionRisk'ten okur, reduce-only
  MARKET çıkış gönderir; (4) `_check_flat_and_finalize` (L3302-3364)
  positionRisk ile FLAT doğrular — DOĞRULANMADAN CLOSED YAZILMAZ (F-b);
  (5) çıkış fiyatı/komisyonu kanıt zinciri (RESULT yanıtı → strict
  matcher → nötr fiyat sırası, L3316-3363).
- **Beklenen sonuç:** EXIT_PENDING → (fill) → flat doğrulaması →
  CLOSED + muhasebe; koruma artığı temizliği.
- **Geçiş kriteri:** flat borsa KANITI (positionRisk) + kapanış
  muhasebesi tek koşullu UPDATE (atomik çift kapanış koruması —
  `_finalize_close` L3366+). Ret: flat kanıtsız CLOSED (P0).
- **Üretim kod referansı:** VAR — L3200-3239, L3302-3364, L4367-4375.

### S11 — HALT senaryosu (−10 USDT toplam kesici + durum makinesi)

- **Amaç:** −10 USDT toplam net zararda HALT durum makinesinin tüm
  geçişlerinin ve HALT sonrası giriş REDDİNİN testnet kanıtı.
- **Önkoşul:** A4-S11 onayı; birden çok pozisyon/kayıp senaryosu
  (testnette küçük pozisyonlarla doğal tetik).
- **Adımlar (taslak):** (1) toplam net zarar −10'a ulaşınca
  `CANARY_ACTIVE → CANARY_HALT_INTENT` (L188-197 sabitler; atomik +
  kalıcı geçiş `_transition_halt` L736-754); (2) INTENT: canary'ye ait
  bekleyen giriş emirleri iptal edilir (sahiplik: C281 öneki;
  cancel/fill yarışı → yeniden sorgu; geç fill DEFTERE İŞLENİR,
  L4132-4175); (3) `CANARY_RISK_HALTED → CANARY_EXITING_ALL`: tüm
  pozisyonlar çıkışa (L4177-4193); (4) `CANARY_EXIT_RECONCILIATION`:
  tüm semboller flat + kanca emir yok + defter-dışı pozisyon notu
  (dokunulmaz) + koruma artığı temizliği (L4194-4255); (5)
  `CANARY_FLAT_VERIFIED → CANARY_HALT_LOCKED` (L4256-4258) — yalnız
  operatör açar (`operator_release` L4262-4266); (6) HALT sırasında
  giriş denemesi: `_entry_submission_guard` RED (L2001-2004) — istek
  borsaya GİTMEZ.
- **Beklenen sonuç:** zincir restart-güvenli ilerler; bilinmeyen
  emir/pozisyon varsa HALT DEVAM EDER (L4170-4174, L4246-4250).
- **Geçiş kriteri:** her geçişin risk_events kaydı (HALT_TRANSITION) +
  borsa-tarafı flat kanıtı; HALT sonrası giriş emri izi YOK.
- **Üretim kod referansı:** VAR — L188-197, L736-754, L4122-4266.

## 7. Aşama 5 — Watchdog mutabakatı + kill switch tatbikatı

**Durum: PLANNED / PENDING_CREDENTIAL** — **GERÇEK TESTNET EMRİ (defter-dışı
pozisyon/kapatma) GEREKTİREBİLİR → A5 onayı şarttır.**

- Ön koşul: watchdog tasarımı (`watchdog_design_20261207.md`, Talimat D
  §3 C3) operatör onayıyla UYGULANMIŞ olmalı. **Mevcut durumda bağımsız
  watchdog ÜRETİMDE YOK** (yalnız tasarım, PROPOSED) — bu aşama o kapıya
  BLOCKED'dır ve bu durum kanıt olarak kaydedilir. Süreç-içi mutabakat
  VAR: `_drift_check` (L4533-4596) + `_unowned_order_check`
  (L4405-4448) + `startup_reconcile` (L914-1013).
- Beklenen gözlem: (1) borsaya elle açılan DEFTER-DIŞI pozisyon →
  UNOWNED_POSITION drift + giriş kilidi (L4552-4558; canary dışı
  pozisyona DOKUNULMAZ — L939-945); watchdog uygulandıysa
  RECONCILE_FAIL → alarm + süreç durdurma; (2) defterde olup borsada
  kapatılmış pozisyon → FLAT_UNRESOLVED / `_resolve_unexpected_flat`
  (L4542-4546, L1015+); (3) kill switch tatbikatı: SIGTERM → durur,
  durmazsa SIGKILL; (4) fail-safe yönü: watchdog'un kendisi çökerse
  bot çalışmaya DEVAM eder.
- Kabul: uyuşmazlık tespiti ≤ tasarlanan çevrim süresi; alarm üretilir;
  süreç durur; tutarlı durum alarm ÜRETMEZ. Ret: sessiz uyuşmazlık
  (P0); tutarlı durumda kill.
- Kanıt: watchdog kalıcı durum dosyası + alarm kaydı + süreç tablosu
  dökümü (öncesi/sonrası pid). Geri alma: restart operatör kararı;
  testnet pozisyonları kapatılır; watchdog durumu operatör sıfırlar.

### S09 — Borsa/defter (ledger) uyuşmazlığı

- **Amaç:** defter ile borsa arasındaki her uyuşmazlık sınıfının
  algılandığını, görünür kayıt ürettiğini ve girişi KİLİTLEDİĞİNİ
  kanıtlamak.
- **Önkoşul:** A5 onayı (defter-dışı pozisyon/emir yaratma eylemleri
  gerçek testnet işlemidir).
- **Adımlar (taslak):** (1) **UNOWNED_POSITION:** operatör testnette
  elle pozisyon açar (C281 kökenli DEĞİL) → `_drift_check`
  UNOWNED_POSITION (L4552-4556) + `unowned_position_seen` latch →
  `_entry_blockers` yeni girişi ENGELLER; canary dışı pozisyona
  DOKUNULMAZ (yalnız not — L939-945, L4222-4224); (2)
  **SIZE_MISMATCH:** defterdeki pozisyonun bir kısmı elle kapatılır
  (L4547-4551); (3) **FLAT_UNRESOLVED:** defter açık, borsa flat ve
  çözülemiyor (L4542-4546); (4) **UNOWNED_ORDER:** C281 öneksiz açık
  emir (regular/algo) → latch + giriş kilidi, KANITSIZ TEMİZLENMEZ
  (`_unowned_order_check` L4405-4448; başlangıçta L974-1003); (5)
  yanlış-pozitif kontrolü: tutarlı durumda alarm ÜRETMEMELİ.
- **Beklenen sonuç:** her uyuşmazlık sınıfı risk_events'ta görünür +
  giriş kilitli; çözüm kanıt gelinceye dek latch düşmez (fail-closed).
- **Geçiş kriteri:** 4 sınıfın tümünde algı kanıtı; sessiz kalan sınıf
  YOK. Ret: latch'ın kanıtsız düşmesi (P0).
- **Üretim kod referansı:** VAR — süreç-içi taramalar (yukarıdaki
  satırlar); **bağımsız watchdog + REST↔UDS canlı mutabakat ÜRETİMDE
  YOK — ayrı geliştirme önerisi** (§11 E2/E3; `canary_account_reconcile.py`
  VAR ama gölge mod).

## 8. Aşama 6 — Alarm kanalı tatbikatı

**Durum: PLANNED / PENDING_CREDENTIAL (SMTP kimliği ayrı kapı — beklemede)**

- Ön koşul: SMTP kimlik bilgisi temin edilmiş olmalı (mevcut durum:
  kimlik bekliyor — bu aşama o kapıya bağlıdır; kimlik YINE ARANMADI).
- Beklenen gözlem: tetiklenen her alarm sınıfı (günlük kesici,
  mutabakat, kalp atışı kaybı) operatör e-postasına DÜŞER; içerikte
  durum/neden/zaman damgası var; kimlik log'a SIZMAZ.
- Kabul: örneklemeyle her alarm sınıfından en az bir teslim kanıtı.
  Ret: teslim edilememe veya kimlik sızıntısı şüphesi.
- Geri alma: yok (bilgilendirme kanalı).

## 9. Aşama 7 — Kabul kriterleri ve kanıt saklama

Genel kabul (TÜMÜ doğru olmalı; hiçbiri şimdiden karşılanmış SAYILMAZ —
hepsi PLANNED/PENDING_CREDENTIAL):

1. Aşama 1-6 kabul kriterlerinin TAMAMI geçti; S01-S11 senaryolarının
   her birinden GEÇTİ kaydı; her aşamanın kanıt paketi (günlük + exit
   kodu + borsa-tarafı döküm) arşivlendi.
2. Kapalı kapıda emir KAÇIĞI kanıtlanmadı (Aşama 3 ters-kanıtı);
   HALT/PAUSE'da borsaya giden giriş isteği izi YOK.
3. Fail-closed yönü hiçbir aşamada ihlal edilmedi (hata → izin DEĞİL
   ret); UnknownResult'ta çift emir KANITLANMADI (S05/S06).
4. Testnet hesabı temiz bırakıldı (pozisyon/açık emir yok) — kanıtı
   son positionRisk + openOrders/openAlgoOrders dökümüyle.
5. Anahtar geri alma işlemi yapıldı (§1.2).

Kanıtlar operatörün belirleyeceği ayrı teslimat dizinine yazılır; her
kanıt dosyası SHA-256 ile manifest'lenir (protocol_v1 SHA256MANIFEST
deseni; K4 OTS damgası ayrıca uzatılabilir).

## 10. Komut ve envanter listesi (ANA HATLARIYLA — KOŞULMAZ)

**Bu bölümdeki hiçbir komut bu görevde ÇALIŞTIRILMADI; koşum ancak
ilgili aşamanın operatör onayıyla yapılır. Betik adları/değişkenler
üretim kodundan okunarak listelenmiştir.**

- **Bot süreci:** `canary_runner.py` — env: `CANARY_DB` (varsayılan
  `/var/lib/futures-canary/canary_live.db`), `CANARY_LOG_DIR`
  (varsayılan `/var/log/futures-canary`), `BINANCE_KEY` /
  `BINANCE_SECRET` (L228-237; **testnet koşumu için ayrı env adları +
  ayrı DB/log yolu ÖNERİLİR — ÜRETİMDE YOK**, §11 E1), `BRAIN_DB`,
  `BRAIN_DECISION_MAX_AGE_MS`. İstemci kurulumu L237
  `BinanceFuturesClient(key, secret)` — testnet `base_url` bağlanmaz
  (§1.1).
- **Borsa istemcisi:** `canary_exchange.py` — `BinanceFuturesClient`
  (L106-121); imzalı salt-okunur uçlar L270-338; emir uçları
  `new_order` L341-361, `new_algo_order` L363-383, `cancel_order`
  L385-391, `cancel_algo_order` L393-401.
- **Operatör CLI:** `canary_control.py` — `pause`/`resume` (L129-188),
  `direction`, `policy`, `entry-auth status/grant/revoke`
  (L270-384; grant onay dizesi "GRANT <instance> EXPIRES <UTC>").
- **İzleme:** `monitor_live.py` — salt-okunur rapor; 0/1/2 çıkış kodu
  sınıflaması (v1 önerisi korunur).
- **Gölge/teşhis (canlı kapıya bağlı DEĞİL):** `canary_account_uds.py`
  (WS UDS), `canary_account_adapter.py`, `canary_account_reconcile.py`
  (REST↔UDS mutabakat) — Aşama 5/S09'da YALNIZ teşhis kanıtı olarak
  kullanılabilir, kararı DEĞİŞTİRMEZ.
- **Günlükler:** `live_orders.jsonl` (her giriş kararı/emir kaydı —
  `self._log("live_orders.jsonl", ...)` örn. L2438), `live_cycles.jsonl`
  (risk döngüsü + STARTUP_RECONCILE — L1011), `risk_events` /
  `entry_auth_audit` (DB tabloları), watchdog kalıcı durum dosyası
  (uygulanırsa). Kanıt dökümleri: `positionRisk`, `openOrders`,
  `openAlgoOrders`, emir geçmişi, userTrades.
- **Testnet ortam değişkenleri (ÖNERİ — ÜRETİMDE YOK):**
  `CANARY_TESTNET_KEY`, `CANARY_TESTNET_SECRET`, testnet DB yolu ve
  testnet `base_url` yapılandırması (§11 E1).

## 11. Üretimde eksik olan mekanizmalar (ayrı geliştirme önerileri)

Aşağıdakilerin hiçbiri bu belgeyle UYGULANMADI; her biri AYRI operatör
onayına tabi geliştirme önerisidir:

- **E1 — Testnet yapılandırma yolu:** `canary_runner.py` L237
  `base_url` geçirmez → mainnet sabiti (`canary_exchange.py` L48).
  İstemci constructor'ı parametreyi DESTEKLER (L112-117); koşucuya
  testnet uç + ayrı env adları + ayrı DB/log yolu bağlanmalı.
- **E2 — WS/UDS canlı entegrasyonu:** `canary_account_uds.py` VAR ama
  gölge/teşhis modu; canlı emir yolu REST yoklamasıdır. Disconnect
  algısı istek-bazlıdır (ExchangeUnavailable); sürekli bağlantı durumu
  makinesi YOK.
- **E3 — Bağımsız watchdog süreci:** yalnız tasarım
  (`watchdog_design_20261207.md`, PROPOSED); süreç-içi `_drift_check`
  var ama bot çökerse mutabakat da düşer. Aşama 5 bu kapıya BLOCKED.
- **E4 — Hata-enjeksiyon altyapısı:** S05 (POST timeout) gerçek
  testnette koşum makinesinde gecikme/karartma proxy'si ister;
  üretimde/test kütüphanesinde böyle bir araç YOK.
- **E5 — SMTP alarm kanalı:** kimlik bekliyor (Aşama 6 kapısı).
- **E6 — clientOrderId duplicate doğrulaması:** borsa-tarafı "aynı
  kimlik → reddin" davranışının programatik kanıtı üretimde YOK (kod
  bu yolu bilinçli olarak hiç üretmez; kanıt ancak deneylerle gelir).
- **E7 — Resting LIMIT giriş:** üretim girişleri yalnız MARKET
  (L2343-2345); "bekleyen LIMIT giriş + iptal onayı" senaryosu bot
  yolundan üretilemez — iptal onayı S01/S02/S07/S11 yollarıyla sınanır.

## 12. Riskler ve sınırlamalar (v1'den korunur + ek)

- **Testnet likiditesi gerçeği temsil etmez:** emir defteri seyrek;
  slippage, fill oranı, partial-fill sıklığı ve STOP tetik davranışı
  mainnet'ten FARKLI olabilir. Testnet PASS, mainnet davranış garantisİ
  DEĞİLDİR. (Not: seyrek defter S01/S08 için FAYDALIdır — kısmi dolum
  doğal üretilir.)
- **Testnet uçları değişebilir:** taban adresi ve davranışlar koşum
  anında güncel dokümandan teyit edilmelidir.
- **Testnet anahtarı bile sızdırılmamalı:** gizli dosya + maskeleme
  (§1.2); log'lara kimlik YAZILMAZ.
- **Operatör onay kapıları:** A0 (anahtar + testnet ucu), A1 (salt-okunur
  koşum), A2-S01…S06, A3, A4-S07/S08/S10/S11, A5, A6 (alarm) — HER
  gerçek-emir/ağ adımı AYRI onay ister; tek eksik kapı ilgili aşamayı
  BLOCKED yapar (sessiz atlama YOKTUR).
- **Hata-enjeksiyon riski:** S05 proxy'si YALNIZ koşum makinesinde,
  YALNIZ testnet ana bilgisayarına yönlendirilir; mainnet trafiğine
  dokunmaz (yanlışlıkla uygulanması P0).
- Testnet verisi silinebilir/ağ kesintisi olabilir; kanıtlar koşum
  ANINDA arşivlenmelidir (sonradan tekrar elde edilemeyebilir).
- **Kapsam:** yalnız Binance USDⓈ-M futures; MEXC ve spot DIŞARIDA.

---

**PROPOSED — TASARIM — UYGULAMA/ÇALIŞTIRMA OPERATÖR ONAYI GEREKLİDİR.
BELGE DURUMU: `WAITING_FOR_OPERATOR_TESTNET_CREDENTIAL` — hiçbir aşama
başlatılmadı, hiçbir aşama tamamlandı SAYILMAZ.**
