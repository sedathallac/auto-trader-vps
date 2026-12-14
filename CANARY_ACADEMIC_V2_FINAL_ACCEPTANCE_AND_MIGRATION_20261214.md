# CANARY ACADEMIC V2 — SON KABUL VE CANLI GEÇİŞ RAPORU — 2026-12-14

**Talimat**: Operatör — "Akademik V2 son kabul ve canlı geçiş hazırlığı" (2026-12-14).
**Kapsam**: Araştırma zinciri (features → labels → IC → placebo → replay → sınıflandırma) +
paralel üretim geçiş hazırlığı (`feat/academic-v2-live-engine-20261213`).
**Dallar ayrı**: araştırma kodu main/`canary_research` üzerinde DONMUŞ; entegrasyon hazırlığı
ayrı dalda, araştırma DB'sinden bağımsız. Push/merge/deploy/canlı ENTRY bu raporun
operatör kabulünü bekler.

---

## AYRI SONUÇLAR — ÖZET TABLOSU

| Bölüm | Sonuç |
|---|---|
| RESEARCH_ACCEPTANCE | **RED** — placebo kapısı kritik FAIL (block_placebo 27/28, negative_shift 28/28); replay ÇALIŞTIRILMADI |
| FACTOR_CLASSIFICATION | **VERIFIED** — SUPPORTED 0/28, tümü NOT_PROVEN (sınıflandırıcı exit 0) |
| FM_METHODOLOGY | **VERIFIED** — kök neden kanıtlı; EXPLORATORY düzeltilmiş iki-aşamalı FM uygulandı ve tanılanabilir (0 tekil kesit); confirmatory kullanım YASAK (§C) |
| BASELINE_SHADOW_RESULT | **BLOCKED** — kapı FAIL → replay koşuları talimat uyarınca başlatılmadı |
| V2_PRODUCTION_READINESS | **PARTIAL** (tasarım+guard+test planı tamam; implementasyon SUPPORTED listesini bekliyor — liste ŞU AN BOŞ) |
| LEGACY_POSITION_PROTECTION | **VERIFIED** (pos7/pos8 PROTECTED; salt-okunur teyit 2026-12-13 21:14Z) |
| ACADEMIC_V2_LIVE_AUTHORIZATION | **INSUFFICIENT** (yetki YOK — kapı 1 RED, kapı 2 imkânsız: 0 SUPPORTED) |

---

## A. RESEARCH_ACCEPTANCE — **RED**

**Zincir bütünlüğü (tamamlandı)**:
- features.py exit 0: 3.067.733 satır; PK tekrarı 0; 905/925 segment (20 eksik = <181 bar,
  tasarım gereği).
- labels.py exit 0 (~9 saat): 9.561.945 satır; H4 3.187.286 / H1D 3.187.141 / H5D 3.185.541
  ok; PK 0; NULL net 0; rt_cost 0,0016.
- ic_analysis.py exit 0 (~3,5 saat): integrity_check ok; ic_series 1.182.898; ic_stats 1.488
  (31 kolon × 2 yön × 24 dönem×ufuk); RW TRAINVAL aile=93 reject=38 / OOS aile=93 reject=22;
  kümeleme 19 küme/28 faktör; **fm_spanning 0 satır (§C)**.

**Deneme muhasebesi (N_trials — eksiksiz, azaltılmadı)**:
- Kayıtlı testler **108** = 84 faktör (28×3 ufuk) + 24 kontrol (8 kolon×3; A1/D4/D5/F1 hem
  faktör hem kontrol ailesinde → fiziksel 32 kolon × 3 = 96 slot).
