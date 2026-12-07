# CANARY — TALİMAT D RAPORU
## Araştırma Kapıları + Canlı-Hazırlık Sertleştirme (para yoluna dokunma yok)

Tarih: 2026-12-07 (UTC). Yürüten: ajan. Dal:
`research/integration-20261206` @ `383485d` (merge-base `main`@`153afb6`;
PUSH/MERGE/DEPLOY/RESTART YOK — §0 uyumlu).

**§0 uyum beyanı**: Push/merge/deploy/restart yapılmadı; main@153afb6,
VPS, canary_live.py, ENTRY_PAUSE (ON), global authorization (OFF),
grant, HALT, yön kilitleri, risk ayarları DEĞİŞMEDİ. Gerçek API
anahtarları/.env OKUNMADI. Sonuç sonrası kriter/eşik değişikliği
YAPILMADI (K1 kabul kuralı koşum ÖNCESİ ön-kayıt edildi). Hesaplanamayan
girdiler UNRESOLVED bırakıldı (MME). Her koşu deneme kaydına girdi
(TC001-TC004 + C4/K4). Komutlarda `set -o pipefail`; exit code'lar ve
ham çıktılar kayıtlı (`~/canary-realdata-20261205/logs/`). Talimatta
olmayan hiçbir şey başlatılmadı (tek istisna beyan: K4 için
`opentimestamps==0.5.0` pip kurulumu — talimatın OTS gereğinin
infazı; `--user --break-system-packages`, sistem Python'ı etkilemedi
gerekçesiyle user-site'e kuruldu).

**Commit zinciri (Talimat D)**:
`35dd5d3` (K1 ön-kayıt) → `502946f` (K1 PASS) → `a56827c` (K2 T1
dondurma + motor + 9 test) → `dc8ea93` (K2 sembol-listesi fix) →
`2ced5f8` (K2-sonuç/A1/A2/A3/K3 + C1/C2/C3/C5/C6/C7) → `7d9fd93`
(C4) → `383485d` (K4 dondurma + OTS).

---

## 1. K1 — Placebo kalibrasyonu r2: **VERIFIED — PASS**

- Operatör kararı: seçenek (a) — yeni kabul kuralı = YALNIZ Wilson %95
  üst ≤ 0,055; nokta tahmini koşulu KALDIRILDI; R=50.000 aile, yeni
  seed 20261211, yalnız dev verisi, TEK ATIŞ.
- Sıra disiplini: önce ön-kayıt (commit `35dd5d3`; test sha256
  `019a9185…`; belge `placebo_r2_preregistration_20261207.md` sha256
  `a6019ff7…`), SONRA koşum (commit `502946f`). Yöntem değişmedi
  (önceki modülden import).
- Sonuç (tek koşum, exit 0): aile-red 2.468; FWER nokta 0,0494;
  Wilson %95 [0,0475; 0,0513]; **üst 0,0513 ≤ 0,055 → KABUL**.
  Varyant-FPR 0,0127. Yarı-genişlik 0,0019.
- Deneme kaydı: TC001 (eski 10.000-aile FAIL, değiştirilmedi) +
  TC002 (ön-kayıt) + TC003 (PASS). Ham çıktı ve artifact sha256
  (`23d7a0f4…`) kayıtlı.
- **Placebo kalibrasyonu r2 BENİMSENDİ**; keşif koşusu ayrıca A4
  kapısına tabidir.

## 2. K2 — Count-only sinyal sayımı + T1: **VERIFIED**

- T1 kuralı ÖNCE donduruldu (`t1_rule_frozen_20261207.md` sha256
  `6239cad5…`; commit `a56827c`): tetiklenir ⇔ (primary
  değerlendirilebilir sinyal taşıyan sembol < 10) VEYA (primary bar
  kapsamı < dev_core sembol-ortalamasının %20'si). T2/δ ERTELENDİ.
- Motor: `signal_count_only_20261207.py` (sha256 `6fef8577…`) —
  H1 üretim semantiği birebir (flip+pop, EWMA var>0, 410 warm-up,
  gün-bazlı likidite kapısı medyan qv ≥5M/≥7 gözlem, fail-closed).
  9/9 birim testi OK (commit `a56827c`; `dc8ea93` fix:
  diagnostic_secondary_time sembolleri manifest taşımadığından
  dev_core listesinden).
- **İleri-okumama**: kod seviyesinde doğrulandı (getiri/close erişimi
  yalnız `cl[i]/cl[i-1]` EWMA ve `cl[i]/cl[i-180]` momentum;
  değerlendirilebilirlik yalnız ts farkı) + prefix-tutarlılık testi
  (k=450/600/750/899 tam koşumla birebir) PASSED.
- Sayım (exit 0; JSON sha256 `eccc7959…`; log `5637b834…`):
  - dev_core: **31.857 flip** (15.839 LONG / 16.018 SHORT); 1.580
    bağımsız gün kümesi; 7.332 4h-bar kümesi; 230/274 aktif sembol;
    ortalama bar kapsamı 3.859,3.
  - primary 113: **5.669 flip**; **94 değerlendirilebilir sembol**.
  - secondary 519: **9.071 flip**; 319/540 aktif sembol.
  - diagnostic_symbol 116 / diagnostic_time 274 dolu (raporda).
- **T1 TETİKLENMEDİ** (94 ≥ 10; 3.859,3 ≥ 873,3) → tek seferlik
  split düzeltme hakkı **KULLANILMADI**; split v2 olduğu gibi.
- ÜST-SINIR ETİKETİ: sayım yalnız H1 flip üretir; brain
  kalite/momentum-tükenmesi/vol/cost kapıları + kapasite-2 sayıma
  DAHİL DEĞİL → gerçek aday/giriş sayısı bundan DÜŞÜKTÜR.
- Deneme kaydı: TC004 (COMPLETED_COUNT_ONLY).

## 3. A1 — Risk-eşleştirilmiş benchmark: **VERIFIED**

- `benchmark_hurdle_risk_matched_20261207.py`/`.json` (commit
  `2ced5f8`; JSON sha256 `f5d70ae7…`).
- "Getiri ÷ işlem sayısı" İPTAL — maruziyet düzeltmesiyle: λ =
  trades_per_day × hold_days = 0,072072 × 5 = 0,3604 (Little);
  ε = λ × notional/equity = 0,003092.
- **BTC B&H (2019-09-08→2024-12-31)**: %804,72 brüt → %51,3452/yıl
  net → eşit-maruziyet 0,1588 %/yıl (equity) → **0,7029 %/işlem**.
- **ETH B&H**: %2.185,32 brüt → %84,7631/yıl → 0,2621 %/yıl →
  **1,1603 %/işlem**.
- Seçim kuralı değişmez: hurdle = max(nakit, BTC B&H), dev dönemi.
- **Boğa rejimi bağımlılığı ayrıca raporlandı**: BTC yıllık kırılım
  2022: −64,21 % / 2020: +302,72 % — hurdle rejime BAĞLIDIR.

## 4. A2 — Test B gücü (gerçekçi δ): **INSUFFICIENT (güç hedefi
   karşılanamıyor — kanıt eksikliği dürüstçe beyan)**

- `testb_power_realistic_20261207.py`/`.json` (commit `2ced5f8`;
  JSON sha256 `84721030…`). sd²(n,k) = σ²(0,30/k + 0,40/n) +
  (0,5/√n)²; σ = 16,737; ilk-adım Holm α/4 → z = 2,2414.
- Yerleşik Test B (n=102): güç C1 0,0187 / C2 0,0237 (A2.1
  analitiğiyle birebir — çapraz doğrulama).
- Sayım-sonrası (n = 31.857, k = 1.580): **C1 güç 0,1655; C2
  0,4249** — 0,80 hedefine UZAK. Gerekli n taraması: k=1.580
  sabitinde sd tabanı (≥ ~0,23) nedeniyle 0,80 ilk-adım gücü n
  ARTSA BİLE erişilemez (None).
- Büyük sentetik δ = 5 yalnız **YAPAY ÖLÇEK** etiketiyle raporlandı;
  gerçekçi δ olarak SUNULMADI.
- Sonuç: güç yetersizliği yapısal (varyans bileşenleri + çoklu-test
  Holm kesintisi); δ benimsemesi OPERATÖR kararı olarak açık kaldı.

## 5. A3 — Pivot kuralı + yeni hipotez şablonları: **PROPOSED**

- r3.1'e **PİVOT KURALI (r3.1.f)** eklendi (commit `2ced5f8`): ilk
  keşif geçişi INSUFFICIENT/FAIL → KANARY hipotezi KAPATILIR;
  isim/etiket/sembol/parametre-adı değişikliğiyle yeniden AÇILAMAZ
  (r3.1.b fingerprint + r3.3); ikinci geçiş yalnız ilk PASS +
  önceden kayıtlı AYRI kapsamla; ilk FAIL/INSUFFICIENT → ikinci
  otomatik başlatılamaz; PASS canlı yetki VERMEZ.
- `hypothesis_templates_20261207.md` (sha256 `276ac79c…`): Şablon A
  (yavaş trend takibi) + Şablon B (funding carry) — 13 alanlı kayıt
  iskeletleri. **YALNIZ ŞABLON**; hiçbir hipotez kaydedilmedi,
  backtest edilmedi. Carry için point-in-time funding verisi YOK →
  veri yoksa kayıt AÇILAMAZ (INSUFFICIENT_DATA kapısı).

## 6. K3 — MME güvenlik marjı kuralı: **PROPOSED (kural) — MME
   sayısal değeri UNRESOLVED**

- `mme_safety_margin_rule_20261207.md` (sha256 `831e4b5a…`; commit
  `2ced5f8`): başlangıç SM = 0,5 × C2 = 0,2444 %/işlem (YALNIZ
  kural; benimsenmiş MME DEĞERİ ÜRETMEZ); revizyon YALNIZ YUKARI.
- C2'nin gerçek maliyet-model belirsizliğini temsil ettiği
  KANITLANAMAZ → MME için SAYI ÜRETİLMEDİ (talimat gereği UNRESOLVED).
- Benchmark ölçüsü A1 risk-eşleştirilmiş güncellemesi belgeye işlendi.
- **Operatör risk beyanı alanları bilinçli BOŞ bırakıldı** (min yıllık
  net getiri / max düşüş / öğrenme bütçesi) — resmi MME benimseme
  kapısı bu beyanlar DOLU olmadan BLOKE.

## 7. K4 — Protokol dondurma + OpenTimestamps: **VERIFIED**
   (takvim kısmı PROPOSED)

- AYRI commit `383485d`; dondurma belgesi
  `protocol_freeze_k4_20261207.md` (sha256 `73bce72f…`).
- Donan belgeler + SHA256: r3 md `ce0c0757…` + r3 json `53eb1f43…` +
  r3.1 md (pivot dahil) `d76b04c0…` + split manifest v2 donmuş kopya
  `14fdd89a…` (pipeline_full orijinaliyle bayt-bayt doğrulandı).
- SHA256MANIFEST yalnız 4 donan belgeyi listeler (öz-başvuru yok;
  v1 deseni).
- **OpenTimestamps**: `opentimestamps==0.5.0` kuruldu; manifest 3
  calendar'a submit (alice/bob/catallaxy — üçü başarılı, exit 0);
  yerel digest doğrulaması OK (sha256(SHA256MANIFEST) =
  `5ac11541…`); 3 PendingAttestation. **Durum: PENDING** (Bitcoin
  gömülmesi bekleniyor, tipik ~24-48 saat; gömülmeden VERIFIED
  DENMEZ). Ham çıktılar: `logs/k4_ots_stamp_20261207.log`,
  `logs/k4_ots_verify_local_20261207.log`.
- **Takvim YALNIZ ÖNERİ (PROPOSED)**: geçiş 2 sonu 2027-06-30, nihai
  doğrulama 2027-08-31 (r3.1.a). ARA KONTROL NOKTALARI önerildi:
  r3.1 benimseme kararı 2026-12-21 (donma +14g); geçiş 1 başlangıç
  kararı penceresi 2026-12-21–2027-01-04 (yalnız operatör açık
  onayı); geçiş 1 orta kontrol 2027-03-31; geçiş 1 sonu + karar
  2027-05-31. Hiçbir tarih OTOMATİK eylem başlatmaz.
- r3.1'in dondurulması içerik değişmezlik kanıtıdır; BENİMSEME ayrı
  operatör yazılı kararıdır (r3.1.e).

## 8. A4 — Keşif koşusu kapısı: **KAPALI (beyan)**

Keşif koşusu (geçiş 1), K1-K4 tamamlanmış OLSA BİLE, operatörün
AÇIK yazılı onayı olmadan **KAPALIDIR**. Bu raporla K1-K4
tamamlanmıştır; kapı operatör kararına emanettir. Canlı emir ve
canlı yetki bu raporda ÜRETİLMEDİ.

---

## 9. §3 Canlı-hazırlık teslimatları (strateji-bağımsız; hepsi
   belge/tasarım — canlı kod DEĞİŞMEDİ)

