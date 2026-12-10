"""TALİMAT (kalan işler) §3.2 — -2011 REGRESYON KORUMA TESTLERİ.

Ders (2026-12-10, ea870cf içinde düzeltildi): _progress_exit query_order
dalına `except (ExchangeUnavailable, BinanceApiError)` eklenmesi, SONRAKİ
`except BinanceApiError as e: if e.is_unknown_order()` maddesini erişilemez
kılmıştı — Binance -2011 "unknown order / hiç ulaşmadı" kurtarma yolu ölü
koddü. Bu dosya o sınıf hatayı KALICI regression test setine bağlar:

  R1: -2011 özel çözüm yolu ÇALIŞIYOR (never applied → intent kapanır →
      positionRisk kanıtıyla yeni DOĞRULANMIŞ intent).
  R2: -2011 DIŞI BinanceApiError (ör. -2015) → körlemesine yeni EXIT POST
      YOK; aşama-etiketli görünür olay (EXIT_QUERY_API_ERROR); istisna
      yükselmez; pozisyon CLOSED yazılmaz.
  R3: ExchangeUnavailable → belirsizlik/erişilebilirlik politikası korunur
      (bekle; körlemesine POST yok; istisna yükselmez).
  R4: STATİK gölgeleme taraması — canary_live.py içinde HİÇBİR except
      maddesi, aynı try bloğunda ÖNCEKİ bir maddenin yakaladığı sınıfı
      (tek başına veya tuple içinde) tekrar tek-başına yakalamaya
      çalışmaz (erişilemez dal = regresyon sınıfı).

Koşum: bot-tooling venv — python -m pytest tests/test_exit_query_regression_
20261210.py -q (numpy GEREKMEZ). Ağ çağrısı YOK (FakeExchange).
"""
import ast
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_exchange import BinanceApiError, ExchangeUnavailable
from tests.blok28_1_fake import (FakeExchange, FakeClock, make_canary, prime,
                                 open_one, loss_mark)

E2015 = (-2015, "Invalid API-key, IP, or permissions for action.")
E1003 = (-1003, "Too much request weight.")


def cancel_protection(ex, cid):
    """Korumayı 'dışarıdan' iptal et (senaryo: borsada biri sildi)."""
    ex.algos[cid]["status"] = "CANCELED"


def exit_posts(ex):
    return [c for c in ex.post_calls
            if c["method"] == "new_order" and c["reduce_only"]]


def events(lc, kind):
    return lc.rm.db.execute(
        "SELECT detail FROM risk_events WHERE kind=?", (kind,)).fetchall()


