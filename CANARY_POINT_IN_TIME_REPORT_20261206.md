# CANARY — POINT-IN-TIME EVREN DÜZELTMESİ + PROTOCOL V1 — NİHAİ RAPOR

Tarih: 2026-12-06 · Yetki: "SINIRLI UYGULAMA YETKİSİ" (13 bölüm)
Dal: `fix/point-in-time-universe-20261206` (temel `f86b6fc`) ·
Commit'ler: `7f436bb` (evren düzeltmesi) → `e38af96` (cross_check
düzeltmesi) → `2d618bd` (protokol taslağı) · Push/merge YOK

---

## §1 — Mevcut çalışmanın korunumu — VERIFIED

- `fix/loss-root-causes-20261205` HEAD `f86b6fc` DOKUNULMADI (yalnız
  okundu); C1-C5 commit'leri değişmedi. 5 mevcut worktree korundu; yeni
  worktree `/home/reisfurkan/canary-pointintime-20261206` ayrı dizinde.
- Temel seçimi `f86b6fc` (main DEĞİL): C5'in OHLC/mark toplayıcı
  altyapısı ve C1-C3 replay semantiği bu düzeltmenin ön koşulu;
  `main@153afb6` olduğu gibi duruyor.
- Veri dizinleri (`klines_4h` 517, `klines_4h_ohlc` 182+335, 
  `klines_4h_mark` 512+5) DEĞİŞTİRİLMEDİ; yeni toplama ayrı sürümlü
  dizine (`klines_4h_ohlc_v2`) yapıldı. Görev C artefaktları
  (`pipeline_full/`, DB'ler, manifestler) salt-okunur korundu.

## §2 — CostGate manuel mutabakat — VERIFIED (ARŞİVLENDİ)

`BR1782057600000:LABUSDT:1` (V0, LONG SL_EXIT, 57 bar): GROSS/SLIP/
FEE/FUNDING/NET operatör formülüyle bağımsız elle hesaplandı — tüm
bileşenler doğrulandı (funding 57 satır ham kline verisinden BİREBİR);
tek fark 1,22e-07 USDT ikinci-derece slippage-bacak değerlemesi
(açıklandı). net_getiri −18,893 %. Belge:
`~/canary-realdata-20261205/MANUAL_RECONCILIATION_COSTGATE_20261206.md`.
CostGate testleri #5-#8 yeniden KOŞULMADI/değiştirilMEDI. Yeni
test/replay KOŞULMADI (talimat gereği mevcut artefakt kullanıldı).

## §3 — Koleksiyon katmanı elemesinin kaldırılması — UYGULANDI

`research_intelligence/realdata_tools/collect_ohlc_mark_20261205.py`:
qv24h elemesi VE MIN_HISTORY_BARS=410 evren şartı KALDIRILDI; yalnız
YAPISAL ihlal eler. Yetersiz geçmiş katalogda `warmup_ready` bayrağı
(koleksiyon evreni ≠ aday-hazır evren). Not: talimatta adı geçen
`collect_klines.py` repoda İZLENMİYOR (yalnız araştırma kopyası;
çıktısı `klines_4h` DOKUNULMAZ close-only seti) — değişiklik AKTİF
toplayıcıya uygulandı, bu eşleme raporla belgelendi.

## §4 — Point-in-time likidite kuralı — UYGULANDI (DONDURULMUŞ)

`brain_replay.py`: `liquidity_point_in_time` — son ≤30 tamamlanmış UTC
günü; gün = 6 KAPANMIŞ 4h barın qv toplamı (eksik gün SAYILMAZ); ≥7
geçerli gözlem gerekir (yoksa fail-closed qv=0 → kapı RED, sembol
evrende KALIR); ölçüm = medyan; eşik 5M (üretim kapısında, değişmedi);
uygulama YALNIZ replay karar anında. Eşikler sonuçlar görüldükten sonra
değiştirilemez.

## §5 — Look-ahead kayıtları — UYGULANDI

Yeni additif tablo `replay_decision_ts`: her aday kararı için
decision_now_ms / entry_bar_ts+entry_now_ms (yalnız FILLED) /
feature_latest_closed_bar_ts / liquidity_window_end_ts / n_obs /
medyan. Testlerde değişmezler doğrulandı (window_end < karar anı).

## §6 — Delist araştırması (Binance Public Data) — VERIFIED (rapor-only)

- `data.binance.vision` futures/um/monthly: **935 USDT uçlu sembol**;
  üç aylık vadeli sözleşmeler ayrıştırıldı; güncel TRADING (bugün 522)
  dışında **413 delist/settled aday**, TÜMÜNÜN ilk/son aylık kline
  dosyası bulundu (0 hata). Delist semboller için 4h sözleşme klines +
  4h mark klines + fundingRate arşivleri de MEVCUT.
- Doğrulama penceresi (2025-05-19 → 2026-09-09) ile kesişen delist:
  **389** (388'inin son arşiv ayı 2026-11 — Kasım 2026 toplu delist
  göstergesi; kanıt dosya varlığı, kesin listeleme/delist tarihi DEĞİL).
- 389 sembol İNDİRİLMEDİ (yetki araştırmayla sınırlıydı; indirme =
  ayrı operatör kararı). `SURVIVORSHIP_BIAS_POSSIBLE_OPTIMISTIC`
  korundu; 517'lik set "tam tarihsel evren" DEĞİL.
- Kanıtlar: `~/canary-realdata-20261205/archive_usdt_symbols.json`,
  `archive_delist_usdt.json`.

## §7 — Veri koruma + v2 toplama — VERIFIED

- Mevcut dosyalar/manifestler silinmedi/ezilmedi; 182 doğrulanmış OHLC
  v2'ye KOPYALANDI (yeniden indirme YOK; atlamalar yeniden doğrulamalı).
- Eksik 335 sembol YENİ sürümlü dizine indirildi:
  `klines_4h_ohlc_v2` = **517 sembol, 0 yapısal eleme, 0 fetch hatası**;
  warm-up dışı 2 (CTUSDT 398 bar, PREDICTUSDT 253 bar — katalogda
  KALIYOR). Katalog: dosya başına bar sayısı/ilk-son ts/sha256/warm-up
  (`_catalog.json`).
- Mark YENİDEN İNDİRİLMEDİ (mevcut 512 doğrulanmış dosya yeniden
  kullanılıyor). Çapraz hizalama (v2 ↔ mevcut mark): tam=86,
  partial=426 (K3 PARTIAL semantiği değişmedi), mark eksik 5 sembol
  ayrı kaydedildi: BNTUSDT, CTUSDT, OGUSDT, PREDICTUSDT, RIFUSDT.
  Rapor: `~/canary-realdata-20261205/logs/cross_alignment_v2_20261206.json`.
- Var-dosya atlama artık DOĞRULAMALI (Görev C ok=482 sayım hatası sınıfı
  kapatıldı); ilk `cp` sırasında yanlışlıkla kopyalanan 335 eski
  `.EXCLUDED.json` işareti v2'den temizlendi (eski dizinde duruyor).

## §8 — Eski 482-sembol sonucu — MUHAFIZA

Görev C ok=482 sayımının BOZUK olduğu (önceki denetim kanıtı) bu
çalışmada da DEĞİŞMEDİ; eski 482-evreni ile yeni v2/point-in-time
evreni DOĞRUDAN KARŞILAŞTIRILMADI; eski sonuç edge varlığı/yokluğunun
kanıtı olarak SUNULMADI; eski veri/artefaktlar korundu.

## §9 — Protocol v1 — TASLAK (dondurma TUTULDU)

`research_intelligence/protocol_v1_pointintime_20261206.{md,json}` +
SHA256 manifesto. Sayısal girdiler kaynaklı: pilot (Görev C V0: n=12,
net −12,398 %/işlem, σ=16,737 %, maliyet medyan 0,323 %), benchmark
μ₀≈−0,32 %/işlem (mekanik), PW blok uzunluğu pilotu 1,346, z=1,645.
**MME (öneri 0,323 %/işlem) ve μ_alt (adaylar 0,5/1,0) BENİMSENMEDİ**:
güç analizi uyuşmazlığı — μ_alt=1,0 % için N≈1732 gerekirken mevcut
pencere varyant başına 10-16 işlem üretiyor (fark ~2 mertebе).
→ RESMİ DONDURMA TUTULDU, keşif koşusu BAŞLATILMADI (talimat gereği).

## §10 — Test sınırları — ŞEFFAF DÖKÜM

Tam paket YENİDEN KOŞULMADI; yalnız dar test dosyası
`tests/test_point_in_time_liquidity_20261206.py` (12 test):
- Koşu-1: 4 geçti / 8 FAIL — test VERİ KURUCUSU hatası (quote-volume
  yanlış satır indeksinde; fark tam close=100 çarpanı; motor-düzeyi
  test doğru biçimli veriyle GEÇTİ).
- Koşu-2: 11 geçti / 1 FAIL — test BEKLENTİ aritmetiği hatası
  (30-gün pencere dolmadığında mevcut gözlemler kullanılır — uygulama
  §4 kuralına DOĞRU davranıyordu).
- Koşu-3: **12/12 GEÇTİ**.
İki düzeltme de TEST DOSYASINDA; uygulama kodu koşular arasında
DEĞİŞMEDİ. Bilinen 11 önceden-var suit başarısızlığı GİZLENMEDİ,
yeniden koşulmadı, durumu değişmedi. Nokta: eski replay testlerinden
LATE-sembollü beklentiler yeni kuralla (listelenme sonrası ~7 tam gün
likidite gecikmesi — KASITLI davranış) etkilenebilir; bunlar
koşulmadı, operatör bilgisine sunuldu.

## §11 — Commit ve dondurma — UYGULANDI (sınırlarla)

3 anlamlı commit (7f436bb / e38af96 / 2d618bd); push YOK; tag YOK.
İmza: gpg yapılandırılmış anahtar YOK → imzasız commit (INSUFFICIENT).
OpenTimestamps kurulu DEĞİL → OTS kanıtı YOK (INSUFFICIENT). SHA256
manifesto mevcut. Protokol DRAFT olarak teslim edildi (MME/μ_alt
benimsenmeden resmi dondurma yapılmaz — talimat §11).

## §12 — Keşif koşusu — DEĞERLENDİRİLDİ, BAŞLATILMADI

Mevcut ReplayEngine rastgele-girişi KOD DEĞİŞİKLİĞİ OLMADAN
KOŞAMAZ (girişler beyin aday kaynağından tüketilir). Kod EKLENMEDİ;
teknik öneri protokol §9'da (eşleştirilmiş rastgele aday kaynağı,
motor/çıkış/maliyet/risk zinciri değişmez). MME/μ_alt dondurulmadan
koşu başlatılmayacak; başlasa bile sonuçlar DEVELOPMENT/EXPLORATORY.

