"""parse_symbol_filters birim testleri (kabul denetimi boşluk #1, 2026-12-11).

contract_discovery.parse_symbol_filters — canary_runner kurulumu ile
canary_live evren yenilemesinin ORTAK ayrıştırıcısı. Bu dosya o güne dek
doğrudan birim testi olmayan işlevi kapar: süzgeç ayrıştırma, eksik
PRICE_FILTER/LOT_SIZE eleme, listede-olmayan sembol eleme, MIN_NOTIONAL
varsayılanı, hassasiyet alanları, boş/garip girdiler.
"""
import unittest

from contract_discovery import parse_symbol_filters


def _exinfo(*entries):
    return {"symbols": list(entries)}


FULL = {
    "symbol": "AAAUSDT",
    "quantityPrecision": 3,
    "pricePrecision": 5,
    "filters": [
        {"filterType": "PRICE_FILTER", "tickSize": "0.0010"},
        {"filterType": "LOT_SIZE", "stepSize": "2", "minQty": "4"},
        {"filterType": "MIN_NOTIONAL", "notional": "20"},
    ],
}


class TestParseSymbolFilters(unittest.TestCase):

    def test_full_filters_parsed(self):
        out = parse_symbol_filters(_exinfo(dict(FULL)), ["AAAUSDT"])
        self.assertEqual(set(out), {"AAAUSDT"})
        f = out["AAAUSDT"]
        self.assertEqual(f["tickSize"], "0.0010")
        self.assertEqual(f["stepSize"], "2")
        self.assertEqual(f["minQty"], "4")
        self.assertEqual(f["minNotional"], "20")
        self.assertEqual(f["quantityPrecision"], "3")
        self.assertEqual(f["pricePrecision"], "5")

    def test_missing_price_filter_excluded(self):
        e = dict(FULL)
        e["filters"] = [x for x in FULL["filters"]
                        if x["filterType"] != "PRICE_FILTER"]
        self.assertEqual(parse_symbol_filters(_exinfo(e), ["AAAUSDT"]), {})

    def test_missing_lot_size_excluded(self):
        e = dict(FULL)
        e["filters"] = [x for x in FULL["filters"]
                        if x["filterType"] != "LOT_SIZE"]
        self.assertEqual(parse_symbol_filters(_exinfo(e), ["AAAUSDT"]), {})

    def test_symbol_not_requested_excluded(self):
        out = parse_symbol_filters(_exinfo(dict(FULL)), ["BBBUSDT"])
        self.assertEqual(out, {})

    def test_min_notional_missing_defaults_zero(self):
        e = dict(FULL)
        e["filters"] = [x for x in FULL["filters"]
                        if x["filterType"] != "MIN_NOTIONAL"]
        out = parse_symbol_filters(_exinfo(e), ["AAAUSDT"])
        self.assertEqual(out["AAAUSDT"]["minNotional"], "0")

    def test_precision_missing_defaults_eight(self):
        e = {"symbol": "AAAUSDT", "filters": list(FULL["filters"])}
        out = parse_symbol_filters(_exinfo(e), ["AAAUSDT"])
        self.assertEqual(out["AAAUSDT"]["quantityPrecision"], "8")
        self.assertEqual(out["AAAUSDT"]["pricePrecision"], "8")

    def test_empty_and_none_inputs(self):
        self.assertEqual(parse_symbol_filters({}, ["AAAUSDT"]), {})
        self.assertEqual(parse_symbol_filters(None, ["AAAUSDT"]), {})
        self.assertEqual(parse_symbol_filters(_exinfo(dict(FULL)), []), {})
        self.assertEqual(parse_symbol_filters(_exinfo(), None), {})

    def test_multiple_symbols_selective(self):
        b = dict(FULL, symbol="BBBUSDT")
        c = dict(FULL, symbol="CCCUSDT",
                 filters=[{"filterType": "LOT_SIZE", "stepSize": "1",
                           "minQty": "1"}])  # PRICE_FILTER eksik → ele
        out = parse_symbol_filters(_exinfo(dict(FULL), b, c),
                                   ["AAAUSDT", "CCCUSDT", "DDDUSDT"])
        self.assertEqual(set(out), {"AAAUSDT"})

    def test_values_kept_as_strings(self):
        # Borsa dizesi döndürür; ayrıştırıcı DÖNÜŞTÜRMEZ (yuvarlama
        # sorumluluğu çağıranda — canary_live/risk katmanı)
        out = parse_symbol_filters(_exinfo(dict(FULL)), ["AAAUSDT"])
        for v in out["AAAUSDT"].values():
            self.assertIsInstance(v, str)


if __name__ == "__main__":
    unittest.main()
