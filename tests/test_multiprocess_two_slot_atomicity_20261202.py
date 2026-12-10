"""tests/test_multiprocess_two_slot_atomicity_20261202.py — SON DOĞRULAMA
2026-12-02 §3 (P0): İKİ SLOT ATOMİKLİĞİ — AYRI İŞLETİM SİSTEMİ SÜREÇLERİ.

Neden bu test var: tests/test_operational_two_position_cap_20261202.py::
test_06 eşzamanlılık testi TEK sürecin THREAD'leridir (threading.Barrier)
— serileştirmeyi _entry_lock (RLock) + entry_gate flock birlikte sağlar;
ancak süreç içi thread testi SÜREÇLER-ARASI atomiklik kanıtı DEĞİLDİR.
Üretim kilidi: entry_gate() = fcntl.flock(LOCK_EX) — <db>.entry-gate.lock
üzerinde GERÇEK işletim sistemi düzeyi süreçler-arası kilit
(canary_live.py:383). Bu test o kilidi AYRI PROCES'lerle doğrular.

Mimari (görev §3 zorunlulukları):
  - Ana süreç izole geçici dizin + geçici DB kurar, 1 doğrulanmış pozisyon
    açar (slot 1) — boş DB'den yarışan ilk girişler first-position kapısıyla
    bloklanırdı; burada ölçülen SON slot yarışıdır.
  - 3 AYRI process (multiprocessing.Process, fork) AYNI DB üzerinde
    LiveCanary kurar (gerçek üretim kurulumu: filtreler + likidasyon
    modeli + entry_policy) — kendi FakeExchange'i ve kendi log dizini.
  - multiprocessing.Barrier(3): üçü de kurulumu bitirip kapıda buluşur;
    yarış zamanlaması sleep'e DEĞİL barrier'e dayanır (deterministik
    başlangıç; kazanan rastgele, değişmezler değil).
  - Her process try_entry çağırır (gerçek üretim rezervasyon + kilit
    kodu — amaçlı kilit YOK). Emir gönderimi FakeExchange üzerinde
    sayılır (mock/stub — gerçek borsa çağrısı YOK).
  - Sonuç JSON dosyasına yazılır; ana süreç DB'den ve dosyalardan
    doğrular.

Değişmezler (her yinelemede, süreçlerin başlama sırasından bağımsız):
  - Çocuklar arasında TAM 1 FILLED; 2 BLOCKED.
  - Kaybedenlerin ret gerekçesi açıkça OPERATIONAL_POSITION_CAP +
    "dolu slot 2".
  - TOPLAM giriş POST girişimi ≤ 2 (ana ETH + kazanan çocuk).
  - DB'de TAM 2 ENTRY rezervasyon zinciri, 2 pozisyon, dolu slot 2.
  - 3 yineleme (tekrarlanabilirlik).

Ortam: FakeExchange + geçici DB (tamamen sentetik — gerçek Binance/canlı
DB erişimi YOK; görev §1).
"""
import json
import multiprocessing
import os
import sys
import tempfile
import traceback
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.blok28_1_fake import FakeClock, FakeExchange, T0, \
    grant_entry_auth, make_canary, prime

H = 3600_000                    # saat (ms) — bar_ts ofsetleri için

# yarışan çocuk sembolleri (notional'lar MAX_TOTAL_NOTIONAL=100 içinde:
# tohum ETH 50 + kazanan 25/20 → toplam ≤ 75)
CHILD_SPECS = (("SOLUSDT", T0 + 5 * H, 25),
               ("LINKUSDT", T0 + 6 * H, 25),
               ("BNBUSDT", T0 + 7 * H, 20))

ITERATIONS = 3                  # tekrarlanabilirlik yineleme sayısı


def _child_entry_posts(ex, baseline):
    """Bu çocuğun fork SONRASI gönderdiği GIRIŞ POST'ları (reduce-only
    ÇIKIŞ hariç). `ex` ebeveynin bellek kopyası olduğundan post_calls
    ebeveyn geçmişini de taşır — yalnız `baseline` sonrası çağrılar bu
    sürecin kendi POST'larıdır."""
    return [c for c in ex.post_calls[baseline:]
            if c["method"] == "new_order" and not c.get("reduce_only")]


