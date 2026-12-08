# C4 BAĞIMSIZ YÜRÜTME (EXECUTION) DENETİMİ — Talimat E §7

- **Yetki:** MASTER TALİMAT E §7 (2026-12-07) — üretim hazırlık kapatma programı
- **Tarih:** 2026-12-08
- **Ortam:** worktree `canary-pointintime-20261206`, dal `release/canary-live-readiness-20261207`
- **Sınıflandırma: VERIFIED** (2 davranış gözlemi raporlu; kod DEĞİŞİKLİĞİ YOK — §0/§3 talimat kapsamı dışı)

## 1. Kapsam ve Yöntem

C4, emir yuvarlaması ve borsa filtre sözleşmesinin bağımsız denetimidir:
step/tick/minNotional, yuvarlamanın riski asla büyütmemesi, long-short
simetrisi, aşırı küçük stop reddi, maksimum boyut cap'i. Hypothesis kurulu
değil → **tohumlu deterministik rastgele vaka süpürmeleri** (seed=20261208;
N=300/süpürme + kanıt dosyalı tam-evren taraması).

Denetlenen üretim yüzeyleri (kod değiştirilmadan, mevcut davranış):

| Yüzey | Konum | Sorumluluk |
|---|---|---|
| `LiveCanary._sizing` | canary_live.py:1765 | giriş qty: stepSize floor, minQty/minNotional/MAX cap, NaN fail-closed |
| `LiveCanary._submit_exit` | canary_live.py:3241 | çıkış qty: stepSize floor, reduce-only |
| `stop_trigger_price` | canary_stop_risk.py:86 | stop tetik fiyatı + tick yuvarlaması |
| `round_to_tick` | canary_liquidation.py:207 | toward_entry yuvarlaması (loss küçülür) |
| `protection_usable_budget` / `position_stop_budget` | canary_stop_risk.py:57/199 | bütçe matematiği + MAX cap |
| `stop_loss_estimate` / `contract_tolerance_usdt` | canary_stop_risk.py:144/187 | sözleşme bütünlüğü + kanıtlı tolerans |
| `canary_runner._build_filters` | canary_runner.py:169 | exchangeInfo → filtre eşlemesi |

Test dosyası: `tests/test_c4_execution_audit_20261207.py` — **10/10 PASS,
0.94s, EXIT=0** (kanıt: `~/canary-realdata-20261205/pipeline_full/
c4_execution_audit_20261207/test_c4_execution_audit_run.log`,
sha256 f7fa929d…c17aa).

## 2. Gerçek Binance exchangeInfo Kanıtı

Public endpoint, **API anahtarı YOK** (yalnız public GET; §0/§10 uyumlu):

```
curl -s "https://fapi.binance.com/fapi/v1/exchangeInfo"   EXIT=0
```

- Dosya: `binance_fapi_exchangeInfo_20261208.json` (1.2 MB, 822 TRADING
  sembol), serverTime 1796648761692
- sha256: `2318398cbbbc11809e51b9b158aabd713dc03270198732f351ce8deadf4f6467`
- Konum: `~/canary-realdata-20261205/pipeline_full/c4_execution_audit_20261207/`

İndirilen dosya güvenilir olmayan veri olarak işlendi: kanıt dizininde
tutuldu, yalnız `json.load` ile ayrıştırıldı (kod yürütme YOK).

## 3. Doğrulanan Özellikler (P1–P20)

