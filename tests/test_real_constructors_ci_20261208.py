"""tests/test_real_constructors_ci_20261208.py — Talimat E §5 CI kapısı
G5: GERÇEK constructor testi.

Neden var: geçmişte bir CI testi `__new__` bypass'ı ile sınıf kurulumunu
atladı — test yeşil göründü, gerçek `__init__` hiç çalışmadı
(ci_deploy_gate_design §A). Bu dosya korunan dört üretim sınıfını
`__new__` KULLANMADAN, gerçek `__init__` yollarıyla kurar:

  - LiveCanary        (canary_live.py)      — evren zorunlu + fail-closed
  - RiskManager       (canary_risk.py)      — şema + WAL + geçişler
  - EntryAuthStore    (canary_entry_auth.py)— ensure_schema
  - BinanceFuturesClient (canary_exchange.py) — SADECE imza kurulumu;
    hiçbir ağ isteği ATMAZ (session enjekte edilir, requests bağlı
    DEĞİLDİR)

Ağ YOK; gerçek anahtar YOK (rastgele 16+ bayt test değeri); canlı
sistem etkisi YOK. Tümü tmp dizinde.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_exchange import BinanceFuturesClient  # noqa: E402
from canary_live import LiveCanary  # noqa: E402
from canary_risk import RiskManager  # noqa: E402
from canary_entry_auth import EntryAuthStore  # noqa: E402
from tests.blok28_1_fake import FakeExchange  # noqa: E402


class _NoNetSession:
    """requests.Session yedeği — herhangi bir istek DENEMESİ bile
    testi kırmızıya çevirir (ağ çıkışı YASAK)."""

    def request(self, *a, **kw):                     # noqa: ANN001
        raise AssertionError("G5: ağ isteği DENENDİ — constructor "
                             "testinde ağ YASAK")

    def get(self, *a, **kw):
        raise AssertionError("G5: ağ isteği DENENDİ")

    def post(self, *a, **kw):
        raise AssertionError("G5: ağ isteği DENENDİ")

    def close(self):
        pass


class RealConstructorTests(unittest.TestCase):

    def test_livecanary_real_init(self):
        """Gerçek __init__: evren zorunlu, boş evren RED, tmp DB şeması."""
        with tempfile.TemporaryDirectory() as td:
            ex = FakeExchange(symbols=["TESTUSDT"])
            lc = LiveCanary(db_path=os.path.join(td, "canary.db"),
                            exchange=ex, symbols=["TESTUSDT"],
                            log_dir=td)
            self.assertEqual(lc.symbols, ["TESTUSDT"])
            self.assertTrue(os.path.exists(os.path.join(td, "canary.db")))
            # boş evren fail-closed (ikinci savunma katmanı)
            with self.assertRaises(ValueError):
                LiveCanary(db_path=os.path.join(td, "c2.db"), exchange=ex,
                           symbols=[], log_dir=td)

    def test_riskmanager_real_init(self):
        """Gerçek __init__: SQLite WAL + şema + eski-DB geçişleri."""
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "risk.db")
            rm = RiskManager(db)
            mode = rm.db.execute(
                "PRAGMA journal_mode").fetchone()[0]
            self.assertEqual(mode.lower(), "wal")
            tables = {r[0] for r in rm.db.execute(
                "SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn("positions", tables)
            # ikinci kurulum — geçişler idempotent (sütun zaten var)
            rm2 = RiskManager(db)
            self.assertIn("entry_comm_status", {
                r[1] for r in rm2.db.execute(
                    "PRAGMA table_info(positions)")})

    def test_entryauthstore_real_init(self):
        """Gerçek __init__ + ensure_schema: şema oluşur (kısa ömürlü
        bağlantı — R11); ikinci kurulum/şema çakışmaz; anahtar DOSYASI
        grant yapılmadan ÜRETİLMEZ (karar yolu anahtar üretmez)."""
        import sqlite3
        with tempfile.TemporaryDirectory() as td:
            db = os.path.join(td, "auth.db")
            st = EntryAuthStore(db)
            st.ensure_schema()
            with sqlite3.connect(db) as conn:
                tables = {r[0] for r in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
            self.assertIn("entry_auth_state", tables)
            self.assertIn("entry_auth_audit", tables)
            st2 = EntryAuthStore(db)
            st2.ensure_schema()                   # idempotent
            # grant YOK → status OFF (fail-closed) ve anahtar dosyası yok
            self.assertIsNone(st2._load_key())
            status = st2.status(now_ms=1_700_000_000_000)
            self.assertFalse(status.authorized)   # grant YOK → OFF

    def test_binancefuturesclient_real_init_no_net(self):
        """Gerçek __init__: imza kurulumu; enjekte edilen session ÜZERİNDEN
        bile tek istek ATMAZ. Anahtarlar TEST değeri (gerçek DEĞİL)."""
        sess = _NoNetSession()
        cl = BinanceFuturesClient(
            api_key="x" * 24, api_secret="y" * 24,
            base_url="https://invalid.invalid",
            session=sess)
        self.assertEqual(len(cl.api_key), 24)
        # _sign saf hesaptır — ağ YOK, deterministik HMAC
        sig = cl._sign({"symbol": "BTCUSDT", "timestamp": 1})
        self.assertIn("signature=", sig)
        # imza deterministik (aynı girdi → aynı çıktı)
        self.assertEqual(sig, cl._sign({"symbol": "BTCUSDT",
                                        "timestamp": 1}))


if __name__ == "__main__":
    unittest.main()
