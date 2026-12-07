# Keşif Geçişi Karar Formülleri — MME Kesinleşmeden Önce Tanım
# (PASS / FAIL / INSUFFICIENT)

Tarih: 2026-12-07. Durum: **PROPOSED — ön-tanım taslağı; dondurma
operatör yazılı onayıyla** (K4 deseni: hash + ayrı commit + OTS).
Amaç: MME (minimum marjinal eşik, %/işlem) henüz UNRESOLVED iken
karar KURALINI şimdi sabitlemek — MME sayısal değeri SONRA girse bile
kuralın koşumdan sonra esnekliğe yer bırakmaması.

## 0. Kapsam (operatör kısıtı — bağlayıcı)

- Karar formülleri **YALNIZ dev_core** hücresi (274 sembol, dönem ≤
  2024-12-31) için tanımlanır.
- **113 sembollük birincil mühürlü holdout VE ikincil mühürlü kümeler
  TAMAMEN MÜHÜRLÜ kalır**: keşif geçişinde OKUNMAZ, hiçbir eşik/
  parametre/istatistik bunlardan türetilmez. Mühür yalnız nihai
  doğrulama aşamasında (r3.1.d) operatör kararıyla açılır.
- Formüller keşif GEÇİŞİ 1 kararına aittir; canlı yetki VERMEZ
  (r3.1.f/5).

## 1. Tahmin edilecek büyüklük (estimand)

```
μ = H1 TSMom(180×4h) flip popülasyonunun, dev_core üzerinde, donmuş
    maliyet-modeli senaryo sabitleriyle hesaplanan İŞLEM-BAŞI BEKLENEN
    NET getirisidir (%/işlem).
```

- Tahminci: μ̂ = keşif geçişi koşumunda değerlendirilebilir işlemlerin
  ortalaması (ileri-ufuk net getiriler; koşum ayrıca operatör onayı).
- Gözlem sayısı: n = koşumdaki değerlendirilebilir işlem sayısı
  (üst sınır: K2 sayımı 31.811 değerlendirilebilir flip).
- Küme yapısı: k = bağımsız gün-blok sayısı tanımı §3'te önceden
  sabitlenir.

## 2. Karar formülleri (MME SİMBOLİK — sayısal değer girmez)

Donmuş varyans formülü (Test B v2 / A2.1 §6 — değiştirilmedi):

```
sd(n, k) = sqrt( σ² · (0,30/k + 0,40/n) + (0,5/√n)² )
σ = 16,737 %/işlem (Görev C V0 etiketiyle)
z₀ = 2,2414   (Holm ilk-adım, α/4 — çoklu varyant bağlamı korunur)
```

Güven sınırları (tek taraflı aile bağlamına göre ilk-adım eşiğiyle):

```
LCB = μ̂ − z₀ · sd(n, k)
UCB = μ̂ + z₀ · sd(n, k)
```

### KARAR KURALLARI (birebir — yorum payı YOK)

```
PASS          ⇔  (LCB > MME)  ∧  (n ≥ n_min)  ∧  (k ≥ k_min)
FAIL          ⇔  (UCB < MME)
INSUFFICIENT  ⇔  (LCB ≤ MME ≤ UCB)  ∨  (n < n_min)  ∨  (k < k_min)
INVALID       ⇔  MME koşumdan SONRA beyan edildiyse ∨ protokol ihlali
                 ∨ veri/motor bütünlük kapısı çöktüyse ∨ herhangi bir
                 girdi hesaplanamadıysa (UNRESOLVED → INVALID, sayı
                 uydurma YASAK)
```

Eylem eşlemesi (r3.1.d + r3.1.f ile birebir):
- **PASS** → yalnız sonraki ARAŞTIRMA aşaması önerisi (geçiş 2 kapsamı
  operatör onayına sunulur; canlı yetki YOK).
- **FAIL** → KANARY hipotez ailesi KAPATILIR (pivot kuralı); aynı
  fingerprint ile yeniden deneme YASAK.
- **INSUFFICIENT** → `INSUFFICIENT_SAMPLE_SIZE` raporlanır; PASS
  SAYILMAZ; otomatik 2./3. geçiş BAŞLATILMAZ (pivot kuralı 4: ilk
  FAIL/INSUFFICIENT → ikinci geçiş otomatik başlatılamaz; §not: madde
  3↔4 çelişkisi denetimde kayıtlı — operatör r3.1'i benimserken
  çelişkiyi gidermelidir).
- **INVALID** → deneme kaydına INVALID işlenir; sonuç SAYILMAZ;
  tekrar ancak operatör kararıyla ve gerekçeyle.

