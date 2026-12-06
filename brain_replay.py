"""brain_replay.py — GÖREV 11 P0-1: CANARY Replay Engine (2026-12-02).

AMAÇ: CANARY'nin KENDİ üretim koduyla geçmişi simüle edebilmesi. Bu modül
strateji KOPYASI İÇERMEZ — gerçek üretim zinciri
(canary_brain_runner.BrainRunner.run_cycle → gate_market_data →
H1SignalEngine → QualityModel → SizingBrain → BrainScanner.evaluate →
cycle_decision) DEĞİŞTİRİLMEDEN çalışır; yalnızca GİRDİLER tarihsel
veriden beslenir:

  Market Data        HistoricalSession (duck-typed requests.Session; ağ YOK)
  Zaman              ReplayClock (deterministik: bar kapanışı + 60s —
                     üretim serve() hizalamasıyla birebir)
  Bellek             replay BrainDB (araştırma dosyası; canlı DB DEĞİL)
  Hesap defteri      SimulationExecution'ın sim defteri (mode=ro okunur —
                     üretimde beyin canary DB'sini böyle okur)

TASARIM KURALLARI (görev §3):
  - Determinizm: karar girdisi olarak duvar saati YOK (ReplayClock);
    rastgelelik YOK (zincirde random kullanımı yok — raporda kanıtlı);
    aynı girdi + aynı kod → aynı karar (test: determinism).
  - Gelecek veri: HistoricalSession yalnız close_time <= now servis eder;
    servis edilen TÜM kline satırları kayda geçer (denetim izi —
    assert_no_future_data bunu tarar).
  - Eksik veri UYDURULMAZ: eksik bar atlanır, sembol o barda verisi yoksa
    evren dışıdır; NaN asla 'gerçek' gibi sunulmaz.
  - Warm-up: üretim KLINES_LIMIT=410 bar çeker; 180 barlık TSMom warm-up
    bu pencerenin içindedir. ReplayEngine.run ilk karar barının en az
    KLINES_LIMIT bar bağlamdan sonra olmasını ZORUNLU kılar (warm-up
    performansa ASLA girmez).
  - Point-in-time evren: bir sembol ancak İLK barı kapanmışsa evrendedir
    (listeleme tarafı ölçülebilir). DELIST tespit edileMEZ — bu kısıt
    run meta verisinde açıkça taşınır (survivorship bias sınırlaması).

YÜRÜTME SİMÜLASYONU (SimulationExecution) — üretim SEMANTİĞİ, icat YOK:
  - Aday sıralama: ÜRETİM fonksiyonu canary_live.LiveCanary
    ._brain_candidate_order_key (Görev 7 P0 düzeltmesi).
  - Risk kapısı: GERÇEK canary_risk.RiskManager (submit_order/enforce/
    close_position — 2 pozisyon / 100+100 notional / −5 pozisyon /
    −10 toplam, atomik; kapı reddi OrderRejected ile görünür).
  - Boyut: üretim try_entry kuralı — min(beyin önerisi, 100×0.99);
    öneri yoksa kanonik 99 USDT.
  - Çıkışlar (üretimden türetilmiş; TP/maks-tutma İCAT EDİLMEDİ):
      QUALITY_TARGET_FLIP_EXIT — hedef yön (momentum işareti, taşıma
        semantiği) pozisyon yönüne döndüğünde; üretimde flip bar kapanışında
        saptanır ve SONRAKİ bar açılışında tüketilir — simülasyonda da
        saptama bar B, icra bar B+1 (close-only veri: açılış fiyatı yok —
        kapanış vekili, raporda etiketli).
      SL_EXIT — üretim stop mesafesi (2σ, SizingBrain çıktısı). K3
        (2026-12-05) intrabar SL: TETİKLEYİCİ mark fiyatı (markPriceKlines
        ekstremi), DOLGU TAHMİNİ kontrat fiyatı (ayrı veri, ayrı alan —
        üretim workingType=MARK_PRICE sözleşmesiyle hizalı). Mark verisi
        yoksa bar kapanışı vekili (k3_partial=1, sl_trigger='CLOSE' —
        dürüst etiket). Intrabar kontrol bar akışının ADIM 0'ında,
        bekleyen flip çıkışından ÖNCE çalışır (öne kayıtlı konservatif
        sıralama: stop, bar-içi tetiklendiğinde flip'ten önce icra
        edilir; SL çıkış barında funding tahakkuk ETMEZ — flip çıkışı
        semantiğiyle tutarlı).
      SAFE_EXIT — pozisyon net zararı −5 (RiskManager.enforce, GERÇEK).
      HALT — toplam −10 (RiskManager, GERÇEK; yeni giriş yok).
      REPLAY SONU (OPEN_AT_END) — ÇIKIŞ DEĞİL, SANSÜR: run bittiğinde
        açık pozisyonlar yapay biçimde kapatılmaz; gerçekleşmiş PnL
        ÜRETİLMEZ (alanlar NULL). MFE/MAE ve maliyet-siz mark-to-market
        brüt değer ayrı alanlarda taşınır (Görev 11.1 düzeltmesi B).
  - Emir gönderme YOKTUR: bu modülde borsa bağlantısı/istemci YOKTUR;
    dolgu fiyatları senaryo slippage ile referanstan türetilir.

VERİ KISITLARI (dürüst etiket):
  - Tarihsel spread/slippage/funding VERİLMEMİŞTİR (veri yalnız
    OHLC+volume). Senaryo sabitleri kullanılır (üretim kalibrasyon
    tabanlarıyla hizalı): spread %0,06 taban senaryo (+duyarlılık
    senaryoları), slippage %0,03/yön, funding tabanı %0,005/bar.
    Sıfır-slippage TEMEL senaryo DEĞİLDİR.
  - Kontrat OHLC'si varsa MFE/MAE bar ekstremleriyle, yoksa kapanış
    bazlı. Mark OHLC'si YALNIZ SL tetikleyicisi olarak kullanılır
    (tetikleyici ile dolgu tahmini AYRI veri kaynakları — K3).
  - Mark verisi eksik barlarda SL kapanış vekiline döner (k3_partial=1).
  - Borsa emir filtreleri (lot/tick) modellenmez — notional bazlı dolgu.

EMRİ YOKTUR; canlı DB'ye yazmaz; canlı servise bağlanmaz.
"""
import hashlib
import json
import math
import os
import sqlite3

from canary_brain import (MODEL_VERSION, TAKER_FEE_PCT, SLIPPAGE_FLOOR_PCT,
                          FUNDING_FLOOR_PER_BAR)
from canary_brain_runner import (BrainRunner, KLINES_LIMIT, BAR_MS,
                                  MARKET_SNAPSHOT_DELAY_S)
from canary_brain_adapter import BrainDecisionSource
from canary_risk import RiskManager, OrderRejected, MAX_POSITION_NOTIONAL

# ---- senaryo sabitleri (ÜRETİM kalibrasyon tabanlarından; icat YOK) ---------
# Spread senaryoları (%-nokta, toplam bid-ask): üretim kapısı max %0,10;
# maliyet modeli yarı-spread'i slippage tabanıyla max() eder.
SPREAD_SCENARIOS_PCT = {"narrow": 0.02, "base": 0.06, "wide": 0.18}
# Dolgu vekili: yön başına olumsuz slippage (ÜRETİM SLIPPAGE_FLOOR_PCT).
SLIPPAGE_SIDE_PCT = SLIPPAGE_FLOOR_PCT
# Üretim try_entry boyut politikası: CANARY_NOTIONAL*(1-ENTRY_SIZE_BUFFER).
ENTRY_NOTIONAL_CAP = MAX_POSITION_NOTIONAL * (1.0 - 0.01)

# Üretim exchangeInfo keşfinin kabul ettiği sözleşme şekli.
_EXINFO_TEMPLATE = {"status": "TRADING", "contractType": "PERPETUAL",
                    "underlyingType": "COIN", "quoteAsset": "USDT",
                    "marginAsset": "USDT"}

STRATEGY_CODE_FILES = ("canary_brain.py", "canary_quality.py",
                       "h1_adapter.py", "canary_brain_sizing.py",
                       "canary_brain_runner.py", "canary_brain_adapter.py",
                       "canary_risk.py", "brain_replay.py")

