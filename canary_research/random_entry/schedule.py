"""schedule.py — eşleştirilmiş rastgele aday üretimi + karar kaynağı.

Talimat 2026-12-06 §6 koşulları:
  - ZAMAN KÜMELENMESİ: rastgele giriş ZAMANLARI bağımsız seçilMEZ —
    sinyal kolunun MEVCUT artefaktındaki (Görev C replay_entry_attempts)
    girişim zamanlarına/yoğunluğuna birebir eşlenir (aynı bar, aynı
    girişim sayısı). Performans koşusu DEĞİL — yalnız yapısal sayılar
    (bar_ts, sıra, notional) okunur.
  - LİKİDİTE REJİMİ: sembol yalnız o karar anının dondurulmuş likidite
    kuralını geçen havuzdan çekilir (matched_pool).
  - VOLATİLİTE REJİMİ: sembol, sinyal girişiminin sigma çeyreğiyle AYNI
    çeyrekten çekilir.
  - POZİSYON BÜYÜKLÜĞÜ: girişimin notional'ı birebir taşınır (None →
    üretim kanonik 99 USDT yolu).
  - YÖN: simetrik ±1 (tohumlu RNG) — null hipotez yön bilgisi TAŞIMAZ.
  - STOP: çekilen sembolün KENDİ sigma_bar'ından üretim formülüyle
    (STOP_SIGMA_MULT × sigma_bar%) — canary_brain_sizing ile aynı kural.
  - Kapılar/çıkışlar/maliyetler: SimulationExecution ÜRETİM yolu
    (değişmez) — bu modül yalnız ADAY KAYNAĞINI değiştirir.

ÜRETİM dosyaları (brain_replay.py / canary_brain.py / canary_live.py)
bu modül tarafından DEĞİŞTİRİLMEZ.
"""

import json
import os
import sqlite3

from canary_brain_adapter import BrainDecision, decision_id_for
from canary_brain_sizing import DEFAULT_STOP_SIGMA_MULT
from brain_replay import decision_now_ms

RANDOM_MODEL_VERSION = "CANARY_RANDOM_ENTRY_MATCHED_v1.0"


def load_signal_attempts(results_db_path, run_id):
    """Sinyal kolu girişimleri — YAPISAL alanlar yalnız.

    Dönüş: [{"bar_ts", "rank", "notional", "symbol"}] (zaman/sıra/boyut/
    rejim-eşleştirme girdisi; getiri/PnL alanları OKUNMAZ — performans
    koşusu değil).
    """
    db = sqlite3.connect(f"file:{results_db_path}?mode=ro", uri=True)
    try:
        rows = db.execute(
            "SELECT bar_ts, rank, notional, symbol FROM"
            " replay_entry_attempts WHERE run_id=? ORDER BY bar_ts, rank",
            (run_id,)).fetchall()
    finally:
        db.close()
    return [{"bar_ts": int(r[0]), "rank": int(r[1]),
             "notional": (float(r[2]) if r[2] is not None else None),
             "symbol": str(r[3])}
            for r in rows]


def sigma_quartile(pool_bar, symbol):
    """Havuz içindeki sembolün sigma çeyreği (1-4; sembol havuzda değilse
    None). RANK tabanlıdır ve MatchedPoolBuilder.bucket atamasıyla AYNI
    formülü kullanır (değer-karşılaştırma YOK — kenardaki/bağlı sembollerde
    bucket ile çelişirdi): sigma'ya göre kararlı sıralamada j. sıradaki
    sembol → min(4, 1 + int(4*j/n))."""
    sig = pool_bar["sigma"].get(symbol)
    if sig is None:
        return None
    syms = sorted(pool_bar["sigma"], key=pool_bar["sigma"].get)
    n = len(syms)
    if n < 2:
        return 2
    return min(4, 1 + int(4 * syms.index(symbol) / n))


