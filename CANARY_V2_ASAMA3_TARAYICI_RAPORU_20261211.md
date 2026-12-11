# CANARY v2 — AŞAMA 3 TESLİM RAPORU: Full Futures Evreni Tarayıcı

Tarih: 2026-12-11 · Dal: `feat/v2-completion-20261211` (taban `8b2aa8e`)
Operatör talimatı kaynağı: `/home/reisfurkan/.claude/paste-cache/bef3b3bffd4c11c2.txt` (AŞAMA 3)

## 1. Talimat → uygulama eşlemesi

| Talimat (özet) | Uygulama | Kanıt |
|---|---|---|
| Eski 8 sembollük sınıra dönme | Tarayıcı tam evreni tarar (`exchangeInfo` → `discover_contracts` → `eligible_symbols`); beyin artefakt geçerliyse evren = üst-iki ∪ tutulan pozisyonlar | `canary_scanner.scan_universe`; `canary_brain_runner._universe()` |
| Likidite, spread, funding, fee, slippage, sinyal tazeliği filtreleri | `canary_brain.gate_market_data` AYNEN (likidite/spread/tazelik/funding-finite) + `roundtrip_cost_pct` maliyet KANITI (fee+slippage+funding; eşik icat edilmedi) | TestScanUniverse (11 test) |
| Borsa filtreleri + stop kurulabilirliği | `contract_discovery.parse_symbol_filters` (PRICE_FILTER tickSize / LOT_SIZE stepSize; eksik/geçersiz → `SC_FILTERS_*` eleme) | TestScanUniverse filtre testleri |
| 429/418 durumunda geri çekilme | `ScannerBackoff`; koşu iptal, artefakt ÜZERİNE YAZILMAZ, `EXIT_BACKOFF=2`; systemd `Restart=no` (üstüne vurulmaz) | TestBackoffAndRunScan (4 test) |
| Risk/koruma/EXIT kaynak önceliği | Ayrı `futures-canary-scanner.service`: CPUQuota=20%, MemoryMax=256M, CPUWeight=50, IOWeight=50, Nice=10; risk/koruma döngüsü `futures-canary.service`'te ayrı süreç | `deploy/futures-canary-scanner.service` |
| Ayrı systemd ünitesi | `futures-canary-scanner.service` (oneshot) + `.timer` (15 dk, Persistent=true) | deploy/ altında kanonik dosyalar |
| Dondurulmuş sıralamayla üst-iki | Giriş aday sıralaması `_brain_candidate_order_key` (canary_live.py) DEĞİŞMEDİ; tarayıcı kendi sıralaması deterministik: qv desc → spread asc → \|funding\| asc → symbol asc | git diff (canary_live.py dokunulmadığı kısım); TestRankAndSelect |
| İki kaliteli aday yoksa zorlamama | `select_top_two` ≤2; 0/1/2 geçerli; test: `fewer_than_two_not_forced` | TestRankAndSelect (8 test) |
| 15m/1h/4h üçlü yön uyumu değişmez | TF kapısına DOKUNULMADI | git diff'te canary_tf_gate yok |

## 2. Mimari özet

- **Tarayıcı (`canary_scanner.py`, 469 satır):** public salt-okunur 4 toplu GET (exchangeInfo, ticker/24hr, bookTicker, premiumIndex); sembol başına imzalı uç YOK; emir YOK; DB yazma YOK.
- **Artefakt sözleşmesi:** `/var/lib/futures-canary/scanner_ranking.json`; atomik yazım (tmp+os.replace+fsync); `integrity_tag` = kanonik JSON sha256; `max_age_ms` = 30 dk (2 koşu); şema sürümü doğrulaması.
- **Beyin entegrasyonu (fail-closed):** `CANARY_SCANNER_ARTIFACT` ayarlıysa: artefakt GEÇERLİ → evren = üst-iki ∪ tutulan (EXIT/koruma etkilenmez); RED/bayat/bozuksa → boş evren, yeni aday ÜRETİLMEZ; path YOK → eski tam-keşif davranışı (test/replay uyumluluğu).
- **Geri alma:** beyin drop-in'i silinirse (`deploy/futures-brain-scanner.conf`) beyin kod geri alınmadan eski davranışa döner.

## 3. Kanıt — test sonuçları (taze koşumlar, 2026-12-11)

| Koşum | Sonuç |
|---|---|
| `tests/test_scanner_20261211.py` (42 test: SAF, sıralama/üst-iki, artefakt/tahrif/bayatlık, 429/418, beyin entegrasyonu) | **42 passed** |
| Beyin mevcut testleri (`test_canary_brain_runner`, `test_master_universe_e2e`, `test_universe_refresh_20261211`) | **37 passed** |
| Lint düzeltmeleri sonrası (scanner + live_phase) | **85 passed** |
| Tam suit (tarayıcı ÖNCESİ, Aşama 2 durumu; `bfxadmmx5`) | **2301 passed / 98 skipped / 1 xfailed / 0 failed** (exit 0) — koşum toplama anında tarayıcı dosyaları henüz yoktu (2442 − 2400 = 42) |
| flake8 ratchet (15 değişen/yeni dosya, baseline `8b2aa8e`, kod-kümesi karşılaştırması) | **YENİ uyarı kategorisi YOK** (yeni dosyalar 0 uyarı) |

## 4. Bilinçli sınırlar

- Tarayıcının İLK CANLI KOŞUSU (CPU/RAM/429 gözlemi — bağımsız denetim boşluğu 12) Aşama 6 VPS kurulumuna aittir; bu rapor yalnız kod+test teslimini kapsar.
- Aşırı funding eleme eşiği `|rate| > 0.01` (8h oranı, mutlak) — mevcut `gate_market_data`'nın funding-finite kontrolüne ek katı eleme; gerekçe kod yorumunda.
- STRATEGY_NO_GO durumu bu aşamadan ETKİLENMEZ (Aşama 4'ün konusu).

## 5. Sonuç

**AŞAMA 3: VERIFIED (kod + test teslimi; canlı kurulum Aşama 6'da)**