## §13 — Canlı güvenlik sınırları — TEYİT

`main@153afb6` değişmedi. VPS erişilmedi. Canlı servis ve DB
değişmedi. ENTRY_PAUSE ON kaldı. Global authorization OFF kaldı. Grant
verilmedi. HALT, yön kilitleri ve risk parametreleri değişmedi.
`canary_live.py` değişmedi (git kanıtlı). Push, merge, deploy ve
restart YAPILMADI.

---

## Özet karar

| Madde | Durum |
|---|---|
| Manuel CostGate mutabakatı | VERIFIED (arşivlendi) |
| Point-in-time evren düzeltmesi | UYGULANDI (12/12 dar test) |
| v2 veri (335 eksik sembol) | TOPLANDI (517/0/0; katalog+sha256) |
| Delist araştırması | VERIFIED (413 delist; 389 pencereyle kesişiyor; indirilmedi) |
| Protocol v1 | TASLAK — MME/μ_alt BENİMSENMEDİ, dondurma TUTULDU |
| Keşif koşusu | BAŞLATILMADI (bloklu: MME/μ_alt + motor yeteneği) |
| Canlı/merge/push | DOKUNULMADI |

**DUR — operatör kararları:** (1) MME/μ_alt benimsenmesi + pencere
tasarımı (§6 uyuşmazlığı), (2) 389 delist sembolün arşivden indirilmesi,
(3) 5 sembolün mark verisinin toplanması, (4) dalın merge kararı.
