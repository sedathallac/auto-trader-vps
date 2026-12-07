# Bağımsız Watchdog Tasarım Belgesi (Talimat D §3 C3)

Tarih: 2026-12-07 — Kapsam: futures-canary canlı botu için BOT SÜRECİNDEN AYRI
denetleyici/watchdog tasarımı. Bu belge TASARIMDIR; hiçbir kod yazılmadı,
hiçbir süreç başlatılmadı.

## 1. Amaç ve tehdit modeli

Botun kendi risk katmanı (`canary_risk.py` RiskManager) BOT SÜRECİNİN
İÇİNDE çalışır. Süreç donarsa, DB bozulursa veya karar döngüsü saparsa iç
limitler uygulanamaz. Watchdog'un amacı: **denetlenen kod bozulsa bile
kaybı sınırlayan, bot sürecinden bağımsız bir son savunma katmanı.**

Watchdog şu soruları sorar (botun kendisine güvenMEDEN):
1. Bugün/bu hafta ne kadar kayıp gerçekleşti? (borsa REST'ten bağımsız)
2. Açık toplam risk ve pozisyon sayısı tavanları aşıldı mı?
3. Borsadaki GERÇEK pozisyonlar bot defteriyle örtüşüyor mu?
4. Bot süreci yaşıyor mu ve kalp atıyor mu?

## 2. Mevcut durum (kod tabanı taraması)

- `canary_risk.py` L35-39: MAX_OPEN_POSITIONS=2, MAX_POSITION_NOTIONAL=100,
  MAX_TOTAL_NOTIONAL=100, MAX_POSITION_NET_LOSS=5, MAX_CANARY_NET_LOSS=10 —
  tümü süreç-İÇİ, `check_order` (L388) + `enforce` (L521) ile uygulanır;
  HALT kalıcıdır, yalnız `operator_reset` (L173) sıfırlar.
- `canary_live.py` L188-197: HALT durum makinesi; L314 ENTRY_PAUSE kalıcı
  bayrağı; L769-770 worker_pid + DB lease; L670-671 süreç örneği kimliği
  (restart grant'i geçersiz kılar).
- `canary_risk.py` L556-575: `reconcile()` — REST positionRisk ↔ bot defteri
  karşılaştırması ZATEN VAR (MISSING_ON_EXCHANGE / UNOWNED_POSITION /
  SIZE_MISMATCH) ama bot süreci İÇİNDE çağrılır; bağımsız karşılığı yoktur.
- `paper_supervisor.py` (L1-24, L130-148): heartbeat-stale + RSS watchdog
  YALNIZ paper runner için; canlı canary sürecini İZLEMEZ; canlıda restart
  kararı operatördür (supervisor'ın restart davranışı uygun DEĞİLDİR).
- `monitor_live.py`: salt-okunur izleme (exit 0/1/2) ama whale/signal
  DB'lerine bakar, canary defterine değil; müdahale yetkisi YOKTUR.
- SMTP alarm kanalı: planlanmış, kimlik bekliyor (henüz kod YOK).

**VERIFIED** (dosya/satır referanslarıyla; TASARIM — UYGULAMA/ÇALIŞTIRMA
OPERATÖR ONAYI GEREKLİDİR)

## 3. Mimari: ayrım ilkesi (PROPOSED)

```
┌─────────────── operatör (insan) ────────────────┐
│  • config yazma hakkı SADECE operatörde         │
│  • kalp atışı e-postası izlenir                  │
│  • KILLED/STOP sıfırlaması yalnız operatörde     │
└──────┬──────────────────────────────┬────────────┘
       │ yazma (config, onay)         │ okuma (alarm)
┌──────▼────────────────┐   ┌─────────▼──────────┐
│  WATCHDOG süreci      │   │ SMTP alarm kanalı  │
│  (ayrı OS kullanıcısı │──►│ (planlı kanal)     │
│   canary-watchdog)    │   └────────────────────┘
│  - read-only REST     │   ┌────────────────────┐
│  - DB mode=ro         │   │ BOT süreci         │
│  - /proc izleme       │◄──│ (canary_live.py)   │
│  - kill switch (ops.) │   │ katman DEĞİŞMEZ    │
└───────────────────────┘   └────────────────────┘
```

Yetki kuralları:
- Watchdog, `canary-watchdog` adlı AYRI bir Unix kullanıcısıyla çalışır;
  bot DB'sine ve kilit dosyalarına SADECE OKUR.
- Watchdog config'i (`/etc/canary-watchdog/config.json`; mode 0640, sahip
  root:canary-watchdog) yalnız operatör yazar; bot kullanıcısının yazma
  yolu YOKTUR (izin bitleriyle garanti).
- Watchdog bota EMİR VEREMEZ; yapabildikleri: (1) bot sürecini DURDURMAK,
  (2) alarm göndermek, (3) opsiyonel close-all (risk etiketi §7'de).
- Watchdog'un kendisi operatör tarafından izlenir: her çevrimde kalp
  atışı dosyası yazar; N çevrim sakin kalırsa e-posta (SMTP kanalı
  kullanılabilirliği ayrı kapıdır).
- Watchdog botu ASLA yeniden BAŞLATMAZ (canlıda restart operatör
  kararıdır; paper_supervisor'dan bilinçli farklılık).

**PROPOSED** — TASARIM — UYGULAMA/ÇALIŞTIRMA OPERATÖR ONAYI GEREKLİDİR

## 4. Okuma kanalları (nasıl okur) (PROPOSED)

1. **Borsa REST (salt-okunur):** `GET /fapi/v2/positionRisk` ve `GET
   /fapi/v2/account` (imzalı, yalnız okuma; `canary_exchange.py` L270/L274);
   watchdog anahtarı emir yetkisi OLMAYAN ayrı anahtardır.
2. **Bot DB (mode=ro):** `sqlite3.connect("file:...?mode=ro", uri=True)`
   deseni (monitor_live.py L22-23) — `positions` ve `canary_state` okunur;
   watchdog ASLA yazmaz.
3. **Süreç tablosu:** `/proc/<pid>` (paper_supervisor.py L58-66 deseni)
   + bot DB'sindeki `worker_pid`/`entry_auth_instance` ile eşleştirme.

## 5. Zorunlu bileşenler (a)-(f) (PROPOSED)

- **(a) Günlük kayıp kesici:** UTC gün sınırında sıfırlanan sayaç;
  gerçekleşmiş PnL + funding + komisyon (borsa REST kaynaklı). Eşik −X
  USDT/gün (X operatör config'i; öneri −10). Tetik: yeni giriş yok
  (watchdog bota YAZAMAZ — süreci durdurur/kill switch) + alarm.
- **(b) Haftalık kayıp kesici:** 7 günlük kümülatif; eşik öneri −30
  USDT; davranış (a) ile aynı ama sıfırlama yalnız operatör.
- **(c) Toplam açık risk tavanı:** REST positionRisk'ten toplam notional
  (bot mark'ına BAĞIMSIZ) > 100 USDT (canary_risk L37 ile aynı sayı,
  bağımsız kaynak) → alarm + (opsiyonel) durdurma.
- **(d) Pozisyon sayısı tavanı:** REST'te positionAmt≠0 sembol sayısı > 2 (canary_risk L35 ile aynı sayı) → alarm + durdurma adayı.
- **(e) Mutabakat:** canary_risk.reconcile() (L556) sınıflarının AYNI
  mantığı bağımsız uygulanır: MISSING_ON_EXCHANGE / UNOWNED_POSITION /
  SIZE_MISMATCH. Uyuşmazlık → kill switch + alarm. Flapping tekilleştirme:
  ardışık M çevrim (öneri M=2) aynı drift → kesin tetik.
- **(f) KILL SWITCH:** iki kademe — K1: bot sürecine SIGTERM (temiz kapanma
  şansı), 60s hâlâ ayaktaysa SIGKILL; K2 (opsiyonel, varsayılan KAPALI):
  borsa tarafında tüm pozisyonları reduce-only kapatma — ayrı `--confirm`
  tarzı operatör onay şeması ister (canary_control.py grant deseni).

## 6. Durum makinesi (PROPOSED)

```
HEALTHY ──(günlük eşik)──► DAILY_STOP ────► alarm; yeni giriş yok
   ├──(haftalık eşik)──► WEEKLY_STOP ─────► aynı + sıfırlama yalnız operatör
   ├──(mutabakat drift)─► RECONCILE_FAIL ─► kill switch (K1) → alarm
   └──(risk/sayı tavanı)► HEALTHY + alarm (yumuşak) / K1 (kesin ihlal)
DAILY_STOP / WEEKLY_STOP / RECONCILE_FAIL / KILLED → yalnız OPERATÖR sıfırlar
KILLED = kill switch uygulandı; süreç durdu; pozisyon durumu raporlandı
```

Geçişler watchdog'un KENDİ SQLite dosyasına (bot DB'sinden ayrı) kalıcı yazılır — restart sıfırlayamaz (canary_risk kural 7 ile aynı ilke).

## 7. Müdahale kanalları ve risk etiketleri (PROPOSED)

| Kanal | Risk | Açıklama |
|---|---|---|
| Süreç sinyali (SIGTERM→SIGKILL) | ORTA | Bot durur; borsa-taraflı STOP_MARKET koruması (canary_live L18-21) borsada yaşamaya DEVAM EDER. |
| Alarm e-postası (SMTP) | DÜŞÜK | Yalnız bilgilendirme; kanal kimliği bekliyor (öncül koşul). |
| Close-all (opsiyonel) | YÜKSEK | Emir gönderir; varsayılan KAPALI, açık operatör onayı olmadan etkinleşmez. |

## 8. Test stratejisi (PROPOSED)

- **Unit:** eşik sınırı testleri (tam eşik, eşik-üstü, kayan nokta —
  canary_risk `_LOSS_EPS` L53 dersine uygun tolerans); durum makinesi
  geçişleri; drift sınıflandırma.
- **Entegrasyon:** sahte REST sunucusu + kopya DB ile uçtan uca çevrim;
  SIGTERM/SIGKILL yedekliliği.
- **Fail-safe yönü (kritik):** kill switch ASLA yanlışlıkla AÇIK başlamaz
  — (1) config yoksa yalnız izler, (2) K2 varsayılan KAPALI, (3) hata
  durumunda müdahale etmeden alarm üretir, (4) watchdog çökerse bot DEĞİL
  operatör uyarılır (kalp atışı yokluğu).

## 9. Açık kararlar (operatör onayına bağlı)

1. Günlük/haftalık eşik değerleri (öneri −10 / −30 USDT).
2. Close-all (K2) kanalının hiç kurulup kurulmayacağı.
3. Watchdog'un çalıştırılacağı makine (VPS'te ayrı kullanıcı / ayrı host).
4. SMTP kimliği gelmeden yalnız-dosyalı ilk sürümde mi kalacağı.

**PROPOSED** — TASARIM — UYGULAMA/ÇALIŞTIRMA OPERATÖR ONAYI GEREKLİDİR
