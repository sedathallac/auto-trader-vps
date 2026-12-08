"""tests/test_candidate_episodes_20261208.py — TALİMAT F §2: Candidate
Episode kuralları (ön-kayıt R1-R9) birim testleri.

Neden bu test var: episode kuralları sayım koşumundan ÖNCE donduruldu
(research_intelligence/episode_rules_preregistration_20261208.md).
Bu testler kuralların uygulamasının ön-kayıtla BİREBİR olduğunu ve
yasaklı metriklerin (getiri/kâr — talimat §2) modül kaynağında
bulunmadığını kanıtlar.

Kapsanan kurallar:
  R1-R3 ardışık aynı-yön aday dizisi (birleştirme/uzatma)
  R4a DIRECTION_CHANGE / R4b GATE_CLOSE kapanışları
  R5 ABSENT / R5b GRID_END kapanışları
  R6 exit-split (b_x adayı eski segmentte; sonraki aday yeni episode;
     run sonrası çıkış → bölme yok; sansürlü çıkış → bölme yok)
  R7 tekrar dedup (aday sayısı − episode sayısı)
  R8 kapasite ayrımı (CAPACITY_BLOCKED silinmez; OTHER_BLOCKED tanımlı)
  §9 kaynak taraması: yasaklı tanımlayıcılar modülde YOK
  §10 kendi-kendini kontrol (bar uzlaşısı / deneme birebirliği /
     maksimallik) fail-closed

Sentetik veri — ağ/gerçek borsa/gerçek DB YOK; deterministik.
"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_research.random_entry.candidate_episodes_20261208 import (  # noqa: E402
    BAR_MS,
    build_episodes,
    build_runs,
    close_reason,
    derived_bar,
    episode_fill_status,
    is_capacity_reason,
    load_trade_exits,
    main,
    self_check,
    split_run_by_exits,
    summarize,
)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODULE_PATH = os.path.join(
    REPO_ROOT, "canary_research", "random_entry",
    "candidate_episodes_20261208.py")

# §9 — modül kaynağında bulunması YASAK tanımlayıcılar (getiri/kâr
# sütunları ve metrik adları; küçük harf kaynak taraması)
FORBIDDEN_IDENTIFIERS = (
    "net_pnl", "gross_pnl", "_pnl", "ref_px", "fill_px", "mfe", "mae",
    "sharpe", "win_rate", "profit", "ledger_realized", "unrealized",
)


def _cand(symbol, direction, bar, did, cycle_id=1):
    return (symbol, direction, bar, did, cycle_id)


def _attempt(did, result, reason=None):
    return did, (result, reason)


def _mk(symbol, direction, bars, did_prefix, cycle_base=100):
    """Ardışık bar listesinden aday + deneme satırları üret."""
    cands = [_cand(symbol, direction, b, f"{did_prefix}{b}",
                   cycle_base + i)
             for i, b in enumerate(bars)]
    attempts = dict(_attempt(f"{did_prefix}{b}", "REJECTED",
                             "pozisyon sınırı: 2 açık") for b in bars)
    return cands, attempts


class TestBuildRuns(unittest.TestCase):
    """R1-R3: run birleştirme / bölme."""

    def test_consecutive_same_direction_single_run(self):
        bars = [BAR_MS * 10, BAR_MS * 11, BAR_MS * 12]
        runs = build_runs([(b, 1, f"d{b}") for b in bars])
        self.assertEqual(len(runs), 1)
        self.assertEqual(len(runs[0]), 3)

    def test_bar_gap_splits_runs(self):
        bars = [BAR_MS * 10, BAR_MS * 12]
        runs = build_runs([(b, 1, f"d{b}") for b in bars])
        self.assertEqual(len(runs), 2)

    def test_direction_change_splits_runs(self):
        b0, b1 = BAR_MS * 10, BAR_MS * 11
        runs = build_runs([(b0, 1, "a"), (b1, -1, "b")])
        self.assertEqual(len(runs), 2)
        self.assertEqual([r[0][1] for r in runs], [1, -1])


class TestCloseReason(unittest.TestCase):
    """R4-R5: kapanış nedeni sınıflandırması."""

    def test_grid_end(self):
        self.assertEqual(
            close_reason("AAA", 1, BAR_MS * 5, BAR_MS * 5, {}, {}), "GRID_END")

    def test_direction_change(self):
        nxt = BAR_MS * 11
        self.assertEqual(
            close_reason("AAA", 1, BAR_MS * 10, BAR_MS * 20,
                         {"AAA": {nxt}}, {("AAA", nxt): -1}),
            "DIRECTION_CHANGE")

    def test_gate_close_on_rejected_next_bar(self):
        nxt = BAR_MS * 11
        self.assertEqual(
            close_reason("AAA", 1, BAR_MS * 10, BAR_MS * 20,
                         {"AAA": {nxt}}, {}),
            "GATE_CLOSE")

    def test_absent_when_no_record(self):
        self.assertEqual(
            close_reason("AAA", 1, BAR_MS * 10, BAR_MS * 20, {}, {}),
            "ABSENT")

    def test_same_direction_next_bar_fails_closed(self):
        nxt = BAR_MS * 11
        with self.assertRaises(SystemExit):
            close_reason("AAA", 1, BAR_MS * 10, BAR_MS * 20,
                         {"AAA": {nxt}}, {("AAA", nxt): 1})


class TestExitSplit(unittest.TestCase):
    """R6: çıkış bölmeleri."""

    def test_exit_at_candidate_bar_splits_after_it(self):
        b = [BAR_MS * i for i in (10, 11, 12, 13)]
        run = [(x, 1, f"d{x}") for x in b]
        segments = split_run_by_exits(run, [BAR_MS * 11])
        self.assertEqual([len(s) for s in segments], [2, 2])
        # b_x barındaki aday ESKİ segmentte
        self.assertEqual(segments[0][-1][0], BAR_MS * 11)

    def test_exit_between_candidates_splits_before_next(self):
        b = [BAR_MS * 10, BAR_MS * 12]  # arada bar 11 yok
        run = [(x, 1, f"d{x}") for x in b]
        segments = split_run_by_exits(run, [BAR_MS * 11])
        self.assertEqual([len(s) for s in segments], [1, 1])

    def test_exit_after_run_end_no_split(self):
        b = [BAR_MS * 10, BAR_MS * 11]
        run = [(x, 1, f"d{x}") for x in b]
        segments = split_run_by_exits(run, [BAR_MS * 20])
        self.assertEqual(len(segments), 1)

    def test_open_exit_none_never_reaches_split(self):
        # exit NULL → boundaries listesine hiç girmez (çağıran taraf)
        b = [BAR_MS * 10, BAR_MS * 11]
        run = [(x, 1, f"d{x}") for x in b]
        segments = split_run_by_exits(run, [])
        self.assertEqual(len(segments), 1)

    def test_multiple_exits_multiple_splits(self):
        b = [BAR_MS * i for i in (10, 11, 12, 13, 14)]
        run = [(x, 1, f"d{x}") for x in b]
        segments = split_run_by_exits(run, [BAR_MS * 11, BAR_MS * 13])
        self.assertEqual([len(s) for s in segments], [2, 2, 1])


class TestEpisodeBuilding(unittest.TestCase):
    """R1-R8 uçtan uca (saf çekirdek)."""

    GRID_END = BAR_MS * 100

    def _build(self, cands, attempts, exits, eval_bars=None,
               cand_dir_at=None, grid_end=None):
        grid_end = grid_end or self.GRID_END
        return build_episodes(cands, attempts, exits, grid_end,
                              eval_bars or {}, cand_dir_at or {})

    def test_repeat_dedup_single_episode(self):
        cands, attempts = _mk("AAA", 1, [BAR_MS * 10, BAR_MS * 11,
                                         BAR_MS * 12], "d")
        eps = self._build(cands, attempts, {})
        self.assertEqual(len(eps), 1)
        self.assertEqual(eps[0]["n_candidates"], 3)

    def test_exit_split_episode_pair(self):
        bars = [BAR_MS * 10, BAR_MS * 11, BAR_MS * 12, BAR_MS * 13]
        cands, attempts = _mk("AAA", 1, bars, "d")
        attempts["d" + str(BAR_MS * 10)] = ("FILLED", None)
        exits = {"d" + str(BAR_MS * 10): BAR_MS * 11}
        eps = self._build(cands, attempts, exits)
        self.assertEqual(len(eps), 2)
        self.assertEqual(eps[0]["close_reason"], "EXIT_SPLIT")
        self.assertEqual(eps[0]["fill_status"], "FILLED")
        self.assertEqual(eps[1]["close_reason"], "ABSENT")
        self.assertEqual(eps[1]["fill_status"], "CAPACITY_BLOCKED")

    def test_open_at_end_censored_no_split(self):
        bars = [BAR_MS * 10, BAR_MS * 11]
        cands, attempts = _mk("AAA", 1, bars, "d")
        attempts["d" + str(BAR_MS * 10)] = ("FILLED", None)
        exits = {"d" + str(BAR_MS * 10): None}
        eps = self._build(cands, attempts, exits)
        self.assertEqual(len(eps), 1)
        self.assertEqual(eps[0]["fill_status"], "FILLED_CENSORED")

    def test_capacity_blocked_episode_not_deleted(self):
        cands, attempts = _mk("AAA", -1, [BAR_MS * 10], "d")
        eps = self._build(cands, attempts, {})
        self.assertEqual(eps[0]["fill_status"], "CAPACITY_BLOCKED")
        self.assertEqual(eps[0]["n_capacity_rejects"], 1)

    def test_other_blocked_status(self):
        cands, _attempts = _mk("AAA", -1, [BAR_MS * 10], "d")
        attempts = {"d" + str(BAR_MS * 10): ("REJECTED", "FILTRE_X")}
        eps = self._build(cands, attempts, {})
        self.assertEqual(eps[0]["fill_status"], "OTHER_BLOCKED")

    def test_direction_change_between_symbols_independent(self):
        cands_a, att_a = _mk("AAA", 1, [BAR_MS * 10], "a")
        cands_b, att_b = _mk("BBB", -1, [BAR_MS * 10], "b")
        eps = self._build(cands_a + cands_b, {**att_a, **att_b}, {})
        self.assertEqual(len(eps), 2)
        self.assertEqual({e["symbol"] for e in eps}, {"AAA", "BBB"})

    def test_fill_status_unit(self):
        seg = [(BAR_MS * 10, 1, "x"), (BAR_MS * 11, 1, "y")]
        self.assertEqual(
            episode_fill_status(seg, {"x": ("FILLED", None),
                                      "y": ("REJECTED", "SAME_SYMBOL_OPEN")},
                                {"x": BAR_MS * 20}),
            "FILLED")


class TestSummarize(unittest.TestCase):
    """R7-R8 + §8 izinli çıktılar."""

    def _episode(self, **kw):
        base = {"symbol": "AAA", "direction": 1,
                "start_bar": BAR_MS * 10, "end_bar": BAR_MS * 10,
                "n_candidates": 1, "close_reason": "ABSENT",
                "fill_status": "CAPACITY_BLOCKED", "n_capacity_rejects": 1}
        base.update(kw)
        return base

    def test_totals_and_repeats(self):
        eps = [self._episode(), self._episode()]
        rep = summarize(eps, {}, {}, 0, 0, n_candidates=5,
                        first_bar=BAR_MS * 10, grid_end_bar=BAR_MS * 10)
        self.assertEqual(rep["totals"]["n_episodes"], 2)
        self.assertEqual(rep["totals"]["n_repeat_candidates"], 3)

    def test_direction_and_close_reason_groups(self):
        eps = [self._episode(direction=1), self._episode(direction=-1),
               self._episode(close_reason="GRID_END")]
        rep = summarize(eps, {}, {}, 0, 0, n_candidates=3,
                        first_bar=BAR_MS * 10, grid_end_bar=BAR_MS * 10)
        self.assertEqual(rep["episodes_by_direction"], {"LONG": 2, "SHORT": 1})
        self.assertEqual(rep["episodes_by_close_reason"],
                         {"ABSENT": 2, "GRID_END": 1})

    def test_capacity_summary(self):
        eps = [self._episode(), self._episode(n_capacity_rejects=0,
                                              fill_status="OTHER_BLOCKED")]
        attempts = {"x": ("REJECTED", "pozisyon sınırı: 2 açık"),
                    "y": ("REJECTED", "SAME_SYMBOL_OPEN"),
                    "z": ("REJECTED", "FILTRE_X")}
        rep = summarize(eps, attempts, {}, 0, 0, n_candidates=2,
                        first_bar=BAR_MS * 10, grid_end_bar=BAR_MS * 10)
        self.assertEqual(rep["capacity"]["episodes_capacity_blocked"], 1)
        # sınıf sayımları gerçek değerlerle
        self.assertEqual(
            rep["capacity"]["attempt_rejects_by_class"].get(
                "pozisyon sınırı*"), 1)
        self.assertEqual(
            rep["capacity"]["attempt_rejects_by_class"].get(
                "SAME_SYMBOL_OPEN"), 1)
        self.assertEqual(
            rep["capacity"]["attempt_rejects_by_class"].get("other"), 1)


class TestSelfCheck(unittest.TestCase):
    """§10: fail-closed kendi-kendini kontrol."""

    def test_bar_consensus_mismatch_fails(self):
        cands = [_cand("AAA", 1, BAR_MS * 10, "d", 7)]
        with self.assertRaises(SystemExit):
            self_check(cands, {(7, "AAA"): BAR_MS * 11}, {"d": ("REJECTED",
                                                                None)})

    def test_attempt_bijection_fails(self):
        cands = [_cand("AAA", 1, BAR_MS * 10, "d", 7)]
        with self.assertRaises(SystemExit):
            self_check(cands, {(7, "AAA"): BAR_MS * 10}, {})

    def test_clean_pass(self):
        cands = [_cand("AAA", 1, BAR_MS * 10, "d", 7)]
        self.assertTrue(self_check(
            cands, {(7, "AAA"): BAR_MS * 10}, {"d": ("REJECTED", None)}))


class TestGuards(unittest.TestCase):
    """§9 kaynak taraması + yardımcılar."""

    def test_load_trade_exits_censored_encoding(self):
        """Sansürlü kodlaması: OPEN_AT_END + grid-sonuna taranmış
        exit_bar_ts → None (bölme yok; 2026-12-08 düzeltmesi)."""
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "t.db")
            conn = sqlite3.connect(path)
            conn.execute(
                "CREATE TABLE replay_trades (run_id INTEGER, decision_id"
                " TEXT, exit_bar_ts INTEGER, exit_reason TEXT)")
            conn.execute(
                "INSERT INTO replay_trades VALUES (1,'a',?,'SL_EXIT')",
                (BAR_MS * 20,))
            conn.execute(
                "INSERT INTO replay_trades VALUES (1,'b',?,"
                "'OPEN_AT_END')", (BAR_MS * 999,))
            conn.commit()
            out = load_trade_exits(conn, 1)
            conn.close()
            self.assertEqual(out["a"], BAR_MS * 20)
            self.assertIsNone(out["b"])

    def test_module_source_has_no_forbidden_identifiers(self):
        with open(MODULE_PATH, encoding="utf-8") as fh:
            src = fh.read().lower()
        found = [tok for tok in FORBIDDEN_IDENTIFIERS if tok in src]
        self.assertEqual(found, [],
                         f"yasaklı tanımlayıcılar modülde: {found}")

    def test_is_capacity_reason(self):
        self.assertTrue(is_capacity_reason("pozisyon sınırı: 2 açık"))
        self.assertTrue(is_capacity_reason("toplam notional 123 > 100"))
        self.assertTrue(is_capacity_reason("SAME_SYMBOL_OPEN"))
        self.assertTrue(is_capacity_reason("SAME_SYMBOL_FLAT_WAIT"))
        self.assertFalse(is_capacity_reason("FILTRE_X"))
        self.assertFalse(is_capacity_reason(None))

    def test_derived_bar_consensus(self):
        # ts, bar açılışından sonra bir karar anı → türetilmiş bar = bar
        bar = BAR_MS * 10
        self.assertEqual(derived_bar(bar + BAR_MS + 60_000), bar)
        self.assertEqual(derived_bar(bar + 2 * BAR_MS - 1), bar)


class TestCliEndToEnd(unittest.TestCase):
    """CLI uçtan uca (sentetik sqlite DB'ler)."""

    def _make_dbs(self, td):
        brain = os.path.join(td, "brain.db")
        results = os.path.join(td, "results.db")
        conn = sqlite3.connect(brain)
        conn.execute(
            "CREATE TABLE prediction_records (id INTEGER PRIMARY KEY,"
            " cycle_id INTEGER, ts INTEGER, symbol TEXT, direction"
            " INTEGER, decision TEXT, record_json TEXT)")
        conn.execute(
            "CREATE TABLE replay_decision_ts (run_id INTEGER,"
            " decision_id TEXT, symbol TEXT, cycle_id INTEGER, bar_ts"
            " INTEGER, decision_now_ms INTEGER)")
        conn.execute(
            "CREATE TABLE replay_entry_attempts (run_id INTEGER,"
            " decision_id TEXT, cycle_id INTEGER, bar_ts INTEGER,"
            " symbol TEXT, direction INTEGER, candidate_rank INTEGER,"
            " result TEXT, reject_reason TEXT, notional REAL)")
        conn.execute(
            "CREATE TABLE replay_trades (run_id INTEGER, decision_id"
            " TEXT, symbol TEXT, direction INTEGER, cycle_id INTEGER,"
            " entry_bar_ts INTEGER, exit_bar_ts INTEGER, exit_reason"
            " TEXT)")
        # AAA: 3 ardışık aday; ilki FILLED, exit 2. barda → EXIT_SPLIT
        bars = [BAR_MS * 10, BAR_MS * 11, BAR_MS * 12]
        for i, bar in enumerate(bars):
            did = f"BR{bar}:AAA:1"
            ts = bar + BAR_MS + 60_000
            result = "FILLED" if i == 0 else "REJECTED"
            reason = None if i == 0 else "SAME_SYMBOL_OPEN"
            conn.execute(
                "INSERT INTO prediction_records (cycle_id, ts, symbol,"
                " direction, decision, record_json) VALUES (?,?,?,?,?,?)",
                (50 + i, ts, "AAA", 1, "CANDIDATE", "{}"))
            conn.execute(
                "INSERT INTO replay_decision_ts (run_id, decision_id,"
                " symbol, cycle_id, bar_ts, decision_now_ms)"
                " VALUES (1,?,?,?,?,?)",
                (did, "AAA", 50 + i, bar, ts))
            conn.execute(
                "INSERT INTO replay_entry_attempts (run_id, decision_id,"
                " cycle_id, bar_ts, symbol, direction, candidate_rank,"
                " result, reject_reason, notional)"
                " VALUES (1,?,?,?,?,?,0,?,?,?)",
                (did, 50 + i, bar, "AAA", 1, result, reason, 10.0))
        conn.execute(
            "INSERT INTO replay_trades (run_id, decision_id, symbol,"
            " direction, cycle_id, entry_bar_ts, exit_bar_ts, exit_reason)"
            " VALUES (1,?,'AAA',1,50,?,?,'SL_EXIT')",
            (f"BR{bars[0]}:AAA:1", bars[0], bars[1]))
        # BBB: kapasite-engelli tek aday episode
        bar = BAR_MS * 10
        did = f"BR{bar}:BBB:-1"
        conn.execute(
            "INSERT INTO prediction_records (cycle_id, ts, symbol,"
            " direction, decision, record_json) VALUES (?,?,?,?,?,?)",
            (60, bar + BAR_MS + 60_000, "BBB", -1, "CANDIDATE", "{}"))
        conn.execute(
            "INSERT INTO replay_decision_ts (run_id, decision_id,"
            " symbol, cycle_id, bar_ts, decision_now_ms)"
            " VALUES (1,?,?,?,?,?)",
            (did, "BBB", 60, bar, bar + BAR_MS + 60_000))
        conn.execute(
            "INSERT INTO replay_entry_attempts (run_id, decision_id,"
            " cycle_id, bar_ts, symbol, direction, candidate_rank,"
            " result, reject_reason, notional)"
            " VALUES (1,?,?,?,?,?,0,?,?,?)",
            (did, 60, bar, "BBB", -1, "REJECTED",
             "pozisyon sınırı: 2 açık", 10.0))
        # CCC: beyin kapısında elenen aday (REJECTED kayıt)
        conn.execute(
            "INSERT INTO prediction_records (cycle_id, ts, symbol,"
            " direction, decision, record_json) VALUES (?,?,?,?,?,?)",
            (61, BAR_MS * 30 + BAR_MS + 60_000, "CCC", 1, "REJECTED",
             json.dumps({"rejection_reasons":
                         ["BR_QUALITY_BELOW_THRESHOLD: score 60 < 66"]})))
        conn.commit()
        conn.close()
        return brain, results

    def test_cli_run(self):
        with tempfile.TemporaryDirectory() as td:
            brain, _results = self._make_dbs(td)
            out = os.path.join(td, "report.json")
            rc = main(["--brain-db", brain, "--results-db", brain,
                       "--run-id", "1", "--out", out])
            self.assertEqual(rc, 0)
            with open(out, encoding="utf-8") as fh:
                rep = json.load(fh)
            self.assertEqual(rep["totals"]["n_candidates"], 4)
            # AAA → EXIT_SPLIT + devam segmenti; BBB → 1 → toplam 3
            self.assertEqual(rep["totals"]["n_episodes"], 3)
            self.assertEqual(rep["totals"]["n_repeat_candidates"], 1)
            # AAA devam segmenti (SAME_SYMBOL_OPEN) + BBB → 2
            self.assertEqual(rep["episodes_by_fill_status"].get(
                "CAPACITY_BLOCKED"), 2)
            self.assertEqual(rep["episodes_by_close_reason"].get(
                "EXIT_SPLIT"), 1)
            self.assertEqual(
                rep["gate_eliminated_candidates"]["by_reason_prefix"].get(
                    "BR_QUALITY_BELOW_THRESHOLD"), 1)
            self.assertEqual(
                rep["capacity"]["attempt_rejects_by_class"].get(
                    "pozisyon sınırı*"), 1)


if __name__ == "__main__":
    unittest.main()
