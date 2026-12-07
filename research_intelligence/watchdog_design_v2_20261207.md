# Watchdog Tasarım Belgesi V2 (Talimat E §6)

Tarih: 2026-12-07 (UTC). Dal: `release/canary-live-readiness-20261207`.
Öncül: `watchdog_design_20261207.md` (v1, Talimat D §3 C3 — PROPOSED).
Kapsam: futures-canary canlı botu için BOT SÜRECİNDEN AYRI denetleyici
(watchdog) V2 tasarımı. Bu belge TASARIMDIR: hiçbir kod yazılmadı, hiçbir
süreç başlatılmadı, hiçbir test koşulmadı, üretim kodu DEĞİŞMEDİ, git
işlemi YAPILMADI, canlı sistem/VPS'e DOKUNULMADI.

Etiket sözlüğü (her bölüm sonunda):
- **VERIFIED** — bu belge için üretim kodu satır referanslarıyla izlendi.
- **PROPOSED** — tasarım; uygulama/çalıştırma AYRI operatör onayı gerektirir.
- **FAIL** — engel/eksik kanıt; gereken düzeltme önerilir.

---

## 0. V2'nin varlık nedeni: v1 eksikleri ve karşılıkları

| # | v1 eksiği (Talimat E §6) | V2 karşılığı | Bölüm |
|---|---|---|---|
| a | Günlük/haftalık kayıpta GERÇEK süreç eylemi yok (yalnız "yeni giriş yok" ifadesi belirsiz) | alarm→kill hiyerarşisi; K1 süreç durdurma eylemi tanımlı | §6, §7 |
| b | Heartbeat/süreç ölümü izleme somut değil | 3 kaynaklı liveness izleme (live_cycles.jsonl tazelik + /proc/worker_pid + entry_auth_instance) | §9 |
| c | Açık risk üst sınırı (toplam risk, pozisyon sayısı) izlenmiyor | REST-kaynaklı bağımsız total notional + pozisyon sayısı sinyalleri | §6 |
| d | Borsa-DB mutabakatı (SIZE_MISMATCH toleransı) yok | bağımsız reconcile bileşeni + tolerans politikası | §8 |
| e | Soft-alarm / hard-kill ayrımı yok | CLASS_SOFT / CLASS_HARD / CLASS_INFO sinyal sınıfları | §6 |
| f | Kill switch (acil durdurma) ve operatör reseti tanımsız | watchdog CLI kill/reset komutları + TRIPPED durum makinesi | §5, §7 |
| g | Ayrı süreç/ayrı yetki modeli ayrıntısız | canary-watchdog kullanıcısı, root:0640 config, DB mode=ro, botu emredemez/restart edemez | §3 |
| — | v1'de kill'in girişi TEKNİK olarak engellediğinin kanıtı yok | 5 katmanlı kod izleme kanıt zinciri | §2 |
| — | v1 risk limitlerini (−10/−30/100/2) örtük olarak kabul ediyordu | UNARMED modeli: limitler YALNIZ ÖNERİ; boş/öneri durumda kill ASLA tetiklenmez | §4 |

**PROPOSED** (tablonun V2 sütunu) — §2 sütunu **VERIFIED**.

---

## 1. Amaç ve tehdit modeli (v1 §1 ile aynı, özet)

Botun risk katmanı (`canary_risk.py` RiskManager) ve durum kapıları
(`canary_live.py`/`canary_entry_auth.py`) BOT SÜRECİNİN İÇİNDE çalışır.
Süreç donarsa, karar döngüsü saparsa veya defter borsa durumundan
koparsa iç limitler uygulanamaz. Watchdog'un amacı: **denetlenen kod
bozulsa bile kaybı sınırlayan, bot sürecinden bağımsız, salt-okunur
veri kaynaklı son savunma katmanı.** Watchdog denetlenen kodun
doğruluğuna GÜVENMEZ: kayıp/risk/pozisyon verisini borsa REST'ten ve
bot DB'sinden (mode=ro) BAĞIMSIZ okur.

**PROPOSED**

---

## 2. KOD İZLEME KANITI: kill (HALT) yeni ENTRY'yi TEKNİK olarak engelliyor mu?

**SONUÇ: EVET — ENGELLİYOR.** "Kill yalnız alarm üretir, girişi
engellemez" eleştirisine karşı, botun kendi HALT/kill bayrağının yeni
ENTRY'yi engellediğinin kanıt zinciri aşağıdadır. Ayrıca §2.6, bir
DIŞ kill'in (sürecin durdurulmasının) girişi neden teknik olarak
imkânsız kıldığını kanıtlar. Bu bölümün tamamı **VERIFIED**.

### 2.0 Tek emir gönderim kapısı (yol izolasyonu)

`canary_live.py` içinde `exchange.new_order` / `exchange.new_algo_order`
YALNIZCA `_submit_exchange_order` içinde çağrılır:
- `canary_live.py:2039` (`self.exchange.new_order(...)`) ve
  `canary_live.py:2033` (`self.exchange.new_algo_order(...)`) — tek
  çağrı noktaları; grep doğrulaması: dosya içinde başka çağrı YOK.
- Docstring sözleşmesi `canary_live.py:2013-2023`: "TÜM emir gönderimleri
  (giriş / çıkış / koruma) bu metottan geçer — exchange.new_order /
  new_algo_order YALNIZCA burada çağrılır (E6 statik allowlist)."
- Her iki giriş yolu bu kapıya ulaşır: brain yolu
  `canary_live.py:4862` ve H1 yolu `canary_live.py:5001` →
  `try_entry` (`canary_live.py:2095`) → `_submit_exchange_order`
  (`canary_live.py:2362`).

Dolayısıyla ENTRY'yi engelleyen HERHANGİ BİR kontrol, TÜM giriş
yollarını engeller — sinyal katmanında atlatma yolu YOKTUR.

### 2.1 Katman 1 — durum kapı vektörü (değerlendirme anı)

