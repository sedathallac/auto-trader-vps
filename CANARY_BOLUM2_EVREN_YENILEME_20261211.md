# CANARY — AŞAMA (d): TAM EVREN TARAYICI VE KAYNAK İZOLASYONU (BÖLÜM 2, 2026-12-11)

Operatör talimatı v2 §2/d + önceki görev Bölüm 2 kapsamı. Durum:
**VERIFIED_LOCAL** (kod + 11 yeni test + tam suit). Deploy yok → canlı
davranış **UNVERIFIED_RUNTIME**.

## 1. Sorun (kök neden)

Canlı bot evreni kurulumda (canary_runner) bir kez keşfediliyordu; sonra
asla yenilenmiyordu. Delist edilen sembol girişten düşmüyordu (borsada
SETTLING olsa bile eski listede kaldığı için entry path işliyordu); yeni
listelenen kontrat hiç giramiyordu ("her döngüde yalnız 8/10 coin").

## 2. Çözüm (canary_live.py + h1_adapter.py + contract_discovery.py)

**Periyodik evren yenilemesi** — `strategy_tick` başında
`_maybe_refresh_universe`:

- `refresh_universe()`: exchangeInfo (public GET) →
  `contract_discovery.discover_contracts` → `canary_brain.eligible_symbols`
  → `parse_symbol_filters` — canary_runner kurulumuyla AYNI hat.
- **ATOMİK rebind**: tüm yeni koleksiyonlar (symbols/filters/liq/engine/
  `_universe_entry_symbols`) hazırlanır ve tek kilit bölümünde bağlanır —
  risk thread'i yarı-güncellenmiş evren GÖREMEZ (test: atomiklik).
- **Açık pozisyon koruması**: pozisyonlu sembol evrenden ASLA çıkarılmaz
  (delist olsa bile uPnL/SAFE_EXIT/koruma sürer; eski süzgeçleri korunur —
  çıkış emirleri tick/step yuvarlaması kaybetmez).
- **Motor yalnız büyür**: `H1SignalEngine.ensure_symbols` mevcut sembol
  durumuna (warmup/kalite geçmişi) asla dokunmaz (testle kanıtlı).
- **Fail-closed**: keşif boş/borsa çağrısı patlarsa → mevcut evren
  KORUNUR + `UNIVERSE_REFRESH_FAILED` olayı; hata döngüsü yok (interval
  dolmadan yeniden deneme YOK — testle kanıtlı).

**Delist kapısı (İKİ katman)**:
1. `_entry_blockers`: sembol ∉ `_universe_entry_symbols` →
   `UNIVERSE_SYMBOL_NOT_TRADABLE` (brain/H1 yollarının GÖRMESİ için).
2. `_entry_submission_guard` (NİHAİ kelam): AYNI kontrol gönderime en
   yakın noktada — bloker-atlayan hiçbir yol (eski sinyal, yarış,
   gelecek kod yolu) delist sembole ENTRY gönderemez. Yalnız ENTRY
   sınıfı; REDUCE/PROTECT (çıkış/koruma) bağımsız kalır.

**Yeniden listelenme**: relist olursa sembol giriş evrenine GERİ döner
(testle kanıtlı).

## 3. Kaynak izolasyonu (2 vCPU VPS)

| Bileşen | Sınır |
|---|---|
| Evren yenileme sıklığı | `UNIVERSE_REFRESH_INTERVAL_MS` (default 4h, **min 15 dk** zorunlu; `CANARY_UNIVERSE_REFRESH_MS`) — hata sonrası yeniden deneme yalnız yeni interval'de |
| Yenileme başına ağ | 3 çağrı: exchangeInfo (public) + leverageBracket + positionRisk (imzalı salt-okunur) |
| Canlı bot kline çekimi | Üretim `BRAIN_PRIMARY` modunda H1 kline döngüsü ÇALIŞMAZ (canary_live.py:6466-6486 — beyin modu döngüden önce döner); evren boyutu canlı bota ek kline maliyeti getirmez |
| Beyin taraması (futures-brain) | `canary_brain_runner`: her döngüde TAM evren keşfi + likidite kapısı (min 24s hacim, max spread) SONRASI kline replay ("yalnız likit semboller — kontrolsüz polling YOK"); `RateScheduler` X-MBX-USED-WEIGHT-1M bütçesiyle istek hız sınırı |
| Giriş hacmi | Evren büyüse de pozisyon üst sınırı 2 (operasyonel cap) + kalite kapıları değişmez |

## 4. Test kanıtı (tests/test_universe_refresh_20261211.py — 11 test)

- Yeni listeleme: evren+süzgeç+liq+motora girer, giriş kapısı açılır (1)
- Delist pozisyonsuz: evrenden ve girişten düşer; bloker + NİHAİ guard
  bloklar + ENTRY_UNIVERSE_BLOCKED olayı (1)
- Delist pozisyonlu: evrende kalır, eski süzgeç korunur, giriş kapalı;
  relist olursa geri döner (2)
- Boş keşif ValueError + evren korunur; zamanlayıcı hatayı yutar +
  olay kaydı; SETTLING keşfe girmez (3)
- Interval: dolmadan exchange_info ÇAĞRILMAZ; hatalı tazeleme tam
  interval bekler (2)
- Atomiklik: tazeleme ortasında hata → eski durum birebir (1)
- Motor durumu: mevcut sembol asla sıfırlanmaz, yeni sembol soğuk başlar (1)

Koşum: `/usr/bin/python3.12 -m pytest tests/test_universe_refresh_20261211.py`
→ **11 passed** (2026-12-11). Tam suit bu commit'te tek koşumla doğrulandı.

## 5. Bilinçli sınırlar

- Evren yenilemesi yalnız Binance USDⓈ-M (fapi); MEXC kapsam dışı
  (Görev 13 kararında belgelendiği gibi).
- `UNIVERSE_REFRESH_INTERVAL_MS` < 15 dk istekleri sessizce 15 dk'ya
  çekilir (kontrolsüz keşif sıklığı fiziksel olarak imkânsız).
- Delist kapısı "giriş"e kapatır; delist olmuş pozisyonlu sembolün
  ÇIKIŞI bilinçli olarak serbest (risk azaltan emirler her koşulda
  çalışır — Bölüm 1 talimatı §4).
