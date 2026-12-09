# FUTURES CANARY — P0 RİSK ONARIMI, TAM KAYNAK KOD DENETİMİ, 15M + 1H + 4H BRAIN STRATEJİSİ VE KALİTE TABANLI COIN SEÇİMİ

> NOT: Bu dosya, operatörün 2026-12-09 tarihli görev talimatının birebir kaydıdır.
> Orijinal dosya diskte bulunmadığından (find boş döndü), talimat mesajının tam metni
> izlenebilirlik için buraya yazılmıştır. Görev sırasında bu metin esas alınmıştır.

## GÖREVİN AMACI

Futures Canary sistemini gerçek para ile işlem yapan bir sistem olduğu gerçeğini esas alarak denetle, tespit edilen bütün yazılım kusurlarını kaynak kodda düzelt, eksik strateji mekanizmalarını araştır ve aşağıda tanımlanan 15m + 1h + 4h ortak yön karar sistemini uygula.

Bu çalışma yalnızca kaynak kod, test, simülasyon ve araştırma ortamında yürütülecek.

Canlı VPS, Binance hesabı, servis, emirler, pozisyonlar, giriş izinleri, risk ayarları veya veritabanı üzerinde hiçbir değişiklik yapılmayacak.

Bu görevde temel öncelik sırası:

1. Gerçek para güvenliği ve risk yönetimi kusurları.
2. Emir, pozisyon, stop-loss ve restart güvenilirliği.
3. Üç zaman dilimli Brain sinyal mimarisi.
4. Coin kalite puanlaması ve en iyi adayın seçilmesi.
5. Kâr realizasyonu eksiklikleri ve doğrulanmış çıkış stratejileri.
6. Testler, bağımsız doğrulama ve teslim raporu.

Yalnızca kodda değişiklik yapmış olmak başarı sayılmaz. Her düzeltme test ve kanıtla doğrulanmalıdır.

---

# AŞAMA 0 — ÇALIŞMA ALANINI DOĞRULA VE MEVCUT DURUMU KORU

Önce doğru proje üzerinde çalıştığını doğrula.

Hedef proje Futures Canary / CANARY'dir.

- Proje: `futures-canary`
- Bilinen VPS proje yolu: `/opt/futures-canary`
- Önceki yerel çalışma alanlarından biri: `~/canary-task13-realdata-20261203`
- Ana kaynak dosyalarından bilinenler: `canary_live.py`, `canary_runner.py`, `canary_exchange.py`, `canary_risk.py`, Brain modülleri, kontrol ve test dosyaları.

Bu yollar önceki araştırmalarımızda kullanılan yollardır. Şimdiki çalışma alanının doğru repository olduğunu ayrıca doğrula; körü körüne eski HEAD veya branch varsayımı yapma.

İlk aşamada yalnızca:

- Git repository ve remote bilgisini doğrula.
- Branch ve HEAD bilgisini kaydet.
- `git status` ve mevcut değişiklikleri incele.
- Kullanıcının mevcut yerel değişikliklerini koru.
- Henüz değişiklik yapmadan önce başlangıç raporunu oluştur.

FAZ9 veya GridC0 projelerine girme, onlarla karıştırma. Bu görev yalnızca Futures Canary içindir.

Kirli çalışma ağacını silme, resetleme, checkout ile ezme, stash etme veya kullanıcının değişikliklerini kaybetme.

Doğru proje doğrulanamıyorsa dur ve bunu bildir.

# AŞAMA 1 — P0: GEÇMİŞ 626 RISK_TICK_ERROR OLAYI VE TEKNİK KANITLAR

Aşağıdaki araştırmalar önceki oturumlarda gerçek VPS üzerinde çalıştırılmıştır. Aynı geniş komutları, büyük log taramalarını ve veritabanı sorgularını tekrar çalıştırarak zaman kaybetme.

Bu bulguları başlangıç kanıtı olarak kullan. Yalnızca mevcut kaynak kodda düzeltmenin bulunup bulunmadığını ve yeni testlerin bunu doğrulayıp doğrulamadığını kontrol et.

