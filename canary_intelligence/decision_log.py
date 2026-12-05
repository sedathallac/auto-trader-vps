"""decision_log.py — kanonik JSON karar kaydı + append-only hash zinciri.

GÖREV 12 §7.10: deterministik `decision` bloğu + ayrı `telemetry`
bloğu. Hash zinciri YALNIZ `decision`'ı kapsar. Kanonik JSON: sıralı
anahtar, sabit sayı biçimi, UTC ISO-8601 Z. Append-only (O_APPEND +
fsync), atomik yazım, çift kayıt yok, zincir doğrulayıcı.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading

CANONICAL_SCHEMA_VERSION = "decision_log_v1"


def canonical_json(obj) -> str:
    """Kanonik serileştirme: sıralı anahtar + sabit float biçimi.

    Floatlar 12 anlamlı basamağa yuvarlanır (aynı değer → aynı dizgi);
    int/bool/str/None/bytes yok. -0.0 normalize edilir.
    """
    return json.dumps(_canon(obj), sort_keys=True, separators=(",", ":"),
                      ensure_ascii=False, allow_nan=False)


def _canon(obj):
    if isinstance(obj, bool) or obj is None:
        return obj
    if isinstance(obj, int):
        return obj
    if isinstance(obj, float):
        if obj != obj or obj in (float("inf"), float("-inf")):
            raise ValueError("canonical_json: NaN/Inf yasak")
        if obj == 0.0:
            return 0.0            # -0.0 → 0.0
        return round(obj, 12)
    if isinstance(obj, str):
        return obj
    if isinstance(obj, (list, tuple)):
        return [_canon(x) for x in obj]
    if isinstance(obj, dict):
        return {str(k): _canon(v) for k, v in obj.items()}
    raise TypeError(f"canonical_json: desteklenmeyen tip {type(obj)}")


def decision_hash(payload: dict) -> str:
    """Karar bloğunun kanonik hash'i (zincir girdisi)."""
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()


class DecisionLog:
    """Append-only karar günlüğü — O_APPEND + fsync + zincir hash'i.

    Kayıt biçimi (satır başına bir JSON):
      {"schema_version", "seq", "prev_hash", "payload_hash", "decision",
       "telemetry"}
    `decision` = hash'lenen deterministik blok; `telemetry` = süre,
    duvar saati, host (hash'e GİRMEZ).
    """

    def __init__(self, path: str):
        self.path = os.path.abspath(path)
        os.makedirs(os.path.dirname(self.path) or ".", exist_ok=True)
        self._lock = threading.Lock()
        self._seq, self._prev = self._scan()
        self._fh = open(self.path, "a", encoding="utf-8")

    def _scan(self):
        """Mevcut zinciri tara (kurtarma/idempotency). Bozuksa hata."""
        if not os.path.exists(self.path):
            return 0, "GENESIS"
        seq, prev = 0, "GENESIS"
        with open(self.path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line:
                    continue
                rec = json.loads(line)
                if rec["prev_hash"] != prev or \
                        rec["payload_hash"] != decision_hash(rec["decision"]):
                    raise ValueError(
                        f"ZINCIR BOZUK: seq {rec['seq']} — doğrulayıcıyı "
                        "çalıştırın (verify_chain)")
                seq = rec["seq"]
                prev = rec["payload_hash"]
        return seq, prev

    def append(self, decision: dict, telemetry: dict | None = None) -> dict:
        """Yeni kayıt — atomic satır yazımı + fsync. Dönüş: kayıt özeti."""
        with self._lock:
            self._seq += 1
            ph = decision_hash(decision)
            rec = {
                "schema_version": CANONICAL_SCHEMA_VERSION,
                "seq": self._seq,
                "prev_hash": self._prev,
                "payload_hash": ph,
                "decision": decision,
                "telemetry": telemetry or {},
            }
            line = canonical_json(rec) + "\n"
            self._fh.write(line)
            self._fh.flush()
            os.fsync(self._fh.fileno())
            self._prev = ph
            return {"seq": self._seq, "payload_hash": ph}

    def close(self):
        self._fh.close()

    # ---- okuma tarafı -------------------------------------------------------
    def read_all(self):
        with open(self.path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if line:
                    yield json.loads(line)

    def find_by_cycle_key(self, cycle_key: dict):
        """Aynı cycle_key'li kayıt → idempotent tekrar çağrı desteği."""
        target = canonical_json(cycle_key)
        for rec in self.read_all():
            ck = rec["decision"].get("cycle_key")
            if ck is not None and canonical_json(ck) == target:
                return rec
        return None


def verify_chain(path: str) -> dict:
    """Bağımsız zincir doğrulayıcı — dosyayı salt-okunur tarar.

    Dönüş: {valid, n_records, first_broken_seq, errors}.
    """
    errors = []
    n = 0
    prev = "GENESIS"
    first_broken = None
    if not os.path.exists(path):
        return {"valid": True, "n_records": 0, "first_broken_seq": None,
                "errors": []}
    with open(path, "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            n += 1
            try:
                rec = json.loads(line)
                if rec["prev_hash"] != prev:
                    errors.append(f"seq {rec['seq']}: prev_hash uyusmaz")
                if rec["payload_hash"] != decision_hash(rec["decision"]):
                    errors.append(f"seq {rec['seq']}: payload_hash uyusmaz")
                if errors and first_broken is None:
                    first_broken = rec["seq"]
                prev = rec["payload_hash"]
            except Exception as exc:  # bozuk satır — zincir geçersiz
                errors.append(f"kayit {n}: {exc}")
                if first_broken is None:
                    first_broken = n
    return {"valid": not errors, "n_records": n,
            "first_broken_seq": first_broken, "errors": errors[:20]}
