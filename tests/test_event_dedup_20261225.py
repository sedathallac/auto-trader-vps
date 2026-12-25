"""tests/test_event_dedup_20261225.py — risk_events gürültü bastırması.

2026-12-25 sağlık taraması D5: operasyonel tekrar-gürültüsü üreten türlere
(kind) özgü (kind, detail) imza bastırması — canary_risk._event içinde,
_EVENT_DEDUP_HEARTBEAT_S listesiyle açıkça adlandırılmıştır.

Sözleşme:
  1) LİSTEDEKİ türlerden AYNI detaylı tekrarlar kalp-atışı penceresi
     içinde YAZILMAZ (bastırılır, sayılır)
  2) kalp atışında (pencere dolunca) olay TEK satırda yazılır ve detaya
     "(+N benzer olay bastırıldı)" eklenir — bilgi kaybı yok
  3) FARKLI detay = FARKLI imza → her biri bağımsız yazılır (sembol
     çeşitliliği kaybolmaz)
  4) LİSTEDE OLMAYAN türler (denetim/operatör: ENTRY_PAUSED,
     OPERATOR_RESET, PROTECTION_VERIFIED…) her oluşumda yazılır —
     davranış DEĞİŞMEZ
  5) kalp atışı sonrası sayaç sıfırlanır (yeni pencere)

Tamamen sentetik: geçici DB, ağ/borsa erişimi YOK.
"""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_risk import RiskManager  # noqa: E402  (sys.path öncesi gerekli)


def _rows(rm, kind):
    return rm.db.execute(
        "SELECT detail FROM risk_events WHERE kind=?", (kind,)).fetchall()


class EventDedupTests(unittest.TestCase):

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.rm = RiskManager(os.path.join(self._tmp.name, "t.db"))

    def tearDown(self):
        self.rm.db.close()
        self._tmp.cleanup()

    def _emit(self, kind, detail):
        # _event zamanı gerçek saatten okur — pencere kontrolü için
        # saat ilerletme yerine dedup durumunu doğrudan yaşlandır
        self.rm._event(kind, detail)

    def _age_signatures(self, kind, seconds):
        """Tüm (kind) imzalarının son yazım anını geriye kaydır."""
        for sig, (ts, n) in list(self.rm._event_dedup.items()):
            if sig.startswith(kind + ":"):
                self.rm._event_dedup[sig] = (ts - seconds * 1000, n)

    def test_1_same_detail_suppressed_within_window(self):
        for _ in range(5):
            self._emit("ENTRY_BLOCKED", "SOLUSDT OPERATIONAL_POSITION_CAP")
        rows = _rows(self.rm, "ENTRY_BLOCKED")
        self.assertEqual(len(rows), 1,
                         "aynı imza pencere içinde tek satır olmalı")

    def test_2_heartbeat_summary_carries_suppressed_count(self):
        self._emit("ENTRY_BLOCKED", "SOLUSDT OPERATIONAL_POSITION_CAP")
        for _ in range(4):
            self._emit("ENTRY_BLOCKED", "SOLUSDT OPERATIONAL_POSITION_CAP")
        # pencereyi yaşlandır → sonraki tekrar kalp atışıdır
        self._age_signatures("ENTRY_BLOCKED", 1801)
        self._emit("ENTRY_BLOCKED", "SOLUSDT OPERATIONAL_POSITION_CAP")
        rows = _rows(self.rm, "ENTRY_BLOCKED")
        self.assertEqual(len(rows), 2)
        self.assertIn("+4 benzer olay bastırıldı", rows[1][0],
                      "bastırılan sayım özette görünmeli")

    def test_3_different_detail_is_different_signature(self):
        self._emit("HYP031_WEEK_SLOT_SKIP", "RIVERUSDT hafta slotu")
        self._emit("HYP031_WEEK_SLOT_SKIP", "VVVUSDT hafta slotu")
        rows = _rows(self.rm, "HYP031_WEEK_SLOT_SKIP")
        self.assertEqual(len(rows), 2,
                         "farklı sembol = farklı imza — ikisi de yazılır")

    def test_4_audit_kinds_never_suppressed(self):
        for _ in range(10):
            self._emit("ENTRY_PAUSED", "by=monitor reason=test")
            self._emit("OPERATOR_RESET", "HALT operatör onayıyla sıfırlandı")
        self.assertEqual(len(_rows(self.rm, "ENTRY_PAUSED")), 10)
        self.assertEqual(len(_rows(self.rm, "OPERATOR_RESET")), 10)

    def test_5_counter_resets_after_heartbeat(self):
        self._emit("ENTRY_BLOCKED", "X kaynak")
        self._age_signatures("ENTRY_BLOCKED", 1801)
        self._emit("ENTRY_BLOCKED", "X kaynak")   # kalp atışı (0 bastırılmış)
        self._emit("ENTRY_BLOCKED", "X kaynak")   # yeni pencerede 1. bastırma
        self._age_signatures("ENTRY_BLOCKED", 1801)
        self._emit("ENTRY_BLOCKED", "X kaynak")   # özet: +1 (5'ten DEĞİL)
        rows = _rows(self.rm, "ENTRY_BLOCKED")
        self.assertEqual(len(rows), 3)
        self.assertIn("+1 benzer olay bastırıldı", rows[2][0])
        self.assertNotIn("+5", rows[2][0])

    def test_6_dedup_state_does_not_touch_db_when_suppressed(self):
        self._emit("TF_GATE_PROVIDER_ERROR", "AUSDT saglayici kanit URETMEDI")
        before = rm_rows = len(_rows(self.rm, "TF_GATE_PROVIDER_ERROR"))
        self._emit("TF_GATE_PROVIDER_ERROR", "AUSDT saglayici kanit URETMEDI")
        self.assertEqual(len(_rows(self.rm, "TF_GATE_PROVIDER_ERROR")),
                         before, "bastırılan olay satır üretmemeli")
        self.assertEqual(rm_rows, 1)


if __name__ == "__main__":
    unittest.main()