## 1.1. 626 hata

VPS dosyası `/var/log/futures-canary/live_cycles.jsonl`:
- `RISK_TICK_ERROR`: 626 kayıt, 626/626 `BinanceApiError`, 626/626 kod `-2015` (`Invalid API-key, IP, or permissions for action`).
- İlk hata `1796805482275`, son hata `1796808607688` → Türkiye saatiyle 9 Aralık 2026, 11:38:02 – 12:30:07.
- Hataların kesin olarak hangi Binance endpoint'inden kaynaklandığı eski loglarda bulunmuyor. Endpoint hakkında varsayım yapma.

## 1.2. Olay dönemindeki çalışan eski sürüm

- 9 Aralık 09:31 ve 13:24 başlangıçları: `git_head=153afb65caa9`; 15:10 başlangıcı: `git_head=8f52527faea7`.
- Süreç kayıtlarında `commit=624fd3bebf8d` ile `git_head` farklı görünüyordu; systemd açıklamasında `commit 624fd3b`. Bunların aynı şey olduğunu varsayma.
- `git merge-base --is-ancestor e25fc3e 153afb65caa9` → `R3_OLD_TREE_EXIT=1`: eski ağaçta R3 koruma kilidi YOKTU (`_protection_lock` vb. aranmış, boş çıkmış).

## 1.3. Eski sürümün risk döngüsü davranışı

- Eski `_risk_loop`: `risk_tick()` çağrısı, hata olursa `RISK_TICK_ERROR` log, exception sonrası beklemeden sonraki döngü.
- `_note_risk_loop_failure()` veya R3 kalıcı ENTRY kilidi çağrısı yoktu → hata noktasından sonraki risk kontrolleri o turda tamamlanmadı.
- Bu bulgu, Binance'te mevcut SL emirlerinin kesinlikle iptal edildiğini veya çalışmadığını kanıtlamaz. İki iddiayı karıştırma.

## 1.4. Olay döneminde giriş kayıtları

- `entry_auth_audit` (hata aralığı): REVOKE/OK ×3 (`1796805909574`, `1796806802455`, `1796807709327`); DECISION_ALLOW 0; DECISION_RED 0.
- `live_orders`: ENTRY oluşturma/güncelleme zamanı içinde kayıt yok.
- Bu, yerel kayıtlarda giriş hareketi görülmediğini gösterir; Binance'te hiçbir emir oluşmadığının kesin kanıtı değildir.
- Başlangıç kayıtlarında `entry_paused=True` görülüyordu; her saniye değişmediği doğrulanmış değil. Bu sınırları koru.

## 1.5. Güncel veritabanı tarihsel olmayan bulguları

- `risk_tick_fail_consecutive=0`, `enforce_fail_consecutive=0`, `protection_unverifiable=0`, `last_protection_check` ve `protection_last_ok_wall` mevcut; `protection_entry_lock` anahtarı, `RISK_TICK_FAIL` ve `PROTECTION_ENTRY_LOCK` olayları görünmüyordu.
- Bunlar sonraki DB durumudur; 626 döneminde koruma sağlığının iyi olduğunu kanıtlamaz. Tarihsel kesinlik olarak kullanma.

# AŞAMA 2 — P0: RISK TICK VE BINANCE HATA YÖNETİMİNİ DÜZELT

## 2.1. Exception sınıfları

`canary_exchange.py` içinde `ExchangeError`, `ExchangeUnavailable`, `BinanceApiError` ayrı sınıflar; `BinanceApiError`, `ExchangeUnavailable`'ın alt sınıfı DEĞİL. Yalnız `ExchangeUnavailable` yakalayan bloklar `BinanceApiError`'ı kaçırabilir. Bütün risk ve pozisyon yönetimi çağrı zincirlerinde incele. Hataları `except Exception: pass` ile yutma; doğru sınıflandır ve her biri için açık davranış tanımla.