def _make_child_canary(db_path, log_dir, ex):
    """Çocuk sürecin LiveCanary'i — GERÇEK üretim kurulumu (make_canary
    eşdeğeri; yalnızca log dizini süreç başına ayrılır ki JSONL ekleri
    süreçler-arası karışmasın). `ex` ebeveyn süreçten fork'la KOPYALANMIŞ
    FakeExchange'tir (tohum pozisyonu/koruması dahil gerçek borsa durumu
    yansıması) — fork bellek kopyası verildiğinden pickle gerekmez ve
    çocuk üzerindeki değişiklikler ebeveyne/kardeşlere SIZMAZ."""
    import canary_quality as cq
    from canary_live import LiveCanary
    from canary_liquidation import (LiquidationModel,
                                    parse_leverage_brackets,
                                    POSITION_MODE_ONEWAY)
    liq = LiquidationModel(
        brackets_by_symbol=parse_leverage_brackets(ex.brackets_raw),
        margin_modes=ex.margin_modes, leverages=ex.leverages,
        position_mode=POSITION_MODE_ONEWAY, wallet_usdt=ex.wallet)
    # AŞAMA 5 (2026-12-10): bu test flock altında cap=2 SLOT
    # ATOMİKLİĞİNİ ölçer, üçlü yön kapısını DEĞİL — TF kapısı katmanı
    # TF_GATE_REQUIRED varsayılanıyla test_tf_gate_integration_
    # 20261210.py'de AYRICA kanıtlanır. Bu yüzden kapı burada OFF
    # (test fabrikası varsayanı; üretim canary_runner'da REQUIRED).
    from canary_tf_gate import TF_GATE_OFF
    lc = LiveCanary(db_path, ex, symbols=ex.symbols, t0_ms=T0,
                    filters=ex.filters, liq_model=liq,
                    clock_ms=ex._clock, log_dir=log_dir,
                    entry_policy=cq.ENTRY_POLICY_FLIP_ONLY,
                    tf_gate_mode=TF_GATE_OFF)
    # AŞAMA 5.5 R2 (C1 teşhis #9-#11, kapanış düzeltmesi): grant
    # süreç-ÖRNEĞİNE bağlıdır ve entry_auth_state TABLOSU SİNGLETON'dur
    # (tek satır — grant_entry_auth DELETE+INSERT yazar). Üç çocuk her
    # biri KENDİ örneğine grant yazsa yalnız SON yazan geçerli olur;
    # diğer ikisi INSTANCE_MISMATCH ile bloklanır ve test ASIL amacına
    # (slot yarışı) HİÇ ulaşamaz (koşulsal kanıt: C1 kapanış §3.3 debug
    # koşumu — 1 FILLED + 2 auth-ret; üretim doğru, test tasarımı
    # uyumsuz). Bu testin AMACI yetki DEĞİL, flock altında cap=2 SLOT
    # ATOMİKLİĞİDİR; yetki-instance bağlaması sözleşmesi
    # test_entry_auth_5_5_20261204.py:289-291'de AYRICA kanıtlanır.
    # Fixture bu yüzden üç çocuğun örnek kimliğini PAYLAŞTIRIR: gerçek
    # kurulum + gerçek grant yolu + status()'un TAM doğrulama zinciri
    # (HMAC + instance + TTL) aynen işletilir; yalnızca instance DEĞERİ
    # ortak sabitlenir — üç süreç aynı yarışta kapıdan geçer ve ölçülen
    # yeniden entry_gate flock + OPERATIONAL_POSITION_CAP olur.
    shared_inst = "mp-two-slot-fixture-shared-instance"
    lc._process_instance = shared_inst
    lc._set_state("entry_auth_instance", shared_inst)
    grant_entry_auth(lc)
    return lc, ex


def _child_worker(db_path, workdir, idx, symbol, bar_ts, notional, now_ms,
                  ex, barrier, result_path):
    """Çocuk süreç gövdesi: kurulum + kendi mutabakatı → barrier →
    try_entry → JSON sonuç.

    LiveCanary.__init__ reconciled_ok'yi KASITLI sıfırlar (canary_live.py
    'önceki sürecin reconciled_ok değeri miras ALINMAZ') — her çocuk kendi
    startup_reconcile() kanıtını üretir (üretim restart sözleşmesi)."""
    try:
        log_dir = os.path.join(workdir, f"child{idx}")
        os.makedirs(log_dir, exist_ok=True)
        lc, ex = _make_child_canary(db_path, log_dir, ex)
        rec_rc = lc.startup_reconcile()
        # marklar taze (kendi FakeExchange kopyası üzerinde — liq/mark
        # kapıları için; durum anahtarları PAYLAŞILAN DB'den okunur)
        for s in ex.symbols:
            ex.set_mark(s, 100.0)
            lc.rm.update_mark(s, 100.0, now_ms)
        # R3-P0 (2026-12-09): üretim run() sırasının birebir izi —
        # startup_reconcile → İLK risk_tick → ancak sonra entry. Koruma
        # sağlığı (R3-P0) bu süreçte ilk başarılı koruma değerlendirmesiyle
        # doğrulanır; bu fixture değişikliği testin İDDİASINI zayıltmaz
        # (hâlâ 3 süreç 2 slot için yarışıyor; yalnızca başlangıç sözleşmesi
        # üretimle hizalanır).
        lc.risk_tick(now_ms)
        # bu sürecin KENDİ POST'larını ölçmek için taban çizgisi (fork
        # kopyası ebeveynin post_calls geçmişini de taşır)
        posts_baseline = len(ex.post_calls)
        # kapıda buluş: üçü de HAZIR olunca aynı anda try_entry'e girer
        barrier.wait(timeout=60)
        rec = lc.try_entry(symbol, 1, 100.0, bar_ts, now_ms,
                           decision_id=f"MP-{idx}-{symbol}",
                           notional=notional)[0]
        result = {"symbol": symbol, "result": rec["result"],
                  "blockers": rec.get("blockers", []),
                  "entry_posts": len(_child_entry_posts(ex, posts_baseline)),
                  "reconcile": rec_rc.get("result"),
                  "pid": os.getpid()}
    except Exception:
        result = {"symbol": symbol, "error": traceback.format_exc(),
                  "pid": os.getpid()}
    with open(result_path, "w") as f:
        json.dump(result, f)


