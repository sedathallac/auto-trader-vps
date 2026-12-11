# CANARY v2 — Aşama 2 Madde 4 ve Madde 10 Doğrulaması (2026-12-11)

Dal: `feat/v2-completion-20261211` (8b2aa8e'den açıldı).
Kapsam: operatör talimatı v2 Aşama 2 madde 4 (grant / process_instance /
TTL güvenliği) ve madde 10 (restart, rollback, mükerrer ENTRY güvenliği).
Bu maddeler YENİ kod gerektirmez — doğrulama maddeleridir. Bu rapor kanıt
tablosu + eksik bulunursa düzeltme kaydıdır.

Koşum ortamı: `env -u BINANCE_KEY -u BINANCE_SECRET -u BINANCE_API_KEY -u
BINANCE_API_SECRET /usr/bin/python3.12 -m pytest ... -p no:cacheprovider`.
E14 testleri (tests/test_entry_auth_5_5_20261204.py) yalnız guard ortamında
koşar (setUpModule guard'ı); guard'sız koşumda skip ETKİNLİĞİN kanıtıdır
(yakalanamayan canlı anahtarla test koşması yasak).

---

## Madde 4 — Grant, process_instance ve TTL güvenliği: **VERIFIED**

### Kanıt tablosu

| Güvenlik özelliği | Kanıt (test) | Sonuç |
|---|---|---|
| Grant 4 zorunlu alan (reason/operator/TTL/instance) | `TestStoreGrantRevoke::test_grant_requires_reason_operator_ttl_instance` | PASS (guard'lı) |
| TTL bitiş sınır değerleri | `test_t10_ttl_expiry_boundaries` | PASS (guard'lı) |
| Restart eski grant'ı geçersiz kılar (boot:pid) | `test_t11_restart_invalidates_old_grant` | PASS (guard'lı) |
| Grant satırı tahrifi → kapalı | `test_tampered_grant_row_is_off` | PASS (guard'lı) |
| HMAC uyuşmazlığı → kapalı | `test_hmac_mismatch_is_off` | PASS (guard'lı) |
| Anahtar yoksa → kapalı (fail-closed) | `test_missing_key_is_off` | PASS (guard'lı) |
| Eski grant oynatması revoke'ı ezemez | `test_old_grant_replay_cannot_override_revoke` | PASS (guard'lı) |
| Audit yazılamazsa grant RED | `test_grant_fails_closed_when_audit_unwritable` | PASS (guard'lı) |
| Monitor: ölü süreç örnekli grant → CRIT | `TestAuthGrantMonitorCheck::test_dead_process_instance_crit` | PASS |
| Monitor: TTL geçmiş grant → CRIT | `TestAuthGrantMonitorCheck::test_expired_ttl_crit` | PASS |
| Monitor: canlı örnek + geçerli TTL → OK | `TestAuthGrantMonitorCheck::test_live_instance_valid_ttl_ok` | PASS |
| Grant yok → OK ("grant yok" — giriş zaten fail-closed) | `TestAuthGrantMonitorCheck::test_no_grant_ok` | PASS |
| CLI grant artık canlı-faz önkoşulu ister (madde 8) | `tests/test_live_phase_limits_20261211.py::TestGrantRequiresLivePhase` (43 test) | PASS |

Taze koşum kanıtları (2026-12-11):
- Guard'lı E14 bataryası (`tests/run_guarded.sh`, guard: `tests/guard/
  sitecustomize.py`): **90 passed, 61 subtests, 0 failed** (TestCLI canlı-faz
  önkoşul düzeltmesi sonrası; arka plan görevi betf1xc7j, exit 0).
- `tests/test_release_monitor_20261210.py`: **36 passed** (auth:grant
  monitor denetimleri + yeni madde-5 regresyonları dahil).
- `tests/test_multiprocess_two_slot_atomicity_20261202.py`: **1 passed,
  3 subtests** (tek-başına koşum).

### Mekanizma özeti (kod konumları)

- `canary_entry_auth.py`: AUTH_SCHEMA `entry_auth_state` (authorized,
  process_instance, expires_at_ms, issued_at_ms) — HMAC integrity_tag'li;
  grant tek yazma yolu; süreç örneği `boot_ms:pid` her kurulumda YENİ
  yazılır (canary_live.py §4.2 yorumu, satır ~792).
- `canary_live.py`: `_entry_blockers` + `_entry_submission_guard` grant
  durumunu HER giriş denemesinde yeniden okur — süreç içi önbellek yok;
  TTL/süreç-örneği uyuşmazlığı EntryNotAuthorized.
- `deploy/canary_monitor.py`: `auth:grant` denetimi grant yokluğunu OK
  (giriş zaten fail-closed), ölü örnek/TTL'yi CRIT sayar (15 dk kadans).

Sonuç: madde 4 kapsamında düzeltme gerekmedi; mevcut mekanizma ve test
kapsamı doğrulandı. **VERIFIED**.

---

## Madde 10 — Restart, rollback ve mükerrer ENTRY güvenliği

### (a) Restart güvenliği: **VERIFIED**

| Özellik | Kanıt | Sonuç |
|---|---|---|
| Başlangıçta grant ÜRETİLMEZ | `TestStoreFirstDeploy::test_startup_creates_no_grant` | PASS (guard'lı) |
| Resume yetkilendirme vermez | `TestOperatorScenarios::test_t13_resume_does_not_grant_authorization` | PASS (guard'lı) |
| Restart sonrası tüketilmiş karar oynatılamaz | `TestBrainDecisions::test_e13_consumed_decision_not_replayable_after_restart` | PASS (guard'lı) |
| ENTRY pause DB'de kalıcı — restart sıfırlayamaz | `canary_live.py:343` (live_state kalıcılık yorumu) + `set_entry_pause` yalnız entry_paused* anahtarlarını yazar (`canary_live.py:497-519`) | Kod incelemesi |
| Global latch (F-c) restart'ta kaybolmaz | `canary_live.py:842-860` (constructor/startup ASLA sıfırlamaz) + F-c test paketi (2159/0 koşumlarında) | Kod incelemesi |
| Mutabakat süreç örneğiyle bağlanır | `canary_live.py:784-792` (§4.2; restart sonrası yeniden doğrulanır) | Kod incelemesi |

Deploy penceresinde restart: `deploy_canary_release.py` adım 4 restart
sırasında monitor timer DURDURULUR (adım 1) → geçici uyuşmazlık re-pause
ÜRETMEZ; yeni süreç örnekli grant yoksa giriş fail-closed kalır (adım 5
NOT'u; grant yenileme ayrı operatör onayı --renew-grant). Bu, operatör
talimatının "restart sırasında yeni ENTRY kapalı kalsın" şartını mekanik
olarak sağlar: yeni süreç grant'sız başlar, grant ancak operatör onayıyla
yenilenir.

### (b) Mükerrer ENTRY güvenliği: **VERIFIED**

| Özellik | Kanıt | Sonuç |
|---|---|---|
| Yinelenen karar reddedilir | `test_t12_duplicate_decision_rejected` | PASS (guard'lı) |
| Tüketilmiş karar restart sonrası da oynatılamaz | `test_e13_consumed_decision_not_replayable_after_restart` | PASS (guard'lı) |
| İki slot atomik cap (tek DB yazma kilidi) | `tests/test_multiprocess_two_slot_atomicity_20261202.py` | PASS |
| Gelecek tarihli brain kaydı reddedilir | `test_e13_future_dated_brain_record_rejected` | PASS (guard'lı) |
| Bayat döngü aday üretmez | `test_e13_stale_cycle_no_candidates` | PASS (guard'lı) |

### (c) Rollback güvenliği: **VERIFIED (runbook — operatör onayı ile)**

Deploy aracı yalnız İLERİ fast-forward yapar; `preflight` hedef HEAD'in
ilercisinde değilse RED (test: `test_preflight_rejects_non_ff`). Rollback
bu yüzden deploy aracıyla KAZARA yapılamaz — bilinçli, ayrı adımlı bir
prosedürdür. Runbook (VPS, her adım operatör gözetiminde):

1. `systemctl stop futures-canary-monitor.timer` (geri alma penceresinde
   geçici manifest uyuşmazlığı re-pause ÜRETMEZ — deploy adım 1 ile aynı
   gerekçe).
2. `cd /opt/futures-canary && git status --porcelain` — ağaç temiz
   olmalı (kirliyse DUR).
3. `git reset --hard <önceki-doğrulanmış-release-40-hex>` (yalnız daha
   önce deploy edilmiş VE manifest geçmişinde kayıtlı commit; rastgele
   commit DEĞİL).
4. Release manifestini önceki sürüme geri yaz (tek sürüm kaynağı):
   `venv/bin/python deploy/release_manifest.py --write --commit
   <önceki-40-hex>` (atomik yazım; write_manifest_atomic). Manifest
   commit'i HEAD ile uyuşmalı.
5. `systemctl restart futures-canary.service` (kod değişti).
6. `venv/bin/python deploy/canary_monitor.py --check-only` — CRITICAL
   varsa DUR ve incele (bkz. madde 5: yalnız monitör-öz heartbeat/
   unresolved CRIT'leri kendini iyileştirir).
7. `systemctl start futures-canary-monitor.timer`.
8. Grant: rollback sonrası süreç örneği değişti → eski grant geçersiz
   (madde 4). Giriş isteniyorsa grant AYRI operatör onayıyla yenilenir
   (`--renew-grant` / canary_control entry-auth grant + canlı-faz
   önkoşulu, madde 8).

Güvenlik sınırları (değişmez): pozisyon kapatma/emir iptali YOK, canary.env
DOKUNULMAZ, ENTRY pause durumu korunur, grant'sız yeni süreç fail-closed.

Rollback sırasında veri kaybı riski: DB (/var/lib/futures-canary) rollback
işleminden ETKİLENMEZ (kod geri alınır, veri değil). VPS yedeği Aşama 6
başında alınır.

---

## Sonuç

| Madde | Durum |
|---|---|
| 4 — grant/process_instance/TTL | **VERIFIED** (düzeltme gerekmedi) |
| 10a — restart | **VERIFIED** |
| 10b — mükerrer ENTRY | **VERIFIED** |
| 10c — rollback | **VERIFIED** (runbook bu belgede; uygulama operatör onayıyla) |

Hiçbir güvenlik mekanizması kaldırılmadı veya atlanmadı.