class ExitQueryRegressionTests(unittest.TestCase):
    """§3.2 — dört ayrı kanıt (R1-R3 bu sınıf; R4 ayrı sınıf)."""

    def setUp(self):
        import tempfile
        self.tmp = tempfile.TemporaryDirectory()
        self.clock = FakeClock()
        self.ex = FakeExchange(clock_ms=self.clock)
        self.lc = make_canary(self.tmp.name, self.ex)
        prime(self.lc)

    def tearDown(self):
        self.tmp.cleanup()

    def _lp(self, pos_id):
        return self.lc._live_pos_row(pos_id)

    def _drive_to_exit_unknown(self):
        """Pozisyonu -5.00 zararla SAFE_EXIT → EXIT_UNKNOWN'a sürükler.

        C281X1n1 UYGULANMAZ (no_apply) → initiate UNKNOWN döner; tek
        çıkış POST'u gitmiş olur."""
        rec = open_one(self.lc)
        cancel_protection(self.ex, "C281P1")
        self.clock.advance(10_000)
        m = loss_mark(self.lc, rec["pos_id"], 5.00)   # net zarar -5.00
        self.ex.set_mark("ETHUSDT", m)
        self.lc.rm.update_mark("ETHUSDT", m, self.clock())
        self.ex.no_apply_timeouts.add("C281X1n1")     # UYGULANMAZ → UNKNOWN
        r = self.lc.initiate_risk_exit(rec["pos_id"], "POSITION_LOSS_LIMIT")
        self.assertEqual(r["status"], "EXIT_UNKNOWN")
        self.assertEqual(len(exit_posts(self.ex)), 1)  # yalnız ilk intent
        return rec

    # ---- R1: -2011 kurtarma yolu ÇALIŞIYOR -----------------------------------

    def test_r1_unknown_order_minus2011_recovery_path_alive(self):
        """-2011 (emir borsada HİÇ yok) → intent kapanır, positionRisk
        okunur, hâlâ açıksa DOĞRULANMIŞ kalan için YENİ idempotent intent.

        Bu, gölgeleme regresyonunun öldürdüğü yoldur: except maddesi öne
        alınmazsa bu test FAIL eder (yol erişilemez kalır)."""
        rec = self._drive_to_exit_unknown()
        self.assertEqual(self._lp(rec["pos_id"])["exit_status"], "EXIT_UNKNOWN")
        # sorgu → -2011 (emir yok) → positionRisk → hâlâ açık → UNCONFIRMED
        self.lc.risk_tick()
        lp = self._lp(rec["pos_id"])
        self.assertIn(lp["exit_status"],
                      ("EXIT_PENDING_UNCONFIRMED", "EXIT_UNKNOWN"),
                      "-2011 dalı çalışmalı: never-applied çözümlemesi")
        o = self.lc._order_row("C281X1n1")
        self.assertEqual(o["status"], "CANCELED")
        self.assertIn("never applied", str(o.get("result") or ""))
        # çözüm: DOĞRULANMIŞ kalan için YENİ idempotent intent (§2.3 izinli)
        self.clock.advance(10_000)
        self.lc.risk_tick()
        pos = self.lc.rm._pos(rec["pos_id"])
        self.assertEqual(pos["status"], "CLOSED")
        cids = [c["client_order_id"] for c in exit_posts(self.ex)]
        self.assertEqual(cids, ["C281X1n1", "C281X1n2"],
                         "yeni intent n2 — körlemesine değil, kanıtlı")

    # ---- R2: -2011 DIŞI BinanceApiError → körlemesine POST YOK ----------------

    def test_r2_query_api_error_minus2015_no_blind_exit_post(self):
        """-2015 (kimlik) query_order'da → beklenen: EXIT_QUERY_API_ERROR
        görünür olayı, İKİNCİ bir çıkış POST'u YOK, pozisyon CLOSED değil,
        risk_tick istisna YÜKSELTMEZ."""
        rec = self._drive_to_exit_unknown()
        self.assertEqual(self._lp(rec["pos_id"])["exit_status"], "EXIT_UNKNOWN")

        orig = self.ex.query_order

        def raise_2015(*a, **k):
            raise BinanceApiError(*E2015)
        self.ex.query_order = raise_2015
        try:
            cyc = self.lc.risk_tick()          # PATLAMAMALI
        finally:
            self.ex.query_order = orig
        self.assertIsInstance(cyc, dict)
        self.assertEqual(len(exit_posts(self.ex)), 1,
                         "-2011 dışı hatada körlemesine yeni EXIT POST yok")
        self.assertTrue(events(self.lc, "EXIT_QUERY_API_ERROR"),
                        "aşama-etiketli görünür olay yazılmalı")
        pos = self.lc.rm._pos(rec["pos_id"])
        self.assertNotEqual(pos["status"], "CLOSED",
                            "sorgulanamayan emir için CLOSED yazılmaz")
        self.assertEqual(self._lp(rec["pos_id"])["exit_status"], "EXIT_UNKNOWN")

    def test_r2b_query_api_error_minus1003_no_blind_exit_post(self):
        """Aynı sözleşme -1003 (rate limit) için de — kod sınıfından
        bağımsız, yalnız -2011 'never applied' ayrıcalıklıdır."""
        rec = self._drive_to_exit_unknown()
        orig = self.ex.query_order

        def raise_1003(*a, **k):
            raise BinanceApiError(*E1003)
        self.ex.query_order = raise_1003
        try:
            cyc = self.lc.risk_tick()
        finally:
            self.ex.query_order = orig
        self.assertIsInstance(cyc, dict)
        self.assertEqual(len(exit_posts(self.ex)), 1)
        self.assertTrue(events(self.lc, "EXIT_QUERY_API_ERROR"))
        self.assertEqual(self._lp(rec["pos_id"])["exit_status"], "EXIT_UNKNOWN")

    # ---- R3: ExchangeUnavailable → bekle politikası ---------------------------

    def test_r3_query_unavailable_waits_no_post_no_raise(self):
        """EU (belirsiz ağ) → beklenir: yeni POST yok, istisna yok,
        durum EXIT_UNKNOWN kalır (sonraki tick yeniden denenir)."""
        rec = self._drive_to_exit_unknown()
        orig = self.ex.query_order

        def raise_eu(*a, **k):
            raise ExchangeUnavailable("simulated network outage")
        self.ex.query_order = raise_eu
        try:
            cyc = self.lc.risk_tick()
        finally:
            self.ex.query_order = orig
        self.assertIsInstance(cyc, dict, "EU politikası: tick ölmez")
        self.assertEqual(len(exit_posts(self.ex)), 1,
                         "belirsiz sonuçta körlemesine POST yok")
        self.assertEqual(self._lp(rec["pos_id"])["exit_status"], "EXIT_UNKNOWN")
        pos = self.lc.rm._pos(rec["pos_id"])
        self.assertNotEqual(pos["status"], "CLOSED")


