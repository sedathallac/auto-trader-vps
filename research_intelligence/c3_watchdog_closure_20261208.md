# C3 WATCHDOG DÖRT EKSİK KAPANIŞI — Talimat F §6 (2026-12-08)

- **Yetki:** TALİMAT F §6 — "Dört eksik kapatılmalı: (1) alarm ve gerçek
  durdurma eylemi arasındaki tutarsızlık, (2) bot heartbeat/süreç
  ölümünün durum makinesine eklenmesi, (3) soft alarm/hard kill
  kriterleri, (4) SIZE_MISMATCH sayısal toleransı. Risk limitleri
  operatör tarafından onaylanmadıysa aktif varsayılan oluşturma.
  Watchdog kodu canlıya bağlanmayacak."
- **Öncül:** `watchdog_design_20261207.md` (Talimat D §3 C3) — bu belge
  onun KAPANIŞ EKİDİR; mimari/kanal/yetki ilkeleri aynen geçerli.
- **Sınıflandırma: PROPOSED** (tasarım) + **VERIFIED** (kod temellendirme)
  — kod YAZILMADI, varsayılan OLUŞTURULMADI, canlıya bağlanMADI.

## 0. Kod temellendirme (VERIFIED — satır referanslarıyla)

| Olgu | Kaynak |
|---|---|
| Mutabakat SIZE_MISMATCH karşılaştırması TAM SAYISAL eşitlik (`direction*units != positionAmt`, kayan nokta) | `canary_risk.py` L577-578 |
| `worker_lease_ts` YALNIZ açılışta yazılır (L770); periyodik yenileme YOK — lease tazeliği canlılık SİNYALİ DEĞİLDİR | `canary_live.py` L769-770 (tek yazım), L539 (okuma), L5584 (bırakma) |
| Tekil worker: flock + DB lease — ikinci süreç çalışamaz | `canary_live.py` L7-8, L769-770 |
| Yetki grant'i süreç örneğine bağlı (restart geçersiz kılar) | `canary_live.py` L670-671 |
| Borsa-tarafı koruma süreçten bağımsız yaşar (STOP_MARKET closePosition=true, MARK_PRICE) | `canary_live.py` L18-21 |
| Restart sırası: mutabakat → sahiplik → risk DB → en son giriş | `canary_live.py` L23-24 |

## 1. EKSİK 1 — Alarm ↔ durdurma tutarsızlığı (PROPOSED kapanış)

**Kusur (öncül belgede):** durum makinesi `DAILY_STOP`/`WEEKLY_STOP`
için "yeni giriş yok" yazıyordu; ancak watchdog'un bot'a YAZMA kanalı
YOKTUR (§3 yetki kuralları) — "yeni giriş yok" watchdog'un
gerçekleştirebileceği bir EYLEM DEĞİLDİR. Alarm vermek ile durdurmak
aynı gösteriliyordu.

**Kapanış — durum↔eylem birebirlik matrisi:** her durum YALNIZ
watchdog'un elindeki üç kanaldan birine bağlanır (süreç sinyali /
alarm / [K2, varsayılan KAPALI] close-all). "Yeni giriş yok" bir
durum-etiketi DEĞİL, yalnız K1 kill'in TÜREVİDİR:

| Durum | Watchdog'un GERÇEKTEN yaptığı |
|---|---|
| SOFT_ALARM (tavan aşımı, risk limitleri onaylıysa) | YALNIZ alarm — **DURDURMA YOK**; etiket: "alarm-only, giriş devam edebilir" |
| DAILY_STOP / WEEKLY_STOP (ARMED) | **K1 kill** (SIGTERM→60s→SIGKILL) + alarm + öldürme-sonrası mutabakat |
| RECONCILE_FAIL (M=2 çevrim doğrulu) | **K1 kill** + alarm + öldürme-sonrası mutabakat |
| PROCESS_DEAD | kill YOKTUR (süreç zaten ölü) — alarm + ölü-sonrası mutabakat (§2) |
| KILLED | terminal; sıfırlama yalnız operatör |

Hiçbir durum artık erişilemez bir eylem iddia etmez; alarm-only
durumlar metinde "engelleme DEĞİLDİR" diye etiketlenir.

### 1.1 Kill'in yeni girişi GERÇEKTEN engellediğinin teknik ispatı

İddia: K1 uygulandıktan sonra YENİ ENTRY üretilemez. Kanıt zinciri:

