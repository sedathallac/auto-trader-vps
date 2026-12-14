# CANARY ACADEMIC V2 — CANLI SÜRÜM NİHAİ RAPORU (2026-12-14)

**Görev**: "ACADEMIC V2 MAIN MERGE + VPS DEPLOY + LIVE BINANCE USDⓈ-M AKTİVASYONU"
(operatör Cumali, tek bütünleşik teslim görevi)
**Önceki sürüm**: bu dosyanın P0 ULTRA BÖLÜM I sürümünün yerini alır (içerik
supersede; araştırma sonuçları aynen korunur).

---

## YÖNETİCİ ÖZETİ

Merge ve VPS deploy **kanıtlı tamamlandı**. Ancak **canlı V2 ENTRY
aktivasyonu YAPILMADI** — talimatın 2. bölümündeki kabul kapıları (atlanamaz)
araştırma sonuçları nedeniyle **FAIL**:

| Kapı (talimat §2) | Sonuç | Kanıt |
|---|---|---|
| 1. RESEARCH_ACCEPTANCE PASS | **FAIL — RED** | §A |
| 2. ≥1 faktör SUPPORTED | **FAIL — 0/28** | §A |
| 3. Placebo/negatif kontrol PASS | **FAIL** (v1 27/28 + v2 28/28) | §A |
| 4. BASELINE_SHADOW PASS | **FAIL — BLOCKED** (replay koşulmadı) | §A |
| 5. Weights üretimi (SUPPORTED, hash'li) | **FAIL — üretilemez** (export exit 1) | §A |
| 6. ACADEMIC_V2_LIVE_AUTHORIZATION | **FAIL — NO** | §A |
| 7. 5TF kapısı VPS'te etkin | **VERIFIED** (deploy sonrası) | §B |
| 8. V2 tek ENTRY kaynağı | **PARTIAL** (motor üretimde, arm'sız) | §B |

Talimat kuralı uyarınca: "Bu koşullardan herhangi biri başarısızsa bunu
aşma... SUPPORTED 0/28, placebo FAIL, shadow BLOCKED veya live
authorization INSUFFICIENT durumunda canlı ENTRY açma." → **ENTRY kapalı
kaldı** (pause), hiçbir faktör uydurulmadı, hiçbir kapı gevşetilmedi,
hiçbir test emri/gerçek emir gönderilmedi.

---

## A. ARAŞTIRMA KABUL KAPILARI (FAIL — taze kanıt, 2026-12-14)

1. **RESEARCH_ACCEPTANCE = RED** (değişmedi; geriye dönük PASS ilan
   edilmedi). Kaynak: `CANARY_ACADEMIC_V2_FINAL_RESEARCH_ACCEPTANCE_20261214.md`
   + `CANARY_ACADEMIC_V2_FINAL_ACCEPTANCE_AND_MIGRATION_20261214.md`.
2. **FACTOR_CLASSIFICATION = NOT_PROVEN, SUPPORTED 0/28** — taze sorgu
   (ic_results.db, 2026-12-14): 28/28 NOT_PROVEN; replikasyon:
   CSMB REPLICATED · CMOM REPLICATION_FAILED · CMKT INSUFFICIENT.
3. **Placebo**: v1 (preregistered) kritik FAIL — blok 27/28 (fwer=1,000),
   negatif kontrol 28/28 FAIL; tarihî kayıt aynen duruyor. Onarım bataryası
   placebo_v2 (post-hoc, EXPLORATORY): R2 sızıntı TEMİZ (2304/2304) ama
   **R1 sembol-takas 28/28 FAIL (fwer 0,090–0,205 > 0,07), gerçek exit=1**.
   Post-hoc düzeltme eski preregistered başarısızlığı ortadan kaldırmaz.
4. **BASELINE_SHADOW = BLOCKED** — replay hiç koşulmadı (tek kritik FAIL
   kuralı); baseline vs SHADOW (14 aday) karşılaştırması yok.
5. **Export/weights köprüsü fail-closed DOĞRULANDI**: gerçek DB'lerde
   `export_v2_weights.py` → "RED: SUPPORTED faktör YOK" + **exit 1, dosya
   üretilmedi** (2026-12-14 05:0x UTC taze koşum). Keyfî ağırlık üretimi
   kodda yok (weights yalnız artefaktan yüklenir).
6. **ACADEMIC_V2_LIVE_AUTHORIZATION = NO**.

## B. DEPLOY SONRASI ÜRETİM DURUMU (VERIFIED)

| Madde | Kanıt |
|---|---|
| VPS HEAD / release manifest | **ee43bac** (deploy 2026-12-14T05:34:50Z) |
| Çalışan süreç | futures-canary PID **113510**, RUNNER_START `git_head=ee43bac…` (05:37:23Z) |
| 5TF kapısı | **TF_PROVIDER_ATTACHED** (05:37:23Z) — 5m/15m/1h/4h/1d, GERÇEK kline hattı; manifest v2 FROZEN (`/var/lib/futures-canary/tf_params_manifest.json`, kaynak sha12 `beb4855c5240`, aktivasyon onayı: Cumali, talimat §2.7) |
| V2 arm durumu | `entry_source="legacy"` (RUNNER_START + monitor `entry:v2_source: NA — arm yok`); `CANARY_ENTRY_SOURCE` env TANIMSIZ; V2 fail-closed UNAVAILABLE tasarımı gereği arm edilemez |
| ENTRY | **pause aktif** (`entry_paused=1`, 2026-12-14 01:10:17Z'den beri; deploy boyunca hiç açılmadı) |
| Grant | `1797226643705:113510` — çalışan PID'ye bağlı, TTL 2026-12-14T08:00:21Z, canary-grant-renew.timer aktif (45 dk; 06:00:22Z yenileme kanıtlı) |
| Brain | futures-brain PID 114572 (yeni release, 05:41Z restart); scanner RESULT OK (yeni kod altında 08:45/09:00 +03 koşumları, v3 artefakt) |
| Monitor | **HEALTHY** (run c34e362a, 2026-12-14T06:03:45Z; 25/25 denetim OK/NA, 0 CRIT); timer aktif |
| Binance | **0 pozisyon / 0 normal emir / 0 algo emir** (05:06Z salt-okunur; cüzdan 3490,36 USDT) |

**Legacy ENTRY kapalı mı?** — **PARTIAL**: V2 kabul kapıları FAIL olduğu
için V2 tek karar kaynağı YAPILAMADI; sistem bilinçli olarak
`entry_source=legacy` + **ENTRY pause** duruşunda bırakıldı (hiçbir yeni
ENTRY üretilmez). V2'nin tek kaynak olduğu durum yalnız araştırma kabulü
sonrası mümkün (fail-closed zincir: weights yok → NO_TRADE).

## C. MERGE VE DEPLOY ZİNCİRİ (kanıt)

1. **Dal**: `feat/academic-v2-live-engine-20261213` @ **c731272**
   (7 commit: 881af93 → c731272; 32 dosya, +4752/−351; secret scan temiz).
2. **CI**: PR #3 — 3/3 job PASS (test 6m22s / e14-guard 4m54s / lint 21s;
   her job iki koşumda da yeşil).
3. **Merge**: PR #3 → main = **ee43bac** ("Merge pull request #3",
   2026-12-14 ~05:28Z; ff-only mümkün, merge commit).
4. **Deploy**: resmî `deploy_canary_release.py --target ee43bac… --execute`
   (VPS, 05:34:50Z): monitor timer stop → ff-merge → manifest atomik yaz →
   futures-canary restart → monitor --check-only. İlk kontrolün
   `runner:release` CRIT'i restart-zamanlama artefaktıydı (yeni RUNNER_START
   yazılmadan okundu; 05:39:20Z kontrolünde OK). `auth:grant` CRIT'i
   belgelenmiş davranış (grant yenileme ayrı operatör adımı) — grant-renew
   timer'ı 06:00:22Z'de otomatik bağladı (kalıcı operatör talimatı
   2026-12-09). Monitor timer 06:03Z'de yeniden başlatıldı → HEALTHY.
