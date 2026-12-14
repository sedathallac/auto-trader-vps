# CANARY ACADEMIC V2 — PLACEBO/KONTROL KUSUR ONARIM PAKETİ (2026-12-14)

**Durum**: ONARIM UYGULANDI + KOŞUM TAMAMLANDI (2026-12-14 02:41–05:41 UTC, gerçek exit=1) — sonuçlar §3'te
**Mod**: EXPLORATORY / POST-HOC — donmuş prereg'in parçası DEĞİLDİR
**Kapsam**: `CANARY_ACADEMIC_V2_FINAL_ACCEPTANCE_AND_MIGRATION_20261214.md`
bölüm A.1'de teşhis edilen kontrol-tasarım kusurlarının onarımı; donmuş
pipeline artefaktlarına (ic_results.db, features.db, placebo.py, features.py,
ic_analysis.py) HİÇBİR YAZMA YAPILMADI.

---

## 1. Kusur envanteri (tam tarama)

| # | Kusur | Bulgunun kaynağı | Durum |
|---|-------|------------------|-------|
| D1 | Negatif kontrol `SHIFT_NEG=6 bar=24s` = tam H1D etiket penceresi; `forward_shift` "gelecekten okuma" yapar → kaydırılmış sinyal realized getiriyi İÇERİR → bilgi taşıyan her faktörde mekanik anlamlılık (t=+4,4…+325,3). Kontrol NEGATİF değil POSİTİF. | placebo_results.negative_shift 28/28 FAIL + forward_shift gövdesi (satır 184-195) | **ONARILDI (v2)** — R3 ayrık-pencere kaydırması Δ=32 gün; içerme mekanik olarak imkânsız; betimsel (kalıcılık-aracılı ötümleme meşru olabilir) |
| D2 | Blok placebo sembol İÇİ dairesel rotasyon → kalıcı kesitsel karakteristiklerde değerler neredeyse değişmez → null oluşmaz → exceedance 200/200 (fwer=1,000 tautolojik). | placebo_results.block_placebo 27/28 FAIL | **ONARILDI (v2)** — R1 sembol-takası: 30 günlük blok içinde faktör DEĞERLERİ rastgele başka sembollere atanır; değer↔etiket eşleşmesi kırılır, seri otokorelasyonu + blok yapısı korunur; eşik prereg ile aynı (fwer ≤ 0,07, B=200) |
| D3 | Zaman sözleşmesi (bad_ts/bad_fund) donmuş kodda HESAPLANIR ama HİÇBİR YERE YAZILMAZ (ölü hesap; satır 295-306). | placebo.py gövdesi | **ONARILDI (v2)** — R4: değerler placebo_v2.db'ye yazılır (donmuş kodda elle doğrulandı: 0/0) |
| D4 | ic_analysis `_fm_at_ts` kontrol Gram'ı tekil olduğunda kesiti SESSİZCE atlar (pivot<1e-12 → None); fm_spanning 6360/6360 kesit atıldı, hiçbir muhasebe kaydı yok. | ic_analysis.py satır 233-278 | **ONARILDI (ayrı araç)** — fm_spanning_v2.py iki-aşamalı FM (β aşaması Gram tekilliğini kaldırır): 0 tekil kesit, 6270/6360 kullanılan, muhasebe tutarlı; EXPLORATORY |
| D5 | CMKT kesitte yaklaşık sabit (kesit EW getirisi zaten tekil yönlü) → kontrol Gram'ı D4'te tekil → fm_spanning=0 satır. Kök neden D4'ün altında. | fm_diag | **ONARILDI (D4 ile aynı)** — iki-aşamalı tasarımda MKT proxy'si β aşamasında ayrıştırılır |
| D6 | classify_factors.py C7 sorgusu global okunuyordu (satır bazında değil) → C7 kararı tüm faktörlere aynı yansıyabilirdi. | classify_factors.py | **ONARILDI (okuyucu)** — sorgu satır-bazlı düzeltildi; sınıflandırma yeniden koşuldu (SUPPORTED 0/28 değişmedi) |
| D7 | Donmuş placebo exit code her durumda 0 (FAIL listesi yalnız print). | placebo.py main | **ONARILDI (v2)** — R5: herhangi bir kapı FAIL ise exit 1 |
| D8 | `_boot_pval` add-one konvansiyonu (p=0 mümkün değil; muhafazakâr yön). | placebo.py | **BELGELENDİ, DOKUNULMADI** — muhafazakâr yönde hata; prereg eşiği değişmez |

**Önemli sınır**: D1/D2 CONTROL DESIGN kusurlarıdır — üretim PIT
hizalamasının sızintılı olduğunu KANITLAMAZ. Kanarya/PIT/zaman sözleşmeleri
PASS; baseline t≈−5…−9 vs mekanik +48…+325 ayrımı bu okumayı destekler.

