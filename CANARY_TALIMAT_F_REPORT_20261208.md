# CANARY — TALİMAT F NİHAİ RAPORU
## GERÇEK ADAY EPİZODU, VARYANS PİLOTU VE RELEASE ENGELLERİ

- **Tarih:** 2026-12-08 (UTC)
- **Dal:** `release/canary-live-readiness-20261207` (worktree
  `canary-pointintime-20261206`); Talimat F commit'leri:
  8b094e4 (§1), e143368 (§2), 688b485 (§3), a9d5915 (§4), 3d2525b (§5),
  75199f2 (§6-§7), 370e04d (§8), + bu rapor (§9)
- **Değişmezler (§0) KORUNDU:** main@153afb6 ve VPS DOKUNULMADI; push /
  merge / deploy / restart YAPILMADI; ENTRY_PAUSE ON, authorization OFF,
  grant yok, HALT ve risk ayarları korundu; mainnet anahtar/.env/gerçek
  secret OKUNMADI (gitleaks ortam denetimi: BINANCE_KEY set iken kapı
  exit 9 ile reddetti — değer okunMADAN `env -u` ile yalnız alt süreç
  ortamından çıkarıldı); 113 sembollük primary + 519/540 ikincil
  holdout MÜHÜRLÜ; A4 keşif performans koşusu BAŞLATILMADI; sonuç
  görüldükten sonra eşik/protokol değiştirilMEDI; her çalışma
  trial_registry'ye kaydedildi (TC012-TC018); ham çıktı + gerçek exit
  code + SHA256 saklandı.

---

## 1. LIVE_CANDIDATE_PIPELINE — **VERIFIED**

- H1 flip sinyali canlı strateji olarak KABUL EDİLMEDİ: canlı strateji
  = **devam-bazlı aday üretimi** (momentum işareti sürdüğü her 4h
  karar barında yeniden değerlendirme); H1 flip yalnız olası episode
  başlangıç anlarından biri (31.857 flip'in flip barında yalnız 1'i
  aday; 43.628 aday kaydının tamamı devam-bazlı — Talimat E §2.1
  ölçümü).
- Sekiz aşama kaynak satır eşlemesiyle ayrıldı: (1) ham aday
  değerlendirmesi → (2) momentum/kalite → (3) likidite kapısı →
  (4) volatilite/exhaustion → (5) CostGate → (6) stop/risk uygunluğu →
  (7) pozisyon/slot uygunluğu → (8) nihai aday + emir uygunluğu
  (`canary_brain.py:567-615`, `canary_live.py:1729-1765, 2095-2310,
  2441-2478, 2506+`); her aşamanın ret kodları tablolandı (bilgi
  gizleme yok).
- `canary_live.py` DEĞİŞTİRİLMEDİ — semantik kaynak koddan okunup
  araştırma adapter'ında (`live_chain_gap_20261207.py` replay) temsil
  edildi.
- Rapor: `research_intelligence/live_candidate_stage_separation_
  20261208.md` (commit 8b094e4).

## 2. EPISODE_DEFINITION — **VERIFIED**

- Kurallar R1-R9 koşumdan ÖNCE ön-kayıtla donduruldu:
  `episode_rules_preregistration_20261208.md` (sha256 4d0f44f9…70dea)
  — episode başlangıcı/kapanışı, aynı sembol/yön devamlılığı, yön
  değişimi, kapı kapanıp yeniden açılması, dedup, cooldown/exit sonrası
  yeni episode, eksik bar/veri kesintisi.
- Çıkarım modülü `candidate_episodes_20261208.py` (sha256
  6c1e394e…7d9d) + 30/30 PASS test; fiyat/getiri sütunlarını OKUMAZ
  (yalnız karar/zaman/deneme sütunları — test kaynak taramasıyla
  güvence); kendi-kendini kontroller fail-closed (aday↔deneme
  birebirliği 43.628↔43.628; bar hizası; run maksimallik).
