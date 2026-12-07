# CANARY Aşama 2.1 Nihai Rapor

**HOLDOUT KOŞULLARI, GERÇEK VERİ PLACEBO KALİBRASYONU VE PROTOCOL r3 DENETİMİ**

Tarih: 2026-12-07 (UTC koşum saatleri metinde) · Dal:
`research/integration-20261206` @ `96170aa` (merge-base
`main@153afb6`; push YOK; main/VPS/canlı DOKUNULMADI).
Yetki: operatör talimatı "AŞAMA 2.1" (2026-12-07).

> **ÖZET DURUŞ**: Bölünme koşullu onayı uygulandı (v2 manifest);
> 519'luk ikincil küme mühürlendi ve kategorize edildi; tek seferlik
> düzeltme kuralı PROPOSED (T2 eşiği δ'sız tanımlanamıyor) →
> **SİNYAL SAYIMI BAŞLATILMADI**; Test B girdi denetimi tamam (0,98
> gücün büyük sentetik δ artefaktı olduğu kanıtlandı); **gerçek-veri
> placebo kalibrasyonu ön-kayıtlı kabul kriterlerini GEÇEMEDİ**
> (FWER 0,0508 > 0,050; Wilson üst 0,0553 > 0,055 — marjinal) →
> **Test A/B v2 NİHAİ BENİMSENMİŞ SAYILMAZ, keşif koşusu KAPALI**;
> MME/C2 duyarlılık ızgarası hesaplandı (tek değer benimsenmedi);
> r3 satır-satır denetildi, eksikler r3.1 taslağında düzeltildi.

---

## 1. SPLIT_OPTION_2_CONDITIONAL_APPROVAL — VERIFIED

Operatör Seçenek 2 onayı uygulandı. Script:
`canary_research/random_entry/dev_holdout_split_v2_20261207.py`
(commit `abe880b`); çıktı: `~/canary-realdata-20261205/pipeline_full/
dev_holdout_split_manifest_v2_20261207.json`
(sha256 `14fdd89a…3f8b26`).

- **Birincil mühürlü holdout**: 113 sembol × holdout dönemi
  (2025-02-01 → 2026-12-05) — nihai doğrulama; keşif geçişlerinde
  ERİŞİM YOK.
- **Diagnostic hücreler**: dev×holdout-dönem (274 sembol) ve
  holdout×dev-dönem (116 sembol) → İKİNCİL/DİAGNOSTİK; birincil PASS
  yerine KULLANILAMAZ (manifest `cells` bölümünde rol etiketleriyle).
- Seed 20261207, temel-varlık gruplaması ve atama kuralı v1 ile
  BİREBİR (değişiklik YOK — yalnız hücre rolleri/kurallar eklendi).

## 2. POST_SPLIT_519_SECONDARY_HOLDOUT — VERIFIED

v1'de dışlanan sembollerin TAMAMI (519 post-split + 21
embargo-penceresi listelenen = 540) İKİNCİL MÜHÜRLÜ küme olarak
korundu: silinmedi, birincille BİRLEŞTİRİLMEDİ, eşik/parametre/
strateji SEÇİMİ için kullanılmayacak (manifest `cells.
secondary_sealed_519_post_split`).

**Sembol sembol kategorizasyon** (manifest `per_symbol`; örnek alan:
first/last utc, n_bars, listeleme çeyreği, veri kaynağı, warm-up
sonrası değerlendirilebilirlik):

| Ölçüm | Değer |
|---|---|
| post_split_listing (first ≥ 2025-02-01) | 519 |
| embargo_window_listing (2024-12-31 < first < 2025-02-01) | 21 |
| verisi BULUNAN | 540/540 (253 v2 katalog + 287 delist arşivi; 0 eksik) |
| warm-up (410 bar) sonrası değerlendirilebilir | 498 |
| listeleme yılı | 2025: 246 · 2026: 294 |

