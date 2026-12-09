# CANARY — R3B P0 ONARIM RAPORU
# RİSK KORUMA DÖNGÜSÜ ARIZASINDA AÇIK POZİSYONLARIN GÜVENLİ ÇIKIŞI

Tarih: 2026-12-09
Dal: `fix/r3b-open-position-safe-exit-20261209` (R3 dalı HEAD'i **a017e59**
üzerinden — `git log --oneline -1` ile DOĞRULANDI; R3 dalı
`fix/r3-protection-fail-closed-20261208` DEĞİŞTİRİLMEDİ)
Worktree: `/home/reisfurkan/canary-pointintime-20261206`
Commit'ler (push'suz): **7595ee6** (fix + testler) + **7595ee6 üzerinde docs commit'i — bu raporu içeren**
(rapor + tasarım) — a017e59 üzerinden

**Duruş: STRATEGY_NO_GO ve tüm canlı-engeller DEĞİŞMEDİ. Canlı işlem
yetkisi YOK (§11).**

---

## 0) Yönetici özeti

R3 onarımı (e25fc3e) koruma döngüsü sağlıksızken YENİ girişi kalıcı
kilitlemişti; ancak bağımsız kabul denetiminin **S6b** bulgusu açıktı:
`rm.enforce` istisna verdiğinde / bozuk sonuç döndürdüğünde **açık
pozisyonun onaylı -5 zarar limiti ihlali değerlendirilemiyor**,
`SAFE_EXIT`/`POSITION_LOSS_LIMIT` üretilmiyor ve çıkış emri
gönderilemiyordu — veri (mark, defter) GÜVENİLİR olsa bile. R3B bu P0'yı
kapatır: risk_tick, enforce başarısız olduğunda mevcut onaylı politikanın
PARÇALARINI (open_positions + position_net_loss + MAX_POSITION_NET_LOSS +
initiate_risk_exit) bağımsız değerlendirmede yeniden kullanır. Yeni stop,
yeni zarar limiti, yeni risk formülü, yeni close-all politikası YOK;
ENTRY kilidi ve HALT politikası DEĞİŞMEDİ.

Başarı kriterleri (görev §11):
1. Koruma arızasında yeni pozisyon açılmaması — **KORUNDU** (R3 A/B/C
   regresyonları yeşil; fallback `_protection_mark_ok` ÇAĞIRMAZ).
2. Güvenilir veriyle onaylı limit aşımında doğru ve tekil SAFE_EXIT —
   **SAĞLANDI** (R3B-02/04/07/10/11/12/14/20; kabul D).
3. Güvenilmez veriyle yanlış emir üretilmemesi — **SAĞLANDI**
   (R3B-03/08/09a/09b; kabul E; PROTECTION_EXIT_UNVERIFIED kalıcı olay).

---

## 1) Bulgu kartı — S6b P0