- `try_entry` → `_evaluate_state_gate_records`
  (`canary_live.py:2158` çağrı; tanım `canary_live.py:1943-1962`).
- `evaluate_state_gates` (`canary_entry_auth.py:169-235`): HALT_CLEAR
  kapısı `canary_entry_auth.py:225-233` —
  `rm_status == "CANARY_RISK_HALTED" or halt_state_raw != halt_active_value`
  → GATE_RED; `allowed = all(...PASS...)` (`canary_entry_auth.py:234`).
- RED sonucu: `canary_live.py:2168-2179` — `rec["result"]="BLOCKED"`,
  ENTRY_BLOCKED risk olayı, `return out` → emir zinciri DURUR.
- HALT durum kaynağı: `halt_state` property `canary_live.py:697-699`
  (kalıcı `live_state` anahtarı); `rm.status` `canary_risk.py:169-171`
  (`canary_state:status`).

### 2.2 Katman 2 — strateji kapıları (`_entry_blockers`)

- `canary_live.py:1661-1663`: `self.rm.status == STATUS_HALTED or
  self.halt_state != HALT_ACTIVE` → reasons'e "HALT (...)" eklenir.
- RED sonucu: `canary_live.py:2180-2189` — BLOCKED + ENTRY_BLOCKED
  olayı + `return out`.

### 2.3 Katman 3 — entry-gate flock'u ALTINDA son kontrol (TOCTOU kapanışı)

- `try_entry` kritik bölümü: `canary_live.py:2301-2302` —
  `with entry_gate(self.db_path, timeout_s=30.0):` altında
  `_final_entry_gate(direction)` çağrılır.
- `_final_entry_gate` HALT yeniden okuması: `canary_live.py:2468-2470`
  (`self.rm.status == STATUS_HALTED or self.halt_state != HALT_ACTIVE`
  → reasons). PAUSE bilinmeyen değer de RED'dir
  (`canary_live.py:2466-2467`).
- RED sonucu: `canary_live.py:2309-2320` — INTENT SATIRI YAZILMADAN
  BLOCKED + `return out`. Yani HALT'ta DB'ye giriş niyeti bile
  yazılmaz.

### 2.4 Katman 4 — atomik risk kapısı (`rm.check_order`)

- `canary_live.py:2323` (flock altında) → `check_order`
  (`canary_risk.py:388`) → `_check_order_local`
  (`canary_risk.py:437`).
- `canary_risk.py:461-463`: `self.status == STATUS_HALTED` →
  `OrderRejected("CANARY_RISK_HALTED (kalıcı; yalnız operatür
  onayıyla sıfırlanır)")`.