class MultiprocessTwoSlotAtomicityTests(unittest.TestCase):
    """3 ayrı OS süreci son slot için yarışır — en fazla 2 rezervasyon."""

    def _run_one_race(self):
        """Tek yarış yinelemesi; dict olarak değişmez kanıtları döndürür."""
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        workdir = tmp.name
        db_path = os.path.join(workdir, "canary_live.db")

        # --- ana süreç: izole DB + tohum pozisyon (slot 1) ---------------
        clock = FakeClock()
        ex = FakeExchange(clock_ms=clock)
        lc = make_canary(workdir, ex)
        prime(lc)
        seed = lc.try_entry("ETHUSDT", 1, 100.0, T0 + 4 * H, clock(),
                            notional=50)[0]
        self.assertEqual(seed["result"], "FILLED")
        clock.advance(60_000)                  # 30s koruma kadansını aş
        now_ms = clock()
        for s in ex.symbols:
            ex.set_mark(s, 100.0)
            lc.rm.update_mark(s, 100.0, now_ms)
        lc.risk_tick()                         # koruma doğrulandı
        from canary_live import P_VERIFIED
        self.assertEqual(lc._live_pos_row(seed["pos_id"])
                         ["protection_status"], P_VERIFIED)
        self.assertEqual(lc._operational_entry_slots()[0], 1)

        # --- 3 ayrı süreç: barrier ile eşzamanlı try_entry ---------------
        ctx = multiprocessing.get_context("fork")
        barrier = ctx.Barrier(len(CHILD_SPECS))
        procs, paths = [], []
        for idx, (symbol, bar_ts, notional) in enumerate(CHILD_SPECS):
            rp = os.path.join(workdir, f"result{idx}.json")
            paths.append(rp)
            procs.append(ctx.Process(
                target=_child_worker,
                args=(db_path, workdir, idx, symbol, bar_ts, notional,
                      now_ms, ex, barrier, rp)))
        for p in procs:
            p.start()
        for p in procs:
            p.join(timeout=120)
        for p in procs:
            self.assertFalse(p.is_alive(),
                             f"çocuk süreç 120s içinde bitmedi (pid {p.pid})")

        # --- sonuçları topla ----------------------------------------------
        results = []
        for rp in paths:
            self.assertTrue(os.path.exists(rp), f"sonuç dosyası yok: {rp}")
            with open(rp) as f:
                results.append(json.load(f))
        for r in results:
            self.assertNotIn("error", r,
                             f"çocuk süreç hata verdi: {r.get('error')}")
            # her çocuk kendi startup mutabakatını KANITLADI (üretim
            # restart sözleşmesi — reconciled_ok miras alınmaz)
            self.assertEqual(r.get("reconcile"), "OK",
                             f"çocuk mutabakatı başarısız: {r}")
        return lc, results

    def test_three_separate_processes_max_two_reservations(self):
        for it in range(ITERATIONS):
            with self.subTest(iteration=it):
                lc, results = self._run_one_race()
                # 3 AYRI süreçten TAM 1'i doldurabildi; 2'si bloklandı
                filled = [r for r in results if r["result"] == "FILLED"]
                losers = [r for r in results if r["result"] != "FILLED"]
                self.assertEqual(len(filled), 1)
                self.assertEqual(len(losers), 2)
                # farklı süreçler (kanıt: ayrı pid'ler)
                self.assertEqual(len({r["pid"] for r in results}), 3)
                self.assertNotEqual(filled[0]["pid"], os.getpid())
                # kaybedenler AÇIK ve ANLAŞILIR cap gerekçesiyle engellendi
                for r in losers:
                    self.assertEqual(r["result"], "BLOCKED")
                    joined = " ".join(r["blockers"])
                    self.assertIn("OPERATIONAL_POSITION_CAP", joined)
                    self.assertIn("dolu slot 2", joined)
                # POST: çocukların TOPLAM giriş denemesi TAM 1 (kazanan);
                # kaybedenler emir GÖNDERMEDİ
                self.assertEqual(sum(r["entry_posts"] for r in results), 1)
                # DB (paylaşılan, salt-durum): TAM 2 rezervasyon zinciri
                # (tohum + kazanan), 2 pozisyon, dolu slot 2 — HİÇBİR
                # koşulda 2'yi aşmıyor
                rows = lc._db_execute(
                    "SELECT client_id, status FROM live_orders "
                    "WHERE kind='ENTRY' ORDER BY created_ts").fetchall()
                self.assertEqual(len(rows), 2)
                self.assertEqual({r[1] for r in rows}, {"FILLED"})
                self.assertEqual(len(lc.rm.open_positions()), 2)
                self.assertEqual(lc._operational_entry_slots()[0], 2)


if __name__ == "__main__":
    unittest.main()
