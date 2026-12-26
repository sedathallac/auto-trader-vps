"""canary_tf_provider.py — ÜRETİM 5m/15m/1h/4h/1d TF kanıt sağlayıcısı.

TALİMAT (kalan işler) §4.2: kapıyı GERÇEK Brain veri hattına bağla.
P0 ULTRA 2026-12-14 (BÖLÜM B): beşli (5m+15m+1h+4h+1d) kapı. Bu modül,
canary_live.tf_evidence_provider sözleşmesini gerçekleştirir:

  (symbol, direction, now_ms, decision_cycle_id, decision_cutoff)
      → {"5m": kanıt, "15m": kanıt, "1h": kanıt, "4h": kanıt,
         "1d": kanıt}   (veya None)

SİNYAL TANIMI (§4.3 — uydurma YOK):
  Yön = donmuş H1 TSMOM ailesinin AYNI formülü, TF'e özgü lookback'le:
      m = close_son / close_{son-L} − 1        (SON TAMAMLANMIŞ mum)
      yön = +1 (m > 0) / −1 (m < 0) / None (hesaplanamadı)
  Kalite = mom_t analogu (BLOK32 ölçüm ailesi):
      mom_t = m / (σ_bar · √L)   — t-istatistiği benzeri, ölçeksiz
  Parametreler (L, halflife) MANİFEST dosyasından gelir; 15m/1h/4h
  değerleri walk-forward/OOS kalibrasyonuyla dondurulmuştur (aşağıda
  PROVENANCE). 5m/1d değerleri P0 ULTRA genişletmesidir: donmuş tasarım
  deseni (zaman-esdeğer lookback merdivesi + 7 günlük halflife)
  korunarak TANIMLANMIŞTIR — getiri maksimizasyonu için
  walk-forward OPTİMİZE EDİLMEMİŞTİR (bilinçli: güvenlik kapısı).
  Kaynak kodda eşik/lookback İCAT EDİLMEZ.

VERİ BÜTÜNLÜĞÜ (§4.2 kuralları 2-7 + P0 ULTRA B3):
  - her TF yalnız SON TAMAMLANMIŞ mumunu kullanır (open+aralık <= now);
    1d için en son TAMAMLANMIŞ UTC günlük mum (Binance 1d klines
    00:00 UTC'de açılır/kapanır)
  - seri süreklilik: tekdüze artan open_ts + ardışık barlar arası tam
    aralık (gap → series_continuous=False → tf gate TFG_GAP ret)
  - stale: son tamamlanmış mum yaşı 2×aralığı aşarsa ret (1d → 48 sa)
  - look-ahead: cutoff'tan SONRA kapanan mum kullanılmaz (tf gate
    ayrıca denetler — burada veri tarafı da uygular)
  - duplicate open_ts → seri RED
  - yetersiz geçmiş (L+1 bar) → kanıt None (fail-closed)

KARAR DÖNGÜSÜ DAMGASI: her kanıt decision_cycle_id + decision_cutoff
taşır; tf gate farklı döngüden sinyali RED eder. (symbol, cycle) başına
ön bellek — kanıt istenen yönden BAĞIMSIZDIR (TF'in kendi yönünü
bildirir; kapı karşılaştırmayı yapar), LONG+SHORT değerlendirmesi
tek çekimle beslenir.

EMRİ YOKTUR; ağ yalnız enjekte edilen klines_fn üzerinden (üretimde
BinanceFuturesClient.klines — public GET; testte FakeExchange).
"""
import hashlib
import json
import math
import os
from typing import Optional

from canary_tf_gate import (TF_5M, TF_15M, TF_1H, TF_4H, TF_1D,
                            TF_INTERVALS, INTERVAL_MS,
                            TF_DIRECTION_LONG, TF_DIRECTION_SHORT,
                            make_tf_evidence)