| Alan | Değer |
|---|---|
| **ID** | S6b (R3B-P0) — [[canary-p0p1-acceptance-audit-20261208]] R3 OPEN/P0 madde 2 |
| **Öncelik** | P0 |
| **Durum** | **FIXED-TESTED** |
| **Dosya/fonksiyon** | `canary_live.py` — `risk_tick()` adım 4 (limit değerlendirme + eylem tüketimi); yeni `_fallback_loss_exit_eval()` (L4507-4589 bölgesi) |
| **Eski davranış** | `rm.enforce` istisnasında `actions` `[ENFORCE_ERROR]` ile DEĞİŞTİRİLİYORDU → tüketim döngüsü SAFE_EXIT eylemi hiç görmüyordu; bozuk sonuç (`result_bad`) aynı yola giriyordu. Açık pozisyon koruması değerlendiriciye (enforce) tek çağrıda bağlıydı. |
| **Kök neden** | Değerlendirici ile tetikleme TEK çağrıda birleşik: `POSITION_LOSS_LIMIT` olayının TEK üreticisi `rm.enforce` gövdesi (canary_risk.py L521-553); istisna/bozuk sonuçta değerlendirme satırına ulaşılamaz, `actions` listesi hata eylemiyle değişir. |
| **Yeni davranış** | risk_tick adım 4.1: `enforce_failed` (istisna VEYA bozuk sonuç) iken `_fallback_loss_exit_eval(now)` çağrılır; dönen SAFE_EXIT eylemleri MEVCUT tüketim döngüsüne eklenir → `initiate_risk_exit` (idempotent: gerçek miktar borsadan, reduceOnly MARKET, lot yuvarlama, benzersiz cid, exit_status idempotency). `rm.enforce` YENİDEN ÇAĞRILMAZ. |
| **Veri kaynakları** | Defter: `positions` tablosu (`rm.open_positions`, OPEN+SAFE_EXIT). Zarar: `rm.position_net_loss` (uPnL(mark) + giriş komisyonu + funding; mark yok / `MARK_STALE_S=30s` bayat / NaN-inf → çıkış YOK). Eşik: `MAX_POSITION_NET_LOSS(5.0) - _LOSS_EPS` (DEĞİŞMEDİ). Miktar: `positionRisk` (`_exchange_amt`). |
| **FakeExchange kaydı** | Her senaryo `post_calls` üzerinde gerçek gönderim denetler: `reduce_posts` (new_order && reduce_only) / `entry_posts` (reduce_only OLMAYAN new_order). Kanıtlar: `logs/repro_s6b_before_fix.log`, `logs/repro_s6b_after_fix.log`. |
| **Test kimlikleri** | `tests/test_r3b_open_position_safe_exit_20261209.py` — R3B-01..R3B-20 (21 test + 4 subtest) + kabul A-F + re-kick heal (2). M15 güncellemesi: `tests/test_r3_protection_fail_closed_20261209.py::test_m15_s6b_limit_breach_plus_protection_error` (DAHA GÜÇLÜ sözleşme). |
| **Komut + CWD** | `cd /home/reisfurkan/canary-pointintime-20261206 && env -u BINANCE_API_KEY -u BINANCE_API_SECRET /usr/bin/python3 -m pytest tests/test_r3b_open_position_safe_exit_20261209.py -q --tb=short -p no:cacheprovider` |
| **Sayılar** | 29 passed + 4 subtests passed, 0 failed, exit 0. Bağımsız denetim `audit_B_r3_scenarios.py` DEĞİŞTİRİLMEDEN yeniden koşuldu: S6b-1/S6b-2 PASS→FAIL flip (düzeltme kanıtı; diff'te YALNIZ bu iki satır değişti — `logs/audit_B_r3_scenarios_after_r3b.log`). |
| **Kalan risk** | (a) Toplam -10 HALT tetiği fallback'te YOK — bilinçli sınır (operatör bayraklı politika; ENTRY zaten R3 latch'iyle kilitli, pozisyon başına -5 fallback'i fiilen toplam marju sınırlar). (b) Alarm kanalı YOK — `PROTECTION_EXIT_UNVERIFIED` kalıcı `risk_events` olayı kullanılır (yeni SMTP KURULMADI; eksiklik raporlanır). (c) Eşzamanlı fallback+re-kick yarış penceresi: en fazla bir gereksiz gönderim DENEMESİ (borsa reduceOnly -2022 ile durdurur) — R3B-16 ile kanıtlandı (tekil UYGULANAN emir). |
| **Geri alma** | `git checkout a017e59 -- canary_live.py tests/test_r3_protection_fail_closed_20261209.py && rm tests/test_r3b_open_position_safe_exit_20261209.py` (dal silme: `git checkout fix/r3-protection-fail-closed-20261208 && git branch -D fix/r3b-open-position-safe-exit-20261209`) |

### 1.1) Onarım mimarisi (özet — ayrıntı: R3B_DESIGN_20261209.md)

```
risk_tick adım 4:
  try: actions = rm.enforce(now)          # MEVCUT — değişmedi
       ... sonuç sözleşmesi (R3) ...
  except Exception: actions=[ENFORCE_ERROR]; enforce_failed=True
  result_bad → actions=[ENFORCE_ERROR];   enforce_failed=True
  # 4.1) R3B — YALNIZ enforce_failed iken:
  if enforce_failed:
      try: actions.extend(self._fallback_loss_exit_eval(now))
      except Exception: PROTECTION_EXIT_UNVERIFIED (kalıcı olay)
```

`_fallback_loss_exit_eval` her OPEN pozisyon için:
- `position_net_loss` None (mark yok/stale) → çıkış YOK → unverified listesi;
- NaN/inf zarar → veri güvenilmez → çıkış YOK → unverified;
- `loss >= MAX_POSITION_NET_LOSS - _LOSS_EPS` → **atomik işaretleme**
  (`UPDATE positions SET status='SAFE_EXIT' WHERE pos_id=? AND
  status='OPEN'` rowcount guard'ı — eşzamanlı çağrıcılardan yalnız biri
  eylem üretir) + `POSITION_LOSS_LIMIT` olayı ("bağımsız değerlendirme"
  etiketi) + `{"action":"SAFE_EXIT","source":"fallback"}`.

Ayrıca SAFE_EXIT işaretli ama çıkış akışı hiç başlamamış pozisyonlar
(`live_positions` satırı yok veya `exit_status == X_NONE`) →
`fallback_rekick` eylemi (pos_id başına EN FAZ bir kez,
`_fallback_rekick_seen`) — kural-9 enforce çağrılarının dönüş
değerlerinin atıldığı önceden var olan çökme penceresini kapatır.
unverified liste DOLU ise `PROTECTION_EXIT_UNVERIFIED` kalıcı olayı
yazılır; değerlendirmenin kendisi patlarsa çağıran try bloğu aynı olayı
yazar. Uydurma fiyat/miktar/EXIT ÜRETİLMEZ.

**Değişmeyenler:** ENTRY kilidi (R3 latch açılmaz; fallback
`_protection_mark_ok` ÇAĞIRMAZ), HALT politikası (toplam -10 yalnız
sağlıklı enforce'tan), zarar eşikleri, PnL/komisyon/funding semantiği,
SAFE_EXIT emir politikası, watchdog, alarm altyapısı.

## 2) §4 — 8 sorunun yanıtları

Ayrıntılı (satır referanslı): R3B_DESIGN_20261209.md §2. Özet:
1. İstisnada çalışanlar: mark güncellemesi, `_note_protection_loop_failure`
   (olay+sayaç+R3 latch), `_progress_exit`, `_verify_protections`.
   Çalışmayanlar: POSITION_LOSS_LIMIT üretimi, SAFE_EXIT işaretleme,
   toplam -10 HALT tetiği, eylem tüketim döngüsü.
2. Olay yok çünkü tek üretici enforce gövdesi.
3. SAFE_EXIT çağrılmıyor çünkü `actions` istisnada `[ENFORCE_ERROR]` ile
   değişiyor.
4. Veri mevcutken de engelleniyordu: EVET (S6b-1 repro: mark güncel,
   defter okunabilir, değerlendirme yok).
5. Yalnız istisna mı: HAYIR — bozuk sonuç, DB okuma hatası aynı yol.
6. Eşik/hesap: `position_net_loss` ≥ 5.0 − 1e-9; işaret
   `positions.status='SAFE_EXIT'`.
7. R3 kilidi EXIT'i engelliyor mu: HAYİR — guard yalnız ENTRY sınıfını
   engeller (R3 kabul C; R3B-19/kabul C teyit).
8. Veri kaynağı: `positions` defteri + `marks` (30 sn bayatlık) +
   `positionRisk` (gerçek miktar).

## 3) Politika uygunluğu (görev §9.6 kontrolü)

Tasarım MEVCUT onaylı politikanın parçalarını yeniden kullanır (eşit,
hesap, işaretleme, emir gönderim zinciri, idempotency). Yeni politika
İCAT EDİLMEDİ → durmadan uygulama kararı. Bilinçli sınırlar (yukarıdaki
"Kalan risk") tasarım belgesinde gerekçelendirildi ve raporlandı.

## 4) Kabul ölçütleri A-F (§7) — hepsi YEŞİL

| Ölçüt | Test | Sonuç | Kanıt |
|---|---|---|---|
| A: koruma hatasında ENTRY = 0 (FakeExchange ham POST) | test_acceptance_A | PASS | entry_posts = 1 (yalnız hatadan önceki normal giriş); yanlış etiketli gönderim EntryNotAuthorized |
| B: HALT bayrağı kapalı + kilit aktifken ENTRY = 0 | test_acceptance_B | PASS | entry_posts = 1 |
| C: kilitliyken REDUCE serbest | test_acceptance_C + R3B-19 | PASS | reduce post gönderildi; EntryNotAuthorized yalnız ENTRY sınıfında |
| D: onaylı aşım + güvenilir veri → doğru TEKİL SAFE_EXIT | test_acceptance_D + R3B-04/10/11 | PASS | symbol/yön/taraf/reduceOnly/miktar (0.99)/cid C281X1n — alan düzeyinde |
| E: güvenilmez veri → sahte EXIT yok + kayıt + ENTRY engeli | test_acceptance_E + R3B-08/09a/09b | PASS | 0 reduce post; PROTECTION_EXIT_UNVERIFIED ≥1; latch "1" |
| F: retry/restart/eşzamanlılık → duplicate EXIT yok | test_acceptance_F + R3B-13/15/16/17/18 | PASS | toplam exit gönderimi = 1 (bilinmeyen sonuç + restart + ekstra tick) |

## 5) R3B-01..R3B-20 matrisi (§6)

Hepsi FakeExchange `post_calls` gerçek gönderim denetimiyle; 21 test
(R3B-09 iki varyant a/b) + 4 subtest. Komut: yukarıdaki (CWD repo kökü).
**29 passed, 0 failed, gerçek exit code 0.**

| Senaryo | Test | Özet |
|---|---|---|
| 01 normal, ihlal yok | r3b_01 | SAFE_EXIT yok, çıkış yok, pozisyon OPEN |
| 02 sağlıklı ihlal (enforce yolu) | r3b_02 | 1 POSITION_LOSS_LIMIT + 1 çıkış + CLOSED (mevcut davranış korunur) |
| 03 istisna + limit altı | r3b_03 | EXIT yok (aşım yoksa üretilmez), ENTRY yok, uyarı YOK |
| 04 ÇEKİRDEK: istisna + aşım + güvenilir veri | r3b_04 | işaret+olay+tekil doğru çıkış; ENTRY=0; fallback eylemi tek |
| 05 HALT bayrağı kapalı | r3b_05 | HALT yok, çıkış çalışır (bayrağa bağlı değil) |
| 06 HALT bayrağı açık | r3b_06 | mevcut HALT sayacı korunur; risk-azaltan çıkış HALT'ta da çalışır |
| 07 bozuk sonuç varyantları (None/junk/42/pos_id'siz) | r3b_07 | 4 subtest: bağımsız değerlendirme ÇALIŞIR |
| 08 değerlendirme okuma hatası | r3b_08 | uydurma EXIT yok + kalıcı olay |
| 09a stale mark (120 sn) | r3b_09a | uydurma EXIT yok + kalıcı olay |
| 09b NaN zarar | r3b_09b | sonlu-olmayan → güvenilmez; çıkış yok + olay |
| 10 LONG yön/miktar | r3b_10 | SELL 0.99 |
| 11 SHORT yön/miktar | r3b_11 | BUY 0.99 (yön-duyarlı ihlal fiyatı) |
| 12 kısmi pozisyon (borsa 0.5) | r3b_12 | yalnız GERÇEK kalan 0.5; ters çevrilmez |
| 13 cevapsız EXIT (uygulanmış+UnknownResult) | r3b_13 | mükerrer yok; cid ile çözülür (EXIT_UNKNOWN olayı) |
| 14 partial fill | r3b_14 | 0.4 dolar → kalan 0.59 için YENİ doğrulanmış intent; executedQty kanıtı |
| 15 restart (aynı DB+borsa) | r3b_15 | restart sonrası İKİNCİ exit yok |
| 16 eşzamanlı tick'ler (3 thread × 4) | r3b_16 | tekil UYGULANAN emir; yarışta istisna yok; tek olay |
| 17 EXIT zaten açık (X_UNKNOWN) | r3b_17 | gereksiz ikinci karar/emir yok (re-kick atlar) |
| 18 kapanmış pozisyon + eski olay yeniden oynanımı | r3b_18 | yeni emir yok |
| 19 kilit aktif + EXIT gerekiyor | r3b_19 | EXIT engellenmez; ENTRY engelli kalır |
| 20 aşan miktar | r3b_20 | borsa -2022 reddi; sistem yolu asla aşım üretmez (0.99) |

Not (test tasarımı, davranış değil): FakeExchange'te MARKET emirler anında
dolar ve X_UNKNOWN/X_PARTIAL çözümü AYNI tick'in adım 6'sında
(`_progress_exit`) ilerler — ara durumlar tick sınırında gözlenemez;
iddialar gönderim kayıtları + borsa defteri + olaylar + terminal durum
üzerindendir. İlk koşumda 13 testin başarısızı TAMAMI test tasarım
hatasıydı (ara-durum iddiaları, LONG-varsayan ihlal fiyatı, post_calls'un
reddedilen denemeleri de kaydetmesi); üretim kodü DEĞİŞTİRİLMEDİ
iddialar düzeltildi/güçlendirildi.

## 6) Regresyonlar (§8)

CWD: repo kökü; guardlı koşular `bash /tmp/canary-repair-20261208/run_guarded.sh <dosyalar> -q` (Aşama 5.5 deseni; `run_guarded.sh` E14 koşucusudur, G4 DEĞİLDİR — R3 raporu madde 2/3). Testler eşzamanlı koşturulMADI (sıralı).

| Koşum | Sonuç | R3 baseline |
|---|---|---|
| R3 + R3B + P0/P1 (R1/R2/R4) guardlı | **81 passed** + 11 subtests, exit 0 | 52+7 (R3B eklendi) |
| Çekirdek batarya (blok28_1×8, ena, actual_orderid, blok30/31/32×2) guardlı | **254 passed**, exit 0 | 254 ✓ |
| multiprocess/operational/master/stage3/comm/fill/dyn/stop/cursor/c4/sl_intent guardlı | **150 passed** + 8 subtests, exit 0 | 150+8 ✓ |
| watchdog (R5, UNARMED) + fallback + ci_gate + stage1 + algo_filled guardlı | **103 passed**, exit 0 | 103 ✓ |
| tests/test_entry_auth_5_5_20261204.py (E14, guardlı, -v) | **90 passed** + 61 subtests, 277.28s, exit 0 | 90+61 ✓ |
| **G4 TAM SUİT** (ci_gate yöntemi, repo kökü) | **2241 collected** (bağımsız `--collect-only` ile teyit) / **2142 passed, 0 failed, 0 errors, 98 skipped, 1 xfailed** + 19 subtests, **gerçek exit 0**, 1970.13s (`logs/g4_full_suite_official.log`, `logs/g4_exit_official.txt`) | 2212/2113/98/1 → +29/+29 |
| Lint G1 (ci_gate kapsamı, --max-line-length=100) | **629 = 629 baseline**; dosya+ihlal-kodu düzeyinde ÖZDEŞ (satır numaraları canary_live.py'deki ekleme kadar kaydı); yeni test dosyası LINT TEMİZ | 629 ✓ |
| Secret taraması (değişen dosyalar) | 0 aday (değerler okunmadı) | — |

**G4 sayım farkı açıklaması:** R3 baseline (a017e59): 2212 collected /
2113 passed / 98 skipped / 1 xfailed / 15 subtests → şimdi 2241 / 2142 /
98 / 1 / 19. Fark TAMAMI yeni R3B test dosyasıdır: +29 test metodu
(R3B-01..20 → 21 test, kabul A-F → 6, re-kick heal → 2), +4 subtest
(R3B-07'nin 4 bozuk-sonuç varyantı). Skip/xfail DEĞİŞMEDİ.

**G4 iki koşum notu (dürüst kayıt):** İlk tam koşum (`logs/g4_full_suite.log`,
2286.82s, exit 0, 2142/98/1/19) test dosyasının 3 KOZMETİK lint
düzeltmesinden (kullanılmayan import/değişken ataması kaldırma + yorum
taşınması — davranış etkisi YOK) ÖNCE toplanmıştı; nihai ağaç için resmi
koşum (`logs/g4_full_suite_official.log`, 1970.13s, exit 0) BİREBİR aynı
sonucu verdi. Kozmetik düzeltmeler sonrası guardlı R3B bataryası da
yeniden koşuldu (81+11 yeşil).

## 7) Bağımsız denetim kanıtı (dokunulmadan yeniden koşum)

`audit_B_r3_scenarios.py` (2026-12-08 bağımsız kabul denetimi; DEĞİŞTİRİLMEDİ):
`logs/audit_B_r3_scenarios_after_r3b.log` — R3 sonrası koşuma göre
diff'te YALNIZCA S6b-1 ve S6b-2 PASS→FAIL değişti (= eski kusurlu davranışı
iddia eden denetimler; artık kusur YOK). S3a/S4d/S6a/S6c/S6b-3 R3
düzeltmesinden beri FAIL (beklenen; R3 raporuyla birebir).

## 8) Güvenlik sınırları (§3) — ihlal YOK

`main@153afb6` DEĞİŞMEDİ; R1-R4/R3 düzeltmeleri geri ALINMADI; VPS/SSH
YOK; üretim/DB/canlı konfigürasyon DEĞİŞMEDİ; push/merge/deploy/restart/
gerçek emir YOK; Binance gerçek API YOK; anahtar/.env/shell geçmişi
OKUNMADI; ENTRY_PAUSE/yön kilitleri/HALT ayarları/kaldıraç/zarar
limitleri/pozisyon büyüklüğü DEĞİŞMEDİ; koruma kilidinin ENTRY engelleme
davranışı ZAYIFLATILMADI (sadece güçlendirildi); yeni close-all/stop/
tasfiye politikası İCAT EDİLMEDİ; testler FakeExchange + izole tempfile
DB. Kanıt: `git diff --stat` (yalnız canary_live.py + 2 test dosyası);
`git log --oneline -1` (a017e59 taban).

## 9) Sonuç tablosu A-I

| | Madde | Durum |
|---|---|---|
| A | S6b P0: arızalı koruma döngüsünde açık pozisyon güvenli çıkışı | **FIXED-TESTED** (29+4 test, bağımsız denetim flip'i) |
| B | ENTRY güvenliği korunumu (R3 A/B/C + retry/restart yolları) | **VERIFIED** (regresyonlar yeşil; fallback kilidi açmaz) |
| C | Veri güvenilirliği fail-closed (stale/NaN/hata → uydurma EXIT yok) | **FIXED-TESTED** (R3B-08/09a/09b, kabul E) |
| D | Emir güvenliği (yön/taraf/reduceOnly/miktar/precision/idempotency) | **VERIFIED** (mevcut `_submit_exit` yeniden kullanımı; R3B-10/11/12/14/20) |
| E | Tekrarlı işlem/restart/yarış — mükerrer kapama emri yok | **FIXED-TESTED** (R3B-13/15/16/17/18, kabul F) |
| F | Regresyon bataryaları + E14 + lint | **PASS** (254/150/103/90; 629=629) |
| G | G4 tam suit (ci_gate yöntemi) | **PASS** — 2241 collected, 2142/0/0, 98 skip, 1 xfail, gerçek exit 0 (iki bağımsız tam koşum, birebir aynı) |
| H | Kanıt bütünlüğü (dizin + SHA256MANIFEST + temiz ağaç) | **VERIFIED** (aşağıda) |
| I | Canlı işlem yetkisi | **YOK** — LIVE_TRADING_NOT_AUTHORIZED (§10) |

## 10) Canlı işlem sınırı (§11)

**"CANLI İŞLEME HAZIR" kararı VERİLMEDİ.** Açık kapılar (değişmedi):
git geçmişindeki `ed30133` credential olayı + anahtar iptali;
STRATEGY_NO_GO + edge kanıtı; testnet; watchdog ARMED olmaması + alarm
kanalı; canlı ENTRY yetkilendirmesi; operatör deploy/merge onayı.
**Push, merge, VPS, deploy, restart ve gerçek emir YAPILMADI.**

## 11) Teslimat

- Dal: `fix/r3b-open-position-safe-exit-20261209`; commit'ler:
  **7595ee6** (fix + testler) + docs commit'i (bu rapor + tasarım)
  — push'suz. Değiştirilen dosyalar: `canary_live.py` (+107),
  `tests/test_r3_protection_fail_closed_20261209.py` (M15 sözleşme
  güncellemesi — silme/gevşetme YOK, DAHA GÜÇLÜ iddialar),
  `tests/test_r3b_open_position_safe_exit_20261209.py` (YENİ).
- Kanıt dizini: `~/canary-realdata-20261205/pipeline_full/r3b_open_position_safe_exit_20261209/`
  (rapor, tasarım, repro scripti + öncesi/sonrası logları, tüm test
  logları, g4 exit, lint, SHA256MANIFEST.txt).
- SHA256MANIFEST: dizindeki TÜM dosyaların SHA-256'i + doğrulama çıktısı.
- Temiz ağaç kanıtı: commit sonrası `git status --porcelain` BOŞ.
- Geri alma: bulgu kartındaki komutlar.
