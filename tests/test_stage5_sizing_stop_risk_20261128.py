"""CANARY MASTER AŞAMA 5 (P1) 2026-11-28 — BOYUTLAMA SAĞLAMLIĞI, ORTAK
RİSK BÜTÇESİ VE BEYİN-CANLI STOP TUTARLILIĞI testleri.

Yalnızca BU aşamanın YENİ senaryoları (önceki paketler TEKRAR
ÇALIŞTIRILMAZ — Aşama 10 tam suite istisnası):

S5-A — boyutlama NaN/Infinity sağlamlığı (icra katmanı):
  `notional <= 0` NaN'i YAKALAMAZ (nan <= 0 → False) ve `min(nan, tavan)`
  nan döner; `_sizing`'de TÜM filtre karşılaştırmaları (minQty/
  minNotional/MAX_POSITION_NOTIONAL) NaN ile False üretir → qty="nan"
  STRING'i borsaya POST edilirdi. ref_px=NaN aynı delik. Düzeltme:
  try_entry notional doğrulaması (sonlu VE pozitif) + _sizing girdi
  doğrulaması (fail-closed).

S5-B — ortak risk bütçesi (beyin → canary defteri):
  canary_brain_runner sizing'e SABİT position_budget_remaining=5.0 /
  total_budget_remaining=10.0 geçiriyordu — defterde tüketilmiş bütçe
  (realized zarar/komisyon/funding/açık pozisyon SL riski) yok sayılırdı
  → beyin önerisi aşırı boyutlanır, canary check_order emri ANINDA
  reddederdi (karar boşa harcanırdı). Düzeltme: kalan bütçeler canary
  defterinden SALT-OKUNUR (mode=ro) hesaplanır; okunamazsa 0 (fail-closed
  — SR_NO_RISK_BUDGET). Son savunma daima canary check_order'dur.

S5-C — beyin-canlı stop tutarlılığı (görünürlük):
  beyin stop'u sigma tabanlı (stop_distance_pct; notional = risk/stop
  türetimi), canlı SL −5 USDT bütçe mesafesidir. Beyin riski 5'in
  altındaysa canlı SL daha GENİŞTİR → fiili en kötü durum beyin niyetini
  aşar (operatör 5 USDT limiti yine korunur). Düzeltme: tutarsızlık
  giriş kaydında GÖRÜNÜR olur (brain_stop_risk_usdt +
  stop_consistency_note) — stop yerleştirme/parametre DEĞİŞMEZ.

Düzenek: BrainPrimaryBase harness (FakeExchange, izole TemporaryDirectory)
+ BrainRunner (ağ YOK — yalnız salt-okunur defter metodu). Gerçek Binance
YOK; ağ izolasyonu koşu katmanında: unshare -Urn (bkz. aşama raporu).
"""
import math
import os
import sqlite3
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_brain_primary import (  # noqa: E402
    BrainPrimaryBase, brain_record, make_brain_db, expected_did, SYM, NOW)
from tests.blok28_1_fake import prime  # noqa: E402
from canary_live import BD_PERMANENT_REJECT  # noqa: E402
from canary_brain_runner import BrainRunner  # noqa: E402
from canary_risk import (  # noqa: E402
    MAX_POSITION_NET_LOSS, MAX_CANARY_NET_LOSS)