- Ayrıca `canary_risk.py:456-460`: toplam zarar eşiği aşılırsa
  hesaplamanın İÇİNDE `_halt` çağrılır + emir reddedilir (eşik anında
  HALT'a geçiş + ret aynı atomda).

### 2.5 Katman 5 — gönderim öncesi ZORUNLU geçit (`_entry_submission_guard`)

- `_submit_exchange_order` (`canary_live.py:2006-2042`) emir sınıfını
  PARAMETRELERDEN belirler (`classify_order`,
  `canary_entry_auth.py:108-124`: closePosition→PROTECT,
  reduceOnly→REDUCE, ikisi de yok→ENTRY — fail-closed).
- ENTRY sınıfı → `_entry_submission_guard`
  (`canary_live.py:2026-2030` çağrı; tanım `canary_live.py:1980-2004`).
- HALT kontrolü `canary_live.py:2001-2004`:
  `if self.rm.status == STATUS_HALTED or self.halt_state !=
  HALT_ACTIVE: raise EntryNotAuthorized("HALT", ...)`.
- İstisna yakalama `canary_live.py:2366-2386`: INTENT satırı
  REJECTED işaretlenir, karar RETRYABLE_BLOCK'a döner, `return out` —
  **emir borsaya ASLA gönderilmez.**

Özet: HALT bayrağı, tek bir kontrol noktasına değil, değerlendirme
anından borsaya POST'a kadar 5 BAĞIMSIZ katmanda girişi keser
(katman 3 ve 5, kontrol ile emir arasındaki yarış penceresini flock
altında kapatır — TOCTOU kapalıdır).

### 2.6 DIŞ kill (sürecin durdurulması) girişi nasıl engeller?

- Süreç öldüğünde hiçbir thread çalışmaz → `exchange.new_order`'ın tek
  çağrı noktası (`canary_live.py:2039/2033`) çalışamaz → yeni ENTRY
  TEKNİK OLARAK İMKÂNSIZDIR. Bu fail-stop davranıştır (sessiz değil).
- Bot dururken borsa-taraflı koruma yaşamaya DEVAM EDER: her pozisyon
  için STOP_MARKET CONDITIONAL (closePosition=true,
  workingType=MARK_PRICE, −5 USDT bütçesinden) — `canary_live.py:18-21`
  başlık sözleşmesi.
- SIGTERM temiz kapanma yoludur: `canary_runner.py:353-358` SIGTERM/
  SIGINT handler → `lc.stop()`; `canary_live.py:5578-5580` finally →
  `stop()` + `release_worker_lock()`.
- HALT zinciri restart-güvenlidir: `run_halt_sequence`
  (`canary_live.py:4122-4124`) "restart güvenli (durum kalıcı)";
  durum `live_state:halt_state`'te kalıcıdır (`canary_live.py:736-754`).

### 2.7 Dürüst sınırlar (kanıt zincirinin uçları)

1. **Kill YALNIZ ENTRY sınıfını engeller; çıkış/koruma bilinçli
   muaf** (kural 9): `check_order` yalnız yeni/açıcı emirler için
   geçerlidir (`canary_risk.py:389-391`); `close_position` HALT'ta da
   çağrılabilir (`canary_risk.py:233-234`); PROTECT/REDUCE sınıfları
   yetki/pause/HALT kapılarına tabi DEĞİLDİR
   (`canary_live.py:2020-2023`, R7). Bu bir eksiklik değil İSTEMLİ
   tasarım: kill pozisyonları çıkışsız bırakmaz, tersine botun kendi
   HALT zinciri TÜM pozisyonları kapatır (`run_halt_sequence`
   `canary_live.py:4180-4193`: EXITING_ALL → her açık pozisyona
   `initiate_risk_exit(pos_id, "TOTAL_HALT")`).
2. **Süreç kill'i sırasında askıda kalan ENTRY emirleri**: bot
   canlıyken HALT_INTENT adımı bekleyen giriş emirlerini iptal eder
   (`canary_live.py:4132-4175`); süreç öldürüldüyse bu iptal
   yapılamaz → SUBMITTED/UNKNOWN/PARTIALLY_FILLED emirler borsada
   kalabilir. Watchdog'un API anahtarı emir yetkisiz olduğundan
   (§3, §7) bunları iptal edemez. Risk sınırlıdır (girişler MARKET
   tipidir — `canary_live.py:2345` — dolması anlıktır) ama sıfır
   DEĞİLDİR. **Mitigasyon (PROPOSED)**: K1 sonrası TRIPPED raporu
   askıda emirleri DB'den listeler; operatör reset prosedürü
   borsa openOrders kontrolünü ZORUNLU adım olarak içerir (§7.4).
3. **HALT'ı sıfırlayabilecek tek taraf operatördür**:
   `operator_reset` (`canary_risk.py:173-178`) ve `operator_release`
   (`canary_live.py:4262-4268`) — kod bunları otomatik ÇAĞIRMAZ.

**Bölüm 2 etiketi: VERIFIED** (tüm satır referansları bu belge için
izlenmiştir; kod DEĞİŞMEDİ).

---

## 3. Mimari: ayrı süreç, ayrı yetki modeli (giderilecek eksik g)

```
┌──────────────────────── operatör (insan) ─────────────────────────┐
│  • /etc/canary-watchdog/config.json YAZAR (root; 0640              │
│    root:canary-watchdog) — limitler + armed bayrağı                │
│  • watchdog CLI: kill --confirm / reset --confirm / status         │
│  • bot HALT sıfırlaması: canary_control (operator_reset/release)   │
│  • bot RESTART kararı: YALNIZ operatör (watchdog asla restart Yok) │
└───────┬──────────────────────────────────────────┬────────────────┘
        │ yazma (config, onay)                      │ okuma (alarm)
┌───────▼─────────────────┐            ┌────────────▼───────────────┐
│ WATCHDOG süreci          │            │ Alarm kanalları            │
│  OS kullanıcısı:         │──alarm────►│  • alarm dosyası (her zaman)│
│  canary-watchdog         │            │  • SMTP e-posta (kimlik    │
│  • borsa REST: SALT-     │            │    gelince; öncül koşul)   │
│    OKUMA anahtarı (emir  │            └────────────────────────────┘
│    yetkisi YOK)          │            ┌────────────────────────────┐
│  • bot DB: mode=ro       │◄───izler───│ BOT süreci (canary_live.py)│
│  • /proc/<worker_pid>    │            │  katman DEĞİŞMEZ           │
│  • kill yetkisi: YALNIZ  │            │  watchdog bota EMİR        │
│    bot pid'ine sinyal    │            │  VEREMEZ/restart EDEMEZ    │
│  • kendi SQLite'u (bot   │            └────────────────────────────┘
│    DB'sinden AYRI)       │
└──────────────────────────┘
```

Yetki kuralları:
1. Watchdog `canary-watchdog` adlı AYRI Unix kullanıcısıyla çalışır;
   systemd unit'i `User=canary-watchdog`, `ReadWritePaths=` yalız
   watchdog'un kendi dizini (durum DB'si + loglar).
2. Config `/etc/canary-watchdog/config.json`: sahip `root:
   canary-watchdog`, mode `0640` — yalnız operatör (root) yazar; bot
   kullanıcısının okuma/yazma yolu YOKTUR (izin bitleriyle garanti).
   Config şema doğrulaması fail-closed: bozuk/eksik config → INIT
   FAULTED (§5), watchdog müdahale etmeden alarm üretir.
3. Bot DB'si SADECE `mode=ro` açılır (`sqlite3.connect("file:...?
   mode=ro", uri=True)` — `monitor_live.py:22-23` deseni). Watchdog
   bot DB'sine ASLA yazmaz → `halt_state`/`ENTRY_PAUSE`'ı doğrudan
   DEĞİŞTIREMEZ (bilinçli tasarım: watchdog botun iç durum
   makinesine müdahale etmez; etkisi süreç sinyali + alarm ile sınırlı).
4. Borsa anahtarı SALT-OKUNUR yetkili ayrı anahtardır
   (`GET /fapi/v2/positionRisk`, `GET /fapi/v2/account` —
   `canary_exchange.py:270-275`); emir yetkisi YOKTUR → watchdog
   borsada close-all YAPAMAZ (v1'deki opsiyonel K2 close-all V2'de
   KALDIRILDI — salt-okunur anahtar ilkesiyle çelişiyordu; pozisyon
   kapatma operatör eylemidir, §10).
5. Kill yetkisi: watchdog, config'de tanımlı bot pid'ine (DB'den
   okunan `worker_pid` + `/proc` doğrulaması) YALNIZ SIGTERM/SIGKILL
   gönderebilir; başka hiçbir sürece sinyal gönderemez (yanlış-pid
   koruması: pid'in `/proc/<pid>/cmdline` içeriği bot sürecini
   doğrulamıyorsa sinyal GÖNDERİLMEZ — fail-closed).
6. Watchdog botu ASLA yeniden BAŞLATMAZ (canlıda restart operatör
   kararıdır; `paper_supervisor.py`'ın restart davranışından bilinçli
   farklılık — `paper_supervisor.py:5-8`).
7. Watchdog'un kendisi izlenir: her çevrimde kendi dizinine kalp
   atışı yazar (ts + çevrim özeti); N=3 çevrim sakin kalırsa operatör
   e-postası/dosya alarmı (SMTP kanalı ayrı kapıdır — kimlik bekliyor).