1. **Tek yazıcı:** giriş emri yalnız `canary_live.py` karar döngüsünden
   çıkar; flock + DB lease ikinci bir süreci engeller (`canary_live.py`
   L7-8). Watchdog botu ASLA yeniden başlatmaz (öncül belge §3) →
   süreç öldüyse giriş üretebilecek TEK yazıcı yoktur.
2. **Kalan koruma:** açık pozisyonların borsa-tarafı STOP_MARKET
   korumaları süreçten bağımsız yaşamaya devam eder (L18-21) — kill,
   pozisyonları korumasız bırakmaz.
3. **Yarış penceresi (dürüst sınır):** kill anında uçuştaki bir POST
   borsaya ulaşabilir. K1 bu yüzden önce SIGTERM (temiz kapanma,
   döngü mevcut iterasyonu bitirir) verir; 60s sonrası SIGKILL.
   Uçuştaki emir yine de yerleşirse, öldürme-SONRASI mutabakat (M=2
   çevrim) drift'i (MISSING_ON_EXCHANGE / UNOWNED_POSITION) yakalar →
   operatör alarmı. Sonuç sessizce soğurulmaz.
4. **Restart güvenliği:** operatör süreci yeniden başlatsa bile giriş,
   restart mutabakat zincirinin (L23-24) ve örnek-bağlı yetki grant'inin
   (L670-671) ardındadır — kill'in engellemesi restart ile SİLİNMEZ,
   restart yeniden doğrulama ZORUNLU kılar.

## 2. EKSİK 2 — Heartbeat / süreç ölümü durum makinesi (PROPOSED)

**Kusur:** öncül durum makinesinde süreç liveness durumu YOKTU.

**Kapanış — yeni durumlar ve sinyaller:**

```
                    ┌─ /proc/<pid> VAR + uptime taze ─► HEALTHY
Süreç izleme ───────┼─ /proc/<pid> VAR + lease_ts bayat* ─► HEARTBEAT_STALE
(bot DB mode=ro:    └─ /proc/<pid> YOK (worker_pid kayıtlı) ─► PROCESS_DEAD
 worker_pid okunur)     PROCESS_DEAD + mutabakat drift ─► DEAD_WITH_DRIFT
```

- *`worker_lease_ts` bugün YALNIZ açılışta yazılır (L770) — tazelik
  sinyali OLAMAZ. `HEARTBEAT_STALE` ancak OPERATÖR ONAYLI bir gelecek
  kod değişikliğiyle (döngü başına lease yenilemesi) anlamlıdır; o
  değişiklik `canary_live.py`'yi gerektirir ve TALİMAT F kapsamında
  YAPILMAZ (canary_live.py değiştirilmez). O zamana kadar izlenen
  sinyaller: /proc varlığı, thread sayısı, /proc/<pid>/stat CPU artışı
  (döngü çalışıyor mu), RSS (paper_supervisor deseni).
- `PROCESS_DEAD` kill koşulu DEĞİLDİR (öldürülecek süreç yoktur):
  eylem = alarm + ölü-sonrası mutabakat. `DEAD_WITH_DRIFT` en yüksek
  öncelikli alarm (pozisyonlar korumada mı — STOP_MARKET varlık
  kontrolü REST açık-emir sorgusuyla).
- `HEARTBEAT_STALE` (gelecekte): M=2 çevrim doğrulu + ARMED ise K1
  (donmuş süreç entry üretmese de kapatma yeteneği kaybolmuştur).

## 3. EKSİK 3 — Soft alarm / hard kill kriterleri (PROPOSED)

| Koşul | Sınıf | Gerekçe |
|---|---|---|
| Mutabakat drift (MISSING_ON_EXCHANGE / UNOWNED_POSITION / SIZE_MISMATCH, M=2 çevrim) | **HARD (K1)** | defter-borsa ayrışması kaybın sınırlanamaz tek hâli |
| DEAD_WITH_DRIFT (süreç ölü + drift) | **HARD-eşdeğeri** (kill konusuz; alarm en yüksek öncelik + operatör acil) | koruma zinciri doğrulanamaz |
| Pozisyon sayısı tavanı (REST > cap) | **HARD (K1)** ancak limit operatör onaylıysa | sayı tavanı ihlali kapasite sözleşmesinin çöküşü |
| Toplam açık risk tavanı | **SOFT (alarm-only)** — eşik onaylı olsa bile ilk aşama | notional mark bağımlı dalgalanır; flapping riski |
| Günlük/haftalık kayıp kesici | **HARD (K1)** ancak limit operatör onaylıysa | gerçekleşen kayıp sınırlayıcı |
| HEARTBEAT_STALE (M=2, gelecekte) | **HARD (K1)**, ARMED şartıyla | donuk süreç = kapatma yetkisi kaybı |
| Süreç öldü (drift YOK) | **SOFT** (alarm + izleme) | borsa-tarafı korumalar yaşıyor; aciliyet operatör kararı |
| Watchdog'un kendi kalp atışı yok | operatöre e-posta | fail-safe yönü (öncül belge §8) |

