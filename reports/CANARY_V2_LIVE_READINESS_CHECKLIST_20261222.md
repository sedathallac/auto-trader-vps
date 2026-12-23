# CANARY V2 — Canlı Geçiş Kapı Kontrol Listesi (BÖLÜM 5, 2026-12-23)

**KURAL: Bu belge "canlıya hazır" DEĞİLDİR.** Aşağıdaki 7 mutlak
bloklayıcının TAMAMI geçilmeden ve operatör yazılı onayı olmadan
canlı emir YASAKTIR (2.10 §29.1). Sayısal alanlar REQUIRED —
uydurma sayı YOK; doldurulmayan alan boş kalır.

---

## A. Sekiz kapı (G1→G8)

### G1 — Cost-wall kapısı (kritik yol; §2.4, §29.1)
- **Giriş koşulu:** CW-01..CW-12 ölçüm sözleşmeleri tamamlanmış;
  hesap-specific ücret kanıtı; imzalı D1 karar fonksiyonu.
- **Çıkış koşulu:** seçilen strateji ailesinin net uç noktası maliyet
  duvarını prereg'li testte geçiyor.
- **Mevcut durum: AÇIK.** Kayıt örneklemi üretildi (mdr-alpha/xasset)
  ama CW sözleşmeleri tam değil; ücret kanıtı PROVISIONAL (resmî sayfa
  JS-engelli; hesap kanıtı yok); D1 imzasız. Ek kanıt (2026-12-23):
  HYP-001-NET keşif dilimi net −9,78 bps (FALSIFIED_IN_SAMPLE,
  EXPLORATORY); HYP-002 saniye-ölçeği taker tam-öngörü payı 4/4 sembolde
  0 — mevcut aday ailelerin HİÇBİRİ bu kapıdan geçmiyor.
- **Bloklayan açık:** B1, B5, B6, X13, X14, X16, D7(§21) + kararlar
  D1/D3/D4/D5/D6.
- **Onay:** operatör (imzalı karar fonksiyonu).

### G2 — Prereg/OOS kapısı (§18-19)
- **Giriş:** G1 geçilmiş; prereg kilitli; holdout tek-kullanım.
- **Çıkış:** primary endpoint δ_min eşiğini CI ile geçer
  (SUPPORTED_NOT_VALIDATED).
- **Mevcut durum: AÇIK.** prereg_hyp001_net + prereg_hyp002 yazıldı
  (PROPOSED, kilit bekliyor); keşif hükümleri olumsuz (bkz. G1).
- **Bloklayan:** B3, C2, X15 + karar D2.
- **Onay:** operatör (prereg kilidi).

### G3 — Yürütme modeli kapısı (§13/15/16)
- **Giriş:** adapter fixture ile hata sınıflandırmaları doğrulanmış
  (503/-2013/429/418), algo ID kısıtları kanıtlı.
- **Çıkış:** testnet üzerinde contract doğrulaması.
- **Mevcut durum: AÇIK.** A6/X5 EXCHANGE_VALIDATION_PENDING; A7
  absence-proof bundle PROPOSED (tek OPEN madde).
- **Bloklayan:** A6, A7, C7, X5, X7 + karar D7.
- **Onay:** bağımsız reviewer + operatör.

### G4 — Gölge çalışma kapısı (§20.1-20.3)
- **Giriş:** G3 geçilmiş; kararlaştırılan sıra (D7) gölge modda
  işliyor; cooling-off üst sınırı tanımlı.
- **Mevcut durum: AÇIK.** D4 cooling-off üst sınırı tanımsız.
- **Bloklayan:** D4(§21 üst sınır).
- **Onay:** operatör.

### G5 — Risk/OMS/recovery bütünlük kapısı (§3/12/14/16)
- **Giriş:** fail-closed matrisi tam kapsam; fencing kanıtı.
- **Mevcut durum: FAIL (2026-12-23).** §12.6: 7 VAR/4 KISMİ/1 YOK;
  fencing KISMİ-PASS (epoch yok); 5 bloklayıcı açık
  (results/risk_oms_integrity_matrix.json → gate_assessment).
- **Bloklayan:** epoch fencing (A5/R-03), A3 merdiveni, A8 politikası,
  CAPITAL_RELEASED close-proof (§14.7), fee-unknown politikası;
  OPEN RISK'ler R-03/04/07/09/10/29/32 (§28.13).
- **Onay:** bağımsız reviewer + operatör (RECONCILIATION_FAILED çıkışı
  da ikili onay ister, §13.5).

### G6 — Kanarya hazırlığı (§20.5)
- **Giriş:** G5 PASS; pilot tavanlar doldurulmuş; API en küçük yetki
  (trade-only, withdrawal kapalı, IP whitelist) doğrulanmış.
- **Mevcut durum: AÇIK.** Tavan REQUIRED alanları boş (uydurma yok);
  C7 apiRestrictions doğrulanmadı; REQ-001 handover uygulanmadı.
