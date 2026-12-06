"""GÖREV 11 (2026-12-02) — P0-1 Replay Engine + P0-2 Shadow Learning
hedefli testleri (15 kategori + ek risk/çıkış/ölçüm kapsamı).

KAPSAM DIŞI (tekrar koşma yasağı): 1512 tam paket, SQLite imleç,
komisyon, S4, stop-intent, iki-pozisyon atomikliği, −5/−10 eşik ve
519-sembol tarama testleri YENİDEN KOŞULMAZ — burada yalnız YENİ
modüllerin (brain_replay, brain_shadow) ve entegrasyon noktalarının
kendi testleri vardır.

Tüm veriler SENTEZTİK ve deterministiktir (rastgelelik YOK — sabit
formüller); ağ YOKTUR; canlı DB YOKTUR; emir YOKTUR.
"""
import json
import math
import os
import sqlite3
import tempfile
from collections import Counter

import pytest

from brain_replay import (BAR_MS, HistoricalMarketData, ReplayClock,
                          ReplayEngine, SimulationExecution,
                          ReplayResultStore, decision_now_ms,
                          strategy_code_hash, SPREAD_SCENARIOS_PCT,
                          trade_accounting)
from brain_shadow import (ShadowDB, ShadowRecorder, OutcomeMeasurer,
                          shadow_metrics, shadow_id_for,
                          classify_rejection, SHADOW_HORIZONS,
                          _production_rank_key, outcome_accounting,
                          audit_recompute)
from canary_brain_runner import BrainDB, KLINES_LIMIT

BASE_TS = 1781812800000          # gerçek epoch tabanı (ms) — premium time


# ---- sentetik veri üreteci (deterministik; rastgelelik YOK) -----------------

def _series(n, drift, seed, vol=0.02, qv=2e7, p0=1.0, start=0):
    out = {}
    for i in range(start, n):
        px = p0 * (1 + drift) ** i * (1 + vol * math.sin(i * 0.7 + seed))
        out[BASE_TS + i * BAR_MS] = [round(px, 10), qv,
                                     round(qv * px, 4)]
    return out


def _crash_series(n, turn, seed, drift=0.0012, crash=-0.02, qv=2e7):
    out = {}
    for i in range(n):
        if i < turn:
            px = (1 + drift) ** i * (1 + 0.02 * math.sin(i * 0.7 + seed))
        else:
            px = ((1 + drift) ** turn * (1 + crash) ** (i - turn)
                  * (1 + 0.02 * math.sin(i * 0.7 + seed)))
        out[BASE_TS + i * BAR_MS] = [round(px, 10), qv,
                                     round(qv * px, 4)]
    return out


def _gappy_series(n, drift, seed, hole=(300, 321)):
    out = _series(n, drift, seed)
    for i in range(hole[0], hole[1]):
        out.pop(BASE_TS + i * BAR_MS, None)
    return out


def _flip_series(n=700, turn=450, p0=100.0):
    """Önce hafif düşüş, sonra toparlanma — SHORT girişinin momentum
    işaret değişimi (flip) AŞIRI ZARARA VARMADAN tetiklenir."""
    out = {}
    for i in range(n):
        if i < turn:
            px = p0 * (0.999 ** i)
        else:
            base = p0 * (0.999 ** (turn - 1))
            px = base * (1.002 ** (i - turn + 1))
        out[BASE_TS + i * BAR_MS] = [round(px, 10), 2e7,
                                     round(2e7 * px, 4)]
    return out


# DRIFT DEĞERLERİ (K1, 2026-12-05): |mom_t| ≤ 2.0642 (TRAIN P95) gerektiğinden
# drift'ler analitik olarak yeniden hesaplandı (üretim H1SignalEngine +
# QualityModel ile, /tmp ön hesabı — koşu-sonrası ayar DEĞİL): UP/LATE/RV1
# +0.0012 → mom_t ≈ +1.88, skor ≈ 67.5 (LONG eşiği 66.5 üstünde); DN
# −0.0014 → mom_t ≈ −1.66, skor 66.5+ (SHORT eşiği 66.0 üstünde; EWMA faz
# farkı nedeniyle DOWN tarafı |drift| büyüktür). GAPY +0.0012: deliği
# (300..320) momentum penceresini gerdirir → mom_t 2.43'e dek çıkar →
# K1 bazı barlarda RED eder (SIGNAL_QUALITY_REJECTED kapsamı — hiçbir test
# GAPY işlemi gerektirmez).
STD_DATA = {
    "UP1USDT": _series(700, 0.0012, 1),
    "UP2USDT": _series(700, 0.0012, 3),
    "DN1USDT": _series(700, -0.0014, 2),
    "DN2USDT": _series(700, -0.0014, 4),
    # LATE: bar 420'de listelenir (point-in-time evren testi)
    "LATEUSDT": _series(700, 0.0012, 5, start=420),
    # GAPY: kendi serisinde 300..320 barları eksik (veri uydurma testi)
    "GAPYUSDT": _gappy_series(700, 0.0012, 6),
}

CRASH_DATA = {
    "RV1USDT": _crash_series(700, 470, 7),
    "DN1USDT": _series(700, -0.0014, 2),
}


def _run_engine(data, start, end, tag):
    """Taze ReplayEngine koşusu (her çağrı kendi geçici dizininde)."""
    work = tempfile.mkdtemp(prefix=f"replay_{tag}_")
    eng = ReplayEngine(HistoricalMarketData(dict(data)), work_dir=work)
    eng.run(start, end)
    eng.finish(end)
    return eng


_CACHE = {}


@pytest.fixture(scope="module")
def std_run():
    if "std" not in _CACHE:
        _CACHE["std"] = _run_engine(STD_DATA, 410, 430, "std")
    return _CACHE["std"]


@pytest.fixture(scope="module")
def crash_run():
    if "crash" not in _CACHE:
        _CACHE["crash"] = _run_engine(CRASH_DATA, 410, 500, "crash")
    return _CACHE["crash"]


def _dicts(db, table):
    cols = [d[0] for d in db.execute(f"SELECT * FROM {table} "
                                     "LIMIT 1").description]
    return [dict(zip(cols, r)) for r in db.execute(
        f"SELECT * FROM {table}").fetchall()]


def _attempt_dicts(eng):
    return _dicts(eng.store.db, "replay_entry_attempts")


def _trade_dicts(eng):
    return _dicts(eng.store.db, "replay_trades")


def _brain_records(eng):
    con = sqlite3.connect(f"file:{eng.brain_db_path}?mode=ro", uri=True)
    try:
        return con.execute("SELECT ts, symbol, direction, decision,"
                           " record_json FROM prediction_records"
                           " ORDER BY ts, symbol, direction").fetchall()
    finally:
        con.close()