**Farklı genelleme sorusu**: birincil holdout "yerleşik semboller,
geç dönem" sorusunu yanıtlar; bu küme "**yeni listelenmiş sembollere
genelleme**" sorusunu yanıtlar (listeleme-sonrası davranış, warm-up
kısıtlı, delist yoğun). **Aynı tarih aralığında kullanılamazlar**:
listeleme tarihleri 2025-02 sonrasına dağılır; her sembol yalnız
kendi `evaluable_from_utc` sonrası değerlendirilebilir (manifest
alanı mevcut; çakışma bar sayısı per-symbol kayıtlı).

## 3. PURGE_EMBARGO_30BAR — VERIFIED

- Talimat asgarisi: **30 tamamlanmış 4h bar** = 120 saat = 5 takvim
  günü. Uygulanan: **31 takvim günü = 186 tamamlanmış bar** —
  asgarinin üzerinde; ileri getiri ufku 30 bar ≤ 186 ✓.
- Bölünme sınırını aşan açık/örtüşen olaylar purge edilir; dev ve
  holdout etiket/ileri-ufuk örtüşmesi engellenir (placebo
  uygulamasında bu purge fiilen çalıştı: sınır kaynaklı dışlanan
  yuva = 1.033).
- **Azami tutma süresi uzatması AÇIK KALEM**: medyan 30 bar biliniyor,
  P99 bilinmiyor; dev tarafında yapısal ölçüm yapılmadan uzatılmadı.
- **Özellik lookback'i**: TSMom(180) geriye-bakışı 180 bar (30 gün)
  embargo penceresi içine uzanır — bu etiket DEĞİL özellik verisidir;
  purge yalnız etiket/ileri-ufuk için geçerli (manifest
  `purge_embargo.feature_lookback_note`).

## 4. ONE_TIME_SPLIT_ADJUSTMENT_RULE — PROPOSED (sayım bloklu)

Belge: `research_intelligence/one_time_split_adjustment_rule_20261207.md`
(commit `abe880b`; sha256 `1fde011b…f1e18b04`).

- **Tam tanımlı**: izinli tetikleyici girdi sınıfları (sinyal adedi,
  veri bulunabilirliği, sembol/takvim kapsaması, örneklem yapısı);
  yasak girdiler (forward return, PnL, PF, win rate, Sharpe, LCB —
  doğrudan/dolaylı); prosedür (tek sefer → yeniden sayım → kilit +
  hash; üçüncü değişiklik YOK).