- **Bloklayan:** A8, C7, REQ-001.
- **Onay:** operatör + güvenlik denetimi.

### G7 — Sınırlı pilot (§20.5)
- **Giriş:** G1-G6'nın TAMAMI + operatör yazılı onayı.
- **Mevcut durum: AÇIK (kapsam dışı — önceki kapılar).**
- **Not:** pilot istatistiksel kâr kanıtı DEĞİLDİR.
- **Onay:** operatör (yazılı).

### G8 — Kontrollü ölçekleme (§20.7)
- **Giriş:** pilot boyunca koruma/uzlaştırma kanıt zinciri kesintisiz.
- **Mevcut durum: AÇIK.** CW-12 kapasite ölçüm altyapısı (P1) yok.
- **Onay:** operatör.

## B. D1–D7 operatör karar paketi (hepsi PROPOSED; onay alanları BOŞ)

| Karar | Seçenekler | Önerilen (PROPOSED) | Açık risk | Operatör onayı |
|---|---|---|---|---|
| **D1** cost-wall karar fonksiyonu | A tek eşik / B rapor / C1 çoklu / A+B+C2 hibrit | A+B+C2; edge alanları Seçenek 1 + mapping fonksiyonu | hibrit karmaşıklığı; B6 sayısal fonksiyon TASLAK | ▢ ____________________ |
| **D2** tez seçimi | çoklu thesis / tek primary + benchmark ailesi | tek primary + sabit benchmark ailesi + sembol holdout | yanlış tez seçimi G2'yi boşa yakar | ▢ ____________________ |
| **D3** yürütme varsayımı | A maker / B hibrit / C taker baseline | C (taker baseline bağlayıcı; hibrit/fee-burn sensitivity) | taker ücreti net'i bastırıyor (ölçüldü: −9,78 bps) | ▢ ____________________ |
| **D4** maker gözlemi | A doğrudan / B ayrı onay / C önce quote-shadow | C (önce quote-shadow) | maker dolum/adverse-selection kanıtsız | ▢ ____________________ |
| **D5** katman yapısı | A tam / B asgari | B (primary horizon asgari katman) | katman etkileşimleri | ▢ ____________________ |
| **D6** host/egress | A ayrı host+IP / B mevcut | A (read-only incumbent envanteri SONRASI) | envanter yapılmadı; X13/R-32 açık | ▢ ____________________ |
| **D7** exit/protection sırası | üç sıra (deterministic replay + testnet) | ölçüm sonrası seçim | sıra hatası koruma zincirini zayıflatır | ▢ ____________________ |

**A3/A4/A7/A8 kapanış planları** (aynı paket): margin_call_response
alt şeması (max_attempts / retry_interval_ms / total_deadline_ms /
exhaustion_target — REQUIRED, boş), sıfır-tolerans + tam-pozisyon
azaltma, dört parçalı absence-proof bundle, operator_unreachable
politika alanı (max_accepted_loss_usdt REQUIRED, boş) — hepsi operatör
onayı bekliyor. **Sayısal alanlar bilinçli olarak boş bırakıldı.**

## C. Yedi mutlak bloklayıcı (biri yoksa canlı emir YASAK)

1. **G1 cost-wall CONTINUE imzalı kararı** — YOK (D1 imzasız; aday
   ailelerin net uç noktası şu an olumsuz).
2. **HYP-001 net uç noktası SUPPORTED_NOT_VALIDATED** (veya yeni DOE
   kanıtı) — YOK (keşif: FALSIFIED_IN_SAMPLE; prereg kilitli değil).
3. **G3 testnet contract doğrulaması** — YOK.
4. **G4 gölge çalışma** — YOK.
5. **G5 fencing + fail-closed PASS** — YOK (FAIL; 5 açık).
6. **G6 pilot hesap + API en küçük yetki + tavanlar** — YOK.
7. **Operatör yazılı onayı** — YOK.

**Sayı: 0/7 geçildi.**

## D. Bu görevin değiştirdiği durum (özet)

- BÖLÜM 1: 49 maddelik matris (28 FIXED/19 PARTIAL/1 OPEN/1 NA);
  G1 en çok bloklanan kapı.
- BÖLÜM 2: 10 senaryo (6 VAR/4 KISMİ/0 YOK) + 13 yeni test (geçti).
- BÖLÜM 3: iki prereg (PROPOSED) + iki EXPLORATORY ölçüm — her iki
  strateji hedefi de (8 saatlik reversal, saniyelik scalping) net
  uç noktada olumsuz işaret; maker yolu ölçülmedi.
- BÖLÜM 4: G5 FAIL (5 bloklayıcı).

## DOĞRULANMADI

- Kapı durumları bu görevin okuma/ölçümleriyle yazıldı; bağımsız
  reviewer doğrulaması YOK (G3/G5 onay zinciri bunu gerektirir).
- Pilot tavan sayıları bilinçli olarak girilmedi (REQUIRED boş).
