# CANARY — AŞAMA (c): ALARM KANALI VE CANLI FAZ DURMA KURALI (2026-12-11)

Operatör talimatı v2 §2/c kapsamı. Durum: **VERIFIED_LOCAL** (kod + 13 yeni
test + mevcut bot tarafı suit referansı). Deploy yok → VERIFIED_RUNTIME
tanımsız; alarmın operatöre **ulaşması** (SMTP teslimi) operatör tarafı
alert.env kimliği bekler → **UNVERIFIED_RUNTIME**.

## 1. Canlı faz durma kuralı (iki katmanlı sözleşme)

**KURAL:** Canlı fazda herhangi bir kritik ihlal YALNIZCA **yeni girişleri**
durdurur. Açık pozisyonun risk yönetimi (mark takibi, stop-koruma emirleri,
SAFE_EXIT, flip çıkışı, HALT eşikleri) durmadan **bağımsız sürer**.
Yeniden giriş yalnız operatör onayıyla.

### Katman 1 — monitor (deploy/canary_monitor.py)

| Tetik | Yanıt | Pozisyon/exit'a dokunur mu? |
|---|---|---|
| Sürüm kimliği bozuk (git:commit, runner:release, manifest) | safe_stop | HAYIR |
| auth:grant ölü süreç / TTL dolmuş | safe_stop | HAYIR |
| db:state ulaşılamaz, service down | safe_stop | HAYIR |
| Sağlıklı / DEGRADED | — (sadece kayıt) | HAYIR |

`safe_stop` **yalnızca** iki eylem çağırır: `canary_control.py pause` ve
`canary_control.py entry-auth revoke` — kod yolu emir iptali / pozisyon
kapatma / borsa ucu içermez (test: `test_safe_stop_only_pause_and_revoke`).
`--check-only` modunda CRITICAL olsa bile HİÇBİR eylem yapılmaz (v2 §4).

### Katman 2 — bot (canary_live.py, mevcut, referansla kanıtlı)

`entry_paused=1` yalnız ENTRY gönderimini bloklar; `risk_tick`, mark
güncellemesi, koruma emri bakımı, SAFE_EXIT (−5), HALT (−10) bağımsız
sürer — `tests/test_blok30_entry_pause.py` 33 test, özellikle:
- `test_13_14_risk_tick_and_marks_continue`
- `test_15_safe_exit_minus_5_while_paused`
- `test_16_17_total_minus_10_halts_independently_of_pause`
- `test_18_pause_alone_does_not_close_position`
- `test_19_protection_orders_maintained_not_canceled`

Bu katman bu aşamada DEĞİŞMEDİ (yalnızca sözleşme referanslandı).

## 2. Alarm kanalı (operatör e-postası)

- Kimlik **operatör tarafından** VPS'te alert.env'e yazılır
  (ALERT_SMTP_HOST/PORT/USER/PASS/TO); monitor yalnız OKUR, değerleri
  loga/events'e ASLA yazmaz.
- Eksik/boş anahtar → kanal pasif (`load_alert_env() → None`);
  uydurma başarı üretilmez; `alert:kanal` denetimi UNKNOWN/INACTIVE raporlar.
- CRITICAL + eylem modunda: safe_stop SONRASI alarm gönderilir; gönderim
  hatası ana akışı etkilemez (durdurma zaten yapıldı), hata yalnız istisna
  SINIF adıyla kayda düşer (kimlik sızıntısı yok).
- Alarm gövdesi yapılanı ve yapılmayanı açıkça söyler: kritik kontroller +
  "Pozisyon/stop/exit akışına DOKUNULMADI. Yeniden giriş yalnız operatör
  onayıyla."
- `--test-alert` ile operatör teslimi elle doğrulanabilir (VPS tarafı,
  operatör eylemi).

## 3. Test kanıtı (tests/test_alert_channel_20261211.py — 13 test)

- `TestLoadAlertEnv` (5): dosya yok/eksik anahtar/boş değer → pasif;
  tamam → yüklü; `alert:kanal` durumu OK↔UNKNOWN/INACTIVE.
- `TestSendAlert` (2): başarı (starttls→login→send sırası, From/To/Subject);
  hata → yalnız istisna sınıfı, kimlik parçası YOK.
- `TestCriticalAlertFlow` (6): CRITICAL+eylem → alarm gider (gövde sözleşmesi
  dahil); --check-only → durdurma VE alarm YOK; kanal pasif → alarm
  denenmez ama durdurma yapılır; SMTP hatası akışı bozmaz; HEALTHY → alarm
  yok; events.jsonl kimlik taşımaz.

Koşum: `/usr/bin/python3.12 -m pytest tests/test_alert_channel_20261211.py`
→ **13 passed** (2026-12-11). Tam suit aşama (b) commit'inde 2210/0; bu
dosyayla 2223/0 beklenir (aşama (d) sonunda tek koşumla doğrulanacak).

## 4. Açık kapılar (operatör)

1. **alert.env kimliği** VPS'te doldurulmadı → alarm kanalı canlıda PASİF
   (UNVERIFIED_RUNTIME). `--test-alert` ile doğrulanmalı.
2. Monitor systemd unit'i repo sürümünü çalıştıracak şekilde güncelleme =
   deploy adımı = operatör onayı (bu görevde VPS'e dokunulmadı).
