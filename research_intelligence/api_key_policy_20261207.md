# API ANAHTARI POLİTİKASI (Talimat D §3 C6)

Tarih: 2026-12-07 · Worktree: research/integration-20261206
Durum: TASARIM/POLİTİKA TASLAĞI. **UYGULAMA — OPERATÖR ONAYI GEREKLİDİR,
HENÜZ UYGULANMADI.** Bu belge anahtar OLUŞTURMAZ, saklamaz, döndürmez.

---

## A. Temel ilke: anahtarlar AJAN ORTAMINDA YOK

Mevcut kod gerçeği: `canary_runner.py:229-230` anahtarı yalnız
`os.environ.get("BINANCE_KEY")` / `BINANCE_SECRET` ile okur;
`BinanceFuturesClient.__init__` (canary_exchange.py:112) onu parametre
olarak alır ve imzalamada kullanır (127, 197: `X-MBX-APIKEY`). — **VERIFIED**

Politika (PROPOSED): ajan (bu worktree'de çalışan hiçbir oturum/araç)
gerçek anahtara ERİŞEMEZ. Operatör anahtarları kendi ortamında tutar
(ör. VPS'te root'a özel dosya veya systemd `EnvironmentFile=` ile
0600 izinli, ajana okunamayan birim dosyası) ve bot sürecine kendi
yöntemiyle verir. Kalıcı kural: **ajan .env / gizli dosya / gerçek
anahtar OKUYAMAZ; her görev talimatında bu yasağun yazılı olması
beklenir, yazılmasa da varsayılan davranış RED'dir.** — **PROPOSED**

## B. Yetki kapsamı (Binance USDⓈ-M Futures)

1. Yalnızca **işlem (trade)** yetkisi: emir gönderme/iptal/pozisyon okuma.
2. **Para çekme (withdraw) yetkisi KAPALI** — anahtar oluşturulurken
   withdraw kutusu işaretlenmez; mevcut anahtarda açık bulunursa anahtar
   derhal iptal edilip yenisi alınır.
3. **IP kısıtlaması ZORUNLU**: anahtar yalnızca bot sürecinin çalıştığı
   VPS çıkış IP'sine bağlanır. IP'siz anahtar politikaya AYKIRIDIR,
   kullanılamaz.
4. Okuma (read) yetkisi pozisyon/hesap mutabakatı için kalabilir;
   transfer (universal transfer) yetkisi GEREKMEZ → KAPALI.
— **PROPOSED** (operatör Binance panelinde uygular; panel durumu
kanıt dosyası olarak prelive kontrol listesine eklenir, bkz.
prelive_checklist_20261207.md §I).

## C. Anahtar rotasyonu

- Düzenli rotasyon: her 90 günde bir (maksimum); rotasyon = yeni anahtar
  oluştur (aynı §B kurallarıyla) → bot sürecini durdur → env/EnvironmentFile
  güncelle → süreç başlat → `ENTRY_PAUSE` ve risk durumlarının devamlılığını
  doğrula → eski anahtarı Binance panelinden SİL.
- Rotasyon sırasında pozisyon AÇIK KALIR; stop/koruma emirleri borsa
  tarafında zaten duruyor (SL yerleşimi `sl_placement.py`); bot sürecinin
  kapalı olduğu pencereyi operatör saat seçer (düşük volatilite).
- Rotasyon kanıtı: eski+ yeni anahtarın İLK 4 karakteri ve panel
  ekran görüntüsü/silme teyidi operatör kaydında tutulur (tam anahtar ASLA).
— **PROPOSED**

## D. Sızdırma şüphesinde acil iptal prosedürü

1. **İptal önce, soruşturma sonra**: Binance panelinden anahtar anında
   silinir (para çekme yetkisi kapalı olduğu için tek kalan risk, trade
   yetkisinin kötüye kullanımıdır — sınırlı ama gerçektir).
2. Borsa tarafındaki açık emirler panelden iptal edilir; pozisyonlar
   operatör kararıyla yönetilir (bot durdurulur: `canary_control.py
   pause` — canary_control.py:129 — giriş kapısı kapanır; entry yetkisi
   zaten grant'sız OFF'tur, canary_entry_auth.py:13).
3. Soruşturma: hangi log/dosya/terminalde parça göründüğü tespit edilir;
   kanıt toplanır (log satırı, zaman damgası, süreç adı).
4. Yeni anahtar yalnız sızıntı kaynağı kapatıldıktan sonra verilir.
— **PROPOSED**

## E. Maskeleme ve log kuralı

- Anahtarın HİÇBİR PARÇASI (ilk/son 4 karakter dahil) loglara, DB'ye,
   raporlara, mesajlara YAZILAMAZ. Kanıt denetimi: herhangi bir log
   dosyasında anahtarın ilk 8 karakteri `grep -F` ile aranır; eşleşme
   SIZINTI sayılır. Bu denetim prelive kontrol listesinde kanıt maddesidir.
- Kod tarafı mevcut durum: `canary_runner.py` anahtarı loglamaz;
   `BinanceFuturesClient` hata mesajlarında (canary_exchange.py:97
   `BINANCE {code}` kalıbı) anahtar geçmez. — **VERIFIED** (okuma);
   bağımsız tarama testi YAZILMADI — **INSUFFICIENT** (öneri:
   `test_no_key_in_logs`: sahte anahtarla istemci kurulup üretilen
   tüm istisna/log dizeleri anahtar alt dizisi için taranır).
- Ajan ortamına kalıcı yasak (§A) bu bölümün teknik tamamlayıcısıdır:
   anahtar ajana hiç geçmezse ajan loglarında görünmesi mümkün değildir.

## F. Testnet anahtarları — ayrı kategori

- Testnet anahtarı AYRI bir Binance hesap/panel anahtarıdır; yalnız
  testnet endpoint'ine (futures testnet base URL) kısıtlı istemciyle
  kullanılır. Aynı istemci sınıfı farklı `base_url` ile kurulur
  (canary_exchange.py:112 imzası URL parametresi alır). — **VERIFIED**
  (imza okundu) / testnet uçtan uca koşu kanıtı — **INSUFFICIENT**
  (bellek: testnet credential kapısı hâlâ açık).
- Testnet anahtarı mainnet anahtarıyla KARIŞTIRILAMAZ: env değişken
  adları ayrı (`BINANCE_TESTNET_KEY`), dosya adları ayrı, loglarda
  `MODE=testnet` etiketi zorunlu. Mainnet süreci testnet anahtarını
  okumaz (ve tersi); yanlış modda kurulum RED verir.
- Testnet anahtarı da §B kurallarını izler (trade-only, IP kısıtlı);
  para çekme yetkisi testnet'te anlamsızdır ama kapalı tutulur.

## G. Politikanın kendisini test eden öneriler

1. `test_key_never_in_agent_env`: ajan süreç ortamında `BINANCE_KEY`
   tanımlı DEĞİLSE testler koşabilir (CI kapısı G-aşamasıyla
   ortak, bkz. ci_deploy_gate_design_20261207.md §C).
2. `test_exchange_error_masking`: `BinanceApiError` dizeleri anahtar
   alt dizisi içermez (sahte anahtarla).
3. `test_runner_env_isolation`: `canary_runner` import'u ortamda anahtar
   varsa/yoksa davranış değişikliği üretmez (yalnız `main()` okur).
— **PROPOSED**

## H. Uygulama durumu

Politika maddeleri (B/C/D/E/F) hiçbir yerde YÜRÜRLÜĞE KONMADI: panel
ayarları operatör eylemi, rotasyon takvimi kaydı yok, testler yazılmadı.
— **UYGULAMA — OPERATÖR ONAYI GEREKLİDİR, HENÜZ UYGULANMADI.**
