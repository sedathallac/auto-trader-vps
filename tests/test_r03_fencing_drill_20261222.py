"""BÖLÜM 2 / BÖLÜM 4 — R-03 FENCING / SPLIT-BRAIN TATBİKATI (2026-12-23).

CANARY V2 gerçek-para hazırlık görevi, BÖLÜM 2.2 'Fencing/split-brain
(R-03)' senaryosu. Mevcut test envanterinde flock KARŞILIKLI DIŞLAMASI
(entry_gate_flock / canary_live.entry_gate) dolaylı olarak kullanılıyor
ama İKİ YAZICI senaryosunu doğrudan işleyen bir tatbikat YOKTU — bu
dosya o boşluğu kapatır.

Tatbikat (tamamen offline, deterministik, ağ YOK, gerçek borsa YOK):
  1. Protokol kimliği: canary_entry_auth ile canary_live AYNI kilit
     dosyasını kullanır → iki modülden gelen yazıcılar aynı flock'ta
     çekişir (tek-yazıcı protokolü).
  2. Yazıcı A kilidi tutarken yazıcı B'nin kapı alımı TimeoutError ile
     REDDEDİLİR (fail-closed) → split-brain penceresinde B emir yoluna
     GİREMEZ.
  3. Yazıcı A ÇAKARAK ölürse (os._exit — unlock YOK) çekirdek flock'u
     kendiliğinden bırakır → B kapıyı alır, recovery kesintisiz devam
     edebilir (operatör müdahalesi GEREKMEZ).

BİLİNEN KALINTI (bu testin KAPSAMI DIŞI, bilinçli beyan):
  flock karşılıklı dışlama + çöküş-serbest bırakma sağlar; EPOCH/lease
  tabanlı fencing (kilit kaybından sonra eski sahibin HAVADAKİ emrinin
  geçersiz kılınması) YOKTUR. 2.10 R-03'ün bu yarısı tasarımda A5'e
  bağlıdır ve readiness_gap_matrix.json'de açık kalır — bu test onu
  'kapatıldı' olarak göstermez.
"""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import canary_entry_auth  # noqa: E402
import canary_live         # noqa: E402

PY = sys.executable

# Yazıcı A (çocuk süreç) betiği: ÜRETİM entry_gate protokolüyle özdeş
# (aynı dosya, fcntl.flock LOCK_EX|LOCK_NB — canary_live.py L486+).
_HOLDER_SCRIPT = r"""
import fcntl, os, sys, time
lock_path, ready_path, crash_path = sys.argv[1], sys.argv[2], sys.argv[3]
f = open(lock_path, "w")
fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
with open(ready_path, "w") as fh:
    fh.write(str(os.getpid()))
deadline = time.time() + 15
while not os.path.exists(crash_path) and time.time() < deadline:
    time.sleep(0.02)
os._exit(137)   # bilinçli: unlock YOK — çekirdek flock'u bırakmalı
"""


class R03FencingDrillBase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(prefix="r03-drill-")
        self.db_path = os.path.join(self.tmp.name, "bot.db")
        self.lock_path = canary_entry_auth.entry_gate_lock_path(self.db_path)
        self.ready_path = os.path.join(self.tmp.name, "ready")
        self.crash_path = os.path.join(self.tmp.name, "crash-now")

    def tearDown(self):
        self.tmp.cleanup()

    def _spawn_holder(self):
        """Yazıcı A: kilidi alır, ready dosyasını yazar, crash dosyasını
        bekler. Dönüş: Popen."""
        proc = subprocess.Popen(
            [PY, "-c", _HOLDER_SCRIPT,
             self.lock_path, self.ready_path, self.crash_path],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.assertTrue(self._wait_file(self.ready_path, 10.0),
                        "yazıcı A kilidi alamadı (ready sinyali yok)")
        return proc

    @staticmethod
    def _wait_file(path, timeout_s):
        deadline = time.monotonic() + timeout_s
        while time.monotonic() < deadline:
            if os.path.exists(path):
                return True
            time.sleep(0.02)
        return False


class TestProtocolIdentity(R03FencingDrillBase):
    def test_entry_auth_and_live_share_lock_file(self):
        """İki modülün kilit yolu AYNI olmalı — aksi halde iki ayrı
        yazıcı sınıfı doğar (gerçek split-brain)."""
        self.assertEqual(
            canary_entry_auth.entry_gate_lock_path(self.db_path),
            canary_live.entry_gate_lock_path(self.db_path))


class TestTwoWriterScenario(R03FencingDrillBase):
    def test_second_writer_fail_closed_while_holder_alive(self):
        """Yazıcı A yaşarken yazıcı B (üretim entry_gate_flock'u) kapıyı
        ALAMAMALI — TimeoutError, sessiz bekleme/emir yolu YOK."""
        holder = self._spawn_holder()
        try:
            t0 = time.monotonic()
            with self.assertRaises(TimeoutError):
                with canary_entry_auth.entry_gate_flock(
                        self.db_path, timeout_s=1.0):
                    self.fail("kilit alınmamalıydı")
            self.assertGreaterEqual(time.monotonic() - t0, 0.5,
                                    "fail-closed erken döndü (kilidi "
                                    "gerçekten beklemedi)")
        finally:
            with open(self.crash_path, "w"):
                pass
            holder.wait(timeout=10)

    def test_holder_crash_kernel_releases_and_recovery_proceeds(self):
        """Yazıcı A os._exit ile ölür (unlock YOK): çekirdek flock'u
        bırakır; yazıcı B kapıyı alır → recovery operatör müdahalesi
        OLMADAN ilerleyebilir."""
        holder = self._spawn_holder()
        # B önce REDDİDİİ doğrula (A gerçekten tutuyor)
        with self.assertRaises(TimeoutError):
            with canary_entry_auth.entry_gate_flock(
                    self.db_path, timeout_s=0.5):
                pass
        # A'yi çökert
        with open(self.crash_path, "w"):
            pass
        holder.wait(timeout=10)
        self.assertNotEqual(holder.returncode, 0, "çocuk normal çıkmalı "
                            "değildi (crash senaryosu bozuldu)")
        # B artık alabilmeli
        with canary_entry_auth.entry_gate_flock(self.db_path,
                                                timeout_s=5.0):
            pass

    def test_clean_release_allows_next_writer(self):
        """Temiz bırakma (bağlam yöneticisi çıkışı) sonrası sıradaki
        yazıcı kapıyı alır."""
        with canary_entry_auth.entry_gate_flock(self.db_path,
                                                timeout_s=5.0):
            pass
        with canary_entry_auth.entry_gate_flock(self.db_path,
                                                timeout_s=5.0):
            pass


if __name__ == "__main__":
    unittest.main()