- **T1 yapısal yaşayabilirlik tetikleyicisi** tam sayısallaştırıldı
  (değerlendirilebilir sembol < 10 VEYA bar kapsamı < dev-ortalama
  %20'si — güç değil VAROLUŞ eşiği).
- **T2 istatistiksel yeterlilik eşiği ATANAMADI**: δ benimsenmedi
  (449,5 ↔ 12.311 işlem aralığı) VE Test B gerçek-veri varsayımları
  doğrulanmadı (δ=5 %/işlem sentetik; σ n=12 kaynaklı; paylar
  varsayım) → keyfî eşik uydurulMADI.
- **Sonuç**: kural PROPOSED → talimat §2 son paragrafı ve §8
  hash-koşulu gereği **sinyal sayımına BAŞLANMADI** (gerekçe bu
  bölümde). Sayımın kilidi: operatörün (a) T2 için δ senaryosu
  benimsemesi VEYA (b) T1-_only kuralı benimsemesi + kuralı dondurup
  hash'lemesi.

## 5. SIGNAL_COUNTS_ONLY — ÇALIŞTIRILMADI (by design; NO EVIDENCE)

§4'teki gerekçe nedeniyle sayım YAPILMADI: tek seferlik düzeltme
kuralı PROPOSED kaldı (T2 eşiği operatör δ'sız tanımlanamaz) →
talimat §8 "düzeltme kuralı hash'lenmişse sayım yapılabilir" koşulu
SAĞLANMADI. Hiçbir hücrede sinyal/ yıl/ sembol sayımı üretilmedi;
holdout ileri getirileri mühürlü kaldı. (Placebo çalışmasının yuva
sayıları — §7 — random-entry yuvasıdır, strateji sinyali DEĞİLDİR.)

## 6. TEST_B_POWER_INPUT_AUDIT — VERIFIED

Kaynak: `tests/test_family_fwer_calibration_20261207.py:79-90,213-231`
(ön-kayıt commit `7ea36e2`); koşum logu
`~/canary-realdata-20261205/logs/test_family_fwer_calibration_20261207.log`.

**Girdilerin tam çıkarımı**:

| Girdi | Değer | Kaynak satır |
|---|---|---|
| sentetik alternatif etki δ | **+5,0 %/işlem** (BENİMSİNMEDİ) | L85 `DELTA_PCT = 5.0` |
| σ_işlem | 16,737 % (Görev C V0, n=12) | L63 |
| varyans yapısı | piyasa 0,30 / küme 0,30 / idio 0,40; uygulama gürültüsü 0,5 %/işlem | L64-67 |
| ham n | 102 işlem/varyant = 34 küme × 3 yuva; havuz 60 küme | L82-84 |
| yöntem | ampirik null: 4.999 eşleştirilmiş kontrol + gözlem = 5.000; bootstrap YOK (eşleştirme = yöntemin kendisi) | L60-62, L144-148 |
| tekrar/seed | 200 aile, seed 20261209 | L86-87 |
| Holm | step-down, 4 varyant, aile α=0,05 | L57, L152-165 |
| aile gücü 0,98 | 200 aileden ≥1 Holm red oranı (196/200) | L231 |

**Formülle yeniden üretim** (analitik; koşuma dokunulmadı):
- Eşleştirilmiş (havuz-koşullu) varyans: σ²(0,30/34 + 0,40/102) +
  (0,5/√102)² = **3,573** → sd = **1,890**. Piyasa payı (0,30σ²)
  gözlem-kontrol eşleştirmesinde İPTAL olur.
- Koşullu z = δ/sd = 5/1,890 = **2,645**; Holm ilk-adım eşiği
  z = Φ⁻¹(1−0,0125) = **2,241** → analitik ilk-adım gücü
  Φ(0,404) = **0,657**; sonraki Holm adımları (α/3, α/2, α) ekleyince
  ölçülen varyant-gücü 0,8075 ✓ TUTARLI.
- Aile gücü: bağımsız 4 varyantta 1−(1−0,81)⁴ = 0,9985 olurdu;
  paylaşılan havuz korelasyonu 0,98'e indirir ✓ TUTARLI.
- Etkin n: eşleştirilmiş karşılaştırma için i.i.d.-eşdeğeri ≈ **78,4**
  (ham 102); piyasa faktörlü koşulsuz etkin n ≈ 3,2 (eşleştirmede
  iptal).
- δ=5'te varyant-başı %80 ilk-adım gücü için ≈ **138 işlem** gerekir
  (mevcut 102).

**Değerlendirme — güç 0,98'in büyük varsayımsal etki artefaktı olduğu
KANITLANDI**: gerçekçi δ değerlerinde aynı n=102 ile ilk-adım gücü
δ=C1 (0,3023) → **0,019**; δ=C2 (0,4887) → **0,024** (α-düzeyi
civarı — güç YOK). Test B v2 prosedür MEKANİĞİNİ doğrular;
gerçekçi etki büyüklüklerinde ulaşılabilir güç hakkında HİÇBİR şey
söylemez.

## 7. REAL_DATA_PLACEBO_CALIBRATION — KOŞUM VERIFIED; KABUL **FAIL** (marjinal)

Test: `tests/test_realdata_placebo_calibration_20261207.py`
(ön-kayıt commit `abe880b`, sayaç düzeltmesi `128b9ed` — ön-kayıtlı
parametreler DEĞİŞMEDİ); log: `~/canary-realdata-20261205/logs/
test_realdata_placebo_calibration_20261207.log`; **TEK ATIŞ**, 80,0 s.

**Yöntem** (ön-kayıtlı): dev çekirdeği gerçek verisi (274/274 sembol
yüklendi; holdout barları sonuca GİRMEZ — giriş+30 bar dahi dev içinde
kalmalı); yuva = likidite kapısı (§2.2: önceki ≤30 geçerli gün medyan
qv ≥ 5M, ≥7 gözlem) + 410-bar warm-up + 30-bar ileri ufuk; aile =
20 ardışık gün havuzundan 4 varyant × (1 gözlem + 4.999 kontrol) ×
12 rastgele-giriş sinyali; yön rastgele ±1; net = yön×ileri-getiri −
0,323 %; p = (1+#{kontrol ≥ gözlem})/5000 → Holm α=0,05; 10.000 aile,
seed 20261210.

**Veri kapsamı** (sayı-only): 164.685 yuva; 1.746 geçerli gün; 1.747
havuz başlangıcı; warm-up dışı 14.182; sınır purge'u 1.033; kısmi gün
442; yuva/yıl: 2019:46, 2020:5.027, 2021:25.701, 2022:35.678,
2023:42.429, 2024:55.804.

**Sonuç** (tek atış; yeniden koşum YOK):

| Ölçüm | Değer | Ön-kayıtlı kabul | Hüküm |
|---|---|---|---|
| FWER nokta | **0,0508** (508/10.000) | ≤ 0,050 | **FAIL** (+0,0008) |
| Wilson %95 | **[0,0467; 0,0553]** | üst ≤ 0,055 | **FAIL** (+0,0003) |
| yarı-genişlik | 0,0043 | ≤ 0,0045 | PASS |
| varyant FPR | 0,0131 | (rapor) | ≈α/4 |

**Sonuç ve sonuçları**: ön-kayıtlı kabul GEÇİLEMEDİ → talimat §4
gereği **Test A/B v2 nihai benimsenmiş SAYILMAZ ve strateji keşif
koşusu KAPALI kalır.** Yeniden koşum/yöntem ayarı YAPILMADI
(tek-atış disiplini).

**Dürüst analiz** (hüküm verilmeden): Wilson aralığı nominal 0,05'i
İÇERİYOR (0,0508 = nominalin +0,37 standart sapması üstünde —
istatistiksel olarak uyumlu); değiştirilebilirlik teorik garantisi
(E[p ≤ t] ≤ t) ihlal edilmiş değil. Nokta-eşiği ≤ 0,050 olan kabul
tasarımı, tam-nominal FWER'de ~%50 yanlış-başarısızlık olasılığı
taşıyordu — bu bir KABUL-TASARIM gözlemidir. Düzeltme yolları
(örn. CI-tabanlı yeni kabul tanımı ve/veya daha büyük R ile YENİ
ön-kayıt) **OPERATÖR kararıdır**; aynı veride yöntem ayarı yapılmaz.

## 8. MME_C2_SENSITIVITY_GRID — VERIFIED (değerler PROPOSED)

Script: `canary_research/random_entry/mme_c2_sensitivity_20261207.py`
(commit `96170aa`); çıktı: `~/canary-realdata-20261205/pipeline_full/
mme_c2_sensitivity_20261207.json`.

- **Yapı**: MME = Benchmark Hurdle + C2 + Safety Margin;
  SM ∈ {0; 0,5×C2; 1,0×C2}. C2'nin işlem-başı değeri günlük MME'ye
  DOĞRUDAN EKLENMEDİ — dönüşüm `trades_per_day (0,072072) ×
  (notional 29,95 / equity 3490) / 100` ölçek faktörüyle
  (mme_mu_alt.py L156-158 normalizasyonu).
- **C2 kökeni**: 0,4887 %/işlem = slip üst ek 2×(0,18/2−0,03)=0,12 +
  funding (0,5187−0,15)=0,3687 (mme_mu_alt.py L162-171); kaynaklar:
  funding P90 0,034582 %/8h (delist arşivi 653.184 gözlem — ÖLÇÜM),
  spread sınırları (senaryo sabitleri — öLÇÜM DEĞİL), hold 30 bar,
  maliyet örneği n=12. **C2'nin gerçek maliyet-model belirsizliğini
  temsil ettiği kanıtlanamaz → INSUFFICIENT** (gerçek hata dağılımı
  ölçülmedi; canlı-replay fark verisi YOK).
- **Benchmark hurdle** (seçim kuralı değerlerden ÖNCE sabitlendi:
  hurdle = max(nakit, BTC B&H), dev dönemi, yıllık net, aynı E₀=3490):
  BTC B&H 2019-09-08→2024-12-31: 10.340,12 → 93.548,90 USDT =
  brüt %804,72 − %0,10 ücret = **%51,35/yıl net** → işlem-eşdeğeri
  **1,951 %/işlem** (26,33 işlem/yıl). Sermaye kullanımı farkı
  bildirildi: B&H %100 sermaye sürekli riskte; strateji sinyal anında
  equity'nin %0,86'sı notional — ölçü eşitlense de yapı FARKLI.
- **Izgara**:

| Senaryo | SM (%/işlem) | MME (%/işlem) | MME (/gün equity) | MME (%/yıl equity) |
|---|---|---|---|---|
| SM = 0×C2 | 0 | 2,4394 | 1,509e-05 | 0,551 |
| SM = 0,5×C2 | 0,2444 | 2,6837 | 1,660e-05 | 0,606 |
| SM = 1,0×C2 | 0,4887 | 2,9281 | 1,811e-05 | 0,661 |

- **Tek sayısal güvenlik marjı BENİMSENMEDİ** (kullanıcı risk
  tercihi yok). Tek-yönlülük kuralı kaydedildi: benimseme sonrası SM
  yalnız ARTIRILABİLİR (shadow live/replay farklarıyla); azaltma =
  bağımsız kanıt + yeni protokol sürümü.

## 9. PROTOCOL_R3_LINE_BY_LINE_AUDIT — VERIFIED (eksikler bulundu)

Gerçek dosya açıldı ve satır-satır denetlendi:
`research_intelligence/protocol_r3_draft_20261207.md` (100 satır;
commit `28737fc` — DEĞİŞTİRİLMEDİ).

| # | Kontrol | Durum | Kanıt satırı |
|---|---|---|---|
| 1 | maks 2 keşif geçişi | **VAR** | L15, L21-23 |
| 2 | takvim bitiş tarihi | **YOK** | — (dosyada değer yok) |
| 3 | PASS/FAIL/INSUFFICIENT ayrı eylemleri | **PARTIAL** | INSUFFICIENT L61-64; FAIL→terk L48-59; PASS eylemi YOK |
| 4 | isim-değiştirerek yeniden deneme engeli | **PARTIAL** | yalnız prosedürel (r3.3 L37-46); maddi koruma YOK |
| 5 | hipotez fingerprint'i | **YOK** | — |
| 6 | her deneme trial_registry'ye | **PARTIAL** | L34 (INVALID etiketi), L41 (yaklaşım değişikliği); genel zorunluluk YOK |
| 7 | deneme izleme alanları (seed/hash/param/tarih/sonuç) | **YOK** | — |
| 8 | PASS ≠ canlı işlem yetkisi | **PARTIAL** | L97-99 canlı kapalı; "PASS=yalnız araştırma aşaması" açık DEĞİL |
| 9 | INSUFFICIENT ≠ PASS + otomatik 3. geçiş yok | **VAR** | L61-64, L21-23 |
| 10 | farklı isimle aynı deney yeniden açılamasın | **PARTIAL** | L66-67 yalnız r3.3 yolu; tespit mekanizması (fingerprint) YOK |

## 10. R3_1_DRAFT — VERIFIED (yazıldı; PROPOSED)

`research_intelligence/protocol_r3_1_draft_20261207.md` (commit
`96170aa`; r1/r2/r3 orijinalleri DEĞİŞTİRİLMEDİ). Düzeltmeler:
- **r3.1.a takvim bitişi (PROPOSED)**: geçiş 2 sonu 2027-06-30, nihai
  doğrulama 2027-08-31 (gerekçe: 2 geçiş × ~10 hafta + tek-atış
  doğrulama; veri penceresi sabit — limit disiplin amaçlı; süre aşımı
  → otomatik terk kuralı).
- **r3.1.b hipotez fingerprint'i**: özellikler + sinyal kuralları +
  parametreler + timeframe + evren (manifest hash) + stop/exit +
  maliyet modeli + yön mantığı üzerinden sha256; **isim/etiket
  değişikliği fingerprint'i DEĞİŞTİRMEZ**; FAIL/TERK fingerprint
  eşleşmesi registry çapraz kontrolünde OTOMATİK RED.
- **r3.1.c deneme kaydı zorunlu alanları**: trial_id, fingerprint,
  seed, data_manifest_sha256, param_hash, declared_scope_ref,
  date_utc, result_status, artifact_sha256.
- **r3.1.d eylemler**: PASS = yalnız sonraki ARAŞTIRMA aşaması
  (canlı yetki VERMEZ); FAIL = terk + aynı fingerprint yasak;
  INSUFFICIENT = PASS değil + otomatik 3. geçiş yok + tek seferlik
  split düzeltme kuralıyla sınır.
- Protokol DONDURULMADI (operatör onayı beklenir).

## 11. BRANCH_INTEGRITY — VERIFIED

- Başlangıç: HEAD `8a06395`, `git status` temiz (yalnız önceki
  oturumun izlenmemiş `realdata_tools/logs/` kalıntısı — commit'e
  alınMADI).
- Bitiş: HEAD `96170aa`; zincir `8a06395` → `abe880b` (§1/§2/§4
  ön-kayıt) → `128b9ed` (sayaç düzeltmesi; ön-kayıtlı parametreler
  değişmedi) → `96170aa` (§5/§6). `git diff main...HEAD --stat`:
  43 dosya, ~7.400 ekleme. Push YOK (upstream yok); main@153afb6,
  VPS, canlı servisler DOKUNULMADI.
- Hedefli testler: placebo tek-atış koşumu (yukarıda) + /tmp duman
  testi (kod doğruluğu; hüküm vermez). Tam paket KOŞULMADI. Başarısız
  testte otomatik düzeltme döngüsü BAŞLATILMADI (placebo FAIL'i
  hüküm olarak korundu).

## 12. LIVE_SAFETY_CONFIRMATION — VERIFIED

- `canary_live.py` DEĞİŞMEDİ; ENTRY_PAUSE/HALT/authorization/grant/
  yön kilitleri/pozisyon/emir/stop/risk KORUNDU.
- Canlı emir ve gerçek para işlemi OLUŞTURULMADI; replay motoru
  işlem/PnL davranışı DEĞİŞMEDİ; Model A doğrulayıcı aileye ALINMADI
  (Model B ana doğrulayıcı).
- Keşif performans koşusu YAPILMADI (placebo = rastgele-giriş
  kalibrasyonudur; gerçek strateji hipotezi kullanılmadı; holdout
  ileri getirileri mühürlü). İzin atlatma/bypass KULLANILMADI.

---

## Operatör karar kapıları (rapor sonu — DURULDU)

1. **Placebo kalibrasyonu FAIL** (marjinal; CI nominali içeriyor):
   (a) yeni ön-kayıtla kabul tasarımını CI-tabanlı düzeltip daha
   büyük R ile yeniden koşuma izin, (b) mevcut sonuçla Test A/B v2'yi
   benimsenmemiş bırakma, veya (c) prosedürü revize etme — karar
   operatöründür.
2. **Sinyal sayımı kilidi**: T2 eşiği için δ senaryosu benimseyin
   VEYA T1-only kuralı dondurup hash'leyin — sayım ancak sonra
   açılır.
3. **MME güvenlik marjı**: 0/0,5/1,0×C2 ızgarasından değer + risk
   tercihi beyanı (benimsenmeden sayım/keşif açılamaz).
4. **r3 + r3.1 dondurma** (takvim tarihleri dahil) ve split
   manifestinin kilitlenmesi.

Bu raporla Aşama 2.1 tamamlanmıştır; duruldu.