- Kapasite/slot redleri adaydan AYRI durum olarak kaydedildi (silinme
  YOK); kapasite aday üretiminden ayrıldı.

## 3. DEV_ONLY_EPISODE_COUNTS — **VERIFIED**

Tek koşum (TC012 → TC012A sansürlü-kodlama düzeltmesi; EXIT=0; hash
zinciri raporda): **43.628 aday → 21.031 episode** (4.121,4/yıl;
240 sembol; medyan 1 bar; %95,9 ≤ 10 bar). Kapanış: GATE_CLOSE %99,9.
Dolgu: **268 FILLED + 2 FILLED_CENSORED**; **20.761
CAPACITY_BLOCKED** (%98,7 — aday üretimi ile işlem üretimi
(τ=0,1442/gün) arasındaki ~78× fark kapasite kapısından). Kapı
elemeleri: kalite 2.142.833; vol tavanı 155.414; exhaustion 101.842;
warmup 6.056; nötr 882. Performans metriği ÜRETİLMEDİ (count-only;
talimat §2). Holdout'a UYGULANMADI.

## 4. VARIANCE_ONLY_PILOT — **VERIFIED / PROPOSED**

- Ön-kayıt donduruldu (`variance_pilot_preregistration_20261208.md`,
  sha256 56fd5258…707f); TC013 deneme-1 EXIT=1 (kodlama uyuşmazlığı —
  dürüst kayıt) → TC014 düzeltilmiş koşum COMPLETED_VERIFIED
  (artifact sha256 94833142…67ba, EXIT=0, 45,2 s).
- σ_eski (12 işlem) 16,737 %/işlem OTOMATİK KORUNDU; σ_yeni AYRI:
  notional-tabanlı s=68,05 %/işlem (ağır kuyruk; s² bootstrap CI
  geniş) ve MAD=4,27 (merkez-kütle, ortalamaya çıkarım ölçeği DEĞİL).
  ACF1=0,307 (bağımsızlık çürütüldü); Newey-West etkin örneklem
  K5/K10/K20 = 155,3/145,0/151,8 (ρ=0,541); Bartlett/blok duyarlılığı
  raporlandı.
- Yasak çıktılar ÜRETİLMEDİ (ortalama getiri, PnL, PF, win rate,
  Sharpe, sıralama); yalnız DEV verisi; holdout/ileri getiri AÇILMADI.

## 5. MME_AND_POWER_SENSITIVITY — **VERIFIED / PROPOSED / UNRESOLVED**

- Donmuş güç formülü A2.1/testb_power JSON ile BİREBİR doğrulandı
  (sd(102,34)=1,8902; güç 0,0187/0,0237/0,6568).
- ETH risk-eşleştirilmiş benchmark senaryosu AYRI raporlandı:
  84,76 %/yıl → 0,2621 %/yıl equity → **1,1603 %/işlem** (λ=0,3604);
  seçim kuralı değişmez (max(nakit, BTC B&H)); rejim bağımlılığı
  korunur.
- C2 (0,4887) ve 0,5×C2 (0,2444) AYRI bileşenler; C2-50pct senaryosu
  0,1512; C1 0,3023; C3 0,791. İki donmuş MME bileşimi (mme_mu_alt
  1,5821 / mme_daily_units 1,4360) İKİSİ DE BENİMSENMEDİ.
- Operatör alıntıları (1,89335; ~2,6; 3,88) repo içi birebir kaynak
  YOK (INSUFFICIENT provenance) — **eşik olarak KULLANILMADI**; hiçbir
  ızgara hücresine δ/σ olarak girmedi (test güvencesi).
- **δ = μ_alt − MME ayrımı korundu; MME ve δ UNRESOLVED** (K3 operatör
  risk beyanı alanları boş; kesin σ/δ/güç iddiası ÜRETİLMEDİ — 45
  koşullu güç hücresi, σ_yeni(s) altında tümü <0,03; koşullu gerekli-n
  tablosu C2 δ'de 6.033-99.722 vs n=268).
- Rapor: `research_intelligence/mme_power_sensitivity_report_
  20261208.md` (TC015; artifact 10fae830…3df1).

## 6. CI_G1_G4_GATE — **VERIFIED** (ratchet + tek tam paket koşumu,
gerçek exit code'larla) / **kapı kararı RED** (yalnız G1 — bilinen
baseline borcu; test paketi 0 FAILED)

