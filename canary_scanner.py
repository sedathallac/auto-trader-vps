"""canary_scanner.py — AŞAMA 3: Binance USDⓈ-M full futures evreni tarayıcı.

Operatör talimatı v2 (2026-12-11) AŞAMA 3: aktif USDT perpetual evreninin
TAMAMINI dinamik tara; eski 8 sembollük sınıra DÖNME. Tarayıcı AYRI systemd
ünitesi ve kaynak sınırlarıyla çalışır (deploy/futures-canary-scanner.service:
CPUQuota/MemoryMax — risk, koruma ve EXIT döngülerinin kaynak önceliği
KORUNUR; bkz. unit dosyası).

P0 DÜZELTME (operatör talimatı 2026-12-12): eski "üst-iki" sözleşmesi
(select_top_two; artefakta en fazla 2 sembol) KALDIRILDI — evren BTC+ETH
veya hacme göre ilk iki coine SABİTLENEMEZ. Artefakt artık TAM evreni
taşır: keşfedilen bütün LIVE_ELIGIBLE semboller, kapı geçenler dondurulmuş
sıralamayla önde, ELENENLER nedenleriyle birlikte (sessiz eleme YOK).
Beyin tarafı (_universe) bu tam listeyi analiz hattına alır.

MİMARİ (katman sözleşmesi):
  1. KEŞİF      : exchangeInfo → contract_discovery.discover_contracts →
                  LIVE_ELIGIBLE (PERPETUAL + USDT quote + USDT margin +
                  TRADING). Borsa filtreleri: parse_symbol_filters
                  (PRICE_FILTER/LOT_SIZE eksik veya bozuk → eleme —
                  "stop kurulabilirliği": tick/step olmadan STOP_MARKET
                  stop fiyatı hizalanamaz).
  2. ANLIK VERİ : /fapi/v1/ticker/24hr + bookTicker + premiumIndex
                  (3 toplu public GET — sembol başına istek YOK).
  3. KAPILAR    : P0-B (2026-12-13) İKİ AYRI uygunluk kavramı:
                  a) ANALİZ — canary_brain.gate_market_data_integrity
                     (veri bütünlüğü/tazelik; fail-closed). RED →
                     DATA_INSUFFICIENT (skor ÜRETİLMEZ).
                  b) EXECUTION — gate_execution_reasons (likidite
                     min_quote_volume_24h, spread max_spread_pct) +
                     borsa filtreleri (PRICE_FILTER/LOT_SIZE — stop
                     kurulabilirliği) + tarayıcı-özel AŞIRI FUNDING
                     engeli (|rate| > max — maliyet felci). Bunlar
                     strateji analizini ENGELLEMEZ; skor beyinde
                     üretilir, sembol SCORED_EXECUTION_BLOCKED olarak
                     kayda girer ve yalnız GERÇEK EMİR öncesinde
                     engellenir (operatör talimatı P0-B 2026-12-13).
  4. MALİYET    : canary_brain.roundtrip_cost_pct AYNEN (fee+slippage+
                  funding) — aday başına KANIT olarak artefakta yazılır;
                  maliyet kararı (expected_net_return) BEYİNDEDİR,
                  tarayıcı icat ETMEZ.
  5. SIRALAMA   : deterministik evren-kalite sırası (qv azalan, spread
                  artan, |funding| artan, sembol artan). Bu sıralama
                  YALNIZCA artefakt içindeki işleniş/görüntüleme
                  sırasıdır; GİRİŞ aday işleniş sırası
                  (_brain_candidate_order_key, canary_live) DEĞİŞMEDİ ve
                  global kalite sıralaması beyinde (sinyal skorlarıyla)
                  üretilir. Sıralama HİÇBİR sembolü elemez.
  6. TAM EVREN  : DONDURULMUŞ artefakt TAM evreni taşır (sayı sınırı
                  YOK). İşlem sayısı sınırını risk kapıları koyar
                  (2 pozisyon cap'i, döngü başına 1 yeni giriş — bunlar
                  canary_live'dadır, tarayıcı dokunmaz).

429/418 GERİ ÇEKİLME: public GET'lerde 429/418 → ScannerBackoff; koşu
İPTAL edilir (artefakt ÜZERİNE YAZILMAZ → eski artefakt bayatlar →
brain yeni aday ÜRETMEZ, fail-closed). Timer 15 dk sonra tekrar dener.
Ban penceresinde üstüne vurmak IP ban'ını uzatır (Binance general-info
DOC; canary_exchange 418=tam-ban semantiğiyle aynı gerekçe).

BEYİN ENTEGRASYONU (canary_brain_runner._universe): artefakt geçerliyse
(taze + hash doğru) evren = artefaktın TAM evreni ∪ tutulan pozisyon
sembolleri (korelasyon/çıkış gözlemi). Artefakt YOK/bayat/bozuksa → yeni
aday ÜRETİLMEZ (fail-closed; evren BOŞ — tutulan semboller de işlenmez,
koşu gerekçeyi taşır; EXIT/koruma ayrı süreçte etkilenmez).
CANARY_SCANNER_ARTIFACT ayarlanmadıysa beyin eski tam-keşif davranışıyla
çalışır (test/replay uyumluluğu).

SINIRLAR (değişmez): EMİR YOK, imzalı uç YOK, DB yazma YOK; yalnız public
salt-okunur GET + artefakt dosyası (atomik yazım). TF 5m/15m/1h/4h/1d
beşli yön uyumu şartına DOKUNULMAZ (o kapı canary_tf_gate'tedir, burada
değil).

Kullanım (VPS / CI):
  python3 canary_scanner.py --once            # tara + artefakt yaz
  python3 canary_scanner.py --once --json     # rapor JSON
  python3 canary_scanner.py --verify          # artefaktı doğrula (salt-okunur)
"""
import argparse
import hashlib
import json
import os
import sys
import tempfile
import time

