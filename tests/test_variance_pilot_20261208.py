"""tests/test_variance_pilot_20261208.py — TALİMAT F §3: varyans-only
pilot birim testleri.

Neden bu test var: pilot ön-kaydı (variance_pilot_preregistration_
20261208.md) koşumdan ÖNCE donduruldu. Bu testler (a) istatistik
çekirdeğinin doğruluğunu, (b) episode segmentasyonunun §2 modülüyle
birebirliğini, (c) YASAKLI metriklerin (ortalama getiri, isabet oranı,
Sharpe, kâr toplamı) çıktıda YER ALMADIĞINI kanıtlar (talimat §3).

Sentetik veri — ağ/gerçek borsa/gerçek DB YOK; deterministik.
"""
import json
import math
import os
import random
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_research.random_entry.candidate_episodes_20261208 import (  # noqa: E402
    BAR_MS,
    build_episodes,
)
from canary_research.random_entry.variance_pilot_20261208 import (  # noqa: E402
    acf,
    bartlett_test_homogeneity,
    bootstrap_variance_ci,
    chi2_crit_approx,
    episode_segments,
    ess_newey_west,
    icc_one_way,
    ljung_box_q,
    load_trade_returns,
    main,
    mad_scale,
    sample_variance,
    _normal_quantile,
)

# §3 — çıktı anahtarlarında YASAK alt diziler (getiri konumu ve
# performans metrikleri)
FORBIDDEN_KEY_TOKENS = ("mean_return", "avg_return", "win", "sharpe",
                        "profit", "pnl", "sum_return", "total_net")


class TestStatisticsCore(unittest.TestCase):
    """İstatistik çekirdeği doğruluğu."""

    def test_sample_variance_known(self):
        self.assertAlmostEqual(sample_variance([1.0, 2.0, 3.0]), 1.0)
        self.assertAlmostEqual(sample_variance([2.0, 4.0]), 2.0)
        self.assertIsNone(sample_variance([1.0]))

    def test_mad_scale_known(self):
        # 1..5: medyan 3, |dev| = 2,1,0,1,2 → MAD=1 → 1.4826
        self.assertAlmostEqual(mad_scale([1, 2, 3, 4, 5]), 1.4826)

    def test_acf_white_noise_near_zero(self):
        # tohumlu sözde-rastgele seri → lag-1 ACF küçük
        rng = random.Random(7)
        xs = [rng.random() for _ in range(500)]
        self.assertLess(abs(acf(xs, 1)), 0.15)

    def test_acf_alternating_series(self):
        xs = [1.0, -1.0] * 50
        # kenar etkisiyle −(n−1)/n; n=100 → −0,99
        self.assertAlmostEqual(acf(xs, 1), -1.0, delta=0.02)

    def test_ljung_box_white_noise_small(self):
        rng = random.Random(11)
        xs = [rng.random() - 0.5 for _ in range(500)]
        q = ljung_box_q(xs, 10)
        self.assertLess(q, chi2_crit_approx(10, 0.05))

    def test_normal_quantile_known(self):
        self.assertAlmostEqual(_normal_quantile(0.975), 1.95996, places=4)
        self.assertAlmostEqual(_normal_quantile(0.5), 0.0, places=6)

    def test_chi2_crit_approx_close(self):
        # χ²(10, 0.05) = 18.307; Wilson-Hilferty yaklaşımı ~%1 içinde
        self.assertAlmostEqual(chi2_crit_approx(10, 0.05), 18.307,
                               delta=0.4)

    def test_bootstrap_deterministic(self):
        xs = [float(i % 7) for i in range(50)]
        a = bootstrap_variance_ci(xs, 5)
        b = bootstrap_variance_ci(xs, 5)
        self.assertEqual(a, b)

    def test_bootstrap_block_length_changes_ci(self):
        # AR(1) bağımlı seride blok uzunluğu CI'ı kaydırır (duyarlılık)
        rng = random.Random(19)
        xs = []
        x = 0.0
        for _ in range(200):
            x = 0.8 * x + (rng.random() - 0.5)
            xs.append(x)
        ci1 = bootstrap_variance_ci(xs, 1)
        ci20 = bootstrap_variance_ci(xs, 20)
        self.assertNotEqual(ci1, ci20)

    def test_ess_white_noise_close_to_n(self):
        rng = random.Random(13)
        xs = [rng.random() - 0.5 for _ in range(400)]
        ess = ess_newey_west(xs, 10)
        self.assertGreater(ess, 0.7 * 400)

    def test_ess_ar1_less_than_n(self):
        rng = random.Random(17)
        xs = []
        x = 0.0
        for _ in range(400):
            x = 0.7 * x + (rng.random() - 0.5)
            xs.append(x)
        ess = ess_newey_west(xs, 10)
        self.assertLess(ess, 0.5 * 400)

    def test_icc_high_for_clustered(self):
        groups = {"a": [1.0, 1.1, 0.9, 1.0], "b": [5.0, 5.1, 4.9, 5.0]}
        self.assertGreater(icc_one_way(groups), 0.9)

    def test_icc_low_for_mixed(self):
        groups = {"a": [1.0, 5.0], "b": [5.0, 1.0]}
        self.assertLess(icc_one_way(groups), 0.0)

    def test_bartlett_homogeneity_detects_difference(self):
        groups = {"a": [1.0, 1.1, 0.9, 1.05, 0.95],
                  "b": [1.0, 3.0, -1.0, 2.5, -0.5]}
        res = bartlett_test_homogeneity(groups)
        self.assertGreater(res["statistic"], res["crit_050"])

    def test_bartlett_homogeneity_equal_vars_pass(self):
        rng = random.Random(23)
        xs = [rng.random() for _ in range(30)]
        groups = {"a": xs[:15], "b": xs[15:]}
        res = bartlett_test_homogeneity(groups)
        self.assertLess(res["statistic"], res["crit_050"])


