#!/usr/bin/env python3
"""canary_brain_runner.py — CANARY AI BRAIN gölge tarama servisi (VPS).

TAM EVREN tarayıcı: Binance USDⓈ-M LIVE_ELIGIBLE sözleşmelerin tamamını
(keşif anında 519; sınır YOK) her 4h bar kapanışından sonra tarar ve her
sembol+yön için PredictionRecord üretir (canary_brain.PredictionRecord).
EMİR YOKTUR; canlı giriş zincirine, canary_live'a, canlı canary DB'sine
YAZMAZ. Araştırma belleği AYRI SQLite dosyasıdır (BRAIN_DB).

TASARIM — DURUMSUZ DÖNGÜ (stateless-per-cycle):
  Her döngü sıfırdan inşa edilir: exchangeInfo keşfi → piyasa anlık
  görüntüleri (24hr/bookTicker/premiumIndex — HEPSİ tek-istek TAM liste) →
  likidite/spread kapısı → kalan semboller için 410 barlık kline replay
  (donmuş H1 motoru + BLOK32 kalite modeli) → iki yön değerlendirmesi →
  adaylar için dinamik boyutlama (canary_brain_sizing). Restart/stale-state
  hata sınıfları YOKTUR; her döngü kendi kanıtını taşır.

RATE LİMİT (ölçülmüş gerçek ağırlıklar, 2026-11-26):
  exchangeInfo=1, ticker/24hr(TÜM)=35, bookTicker(TÜM)=2,
  premiumIndex(TÜM)=10, klines limit=410=2 (limit≤499 → 2).
  Kaynak: X-MBX-USED-WEIGHT-1M delta ölçümü (yerel makineden public GET).
  Bütçe: kayan 60s penceresinde BRAIN_WEIGHT_BUDGET_1M (varsayılan 400;
  IP başına 2400/dk limitinin çok altında — aynı IP'teki futures-canary
  servisi premiumIndex'i ~120/dk tüketir). Kontrolsüz polling YOKTUR:
  bütün çağrılar RateScheduler token-bucket'ından geçer.

HESAP VERİSİ (opsiyonel, salt-okunur): BINANCE_KEY/SECRET varsa
B.1 transport'u ile /fapi/v3/balance (ağırlık 5) okunur — availableBalance
boyutlama tavanı için. Yoksa/yanıtsızsa boyutlama tavanı UNVERIFIED
işaretlenir (fail-open YALNIZ gölge kayıt içindir; canlı emir YOKTUR).

Korelasyon girdisi: açık canary pozisyonları canary DB'sindenSalt-OKUNUR
(mode=ro) okunur; korelasyon aday/tutulan sembollerin motor close
geçmişinden (son 180 log-getiri) Pearson olarak hesaplanır. Okunamazsa
held_positions=[] + uyarı.

CLI:
  python3 canary_brain_runner.py --once [--json]   # tek döngü
  python3 canary_brain_runner.py --serve           # 4h bar kapanışına hizalı
"""
import argparse
import json
import math
import os
import sqlite3
import sys
import time
from collections import deque
from typing import Optional

import requests

from contract_discovery import (discover_contracts, LIVE_ELIGIBLE,
                                VENUE_FAPI)
from canary_brain import (BrainScanner,
                          gate_market_data_integrity,
                          gate_execution_reasons,
                          eligible_symbols, cycle_decision,
                          DECISION_CANDIDATE, DECISION_REJECTED,
                          BR_INSUFFICIENT_HISTORY,
                          BR_COSTS_EXCEED_EXPECTED_EDGE,
                          BR_ILLIQUID_24H,
                          BR_STALE_MARKET_DATA,
                          EXECUTION_STATUS_ELIGIBLE,
                          EXECUTION_STATUS_BLOCKED,
                          PredictionRecord,
                          roundtrip_cost_pct,
                          calibration_confidence, MODEL_VERSION)
from canary_brain_sizing import SizingBrain
# GİRİŞ karar kaynağı etiketi — OPERATÖR KARARI 2026-12-23: "v2"
# (Academic V2) arşive kaldırıldı (archive/v2/); validate_entry_source
# "v2"yi bilinçli REDder (legacy'ye sessiz geri düşüş YOK, fail-closed).
# HYP-031 (2026-12-24): yeni giriş kaynağı — haftalık kesitsel momentum.
from canary_entry_source import (ENTRY_SOURCE_LEGACY,
                                 ENTRY_SOURCE_HYP031,
                                 validate_entry_source)
from canary_hyp031 import (HOLD_H, HYP031_MODEL_ID, HYP031_REGIME,
                           KLINES_LIMIT_1H, MIN_CROSS_SECTION,
                           HYP031_STATUS_OK,
                           compute_cross_section, resolve_week,
                           select_quartiles)

# AŞAMA 7 (S7-D) 2026-11-28: public GET transport retry üst sınırı —
# canary_exchange ile AYNI politika (geçici ağ/5xx; 4xx retry YOK).
PUBLIC_GET_RETRY_ATTEMPTS = 3
from h1_adapter import H1SignalEngine
from canary_risk import MAX_POSITION_NET_LOSS, MAX_CANARY_NET_LOSS
import canary_quality as cq

BAR_MS = 4 * 3600 * 1000

# HYP-031 arm'i (2026-12-25 kök neden düzeltmeleri — K2/K3):
#   K2: likidite tabanı prereg keşif aralığından (50k–200k; 200k → 156.2
#       bps/hafta). Legacy 5M eşiği kartilin %84'ünü (SHORT) öldürüyordu.
#       Varsayılan 200k — aralığın temkinli ucu; env ile değiştirilebilir.
#   K3: confidence eski V2 8-sembol kalibrasyonundan (0.2209) DEĞİL,
#       sabit 1.0'dan gelir (HYP-031'in kendi kanıtı: keşif 164 bps/hafta,
#       t=3.30; forward OOS kalibrasyonu henüz yok — uydurulmaz).
#       Stop, tutma ufkuna (holding_H=168h = 42×4h bar) ölçeklenir:
#       stop_sigma_mult_haftalik = BRAIN_STOP_SIGMA_MULT × √42
#       (varsayılan 2 × 6.48 ≈ 12.96 → 2σ_haftalık). 5 USDT'lik pozisyon
#       risk bütçesi sabit kaldığından bu, stop'u haftalık gürültünün
#       dışına taşır (2σ_4h = 0.31σ_haftalık stop haftalık tutmada ~%76
#       olasılıkla tetiklenirdi) ve notional = 5/stop → 5-15 USDT.
#       Daha büyük notional operatör risk-bütçesi kararıdır.
HYP031_CONFIDENCE = 1.0
DEFAULT_HYP031_MIN_QUOTE_VOLUME_24H = 200_000.0
DEFAULT_HYP031_HOLD_BARS = HOLD_H / 4.0        # 42 × 4h bar
# K3 emniyet sınırları (canary_brain_sizing max_stop_pct / min_notional):
#   HYP031_MAX_STOP_PCT: haftalık ölçekli stop üst sınırı. Yüksek-vol
#     sembolde 12.96×σ_4h > %100 olabiliyordu → koruma stop fiyatı ≤0.
#   HYP031_MIN_NOTIONAL: koruma stop'u sabit 5 USDT bütçeden türer
#     (mesafe = 5/notional); notional ≥ 6.25 → mesafe ≤ %80 → LONG stop
#     fiyatı > 0 güvenli. Sizing etkin riski 5 USDT'yi AŞMAZ.
HYP031_MAX_STOP_PCT = 50.0
HYP031_MIN_NOTIONAL = 6.25
# F1(i) (2026-12-25 kaptan denetimi — operatör onayı): ham stop mesafesi
# HYP031_MAX_STOP_PCT tavanını AŞAN (çiğ 12.96×σ_4h > %50; σ_4h > %3.86)
# aday REDDEDİLİR. Gerekçe: tavanlı grupta bariyer 2σ_hafta'nın altına iner
# (P(temas) ort %19.2; EV −0.81 $/hf) — tavansızda %4.6; EV +0.04 $/hf.
# Bu bir eşik İCADI DEĞİL: mevcut HYP031_MAX_STOP_PCT'in türevi. Legacy
# arm'i etkilemez. Sapma belgesi: results/operator_waiver_hyp031_f1_f5b_f3_*.json.
HYP031_STOP_CAPPED = "HYP031_STOP_CAPPED"
# F5b (2026-12-25 kaptan denetimi — operatör onayı): maliyet > prereg
# keşif kenarı (164.4 bps/hafta; hyp031_mom_max_turn_robust.json pooled net)
# olan aday REDDEDİLİR — funding uçları (SUPERUSDT %12.99/hf, EGLD %1.73/hf…)
# maliyeti kenarın üstüne çıkarır; expected_net None olduğundan legacy
# BR_COSTS_EXCEED_EXPECTED_EDGE karşılaştırması HYP-031'de yoktu.
HYP031_COST_EDGE_MAX_BPS = 164.4
# 2026-12-25 (kaptan denetimi F2d): yön simetrisi brain kaydında görünür —
# açık pozisyonu olan yöndeki aday kayda HYP031_DIRECTION_OCCUPIED nedeniyle
# REJECTED yazılır (canary_live'daki simetri kapısı yürütme anında yine SON
# SÖZ sahibi — bu yalnız kayıt/funnel dürüstlüğü + erken eleme).
HYP031_DIRECTION_OCCUPIED = "HYP031_DIRECTION_OCCUPIED"

# EK AŞAMA B (K2) 2026-11-29: korelasyon hizalama politikası sabitleri.
# Ortak timestamp'te ardışık-bar getiri çifti alt sınırı — altında korelasyon
# HESAPLANMAZ (None; korelasyon=0 VARSAYILMAZ — sizing None'u 1.0
# konservatif sayar, bkz. canary_brain_sizing).
MIN_CORR_SAMPLES = 60