from canary_brain import (DATA_STATUS_INSUFFICIENT, EXECUTION_STATUS_BLOCKED,
                          EXECUTION_STATUS_ELIGIBLE, eligible_symbols,
                          gate_execution_reasons, gate_market_data_integrity,
                          roundtrip_cost_pct)
from contract_discovery import (LIVE_ELIGIBLE, discover_contracts,
                                parse_symbol_filters)

# ---- sürüm/sabitler ---------------------------------------------------------
# P0 (2026-12-12): v2 — tam evren artefaktı (üst-iki sözleşmesi kaldırıldı).
# P0-B (2026-12-13): v3 — analiz/execution ayrımı (likidite/spread/aşırı
# funding analiz öncesi eleme DEĞİLDİR; yalnız emir öncesi execution engeli).
SCANNER_VERSION = "canary_scanner-v3-analysisgate-20261213"
ARTIFACT_SCHEMA_VERSION = 3
DEFAULT_SCAN_INTERVAL_MS = 15 * 60 * 1000          # timer kadansı (15 dk)
DEFAULT_ARTIFACT_MAX_AGE_MS = 2 * DEFAULT_SCAN_INTERVAL_MS   # 2 koşu kaçırma
# Aşırı funding eleme eşiği (8h oranı, mutlak): 1%/8h — tipik 0,01%/8h'nin
# ~100 katı; bu seviyede hold maliyeti sinyal katmanının üstesinden
# gelemez. Sinyal/maliyet modeli DEĞİŞMEDİ; bu yalnız tarayıcı-özel eleme.
DEFAULT_MAX_ABS_FUNDING_RATE = 0.01
DEFAULT_FAPI_BASE = "https://fapi.binance.com"
DEFAULT_ARTIFACT_PATH = "/var/lib/futures-canary/scanner_ranking.json"

EXIT_OK = 0
EXIT_NO_CANDIDATES = 1     # tarama başarılı, seçilen aday 0 (geçerli sonuç)
EXIT_BACKOFF = 2           # 429/418 — koşu iptal, artefakt DOKUNULMADI
EXIT_ERROR = 3             # beklenmeyen hata


class ScannerBackoff(Exception):
    """429/418 — IP korumalı geri çekilme (Retry-After taşır)."""

    def __init__(self, status_code, retry_after=None):
        self.status_code = status_code
        self.retry_after = retry_after
        super().__init__(
            f"HTTP {status_code} — rate-limit/ban geri çekilmesi "
            f"(retry-after={retry_after})")


