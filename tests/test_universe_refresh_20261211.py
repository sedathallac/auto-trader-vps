"""GÖREV 2026-12-10/11 AŞAMA (d) — TAM EVREN TARAYICI: CANLI EVREN
YENİLEME TESTLERİ (BÖLÜM 2).

Kapsam (v2 talimat §2/d + önceki görev Bölüm 2): canlı bot her döngüde
yalnız sabit 8/10 sembol DEĞİL, dinamik keşifle (exchangeInfo →
contract_discovery → eligible_symbols) evreni periyodik yeniler;
delist olanlar canlı emir GİRİŞ evrenine ALINMAZ (açık pozisyonlu sembol
her durumda korunur). Test edilen sözleşmeler:

  1. YENİ LİSTELEME: keşfe giren yeni sembol evrene girer (symbols/
     filters/liq/engine) ve giriş kapısı AÇILIR.
  2. DELİST (pozisyonsuz): girişten düşer, evrenden de çıkar; giriş
     kapıları (_entry_blockers + _entry_submission_guard NİHAİ kapı)
     UNIVERSE_SYMBOL_NOT_TRADABLE ile bloklar.
  3. DELİST (pozisyonlu): evrende KALIR (çıkış/risk yönetimi sürer),
     eski süzgeçleri korunur, ama YENİ GİRİŞ fail-closed bloklu.
  4. KEŞİF HATASI / BOŞ KEŞİF: mevcut evren KORUNUR (fail-closed) +
     UNIVERSE_REFRESH_FAILED olay kaydı; hata döngüsü yok (interval).
  5. INTERVAL: yenileme yalnız UNIVERSE_REFRESH_INTERVAL_MS'te bir; arada
     exchange_info ÇAĞRILMAZ (2 vCPU VPS kaynak izolasyonu).
  6. ATOMİKLİK: tazeleme ortasında hata → yarı-güncellenmiş evren YOK.
  7. MOTOR DURUMU: mevcut sembol durumu asla sıfırlanmaz (yalnız büyüt).

Test izolasyonu (v2 §4): FakeExchange bellek içi (ağ YOK, gerçek emir
YOK); DB tmp_path altında; sahte clock deterministik. FakeExchange.
exchange_info() gerçek fake'te {'symbols': []} döndürdüğü için burada
keşif-uyumlu exchange_info döndüren alt sınıf kullanılır.
"""
import os
import sqlite3
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.blok28_1_fake import (FakeExchange, make_canary, T0,  # noqa: E402
                                 FIXTURE_BRACKETS_RAW)
import canary_live  # noqa: E402
from canary_live import EntryNotAuthorized  # noqa: E402
from contract_discovery import discover_contracts  # noqa: E402
from canary_brain import eligible_symbols  # noqa: E402

BAR = 4 * 3600 * 1000
NOW = T0 + 100 * BAR

OLD1 = "AAAUSDT"       # hep listede
OLD2 = "BBBUSDT"       # delist senaryosu
NEW1 = "CCCUSDT"       # yeniden listelenen senaryo


def _info_rec(symbol, status="TRADING"):
    """Keşif-uyumlu exchangeInfo sözleşme kaydı (fapi biçimi)."""
    return {"symbol": symbol, "baseAsset": symbol[:-4], "status": status,
            "contractType": "PERPETUAL", "quoteAsset": "USDT",
            "marginAsset": "USDT", "underlyingType": "COIN",
            "quantityPrecision": 3, "pricePrecision": 3,
            "filters": [
                {"filterType": "PRICE_FILTER", "tickSize": "0.001"},
                {"filterType": "LOT_SIZE", "stepSize": "1", "minQty": "1"},
                {"filterType": "MIN_NOTIONAL", "notional": "5"}]}


