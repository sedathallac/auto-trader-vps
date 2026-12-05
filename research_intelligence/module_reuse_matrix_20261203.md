# MODÜL YENİDEN KULLANIM MATRİSİ — Görev 12 (2026-12-03)

Kanıt etiketleri: [T]=koddan okundu, [R]=repo/dosya sistemi gözlemi.
Görev kuralı §1.2: mevcut üretim koduna SIFIR değişiklik; yeni kod
yalnızca `canary_intelligence/` + `tests_intelligence/` +
`research_intelligence/` altında.

## 1. YENİDEN KULLANILAN (REUSE — salt-okunur, değişiklik YOK)

| Modül | Kullanılan API | Nerede | Etiket |
|---|---|---|---|
| `brain_replay.py` | `ReplayEngine`, `HistoricalMarketData.bars_closed` sözleşmesi | pipeline.py (çevrimdışı döngü geri oynatma katmanı); walkforward.FutureAccessDetector aynı sözleşmeyi taklit eder | [T] |
| `brain_shadow.py` | `ShadowDB` (shadow_signals/shadow_outcomes şeması), `OutcomeMeasurer` (net = signed − 2×TAKER_FEE − 2×SLIPPAGE_FLOOR − FUNDING_FLOOR×bars), TAKER_FEE_PCT/SLIPPAGE_FLOOR_PCT/FUNDING_FLOOR_PER_BAR/BAR_MS re-export | outcome_resolver.py canlı shadow sonuç çözümlemesini ÜRETİM Ölçer'iyle yapar (çift implementasyon YOK — maliyet muhasebesi tek kaynak) | [T] |
| `canary_brain_runner.py` | BAR_MS, KLINES_LIMIT, MAX_* risk sabitleri | decision_loop.decision_timeframe_ms, eligibility.py kapasite eşikleri — ÜRETİM PARİTESİ testiyle sabitlendi (MAX_OPEN_POSITIONS==2, KLINES_LIMIT==410) | [T] |
| `canary_risk.py` | notional/hesap kuralları | eligibility.py kapasite kontrolü | [T] |
| `canary_brain.py` | ücret/slipaj/funding taban sabitleri (brain_shadow üzerinden) | backtest.py maliyet modeli | [T] |
| `tests_intelligence/conftest.py` (Görev 11 mirası) | _no_network / _no_api_keys autouse hook'ları | yeni test dosyaları da bunlara tabi | [T] |

## 2. YENİ GELİŞTİRİLEN (NEW — canary_intelligence/)

| Modül | Sorumluluk |
|---|---|
| stats_core.py | saf Python istatistik çekirdeği (t-cdf, bootstrap, GARCH-benzeri sentetik üretici, Pearson, vs.) — numpy YASAK kısıtı |
| multiple_testing.py | BH/BY FDR, Romano-Wolf, Hansen SPA, DSR, PBO/CSCV |
| shrinkage.py | hiyerarşik ampirik-Bayes + OOS benimsenme testi |
| effn.py | etkin örneklem büyüklüğü (ACF temelli) |
| walkforward.py | nested walk-forward kat planı + sızıntı kanaryası (FutureAccessDetector) |
| backtest.py | maliyet sonrası backtest, sansürlü işlem muhasebesi, yıkım/duyarlılık |
| portfolio.py | BTC-beta, korelasyon, drawdown katkısı, kapasite |
| regime.py | nedensel (yalnız kapanmış bar) rejim etiketleri — ELEME YOK |
| drift.py | PSI/K-S sürüklenme izleme, kalibrasyon oranı |
| eligibility.py | uygunluk motoru (likidite, spread, kontrat durumu) |
| artifact.py | sürüm+SHA'lı araştırma artefaktı (TTL, protokol eşleşmesi) |
| decision_loop.py | SHADOW karar döngüsü (fail-closed, idempotent) |
| decision_log.py | append-only O_APPEND+fsync hash zinciri + doğrulayıcı |
| outcome_resolver.py | shadow sonuç çözümleyici (üretim Ölçer'ine delege) |
| production_adapter.py | sys.addaudithook üretim sandbox'ı (canlı DB/önek yazımları engelli) |
| pipeline.py | çevrimdışı araştırma döngüsü orkestrasyonu |

## 3. KASITLI YENİDEN İMplementASYON (neden REUSE değil)

| Konu | Neden yeni |
|---|---|
| Bootstrap/istatistik | Üretimde mevcut değil; numpy bağımlı herhangi bir kütüphane kurulumu YASAK |
| PBO/CSCV, SPA, DSR, FDR | Görev 11 öncesi hiçbir pakette yok (denetim [T]) |
| Muhasebe muhafızlığı (sansür, yıkım) | brain_shadow outcome muhasebesi geriye dönük sonuç ölçümüne yönelik; backtest katmanı ayrı sözleşme gerektirir |
| Karar kaydı hash zinciri | Üretimde karar günlüğü YOK (canary-brain Task 10 tasarım-only) |

## 4. DOKUNULMAYANLAR (bilgi amaçlı)

GridC0/FAZ9 dosyaları, üretim konfigürasyonları, disk-auto-clean durumu
(salt-okunur [O]), canlı DB — hepsi görev kuralları gereği erişilmedi/değiştirilmedi.
Parite, izolasyon ve taban-hash eşitliği testleri/raporu ile doğrulanır.