## 2. Onarım teslimatı: `placebo_v2.py`

`~/canary-academic-20261212/placebo_v2.py` (araştırma kopyası dizini; donmuş
repo yollarına yazılmaz). Çıktı: `placebo_v2.db` (ayrı; ic_results.db'ye
yazma YOK). Deterministik (tohum zlib.crc32). Kapılar:

| Kapı | Test | Kriter |
|------|------|--------|
| G-kanarya | sözleşme dedektörü (FAKE_FUTURE REJECT + 28 faktör ACCEPT) | kabul |
| G-zaman | feat ts > signal_end YOK + funding pencere dışı YOK | 0/0 |
| G-pit | feat kayıtları segment bars aralığı içinde | 0 |
| G-sızıntı | ÜÇ-KOŞU kesme testi: (a) tam geçmiş+tam girdi, (b) ts'e kadar bar+tam girdi, (c) ts'e kadar bar+ts'te kesik girdi; (b)≠(c)=harici-girdi sızması, (a)≠(b)=bar-geçmişi sızması | 0 fark |
| G-placebo | R1 sembol-takas blok placebo | fwer ≤ 0,07 (B=200) |

R3 ayrık kaydırma (Δ=32 gün) BETİRİMLER rapor edilir, kapı DEĞİLDİR —
kalıcı karakteristiklerde anlamlı t, ötümleme (kalıcılık × gerçek etki)
aracılığıyla meşru olabilir; donmuş tasarımın aksine içerme imkânsızdır.

Duman testi (2026-12-14, `smoke_truncation.log`): 1000BONKUSDT, 2 nokta —
`leak_ext=[] leak_bars=[] repro=[]` (üretim değerleriyle birebir
yeniden-üretim dahil). Makine doğrulandı.

## 3. Sonuçlar (koşum tamamlandı — 2026-12-14)

**Koşum**: `placebo_v2.py` tam batarya, başlangıç 2026-12-14 02:41:23 UTC
(DB meta), bitiş 05:41 UTC (log/db zaman damgası); toplam ~3s. Gerçek exit
code: **1** (R5 kuralı: herhangi bir kapı FAIL → 1; `sys.exit(1 if f else
0)`, fails listesi dolu). Kayıtlar: `placebo_v2.db` (ayrı DB) +
`placebo_v2.log`. Donmuş pipeline artefaktlarına yazma YOK (ic_results.db
mtime değişmedi).

### Kapı sonuçları