# K3 (2026-12-05) — intrabar SL anahtarı. True: mark-fiyat tetikleyicili
# intrabar SL (adım 0). False: eski close-only bar-kapanışı SL'si (adım 3;
# V5_FILTERS_ONLY varyantı bu semantiği izole eder). Yalnızca araştırma
# süreci belleğinde VariantOverride ile değiştirilir — dosya sabiti.
INTRABAR_SL_ENABLED = True

# DONDURULMUŞ point-in-time likidite kuralı (operatör talimatı
# 2026-12-06 §4 — sonuçlar görüldükten SONRA DEĞİŞTİRİLMEZ):
#   ölçüm  = son ≤30 tamamlanmış UTC gününün günlük quote-volume MEDYANI
#   gün    = o UTC gününün 6 TAMAMLANMIŞ 4h barının qv toplamı
#            (eksik / tamamlanmamış gün SAYILMAZ)
#   gözlem = ≥7 geçerli gün gerekir; yoksa fail-closed (kapı RED,
#            sembol evrende KALIR — aday-hazır DEĞİL)
#   eşik   = 5.000.000 USDT (kapı: canary_brain.gate_market_data,
#            üretim min_quote_volume_24h varsayılanıyla aynı değer)
# Uygulama noktası: YALNIZCA replay KARAR ANINDA (sembol başına, karar
# zaman damgası başına). Koleksiyon katmanındaki güncel-anlık-görüntü
# qv24h elemesi 2026-12-06 §3 ile KALDIRILDI — koleksiyon evreni ile
# aday-hazır evren AYRI kavramlardır (warm-up ayrı kaydedilir).
DAY_MS = 24 * 3600 * 1000
BARS_PER_DAY = DAY_MS // BAR_MS          # 6
LIQ_WINDOW_DAYS = 30
LIQ_MIN_DAILY_OBS = 7


def strategy_code_hash(repo_dir: str = ".") -> str:
    """Üretim strateji zinciri kodlarının sha256 özeti (gölge kayıtların
    code_hash alanı — aynı sürüm kanıtı)."""
    h = hashlib.sha256()
    for name in STRATEGY_CODE_FILES:
        with open(os.path.join(repo_dir, name), "rb") as f:
            h.update(name.encode())
            h.update(f.read())
    return h.hexdigest()


class ReplayClock:
    """Deterministik saat: set edilen değerden okur; unset okuma hatadır
    (yanlışlıkla duvar saati kullanımı sessiz kalamaz)."""

    def __init__(self):
        self._now_ms = None

    def set(self, now_ms: int):
        self._now_ms = int(now_ms)

    def __call__(self) -> int:
        if self._now_ms is None:
            raise RuntimeError("ReplayClock: zaman set edilmedi "
                               "(karar girdisi olarak duvar saati YOK)")
        return self._now_ms


def decision_now_ms(bar_open_ts: int) -> int:
    """Üretim serve() hizalaması: bar kapanışı + 60s (anlık görüntü gecikmesi)."""
    return bar_open_ts + BAR_MS + MARKET_SNAPSHOT_DELAY_S * 1000