## 2.2. Önceden tespit edilen riskli kod yolları

A. `risk_tick()` içindeki `premium_index()` — yalnız `ExchangeUnavailable` yakalanıyordu; `BinanceApiError` dışarı taşabilir. (`/fapi/v1/premiumIndex` public endpoint; tarihsel kaynağı varsayma.)
B. `_position_risk_map()` — `exchange.position_risk()` doğrudan çağrılıyor; docstring tarifesine rağmen BinanceApiError → ExchangeUnavailable dönüşümü yoktu.
C. `_resolve_entry_order()` — askıda ENTRY emirleri döngüsünde yerel exception koruması yoktu.
D. `_progress_exit()` — bazı dallar yalnız `ExchangeUnavailable` yakalıyordu; `_exchange_amt()` ve `_position_risk_map()` üzerinden BinanceApiError yayılabilir.
E. `_verify_protections()` — `open_algo_orders()` bloklarının bazıları yalnız `ExchangeUnavailable` yakalıyordu.
F. `_verify_protection_order()` ve `_place_protection()` — okuma hatası ile emir yokluğunu karıştırma; gerçek doğrulama olmadan `P_VERIFIED` üretme.
G. `_drift_check()` — dış koruma yalnız `ExchangeUnavailable`; `_position_risk_map()` üzerinden imzalı API çağrısı.
H. İyi örnekler (bozma): `_sync_funding()` `(ExchangeUnavailable, BinanceApiError)` yakalıyordu; `_unowned_order_check()` ExchangeError; komisyon doğrulama akışı daha geniş korumalı.

## 2.3. Binance -2015 için zorunlu davranış

- -2015 kimlik/IP/izin problemidir; geçici ağ hatası gibi hızlı tekrar denenmez.
- Mutating POST/DELETE emir işlemleri körlemesine tekrar gönderilmez.
- UNKNOWN emir sonucunda yeniden gönderim öncesi client ID + exchange durumu mutabakatı.
- Risk kontrolü başarısızsa yeni ENTRY güvenli biçimde engellenir.
- Koruma doğrulanamıyorsa "koruma var" gibi gösterilmez; SL iddiası Binance kanıtı ister.
- İmzalı API hatası / mark yokluğu / stale veri sahte sıfır pozisyon/bakiye/zarar üretmez.
- Her risk tick aşamasında hatanın endpoint ve aşamasını tespit eden güvenli loglama (risk_tick_id, aşama, endpoint/HTTP, hata sınıfı ve Binance kodu, symbol, pos_id, client/order ID hassas olmayan kısmı, koruma doğrulama sonucu, ENTRY bloklama sonucu). Gizli veri loglanmaz.
- Tarihsel 626 hatanın endpoint'ini kayıt olmadan geriye dönük uydurma.

# AŞAMA 3 — P0: R3 KALICI ENTRY KİLİDİNİ GERÇEKTEN FAIL-CLOSED YAP

Mevcut mekanizmalar: `_protection_lock()`, `_protection_health()`, `_protection_mark_ok()`, `_note_protection_loop_failure()`, `_note_risk_loop_failure()`, `operator_protection_recovery()`.

`_protection_health()` fail-closed prensibi korunacak: latch 1 → engel; DB okunamazsa UNKNOWN; süreç içi kilit → engel; latch geçersiz → UNKNOWN; bu süreçte başarı yoksa UNKNOWN; son başarı 60 sn'den eskiyse UNKNOWN.

## 3.1. Kritik sıralama kusuru

`_note_protection_loop_failure()` sırası: sayaç oku → sayaç yaz → risk_events kaydı → `_protection_lock()`. Sayaç/olay yazımı başarısızsa kilide hiç ulaşılamayabilir. Dış döngü exception'ı sessizce yutuyor olabilir.

## 3.2. Zorunlu onarım