| Kapı | Sonuç | Kanıt |
|------|-------|-------|
| G-kanarya | **PASS** | FAKE_FUTURE=REJECT, 28 faktör ACCEPT |
| G-zaman | **PASS** | feat ts>signal_end: 0; funding pencere dışı: 0 (R4: artık DB'ye YAZILIYOR) |
| G-pit | **PASS** | feat kayıtları segment bars aralığı dışında: 0 |
| G-sızıntı (R2 üç-koşu kesme testi) | **PASS** | 72 (seg,ts) × 32 kolon = **2304 karşılaştırma; harici-girdi sızması 0; bar-geçmişi sızması 0; üretimden sapma 0** (2229s) |
| G-placebo (R1 sembol-takas) | **FAIL — 28/28 faktör** | fwer 0,090–0,205 (eşik ≤0,07); bkz. ayrıntı aşağıda |
| R3 ayrık kaydırma (betimsel) | raporlandı | t=−5,15…+3,99; kapı DEĞİL |

**Genel karar: RED** (G-placebo kritik FAIL; R5 exit=1).

### R2 — asıl onarım hedefi: TEMİZ

Üretim faktör motoru (`features._segment_features`) örneklenen her
(seg,ts) noktasında üç koşumda (tam geçmiş / ts'e kadar bar / ts'te kesik
harici girdi) **birebir aynı değeri** üretti ve üretim feat değeriyle
özdeş kaldı: 2304/2304. Donmuş pipeline'ın PIT hizalamasında veri-düzeyi
sızıntı YOK; yeniden-üretilebilirlik sapması YOK. D1/D2 kusurlarının
"kontrol-tasarım" kusurları olduğu (üretim sızması olmadığı) böylece
veri-düzeyinde doğrulandı.

### R1 — sembol-takas placebo: 28/28 FAIL (fwer 0,090–0,205)

| Özet | Değer |
|------|-------|
| B | 200 (deterministik, zlib.crc32 tohum) |
| \|t\|>1,645 oranı — min | 0,090 (C5) |
| \|t\|>1,645 oranı — medyan | 0,135 |
| \|t\|>1,645 oranı — maks | 0,205 (C6) |
| Eşik | ≤ 0,07 → 28/28 FAIL |

**Kalibrasyon notu (EXPLORATORY gözlem; hiçbir eşik değiştirilmedi):**
istatistiğin nominal büyüklüğüyle eşik uyumsuzdur — N(0,1) null altında
P(\|t\|>1,645)=0,10; eşik 0,07'nin geçilebilmesi null t'nin N(0,1)'den
*dar* olmasını gerektirir. Yani ideal kalibre edilmiş null dahi bu eşiği
geçemez; gözlenen 0,09–0,135 bandındaki faktörlerin çoğu nominal 0,10'a
yakın (B4 0,095, F3 0,100, C5 0,090), C6 (0,205) ise ~5 SE üzerinde
gerçek aşırı-dağılım gösterir. Bu, **donmuş eşik tanımının** bir özelliği
olup veriye değil kriter tanımına aittir; V3 preregi (§5 G-placebo) aynı
eşikle dondurulmuştur — değişiklik operatör kararıdır (prereg §11: her
değişiklik = iptal + yeniden kayıt).

### R3 — ayrık-pencere kaydırma (Δ=32 gün, BETİRİMSEL)

28 faktör t-değerleri: −5,15 (C6) ile +3,99 (B4) arasında; n=4548. Etiket
penceresi [t, t+1g] ile bilgi penceresi [t+2g, t+32g] ayrık olduğundan
içerme mekanik olarak imkânsız; anlamlı t'ler kalıcılık-aracılı ötümleme
ile uyumlu (prereg V3 §5'te önceden sabitlenen yorum kuralı). Kapı DEĞİL.

### Sonuçların anlamı (sınırlar dahil)

1. **V2 RESEARCH_ACCEPTANCE RED değişmez.** R1 düzeltilmiş placebo da
   FAIL: sembol-takası null'unda bile anlamlılık oranı eşiğin üzerinde.
   SUPPORTED faktör YOK (0/28). Post-hoc onarım sonuçları confirmatory
   statü taşımaz (§4).
2. **PIT/veri bütünlüğü temiz çıktı** — R2'nin sıfır-sapma sonucu, V2
   döngüsündeki RED'in kök nedeninin *veri sızıntısı değil*, sinyal
   kanıtı eksikliği/kontrol tasarımı olduğunu gösterir.
3. **Canlı etkisi**: PLACEBO_V2 = FAIL → V2 canlı ENTRY yetkisi YOK
   (BÖLÜM F'de adaptör fail-closed UNAVAILABLE olarak kalır); replay
   kapalı; STRATEGY_NO_GO sürer.

## 4. Kalan engeller ve operatör kararları (kanıt-durumu)

Onarılamayan (onarılmaması gereken) engeller — bunlar KANIT-DURUMU
kararlarıdır, kod kusuru değildir:

1. **Post-hoc kanıt durumu**: fm_spanning_v2 + placebo_v2 sonuçları,
   donmuş prereg'in confirmatory çerçevesinin DIŞINDADIR (sonradan
   geliştirilmiş düzeltmeler). "Mevcut veri üzerinde sonradan geliştirilmiş
   modeli confirmatory sonuç gibi sunma" (operatör talimatı) gereği
   SUPPORTED ilan edilemez.
2. **Yanmış OOS**: P_VAL_END sonrası veri, geliştirme sırasında tekrar
   tekrar incelendi (Görev C, Talimat B-F). Yeni bir confirmatory döngü
   görülmemiş OOS ister.
3. **Donmuş prereg**: prereg eşikleri/süreçleri değiştirmek = operatör
   kapı değişikliği kararı.

**Seçenekler** (operatör):
- **A — Yeni prereg döngüsü**: düzeltilmiş kontrolleri (semptom-takas
  placebo, ayrık negatif kaydırma, iki-aşamalı FM) yeni bir prereg'e
  yazıp görülmemiş OOS penceresinde confirmatory koşum. Temiz ama zaman
  alır (yeni OOS birikimi gerekir).
- **B — Kapı değişikliği**: mevcut kanıtı EXPLORATORY-etiketiyle kabul
  edip V2'yi shadow/canary fazında izlemek. Operatörün açık kararı gerekir.

## 5. Süregiden yükümlülükler (değişmedi)

- replay_run.py ÇALIŞTIRILMADI (kritik FAIL talimatı)
- pos7 ETHFIUSDT + pos8 ONDOUSDT dokunulmaz
- STRATEGY_NO_GO korunur; push/merge/deploy/canlı = operatör kararı
- Donmuş artefaktlara yazma yok; risk limitleri değişmez
