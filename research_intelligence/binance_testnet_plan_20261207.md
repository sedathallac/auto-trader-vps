# Binance Futures Testnet Uçtan Uca Planı (Talimat D §3 C5)

Tarih: 2026-12-07 — Kapsam: canlı-hazırlık bileşenlerini (emir gönderimi,
mutabakat, watchdog, risk limitleri, ENTRY_PAUSE/authorization akışı)
YALNIZ Binance USDⓈ-M FUTURES TESTNET üzerinde uçtan uca doğrulamak.
**Bu belge PLANDIR — ÇALIŞTIRMA AYRI OPERATÖR ONAYI GEREKTİRİR.**
Hiçbir koşum yapılmadı; aşağıda komut taslağı YOKTUR (uygulama yok).

## 1. Politika ve ön koşullar

- **Yalnız TESTNET anahtarları.** Gerçek (mainnet) anahtar bu planda
  KULLANILMAZ. Withdraw yetkisi zaten politik olarak kapalıdır; testnet
  anahtarı da hiçbir gerçek fon'a erişemez.
- Testnet REST taban adresi mainnet'ten farklıdır (`canary_exchange.py`
  L48'de `BASE_URL = "https://fapi.binance.com"` SABİT — testnet adresi
  ancak operatör onaylı ayrı yapılandırma yoluyla bağlanabilir; bu belge
  o değişikliği TALEP ETMEZ, gereksinim olarak kaydeder).
- Kapsam dışı: MEXC, spot, gerçek fon hareketi, canlı VPS süreçleri.

**PROPOSED** — TASARIM — UYGULAMA/ÇALIŞTIRMA OPERATÖR ONAYI GEREKLİDİR

## 2. Aşama 0 — Testnet hesap/anahtar hazırlığı (operatör ELLE)

- Operatör testnet hesabını açar, yalnız-oku + emir yetkili (withdraw
  yetkisi OLMAYAN) API anahtarı üretir; IP kısıtı yalnız koşum makinesi.
- Anahtar ayrı bir gizli dosyada tutulur; repo'ya, log'a, teslimat
  dizinine ASLA yazılmaz (okuma kuralı: ajan gizli dosyaları OKUMAZ —
  anahtarı yalnız operatör yükler).
- Kabul: anahtar testnet bakiyesini okuyabiliyor ve emir yetkisi
  doğrulanmış. Kanıt: operatör notu + testnet hesap bakiyesi ekranı.
- Geri alma: anahtar testnet arayüzünden silinir.

## 3. Aşama 1 — Salt-okunur bağlantı doğrulaması

- Beklenen gözlem: imzalı `GET /fapi/v2/account` ve `GET /fapi/v2/
  positionRisk` (canary_exchange.py L270-275) testnet tabanından bakiye/
  boş pozisyon listesi döndürür; saat senkronu (`server_time`, L240)
  makul sapma içinde.
- Kabul kriteri: bakiye okunuyor, pozisyon listesi boş/hesapla tutarlı,
  imzalama hatası yok. Ret: 4xx/5xx, imza hatası, zaman sapması > eşik.
- Kanıt türü: koşum günlüğü + çıkış kodu (monitor_live.py'deki 0/1/2
  sınıflaması önerilir). Geri alma/temizlik: gerekmez (salt-okunur).

## 4. Aşama 2 — Tek emir açma/kapama (minimum notional)

- Beklenen gözlem: testnete özgü bir sembolde (testnet BTCUSDT vb.)
  min notional'ı geçen TEK MARKET giriş → fill onayı → hemen ardından
  reduce-only MARKET kapanış → positionRisk ile FLAT doğrulaması
  (canary_live.py §2 akışı: FLAT doğrulanmadan CLOSED YAZILMAZ — F-b).
- Kabul: emir zinciri (POST → fill → kapanış → flat) uçtan uca tamam;
  defter (`positions` tablosu) ile REST pozisyonu tutarlı; komisyon
  kaydı (AŞAMA 5.2 fill defteri deseni) alınıyor.