class RandomScheduleBuilder:
    """Havuz + sinyal girişimleri + tohum → {now_ms: [BrainDecision]}."""

    def __init__(self, pools, attempts, *, seed,
                 stop_sigma_mult=DEFAULT_STOP_SIGMA_MULT):
        import random
        self.pools = pools
        self.attempts = attempts
        self.seed = int(seed)
        self.rng = random.Random(self.seed)
        self.stop_sigma_mult = float(stop_sigma_mult)

    def build(self):
        schedule = {}
        stats = {"attempts": 0, "no_pool": 0, "bucket_empty_fallback": 0,
                 "capped_by_pool_size": 0, "scheduled": 0}
        by_bar = {}
        for a in self.attempts:
            by_bar.setdefault(a["bar_ts"], []).append(a)
        cycle_id = 0
        for bar_ts in sorted(by_bar):
            pool_bar = self.pools.get(bar_ts)
            now = decision_now_ms(bar_ts)
            if pool_bar is None or pool_bar["n_pool"] == 0:
                stats["no_pool"] += len(by_bar[bar_ts])
                continue          # havuz yok → o barda girişim yok (uydurma yok)
            cycle_id += 1
            # çeyrek bazlı adet planı: her girişim kendi çeyreğinden bir
            # sembol çeker; bar içi TEKRARSIZ çekiliş (üretim kimliği
            # bar:sembol:yön tekil olduğundan mükerrer kimlik oluşmaz)
            draws = []
            used = set()
            pool_all = sorted(pool_bar["sigma"])
            for a in sorted(by_bar[bar_ts], key=lambda x: x["rank"]):
                stats["attempts"] += 1
                # volatilite rejimi: sinyal girişiminin sembolünün sigma
                # çeyreği (havuzdakilerle aynı ölçüm)
                q = sigma_quartile(pool_bar, a["symbol"]) or 2
                bucket = [s for s in pool_bar["buckets"].get(q, [])
                          if s not in used]
                if not bucket:
                    stats["bucket_empty_fallback"] += 1
                    bucket = [s for s in pool_all if s not in used]
                if not bucket:
                    stats["capped_by_pool_size"] += 1
                    continue
                sym = self.rng.choice(bucket)
                used.add(sym)
                direction = self.rng.choice((1, -1))
                draws.append((sym, direction, a))
            decs = []
            for sym, direction, a in draws:
                sigma = pool_bar["sigma"][sym]
                price = pool_bar["close"][sym]
                notional = a["notional"]
                stop_pct = self.stop_sigma_mult * sigma * 100.0
                sizing = {"notional": notional, "qty":
                          (notional / price if notional else None),
                          "stop_distance_pct": stop_pct,
                          "source": "random_entry_matched"}
                decs.append(BrainDecision(
                    decision_id=decision_id_for(bar_ts, sym, direction),
                    symbol=sym, direction=direction, ts=now,
                    cycle_id=cycle_id, decision_bar_open_ts=bar_ts,
                    model_version=RANDOM_MODEL_VERSION,
                    expected_net_return_pct=None,
                    expected_transaction_costs_pct=None,
                    calibrated_probability=None,
                    probability_is_calibrated=False,
                    prediction_uncertainty_pct=None,
                    stop_distance_pct=stop_pct,
                    suggested_notional=notional,
                    suggested_quantity=(notional / price
                                        if notional else None),
                    rejection_reasons=(), calibration_domain=None,
                    price=price, sizing=sizing,
                    record={"price": price, "sigma_bar": sigma,
                            "source": "random_entry_matched",
                            "signal_seed": self.seed}))
                stats["scheduled"] += 1
            if decs:
                schedule[now] = decs
        stats["n_bars_with_entries"] = len(schedule)
        return schedule, stats


class RandomCandidateSource:
    """BrainDecisionSource arayüzü (fresh_candidates) — rastgele plan.

    SimulationExecution._entries bu kaynağı ÜRETİM BrainDecisionSource
    gibi tüketir; motorun davranışı DEĞİŞMEZ (yalnız aday kaynağı başka).
    """

    def __init__(self, schedule):
        self.schedule = schedule

    def fresh_candidates(self, now_ms=None):
        decs = self.schedule.get(now_ms) if now_ms is not None else None
        if not decs:
            return {"ok": False, "reasons": ["NO_SCHEDULED_ENTRIES"],
                    "cycle_id": None, "cycle_ts": None, "age_ms": None,
                    "candidates": []}
        return {"ok": True, "reasons": [],
                "cycle_id": decs[0].cycle_id, "cycle_ts": now_ms,
                "age_ms": 0, "candidates": list(decs)}


def save_schedule_meta(path, *, seed, stats, pools_meta):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w") as f:
        json.dump({"seed": seed, "stats": stats, "pools": pools_meta},
                  f, indent=1, sort_keys=True)
