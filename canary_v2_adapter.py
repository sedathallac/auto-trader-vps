#!/usr/bin/env python3
"""canary_v2_adapter.py — ACADEMIC V2 canlı karar kaynağı arayüzü.

Hazırlık belgesi (CANARY_ACADEMIC_V2_LIVE_MIGRATION_READINESS_20261213
§3/§4/§7/§8) uyarınca: araştırma sınıflandırması (SUPPORTED faktörler)
üretim tarafına TEK sürümlü, SHA-sabitlemeli artefaktla taşınır —
`canary_v2_weights.json`. Bu modül o artefaktı yükler/doğrular ve
donmuş motor değerlerinden (canary_v2_engine) kompozit skor üretir.

SÖZLEŞMELER:
  - Araştırma modülleri/DB'leri canlı sürece import/erişilmez; tek köprü
    weights artefaktıdır (elle düzenleme YOK — export_v2_weights.py üretir).
  - Kompozit kuralı prereg §7.2 SHADOW sözleşmesi: SUPPORTED faktörlerin
    İŞARET-DÜZELTMELİ z-skorlarının eşit ağırlıklı ortalaması. Keyfi
    ağırlık YOK; z normalizasyonu TRAINVAL donmuş z_ref referanslarıyla.
  - Aday eşiği (`candidate_min_dir_z`) KODDA İCAT EDİLMEZ — artefakt
    taşıyan bir alandır (araştırma çıktısı; eksik → UNAVAILABLE,
    fail-closed).
  - dir_short_z = −dir_long_z: donmuş etiket sözleşmesinin mekanik
    aynası (net_s = −gross − maliyet; bağımsız SHORT modeli DEĞİLDİR —
    belgelenmiş deterministik dönüş).
  - FAIL-CLOSED (§7): artefakt yok/bozuk/sha uyuşmaz/sürüm uyuşmaz/
    SUPPORTED=0/z_ref eksik/eşik eksik/stale → UNAVAILABLE → döngü
    NO_TRADE + V2_SOURCE_UNAVAILABLE olayı; legacy'ye geri düşüş YOK.
  - Eksik faktör verisi olan sembol SKORLANMAZ (fail-closed).
  - ENTRY_SOURCE: "legacy" (varsayılan; mevcut quality hattı) | "v2"
    (CANARY_ENTRY_SOURCE env — operatör arm kararı; brain runner +
    canary_live aynı etiketi okur).

SUPPORTED=0 gerçeği (2026-12-14): V2 RESEARCH_ACCEPTANCE RED, 0/28
SUPPORTED → geçerli bir weights artefaktı ÜRETİLEMEZ → bu kaynak
üretimde daima UNAVAILABLE döner ve V2 ENTRY yetkisi YOKTUR. Kod yolu
hazırdır; aktivasyon araştırma kapıları + operatör onayına bağlıdır.
"""
from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass, field
from typing import Optional

from canary_v2_engine import (FACTOR_NAMES, EXPECTED_SIGN, HIST_BARS,
                              compute_factors)

# Tek sürüm sabiti (canary_brain.MODEL_VERSION deseni): weights artefaktı
# bu sürümle damgalanır; brain kayıtları + canary_live guard'ı aynı
# değeri bekler. Araştırma döngüsü ilerlediğinde ÜÇ yer birlikte güncellenir
# (export → artefakt → bu sabit) — srümüm uyuşmazlığı fail-closed REDdir.
V2_MODEL_VERSION = "canary-v2-20261213"

# ENTRY kaynak etiketleri (CANARY_ENTRY_SOURCE env değerleri)
ENTRY_SOURCE_LEGACY = "legacy"
ENTRY_SOURCE_V2 = "v2"
ENTRY_SOURCES = (ENTRY_SOURCE_LEGACY, ENTRY_SOURCE_V2)

# weights artefaktı şeması (hazırlık belgesi §3)
WEIGHTS_SCHEMA_VERSION = 1
COMPOSITE_RULE = "equal_weight_sign_corrected_z"
DEFAULT_WEIGHTS_PATH = "/var/lib/futures-canary/canary_v2_weights.json"

# Artefakt yaşı tavanı: sınıflandırma donmuş bir araştırma çıktısıdır;
# referanslar yaşla bozulmaz — tavan yalnız terk edilmiş/çöp artefaktı
# reddeder (cömert sınır; operatör env ile sıkılaştırabilir).
DEFAULT_MAX_STALE_MS = 180 * 24 * 3600 * 1000