class HistoricalMarketData:
    """Tarihsel veri deposu + point-in-time erişim.

    Kontrat verisi biçimi (K3, 2026-12-05): {symbol: {open_ts_ms:
    [close, base_volume, quote_volume, high, low, open]}} — son üç alan
    OPSİYONEL: 3'lü demet (eski klines_long.json biçimi) kabul edilir,
    OHLC None kalır. 6'lı demette high/low/open doğrulanır (fail-closed:
    hizasız/geçersiz OHLC ValueError — uydurulmaz, sessiz geçilmez).

    Mark verisi (K3 tetikleyici): {symbol: {open_ts_ms: [m_high, m_low,
    m_open]}} — markPriceKlines'tan; SL tetikleyicisi OLARAK kullanılır,
    dolgu tahmini için ASLA (dolgu = kontrat fiyatı). Mark/kontrat
    hizasızlığı hariç tutMAZ: eksik mark barı → o barda close vekili
    (k3_partial=1 — dürüst etiket, veri hariç tutması değil).

    Timestamp'ler ortak 4h ızgarasına hizalı OLMALIDIR (değilse
    ValueError — hizasız/eksik veri uydurulmaz).
    """

    def __init__(self, data: dict, *, spread_scenario: str = "base",
                 mark_data: dict | None = None):
        if spread_scenario not in SPREAD_SCENARIOS_PCT:
            raise ValueError(f"bilinmeyen spread senaryosu: "
                             f"{spread_scenario!r}")
        self.spread_scenario = spread_scenario
        self.spread_pct = SPREAD_SCENARIOS_PCT[spread_scenario]
        self._data = {}
        has_ohlc = False
        for sym, m in data.items():
            bars = {}
            for ts, v in m.items():
                ts = int(ts)
                if ts % BAR_MS != 0:
                    raise ValueError(f"{sym}: ts {ts} 4h ızgarasına hizalı "
                                     "değil — veri UYDURULMAZ")
                close = float(v[0])
                qv = float(v[2]) if len(v) > 2 else 0.0
                if not (close > 0) or not math.isfinite(close):
                    raise ValueError(f"{sym}@{ts}: geçersiz close {close}")
                high = low = open_ = None
                if len(v) >= 6:
                    high, low, open_ = float(v[3]), float(v[4]), float(v[5])
                    # fail-closed OHLC doğrulaması — bozuk bar uydurulmaz
                    if not all(math.isfinite(x) and x > 0
                               for x in (high, low, open_)):
                        raise ValueError(f"{sym}@{ts}: geçersiz OHLC "
                                         f"{high}/{low}/{open_}")
                    if not (low <= close <= high and low <= open_ <= high):
                        raise ValueError(f"{sym}@{ts}: OHLC tutarsız "
                                         f"({low} <= close {close} / open "
                                         f"{open_} <= {high} değil)")
                    has_ohlc = True
                bars[ts] = (close, qv, high, low, open_)
            self._data[str(sym)] = bars
        # mark serisi (SL tetikleyicisi) — ayrı ayrıştırma, ayrı doğrulama
        self._mark = {}
        for sym, m in (mark_data or {}).items():
            bars = {}
            for ts, v in m.items():
                ts = int(ts)
                if ts % BAR_MS != 0:
                    raise ValueError(f"mark {sym}: ts {ts} 4h ızgarasına "
                                     "hizalı değil — veri UYDURULMAZ")
                m_hi, m_lo, m_op = float(v[0]), float(v[1]), float(v[2])
                if not all(math.isfinite(x) and x > 0
                           for x in (m_hi, m_lo, m_op)):
                    raise ValueError(f"mark {sym}@{ts}: geçersiz değerler")
                if not (m_lo <= m_op <= m_hi):
                    raise ValueError(f"mark {sym}@{ts}: OHLC tutarsız "
                                     f"({m_lo} <= {m_op} <= {m_hi} değil)")
                bars[ts] = (m_hi, m_lo, m_op)
            self._mark[str(sym)] = bars
        self.symbols = sorted(self._data)
        grid = sorted({ts for m in self._data.values() for ts in m})
        if grid and any(b - a != BAR_MS for a, b in zip(grid, grid[1:])):
            raise ValueError("evren 4h ızgarası delikli — ortak ızgaraya "
                             "hizalanamıyor (eksik bar uydurulMAZ)")
        self.grid = grid
        self._first_ts = {s: min(m) for s, m in self._data.items()}
        # kısıtlar (rapora taşınır — survivorship dürüstlüğü)
        self.limitations = {
            "delist_undetectable": True,
            "spread_source": f"senaryo {spread_scenario}="
                             f"{self.spread_pct}%-nokta (tarihsel spread YOK)",
            "funding_source": "taban %0,005/bar (tarihsel funding YOK)",
            "ohlc": has_ohlc,
            "mark_price": bool(self._mark),
            "liquidity_rule": (
                "FROZEN 2026-12-06 §4: 30 tamamlanmış UTC gün penceresi, "
                "≥7 geçerli gün, medyan günlük qv ≥ 5M USDT — karar anında "
                "uygulanır (ticker.quoteVolume = bu ölçüm; koleksiyon "
                "katmanı elemesi KALDIRILDI)"),
            "note": "bugünkü fetch listesinde olmayan (delist olmuş) "
                    "semboller veride HİÇ yok — point-in-time evren "
                    "listeleme tarafı için tam, delist tarafı için EKSİK",
        }

    # ---- temel erişim -------------------------------------------------------
    def bars_closed(self, symbol: str, now_ms: int, limit: int):
        """close_time <= now olan son `limit` bar → (open_ts, close, qv).
        Eksik bar UYDURULMAZ — var olan kadar döner."""
        m = self._data.get(symbol)
        if not m:
            return []
        out = []
        for ts in sorted(m):
            if ts + BAR_MS - 1 > now_ms:
                break
            out.append((ts, m[ts][0], m[ts][1]))
            if len(out) > limit:
                out.pop(0)
        return out

    def close_asof(self, symbol: str, bar_open_ts: int, now_ms):
        """Bar kapanışı `now_ms` anında biliniyorsa close, yoksa None.
        now_ms verilmezse veri-sonu (yalnız sonuç ÖLÇÜMÜ/analiz içindir —
        karar zinciri her zaman now_ms ile çağırır)."""
        m = self._data.get(symbol)
        if not m or bar_open_ts not in m:
            return None
        if now_ms is not None and bar_open_ts + BAR_MS - 1 > now_ms:
            return None          # gelecek veri OKUNAMAZ
        return m[bar_open_ts][0]

    # ---- K3 erişimcileri (OHLC + mark; gelecek-koruyucu, eksik → None) -----
    def _contract_asof(self, symbol, bar_open_ts, now_ms, idx):
        m = self._data.get(symbol)
        if not m or bar_open_ts not in m:
            return None
        if now_ms is not None and bar_open_ts + BAR_MS - 1 > now_ms:
            return None          # gelecek veri OKUNAMAZ
        return m[bar_open_ts][idx]

    def high_asof(self, symbol, bar_open_ts, now_ms):
        """Kontrat bar yüksekliği (3'lü demet veride None — uydurulmaz)."""
        return self._contract_asof(symbol, bar_open_ts, now_ms, 2)

    def low_asof(self, symbol, bar_open_ts, now_ms):
        return self._contract_asof(symbol, bar_open_ts, now_ms, 3)

    def open_asof(self, symbol, bar_open_ts, now_ms):
        return self._contract_asof(symbol, bar_open_ts, now_ms, 4)

    def _mark_asof(self, symbol, bar_open_ts, now_ms, idx):
        m = self._mark.get(symbol)
        if not m or bar_open_ts not in m:
            return None
        if now_ms is not None and bar_open_ts + BAR_MS - 1 > now_ms:
            return None          # gelecek veri OKUNAMAZ
        return m[bar_open_ts][idx]

    def mark_high_asof(self, symbol, bar_open_ts, now_ms):
        return self._mark_asof(symbol, bar_open_ts, now_ms, 0)

    def mark_low_asof(self, symbol, bar_open_ts, now_ms):
        return self._mark_asof(symbol, bar_open_ts, now_ms, 1)

    def mark_open_asof(self, symbol, bar_open_ts, now_ms):
        return self._mark_asof(symbol, bar_open_ts, now_ms, 2)

    def universe_symbols(self, now_ms: int):
        """Point-in-time evren: ilk barı KAPANMIŞ semboller (listeleme
        tarafı; delist tarafı ölçülemez — limitations'a bakınız)."""
        return [s for s in self.symbols
                if self._first_ts[s] + BAR_MS - 1 <= now_ms]

    def listing_report(self, now_ms: int) -> dict:
        listed = len(self.universe_symbols(now_ms))
        return {"symbols_in_data": len(self.symbols),
                "listed_asof": listed,
                "not_yet_listed": len(self.symbols) - listed,
                "delist_undetectable": True}

    # ---- point-in-time likidite (DONDURULMUŞ kural, talimat 2026-12-06 §4) --
    def liquidity_point_in_time(self, symbol: str, now_ms: int):
        """Karar anında bilinen KAPALI veriden likidite ölçümü.

        Son ≤LIQ_WINDOW_DAYS tamamlanmış UTC günü; bir gün yalnız o günün
        6 TAMAMLANMIŞ 4h barı mevcutsa geçerlidir (qv toplamı); eksik /
        henüz kapanmamış gün SAYILMAZ. Dönüş: {"median_daily_qv",
        "n_obs", "window_end_ts", "window_days"} — veri yoksa None.
        n_obs < LIQ_MIN_DAILY_OBS durumunda çağıran fail-closed davranır
        (medyan YALANMAZ, sıfır VARSAYILMAZ — kapıya 0.0 gider).
        Gelecek-koruma: yalnız close_time <= now_ms barları okunur
        (bars akışında kırılır — gelecek hacim medyanı ÇALIŞTIRAMAZ).
        """
        m = self._data.get(symbol)
        if not m:
            return None
        days = {}
        for ts in sorted(m):
            if ts + BAR_MS - 1 > now_ms:
                break
            days.setdefault(ts // DAY_MS, []).append(m[ts][1])
        daily = []
        last_full_day = None
        for d in sorted(days)[-LIQ_WINDOW_DAYS:]:
            qvs = days[d]
            if len(qvs) == BARS_PER_DAY:     # tam gün: 6 kapanmış bar
                daily.append(sum(qvs))
                last_full_day = d
        if not daily:
            return {"median_daily_qv": None, "n_obs": 0,
                    "window_end_ts": None, "window_days": LIQ_WINDOW_DAYS}
        daily.sort()
        n = len(daily)
        med = (daily[n // 2] if n % 2
               else (daily[n // 2 - 1] + daily[n // 2]) / 2.0)
        return {"median_daily_qv": med, "n_obs": n,
                "window_end_ts": (last_full_day + 1) * DAY_MS - 1,
                "window_days": LIQ_WINDOW_DAYS}

    # ---- anlık görüntü sentezi (senaryolar açıkça etiketli) -----------------
    def snapshot(self, symbol: str, now_ms: int):
        """Üretim kapısının beklediği (ticker, book, premium) üçlüsü —
        tarihsel barlardan sentez. spread/funding SENARYO (veri yok).

        quoteVolume alanı DONDURULMUŞ point-in-time kuralının ölçümüdür
        (2026-12-06 §4): trailing-24h güncel anlık görüntü DEĞİL — son
        ≤30 tamamlanmış UTC günün medyan günlük qv'si. <7 geçerli gözlem
        → 0.0 (fail-closed: likidite kapısı RED; sembol evrende kalır,
        aday-hazır olmaz). Eşik karşılaştırması üretim kapısındadır
        (gate_market_data, min_quote_volume_24h=5M — değişmedi)."""
        bars = self.bars_closed(symbol, now_ms, 6)
        if not bars:
            return None, None, None
        last = bars[-1][1]
        liq = self.liquidity_point_in_time(symbol, now_ms)
        qv_liq = (liq["median_daily_qv"]
                  if liq is not None and liq["n_obs"] >= LIQ_MIN_DAILY_OBS
                  else 0.0)
        s = self.spread_pct / 100.0
        ticker = {"symbol": symbol, "lastPrice": f"{last:.10g}",
                  "quoteVolume": f"{qv_liq:.10g}"}
        book = {"symbol": symbol, "bidPrice": f"{last*(1-s/2):.10g}",
                "askPrice": f"{last*(1+s/2):.10g}"}
        premium = {"symbol": symbol, "markPrice": f"{last:.10g}",
                   "lastFundingRate": "0.0",      # taban funding uygulanır
                   "time": now_ms - 1000}          # taze (age=1s)
        return ticker, book, premium


class _FakeResponse:
    def __init__(self, payload):
        self.status_code = 200
        self.headers = {}
        self._payload = payload

    def json(self):
        return self._payload

    def raise_for_status(self):
        pass


class HistoricalSession:
    """Duck-typed requests.Session — ağ YOK. Üretim BrainRunner._get'inin
    çağırdığı 5 public endpoint'i tarihsel veriden servis eder. Yapılan
    istekler ve servis edilen kline satırları request_log'a yazılır
    (assert_no_future_data: her satırın close_time'ı istek anı now'dan
    büyük/eşit olmalı — gelecek veri sızıntısı sessiz kalamaz). Günlük
    SON log_capacity istekle sınırlıdır: büyük evrenlerde ~522 istek/
    çevrim × 410 satır sonsuza dek tutulamaz (bellek). Kapalı-bar
    garantisinin kendisi bars_closed'da YAPISALDIR; günlük denetim
    kaydıdır — küçük koşular tamamen günlüklenir."""

    def __init__(self, data: HistoricalMarketData, clock: ReplayClock,
                 *, log_capacity: int = 1200):
        self.data = data
        self.clock = clock
        self.request_log = []
        self._log_capacity = int(log_capacity)

    def get(self, url, params=None, timeout=None):
        path = url.split("binance.com")[-1]
        now = self.clock()
        params = params or {}
        entry = {"path": path, "params": dict(params), "now_ms": now,
                 "kline_rows": []}
        self.request_log.append(entry)
        if len(self.request_log) > self._log_capacity:
            del self.request_log[:len(self.request_log)
                                 - self._log_capacity]
        if path == "/fapi/v1/exchangeInfo":
            syms = []
            for s in self.data.universe_symbols(now):
                row = dict(_EXINFO_TEMPLATE)
                row["symbol"] = s
                row["baseAsset"] = s[:-4] if s.endswith("USDT") else s
                syms.append(row)
            return _FakeResponse({"symbols": syms})
        if path in ("/fapi/v1/ticker/24hr", "/fapi/v1/ticker/bookTicker",
                    "/fapi/v1/premiumIndex"):
            idx = {"/fapi/v1/ticker/24hr": 0,
                   "/fapi/v1/ticker/bookTicker": 1,
                   "/fapi/v1/premiumIndex": 2}[path]
            rows = []
            for s in self.data.universe_symbols(now):
                snap = self.data.snapshot(s, now)
                if snap[idx] is not None:
                    rows.append(snap[idx])
            return _FakeResponse(rows)
        if path == "/fapi/v1/klines":
            symbol = params.get("symbol")
            limit = int(params.get("limit") or 500)
            rows = []
            for (ts, close, qv) in self.data.bars_closed(symbol, now,
                                                         limit):
                # üretim yalnız [0],[4],[6],[7] okur; biçim birebir
                rows.append([ts, "0", "0", "0", f"{close:.10g}", "0",
                             ts + BAR_MS - 1, f"{qv:.10g}", 0])
            entry["kline_rows"] = rows
            return _FakeResponse(rows)
        raise ValueError(f"HistoricalSession: beklenmeyen endpoint {path}")

    def assert_no_future_data(self):
        """Servis edilen her kline satırı istek anında KAPANMIŞ olmalı."""
        n = 0
        for req in self.request_log:
            now = req["now_ms"]
            for row in req["kline_rows"]:
                n += 1
                if int(row[6]) > now:
                    raise AssertionError(
                        "FUTURE DATA LEAK: kline close_time "
                        f"{row[6]} > istek anı {now}")
        return n


class ReplayResultStore:
    """Replay yürütme sonuçları — AYRI araştırma SQLite'ı (canlı DB DEĞİL).

    Tablolar: replay_runs / replay_cycle_events / replay_entry_attempts /
    replay_trades. Duvar saati YAZILMAZ (determinizm: aynı girdi → aynı
    satırlar; RiskManager'ın kendi risk_events.ts duvar saati denetim
    kaydıdır, karar girdisi değildir — raporda belirtilir)."""

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS replay_runs (
        run_id INTEGER PRIMARY KEY, params_json TEXT NOT NULL,
        code_hash TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS replay_cycle_events (
        run_id INTEGER NOT NULL, bar_ts INTEGER NOT NULL,
        cycle_id INTEGER NOT NULL, decision TEXT, universe INTEGER,
        liquid INTEGER, history_warm INTEGER, candidates INTEGER,
        long_candidates INTEGER, short_candidates INTEGER,
        funnel_json TEXT, PRIMARY KEY(run_id, bar_ts));
    CREATE TABLE IF NOT EXISTS replay_entry_attempts (
        run_id INTEGER NOT NULL, decision_id TEXT NOT NULL,
        cycle_id INTEGER NOT NULL, bar_ts INTEGER NOT NULL,
        symbol TEXT NOT NULL, direction INTEGER NOT NULL,
        candidate_rank INTEGER, result TEXT NOT NULL,
        reject_reason TEXT, notional REAL, PRIMARY KEY(run_id,
        decision_id));
    CREATE TABLE IF NOT EXISTS replay_trades (
        run_id INTEGER NOT NULL, decision_id TEXT NOT NULL,
        symbol TEXT NOT NULL, direction INTEGER NOT NULL,
        cycle_id INTEGER, entry_bar_ts INTEGER NOT NULL,
        entry_now_ms INTEGER NOT NULL, entry_ref_px REAL NOT NULL,
        entry_fill_px REAL NOT NULL, notional REAL NOT NULL,
        units REAL NOT NULL, stop_distance_pct REAL,
        exit_bar_ts INTEGER, exit_now_ms INTEGER, exit_ref_px REAL,
        exit_fill_px REAL, exit_reason TEXT, hold_bars INTEGER,
        gross_pnl_ref REAL, slippage_cost REAL, commission_cost REAL,
        funding_cost REAL, net_pnl REAL, ledger_realized REAL,
        mfe_pct REAL, mae_pct REAL, unrealized_pnl_mark REAL,
        sl_trigger TEXT, mark_trigger_price REAL, contract_open REAL,
        fill_ref REAL, mark_contract_gap_pct REAL, k3_partial INTEGER,
        PRIMARY KEY(run_id, decision_id));
    CREATE TABLE IF NOT EXISTS replay_decision_ts (
        run_id INTEGER NOT NULL, decision_id TEXT NOT NULL,
        symbol TEXT NOT NULL, cycle_id INTEGER,
        bar_ts INTEGER NOT NULL, decision_now_ms INTEGER NOT NULL,
        entry_bar_ts INTEGER, entry_now_ms INTEGER,
        feature_latest_closed_bar_ts INTEGER NOT NULL,
        liquidity_window_end_ts INTEGER, liquidity_n_obs INTEGER,
        liquidity_median_daily_qv REAL,
        PRIMARY KEY(run_id, decision_id));
    """

    def __init__(self, db_path: str):
        d = os.path.dirname(os.path.abspath(db_path))
        os.makedirs(d, exist_ok=True)
        self.db = sqlite3.connect(db_path)
        self.db.executescript(self.SCHEMA)
        self.db.commit()

    def start_run(self, params: dict, code_hash: str) -> int:
        cur = self.db.execute(
            "INSERT INTO replay_runs (params_json, code_hash) VALUES (?,?)",
            (json.dumps(params, sort_keys=True), code_hash))
        self.db.commit()
        return cur.lastrowid

    def log_cycle(self, run_id, summary):
        f = summary["funnel"]
        self.db.execute(
            "INSERT OR REPLACE INTO replay_cycle_events VALUES "
            "(?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, ((summary["ts"] // BAR_MS) - 1) * BAR_MS,
             summary["cycle_id"], summary["decision"],
             f["universe_eligible"], f["liquid"], f["history_warm"],
             f["candidates"], f["long_candidates"], f["short_candidates"],
             json.dumps(f, sort_keys=True)))
        self.db.commit()

    def log_attempt(self, run_id, dec_id, cycle_id, bar_ts, symbol,
                    direction, rank, result, reject_reason, notional):
        self.db.execute(
            "INSERT OR REPLACE INTO replay_entry_attempts VALUES "
            "(?,?,?,?,?,?,?,?,?,?)",
            (run_id, dec_id, cycle_id, bar_ts, symbol, direction, rank,
             result, reject_reason, notional))
        self.db.commit()

    def log_decision_ts(self, run_id, dec_id, symbol, cycle_id, bar_ts,
                        decision_now_ms, *, entry_bar_ts=None,
                        entry_now_ms=None, liquidity=None):
        """Look-ahead denetim kaydı (talimat 2026-12-06 §5) — karar başına
        beş zaman damgası: decision_now_ms (karar anı), entry_* (yalnız
        FILLED), feature_latest_closed_bar_ts (kararı besleyen son KAPALI
        bar — öznitelik anı), liquidity_window_end_ts + n_obs + medyan
        (likidite ölçümünün kapanış ucu). Tümü yalnız karar anında bilinen
        KAPALI veriden gelir; gelecek mum/hacim/funding bu kayıtta OLAMAZ
        (liquidity_point_in_time gelecek-guard'lıdır)."""
        liq = liquidity or {}
        self.db.execute(
            "INSERT OR REPLACE INTO replay_decision_ts VALUES "
            "(?,?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, dec_id, symbol, cycle_id, bar_ts, decision_now_ms,
             entry_bar_ts, entry_now_ms, bar_ts,
             liq.get("window_end_ts"), liq.get("n_obs"),
             liq.get("median_daily_qv")))
        self.db.commit()

    def open_trade(self, run_id, dec_id, symbol, direction, cycle_id,
                   entry_bar_ts, entry_now_ms, entry_ref_px, entry_fill_px,
                   notional, units, stop_distance_pct):
        self.db.execute(
            "INSERT OR REPLACE INTO replay_trades (run_id, decision_id,"
            " symbol, direction, cycle_id, entry_bar_ts, entry_now_ms,"
            " entry_ref_px, entry_fill_px, notional, units,"
            " stop_distance_pct) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, dec_id, symbol, direction, cycle_id, entry_bar_ts,
             entry_now_ms, entry_ref_px, entry_fill_px, notional, units,
             stop_distance_pct))
        self.db.commit()

    def close_trade(self, run_id, dec_id, *, exit_bar_ts, exit_now_ms,
                    exit_ref_px, exit_fill_px, exit_reason, hold_bars,
                    gross_pnl_ref, slippage_cost, commission_cost,
                    funding_cost, net_pnl, ledger_realized, mfe_pct,
                    mae_pct, sl_trigger=None, mark_trigger_price=None,
                    contract_open=None, fill_ref=None,
                    mark_contract_gap_pct=None, k3_partial=None):
        """K3 denetim alanları (sl_trigger/mark_trigger_price/contract_open/
        fill_ref/mark_contract_gap_pct/k3_partial) yalnız SL_EXIT işlemlerinde
        doludur; diğer çıkışlarda ve sansürlü kayıtlarda NULL."""
        self.db.execute(
            "UPDATE replay_trades SET exit_bar_ts=?, exit_now_ms=?,"
            " exit_ref_px=?, exit_fill_px=?, exit_reason=?, hold_bars=?,"
            " gross_pnl_ref=?, slippage_cost=?, commission_cost=?,"
            " funding_cost=?, net_pnl=?, ledger_realized=?, mfe_pct=?,"
            " mae_pct=?, sl_trigger=?, mark_trigger_price=?,"
            " contract_open=?, fill_ref=?, mark_contract_gap_pct=?,"
            " k3_partial=? WHERE run_id=? AND decision_id=?",
            (exit_bar_ts, exit_now_ms, exit_ref_px, exit_fill_px,
             exit_reason, hold_bars, gross_pnl_ref, slippage_cost,
             commission_cost, funding_cost, net_pnl, ledger_realized,
             mfe_pct, mae_pct, sl_trigger, mark_trigger_price,
             contract_open, fill_ref, mark_contract_gap_pct, k3_partial,
             run_id, dec_id))
        self.db.commit()

    def mark_trade_open_at_end(self, run_id, dec_id, *, last_bar_ts,
                               last_now_ms, mark_px, hold_bars, mfe_pct,
                               mae_pct, unrealized_pnl_mark):
        """Sansürlü işlem kaydı (OPEN_AT_END): replay sonu gerçek çıkış
        koşulu HENÜZ gerçekleşmemiş pozisyonlar için. Gerçekleşmiş PnL
        alanları (gross/net/maliyetler/ledger_realized) bilinçli olarak
        NULL kalır — yapay kapanış PnL'si ÜRETİLMEZ. exit_ref_px yalnız
        son-bar KAPANIŞ referansıdır (dolgu DEĞİL); unrealized_pnl_mark
        maliyet-siz mark-to-market brüt değerdir (ayrı etiketli)."""
        self.db.execute(
            "UPDATE replay_trades SET exit_bar_ts=?, exit_now_ms=?,"
            " exit_ref_px=?, exit_fill_px=NULL, exit_reason='OPEN_AT_END',"
            " hold_bars=?, gross_pnl_ref=NULL, slippage_cost=NULL,"
            " commission_cost=NULL, funding_cost=NULL, net_pnl=NULL,"
            " ledger_realized=NULL, mfe_pct=?, mae_pct=?,"
            " unrealized_pnl_mark=? WHERE run_id=? AND decision_id=?",
            (last_bar_ts, last_now_ms, mark_px, hold_bars, mfe_pct,
             mae_pct, unrealized_pnl_mark, run_id, dec_id))
        self.db.commit()

    def dump(self, table):
        return self.db.execute(f"SELECT * FROM {table}").fetchall()

    def close(self):
        self.db.close()


class SimulationExecution:
    """Emirsiz yürütme simülasyonu — GERÇEK üretim parçalarıyla.

    Kullanılan ÜRETİM kodu (kopya YOK):
      - canary_live.LiveCanary._brain_candidate_order_key (aday sıralama)
      - canary_risk.RiskManager (submit_order/enforce/close_position/
        note_funding/update_mark — 2/100/100/−5/−10 atomik kapı)
      - canary_brain_adapter.BrainDecisionSource (aday okuma, mode=ro)
    Simüle edilen: dolgu fiyatı (senaryo slippage). Borsa emir filtreleri
    modellenmez. Aynı-sembole ikinci açık pozisyon AÇILMAZ (üretim
    same-symbol/flat-doğrulama kapısı semantiği).
    """

    def __init__(self, data: HistoricalMarketData, *,
                 sim_ledger_path: str, brain_db_path: str,
                 store: ReplayResultStore, run_id: int,
                 max_age_ms: int = 5 * 3600 * 1000):
        self.data = data
        self.store = store
        self.run_id = run_id
        self.rm = RiskManager(sim_ledger_path)          # GERÇEK risk kapısı
        self.source = BrainDecisionSource(              # GERÇEK okuyucu
            db_path=brain_db_path, max_age_ms=max_age_ms,
            expected_model_version=MODEL_VERSION)
        self.consumed = set()          # decision_id dedup (üretim brainsig)
        self._target_dir = {}          # sembol → hedef yön (taşıma semantiği)
        self._pending_flip = {}        # sembol → pos_id (icra SONRAKİ bar)
        self._open_meta = {}           # pos_id → karar/denetim meta verisi
        self._exited_this_bar = set()

    # ---- hedef yön (üretim H1 semantiği: işaret değişince flip; sıfır/
    #      eksik veri önceki yönü TAŞIR; motor dir=0'dan başlar) -------------
    def _update_target_dirs(self, now_ms):
        for pos in self.rm.open_positions():
            sym = pos["symbol"]
            bars = self.data.bars_closed(sym, now_ms, 181)
            if len(bars) < 181:
                continue                   # warm-up dışı — yön bilinmez
            m = bars[-1][1] / bars[-181][1] - 1.0
            sig = 1 if m > 0 else (-1 if m < 0 else 0)
            if sig != 0:
                self._target_dir[sym] = sig

    # ---- bar işleme -----------------------------------------------------------
    def on_bar(self, bar_ts: int, now_ms: int):
        """Bir karar barında simülasyon adımları (üretim sırası: risk/çıkış
        önce, giriş sonra). Dönen dict denetim özetidir.

        K3 (2026-12-05): INTRABAR_SL_ENABLED iken adım 0 mark-fiyat
        tetikleyicili intrabar SL çalışır (öne kayıtlı konservatif
        sıralama: flip'ten ve funding'den ÖNCE). Kapalıyken eski
        close-only SL adım 3'te kalır (V5 varyantı)."""
        self._exited_this_bar = set()
        events = {"exits": [], "entries": [], "blocked": []}
        # mark güncelle (açık pozisyonlar — risk hesabı taze mark ister)
        for pos in self.rm.open_positions():
            c = self.data.close_asof(pos["symbol"], bar_ts, now_ms)
            if c is not None:
                self.rm.update_mark(pos["symbol"], c, now_ms)
        # 0) intrabar SL (K3): TETİKLEYİCİ mark fiyatı, DOLGU kontrat
        #    fiyatı — üretim workingType=MARK_PRICE sözleşmesi. Mark bu
        #    barda yoksa close vekili (k3_partial=1, sl_trigger='CLOSE').
        if INTRABAR_SL_ENABLED:
            for pos in self.rm.open_positions():
                sym = pos["symbol"]
                meta = self._open_meta.get(pos["pos_id"]) or {}
                stop_pct = meta.get("stop_distance_pct")
                if stop_pct is None:
                    continue
                d = pos["direction"]
                entry_px = pos["entry_px"]
                stop_level = entry_px * (1.0 - d * stop_pct / 100.0)
                m_lo = self.data.mark_low_asof(sym, bar_ts, now_ms)
                m_hi = self.data.mark_high_asof(sym, bar_ts, now_ms)
                c_open = self.data.open_asof(sym, bar_ts, now_ms)
                if (d > 0 and m_lo is not None) or \
                        (d < 0 and m_hi is not None):
                    touched = (m_lo <= stop_level if d > 0
                               else m_hi >= stop_level)
                    if touched:
                        # dolgu tahmini: kontrat açılışı stop'u AŞTIYSA
                        # (gap-through) açılış, değilse stop düzeyi.
                        # Kontrat açılışı yoksa (close-only veri) dolgu
                        # stop düzeyine düşer → INTRABAR_CONTRACT_FALLBACK.
                        gapped = (c_open is not None
                                  and (c_open < stop_level if d > 0
                                       else c_open > stop_level))
                        fill_ref = c_open if gapped else stop_level
                        sl_info = {
                            "sl_trigger": ("INTRABAR_MARK" if c_open
                                           is not None
                                           else "INTRABAR_CONTRACT_FALLBACK"),
                            "mark_trigger_price": stop_level,
                            "contract_open": c_open,
                            "fill_ref": fill_ref,
                            "mark_contract_gap_pct": (
                                round((c_open / stop_level - 1.0) * 100.0,
                                      6)
                                if gapped else 0.0),
                            "k3_partial": 0 if c_open is not None else 1,
                        }
                        self._exit(pos, bar_ts, now_ms, "SL_EXIT",
                                   exit_ref_px=fill_ref, sl_info=sl_info)
                        events["exits"].append({"symbol": sym,
                                                "reason": "SL_EXIT"})
                else:
                    # mark yok → kapanış vekili (veri yetersizliği etiketli)
                    close = self.data.close_asof(sym, bar_ts, now_ms)
                    if close is None:
                        continue
                    adverse = (-d * (close / entry_px - 1.0) * 100.0)
                    if adverse >= stop_pct:
                        sl_info = {
                            "sl_trigger": "CLOSE",
                            "mark_trigger_price": None,
                            "contract_open": c_open,
                            "fill_ref": close,
                            "mark_contract_gap_pct": None,
                            "k3_partial": 1,
                        }
                        self._exit(pos, bar_ts, now_ms, "SL_EXIT",
                                   exit_ref_px=close, sl_info=sl_info)
                        events["exits"].append({"symbol": sym,
                                                "reason": "SL_EXIT"})
        # 1) bekleyen flip çıkışları (bar B−1 kapanışında saptandı; üretimde
        #    B açılışında tüketilir — close-only vekil: B kapanışı)
        for sym, pos_id in list(self._pending_flip.items()):
            pos = self._pos_or_none(pos_id)
            self._pending_flip.pop(sym)
            if pos is not None and pos["status"] != "CLOSED":
                self._exit(pos, bar_ts, now_ms, "QUALITY_TARGET_FLIP_EXIT")
                events["exits"].append({"symbol": sym,
                                        "reason": "QUALITY_TARGET_FLIP_EXIT"})
        # 2) funding yerleşimi (açık pozisyon, bar başına taban maliyet —
        #    konservatif her-zaman-maliyet, üretim maliyet modeli semantiği;
        #    adım 0/1'de çıkan pozisyona bu barda funding tahakkuk ETMEZ)
        for pos in self.rm.open_positions():
            c = self.data.close_asof(pos["symbol"], bar_ts, now_ms) \
                or pos["entry_px"]
            cost = pos["units"] * c * FUNDING_FLOOR_PER_BAR / 100.0
            self.rm.note_funding(pos["pos_id"], now_ms, -cost)
        # 3) SL (close-only; yalnız INTRABAR_SL_ENABLED=False — V5) +
        #    SAFE_EXIT (enforce GERÇEK) + flip saptama
        self.rm.enforce(now_ms)
        self._update_target_dirs(now_ms)
        for pos in self.rm.open_positions():
            sym, pos_id = pos["symbol"], pos["pos_id"]
            close = self.data.close_asof(sym, bar_ts, now_ms)
            if close is None:
                continue            # sembol bu barda veri yok — dokunma
            self.rm.update_mark(sym, close, now_ms)
            meta = self._open_meta.get(pos_id) or {}
            stop_pct = meta.get("stop_distance_pct")
            adverse = (-pos["direction"] * (close / pos["entry_px"] - 1.0)
                       * 100.0)
            if not INTRABAR_SL_ENABLED and stop_pct is not None \
                    and adverse >= stop_pct:
                self._exit(pos, bar_ts, now_ms, "SL_EXIT",
                           sl_info={"sl_trigger": "CLOSE",
                                    "mark_trigger_price": None,
                                    "contract_open": self.data.open_asof(
                                        sym, bar_ts, now_ms),
                                    "fill_ref": close,
                                    "mark_contract_gap_pct": None,
                                    "k3_partial": 1})
                events["exits"].append({"symbol": sym, "reason": "SL_EXIT"})
                continue
            if pos["status"] == "SAFE_EXIT":
                self._exit(pos, bar_ts, now_ms, "SAFE_EXIT")
                events["exits"].append({"symbol": sym,
                                        "reason": "SAFE_EXIT"})
                continue
            tdir = self._target_dir.get(sym, 0)
            if tdir != 0 and tdir != pos["direction"]:
                self._pending_flip[sym] = pos_id
        # 4) HALT sonrası yeni giriş YOK (check_order GERÇEK kapı)
        # 5) girişler — ÜRETİM sıralamasıyla
        events["entries"], events["blocked"] = self._entries(bar_ts, now_ms)
        return events

    def _pos_or_none(self, pos_id):
        try:
            pos = self.rm._pos(pos_id)
            return pos if pos else None
        except (TypeError, sqlite3.Error):
            return None

    def _exit(self, pos, bar_ts, now_ms, reason, *, exit_ref_px=None,
              sl_info=None):
        """Çıkış icrası. exit_ref_px (K3 intrabar SL): çıkış referans düzeyi
        — stop düzeyi veya kontrat açılışı (gap-through). Verilmezse bar
        kapanışı (close-only vekil). sl_info: K3 denetim alanları
        (sl_trigger / mark_trigger_price / contract_open / fill_ref /
        mark_contract_gap_pct / k3_partial) — SL dışı çıkışlarda NULL."""
        close = self.data.close_asof(pos["symbol"], bar_ts, now_ms)
        if exit_ref_px is None:
            if close is None:
                return
            exit_ref_px = close
        slip = SLIPPAGE_SIDE_PCT / 100.0
        fill = exit_ref_px * (1.0 - pos["direction"] * slip)
        pos_id = pos["pos_id"]
        meta = self._open_meta.pop(pos_id, {})
        realized = self.rm.close_position(pos_id, fill, now_ms,
                                          exit_comm=0.0)
        dec_id = meta.get("decision_id")
        entry_ref = meta.get("entry_ref_px")
        notional = meta.get("notional")
        e_bar = meta.get("entry_bar_ts")
        if dec_id is None or entry_ref is None:
            return
        units = pos["units"]
        hold_bars = max(0, (bar_ts - e_bar) // BAR_MS)
        exit_comm = TAKER_FEE_PCT / 100.0 * units * fill
        entry_comm = TAKER_FEE_PCT / 100.0 * notional
        fund = self._funding_paid(pos_id)
        gross = pos["direction"] * units * (exit_ref_px - entry_ref)
        slip_cost = slip * (notional + units * fill)
        net = gross - slip_cost - entry_comm - exit_comm - fund
        # MFE/MAE: giriş barı SONRASI .. çıkış barı — kontrat OHLC'si varsa
        # bar ekstremleriyle, yoksa kapanışlarla (uydurma YOK)
        mfe = mae = None
        path = self._ohlc_path(pos["symbol"], e_bar, bar_ts)
        if path:
            rets = [pos["direction"] * (c / entry_ref - 1.0) * 100.0
                    for c in path]
            mfe, mae = round(max(rets), 6), round(min(rets), 6)
        si = sl_info or {}
        self.store.close_trade(
            self.run_id, dec_id, exit_bar_ts=bar_ts, exit_now_ms=now_ms,
            exit_ref_px=exit_ref_px, exit_fill_px=fill, exit_reason=reason,
            hold_bars=hold_bars, gross_pnl_ref=round(gross, 10),
            slippage_cost=round(slip_cost, 10),
            commission_cost=round(entry_comm + exit_comm, 10),
            funding_cost=round(fund, 10), net_pnl=round(net, 10),
            ledger_realized=round(realized, 10), mfe_pct=mfe, mae_pct=mae,
            sl_trigger=si.get("sl_trigger"),
            mark_trigger_price=si.get("mark_trigger_price"),
            contract_open=si.get("contract_open"),
            fill_ref=si.get("fill_ref"),
            mark_contract_gap_pct=si.get("mark_contract_gap_pct"),
            k3_partial=si.get("k3_partial"))
        self._exited_this_bar.add(pos["symbol"])

    def _entries(self, bar_ts, now_ms):
        fresh = self.source.fresh_candidates(now_ms=now_ms)
        entered, blocked = [], []
        if not fresh.get("ok"):
            return entered, blocked
        from canary_live import LiveCanary      # ÜRETİM sıralama anahtarı
        ordered = sorted(fresh["candidates"],
                         key=LiveCanary._brain_candidate_order_key)
        open_syms = {p["symbol"] for p in self.rm.open_positions()}
        for rank, dec in enumerate(ordered, start=1):
            if dec.decision_id in self.consumed:
                continue
            self.consumed.add(dec.decision_id)
            rec = dec.record or {}
            # look-ahead denetim kaydı (2026-12-06 §5): karar anındaki
            # point-in-time likidite ölçümü + zaman damgaları. Giriş
            # gerçekleşirse entry alanları aşağıda GÜNCELLENİR.
            liq = self.data.liquidity_point_in_time(dec.symbol, now_ms)
            self.store.log_decision_ts(
                self.run_id, dec.decision_id, dec.symbol, dec.cycle_id,
                bar_ts, now_ms, liquidity=liq)
            ref = rec.get("price")
            if ref is None or self.data.close_asof(dec.symbol, bar_ts,
                                                   now_ms) is None:
                self.store.log_attempt(self.run_id, dec.decision_id,
                                       dec.cycle_id, bar_ts, dec.symbol,
                                       dec.direction, rank, "REJECTED",
                                       "NO_REF_PRICE", None)
                blocked.append((dec.decision_id, "NO_REF_PRICE"))
                continue
            if dec.symbol in open_syms or dec.symbol in self._exited_this_bar:
                # üretim same-symbol/flat-doğrulama kapısı semantiği
                why = ("SAME_SYMBOL_OPEN" if dec.symbol in open_syms
                       else "SAME_SYMBOL_FLAT_WAIT")
                self.store.log_attempt(self.run_id, dec.decision_id,
                                       dec.cycle_id, bar_ts, dec.symbol,
                                       dec.direction, rank, "REJECTED",
                                       why, None)
                blocked.append((dec.decision_id, why))
                continue
            sug = dec.suggested_notional
            notional = ENTRY_NOTIONAL_CAP if sug is None \
                else min(float(sug), ENTRY_NOTIONAL_CAP)
            slip = SLIPPAGE_SIDE_PCT / 100.0
            fill = ref * (1.0 + dec.direction * slip)
            # mark'ı tazele (üretimde risk döngüsü premiumIndex mark'ını
            # sürekli örnekler; check_order taze mark ister — vekil: karar
            # barı kapanışı)
            self.rm.update_mark(dec.symbol, ref, now_ms)
            try:
                pos_id = self.rm.submit_order(          # GERÇEK kapı
                    dec.symbol, dec.direction, notional, fill, now_ms,
                    entry_comm=TAKER_FEE_PCT / 100.0 * notional)
            except OrderRejected as e:
                self.store.log_attempt(self.run_id, dec.decision_id,
                                       dec.cycle_id, bar_ts, dec.symbol,
                                       dec.direction, rank, "REJECTED",
                                       str(e), notional)
                blocked.append((dec.decision_id, str(e)))
                continue
            self.store.log_attempt(self.run_id, dec.decision_id,
                                   dec.cycle_id, bar_ts, dec.symbol,
                                   dec.direction, rank, "FILLED",
                                   None, notional)
            # §5: giriş gerçekleşti — entry zaman damgalarıyla güncelle
            self.store.log_decision_ts(
                self.run_id, dec.decision_id, dec.symbol, dec.cycle_id,
                bar_ts, now_ms, entry_bar_ts=bar_ts, entry_now_ms=now_ms,
                liquidity=liq)
            self.store.open_trade(
                self.run_id, dec.decision_id, dec.symbol, dec.direction,
                dec.cycle_id, bar_ts, now_ms, ref, fill, notional,
                notional / fill, (dec.sizing or {}).get(
                    "stop_distance_pct"))
            self._open_meta[pos_id] = {
                "decision_id": dec.decision_id, "entry_ref_px": ref,
                "notional": notional, "entry_bar_ts": bar_ts,
                "stop_distance_pct": (dec.sizing or {}).get(
                    "stop_distance_pct")}
            open_syms.add(dec.symbol)
            entered.append({"decision_id": dec.decision_id,
                            "symbol": dec.symbol, "pos_id": pos_id})
        return entered, blocked

    # ---- yardımcılar ---------------------------------------------------------
    def _funding_paid(self, pos_id):
        row = self.rm.db.execute(
            "SELECT COALESCE(SUM(amount),0) FROM funding WHERE pos_id=?",
            (pos_id,)).fetchone()
        return -row[0]

    def _close_path(self, symbol, e_bar, x_bar):
        out = []
        ts = e_bar + BAR_MS
        while ts <= x_bar:
            c = self.data.close_asof(symbol, ts, None)   # ölçüm (son-sonra)
            if c is not None:
                out.append(c)
            ts += BAR_MS
        return out

    def _ohlc_path(self, symbol, e_bar, x_bar):
        """MFE/MAE fiyat yolu — giriş barı SONRASI .. çıkış barı. Kontrat
        OHLC'si varsa barın high/low/close'unu birden (ekstremler ölçülür);
        3'lü demet veride yalnız kapanışlar (ölçüm — karar girdisi DEĞİL)."""
        out = []
        ts = e_bar + BAR_MS
        while ts <= x_bar:
            hi = self.data.high_asof(symbol, ts, None)
            lo = self.data.low_asof(symbol, ts, None)
            c = self.data.close_asof(symbol, ts, None)
            if hi is not None and lo is not None and c is not None:
                out.extend((hi, lo, c))
            elif c is not None:
                out.append(c)
            ts += BAR_MS
        return out

    def mark_open_at_end(self, bar_ts, now_ms):
        """Replay sonu: hâlâ AÇIK pozisyonları yapay biçimde KAPATMAZ —
        sansürlü (censored / OPEN_AT_END) olarak işaretler (Görev 11.1
        düzeltmesi B: gerçek çıkış koşulu gerçekleşmediği sürece gerçekleşmiş
        PnL ÜRETİLMEZ).

        - Sim defterinde pozisyon AÇIK kalır (close_position ÇAĞRILMAZ —
          ledger'da gerçekleşmiş PnL yazılmaz).
        - replay_trades satırı: exit_reason='OPEN_AT_END'; gerçekleşmiş
          PnL/maliyet alanları NULL; yalnız MFE/MAE (close-only yol) ve
          maliyet-siz mark-to-market brüt değer (unrealized_pnl_mark)
          kaydedilir — bunlar ölçüm alanlarıdır, gerçekleşmiş PnL DEĞİL.
        - Ufuk sonuçları shadow tarafında kendi PENDING akışıyla ölçülür;
          buradaki mark fiyatı kararlara GİRMEZ."""
        for pos in self.rm.open_positions():
            meta = self._open_meta.get(pos["pos_id"]) or {}
            dec_id = meta.get("decision_id")
            if dec_id is None:
                continue
            mark_px = self.data.close_asof(pos["symbol"], bar_ts, now_ms)
            if mark_px is None:
                mark_px = pos.get("entry_px")
            if mark_px is None:
                continue
            e_bar = meta.get("entry_bar_ts")
            entry_ref = meta.get("entry_ref_px")
            if e_bar is None or entry_ref is None:
                continue
            units = pos["units"]
            hold_bars = max(0, (bar_ts - e_bar) // BAR_MS)
            unrealized = pos["direction"] * units * (mark_px - entry_ref)
            mfe = mae = None
            path = self._ohlc_path(pos["symbol"], e_bar, bar_ts)
            if path:
                rets = [pos["direction"] * (c / entry_ref - 1.0) * 100.0
                        for c in path]
                mfe, mae = round(max(rets), 6), round(min(rets), 6)
            self.store.mark_trade_open_at_end(
                self.run_id, dec_id, last_bar_ts=bar_ts,
                last_now_ms=now_ms, mark_px=mark_px, hold_bars=hold_bars,
                mfe_pct=mfe, mae_pct=mae,
                unrealized_pnl_mark=round(unrealized, 10))


class ReplayEngine:
    """Replay motoru: gerçek BrainRunner.run_cycle + SimulationExecution
    + gölge kayıt entegrasyonunu bar bar sürer."""

    def __init__(self, data: HistoricalMarketData, *,
                 work_dir: str, spread_scenario: str = "base",
                 brain_db_name: str = "replay_brain.db",
                 sim_ledger_name: str = "replay_sim_ledger.db",
                 store_name: str = "replay_results.db"):
        os.makedirs(work_dir, exist_ok=True)
        self.data = data
        self.work_dir = work_dir
        self.brain_db_path = os.path.join(work_dir, brain_db_name)
        self.sim_ledger_path = os.path.join(work_dir, sim_ledger_name)
        self.store_path = os.path.join(work_dir, store_name)
        for p in (self.brain_db_path, self.sim_ledger_path,
                  self.store_path):
            if os.path.exists(p):
                os.remove(p)          # taze koşu — determinizm kanıtına uygun
        self.clock = ReplayClock()
        self.session = HistoricalSession(data, self.clock)
        log_dir = os.path.join(work_dir, "logs")
        # RateScheduler pacer'ı devre dışı (ağ YOK — karar girdisi değil;
        # üretim bütçesi 400 yalnız canlı ağ tavlama kaygısıdır).
        self.runner = BrainRunner(
            db_path=self.brain_db_path, log_dir=log_dir,
            weight_budget_1m=10 ** 9,
            session=self.session, sleep=lambda s: None, now_ms=self.clock,
            canary_db_path=self.sim_ledger_path)
        self.store = ReplayResultStore(self.store_path)
        self.run_id = self.store.start_run(
            {"spread_scenario": spread_scenario,
             "symbols": len(data.symbols),
             "grid_bars": len(data.grid),
             "limitations": data.limitations,
             "rate_pacer": "disabled (no network; not a decision input)"},
            strategy_code_hash())
        self.sim = SimulationExecution(
            data, sim_ledger_path=self.sim_ledger_path,
            brain_db_path=self.brain_db_path, store=self.store,
            run_id=self.run_id)

    def run(self, start_bar_index: int, end_bar_index: int):
        """Karar barları [start, end) — grid indeksleri. İlk karar barı
        en az KLINES_LIMIT bar bağlamdan SONRA olmalıdır (warm-up dışı)."""
        if start_bar_index < KLINES_LIMIT:
            raise ValueError(f"start_bar_index ({start_bar_index}) "
                             f"< KLINES_LIMIT ({KLINES_LIMIT}) — 180 bar "
                             "warm-up performansa GİRMEMELİ")
        out = []
        for i in range(start_bar_index, min(end_bar_index,
                                            len(self.data.grid))):
            bar_ts = self.data.grid[i]
            now = decision_now_ms(bar_ts)
            self.clock.set(now)
            # sim defterini checkpoint et — beyin mode=ro WAL okuyabilsin
            # (üretimde beyin canary DB'sini mode=ro okur; aynı sözleşme)
            self.sim.rm.db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            summary = self.runner.run_cycle()
            self.store.log_cycle(self.run_id, summary)
            events = self.sim.on_bar(bar_ts, now)
            out.append({"bar_ts": bar_ts, "cycle_id": summary["cycle_id"],
                        "decision": summary["decision"], **events})
        return out

    def finish(self, end_bar_index: int):
        """Run sonu: açık pozisyonları sansürle (OPEN_AT_END) — yapay
        kapanış PnL'si ÜRETİLMEZ (Görev 11.1 düzeltmesi B)."""
        idx = min(end_bar_index, len(self.data.grid)) - 1
        bar_ts = self.data.grid[idx]
        self.sim.mark_open_at_end(bar_ts, decision_now_ms(bar_ts))


def trade_accounting(store: ReplayResultStore, run_id=None) -> dict:
    """Replay işlem muhasebesi ÖZETİ — dürüst ayrıştırma (Görev 11.1
    düzeltmeleri B+E):

    - gerçekleşmiş (REAL exits: SL/SAFE/FLIP) ve sansürlü (OPEN_AT_END)
      işlemler AYRI raporlanır; sansürlere gerçekleşmiş PnL YAZILMAZ;
    - maliyetler SENARYO sabitleridir (ölçülmüş DEĞİL) — etiket taşınır;
      brüt (gross_pnl_ref, komisyon-siz referans) ile net AYRI verilir;
    - ölçülmüş maliyet YALNIZ gerçek (canlı) işlem muhasebesinde olur —
      replay'de yoktur, 'measured' alanı daima None'dur (uydurma YOK).
    """
    db = store.db
    q = ("SELECT exit_reason, COUNT(*), ROUND(SUM(gross_pnl_ref),6),"
         " ROUND(SUM(commission_cost),6), ROUND(SUM(slippage_cost),6),"
         " ROUND(SUM(funding_cost),6), ROUND(SUM(net_pnl),6),"
         " ROUND(SUM(ledger_realized),6) FROM replay_trades"
         " WHERE exit_reason IS NOT NULL AND exit_reason != 'OPEN_AT_END'")
    args = ()
    if run_id is not None:
        q += " AND run_id=?"
        args = (run_id,)
    q += " GROUP BY exit_reason"
    real = {}
    for (reason, n, gross, comm, slip, fund, net, led) in \
            db.execute(q, args).fetchall():
        real[reason] = {"n": n, "gross_pnl_ref": gross,
                        "commission_cost_scenario": comm,
                        "slippage_cost_scenario": slip,
                        "funding_cost_scenario": fund, "net_pnl": net,
                        "ledger_realized": led}
    q2 = ("SELECT COUNT(*), ROUND(SUM(unrealized_pnl_mark),6) FROM"
          " replay_trades WHERE exit_reason='OPEN_AT_END'")
    args2 = ()
    if run_id is not None:
        q2 += " AND run_id=?"
        args2 = (run_id,)
    n_open, unref = db.execute(q2, args2).fetchone()
    # K3 dökümü: SL tetikleyici mekanizması + mark-eksik (close vekili) oranı
    # (GROUP BY 1 — kernelsiz aggregate tüm satırları TEK gruba basardı;
    # yakalayan test: tests/test_intrabar_stop_20261205.py
    # SchemaAdditivityTests.test_accounting_sl_trigger_breakdown)
    where3 = " WHERE exit_reason='SL_EXIT'"
    where4 = " WHERE exit_reason='SL_EXIT' AND k3_partial=1"
    args3 = args4 = ()
    if run_id is not None:
        where3 += " AND run_id=?"
        where4 += " AND run_id=?"
        args3 = args4 = (run_id,)
    q3 = ("SELECT COALESCE(sl_trigger,'NONE'), COUNT(*) FROM replay_trades"
          + where3 + " GROUP BY 1")
    q4 = "SELECT COUNT(*) FROM replay_trades" + where4
    sl_trig = {t: n for t, n in db.execute(q3, args3).fetchall()}
    k3_partial_n = db.execute(q4, args4).fetchone()[0]
    return {
        "realized_exits": real,
        "realized_total_net_pnl": round(
            sum(v["net_pnl"] or 0.0 for v in real.values()), 6),
        "censored_open_at_end": {
            "n": n_open,
            "unrealized_pnl_mark_gross_no_costs": unref,
            "note": "gerçekleşmiş PnL DEĞİL — çıkış koşulu henüz gerçekleşmedi"},
        "sl_trigger_counts": sl_trig,
        "k3_partial_n": k3_partial_n,
        "cost_basis": "SENARYO (slippage %0,03/yön + komisyon %0,05/yön + "
                      "funding tabanı %0,005/bar) — ölçülmüş DEĞİL",
        "measured_costs": None,
    }
