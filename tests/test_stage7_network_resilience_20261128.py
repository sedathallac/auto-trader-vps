"""CANARY MASTER AŞAMA 7 (P1) 2026-11-28 — AĞ DAYANIKLILIĞI testleri:
GET retry (HTTPAdapter yok), rate limit (429/418), -1021 timestamp.

Yalnızca BU aşamanın YENİ senaryoları (önceki paketler TEKRAR
ÇALIŞTIRILMAZ — Aşama 10 tam suite istisnası):

S7-A — GET transport retry (canary_exchange.BinanceFuturesClient):
  `_request`'te retry YOKTU: tek bir geçici ConnectionError/Timeout/5xx
  → ExchangeUnavailable. Canlı etki: (i) canary_runner.main kurulum
  GET'leri (exchangeInfo/leverageBracket/positionRisk) tek atış — geçici
  hata → traceback crash → systemd restart döngüsü; (ii) her tick'teki
  public GET'ler gereksiz yere bütün döngüyü düşürür. Düzeltme: GET
  (mutating=OLMAYAN) istekler sınırlı transport retry (3 deneme, 1s
  geri çekilme; imzalılar HER denemede TAZE timestamp'imzalanır).
  POST/DELETE (mutating) ASLA transport-seviyesinde yeniden denenmez —
  §2.3 UnknownResult sözleşmesi KORUNUR.

S7-B — rate limit (429/418) soğuması:
  Binance futures general-info (DOC): 429 = istek oranı ihlali; 418 =
  429 sonrası istek göndermeye DEVAM EDEN IP'nin auto-ban'ı; ban
  yinelenen ihlalde 2dk'dan 3 güne ölçeklenir — yani ban süresince
  istek göndermek BAN'I UZATIR. Eski kod 429/418'i ayırmıyordu ve
  canary mark yoklaması (~120/dk) ban penceresine AYNEN vuruyordu.
  Düzeltme: 429/418 yanıtında istemci soğumaya girer — soğuma boyunca
  GET isteği AĞA HİÇ ÇIKMAZ (ExchangeUnavailable). Retry-After dokümante
  DEĞİLDİR (INSUFFICIENT EVIDENCE): varsa saygı duyulur (üst sınır
  600s), yoksa belgelenen asgari ban süresi 120s varsayılır.
  POST/DELETE soğumayı BYPASS eder (emir akışı istemci-tarafı blokla
  körletilmez; ban varsa borsa zaten reddeder — mevcut fail-closed).

S7-C — -1021 (recvWindow/timestamp):
  İmzalı GET'lerde kalıcı saat kayması → her çağrı -1021 → çıkış izleme
  doğrulaması uzun süre körleşirdi. Doc kuralı:
  serverTime − timestamp ≤ recvWindow. Düzeltme: -1021 alan imzalı GET
  TAZE timestamp'le YENİDEN denenir (en fazla toplam deneme sayısı;
  -1021 = istek REDDEDİLDİ, uygulanmadı — imzalı GET zaten salt-okunur,
  tekrar güvenli). Kalıcı -1021 istisna olarak yükselir (operatör/NTP).

S7-D — beyin `_get` (canary_brain_runner) geçici retry:
  tek ConnectionError/5xx tüm 519-sembol döngüyü düşürürdü (harcanan
  ağırlık + 300s bekleyerek yeniden tarama). Düzeltme: her deneme
  RateScheduler'dan geçer, geçici hata 2 ek deneme. 4xx retry EDİLMEZ
  (döngü-düzeyi 300s geri çekilme zaten var — 429'a üstüne vurmak
  ban'ı uzatır).

Düzenek: gerçek BinanceFuturesClient + enjekte edilebilir FakeSession
(komut dosyalı yanıt/istisna) + enjekte edilebilir saat/uyku. Ağ YOK —
koşu katmanında unshare -Urn (bkz. aşama raporu). FakeExchange'e
(tests/blok28_1_fake.py) DOKUNULMADI.
"""
import json
import os
import sys
import unittest
import urllib.parse

