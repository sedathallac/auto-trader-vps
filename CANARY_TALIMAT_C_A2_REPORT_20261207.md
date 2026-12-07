# CANARY Talimat C — Aşama 2 Nihai Rapor

**TEST A KALİBRASYON DÜZELTMESİ + DEV/HOLDOUT BÖLÜNMESİ + SİNYAL SEVİYESİ METODOLOJİSİ**

Tarih: 2026-12-07 · Dal: `research/integration-20261206` @ `28737fc`
(merge-base `main@153afb6`; main DEĞİŞMEDİ; uzak depoya PUSH YOK)
Yetki: operatör talimatı "Talimat C" Aşama 2 onayı (2026-12-07).

> **DURUŞ**: Kalibrasyon düzeltmeleri VERIFIED; MME/bölünme/event-study
> tasarımları PROPOSED_NOT_ADOPTED; sinyal sayımı ÇALIŞTIRILMADI
> (bölünme onayına kadar YASAK). Keşif performans koşusu YOKTUR.

---

## 1. P2_B_COLLECTOR_FIX — VERIFIED

**Soru**: Kolektör var-dosya yapısal ihlalinde `{sym}.json` dosyasını
diskte geçerli veri adıyla bırakıyor muydu?

**Kanıt (yeniden üretim)**: `~/canary-realdata-20261205/logs/
p2b_repro_20261207.py` — BADGAPUSDT delikli-segment serisi ile
`collect()` çağrısı: ihlal dosyası diskte geçerli adla KALDI
(repro sırasında yanlışlıkla repo içi varsayılan dizine yazdı;
`rm -rf` + `git status` temiz — düzeltildikten sonra doğru
`out_dir` ile tekrarlandı).

**Düzeltme** (commit `99fc9f8`, `research_intelligence/realdata_tools/
collect_ohlc_mark_20261205.py`):
- `_quarantine_violating()`: ihlal eden dosya `_quarantine/`
  altına taşınır (orijinal sha256 işaretleyicide korunur) +
  atomik yazılmış `{sym}.EXCLUDED.json` (neden, bar sayısı, delikler).
- `_atomic_write_json()`: tmp + `os.replace` + fsync — taze indirme
  yolu da atomik; `.tmp` kalıntısı kalmaz.
- Var-dosya JSON aykırılığı (`json_ayristirma_hatasi`) da karantinaya
  girer; doğrulanmış arşivlere DOKUNULMAZ.

**Testler**: `tests/test_p2bc_fixes_20261207.py` — 8/8 OK (tek koşum;
log: `~/canary-realdata-20261205/logs/test_p2bc_fixes_20261207.log`):
karantina, bozuk JSON, arşine dokunmama, atomik yazma, katalog
sayaçları, v2 öntanımlılar, katalogsuz SystemExit, sha doğrulaması.
Aynı repro, düzeltme sonrası: dosya karantinada, işaretleyici yazılı.

## 2. P2_C_CATALOG_FIX — VERIFIED

**Soru**: Pipeline sembol başarısını dosya VARLIĞINDAN mı sayıyordu?

**Düzeltme** (commit `99fc9f8`, `run_realdata_pipeline.py:40-130`):
- Öntanımlı dizinler v1 (elemeli, dokunulmaz) yerine sürümlü v2:
  `klines_4h_ohlc_v2` / `klines_4h_mark_v2`.
- `eligible_symbols()` fail-closed: `_catalog.json` yok → SystemExit;
  sembol uygun ⇔ katalogda kayıt VAR + dosya sha256'si katalogla
  EŞİŞİYOR + `.EXCLUDED.json` YOK. `present_unverified` ve
  `sha_mismatch` uygun SAYILMAZ + uyarı basılır.
- **482 mekanizması kapatıldı**: Görev C ok=482 sayımının yarım koşu +
  kontrolsüz var-dosya hatası olduğu kanıtlanmıştı; artık mümkün değil.

## 3. P2_A_BEHAVIOR_RECORD — VERIFIED (kayıt; DEĞİŞİKLİK YOK)

