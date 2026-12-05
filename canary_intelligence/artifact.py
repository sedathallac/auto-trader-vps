"""artifact.py — doğrulama artefaktı şeması (sürümlü, hash'li).

GÖREV 12 §7.1: çevrimiçi döngü artefaktı TÜKETİR — yeniden tahmin
etmez. Artefakt şeması: artifact_id, schema_version, protocol_hash,
strategy_hash, data_manifest_hash, universe_version, generated_at (UTC),
valid_until (TTL), cost_label; her (sembol, yön, varyant) için
shrunk_mean, posterior_sd, LCB, bootstrap_CI, n_trades, eff_N, status;
içerik hash'i. Yenileme = yeni üretim = yeni deneme ailesi; eski
artefakt DEĞİŞMEZ (immutability — append-only üretim kaydı).
"""
from __future__ import annotations

import hashlib
import json
import os
import time

ARTIFACT_SCHEMA_VERSION = "canary_artifact_v1"


def content_hash(entries: dict) -> str:
    """(sembol, yön, varyant) girdilerinin kanonik içerik hash'i."""
    from .decision_log import canonical_json
    return hashlib.sha256(
        canonical_json(entries).encode("utf-8")).hexdigest()


def build_artifact(*, protocol_hash: str, strategy_hash: str,
                   data_manifest_hash: str, universe_version: str,
                   entries: dict, cost_label: str,
                   generated_at_utc: str, ttl_days: int = 365,
                   status_global: str = "OK",
                   notes: dict | None = None) -> dict:
    """Artefakt sözlüğü üret (henüz diske YAZMAZ — pipeline yazar).

    entries: {(symbol, direction, variant): {shrunk_mean,
    posterior_sd, lcb, lcb_type, bootstrap_ci, n_trades, eff_n,
    status}} — status ∈ {OK, INSUFFICIENT, LCB_BELOW_COST, ...}.
    """
    ch = content_hash(entries)
    gen_ts = _parse_utc(generated_at_utc)
    valid_until = time.strftime(
        "%Y-%m-%dT%H:%M:%SZ", time.gmtime(gen_ts + ttl_days * 86400))
    art = {
        "artifact_id": "ART-" + hashlib.sha256(
            (protocol_hash + strategy_hash + data_manifest_hash
             + ch).encode()).hexdigest()[:24],
        "schema_version": ARTIFACT_SCHEMA_VERSION,
        "protocol_hash": protocol_hash,
        "strategy_hash": strategy_hash,
        "data_manifest_hash": data_manifest_hash,
        "universe_version": universe_version,
        "generated_at": generated_at_utc,
        "valid_until": valid_until,
        "ttl_days": ttl_days,
        "cost_label": cost_label,
        "status_global": status_global,
        "entries": entries,
        "content_hash": ch,
        "notes": notes or {},
    }
    return art


def _parse_utc(s: str) -> float:
    return time.mktime(time.strptime(s, "%Y-%m-%dT%H:%M:%SZ")) - \
        time.timezone


def write_artifact(artifact: dict, path: str) -> str:
    """Artefaktı diske yaz (atomik: tmp + rename). Dönüş: SHA256."""
    os.makedirs(os.path.dirname(os.path.abspath(path)) or ".",
                exist_ok=True)
    blob = json.dumps(artifact, sort_keys=True, indent=2,
                      ensure_ascii=False)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(blob)
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def load_artifact(path: str) -> dict:
    """Artefaktı yükle + bütünlük doğrula (content_hash, şema, TTL).

    Bozuk/eksik → ValueError (fail-closed; çağıran NO_TRADE üretir).
    """
    with open(path, "r", encoding="utf-8") as f:
        art = json.load(f)
    if art.get("schema_version") != ARTIFACT_SCHEMA_VERSION:
        raise ValueError(f"artefakt şema sürümü bilinmiyor: "
                         f"{art.get('schema_version')}")
    if content_hash(art.get("entries", {})) != art.get("content_hash"):
        raise ValueError("artefakt content_hash DOGRULANAMADI")
    if artifact_expired(art):
        raise ValueError("artefakt TTL ASILDI (valid_until gecti)")
    return art


def artifact_expired(artifact: dict, *, now: float | None = None) -> bool:
    now = now if now is not None else time.time()
    vu = _parse_utc(artifact.get("valid_until",
                                 "1970-01-01T00:00:00Z"))
    return now > vu


def verify_protocol_match(artifact: dict, protocol_hash: str) -> bool:
    """PROTOCOL_MISMATCH kontrolü (karar döngüsü kapısı)."""
    return artifact.get("protocol_hash") == protocol_hash