class RefreshExchange(FakeExchange):
    """exchange_info'yu KEŞİF-UYUMLU döndüren FakeExchange (BÖLÜM 2).

    registered: borsa tarafında VAR olan semboller (mark/position/bracket
    satırları). discovery_symbols: exchangeInfo'da TRADING görünenler —
    test senaryosu bunu mutasyona uğratarak liste/delist simüle eder."""

    def __init__(self, registered, discovery):
        super().__init__(symbols=list(registered),
                         filters={s: _flt() for s in registered})
        # fake'in sabit bracket'ları REAL_FILTERS sembolleri içindir; buradaki
        # test sembollerine de AYNI bracket şablonunu ver (liq.verify gereği)
        tmpl = FIXTURE_BRACKETS_RAW[0]["brackets"]
        self.brackets_raw = [{"symbol": s, "brackets": [dict(b) for b in tmpl]}
                             for s in registered]
        self.discovery_symbols = list(discovery)
        self.exchange_info_calls = 0

    def exchange_info(self):
        self.exchange_info_calls += 1
        return {"symbols": [_info_rec(s) for s in self.discovery_symbols]}


def _flt():
    return {"tickSize": "0.001", "stepSize": "1", "minQty": "1",
            "minNotional": "5", "quantityPrecision": "3",
            "pricePrecision": "3"}


def _make(tmp, registered, discovery, **kw):
    ex = RefreshExchange(registered, discovery)
    lc = make_canary(str(tmp), ex=ex, symbols=list(discovery), **kw)
    return lc, ex


def _blockers(lc, symbol, now=NOW):
    return lc._entry_blockers(symbol, -1, now - BAR, now)


def _has_universe_block(reasons):
    return any("UNIVERSE_SYMBOL_NOT_TRADABLE" in r for r in reasons)


def _events(lc, kind):
    con = sqlite3.connect(lc.db_path)
    rows = con.execute("SELECT detail FROM risk_events WHERE kind=?",
                       (kind,)).fetchall()
    con.close()
    return rows


def _open_pos_row(lc, symbol, pos_id=1):
    """Delist-altında açık pozisyon simülasyonu: deftere OPEN satırı."""
    con = sqlite3.connect(lc.db_path)
    con.execute(
        "INSERT INTO positions (pos_id, symbol, direction, units, entry_px,"
        " entry_ts, entry_comm, status) VALUES (?,?,?,?,?,?,?,'OPEN')",
        (pos_id, symbol, -1, 10.0, 100.0, NOW - BAR, 0.05))
    con.commit()
    con.close()


# ---- 1: yeni listeleme evrene girer + giriş kapısı açılır ------------------

class TestNewListing:
    def test_new_symbol_enters_universe_and_gate(self, tmp_path):
        lc, ex = _make(tmp_path, [OLD1, OLD2, NEW1], [OLD1, OLD2])
        # tazeleme ÖNCESİ: NEW1 evrende değil, giriş kapısı kapalı
        assert NEW1 not in lc.symbols
        assert _has_universe_block(_blockers(lc, NEW1))
        # borsada NEW1 listeleniyor
        ex.discovery_symbols.append(NEW1)
        summary = lc.refresh_universe(NOW)
        # evren + giriş evreni + süzgeçler + likidasyon + motor
        assert NEW1 in lc.symbols
        assert NEW1 in lc._universe_entry_symbols
        assert NEW1 in lc.filters
        assert lc.liq.verify(NEW1)[0], "yeni sembolde liq.verify başarısız"
        assert NEW1 in lc.engine.symbols and NEW1 in lc.engine._st
        assert summary["added"] == [NEW1]
        assert summary["removed_from_entry"] == []
        # giriş kapısı AÇILDI (evren gerekçesi GİTTİ)
        assert not _has_universe_block(_blockers(lc, NEW1))
        # eski semboller yerinde
        assert OLD1 in lc.symbols and OLD2 in lc.symbols
        # olay kaydı
        assert _events(lc, "UNIVERSE_REFRESHED")


# ---- 2: delist (pozisyonsuz) — girişten ve evrenden düşer -----------------

class TestDelistNoPosition:
    def test_delisted_drops_and_blocks_entry(self, tmp_path):
        lc, ex = _make(tmp_path, [OLD1, OLD2], [OLD1, OLD2])
        ex.discovery_symbols.remove(OLD2)
        summary = lc.refresh_universe(NOW)
        assert OLD2 not in lc.symbols
        assert OLD2 not in lc._universe_entry_symbols
        assert summary["removed_from_entry"] == [OLD2]
        assert summary["retained_open_position_symbols"] == []
        # bloker listesinde evren gerekçesi VAR
        assert _has_universe_block(_blockers(lc, OLD2))
        # NİHAİ kapı da bloklar (guard)
        with pytest.raises(EntryNotAuthorized) as ei:
            lc._entry_submission_guard(OLD2, -1, client_order_id="c1")
        assert ei.value.code == "UNIVERSE_SYMBOL_NOT_TRADABLE"
        assert _events(lc, "ENTRY_UNIVERSE_BLOCKED")