| Bölüm | Teslimat | Etiket |
|---|---|---|
| C1 | `c1_redtests_diagnosis_20261207.md` — 11 kırmızı testin salt-okunur kök neden teşhisi | **VERIFIED** |
| C2 | `ci_deploy_gate_design_20261207.md` — py_compile→lint→import→tam test→GERÇEK constructor | **PROPOSED (tasarım)** |
| C3 | `watchdog_design_20261207.md` — bağımsız watchdog (kayıp kesici, mutabakat, kill switch) | **PROPOSED (tasarım)** |
| C4 | `position_sizing_stressed_20261207.py` + 13 birim testi | **VERIFIED** |
| C5 | `binance_testnet_plan_20261207.md` — yalnız testnet anahtarları; ÇALIŞTIRILMADI | **PROPOSED (plan)** |
| C6 | `api_key_policy_20261207.md` | **PROPOSED (politika)** |
| C7 | `prelive_checklist_20261207.md` — kanıta bağlı kontrol listesi | **PROPOSED (kontrol listesi)** |

- **C1 teşhisi (VERIFIED)**: 11 kırmızı testin TAMAMI test borcu,
  üretim kusuru DEĞİL — #1-4 `test_brain_candidate_ordering_20261202.py`
  (BA_CLOCK_FUTURE fail-closed; fixture ~16,7 gün ileri tarihli;
  commit 28327af dosyayı güncellememiş); #5-8 `test_costgate_5_1`
  (Görev 9 tek-düşürme semantiği vs eski çifte-düşürme beklentisi);
  #9-11 `test_multiprocess_two_slot_atomicity` (INSTANCE_MISMATCH;
  çocuk süreçler grant alamıyor — operatör hipotezi özde DOĞRU).
  Koşum: 1796 passed / 11 failed (log sha256 `fa529a61…`).
  **Hiçbir düzeltme UYGULANMADI** (talimat gereği; düzeltme önerileri
  belgede ayrıca operatör onayına sunuldu).
