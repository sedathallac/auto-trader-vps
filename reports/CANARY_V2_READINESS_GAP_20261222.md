# CANARY V2 — Gerçek Para Hazırlık Boşluk Haritası (BÖLÜM 1, 2026-12-22)

**Görev:** CANARY V2 gerçek para hazırlık planı, BÖLÜM 1 (1.1–1.3).
**Kapsam:** Bu oturum izole worktree `feat/...` değil — dal
`spec/strategy-p0-closure-20261220`, taban `1208297`. Bu görev
*hazırlık + test* görevidir; **canlı emir izni DEĞİLDİR** (2.10 §29.1).

---

## 1.1 — Kapı ve karar paketi özeti

8 kapılı yol haritası (reports/CANARY_V2_REAL_MONEY_READINESS_ROADMAP_20261220.md):
G1 cost-wall (§2.4/§29.1, kritik yol) → G2 prereg/OOS (§18–19) →
G3 yürütme modeli (§13/15/16) → G4 gölge (§20.1–20.3) → G5 risk/OMS/recovery
bütünlüğü (§3/12/14/16) → G6 kanarya hazırlığı (§20.5) → G7 sınırlı pilot →
G8 kontrollü ölçekleme (§20.7). **Hiçbir kapı bugün açık değil; G1'in
girdisi bile imzalı karara bağlı değildir.**

D1–D7 operatör karar paketi (reports/D1_D7_OPERATOR_DECISION_PACKAGE_20261220.md):
tamamı **PROPOSED / onay alanları boş**. Öneriler: D1 (A+B+C2; edge alanları
Seçenek 1 + mapping), D2 (tek primary thesis + benchmark ailesi + sembol
holdout), D3 (C: taker baseline + sensitivity), D4 (önce C quote-shadow),
D5 (B: asgari katman), D6 (envanter sonrası A: ayrı host+egress), D7 (üç
sıra karşılaştırma, seçim ölçüm sonrası). A3/A4/A7/A8 kapanış planları da
aynı pakette PROPOSED.

## 1.2 — Yeniden sınıflandırma (49 madde)

Tam matris: **results/readiness_gap_matrix.json** (her madde: id, durum,
2.10 referansı, kanıt dosyası, blokladığı kapı). Bu rapor özet + önemli
kayma noktalarıdır.

### 1.2.1 Durum dağılımı

| Durum | Adet | Maddeler |
|---|---|---|
| FIXED_IN_2.10 | 28 | A1, A2, A5, A6, B2, B4, C1, C3, C4, C6, D1, D3, D5, D6, E3, E4, X1–X6, X8–X12, X17 |
| PARTIAL | 19 | A3, A4, A8, B1, B3, B5, B6, C2, C7, D2, D4, D7, E1, E2, X7, X13–X16 |
| OPEN | 1 | **A7** (buffered-request absence-proof üretim protokolü) |
| NOT_APPLICABLE | 1 | C5 |

Toplam 49. **OPEN+PARTIAL = 20.** Kaynak raporun 26/19 sayımı ile fark,
C3/C4'nün bu matriste ayrı satır açılmasındandır (içerik farkı değil).

**Kritik uyarı (sınıflandırmanın sınırı):** FIXED_IN_2.10 yalnızca
*normatif gereksinimin 2.10 metninde mevcut ve iç tutarlı* olduğunu söyler.
Uygulama/çalışma kanıtı için tüm maddelerde durum **NO EVIDENCE**'tır —
kod incelemesi bu matrisin kapsamı dışıdır (BÖLÜM 2/4 test envanteri
kısmen kapatır). A5 bunun tipik örneğidir: fencing tasarımı tam, split-brain
drill kanıtı YOK → G5'i bloklar.

### 1.2.2 İki farklı "D1–D7" — karıştırma riski

- **§30 D1–D7 (operatör kararları):** hepsi BEKLİYOR; G1/G2/G3 kapılarını
  bloklar (bkz. matris `operator_decision_status`).
- **STRATEGY_P0 raporu §6 D1–D7 (eksik gereksinimler):** D1 ayrık aday
  kümesi (FIXED), D2 reconcile eşitlik tanımı (PARTIAL), D3 ikinci göz
  (FIXED), D4 cooling-off üst sınırı (PARTIAL), D5 maker varsayılan
  (FIXED), D6 halt/delist (FIXED), D7 W0-2 iş yükü (PARTIAL).
  Matriste her ikisi ayrı etiketlenmiştir (`D*` = gereksinim maddesi,
  `karar:D*` = §30 operatör kararı).

