# CANARY AŞAMA 7 — KÂR REALİZASYONU / ÇIKIŞ ARAŞTIRMASI CHECKPOINT (2026-12-10)

Etiketler: **VERIFIED** (kod+test kanıtlı) / **INSUFFICIENT** /
**NOT PROVEN**. Tüm çalışma YEREL ve ÇEVRİMDIŞI: VPS/canlı hesap/emir/
DB'ye DOKUNULMADI; **canlı çıkış politikası, brain_exit_policy, stop-loss
ve risk ayarları DEĞİŞMEDİ**; push/merge/deploy YAPILMADI.

## 0. Sonuç özeti

**EXIT_EDGE_NOT_PROVEN — ve daha güçlüsü: test edilen 22 çıkış katmanının
HİÇBİRİ mevcut H1 reversal tabanını İYİLEŞTİRMİYOR; dördü istatistiksel
olarak ZARARLI kanıtlandı.** Canlıya bağlanacak doğrulanmış model YOK
türüünden — OFF/SHADOW üretim modülü yazılmadı (talimat: "doğrulanmış
model varsa hazırla" — yok). Mevcut çıkış mimarisi (4h reversal +
risk-katmanı stopları) bu veri üzerinde test edilen tüm alternatiflerden
iyidir; DEĞİŞTİRİLMEMESİ yönünde pozitif kanıt.

## 1. Kod gerçekliği yeniden doğrulaması — VERIFIED

Talimatın "yalnız isim taramasıyla karar verme" uyarısına uygun olarak
kod yolları okundu:

- `auto_trader.py:59-61` — `STOP_LOSS_PCT=0.03`, `TAKE_PROFIT_PCT=0.05`,
  `TIME_LIMIT_SEC=14400` sabitleri VAR; ancak `build_executor_config`
  (auto_trader.py:308+) `triple_barrier_config` içinde DÖRDÜ de `None`
  yapar — Hummingbot kendi SL/TP/time/trailing kapanışı KOYAMAZ;
  create_executor'a geçilen tp/time-limit değerleri imza uyumu için
  kabul edilir ve YOK SAYILIR (docstring'te açıkça belgeli). Tek SL
  yetkilisi borsa reduceOnly STOP_MARKET algo emridir.
- `close_coordinator.py:132-135` — `request_take_profit` /
  `request_time_limit` YALNIZ arayüz; üretim kodu ÇAĞIRMAZ ("future
  increment" olarak belgeli).
- `canary_live.py` canlı döngüsünde TP/trailing/time-limit TETİK YOK
  (satır 115 yorum: "trailing/TP ICAT EDILMEZ"). Çıkış yolları:
  `risk_tick` (stop/SAFE_EXIT/HALT korumaları), `_brain_h1_target_exit_tick`
  → `_quality_target_exits` (RISK_AND_H1 onaylı H1 hedef-yön çıkışı —
  kalibrasyon semantiği AYNEN, yeni eşik YOK).
- H1 reversal çıkışı kâr garantili TP DEĞİLDİR (kârda/zararda kapatır) —
  araştırma bunu doğruladı: taban WR %27-29, PF 1.06 (OOS) — trend-
  takip profili, kazananları koşuya bırakır.

**Sonuç: gerçek otomatik TP/trailing/partial trigger YOK (önceki
incelemeyle uyumlu); mevcut yapı bilinçli tasarım.**

## 2. Araştırma tasarımı (ÖN-KAYITLI) — VERIFIED

`canary_research/exit_models/research_exit_models_20261210.py` +
`collect_15m_ohlcv_20261210.py` (veri toplayıcı):

- **Veri**: 8 donmuş sembol × 15m TAM OHLCV, 2022-01-01..2026-12-10,
  **1.385.620 bar** (Binance fapi/v1/klines PUBLIC, API key YOK; ağırlık
  tavanı 2000 + soğuma; repo dışı `tf-calibration-20261210/exit_data/`).
  Mum-içi high/low — TP/iz/MAE/MFE için şart (eski kalibrasyon verisi
  yalnız close saklıyordu). 15m seriler tekdüze (gap kanıtlı, assert).
- **Giriş akışı (sabit)**: H1 donmuş sinyal — 4h TSMOM L=180 flip;
  doluş sonraki 15m mum açılışı. Tüm varyantlarda GİRİŞ ÖZDEŞ (eşlenik
  istatistik önkoşulu).
- **Taban çıkış**: 4h reversal (mevcut üretim H1 semantiği). Katmanlar
  TABANA EKLEMELİ (en erken tetik kazanır) — H1 reversal KALDIRILMAZ.
- **Maliyet**: taker 0,05% + kayma 0,03%/taraf + fonlama 0,005%/4h
  (tf-consensus kalibrasyonuyla birebir).
- **22 varyant** (ön-kayıtlı ızgaralar): sabit TP {2,4,6,8}%; ATR iz
  süren {2,3,4,5}×ATR15(96); kısmi kâr {(+2%,50%),(+4%,50%)}; başabaş
  {+1,+2,+3}%; kalite düşüşü {|mom_t|<0,5;1,0}; süre {3,7,14,30} gün;
  TF-reversal {1h, 15m+1h, 15m} (ARAŞTIRMA — operatör üçlü kuralı exit'e
  uzatılmış SAYILMAZ).
- **Köşümser kurallar**: aynı mumda TP+stop → STOP önce; gap doluşları
  açılıştan; iz mesafesi giriş ATR'sinde sabit; kısmi sonrası fonlama
  tam notional üzerinden.
- **Bölünme**: train ≤2023 (seçim) → val 2024 → OOS 2025+ tek atış.
  Seçim: aile içi train Sharpe MAKS (≥25 işlem). Çoklu-test boyutu:
  22 varyant + taban — TÜM OOS sonuçları raporlanır.
- **İstatistik**: eşlenik bootstrap (aynı girişlerde varyant−taban işlem
  neti; 2000 örnekleim, tohum 20261210) + iki duyarlılık: (a) katman
  çıkışlarına ekstra 0,03% aleyhte kayma stresi, (b) üretim yeniden-giriş
  semantiği (beyin her 4h barda yeniden sinyal üretir — flip-only tasarımın
  "çık sonrası düz kal" yapaylığı kaldırılır).

## 3. Araştırma sürecinde bulunan ve düzeltilen iki hata — VERIFIED

Dürüstlük kaydı: ilk iki koşum GEÇERSİZdi; harness testleri (X1) ilk
hatayı yakaladı:

1. **Look-ahead (P0)**: `j4 = (ts−1)//BAR4` formülü kova ORTASINDAKİ
   (henüz tamamlanMAMış) kovayı döndürüyordu → simülasyon 4h yönünü
   tamamlanmasından 4 saate kadar ÖNCE kullanıyordu. Doğrusu
   `j4 = ts//BAR4 − 1`. Düzeltildi; X1 testi bu sözleşmeyi sabitler.
   (Etki: ilk koşumun şişkin Sharpe'ları — tp=0.02 OOS Sharpe 11.14.)
2. **Fonlama 10× hatası**: `0.0005/16` yazılmıştı (0,05%/4h); doğrusu
   0,005%/4h = `0.00005/16` (15m başına 3,125e-6 — kalibrasyon betiğiyle
   birebir). Düzeltildi.

Geçerli koşumun tabanı bağımsız çapraz-doğrulama geçti: OOS
+58,1%/yıl havuzlanmış (8 sembol birim-notional) ≈ sembol başına
+7,3%/yıl — tf-consensus kalibrasyonunun 4h-only taban OOS sonucu
(+6,9%/yıl) ile TUTARLI.

## 4. Sonuçlar (geçerli koşum) — VERIFIED / NOT PROVEN

Taban (mevcut H1 reversal): train −3,8%/yıl; val +947%/yıl havuz;
**OOS +58,1%/yıl havuz (n=1124, WR %26,9, PF 1,06, ort. tutuş 123h)**.
Long −143% / short +256% (OOS rejim betası — Görev 10 bulgusuyla uyumlu).

**OOS eşlenik fark (varyant − taban), TÜM varyantlar:**

| Aile | Seçilen (train) | OOS toplam fark | %95 CI (işlem başına) | Sonuç |
|---|---|---|---|---|
| sabit TP | tp=6% | −311% | [−0.71, +0.10] | NOT PROVEN (nokta negatif) |
| ATR iz süren | 5×ATR | −440% | [−0.85, +0.03] | NOT PROVEN (nokta negatif) |
| kısmi kâr | +4%/50% | −246% | [−0.46, −0.00] | **ZARARLI (anlamlı)** |
| başabaş | +1% | −313% | [−0.66, +0.08] | NOT PROVEN (nokta negatif) |
| kalite düşüşü | 0,5 | −451% | [−0.89, +0.03] | NOT PROVEN (nokta negatif) |
| süre aşımı | 7 gün | −264% | [−0.61, +0.10] | NOT PROVEN (3 gün ZARARLI: [−0.90, −0.12]) |
| TF-reversal | 15m+1h | −224% | [−0.54, +0.14] | NOT PROVEN (15m ZARARLI: [−0.91, −0.05]) |

- **22/22 varyantın OOS nokta farkı NEGATİF** (−0,12 .. −0,49%/işlem);
  4'ü istatistiksel olarak anlamlı zararlı (kısmi ×2, süre 3g, TF 15m).
- Duyarlılık 1 (kayma stresi): tüm aile birincileri DAHA KÖTÜ.
- Duyarlılık 2 (üretim yeniden-giriş): tüm aile birincileri tabanın
  ALTINDA (tp 84,6% vs 112,6%; diğerleri negatif).
- Çoklu-test uyarısı: 22 CI'da ~1-2 sahte anlamlılık beklenir; anlamlı
  çıkanlar ZARARLI yönünde — iyileşme iddiası YOK.

**Yorum (teknik, trend-takip tutarlı):** taban çıkışı kazananları koşuya
bırakır (WR %27, PF 1.06); TP/iz/kısmi/başabaş katmanları kazananları
erken keserek trend-takip asimetrisini imha eder ve ek maliyet öder.
Kısmi kâr alınması ekstra çıkış maliyeti + kalan yarının eksik getiri
kombinasyonuyla en tutarlı zarar kaynağıdır.

## 5. Kapsam dışı (dürüst etiketler)

- **INSUFFICIENT — partial fill / reject / UNKNOWN**: borsa kitabı
  mekanizması çevrimdışı bar verisiyle modellenemez; kayma stresi (a)
  kısmi telafi olarak sunuldu. Canlı karar GEREKTİRMEZ (aktive edilecek
  model yok).
- **INSUFFICIENT — fonlama işareti/değişkenliği**: düz maliyet
  (kalibrasyonla uyumlu); gerçek fonlama oranı işaret değiştirir.
- Sembol evreni: 8 donmuş kalibrasyon sembolü (majör/alt kırılımı
  raporlandı — alts OOS'ta tabanın tamamını taşıyor). Daha geniş evren
  = sonraki araştırma.
- Rejim kırılımı: long/short, majör/alt, MAE/MFE JSON'da; ayrı
  trend/volatilite tercil analizi seçimde KULLANILMADI (leakage
  riskine karşı yalnız betimleyici).

## 6. Üretim etkisi: YOK (bilinçli)

- Canlı çıkış politikası, `brain_exit_policy`, stop mesafeleri, risk
  ayarları DEĞİŞMEDİ.
- Doğrulanmış model olmadığından OFF/SHADOW üretim modülü YAZILMADI
  (talimatın koşullu gerekliliği karşılanmadı).
- Operatörün "üçlü konsensüs exit'e otomatik uzatılmaz" ihtiyatı
  emprik olarak DESTEKLENDİ: TF-reversal çıkışları zararlı/nötr.
- H1 reversal çıkışı İZİNSİZ DEĞİŞTİRİLMEDİ (katmanlar tasarımda bile
  tabana eklemeliydi).

## 7. Kanıt dosyaları

- `canary_research/exit_models/collect_15m_ohlcv_20261210.py` — toplayıcı
- `canary_research/exit_models/research_exit_models_20261210.py` —
  simülatör + istatistik (ön-kayıtlı)
- `tests/test_exit_research_20261210.py` — 8 harness testi (X1-X7:
  reversal, TP doluş/gap, stop-önce kuralı, flip-once guard, kısmi tek
  kayıt, re-entry, eşlenik fark; **X1 look-ahead sözleşmesini sabitler**)
- `tf-calibration-20261210/exit_data/` — 1.385.620 OHLCV bar (repo dışı)
- `tf-calibration-20261210/exit-research-20261210/exit_research_results_
  20261210.json` — tüm sonuçlar (repo dışı)
- Bu rapor

Push/merge/deploy YOK. Canlı sistem etkilenmedi.