# ---- SAF katman: keşif + kapılar + sıralama + seçim ------------------------

def scan_universe(exchange_info, tickers, books, premium, *, now_ms,
                  min_quote_volume_24h=5_000_000.0,
                  max_spread_pct=0.10,
                  market_max_age_ms=120_000,
                  max_abs_funding_rate=DEFAULT_MAX_ABS_FUNDING_RATE,
                  hold_bars=2.0):
    """Tam evren taraması (SAF — ağ YOK; veriler parametre).

    P0-B (2026-12-13): ANALİZ ve EXECUTION uygunluğu BİRBİRİNDEN AYRI.
    Likidite (BR_ILLIQUID_24H), spread (BR_SPREAD_TOO_WIDE) ve aşırı
    funding (SC_FUNDING_EXTREME) analiz öncesi eleme nedeni DEĞİLDİR —
    bunlar execution nedenidir; sembol yine de ANALİZ evreninde kalır
    (skor beyinde üretilir) ve yalnız gerçek emir öncesinde engellenir.
    Veri bütünlüğü/tazelik hatası → DATA_INSUFFICIENT (skor ÜRETİLMEZ;
    sıfır skor / sahte sinyal YOK).

    Dönen: {"rows": [sembol başına değerlendirme], "stats": {...}}.
    rows: {"symbol", "analysis", "execution_eligible", "status",
           "data_reasons", "execution_reasons", "price", "spread_pct",
           "quote_volume_24h", "last_funding_rate", "market_data_age_ms",
           "tick_size", "step_size", "roundtrip_cost_pct"}.
    """
    discovery = discover_contracts(fapi_info=exchange_info, dapi_info=None)
    eligible = eligible_symbols(discovery)
    # borsa filtreleri / stop kurulabilirliği: PRICE_FILTER + LOT_SIZE
    # (parse_symbol_filters None dönerse sembol eleme nedeniyle yoktur)
    filters = parse_symbol_filters(exchange_info, eligible) or {}

    tickers_by = {t.get("symbol"): t for t in tickers or []}
    books_by = {b.get("symbol"): b for b in books or []}
    premium_by = {p.get("symbol"): p for p in premium or []}

    rows = []
    eliminated = {}
    for s in eligible:
        data_reasons = []
        exec_reasons = []
        f = filters.get(s)
        # stop kurulabilirliği: tick/step yoksa STOP_MARKET stop fiyatı
        # hizalanamaz → EXECUTION engeli (P0-B: analiz engeli DEĞİL —
        # sembol analiz evreninde kalır, skor üretilir).
        # parse_symbol_filters Binance'in DİZE değerlerini döndürür
        # (tickSize/stepSize) — sayıma çevrilmeden karşılaştırılamaz.
        tick = step = None
        if f is None:
            exec_reasons.append("SC_FILTERS_MISSING")
        else:
            try:
                tick = float(f["tickSize"])
                step = float(f["stepSize"])
            except (KeyError, TypeError, ValueError):
                exec_reasons.append("SC_FILTERS_INVALID")
                tick = step = None
            else:
                if not (tick > 0 and step > 0):
                    exec_reasons.append("SC_FILTERS_INVALID")
                    tick = step = None
        # P0-B İŞLEV 1: veri bütünlüğü/tazelik — yalnız bu kapı ANALİZ
        # engeli koyar (likidite/spread burada YOK).
        g = gate_market_data_integrity(
            s, ticker=tickers_by.get(s), book=books_by.get(s),
            premium=premium_by.get(s), now_ms=now_ms,
            max_age_ms=market_max_age_ms)
        data_reasons.extend(g.reasons)
        analysis_ok = g.eligible
        if analysis_ok:
            # P0-B İŞLEV 2: execution nedenleri — skorlamadan BAĞIMSIZ
            # hesaplanır, yalnız emir öncesi engele bağlanır.
            exec_reasons.extend(gate_execution_reasons(
                g, min_quote_volume_24h=min_quote_volume_24h,
                max_spread_pct=max_spread_pct))
            # tarayıcı-özel aşırı funding engeli (execution; maliyet
            # felci — sinyal/maliyet modeli DEĞİŞMEZ)
            if (g.last_funding_rate is not None
                    and abs(g.last_funding_rate) > max_abs_funding_rate):
                exec_reasons.append(
                    f"SC_FUNDING_EXTREME:|rate|="
                    f"{abs(g.last_funding_rate):.6f}>"
                    f"{max_abs_funding_rate}")
        execution_eligible = analysis_ok and not exec_reasons
        if not analysis_ok:
            status = DATA_STATUS_INSUFFICIENT
        elif execution_eligible:
            status = EXECUTION_STATUS_ELIGIBLE
        else:
            status = EXECUTION_STATUS_BLOCKED
        # maliyet kanıtı (kapı değil — beyin kararı): fee+slippage+funding;
        # analiz evrenindeki TÜM semboller için hesaplanır (engelliler dahil)
        cost = None
        if analysis_ok and g.spread_pct is not None:
            cost = roundtrip_cost_pct(g.spread_pct, g.last_funding_rate,
                                      hold_bars=hold_bars)
        row = {
            "symbol": s, "analysis": analysis_ok,
            "execution_eligible": execution_eligible, "status": status,
            "data_reasons": tuple(data_reasons),
            "execution_reasons": tuple(exec_reasons),
            "price": g.price, "spread_pct": g.spread_pct,
            "quote_volume_24h": g.quote_volume_24h,
            "last_funding_rate": g.last_funding_rate,
            "market_data_age_ms": g.market_data_age_ms,
            "tick_size": tick, "step_size": step,
            "roundtrip_cost_pct": cost,
        }
        rows.append(row)
        if not analysis_ok:
            key = (data_reasons[0].split(":")[0] if data_reasons
                   else "SC_UNKNOWN")
            eliminated.setdefault(key, []).append(s)

    stats = {
        "contracts_trading_fapi": sum(
            1 for coin in discovery.coins for c in coin.contracts
            if c.venue == "fapi"),
        # INELIGIBLE_CONTRACT: TRADING fapi sözleşmesi ama PERPETUAL/USDT/
        # USDT-marjin DEĞİL → analiz evreni DIŞI (yalnız sayım)
        "ineligible_contract": sum(
            1 for coin in discovery.coins for c in coin.contracts
            if c.venue == "fapi" and c.category != LIVE_ELIGIBLE),
        "universe_eligible": len(eligible),
        "market_data_covered": len([s for s in eligible
                                    if s in tickers_by and s in books_by
                                    and s in premium_by]),
        # P0-B sayımları (her taramada ayrı — operatör kabul kriterleri)
        "analysis_universe": len([r for r in rows if r["analysis"]]),
        "execution_eligible_n": len([r for r in rows
                                     if r["execution_eligible"]]),
        "data_insufficient_n": len([r for r in rows
                                    if r["status"]
                                    == DATA_STATUS_INSUFFICIENT]),
        "scored_execution_blocked_n": len([r for r in rows
                                           if r["status"]
                                           == EXECUTION_STATUS_BLOCKED]),
        # eski anahtar (süreklilik): execution-geçen sayısı
        "filter_pass": len([r for r in rows if r["execution_eligible"]]),
        "eliminated_by_reason": {k: sorted(v)
                                 for k, v in sorted(eliminated.items())},
    }
    return {"rows": rows, "stats": stats}