# ---- 3: delist (pozisyonlu) — evrende kalır, giriş kapalı ------------------

class TestDelistWithOpenPosition:
    def test_open_position_symbol_retained_entry_blocked(self, tmp_path):
        lc, ex = _make(tmp_path, [OLD1, OLD2], [OLD1, OLD2])
        _open_pos_row(lc, OLD2)
        old_filter = lc.filters[OLD2]
        ex.discovery_symbols.remove(OLD2)
        summary = lc.refresh_universe(NOW)
        # evrende KALIR (çıkış/risk yönetimi sürer) + eski süzgeç korunur
        assert OLD2 in lc.symbols
        assert lc.filters[OLD2] is old_filter
        assert summary["retained_open_position_symbols"] == [OLD2]
        # ama YENİ GİRİŞ fail-closed
        assert OLD2 not in lc._universe_entry_symbols
        assert _has_universe_block(_blockers(lc, OLD2))
        with pytest.raises(EntryNotAuthorized) as ei:
            lc._entry_submission_guard(OLD2, -1, client_order_id="c2")
        assert ei.value.code == "UNIVERSE_SYMBOL_NOT_TRADABLE"

    def test_delisted_then_relisted_position_rejoins(self, tmp_path):
        """Pozisyonlu sembol relist olunca giriş evrenine GERİ döner."""
        lc, ex = _make(tmp_path, [OLD1, OLD2], [OLD1, OLD2])
        _open_pos_row(lc, OLD2)
        ex.discovery_symbols.remove(OLD2)
        lc.refresh_universe(NOW)
        ex.discovery_symbols.append(OLD2)
        lc.refresh_universe(NOW + 1000)
        assert OLD2 in lc._universe_entry_symbols
        assert not _has_universe_block(_blockers(lc, OLD2))


# ---- 4: keşif hatası / boş keşif — fail-closed -----------------------------

class TestDiscoveryFailure:
    def test_empty_discovery_preserves_universe(self, tmp_path):
        lc, ex = _make(tmp_path, [OLD1, OLD2], [OLD1, OLD2])
        ex.discovery_symbols = []
        with pytest.raises(ValueError):
            lc.refresh_universe(NOW)
        # mevcut evren KORUNUR
        assert set(lc.symbols) == {OLD1, OLD2}
        assert lc._universe_entry_symbols == {OLD1, OLD2}

    def test_discovery_error_via_scheduler_logged(self, tmp_path):
        """_maybe_refresh_universe: hata YUTULUR (strategy_tick çökmez),
        UNIVERSE_REFRESH_FAILED olayı yazılır, evren korunur."""
        lc, ex = _make(tmp_path, [OLD1, OLD2], [OLD1, OLD2])
        ex.discovery_symbols = []
        lc._maybe_refresh_universe(NOW)      # istisna ÇIKMAZ
        assert set(lc.symbols) == {OLD1, OLD2}
        assert _events(lc, "UNIVERSE_REFRESH_FAILED")
        # hata sonrası yeniden deneme yalnız yeni interval'de (aşağıda)

    def test_non_trading_status_excluded_from_discovery(self, tmp_path):
        """SETTLING/BREAK durumu keşfe Girmez → girişten düşer."""
        lc, ex = _make(tmp_path, [OLD1, OLD2], [OLD1, OLD2])
        orig = ex.exchange_info

        def info_with_settling():
            return {"symbols": [_info_rec(OLD1),
                                _info_rec(OLD2, status="SETTLING")]}
        ex.exchange_info = info_with_settling
        summary = lc.refresh_universe(NOW)
        ex.exchange_info = orig
        assert OLD2 not in lc._universe_entry_symbols
        assert summary["removed_from_entry"] == [OLD2]