def corr_aligned(a_ts, a_closes, b_ts, b_closes, *,
                 bar_ms=BAR_MS, min_samples=MIN_CORR_SAMPLES):
    """İki close serisini ORTAK bar timestamp'lerine göre hizalar ve log
    getirileri AYNI iki ardışık bar arasında hesaplar (Pearson).

    Eski _corr (EK AŞAMA B öncesi, run_cycle içi) her iki diziyi dizin
    0'dan zip'liyordu: aday TAM closes (~410 bar), tutulan son 181 bar
    olduğundan adayın EN ESKİ 180 getirisi tutulanın pencere-i en eski
    180 getirisiyle eşleşiyordu — farklı dönemler korele ediliyordu,
    correlation haircut fiilen anlamsızdı (dış inceleme K2).

    Politika:
    - hizalama YALNIZCA ortak timestamp'te; herhangi bir seride duplicate
      ts → None (belirsiz veri).
    - getiri yalnız Δts == bar_ms olan ardışık ORTAK barlar arasında
      hesaplanır — aradaki eksik bar örnek ÜRETMEZ (boşluk atlanır).
    - NaN/Infinity/<=0 kapanış → None; sabit seri (varyans 0) → None.
    - ortak örnek < min_samples → None.
    - giriş sırası karışıklığına dayanıklı (içte zamana göre sıralanır).
    Dönüş: [-1, 1] korelasyonu veya None.
    """
    if len(a_ts) != len(a_closes) or len(b_ts) != len(b_closes):
        return None                       # seri/ts uzunluk çelişkisi
    a_map = {}
    for t, c in zip(a_ts, a_closes):
        if t in a_map:
            return None                   # duplicate ts — belirsiz
        a_map[t] = c
    b_map = {}
    for t, c in zip(b_ts, b_closes):
        if t in b_map:
            return None
        b_map[t] = c
    common = sorted(t for t in a_map if t in b_map)
    ra, rb = [], []
    for t0, t1 in zip(common, common[1:]):
        if t1 - t0 != bar_ms:
            continue                      # arada eksik bar — getiri YOK
        ca0, ca1 = a_map[t0], a_map[t1]
        cb0, cb1 = b_map[t0], b_map[t1]
        if not all(math.isfinite(v) and v > 0
                   for v in (ca0, ca1, cb0, cb1)):
            return None                   # NaN/∞/geçersiz kapanış
        ra.append(math.log(ca1 / ca0))
        rb.append(math.log(cb1 / cb0))
    n = len(ra)
    if n < min_samples:
        return None
    ma, mb = sum(ra) / n, sum(rb) / n
    cov = sum((x - ma) * (y - mb) for x, y in zip(ra, rb))
    va = sum((x - ma) ** 2 for x in ra)
    vb = sum((y - mb) ** 2 for y in rb)
    if va <= 0 or vb <= 0:
        return None                       # sabit seri
    return cov / math.sqrt(va * vb)
BASE = "https://fapi.binance.com"

# ölçülmüş endpoint ağırlıkları (modül docstring'i — tekrar ölçme gerekmez;
# scheduler bunları bütçeler)
W_EXCHANGE_INFO = 1
W_TICKER_24H = 35
W_BOOK_TICKER = 2
W_PREMIUM = 10
W_KLINES_410 = 2
# HYP-031: 1h kline (limit 600 → 500≤limit≤1000 bandı, ağırlık 5).
# Haftalık önbellek sayesinde bu ağırlık haftada BİR kez harcanır
# (~520 sembol × 5 ≈ 2600 ağırlık ≈ 7 dk @ 400/dk bütçe).
W_KLINES_1H = 5

KLINES_LIMIT = 410            # lookback 180 + alt pencereler + sigma/vol
MARKET_SNAPSHOT_DELAY_S = 60  # bar kapanışı sonrası anlık görüntü gecikmesi


class RateScheduler:
    """Kayan 60s penceresinde ağırlık token-bucket (kontrollü polling).
    clock/sleep enjekte edilebilir (testlerde sahte zaman).

    EK AŞAMA D (K14) 2026-11-29: weight/budget doğrulaması eklendi —
    bütçeyi aşan tek ağırlık eskiden SONSUZ sleep döngüsüne sokardı
    (used+weight<=budget hiç doğru olamazdı); artık hızlı ValueError
    (yapılandırma hatası açık, loglanabilir; sessiz donma YOK)."""

    def __init__(self, budget_per_min: int, sleep=None, clock=None):
        # K14: bütçe pozitif tamsayı olmalı — 0/negatif yapılandırma
        # hatasıdır (budget=0 ile her acquire sonsuz beklerdi)
        if isinstance(budget_per_min, bool) \
                or not isinstance(budget_per_min, int):
            raise ValueError(
                f"RateScheduler: budget_per_min int olmalı "
                f"(got {type(budget_per_min).__name__})")
        if budget_per_min <= 0:
            raise ValueError(
                f"RateScheduler: budget_per_min > 0 olmalı "
                f"(got {budget_per_min})")
        self.budget = budget_per_min
        self._win = deque()          # (ts_ms, weight)
        self._sleep = sleep or time.sleep
        self._clock = clock or time.time
        self.used_total = 0
        self.calls = 0
        self.last_used_weight_1m = None

    def _prune(self, now_ms):
        while self._win and now_ms - self._win[0][0] > 60_000:
            self._win.popleft()

    def acquire(self, weight: int):
        """Ağırlık yerleştirir; bütçe aşılacaksa pencere boşalana dek bekler.

        K14 fail-fast: weight pozitif int ve <= bütçe olmalı; değilse
        ValueError (bekleme YOK). Geçerli ağırlıkta kayan pencere
        davranışı değişmedi — geçerli isteklerin toplamı rate bütçesini
        asla aşmaz."""
        if isinstance(weight, bool) or not isinstance(weight, int):
            raise ValueError(
                f"RateScheduler.acquire: weight int olmalı "
                f"(got {type(weight).__name__})")
        if weight <= 0:
            raise ValueError(
                f"RateScheduler.acquire: weight > 0 olmalı (got {weight})")
        if weight > self.budget:
            raise ValueError(
                "RateScheduler.acquire: CONFIGURATION ERROR — istek "
                f"ağırlığı ({weight}) dakikalık bütçeyi ({self.budget}) "
                "aşıyor; istek asla yerleştirilemez (eski kod burada "
                "SONSUZ beklerdi). BRAIN_WEIGHT_BUDGET_1M / çağrı "
                "ağırlıklarını kontrol edin.")
        while True:
            now = int(self._clock() * 1000)
            self._prune(now)
            used = sum(w for _, w in self._win)
            if used + weight <= self.budget:
                self._win.append((now, weight))
                self.used_total += weight
                self.calls += 1
                return
            oldest = self._win[0][0]
            wait_s = (oldest + 60_000 - now) / 1000.0 + 0.05
            self._sleep(max(0.05, wait_s))

    def note_used_weight(self, header_value: Optional[str]):
        """Gerçek X-MBX-USED-WEIGHT-1M telemetrisi (bütçe ayrı tutulur —
        paylaşılan IP'te başka trafik olabilir; scheduler kendi penceresini
        aşmaz, header yalnız İZLEME içindir)."""
        if header_value:
            try:
                self.last_used_weight_1m = int(header_value)
            except (TypeError, ValueError):
                pass