# =============================================================================
# 1) REPLAY DETERMINISM — aynı girdi + aynı kod → aynı karar
# =============================================================================

def test_01_replay_determinism():
    eng_a = _run_engine(STD_DATA, 410, 416, "det_a")
    eng_b = _run_engine(STD_DATA, 410, 416, "det_b")
    assert _brain_records(eng_a) == _brain_records(eng_b)
    strip = lambda ds: [{k: v for k, v in d.items() if k != "run_id"}
                        for d in ds]
    assert strip(_attempt_dicts(eng_a)) == strip(_attempt_dicts(eng_b))
    assert strip(_trade_dicts(eng_a)) == strip(_trade_dicts(eng_b))
    cols = ("bar_ts, cycle_id, decision, universe, liquid, history_warm,"
            " candidates, funnel_json")
    ca = eng_a.store.db.execute(f"SELECT {cols} FROM replay_cycle_events"
                                " ORDER BY bar_ts").fetchall()
    cb = eng_b.store.db.execute(f"SELECT {cols} FROM replay_cycle_events"
                                " ORDER BY bar_ts").fetchall()
    assert ca == cb
    # kod özeti deterministik (aynı üretim zinciri)
    assert strategy_code_hash() == strategy_code_hash()


# =============================================================================
# 2) HISTORICAL CLOCK — duvar saati karar girdisi DEĞİL
# =============================================================================

def test_02_replay_clock(std_run):
    eng = std_run
    clk = ReplayClock()
    with pytest.raises(RuntimeError):
        clk()                       # unset okuma = hata (sessiz duvar saati yok)
    clk.set(123)
    assert clk() == 123
    # üretim hizalaması: bar kapanışı + 60s (serve/MARKET_SNAPSHOT_DELAY_S)
    assert decision_now_ms(0) == BAR_MS + 60_000
    rows = eng.store.db.execute(
        "SELECT bar_ts FROM replay_cycle_events ORDER BY bar_ts").fetchall()
    con = sqlite3.connect(f"file:{eng.brain_db_path}?mode=ro", uri=True)
    try:
        for (bar_ts,) in rows:
            ts = con.execute(
                "SELECT ts FROM brain_cycles WHERE ts BETWEEN ? AND ?",
                (bar_ts + BAR_MS, bar_ts + BAR_MS + 120_000)).fetchone()
            assert ts is not None, \
                f"döngü ts'si bar kapanışı+60s hizasında değil: {bar_ts}"
    finally:
        con.close()


# =============================================================================
# 3) FUTURE-DATA LEAKAGE — servis edilen veri istek anında kapanmış
# =============================================================================

def test_03_no_future_data_leakage(std_run):
    eng = std_run
    n = eng.session.assert_no_future_data()
    assert n > 0                     # kontrol gerçekten veri taradı
    hmd = eng.data
    now = decision_now_ms(hmd.grid[500])
    # gelecek bar close'u 'asof' okunamaz
    assert hmd.close_asof("UP1USDT", hmd.grid[500] + BAR_MS, now) is None
    # geçmiş bar okunur
    assert hmd.close_asof("UP1USDT", hmd.grid[500], now) > 0
    # henüz listelenmemiş sembolün anlık görüntüsü YOK (uydurma yok)
    t, b, p = hmd.snapshot("LATEUSDT", decision_now_ms(hmd.grid[410]))
    assert t is None and b is None and p is None


# =============================================================================
# 4) CLOSED CANDLE — yalnız TAM KAPANMIŞ barlar
# =============================================================================

def test_04_closed_candles_only(std_run):
    eng = std_run
    hmd = eng.data
    now = decision_now_ms(hmd.grid[415])
    bars = hmd.bars_closed("UP1USDT", now, KLINES_LIMIT)
    assert bars[-1][0] == hmd.grid[415]        # en yeni KAPANMIŞ bar
    assert all(ts + BAR_MS - 1 <= now for ts, _, _ in bars)
    # motor yalnız servis edilen barları gördü (uydurma yok)
    kl = [r for r in eng.session.request_log
          if r["path"] == "/fapi/v1/klines"
          and r["params"].get("symbol") == "UP1USDT"
          and r["now_ms"] == now]
    assert kl and len(kl[0]["kline_rows"]) == len(bars)


# =============================================================================
# 5) GOLDEN MASTER PARITY — adapter yolu ile doğrudan bileşen yolu aynı
# =============================================================================

