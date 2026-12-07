# CANARY Protocol r3 TASLAK — İki-Geçiş/Keşif Kuralı + Terk Kuralı

Durum: **TASLAK r3 — DONDURULMADI.** Tarih: 2026-12-07.
Yetki: operatör talimatı "MME/μ_alt MATEMATİKSEL DÜZELTME, TEST A
KALİBRASYONU VE HOLDOUT TASARIMI" (Talimat C) Aşama 2 §6/§8.
Bu belge `protocol_v1_pointintime_20261206.md` (+ EK r2) üzerinde
YENİ bir taslak katmandır; **r1/r2 dosyaları DEĞİŞTİRİLMEDİ** (bknz.
`.SHA256MANIFEST`). r2'deki tüm kurallar aksi açıkça yazılmadıkça
SÜRER.

---

## r3.1 İki-geçiş kuralı (keşif geçişleri)

1. **Maksimum 2 keşif geçişi** (K1-K3 soru grubu başına). Bir "geçiş" =
   bölünme-onaylı dev verisi üzerinde, ön-tanımlı kapsamla tek
   random-entry/strateji keşif koşumu kümesi.
2. Her geçişin **kapsamı koşumdan ÖNCE yazılı olarak** bu protokole
   amendment olarak eklenir: hipotezler, varyant listesi, eşikler,
   pencere, sembol kümesi, örneklem hedefi, araştırma soruları.
3. **3. geçişle kurtarma YASAK.** Geçiş 2 sonucu olumsuzsa aynı hipotez
   ailesi üzerinde yeni keşif geçişi açılamaz; yol yalnızca r3.3
   (yaklaşım değişikliği) veya r3.4 (terk) olabilir.
4. Geçiş 1 yalnız dev çekirdeği (dev semboller × dev dönem) kullanır.
   **Nihai holdout hücresine (holdout sembol × holdout dönem) keşif
   geçişlerinde ERİŞİM YOKTUR** — yalnız operatör-onaylı nihai
   doğrulamada, tek atışta.

## r3.2 Sonuç sonrası değiştirilemezler

Herhangi bir geçişin SONUCU GÖRÜLDÜKTEN SONRA değiştirilemez:
MME, μ_alt, δ, aile alfa'sı, toleranslar, holdout bölünmesi,
eşikler, varyant listesi, pencere, örneklem hedefi. İhlal edilen
koşunun sonuçları GEÇERSİZ sayılır ve trial registry'de INVALID
etiketi alır.

## r3.3 Yaklaşım değişikliği = yeni hipotez

Strateji/sinyal/eşik yapısında KÖKLÜ değişiklik (yeni giriş mantığı,
yeni filtre ailesi, yeni hedef metrik) **yeni hipotez** sayılır:
- trial registry'de YENİ kayıt (yeni trial_id, üst hipoteze bağı),
- YENİ protokol sürümü (r4…) içinde ön-kayıt,
- keşif geçişi sayacı SIFIRDAN başlar (r3.1'in 2-geçiş limiti yeni
  hipotez ailesi için yeniden geçerli),
- önceki geçişlerin verisi dev kanıt olarak kalır; nihai doğrulamaya
  sayılmaz.

## r3.4 Terk kuralı

Aşağıdaki DURUMLARDAN BİRİ varsa hipotez ailesi TERK EDİLİR:
1. Geçiş 2 sonunda strateji, **eşleştirilmiş random-entry ampirik
   null'undan istatistiksel olarak ayrışmıyorsa** (Holm düzeltilmiş
   p > aile alfa; Test A v2 prosedürü — 2026-12-07 doğrulama FWER
   0,0472, Wilson95 üst 0,0491),
2. öngörülen δ senaryolarının hiçbiri için gerekli örneklem,
   gerçekçi veri penceresinde ULAŞILABİLİR DEĞİLSE (INSUFFICIENT
   sürüyorsa),
3. yeni bilgi olmadan aynı veri üzerinde üçüncü bir parametre
   ayarının gerektiği anlaşılıyorsa.

**INSUFFICIENT ≠ PASS.** Örneklem yetersizliği hiçbir koşulda
"avantaj kanıtlandı" veya "avantaj yok" hükmü VERMEZ; yalnız
"karar verilemez" hükmü verir ve bu, terk gerekçesi #2'yi
besleyebilir.

Terk edilen hipotez ailesi için tek yeniden açılma yolu r3.3 (yeni
bilgi + yeni hipotez kaydı + yeni protokol sürümü).

## r3.5 Aşama 2 tasarımları (referans — hepsi PROPOSED_NOT_ADOPTED)

Bu tasarımlar r3 taslağının EKLERİDİR; operatör onayıyla donar:
- **MME = Benchmark Hurdle + C2 + Safety Margin** metodolojisi
  (Talimat C A2 raporu §MME_BENCHMARK_METHOD): C1 haddede İKİ KEZ
  GİRMEZ (C3=C1+C2 keyfi payı kullanılmaz); benchmark alternatifleri
  aynı başlangıç equity + günlük net getiri metriğinde karşılaştırılır
  (nakit, BTC-trend, ETH-trend, EW buy-hold); seçim kuralı ön-tanımlı;
  1,5821 %/işlem GÜNLÜK MME olarak kullanılmaz.
- **İki katmanlı doğrulama**: Katman A sinyal-seviyesi event-study
  (ileri ufuk, eşleştirilmiş kontrol, cluster/block bootstrap) +
  Katman B portföy-seviyesi (kapasite/slot/sansür). **Sinyal-pozitif
  ≠ portföy PASS** (r3.6).
- **Dev/holdout bölünmesi**: `dev_holdout_split_manifest_20261207.json`
  (Seçenek 2 önerisi — kesişim nihai holdout; PROPOSED_NOT_FROZEN).
- Sinyal sayımı (§5) bölünme onayına kadar YASAKTIR.

## r3.6 Katman ilişkisi kuralı

Katman A (sinyal) yalnız "sinyalin öngörü gücü var mı" sorusunu
yanıtlar. Katman B (portföy) kapasite, slot çakışması, reddedilen
sinyaller ve maliyet muhasebesini ekleyerek "pazarlanabilir getiri"
sorusunu yanıtlar. Nihai PASS/NO-GO hükmü YALNIZ Katman B +
Task 12 kapıları üzerinden verilir; Katman A tek başına PASS
gerekçesi OLAMAZ.

## r3.7 Dondurma durumu

**DONDURULMADI.** r3.1-r3.4 kuralları dahi ancak operatör onayıyla
donar. MME/μ_alt benimsenmemiş, bölünme onaylanmamış, keşif koşusu
başlatılmamış, canlı emir 5 koşul + yazılı onayla KAPALI.
