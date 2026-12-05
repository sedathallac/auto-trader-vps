"""walkforward.py — nested walk-forward seçim prosedürü.

GÖREV 12 §7.6(a): dış döngü gerçek zaman sıralı; iç döngü yalnızca
EĞİTİM verisiyle parametre seçer. Purge ≥ etiket ufku (protokol: 180
bar); embargo = purge. Karıştırılmış K-fold YASAK.

Sızıntı kaynağı özellik penceresi DEĞİLDİR — ileri getiri etiketlerinin
test dönemine taşmasıdır; purge/embargo bunu keser.

Bu modül jenerik katmandır: seçim fonksiyonu (fit_fn) ve değerlendirme
fonksiyonu (eval_fn) enjekte edilir. pipeline.py bunları replay
tabanlı gerçek prosedürlerle bağlar.
"""
from __future__ import annotations

from collections.abc import Callable, Sequence


def nested_walk_forward(n_bars: int, *, warmup: int, purge: int,
                        test_block: int, min_train: int = 200,
                        expanding: bool = True
                        ) -> list[dict]:
    """Kat planı üretir (indeksler, veri YOK — saf planlama).

    Dönüş: [{fold, train_start, train_end, test_start, test_end}] —
    train_end + purge + embargo <= test_start garanti edilir.
    KURAL: train [warmup, te), test [te + purge + embargo, te + purge +
    embargo + test_block). Yeterli veri yoksa kat üretilmez (honest).
    Yalnız GENİŞLEYEN pencere desteklenir (protokol); kayan pencere
    talebi açıkça reddedilir.
    """
    if not expanding:
        raise ValueError("nested_walk_forward: yalnız genişleyen pencere "
                         "desteklenir (protokol §walk_forward)")
    embargo = purge            # protokol: embargo = purge
    folds = []
    te = warmup + min_train
    fold = 0
    while te + purge + embargo + test_block <= n_bars:
        folds.append({
            "fold": fold,
            "train_start": warmup,
            "train_end": te,
            "test_start": te + purge + embargo,
            "test_end": te + purge + embargo + test_block,
        })
        fold += 1
        te += test_block
    return folds


def run_nested_selection(folds: Sequence[dict], *, fit_fn: Callable,
                         eval_fn: Callable, select_fn: Callable
                         ) -> dict:
    """Nested seçim prosedürünü çalıştırır.

    fit_fn(train_range) → model/parametre seti (yalnız eğitim verisi)
    select_fn(candidates, train_range) → seçilen (iç döngü: eğitim
      üzerinde seçim — test bilinemez)
    eval_fn(chosen, test_range) → test sonuçları (DIŞ döngü)

    Dönüş: {folds: [{fold, selected, test_result}], oos_results}.
    Herhangi bir kat hata verirse o kat başarısız sayılır — sessiz
    geçiştirme YOK (fail-closed kat düzeyinde).
    """
    results = []
    failures = []
    for f in folds:
        try:
            candidates = fit_fn((f["train_start"], f["train_end"]))
            chosen = select_fn(candidates,
                               (f["train_start"], f["train_end"]))
            test_result = eval_fn(chosen, (f["test_start"], f["test_end"]))
            results.append({"fold": f["fold"], "selected": chosen,
                            "test_result": test_result})
        except Exception as exc:
            failures.append({"fold": f["fold"], "error": repr(exc)})
    return {"folds": results, "failures": failures,
            "n_folds_ok": len(results), "n_folds_failed": len(failures)}


def purge_ok(train_end: int, test_start: int, *, purge: int) -> bool:
    """Purge/embargo ayrığının korunduğunu doğrula (test yardımcısı)."""
    return test_start - train_end >= purge


# ---- sızıntı dedektörü (§8.2 — kanarya) ---------------------------------------

class FutureAccessDetector:
    """SIZINTI KANARYASI (§8.2): veri erişimlerini kaydeder; karar
    anından SONRA kapanmış bar erişimi YAKALANMAK ZORUNDADIR
    (yakalamazsa test BAŞARISIZDIR).

    Sözleşme: bars_closed(symbol, now_ms) yalnız close_time <= now_ms
    olan barları SERVİS EDER ve servis edilen her barı kaydeder.
    Temiz okuyucu (karar anı D'de bars_closed(now_ms=D) çağırır) hiçbir
    zaman D sonrası kapanmış bar alamaz. Sızıntı kanaryası: karar anı
    D'de geleceği okuyan kod D'den SONRA bir now ile çağrı yapar —
    leaks(D) bu erişimleri yakalar (servis edilen barın kapanış zamanı
    karar anından sonra ise LEAK).
    """

    def __init__(self, bars_by_symbol: dict):
        """bars_by_symbol: {symbol: {ts: value}} — erişilebilir depo."""
        self._data = bars_by_symbol
        self.access_log = []          # (symbol, ts, claimed_now_ms)

    def bars_closed(self, symbol: str, now_ms: int, limit: int = 500):
        """HistoricalMarketData.bars_closed sözleşmesi — yalnız
        close_time (ts + bar_ms - 1) <= now olan barları servis eder VE
        erişimi kaydeder."""
        m = self._data.get(symbol) or {}
        bar_ms = 4 * 3600 * 1000
        out = []
        for ts in sorted(m):
            if ts + bar_ms - 1 > now_ms:
                break                 # gelecek servis EDİLMEZ (ve dokunulmaz)
            out.append((ts, m[ts]))
            self.access_log.append((symbol, ts, now_ms))
            if len(out) > limit:
                out.pop(0)             # dönen liste sınırlı; kayıt TAM
        return out

    def leaks(self, now_ms: int) -> list:
        """Karar anı now_ms'ten SONRA kapanmış bar erişimleri.

        Kayıttaki her (symbol, ts): ts barının KAPANIŞ zamanı karar
        anından sonraysa → LEAK (çağıran ileriye okumuş demektir)."""
        bar_ms = 4 * 3600 * 1000
        return [(s, ts) for (s, ts, _claimed) in self.access_log
                if ts + bar_ms - 1 > now_ms]


def future_leak_canary(leaky_fn: Callable, bars_by_symbol: dict,
                       *, now_ms: int) -> dict:
    """Geleceği okuyan bir işlevi bilinçli enjekte et; dedektör
    YAKALAMALIDIR. leak_detected=False → test BAŞARISIZ (§8.2).

    leaky_fn(det): sızıntılı okuyucu — karar anı now_ms iken İLERİ bir
    zaman iddiasıyla (bars_closed(now_ms=ileri)) veri okur."""
    det = FutureAccessDetector(bars_by_symbol)
    leaky_fn(det)                      # leaky_fn det.bars_closed okur
    found = det.leaks(now_ms)
    return {"leak_detected": bool(found), "leaks": found[:20]}


def perturbation_invariance(decision_fn: Callable, base_input,
                            *, future_perturb: Callable,
                            trials: int = 5, rng=None) -> dict:
    """Nedensellik testi: gelecek barları bozunca t anındaki karar
    DEĞİŞMEMELİ.

    decision_fn(data) → karar (hash'lenebilir değer)
    future_perturb(data, rng, trial) → geleceğe bozulma uygulanmış kopya
    Dönüş: {invariant: bool, n_trials, mismatches}.
    """
    import copy
    base_out = decision_fn(copy.deepcopy(base_input))
    mismatches = []
    for t in range(trials):
        perturbed = future_perturb(copy.deepcopy(base_input), rng, t)
        out = decision_fn(perturbed)
        if out != base_out:
            mismatches.append(t)
    return {"invariant": not mismatches, "n_trials": trials,
            "mismatches": mismatches}