- İlk kritik koruma hatasında kilit, sayaç ve olay kaydından bağımsız derhal devreye girsin.
- Önce süreç içi kilidi etkinleştir; kalıcı DB latch yazımını güvenli biçimde dene; sayaç/olay kaydı başarısız olsa bile kilit atlanmasın.
- DB yazılamıyorsa bellek kilidi korunur, kayıt eksikliği görünür olur.
- Restart sonrası latch okunamıyorsa giriş UNKNOWN/blocked.
- Başarılı sonraki risk tick'i kilidi otomatik açmaz; kilit yalnız kanıtlı, açık operatör kurtarma süreciyle açılır.
- Risk kilidinin açılması HALT veya başka operatör izinlerini otomatik değiştirmez.
- DB transaction, SQLite lock, ayrı bağlantılar, exception sırası incelenmeli.

## 3.3. Zorunlu testler

Counter DB write failure; risk event write failure; latch DB write failure; SQLite database locked; DB read failure; process memory lock; worker restart; stale protection heartbeat; invalid latch value; ilk başarılı risk tick; operatör kurtarma sırasında enforce başarısızlığı; operatör kurtarma sırasında açık pozisyon mark verisi yokluğu. Her durumda yeni ENTRY'nin güvenli engellendiği test edilmeli.

# AŞAMA 4 — P0: POZİSYON, STOP-LOSS VE EMİR YAŞAM DÖNGÜSÜ

Uçtan uca incelenecekler:
1. ENTRY emri oluşturma.
2. Binance emir yanıtı ve UNKNOWN sonuç yönetimi.
3. FILLED ve PARTIALLY_FILLED işleme.
4. Yerel pozisyon kaydı ile gerçek borsa pozisyonu eşleştirme.
5. Stop-loss oluşturma.
6. SL emir tipi ve miktar doğrulama.
7. `closePosition=true` / reduce-only sözleşmesi.
8. Algo emir açık/iptal/reject durumları.
9. Stop'un borsada gerçekten mevcut olduğunun doğrulanması.
10. Pozisyon kapanırken koruma emirlerinin güvenli temizliği.
11. Restart sonrası açık pozisyon ve koruma mutabakatı.
12. Aynı pozisyon için mükerrer close veya ENTRY engellemesi.
13. Exchange amount ile yerel miktar farklılıkları.
14. Kısmi kapanış ve son kalan miktarın doğrulanması.

Özellikle: borsada pozisyon duruyorsa yerel sistem kapandı diyemez; kapatma emri gönderildi diye kapandı sayılmaz; UnknownResult tekrarında körlemesine MARKET gönderilmez; reduce-only çıkış idempotency'si korunur; miktar belirsizse uydurma miktar kullanılmaz; stop doğrulaması başarısızsa olay kaydı + fail-closed; bir sembolün koruma hatası diğer pozisyonların risk kontrollerini gereksiz devre dışı bırakmaz. Mevcut idempotency ve CAS mekanizmalarını bozma; testleri genişlet.

# AŞAMA 5 — P1: BRAIN İÇİN KESİN 15M + 1H + 4H ORTAK YÖN KURALI

**15 dakika, 1 saat ve 4 saat zaman dilimlerinin üçü de aynı coin için aynı karar döngüsünde aynı yönü açıkça söylemeden hiçbir coin yeni işleme alınmayacak. Bu şart zorunludur.**