- **G1 lint ratchet (VERIFIED):** dal 704 → **629 ihlal** = baseline
  main@153afb6 (629; +1 E902 dizin satırı adil sayımda düşer); YENİ
  (dosya,code) anahtarı SIFIR; üretim dosyaları + `canary_live.py`
  borcu DOKUNULMADI. Anlam-koruma: 13 araştırma betiği orijinal
  argümanlarla yeniden koşuldu — 12 çıktı donmuş artifact ile BİREBİR;
  talimat_c v1 farkı lint DEĞİL (commit 2eb3e43→28737fc meşru betik
  değişikliği; lint öncesi HEAD = lint sonrası = v2 artifact). Lint
  düzenlenen 14 test dosyası 184 passed.
- **TC001 strict xfail (VERIFIED):** yalnız
  `test_placebo_fwer_single_shot`'a `@pytest.mark.xfail(strict=True)`
  + immutable TC001 atfı; iddia/seed/eşik DEĞİŞMEDİ; XPASS yine
  başarısız. Kanıt: 1 xfailed, EXIT=0.
- **Tam paket (TC018) — tek koşum, bütün hedefli değişikliklerden
  SONRA:** ilk deneme kirli-ortam denetiminde **exit 9** ile
  reddedildi (BINANCE_KEY set — fail-closed tasarımin kendisi
  doğrulandı; anahtar OKUNMADI); `env -u` ile temiz ortamda tek koşum:

  - **CI_GATE EXIT 1 → KARAR RED** (aşama exit kodları: G0 0 / G1 1 /
    G2 0 / G3 0 / G4 0 / G5 0 / G6 0 / G7 1 — G7 RED'i exit koduyla
    taşır, tasarım gereği).
  - **RED yalnız G1'den:** 629 ihlal = baseline main@153afb6 korumalı
    borcu (yeni ihlal SIFIR; `canary_live.py`'nin 30 ihlali talimat
    gereği değiştirilmez) — bilinen-known-red, bu rapor §6.1'de
    ratchet ile kapatıldı.
  - **G4 TAM PAKET: 2026 passed, 98 skipped, 1 xfailed (TC001
    strict), 8 subtests, 0 FAILED — 32 dk 06 s.** G3 hedefli: 102
    passed + 90 skipped. G5: 4 passed. G6: `__new__` ihlali 0, secret
    ihlali 0. G0/G2 temiz.
  - Kanıt: `~/canary-realdata-20261205/pipeline_full/
    ci_gate_talimat_f_20261208/` (ci_gate_run.log sha256
    bc717c56…7523; gate_report.json sha256 1219eed7…2071;
    SHA256MANIFEST). Registry: TC018 (deneme-0 kirli-ortam exit 9 +
    deneme-1 tek gerçek koşum; COMPLETED_VERIFIED).

- Rapor: `research_intelligence/g1_lint_closure_report_20261208.md`;
  kanıt dizini `~/canary-realdata-20261205/pipeline_full/
  g1_flake8_20261208/semantics_verification/` (SHA256MANIFEST
  8adeeb57…055f).

## 7. ELEVEN_TEST_DIFF_AUDIT — **VERIFIED**

Talimat E'de kapatılan 11 kırmızı testin ÜÇ commit'i main@153afb6'ya
karşı denetlendi — **her biri YALNIZ tek bir test dosyasına dokunuyor;
üretim değişikliği YOK**:

- b2c5c9c (#1-#4): fixture `_tick()` saat uyumu (BA_CLOCK_FUTURE
  fail-closed üretim davranışı DOĞRUYDU, test uyumsuzdu); redd
  iddiaları aynen korundu.