def test_05_golden_master_parity(std_run):
    """Aynı tarihsel girdiyle: (A) BrainRunner.run_cycle (HistoricalSession
    üzerinden) ve (B) testin ÜRETİM BİLEŞENLERİNİ doğrudan çağırması aynı
    PredictionRecord alanlarını üretmeli. Karşılaştırma 1. döngüde (bar
    410, defter boş: held yok, bütçe 5/10 tam) yapılır — runner'ın gizli
    durumu yoktur. (Canlı production snapshot'ı yerelde YOKTUR — parity
    kanıtının kapsamı raporda açıkça belirtilir.)"""
    eng = std_run
    from canary_brain import (BrainScanner, gate_market_data,
                              roundtrip_cost_pct,
                              calibration_confidence)
    from canary_brain_sizing import SizingBrain
    from canary_brain_runner import cq_model_hold_bars
    from h1_adapter import H1SignalEngine
    import canary_quality as cq

    # BAĞIMSIZ ikinci veri örneği (runner'ın kullandığından ayrı)
    hmd = HistoricalMarketData(dict(STD_DATA))
    bar_ts = hmd.grid[410]
    now = decision_now_ms(bar_ts)
    symbols = hmd.universe_symbols(now)
    # (B) doğrudan zincir — üretim bileşenleri, BrainRunner varsayılanları
    gates, liquid = {}, []
    for s in symbols:
        t, b, p = hmd.snapshot(s, now)
        g = gate_market_data(s, ticker=t, book=b, premium=p, now_ms=now,
                             max_age_ms=120_000,
                             min_quote_volume_24h=5_000_000.0,
                             max_spread_pct=0.10)
        gates[s] = g
        if g.eligible:
            liquid.append(s)
    engine = H1SignalEngine(symbols=liquid)
    quality = cq.QualityModel(engine)
    warm = {}
    for s in liquid:
        for (ts, close, qv) in hmd.bars_closed(s, now, KLINES_LIMIT):
            # session üretim API'si gibi 10 anlamlı haneli DİZGE servis
            # eder (Binance davranışı) — parite için aynı niceleme
            close = float(f"{close:.10g}")
            qv = float(f"{qv:.10g}")
            engine.end_bar(s, ts, close)
            st = engine._state(s)
            sig = math.sqrt(st["var"]) if st["var"] is not None \
                and st["var"] > 0 else None
            quality.feed(s, qv, sig)
        warm[s] = engine.warm(s)
    scanner = BrainScanner(min_quote_volume_24h=5_000_000.0,
                           max_spread_pct=0.10)
    sizing = SizingBrain(stop_sigma_mult=2.0)
    direct = {}
    for s in [x for x in liquid if warm[x]]:
        st = engine._state(s)
        closes, n_bars = st["closes"], st["n"]
        m = (closes[-1] / closes[n_bars - 1 - engine.lookback] - 1.0
             if n_bars > engine.lookback else None)
        sigma_bar = math.sqrt(st["var"]) if st["var"] and st["var"] > 0 \
            else None
        for d in (1, -1):
            q = quality.compute(s, d)
            sizing_out = None
            if q is not None and q.get("quality_pass") and \
                    gates[s].eligible and sigma_bar:
                costs = roundtrip_cost_pct(
                    gates[s].spread_pct, gates[s].last_funding_rate,
                    cq_model_hold_bars(d))
                if costs is not None:
                    # boş defter: kalan bütçe 5/10 (runner S5-B okuması)
                    sizing_out = sizing.size(
                        price=gates[s].price, sigma_bar=sigma_bar,
                        roundtrip_cost_pct=costs,
                        position_budget_remaining=5.0,
                        total_budget_remaining=10.0,
                        confidence=calibration_confidence(d),
                        held_positions=[], available_balance=None,
                        brackets=None)
            rec = scanner.evaluate(
                s, d, cycle_id=1, now_ms=now, gate=gates[s], quality=q,
                sigma_bar=sigma_bar, momentum=m, warm=warm.get(s, False),
                sizing=sizing_out)
            direct[(s, d)] = rec
    # (A) runner yolunun kayıtları (1. döngü)
    con = sqlite3.connect(f"file:{eng.brain_db_path}?mode=ro", uri=True)
    try:
        runner_rows = con.execute(
            "SELECT symbol, direction, record_json FROM"
            " prediction_records WHERE cycle_id=1").fetchall()
    finally:
        con.close()
    assert runner_rows, "1. döngü için runner kaydı yok"
    fields = ("decision", "signal_score", "expected_net_return_pct",
              "momentum", "sigma_bar", "regime", "rejection_reasons",
              "quality_pass", "price", "spread_pct")
    compared = 0
    for sym, direction, rj in runner_rows:
        rec_a = json.loads(rj)
        rec_b = direct[(sym, int(direction))].to_dict()
        for f in fields:
            assert rec_a.get(f) == rec_b.get(f), \
                f"PARİTE BOZUK {sym}/{direction}/{f}: " \
                f"{rec_a.get(f)!r} != {rec_b.get(f)!r}"
        compared += 1
    assert compared >= 10            # anlamlı sayıda kayıt karşılaştırıldı


# =============================================================================
# 6) MISSING HISTORICAL INPUT — eksik veri UYDURULMAZ
# =============================================================================

def test_06_missing_historical_input(std_run):
    eng = std_run
    hmd = eng.data
    now = decision_now_ms(hmd.grid[415])
    bars = hmd.bars_closed("GAPYUSDT", now, KLINES_LIMIT)
    served_ts = {ts for ts, _, _ in bars}
    hole = {BASE_TS + i * BAR_MS for i in range(300, 321)}
    assert not (served_ts & hole)          # delik doldurulMADI
    assert len(bars) == 416 - 21           # yalnız GERÇEK barlar (0..415)
    # verisi hiç olmayan sembol: snapshot yok, evren dışı
    assert "NOPEUSDT" not in hmd.universe_symbols(now)
    t, b, p = hmd.snapshot("NOPEUSDT", now)
    assert t is None and b is None and p is None
    # LATE listelenmediği barda exchangeInfo'da YOK (7'nin konusu)
    assert "LATEUSDT" not in hmd.universe_symbols(
        decision_now_ms(hmd.grid[410]))


# =============================================================================
# 7) POINT-IN-TIME UNIVERSE — bugünün evreni geçmişe uygulanmaz
# =============================================================================

def test_07_point_in_time_universe(std_run):
    eng = std_run
    hmd = eng.data
    before = decision_now_ms(hmd.grid[415])
    after = decision_now_ms(hmd.grid[425])
    assert "LATEUSDT" not in hmd.universe_symbols(before)
    assert "LATEUSDT" in hmd.universe_symbols(after)
    rep = hmd.listing_report(after)
    assert rep["listed_asof"] == len(hmd.symbols)
    assert rep["not_yet_listed"] == 0
    # delist tarafı ölçülemez — kısıt açıkça taşınır
    assert hmd.limitations["delist_undetectable"] is True
    # replay run meta verisinde de taşınır
    params = json.loads(eng.store.db.execute(
        "SELECT params_json FROM replay_runs WHERE run_id=?",
        (eng.run_id,)).fetchone()[0])
    assert params["limitations"]["delist_undetectable"] is True


# =============================================================================
# 8) SIM/LIVE AYRIMI — simülasyon emir yolunu KULLANMAZ
# =============================================================================

def test_08_sim_live_separation(std_run):
    eng = std_run
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(repo, "brain_replay.py")).read()
    for forbidden in ("canary_exchange", "paper_broker", "place_order",
                      "create_order", "submit_batch", "WebSocket"):
        assert forbidden not in src, \
            f"brain_replay.py'de yasak bağımlılık: {forbidden}"
    # defterler AYRI dosyalar; risk kapısı GERÇEK RiskManager
    assert eng.brain_db_path != eng.sim_ledger_path
    assert eng.store_path != eng.sim_ledger_path
    from canary_risk import RiskManager
    assert isinstance(eng.sim.rm, RiskManager)
    # risk limitleri §2 ile birebir (sabitler DEĞİŞMEDİ)
    from canary_risk import (MAX_OPEN_POSITIONS, MAX_POSITION_NOTIONAL,
                             MAX_TOTAL_NOTIONAL, MAX_POSITION_NET_LOSS,
                             MAX_CANARY_NET_LOSS)
    assert (MAX_OPEN_POSITIONS, MAX_POSITION_NOTIONAL,
            MAX_TOTAL_NOTIONAL) == (2, 100.0, 100.0)
    assert (MAX_POSITION_NET_LOSS, MAX_CANARY_NET_LOSS) == (5.0, 10.0)