### 1.2.3 Kapı başına bloklayan maddeler

| Kapı | Bloklayan (madde / karar) |
|---|---|
| G1 cost-wall | A3, A8, B1, B5, B6, X13, X14, X16, D7(§21) + karar:D1, D3, D4, D5, D6 |
| G2 prereg/OOS | B3, C2, X15 + karar:D2 |
| G3 yürütme modeli | A6(EVP), A7, C7, X5(EVP), X7 + karar:D7 |
| G4 gölge | D4 (cooling-off üst sınırı) |
| G5 risk/OMS | A3, A4, A5(drill yok), A7, A8, D2, X7 + OPEN RISK'ler R-03/R-04/R-07/R-09/R-10/R-29/R-32 (§28.13: P0 çözülmemiş riskle canlı pilot yok) |
| G6 pilot hazırlığı | A8, C7, REQ-001 handover uygulaması |
| G7 pilot | pilot tavan REQUIRED alanları (operatör dolduracak) |
| G8 ölçekleme | CW-12 kapasite ölçüm altyapısı (P1) |

(EVP = EXCHANGE_VALIDATION_PENDING.)

## 1.3 — Özet sayılar ve yorum

- **OPEN: 1** (A7). **PARTIAL: 19.** En çok bloklanan kapı **G1** (9 madde
  + 6 operatör kararı): G1'in açılması için yalnız teknik kapanış yetmez,
  imzalı D1 karar fonksiyonu gerekir.
- G1 girdi verisi durumu değişti (yol haritasına göre): yüksek frekanslı
  public kayıt örneklemi **üretilmiş durumda** (mdr-alpha/mdr-alpha-l2/
  mdr-xasset; reports/MARKET_DATA_RECORDER_W2_W4_REPORT.md,
  RECORDER_INTEGRITY_AUDIT_20261221.md). Ancak CW-01..CW-12 ölçüm
  sözleşmeleri tam uygulanmadı, fee kanıtı PROVISIONAL (hesap-specific
  değil) ve D1 imzası yok → **G1 yine AÇIK** (matris
  `g1_input_data_status_20261222`).
- HYP-001 brüt tavan (medyan 127,97 bps; results/hyp001_gross_reversal.json,
  önceki görev) bir **üst sınırdır, kanıt değildir**; net uç nokta ayrıca
  sınanmalıdır → bu görevin BÖLÜM 3'ü.

## Kanıt tablosu

| İddia | Dosya | Alan | Değer |
|---|---|---|---|
| Sınıflandırma matrisi | results/readiness_gap_matrix.json | summary.total_items | 49 |
| FIXED sayısı | results/readiness_gap_matrix.json | summary.FIXED_IN_2.10 | 28 |
| PARTIAL sayısı | results/readiness_gap_matrix.json | summary.PARTIAL | 19 |
| OPEN sayısı | results/readiness_gap_matrix.json | summary.OPEN | 1 (A7) |
| NOT_APPLICABLE | results/readiness_gap_matrix.json | summary.NOT_APPLICABLE | 1 (C5) |
| Karar durumu | results/readiness_gap_matrix.json | operator_decision_status | D1–D7 hepsi BEKLİYOR |
| Kapı-bloklayan eşleme | results/readiness_gap_matrix.json | summary.gate_blockers | yukarıdaki tablo |
| Girdi raporlar | reports/*20261220.md (3 dosya) | — | roadmap, D1-D7 paketi, Faz 1 sınıflaması |

## DOĞRULANMADI

- FIXED_IN_2.10 maddelerinin kodda uygulandığı/maddelerin gerçekten
  çalıştığı — bu matris yalnızca spec/rapor dizgesi üzerinden sınıflandırdı.
  Uygulama kanıtı BÖLÜM 2 (test envanteri) ve BÖLÜM 4 (drill'ler)
  kapsamındadır.
- G1 girdi verisinin kalitesi (kayıt örneklerinin ölçüm sözleşmelerine
  uygunluğu) burada yeniden denetlenmedi; önceki oturumların raporlarına
  atıf yapılır.
