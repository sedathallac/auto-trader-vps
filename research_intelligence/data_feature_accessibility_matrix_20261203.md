# VERİ / ÖZELLİK ERİŞİLEBİLİRLİK MATRİSİ — Görev 12 (2026-12-03)

Kanıt etiketleri: [T]=koddan okundu, [R]=repo/dosya sistemi gözlemi,
[O]=operatör beyanı, [L]=canlı VPS gözlemi (salt-okunur SSH).
Erişim sınıfı: ERİŞİLEBİLİR / YASAK (görev kuralı) / YOK (silindi/mevcut değil).

## 1. Veri kaynakları

| Kaynak | Erişim | Etiket | Not |
|---|---|---|---|
| `klines_long.json` (517 sembol × 1000 bar, tek gerçek tarihsel veri) | YOK | [R] | Hem yerelde hem VPS'te silindi (Task 11 kurtarma denetiminde doğrulandı; bu görevde `find` ile yeniden teyit). Tüm gerçek-veri analizleri INSUFFICIENT |
| Canlı CANARY DB (`/opt/futures-canary/.../canary.db`) | YASAK | [T] | Görev §1.4: mode=ro DAHİL hiçbir bağlantı yok. ProductionSandbox audit-hook ile kod düzeyinde engelli (test: test_parity_isolation) |
| Binance REST/WS (klines, funding, ticker) | YASAK | [T] | §1.3; ağ kapalı; audit-hook socket olaylarını engeller |
| Repo fixture'ları (tests/ sentetik veri üreteçleri) | ERİŞİLEBİLİR | [R] | Yalniz test amaçlı; SENTETİK etiketi taşır |
| Görev 11 teslimatları (replay/shadow DB kalıntıları, demo çıktıları) | YOK/KISITLI | [R] | demo referans verisi silindi; şema bilgisi [T] korundu |
| Üretim sabitleri (BAR_MS, KLINES_LIMIT, risk limitleri, ücretler) | ERİŞİLEBİLİR | [T] | canary_brain_runner.py / canary_risk.py / canary_brain.py okuma; parite testleriyle sabitlendi |

## 2. Özellik erişilebilirliği (tarihsel yeniden üretilebilirlik)

| Özellik | Tarihsel erişim | Not |
|---|---|---|
| Bar kapanış fiyatı (close) | ERİŞİLEBİLİR (veri olsaydı) | close-only veri modeli [T] brain_replay.HistoricalMarketData |
| Bar hacmi (base/quote volume) | ERİŞİLEBİLİR | aynı şema [T] |
| high/low (bar içi) | YOK | close-only veri; check_data_quality açıkça NOT_APPLICABLE [T] — aynı-bar stop+target ayrımı YAPILAMAZ (sınırlandırma beyanı) |
| Spread (gerçek zamanlı orderbook) | YOK | senaryo sabitleriyle modellenir (narrow/base/wide — CALIBRATED değil, senaryo) [T] |
| Slippage (gerçekleşmiş) | YOK | SLIPPAGE_FLOOR_PCT taban tahmin [T] |
| Funding (gerçekleşmiş, bar bazlı) | YOK | FUNDING_FLOOR_PER_BAR taban tahmin [T] |
| Likidite (24h quote hacmi, PIT) | YOK | canlı anlık görüntü özelliği; tarihsel eşdeğeri yok → kova ataması veriden (medyan quote hacim) türetilir [T] |
| Kontrat durumu (contractType/status, PIT evren) | YOK | UNIVERSE_UNKNOWN red kodu; fail-closed [T] |
| Üretim beyin özellik anlık görüntüleri (feature_snapshot) | YOK | yalnız canlı shadow kaydında; tarihsel yeniden üretim yok → LIVE_ONLY_FEATURE_UNAVAILABLE [T] |

## 3. Sonuç

Gerçek tarihsel piyasa verisi bu görevde MEVCUT DEĞİL; ağ ve canlı DB
görev kurallarıyla YASAK. Bu nedenle çevrimdışı döngü veri olmadığında
INSUFFICIENT_DATA artefaktı üretir (uydurma YOK) ve tüm ekonomik
sonuçlar SENTETİK/DEMO_ONLY etiketlidir. Karar döngüsü, artefakt
sağlanana dek her çevrimde NO_TRADE üretir (fail-closed; test edilmiştir).