import requests

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from canary_exchange import (  # noqa: E402
    BinanceFuturesClient, BinanceApiError, ExchangeUnavailable,
    UnknownResult)
from canary_brain_runner import BrainRunner  # noqa: E402


# ---------------------------------------------------------------------------
# Sahte ağ katmanı (requests arayüzü — ağ YOK)
# ---------------------------------------------------------------------------

class FakeResponse:
    def __init__(self, status_code=200, body=None, headers=None,
                 text=None):
        self.status_code = status_code
        self.headers = headers or {}
        self._body = body
        self.text = text if text is not None else json.dumps(body)

    def json(self):
        if self._body is None:
            raise ValueError("non-json")
        return self._body

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.exceptions.HTTPError(
                f"HTTP {self.status_code}")


class FakeSession:
    """Komut dosyalı session: sıradaki sonuç istisna ise fırlatır,
    değilse yanıtı döndürür. Tüm çağrılar kayda geçer."""

    def __init__(self, script):
        self.script = list(script)
        self.calls = []

    def _next(self):
        if not self.script:
            raise AssertionError("beklenmedik ek istek (script bitti)")
        return self.script.pop(0)

    def request(self, http_method, url, data=None, params=None,
                headers=None, timeout=None):
        item = self._next()
        self.calls.append({"method": http_method, "url": url,
                           "params": params, "data": data,
                           "headers": headers, "timeout": timeout})
        if isinstance(item, Exception):
            raise item
        return item

    def get(self, url, params=None, timeout=None):
        return self.request("GET", url, params=params, timeout=timeout)


class FakeClockMs:
    """Her çağrıda ilerleyen saat (imza timestamp'lerinin farklılığını
    görünür kılar)."""

    def __init__(self, start_ms=1_795_000_000_000):
        self.ms = start_ms
        self.n = 0

    def __call__(self):
        self.n += 1
        self.ms += 10           # her okuma 10ms ileri
        return self.ms


def _client(script, clock=None):
    clock = clock or FakeClockMs()
    s = FakeSession(script)
    slept = []

    def sleep_fn(s_):
        slept.append(s_)

    c = BinanceFuturesClient("test-key", "test-secret", session=s,
                             clock_ms=clock, sleep= sleep_fn)
    return c, s, clock, slept


def _conn_err():
    return requests.exceptions.ConnectionError("sahte geciçi ag hatasi")


# ---------------------------------------------------------------------------
# S7-A — GET transport retry
# ---------------------------------------------------------------------------

class TestPublicGetRetry(unittest.TestCase):

    def test_transient_error_retried_then_succeeds(self):
        c, s, _, _ = _client([_conn_err(),
                              FakeResponse(200, {"symbols": []})])
        self.assertEqual(c.exchange_info(), {"symbols": []})
        self.assertEqual(len(s.calls), 2)          # BUGÜN: 1. denemede yıkılır

    def test_retry_bounded(self):
        c, s, _, _ = _client([_conn_err()] * 5)
        with self.assertRaises(ExchangeUnavailable):
            c.exchange_info()
        self.assertEqual(len(s.calls), 3)          # üst sınır: 3 deneme

    def test_5xx_get_retried(self):
        c, s, _, _ = _client([FakeResponse(503, {}),
                              FakeResponse(200, {"s": 1})])
        self.assertEqual(c.exchange_info(), {"s": 1})
        self.assertEqual(len(s.calls), 2)

    # REGRESYON — §2.3: POST/DELETE asla transport-seviyesinde
    # yeniden denenmez (körlemesine yeniden POST mükerrer emir üretir)
    def test_mutating_network_error_no_retry(self):
        c, s, _, _ = _client([_conn_err()])
        with self.assertRaises(UnknownResult):
            c._request("POST", "/fapi/v1/order",
                       {"symbol": "X", "newClientOrderId": "c1"},
                       signed=True, mutating=True)
        self.assertEqual(len(s.calls), 1)

    def test_mutating_5xx_unknown_result_no_retry(self):
        c, s, _, _ = _client([FakeResponse(503, {})])
        with self.assertRaises(UnknownResult):
            c._request("POST", "/fapi/v1/order",
                       {"symbol": "X", "newClientOrderId": "c1"},
                       signed=True, mutating=True)
        self.assertEqual(len(s.calls), 1)

    # REGRESYON — başarılı istek tek atışta döner (retry yalnız hata)
    def test_success_single_call(self):
        c, s, _, _ = _client([FakeResponse(200, {"ok": 1})])
        self.assertEqual(c.exchange_info(), {"ok": 1})
        self.assertEqual(len(s.calls), 1)


