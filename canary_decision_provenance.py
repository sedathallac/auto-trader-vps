"""canary_decision_provenance.py — karar anı veri provenance kaydı.

Sorun (2026-12-26 raporu): karar anında TF provider REST'ten kline çeker
ama ham kline serisi / source hash / retrieval zamanı / manifest sürümü
kalıcı olarak saklanmaz. Bu modül, mevcut TF evidence akışını DEĞİŞTİRMEDEN
her karar için provenance satırı üretir (yalnız özet; tam kline masaüstü
kopyası değil — disk maliyeti düşük).

Alanlar (her karar / TF için):
  decision_id, cycle_id, symbol, timeframe, bar_open_ts, bar_close_ts,
  market_data_source, retrieval_ts, data_freshness_ms,
  source_hash, missing, manifest_version, strategy_version,
  feature_snapshot_ref

source_hash = kanonik JSON (o,h,l,c,qv + bar open/close ts) SHA256 —
REST'ten alınan tam sürümün sıkıştırılmış parmak izi.
"""
from __future__ import annotations

import hashlib
import json
import time

PROVENANCE_SCHEMA = "decision-provenance/1"


def canonical_bars_hash(rows, interval_ms):
    """Kline satırlarının (open_ts, o,h,l,c,qv) kanonik SHA256'i."""
    parts = []
    for r in rows or []:
        try:
            parts.append([
                int(r[0]), r[1], r[2], r[3], r[4], r[5]])
        except (TypeError, ValueError, IndexError):
            continue
    canon = json.dumps(parts, separators=(",", ":"))
    return hashlib.sha256(canon.encode("utf-8")).hexdigest()


def build_provenance(decision_id, cycle_id, symbol, timeframe,
                     bar_open_ts, bar_close_ts, rows, interval_ms,
                     retrieval_ts=None, data_source="binance_public_klines",
                     manifest_version=None, strategy_version=None,
                     feature_snapshot_ref=None, now_ms=None):
    """Tek TF provenance satırı üretir."""
    retrieval_ts = int(retrieval_ts if retrieval_ts is not None
                       else (now_ms or time.time() * 1000))
    now_ms = int(now_ms if now_ms is not None else retrieval_ts)
    freshness = None
    if bar_close_ts is not None:
        freshness = max(0, now_ms - int(bar_close_ts))
    return {
        "schema": PROVENANCE_SCHEMA,
        "decision_id": decision_id,
        "cycle_id": cycle_id,
        "symbol": symbol,
        "timeframe": timeframe,
        "bar_open_ts": bar_open_ts,
        "bar_close_ts": bar_close_ts,
        "market_data_source": data_source,
        "retrieval_ts": retrieval_ts,
        "data_freshness_ms": freshness,
        "source_hash": canonical_bars_hash(rows, interval_ms),
        "missing": not rows,
        "manifest_version": manifest_version,
        "strategy_version": strategy_version,
        "feature_snapshot_ref": feature_snapshot_ref,
    }


def manifest_version_of(manifest_path):
    """Manifest dosyasindan version alani (yoksa None)."""
    try:
        with open(manifest_path, encoding="utf-8") as f:
            m = json.load(f)
        return m.get("version")
    except Exception:
        return None
