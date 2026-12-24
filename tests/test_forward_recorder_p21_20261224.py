"""2026-12-24 P2-1 — FORWARD RECORDER ŞEKİL DENETİMİ TESTLERİ.

Kök neden (VPS journal kanıtı 2026-12-24 07:03/09:03/18:06Z):
  /futures/data/basis bazı sembollerde hata gövdesi döndürdü —
  `for r in rows` dict ANAHTARLARI (str) üzerinde döndü, r.get(...)
  AttributeError üretti ve uç-başı except demeti (RuntimeError/
  ValueError/KeyError/TypeError) bunu YAKALAMADI → TÜM geçiş çöktü,
  kalan semboller atlandı (gece-sonu zincir/günlük adımı riski).

Düzeltilen davranış (deploy/forward_recorder.py — üretim kopyasının
tek kaynak kodu):
  - _get_dict_rows/_get_kline_rows: beklenen biçim gelmezse RuntimeError
    (uç-başı hata sayacı; geçiş DEVAM eder),
  - fetch_universe/fetch_funding_info aynı denetim,
  - except demetleri genişletildi (AttributeError vb. savunma).

Test izolasyonu: modül yoldan yüklenir; ağ YOK (modül._get sahte);
DB tmp_path'te. Üretim ortam değişkenleri (FORWARD_*) ayarlanMAZ —
modül varsayılanları zararsız (yalnız sabit okuma).
"""
import importlib.util
import os
import sys

import pytest

_REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_RECORDER = os.path.join(_REPO_ROOT, "deploy", "forward_recorder.py")

# hata gövdesi örnekleri (Binance hata biçimleri)
_ERR_DICT = {"code": -1121, "msg": "Invalid symbol."}
_ERR_STR = "Internal error"


def _load():
    spec = importlib.util.spec_from_file_location("fr_p21", _RECORDER)
    mod = importlib.util.module_from_spec(spec)
    sys.modules["fr_p21"] = mod
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture()
def fr(tmp_path, monkeypatch):
    mod = _load()
    monkeypatch.setattr(mod, "REQ_SLEEP_S", 0.0)   # uçlar arası uyku YOK
    return mod


def _make_store(fr, tmp_path):
    return fr.Store(str(tmp_path / "forward_collect.db"))


class TestShapeGuards:
    """_get_dict_rows / _get_kline_rows birim testleri."""

    def test_dict_rows_accepts_list_of_dicts(self, fr, monkeypatch):
        monkeypatch.setattr(fr, "_get", lambda p, q: [{"a": 1}])
        assert fr._get_dict_rows("/x", {}) == [{"a": 1}]

    @pytest.mark.parametrize("payload", [
        _ERR_DICT,                # API hata gövdesi (çökmenin kaynağı)
        _ERR_STR,                 # düz metin
        42, None,
        ["karışık", {"a": 1}],    # listede str eleman
    ])
    def test_dict_rows_rejects_bad_shapes(self, fr, monkeypatch, payload):
        monkeypatch.setattr(fr, "_get", lambda p, q: payload)
        with pytest.raises(RuntimeError):
            fr._get_dict_rows("/x", {})

    def test_kline_rows_accepts_list_of_lists(self, fr, monkeypatch):
        monkeypatch.setattr(fr, "_get", lambda p, q: [[1, 2]])
        assert fr._get_kline_rows("/x", {}) == [[1, 2]]

    @pytest.mark.parametrize("payload", [_ERR_DICT, _ERR_STR, {"a": 1}])
    def test_kline_rows_rejects_bad_shapes(self, fr, monkeypatch, payload):
        monkeypatch.setattr(fr, "_get", lambda p, q: payload)
        with pytest.raises(RuntimeError):
            fr._get_kline_rows("/x", {})

    def test_fetch_universe_error_body_raises_runtime(self, fr, monkeypatch):
        monkeypatch.setattr(fr, "_get", lambda p, q: _ERR_DICT)
        with pytest.raises(RuntimeError):
            fr.fetch_universe()

    def test_fetch_funding_info_error_body_empty(self, fr, monkeypatch):
        monkeypatch.setattr(fr, "_get", lambda p, q: _ERR_STR)
        assert fr.fetch_funding_info() == {}