# =============================================================================
# 9) SHADOW IDEMPOTENCY — aynı karar ikinci kayıt ÜRETEMEZ
# =============================================================================

@pytest.fixture(scope="module")
def shadow_env(std_run):
    eng = std_run
    sdb = ShadowDB(os.path.join(eng.work_dir, "shadow.db"))
    rec = ShadowRecorder(sdb, strategy_version="TEST",
                         code_hash=strategy_code_hash())
    return eng, sdb, rec


def test_09_shadow_idempotency(shadow_env):
    eng, sdb, rec = shadow_env
    r1 = rec.record_cycle(eng.brain_db_path, cycle_id=1)
    assert r1["records_seen"] > 0 and r1["inserted"] == r1["records_seen"]
    n1 = sdb.db.execute("SELECT COUNT(*) FROM shadow_signals").fetchone()[0]
    n1o = sdb.db.execute("SELECT COUNT(*) FROM shadow_outcomes").fetchone()[0]
    r2 = rec.record_cycle(eng.brain_db_path, cycle_id=1)
    assert r2["inserted"] == 0
    n2 = sdb.db.execute("SELECT COUNT(*) FROM shadow_signals").fetchone()[0]
    n2o = sdb.db.execute("SELECT COUNT(*) FROM shadow_outcomes").fetchone()[0]
    assert n1 == n2 and n1o == n2o
    # shadow kimlik deterministik
    assert shadow_id_for("BR1:X:1", "V") == shadow_id_for("BR1:X:1", "V")
    assert shadow_id_for("BR1:X:1", "V") != shadow_id_for("BR1:X:-1", "V")


# =============================================================================
# 10) SELECTED/REJECTED SİNYAL KAYITLARI — ret nedenleri AYRIŞTIRILMIŞ
# =============================================================================

def test_10_selected_rejected_records(shadow_env):
    eng, _sdb_shared, _rec = shadow_env
    # taze gölge DB (test_09'un exec-results'suz 1. döngü kaydından
    # bağımsız — selected alanı yürütüm sonuçlarıyla dolmalı)
    sdb = ShadowDB(os.path.join(eng.work_dir, "shadow_t10.db"))
    rec = ShadowRecorder(sdb, strategy_version="TEST",
                         code_hash=strategy_code_hash())
    # yürütüm sonuçları: replay denemelerinden (FILLED/REJECTED)
    exec_results = {}
    for a in _attempt_dicts(eng):
        exec_results[a["decision_id"]] = {
            "selected": a["result"] == "FILLED",
            "reason": a["reject_reason"]}
    # replay'in tüm döngülerini kaydet (20 bar → 20 döngü)
    for cyc in range(1, 21):
        rec.record_cycle(eng.brain_db_path, cycle_id=cyc,
                         execution_results=exec_results)
    cats = [r[0] for r in sdb.db.execute(
        "SELECT rejection_category FROM shadow_signals WHERE"
        " rejection_category IS NOT NULL").fetchall()]
    assert cats, "ret kategorisi kaydedilmedi"
    cnt = Counter(cats)
    # risk kapısından gerçek redler ayrı kategoride
    assert ("NOTIONAL_LIMIT_BLOCKED" in cnt
            or "POSITION_LIMIT_BLOCKED" in cnt
            or "SAME_SYMBOL_BLOCKED" in cnt)
    # beyin ret katmanı kategorileri de ayrı
    assert any(c in cnt for c in (
        "DATA_QUALITY_REJECTED", "SIGNAL_QUALITY_REJECTED",
        "COST_GATE_REJECTED")), "beyin ret kategorileri ayrıştırılmadı"
    # seçilenler selected=1 + rank atanmış
    sel = sdb.db.execute(
        "SELECT COUNT(*) FROM shadow_signals WHERE selected=1").fetchone()[0]
    assert sel > 0
    ranked = sdb.db.execute(
        "SELECT COUNT(*) FROM shadow_signals WHERE selected=1 AND"
        " candidate_rank IS NOT NULL").fetchone()[0]
    assert ranked == sel
    # UNKNOWN kategorisi uydurma DEĞİL — bilinmeyen ayrı etiketlenir
    assert classify_rejection("BR_TAMAMEN_BILINMEYEN") == "UNKNOWN"


# =============================================================================
# 11) 4h/24h/7d/30d SONUÇ ZAMANLAMASI
# =============================================================================

def test_11_horizon_timing(shadow_env):
    eng, sdb, _rec = shadow_env
    hmd = eng.data
    row = sdb.db.execute(
        "SELECT o.shadow_id, s.candle_timestamp, o.horizon,"
        " o.target_bar_ts, o.status FROM shadow_outcomes o JOIN"
        " shadow_signals s ON s.shadow_id=o.shadow_id"
        " LIMIT 1").fetchone()
    sh_id, candle_ts, hz, target_ts, status = row
    assert target_ts == candle_ts + SHADOW_HORIZONS[hz] * BAR_MS
    assert SHADOW_HORIZONS == {"4h": 1, "24h": 6, "7d": 42, "30d": 180}
    last = hmd.grid[419]                   # veri 'şimdi'ye kadar
    OutcomeMeasurer(
        sdb, price_at=lambda s, t: hmd.close_asof(s, t, None),
        last_bar_ts_fn=lambda: last).update()
    st = dict(sdb.db.execute(
        "SELECT horizon, status FROM shadow_outcomes WHERE shadow_id=?",
        (sh_id,)).fetchall())
    # 4h ufku (candle+1 bar <= 419) realize; 30d beklemede
    if candle_ts + BAR_MS <= last:
        assert st["4h"] == "REALIZED"
    assert st["30d"] == "PENDING"


# =============================================================================
# 12) PENDING OBSERVATION — ufuk gelmeden sonuç YOK
# =============================================================================

def test_12_pending_observation(shadow_env):
    eng, sdb, _rec = shadow_env
    hmd = eng.data
    OutcomeMeasurer(
        sdb, price_at=lambda s, t: hmd.close_asof(s, t, None),
        last_bar_ts_fn=lambda: hmd.grid[419]).update()
    row = sdb.db.execute(
        "SELECT o.status, o.target_bar_ts FROM shadow_outcomes o"
        " WHERE o.horizon='30d' AND o.status='PENDING' LIMIT 1").fetchone()
    assert row is not None and row[0] == "PENDING"
    assert row[1] > hmd.grid[419]          # ufuk gerçekten gelecekte
    # veri büyüdüğünde realize olur (ileriye doğru ölçüm)
    OutcomeMeasurer(
        sdb, price_at=lambda s, t: hmd.close_asof(s, t, None),
        last_bar_ts_fn=lambda: hmd.grid[610]).update()
    got = sdb.db.execute(
        "SELECT status FROM shadow_outcomes WHERE horizon='30d' AND"
        " status='REALIZED'").fetchone()
    assert got is not None