- **C4 (VERIFIED)**: saf fonksiyon — boyut = risk_bütçesi ÷ (stop
  mesafesi + gap + slippage + komisyon + funding×bar); fail-closed
  girdi doğrulaması; 13/13 test OK (exit 0; log sha256
  `605f9768…`); canlı emir/canlı kod entegrasyonu YOK. Test
  geliştirme sırasında fonksiyonun docstring sözleşmesini ihlal eden
  bir doğrulama hatası yakalandı ve KOŞUM ÖNCESİ düzeltildi
  (negatif stres parametresi ValueError; sıfır serbest).

## 10. Test sayıları özeti

| Suit | Sonuç |
|---|---|
| Placebo r2 (K1, tek koşum) | PASS (Wilson üst 0,0513 ≤ 0,055; exit 0) |
| Sayım motoru (K2) | 9/9 OK |
| C4 pozisyon boyutu | 13/13 OK (exit 0) |
| Tam suit (C1 teşhis koşumu, değişiklik YOK) | 1796 passed / 11 failed (önceden var, teşhis edildi, düzeltilmedi) |

## 11. Açık operatör kararları (bu rapor PASS/GO ÜRETMEZ)

1. **A2/δ**: gerçekçi δ benimsemesi veya gücü 0,80'e taşıyacak
   yapısal değişiklik kararı (şu an erişilemez kanıtıyla).