## 3. Parametre tablosu (koşum ÖNCESİ sabitlenecekler)

| Parametre | Değer / tanım | Durum |
|---|---|---|
| σ | 16,737 %/işlem | donmuş (Görev C V0) |
| z₀ | 2,2414 (Holm α/4 ilk-adım) | donmuş |
| sd formülü | Test B v2 (yukarıda) | donmuş |
| **k tanımı** | **ÖNERİ: k_eff = 205** (yıl-detrend ESS; `ess_block_dependency_20261207.py` + JSON hash'le) — duyarlılık: ham 1.580 | **OPERATÖR SEÇİMİ** |
| n_min | ÖNERİ: K2 değerlendirilebilir üst sınırının %80'i = 25.450 | **OPERATÖR SEÇİMİ** |
| k_min | ÖNERİ: 150 (k_eff=205'ün ~%73'ü; koşum içi eksilme payı) | **OPERATÖR SEÇİMİ** |
| **MME** | **UNRESOLVED — sayı ÜRETİLMEZ** | **OPERATÖR KAPISI** |

**k tanımı gerekçesi**: ESS analizi (aynı tarih) gerçek blok
bağımlılığını ölçtü — günlük seri otokorelasyonu yıl-detrend sonrası
ρ(1)=0,64, Σρ̂=3,35 → **k_eff = 1.580/(1+2·3,35) ≈ 205**; ham 1.580
bağımsızlık varsayımı İYİMSERDİR (güç C1 0,1655 → 0,0382; C2
0,4249 → 0,0692). Karar kuralında iyimser k kullanmak, LCB'yi yapay
BÜYÜTÜR (yanlış PASS riski) → k_eff birincil öneridir. Not: Σρ̂ kesimi
lag-14'te durdu ve TÜM ρ pozitifti → k_eff ≤ 205 (bağımlılık en fazla
bu kadar güçlü DEĞİL, en az bu kadar güçlü).

## 4. MME kapısı (sıralama sözleşmesi)

1. **MME koşumdan ÖNCE yazılı beyan edilir** (değer + türetim gerekçesi;
   K3 risk beyanı alanları [min yıllık net getiri / max düşüş / öğrenme
   bütçesi] dolmadan MME resmileşemez — K3 belgesi).
2. Beyan, deneme kaydına `declared_scope_ref` ile işlenir ve hash'lenir.
3. Koşum MME beyanından SONRA başlar; tersi sıra → INVALID (§2).
4. MME benimsenmeden kuralın SAYISAL uygulanması YAPILAMAZ — bu belge
   kuralı sabitler, sayıyı ÜRETMEZ (UNRESOLVED korunur).

## 5. Güç şerhi (yorum, kural değil)

A2 + ESS: 0,80 ilk-adım güce ne ham k (1.580) ne k_eff (205) ile
ulaşılamaz (k=205'te güç C1 0,0382 / C2 0,0692). Bu, formüllerin
mekanik işleyişini ENGELLEMEZ ama her PASS/FAIL/INSUFFICIENT sonucu
**LOW-POWER** etiketiyle taşınır: FAIL kesindir (UCB < MME gücü
zayıf olsa da geçerli bir üst-sınır kanıtıdır); PASS ise düşük güçte
nadir-yanlış pozitif riski taşır ve raporda açıkça belirtilir.
Operatör isterse güç tabanını (ör. 0,50) ayrı bir RET eşiği olarak
ekleyebilir — bu da koşum öncesi sabitlenmelidir (tablo §3'e eklenecek
satır; şimdi değer ÖNERİLMEDİ, operatör kararına bırakıldı).

## 6. Kanıt zinciri

- Donmuş sayım: `signal_count_only_20261207.json` (sha256 `eccc7959…`);
  motor sha256 `6fef8577…`.
- ESS/blok bağımlılığı: `ess_block_dependency_20261207.py` +
  `ess_block_dependency_20261207.json` (aynı tarih; yeniden üretim
  kapısı 31.857/1.580 birebir).
- Test B analitiği: Aşama 2.1 §6 + `testb_power_realistic_20261207.py`.
- Protokol çerçevesi: r3.1.d (eylemler), r3.1.f (pivot; §not çelişki
  kaydı), r3.1.c (deneme kaydı alanları).
- MME/SM kuralı: `mme_safety_margin_rule_20261207.md` (K3).

**PROPOSED — dondurma operatör onayıyla; bu belge tek başına hiçbir
koşumu yetkilendirmez.**