def rank_rows(rows):
    """ANALİZ evrenini DETERMİNİSTİK evren-kalite sırasına koy.

    P0-B (2026-12-13): sıralama ANALİZ evreninin TAMAMINI kapsar —
    execution engelli (düşük likidite/spread/aşırı funding) semboller
    DE sıralanır (skor beyinde üretilir; yalnız emir öncesi engellenir).
    Anahtar: (qv azalan, spread artan, |funding| artan, sembol artan).
    GİRİŞ işleniş sırası (_brain_candidate_order_key) DEĞİŞMEDİ — bu
    sıralama yalnızca artefakt içi işleniş/görüntüleme sırasıdır (P0
    2026-12-12: seçim DEĞİL — hiçbir sembol bu sıralamayla elenmez).
    Eksik metrik → SONA (missing bayrağı; sessiz terfi YOK — brain
    sıralama disipliniyle aynı ilke).
    """
    def key(r):
        missing = (r.get("quote_volume_24h") is None
                   or r.get("spread_pct") is None
                   or r.get("last_funding_rate") is None)
        qv = r.get("quote_volume_24h") or 0.0
        spread = r.get("spread_pct")
        spread = spread if spread is not None else float("inf")
        fr = r.get("last_funding_rate")
        fr = abs(fr) if fr is not None else float("inf")
        return (1 if missing else 0, -qv, spread, fr, r["symbol"])
    return sorted([r for r in rows if r.get("analysis")], key=key)