2. **K3/MME**: risk beyanı alanlarının doldurulması (min yıllık net
   getiri / max düşüş / öğrenme bütçesi) + SM kuralının benimsenmesi.
3. **A4**: keşif geçişi 1'in BAŞLATILMASI (açık yazılı onay; kapı
   şu an KAPALI).
4. **r3/r3.1 + split dondurma paketinin BENİMSENMESİ** (K4; önerilen
   karar noktası 2026-12-21) + OTS damgasının ~48 saat sonra
   yükseltilip VERIFIED raporlanması.
5. **C1-C7 uygulama onayları**: 11 kırmızı testin düzeltilmesi
   (test borcu), CI/deploy kapısı, watchdog, pozisyon boyutu
   entegrasyonu, testnet planının ÇALIŞTIRILMASI, API anahtarı
   politikası, prelive kontrol listesi — hepsi ayrı onay maddesi.
6. **A2.1/T2 (δ)**: erteleme kararı sürüyor (K2 kapsamı dışı bırakıldı).

## 12. Güvenlik duruşu (değişmedi)

STRATEGY_NO_GO; canlı emir KAPALI (5 koşul + yazılı onay şartı);
ENTRY_PAUSE ON; global authorization OFF; gerçek API anahtarı
kullanılmadı; VPS'e DOKUNULMADI; push/merge/deploy YOK.

---

**RAPOR SONU — TALİMAT D TAMAMLANDI. DURULDU.**