# ---------------------------------------------------------------------------
# S7-B — 429/418 soğuması
# ---------------------------------------------------------------------------

class TestRateLimitCooldown(unittest.TestCase):

    def _rate_limited(self, status=429, headers=None):
        return FakeResponse(status,
                            {"code": -1003, "msg": "Way too many requests"},
                            headers=headers or {})

    def test_429_raises_and_cooldown_blocks_next_get(self):
        c, s, clock, _ = _client([self._rate_limited(
            headers={"Retry-After": "60"})])
        with self.assertRaises(BinanceApiError):
            c.premium_index()
        # soğuma penceresi içinde: ağa ÇIKMAZ
        with self.assertRaises(ExchangeUnavailable) as cm:
            c.premium_index()
        self.assertIn("cooldown", str(cm.exception).lower())
        self.assertEqual(len(s.calls), 1)          # ikinci istek ağa gitmedi

    def test_418_without_code_msg_is_error_not_data(self):
        # 418 gövdesi code/msg taşımayabilir — eski kod hatayı VERİ gibi
        # döndürüyordu; artık BinanceApiError + soğuma
        c, s, _, _ = _client([FakeResponse(418, {"msg": "banned"})])
        with self.assertRaises(BinanceApiError):
            c.premium_index()
        with self.assertRaises(ExchangeUnavailable):
            c.premium_index()
        self.assertEqual(len(s.calls), 1)

    def test_cooldown_expires_after_retry_after(self):
        clock = FakeClockMs()
        c, s, _, _ = _client([self._rate_limited(
            headers={"Retry-After": "1"}),
            FakeResponse(200, [{"symbol": "BTCUSDT"}])], clock=clock)
        with self.assertRaises(BinanceApiError):
            c.premium_index()
        with self.assertRaises(ExchangeUnavailable):
            c.premium_index()          # hâlâ soğumada
        clock.ms += 2_000              # Retry-After=1s aşıldı
        self.assertEqual(c.premium_index(), [{"symbol": "BTCUSDT"}])
        self.assertEqual(len(s.calls), 2)

    def test_missing_retry_after_defaults_120s(self):
        clock = FakeClockMs()
        c, s, _, _ = _client([self._rate_limited(),          # header YOK
                              FakeResponse(200, [])], clock=clock)
        with self.assertRaises(BinanceApiError):
            c.premium_index()
        clock.ms += 60_000             # 60s — hâlâ soğumada
        with self.assertRaises(ExchangeUnavailable):
            c.premium_index()
        clock.ms += 61_000             # >120s — serbest
        self.assertEqual(c.premium_index(), [])
        self.assertEqual(len(s.calls), 2)

    def test_bogus_retry_after_capped_600s(self):
        clock = FakeClockMs()
        c, s, _, _ = _client([self._rate_limited(
            headers={"Retry-After": "99999"}),
            FakeResponse(200, [])], clock=clock)
        with self.assertRaises(BinanceApiError):
            c.premium_index()
        clock.ms += 599_000
        with self.assertRaises(ExchangeUnavailable):
            c.premium_index()          # üst sınıra kadar soğuk
        clock.ms += 2_000
        self.assertEqual(c.premium_index(), [])
        self.assertEqual(len(s.calls), 2)

    # POST soğumayı bypass eder — istemci-tarafı emir bloğu YOK
    def test_post_bypasses_cooldown(self):
        c, s, _, _ = _client([
            self._rate_limited(),
            FakeResponse(200, {"orderId": 1})])
        with self.assertRaises(BinanceApiError):
            c.premium_index()
        out = c._request("POST", "/fapi/v1/order",
                         {"symbol": "X", "newClientOrderId": "c1"},
                         signed=True, mutating=True)
        self.assertEqual(out, {"orderId": 1})
        self.assertEqual(len(s.calls), 2)          # POST ağa çıktı