# ---- parametre manifesti (KALİBRASYON KAYNAĞI — kod içinde İCAT YOK) ---------
# Şema: her TF için lookback_bars (TSMOM L), halflife_bars (EWMA σ),
# min_bars (L+1 üstü veri tabanı). Değerler canary_research/tf_consensus
# walk-forward/OOS kalibrasyonu tarafından dondurulur; manifest
# eksik/bozuk/sürüm uyuşmaz → sağlayıcı ÇALIŞMAZ (fail-closed —
# varsayılan/uydurma parametreyle sinyal ÜRETİLMEZ).
#
# P0-C (2026-12-10) BÜTÜNLÜK KAPISI: aktivasyon aracı (deploy/
# install_tf_manifest.py) üretim manifestine provenance.activation.
# params_sha256 yazar — parametre bloğunun KANONİK JSON sha256'i. Bu
# alan VARSA load_tf_params yeniden hesaplayıp karşılaştırır; uyuşmazlık
# TfParamsError (manifest sonradan DEĞİŞTİRİLMİŞ → sağlayıcı kurulmaz →
# REQUIRED TF kapısı ENTRY'leri fail-closed bloklar). Alan yoksa (ör.
# doğrudan araştırma çıktısı) yapısal doğrulama tek başına geçerli.
#
# SÜRÜM 2 (P0 ULTRA 2026-12-14): manifest BEŞ TF (5m/15m/1h/4h/1d)
# içermek zorundadır. Sürüm 1 (üç TF) manifestler RED edilir — karma
# kapı YOKTUR (üç TF kanıtla beş TF kapısı açılamaz). Eski üretim
# manifesti v1 iken yeni kod çalışırsa sağlayıcı KURULAMAZ → REQUIRED
# TF kapısı ENTRY'leri fail-closed bloklar (geçiş güvenliği).
TF_PARAMS_MANIFEST_VERSION = 2


class TfParamsError(Exception):
    """Manifest eksik/bozuk/sürüm uyuşmazlığı — sağlayıcı kurulamaz."""