- 5.1 Geçerli LONG: 15m=LONG, 1h=LONG, 4h=LONG (üçü geçerli, güncel, yeterli kalitede).
- 5.2 Geçerli SHORT: 15m=SHORT, 1h=SHORT, 4h=SHORT.
- 5.3 Uyuşmazlık halinde kesin ret: yön karışımı, NEUTRAL, NO_SIGNAL, INVALID → hepsi RET. **2/3 çoğunluk kesinlikle kullanılmayacak.** Puan yüksekliği yön uyuşmazlığını geçersiz kılamaz. Sinyal yokluğu/veri hatası/belirsizlik işlem gerekçesi olamaz.
- 5.4 Üç zaman dilimi aynı `decision_cycle_id` ve aynı `decision_cutoff` üzerinden değerlendirilir. Her TF kendi en son TAMAMLANMIŞ mumunu kullanır (kapanış timestamp'lerinin aynı olması şart değil). Kapanmamış mum, veri eksikliği, kline sırası bozukluğu, stale veri, mum gap'i, hesaplama hatası, döngüler arası taşıma, farklı döngülerden birleştirme → elenir. Look-ahead bias olmamalı.
- 5.5 Brain üç zaman dilimini birlikte değerlendiren TEK karar motoru olmalı. Eski H1-only giriş yolu, legacy strategy, fallback veya başka sinyal üreticisi bu kuralı bypass ederek emir açamaz. Tek ENTRY kararı, tek nihai gate, tek idempotency zinciri, tek karar kimliği ve denetim izi korunmalı. Her ENTRY kaydı şu kanıtları taşımalar: symbol, direction, decision_cycle_id, decision_cutoff, 15m/1h/4h sinyalleri ve timestamp'leri, her TF kalite puanı, indikatör/strateji kanıtı, toplam aday puanı, diğer coinlere göre üstünlük gerekçesi, CostGate sonucu, risk kapıları sonucu. Kayıtlar sonradan denetlenebilir olmalı.

# AŞAMA 6 — P1: TAM EVREN COIN TARAMASI VE EN YÜKSEK PUANLI ADAYIN SEÇİLMESİ

Sabit 8 sembollük whitelist kullanma. Binance USDⓈ-M Futures evreni dinamik belirlenir: ExchangeInfo + sözleşme durumu doğrulaması, yeni listelenen sembollerin keşfi, delist/askıya alınmışların elenmesi, quote asset / contract type / trading status / veri erişilebilirliği kontrolleri. Delist edilmiş sözleşmeler araştırma verisinde değerlendirilebilir; canlı ENTRY adayı olamaz. Önce üçlü yön filtresi uygulanır; geçmeyen puan sıralamasına alınmaz.

## 6.1. Kalite puanlaması

Bileşenler: 15m/1h/4h sinyal kalitesi, indikatör uyumu, strateji doğrulaması, momentum ve trend kalitesi, piyasa yapısı, volatilite ve stop mesafesi, likidite, spread, slippage, fee ve funding maliyetleri, CostGate, veri güvenilirliği. Ağırlıklar ve normalizasyon mevcut doğrulanmış kalite altyapısından alınmalı veya OOS/walk-forward ile belirlenmeli; rastgele puan uydurulmaz. Her TF için ayrı minimum kalite koşulu; bir TF'nin yüksek puanı diğerinin zayıf sinyalini gizlemez. Üçlü yön uyumu zorunlu ön filtredir; hiçbir puan bunun üzerine çıkamaz.

## 6.2. En yüksek puanlı coin

Üç TF'de aynı yön + kalite eşikleri + tüm risk/maliyet kapıları geçen adaylar arasından en yüksek toplam puanlı coin seçilir. Yön uyuşmazlığı / veri hatası / CostGate başarısız / risk gate başarısız → işlem alamaz. En yüksek puanlı aday hard gate'i geçemiyorsa zorla sokulmaz; diğer uygun adaylar geçerli kapılardan geçirilerek sıralanır. Hiçbir aday koşulları karşılamıyorsa işlem açılmaz. Her 15m karar döngüsünde en fazla bir yeni coin ENTRY değerlendirmesine gider; aynı cycle'da mükerrer ENTRY zinciri oluşmaz. Operatör sınırı **2 açık pozisyon** korunur (1'e düşürme, üstüne çıkma). Coin seçimi mevcut pozisyonların stop-loss/risk/çıkış yönetimini durdurmaz.

## 6.3. Puanlama testleri