class BrainDB:
    """Araştırma belleği — canlı canary DB'sinden TAMAMEN AYRI dosya."""

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS brain_cycles (
        cycle_id INTEGER PRIMARY KEY,
        ts INTEGER NOT NULL, decision TEXT NOT NULL,
        universe_eligible INTEGER, market_data_covered INTEGER,
        liquid INTEGER, history_warm INTEGER, scored INTEGER,
        candidates INTEGER, long_candidates INTEGER, short_candidates INTEGER,
        rejected INTEGER, no_trade_symbols INTEGER,
        model_version TEXT, funnel_json TEXT, notes_json TEXT);
    CREATE TABLE IF NOT EXISTS prediction_records (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        cycle_id INTEGER NOT NULL, ts INTEGER NOT NULL,
        symbol TEXT NOT NULL, direction INTEGER NOT NULL,
        decision TEXT NOT NULL, record_json TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_pr_cycle ON prediction_records(cycle_id);
    CREATE INDEX IF NOT EXISTS idx_pr_sym ON prediction_records(symbol, ts);
    """

    def __init__(self, db_path: str):
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self.db = sqlite3.connect(db_path)
        self.db.executescript(self.SCHEMA)
        self.db.commit()

    def next_cycle_id(self) -> int:
        row = self.db.execute(
            "SELECT COALESCE(MAX(cycle_id),0) FROM brain_cycles").fetchone()
        return int(row[0]) + 1

    def write_cycle(self, summary: dict, records):
        with self.db:
            self.db.execute(
                "INSERT OR REPLACE INTO brain_cycles VALUES (?,?,?,?,?,?,?,?,"
                "?,?,?,?,?,?,?,?)",
                (summary["cycle_id"], summary["ts"], summary["decision"],
                 summary["universe_eligible"], summary["market_data_covered"],
                 summary["liquid"], summary["history_warm"],
                 summary["scored"], summary["candidates"],
                 summary["long_candidates"], summary["short_candidates"],
                 summary["rejected"], summary["no_trade_symbols"],
                 summary["model_version"],
                 json.dumps(summary["funnel"]), json.dumps(summary["notes"])))
            for r in records:
                self.db.execute(
                    "INSERT INTO prediction_records (cycle_id, ts, symbol,"
                    " direction, decision, record_json) VALUES (?,?,?,?,?,?)",
                    (r.cycle_id, r.ts, r.symbol, r.direction, r.decision,
                     json.dumps(r.to_dict())))

    def close(self):
        self.db.close()


class BrainRunner:
    def __init__(self, *, db_path: str, log_dir: str,
                 weight_budget_1m: int = 400,
                 min_quote_volume_24h: float = 5_000_000.0,
                 max_spread_pct: float = 0.10,
                 market_max_age_ms: int = 120_000,
                 stop_sigma_mult: float = 2.0,
                 hyp031_min_quote_volume_24h: float =
                 DEFAULT_HYP031_MIN_QUOTE_VOLUME_24H,
                 hyp031_stop_sigma_mult: Optional[float] = None,
                 canary_db_path: Optional[str] = None,
                 account_key: Optional[str] = None,
                 account_secret: Optional[str] = None,
                 scanner_artifact_path: Optional[str] = None,
                 entry_source: str = ENTRY_SOURCE_LEGACY,
                 session=None, sleep=None, now_ms=None):
        self.session = session or requests.Session()
        self.sched = RateScheduler(weight_budget_1m, sleep=sleep)
        # EK AŞAMA D (K14) 2026-11-29: config compatibility — bilinen en
        # ağır endpoint ağırlığı bütçeye sığmalı; sığmıyorsa BAŞLANGIÇTA
        # hızlı hata (yanlış BRAIN_WEIGHT_BUDGET_1M ile sessiz donma /
        # sonsuz bekleme YOK). acquire seviyesinde dinamik koruma da var.
        heaviest = max(W_EXCHANGE_INFO, W_TICKER_24H, W_BOOK_TICKER,
                       W_PREMIUM, W_KLINES_410, W_KLINES_1H,
                       5)   # 5 = imzalı balance
        if heaviest > weight_budget_1m:
            raise ValueError(
                f"BrainRunner: weight_budget_1m ({weight_budget_1m}) "
                f"bilinen en ağır endpoint ağırlığından ({heaviest}: "
                "ticker/24hr) küçük — scheduler bu isteği asla "
                "yerleştiremez (K14). BRAIN_WEIGHT_BUDGET_1M'i "
                "kontrol edin.")
        # serve() döngü uykusu da enjekte edilebilir (testte sahte saat)
        self._serve_sleep = sleep or time.sleep
        self.scanner = BrainScanner(min_quote_volume_24h=min_quote_volume_24h,
                                    max_spread_pct=max_spread_pct)
        self.sizing = SizingBrain(stop_sigma_mult=stop_sigma_mult)
        # HYP-031 arm'i (2026-12-25 K2/K3): arm'e özgü likidite tabanı +
        # haftalık ufka ölçekli stop mesafesi. Legacy `self.sizing` ve
        # `self.scanner` DEĞİŞMEZ.
        self.hyp031_min_quote_volume_24h = hyp031_min_quote_volume_24h
        self.hyp031_stop_sigma_mult = (
            hyp031_stop_sigma_mult if hyp031_stop_sigma_mult is not None
            else stop_sigma_mult * math.sqrt(DEFAULT_HYP031_HOLD_BARS))
        self.sizing_hyp031 = SizingBrain(
            stop_sigma_mult=self.hyp031_stop_sigma_mult,
            max_stop_pct=HYP031_MAX_STOP_PCT,
            min_notional=HYP031_MIN_NOTIONAL)
        self.market_max_age_ms = market_max_age_ms
        self.canary_db_path = canary_db_path
        self.account_key = account_key
        self.account_secret = account_secret
        # AŞAMA 3 (2026-12-11) + P0 (2026-12-12): ayrı tarayıcı servisi
        # (canary_scanner.py / futures-canary-scanner.timer) dondurulmuş
        # TAM EVREN artefaktı (v2 — üst-iki sınırı kaldırıldı).
        # None → eski tam-keşif davranışı (test/replay uyumluluğu);
        # ayarlıysa artefakt GEÇERSİZ/bayatsa yeni aday ÜRETİLMEZ
        # (fail-closed — evren sözleşmesi tarayıcıdan gelir).
        self.scanner_artifact_path = scanner_artifact_path
        # P0 ULTRA (BÖLÜM F): ENTRY karar kaynağı — operatör env'i
        # CANARY_ENTRY_SOURCE. Bilinmeyen/arşivlenmiş değer BAŞLANGIÇTA
        # hızlı hata — sessiz varsayılan dönüş YOK (signal_source K1
        # deseni). OPERATÖR KARARI 2026-12-23: "v2" arşive kaldırıldı —
        # validate_entry_source bilinçli RED verir.
        try:
            self.entry_source = validate_entry_source(entry_source)
        except ValueError as e:
            raise ValueError(f"BrainRunner: {e} (env CANARY_ENTRY_SOURCE "
                             "kontrol edin)")
        self.db = BrainDB(db_path)
        self.log_dir = log_dir
        os.makedirs(log_dir, exist_ok=True)
        self._now_ms = now_ms or (lambda: int(time.time() * 1000))
        # HYP-031: haftalık 1h bar önbelleği — {"week": R, "bars": {...}}.
        # Kesit faktörleri T_R çapa barında DONAR; hafta içinde yeniden
        # hesap YOK (restart → soğuk önbellek → bir kez yeniden çekilir;
        # idempotent — aynı hafta aynı kesit).
        self._hyp031_cache = None

    # ---- ağ (bütün çağrılar scheduler'dan) --------------------------------
    def _get(self, path, params=None, weight=1):
        """Public GET — AŞAMA 7 (S7-D) 2026-11-28: geçici ağ/5xx hatasında
        sınırlı transport retry (her deneme RateScheduler'dan geçer —
        ağırlık hesabı doğru kalır). Eski kod tek ConnectionError'da tüm
        519-sembol döngüyü düşürüyordu (harcanan ağırlık + 300s beklemeden
        yeniden tarama). 4xx retry EDİLMEZ: 429'a üstüne vurmak IP ban'ını
        uzatır (doc); döngü-düzeyi 300s geri çekilme zaten var (serve)."""
        for attempt in range(1, PUBLIC_GET_RETRY_ATTEMPTS + 1):
            self.sched.acquire(weight)
            try:
                r = self.session.get(BASE + path, params=params, timeout=30)
            except requests.RequestException:
                if attempt < PUBLIC_GET_RETRY_ATTEMPTS:
                    continue
                raise
            if r.status_code >= 500 and attempt < PUBLIC_GET_RETRY_ATTEMPTS:
                continue
            self.sched.note_used_weight(
                r.headers.get("X-MBX-USED-WEIGHT-1M"))
            r.raise_for_status()
            return r.json()

    def _log(self, name, obj):
        with open(os.path.join(self.log_dir, name), "a") as f:
            f.write(json.dumps(obj, ensure_ascii=False) + "\n")

    # ---- döngü adımları ------------------------------------------------------
    def _universe(self):
        """Evren kaynağı — P0-B (2026-12-13): TAM EVREN, analiz/execution AYRI.

        1) scanner_artifact_path AYARLIYSA (üretim: CANARY_SCANNER_ARTIFACT):
           evren = artefaktın TAM evreni (v3: her kayıt analysis /
           execution_eligible / status + AYRI neden listeleri taşır) ∪
           tutulan pozisyon sembolleri (korelasyon/boyutlama gözlemi).
           Sayı sınırı YOK. ANALİZ evreninin TAMAMI (analysis=True —
           execution engelliler DAHİL) işlenir ve skorlanır; tarayıcının
           execution nedenleri (SC_FILTERS_*/SC_FUNDING_EXTREME) sembol
           başına scanner_ok.artifact_exec_reasons içinde run_cycle'a
           taşınır — bunlar skoru DEĞİL, yalnız emir öncesini etkiler.
           Artefakt YOK/bayat/bozuksa/eski şema → ([], None, red-bilgisi):
           yeni aday ÜRETİLMEZ (fail-closed), tutulan semboller de
           işlenemez — koşu kaydı gerekçeyi taşır. 8 sembole sessiz
           geri dönüş YOK.
        2) ayarlı DEĞİLSE: eski tam-keşif davranışı AYNEN (exchangeInfo →
           discover_contracts → eligible_symbols; test/replay uyumluluğu).
        Dönen: (symbols, discovery | None, scanner_info | None).
        """
        if self.scanner_artifact_path:
            from canary_scanner import load_valid_artifact
            art, reason = load_valid_artifact(
                self.scanner_artifact_path, self._now_ms())
            if art is None:
                return [], None, {"scanner_red": reason}
            uni = art["universe"]
            sym_list = [c["symbol"] for c in uni]
            held, _ = self._held_positions()
            symbols = list(dict.fromkeys(sym_list + held))
            return symbols, None, {
                "scanner_ok": {
                    "tag": art["integrity_tag"][:12],
                    "generated_at_ms": art["generated_at_ms"],
                    "universe_n": len(uni),
                    "eligible_n": sum(
                        1 for c in uni
                        if c.get("status") == EXECUTION_STATUS_ELIGIBLE),
                    "analysis_n": sum(1 for c in uni if c.get("analysis")),
                    "universe": sym_list,
                    # P0-B: tarayıcının execution nedenleri — beyin kendi
                    # likidite/spread kontrolünü karar-anı anlık görüntüsünden
                    # YENİDEN hesaplar; SC_* nedenleri yalnız buradan gelir
                    "artifact_exec_reasons": {
                        c["symbol"]: list(c.get("execution_reasons") or [])
                        for c in uni},
                    "stats": art["stats"],
                }}
        info = self._get("/fapi/v1/exchangeInfo", None, W_EXCHANGE_INFO)
        res = discover_contracts(fapi_info=info, dapi_info=None)
        return eligible_symbols(res), res, None

    def _market_snapshots(self):
        tickers = self._get("/fapi/v1/ticker/24hr", None, W_TICKER_24H)
        books = self._get("/fapi/v1/ticker/bookTicker", None, W_BOOK_TICKER)
        premium = self._get("/fapi/v1/premiumIndex", None, W_PREMIUM)
        return ({t["symbol"]: t for t in tickers if "symbol" in t},
                {b["symbol"]: b for b in books if "symbol" in b},
                {p["symbol"]: p for p in premium if "symbol" in p})

    def _klines_closed(self, symbol, now_ms):
        rows = self._get("/fapi/v1/klines",
                         {"symbol": symbol, "interval": "4h",
                          "limit": KLINES_LIMIT}, W_KLINES_410)
        out = []
        for k in rows:
            open_ts, close_time = int(k[0]), int(k[6])
            if close_time <= now_ms:      # yalnız TAM kapanmış barlar
                out.append((open_ts, float(k[4]), float(k[7])))
        return out

    def _account_snapshot(self):
        """Opsiyonel salt-okunur bakiye (VPS'te imzalı GET; yerelde -2015
        olur → None döner, kayıt UNVERIFIED işaretlenir)."""
        if not (self.account_key and self.account_secret):
            return None
        try:
            from canary_account_adapter import BinanceHttpTransport
            from canary_account_model import (parse_balance_v3,
                                              SnapshotMetadata)
            t = BinanceHttpTransport(self.account_key, self.account_secret)
            self.sched.acquire(5)          # /fapi/v3/balance ağırlığı
            resp = t.signed_get("/fapi/v3/balance")
            meta = SnapshotMetadata(
                source_name="brain-runner", endpoint="/fapi/v3/balance",
                request_started_at_ms=resp.request_started_at_ms,
                response_received_at_ms=resp.response_received_at_ms,
                local_receive_time_ms=resp.response_received_at_ms,
                source_update_time_ms=None,
                note="brain hesap okumasi (salt-okunur)")
            bal = parse_balance_v3(resp.body, meta)
            usdt = bal.usdt()
            if usdt is None:
                return None
            return {"available_balance": usdt.availableBalance,
                    "cross_wallet": usdt.crossWalletBalance,
                    "balance": usdt.balance}
        except Exception:
            return None

    def _held_positions(self):
        """Açık canary pozisyonları — canlı DB'den SALT-OKUNUR (mode=ro).
        Yazma YOKTUR. Okunamazsa [] + uyarı."""
        if not self.canary_db_path or not os.path.exists(self.canary_db_path):
            return [], "canary_db yok"
        try:
            con = sqlite3.connect(
                f"file:{self.canary_db_path}?mode=ro", uri=True)
            try:
                rows = con.execute(
                    "SELECT symbol FROM positions WHERE status IN "
                    "('OPEN','SAFE_EXIT')").fetchall()
                return [r[0] for r in rows], None
            finally:
                con.close()
        except sqlite3.Error as e:
            return [], f"canary_db okunamadı: {e}"

    def _held_sides(self):
        """Açık/SAFE_EXIT pozisyonların yönleri — canlı DB'den SALT-OKUNUR
        (mode=ro). {symbol: direction}. Okunamazsa {} (yön simetrisi kaydı
        bilgilendirici erken elemedir; yürütme kapısı canary_live'da)."""
        if not self.canary_db_path or not os.path.exists(self.canary_db_path):
            return {}
        try:
            con = sqlite3.connect(
                f"file:{self.canary_db_path}?mode=ro", uri=True)
            try:
                rows = con.execute(
                    "SELECT symbol, direction FROM positions WHERE status IN "
                    "('OPEN','SAFE_EXIT')").fetchall()
                return {r[0]: int(r[1]) for r in rows}
            finally:
                con.close()
        except sqlite3.Error:
            return {}

    def _ledger_budgets(self):
        """AŞAMA 5 (S5-B) 2026-11-28: kalan risk bütçeleri canary
        defterinden (SALT-OKUNUR mode=ro). Eski kod sizing'e SABİT
        position_budget_remaining=5.0 / total_budget_remaining=10.0
        geçiriyordu — defterde tüketilmiş bütçe (realized zarar/komisyon/
        funding/açık pozisyon SL riski) yok sayılırdı → beyin önerisi
        aşırı boyutlanır, canary check_order emri ANINDA reddederdi.

        Konservatif alt sınır: KAPALI pozisyon = −realized + komisyonlar
        − funding; AÇIK/SAFE_EXIT pozisyon = SL bütçe tavanı − funding
        (en kötü durum; mark uPnL KULLANILMAZ — beyin canary mark
        kaynağına güvenmez, aşırı iyimserlik YOK). Okunamazsa
        (None, None, gerekçe) → boyutlama SR_NO_RISK_BUDGET ile reddeder
        (fail-closed). Son savunma daima canary check_order'dur."""
        if not self.canary_db_path or not os.path.exists(self.canary_db_path):
            return None, None, "canary_db yok"
        try:
            con = sqlite3.connect(
                f"file:{self.canary_db_path}?mode=ro", uri=True)
            try:
                rows = con.execute(
                    "SELECT pos_id, symbol, direction, status, realized,"
                    " entry_comm, exit_comm FROM positions").fetchall()
                per = {}
                total = 0.0
                for (pos_id, sym, direction, status, realized,
                        entry_comm, exit_comm) in rows:
                    fund = con.execute(
                        "SELECT COALESCE(SUM(amount),0) FROM funding "
                        "WHERE pos_id=?", (pos_id,)).fetchone()[0]
                    if status == "CLOSED":
                        consumed = (-(realized or 0.0) + (entry_comm or 0.0)
                                    + (exit_comm or 0.0) - (fund or 0.0))
                    else:            # OPEN / SAFE_EXIT — en kötü durum
                        consumed = MAX_POSITION_NET_LOSS - (fund or 0.0)
                    key = (sym, int(direction))
                    per[key] = per.get(key, 0.0) + consumed
                    total += consumed
                return per, total, None
            finally:
                con.close()
        except sqlite3.Error as e:
            return None, None, f"canary_db okunamadı: {e}"

    # ---- boyutlama (legacy akıştan ÇIKARMA; davranış birebir) ----------------
    def _size_direction(self, s, d, gates, closes, sigma_bar, bar_ts_s,
                        held_risk, held_series, account, budget_per,
                        budget_total_consumed, hold_bars=None,
                        sizing=None, confidence=None):
        """Maliyet + korelasyon + bütçe sözleşmeleriyle yön boyutlaması.
        Legacy run_cycle bloğundan kelimesi kelimesine ÇIKARILDİ (V2 yolu
        aynı sözleşmeyi paylaşır — ayrı boyutlama mantığı İCAT EDİLMEZ).
        hold_bars (opsiyonel): maliyet modelinin tutma-süresi girdisi.
        None → legacy kalibrasyon beklentisi (cq_model_hold_bars; mevcut
        çağrıların davranışı DEĞİŞMEZ). HYP-031 arm'i prereg holding_H'yi
        (168h = 42×4h bar) geçirir — kendi tutma sözleşmesi budur.
        sizing / confidence (2026-12-25 K3, opsiyonel): HYP-031 arm'i
        KENDİ sizing motorunu (haftalık ufka ölçekli stop) ve sabit
        confidence=1.0'ı geçirir; None → legacy davranış BİREBİR
        (self.sizing + calibration_confidence(d)).
        Dönüş: SizingBrain çıktısı | None (maliyet hesaplanamadı)."""
        costs = roundtrip_cost_pct(
            gates[s].spread_pct, gates[s].last_funding_rate,
            hold_bars if hold_bars is not None else cq_model_hold_bars(d))
        if costs is None:
            return None
        held = []
        for hs, hr in held_risk.items():
            corr = None
            if s != hs and hs in held_series:
                hts, hcl = held_series[hs]
                corr = corr_aligned(bar_ts_s, closes, hts, hcl)
            held.append((corr, hr))
        # AŞAMA 5 (S5-B): kalan bütçeler defterden; sabit 5/10 DEĞİL
        pos_rem = (0.0 if budget_per is None else max(
            0.0, MAX_POSITION_NET_LOSS
            - budget_per.get((s, d), 0.0)))
        tot_rem = (0.0 if budget_per is None else max(
            0.0, MAX_CANARY_NET_LOSS
            - (budget_total_consumed or 0.0)))
        return (sizing or self.sizing).size(
            price=gates[s].price, sigma_bar=sigma_bar,
            roundtrip_cost_pct=costs,
            position_budget_remaining=pos_rem,
            total_budget_remaining=tot_rem,
            confidence=(confidence if confidence is not None
                        else calibration_confidence(d)),
            held_positions=held,
            available_balance=(account or {}).get("available_balance"),
            brackets=None,     # bracket entegrasyonu takip; canlı emir
                                # yokken tavan UNVERIFIED kalabilir
            )

    # ---- HYP-031 arm'i (haftalık kesitsel momentum) ---------------------------
    def _klines_closed_1h(self, symbol, now_ms):
        """1h kline — yalnız TAM kapanmış barlar (close_time ≤ now; PIT).
        Dönüş: {open_ts: (close, quote_volume)}. Limit 600 (≥505 bar
        gereken: 336h lookback + hafta-içi pay) → tek istek."""
        rows = self._get("/fapi/v1/klines",
                         {"symbol": symbol, "interval": "1h",
                          "limit": KLINES_LIMIT_1H}, W_KLINES_1H)
        out = {}
        for k in rows:
            open_ts, close_time = int(k[0]), int(k[6])
            if close_time <= now_ms:
                out[open_ts] = (float(k[4]), float(k[7]))
        return out

    def _hyp031_bars(self, analysis, now_ms, week):
        """Haftalık 1h bar önbelleği. Kesit faktörleri T_R çapa barında
        DONAR — hafta içinde aynı kesit yeniden hesaplanmaz; yalnız hafta
        değişince (veya soğuk başlangıç/restart) yeniden çekilir. Çağrı
        yalnız resolve_week OK döndükten sonra yapılır (çapa barı kapanmış
        → çekilen pencere T_R'yi içerir). Dönüş: (bars, fetch_errors)."""
        if self._hyp031_cache is not None \
                and self._hyp031_cache["week"] == week:
            return self._hyp031_cache["bars"], {}
        bars = {}
        errors = {}
        for s in analysis:
            try:
                bars[s] = self._klines_closed_1h(s, now_ms)
            except Exception as e:
                errors[s] = f"{type(e).__name__}"
        self._hyp031_cache = {"week": week, "bars": bars}
        return bars, errors

    def _hyp031_records(self, cycle_id, now_ms, analysis, gates,
                        exec_reasons, engine, warm, bar_ts, held_risk,
                        held_series, account, budget_per,
                        budget_total_consumed, held_sides=None):
        """HYP-031 kayıt üretimi — donmuş prereg sözleşmesi.

        - Hafta çözümü resolve_week ile (R≥2 + çapa barı KAPANMIŞ; değilse
          aday ÜRETİLMEZ — fail-closed, not kayda geçer).
        - Kayıt YALNIZ kartil üyelerine (üst kk LONG, alt kk SHORT);
          signal_score = composite_z. expected_net UYDURULMAZ (None) —
          hyp031 dalında sıralama composite_z üzerindedir (brain_runner
          _global_ranking_key + canary_live order key hyp031 dalları).
        - Adaylık kapıları: veri bütünlüğü (gate) + 4h replay warm
          (sigma/boyutlama girdisi) + maliyet hesaplanabilir + execution
          engeli YOK (P0-B: skor üretilir, engel yalnız adaylığı bağlar).
          Çıkış RİSK KATMANINDA (V2 T6 deseni: giriş kaynağı çıkış
          söylemez); haftalık rotasyon kartil değişimiyle doğal olur.
        - BİLİNÇLİ üretim eşlemesi (belgeli): prereg'in eş-ağırlık
          dolar-nötr bacakları → eş-sayı kartil bacakları + mevcut
          pozisyon-başına risk bütçesi (canary_brain_sizing). YENİ
          boyutlama sistemi icat EDİLMEZ.
        Dönüş: (records, candidates, info) — info funnel gözlemlenebilirliği."""
        info = {"source": ENTRY_SOURCE_HYP031,
                "model_id": HYP031_MODEL_ID}
        records = []
        candidates = []
        status, week, t_anchor = resolve_week(now_ms)
        info["week"] = week
        info["anchor_open_ms"] = t_anchor
        info["status"] = status
        if status != HYP031_STATUS_OK:
            info["note"] = (f"hyp031 {status} (week={week}) — aday "
                            "ÜRETİLMEDİ (fail-closed)")
            return records, candidates, info
        bars, fetch_errors_1h = self._hyp031_bars(analysis, now_ms, week)
        info["bars_fetched"] = len(bars)
        info["bars_fetch_errors"] = len(fetch_errors_1h)
        comp, factors = compute_cross_section(bars, t_anchor)
        info["cross_section_n"] = len(factors)
        if comp is None:
            info["note"] = (f"hyp031 kesit {len(factors)} sembol < "
                            f"{MIN_CROSS_SECTION} — aday ÜRETİLMEDİ "
                            "(fail-closed)")
            return records, candidates, info
        longs, shorts = select_quartiles(comp)
        info["long_quartile"] = longs
        info["short_quartile"] = shorts
        # F2d (2026-12-25): yön simetrisi gözlemlenebilirliği — açık
        # pozisyon yönleri canary DB'den (salt-okunur) okunur; o yöndeki
        # adaylar kayda HYP031_DIRECTION_OCCUPIED nedeniyle REJECTED
        # yazılır. Yürütme anındaki SON SÖZ canary_live simetri kapısında
        # kalır (bu okuma döngü-başı anlık görüntüdür — pozisyon döngü
        # içinde kapanabilir/açılabilir; kayıt dürüstlüğü + erken eleme).
        held_sides = held_sides or {}
        held_dirs = sorted({int(v) for v in held_sides.values()})
        info["held_directions"] = held_dirs
        direction_blocked = []
        for sym, d in ([(s, 1) for s in longs]
                       + [(s, -1) for s in shorts]):
            _ex = tuple(exec_reasons.get(sym, ()))
            if d in held_dirs:
                _ex = _ex + (
                    f"{HYP031_DIRECTION_OCCUPIED}:direction={d} "
                    "(aynı yönde açık pozisyon — 1L+1S simetri)",)
                direction_blocked.append(sym)
            rec = self._hyp031_record(
                sym, d, cycle_id=cycle_id, now_ms=now_ms, week=week,
                t_anchor=t_anchor, composite_z=comp[sym],
                factors=factors[sym], gates=gates,
                exec_reasons=_ex,
                engine=engine, warm=warm.get(sym, False),
                bar_ts=bar_ts, held_risk=held_risk,
                held_series=held_series, account=account,
                budget_per=budget_per,
                budget_total_consumed=budget_total_consumed)
            records.append(rec)
            if rec.decision == DECISION_CANDIDATE:
                candidates.append(rec)
        info["direction_blocked"] = sorted(direction_blocked)
        return records, candidates, info

    def _hyp031_record(self, s, d, *, cycle_id, now_ms, week, t_anchor,
                       composite_z, factors, gates, exec_reasons, engine,
                       warm, bar_ts, held_risk, held_series, account,
                       budget_per, budget_total_consumed):
        """Tek kartil üyesi için PredictionRecord (legacy evaluate kapı
        düzeninin HYP-031 eşlemesi: veri → geçmiş → maliyet → execution)."""
        gate = gates.get(s)
        reasons = []
        sizing_out = None
        sigma_bar = None
        closes = None
        if gate is None or not gate.eligible:
            reasons.extend(gate.reasons if gate is not None
                           else ("BR_GATE_REJECTED:not_in_analysis",))
        if not warm or s not in engine.symbols:
            reasons.append(BR_INSUFFICIENT_HISTORY)
        else:
            st = engine._state(s)
            closes = st["closes"]
            sigma_bar = (math.sqrt(st["var"])
                         if st["var"] is not None and st["var"] > 0
                         else None)
            if sigma_bar is None:
                reasons.append(f"{BR_INSUFFICIENT_HISTORY}:sigma_unavailable")
        # maliyet modeli: prereg holding_H = 168h = 42×4h bar (legacy
        # kalibrasyon tutma beklentisi hyp031 kaydına AKTARILMAZ)
        # K5 notu (2026-12-25): canlı maliyet modeli (taker 2×0.05% +
        # slipaj 2×0.03% + funding 42×0.005% ≈ 37 bps) prereg'in 20 bps
        # varsayımından yüksektir — forward raporlamada prereg kıyası bu
        # farkla okunmalıdır (kayıtta görünür: expected_transaction_costs_pct).
        costs = (roundtrip_cost_pct(gate.spread_pct,
                                    gate.last_funding_rate, HOLD_H / 4.0)
                 if gate is not None else None)
        if costs is None:
            reasons.append(f"{BR_COSTS_EXCEED_EXPECTED_EDGE}:"
                           "costs_uncomputable")
        elif costs * 100.0 > HYP031_COST_EDGE_MAX_BPS:
            # F5b (2026-12-25 — operatör onayı): maliyet prereg keşif
            # kenarının (164.4 bps/hafta) üstünde → aday REDDEDİLİR.
            # K5 notu: costs %-nokta cinsindendir (0.37 = 37 bps).
            # Eşik prereg'den türetilmiştir (uydurma yok); yalnız HYP-031
            # arm'inde uygulanır — legacy'nin BR_COSTS_EXCEED_EXPECTED_EDGE
            # karşılaştırması DEĞİŞMEZ.
            reasons.append(f"{BR_COSTS_EXCEED_EXPECTED_EDGE}:"
                           f"costs={costs * 100.0:.1f}bps>"
                           f"{HYP031_COST_EDGE_MAX_BPS:.1f}bps")
        elif not reasons and sigma_bar is not None and closes is not None:
            # K3 (2026-12-25): arm'e özgü sizing — haftalık ufka ölçekli
            # stop (sizing_hyp031) + sabit confidence=1.0 (eski V2 8-sembol
            # kalibrasyonu 0.2209 HYP-031'e UYGULANMAZ).
            sizing_out = self._size_direction(
                s, d, gates, closes, sigma_bar, bar_ts[s], held_risk,
                held_series, account, budget_per, budget_total_consumed,
                hold_bars=HOLD_H / 4.0,
                sizing=self.sizing_hyp031, confidence=HYP031_CONFIDENCE)
            # F1(i) (2026-12-25 — operatör onayı): çiğ stop HYP031_MAX_STOP_PCT
            # tavanını aşan (yüksek-vol) aday REDDEDİLİR. Tavanlı grupta
            # bariyer 2σ_hafta altına iner → P(temas) %19.2, EV −0.81 $/hf
            # (tavansız: %4.6, +0.04). Tavan uygulandığında sizing çıktısı
            # `STOP_CAPPED:` uyarısı taşır — uyarı varlığı reddin kanıtıdır.
            if sizing_out is not None and any(
                    str(w).startswith("STOP_CAPPED:")
                    for w in (sizing_out.get("warnings") or [])):
                reasons.append(
                    f"{HYP031_STOP_CAPPED}:"
                    f"{sizing_out.get('stop_distance_pct')}%="
                    f"{HYP031_MAX_STOP_PCT}%")
            # F2b (2026-12-25): boyutlama BAŞARISIZ (ör. SR_NO_RISK_BUDGET —
            # risk bütçesi dolu) aday kaydında KALICI neden olarak yazılır →
            # kayıt CANDIDATE değil REJECTED olur. Önceden kayıt CANDIDATE
            # görünüyor, blok yalnız canary_live runtime'ında (BRAIN_SIZING
            # _NOT_OK) kalıyordu — "210 sinyal" yanılsaması. Kayıt ve
            # yürütme artık aynı gerçeği söyler; bütçe açılınca yeni döngü
            # yeni decision_id ile yeniden değerlendirir.
            if sizing_out is not None and not sizing_out.get("ok"):
                reasons.extend(sizing_out.get("reasons")
                               or ["SR_SIZING_NOT_OK"])
        # P0-B: execution engelleri skor ÜRETİLDİKTEN sonra adaylığı bağlar
        reasons.extend(exec_reasons)
        decision = (DECISION_REJECTED if reasons else DECISION_CANDIDATE)
        return PredictionRecord(
            symbol=s, direction=d, ts=now_ms, cycle_id=cycle_id,
            decision=decision, regime=HYP031_REGIME,
            signal_score=(round(composite_z, 6)
                          if math.isfinite(composite_z) else None),
            quality_threshold=None, quality_pass=None,
            calibrated_probability=None, probability_is_calibrated=False,
            expected_gross_return_pct=None, expected_net_return_pct=None,
            expected_transaction_costs_pct=(round(costs, 4)
                                            if costs is not None else None),
            funding_estimate_pct=None, slippage_estimate_pct=None,
            prediction_uncertainty_pct=None,
            stop_distance_pct=(sizing_out or {}).get("stop_distance_pct"),
            expected_holding_bars=HOLD_H / 4.0,
            expected_holding_hours=float(HOLD_H),
            rejection_reasons=tuple(reasons),
            model_version=HYP031_MODEL_ID,
            price=(gate.price if gate is not None else None),
            spread_pct=(gate.spread_pct if gate is not None else None),
            quote_volume_24h=(gate.quote_volume_24h
                              if gate is not None else None),
            market_data_age_ms=(gate.market_data_age_ms
                                if gate is not None else None),
            last_funding_rate=(gate.last_funding_rate
                               if gate is not None else None),
            momentum=factors.get("mom"), sigma_bar=sigma_bar,
            sizing=sizing_out,
            execution_status=(EXECUTION_STATUS_BLOCKED if exec_reasons
                              else (EXECUTION_STATUS_ELIGIBLE
                                    if gate is not None and gate.eligible
                                    else None)),
            source=ENTRY_SOURCE_HYP031,
            notes=(f"hyp031 week={week} anchor={t_anchor}",))

    # ---- ana döngü -------------------------------------------------------------
    def run_cycle(self) -> dict:
        t_start = self._now_ms()
        cycle_id = self.db.next_cycle_id()
        notes = []

        # 1) evren (P0 2026-12-12: tarayıcı artefaktı AYARLIYSA dondurulmuş
        # TAM EVREN ∪ tutulan semboller; red → boş evren, fail-closed)
        symbols, discovery, scanner_info = self._universe()
        if scanner_info and "scanner_red" in scanner_info:
            notes.append(f"tarayıcı artefaktı RED — yeni aday ÜRETİLMEDİ "
                         f"(fail-closed): {scanner_info['scanner_red']}")
        # 2) piyasa anlık görüntüleri
        tickers, books, premium = self._market_snapshots()
        now_ms = self._now_ms()

        # 3) VERİ BÜTÜNLÜĞÜ kapısı — P0-B (2026-12-13): analiz evreni.
        #    Likidite/spread burada KONTROL EDİLMEZ (operatör talimatı:
        #    düşük likidite/yüksek spread/aşırı funding analiz öncesi
        #    eleme nedeni DEĞİLDİR). Yalnız veri bütünlüğü/tazelik RED
        #    eder → sembol DATA_INSUFFICIENT (skor ÜRETİLMEZ).
        gates = {}
        analysis = []
        for s in symbols:
            g = gate_market_data_integrity(
                s, ticker=tickers.get(s), book=books.get(s),
                premium=premium.get(s), now_ms=now_ms,
                max_age_ms=self.market_max_age_ms)
            gates[s] = g
            if g.eligible:
                analysis.append(s)

        # P0-B: EXECUTION nedenleri — strateji skorundan BAĞIRSIZ
        # hesaplanır (karar-anı anlık görüntüsünden likidite/spread +
        # tarayıcının SC_* nedenleri) ve SKORLAMADAN SONRA yalnız emir
        # öncesi engele bağlanır. Held semboller için de hesaplanır
        # (gözlem/korelasyon akışı etkilenmez; engel yalnız YENİ giriş
        # adaylığına uygulanır).
        artifact_exec = ((scanner_info or {}).get("scanner_ok", {})
                         .get("artifact_exec_reasons", {}))
        _hyp031_exec = self.entry_source == ENTRY_SOURCE_HYP031
        exec_reasons = {}
        for s in analysis:
            # Karar-anı anlık görüntüsü (taze) önce; tarayıcı artefaktındaki
            # AYNI kategori nedeni (tarama-anı ölçümü) tekilleştirilir —
            # kayıtta/neden sayımında çift satır YOK (karar değişmez).
            if _hyp031_exec:
                # HYP-031 (2026-12-25 K2): arm'e özgü likidite tabanı
                # (prereg 50k–200k; legacy 5M DEĞİL). Tarayıcı artefaktının
                # legacy eşikle üretilmiş BR_ILLIQUID_24H nedeni bu arm'de
                # GEÇERSİZ → düşer (canlı taze ölçümle yeniden hesaplandı);
                # spread/funding nedenleri AYNEN korunur (eşikler aynı).
                live = tuple(gate_execution_reasons(
                    gates[s],
                    min_quote_volume_24h=self.hyp031_min_quote_volume_24h,
                    max_spread_pct=self.scanner.max_spread_pct))
                seen_prefix = {r.split(":")[0] for r in live}
                exec_reasons[s] = live + tuple(
                    r for r in (artifact_exec.get(s) or ())
                    if r.split(":")[0] not in seen_prefix
                    and r.split(":")[0] != BR_ILLIQUID_24H)
                continue
            live = tuple(gate_execution_reasons(
                gates[s],
                min_quote_volume_24h=self.scanner.min_quote_volume_24h,
                max_spread_pct=self.scanner.max_spread_pct))
            seen_prefix = {r.split(":")[0] for r in live}
            exec_reasons[s] = live + tuple(
                r for r in (artifact_exec.get(s) or ())
                if r.split(":")[0] not in seen_prefix)

        # 4) kline replay — ANALİZ evreninin TAMAMI (execution engelliler
        #    DAHİL; kontrolsüz polling YOK — evren kaynağı dondurulmuş).
        engine = H1SignalEngine(symbols=analysis)
        quality = cq.QualityModel(engine)
        warm = {}
        fetch_errors = {}
        # EK AŞAMA B (K2): bar timestamp'leri closes ile 1:1 paralel
        # toplanır (engine.end_bar koşulsuz append eder — h1_adapter).
        # Korelasyon hizalaması bunları kullanır.
        bar_ts = {s: [] for s in analysis}
        for s in analysis:
            try:
                feed = self._klines_closed(s, now_ms)
            except Exception as e:
                fetch_errors[s] = f"{type(e).__name__}"
                continue
            for (open_ts, close, qv) in feed:
                engine.end_bar(s, open_ts, close)
                bar_ts[s].append(open_ts)
                st = engine._state(s)
                sig = math.sqrt(st["var"]) if st["var"] is not None \
                    and st["var"] > 0 else None
                quality.feed(s, qv, sig)
            warm[s] = engine.warm(s)

        warm_syms = [s for s in analysis if warm.get(s)]

        # 5) hesap + tutulan pozisyonlar (boyutlama girdileri)
        account = self._account_snapshot()
        if account is None:
            notes.append("hesap verisi yok — boyutlama marjin tavanı UNVERIFIED")
        held_syms, held_err = self._held_positions()
        if held_err:
            notes.append(held_err)
        held_risk = {s: 5.0 for s in held_syms}   # pozisyon başına riskli
        #    bütçe (5 USDT operatör limiti) — yaklaşım, kayda geçer
        # AŞAMA 5 (S5-B): kalan bütçeler DEFTERDEN (salt-okunur). Eski
        # kod sabit 5.0/10.0 geçiriyordu — tüketilmiş bütçe yok sayılırdı
        # ve beyin önerisi canary check_order'da anında reddedilirdi.
        # Defter okunamazsa 0 (fail-closed → SR_NO_RISK_BUDGET).
        budget_per, budget_total_consumed, budget_err = self._ledger_budgets()
        if budget_err:
            notes.append(f"bütçe defteri okunamadı — boyutlama "
                         f"fail-closed: {budget_err}")

        # korelasyon: tutulan sembollerin (ts, close) serileri (aynı
        # replay'den). EK AŞAMA B (K2): korelasyon ARTIK ortak bar
        # timestamp'lerine göre hizalanır — eski kod adayın TAM closes'ını
        # tutulanın son 181'iyle DİZİN 0'dan zip'liyordu; adayın en eski
        # 180 getirisi tutulanın pencere-i en eski 180'iyle eşleşiyordu
        # (farklı dönemler → haircut anlamsızdı). Pencere semantiği
        # korunur: tutulan taraf son 181 bar; aday tam seri; hizalama
        # kesişimi doğal olarak tutulanın penceresine iner.
        held_series = {
            s: (bar_ts[s][-181:], engine._state(s)["closes"][-181:])
            for s in held_syms if s in engine.symbols
            and engine._state(s)["n"] > 181}

        # 6) her sembol+yön değerlendirmesi — GİRİŞ KAYNAĞI dispatch'i
        #    (P0 ULTRA BÖLÜM F deseni): hyp031 arm'i kayıtları haftalık
        #    kesitten üretir; legacy döngü gövdesi DEĞİŞMEDİ (yalnız bu
        #    arm'de çalışmaz — çift kaynak karışması YOK).
        records = []
        candidates = []
        # GÖREV 9 §8 sayaçları
        quality_computed_syms = set()
        signal_scored_syms = set()
        hyp031_info = None
        if self.entry_source == ENTRY_SOURCE_HYP031:
            records, candidates, hyp031_info = self._hyp031_records(
                cycle_id, now_ms, analysis, gates, exec_reasons, engine,
                warm, bar_ts, held_risk, held_series, account, budget_per,
                budget_total_consumed, held_sides=self._held_sides())
            # hyp031: skor üretimi = kompozite giren semboller (kalite
            # modeli bu arm'de ÇALIŞMAZ — quality_computed_syms boş kalır)
            signal_scored_syms.update(hyp031_info.get("long_quartile") or ())
            signal_scored_syms.update(hyp031_info.get("short_quartile") or ())
            if hyp031_info.get("note"):
                notes.append(hyp031_info["note"])
        # legacy yolu (değişmez; hyp031 arm'inde boş evren)
        for s in (warm_syms if hyp031_info is None else ()):
            st = engine._state(s)
            closes, n = st["closes"], st["n"]
            m = (closes[-1] / closes[n - 1 - engine.lookback] - 1.0
                 if n > engine.lookback else None)
            sigma_bar = math.sqrt(st["var"]) if st["var"] \
                and st["var"] > 0 else None
            for d in (1, -1):
                q = quality.compute(s, d)
                if q is not None:
                    quality_computed_syms.add(s)
                    if q.get("quality_score") is not None:
                        signal_scored_syms.add(s)
                sizing_out = None
                # aday olabilecek yönlerde (kalite geçti + veri tamam +
                # P0-B: execution engelli DEĞİL) maliyet/boyutlama hesapla
                # — kayda denetim izi olarak girer. Execution engelli
                # sembollerde boyutlama HESAPLANMAZ (emir hazırlığı YOK;
                # skor ve global sıralama yine üretilir).
                if q is not None and q.get("quality_pass") and \
                        not exec_reasons.get(s) and sigma_bar:
                    sizing_out = self._size_direction(
                        s, d, gates, closes, sigma_bar, bar_ts[s],
                        held_risk, held_series, account, budget_per,
                        budget_total_consumed)
                rec = self.scanner.evaluate(
                    s, d, cycle_id=cycle_id, now_ms=now_ms,
                    gate=gates[s],
                    quality=q, sigma_bar=sigma_bar, momentum=m,
                    warm=warm.get(s, False), sizing=sizing_out,
                    execution_reasons=exec_reasons.get(s, ()))
                records.append(rec)
                if rec.decision == DECISION_CANDIDATE:
                    candidates.append(rec)

        decision = cycle_decision(records)
        n_long = sum(1 for r in candidates if r.direction > 0)
        n_short = sum(1 for r in candidates if r.direction < 0)
        n_rej = sum(1 for r in records if r.decision == DECISION_REJECTED)
        scored_syms = set(r.symbol for r in records)
        n_noTrade_syms = sum(
            1 for s in scored_syms
            if all(r.decision != DECISION_CANDIDATE
                   for r in records if r.symbol == s))

        # ret nedeni dağılımı (başlıca nedenler — §9)
        reason_counts = {}
        for r in records:
            for reason in r.rejection_reasons:
                key = reason.split(":")[0]
                reason_counts[key] = reason_counts.get(key, 0) + 1

        # AŞAMA 8 (S8-1) 2026-11-28 + P0-B (2026-12-13): sembol-düzeyi
        # elenme görünürlüğü. Eskiden gate elenen (spread/hacim/stale) ve
        # warm olmayan semboller funnel'da YALNIZ aggregate sayı olarak
        # görünürdü; prediction_records yalnız warm sembollere yazılır.
        # P0-B ile bu harita YALNIZ DATA_INSUFFICIENT sembolleri taşır
        # (veri bütünlüğü RED / kline hatası / geçmiş yetersiz) —
        # execution engelli semboller artık elenmez, skorlanır.
        # Gate çok-nedenli reddinde İLK neden esas alınır (tam neden
        # zinciri kayıtlı sembollerde mevcuttur).
        eliminated = {}
        for s in symbols:
            if s in warm_syms:
                continue                # tam kaydı prediction_records'ta
            if not gates[s].eligible:
                key = (gates[s].reasons[0].split(":")[0]
                       if gates[s].reasons else "BR_GATE_REJECTED")
            elif s in fetch_errors:
                key = "BR_DATA_FETCH_ERROR"
            else:
                key = "BR_INSUFFICIENT_HISTORY"   # veri tamam ama warm değil
            eliminated.setdefault(key, []).append(s)
        eliminated_by_reason = {k: sorted(v)
                                for k, v in sorted(eliminated.items())}

        # P0-B sayımları (operatör kabul kriterleri — her taramada ayrı):
        #   analysis_universe        — veri bütünlüğü geçen (skorlanabilir)
        #   execution_eligible       — skorlandı + işlem yapılabilir
        #   scored_execution_blocked — skor ÜRETİLDİ, emir öncesi engelli
        #   data_insufficient        — veri yok/geçmiş yetersiz (skor YOK)
        exec_blocked_syms = sorted(
            s for s in scored_syms if exec_reasons.get(s))
        exec_ok_syms = sorted(
            s for s in scored_syms if not exec_reasons.get(s))
        exec_blocked_by_reason = {}
        for s in exec_blocked_syms:
            key = exec_reasons[s][0].split(":")[0]
            exec_blocked_by_reason.setdefault(key, []).append(s)

        funnel = {
            # AŞAMA 3: tarayıcı modunda keşif bu süreçte yapılmaz —
            # sözleşme sayısı artefakt istatistiklerinden gelir.
            "trading_contracts_fapi": (
                sum(1 for coin in discovery.coins for c in coin.contracts
                    if c.venue == VENUE_FAPI) if discovery is not None
                else ((scanner_info or {}).get("scanner_ok", {})
                      .get("stats", {}).get("contracts_trading_fapi", 0))),
            "universe_eligible": len(symbols),
            "market_data_covered": len([s for s in symbols
                                        if s in tickers and s in books
                                        and s in premium]),
            # eski anahtar (süreklilik): execution-geçen sembol sayısı —
            # P0-B ile skordan SONRA hesaplanır (anlam değişmedi:
            # likidite+spread+funding+filtre geçen)
            "liquid": len([s for s in analysis
                           if not exec_reasons.get(s)]),
            "kline_fetched": len(warm) + len(fetch_errors),
            "kline_errors": len(fetch_errors),
            "history_warm": len(warm_syms),
            "scored_symbols": len(scored_syms),
            "records": len(records),
            "candidates": len(candidates),
            "long_candidates": n_long,
            "short_candidates": n_short,
            "rejected_records": n_rej,
            "rejection_reason_counts": dict(sorted(
                reason_counts.items(), key=lambda kv: -kv[1])),
            "eliminated_by_reason": eliminated_by_reason,
            # P0-B (2026-12-13) — analiz/execution ayrımı sayımları
            "analysis_universe": len(analysis),
            "execution_eligible": len(exec_ok_syms),
            "scored_execution_blocked": len(exec_blocked_syms),
            "data_insufficient": (len(symbols) - len(warm_syms)),
            "execution_blocked_by_reason": {k: sorted(v) for k, v
                                            in sorted(
                                                exec_blocked_by_reason
                                                .items())},
            # P0 (2026-12-12) §4: global kalite sıralaması — analiz
            # edilen TÜM kayıtlar (aday + elenen) tek ortak sıralamada;
            # ilk 20 yalnızca GÖRÜNTÜLEME çıktısıdır, aday sayısını
            # sınırlamaz. strategy_engines: bu döngüde her sembolü
            # değerlendiren mevcut motorların envanteri (§3).
            "strategy_engines": ([MODEL_VERSION] if hyp031_info is None
                                 else [MODEL_VERSION, HYP031_MODEL_ID]),
            "global_ranking_n": len(records),
            "global_ranking_top20": global_ranking_top(records),
            # GÖREV 9 §8 (2026-12-02) — tarama gözlemlenebilirliği.
            # Yalnız KAYIT eklenir; API çağrı sayısı DEĞİŞMEZ.
            "scan_started_ms": t_start,
            "scan_ended_ms": self._now_ms(),
            "kline_error_types": dict(sorted(
                (t, sum(1 for v in fetch_errors.values() if v == t))
                for t in set(fetch_errors.values()))),
            "quality_computed_symbols": len(quality_computed_syms),
            "signal_scored_symbols": len(signal_scored_syms),
            "stale_market_data_symbols": sum(
                1 for s in symbols
                if not gates[s].eligible and gates[s].reasons
                and gates[s].reasons[0].startswith(BR_STALE_MARKET_DATA)),
        }
        # KISMI EVREN KAPISI: snapshot listesi TAM evreni kapsamıyorsa
        # döngü 'tam tarama' olarak raporlanMAZ — açık bayrak + not.
        funnel["market_data_missing_symbols"] = (
            funnel["universe_eligible"] - funnel["market_data_covered"])
        funnel["market_data_coverage_complete"] = (
            funnel["market_data_missing_symbols"] == 0)
        if not funnel["market_data_coverage_complete"]:
            notes.append(
                f"KISMİ PİYASA VERİSİ: {funnel['market_data_covered']}/"
                f"{funnel['universe_eligible']} sembol — tam evren DEĞİL "
                f"(bu döngünün kayıtları eksik kapsam sınırla okunmalı)")
        # AŞAMA 3: tarayıcı kaynağı görünür olsun (red dahil — sessiz
        # düşme YOK; fail-closed kararın gerekçesi kayda geçer)
        if scanner_info is not None:
            funnel["scanner"] = scanner_info
        # HYP-031: hafta/kesit/kartil gözlemlenebilirliği (red dahil)
        if hyp031_info is not None:
            funnel["hyp031"] = hyp031_info

        summary = {"cycle_id": cycle_id, "ts": now_ms, "decision": decision,
                   "universe_eligible": len(symbols),
                   "market_data_covered": funnel["market_data_covered"],
                   "liquid": funnel["liquid"],
                   "history_warm": len(warm_syms),
                   "scored": len(scored_syms), "candidates": len(candidates),
                   "long_candidates": n_long, "short_candidates": n_short,
                   "rejected": n_rej, "no_trade_symbols": n_noTrade_syms,
                   "model_version": MODEL_VERSION, "funnel": funnel,
                   "notes": notes}

        self.db.write_cycle(summary, records)
        # AŞAMA 6 (S6-B) 2026-11-28: commit SONRASI jsonl yazımı başarısız
        # olsa döngü BAŞARISIZ sayılmaz — write_cycle DB'ye işlendi;
        # serve() barı 'tarandı' işaretler. Eskiden _log hatası serve()
        # except'ine düşer, aynı veri barı yeniden taranır ve
        # brain_cycles + prediction_records mükerrer işlenirdi (kalıcı
        # kayıt BAŞARILI olmasına rağmen döngü başarısız işaretlenirdi).
        # İşaretleme artık kalıcı kayıtla (DB commit) hizalı; log hatası
        # stderr'e düşer (journal görünür).
        try:
            self._log("brain_cycles.jsonl", {
                "t": now_ms, "kind": "BRAIN_CYCLE", **summary,
                "account_data": bool(account), "held_positions": held_syms,
                "scheduler_weight_used": self.sched.used_total,
                "scheduler_calls": self.sched.calls,
                "last_used_weight_1m_header": self.sched.last_used_weight_1m,
                # GÖREV 9 §8: sembol-bazlı son tarama damgası — yalnız
                # jsonl kaydında (DB özet satırı kompakt kalır). Değerler
                # bu döngünün now_ms'i; sonraki döngü üzerine yazar.
                "last_scanned": {s: now_ms for s in symbols},
                "duration_ms": self._now_ms() - t_start})
        except Exception as e:
            print(f"BRAIN_CYCLE_LOG_ERROR (döngü DB'ye işlendi,"
                  f" cycle_id={cycle_id}): {type(e).__name__}: {e}",
                  file=sys.stderr, flush=True)
        return summary

    def serve(self):
        """4h bar kapanışına hizalı sürekli döngü (kapanış+60s).

        KÖK NEDEN DÜZELTMESİ (2026-11-27): eski sürüm hedefi daima
        '(sıradaki sınır)+60s' olarak hesaplıyor, uyanınca da BAŞTAN
        hesaplıyordu. Uyanış anında `now` her zaman geçerli barın içinde
        olduğundan sıradaki sınır BİR SONRAKİ bara atlar; wait_s daima
        >60s kalır ve run_cycle MATEMATİKSEL olarak hiç çağrılamazdı.
        Kanıt: canlı sürece 14+ saatte 0,2s CPU, 0 döngü, DB'deki 2
        döngü elle --once ile atılmıştı; py-spy locals wait_s=7199,999
        gösterdi (hedef 04:01 iken now 02:01'de bir sonraki hedef
        yine 04:01+4h olur). Yeni semantik: bar-içi konum ≥60s VE
        taranmamış YENİ kapanmış veri barı varsa döngü atılır; her veri
        barı yalnız BİR kez taranır (restart/downtime sonrası kaçan
        son kapanmış bar yakalanır — geçmiş barlar yeniden oynatılmaz).
        """
        last_data_bar = self._last_cycled_data_bar()
        while True:
            action, payload = serve_next_action(self._now_ms(),
                                                last_data_bar)
            if action == "sleep":
                self._serve_sleep(payload)      # uzun beklemede parçalı uyan
                continue
            try:
                start_bar = self._now_ms() // BAR_MS
                self.run_cycle()
                last_data_bar = start_bar - 1   # taranan veri barı
            except Exception as e:
                # AŞAMA 6 (S6-B2) 2026-11-28: hata kaydı YAZILAMAZSA bile
                # döngü ÖLMEMELİ — retry işaretlemesi (taranmayan veri
                # barı 300s sonra yeniden denenir) kaybolur ve süreç
                # systemd restart'ına kadar sinyalsiz kalırdı. Log
                # hatası stderr'e düşer, uyku/retry sürer.
                try:
                    self._log("brain_cycles.jsonl", {
                        "t": self._now_ms(), "kind": "BRAIN_CYCLE_ERROR",
                        "error": f"{type(e).__name__}: {e}"})
                except Exception as le:
                    print(f"BRAIN_CYCLE_ERROR_LOG_ERROR: "
                          f"{type(le).__name__}: {le} / "
                          f"{type(e).__name__}: {e}",
                          file=sys.stderr, flush=True)
                self._serve_sleep(300)          # aynı veri barı için retry

    def _last_cycled_data_bar(self):
        """DB'deki son döngüden taranan son KAPANMIŞ veri barı.
        Döngü ts'i her zaman çalıştığı barın içindedir; o anda en yeni
        kapanmış veri barı bir önceki bardır (ts//BAR_MS − 1). DB boşsa
        −1 (ilk fırsatta tarar).

        AŞAMA 6 (S6-A) 2026-11-28: okuma hatasında ESKİDEN şu anki veri
        barı dönerdi → serve() az önce kapanan barı 'taranmış' görüp
        taramayı sessizce ATLIYORDU (beyin birincil sinyal kaynağıdır —
        o bardaki gerçek flip hiç üretilmezdi). Yeniden tarama ise
        mükerrer-GÜVENLİDİR: Aşama 3 karar kimliği bar açılışındandır
        ve canary brainsig yaşam döngüsü aynı kararın ikinci işlenişini
        eler. Bu yüzden hata durumunda −1 döneriz (fail-toward-scan:
        en kötü durum aynı veri barı bir kez yeniden taranır — bar
        ASLA atlanmaz). Hata kayda yazılır; log yazımı başarısızsa
        yutulur (işaretleme kararını bozmamalı)."""
        try:
            row = self.db.db.execute(
                "SELECT MAX(ts) FROM brain_cycles").fetchone()
            ts = row[0] if row else None
            return (ts // BAR_MS) - 1 if ts else -1
        except sqlite3.Error as e:
            try:
                self._log("brain_cycles.jsonl", {
                    "t": self._now_ms(), "kind": "BRAIN_DB_READ_ERROR",
                    "error": f"{type(e).__name__}: {e}"})
            except Exception:
                pass               # log hatası işaretleme kararını bozmaz
            return -1


def cq_model_hold_bars(direction: int) -> float:
    """Yön başına kalibre OOS ortalama tutma süresi (bar) — maliyet modeli
    girdisi (canary_brain.CALIBRATION_8SYM tek kaynak)."""
    from canary_brain import CALIBRATION_8SYM
    return CALIBRATION_8SYM[direction]["oos_hold_bars"]


# P0 (2026-12-12) §4: global kalite sıralaması — GÖRÜNTÜLEME/sıralama
# çıktısı. Anahtar, canary_live._brain_candidate_order_key'in dondurulmuş
# mantığını AYNEN yansıtır (yeni ağırlık/eşik icat EDİLMEZ): (1) eksik
# metrik → sona; (2) expected_net_return_pct azalan; (3) signal_score
# azalan; (4) deterministik tie-break (sembol, yön — canary_live'daki
# decision_id eşdeğeri: aynı döngüde bar/symbol/dir birebir karşılık).
# Bu sıralama HİÇBİR adayı elemez/sınırlamaz: adayların tamamı brain ve
# risk akışına aynen iletilir; işlem sayısı sınırını risk kapıları koyar.
GLOBAL_RANKING_DISPLAY_N = 20


def _global_ranking_key(r):
    # HYP-031 (2026-12-24): hyp031 kayıtlarında expected_net YOKTUR
    # (uydurulmaz — kenar iddiası kesitsel kompozittedir). Sıralama bu
    # dalda signal_score (= composite_z) üzerindedir; eksik skor → sona.
    # Legacy anahtar sözleşmesi DONMUŞ — değişmedi.
    if getattr(r, "source", "legacy") == ENTRY_SOURCE_HYP031:
        score = r.signal_score
        return (1 if score is None else 0,
                -(score if isinstance(score, (int, float)) else 0.0),
                r.symbol, r.direction)
    exp = r.expected_net_return_pct
    score = r.signal_score
    missing = exp is None or score is None
    return (1 if missing else 0,
            -(exp if isinstance(exp, (int, float)) else 0.0),
            -(score if isinstance(score, (int, float)) else 0.0),
            r.symbol, r.direction)


def global_ranking(records):
    """Analiz edilen TÜM kayıtları (sembol+yön) dondurulmuş sıralama
    anahtarıyla sıralı döndürür — aday + elenen ayrımı olmaksızın tek
    ortak sıralama (§4)."""
    return sorted(records, key=_global_ranking_key)


def global_ranking_top(records, n=GLOBAL_RANKING_DISPLAY_N):
    """Sıralamanın ilk n girişi (yalnızca görüntüleme çıktısı)."""
    out = []
    for i, r in enumerate(global_ranking(records)[:n], start=1):
        out.append({
            "rank": i, "symbol": r.symbol, "direction": r.direction,
            "signal_score": r.signal_score,
            "expected_net_return_pct": r.expected_net_return_pct,
            "source": getattr(r, "source", "legacy"),
            "v2_composite_z": getattr(r, "v2_composite_z", None),
            "decision": r.decision,
            "reason": (r.rejection_reasons[0]
                       if r.rejection_reasons else "PASS"),
        })
    return out


def serve_next_action(now_ms, last_cycled_data_bar=-1):
    """serve() döngüsünün tek adım kararı (saf fonksiyon — birim test edilir).

    Döndürür:
      ("cycle", None)  — bar-içi konum ≥ MARKET_SNAPSHOT_DELAY_S geçmiş VE
                         son kapanmış veri barı henüz taranmamış (run_cycle
                         çağrılmalı; o bar kapanış+60s anlamına gelir);
      ("sleep", saniye) — sonraki kapanış+gecikmeye kalan süre
                          (≤3600s parçalı uyku).

    Eski kod hatası (2026-11-27 kök neden, serve docstring'inde kanıtlı):
    hedef daima (now//BAR_MS+1)*BAR_MS+gecikme olarak hesaplandığından
    wait_s daima >gecikme kalıyordu ve döngü hiç tetiklenemiyordu.
    """
    bar = now_ms // BAR_MS
    pos_ms = now_ms - bar * BAR_MS
    delay_ms = MARKET_SNAPSHOT_DELAY_S * 1000
    data_bar = bar - 1          # bu bar içinde en yeni KAPANMIŞ veri barı
    if pos_ms >= delay_ms and data_bar > last_cycled_data_bar:
        return "cycle", None
    if pos_ms >= delay_ms:
        wait_ms = (BAR_MS - pos_ms) + delay_ms
    else:
        wait_ms = delay_ms - pos_ms
    return "sleep", min(wait_ms / 1000.0, 3600.0)


def main():
    ap = argparse.ArgumentParser(description="CANARY AI BRAIN gölge tarayıcı")
    ap.add_argument("--once", action="store_true")
    ap.add_argument("--serve", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    # entry kaynağı env'i önceden doğrula — arşivlenmiş/bilinmeyen
    # değerde temiz FATAL (traceback yerine; systemd journal okunur).
    try:
        validate_entry_source(os.environ.get("CANARY_ENTRY_SOURCE",
                                             ENTRY_SOURCE_LEGACY))
    except ValueError as e:
        print(f"FATAL: {e}", file=sys.stderr)
        return 2

    runner = BrainRunner(
        db_path=os.environ.get("BRAIN_DB",
                               "/var/lib/futures-canary-brain/brain.db"),
        log_dir=os.environ.get("BRAIN_LOG_DIR",
                               "/var/log/futures-canary-brain"),
        weight_budget_1m=int(os.environ.get("BRAIN_WEIGHT_BUDGET_1M",
                                            "400")),
        min_quote_volume_24h=float(os.environ.get(
            "BRAIN_MIN_QUOTE_VOLUME_24H", "5000000")),
        max_spread_pct=float(os.environ.get("BRAIN_MAX_SPREAD_PCT", "0.10")),
        market_max_age_ms=int(os.environ.get("BRAIN_MARKET_MAX_AGE_MS",
                                             "120000")),
        stop_sigma_mult=float(os.environ.get("BRAIN_STOP_SIGMA_MULT",
                                             "2.0")),
        # HYP-031 arm'i (2026-12-25 K2/K3) — legacy değerler DEĞİŞMEDİ.
        hyp031_min_quote_volume_24h=float(os.environ.get(
            "BRAIN_HYP031_MIN_QUOTE_VOLUME_24H", "200000")),
        hyp031_stop_sigma_mult=(float(os.environ["BRAIN_HYP031_STOP_SIGMA_MULT"])
                                if os.environ.get(
                                    "BRAIN_HYP031_STOP_SIGMA_MULT") else None),
        canary_db_path=os.environ.get(
            "BRAIN_CANARY_DB", "/var/lib/futures-canary/canary_live.db"),
        # AŞAMA 3: boş dizge → None (eski davranış); üretim unit dosyası
        # CANARY_SCANNER_ARTIFACT'ı /var/lib/futures-canary/
        # scanner_ranking.json'a ayarlar (deploy/futures-brain.service).
        scanner_artifact_path=(os.environ.get("CANARY_SCANNER_ARTIFACT")
                               or None),
        # P0 ULTRA (BÖLÜM F): ENTRY karar kaynağı — operatör env'i.
        # OPERATÖR KARARI 2026-12-23: "v2" arşive kaldırıldı —
        # validate_entry_source bilinçli REDder (kurulumda hızlı hata;
        # sessiz varsayılan dönüş YOK).
        entry_source=os.environ.get("CANARY_ENTRY_SOURCE",
                                    ENTRY_SOURCE_LEGACY),
        account_key=os.environ.get("BINANCE_KEY"),
        account_secret=os.environ.get("BINANCE_SECRET"))

    if args.once:
        s = runner.run_cycle()
        if args.json:
            print(json.dumps(s, ensure_ascii=False, indent=1))
        else:
            print(json.dumps(s["funnel"], ensure_ascii=False, indent=1))
            print("decision:", s["decision"])
        return 0
    if args.serve:
        runner.serve()
        return 0
    ap.print_help()
    return 2


if __name__ == "__main__":
    sys.exit(main())