**PROPOSED** (3. maddedeki mode=ro deseni ve 4. maddedeki endpoint'ler
VERIFIED: `monitor_live.py:22-23`, `canary_exchange.py:270-275`).

---

## 4. UNARMED modeli — risk limitleri ÖNERİDİR, otomatik onay YOK

**BAĞLAYICI KURAL (Talimat E §6):** mevcut −10 USDT (günlük/toplam),
−30 USDT (haftalık), 100 USDT (notional), 2 pozisyon gibi risk
limitleri otomatik-onaylı SAYILMAZ. Bunlar YALNIZCA ÖNERİ olarak
config şablonunda yorum satırı/`null` alan olarak bulunur.

Mekanik:
1. Config'de kill-kapsamlı HERHANGİ BİR limit boş/`null`/eksikse
   watchdog **UNARMED** durumundadır: hiçbir kill eylemi TETİKLENMEZ,
   yalnızca alarm üretilir (§6 sinyal tablosu). Boş limit = "eşik
   yok" DEĞİL, "izle + alarmla, müdahale etme" demektir.
2. UNARMED→ARMED geçişi YALNIZ operatör yazılı onayıyla:
   config'e (a) TÜM kill-kapsamlı limitlerin SOMUT değerlerinin
   yazılması + (b) `armed: true` + (c) onay kaydı (operatör adı, tarih,
   kapsam, gerekçe) yazılır. Onay kaydı watchdog'un kendi append-only
   denetim zincirine hash-zincirli yazılır (desen:
   `canary_entry_auth.py:380` `_audit_hash`). Config 0640 root-own
   olduğundan bu yazma yalnız operatörün elindedir (§3).
3. ARMED durumunda bile her kill eylemi denetim zincirine
   sinyal+kaynak değer+tarihle yazılır; silinemez.
4. Watchdog kendini ASLA arm edemez; `armed` bayrağı config'ten
   okunur ve config değişikliği (sha256 farkı) bir sonraki çevrimde
   ALARM olarak raporlanır.
5. Öneri limitler (yalnız ÖRNEK, otomatik kabul YOK):
   günlük gerçekleşen kayıp −10 USDT; haftalık −30 USDT; toplam açık
   notional 100 USDT; açık pozisyon sayısı 2. Bu sayılar botun iç
   limitleriyle AYNI DEĞERDEDİR (`canary_risk.py:35-39`) — ama
   bağımsız KAYNAKTAN (borsa REST) izlenirler; bot muhasebesi
   bozulsa bile watchdog kendi ölçümünü yapar.

**PROPOSED** (5. maddedeki bot iç limit değerleri VERIFIED:
`canary_risk.py:35-39`).

---

## 5. Durum makinesi (PROPOSED)

```
                 config geçerli + self-test PASS
   INIT ────────────────────────────────────────► UNARMED
     │                                               │
     │ config bozuk / self-test FAIL                 │ operatör: limitler +
     ▼                                               ▼ armed:true + onay kaydı
  FAULTED ◄──(watchdog iç hatası: DB okunamıyor,    ARMED
     ▲         REST kalıcı hata, kendi DB bozuk)      │
     │                                               │ kill-kapsamlı sinyal eşiği
     │ operatör reset --confirm                       │ (CLASS_HARD) aşıldı
     ▼                                               ▼
  FAULTED ◄──────(kalıcı iç hata)──────────────── TRIPPED
     ▲                                               │
     │                                               │ operatör reset --confirm
     │ operatör reset (arızayı çözdükten sonra)      ▼
     └──────────────────────────── UNARMED veya ARMED (config armed bayrağına göre)
```

Geçiş koşulları ve kalıcılık:
- TÜM durum geçişleri watchdog'un KENDİ SQLite dosyasına yazılır
  (bot DB'sinden AYRI; restart sıfırlayamaz — `canary_risk.py` "kural
  7" ile aynı ilke).
- **INIT**: açılış; config yüklenir, şema doğrulanır, self-test
  (REST erişimi, DB mode=ro açılışı, alarm kanalı yazımı) yapılır.
  Kill YAPAMAZ; yalnız başarısızlık alarmı üretir.
- **UNARMED**: varsayılan sürekli durum. TÜM sinyaller izlenir ve
  değerlendirilir; TÜM eylemler = alarm (dosya + varsa SMTP). Kill
  switch MEKANİK OLARAK İNHİBE edilir (kod yolu: kill fonksiyonu
  yalnız ARMED durumunda çağrılabilir; durum kontrolü kill çağrısının
  İÇİNDE ikinci kez yapılır — savunma derinliği).
- **ARMED**: yalnız operatör onayıyla (§4). CLASS_SOFT sinyaller →
  alarm; CLASS_HARD sinyaller → K1 kill (§7) + alarm + TRIPPED.
- **TRIPPED**: kill uygulandı. İzleme OKUMA olarak devam eder; ikinci
  kill inhibited (çift-kill yok). Süreç yeniden canlanırsa (birisi
  botu restart ettiyse) kill TEKRAR UYGULANMAZ — yalnız CRITICAL
  alarm ("bot süreç TRIPPED iken yaşıyor") — watchdog operatörle
  kavga etmez; restart zaten operatör yetkisindedir (§3.6). Sıfırlama
  YALNIZ operatör `reset --confirm` ile.
- **FAULTED**: watchdog'un KENİDİ arızası (config bozuk, bot DB'si
  açılamıyor, REST kalıcı hata, kendi DB bozuk). Fail-safe yönü:
  arızalı watchdog ASLA müdahale etmez — kill inhibited, yalnız
  best-effort alarm. Geçici sınıf arızalar (REST/DB kısa kesinti)
  için otomatik toparlanma: 3 ardışık sağlıklı tam çevrim sonrası
  önceki duruma (UNARMED/ARMED) DÖNER; 1 saat üzeri arızada alarm
  tırmandırılır. Kalıcı sınıf (config/kendi DB bozuk) → yalnız
  operatör reset.