Üçlü LONG uyumlu 5 coin → en yüksek geçerli puan; üçlü SHORT → en yüksek geçerli puan; yön farklı → elenir; veri kalitesi bozuk → elenir; CostGate başarısız → elenir; risk gate başarısız → elenir; tüm adaylar elenirse işlem yok; 2 açık pozisyon → yeni ENTRY yok; 1 açık pozisyon + tüm şartlar → ikinci slot kullanılabilir; aynı decision_cycle_id/sinyal → mükerrer emir yok.

# AŞAMA 7 — P2: KÂR REALİZASYONU VE ÇIKIŞ SİSTEMİ EKSİKLİĞİ

Önceki bulgular: `auto_trader.py` içinde STOP_LOSS_PCT/TAKE_PROFIT_PCT/TIME_LIMIT_SEC sabitleri; `triple_barrier_config` stop/tp/time_limit/trailing None; `close_coordinator.py` arayüz var, tetikleme mantığı yok; canlı risk çıkışları TP'den farklı; STOP_MARKET/SAFE_EXIT zarar-koruma odaklı; `RISK_AND_H1` H1 yön değişimi çıkışı stratejik çıkıştır (kâr hedefi değil); net zarar limitleri kâr realizasyonu değildir.

Rastgele TP yüzdesi/trailing/zaman limiti/kademeli oran uydurma. Araştırma ortamında adaylar (sabit TP, ATR trailing, kademeli realizasyon, stop'u başabaşa/kâra taşıma, sinyal kalitesi+zaman aşımı, 15m/1h/4h yön değişimi etkisi) maliyetlerden sonra test edilir: komisyon, slippage, funding, partial fill, emir tipi, spread, mark price, likidite, long/short ayrı, piyasa rejimleri. Backtest + walk-forward; sızıntı/look-ahead/survivorship bias yok. OOS'ta maliyetlerden sonra güvenilir performans yoksa başarılı ilan edilmez. Doğrulanmış yöntem varsa modüler + test edilebilir şekilde hazırlanır; varsayılan OFF/SHADOW bırakılır. Canlı etkinleştirme/risk limiti/çıkış davranışı değişikliği ayrı kullanıcı onayı ister. Mevcut stop-loss, SAFE_EXIT, acil risk çıkışları ve koruma mekanizmaları hiçbir TP özelliği uğruna zayıflatılmaz. Mevcut H1 reversal çıkışının yeni üçlü ENTRY kuralıyla ilişkisi ayrıca raporlanır; kullanıcı onayı olmadan H1-only çıkış kaldırılmaz/değiştirilmez/üçlü çıkış politikası etkinleştirilmez.

# AŞAMA 8 — RİSK VE POZİSYON AYARLARINI KORU

Bu görevde canlı risk ayarı değiştirme yetkisi YOK. Koruması gereken parametreler: kaldıraç, pozisyon büyüklüğü, risk yüzdesi, günlük zarar limiti, pozisyon net zarar limiti, toplam zarar limiti, maksimum açık pozisyon sayısı, direction enable/disable, ENTRY_PAUSE, HALT, grant/authorization, CostGate eşikleri. Kaynak koddaki 5 USDT pozisyon net zarar / 10 USDT toplam net zarar sınırları yeni değişiklik izni olarak yorumlanmaz. Mevcut onaylı hesaplama ve yapılandırma korunur; pozisyon boyutlandırma doğrulanmış risk motorunu bypass etmez. Operasyonel açık pozisyon sınırı 2 olarak korunur.

# AŞAMA 9 — ZORUNLU TEST VE DOĞRULAMA MATRİSİ

Gerçek Binance emri gönderilmez; mock, fixture, simülasyon, offline veri.

- 9.1 sinyal testleri (16 madde): LLL→LONG adayı; SSS→SHORT adayı; SLL/LSL/LLS→ret; SSN→ret; LL+NO_SIGNAL→ret; herhangi INVALID→ret; eksik 4h→ret; stale 1h→ret; kapanmamış mum→ret; mum gap'i→ret; farklı decision_cycle_id→ret; eski sinyal taşıması→ret; indikatör hatası→ret; strateji hatası→ret.
- 9.2 coin seçim testleri (8 madde): en yüksek geçerli puan; yön uyumsuz elenir; hard gate başarısız işlem alamaz; aday yoksa işlem yok; aynı cycle'da birden fazla yeni ENTRY yok; 2 açık pozisyonda üçüncü ENTRY yok; 1 açık pozisyonda ikinci slot şartlarla kullanılabilir; duplicate ENTRY yok.
- 9.3 risk motoru testleri (22 madde): BinanceApiError(-2015) doğru teşhis; her kritik endpoint ayrı hata testi; signed GET auth hatası; public GET hata davranışı; position risk verisi alınamaması; mark eksikliği/stale; open_algo_orders hatası; order query hatası; ENTRY UNKNOWN; EXIT UNKNOWN; partial fill; duplicate order; rate limit; SQLite write failure; SQLite lock; risk sayaç yazma hatası; risk event yazma hatası; protection lock DB yazma hatası; restart sonrası koruma; hatalı latch; stale protection heartbeat; operatör kurtarması başarısızlığı.
- 9.4 stop-loss ve pozisyon testleri (9 madde): SL oluşturma; SL doğrulama; stop bulunamaması; stop reject; exchange/local pozisyon farkı; partial close; tam kapanışın borsa doğrulaması; protection cleanup; restart sonrası mutabakat.
- 9.5 kâr realizasyonu testleri (6 madde): TP net getirisi (fee/slippage/funding sonrası); trailing stop; partial profit; zaman bazlı çıkış; rejim + long/short OOS; shadow'ların canlı emir üretmediği kanıtı.

Her test PASS/FAIL ve kanıtla. Başarısızlık açıkça bildirilir.

# AŞAMA 10 — RİSK ÖNCELİKLİ ÇALIŞMA YÖNTEMİ

- 10.1 P0 Güvenlik: risk döngüsü, Binance hata yönetimi, kalıcı ENTRY kilidi, açık pozisyon koruması. P0 testleri geçmeden sinyal motoruna geçilmez; çözülemeyen kritik hata varsa dur ve raporla.
- 10.2 P1 Brain: 15m+1h+4h veri akışı + ortak yön filtresi; önce sinyal testleri, sonra aday seçimi, sonra ENTRY entegrasyonu; eski giriş yollarının bypass etmediği doğrulanır.
- 10.3 P1 Sıralama/kalite: tam evren taraması, veri kalitesi, CostGate; en yüksek puanlı seçimin deterministikliği ispatlanır.
- 10.4 P2 Kâr realizasyonu: çıkış modelleri araştırma + test; maliyet sonrası rapor; doğrulanmamış değerler canlıya bağlanmaz.
- 10.5 Her aşama sonunda checkpoint raporu: tamamlanan işler, değişen dosyalar, bulunan kusurlar, uygulanan düzeltmeler, çalıştırılan test sayısı, PASS/FAIL, kalan riskler. Aşama başarısızsa sonraki aşamaya geçilmeden çözülür; güvenlik varsayımı veya kullanıcı kararı gereken konularda dur ve onay iste.
- Uzun/gereksiz terminal çıktısı verme; büyük dump'lar üretme. Daha önce çalıştırılmış 626 hata, RUNNER_START, DB ve giriş audit sorgularını yeniden çalıştırma; gerçekten gerekirse dar kapsamlı kontrol yap.

# AŞAMA 11 — GIT VE CANLI SİSTEM YETKİ SINIRLARI

İzin verilenler: kaynak kodu inceleme; hata düzeltme; test oluşturma; offline test; mock ve simülasyon; backtest/walk-forward; yerel geliştirme branch'i; yerel commit; rapor oluşturma.

Açık ve kesin yasaklar: git push; merge; VPS deploy; servis restart/stop/start; canlı DB yazımı; Binance emir gönderimi/iptali; pozisyon kapatma; ENTRY_PAUSE değiştirme; LONG/SHORT izinleri değiştirme; HALT değiştirme; grant yenileme/iptal; API key/IP whitelist değiştirme; kaldıraç/pozisyon büyüklüğü/risk limiti değiştirme; canlı exit politikası etkinleştirme; kullanıcı onayı olmadan production ayarı değiştirme.

Bot gerçek para ile çalışabilen sistemdir; kaynak kodu düzeltmek için canlı sistemde deneme yapılmaz. Test sırasında gerçek Binance API'ye emir gönderen kod çalıştırılmaz.

# AŞAMA 12 — SON TESLİM RAPORU

Tek kapsamlı rapor: `CANARY_FULL_AUDIT_15M_1H_4H_REPORT.md`. Zorunlu 26 başlık: (1) başlangıç repo/branch/HEAD/ağaç durumu; (2) devralınan kanıtlar; (3) doğrulanan önceki bulgular; (4) yeni keşfedilen kusurlar; (5) P0 önem dereceleri; (6) değişen her dosya/fonksiyon; (7) her değişikliğin gerekçesi; (8) risk döngüsü önce/sonra; (9) -2015 ve exception yönetimi; (10) protection lock onarımı; (11) restart ve pozisyon koruma doğrulaması; (12) Brain karar akışı; (13) üçlü yön kuralının kodda zorunlu kılındığı yer; (14) H1-only/legacy bypass testleri; (15) tam evren tarama yöntemi; (16) kalite puanlama/normalizasyon; (17) en yüksek puanlı seçim algoritması; (18) CostGate ve risk kapılarının korunması; (19) kâr realizasyonu araştırması; (20) backtest/walk-forward performansı; (21) PASS/FAIL tablosu; (22) geçmeyen/eksik testler; (23) kanıtlanmamış riskler; (24) yerel commit/branch; (25) canlıya alınmayan değişiklikler listesi; (26) canlıya geçiş için gereken ayrı onaylar.

Kaynak kod değişiklikleri küçük ve mantıksal commit'lere ayrılır. Raporda yalnızca gerçekten yapılan işler yazılır; test edilmemiş değişiklik tamamlanmış, simülasyon canlı doğrulama, kod incelemesi VPS çalışma kanıtı olarak sunulmaz.

## NİHAİ BAŞARI KRİTERİ

Bir coin ancak: (1) güncel ve tamamlanmış 15m verisi geçerliyse; (2) güncel ve tamamlanmış 1h verisi geçerliyse; (3) güncel ve tamamlanmış 4h verisi geçerliyse; (4) üç TF'nin tamamı aynı yönde açıkça LONG veya SHORT diyorsa; (5) üçünün sinyal kalite eşikleri geçiliyorsa; (6) indikatör ve strateji kalite puanı yeterliyse; (7) coin diğer uygun adaylara göre en yüksek geçerli puana sahipse; (8) CostGate ve bütün risk kapıları PASS ise — yeni ENTRY adayı olabilir.

**15m SHORT + 1h LONG + 4h LONG = İŞLEM YOK.**
**15m LONG + 1h LONG + 4h LONG = diğer bütün kapılar da PASS ise LONG adayı.**
**15m SHORT + 1h SHORT + 4h SHORT = diğer bütün kapılar da PASS ise SHORT adayı.**

Herhangi bir zaman dilimi yön belirtmiyorsa işlem yok. Üç TF'nin aynı yönü söylemesi coin seçiminin ilk ve değiştirilemez şartıdır; en yüksek puan bu şartı asla geçersiz kılamaz. Risk yönetimi, stop-loss, idempotency, koruma doğrulaması ve mevcut operatör sınırları hiçbir strateji puanı uğruna devre dışı bırakılamaz.

**CANLIYA ALMA, DEPLOY VEYA GERÇEK PARA İLE DENEME YAPMA. TÜM ÇALIŞMAYI KAYNAK KOD, TEST VE OFFLINE DOĞRULAMA SINIRLARINDA TAMAMLA.**