class TestEpisodeSegments(unittest.TestCase):
    """§2 modülüyle birebirlik."""

    def _inputs(self):
        bars = [BAR_MS * 10, BAR_MS * 11, BAR_MS * 12]
        cands = [("AAA", 1, b, f"d{b}", 50 + i)
                 for i, b in enumerate(bars)]
        cands.append(("BBB", -1, BAR_MS * 10, "e", 60))
        attempts = {f"d{b}": ("REJECTED", "pozisyon sınırı: x")
                    for b in bars}
        attempts["d" + str(BAR_MS * 10)] = ("FILLED", None)
        attempts["e"] = ("REJECTED", "SAME_SYMBOL_OPEN")
        exits = {"d" + str(BAR_MS * 10): BAR_MS * 11}
        return cands, attempts, exits

    def test_segments_match_build_episodes(self):
        cands, attempts, exits = self._inputs()
        grid_end = BAR_MS * 100
        eps_a = build_episodes(cands, attempts, exits, grid_end, {}, {})
        eps_b = episode_segments(cands, attempts, exits, grid_end, {}, {})
        self.assertEqual(len(eps_a), len(eps_b))
        for a, b in zip(eps_a, eps_b):
            self.assertEqual(a["start_bar"], b["start_bar"])
            self.assertEqual(a["end_bar"], b["end_bar"])
            self.assertEqual(a["close_reason"], b["close_reason"])
            self.assertEqual(a["symbol"], b["symbol"])

    def test_segments_carry_decision_ids(self):
        cands, attempts, exits = self._inputs()
        eps = episode_segments(cands, attempts, exits, BAR_MS * 100,
                               {}, {})
        all_ids = [did for e in eps for did in e["decision_ids"]]
        self.assertEqual(sorted(all_ids),
                         sorted([c[3] for c in cands]))


class TestTradeReturns(unittest.TestCase):
    """Sonuç değişkeni ve sansürlü hariç tutma."""

    def _db(self, path):
        conn = sqlite3.connect(path)
        conn.execute(
            "CREATE TABLE replay_trades (run_id INTEGER, decision_id"
            " TEXT, symbol TEXT, direction INTEGER, cycle_id INTEGER,"
            " entry_bar_ts INTEGER, exit_bar_ts INTEGER, exit_reason"
            " TEXT, net_pnl REAL, notional REAL, k3_partial INTEGER)")
        conn.execute(
            "INSERT INTO replay_trades VALUES"
            " (1,'a','AAA',1,1,?,?,'SL_EXIT', 2.0, 100.0, 1)",
            (BAR_MS * 10, BAR_MS * 20))
        conn.execute(
            "INSERT INTO replay_trades VALUES (1,'b','BBB',1,1,?,?,'"
            "QUALITY_TARGET_FLIP_EXIT', -1.5, 50.0, 0)",
            (BAR_MS * 12, BAR_MS * 15))
        conn.execute(
            "INSERT INTO replay_trades VALUES (1,'c','CCC',1,1,?,?,"
            "'OPEN_AT_END', NULL, 40.0, 0)",
            (BAR_MS * 13, BAR_MS * 999))
        conn.commit()
        conn.close()

    def test_load_trade_returns(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "t.db")
            self._db(path)
            conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
            trades, censored = load_trade_returns(conn, 1)
            conn.close()
            self.assertEqual(len(trades), 2)
            self.assertEqual(censored, 1)
            by_id = {t[0]: t for t in trades}
            self.assertAlmostEqual(by_id["a"][5], 2.0)      # 2/100*100
            self.assertAlmostEqual(by_id["b"][5], -3.0)     # -1.5/50*100

    def test_invalid_notional_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "t.db")
            conn = sqlite3.connect(path)
            conn.execute(
                "CREATE TABLE replay_trades (run_id INTEGER, decision_id"
                " TEXT, symbol TEXT, direction INTEGER, cycle_id INTEGER,"
                " entry_bar_ts INTEGER, exit_bar_ts INTEGER, exit_reason"
                " TEXT, net_pnl REAL, notional REAL, k3_partial INTEGER)")
            conn.execute(
                "INSERT INTO replay_trades VALUES (1,'a','AAA',1,1,?,?,'"
                "SL_EXIT', 1.0, 0.0, 0)", (BAR_MS * 10, BAR_MS * 20))
            conn.commit()
            with self.assertRaises(SystemExit):
                load_trade_returns(conn, 1)
            conn.close()

    def test_closed_trade_with_null_net_fails_closed(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "t.db")
            conn = sqlite3.connect(path)
            conn.execute(
                "CREATE TABLE replay_trades (run_id INTEGER, decision_id"
                " TEXT, symbol TEXT, direction INTEGER, cycle_id INTEGER,"
                " entry_bar_ts INTEGER, exit_bar_ts INTEGER, exit_reason"
                " TEXT, net_pnl REAL, notional REAL, k3_partial INTEGER)")
            # kapalı işlem ama net alan boş → veri tutarsızlığı
            conn.execute(
                "INSERT INTO replay_trades VALUES (1,'a','AAA',1,1,?,?,'"
                "SL_EXIT', NULL, 10.0, 0)", (BAR_MS * 10, BAR_MS * 20))
            conn.commit()
            with self.assertRaises(SystemExit):
                load_trade_returns(conn, 1)
            conn.close()