# fail-closed ret kodları (V2W_ = v2 weights)
V2W_MISSING = "V2W_MISSING"
V2W_UNREADABLE = "V2W_UNREADABLE"
V2W_SCHEMA = "V2W_SCHEMA_MISMATCH"
V2W_SHA = "V2W_SELF_SHA256_MISMATCH"
V2W_VERSION = "V2W_MODEL_VERSION_MISMATCH"
V2W_NO_FACTORS = "V2W_NO_SUPPORTED_FACTORS"
V2W_FACTOR_UNKNOWN = "V2W_FACTOR_COL_UNKNOWN"
V2W_ZREF = "V2W_ZREF_INVALID"
V2W_THRESHOLD = "V2W_CANDIDATE_THRESHOLD_MISSING"
V2W_STALE = "V2W_ARTIFACT_STALE"
V2W_MIN_BARS = "V2W_MIN_BARS_INVALID"


def weights_payload_sha256(payload: dict) -> str:
    """Artefaktın kanonik gövdesinin SHA256'i (self_sha256 alanı hariç).

    export_v2_weights.py AYNI kanonik formu (sort_keys, kompakt
    ayraçlar, utf-8) yazar — iki taraf tek fonksiyon sözleşmesiyle
    hizalanır; elle düzenlenen herhangi bir alan sha uyuşmazlığı üretir.
    """
    body = {k: v for k, v in payload.items() if k != "self_sha256"}
    import hashlib
    return hashlib.sha256(
        json.dumps(body, sort_keys=True, ensure_ascii=False,
                   separators=(",", ":")).encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class WeightFactor:
    """Tek SUPPORTED faktör: kolon, beklenen işaret, donmuş z referansı."""
    col: str
    expected_sign: int
    z_mean: float
    z_sd: float


@dataclass(frozen=True)
class Weights:
    """Doğrulanmış weights artefaktı (değiştirilemez)."""
    factors: tuple
    candidate_min_dir_z: float
    v2_model_version: str
    min_bars: int
    generated_at_ms: int
    provenance: dict = field(default_factory=dict)
    path: str = ""
    self_sha256: str = ""


class V2SourceState:
    """Kaynak durumu: READY | UNAVAILABLE(reason) — sessiz çalışma YOK."""

    def __init__(self, ready: bool, reason: str = "", weights=None):
        self.ready = bool(ready)
        self.reason = str(reason)
        self.weights = weights

    def __repr__(self):
        return (f"V2SourceState(READY, {self.weights.v2_model_version})"
                if self.ready else
                f"V2SourceState(UNAVAILABLE, {self.reason!r})")


def load_weights(path: str, *, now_ms: int,
                 expected_model_version: str = V2_MODEL_VERSION,
                 max_stale_ms: int = DEFAULT_MAX_STALE_MS):
    """Weights artefaktını yükler + TÜM sözleşmeleri doğrular.

    Dönüş: (Weights | None, V2SourceState). Herhangi bir ihlal →
    (None, UNAVAILABLE(reason)) — kısmi yükleme YOK (fail-closed).
    """
    if not path or not os.path.exists(path):
        return None, V2SourceState(False, f"{V2W_MISSING}:{path}")
    try:
        with open(path, encoding="utf-8") as f:
            payload = json.load(f)
    except (OSError, ValueError) as e:
        return None, V2SourceState(False, f"{V2W_UNREADABLE}:{type(e).__name__}")
    if not isinstance(payload, dict):
        return None, V2SourceState(False, f"{V2W_UNREADABLE}:kök dict değil")
    if payload.get("schema_version") != WEIGHTS_SCHEMA_VERSION:
        return None, V2SourceState(
            False, f"{V2W_SCHEMA}:beklenen={WEIGHTS_SCHEMA_VERSION} "
            f"gelen={payload.get('schema_version')!r}")
    if payload.get("composite_rule") != COMPOSITE_RULE:
        return None, V2SourceState(
            False, f"{V2W_SCHEMA}:composite_rule="
            f"{payload.get('composite_rule')!r} != {COMPOSITE_RULE!r}")
    sha = weights_payload_sha256(payload)
    if payload.get("self_sha256") != sha:
        return None, V2SourceState(
            False, f"{V2W_SHA}:artefakt={str(payload.get('self_sha256'))[:16]} "
            f"hesaplanan={sha[:16]} (elle düzenlenmiş olabilir)")
    if payload.get("v2_model_version") != expected_model_version:
        return None, V2SourceState(
            False, f"{V2W_VERSION}:artefakt="
            f"{payload.get('v2_model_version')!r} != "
            f"beklenen={expected_model_version!r}")
    factors_raw = payload.get("factors") or []
    if not factors_raw:
        # SUPPORTED=0 → araştırma kapıları geçilmemiş → canlıya ALINMAZ
        return None, V2SourceState(False, V2W_NO_FACTORS)
    factors = []
    for fr in factors_raw:
        col = fr.get("col")
        if col not in EXPECTED_SIGN:
            return None, V2SourceState(False, f"{V2W_FACTOR_UNKNOWN}:{col}")
        zr = fr.get("z_ref") or {}
        mean, sd = zr.get("mean"), zr.get("sd")
        if not (isinstance(mean, (int, float)) and math.isfinite(mean)
                and isinstance(sd, (int, float)) and math.isfinite(sd)
                and sd > 0):
            return None, V2SourceState(False, f"{V2W_ZREF}:{col}")
        factors.append(WeightFactor(
            col=col, expected_sign=int(fr.get("expected_sign", 0)),
            z_mean=float(mean), z_sd=float(sd)))
    thr = payload.get("candidate_min_dir_z")
    if not (isinstance(thr, (int, float)) and math.isfinite(thr)):
        return None, V2SourceState(False, V2W_THRESHOLD)
    min_bars = payload.get("min_bars", HIST_BARS)
    if not (isinstance(min_bars, int) and min_bars >= HIST_BARS):
        return None, V2SourceState(
            False, f"{V2W_MIN_BARS}:{min_bars!r} < {HIST_BARS}")
    gen = payload.get("generated_at_ms")
    if not (isinstance(gen, (int)) and gen > 0):
        return None, V2SourceState(False, f"{V2W_STALE}:generated_at_ms yok")
    age = int(now_ms) - gen
    if age < -24 * 3600 * 1000:
        return None, V2SourceState(
            False, f"{V2W_STALE}:generated_at_ms gelecekte (age={age}ms)")
    if age > max_stale_ms:
        return None, V2SourceState(
            False, f"{V2W_STALE}:age={age}ms > {max_stale_ms}ms")
    w = Weights(factors=tuple(factors),
                candidate_min_dir_z=float(thr),
                v2_model_version=expected_model_version,
                min_bars=int(min_bars), generated_at_ms=int(gen),
                provenance=dict(payload.get("provenance") or {}),
                path=str(path), self_sha256=sha)
    return w, V2SourceState(True, "", w)


def score_factors(weights: Weights, factor_values: dict):
    """Donmuş motor değerlerinden kompozit skor.

    Dönüş: {"dir_long_z", "dir_short_z", "factor_z", "n_factors"} |
    None. None koşulları (fail-closed — eksik veriyle skor ÜRETİLMEZ):
      - weights'teki HER faktörün değeri None olmayan finite sayı
        olmalı (eksik faktör → sembol skorlanmaz; araştırma sözleşmesi).
      - beklenen işaret artefaktta 0 olamaz (yönsüz faktör kompozide
        işaret-düzeltmesi yapılamaz → skor anlamsız olur).
    """
    zs = {}
    for f in weights.factors:
        v = factor_values.get(f.col)
        if not (isinstance(v, (int, float)) and math.isfinite(v)):
            return None
        if f.expected_sign == 0:
            return None
        zs[f.col] = (float(v) - f.z_mean) / f.z_sd
    # prereg §7.2: işaret-düzeltmeli z eşit ağırlıklı ortalama
    composite = sum(zs[f.col] * f.expected_sign for f in weights.factors) \
        / len(weights.factors)
    if not math.isfinite(composite):
        return None
    return {"dir_long_z": composite,
            "dir_short_z": -composite,      # donmuş etiket sözleşmesi aynası
            "factor_z": zs, "n_factors": len(weights.factors)}


def is_v2_candidate(weights: Weights, score: dict, direction: int) -> bool:
    """Adaylık: yön-skoru artefakt eşiğini geçiyorsa (eşik kodda YOK)."""
    if not score:
        return False
    z = score["dir_long_z"] if direction > 0 else score["dir_short_z"]
    return z >= weights.candidate_min_dir_z


def score_symbol(weights: Weights, bars: list, *, funding=None,
                 btc_bars=None, market_cs=None, asof_ms=None):
    """Tek sembol: motor değerleri → kompozit skor (eksik → None).

    Dönüş: score dict (score_factors çıktısı + candidate_min_dir_z +
    n_bars) | None. Eksik/bozuk girdi hiçbir durumda skora
    dönüşTÜRÜLMEZ (fail-closed; 'V2_FACTOR_MISSING' kaydı çağıran
    tarafa aittir)."""
    if len(bars) < weights.min_bars:
        return None
    try:
        values, _missing = compute_factors(
            bars, funding=funding, btc_bars=btc_bars, market_cs=market_cs,
            asof_ms=asof_ms, cols=[f.col for f in weights.factors])
    except (ValueError, TypeError, KeyError, ZeroDivisionError,
            OverflowError):
        return None                   # motor istisnası → skor YOK (§7.4)
    score = score_factors(weights, values)
    if score is None:
        return None
    score["candidate_min_dir_z"] = weights.candidate_min_dir_z
    score["n_bars"] = len(bars)
    return score