- Ret: bilinmeyen emir sonucu (POST timeout) çözümsüz kalırsa, flat
  doğrulanamazsa, çift pozisyon oluşursa.
- Kanıt: order id / trade id / fill kayıtları + günlük + exit kodu.
- Geri alma: pozisyonlar reduce-only ile elle kapatılır; açık emirler iptal edilir; testnet defteri arşivlenip sıfırlanır.

## 5. Aşama 3 — ENTRY_PAUSE / authorization kapılarının gerçek davranışı

- Beklenen gözlem: (1) ENTRY_PAUSE=1 iken (canary_live.py L314 kalıcı
  bayrak) yeni giriş emri REDDEDİLİR — borsa tarafına İSTEK BİLE
  GİTMEZ; (2) GLOBAL_ENTRY_AUTHORIZED KAPALI iken (grant yok) giriş
  reddedilir; (3) `entry-auth grant` (canary_control.py; onay dizesi
  "GRANT <süreç-örneği> EXPIRES <UTC>", TTL ≤ 7200 s —
  canary_entry_auth.py L62) sonrası kapı AÇILIR; (4) grant süresi
  bittiğinde tekrar KAPALI; (5) revoke marker dosyası kanalı DB kilitli
  olsa da REVOKE kazandırır.
- Kabul: her alt durum için RED/İZİN kanıtı log satırı + borsa
  tarafında emir İZİ YOKLUĞU (testnet açık-emir sorgusuyla çapraz
  doğrulama). Ret: kapalıyken emir borsaya ulaşırsa (P0 hatası).
- Kanıt: risk_events / entry_auth_audit kayıtları + testnet emir
  geçmişi ekranı/dökümü.
- Geri alma: kapıları kapalı durumda bırak (fail-closed yön).

## 6. Aşama 4 — SL / flip çıkış akışı

- Beklenen gözlem: (1) STOP_MARKET CONDITIONAL koruma (closePosition=
  true, workingType=MARK_PRICE — canary_live.py L18-21) borsada
  DOĞRULANANA dek pozisyon PROTECTED sayılmaz; (2) −5 USDT pozisyon
  eşik模拟inde SAFE_EXIT → reduce-only MARKET çıkış → flat doğrulama;
  (3) ters sinyalde (flip) ÖNCE reduce-only çıkış → flat → ancak sonraki
  değerlendirmede yeni yön; (4) −10 toplamda HALT durum makinesi
  (canary_live.py L188-197) CANARY_HALT_LOCKED'a kadar ilerler.
- Kabul: her adımın borsa-tarafı kanıtı (algoOrder sorgusu, fill, flat);
  HALT sonrası giriş denemesi RED.
- Ret: koruma doğrulanmadan pozisyon KORUMALI işaretlenirse; flip'te
  aynı sembolde ikinci pozisyon açılırsa; HALT atlanırsa.
- Kanıt: koruma emri algoritma kimlikleri + exit zinciri günlükleri.
- Geri alma: tüm pozisyonlar kapatılır, koruma emirleri iptal edilir.

## 7. Aşama 5 — Watchdog mutabakat + kill switch tatbikatı

- Ön koşul: watchdog tasarımı (watchdog_design_20261207.md, Talimat D
  §3 C3) operatör onayıyla uygulanmış olmalı; uygulanmadıysa bu aşama
  BLOCKED'dir ve bu durum kanıt olarak kaydedilir.
- Beklenen gözlem: (1) borsaya elle açılan DEFTER-DIŞI pozisyon →
  watchdog RECONCILE_FAIL (UNOWNED_POSITION) → alarm + süreç durdurma;
  (2) defterde olup borsada kapatılmış pozisyon → MISSING_ON_EXCHANGE
  → aynı zincir; (3) kill switch tatbikatında bot SIGTERM ile durur,
  durmazsa SIGKILL; (4) fail-safe yönü: watchdog'un kendisi çökerse
  bot çalışmaya DEVAM eder (yanlışlıkla durdurma yok).
