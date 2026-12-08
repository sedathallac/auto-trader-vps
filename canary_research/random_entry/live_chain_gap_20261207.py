#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""live_chain_gap_20261207.py — TALİMAT E §2.1 Aşama B: H1 sinyali ile
TAM canlı aday zinciri ARASINDAKİ FARKIN ölçümü.

AMAÇ (talimat §2.1): "H1 sinyal katmanı ile tam canlı aday üretim
zinciri arasındaki fark... Canlı aday üretim zincirini üretim dosyasına
BAĞLAMADAN, araştırma için bağımsız bir adapter/replay hazırlayarak
doğrula... H1 ham sinyali ile bütün kapılardan geçen nihai aday
sayısını AYRI raporla."

YÖNTEM — üretim zincirine DOKUNMADAN replay (Görev 11 brain_replay.py,
1217 satır, 20/20 test): ReplayEngine gerçek BrainRunner.run_cycle →
gate_market_data → H1SignalEngine → QualityModel → SizingBrain →
BrainScanner.evaluate → cycle_decision zincirini DEĞİŞTİRMEDEN çalıştırır;
SimulationExecution üretim aday sıralama anahtarı + GERÇEK RiskManager
ile yürütme simülasyonu yapar. Bu sürücü yalnızca:

  1. FastHistoricalMarketData — brain_replay.HistoricalMarketData'in
     SEMANTİK-ÖZDEŞ hızlandırılmış alt sınıfı (aşağıda ayrıntı);
  2. dev_core verisinin yüklenip DEV_END sonrası barlarla KESİLMESİ
     (holdout MÜHÜRLÜ — talimat §0.12);
  3. parçalı (chunked) koşum + ilerleme günlüğü;
  4. huni/aday/giriş/işlem agregasyonu + donmuş 31.857 flip ile
     çapraz-tablo (Aşama A çıktısı).

FastHistoricalMarketData — NEDEN ve NEDEN GÜVENİLİR:
  brain_replay.HistoricalMarketData.bars_closed ve
  liquidity_point_in_time çağrı başına sembolün TÜM barlarını sıralı
  tarar (274 sembol × 11.648 bar × ~4.400 çevrim ≈ 14 milyar iterasyon
  — uygulanamaz). Bu alt sınıf YALNIZCA bu iki metodu bisect-tabanlı
  önceden hesaplanmış dizilerle override eder; üretim/replay KARAR
  ZİNCİRİ (brain_replay, canary_*) SATIR SATIR AYNI kalır. Semantik
  eşdeğerlik KANITI: tests/test_live_chain_gap_20261207.py — aynı
  sentetik veri üzerinde temel sınıf ve hızlı sınıf her now değeri
  için (bar kapanışları, gün sınırları, eksik/kısmi günler, <7 gözlem)
  BİREBİR aynı çıktıyı üretir.

  Eşdeğerlik kuralları (temel sınıf kodundan türetilmiş):
    bars_closed: bar dahil ⇔ ts + BAR_MS − 1 ≤ now ⇔ ts ≤ now − BAR_MS + 1
      → bisect_right(ts_arr, now − BAR_MS + 1); son `limit` girdi.
    liquidity gün d DİKKATE girer ⇔ günün İLK barı kapanmış
      (min_ts_d + BAR_MS − 1 ≤ now; kapalı barlar gün sırasına göre
      önek oluşturur → bisect_right(day_min_close, now)).
    gün TAM ⇔ 6 bar mevcut VE hepsi kapanmış (max_ts_d + BAR_MS − 1 ≤
      now) — kısmi kapalı gün len<6 olduğundan zaten sayılmaz, veri
      eksik gün (n<6) hiçbir zaman sayılmaz.
    pencere = days sözlüğündeki SON 30 gün-anahtarı (kapalı barı
      OLMAYAN gün sözlükte yoktur — önek özelliği sayesinde
      day_list[lo:hi] ile aynı).

