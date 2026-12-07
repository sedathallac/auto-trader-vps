# CANARY Protocol r3.1 TASLAK — r3 Denetim Düzeltmeleri

Durum: **TASLAK r3.1 — DONDURULMADI.** Tarih: 2026-12-07.
Yetki: operatör Aşama 2.1 §6 (r3 satır-satır denetimi + düzeltme).
Bu belge `protocol_r3_draft_20261207.md` üzerinde YENİ bir taslak
katmandır; **r1/r2/r3 orijinalleri DEĞİŞTİRİLMEDİ.** r3'ün
kuralları aksi açıkça yazılmadıkça SÜRER; bu belge yalnız denetimde
bulunan EKSİK/PARTIAL maddeleri düzeltir.

Denetim sonucu (r3 tam metni üzerinden):
- VERIFIED: madde 1 (maks 2 geçiş, r3 L15/L21), madde 9
  (INSUFFICIENT ≠ PASS + otomatik 3. geçiş yok, r3 L61-64/L21-23)
- EKSİK: madde 2 (takvim bitiş tarihi), madde 5 (hipotez
  fingerprint'i), madde 7 (deneme izleme alanları)
- PARTIAL: madde 3 (PASS eylemi yazılı değil), madde 4/10 (isim
  değişikliğiyle yeniden denemeyi önleyen maddi koruma yok),
  madde 6 (her deneme kaydı açık değil), madde 8 (PASS ≠ canlı
  yetki açık değil)

---

## r3.1.a Takvim bitiş tarihi (PROPOSED — operatör onayı beklenir)

r3'te değer YOKTU. Öneri (gerekçeli):

| Kilometre | Önerilen son tarih (UTC) | Gerekçe |
|---|---|---|
| Keşif geçişi 1 başlangıcı | r3 donma + 14 gün | veri/manifest hazırlığı |
| Keşif geçişi 2 sonu | **2027-06-30** | 2 geçiş × ~10 hafta (koşum+rapor+operatör incelemesi) |
| Nihai doğrulama (tek atış) | **2027-08-31** | geçiş 2 kararından sonra ~8 hafta |

Ek gerekçe: veri penceresi sabittir (2026-12-05'e kadar; yeni veri
akmaz) — takvim limiti veri değil DİSİPLİN amaçlıdır. Süre aşılırsa
hipotez ailesi OTOMATİK olarak terk kuralına girer (r3.4); süre
uzatma yalnız operatör onayıyla yeni amendment ile mümkündür.
**PROPOSED — benimsenmedi.**

## r3.1.b Hipotez fingerprint'i (madde 5/4/10 düzeltmesi)

Her hipotez, ön-kayıtta şu kanonik JSON'un sha256'i ile
parmakizlenir:

```
fingerprint = sha256(canonical_json({
  "feature_set":       [özellik listesi + hesap pencereleri],
  "signal_rules":      [giriş/çıkış sinyal kuralları tam tanımı],
  "parameters":        {tüm sayısal parametreler},
  "timeframe":         "4h",
  "universe":          <dev/holdout split manifest sha256>,
  "stop_exit_model":   [SL/SAFE/flip mekanikleri + eşikler],
  "cost_model":        [senaryo sabitleri sürümü],
  "direction_logic":   [long/short karar kuralı]
}))
```

- **İsim/etiket değişikliği fingerprint'i DEĞİŞTİRMEZ.** FAIL/TERK
  edilmiş bir hipotezin fingerprint'iyle (veya yalnız isim
  değişikliğiyle) eşleşen YENİ deneme, trial registry çapraz
  kontrolünde OTOMATİK RED edilir.
- Fingerprint farklıysa bile r3.3 (yaklaşım değişikliği) koşulları
  geçerli: yeni kayıt + yeni protokol sürümü + sayaç sıfırdan +
  BELGELİ yeni bilgi. "Yeni bilgi" olmadan açılan deneme RED edilir.

## r3.1.c Deneme kaydı zorunlu alanları (madde 6/7 düzeltmesi)

HER deneme (keşif geçişi, doğrulama, kalibrasyon/placebo koşumu)
`trial_registry`'ye EKLENİR; kayıt zorunlu alanları:
`trial_id`, `hypothesis_fingerprint` (r3.1.b), `seed`,
`data_manifest_sha256`, `param_hash`, `declared_scope_ref`
(ön-kayıt commit'i), `date_utc`, `result_status`
(PASS/FAIL/INSUFFICIENT/INVALID), `artifact_sha256`.

## r3.1.d PASS / FAIL / INSUFFICIENT eylemleri (madde 3 düzeltmesi)

- **PASS** (nihai doğrulama, Katman B + Task 12 kapıları): YALNIZCA
  sonraki ARAŞTIRMA aşamasına geçiş yetkisi verir (canlı gözlem/
  shadow aşaması önerisi operatöre sunulur). **Canlı işlem yetkisi
  VERMEZ** — canlı emir 5 koşul + yazılı onayla ayrıca ve yalnız
  operatörce açılır (madde 8 düzeltmesi; şartname v2.0).
- **FAIL**: r3.4 terk kuralı yürür; aynı fingerprint ile yeniden
  deneme YASAK (r3.1.b); tek yol r3.3 + belgeli yeni bilgi.
- **INSUFFICIENT**: `INSUFFICIENT_SAMPLE_SIZE` raporlanır; PASS
  SAYILMAZ; otomatik 3. geçiş BAŞLATILMAZ; split düzeltme hakkı
  yalnız tek seferlik kural çerçevesinde (`one_time_split_
  adjustment_rule_20261207.md`); düzeltme sonrası da yetersizse
  ÜÇÜNCÜ split değişikliği YAPILMAZ.

## r3.1.e Dondurma durumu

**DONDURULMADI.** Bu düzeltmeler dahi operatör onayıyla donar.
Keşif koşusu başlatılmamıştır; canlı emir KAPALIDIR.