def select_universe(rows):
    """TAM evren artefakt girdisi (P0 2026-12-12): sayı sınırı YOK.

    P0-B (2026-12-13) sıra: EXECUTION_ELIGIBLE (dondurulmuş sıralama) →
    SCORED_EXECUTION_BLOCKED (dondurulmuş sıralama) → DATA_INSUFFICIENT
    (sembol sırası). Execution engelli kayıtlar da analiz evrenindedir
    (skor üretilecek); veri yetersiz kayıt neden listesi taşır (sessiz
    eleme YOK). İşlem sayısı sınırını bu katman KOYMAZ; risk kapıları
    (canary_live) koyar.
    """
    ranked = rank_rows(rows)
    exec_blocked = [r for r in ranked
                    if r["status"] == EXECUTION_STATUS_BLOCKED]
    exec_ok = [r for r in ranked
               if r["status"] == EXECUTION_STATUS_ELIGIBLE]
    data_insuf = sorted((r for r in rows
                         if r["status"] == DATA_STATUS_INSUFFICIENT),
                        key=lambda r: r["symbol"])
    out = []
    for i, r in enumerate(exec_ok + exec_blocked + data_insuf, start=1):
        out.append({
            "rank": i,
            "symbol": r["symbol"],
            "analysis": bool(r["analysis"]),
            "execution_eligible": bool(r["execution_eligible"]),
            "status": r["status"],
            "data_reasons": list(r["data_reasons"]),
            "execution_reasons": list(r["execution_reasons"]),
            "quote_volume_24h": r["quote_volume_24h"],
            "spread_pct": r["spread_pct"],
            "last_funding_rate": r["last_funding_rate"],
            "price": r["price"],
            "tick_size": r["tick_size"],
            "step_size": r["step_size"],
            "roundtrip_cost_pct": r["roundtrip_cost_pct"],
            "market_data_age_ms": r["market_data_age_ms"],
        })
    return out


# ---- artefakt (dondurulmuş sıralama) ---------------------------------------

def _artifact_core(artifact):
    """integrity_tag'in kapsadığı çekirdek alanlar (kanonik JSON)."""
    core = {k: artifact[k] for k in ("schema_version", "scanner_version",
                                     "generated_at_ms", "max_age_ms",
                                     "universe", "stats")}
    return json.dumps(core, sort_keys=True, ensure_ascii=False)


def _artifact_tag(artifact):
    return hashlib.sha256(
        _artifact_core(artifact).encode("utf-8")).hexdigest()


def build_artifact(universe, stats, *, now_ms,
                   scan_interval_ms=DEFAULT_SCAN_INTERVAL_MS,
                   max_age_ms=DEFAULT_ARTIFACT_MAX_AGE_MS):
    """Dondurulmuş TAM EVREN artefaktı (yazılmadan önce doğrulanır)."""
    art = {
        "schema_version": ARTIFACT_SCHEMA_VERSION,
        "scanner_version": SCANNER_VERSION,
        "generated_at_ms": int(now_ms),
        "scan_interval_ms": int(scan_interval_ms),
        "max_age_ms": int(max_age_ms),
        "universe": universe,
        "stats": stats,
        "source": "canary_scanner.py",
    }
    art["integrity_tag"] = _artifact_tag(art)
    validate_artifact(art)          # kendi ürettiğini reddetmesin
    return art