- 428376b (#5-#8): CostGate testleri Görev 9 TEK-düşürme sözleşmesine
  hizalandı; RED yolu KORUNDU ve KESİNLEŞTİRİLDİ (net=−0,633 kesin
  iddiası); **CostGate azaltma YOK**.
- 9b7c460 (#9-#11): çok-süreçli slot yarışı yetki fixture'ı — gerçek
  kurulum + gerçek grant yolu + TAM doğrulama zinciri işletilir;
  ölçülen TAM 1 FILLED + 2 cap-ret; atomiklik garantisi KORUNDU.

Test silme / assertion gevşetme / mock ile iç güvenlik atlama YOK.
Üç dosyanın dalda koşumu: 35 passed + 3 subtests, EXIT=0.

## 8. C3_WATCHDOG_CLOSURE — **PROPOSED**

Dört eksik TASARIM düzeyinde kapatıldı
(`research_intelligence/c3_watchdog_closure_20261208.md`; kod YOK,
varsayılan YOK, canlıya bağlantı YOK):

1. **Alarm↔durdurma tutarsızlığı:** durum↔eylem birebirlik matrisi —
   her durum watchdog'un GERÇEKTEN elindeki kanala bağlı; alarm-only
   durumlar "engelleme DEĞİLDİR" etiketli; kill'in yeni girişi
   gerçekten engellediği 4 adımlı teknik ispat (tek yazıcı + flock;
   borsa-tarafı STOP_MARKET kalıcılığı; uçuş-emir yarışı için
   öldürme-sonrası mutabakat; restart yeniden doğrulama zorunluğu).
2. **Heartbeat/süreç ölümü:** PROCESS_DEAD / HEARTBEAT_STALE /
   DEAD_WITH_DRIFT durumları; `worker_lease_ts` yalnız açılışta
   yazıldığı KANITLANDI (canary_live.py L769-770) — tazelik sinyali
   olamaz; lease yenilemesi ayrı operatör onaylı değişiklik gerektirir
   (bu görevde yapılmadı).
3. **Soft/hard kriterler:** açık tablo; **UNARMED varsayılanı** —
   risk limitleri (−10/−30/100/2) operatörce onaylanMADIĞI için aktif
   varsayılan OLUŞTURULMADI (talimat şartı).
4. **SIZE_MISMATCH toleransı:** stepSize ızgarasına kuantalama +
   |Δq| > step/2; fail-closed (filtre bilinmiyorsa tam eşitlik + bayrak);
   yön işareti toleranssız.

## 9. C5_TESTNET_PLAN_CLOSURE — **PROPOSED / WAITING**

Testnet planına Aşama 2A eklendi (7 uç senaryo: partial fill + kalanın
iptali; iptal onayı doğrulaması; ağ kopması; POST timeout/bilinmeyen
emir sonucu REST mutabakatı; clientOrderId idempotency; stop + partial
close; bağımsız borsa/defter mutabakatı). Testnet anahtarının mainnet
anahtarından TAM bağımsızlığı pekiştirildi. **Durum:
`WAITING_FOR_OPERATOR_TESTNET_CREDENTIAL`** — credential aranMADI /
açıLMADI; testnet işlemi KOŞULMADI; Aşama 0 tamamlanana dek tüm
aşamalar BLOCKED.

## 10. SECRET_SCAN — **FAIL**

gitleaks 8.21.2, git modu, `--redact`; **386 commit; GERÇEK EXIT CODE
1; 14 bulgu / 2 commit**. Değerler HİÇBİR çıktıda gösterilmedi.

- **KRİTİK:** ed30133 (2026-11-10) ev dotfile'larını track etti —
  `.config/hummingbot/binance_keys.env` (iki alan; 65 karakter; yer
  tutucu DEĞİL → gerçek-profil Binance anahtar materyali) +
  `.bash_history` kimlik satırları (11) + pip önbelleği. 7ba230f
  untrack + .gitignore düzeltti **AMA blob'lar geçmişte yaşıyor**;
  ed30133 hem HEAD'in hem **main@153afb6'nın atası** — bu geçmişi
  taşıyan HER push blob'ları aktarır.
- **Operatör kararları (öneri sırası, uygulanMADI):** (1) hummingbot
  Binance anahtarının İPTALİ — push'tan ÖNCE şart; (2) push ayrımı
  (§8: özel depo yedeği ayrı operatör kararı; KRİTİK bulgu
  çözülmeden push ÖNERİLMEZ); (3) opsiyonel history rewrite.
- Rapor: `research_intelligence/secret_scan_report_20261208.md`;
  kanıt: `~/canary-realdata-20261205/pipeline_full/
  secret_scan_20261208/` (redakte JSON sha256 12fc8c92…9f81).

## 11. BRANCH_INTEGRITY — **VERIFIED**

- Talimat F boyunca (30b8e0a..HEAD) **üretim dosyaları değişmedi**
  (`canary_live.py`, `canary_brain.py`, `canary_brain_runner.py`,
  `canary_risk.py`, `canary_exchange.py`, `canary_entry_auth.py`,
  `canary_stop_risk.py`, `brain_replay.py`, `brain_shadow.py` — diff
  BOŞ).
- main@153afb6 (153afb65caa…) DOKUNULMADI; VPS'ye erişilMEDI;
  push/merge/deploy/restart YAPILMADI.
- Holdout'lar mühürlü kaldı; A4 keşif koşusu başlatıLMADI.
- Registry zinciri: TC001-TC018 (her koşum öncesi REGISTERED; talimat
  F koşumları TC012, TC012A, TC013, TC014, TC015, TC016, TC017, TC018).
- Kanıt dizinleri: `~/canary-realdata-20261205/pipeline_full/` altında
  episode_counts / variance_pilot_20261208 / mme_power_sensitivity_
  20261208 / g1_flake8_20261208 / secret_scan_20261208 (hepsi
  SHA256MANIFEST'li).

## 12. UNRESOLVED_OPERATOR_DECISIONS

| # | Karar | Durum |
|---|---|---|
| 1 | **MME benimseme** — K3 operatör risk beyanı (min yıllık net / maks düşüş / öğrenme bütçesi) | BOŞ → MME UNRESOLVED; hiçbir sayı ÜRETİLMEDİ |
| 2 | **δ = μ_alt − MME** — μ_alt tanımı (benchmark/marj kararı) | UNRESOLVED; C1/C2/ETH hücreleri δ DEĞİL |
| 3 | **σ birim uzlaşması** (σ_eski 12-işlem vs σ_yeni notional-%; s↔MAD 16×) | UNRESOLVED — pilot doğrulayamaz, operatör kararı |
| 4 | **Testnet credential** | `WAITING_FOR_OPERATOR_TESTNET_CREDENTIAL` — Aşama 0 operatör ELLE |
| 5 | **SMTP alarm kimliği** | bekliyor (öncül koşul) |
| 6 | **Secret remediation** — hummingbot Binance anahtarı İPTALİ (en acil, push öncesi şart) + push ayrımı + opsiyonel history rewrite | §10 FAIL bulgusu — operatör |
| 7 | **Watchdog ARMED limitleri** (−10/−30/100/2) + lease yenileme kod değişikliği + K2 close-all | UNARMED kalındı — yazılı onay gerekli |
| 8 | **A4 keşif performans koşusu** | BAŞLATILMADI (talimat §0); episode/varyans altyapısı hazır |
| 9 | **Canlıya geçiş** (authorization ON / ENTRY_PAUSE OFF / gerçek emir) | YALNIZ manuel operatör — bu rapor yetki DEĞİLDİR |

---

**SONUÇ:** Talimat F §1-§9 tamamlandı; §0 değişmezlerinin tamamı
korundu. Keşif ve canlıya geçiş kapıları KAPALI kalır. A4 performans
keşfi başlatılmadı. Push, merge, deploy, restart, canlı emir veya
authorization değişikliği yapılmadı. **Raporlandı ve duruldu.**