Her durumda watchdog'un bota yapabildikleri/yapamadıkları:

| Durum | Alarm | Kill (K1) | Bot restart | Bot DB yazma | Borsa emri |
|---|---|---|---|---|---|
| INIT | evet (başarısızlıkta) | HAYIR | HAYIR | HAYIR | HAYIR |
| UNARMED | evet | **HAYIR (inhibe)** | HAYIR | HAYIR | HAYIR |
| ARMED | evet | evet (yalnız CLASS_HARD) | HAYIR | HAYIR | HAYIR |
| TRIPPED | evet | HAYIR (tekrar yok) | HAYIR | HAYIR | HAYIR |
| FAULTED | best-effort | HAYIR | HAYIR | HAYIR | HAYIR |

Hiçbir durumda: borsa emri, bot DB yazma, bot restart, config yazma.

**PROPOSED**

---

## 6. Hata tablosu: izlenen sinyaller (giderilecek eksik a, b, c, e)

Sinyal sınıfları: **CLASS_HARD** = kill-kapsamlı (ARMED'de K1;
UNARMED'de YALNIZ alarm); **CLASS_SOFT** = bilgi/eğilim (her zaman
yalnız alarm); **CLASS_INFO** = kill anlamsız/zararlı olur (her zaman
yalnız alarm; eylem operatördedir).