def validate_artifact(art):
    """Şema doğrulaması (yazımda ve okumada AYNI sözleşme). Hata → ValueError.

    P0-B (2026-12-13) v3 sözleşmesi: `universe` TAM evren listesidir —
    sayı üst sınırı YOK. Her kayıt `analysis` (veri bütünlüğü) ve
    `execution_eligible` (likidite/spread/funding/filtre) bayraklarını
    AYRI taşır + `status` etiketi:
      EXECUTION_ELIGIBLE       ⟺ analysis=True ∧ execution_eligible=True
                                 ∧ iki neden listesi de boş
      SCORED_EXECUTION_BLOCKED ⟺ analysis=True ∧ execution_eligible=False
                                 ∧ execution_reasons dolu (skor beyinde
                                 üretilecek; yalnız emir öncesi engelli)
      DATA_INSUFFICIENT        ⟺ analysis=False ∧ data_reasons dolu
    Çelişkiler RED (fail-closed): yanlış status, dolu/boş neden
    tutarsızlığı, execution_eligible=True ama execution_reasons dolu.
    """
    if not isinstance(art, dict):
        raise ValueError("artefakt dict değil")
    for k in ("schema_version", "scanner_version", "generated_at_ms",
              "max_age_ms", "universe", "stats", "integrity_tag"):
        if k not in art:
            raise ValueError(f"alan eksik: {k}")
    if art["schema_version"] != ARTIFACT_SCHEMA_VERSION:
        raise ValueError(f"bilinmeyen schema_version: {art['schema_version']}")
    if not isinstance(art["universe"], list):
        raise ValueError("universe liste değil")
    seen = set()
    for i, c in enumerate(art["universe"]):
        if not isinstance(c, dict) or not c.get("symbol"):
            raise ValueError(f"universe[{i}] geçersiz")
        if c.get("rank") != i + 1:
            raise ValueError(f"universe[{i}].rank={c.get('rank')} "
                             f"!= {i + 1}")
        if c["symbol"] in seen:
            raise ValueError(f"universe[{i}] mükerrer sembol: "
                             f"{c['symbol']}")
        seen.add(c["symbol"])
        analysis = c.get("analysis")
        exec_elig = c.get("execution_eligible")
        status = c.get("status")
        data_reasons = c.get("data_reasons")
        exec_reasons = c.get("execution_reasons")
        if not isinstance(analysis, bool):
            raise ValueError(f"universe[{i}].analysis bool değil: "
                             f"{analysis!r}")
        if not isinstance(exec_elig, bool):
            raise ValueError(f"universe[{i}].execution_eligible bool "
                             f"değil: {exec_elig!r}")
        if not isinstance(data_reasons, list):
            raise ValueError(f"universe[{i}].data_reasons liste değil")
        if not isinstance(exec_reasons, list):
            raise ValueError(f"universe[{i}].execution_reasons liste değil")
        if status == EXECUTION_STATUS_ELIGIBLE:
            if not (analysis and exec_elig):
                raise ValueError(f"universe[{i}] {status} ama bayraklar "
                                 f"çelişkili (analysis={analysis}, "
                                 f"execution_eligible={exec_elig})")
            if data_reasons or exec_reasons:
                raise ValueError(f"universe[{i}] {status} ama neden "
                                 "taşıyor (çelişki)")
        elif status == EXECUTION_STATUS_BLOCKED:
            if not (analysis and not exec_elig):
                raise ValueError(f"universe[{i}] {status} ama bayraklar "
                                 f"çelişkili (analysis={analysis}, "
                                 f"execution_eligible={exec_elig})")
            if not exec_reasons:
                raise ValueError(f"universe[{i}] {status} ama execution "
                                 "nedeni yok (sessiz eleme YOK)")
            if data_reasons:
                raise ValueError(f"universe[{i}] {status} ama veri nedeni "
                                 "taşıyor (çelişki — DATA_INSUFFICIENT olmalı)")
        elif status == DATA_STATUS_INSUFFICIENT:
            if analysis:
                raise ValueError(f"universe[{i}] {status} ama "
                                 f"analysis=True (çelişki)")
            if not data_reasons:
                raise ValueError(f"universe[{i}] {status} ama veri nedeni "
                                 "yok (sessiz eleme YOK)")
        else:
            raise ValueError(f"universe[{i}] bilinmeyen status: "
                             f"{status!r}")
    if not isinstance(art["stats"], dict):
        raise ValueError("stats dict değil")
    for k in ("generated_at_ms", "max_age_ms"):
        v = art[k]
        if not isinstance(v, int) or isinstance(v, bool) or v <= 0:
            raise ValueError(f"{k} pozitif tam sayı değil: {v!r}")
    if art["integrity_tag"] != _artifact_tag(art):
        raise ValueError("integrity_tag uyuşmuyor (tahrif?)")