- Kabul: uyuşmazlık tespiti ≤ tasarlanan çevrim süresi; alarm üretilir;
  süreç durur; yanlış-pozitif tatbikatı (tutarlı durum) alarm ÜRETMEZ.
- Ret: uyuşmazlık sessiz kalırsa (P0); tutarlı durumda kill tetiklenirse.
- Kanıt: watchdog kalıcı durum dosyası + alarm kaydı + süreç tablosu
  dökümü (öncesi/sonrası pid).
- Geri alma: bot elle yeniden başlatılır (restart operatör kararı),
  testnet pozisyonları kapatılır, watchdog durumu operatör sıfırlar.

## 8. Aşama 6 — Alarm kanalı tatbikatı

- Ön koşul: SMTP kimlik bilgisi temin edilmiş olmalı (mevcut durum:
  kimlik bekliyor — bu aşama o kapıya bağlıdır).
- Beklenen gözlem: tetiklenen her alarm sınıfı (günlük kesici,
  mutabakat, kalp atışı kaybı) operatör e-postasına DÜŞER; içerikte
  durum, neden, zaman damgası vardır; kimlik bilgisi log'a SIZMAZ.
- Kabul: örneklemeyle her alarm sınıfından en az bir teslim kanıtı.
- Ret: teslim edilememe veya kimlik sızıntısı şüphesi.
- Kanıt: alınan e-posta başlıkları + gönderim günlüğü (kimlik YOK).
- Geri alma: yok (bilgilendirme kanalı).

## 9. Aşama 7 — Kabul kriterleri ve kanıt saklama

Genel kabul (TÜMÜ doğru olmalı):
1. Aşama 1-6 kabul kriterlerinin TAMAMI geçti; her aşamanın kanıt
   paketi (günlük + exit kodu + borsa-tarafı döküm) arşivlendi.
2. Kapalı kapıda emir KAÇIĞI kanıtlanmadı (Aşama 3'ün ters-kanıtı).
3. Fail-closed yönü hiçbir aşamada ihlal edilmedi (hata durumunda
   izin DEĞİL ret üretildi).
4. Testnet hesabı temiz bırakıldı (pozisyon/açık emir yok) — kanıtı son
   positionRisk dökümüyle.
Kanıtlar operatörün belirleyeceği ayrı teslimat dizinine yazılır; her
kanıt dosyası SHA-256 ile manifest'lenir (protocol_v1 SHA256MANIFEST
deseni).

## 10. Riskler ve sınırlamalar

- **Testnet likiditesi gerçeği temsil etmez:** emir defteri seyrek;
  slippage, fill oranı ve STOP tetik davranışı mainnet'ten FARKLI
  olabilir. Testnet PASS, mainnet davranış garantisİ DEĞİLDİR.
- **Testnet anahtarı bile sızdırılmamalı:** anahtar kod/ortam değişkeni
  yerine operatör-yüklemeli gizli dosyada; log'lara maskeli.
- **Operatör onay kapıları:** Aşama 0 anahtar üretimi, testnet taban
  adresi yapılandırması, her aşamanın koşumu ve watchdog uygulaması AYRI
  AYRI operatör onayı ister; tek eksik kapı ilgili aşamayı BLOCKED yapar
  (sessiz atlama YOKTUR).
- Testnet verisi silinebilir/ağ kesintisi olabilir; kanıtlar koşum ANINDA
  arşivlenmelidir (sonradan tekrar elde edilemeyebilir).

**PROPOSED** — TASARIM — UYGULAMA/ÇALIŞTIRMA OPERATÖR ONAYI GEREKLİDİR

---

## EK (2026-12-08): TALİMAT F §7 EKLEMELERİ — emir-yaşam döngüsü uç durumları

Talimat F §7 gereği plana eklenen senaryolar (Aşama 2 ile Aşama 3
arasına Aşama 2A olarak yerleşir; hepsi YALNIZ testnet, koşum AYRI
operatör onayıyla):

### Aşama 2A — Emir yaşam döngüsü uç durumları (ek senaryolar)