| # | Sinyal | Kaynak (bağımsız) | Eşik (ÖNERİ — §4) | Sınıf | ARMED'de eylem | UNARMED'de davranış |
|---|---|---|---|---|---|---|
| S1 | Günlük gerçekleşen kayıp (PnL+komisyon+funding, UTC günü) | REST `/fapi/v2/account` + income; bot mark'ına BAĞIMSIZ | −10 USDT | HARD | %80'inde SOFT-alarm; eşikte K1 kill + alarm | eşikte YALNIZ alarm |
| S2 | Haftalık kümülatif kayıp (7 gün) | REST income | −30 USDT | HARD | eşikte K1 kill + alarm; sıfırlama yalnız operatör | YALNIZ alarm |
| S3 | Toplam açık notional (REST positionRisk toplamı, bot muhasebesinden bağımsız) | REST `/fapi/v2/positionRisk` (`canary_exchange.py:270-272`) | 100 USDT | HARD | eşikte K1 kill + alarm | YALNIZ alarm |
| S4 | Açık pozisyon sayısı (positionAmt≠0 sembol sayısı) | REST positionRisk | 2 | HARD | eşikte K1 kill + alarm | YALNIZ alarm |
| S5 | Mutabakat drift (MISSING_ON_EXCHANGE / UNOWNED_POSITION / SIZE_MISMATCH; tolerans §8) | REST ↔ bot DB (mode=ro) | >0 sembol, M=2 ardışık çevrim | HARD | K1 kill + alarm | YALNIZ alarm (M=2 yine uygulanır — yanlış alarm spamı engellenir) |
| S6 | Defter-dışı fill (live_orders FILLED + pos_id NULL — late-fill işlenmemiş) | bot DB (mode=ro) | >0 satır, M=2 çevrim | HARD | K1 kill + alarm | YALNIZ alarm |
| S7 | Kalp atışı tazeliksizliği | `live_cycles.jsonl` son RISK_TICK yaşı (§9) | 900 s (3× 300s strateji çevrimi — `paper_supervisor.py:36` gerekçesi) | INFO | CRITICAL alarm (kill YOK — §9.3) | CRITICAL alarm |
| S8 | Süreç ölümü | `/proc/<worker_pid>` + `entry_auth_instance` pid (§9) | pid yok | INFO | CRITICAL alarm + rapor (restart operatör) | CRITICAL alarm |
| S9 | Watchdog kendi kalp atışı kesintisi | watchdog dizini | 3 çevrim sessiz | INFO | operatör alarmı | aynı |
| S10 | Config bütünlük değişimi | config sha256 | her değişiklik | SOFT | alarm (+ yeni config'in armed/limit alanları yeniden değerlendirilir) | aynı |
| S11 | REST/DB okuma kalıcı başarısızlığı | watchdog iç | çevrimin %100'ü, 3 ardışı | — | FAULTED'a geçiş (kill inhibited; §5) | aynı |
| S12 | Bot süreç RSS belleği | `/proc/<pid>/status` (`paper_supervisor.py:58-66` deseni) | 512 MB | SOFT | alarm (kill YOK — bellek kill'i operatör kararı; `paper_supervisor.py:141-143`'ten bilinçli farklılık: restart yok) | aynı |
| S13 | Askıda ENTRY emri (SUBMITTED/UNKNOWN/PARTIALLY_FILLED yaşı) | bot DB (mode=ro) | 600 s | SOFT | alarm (iptal watchdog'un elinde DEĞİL — §2.7.2) | aynı |

Notlar:
- S1/S2'nin ölçümü botun `positions` defterine DAYANMAZ: gerçekleşen
  PnL borsa income kayıtlarından (symbol=USDT, hesap-seviyesi) ve
  pozisyon bazlı realized PnL from positionRisk geçmişinden toplanır —
  bot muhasebe hatası watchdog ölçümünü etkilemez (tehdit modeli §1).
- S3/S4'ün bot iç karşılıkları `canary_risk.py:35-39`'da VERIFIED
  olsa da watchdog için bunlar YALNIZ ÖNERİ (§4).
- Kill'in anlamı (S1-S6): süreç durunca yeni ENTRY teknik olarak
  imkânsızdır (§2.6 kanıtı); açık pozisyonlar borsa-taraflı
  STOP_MARKET koruması altında kalır (`canary_live.py:18-21`).

**PROPOSED** (kaynak satırları VERIFIED: tabloda belirtilmiş).

---

## 7. Kill hiyerarşisi, kill switch ve operatör reseti (eksik a, e, f)

### 7.1 Eylem hiyerarşisi (alarm → kill)

```
L0 SOFT-ALARM  : eşiklerin %80'ine yaklaşım / CLASS_SOFT sinyaller
                 → alarm dosyası (+SMTP varsa); müdahale YOK
L1 ALARM       : kill-kapsamlı eşik aşıldı + UNARMED
                 → CRITICAL alarm; müdahale YOK (bilinçli)
L2 KILL (K1)   : kill-kapsamlı eşik aşıldı + ARMED
                 → bot pid'ine SIGTERM → 60s içinde çıkamazsa SIGKILL
                 → TRIPPED + alarm + askıda emir raporu
```

K1 ayrıntısı:
1. Hedef pid DB'den `worker_pid` (`canary_live.py:769`) okunur ve
   `/proc/<pid>/cmdline` ile bot süreci olduğu DOĞRULANIR (yanlış-pid
   koruması; doğrulanamazsa kill İPTAL + FAULTED alarmı — pid reuse
   riski kapatılır).
2. ÖNCE SIGTERM (temiz kapanma: `canary_runner.py:353-358` handler →
   `lc.stop()`; HALT zinciri durumları kalıcı olduğundan restart'ta
   kaldığı yerden devam eder — `canary_live.py:4122-4124`).
3. 60 saniye içinde süreç çıkarsa SIGKILL YOK; çıkamazsa SIGKILL.
4. K2 (borsa close-all) V2'de YOKTUR: watchdog anahtarı emir yetkisiz
   (§3.4); pozisyon kapatma operatör eylemidir. v1 §5(f)'deki
   "opsiyonel K2" tasarımdan ÇIKARILDI (gerekçe: salt-okunur anahtar
   ilkesiyle çelişki + emir gönderen watchdog'un kendi hata riski).

### 7.2 Acil durdurma (kill switch)

- Operatör anında durdurma istiyorsa: `canary_watchdog_ctl kill
  --confirm` (watchdog CLI'si K1'i operatör adına uygular; TRIPPED'e
  geçer) VEYA doğrudan `systemctl stop` (birincil yol — watchdog'a
  gerek yoktur). Watchdog CLI kill'i denetim zincirine operatör
  kimliğiyle yazar.
- Watchdog'un kendisini durdurmak watchdog'u etkisizleştirmez
  MÜDAHALE açısından (UNARMED zaten kill yapmıyordu); watchdog ölümü
  S9 alarmı/kalp atışı yokluğuyla operatöre görünür (§3.7).

### 7.3 Operatör reseti

İki AYRI ve ayrı yetkili reset vardır (karıştırılmamalı):
1. **Bot HALT reseti** (mevcut, DEĞİŞMEZ): `canary_risk.py:173-178`
   `operator_reset` + `canary_live.py:4262-4268` `operator_release`
   — operatör aracı (`canary_control.py`) üzerinden.
2. **Watchdog reseti**: `canary_watchdog_ctl reset --confirm --reason`
   → TRIPPED/FAULTED → config'teki armed bayrağına göre UNARMED veya
   ARMED. Limitler hâlâ boşsa reset SONUÇ DURUMU DAİMA UNARMED'dir
   (§4.1).

### 7.4 Reset öncesi ZORUNLU operatör kontrol listesi (PROPOSED)

1. TRIPPED raporunu oku (tetik sinyal, kaynak değerler, tarih).
2. Borsa openOrders/openAlgoOrders: askıda ENTRY emri var mı (§2.7.2)?
3. Borsa positionRisk: açık pozisyon + koruma (STOP_MARKET) durumu.
4. Neden düzeltildi (kök neden) — kayıt onay metnine yazılır.
5. Sıra: önce bot tarafı çözülür (gerekirse HALT reseti), SONRA
   watchdog reseti.

**PROPOSED** (7.1.2-3'teki sinyal yolları ve restart-güvenliği VERIFIED:
`canary_runner.py:353-358`, `canary_live.py:4122-4124`, `18-21`).

---

## 8. Borsa-DB mutabakat bileşeni (eksik d)

- Sınıflar botunkilerle AYNI isim ve semantikte bağımsız uygulanır:
  MISSING_ON_EXCHANGE / UNOWNED_POSITION / SIZE_MISMATCH
  (kaynak karşılaştırma mantığı VERIFIED: `canary_risk.py:556-575`
  `reconcile()` — ama orası bot süreci İÇİNDE çağrılır; watchdog
  bunu KENDİ kodunda, mode=ro DB + REST ile yeniden uygular).
- **SIZE_MISMATCH toleransı**: bot kodu tam eşitlik kullanır
  (`canary_risk.py:572-573`, `direction*units != positionAmt`).
  Watchdog önerisi: varsayılan tolerans `1e-9` mutlak (bot ile aynı
  etkin davranış) + operatör config opsiyonu `qty_step_tolerance`
  (sembol stepSize'ına göre yuvarlama kaynaklı nano-farkları yutmak
  için; AÇIK varsayılan DEĞİLDİR — açılırsa tolerans değerleri denetim
  kaydına yazılır). Kayan nokta dersi: eşik karşılaştırmalarında
  epsilon kullanımı (`canary_risk.py:42-53` `_LOSS_EPS` gerekçesi).
- Flapping tekilleştirme: aynı drift sınıfı M=2 ardışık çevrimde
  görünüyorsa kesin (S5); tek çevrimlik görünüm yalnız SOFT-alarm
  (REST anlık tutarsızlığı / aktarım yarışı ayırt edilir).
- Defter bütünlüğü ek kontrolü (S6): `live_orders` tablosunda
  kind='ENTRY', status FILLED/PARTIALLY_FILLED ve pos_id NULL satır =
  işlenmemiş fill (bot canlıyken `canary_live.py:4347-4352` çözümleme
  döngüsü ele alır; süreç ölüyse kalır → watchdog bunu görür).
- UNOWNED_POSITION semantiği: bot sahipliği C281 önekiyle kanıtlar
  (CLIENT_PREFIX); watchdog UNOWNED görürse bota değil OPERATÖRE
  raporlar — sahipliği kanıtlanamayan pozisyona watchdog DOKUNMAZ
  (botun kendi ilkesiyle aynı: `canary_live.py:4222-4224`).

**PROPOSED** (kaynak referanslar VERIFIED).

---

## 9. Heartbeat / süreç ölümü izleme (eksik b)

### 9.1 Mevcut durum (VERIFIED)

- Canlı bot KALP ATIŞI DOSYASI YAZMAZ (grep: `canary_live.py` içinde
  heartbeat YOK; heartbeat deseni yalnız paper runner'da —
  `paper_supervisor.py:131-139` read_heartbeat/stale kontrolü).
- Canlı botun süreç-kimliği ve tazelik kaynakları:
  a) `worker_pid` + `worker_lease_ts` kalıcı state'e yazılır
     (`canary_live.py:769-770`); worker flock'u
     `canary_live.py:757-767` (süreç ölünce kernel flock'u bırakır).
  b) `entry_auth_instance = "{ts}:{pid}"` her kurulumda yeniden
     yazılır (`canary_live.py:670-671`) — restart eski grant'i
     geçersiz kılar.
  c) `live_cycles.jsonl` her risk çevrimine `RISK_TICK` kaydı yazar
     (`canary_live.py:4275, 4402`); risk çevrimi stratejiyi beklemez
     (başlık `canary_live.py:4-5`).
  d) `monitor_live.py` canary defterine BAKMAZ (yalnız whale/signal
     DB'leri — `monitor_live.py:12-14`); canary liveness'ı izleyen
     araç YOKTUR.

### 9.2 Watchdog liveness ölçümü (PROPOSED)

1. **Birincil**: `live_cycles.jsonl` son `RISK_TICK` kaydının yaşı
   (mode=ro okuma). Eşik önerisi 900 s (3× 300 s strateji çevrimi —
   `paper_supervisor.py:36` "3x interval" gerekçesinin aynı oranı).
2. **İkincil**: DB'den `worker_pid` okunur; `/proc/<pid>` varlığı +
   `cmdline` bot doğrulaması (`paper_supervisor.py:58-66` /proc
   deseni). Süreç ölü ama son RISK_TICK tazeyse (yarış) bir sonraki
   çevrimde kesinleşir.
3. **Üçüncül**: `entry_auth_instance` pid'si ile `worker_pid`
   tutarlılığı (ikisi de bot DB'sinden) — uyuşmazlık SAHTE/eski pid
   göstergesidir → SOFT-alarm + FAULTED değil alarm (veri bozukluğu
   operatör incelemesi ister).
4. Watchdog worker flock dosyasına ASLA dokunmaz (kilit almak yeni
   bot başlangıcını bozar; yalnız okunur).

### 9.3 Neden süreç ölümü/hung durumunda kill DEĞİL alarm (tasarım kararı)

Süreci öldürmek (a) zaten ölü bir sürece anlamsızdır, (b) HUNG bir
süreci öldürmek EXIT yönetimini ve botun kendi HALT/SAFE_EXIT
zincirlerini de durdurur — kalan tek koruma borsa-taraflı
STOP_MARKET olur. Kill'in beklenen faydası (yeni girişi kesmek)
zaten watchdog'un DIŞ kill'iyle elde edilir AMA hung süreç senaryosunda
giriş zaten olmuyor (döngü asılı = try_entry çalışmıyor). Bu yüzden
S7/S8 = CLASS_INFO: CRITICAL alarm, eylem (restart) OPERATÖR kararı
(§3.6 — restart yalnız operatör). Bu v1'e göre daraltılmış, dürüst
bir karardır.

**§9.1 VERIFIED; §9.2-9.3 PROPOSED.**

---

## 10. Yetki matrisi (eksik g)

| Eylem | Watchdog | Bot | Operatör |
|---|---|---|---|
| Borsa emri göndermek (giriş/çıkış/koruma/close-all) | **HAYIR** (anahtar emir yetkisiz) | evet (tek kapı `canary_live.py:2006-2042`; ENTRY 5 katman kapılı §2) | evet (manuel müdahale) |
| Bot DB'ye yazmak | **HAYIR** (mode=ro) | evet | evet (canary_control araçları; flock altında `canary_live.py:452-473` set_entry_pause deseni) |
| `halt_state` / `ENTRY_PAUSE` değiştirmek | **HAYIR** | HALT tetikler; sıfırlamaz | evet (`canary_risk.py:173-178`, `canary_live.py:4262-4268`) |
| Bot sürecini DURDURMAK (SIGTERM/SIGKILL) | evet — YALNIZ ARMED + CLASS_HARD (§6) veya operatör `kill --confirm` | kendisi (temiz kapanma) | evet (her zaman; birincil yol) |
| Bot sürecini BAŞLATMAK/RESTART | **HAYIR** (asla) | — | **YALNIZ operatör** |
| Watchdog config yazmak | **HAYIR** | **HAYIR** (izin bitleri) | evet (root; 0640) |
| Watchdog'u ARM etmek | **HAYIR** (kendini arm edemez) | **HAYIR** | **YALNIZ operatör yazılı onayıyla** (§4) |
| Watchdog TRIPPED/FAULTED resetlemek | **HAYIR** | **HAYIR** | evet (`reset --confirm`) |
| Watchdog'u durdurmak | — | **HAYIR** | evet (kalp atışı yokluğu alarmı üretir) |
| Alarm üretmek | evet | evet (risk_events) | okur |
| Borsa REST okumak (salt-okunur) | evet | evet | — |

**PROPOSED** (matriste VERIFIED referanslar: bot emir kapısı §2;
`set_entry_pause` `canary_live.py:452-473`; reset yolları §7.3).

---

## 11. Test planı (watchdog'un kendi test stratejisi)

Hiçbir test bu belgeyle KOŞULMADI — plan PROPOSED.

### 11.1 Birim testleri

1. Eşik sınır testleri: tam eşik, eşik±epsilon, kayan nokta temsili
   (`canary_risk.py:42-53` `_LOSS_EPS` dersi; −10'un IEEE-754 temsili
   9,999999999999998 olabilir — watchdog eşikleri de epsilon'la
   karşılaştırılır).
2. Durum makinesi: tüm geçişler; UNARMED→ARMED yalnız onay kaydıyla;
   **UNARMED'de kill YAPILAMAZ** (tüm CLASS_HARD sinyaller zorla
   aşıldığında bile sinyal gönderilmediği mock ile doğrulanır —
   kritik test).
3. Config doğrulama: eksik limit → UNARMED; bozuk JSON → INIT/
   FAULTED; `armed:true` + eksik limit → UNARMED (silme/inkar yok).
4. Tolerans sınıflandırması: SIZE_MISMATCH 1e-9 altı fark eşleşme
   sayılır; qty_step opsiyonu.
5. Denetim zinciri hash bütünlüğü; append-only ihlali.
6. Yanlış-pid koruması: cmdline doğrulaması başarısız → kill iptal.

### 11.2 Entegrasyon / simülasyon

1. Sahte REST sunucusu + kopya bot DB (mode=ro) ile uçtan uca çevrim;
   her sinyalin tetik/alarm yolu.
2. K1 tırmanması: SIGTERM'e temiz çıkan sahte süreç (SIGKILL YOK) /
   çıkmayan sahte süreç (60s sonra SIGKILL) — test sürecine karşı.
3. M=2 flapping tekilleştirme; REST kesintisinde FAULTED geçişi +
   3-sağlıklı-çevrim toparlanması.
4. Alarm kanalı: dosya çıktısı her durumda; SMTP stub.

### 11.3 Testnet aşaması (canlı öncesi)

1. `binance_testnet_plan_20261207.md` (C5) kapsamındaki testnet
   anahtarları/botuyla (koşum ayrı onay): önce UNARMED gölge koşusu —
   tüm sinyaller gerçek veriyle izlenir, kill mekanik olarak inhibe;
   alarm kalitesi ölçülür (yanlış-pozitif oranı).
2. Gölge koşusu tatmin ediciyse ve operatör AYRI yazılı onay verirse:
   testnette ARMED koşusu (kill, testnet botuna).
3. Canlıya alma: bu belgenin TÜM bileşenleri için ayrı operatör
   onayı; canlı ARMED koşusu ek şartlarla (prelive checklist
   `prelive_checklist_20261207.md` C7 ile hizalı).

### 11.4 Fail-safe yön testleri (kritik)

1. Config yok/bozuk → yalnız izler, kill yok.
2. Watchdog çökerse BOT DEĞİL operatör uyarılır (kalp atışı yokluğu).
3. Kill yanlışlıkla AÇIK başlamaz: varsayılan kurulum UNARMED'dir;
   `armed` config'e OPERATÖR tarafından yazılmadan ARMED mümkün
   DEĞİLDİR (negatif test: taze kurulum + tüm sinyaller aşık → kill
   yok).
4. Hata durumunda müdahale etmeden alarm (FAULTED kill-inhibe testi).

---

## 12. Etiket özeti ve açık operatör kararları

### Etiketler

| Bölüm | Etiket |
|---|---|
| §2 kill-in-ENTRY kanıt zinciri (5 katman + süreç-ölümü argümanı) | **VERIFIED** (canary_live.py / canary_entry_auth.py / canary_risk.py / canary_runner.py satır referanslarıyla) |
| §2.7.2 askıda-emir sınırı | VERIFIED (sınır kanıtı) + mitigasyon PROPOSED |
| §3 mimari/yetki | PROPOSED (mode=ro + endpoint desenleri VERIFIED) |
| §4 UNARMED modeli | PROPOSED (bağlayıcı talimat kuralı; bot iç limit değerleri VERIFIED `canary_risk.py:35-39`) |
| §5 durum makinesi | PROPOSED |
| §6 sinyal/hata tablosu | PROPOSED (kaynak satırlar VERIFIED) |
| §7 kill hiyerarşisi/reset | PROPOSED (sinyal yolları VERIFIED) |
| §8 mutabakat | PROPOSED (bot karşılaştırma mantığı VERIFIED `canary_risk.py:556-575`) |
| §9.1 mevcut liveness kaynakları | VERIFIED |
| §9.2-9.3 watchdog liveness tasarımı | PROPOSED |
| §10 yetki matrisi | PROPOSED (iç referanslar VERIFIED) |
| §11 test planı | PROPOSED (hiçbir test koşulmadı) |

FAIL etiketi gereken madde YOKTUR: kill mekanizması girişi teknik
olarak ENGELLEMEKTEDİR (§2); yani "kill yalnız alarm üretir"
eleştirisine karşı düzeltme gereken kod YOKTUR. Tek dürüst sınır
§2.7.2'dir (süreç-kill'i sonrası askıda emirler) ve bu bir bot kodu
hatası değil, dış-kill'in yapısal sınırıdır; mitigasyon §7.4'te.

### Açık operatör kararları (bu belge GO/ONAY ÜRETMEZ)

1. Risk limitlerinin SOMUT değerlerinin yazılması (öneriler: −10 /
   −30 / 100 / 2 — §4; otomatik kabul YOKTUR).
2. UNARMED→ARMED geçişinin yazılı onayı (config + onay kaydı).
3. Watchdog'un çalıştırılacağı makine (VPS'te ayrı kullanıcı / ayrı
   host) ve systemd unit kurulumu.
4. SMTP kimliği (alarm kanalı öncül koşulu; gelene kadar
   yalnız-dosyalı alarm).
5. `qty_step_tolerance` opsiyonunun açılıp açılmayacağı (§8).
6. Testnet gölge (UNARMED) koşusunun başlatılması (C5 planıyla
   birlikte, ayrı onay).
7. Uygulama: bu belge TASARIMdır — hiçbir kod yazılmadı; kod
   değişikliği/repo'ya ekleme AYRI operatör onayıdır.

**RAPOR SONU — V2 TASARIM TAMAMLANDI. UYGULAMA YOK. DURULDU.**