**UNARMED varsayılanı (talimat şartı):** −10/−30/100/2 risk limitleri
operatörce onaylanMAMIŞTIR (K3 alanları boş; Talimat E alıntısı: "Risk
limitleri boşsa watchdog `UNARMED` durumunda kalmalı"). UNARMED =
yalnız yapısal gözlem (süreç liveness, mutabakat sınıflandırması,
tavan SAYIMLARI alarm-metni olarak) — hiçbir kill eşiği AKTİF
DEĞİLDİR; ARMED'e geçiş yalnız yazılı operatör onayıyla. **Aktif
varsayılan OLUŞTURULMADI.**

## 4. EKSİK 4 — SIZE_MISMATCH sayısal toleransı (PROPOSED)

**Kusur:** `canary_risk.py` L577-578 karşılaştırması kayan nokta TAM
eşitliktir — borsa `positionAmt` temsili (ör. `0.0010000000000000002`)
ile defter `units` çarpımı nadir temsil farklarında YANLIŞ drift
üretir; HARD sınıfına bağlı K1 için false-positive = gereksiz kill.

**Kapanış tasarımı (gevşetme DEĞİL, hata-sınıflandırma):**

1. Her iki miktar DA sembolün `stepSize` ızgarasına (public
   exchangeInfo — API key GEREKMEZ) kuantalanır:
   `q(x) = round(x/step)·step`.
2. Drift koşulu: `|q(ours) − q(theirs)| > step/2` (ızgara hücresi
   farkı = GERÇEK boyut farkı; aynı hücrede kalan fark temsil
   gürültüsüdür).
3. **Fail-closed:** exchangeInfo'da sembol YOKsa tolerans UYGULANMAZ
   (tam eşitlik kalır) + `EXCHANGE_FILTER_UNKNOWN` bayrağı — tolerans
   eksik veriyle sessizce genişletilMEZ.
4. Yön işareti toleranssız kalır: `direction·|q|` karşılaştırması
   LONG/SHORT işaretini kesin korur (işaret hatası her zaman drift).
5. Test planı (tasarım): tam-hücre sınırı (|Δq|=step/2 → drift YOK,
   bir üstü → drift); temsil-gürültüsü vektörü (`0.001` vs
   `0.0010000000000000002` → drift YOK); filtre-bilinmiyor → tam
   eşitlik + bayrak; işaret farkı → drift.

## 5. Test planı özeti (PROPOSED)

- **E1 (matris birebirlik):** her durum en az bir kanala bağlı; alarm-only
  durumların hiçbiri durdurma iddiası içermez (kaynak taraması).
- **E2 (durum makinesi):** PROCESS_DEAD/HEARTBEAT_STALE/DEAD_WITH_DRIFT
  geçişleri; terminal-durum sıfırlaması yalnız operatör.
- **E3 (UNARMED):** config yok/eksik alan → UNARMED; hiçbir kill tetik
  yolu çalışmaz (özellik testi).
- **E4 (tolerans):** §4 madde 5 senaryoları.
- **E5 (kill ispatı):** sahte REST + kopya DB ile K1 sonrası yeni-emir
  yolu KAPALI kalır; uçuş-emir yerleşirse öldürme-sonrası mutabakat
  alarm üretir.

## 6. Açık kapılar (operatör)

1. Risk limitleri (−10/−30/100/2) yazılı onayı → ARMED kapısı.
2. `canary_live.py` döngü-içi lease yenilemesi (HEARTBEAT_STALE'i
   anlamlı kılar) — ayrı talimat gerektirir; bu görevde değiştirilmedi.
3. K2 (close-all) kurulup kurulmayacağı — varsayılan KAPALI.
4. Watchdog kodunun yazılması ve canlıya bağlanması — bu belge TASARIM
   olarak kalır; hiçbir süreç başlatılmadı.

**§6 Sınıflandırması: PROPOSED** (dört eksiğin kapanış tasarımı;
UNARMED varsayılan, kod YOK, canlı bağlantı YOK) + kod temellendirme
**VERIFIED** (§0 tablosu).