# ---------------------------------------------------------------------------
# S7-C — -1021 imzalı GET taze-timestamp retry
# ---------------------------------------------------------------------------

class TestTimestamp1021Retry(unittest.TestCase):

    def _e1021(self):
        return FakeResponse(400, {
            "code": -1021,
            "msg": "Timestamp for this request is outside of the "
                   "recvWindow"})

    def test_1021_retried_with_fresh_timestamp(self):
        c, s, _, _ = _client([self._e1021(), FakeResponse(200, [])])
        self.assertEqual(c.position_risk(), [])
        self.assertEqual(len(s.calls), 2)
        ts = [urllib.parse.parse_qs(
                  urllib.parse.urlparse(u["url"]).query)["timestamp"][0]
              for u in s.calls]
        self.assertNotEqual(ts[0], ts[1])          # imza TAZELENDİ

    def test_1021_persistent_raises(self):
        c, s, _, _ = _client([self._e1021()] * 5)
        with self.assertRaises(BinanceApiError) as cm:
            c.position_risk()
        self.assertEqual(cm.exception.code, -1021)
        self.assertEqual(len(s.calls), 3)          # üst sınır

    # -1021 OLMAYAN API reddi retry EDİLMEZ (kesin borsa kararı)
    def test_other_api_error_not_retried(self):
        c, s, _, _ = _client([FakeResponse(400, {
            "code": -2015, "msg": "Invalid API-key"})])
        with self.assertRaises(BinanceApiError) as cm:
            c.position_risk()
        self.assertEqual(cm.exception.code, -2015)
        self.assertEqual(len(s.calls), 1)


# ---------------------------------------------------------------------------
# S7-D — beyin _get geçici retry
# ---------------------------------------------------------------------------

class TestBrainGetRetry(unittest.TestCase):

    def _runner(self, script):
        s = FakeSession(script)
        r = BrainRunner(db_path=os.path.join(self.tmp, "brain.db"),
                        log_dir=self.tmp, session=s,
                        sleep=lambda sec: None)
        return r, s

    def setUp(self):
        import tempfile
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = self._tmp.name
        self.addCleanup(self._tmp.cleanup)

    def test_transient_error_retried(self):
        r, s = self._runner([_conn_err(),
                             FakeResponse(200, {"symbols": []})])
        self.assertEqual(r._get("/fapi/v1/exchangeInfo"), {"symbols": []})
        self.assertEqual(len(s.calls), 2)

    def test_5xx_retried(self):
        r, s = self._runner([FakeResponse(503, {}),
                             FakeResponse(200, {"ok": 1})])
        self.assertEqual(r._get("/fapi/v1/x"), {"ok": 1})
        self.assertEqual(len(s.calls), 2)

    def test_retry_bounded(self):
        r, s = self._runner([_conn_err()] * 5)
        with self.assertRaises(requests.exceptions.ConnectionError):
            r._get("/fapi/v1/x")
        self.assertEqual(len(s.calls), 3)

    # 4xx retry EDİLMEZ — 429'a üstüne vurmak ban'ı uzatır; döngü-düzeyi
    # 300s geri çekilme zaten var
    def test_4xx_not_retried(self):
        r, s = self._runner([FakeResponse(429, {"code": -1003})])
        with self.assertRaises(requests.exceptions.HTTPError):
            r._get("/fapi/v1/x")
        self.assertEqual(len(s.calls), 1)


if __name__ == "__main__":
    unittest.main()