# =============================================================================
# 13) MFE/MAE YÖN HESABI
# =============================================================================

def test_13_mfe_mae_direction():
    # LONG: 100 → 40 (yol: 105,110,108,90,70,40); SHORT aynı fiyattan
    closes = {i * BAR_MS: p for i, p in enumerate(
        [100.0, 105.0, 110.0, 108.0, 90.0, 70.0, 40.0])}
    sdb = ShadowDB(os.path.join(tempfile.mkdtemp(prefix="sh13_"),
                                "shadow.db"))
    with sdb.db:
        for sh, drc in (("SHT13L", 1), ("SHT13S", -1)):
            sdb.db.execute(
                "INSERT INTO shadow_signals (shadow_id, decision_id,"
                " cycle_id, symbol, direction, observation_status,"
                " reference_price, candle_timestamp) VALUES (?,?,?,?,?,"
                "'PENDING',100.0,0)",
                (sh, f"BR13:{sh}:1", 1, "XUSDT", drc))
            sdb.db.execute(
                "INSERT INTO shadow_outcomes (shadow_id, horizon, status,"
                " target_bar_ts) VALUES (?, '24h', 'PENDING', ?)",
                (sh, 6 * BAR_MS))
    OutcomeMeasurer(sdb, price_at=lambda s, t: closes.get(t),
                    last_bar_ts_fn=lambda: 6 * BAR_MS).update()
    out = sdb.db.execute(
        "SELECT s.direction, o.direction_signed_return_pct, o.mfe_pct,"
        " o.mae_pct, o.net_return_pct, o.status FROM shadow_outcomes o"
        " JOIN shadow_signals s ON s.shadow_id=o.shadow_id"
        " WHERE o.horizon='24h' ORDER BY s.direction").fetchall()
    assert all(r[5] == "REALIZED" for r in out)
    lon = [r for r in out if r[0] == 1][0]
    sht = [r for r in out if r[0] == -1][0]
    # LONG: yön-işaretli −60; mfe +10 (110); mae −60 (40); net < signed
    assert abs(lon[1] - (-60.0)) < 1e-6
    assert abs(lon[2] - 10.0) < 1e-6
    assert abs(lon[3] - (-60.0)) < 1e-6
    assert lon[4] < lon[1]                 # maliyetler düşüldü
    # SHORT: aynı fiyattan +60; mfe +60 (40); mae −10 (110'a yükseliş)
    assert abs(sht[1] - 60.0) < 1e-6
    assert abs(sht[2] - 60.0) < 1e-6
    assert abs(sht[3] - (-10.0)) < 1e-6


# =============================================================================
# 14) AYNI CYCLE İÇİNDEKİ ADAY KARŞILAŞTIRMASI
# =============================================================================

def test_14_same_cycle_candidate_comparison(shadow_env):
    eng, sdb, _rec = shadow_env
    from canary_live import LiveCanary
    # gölge sıralama anahtarı üretim anahtarıyla BİREBİR (rastgele kayıtlar)
    class _Dec:
        def __init__(self, exp, score, did):
            self.expected_net_return_pct = exp
            self.record = {"signal_score": score}
            self.decision_id = did
    for exp, score, did in [(1.2, 70.0, "B1"), (None, 70.0, "B2"),
                            (2.0, None, "B3"), (0.5, 90.0, "A1"),
                            (0.5, 90.0, "A0"), (None, None, "C9")]:
        dec = _Dec(exp, score, did)
        rec = {"expected_net_return_pct": exp, "signal_score": score,
               "_decision_id": did}
        assert LiveCanary._brain_candidate_order_key(dec) == \
            _production_rank_key(rec), \
            f"sıralama anahtarı üretimle paralel değil: {did}"
    # döngü içi rank benzersiz ve 1..n
    rows = sdb.db.execute(
        "SELECT cycle_id, COUNT(DISTINCT candidate_rank), COUNT(*),"
        " MIN(candidate_rank) FROM shadow_signals WHERE candidate_rank"
        " IS NOT NULL GROUP BY cycle_id").fetchall()
    assert rows
    for cyc, distinct, total, mn in rows:
        assert distinct == total
        assert mn == 1
    # yetersiz örnek → metrik YOK, sonuç ÜRETİLMEZ (görev kuralı)
    m = shadow_metrics(sdb, "4h", min_samples=10 ** 6)
    assert m["insufficient_samples"] is True
    assert m.get("net_expectancy_pct") is None


# =============================================================================
# 15) SHADOW HİÇBİR KOŞULDA EMİR GÖNDEREMEZ
# =============================================================================