| # | Senaryo | Beklenen gözlem | Kabul kriteri |
|---|---|---|---|
| 1 | **Partial fill + kalanın iptali** | LIMIT emir kısmi dolar; kalan miktar `DELETE /fapi/v1/order` ile iptal edilir; `executedQty < origQty` kalıcı kaydedilir | İptal SONRASI emir durumu `CANCELED` REST'ten DOĞRULANIR; defter YALNIZ dolan miktarı taşır; kalan miktar için pozisyon YOK |
| 2 | **İptal onayının doğrulanması** | İptal isteğinin yanıtı (orderId + status) ile bağımsız `GET /fapi/v1/order` sorgusu UYUŞUR | Yanıt ve sorgu aynı `status`/`executedQty` döner; uyuşmazlıkta emir "bilinmeyen durum" sayılır ve izleyen çevrimde çözülmeden yeni emir YOK |
| 3 | **Ağ kopması** | Aktif pozisyon + koruma emri varken istemci ağı kesilir; bağlantı dönünce durum toparlanır | Dönüşte positionRisk + açık-emir sorgusu defterle mutabık; koruma emri (STOP_MARKET) kesintide borsada yaşıyordu; defter-borsa farkı yok |
| 4 | **POST timeout / bilinmeyen emir sonucu** | Emir POST'u zaman aşımına uğrar; sonuç BİLİNMEYENDİR | Körlemesine yeniden gönderim YOK (canary_live.py §2.3 sözleşmesi); `clientOrderId` ile sorgu → emir yerleştiyse durum alınır, yerleşmediyse (emir yok + -2013) güvenli yeniden deneme kararı kayıtlı |
| 5 | **ClientOrderId idempotency** | AYNI `clientOrderId` ile ikinci POST | Borsa duplicate reddi veya orijinal emir döner; ÇİFT pozisyon OLUŞMAZ; id anahtarının (süreç-örneği + çevrim + sembol) tekliği kanıtlanır |
| 6 | **Stop + partial close** | Pozisyon yarısını reduce-only ile kapat → kalan pozisyon için koruma emri YENİDEN hesaplanır/doğrulanır | Kalan miktar için STOP_MARKET yakın tetikte tetiklenir veya manuel tetikle test edilir; defter kalan miktarı taşır; toplam kayıp bütçesi (−5 eşik) AŞILMAZ |
| 7 | **Borsa/defter mutabakatı (bağımsız)** | Aşama 5 (watchdog) ÖNCESİ, bot-dışı bağımsız kontrol: REST positionRisk ↔ `positions` tablosu | MISSING_ON_EXCHANGE / UNOWNED_POSITION / SIZE_MISMATCH sınıflandırması (canary_risk.reconcile L556 semantiği) uygulanır; tolere edilen fark YALNIZ stepSize ızgarası içi (C3 kapanışı §4) |

### Anahtar bağımsızlığı (talimat şartı — pekiştirme)

Testnet anahtarı YALNIZ testnet hesabına ait OLALI ve mainnet hesabının
anahtarından TAMAMEN bağımsız üretilmelidir (aynı anahtar materyalinin
yeniden kullanımı YASAK; testnet anahtarının mainnet hesabına hiçbir
erişimi olmamalıdır). Anahtar yüklemesi operatör ELLE yapar; ajan
gizli dosyaları OKUMAZ.

### Mevcut durum kaydı (2026-12-08)

**`WAITING_FOR_OPERATOR_TESTNET_CREDENTIAL`** — testnet anahtarı
temin edilmemiştir; bu görevde HİÇBİR credential dosyası aranMADI veya
açıLMADI (talimat §7), hiçbir testnet işlemi koşulMADI. Aşama 0
tamamlanana dek Aşama 1-2A-3-4-5-6'nın TAMAMI BLOCKED'dır.

**EK Sınıflandırması: PROPOSED** (plan eklemesi; koşum YOK; credential
bekleniyor — `WAITING_FOR_OPERATOR_TESTNET_CREDENTIAL`).