# ---- 5: interval + kaynak izolasyonu ---------------------------------------

class TestRefreshInterval:
    def test_no_refresh_before_interval(self, tmp_path, monkeypatch):
        monkeypatch.setattr(canary_live, "UNIVERSE_REFRESH_INTERVAL_MS",
                            60_000)
        lc, ex = _make(tmp_path, [OLD1, OLD2], [OLD1, OLD2])
        calls0 = ex.exchange_info_calls
        lc._maybe_refresh_universe(NOW)          # 1. deneme
        assert ex.exchange_info_calls == calls0 + 1
        lc._maybe_refresh_universe(NOW + 30_000)  # interval DOLMADI
        assert ex.exchange_info_calls == calls0 + 1
        lc._maybe_refresh_universe(NOW + 61_000)  # doldu → yenile
        assert ex.exchange_info_calls == calls0 + 2

    def test_failed_refresh_waits_full_interval(self, tmp_path, monkeypatch):
        """Hata sonrası hemen yeniden deneme YOK (hata döngüsü kapalı)."""
        monkeypatch.setattr(canary_live, "UNIVERSE_REFRESH_INTERVAL_MS",
                            60_000)
        lc, ex = _make(tmp_path, [OLD1, OLD2], [OLD1, OLD2])
        ex.discovery_symbols = []
        lc._maybe_refresh_universe(NOW)           # başarısız
        n_after_fail = ex.exchange_info_calls
        ex.discovery_symbols = [OLD1, OLD2]       # sorun çözüldü
        lc._maybe_refresh_universe(NOW + 30_000)  # ama interval dolmadı
        assert ex.exchange_info_calls == n_after_fail
        lc._maybe_refresh_universe(NOW + 61_000)  # şimdi düzeldi
        assert ex.exchange_info_calls == n_after_fail + 1
        assert set(lc.symbols) == {OLD1, OLD2}


# ---- 6: atomiklik — tazeleme ortasında hata --------------------------------

class TestAtomicity:
    def test_mid_refresh_failure_leaves_state_unchanged(self, tmp_path):
        lc, ex = _make(tmp_path, [OLD1, OLD2, NEW1], [OLD1, OLD2])
        ex.discovery_symbols.append(NEW1)
        # leverage_brackets (imzalı GET) patlasın — exchange_info SONRASI
        orig_lb = ex.leverage_brackets
        filters_before = dict(lc.filters)
        liq_before = lc.liq

        def boom():
            raise RuntimeError("leverageBracket kesildi")
        ex.leverage_brackets = boom
        with pytest.raises(RuntimeError):
            lc.refresh_universe(NOW)
        ex.leverage_brackets = orig_lb
        # yarı-güncellenmiş evren YOK — eski durum birebir
        assert set(lc.symbols) == {OLD1, OLD2}
        assert lc._universe_entry_symbols == {OLD1, OLD2}
        assert lc.filters == filters_before
        assert lc.liq is liq_before
        assert NEW1 not in lc.engine._st
        # evren hâlâ sağlıklı: normal tazeleme çalışır
        lc.refresh_universe(NOW + 1000)
        assert NEW1 in lc.symbols


# ---- 7: motor durumu yalnız büyür -------------------------------------------

class TestEngineStateGrows:
    def test_existing_symbol_state_never_reset(self, tmp_path):
        lc, ex = _make(tmp_path, [OLD1, OLD2, NEW1], [OLD1, OLD2])
        # mevcut sembolde birikmiş durum simülasyonu (warmup/geçmiş)
        st = lc.engine._st[OLD1]
        st["n"] = 42
        st["closes"] = [1.0, 2.0, 3.0]
        st["dir"] = -1
        ex.discovery_symbols.append(NEW1)
        lc.refresh_universe(NOW)
        # eski durum BİREBİR korundu
        assert lc.engine._st[OLD1] is st
        assert st["n"] == 42 and st["closes"] == [1.0, 2.0, 3.0]
        assert st["dir"] == -1
        # yeni sembolin durumu SOĞUK başlar
        assert lc.engine._st[NEW1]["n"] == 0
        assert lc.engine._st[NEW1]["closes"] == []