def test_15_shadow_never_orders(shadow_env):
    eng, sdb, _rec = shadow_env
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(repo, "brain_shadow.py")).read()
    # import düzeyinde emir/ağ yetkisi YOK (docstring bahsi hariç)
    for forbidden in ("import requests", "import canary_live",
                      "from canary_live", "import canary_exchange",
                      "from canary_exchange", "import canary_runner",
                      "from canary_runner", "import websocket",
                      "place_order", "create_order", "submit_order",
                      "fapi.binance.com"):
        assert forbidden not in src, \
            f"brain_shadow.py'de emir/ağ yetkisi sızdı: {forbidden}"
    # beyin DB'si yalnız okunur — dosya içeriği DEĞİŞMEZ
    import hashlib
    h0 = hashlib.sha256(open(eng.brain_db_path, "rb").read()).hexdigest()
    rec = ShadowRecorder(sdb, strategy_version="T2",
                         code_hash=strategy_code_hash())
    rec.record_cycle(eng.brain_db_path, cycle_id=2)
    h1 = hashlib.sha256(open(eng.brain_db_path, "rb").read()).hexdigest()
    assert h0 == h1
    # gölge yazması KENDİ dosyasına (ayrı dosya, ayrı tablolar)
    tables = {r[0] for r in sdb.db.execute(
        "SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
    assert {"shadow_signals", "shadow_outcomes"} <= tables


# =============================================================================
# EK A) RİSK POLİTİKASI (§2) — simülasyon GERÇEK kapıyla aynı sınırlar
# =============================================================================

def test_16_risk_policy_enforced_in_sim(std_run):
    eng = std_run
    rm = eng.sim.rm
    from canary_risk import OrderRejected
    now = decision_now_ms(eng.data.grid[415])
    # OPEN_AT_END sansürlemesi (düzt. B) sonrası defterde AÇIK pozisyon
    # kalabilir — test kendi başlangıç koşulunu hazırlar (giriş fiyatından
    # PnL-siz kapatma; yalnız test defteri, araştırma DB'si)
    for pos in rm.open_positions():
        rm.close_position(pos["pos_id"], pos["entry_px"], now)
    assert rm.open_positions() == []
    rm.update_mark("UP1USDT", 10.0, now)
    rm.update_mark("DN1USDT", 10.0, now)
    rm.submit_order("UP1USDT", 1, 50.0, 10.0, now, entry_comm=0.025)
    rm.submit_order("DN1USDT", -1, 50.0, 10.0, now, entry_comm=0.025)
    # üçüncü pozisyon KESİNLİKLE reddedilir (kural 1)
    rm.update_mark("UP2USDT", 10.0, now)
    with pytest.raises(OrderRejected, match="pozisyon sınırı"):
        rm.submit_order("UP2USDT", 1, 10.0, 10.0, now)
    # pozisyon notional > 100 reddedilir (kural 2)
    pos = rm.open_positions()[0]
    rm.close_position(pos["pos_id"], 10.0, now)
    with pytest.raises(OrderRejected, match="pozisyon notional"):
        rm.submit_order("UP2USDT", 1, 150.0, 10.0, now)
    # toplam notional > 100 reddedilir (kural 3)
    with pytest.raises(OrderRejected, match="toplam notional"):
        rm.submit_order("UP2USDT", 1, 60.0, 10.0, now)
    # temizlik: bu testin açtığı pozisyonlar kapanır — module-scoped
    # std_run defterini sonraki testler (test_21 sansür sayımı) için
    # koşu-sonu durumuna geri getir
    for pos in rm.open_positions():
        rm.close_position(pos["pos_id"], pos["entry_px"], now)


# =============================================================================
# EK B) ÇIKIŞ SEMANTİĞİ — üretimden türetilmiş; TP/maks-tutma İCAT YOK
# =============================================================================

def test_17_exit_semantics(crash_run):
    eng = crash_run
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    src = open(os.path.join(repo, "brain_replay.py")).read()
    # icat edilmiş TP / maks-tutma YOK
    for absent in ("take_profit", "TAKE_PROFIT", "max_holding",
                   "MAX_HOLDING", "time_exit"):
        assert absent not in src
    # entegrasyon: SL_EXIT gerçek stop mesafesiyle tetiklenir
    trades = _trade_dicts(eng)
    assert trades, "crash koşusunda işlem yok"
    sl = [t for t in trades if t["exit_reason"] == "SL_EXIT"]
    assert sl, "SL_EXIT tetiklenmedi"
    for t in sl:
        assert t["stop_distance_pct"] is not None
        adverse = (-t["direction"] * (t["exit_ref_px"] /
                                      t["entry_ref_px"] - 1) * 100)
        # kapanış bazlı kontrol: çıkış barında adverse >= stop
        assert adverse >= t["stop_distance_pct"] - 1e-9
    # tüm işlemler etiketli: gerçek çıkışlar NET PnL üretir; run sonunda
    # açık kalanlar OPEN_AT_END sansürlüdür — gerçekleşmiş PnL ÜRETİLMEZ
    # (Görev 11.1 düzeltmesi B; eski yapay END_OF_RUN kapanışı kaldırıldı)
    assert all(t["exit_reason"] is not None for t in trades)
    censored = [t for t in trades if t["exit_reason"] == "OPEN_AT_END"]
    for t in censored:
        assert t["net_pnl"] is None and t["gross_pnl_ref"] is None
        assert t["ledger_realized"] is None
        assert t["exit_fill_px"] is None          # dolgu YOK — referans only
        assert t["unrealized_pnl_mark"] is not None
    for t in sl:
        assert t["net_pnl"] is not None
        assert t["unrealized_pnl_mark"] is None   # gerçek çıkışta sansür yok


def test_18_flip_exit_mechanism():
    """Ünite: QUALITY_TARGET_FLIP_EXIT — momentum işareti bar B'de döner,
    çıkış B+1 kapanışında icra edilir (üretim: B kapanışında saptanır,
    sonraki bar tüketilir). Pozisyon elle açılır (stop yok → mekanizma
    yalın); entegrasyonda 2σ stop flip'ten ÖNCE tetiklenir (üretimde de
    böyledir — raporda belirtilir)."""
    data = {"FLIPUSDT": _flip_series()}
    hmd = HistoricalMarketData(dict(data))
    work = tempfile.mkdtemp(prefix="replay_flip_")
    bdb = BrainDB(os.path.join(work, "brain.db"))       # boş beyin DB
    bdb.close()
    store = ReplayResultStore(os.path.join(work, "r.db"))
    sim = SimulationExecution(
        hmd, sim_ledger_path=os.path.join(work, "ledger.db"),
        brain_db_path=os.path.join(work, "brain.db"), store=store,
        run_id=1)
    e_bar = hmd.grid[480]
    now = decision_now_ms(e_bar)
    px = hmd.close_asof("FLIPUSDT", e_bar, None)
    sim.rm.update_mark("FLIPUSDT", px, now)
    pos_id = sim.rm.submit_order("FLIPUSDT", -1, 50.0, px, now)
    sim._open_meta[pos_id] = {
        "decision_id": "BRTEST", "entry_ref_px": px, "notional": 50.0,
        "entry_bar_ts": e_bar, "stop_distance_pct": None}
    # üretim _entries akışını yansıt: işlem satırı girişte açılır
    store.open_trade(1, "BRTEST", "FLIPUSDT", -1, None, e_bar, now,
                     px, px, 50.0, 50.0 / px, None)
    # beklenen flip barı: close(i) > close(i-180) olduğu İLK i (>=481)
    closes = {ts: v[0] for ts, v in data["FLIPUSDT"].items()}
    flip_i = next(i for i in range(481, 600)
                  if closes[BASE_TS + i * BAR_MS]
                  > closes[BASE_TS + (i - 180) * BAR_MS])
    exits = []
    for i in range(481, 600):
        bar = hmd.grid[i]
        ev = sim.on_bar(bar, decision_now_ms(bar))
        exits.extend((i, e["reason"]) for e in ev["exits"])
        if exits:
            break
    assert exits, "flip çıkışı tetiklenmedi"
    i_fired, reason = exits[0]
    assert reason == "QUALITY_TARGET_FLIP_EXIT"
    assert i_fired == flip_i + 1          # saptama SONRASI bar
    tr = _dicts(store.db, "replay_trades")[0]
    assert tr["exit_reason"] == "QUALITY_TARGET_FLIP_EXIT"
    assert tr["exit_bar_ts"] == hmd.grid[flip_i + 1]


# =============================================================================
# EK C) SHADOW METRICS — yetersiz örneklemde sonuç ÜRETİLMEZ
# =============================================================================

def test_19_shadow_metrics_and_overlap(shadow_env):
    eng, sdb, _rec = shadow_env
    hmd = eng.data
    OutcomeMeasurer(
        sdb, price_at=lambda s, t: hmd.close_asof(s, t, None),
        last_bar_ts_fn=lambda: hmd.grid[610]).update()
    m = shadow_metrics(sdb, "4h", min_samples=5)
    assert m["n_realized"] >= 5
    assert m["insufficient_samples"] is False
    for k in ("net_expectancy_pct", "hit_rate", "rank_ic_mean",
              "long", "short", "regimes", "calibration_error_pct",
              "overlap_warning", "cost_basis"):
        assert k in m
    assert m["long"]["n"] + m["short"]["n"] >= m["n_realized"]
    # örtüşme uyarısı açıkça taşınır (bağımsızlık iddiası YOK)
    assert "bağımsız DEĞİL" in m["overlap_warning"]


# =============================================================================
# EK D) senaryolar — spread duyarlılığı yapılandırılabilir
# =============================================================================

def test_20_spread_scenarios():
    assert SPREAD_SCENARIOS_PCT == {"narrow": 0.02, "base": 0.06,
                                    "wide": 0.18}
    with pytest.raises(ValueError):
        HistoricalMarketData(dict(STD_DATA), spread_scenario="yok")
    hmd = HistoricalMarketData(dict(STD_DATA), spread_scenario="wide")
    t, b, p = hmd.snapshot("UP1USDT", decision_now_ms(hmd.grid[415]))
    spread = (float(b["askPrice"]) - float(b["bidPrice"])) \
        / float(t["lastPrice"]) * 100
    assert abs(spread - 0.18) < 1e-6


# =============================================================================
# EK E) OPEN_AT_END SANSÜRLEME — Görev 11.1 düzeltmesi B
# =============================================================================

def test_21_open_at_end_censoring():
    """Run sonunda açık pozisyonlar yapay biçimde KAPATILMAZ: gerçekleşmiş
    PnL ÜRETİLMEZ (NULL), MFE/MAE ve maliyet-siz mark-to-market ayrı
    alanlarda taşınır; sim defterinde pozisyon AÇIK kalır.

    (Taze koşu kullanır: module-scoped std_run defterini test_16 risk
    kapısı testleri değiştirdiğinden, koşu-sonu değişmezi burada kendi
    koşusunda kanıtlanır.)"""
    eng = _run_engine(STD_DATA, 410, 430, "t21")
    trades = _trade_dicts(eng)
    assert trades
    censored = [t for t in trades if t["exit_reason"] == "OPEN_AT_END"]
    real = [t for t in trades if t["exit_reason"] not in
            (None, "OPEN_AT_END")]
    # sansürlü ve gerçek çıkışlar AYRI; ikisi de etiketli
    assert censored or real
    for t in censored:
        for f in ("net_pnl", "gross_pnl_ref", "slippage_cost",
                  "commission_cost", "funding_cost", "ledger_realized",
                  "exit_fill_px"):
            assert t[f] is None, f"sansürlü işlemde {f} NULL olmalı"
        assert t["unrealized_pnl_mark"] is not None
        assert t["exit_ref_px"] is not None   # son-bar kapanış REFERANSI
        assert t["mfe_pct"] is not None or t["mae_pct"] is not None
    # defterde pozisyonlar AÇIK kalır (close_position ÇAĞRILMADI)
    open_pos = eng.sim.rm.open_positions()
    assert len(open_pos) == len(censored), \
        "defterdeki açık pozisyon sayısı sansürlü işlem sayısıyla eşit olmalı"
    # muhasebe ayrımı: gerçekleşmiş toplam NET yalnız gerçek çıkışlardan
    acc = trade_accounting(eng.store, eng.run_id)
    assert acc["censored_open_at_end"]["n"] == len(censored)
    assert acc["realized_total_net_pnl"] == round(
        sum(t["net_pnl"] for t in real), 6) if real else \
        acc["realized_total_net_pnl"] == 0.0


def test_22_mirror_pair_accounting(shadow_env):
    """Görev 11.1 düzeltmesi A — yön-çifti AYNASI dürüst raporlanır:
    karşıolgusal gözlemler bağımsız işlem SAYILMAZ; tam çiftlerde
    net(LONG)+net(SHORT) = −2×maliyet mekanik kimliği DOĞRULANIR."""
    eng, sdb, _rec = shadow_env
    hmd = eng.data
    OutcomeMeasurer(
        sdb, price_at=lambda s, t: hmd.close_asof(s, t, None),
        last_bar_ts_fn=lambda: hmd.grid[610]).update()
    m = shadow_metrics(sdb, "4h", min_samples=5)
    ind = m["independence"]
    # her sembol-barda İKİ yön kaydedilir → bağımsız birim sinyalin yarısı
    assert ind["n_signals"] == m["n_realized"]
    assert 0 < ind["n_unique_symbol_bars"] <= ind["n_signals"]
    assert ind["n_symbols"] <= ind["n_unique_symbol_bars"]
    assert "bağımsız işlem gibi SAYILMAZ" in ind["note"]
    # ayna kimliği: tam çiftlerde mekanik değer birebir doğrulanır
    mp = m["mirror_pair_check"]
    assert mp["complete_pairs"] > 0
    assert mp["verified"] is True
    exp = m["cost_per_signal_pct"]
    per_cost = (exp["commission_est"] + exp["spread_slippage_est"]
                + exp["funding_est"])
    assert abs(mp["mean_net_long_plus_net_short"]
               - (-2.0 * per_cost)) < 1e-6
    # seçilen/reddedilen ayrı raporlanır
    assert "rejected_net_expectancy_pct" in m
    assert m["n_selected"] + m["n_rejected"] <= m["n_realized"]
    # pooled metriklerin ayna artefaktı olduğu açıkça etiketlenir
    assert "yön-çifti aynası" in m["pooled_metrics_note"]
    # maliyetler SENARYO — ölçülmüş DEĞİL
    assert m["measured_costs"] is None
    assert "ölçülmüş DEĞİL" in m["cost_basis"]


def test_23_outcome_accounting(shadow_env):
    """Görev 11.1 düzeltmesi C — ufuk kayıt mutabakatı: her sinyal ×
    4 ufuk = tam satır sayısı; pass'lar arası PENDING geçişi sayımı
    BOZMAZ; kümülatif REALIZED doğru raporlanır."""
    eng, sdb, _rec = shadow_env
    hmd = eng.data
    OutcomeMeasurer(
        sdb, price_at=lambda s, t: hmd.close_asof(s, t, None),
        last_bar_ts_fn=lambda: hmd.grid[610]).update()
    acc = outcome_accounting(sdb)
    n_sig = acc["n_signals"]
    assert n_sig > 0
    assert acc["horizons"] == ["24h", "30d", "4h", "7d"]
    assert acc["actual_outcome_rows"] == n_sig * 4
    assert acc["accounting_complete"] is True
    for hz in ("4h", "24h", "7d", "30d"):
        ph = acc["per_horizon"][hz]
        assert ph["total"] == n_sig
        assert ph["complete"] is True
        # kümülatif değişmez: realized+unavailable+pending = toplam
        assert (ph.get("REALIZED", 0) + ph.get("UNAVAILABLE", 0)
                + ph.get("PENDING", 0)) == ph["total"]
    # pass'lar arası birikim notu taşınır (24.800+29.424=54.224 dersi)
    assert "KÜMÜLATİF" in acc["note"]


def test_24_audit_recompute(shadow_env):
    """Görev 11.1 düzeltmesi D — bağımsız yeniden hesaplama: kayıtlı
    REALIZED değerler ham fiyat yolundan yeniden üretilir; temiz DB'de
    uyuşmazlık YOK, bozan DEĞİŞİKLİK yakalanır."""
    eng, sdb, _rec = shadow_env
    hmd = eng.data
    price_at = lambda s, t: hmd.close_asof(s, t, None)
    OutcomeMeasurer(
        sdb, price_at=price_at,
        last_bar_ts_fn=lambda: hmd.grid[610]).update()
    r = audit_recompute(sdb, price_at)
    assert r["rows_examined"] > 0
    assert r["recomputed"] == r["rows_examined"]
    assert r["unverifiable"] == 0
    assert r["clean"] is True and r["mismatch_count"] == 0
    # bozulma enjeksiyonu: tek net değeri değiştir → yakalanmalı
    row = sdb.db.execute(
        "SELECT shadow_id, horizon FROM shadow_outcomes WHERE"
        " status='REALIZED' LIMIT 1").fetchone()
    with sdb.db:
        sdb.db.execute(
            "UPDATE shadow_outcomes SET net_return_pct="
            " net_return_pct + 0.5 WHERE shadow_id=? AND horizon=?",
            row)
    r2 = audit_recompute(sdb, price_at)
    assert r2["clean"] is False
    assert r2["mismatch_count"] >= 1
    bad = [m for m in r2["mismatches"] if m["field"] == "net_return_pct"]
    assert bad and bad[0]["shadow_id"] == row[0]
    assert abs(bad[0]["stored"] - bad[0]["recomputed"] - 0.5) < 1e-9


def test_25_idempotent_remeasurement(shadow_env):
    """Tekrar çalıştırma: update() ikinci koşumda HİÇBİR değeri/hesabı
    değiştirmez (idempotent ölçüm)."""
    eng, sdb, _rec = shadow_env
    hmd = eng.data
    price_at = lambda s, t: hmd.close_asof(s, t, None)
    OutcomeMeasurer(
        sdb, price_at=price_at,
        last_bar_ts_fn=lambda: hmd.grid[610]).update()
    before = sdb.db.execute(
        "SELECT shadow_id, horizon, status, reference_price,"
        " realized_price, direction_signed_return_pct, net_return_pct,"
        " mfe_pct, mae_pct FROM shadow_outcomes ORDER BY shadow_id,"
        " horizon").fetchall()
    out = OutcomeMeasurer(
        sdb, price_at=price_at,
        last_bar_ts_fn=lambda: hmd.grid[610]).update()
    assert out["realized"] == 0           # yeni realize YOK
    after = sdb.db.execute(
        "SELECT shadow_id, horizon, status, reference_price,"
        " realized_price, direction_signed_return_pct, net_return_pct,"
        " mfe_pct, mae_pct FROM shadow_outcomes ORDER BY shadow_id,"
        " horizon").fetchall()
    assert before == after


def test_26_trade_accounting_cost_labels(std_run):
    """Maliyet dürüstlüğü: gross/net AYRI; maliyetler SENARYO etiketli;
    ölçülmüş maliyet alanı None (uydurma YOK); sansürlü işlemler
    gerçekleşmiş PnL toplamına KARIŞMAZ."""
    eng = std_run
    acc = trade_accounting(eng.store, eng.run_id)
    assert "SENARYO" in acc["cost_basis"] and "ölçülmüş DEĞİL" in \
        acc["cost_basis"]
    assert acc["measured_costs"] is None
    for reason, v in acc["realized_exits"].items():
        assert reason != "OPEN_AT_END"
        assert v["gross_pnl_ref"] is not None and v["net_pnl"] is not None
        assert v["commission_cost_scenario"] is not None
    cens = acc["censored_open_at_end"]
    assert cens["n"] >= 0
    if cens["n"]:
        assert cens["unrealized_pnl_mark_gross_no_costs"] is not None
        assert "gerçekleşmiş PnL DEĞİL" in cens["note"]


def test_27_replay_source_isolation():
    """Görev 11.1 düzeltmesi E — replay emir YETKİSİNE sahip olmamalı:
    canary_live YALNIZ statik sıralama anahtarı için import edilir
    (sınıf ÖRNEKLENMEZ); borsa istemcisi/ bağlantısı YOKTUR."""
    repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    with open(os.path.join(repo, "brain_replay.py")) as f:
        src = f.read()
    assert "LiveCanary._brain_candidate_order_key" in src  # statik kullanım
    assert "LiveCanary(" not in src          # ÖRNEKLEME YOK
    assert "canary_exchange" not in src      # borsa istemcisi YOK
    assert "place_order" not in src and "create_order" not in src
    # shadow tarafı (test_15'e ek): ölçüm/rapor fonksiyonları da emir
    # yetkisi taşımaz (docstring'deki 'YOKTUR' bahsi tarama dışı —
    # yalnız İÇERME/import düzeyi taranır)
    with open(os.path.join(repo, "brain_shadow.py")) as f:
        src_s = f.read()
    for forbidden in ("import requests", "import canary_exchange",
                      "from canary_exchange", "place_order",
                      "create_order", "submit_order"):
        assert forbidden not in src_s