- Fiilen yürüyen IC testi **93** (CMKT'ın 3 slotı IC üretmeden düştü — §C kök nedeni).
- **DSR n_trials = 114** (prereg §8, donmuş) = 108 + 3 replikasyon + 1 SHADOW kompozit +
  2 replay. Azaltılmadı; hiçbir deneme envanter dışında bırakılmadı.
- Muhasebe notu: stepdown `reject=38` ≠ p_adj<0,05=36 — `_boot_pval` add-one konvansiyonu
  ((cnt+1)/(B+1)=11/201=0,0547; B4/H1D, D1/H1D). Sınıflandırıcı p_adj<0,05 kullanır →
  fark muhafazakâr (fail-closed) yönde.

**Placebo kapısı (Ö5 ön koşul) — KRİTİK FAIL**:
- Süreç: exit 0 (bt7tz62ph; süre ~2s16dk; 4 işçi ~%100 CPU; iş yükü ölçüldü: ~5,0–5,6
  sn/iterasyon × 200 × 28 faktör / 4 işçi ≈ 2,1 saat).
- Sızıntı dedektörü: **PASS** (FAKE_FUTURE sözleşmece REJECT; 28 faktör beyanı ACCEPT;
  betimsel t=2,39e17 — gelecek verisi IC'si, sözleşme reddetti).
- PIT evren sözleşmesi: **PASS** (0 ihlal; feat ↔ segment bars aralığı).
- Zaman sözleşmesi: **PASS** (elle salt-okunur doğrulandı: feat ts > signal_end = 0;
  funding ts > segment son bar + 4h = 0). **Kayıt açığı**: donmuş placebo.py bu iki
  sayıyı HESAPLAR ama `placebo_results`'a hiç YAZMAZ (ölü hesap) — §A.1'de belgelendi.
- **Blok-koruyucu placebo: 27/28 FAIL** — fwer=1,000 (200/200 kaydırmada |t|>1,645);
  yalnız A5 PASS (fwer=0,000).
- **Negatif kontrol: 28/28 FAIL** — t=+4,4 … +222; p_two≈0 (ör. A1: baseline t=−5,36
  iken kaydırılmış t=+48,86; B2: t=+222,35).

**Kapı kararı (talimat §1)**: tek kritik FAIL → **RESEARCH_ACCEPTANCE = RED**;
replay ÇALIŞTIRILMADI.

### A.1 FAIL mekanizması — kontrol tasarımı teşhisi (kararı DEĞİŞTİRMEZ; operatör tanısı)

- **Negatif kontrol parametre hatası**: SHIFT_NEG = 6 bar = 24 saat = **tam H1D etiket
  penceresi**. `forward_shift` dokümanı: *"t anındaki değer = t+shift gerçek değeri
  (gelecekten okuma)"* — yani kontrol t anında [t, t+24h] realized getirisini **içeren**
  sinyali okur. Bilgi taşıyan her faktör için anlamlılık MEKANİKTİR (t=48–222; A1'deki
  işaret dönüşü −5,4 → +48,9 pencere-içi momentumun imzasıdır). Bu parametreyle kontrol
  negative DEĞİL, positive kontroldür: geçmesi yalnız bilgisiz faktörde mümkündür.
- **Blok placebo null'u kalıcı sinyaller için tautolojik**: sembol içi dairesel 30 gün
  blok rotasyonu kalıcı kesitsel yapıyı korur (yavaş karakteristiklerde kaydırılmış kesit
  ≈ orijinal) → bağımlılık yok edilmez → exceedance %100.
- Bu bulgular kontrol TASARIM/PARAMETRE bulgusudur; üretim PIT hizalamasının sızıntılı
  olduğunu KANITLAMAZ (sızıntı kanaryası, PIT evren ve zaman sözleşmesi PASS; baseline
  IC'ler küçük, t≈−5…−9 vs mekanik 48–222). Ancak prereg DONMUŞ ve kapı kararı FAIL'dir.
  Kontrolün düzeltilmesi (ör. SHIFT_NEG > h, öneri +2 gün; blok placebo yerine sembol-
  eşleme bozumu) **YENİ prereg kararıdır** — bu döngüde uygulanmaz.

**Replikasyon (R1)**: CSMB REPLICATED (IC=−0,0391; t=−7,54) · **CMOM REPLICATION_FAILED**
(beklenen +, gerçekleşen −0,0387; t=−5,0 → A1 faktörü NOT_PROVEN tavanı) · CMKT
INSUFFICIENT (§C kök nedeni).

---

## B. FACTOR_CLASSIFICATION — **VERIFIED** (SUPPORTED 0/28)

Mekanik sınıflandırıcı: `~/canary-academic-20261212/classify_factors.py` (prereg §10
C1-C8; REPLICATION_FAILED tavanı; F3 yönsüz → NOT_PROVEN; birincil etiket H1D LONG-net).
**Çalıştı: exit 0** (kanıt: `~/canary-academic-20261212/classify_final_20261214.log`).
Sınıflandırıcı bu oturumda sağlamlaştırılmıştı: C7-global sorgusu TÜM faktör-olmayan
test satırlarını kapsıyor (önceki sorgu `col='-'` satırlarını kaçırıyordu — muhafazakâr
yönde okuyucu düzeltmesi; donmuş araştırma koduna dokunulmadı).

**Sonuç: SUPPORTED = 0; 28/28 NOT_PROVEN.**

| Grup | Faktörler | Koşul | Eksik koşullar |
|---|---|---|---|
| En iyi (6/8) | B1, B2, B3, C1, C6, F4 | 6/8 | C3 (eksik), C7 (placebo) |
| Orta (5/8) | C2, C3, C4, C5, D5 | 5/8 | C3, C7, C5-OOS |
| (4/8) | B4, D1, D3, E3, F1, F3 | 4/8 | C3, C7, C4/C5 |
| Zayıf (3/8) | A1-A6, D2, D4, E1, E2, F2 | 3/8 | C3, C7, C4+C5 (A1: REPLICATION_FAILED tavanı) |

- **C3 tüm 28 faktörde "eksik"** — fm_spanning 0 satır (§C): hiçbir faktör FM artımlı
  bilgi kanıtı üretemedi. Prereg §10 8/8 kuralı gereği bu tek başına SUPPORTED'ı engeller.
- C7 (placebo) de tüm faktörlerde FAIL (§A).
- SHADOW kompozit adayları (TRAINVAL RW q<0,10): **14 faktör** — B1, B2, B3, B4, C1, C2,
  C3, C4, C5, C6, D1, D5, F3, F4 (B4/D1 p=0,0547 < 0,10; önceki 12'lik sayım daha sıkı
  p<0,05 bakıyordu — sınıflandırıcının q<0,10 listesi esas alındı).

**Operatör vurgusunun teyidi (2026-12-14)**: "FM spanning = 0 ve CMKT INSUFFICIENT
giderilmeden faktörler SUPPORTED ilan edilemez" — sınıflandırıcı bunu MEKANİK olarak
zorunlu kılıyor: C3 "eksik" → 8/8 imkânsız → 0 SUPPORTED. Placebo FAIL bağımsız ikinci
engel.

---

## C. FM_METHODOLOGY — **VERIFIED** (teşhis + EXPLORATORY düzeltme; confirmatory DEĞİL)

### C.1 Kök neden (kanıtlı)

CMKT kontrolü (kripto piyasa faktörü = önceki kullanılabilir kesitin EW getirisi)
**zaman-serisi** değişkenidir: t boyunca değişir, aynı ts içindeki tüm segmentlerde
**aynıdır**. Kesitsel FM spanning regresyonunda (net_l ~ kontrol z'leri + faktör z'si,
kesit başına) bu iki sonuç doğar:
1. CMKT z'si her kesitte sabit (örneklem: ts 1763596800000'de 575 segmentin tamamı
   z=0,0) → Spearman IC tanımsız → CMKT ic_series'e hiç girmedi → RW ailesi prereg'in
   96 slotu yerine 93; CMKT replikasyonu INSUFFICIENT.
2. Kontrol Gram matrisi X'X sıfır satır/sütun taşır → **tekil** → `_mat_inverse` None →
   FM spanning HİÇBİR kesitte hesaplanmadı → `fm_spanning` 0 satır. Uygulama sessiz
   atladı (tanılanabilirlik kontrolü yoktu).

Üç belirti (fm_spanning=0, CMKT ic_series'te yok, CMKT INSUFFICIENT) tek kökenden.

### C.2 Akademik olarak doğru yaklaşım (tasarım — talimat §2)

Piyasa faktörü bir kesitsel regresyona **doğrudan** giremez; **beta** olarak girer
(Fama-MacBeth 1973 iki-aşamalı; Fama-French 1992 beta-karakteristik hibrit deseni):
aşama 1 zaman-serisi betaları (PIT-güvenli kayan pencere), aşama 2 kesitsel regresyon
[1, β_MKT, z-kontrolleri, z-faktör]; artımlı bilgi = δ'nın FM ortalaması + HAC t;
tanılanabilirlik kontrolleri (rank/koşul sayısı/kesitsel varyans/bozuk-kesit muhasebesi).

### C.3 Confirmatory kullanım şartları (rapor gereksinimi)

- **Mevcut veri üzerinde yapılacak herhangi bir yeniden tahmin EXPLORATORY'dir** —
  sonuçlar görüldükten sonra geliştirilen model confirmatory gibi SUNULAMAZ.
- Confirmatory kullanım için: (1) **ayrı yeni preregistration** (dondurulmuş formüller:
  beta penceresi/lag/kontrol seti/aile/α; deneme envanterine ilaveler — N_trials artar,
  azalmaz); (2) **henüz görülmemiş yeni OOS dönemi** (mevcut OOS penceresi RW sonuçlarıyla
  zaten "burned"; yeni kesit = yeni prereg tarihinden sonraki veri, sorgulanmadan tutulan).
- **Mevcut C3 sonucu eksiktir ve gölgelenemez**: hiçbir faktör C3 kanıtı olmadan
  SUPPORTED ilan EDİLMEZ (prereg §10 8/8 kuralı; talimat §2/§3).

### C.4 EXPLORATORY uygulama ve sonuçlar (2026-12-14; post-hoc — talimat §2)

**Modül**: `~/canary-academic-20261212/fm_spanning_v2.py` — exit 0 (aşama 2: 74 sn;
deterministik, RNG yok; araştırma kopyası dizininde, entegrasyon dalından AYRI).
**Çıktı**: `~/canary-academic-20261212/fm_exploratory.db` (AYRI dosya; donmuş
`ic_results.db`'ye ve `fm_spanning` tablosuna YAZMAZ). Meta tablosu mode=
EXPLORATORY_POSTHOC ve confirmatory=YASAK işaretli.

Yöntem: aşama 1 β_i,t = Cov(r_i, M^h)/Var(M^h); M^h = kesit EW getirisi
(horizon-uyumlu), kayan pencere W=90 bar, **yalnız τ<t** (PIT-güvenli), min 60 gözlem.
Aşama 2: net_l ~ [1, β_MKT, z(CSMB/LOGP/MAXR/A1/D4/D5/F1), z(faktör)]; Frish-Waugh artık
γ; FM ortalaması + Newey-West HAC t (donmuş `hac_variance` ile aynı implementasyon).

**Tanılanabilirlik kanıtı (fm_diag)** — kök neden TÜMÜYLE giderildi:

| h | kesit | kullanılan | tekil | ort. n | β std (ort/min) | ort. κ(Gram) |
|---|---|---|---|---|---|---|
| H4 | 6360 | 6270 | **0** | 433 | 0,43 / 0,20 | 232 |
| H1D | 6360 | 6270 | **0** | 433 | 0,60 / 0,25 | 81 |
| H5D | 6360 | 6269 | **0** | 433 | 1,19 / 0,32 | 44 |

Donmuş tasarımda 6360/6360 kesit sessizce atılıyordu; düzeltilmiş tasarımda 6270/6360
kesit tanımlanabilir (90 = beta warm-up), β kesit içinde değişiyor (std>0), koşul
sayıları eşiğin çok altında. TRAINVAL 4650 + OOS 1620 = 6270 (bölünme muhasebesi
tutarlı; P_VAL_END=2026-03-01 aynen).

**H1D TRAINVAL, |hac_t| ≥ 1,96 (10 faktör)**: B4 −7,66 · B3 −6,57 · B2 −6,57 ·
A4 −5,49 · B1 −5,07 · A6 −3,84 · D3 −2,75 · C1 +2,02 · A5 +2,13 · A3 +2,63.
**H1D OOS**: B4 −3,38 · B3 −2,55 · B2 −2,55 (3 faktör); B1/A4/D3/A6 < 1,96.
B-ailesi hem IC/RW hem düzeltilmiş FM'de öne çıkıyor (iç tutarlılık).

**SINIRLAR**: (1) Bu sonuçlar SUPPORTED kararına GİREMEZ (§C.3 — post-hoc); placebo
kapısı zaten RED (§A). (2) Yeni bir döngüde confirmatory FM istenirse: bu tasarım +
parametreler yeni prereg'e yazılır, N_trials envanterine eklenir, henüz görülmemiş
OOS dönemi kullanılır. (3) A1/D4/D5/F1 hem kontrol hem test edilen faktör (donmuş
tasarımın aynası — yeni prereg'de gözden geçirilebilir).

---

## D. BASELINE_SHADOW_RESULT — **BLOCKED** (kapı FAIL)

- Karar-sadık karşılaştırma (prereg §9, donmuş): BASELINE = mevcut üretim sıralaması
  (`_brain_candidate_order_key`) + sert kapılar + maks 2 pozisyon + gerçek EXIT kuralları;
  SHADOW = §7.2 kompoziti (TRAINVAL RW q<0,10 faktörlerin işaret-düzeltmeli z eşit
  ağırlık ortalaması).
- **SHADOW uygunluk (önceden belirlenmiş koşul) SAĞLANDI**: 14 faktör H1D birincil
  etikette TRAINVAL RW q<0,10 (B1-B4, C1-C6, D1, D5, F3, F4). Ancak placebo kapısı
  kritik FAIL → talimat §2 uyarınca **replay ÇALIŞTIRILMADI**; iki koşu da
  N_trials=114 envanterinde BEGINNEMEMİŞ durumda.
- Final OOS model/parametre/faktör SEÇİMİNE kullanılmaz; eksik C3 gölgelenmez.
- **Sonuç: BLOCKED** — bu araştırma döngüsünde BASELINE/SHADOW değerlendirmesi yapılamaz.

---

## E. V2_PRODUCTION_READINESS — **PARTIAL**

- Hazırlık dalı: `feat/academic-v2-live-engine-20261213` (taban cdd34d3 = canlı HEAD =
  GitHub main; ayrı worktree; push'suz). Lint kampanyası düzeltmeleri işlendi (7be362a:
  4 ölü atama; tam suit 2379/0, E14 90/0, ratchet 667 PASS).
- Teslim: `CANARY_ACADEMIC_V2_LIVE_MIGRATION_READINESS_20261213.md` — 4 katman ENTRY
  zinciri haritası, `canary_v2_engine/adapter` arayüz sözleşmesi, weights artefakt
  köprüsü (sha-pin; keyfi ağırlık YASAK), 520 sembol L/S global sıralama, fail-closed
  7 kural, 3 katmanlı legacy-guard, exit/stop bağımsızlığı, 8 hedefli test,
  deploy/geri-dönüş merdiveni.
- **Neden PARTIAL**: adapter implementasyonu bilinçli bekletiliyor — SUPPORTED listesi
  **BOŞ ÇIKTI** (0/28) → mevcut döngüde üretim V2 skoru YAZILMAYACAKTİR ("hiçbir faktör
  SUPPORTED değilse akademik V2'yi başarılı ilan etme"; keyfi ağırlık/faktör yasak).
- RiskManager, grant, monitor, TF kapıları aynen kalır (tasarım sözleşmesi §6/§7).

---

## F. LEGACY_POSITION_PROTECTION — **VERIFIED**

Salt-okunur sorgu (2026-12-13 21:14Z; hiçbir müdahale yapılmadı):

| Pozisyon | Durum | Koruma |
|---|---|---|
| pos 7 ETHFIUSDT SHORT −64,4 @ 0,3557 | OPEN | **PROTECTED** (C281P7; exchange SL reduceOnly+closePosition, trigger 0,4329 MARK) |
| pos 8 ONDOUSDT SHORT −72,8 @ 0,2135 | OPEN | **PROTECTED** (C281P8; exchange SL reduceOnly+closePosition, trigger 0,2819 MARK) |

- EXIT durumu ikisinde de NONE (legacy EXIT/STOP yönetimi devrede; H1 exit tick 5 dk).
- Geçmiş pozisyonlar (1-6) hepsi EXIT_CONFIRMED — açıkta kayıp koruma YOK.
- Servisler active (futures-canary, futures-brain); VPS HEAD cdd34d3 = onaylı release.
- **Kural**: pozisyonlar doğal kapanana kadar — legacy EXIT/STOP zinciri korunur, hiçbir
  pozisyon zorla kapatılmaz, V2 ENTRY etkinleştirilmez, grant ve risk limitleri
  değiştirilmez (40 işlem / 150 USDT / 2027-03-11 / maks 2 pozisyon / TF oybirimi /
  maliyet kapıları).

---

## G. ACADEMIC_V2_LIVE_AUTHORIZATION — **INSUFFICIENT** (yetki YOK)

Canlı V2 ENTRY aktivasyonu için açık kapılar (hepsi kapatılmalı):
1. Placebo kapısı PASS (§A) — **RED (KAPANDI — bu döngüde geçilemez)**
2. Sınıflandırma: ≥1 faktör SUPPORTED (§B) — **0/28 (KAPANDI — bu döngüde imkânsız)**
3. SHADOW vs BASELINE nihai değerlendirme (§D) — **BLOCKED (kapı 1-2 nedeniyle)**
4. Pozisyonların doğal sıfırlanması (§F)
5. Adapter implementasyonu + hedefli testler + PR + 3 CI job + merge (§E) — SUPPORTED
   listesi boş olduğundan bu döngüde BAŞLATILMAZ
6. Kontrollü deploy + **yeni PID/release/grant zinciri doğrulaması** + monitor HEALTHY
7. Operatörün yazılı aktivasyon onayı (`CANARY_ACADEMIC_V2_LIVE_AUTHORIZATION`)

**Mevcut döngünün sonucu GEÇERLİ BİR ARAŞTIRMA SONUCUDUR** — başarısızlık değil:
28 faktörün hiçbiri 8/8 kanıt standardını karşılayamadı (C3 hiç hesaplanamadı — donmuş
tasarım hatası; C7 placebo kontrolleri tasarım gereği geçilemez durumda). STRATEGY_NO_GO
ve mevcut canlı risk duruşu KORUNUR. Yeni bir araştırma döngüsü istenirse: (a) FM
düzeltilmiş tasarım + (b) negatif kontrol/blok placebo parametre düzeltmeleri yeni bir
preregistration'a yazılır, N_trials artar, henüz görülmemiş OOS dönemi kullanılır.

---

*2026-12-14 · Claude Code · araştırma süreci kesilmedi (ic_analysis + placebo exit 0
korumalı; sınıflandırıcı exit 0; FM düzeltilmiş modül AYRI DB'ye yazdı); canlı sisteme
tüm erişim salt-okunur.*