KAPSAM KISITLARI (bağlayıcı):
  - YALNIZCA dev_core (274 sembol, ≤ 2024-12-31); holdout hücreleri
    MÜHÜRLÜ — veri yükleme katmanında kesilir, hiçbir holdout barı
    belleğe GİRMEZ.
  - Emir YOK; canlı DB YOK; ağ YOK (HistoricalSession). Bu bir
    araştırma replay'idir — gerçek para/canlı sistem yetkisi İÇERMEZ.
  - K3 mark verisi YOK → SL tetikleyicisi close vekili (k3_partial=1,
    brain_replay'in dürüst etiketi).

Koşum:
  pilot:  python3 canary_research/random_entry/live_chain_gap_20261207.py \
            pilot  --work-dir DIR
  run:    python3 canary_research/random_entry/live_chain_gap_20261207.py \
            run   --work-dir DIR [--start-bar N] [--end-bar N] \
                  [--chunk-size 500]
  aggregate: python3 ... aggregate --work-dir DIR --flips FLIPS.json \
                  --out REPORT.json
"""
import argparse
import bisect
import datetime
import json
import os
import sqlite3
import sys
import time

REPO = os.path.dirname(os.path.dirname(os.path.dirname(
    os.path.abspath(__file__))))
sys.path.insert(0, REPO)

from brain_replay import (BAR_MS, BARS_PER_DAY, DAY_MS,  # noqa: E402
                          HistoricalMarketData, LIQ_WINDOW_DAYS,
                          ReplayEngine, strategy_code_hash,
                          trade_accounting)

DATA_V2 = os.path.expanduser(
    "~/canary-realdata-20261205/data/klines_4h_ohlc_v2")
DATA_DELIST = os.path.expanduser(
    "~/canary-realdata-20261205/data/delist_archive_v1/ohlc_4h")
MANIFEST = os.path.expanduser(
    "~/canary-realdata-20261205/pipeline_full/"
    "dev_holdout_split_manifest_v2_20261207.json")
# dev_core hücre dönemi sonu (donmuş motor DEV_END_MS ile aynı)
DEV_END_MS = int(datetime.datetime(
    2024, 12, 31, 23, 59, 59, 999000,
    tzinfo=datetime.timezone.utc).timestamp() * 1000)


# ---------------------------------------------------------------------------
# FastHistoricalMarketData — semantik-özdeş hızlandırıcı (bkz. modül docstring)
# ---------------------------------------------------------------------------
class FastHistoricalMarketData(HistoricalMarketData):
    """HistoricalMarketData + bisect memoizasyonu.

    brain_replay.py DEĞİŞTİRİLMEZ; yalnızca iki okuma metodu override
    edilir. Eşdeğerlik kanıtı: tests/test_live_chain_gap_20261207.py
    (temel sınıf ile birebir çıktı karşılaştırması — kısmi gün, eksik
    gün, geç listeleme, <7 gözlem, gün sınırı now değerleri dahil).
    """

    def __init__(self, data, **kw):
        super().__init__(data, **kw)
        self._fast = {}
        for sym, m in self._data.items():
            rows = [(ts, v[0], v[1]) for ts, v in sorted(m.items())]
            ts_arr = [r[0] for r in rows]
            day_list, day_min_close, day_max_close = [], [], []
            day_qv, day_full = [], []
            i, n = 0, len(rows)
            while i < n:                     # ardışık gün grupları (ts sırası)
                d = ts_arr[i] // DAY_MS
                j = i
                while j < n and ts_arr[j] // DAY_MS == d:
                    j += 1
                # temel sınıf sum() yerleşiğiyle aynı toplam — Python 3.12+
                # sum() floatlarda Neumaier telafisi kullanır; naif += ULB
                # farkı üretir (gerçek-veri spot-check testi yakaladı)
                qv_sum = sum(rows[k][2] for k in range(i, j))
                day_list.append(d)
                day_min_close.append(ts_arr[i] + BAR_MS - 1)
                day_max_close.append(ts_arr[j - 1] + BAR_MS - 1)
                day_qv.append(qv_sum)
                day_full.append((j - i) == BARS_PER_DAY)
                i = j
            self._fast[sym] = (ts_arr, rows, day_list, day_min_close,
                               day_max_close, day_qv, day_full)

    def bars_closed(self, symbol, now_ms, limit):
        f = self._fast.get(symbol)
        if not f:
            return []
        ts_arr, rows = f[0], f[1]
        hi = bisect.bisect_right(ts_arr, now_ms - BAR_MS + 1)
        lo = hi - limit if hi > limit else 0
        return rows[lo:hi]

    def liquidity_point_in_time(self, symbol, now_ms):
        f = self._fast.get(symbol)
        if not f:
            return None
        (_ts_arr, _rows, day_list, day_min_close, day_max_close,
         day_qv, day_full) = f
        # kapalı barı olan günler = day_list öneki (ilk barı kapanmış günler)
        hi = bisect.bisect_right(day_min_close, now_ms)
        lo = hi - LIQ_WINDOW_DAYS if hi > LIQ_WINDOW_DAYS else 0
        daily = []
        last_full_day = None
        # ARTAN gün sırası — temel sınıfla birebir (last_full_day penceredeki
        # EN SON tam gündür; ters döngüde üzerine yazım hatası testte yakalandı)
        for i in range(lo, hi):
            if day_full[i] and day_max_close[i] <= now_ms:
                daily.append(day_qv[i])
                last_full_day = day_list[i]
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


# ---------------------------------------------------------------------------
# Veri yükleme (dev_core; holdout barları yükleme katmanında kesilir)
# ---------------------------------------------------------------------------
def load_dev_core(dev_end_ms=DEV_END_MS):
    """{symbol: {open_ts: (close, base_vol, qv, high, low, open)}} —
    v2 6'lı biçim. DEV_END sonrası KAPANAN barlar (holdout) YÜKLENMEZ."""
    with open(MANIFEST) as f:
        syms = sorted(json.load(f)["cells"]["dev_core"]["symbols"])
    data, missing = {}, []
    for s in syms:
        raw = None
        for d in (DATA_V2, DATA_DELIST):
            p = os.path.join(d, s + ".json")
            if os.path.exists(p):
                with open(p) as f:
                    raw = json.load(f)
                break
        if raw is None:
            missing.append(s)
            continue
        bars = {}
        for k, v in raw.items():
            ts = int(k)
            if ts + BAR_MS - 1 > dev_end_ms:
                continue      # holdout MÜHÜRLÜ — bar belleğe girmez
            bars[ts] = (float(v[0]), float(v[1]), float(v[2]),
                        float(v[3]), float(v[4]), float(v[5]))
        if bars:
            data[s] = bars
        del raw
    return data, missing, syms


def make_engine(work_dir):
    data, missing, syms = load_dev_core()
    t0 = time.time()
    fast = FastHistoricalMarketData(data)
    load_s = round(time.time() - t0, 1)
    meta = {
        "n_symbols_loaded": len(data),
        "n_symbols_missing": len(missing),
        "missing": missing,
        "grid_bars": len(fast.grid),
        "grid_first_ts": fast.grid[0],
        "grid_last_ts": fast.grid[-1],
        "symbol_bars_total": sum(len(m) for m in fast._data.values()),
        "load_seconds": load_s,
        "limitations": fast.limitations,
    }
    eng = ReplayEngine(fast, work_dir=work_dir)
    return eng, meta


# ---------------------------------------------------------------------------
# Koşum (chunked; ilerleme stdout'a — log dosyasına yakalanır)
# ---------------------------------------------------------------------------
def cmd_run(args, start_bar=None, end_bar=None):
    eng, meta = make_engine(args.work_dir)
    n_grid = len(eng.data.grid)
    start = start_bar if start_bar is not None else args.start_bar
    end = end_bar if end_bar is not None else args.end_bar
    if end is None or end > n_grid:
        end = n_grid
    print(f"[run] grid={n_grid} bars, start={start}, end={end}, "
          f"chunk={args.chunk_size}, symbols={meta['n_symbols_loaded']}, "
          f"load={meta['load_seconds']}s, "
          f"code_hash={strategy_code_hash()[:16]}...", flush=True)
    t0 = time.time()
    done = 0
    a = start
    while a < end:
        b = min(a + args.chunk_size, end)
        eng.run(a, b)
        done = b - start
        el = time.time() - t0
        rate = done / el if el > 0 else 0.0
        eta = (end - b) / rate if rate > 0 else float("inf")
        print(f"[run] bars {a}-{b} / {end} | {done}/{end - start} "
              f"({100.0 * done / (end - start):.1f}%) | {el:.0f}s geçti | "
              f"{rate:.2f} bar/s | ETA {eta / 60:.1f} dk", flush=True)
        a = b
    eng.finish(end)
    print(f"[run] TAMAM: {end - start} karar barı, "
          f"{time.time() - t0:.0f}s, run_id={eng.run_id}", flush=True)
    with open(os.path.join(args.work_dir, "run_meta.json"), "w") as f:
        json.dump({"meta": meta, "start_bar": start, "end_bar": end,
                   "run_id": eng.run_id,
                   "elapsed_s": round(time.time() - t0, 1),
                   "code_hash": strategy_code_hash()}, f, indent=1,
                  sort_keys=True)
    return eng.run_id


# ---------------------------------------------------------------------------
# Agregasyon + flip çapraz-tablosu
# ---------------------------------------------------------------------------
def _year_of_ms(ms):
    return datetime.datetime.fromtimestamp(
        ms / 1000.0, tz=datetime.timezone.utc).year


def cmd_aggregate(args):
    work_dir = args.work_dir
    store_db = os.path.join(work_dir, "replay_results.db")
    brain_db = os.path.join(work_dir, "replay_brain.db")
    db = sqlite3.connect(store_db)
    run_id = db.execute(
        "SELECT MAX(run_id) FROM replay_runs").fetchone()[0]

    # ---- 1) çevrim hunisi (replay_cycle_events) ---------------------------
    funnel_sums = {}
    n_cycles = 0
    decision_counts = {}
    eliminated = {}          # bar_ts → {symbol: reason-prefix}
    for bar_ts, decision, fj in db.execute(
            "SELECT bar_ts, decision, funnel_json FROM replay_cycle_events"
            " WHERE run_id=?", (run_id,)):
        n_cycles += 1
        decision_counts[decision] = decision_counts.get(decision, 0) + 1
        f = json.loads(fj)
        for k, v in f.items():
            if isinstance(v, (int, float)) and not isinstance(v, bool):
                funnel_sums[k] = funnel_sums.get(k, 0) + v
        el = f.get("eliminated_by_reason") or {}
        m = {}
        for reason, syms in el.items():
            for s in syms:
                m[s] = reason
        eliminated[bar_ts] = m

    # ---- 2) beyin kayıtları + flip eşleşmesi (prediction_records) ---------
    with open(args.flips) as f:
        flip_doc = json.load(f)
    flips = [(s, int(t), int(d)) for s, t, d in flip_doc["flips"]]
    flip_keys = {(s, t, d): i for i, (s, t, d) in enumerate(flips)}

    rec_totals = {}                       # decision → sayı
    cand_by_year = {}
    matched = {}                          # flip_idx → (decision, reason)
    cand_bars = {}                        # (sym, dir) → sorted aday barları
    db2 = sqlite3.connect(brain_db)
    c = db2.execute(
        "SELECT symbol, direction, ts, decision, record_json FROM"
        " prediction_records")
    while True:
        batch = c.fetchmany(50000)
        if not batch:
            break
        for sym, direction, ts, decision, rj in batch:
            rec_totals[decision] = rec_totals.get(decision, 0) + 1
            bar = ((int(ts) // BAR_MS) - 1) * BAR_MS
            k = (sym, bar, int(direction))
            if k in flip_keys:
                reason = None
                if decision != "CANDIDATE":
                    try:
                        reasons = (json.loads(rj)
                                   .get("rejection_reasons") or [])
                        reason = (reasons[0].split(":")[0]
                                  if reasons else "NO_REASON")
                    except (TypeError, ValueError):
                        reason = "RECORD_UNPARSEABLE"
                matched[flip_keys[k]] = (decision, reason)
            if decision == "CANDIDATE":
                cand_by_year[_year_of_ms(int(ts))] = \
                    cand_by_year.get(_year_of_ms(int(ts)), 0) + 1
                cand_bars.setdefault((sym, int(direction)), []).append(bar)
    for v in cand_bars.values():
        v.sort()
    c.close()

    # ---- 3) flip çapraz-tablosu -------------------------------------------
    flip_cat = {}
    flip_reject_reasons = {}
    no_record_reasons = {}
    # devam-barı ilk aday: flip barında aday OLMAYAN flip'ler için sonraki
    # ≤30 barda (sym,dir) adayı var mı
    followup_window = 30
    n_followup_candidate = 0
    import bisect as _bis
    for i, (s, t, d) in enumerate(flips):
        got = matched.get(i)
        if got is not None:
            dec, reason = got
            flip_cat[dec] = flip_cat.get(dec, 0) + 1
            if dec != "CANDIDATE" and reason:
                flip_reject_reasons[reason] = \
                    flip_reject_reasons.get(reason, 0) + 1
            continue
        el = eliminated.get(t, {}).get(s)
        if el is not None:
            flip_cat[f"NO_RECORD_{el}"] = \
                flip_cat.get(f"NO_RECORD_{el}", 0) + 1
            no_record_reasons[el] = no_record_reasons.get(el, 0) + 1
        else:
            flip_cat["NO_RECORD_UNEXPLAINED"] = \
                flip_cat.get("NO_RECORD_UNEXPLAINED", 0) + 1
        # devam-barı ilk aday araması
        bars = cand_bars.get((s, d), [])
        j = _bis.bisect_left(bars, t + BAR_MS)
        if j < len(bars) and bars[j] <= t + followup_window * BAR_MS:
            n_followup_candidate += 1

    # ---- 4) giriş denemeleri / işlemler -----------------------------------
    attempts_by_result = {}
    attempts_reject = {}
    for dec_id, result, reason in db.execute(
            "SELECT decision_id, result, reject_reason FROM"
            " replay_entry_attempts WHERE run_id=?", (run_id,)):
        attempts_by_result[result] = attempts_by_result.get(result, 0) + 1
        if reason:
            attempts_reject[reason.split(":")[0]] = \
                attempts_reject.get(reason.split(":")[0], 0) + 1
    # flip-barı denemeleri: decision_id = BR{bar}:{sym}:{dir} ayrıştırılır
    attempts_at_flip_bar = 0
    attempts_at_flip_filled = 0
    for dec_id, result in db.execute(
            "SELECT decision_id, result FROM replay_entry_attempts"
            " WHERE run_id=?", (run_id,)):
        try:
            bar = int(dec_id[2:].split(":", 1)[0])
            sym, d = dec_id.split(":", 2)[1], int(
                dec_id.rsplit(":", 1)[1])
        except (ValueError, IndexError):
            continue
        if (sym, bar, d) in flip_keys:
            attempts_at_flip_bar += 1
            if result == "FILLED":
                attempts_at_flip_filled += 1

    # işlem muhasebesi (brain_replay'in kendi dürüst özeti; yalnızca
    # store.db alanını kullanır — shim yeterli, tablolar zaten açık)
    class _StoreShim:
        def __init__(self, db_):
            self.db = db_
    accounting = trade_accounting(_StoreShim(db), run_id)

    n_trades = db.execute(
        "SELECT COUNT(*) FROM replay_trades WHERE run_id=?",
        (run_id,)).fetchone()[0]
    exits = {}
    for (r, n) in db.execute(
            "SELECT exit_reason, COUNT(*) FROM replay_trades WHERE run_id=?"
            " GROUP BY exit_reason", (run_id,)):
        exits[r] = n

    flips_by_year = {}
    for _s, t, _d in flips:
        y = _year_of_ms(t + BAR_MS)
        flips_by_year[y] = flips_by_year.get(y, 0) + 1

    report = {
        "date": "2026-12-07",
        "authority": "Talimat E §2.1 — H1 ham sinyali ile tam canlı aday"
                     " zinciri arasındaki fark (bağımsız replay; üretim"
                     " dosyaları değiştirilmedi)",
        "run_id": run_id,
        "work_dir": work_dir,
        "cycles": {
            "n_decision_cycles": n_cycles,
            "decision_counts": decision_counts,
            "funnel_sums": funnel_sums,
            "funnel_means_note": "huni alanlarının çevrim ortalaması ="
                                 " toplam / n_decision_cycles",
        },
        "brain_records": {
            "totals_by_decision": rec_totals,
            "candidates_by_year": {str(k): v for k, v in
                                   sorted(cand_by_year.items())},
        },
        "raw_h1_flips_frozen": {
            "dev_core_flips_counted": flip_doc["dev_core_flips_counted"],
            "by_year": {str(k): v for k, v in
                        sorted(flips_by_year.items())},
            "frozen_engine_sha256": flip_doc["frozen_engine_sha256"],
        },
        "flip_cross_table": {
            "n_flips": len(flips),
            "categories": flip_cat,
            "reject_reasons_at_flip_bar": flip_reject_reasons,
            "no_record_reasons": no_record_reasons,
            "followup_candidate_within_30bars": n_followup_candidate,
            "semantics_note": "flip = (sembol, sinyal barı açılış ts, yön);"
                              " replay kaydı aynı barın ÇEVRİMİNDE "
                              "değerlendirilir (karar barı = sinyal barı)."
                              " Adaylar DURUM-BAZLIDIR: momentum işareti"
                              " sürdüğü her barda yeniden aday üretilebilir"
                              " (flip-barı olmayan devam-barı adayları"
                              " ayrıca raporlanır).",
        },
        "entries": {
            "attempts_by_result": attempts_by_result,
            "attempt_reject_reason_prefixes": attempts_reject,
            "attempts_at_flip_bar": attempts_at_flip_bar,
            "filled_at_flip_bar": attempts_at_flip_filled,
        },
        "trades": {"n_total": n_trades, "exits_by_reason": exits,
                   "accounting": accounting},
        "labels": {
            "scope": "YALNIZ dev_core (274 sembol, ≤ 2024-12-31); holdout"
                     " MÜHÜRLÜ — yükleme katmanında kesildi",
            "cost_basis": "SENARYO sabitleri (brain_replay) — ölçülmüş"
                          " DEĞİL",
            "mark_data": "YOK → SL close vekili (k3_partial)",
            "orders": "YOK — emirsiz simülasyon; canlı sistem etkisi YOK",
        },
    }
    with open(args.out, "w") as f:
        json.dump(report, f, indent=1, sort_keys=True, ensure_ascii=False)
    print(json.dumps(report, indent=1, sort_keys=True, ensure_ascii=False))


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("pilot")
    p.add_argument("--work-dir", required=True)
    p.add_argument("--n-cycles", type=int, default=120)
    p.add_argument("--chunk-size", type=int, default=60)
    p.set_defaults(fn=_pilot)
    r = sub.add_parser("run")
    r.add_argument("--work-dir", required=True)
    r.add_argument("--start-bar", type=int, default=410)
    r.add_argument("--end-bar", type=int, default=None)
    r.add_argument("--chunk-size", type=int, default=500)
    r.set_defaults(fn=cmd_run)
    g = sub.add_parser("aggregate")
    g.add_argument("--work-dir", required=True)
    g.add_argument("--flips", required=True)
    g.add_argument("--out", required=True)
    g.set_defaults(fn=cmd_aggregate)
    args = ap.parse_args()
    args.fn(args)


def _pilot(args):
    """Küçük zamanlama/saglık koşusu: 410'dan n-cycles bar."""
    cmd_run(args, start_bar=410, end_bar=410 + args.n_cycles)


if __name__ == "__main__":
    main()