class TestCliEndToEnd(unittest.TestCase):
    """CLI uçtan uca + YASAKLI metrik taraması."""

    def _make_db(self, path):
        conn = sqlite3.connect(path)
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
            " TEXT, net_pnl REAL, notional REAL, k3_partial INTEGER)")
        # 6 kapalı işlem-episode: 2 sembol, ardışık barlar
        vals = [3.0, -1.0, 2.0, -2.5, 1.5, 0.5]
        for i, v in enumerate(vals):
            bar = BAR_MS * (10 + 2 * i)
            did = f"BR{bar}:S{i % 2}:1"
            ts = bar + BAR_MS + 60_000
            result = "REJECTED"
            reason = "pozisyon sınırı: x"
            if i % 2 == 0:
                result, reason = "FILLED", None
            conn.execute(
                "INSERT INTO prediction_records (cycle_id, ts, symbol,"
                " direction, decision, record_json) VALUES (?,?,?,?,"
                "'CANDIDATE','{}')", (100 + i, ts, f"S{i % 2}", 1))
            conn.execute(
                "INSERT INTO replay_decision_ts VALUES (1,?,?,?,?,?)",
                (did, f"S{i % 2}", 100 + i, bar, ts))
            conn.execute(
                "INSERT INTO replay_entry_attempts VALUES (1,?,?,?,?,?,0,"
                "?,?,?)", (did, 100 + i, bar, f"S{i % 2}", 1, result,
                           reason, 10.0))
            if i % 2 == 0:
                conn.execute(
                    "INSERT INTO replay_trades (run_id, decision_id,"
                    " symbol, direction, cycle_id, entry_bar_ts,"
                    " exit_bar_ts, exit_reason, net_pnl, notional,"
                    " k3_partial) VALUES (1,?,?,1,?,?,?,?,?,?,1)",
                    (did, f"S{i % 2}", 100 + i, bar, bar + BAR_MS,
                     "SL_EXIT", v / 100.0 * 10.0, 10.0))
        conn.commit()
        conn.close()

    def _walk_keys(self, obj):
        if isinstance(obj, dict):
            for k, v in obj.items():
                yield k
                yield from self._walk_keys(v)
        elif isinstance(obj, list):
            for v in obj:
                yield from self._walk_keys(v)

    def test_cli_run_and_forbidden_key_scan(self):
        with tempfile.TemporaryDirectory() as td:
            path = os.path.join(td, "combo.db")
            self._make_db(path)
            out = os.path.join(td, "report.json")
            rc = main(["--brain-db", path, "--results-db", path,
                       "--run-id", "1", "--out", out])
            self.assertEqual(rc, 0)
            with open(out, encoding="utf-8") as fh:
                rep = json.load(fh)
            # YASAKLI metrik anahtarı YOK (talimat §3)
            bad = [k for k in self._walk_keys(rep)
                   if any(tok in k.lower()
                          for tok in FORBIDDEN_KEY_TOKENS)]
            self.assertEqual(bad, [], f"yasaklı anahtarlar: {bad}")
            # 3 kapalı işlem (3 FILLED), sansürlü 0
            self.assertEqual(
                rep["returns_series"]["n_closed_trade_episodes"], 3)
            self.assertEqual(rep["meta"]["n_censored_excluded"], 0)
            self.assertIsNotNone(
                rep["returns_series"]["variance_pct2"])
            self.assertAlmostEqual(
                rep["sigma_old_vs_new_separate"]["sigma_old_frozen"]
                ["value_pct"], 16.737)
            # deterministik: aynı girdi → aynı çıktı
            out2 = os.path.join(td, "report2.json")
            main(["--brain-db", path, "--results-db", path,
                  "--run-id", "1", "--out", out2])
            with open(out2, encoding="utf-8") as fh:
                self.assertEqual(json.load(fh), rep)


if __name__ == "__main__":
    unittest.main()