class ExceptShadowingStaticTests(unittest.TestCase):
    """R4 — STATİK gölgeleme taraması (AST).

    Bir try bloğunda ÖNCEKİ except maddesi S sınıfını (tek başına veya
    tuple elemanı olarak) yakalıyorsa, SONRAKİ bir maddenin S'i tek
    başına yakalaması erişilemez koddur — ea870cf öncesi tam olarak bu
    sınıf hata -2011 yolunu susturdu. Tarama canary_live.py ve
    canary_exchange.py üzerinden çalışır; adların canary_exchange'den
    çözümlenmesiyle yalnız BİLİNEN sınıflar denetlenir (bilinmeyen ad
    sessizce atlanır — yanlış pozitif üretmez)."""

    ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

    def _known_exception_names(self):
        import canary_exchange as ce
        names = set()
        for n in ("ExchangeError", "ExchangeUnavailable",
                  "BinanceApiError", "UnknownResult"):
            cls = getattr(ce, n, None)
            if cls is not None:
                names.add(cls.__name__)
        return names

    def _scan_file(self, path, known):
        with open(path, encoding="utf-8") as f:
            tree = ast.parse(f.read(), filename=path)
        problems = []
        for node in ast.walk(tree):
            if not isinstance(node, ast.Try):
                continue
            caught = []          # bu try'da şimdiye dek yakalanan sınıf adları
            for handler in node.handlers:
                names = []
                t = handler.type
                if isinstance(t, ast.Name):
                    names = [t.id]
                elif isinstance(t, ast.Tuple):
                    names = [e.id for e in t.elts
                             if isinstance(e, ast.Name)]
                known_names = [n for n in names if n in known]
                shadowed = sorted(set(known_names) & set(caught))
                if shadowed:
                    problems.append(
                        f"{os.path.basename(path)}:{handler.lineno}: "
                        f"except {', '.join(names) if len(names) != 1 else names[0]}"
                        f" — şu sınıflar önceki maddede zaten yakalandı: "
                        f"{', '.join(shadowed)} (erişilemez dal)")
                caught.extend(known_names)
        return problems

    def test_r4_no_except_clause_shadows_earlier_sibling(self):
        known = self._known_exception_names()
        self.assertTrue(known, "bilinen exception adları çözümlenmeli")
        problems = []
        for fname in ("canary_live.py", "canary_exchange.py",
                      "canary_runner.py", "canary_tf_gate.py"):
            path = os.path.join(self.ROOT, fname)
            if os.path.exists(path):
                problems.extend(self._scan_file(path, known))
        self.assertEqual(problems, [],
                         "except gölgeleme regresyonu:\n" + "\n".join(problems))


if __name__ == "__main__":
    unittest.main()