def write_artifact_atomic(path, artifact):
    """Atomik yaz (tmp + os.replace — yarı-yazılmış artefakt YOK)."""
    validate_artifact(artifact)
    d = os.path.dirname(os.path.abspath(path))
    os.makedirs(d, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".scanner_ranking.", suffix=".tmp",
                               dir=d)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(artifact, f, indent=1, ensure_ascii=False)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def load_valid_artifact(path, now_ms):
    """Geçerli artefakt → (artefakt, None); yoksa (None, neden).

    Fail-closed: dosya yok / bozuk JSON / şema sapması / hash uyuşmazlığı
    / bayatlık → neden döner; çağıran (beyin) yeni aday ÜRETMEZ.
    """
    if not path or not os.path.exists(path):
        return None, "artefakt yok"
    try:
        with open(path, "r", encoding="utf-8") as f:
            art = json.load(f)
    except (OSError, ValueError) as e:
        return None, f"okunamadı: {type(e).__name__}"
    try:
        validate_artifact(art)
    except ValueError as e:
        return None, f"şema: {e}"
    age = now_ms - art["generated_at_ms"]
    if age < -5_000:
        return None, f"gelecek tarihli: {age}ms"
    if age > art["max_age_ms"]:
        return None, f"bayat: {age}ms > {art['max_age_ms']}ms"
    return art, None


# ---- ağ katmanı (yalnız public salt-okunur GET) ---------------------------

class PublicMarketClient:
    """4 toplu public GET: exchangeInfo, ticker/24hr, bookTicker,
    premiumIndex. 429/418 → ScannerBackoff (koşu iptal). Emir/imza YOK."""

    def __init__(self, session=None, base=DEFAULT_FAPI_BASE, timeout=30.0,
                 sleep=None):
        self.session = session
        self.base = base.rstrip("/")
        self.timeout = timeout
        self._sleep = sleep or time.sleep

    def _get(self, path):
        import requests
        s = self.session
        if s is None:
            s = requests
        r = s.get(self.base + path, timeout=self.timeout)
        if r.status_code in (429, 418):
            raise ScannerBackoff(
                r.status_code, r.headers.get("Retry-After"))
        r.raise_for_status()
        return r.json()

    def fetch_all(self):
        info = self._get("/fapi/v1/exchangeInfo")
        tickers = self._get("/fapi/v1/ticker/24hr")
        books = self._get("/fapi/v1/ticker/bookTicker")
        premium = self._get("/fapi/v1/premiumIndex")
        return info, tickers, books, premium


# ---- servis koşusu ----------------------------------------------------------