`brain_replay.py:344-381` `liquidity_point_in_time`:
- Pencere `for d in sorted(days)[-LIQ_WINDOW_DAYS:]` = son **30
  GÖZLENEN gün-kovası** (takvim penceresi DEĞİL); kısmi günler yuva
  işgal eder ama GEÇERLİ GÜN SAYILMAZ.
- Bu ÜRETİM davranışıdır; talimat gereği DEĞİŞTİRİLMEDİ. Bölünme
  tasarımındaki yapay-bitiş/delist ayrımı bu semantiği esas alır
  (protokol v1 §2.2 ile uyumlu).

## 4. TEST_A_CALIBRATION — VERIFIED (tek atış)

**Eski kusur** (`tests/test_random_entry_calibration_20261206.py:424-503`):
400 aile × i.i.d. Gaussian çekim — varyantlar ARASI bağımlılık ve
paylaşılan-piyasa yapısı KORUNMAMIŞ; iki ayrı yüzdelik bootstrap LCB;
kapıda çoğul-düzeltme YOK. Ölçülen FPR 0,0813 / FWER 0,0650
anti-konservatifti.

**v2 yöntemi** (ön-kayıt commit `7ea36e2` — koşumdan ÖNCE;
`tests/test_family_fwer_calibration_20261207.py`):
- p-değeri = EŞLEŞTİRİLMİŞ random-entry ampirik null:
  p = (1 + #{kontrol ≥ gözlem}) / 5000; gözlem H0 altında 4.999
  kontrolle değişebilir → üstte-tekdüze (exact), keyfi bağımlılıkta
  geçerli.
- DGP: yuva değeri σ·(a·M0 + b·f_t + c·w_s); paylar piyasa 0,30 /
  küme 0,30 / idio 0,40 (a=b=0,5477, c=0,6325); paylaşılan slot
  havuzu (çapraz-varyant bağımlılık); 3'lü kümelenmiş seçim; uygulama
  gürültüsü 0,5 %/işlem; σ_işlem = 16,737 (Görev C).
- Düzeltme: **Holm step-down**, aile α = 0,05 (gevşetilMEDİ; 4
  varyant — Model B ana doğrulayıcı, Model A sensitivity AİLE DIŞI;
  Model A doğrulayıcı yapılırsa 8 karşılaştırma için YENİ kalibrasyon
  gerekir).
- Aşama ayrımı: GELİŞTİRME 5.000 aile (seed 20261207, hüküm YOK) /
  DOĞRULAMA **50.000 aile** (seed 20261208, TEK ATIŞ — PASS hükmü
  yalnız burada).

**Sonuç** (tek atış; log `~/canary-realdata-20261205/logs/
test_family_fwer_calibration_20261207.log`):

| Ölçüm | Değer | Kabul | Hüküm |
|---|---|---|---|
| DOĞRULAMA FWER | **0,0472** | ∈ [0,020; 0,050] | ✓ |
| Wilson %95 | **[0,0454; 0,0491]** | üst ≤ 0,055 | ✓ |
| yarı-genişlik | **0,0019** | ≤ 0,002 | ✓ |
| varyant-başı FPR | 0,0121 | (rapor) | ≈α/4, beklenen |
| GELİŞTİRME FWER | 0,0522 | hüküm YOK | raporlandı |

Eski 0,0813 anti-konservatiflik düzeltildi. **PASS.**

## 5. TEST_B_POWER_VALIDATION — VERIFIED (tek atış)

Aynı karar zinciri (p → Holm); sentetik alternatif δ=+5,0 %/işlem
(BENİMSİNMEDİ; MME/μ_alt DEĞİL), n=102 işlem/varyant (34 küme × 3),
200 aile, seed 20261209:

- Aile-düzeyi güç (≥1 varyant red): **0,9800** ≥ 0,80 ✓
  (Wilson95 [0,9497; 0,9922])
- Varyant-başı Holm gücü: **0,8075** (ikincil; aile düzeltmesi α/4
  eşiğinde çalıştığı için kaçınılmaz düşük — dürüst raporlandı).

Test A geçtiği için Test B geçerlidir. **PASS.**

## 6. VIF_AND_BLOCK_BOOTSTRAP — VERIFIED

- **VIF kuralı** (commit `28737fc`,
  `canary_research/random_entry/talimat_c_sample_size_audit.py`):
  `VIF_used = max(1.0, VIF_raw)` — negatif otokorelasyon toplamı
  (VIF_raw = 0,8687) örneklem ihtiyacını i.i.d. altına İNDİREMEZ;
  anti-konservatif küçültme yasaklandı.
- **Blok-bootstrap BİRİNCİL**: nihai güç/örneklem planlamasının
  birincil yöntemi zaman-blok + kesit bağımlılığı koruyan
  blok-bootstrap simülasyonudur (Politis-White SPB, blok pilot
  değeri 1,346; protokol v1 §5). z-formülü analizi ikincildir.
- v2 senaryo çıktısı (`talimat_c_sample_size_audit_20261207_v2.json`;
  VIF=1,0 ile):

| δ senaryosu | δ (%/işlem) | gerekli n (işlem) | gerekli gün | yıl |
|---|---|---|---|---|
| δ = C2 | 0,4887 | 4.710,6 | 51.736,4 | 141,6 |
| δ = C1 | 0,3023 | 12.310,8 | 135.208,6 | 370,2 |
| δ = MME | 1,5821 | 449,5 | 4.936,4 | 13,5 |

- Eski değer birebir çoğaltıldı (449,5 / 4.288,3 ✓ — formül
  DEĞİŞTİRİLMEDİ): 449,5'in **H0: μ=0**'a göre güçlendirildiği, PASS B
  (LCB ≥ MME) ile matematiksel olarak TUTARSIZ olduğu (δ=μ_alt−MME=0
  → sonsuz n; `mme_mu_alt.py` L199-200 kendi guard'ı) ve C3=C1+C2'nin
  C1'i haddede İKİ KEZ saydığı kanıtlandı (Talimat C §1; commit
  `2eb3e43` raporu). **TÜM senaryolarda INSUFFICIENT_SAMPLE_SIZE.**

## 7. MME_BENCHMARK_METHOD — PROPOSED (benimsenmedi; tasarım)

**Yapı**: `MME = Benchmark Hurdle + C2 + Safety Margin`

- **Benchmark Hurdle** (C1'in yerini alır): stratejinin yenmek
  zorunda olduğu EN İYİ uygulanabilir pasif alternatifin performansı.
  C1 haddede iki kez GİRMEZ; C3=C1+C2 keyfi payı KULLANILMAZ.
- **C2** maliyet belirsizlik rezervi: 0,4887 %/işlem (r2.1 türetimi
  değişmedi; slippage üst +0,12 + funding üst 0,3687).
- **Safety Margin** (rejim/canlı bozulma): **DEĞER ATANMADI**.
  Gerekçe ancak ekonomik kanıtla kurulabilir: (a) canlı-replay
  gerçekleşme farkı dağılımı (mevcut veri YOK), (b) rejim betası
  (Task 10 SHORT β=0,96 — referans), (c) operatör risk toleransı
  (BİLİNMİYOR — uydurulMADI). **Eksik girdi listesi raporlanır;
  tek değer benimsenmez.**

**Benchmark alternatifleri** (aynı metrikte karşılaştırılır — aynı
başlangıç equity E₀ = 3.490 USDT, aynı replay muhasebesi, günlük net
getiri serisi):

| Alternatif | Tanım | Maliyet/sermaye farkı |
|---|---|---|
| Nakit | 0 getiri | işlem maliyeti YOK; sermaye riskte DEĞİL; fonlama YOK |
| BTC-trend | TSMom(180×4h) sinyali YALNIZ BTCUSDT | tek-sembole yoğunlaşma; aynı maliyet modeli |
| ETH-trend | aynı, ETHUSDT | aynı |
| EW buy-hold | point-in-time uygun evrende eşit-ağırlık al-tut | delist düşüşleri gerçek; yeniden dengeleme maliyeti |

**Ön-tanımlı seçim kuralı**: Benchmark Hurdle = dev çekirdeği (dev
semboller × dev dönem) üzerinde en yüksek MEDYAN günlük net getiri
üren alternatifin nokta değeri (günlük equity fraksiyonu biriminde).
LCB varyantı duyarlılık olarak raporlanır. Seçim, koşumdan ÖNCE
bildirilmiş bu kuralla otomatikleşir; sonuç görüldükten sonra
değiştirilemez (r3.2).

**Birim tutarlılığı**: 1,5821 %/işlem GÜNLÜK MME olarak
KULLANILMAZ. Per-işlem bileşenler, gözlenen işlem sıklığında
(trades/day = 0,0721) günlük equity fraksiyonuna çevrilir
(1,5821 %/işlem ↔ 9,78×10⁻⁶/gün). Tüm bileşenler aynı birimde
toplanır; karışık birim toplamı GEÇERSİZ sayılır.

**Kusur beyanı**: Hurdle değerleri henüz HESAPLANMADI (keşif koşusu
yasak); MME sayısal değeri bu nedenle YOK — tasarım tamam, değer
operatör onayı sonrası dev koşusuyla türetilir.

## 8. SIGNAL_LEVEL_EVENT_STUDY_DESIGN — PROPOSED (tasarım; getiri HESAPLANMADI)

**Katman A — sinyal-seviyesi** (birim: aday kararı/sinyal olayı):

1. **Olay tanımı**: `replay_decision_ts` kayıtlı her aday kararı;
   yalnız FILLED girişler ana küme (reddedilenler Katman B'de).
2. **Sonuç değişkeni**: ön-tanımlı ileri ufuklarda net getiri —
   ana ufuk **30 bar (5 gün; medyan hold)**; duyarlılık 10/20/40 bar.
   Strateji çıkış mekanikleri (SL/SAFE/flip) sinyal ve kontrolde
   AYNI uygulanır; aynı maliyet modeli (senaryo sabitleri).
3. **Örtüşen sinyaller**: aynı sembol/zamanda örtüşen sinyaller
   bağımsız DEĞİLDİR → zaman-kümeleri (±H bar içindeki sinyaller tek
   küme); çıkarım **cluster/block bootstrap** ile (Politis-White SPB;
   blok pilot 1,346).
4. **Eşleştirilmiş random-entry kontrol** (her kontrol = tam eşleşik
   replay): sembol (aynı), yön (rastgele simetrik), karar-zaman
   kümesi (aynı decision_ts havuzu), likidite rejimi (aynı karar
   anında donmuş §2.2 kuralını geçen), volatilite rejimi (aynı
   sigma_bar çeyreği), sıklık (küme başına aynı olay sayısı),
   pozisyon çakışması (aynı slot/kapasite kısıtları — kontrol havuzu
   stratejinin işgal edeceği yuvaları kullanır). 4.999 kontrol +
   gözlem = 5.000 (RandomEntryHarness hazır ayarı).
5. **Eksik ileri ufuk**: girişi + H pencere sonunu/delist'i aşan
   sinyaller DIŞLANIR (ön-tanımlı kural; sayı raporlanır; delist
   sansürü sonuçla ilişkili olabileceğinden dahil/hariç duyarlılık
   ikisi de raporlanır — hüküm hariç-tutarlı olan üzerinden).
6. **Test**: varyant başına p = (1+#{kontrol ≥ gözlem})/5000 →
   **Holm**, aile α=0,05 (Test A v2 — §4'te doğrulandı).
7. **Katman A hükmü**: YALNIZ "sinyalin öngörü gücü" — sinyal-pozitif
   ≠ portföy PASS.

## 9. PORTFOLIO_LEVEL_VALIDATION_DESIGN — PROPOSED (tasarım)

**Katman B — portföy-seviyesi** (birim: portföy, günlük):

1. Tam replay: kapasite 2, slot çakışması, sermaye sınırları,
   **reddedilen sinyaller kayıt altında** (reddin kendisi bir
   istatistiktir — raporlanır), günlük net getiri serisi E₀ üzerinde.
2. Kapılar: Task 12 (LCB_net > 0 VE LCB_gross > maliyet üst sınırı;
   DSR ≥ 0,95; PBO < 0,10; Romano-Wolf; etkin N ≥ 30) + EK: matched
   random-entry benchmark'u §8-4 kontrolleriyle üretilmiş olmalı.
3. **Katman dönüşüm kuralları**: sinyal→portföy çoka-birdir (kapasite
   reddi, slot çakışması, bekleme süresi fonlaması, bileşik etki);
   sinyal-pozitif + portföy-negatif = kapasite/maliyet düşürür
   (dürüst rapor); portföy-pozitif + sinyal-negatif = kapasite şansı
   şüphesi → bayraklanır, PASS gerekçesi ZAYIFLATILIR.
4. **Nihai PASS/NO-GO yalnız Katman B + Task 12 kapılarından** verilir
   (protokol r3.6).

## 10. DEV_HOLDOUT_SPLIT_PROPOSAL — PROPOSED_NOT_FROZEN

Script: `canary_research/random_entry/dev_holdout_split_20261207.py`
(commit `28737fc`); çıktı: `~/canary-realdata-20261205/pipeline_full/
dev_holdout_split_manifest_20261207.json` (sha256
`f30a0f0f…35ff30`; 210.730 bayt). Yalnız veri-kapsamı bilgisi
(performans/sinyal OKUNMADI).

**Zaman ekseni**: DEV → 2024-12-31 23:59:59.999 UTC; EMBARGO
2025-01-01→01-31 (31 gün ≥ ileri ufuk 30 bar = 5 gün + tampon; purge
iki yanda); HOLDOUT 2025-02-01 → pencere sonu 2026-12-05. Yapay
bitiş kuralı: last_ts ≥ pencere sonu − 35g → `censored_at_window_end`
(gerçek delist DEĞİL).

**Sembol ekseni**: temel varlık grubu (USDT eki ve 1000 öneki atılır
— 1000CATUSDT ≡ CATUSDT DOĞRULANDI aynı grupta); deterministik atama
sha256("20261207:"+base) ilk 8 heks % 1000 < 700 → dev.

**Sayılar** (930 sembol): dev grubu 650 / holdout grubu 280;
**dev_core = 274 sembol** (dev grup × pre-split; ~1.204.682 bar);
**nihai holdout = 113 sembol** (holdout grup × pre-split × contiguous;
~436.104 bar); DIŞLANAN 540 (519 post-split listelenen + 21
embargo-penceresi listelenen); delikli 18 (holdout DIŞI; dev'de
bayraklı 15); gerçek delist 29 (holdout'ta 5 — survivorship korunmuş).
İkincil hücreler: dev×holdout-dönem 274 sembol; holdout×dev-dönem 116.
Bütünlük: dev∩holdout = ∅; bölünen temel varlık 0. BTC→dev,
ETH→holdout (deterministik; ayarlanMADI).

**İki seçenek**:
- **Seçenek 1**: ayrı holdoutlar — dev×holdout-dönem VE holdout-
  semboller×tam-çizgi. Zayıflık: tam-çizgi okuması sızıntı riski.
- **Seçenek 2 (ÖNERİLEN)**: kesişim nihai holdout — holdout-sembol ×
  holdout-dönem; çapraz hücreler yalnız İKİNCİL doğrulama. Gerekçe:
  nihai holdout, dev analizlerinin dokunduğu (sembol, dönem) uzayının
  tamamının DIŞINDA — yapısal sızıntı önleme.

**Durum**: PROPOSED_NOT_FROZEN — operatör onayı beklenir; holdout
performansı/sinyali HESAPLANMADI ve onaya kadar HESAPLANMAZ.

## 11. SIGNAL_COUNT_STATUS — ÇALIŞTIRILMADI (talimat gereği)

§5 sinyal sayımı, operatör bölünme tasarımını onaylayana kadar
YASAKTIR. Bu raporda sinyal/event sayısı, sinyal-seviyesi getiri,
holdout performansı ÜRETİLMEDİ. Etiket: **NO EVIDENCE (by design)**.

## 12. TWO_PASS_ABANDONMENT_RULE — PROPOSED (r3 TASLAK)

Yeni dosyalar (r1/r2 DEĞİŞMEDİ): `research_intelligence/
protocol_r3_draft_20261207.md` + `.json` (commit `28737fc`).

- **İki-geçiş**: hipotez ailesi başına MAKS 2 keşif geçişi; her
  geçişin kapsamı koşumdan ÖNCE yazılı; 3. geçişle kurtarma YASAK;
  geçiş 1 yalnız dev çekirdeği; nihai holdout keşif geçişlerinde
  ERİŞİLEMEZ (yalnız operatör-onaylı tek-atış doğrulamada).
- **Sonuç-sonrası değiştirilemezler**: MME, μ_alt, δ, aile alfa'sı,
  toleranslar, holdout bölünmesi, eşikler, varyant listesi, pencere,
  örneklem hedefi.
- **Yaklaşım değişikliği = yeni hipotez**: yeni trial kaydı + yeni
  protokol sürümü + sayaç sıfırdan; önceki geçişler nihai
  doğrulamaya SAYILMAZ.
- **Terk**: (1) geçiş 2'de matched random-entry null'undan
  ayrışmama (Holm p > α), (2) hiçbir δ senaryosunda ulaşılabilir
  örneklem yokluğu, (3) yeni bilgi olmadan üçüncü parametre ayarı.
  **INSUFFICIENT ≠ PASS** — yalnız "karar verilemez" hükmü.
- **DondurulMADI**: r3 kuralları dahi operatör onayıyla donar.

## 13. BRANCH_INTEGRITY — VERIFIED

- Dal: `research/integration-20261206` @ `28737fc` (upstream YOK —
  push EDİLMEDİ); `git status` temiz (yalnız önceki oturumun
  izlenmemiş `realdata_tools/logs/` kalıntıları — 2026-12-06
  tarihli, commit'e Dahil EDİLMEDİ).
- Zincir (merge-base `153afb6`): `e0748a7` → `f5d1113` → `6af87fe` →
  `2eb3e43` → `99fc9f8` → `7ea36e2` → `28737fc` (Aşama 2: son üç).
- main@153afb6 DEĞİŞMEDİ; VPS/canlı servisler/veritabanı DOKUNULMADI.
- Önemli diff'ler: `99fc9f8` = P2-B karantina + P2-C katalog
  (`collect_ohlc_mark_20261205.py`, `run_realdata_pipeline.py`,
  `tests/test_p2bc_fixes_20261207.py`); `28737fc` = VIF kuralı +
  bölünme scripti + r3 taslakları (4 dosya, +417/−2).

## 14. LIVE_SAFETY_CONFIRMATION — VERIFIED

- `canary_live.py` DEĞİŞMEDİ; ENTRY_PAUSE/HALT/global authorization/
  grant/yön kilitleri KORUNDU; canlı DB/emir/pozisyon/stop/exit/risk
  DOKUNULMADI.
- Replay motoru işlem/PnL davranışı DEĞİŞMEDİ (yalnız aday KAYNAĞI
  vekille değişebilir — random-entry modülü ayrı).
- **Canlı emir / gerçek para işlemi OLUŞTURULMADI.** Keşif
  performans koşusu YAPILMADI. İzin atlatma/bypass KULLANILMADI.
- Kalibrasyon koşumları sentetiktir (Test A/B) — gerçek veri
  OKUNMADI, canlı başarı kanıtı DEĞİLDİR.

---

## Operatör karar kapıları (rapor sonu — DURULDU)

1. **Bölünme tasarımı** (Seçenek 2 önerisi) — onay/ret.
2. **Test A/B v2 kalibrasyon sonucu** (§4/§5 PASS) — benimseme.
3. **MME metodolojisi** (§7 tasarım; Safety Margin girdileri eksik)
   ve r3 taslağı (§12) — onay/ret.

Bu raporla Aşama 2 tamamlanmıştır; sinyal sayımı (§11) bölünme
onayına kadar yasak kalır.