class TestCollectSymbolNoCrash:
    """Çökme senaryoları: hata gövdesi gelen uç GEÇİŞİ ÇÖKERTMEMELİ."""

    def _run(self, fr, tmp_path, klines, funding, metric):
        store = _make_store(fr, tmp_path)

        def fake_get(path, params):
            if path.endswith("klines"):
                return klines
            if path.endswith("fundingRate"):
                return funding
            return metric            # 4 metrik serisi aynı gövdeyi dönsün

        fr._get = fake_get
        now_ms = fr.OOS_START_MS + 20 * fr.DAY_MS
        # ESKİ DAVRANIŞTA (şekil denetimi YOK): metric=_ERR_DICT →
        # AttributeError; metric=_ERR_STR → AttributeError — geçiş çökerdi
        return fr.collect_symbol(store, "TESTUSDT", 8.0, now_ms, now_ms)

    def test_metric_error_dict_no_crash(self, fr, tmp_path):
        stats = self._run(fr, tmp_path, [], [], _ERR_DICT)
        assert stats["err"] >= 4          # 4 metrik ucu hata saydı
        assert stats["new"] == 0

    def test_metric_error_str_no_crash(self, fr, tmp_path):
        stats = self._run(fr, tmp_path, [], [], _ERR_STR)
        assert stats["err"] >= 4

    def test_klines_error_body_no_crash(self, fr, tmp_path):
        stats = self._run(fr, tmp_path, _ERR_DICT, [], [{"r": 1}])
        assert stats["err"] >= 1

    def test_funding_error_body_no_crash(self, fr, tmp_path):
        stats = self._run(fr, tmp_path, [], _ERR_DICT, [{"r": 1}])
        assert stats["err"] >= 1


class TestCollectSymbolStillRecords:
    """Düzeltmenin veri yolunu BOZMADIĞININ kanıtı (geçerli satırlar
    aynen kaydedilmeye devam eder — PIT filtreleri değişmedi)."""

    def test_valid_rows_recorded(self, fr, tmp_path):
        store = _make_store(fr, tmp_path)
        ts_bar = (fr.OOS_START_MS // fr.BAR_MS + 1) * fr.BAR_MS
        ts_fund = fr.OOS_START_MS + fr.DAY_MS
        ts_day = (fr.OOS_START_MS // fr.DAY_MS + 1) * fr.DAY_MS
        now_ms = ts_day + 2 * fr.DAY_MS
        kline = [ts_bar, "1.0", "2.0", "0.5", "1.5", "ign", "ign", "123.4"]
        funding = [{"fundingTime": ts_fund, "fundingRate": "0.0001"}]
        basis = [{"contractType": "PERPETUAL", "timestamp": ts_day,
                  "basisRate": "0.01", "annualizedBasisRate": ""}]

        def fake_get(path, params):
            if path.endswith("klines"):
                return [kline]
            if path.endswith("fundingRate"):
                return funding
            if path.endswith("basis"):
                return basis
            return []               # diğer metrik uçları boş

        fr._get = fake_get
        stats = fr.collect_symbol(store, "TESTUSDT", 8.0, now_ms, now_ms)
        assert stats["err"] == 0
        assert stats["new"] == 3          # bars + funding + basis
        con = store.con
        assert con.execute(
            "SELECT COUNT(*) FROM bars").fetchone()[0] == 1
        assert con.execute(
            "SELECT COUNT(*) FROM funding").fetchone()[0] == 1
        assert con.execute(
            "SELECT COUNT(*) FROM basis").fetchone()[0] == 1

    def test_pit_filters_unchanged(self, fr, tmp_path):
        # donma öncesi (ts <= OOS_START) veri KAYDEDİLMEZ — prereg §2
        # sözleşmesi şekil denetimiyle AYNEN korunur
        store = _make_store(fr, tmp_path)
        ts_bar = (fr.OOS_START_MS // fr.BAR_MS) * fr.BAR_MS  # donma öncesi
        now_ms = fr.OOS_START_MS + 20 * fr.DAY_MS
        kline = [ts_bar, "1.0", "2.0", "0.5", "1.5", "i", "i", "1.0"]

        def fake_get(path, params):
            return [kline] if path.endswith("klines") else []

        fr._get = fake_get
        stats = fr.collect_symbol(store, "TESTUSDT", 8.0, now_ms, now_ms)
        assert stats["new"] == 0
        assert store.con.execute(
            "SELECT COUNT(*) FROM bars").fetchone()[0] == 0