NAN = float("nan")
INF = float("inf")
BAR = 4 * 3600 * 1000
BAR_OPEN = ((NOW // BAR) - 1) * BAR


# ---------------------------------------------------------------------------
# S5-A — try_entry notional + _sizing NaN/Infinity sağlamlığı
# ---------------------------------------------------------------------------

class TestSizingNanRobustness(BrainPrimaryBase):

    def _enabled(self):
        from canary_live import set_direction_enabled
        set_direction_enabled(self.lc.db_path, 1, True, "t", "test")

    # 1) NaN notional — eskiden `nan <= 0` False → min(nan,99)=nan →
    #    _sizing "nan" qty üretirdi; şimdi BRAIN_SIZING_INVALID + kalıcı ret
    def test_nan_notional_rejected(self):
        from canary_live import set_direction_enabled
        set_direction_enabled(self.lc.db_path, 1, True, "t", "test")
        did = expected_did(SYM, 1)
        out = self.lc.try_entry(SYM, 1, 100.0, BAR_OPEN, self.clock(),
                                signal_px=100.0, decision_id=did,
                                notional=NAN)
        rec = out[0]
        self.assertEqual(rec["result"], "BLOCKED")
        self.assertTrue(any("BRAIN_SIZING_INVALID" in b
                            for b in rec.get("blockers") or []))
        self.assertEqual(self.lc._get_state(f"brainsig:{did}"),
                         BD_PERMANENT_REJECT)
        self.assertEqual(len(self.ex.post_calls), 0)   # POST YOK

    # 2) +Infinity notional — eskiden min(inf,99)=99 kırpılırdı (öneri
    #    anlamsız ama sessizce kabul); şimdi geçersiz red
    def test_inf_notional_rejected(self):
        from canary_live import set_direction_enabled
        set_direction_enabled(self.lc.db_path, 1, True, "t", "test")
        did = expected_did(SYM, 1)
        out = self.lc.try_entry(SYM, 1, 100.0, BAR_OPEN, self.clock(),
                                signal_px=100.0, decision_id=did,
                                notional=INF)
        self.assertEqual(out[0]["result"], "BLOCKED")
        self.assertTrue(any("BRAIN_SIZING_INVALID" in b
                            for b in out[0].get("blockers") or []))
        self.assertEqual(len(self.ex.post_calls), 0)

    # 3) negatif notional (mevcut davranış korunur — red)
    def test_negative_notional_rejected(self):
        from canary_live import set_direction_enabled
        set_direction_enabled(self.lc.db_path, 1, True, "t", "test")
        out = self.lc.try_entry(SYM, 1, 100.0, BAR_OPEN, self.clock(),
                                signal_px=100.0,
                                decision_id=expected_did(SYM, 1),
                                notional=-5.0)
        self.assertEqual(out[0]["result"], "BLOCKED")

    # 4) REGRESYON — geçerli notional eskisi gibi boyutlanır (kırpma dahil)
    def test_valid_notional_unchanged(self):
        from canary_live import set_direction_enabled
        set_direction_enabled(self.lc.db_path, 1, True, "t", "test")
        out = self.lc.try_entry(SYM, 1, 100.0, BAR_OPEN, self.clock(),
                                signal_px=100.0,
                                decision_id=expected_did(SYM, 1),
                                notional=80.0)
        posts = [c for c in self.ex.post_calls if c["method"] == "new_order"]
        self.assertEqual(len(posts), 1)                 # emir GİTTİ
        self.assertEqual(out[0]["qty"], "0.800")        # 80/100 → step 0.001

    # 5) _sizing: NaN ref_px → (None, neden) — "nan" qty string'i YOK
    def test_sizing_nan_ref_px(self):
        qty, err = self.lc._sizing(SYM, NAN, 80.0)
        self.assertIsNone(qty)
        self.assertIn("geçersiz", err)

    # 6) _sizing: NaN/inf/negatif notional → (None, neden)
    def test_sizing_bad_notional(self):
        for bad in (NAN, INF, -1.0, 0.0):
            qty, err = self.lc._sizing(SYM, 100.0, bad)
            self.assertIsNone(qty, bad)
            self.assertIn("geçersiz", err)

    # 7) _sizing: inf ref_px → (None, neden)
    def test_sizing_inf_ref_px(self):
        qty, err = self.lc._sizing(SYM, INF, 80.0)
        self.assertIsNone(qty)
        self.assertIn("geçersiz", err)

    # 8) REGRESYON — geçerli girdi _sizing çıktısı değişmez
    def test_sizing_valid_unchanged(self):
        qty, err = self.lc._sizing(SYM, 100.0, 80.0)
        self.assertIsNone(err)
        self.assertEqual(qty, "0.800")    # stepSize 0.001: 80/100=0.8


# ---------------------------------------------------------------------------
# S5-B — beyin bütçeleri canary defterinden (salt-okunur)
# ---------------------------------------------------------------------------

class TestBrainLedgerBudgets(unittest.TestCase):

    def _canary_db(self, td, positions=(), funding=()):
        """canary_risk şemasında fixture defter (Salt yazma YALNIZ fixture)."""
        db = sqlite3.connect(os.path.join(td, "canary_live.db"))
        db.executescript("""
        CREATE TABLE IF NOT EXISTS canary_state (
            key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS positions (
            pos_id INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol TEXT NOT NULL, direction INTEGER NOT NULL,
            units REAL NOT NULL, entry_px REAL NOT NULL, entry_ts INTEGER NOT NULL,
            entry_comm REAL NOT NULL DEFAULT 0,
            status TEXT NOT NULL DEFAULT 'OPEN',
            exit_px REAL, exit_ts INTEGER, exit_comm REAL,
            realized REAL NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS funding (
            pos_id INTEGER NOT NULL, ts INTEGER NOT NULL, amount REAL NOT NULL,
            PRIMARY KEY (pos_id, ts));
        CREATE TABLE IF NOT EXISTS marks (
            symbol TEXT PRIMARY KEY, mark_px REAL NOT NULL, ts INTEGER NOT NULL);
        CREATE TABLE IF NOT EXISTS risk_events (
            ts INTEGER NOT NULL, kind TEXT NOT NULL, detail TEXT);
        """)
        for p in positions:
            db.execute(
                "INSERT INTO positions (symbol, direction, units, entry_px,"
                " entry_ts, entry_comm, status, exit_comm, realized)"
                " VALUES (?,?,?,?,?,?,?,?,?)", p)
        for f in funding:
            db.execute("INSERT INTO funding VALUES (?,?,?)", f)
        db.commit()
        db.close()
        return os.path.join(td, "canary_live.db")

    def _runner(self, td, canary_db):
        return BrainRunner(db_path=os.path.join(td, "brain.db"),
                           log_dir=os.path.join(td, "log"),
                           canary_db_path=canary_db)

    # 1) boş defter → hiç tüketim yok
    def test_empty_ledger_zero_consumed(self):
        with tempfile.TemporaryDirectory() as td:
            p = self._canary_db(td)
            per, total, err = self._runner(td, p)._ledger_budgets()
            self.assertIsNone(err)
            self.assertEqual(total, 0.0)
            self.assertEqual(per, {})

    # 2) CLOSED pozisyon: −realized + komisyonlar − funding
    def test_closed_position_consumed(self):
        with tempfile.TemporaryDirectory() as td:
            p = self._canary_db(td, positions=[
                ("ETHUSDT", 1, 0.8, 100.0, 1, 0.10, "CLOSED", 0.10, -3.0)])
            per, total, err = self._runner(td, p)._ledger_budgets()
            self.assertIsNone(err)
            # −(−3) + 0.10 + 0.10 = 3.20
            self.assertAlmostEqual(per[("ETHUSDT", 1)], 3.20)
            self.assertAlmostEqual(total, 3.20)

    # 3) OPEN pozisyon: en kötü durum = SL bütçesi − funding
    def test_open_position_worst_case(self):
        with tempfile.TemporaryDirectory() as td:
            p = self._canary_db(td, positions=[
                ("ETHUSDT", -1, 0.8, 100.0, 1, 0.0, "OPEN", None, 0.0)],
                funding=[(1, 5, 0.5)])           # 0.5 alınmış funding
            per, total, err = self._runner(td, p)._ledger_budgets()
            self.assertIsNone(err)
            self.assertAlmostEqual(per[("ETHUSDT", -1)],
                                   MAX_POSITION_NET_LOSS - 0.5)
            self.assertAlmostEqual(total, MAX_POSITION_NET_LOSS - 0.5)

    # 4) ödenmiş funding tüketimi ARTTIRIR (konservatif)
    def test_paid_funding_increases(self):
        with tempfile.TemporaryDirectory() as td:
            p = self._canary_db(td, positions=[
                ("ETHUSDT", 1, 0.8, 100.0, 1, 0.0, "OPEN", None, 0.0)],
                funding=[(1, 5, -0.3)])          # −0.3 ödenmiş
            per, _, err = self._runner(td, p)._ledger_budgets()
            self.assertIsNone(err)
            self.assertAlmostEqual(per[("ETHUSDT", 1)],
                                   MAX_POSITION_NET_LOSS + 0.3)

    # 5) aynı sembol+yön birikir; farklı yön ayrışır
    def test_per_symbol_direction_accumulation(self):
        with tempfile.TemporaryDirectory() as td:
            p = self._canary_db(td, positions=[
                ("ETHUSDT", 1, 0.8, 100.0, 1, 0.0, "CLOSED", 0.0, -1.0),
                ("ETHUSDT", 1, 0.8, 100.0, 2, 0.0, "CLOSED", 0.0, -1.5),
                ("ETHUSDT", -1, 0.8, 100.0, 3, 0.0, "CLOSED", 0.0, -2.0)])
            per, total, err = self._runner(td, p)._ledger_budgets()
            self.assertIsNone(err)
            self.assertAlmostEqual(per[("ETHUSDT", 1)], 2.5)
            self.assertAlmostEqual(per[("ETHUSDT", -1)], 2.0)
            self.assertAlmostEqual(total, 4.5)

    # 6) defter YOK → (None, None, gerekçe) → boyutlama fail-closed
    def test_missing_db_fail_closed(self):
        with tempfile.TemporaryDirectory() as td:
            per, total, err = self._runner(
                td, os.path.join(td, "yok.db"))._ledger_budgets()
            self.assertIsNone(per)
            self.assertIsNone(total)
            self.assertIsNotNone(err)

    # 7) sabitler tek kaynaktan (canary_risk) — operatör limitleri
    def test_budget_constants_single_source(self):
        self.assertEqual(MAX_POSITION_NET_LOSS, 5.0)
        self.assertEqual(MAX_CANARY_NET_LOSS, 10.0)


# ---------------------------------------------------------------------------
# S5-C — beyin-canlı stop tutarlılığı (görünürlük; davranış değişmez)
# ---------------------------------------------------------------------------

class TestStopConsistencyVisibility(BrainPrimaryBase):

    def _tick_with(self, **extra):
        from canary_live import set_direction_enabled
        set_direction_enabled(self.lc.db_path, 1, True, "t", "test")
        rec = dict(brain_record(SYM, 1), **extra)
        make_brain_db(self.brain_path, [rec])
        # AŞAMA 5.5 (R8): beyin kayıtları ts=NOW — saat uyumu için
        # _brain_tick (gelecek-dated kayıt BA_CLOCK_FUTURE RED olurdu)
        out = self._brain_tick()
        atts = [r for r in out if r.get("kind") == "LIVE_ENTRY_ATTEMPT"]
        decs = [r for r in out if r.get("kind") == "BRAIN_DECISION"]
        return (atts[0] if atts else None), (decs[0] if decs else None)

    # 1) beyin stop riski 5'in altında → kayıtta risk + tutarsızlık notu
    def test_brain_stop_risk_visible_when_below_live_sl(self):
        att, dec = self._tick_with(
            stop_distance_pct=3.0,
            sizing={"ok": True, "notional": 80.0, "qty": 0.8})
        self.assertIsNotNone(att)
        # emir ÖNCE gitti (davranış değişmedi) — görünürlük kayda geldi
        self.assertAlmostEqual(dec["brain_stop_risk_usdt"], 2.4)
        self.assertIn("GENİŞ", dec["stop_consistency_note"])

    # 2) beyin stop riski >= 5 → not YOK (tutarlı sınırda)
    def test_no_note_when_at_or_above_live_sl(self):
        att, dec = self._tick_with(
            stop_distance_pct=7.0,
            sizing={"ok": True, "notional": 80.0, "qty": 0.8})
        self.assertAlmostEqual(dec["brain_stop_risk_usdt"], 5.6)
        self.assertNotIn("stop_consistency_note", dec)

    # 3) stop_distance_pct yok → alan yok (geriye uyum; brain_record
    #    varsayılanı 2.0 taşır — None ile ezilir)
    def test_absent_fields_without_stop(self):
        att, dec = self._tick_with(
            stop_distance_pct=None,
            sizing={"ok": True, "notional": 80.0, "qty": 0.8})
        self.assertNotIn("brain_stop_risk_usdt", dec)
        self.assertNotIn("stop_consistency_note", dec)

    # 4) REGRESYON — not yalnız kayıt; giriş/stop davranışı DEĞİŞMEZ
    def test_note_does_not_block_entry(self):
        att, dec = self._tick_with(
            stop_distance_pct=1.0,
            sizing={"ok": True, "notional": 80.0, "qty": 0.8})
        self.assertIsNotNone(att)
        self.assertEqual(len(self.lc.rm.open_positions()), 1)
        # koruma yerleşimi değişmez: −5 USDT bütçe mesafesi
        pos = self.lc.rm.open_positions()[0]
        prot = [c for c in self.ex.post_calls
                if c["method"] == "new_algo_order"]
        self.assertGreaterEqual(len(prot), 1)


if __name__ == "__main__":
    unittest.main()