5. **Bundle yöntemi**: VPS GitHub'a erişemez → `git bundle`
   (refs/remotes/origin/main @ ee43bac) scp + fetch; `/tmp/futures-canary.bundle`
   güncellendi (önceki yöntemin devamı).
6. **5TF manifest aktivasyonu**: `install_tf_manifest.py --approve-proposed
   --operator Cumali --confirm "AKTIVE beb4855c5240 OPERATOR Cumali"`
   (talimat §2.7 açık istemi = operatör onayı; kurulum sonrası doğrulama
   OK + servis restart 05:37:20Z).
7. **Rollback yolu**: önceki release cdd34d3 (reflog'ta); prosedür =
   `deploy_canary_release.py --target cdd34d3e27b7… --execute` (ff DEĞİL —
   reset gerekir; alternatif: git reset --hard cdd34d3 + manifest yeniden
   yazma — yalnız operatör kararıyla). DB yedeği: /var/lib/futures-canary/
   backups/ mevcut.

## D. CANLI AKTİVASYON — YAPILMADI (sebep)

Talimat §4 koşulu: "Yalnızca 2. bölümdeki bütün kabul kapıları PASS...
ise". Kapılar 1-6 ve 8 FAIL (§A) → **canlı gerçek-para V2 ENTRY
yetkisi VERİLMEDİ**. Ek olarak:

- Test emri / deneme emri / zorlanmış aday / yapay sinyal ÜRETİLMEDİ
  (talimat yasağı).
- İlk gerçek işlem ancak (i) araştırma kabul kapıları geçer (≥1 SUPPORTED
  faktör, placebo/negatif kontrol PASS, BASELINE_SHADOW PASS, yeni prereg
  + görülmemiş OOS) VE (ii) operatör ENTRY resume kararı ile açılır.
- Faz limitleri DEĞİŞMEDİ: bitiş 2027-03-11T00:00:00Z · ≤40 yeni işlem
  (kullanım 2/40) · ≤150 USDT toplam net zarar · ≤2 açık pozisyon ·
  RiskManager sınırları aynen (100 USDT notional, 5 USDT pozisyon zararı,
  10 USDT'de kalıcı HALT).
- EXIT/STOP/REDUCE/likidasyon korumaları hiçbir aşamada değiştirilmedi,
  5TF kapısı yalnız ENTRY'yi kontrol eder (T6/S12 testleri + canlı kanıt:
  pos7/pos8 kapanışları deploy öncesi EXIT_CONFIRMED ile gerçekleşti).

## E. POZİSYON KAPANIŞLARI MUTABAKATI (VERIFIED — birebir)

pos7 ETHFIUSDT SHORT −64,4 @0,3557 ve pos8 ONDOUSDT SHORT −72,8 @0,2135
doğal kapanışla kapandı (2026-12-14T05:05:34–39Z, EXIT_CONFIRMED; stop
algo emirleri kapanış SONRASI iptal edildi — doğru sıra):

| | ledger | Binance | Uyum |
|---|---|---|---|
| pos7 realized | +0,04508 | +0,04508 (2 fill: 0,00903+0,03605) | ✅ |
| pos7 komisyon | 0,01145354+0,011431 | −0,02288454 toplam | ✅ |
| pos7 funding | — | +0,00685964 | kayıtlı |
| pos8 realized | −0,26208 | −0,26208 | ✅ |
| pos8 komisyon | 0,0077714+0,00790244 | −0,01567384 toplam | ✅ |
| pos8 funding | — | −0,00338268 | kayıtlı |

Çıkış damgaları (1797224334677 / 1797224339405) iki tarafta birebir.
Cüzdan 3490,36 USDT; açık pozisyon/emir/algo-emir 0 (05:06Z).

## F. MADDE MADDE SONUÇ TABLOSU

| # | Teslim | Durum |
|---|---|---|
| 1 | Merge edilen branch + commit | **VERIFIED** — feat/academic-v2-live-engine-20261213 @ c731272 |
| 2 | main merge SHA | **VERIFIED** — ee43bac (PR #3, 3/3 CI yeşil) |
| 3 | VPS deploy SHA + UTC | **VERIFIED** — ee43bac, 2026-12-14T05:34:50Z (atomik prosedür) |
| 4 | Binance pozisyon/emir/algo doğrulama | **VERIFIED** — 0/0/0 (05:06Z, salt-okunur) |
| 5 | Faktör sınıflandırması + kaynak raporlar | **VERIFIED (kanıt) / kapı FAIL** — SUPPORTED 0/28, NOT_PROVEN 28/28 |
| 6 | Placebo/shadow/research acceptance | **VERIFIED (kanıt) / kapı FAIL** — v1 27/28+28/28 FAIL; v2 R1 28/28 FAIL exit 1; shadow BLOCKED; RED |
| 7 | 5TF gate production kanıtı | **VERIFIED** — TF_PROVIDER_ATTACHED (5m/15m/1h/4h/1d, gerçek kline, manifest v2 FROZEN) |
| 8 | Legacy ENTRY kapalı + V2 tek kaynak | **PARTIAL** — V2 arm'sız (legacy varsayılan) + ENTRY pause; V2 tek kaynak araştırma kabulü olmadan imkânsız (fail-closed) |
| 9 | Grant/PID/manifest/hash | **VERIFIED** — grant 1797226643705:113510 (TTL 08:00:21Z, timer aktif); manifest=HEAD=ee43bac; RUNNER_START git_head eşleşiyor |
| 10 | Risk limitleri + koruma emirleri | **VERIFIED** — limitler değişmedi (2/40, 0/150 USDT); EXIT/STOP zinciri değişmedi; koruma gerektiren pozisyon yok (0 açık) |
| 11 | Monitor + servis sağlığı | **VERIFIED** — HEALTHY 06:03:45Z; canary/brain/scanner yeni release'te aktif |
| 12 | Gerçek emir | **AÇILMADI — sebep: §A kabul kapıları FAIL** (talimat §2 kuralı). Binance order/fill ID: YOK (hiçbir emir gönderilmedi) |

## G. KALAN KAPILAR (V2 canlıya giden yol)

1. Yeni preregistered araştırma döngüsü (prereg V3 hazır: 112 planlı
   deneme; fm_spanning_v2 confirmatory + placebo_v3 tasarımı) — operatör
   talimatı gerekir.
2. ≥1 faktör SUPPORTED + placebo/negatif kontrol PASS + BASELINE_SHADOW
   (replay) PASS + RESEARCH_ACCEPTANCE PASS.
3. `export_v2_weights.py` ile weights artefaktı üretimi (sha-pinned).
4. `CANARY_ENTRY_SOURCE=v2` arm + operatör ENTRY resume kararı (G3
   merdiveni: pozisyon/emir 0 doğrulaması zaten sağlandı).
5. Faz limitleri aynen korunarak.

---

## SON OPERATÖR KURALLARI (teyit)

- 5 TF'den herhangi biri yönü onaylamazsa yeni işlem AÇILMAZ — beşli kapı
  üretimde etkin (TF_PROVIDER_ATTACHED), ENTRY pause'da.
- Mevcut pozisyon yok; EXIT/STOP korumaları değişmedi.
- Placebo FAIL gizlenmedi; SUPPORTED olmayan faktör canlıya alınmadı;
  veri/istatistik eksiği tahminle doldurulmadı.
- **ACADEMIC_V2_LIVE + FIVE_TF_UNANIMOUS = TRUE hedefine ulaşilmadi** —
  motor ve kapı üretimde; engel araştırma kabul kapılarında (§A), rapor
  gerçek engeli gösterir.
