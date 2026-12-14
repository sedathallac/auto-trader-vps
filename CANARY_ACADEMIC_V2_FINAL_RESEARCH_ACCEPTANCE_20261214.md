# CANARY ACADEMIC V2 — NİHAİ ARAŞTIRMA KABUL RAPORU (2026-12-14)

**Talimat**: P0 ULTRA (operatör Cumali), BÖLÜM C + D + E
**Dal**: `feat/academic-v2-live-engine-20261213` @ **8bd6ba9** (push'suz; taban cdd34d3)
**Araştırma dizini**: `~/canary-academic-20261212/` (donmuş artefaktlara yazma YOK)
**Tam paket**: 2448 passed / 0 failed (2026-12-14, exit 0)

---

## KARAR ALANLARI

| Alan | Değer |
|------|-------|
| **PLACEBO_V2** | **FAIL** (R1 sembol-takas 28/28 FAIL, fwer 0,090–0,205 > 0,07; gerçek exit=1) |
| **FM_SPANNING** | **EXPLORATORY** (fm_spanning_v2 post-hoc; confirmatory YASAK) |
| **FACTOR_CLASSIFICATION** | **NOT_PROVEN** (SUPPORTED 0/28) |
| **BASELINE_SHADOW** | **BLOCKED** (replay çalıştırılmadı — tek kritik FAIL kuralı) |

**RESEARCH_ACCEPTANCE = RED** (önceki sonuç geriye dönük DEĞİŞTİRİLMEDİ;
talimat kuralı gereği placebo FAIL gizlenmez.)

---

## 1. PLACEBO_V2 (BÖLÜM C — commit cee1ba7)

Kusur onarım paketi `placebo_v2.py` (EXPLORATORY/POST-HOC; donmuş prereg'in
parçası değil; ic_results.db'ye yazma yok). Koşum: 2026-12-14 02:41–05:41
UTC, **gerçek exit=1**. Sonuçlar (`placebo_v2.db`, 60 kayıt):

| Kapı | Test | Sonuç |
|------|------|-------|
| G-kanarya | FAKE_FUTURE sözleşme dedektörü | **PASS** |
| G-zaman | feat ts > signal_end = 0; funding pencere dışı = 0 | **PASS** |
| G-pit | feat kayıtları segment bars aralığında | **PASS** |
| G-sızıntı | üç-koşu kesme testi (tam/ts'e kadar bar/ts'te kesik girdi) | **PASS — 2304/2304 birebir** (üretim faktör motoru PIT temiz, yeniden-üretilebilir) |
| G-placebo | R1 sembol-takas blok placebo (B=200, blok 30 gün) | **KRİTİK FAIL — 28/28 FAIL** (fwer 0,090–0,205; eşik ≤0,07) |
| R3 | ayrık kaydırma Δ=32 gün (betimsel, kapı değil) | t=−5,15…+3,99 |

**Yorum (teşhis, karar değişmez)**: kalıcı kesitsel karakteristikler
(sembol kimliği) etiket bilgisinin anlamlı bir kısmını taşıyor — faktör
değerlerinin kendisi bağımsız bilgi üretmiyor. Eski v1 bulgusu (27/28
block + 28/28 negative FAIL) tarihî kayıt olarak aynen durur.

## 2. FM/IC (BÖLÜM D)

- Donmuş `fm_spanning`: **0 satır** (kök neden kanıtlı: CMKT kesitte sabit →
  kontrol Gram matrisi tekil → hesap hiç yapılmadı; ic_results.db'ye
  dokunulmadı).
- Onarım `fm_spanning_v2.py` + `fm_exploratory.db`: iki-aşamalı FM
  (β_i,t ayrıştırma + Frish-Waugh γ + HAC t); 153 satır; 0 tekil kesit
  (6270/6360 kullanılan). H1D TRAINVAL |t|≥1,96: B4 −7,66, B3/B2 −6,57,
  A4 −5,49, B1 −5,07, A6 −3,84, D3 −2,75, C1 +2,02, A5 +2,13, A3 +2,63.
  OOS: B4/B3/B2.
- **Statü: EXPLORATORY_POSTHOC** — hiçbir faktörün SUPPORTED statüsünü
  değiştirmez; confirmatory kullanım için YENİ prereg + henüz görülmemiş
  OOS dönemi gerekir.

## 3. BÜTÜNLÜK DENETİMİ (BÖLÜM E — güncel DB, yeniden hesaplama YOK)

Tüm sorgular 2026-12-14 ~04:30–04:45 UTC, salt-okunur. **9.561.945 etiket
+ 3.067.733 feat satırı üzerinde sıfır ihlal:**

| # | Kontrol | Sonuç |
|---|---------|-------|
| E-1 | labels/features sembol eşleşmesi | feat 905 seg ⊆ labels 923 seg; feat-olup-label-olmayan 0. 18 labels-only seg = pencere içi <181 bar (prereg §2.2 eşiği; veri kaybı değil — bkz. not). 925 toplam = 905 + 18 + 2 |
| E-2 | LONG/SHORT işaret tutarlılığı | `net_l + net_s = −2·RT_COST` tam (0 ihlal); `gross_l = exit/entry − 1` tam (0 ihlal); funding terimleri her iki yönde formülle birebir (0 ihlal) |
| E-3 | Komisyon | RT_COST = 0,0016 sabit (round-trip), formüllere gömülü tam |
| E-4 | H4/H1D/H5D ayrımı | ok satırları 3.187.286 / 3.187.141 / 3.185.541; exit − entry tam 1 / 6 / 30 bar (0 ihlal); insufficient 29 / 174 / 1.774 (toplam 1.977 = NULL'ların tamamı; ok satırda NULL 0) |
| E-5 | Timestamp/mum kapanışı | entry_ts = ts + 4h (sonraki bar açılışı; 0 ihlal); entry_px = o barın açılışı (200.000 örnek, 0 ihlal); bars PK tekrar 0; funding tekrar 0 |
| E-6 | Izgara bütünlüğü | 3.303.640 bar içinde 10 grid boşluğu (8–204 sa; borsa kesintileri) — features.py bunları `missing` işaretiyle kaydeder (1.800 kayıt); labels giriş çubuğu deliksizlik şartı kodda |
| E-7 | Funding settlement | pencere içi settled oranlar toplamı; NULL 0; aralık −1,103…+0,156; settlement aralığı 1–8 sa karışık (kod bisect penceresiyle işler) |
| E-8 | Spread/slippage | sabit RT_COST modeli, piyasa etkisi YOK — BELGELİ sinır (~100 USDT notional; prereg §3.2) |
| E-9 | Gerçek stop/EXIT kuralları | araştırma etiketleri tasarım gereği sabit-ufuk (stop yok); üretim stop/EXIT zinciri ayrı ve dokunulmadı (pos7/pos8 PROTECTED) |

**E-1 notu (18 labels-only seg)**: 12'si geç listelenmiş hisse-tokenları
(AMGN/JNJ/PFE/SOXX…, 64–196 bar), 6'sı yeniden listelenme (ör. ANTUSDT#2:
82 bar, segment-nitelikli sembol ad alanı). Hepsi sinyal penceresi içinde
<181 bar → feat 0 satır (eşik gereği); etiket üretimi yalnız ileri bar
ister → bazı ts'lerde ok etiket mümkün. Sızıntı yok; davranış prereg
tasarımıyla tutarlı.

## 4. E1 — N_TRIALS MUHASEBESİ (denetlenebilir tablo)

| Kategori | Sayı | Kanıt |
|----------|------|-------|
| **preregistered_trials (DSR n_trials, donmuş)** | **114** | prereg §8 = 108 + 3 + 1 + 2 (aşağıda) |
| — faktör testi (kayıtlı) | 84 | 28 faktör × 3 ufuk |
| — kontrol testi (kayıtlı) | 24 | 8 kontrol kolonu × 3 ufuk (A1/D4/D5/F1 hem faktör hem kontrol → fiziksel 32 kolon × 3 = **96 slot**) |
| — replikasyon | 3 | CSMB, CMOM(→A1), CMKT |
| — SHADOW kompozit seçimi | 1 | |
| — replay koşusu (plan) | 2 | |
| **actually_executed_trials** | **97** | 93 IC + 3 replikasyon + 1 SHADOW |
| — IC hücresi (fiilen yürüyen) | **93** | ic_stats: 31 kolon × 3 ufuk (1.488 satır = 31×2×24; TRAINVAL kesiti sayımı) |
| — replikasyon | 3 | CSMB REPLICATED · CMOM REPLICATION_FAILED · CMKT INSUFFICIENT |
| — SHADOW kompozit | 1 | 14 aday (q<0,10: B1-B4, C1-C6, D1, D5, F3, F4) |
| **failed_trials (slot yürümedi)** | **3** | CMKT'ın 3 IC slotu — kesitte sabit → IC tanımsız (fm_diag kök nedeni) |
| **not_executed_trials** | **2** | replay koşuları — placebo kritik FAIL → ÇALIŞTIRILMADI; gerçekleşmiş test olarak SAYILMADI, DSR seçim kapsamında korundu (ex-post küçültme yok) |
| **model/parameter selection attempts (post-hoc)** | 2 batarya | placebo_v2 (B=200 sembol-takas) + fm_spanning_v2 (iki-aşamalı) — envantere EKLENDİ, EXPLORATORY etiketli; confirmatory sayılmaz |
| **V3 prereg planlı (henüz 0 yürütüldü)** | **112** | prereg V3 §4 = 84 + 24 + 3 + 1; V3 DSR toplamı = 114 + V3 fiili |

Muhasebe notları:
- Kayıtlı 108 test ↔ fiziksel 96 slot ayrımı (12 çift sayım: A1/D4/D5/F1 ×
  3 ufuk) — prereg'in kayıt birimi test, fiziksel birim slot; ikisi de
  raporlandı, azaltma yok.
- `stepdown reject=38` ≠ `p_adj<0,05` = 36 (B4/H1D, D1/H1D; add-one
  konvansiyonu (cnt+1)/(B+1) = 11/201 = 0,0547) — sınıflandırıcı p_adj
  kullanır → fark muhafazakâr yönde.
- Hiçbir deneme envanter dışı bırakılmadı; hiç çalıştırılmamış replay
  gerçekleşmiş diye sayılmadı.

## 5. E2 — İSTATİSTİK ENVANTERİ (kullanım durumu)

Yöntem | Durum
---|---
Spearman Rank IC | ✅ yürütüldü (ic_series 1.182.898; ic_stats 1.488)
ICIR | ✅ (ic_stats kolonu)
Fama-MacBeth | ⚠️ donmuş: 0 satır (Gram tekil); v2 EXPLORATORY
Newey-West/HAC | ✅ (hac_t kolonları)
Blok bootstrap | ✅ (RW B=200, blok 30 gün; TRAINVAL 38/OOS 22 reject)
Multiple-testing | ✅ (stepdown + p_adj; aile=93)
DSR | kapı — n_trials = 114 (§4)
PBO/CSCV | ❌ yürütülmedi — **replay BLOCKED**
Ablation | ❌ yürütülmedi
Baseline vs Shadow | ❌ yürütülmedi — **BASELINE_SHADOW = BLOCKED**
Maliyet sonrası net | ✅ (rt_cost 0,0016 etiketlerde)
Drawdown/tail risk | ❌ yürütülmedi

**Kural**: bu istatistiklerin hiçbiri final OOS model/faktör SEÇİMİ için
kullanılamaz (placebo kritik FAIL + replay yok).

## 6. Sonuç zinciri

1. **FACTOR_CLASSIFICATION = NOT_PROVEN**: SUPPORTED 0/28 (en iyiler
   B1/B2/B3/C1/C6/F4 6/8 kapı; A1 REPLICATION_FAILED tavanı; C3 eksik,
   C7 FAIL).
2. **PLACEBO_V2 = FAIL** → tek kritik FAIL kuralı gereği replay kapalı.
3. **FM_SPANNING = EXPLORATORY** → confirmatory için yeni prereg + görülmemiş
   OOS gerekir.
4. **RESEARCH_ACCEPTANCE = RED sürer** → canlı V2 ENTRY yetkisi YOK
   (BÖLÜM F motoru bu yüzden fail-closed UNAVAILABLE kalır; export aracı
   gerçek veride 0 SUPPORTED → exit 1).

## 7. Kanıt konumları

- `~/canary-academic-20261212/`: placebo_v2.db (60 kayıt), fm_exploratory.db
  (153 satır), ic_results.db (1.488 ic_stats + 3 replikasyon + 19 küme),
  features.db (3.067.733 feat + 9.561.945 labels), market.db (3.303.640 bar),
  placebo_v2.py, fm_spanning_v2.py, loglar
- Raporlar: `CANARY_ACADEMIC_V2_PLACEBO_REPAIR_20261214.md` (commit cee1ba7),
  `CANARY_ACADEMIC_V2_FINAL_ACCEPTANCE_AND_MIGRATION_20261214.md` (b861875),
  `CANARY_ACADEMIC_V2_PREREG_V3.md` (03657ce içinde)
- E bütünlük sorguları: bu rapor §3 (2026-12-14 UTC, salt-okunur sqlite3)