def canonical_params_sha256(params):
    """Parametre bloğunun kanonik sha256'i (kurulum aracıyla AYNI şekil)."""
    canon = json.dumps(params, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def load_tf_params(manifest_path):
    """Kalibre edilmiş TF parametre manifestini KATI doğrulamayla yükler.

    Dönen: {"15m": {lookback_bars, halflife_bars, min_bars}, ...}
    Herhangi bir sapma TfParamsError (fail-closed).
    provenance.activation.params_sha256 VARSA bütünlük de doğrulanır."""
    if not manifest_path or not os.path.exists(manifest_path):
        raise TfParamsError(f"TF parametre manifesti YOK: {manifest_path!r}")
    try:
        with open(manifest_path, encoding="utf-8") as f:
            m = json.load(f)
    except (OSError, ValueError) as e:
        raise TfParamsError(f"manifest okunamadı: {e}") from e
    if m.get("version") != TF_PARAMS_MANIFEST_VERSION:
        raise TfParamsError(
            f"manifest sürümü {m.get('version')!r} ≠ "
            f"{TF_PARAMS_MANIFEST_VERSION}")
    status = m.get("status")
    if status not in ("FROZEN", "PROPOSED"):
        raise TfParamsError(f"manifest durumu geçersiz: {status!r}")
    params = m.get("params")
    if not isinstance(params, dict) or set(params) != set(TF_INTERVALS):
        raise TfParamsError(
            "manifest beş TF (5m/15m/1h/4h/1d) içermeli — sürüm 2 sözleşmesi")
    out = {}
    for tf in TF_INTERVALS:
        p = params[tf]
        if not isinstance(p, dict):
            raise TfParamsError(f"{tf}: param bloğu dict değil")
        lb = p.get("lookback_bars")
        hl = p.get("halflife_bars")
        mn = p.get("min_bars")
        for name, v, lo in (("lookback_bars", lb, 1),
                            ("halflife_bars", hl, 1),
                            ("min_bars", mn, 2)):
            if not isinstance(v, int) or isinstance(v, bool) or v < lo:
                raise TfParamsError(
                    f"{tf}.{name} geçersiz: {v!r} (>= {lo} tamsayı olmalı)")
        if mn < lb + 1:
            raise TfParamsError(
                f"{tf}.min_bars ({mn}) lookback+1 ({lb + 1}) altında olamaz")
        out[tf] = {"lookback_bars": lb, "halflife_bars": hl,
                   "min_bars": mn}
    # P0-C bütünlük kapısı: aktivasyon sırasında mühürlenmiş params hash'i
    # (yoksa atlanır — araştırma çıktıları hash taşımaz; yapısal doğrulama
    # her durumda yukarıda yapıldı). Uyuşmazlık = kurulumdan sonra oynama.
    try:
        sealed = (((m.get("provenance") or {}).get("activation") or {})
                  .get("params_sha256"))
    except AttributeError:
        sealed = None
    if sealed is not None:
        actual = canonical_params_sha256(out)
        if actual != sealed:
            raise TfParamsError(
                f"params hash uyuşmazlığı: mühürlü {str(sealed)[:12]} != "
                f"dosyadaki {actual[:12]} — manifest bozulmuş/değiştirilmiş")
    return out


# ---- seri doğrulama (saf) -----------------------------------------------------

def validate_kline_series(rows, interval_ms, now_ms, min_bars,
                           decision_cutoff=None):
    """Binance kline satırları (tam biçim: [open_ts, o, h, l, c, v,
    close_ts, ...]) üzerinde veri bütünlüğü.

    Dönen: (ok, reason, last_completed_idx, meta)
      ok=False → reason (tf gate'e series_continuous=False olarak akar)
      meta: son tamamlanmış mum open_ts/close_ts + bar sayısı"""
    if not isinstance(rows, list) or len(rows) < min_bars:
        return False, f"yetersiz bar ({len(rows) if isinstance(rows, list) else 0} < {min_bars})", None, {}
    prev_open = None
    for i, r in enumerate(rows):
        try:
            open_ts = int(r[0])
        except (TypeError, ValueError, IndexError):
            return False, f"bar {i}: open_ts sayısal değil", None, {}
        if prev_open is not None:
            if open_ts <= prev_open:
                return False, (f"bar {i}: open_ts tekdüze artmıyor "
                               f"({open_ts} <= {prev_open})"), None, {}
            if open_ts - prev_open != interval_ms:
                return False, (f"bar {i}: mum gap'i "
                               f"({open_ts - prev_open} ≠ {interval_ms})"), \
                    None, {}
        prev_open = open_ts
    # son TAMAMLANMIŞ mum: open + aralık <= now (kapanmamış mum KULLANILMAZ)
    last_idx = len(rows) - 1
    last_open = int(rows[last_idx][0])
    last_close_ts = last_open + interval_ms
    if last_close_ts > now_ms:
        if last_idx == 0:
            return False, "tek bar ve o da kapanmamış", None, {}
        last_idx -= 1
        last_open = int(rows[last_idx][0])
        last_close_ts = last_open + interval_ms
        if last_close_ts > now_ms:
            return False, "kapanmış mum YOK", None, {}
    # stale: son tamamlanmış mum 2×aralıktan eski
    if now_ms - last_close_ts > 2 * interval_ms:
        return False, (f"stale: son mum {now_ms - last_close_ts} ms yaşlı "
                       f"(izin {2 * interval_ms})"), None, {}
    # look-ahead: karar kesitinden SONRA kapanan mum kanıt OLAMAZ —
    # cutoff verildiyse son tamamlanmış mum cutoff'tan ÖNCE kapanmalı
    if decision_cutoff is not None and last_close_ts > decision_cutoff:
        # cutoff'a kadar in (yalnız tamamlanmış ve cutoff-öncesi)
        while last_idx >= 0 and \
                int(rows[last_idx][0]) + interval_ms > decision_cutoff:
            last_idx -= 1
        if last_idx < min_bars - 1:
            return False, ("cutoff öncesi yeterli tamamlanmış bar YOK "
                           "(look-ahead koruması)"), None, {}
        last_open = int(rows[last_idx][0])
        last_close_ts = last_open + interval_ms
    meta = {"last_bar_open_ts": last_open,
            "last_bar_close_ts": last_close_ts,
            "n_bars": last_idx + 1}
    return True, "", last_idx, meta


# ---- sinyal (donmuş aile — §4.3) ----------------------------------------------

def tsmom_direction(closes, lookback_bars):
    """m = close[-1]/close[-1-L] − 1 → +1/−1; hesaplanamazsa None.

    closes yalnız TAMAMLANMIŞ mumlara ait olmalı (çağıranın sözleşmesi)."""
    n = len(closes)
    if n < lookback_bars + 1:
        return None
    c_now = closes[-1]
    c_then = closes[-1 - lookback_bars]
    if not (math.isfinite(c_now) and math.isfinite(c_then)) or c_then <= 0:
        return None
    m = c_now / c_then - 1.0
    if not math.isfinite(m) or m == 0.0:
        return None          # nötr momentum → yön YOK (kapı RED eder)
    return TF_DIRECTION_LONG if m > 0 else TF_DIRECTION_SHORT


def momentum_quality(closes, lookback_bars, halflife_bars):
    """mom_t analogu: m / (σ_bar·√L) — BLOK32 ölçüm ailesi (ölçeksiz).

    σ_bar: close-to-close log getiriler üzerinde EWMA (halflife TF'e
    özgü, manifesten). Hesaplanamazsa None (fail-closed — uydurma yok)."""
    n = len(closes)
    if n < lookback_bars + 2:
        return None
    lam = math.exp(math.log(0.5) / halflife_bars)
    var = None
    for i in range(1, n):
        c0, c1 = closes[i - 1], closes[i]
        if not (math.isfinite(c0) and math.isfinite(c1)) or c0 <= 0 or c1 <= 0:
            return None
        r = math.log(c1 / c0)
        var = r * r if var is None else (lam * var + (1 - lam) * r * r)
    if var is None or var <= 0:
        return None
    sigma = math.sqrt(var)
    c_now = closes[-1]
    c_then = closes[-1 - lookback_bars]
    m = c_now / c_then - 1.0
    if not math.isfinite(m):
        return None
    q = m / (sigma * math.sqrt(lookback_bars))
    return q if math.isfinite(q) else None


# ---- sağlayıcı -----------------------------------------------------------------

class TfEvidenceProvider:
    """canary_live.tf_evidence_provider sözleşmesi (üretim).

    klines_fn(symbol, interval, limit) → Binance kline satırları.
    Üretimde BinanceFuturesClient.klines (public GET, ağırlık bütçeli
    çağırıcı sorumluluğunda); testte FakeExchange.klines.

    manifest_path: kalibre edilmiş parametre manifesti (load_tf_params
    KATI doğrulama; TfParamsError → kurulum PATLAR — sessiz varsayılan
    YOK; §4.3 "parametre icat edilmez").

    Önbellek: (symbol, decision_cycle_id) → kanıt sözlüğü. Aynı döngüde
    LONG+SHORT değerlendirmesi ve tarama katmanı tek çekimle beslenir.
    Farklı döngü → yeni çekim (taşıma YOK)."""

    def __init__(self, klines_fn, manifest_path, *, extra_bars=16,
                 max_cache=256):
        self._klines_fn = klines_fn
        self.params = load_tf_params(manifest_path)
        self._manifest_path = manifest_path
        try:
            from canary_decision_provenance import manifest_version_of
            self._manifest_version = manifest_version_of(manifest_path)
        except Exception:
            self._manifest_version = None
        self._strategy_version = os.environ.get(
            "CANARY_STRATEGY_VERSION", "hyp031-v2")
        self._extra_bars = int(extra_bars)
        self._cache = {}
        self._max_cache = int(max_cache)
        self.last_error = None
        # P0 ULTRA B4: TF başına son durum (denetim/reason-kod ayrımı
        # için — 'ok' / 'klines_hatasi: …' / 'seri_reddi: …' / 'notr').
        # Karar yoluna DEĞİL, yalnız gözlemlenebilirliğe hizmet eder.
        self.last_tf_status = {}

    # -- tek TF kanıtı -----------------------------------------------------
    def _evidence_for_tf(self, tf, symbol, now_ms, decision_cycle_id,
                         decision_cutoff):
        p = self.params[tf]
        interval_ms = INTERVAL_MS[tf]
        limit = p["min_bars"] + self._extra_bars
        try:
            rows = self._klines_fn(symbol, tf, limit)
        except Exception as e:                     # noqa: BLE001 — fail-closed
            self.last_error = f"{tf} klines hatası: {type(e).__name__}: {e}"
            self.last_tf_status[tf] = f"klines_hatasi: {e}"
            return None
        ok, reason, last_idx, meta = validate_kline_series(
            rows, interval_ms, now_ms, p["min_bars"],
            decision_cutoff=decision_cutoff)
        if not ok:
            self.last_error = f"{tf} seri reddi: {reason}"
            self.last_tf_status[tf] = f"seri_reddi: {reason}"
            return None
        closes = [float(r[4]) for r in rows[:last_idx + 1]]
        # PROVENANCE (2026-12-26): karar anindaki REST kline surumunun
        # parmak izi + retrieval zamani (yalniz ek alan; karar davranisi
        # DEGISMEZ).
        try:
            from canary_decision_provenance import canonical_bars_hash
            import time as _time
            _retrieval_ts = int(_time.time() * 1000)
            _src_hash = canonical_bars_hash(rows[:last_idx + 1],
                                            interval_ms)
        except Exception:
            _retrieval_ts = None
            _src_hash = None
        direction = tsmom_direction(closes, p["lookback_bars"])
        if direction is None:
            self.last_tf_status[tf] = "notr"
            _ev = make_tf_evidence(
                tf, None, meta["last_bar_open_ts"],
                meta["last_bar_close_ts"], quality=None,
                signal_ts=now_ms, error="nötr/hesaplanamayan momentum",
                series_continuous=True,
                decision_cycle_id=decision_cycle_id,
                decision_cutoff=decision_cutoff)
            _ev["provenance"] = {"source_hash": _src_hash,
                                 "retrieval_ts": _retrieval_ts,
                                 "market_data_source": "binance_public_klines",
                                 "manifest_version": self._manifest_version,
                                 "strategy_version": self._strategy_version}
            return _ev
        quality = momentum_quality(closes, p["lookback_bars"],
                                   p["halflife_bars"])
        self.last_tf_status[tf] = "ok"
        _ev = make_tf_evidence(
            tf, direction, meta["last_bar_open_ts"],
            meta["last_bar_close_ts"], quality=quality,
            signal_ts=now_ms, series_continuous=True,
            decision_cycle_id=decision_cycle_id,
            decision_cutoff=decision_cutoff)
        _ev["provenance"] = {"source_hash": _src_hash,
                             "retrieval_ts": _retrieval_ts,
                             "market_data_source": "binance_public_klines",
                             "manifest_version": self._manifest_version,
                             "strategy_version": self._strategy_version}
        return _ev

    # -- canary_live sözleşmesi ---------------------------------------------
    def __call__(self, symbol, direction, now_ms, decision_cycle_id,
                 decision_cutoff):
        """(§4.2 + P0 ULTRA B1) beş TF kanıtı; herhangi biri alınamazsa
        None (fail-closed — kısmi kanıt KISMİ GEÇİŞ üretmez)."""
        if not decision_cycle_id:
            self.last_error = "decision_cycle_id YOK"
            return None
        key = (symbol, decision_cycle_id)
        hit = self._cache.get(key)
        if hit is not None:
            return hit
        out = {}
        for tf in TF_INTERVALS:
            ev = self._evidence_for_tf(tf, symbol, now_ms,
                                       decision_cycle_id, decision_cutoff)
            if ev is None:
                self.last_error = (
                    self.last_error or f"{tf} kanıtı alınamadı")
                return None
            out[tf] = ev
        if len(self._cache) >= self._max_cache:
            self._cache.clear()
        self._cache[key] = out
        return out
