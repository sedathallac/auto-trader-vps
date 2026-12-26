"""2026-12-26 fee-ledger reconciliation regression tests (isolated, no prod DB)."""
import unittest

# Exchange-truth / DB evidence from 2026-12-25/26 read-only forensic snapshot.
# (pos, symbol, direction, entry_fee_ex, exit_fee_ex, funding, realized,
#  db_fee_total, is_closed)
ROWS = [
    (1, "ENAUSDT", -1, 0.00988, 0.00992, 0.00000, -0.09250, 0.00992, True),
    (2, "1000BONKUSDT", -1, 0.01259, 0.01234, -0.00310, 0.50534, 0.01234, True),
    (3, "1000SHIBUSDT", -1, 0.01795, 0.01818, 0.00333, -0.46032, 0.01818, True),
    (4, "AAVEUSDT", -1, 0.01375, 0.01439, 0.01510, -1.27500, 0.01439, True),
    (5, "PENGUUSDT", -1, 0.01008, 0.00994, 0.00276, 0.27549, 0.02002, True),
    (6, "VIRTUALUSDT", -1, 0.00965, 0.00948, 0.00318, 0.32660, 0.01913, True),
    (7, "ETHFIUSDT", -1, 0.01145, 0.01143, 0.00686, 0.04508, 0.02288, True),
    (8, "ONDOUSDT", -1, 0.00777, 0.00790, -0.00338, -0.26208, 0.01567, True),
    (9, "ZROUSDT", -1, 0.00830, 0.00833, 0.00028, -0.07074, 0.01663, True),
    (10, "ONDOUSDT", -1, 0.01243, 0.01243, -0.00053, 0.00000, 0.02485, True),
    (11, "ASTERUSDT", -1, 0.01177, 0.01227, 0.01566, -0.99200, 0.02404, True),
    (12, "AKEUSDT", -1, 0.00342, 0.00335, 0.00373, 0.14114, 0.00677, True),
    (13, "SOONUSDT", -1, 0.01298, 0.01272, 0.00257, 0.52360, 0.02570, True),
    (14, "NEARUSDT", -1, 0.00450, 0.00463, 0.00710, -0.25200, 0.00913, True),
    (15, "RIVERUSDT", 1, 0.00428, 0.00465, -0.01761, 0.73215, 0.00893, True),
    (16, "VVVUSDT", 1, 0.01023, 0.00000, -0.01192, 0.00000, 0.01023, False),
    (17, "AIOTUSDT", -1, 0.00956, 0.00000, 0.00024, 0.00000, 0.00956, False),
]


def ex_net(r):
    return r[6] - (r[3] + r[4]) + r[5]


def db_net(r):
    return r[6] - r[7] + r[5]


class FeeLedgerReconciliation(unittest.TestCase):
    def test_closed_exchange_total(self):
        self.assertAlmostEqual(
            sum(ex_net(r) for r in ROWS if r[8]), -1.122071, places=4)

    def test_all_time_exchange_total(self):
        self.assertAlmostEqual(sum(ex_net(r) for r in ROWS), -1.153497, places=4)

    def test_db_closed_total(self):
        self.assertAlmostEqual(
            sum(db_net(r) for r in ROWS if r[8]), -1.067898, places=4)

    def test_missing_entry_fees_exact(self):
        missing = [r for r in ROWS if r[0] <= 4]
        self.assertAlmostEqual(sum(r[3] for r in missing), 0.054171, places=4)
        for r in missing:
            self.assertAlmostEqual(r[7], r[4], places=4)

    def test_open_fees_not_in_closed_total(self):
        closed_entry_fee = sum(r[3] for r in ROWS if r[8])
        open_entry_fee = sum(r[3] for r in ROWS if not r[8])
        self.assertAlmostEqual(closed_entry_fee + open_entry_fee,
                               sum(r[3] for r in ROWS), places=4)
        self.assertAlmostEqual(open_entry_fee, 0.019785, places=4)

    def test_open_funding_separate(self):
        closed_f = sum(r[5] for r in ROWS if r[8])
        open_f = sum(r[5] for r in ROWS if not r[8])
        self.assertAlmostEqual(closed_f, 0.035932, places=4)
        self.assertAlmostEqual(open_f, -0.011679, places=4)

    def test_no_fee_double_count_on_non_usdt_or_dup(self):
        # Every row's DB fee is entry+exit for rows 5-17; rows 1-4 are
        # entry-missing only. No row's exchange fee exceeds DB total by more
        # than its documented missing entry fee.
        for r in ROWS:
            self.assertLessEqual(r[7], r[3] + r[4] + 1e-9)


if __name__ == "__main__":
    unittest.main()