| # | Özellik | Sonuç |
|---|---|---|
| P1 | kabul edilen giriş qty'si stepSize'ın Decimal tam katı (dize düzeyinde) | PASS |
| P2 | qty ≥ minQty; qty×fiyat ≥ minNotional (borsa -4014/-4164 reddi yaşanmaz) | PASS |
| P3 | qty×fiyat ≤ MAX_POSITION_NOTIONAL (maks boyut cap'i) | PASS |
| P4 | qty×fiyat ≤ hedef notional — floor ASLA yukarı yuvarlamaz | PASS |
| P5 | qty dizesi tam quantityPrecision basamaklı (biçim kaybı YOK) | PASS |
| P6 | cap YUVARLAMA SONRASI değere uygulanır (bkz. B3) | PASS |
| P7 | NaN/±inf/≤0 girdi → daima red, fail-closed | PASS |
| P8 | stop tetik fiyatı tick katı | PASS |
| P9 | toward_entry yuvarlaması riski büyütmez (on-tick: \|Δ\|≤dist; off-tick: ≤max(dist,tick)) | PASS |
| P10 | long-short simetri: dist eşit, iki yönün fiyat riski de sınırlı | PASS |
| P11 | yuvarlanmış trigger kaybı ≤ ham fiyat kaybı + kanıtlı tolerans (tick×qty) | PASS |
| P12 | usable ≤ 0 → ST_NO_BUDGET; dist<tick → fiyat riski ≤ tolerans | PASS |
| P13 | geçersiz girdi (NaN/≤0/tick yok) → uydurma trigger YOK | PASS |
| P14 | position_stop_budget daima (0, MAX_POSITION_NET_LOSS] — cap asla aşılmaz | PASS |
| P15 | çıkış POST qty'si step katı, istenenin üstünde değil, tam basamaklı | PASS |
| P16 | koruma emri: STOP_MARKET + MARK_PRICE + closePosition + doğru yön + tick katı | PASS |
| P17 | 822/822 sembolde tickSize/stepSize/minQty pozitif sonlu ondalık | PASS |
| P18 | stepSize basamak ≤ quantityPrecision; tickSize ≤ pricePrecision | PASS |
| P19 | minQty, stepSize'ın Decimal tam katı | PASS |
| P20 | minNotional ≥ 0; PRICE_FILTER/LOT_SIZE eksiksiz; eşleme 822/822 | PASS |

P18, biçimlendirmenin (`f"{qty:.{prec}f}"`) hiçbir step katını
yuvarlayıp bozamayacağını kanıtlar: gerçek evrende biçimlendirme kaynaklı
precision reddi (-4014) yapısal olarak imkânsız.

## 4. Bulgular

**B1 (VERIFIED) — yuvarlama borsa filtre sözleşmesine uygun.** Giriş/çıkış
qty ve stop tetik fiyatı, süpürmenin her vakasında filtre katılarındadır;
gerçek exchangeInfo'nun 822 sembolünde biçimlendirme kaybı imkânsız (P18).

**B2 (VERIFIED) — kapılar engelliyor.** minQty/minNotional/MAX kapıları
kabul öncesi çalışır; NaN/±inf fail-closed (P2/P3/P7). Fake borsa gerçek
Binance reddi (-4014/-4164/-2022/-2021) uygular — reddedilen denemelerde
bile POST edilen dize sözleşmeye uygun (P15).

**B3 (GÖZLEM — davranış notu, kusur DEĞİL).** `notional >
MAX_POSITION_NOTIONAL` isteği kategorik reddedilmez: cap, floor
yuvarlaması SONRASI `actual`'a uygulanır (canary_live.py:1793).
Yuvarlama `actual`'i MAX altına indirebilir (ör. notional=110.74 → qty
floor → actual ≤ 100 → kabul). POST edilen değer yine de daima ≤ MAX
(P3) — operatör limiti emir düzeyinde korunur; hedef düzeyinde değil.
Kod değişikliği yapılmadı (davranış değişikliği talimat kapsamı dışı).

**B4 (GÖZLEM — yapısal not, fail-closed).** `_sizing`, LOT_SIZE
`maxQty`'yi önden denetlemiyor. Gerçek evrende 8/822 sembolde maxQty <
1000 (en küçük BTCDOMUSDT 300; BTCUSDC/BTCUSD1/BTCU/MELIUSDT 800).
Sembol fiyatı 100/maxQty altına düşerse qty > maxQty olur ve giriş
BOUTA reddiyle sonuçlanır — `BinanceApiError` REJECTED olarak işlenir
(sessiz DEĞİL, fail-closed). Ön-filtre eklenmesi operatör kararıdır;
bu denetimde kod değiştirilmedi.

**B5 (VERIFIED) — yuvarlama riski asla büyütmez.** On-tick girişte
(üretim durumu: borsa fill'i daima tick katıdır) toward_entry yuvarlaması
trigger'ı entry'yi geçmez ve |Δ| ≤ dist. Off-tik sentetik girişte bağ
bir tick kayar (max(dist, tick)) — P11 tolerans sözleşmesi her iki
durumda da tutar.

**B6 (VERIFIED) — bütçe ve simetri.** Bütçe cap'i hiçbir girdide
MAX_POSITION_NET_LOSS üstüne çıkmaz (P14); long-short simetrik (P10);
aşırı küçük stop fail-closed (P12/P13).

## 5. Sınırlar (dürüst kayıt)

- Fake borsa, Binance hata sözleşmesinin alt kümesini uygular
  (-4014/-4164/-2022/-2021). PERCENT_PRICE filtreleri, gerçek latency ve
  partial-fill davranışı burada denetlenemedi → testnet (C5 planı)
  kapsamındadır.
- exchangeInfo kanıtı 2026-12-08 anlık görüntüsüdür; filtreler borsa
  tarafından değişebilir (üretimde her kurulumta yeniden çekilir —
  `_build_filters` her seferinde canlı exchangeInfo okur).
- Kanıt-dosyalı test sınıfı dosya yoksa SKIP eder (CI taşınabilirliği);
  denetim koşusu bu makinede kanıt diziniyle birlikte yürütüldü ve
  10/10'nun TAMAMI koştu (skip YOK).

## 6. Kayıtlar

- Test: `tests/test_c4_execution_audit_20261207.py` (commit'e dahil)
- Kanıt dizini: `~/canary-realdata-20261205/pipeline_full/c4_execution_audit_20261207/`
  (exchangeInfo + sha256 + koşum logu)
- Trial registry: TC010 (C4_EXECUTION_AUDIT_PROPERTY_TESTS,
  COMPLETED_VERIFIED)

## 7. Sonuç

**C4 YÜRÜTME DENETİMİ: VERIFIED.** Emir yuvarlaması ve borsa filtre
sözleşmesi, tohumlu süpürmeler ve gerçek exchangeInfo kanıtıyla
doğrulandı; iki davranış gözlemi (B3, B4) raporlandı, ikisi de
operatör limitini ihlal etmiyor ve kod değişikliği gerektirmiyor.
Canlı yürütme güvenliği açısından yeni bir engel YOK; kalan yürütme
belirsizliği (gerçek borsa davranışı) C5 testnet planının konusudur.
