#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Candidate Episode çıkarımı — Talimat F §2 (count-only, DEV-only).

Ön-kayıt: research_intelligence/episode_rules_preregistration_20261208.md
(R1-R9; sha256'i trial_registry TC012 param_hash bileşenidir).

KAPSAM SINIRI (talimat §2): forward getiri, kâr, PF, isabet oranı ve
performans sıralaması HESAPLANMAZ (tam yasak listesi talimat §2'de;
testler kaynak taramasıyla güvence altına alır). Bu modül fiyat/getiri
sütunlarını OKUMAZ — yalnız karar/bar/deneme/çıkış-ZAMANI sütunları.

Kullanım:
  python3 candidate_episodes_20261208.py \
      --brain-db REPLAY_BRAIN_DB --results-db REPLAY_RESULTS_DB \
      --run-id 1 --out episodes_report.json
"""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from collections import Counter, defaultdict
from datetime import datetime, timezone

BAR_MS = 14_400_000
DAY_MS = 86_400_000
YEAR_MS = int(365.25 * DAY_MS)

# R8 — dondurulmuş kapasite sınıfı (ön-kayıt §6)
CAPACITY_EXACT = ("SAME_SYMBOL_OPEN", "SAME_SYMBOL_FLAT_WAIT")
CAPACITY_PREFIXES = ("pozisyon sınırı", "toplam notional")


def is_capacity_reason(reason):
    """R8: red nedeni kapasite sınıfı mı (ön-kayıt listesi)."""
    if reason is None:
        return False
    if reason in CAPACITY_EXACT:
        return True
    return reason.startswith(CAPACITY_PREFIXES)


def derived_bar(ts_ms):
    """Karar-zamanı → karar barı (live_chain_gap uzlaşısı)."""
    return ((int(ts_ms) // BAR_MS) - 1) * BAR_MS


def bar_close_year(bar_ts):
    """R8-1: episode başlangıç barının KAPANIŞ UTC yılı."""
    return datetime.fromtimestamp((bar_ts + BAR_MS) / 1000.0,
                                  tz=timezone.utc).year


# ---------------------------------------------------------------- yükleme

def load_candidates(conn, run_id):
    """CANDIDATE kayıtları: (symbol, direction, bar_ts, decision_id,
    cycle_id) demetleri, sıralı değil (build sırasında sıralanır).

    Yön sütunu replay_decision_ts'te YOKTUR; birebir giriş denemesi
    tablosundan (replay_entry_attempts.direction) birleşimle alınır —
    aday↔deneme birebirliği self_check ile garanti edilir.
    """
    rows = conn.execute(
        "SELECT d.symbol, a.direction, d.bar_ts, d.decision_id, d.cycle_id"
        " FROM replay_decision_ts AS d"
        " JOIN replay_entry_attempts AS a"
        "   ON a.run_id = d.run_id AND a.decision_id = d.decision_id"
        " WHERE d.run_id = ?", (run_id,)).fetchall()
    out = []
    for symbol, direction, bar_ts, decision_id, cycle_id in rows:
        if bar_ts % BAR_MS != 0:
            raise SystemExit(
                f"KENDİNİ-KONTROL RED: bar hizası bozuk {decision_id} "
                f"bar_ts={bar_ts}")
        out.append((symbol, int(direction), int(bar_ts),
                    decision_id, int(cycle_id)))
    return out


def load_attempts(conn, run_id):
    """decision_id → (result, reject_reason)."""
    out = {}
    for decision_id, result, reject_reason in conn.execute(
            "SELECT decision_id, result, reject_reason"
            " FROM replay_entry_attempts WHERE run_id = ?", (run_id,)):
        out[decision_id] = (result, reject_reason)
    return out


def load_trade_exits(conn, run_id):
    """FILLED decision_id → exit_bar_ts (sansürlü → None).

    Sansürlü işlemin (OPEN_AT_END) veri kodlaması: exit_bar_ts grid
    sonuna TARANMIŞ dolar ve net muhasebe alanları NULL'dır. R6 kuralı
    'OPEN_AT_END → bölme yok' olduğundan exit_reason ile sansürlülük
    tespit edilir (2026-12-08 düzeltmesi; ön-kayıt §4 metniyle
    uyumlu, TC012A kaydına bakınız).
    """
    out = {}
    for decision_id, exit_bar_ts, exit_reason in conn.execute(
            "SELECT decision_id, exit_bar_ts, exit_reason"
            " FROM replay_trades WHERE run_id = ?", (run_id,)):
        if exit_reason == "OPEN_AT_END" or exit_bar_ts is None:
            out[decision_id] = None
        else:
            out[decision_id] = int(exit_bar_ts)
    return out


def load_brain_records(conn):
    """prediction_records taraması (akış).

    Döndürür:
      eval_bars   : symbol → değerlendirilmiş bar kümesi (CANDIDATE+REJECTED)
      cand_dir_at : (symbol, bar) → CANDIDATE yönü
      cand_bar_of : (cycle_id, symbol) → türetilmiş CANDIDATE barı
      rej_counts  : REJECTED neden öneki → kayıt sayısı (çoklu neden sayılır)
      rej_empty   : boş rejection_reasons listesi taşıyan REJECTED sayısı
    """
    eval_bars = defaultdict(set)
    cand_dir_at = {}
    cand_bar_of = {}
    rej_counts = Counter()
    rej_empty = 0
    n_rejected = 0
    for symbol, direction, decision, ts, cycle_id, rj in conn.execute(
            "SELECT symbol, direction, decision, ts, cycle_id, record_json"
            " FROM prediction_records"):
        bar = derived_bar(ts)
        eval_bars[symbol].add(bar)
        if decision == "CANDIDATE":
            cand_dir_at[(symbol, bar)] = int(direction)
            cand_bar_of[(int(cycle_id), symbol)] = bar
        else:
            n_rejected += 1
            reasons = json.loads(rj).get("rejection_reasons") or []
            if not reasons:
                rej_empty += 1
                continue
            for reason in reasons:
                rej_counts[reason.split(":")[0].strip()] += 1
    return (dict(eval_bars), cand_dir_at, cand_bar_of, rej_counts,
            rej_empty, n_rejected)


# ------------------------------------------------------------ episode çekirdeği

def build_runs(cands):
    """R1-R3: sembol içi maksimal aynı-yön ardışık-bar aday dizileri.

    cands: (bar_ts, direction, decision_id) listesi (sıralı girmeli).
    """
    runs = []
    cur = []
    prev_bar = None
    prev_dir = None
    for bar, direction, decision_id in cands:
        if cur and bar - prev_bar == BAR_MS and direction == prev_dir:
            cur.append((bar, direction, decision_id))
        else:
            if cur:
                runs.append(cur)
            cur = [(bar, direction, decision_id)]
        prev_bar = bar
        prev_dir = direction
    if cur:
        runs.append(cur)
    return runs


def split_run_by_exits(run, boundaries):
    """R6: dolgu çıkış barlarında run'ı segmentlere böler.

    Kurallar (ön-kayıt §4): b_x barındaki aday ESKİ segmente ait;
    b_x'ten SONRAKİ ilk aday yeni segment. b_x'te aday yoksa da bölme
    bir sonraki adaydan ÖNCE yapılır. Run sonrası sınır → bölme yok.
    """
    segments = []
    cur = []
    i = 0
    for bar, _direction, _decision_id in run:
        while i < len(boundaries) and boundaries[i] < bar:
            segments.append(cur)
            cur = []
            i += 1
        cur.append((bar, _direction, _decision_id))
        while i < len(boundaries) and boundaries[i] == bar:
            segments.append(cur)
            cur = []
            i += 1
    if cur:
        segments.append(cur)
    return [s for s in segments if s]


def close_reason(symbol, direction, last_bar, grid_end_bar,
                 eval_bars, cand_dir_at):
    """R4-R5: son segmentin kapanış nedeni (ilk eşleşen)."""
    if last_bar == grid_end_bar:
        return "GRID_END"
    nxt = last_bar + BAR_MS
    nxt_dir = cand_dir_at.get((symbol, nxt))
    if nxt_dir is not None:
        if nxt_dir == direction:
            # maksimallik kendi-kendini garanti eder; buraya ulaşmak
            # veri tutarsızlığıdır → fail-closed
            raise SystemExit(
                f"KENDİNİ-KONTROL RED: {symbol} {direction} için "
                f"{nxt} barında aynı-yön aday run dışında kaldı")
        return "DIRECTION_CHANGE"
    if nxt in eval_bars.get(symbol, ()):
        return "GATE_CLOSE"
    return "ABSENT"


def capacity_class(reason):
    """Kapasite red nedenini sınıf etiketine indirger (sayım için)."""
    if reason is None:
        return "unknown"
    if reason in CAPACITY_EXACT:
        return reason
    for prefix in CAPACITY_PREFIXES:
        if reason.startswith(prefix):
            return prefix + "*"
    return "other"


def episode_fill_status(segment, attempts, exits):
    """R8: FILLED / FILLED_CENSORED / CAPACITY_BLOCKED / OTHER_BLOCKED."""
    filled = [did for _bar, _dir, did in segment
              if attempts[did][0] == "FILLED"]
    if filled:
        if any(exits.get(did) is None for did in filled):
            return "FILLED_CENSORED"
        return "FILLED"
    rejected = [attempts[did][1] for _bar, _dir, did in segment
                if attempts[did][0] == "REJECTED"]
    if rejected and all(is_capacity_reason(r) for r in rejected):
        return "CAPACITY_BLOCKED"
    return "OTHER_BLOCKED"


def build_episodes(cands, attempts, exits, grid_end_bar,
                   eval_bars, cand_dir_at):
    """R1-R8 tam uygulama. Episode kayıtları (sözlük) listesi döndürür."""
    by_symbol = defaultdict(list)
    for symbol, direction, bar_ts, decision_id, _cycle_id in cands:
        by_symbol[symbol].append((bar_ts, direction, decision_id))
    episodes = []
    for symbol in sorted(by_symbol):
        ordered = sorted(by_symbol[symbol])
        for run in build_runs(ordered):
            boundaries = sorted(
                exits[did] for _b, _d, did in run
                if attempts[did][0] == "FILLED" and exits.get(did) is not None)
            segments = split_run_by_exits(run, boundaries)
            for idx, segment in enumerate(segments):
                is_last = idx == len(segments) - 1
                if is_last:
                    reason = close_reason(
                        symbol, run[0][1], segment[-1][0], grid_end_bar,
                        eval_bars, cand_dir_at)
                else:
                    reason = "EXIT_SPLIT"
                cap_rejects = [attempts[did][1]
                               for _bar, _dir, did in segment
                               if attempts[did][0] == "REJECTED"
                               and is_capacity_reason(attempts[did][1])]
                episodes.append({
                    "symbol": symbol,
                    "direction": run[0][1],
                    "start_bar": segment[0][0],
                    "end_bar": segment[-1][0],
                    "n_candidates": len(segment),
                    "close_reason": reason,
                    "fill_status": episode_fill_status(segment, attempts,
                                                       exits),
                    "n_capacity_rejects": len(cap_rejects),
                })
    return episodes


# ---------------------------------------------------------------- özetleme

def _describe_counts(values):
    """Sayı dağılımı özeti (ortalama DEĞİL — count-only istatistikler)."""
    if not values:
        return {"n": 0}
    ordered = sorted(values)
    n = len(ordered)
    return {
        "n": n,
        "min": ordered[0],
        "median": ordered[n // 2] if n % 2 else (ordered[n // 2 - 1]
                                                 + ordered[n // 2]) / 2,
        "max": ordered[-1],
    }


def summarize(episodes, attempts, rej_counts, rej_empty, n_rejected,
              n_candidates, first_bar, grid_end_bar):
    """Ön-kayıt §8 izinli çıktıları (fazlası ÜRETİLMEZ)."""
    n_episodes = len(episodes)
    per_year = Counter(bar_close_year(e["start_bar"]) for e in episodes)
    by_direction = Counter("LONG" if e["direction"] > 0 else "SHORT"
                           for e in episodes)
    by_close = Counter(e["close_reason"] for e in episodes)
    by_status = Counter(e["fill_status"] for e in episodes)
    length_hist = Counter(e["n_candidates"] for e in episodes)
    cross = Counter((e["fill_status"], e["close_reason"]) for e in episodes)
    per_symbol = Counter(e["symbol"] for e in episodes)
    any_capacity = sum(
        1 for e in episodes if e["fill_status"] == "CAPACITY_BLOCKED")
    any_cap_reject = sum(1 for e in episodes if e["n_capacity_rejects"] > 0)
    attempt_reject_class = Counter(
        capacity_class(reason)
        for result, reason in attempts.values()
        if result == "REJECTED")

    span_years = (grid_end_bar + BAR_MS - first_bar) / YEAR_MS
    return {
        "meta": {
            "rule_source": ("research_intelligence/"
                            "episode_rules_preregistration_20261208.md"),
            "count_only": True,
            "scope": "DEV (TC006 run_id; holdout mühürlü)",
            "first_decision_bar": first_bar,
            "last_decision_bar": grid_end_bar,
            "span_years": round(span_years, 6),
        },
        "totals": {
            "n_candidates": n_candidates,
            "n_episodes": n_episodes,
            "n_repeat_candidates": n_candidates - n_episodes,
            "episodes_per_year": (round(n_episodes / span_years, 6)
                                  if span_years > 0 else None),
        },
        "episodes_per_calendar_year": dict(sorted(per_year.items())),
        "episodes_by_direction": dict(by_direction),
        "episodes_by_close_reason": dict(by_close),
        "episodes_by_fill_status": dict(by_status),
        "fill_status_x_close_reason": {
            f"{status}|{reason}": count
            for (status, reason), count in sorted(cross.items())},
        "episode_length_histogram_bars": dict(sorted(length_hist.items())),
        "episode_length_stats": _describe_counts(
            [e["n_candidates"] for e in episodes]),
        "symbol_group": {
            "n_symbols_with_episodes": len(per_symbol),
            "episodes_per_symbol": _describe_counts(list(per_symbol.values())),
        },
        "capacity": {
            "episodes_capacity_blocked": any_capacity,
            "episodes_with_any_capacity_reject": any_cap_reject,
            "attempt_rejects_by_class": dict(sorted(
                attempt_reject_class.items())),
            "note": ("kapasite redleri episode üretimini etkilemez; "
                     "silinmez, ayrı durum (R8)"),
        },
        "gate_eliminated_candidates": {
            "n_rejected_records": n_rejected,
            "by_reason_prefix": dict(sorted(rej_counts.items())),
            "records_with_empty_reasons": rej_empty,
            "note": ("aday-üretim aşaması (beyin kapıları); bir kayıt "
                     "birden fazla neden taşıyabilir"),
        },
    }


def self_check(cands, cand_bar_of, attempts):
    """Fail-closed kendi-kendini kontrol (ön-kayıt §10)."""
    problems = []
    by_cycle_symbol = {(cycle_id, symbol): bar
                       for symbol, _d, bar, _did, cycle_id in cands}
    if len(by_cycle_symbol) != len(cands):
        problems.append("aday (cycle,symbol) anahtarı tekil değil")
    for key, cand_bar in by_cycle_symbol.items():
        derived = cand_bar_of.get(key)
        if derived is None:
            problems.append(f"prediction_records'te CANDIDATE yok: {key}")
            break
        if derived != cand_bar:
            problems.append(
                f"bar uzlaşısı bozuk {key}: {derived} != {cand_bar}")
            break
    if len(attempts) != len(cands):
        problems.append(
            f"aday↔deneme birebir değil: {len(cands)} vs {len(attempts)}")
    missing = [did for _s, _d, _b, did, _c in cands if did not in attempts]
    if missing:
        problems.append(f"denemesiz aday var: {missing[:3]}")
    if problems:
        raise SystemExit("KENDİNİ-KONTROL RED: " + "; ".join(problems))
    return True


# ---------------------------------------------------------------- CLI

def main(argv=None):
    parser = argparse.ArgumentParser(
        description="Candidate Episode count-only çıkarımı (Talimat F §2)")
    parser.add_argument("--brain-db", required=True)
    parser.add_argument("--results-db", required=True)
    parser.add_argument("--run-id", type=int, default=1)
    parser.add_argument("--out", required=True)
    args = parser.parse_args(argv)

    conn_res = sqlite3.connect(f"file:{args.results_db}?mode=ro", uri=True)
    conn_brain = sqlite3.connect(f"file:{args.brain_db}?mode=ro", uri=True)

    cands = load_candidates(conn_res, args.run_id)
    attempts = load_attempts(conn_res, args.run_id)
    exits = load_trade_exits(conn_res, args.run_id)
    (eval_bars, cand_dir_at, cand_bar_of, rej_counts, rej_empty,
     n_rejected) = load_brain_records(conn_brain)

    self_check(cands, cand_bar_of, attempts)

    grid_end_bar = max(c[2] for c in cands)
    first_bar = min(c[2] for c in cands)
    episodes = build_episodes(cands, attempts, exits, grid_end_bar,
                              eval_bars, cand_dir_at)
    report = summarize(episodes, attempts, rej_counts, rej_empty,
                       n_rejected, len(cands), first_bar, grid_end_bar)
    report["meta"]["run_id"] = args.run_id
    report["meta"]["n_brain_records_scanned"] = (
        n_rejected + len(cand_bar_of))

    with open(args.out, "w", encoding="utf-8") as fh:
        json.dump(report, fh, sort_keys=True, indent=2, ensure_ascii=False)
    conn_res.close()
    conn_brain.close()

    print(f"OK episodes={len(episodes)} out={args.out}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