def run_scan(*, artifact_path=DEFAULT_ARTIFACT_PATH, now_ms=None,
             min_quote_volume_24h=5_000_000.0, max_spread_pct=0.10,
             market_max_age_ms=120_000,
             max_abs_funding_rate=DEFAULT_MAX_ABS_FUNDING_RATE,
             client=None, json_out=False):
    """Bir tarama koşusu: veri topla → tara → sırala → TAM EVREN artefaktı.

    Dönüş: (exit_code, artifact_or_none). 429/418'de artefakt
    ÜZERİNE YAZILMAZ (bayat artefakt → beyin fail-closed).
    """
    now_ms = now_ms if now_ms is not None else int(time.time() * 1000)
    client = client or PublicMarketClient()
    try:
        info, tickers, books, premium = client.fetch_all()
    except ScannerBackoff as e:
        print(f"GERİ ÇEKİLME: {e} — artefakt dokunulmadı; "
              "timer sonraki turda tekrar dener")
        return EXIT_BACKOFF, None
    res = scan_universe(
        info, tickers, books, premium, now_ms=now_ms,
        min_quote_volume_24h=min_quote_volume_24h,
        max_spread_pct=max_spread_pct,
        market_max_age_ms=market_max_age_ms,
        max_abs_funding_rate=max_abs_funding_rate)
    universe = select_universe(res["rows"])
    art = build_artifact(universe, res["stats"], now_ms=now_ms)
    write_artifact_atomic(artifact_path, art)
    st = res["stats"]
    if json_out:
        print(json.dumps(art, ensure_ascii=False, indent=1))
    else:
        print(f"evren: {st['universe_eligible']} uygun / "
              f"{st['contracts_trading_fapi']} fapi sözleşme "
              f"({st.get('ineligible_contract', 0)} INELIGIBLE_CONTRACT); "
              f"analiz: {st['analysis_universe']}; "
              f"execution geçen: {st['execution_eligible_n']}; "
              f"execution engelli (skorlanacak): "
              f"{st['scored_execution_blocked_n']}; "
              f"veri yetersiz: {st['data_insufficient_n']}; "
              f"artefakt: {len(universe)} sembol (tam evren)")
        for c in universe[:5]:
            mark = {"EXECUTION_ELIGIBLE": "OK ",
                    "SCORED_EXECUTION_BLOCKED": "EXB",
                    "DATA_INSUFFICIENT": "DAT"}[c["status"]]
            print(f"  #{c['rank']} [{mark}] {c['symbol']} qv="
                  f"{(c['quote_volume_24h'] or 0):.0f} spread="
                  f"{(c['spread_pct'] or 0):.4f}%"
                  + ("" if c["status"] == "EXECUTION_ELIGIBLE"
                     else f" neden={','.join(c['execution_reasons']
                                            or c['data_reasons'])}"))
    print(f"RESULT: OK artefakt={artifact_path} "
          f"(tag={art['integrity_tag'][:12]})")
    return EXIT_OK, art


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="CANARY full futures evreni tarayıcı (AŞAMA 3)")
    ap.add_argument("--once", action="store_true",
                    help="bir tarama koşusu (varsayılan davranış)")
    ap.add_argument("--verify", action="store_true",
                    help="artefaktı doğrula (salt-okunur; tarama YOK)")
    ap.add_argument("--json", action="store_true",
                    help="raporu JSON bas")
    ap.add_argument("--artifact-path",
                    default=os.environ.get("CANARY_SCANNER_ARTIFACT",
                                           DEFAULT_ARTIFACT_PATH))
    ap.add_argument("--min-quote-volume-24h", type=float,
                    default=float(os.environ.get(
                        "CANARY_SCANNER_MIN_QUOTE_VOLUME_24H", "5000000")))
    ap.add_argument("--max-spread-pct", type=float,
                    default=float(os.environ.get(
                        "CANARY_SCANNER_MAX_SPREAD_PCT", "0.10")))
    ap.add_argument("--market-max-age-ms", type=int,
                    default=int(os.environ.get(
                        "CANARY_SCANNER_MARKET_MAX_AGE_MS", "120000")))
    args = ap.parse_args(argv)
    if args.verify:
        art, reason = load_valid_artifact(
            args.artifact_path, int(time.time() * 1000))
        if art is None:
            print(f"RED: {reason}")
            return 2
        n_elig = sum(1 for c in art["universe"]
                     if c.get("status") == "EXECUTION_ELIGIBLE")
        print(f"OK: {len(art['universe'])} sembol (tam evren; "
              f"{n_elig} execution geçen); tag="
              f"{art['integrity_tag'][:12]}; üretilme="
              f"{art['generated_at_ms']}")
        return 0
    rc, _ = run_scan(artifact_path=args.artifact_path,
                     min_quote_volume_24h=args.min_quote_volume_24h,
                     max_spread_pct=args.max_spread_pct,
                     market_max_age_ms=args.market_max_age_ms,
                     json_out=args.json)
    return rc


if __name__ == "__main__":
    sys.exit(main())
