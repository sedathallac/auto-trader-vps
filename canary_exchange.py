"""canary_exchange.py — BLOK28.1: Binance USDⓈ-M Futures REST istemcisi (canary).

GERÇEK ağ YALNIZCA BinanceFuturesClient üzerinden; testler aynı arayüzü
uygulayan FakeExchange ile çalışır (ağ çağrısı YOK — §11/§13).

Sözleşme kaynakları (2026-11-24, developers.binance.com/docs/derivatives/
usds-margined-futures/trade/rest-api):
  - POST   /fapi/v1/order          normal emirler (MARKET/LIMIT; reduceOnly
                                   yalnız One-way; closePosition ile ÇAKIŞMAZ)
  - POST   /fapi/v1/algoOrder      CONDITIONAL emirler (algoType=CONDITIONAL;
                                   STOP_MARKET/TAKE_PROFIT_MARKET...;
                                   triggerPrice + workingType=MARK_PRICE;
                                   closePosition=true quantity/reduceOnly ile
                                   BİRLİKTE GÖNDERİLEMEZ; clientAlgoId)
  - GET    /fapi/v1/order          orderId VEYA origClientOrderId ile sorgu
  - DELETE /fapi/v1/order          iptal — -2011 (Unknown order sent) =
                                   cancel/fill yarışı sinyali → nihai durum
                                   için emri SORGULA
  - GET    /fapi/v1/openOrders     açık normal emirler
  - GET    /fapi/v1/algoOrder      algo emir sorgusu (algoId / clientAlgoId)
  - DELETE /fapi/v1/algoOrder      algo iptal
  - GET    /fapi/v1/algoOpenOrders açık algo emirleri
  - GET    /fapi/v2/positionRisk   GERÇEK pozisyon (flat doğrulamasının tek
                                   kabul edilen kaynağı — §2.1/§3)
  - GET    /fapi/v1/leverageBracket  bakım marjı katmanları (imzalı)
  - GET    /fapi/v1/positionSide/dual pozisyon modu (GET = sorgu, POST =
                                   DEĞİŞİKLİK — bu istemci POST'ı ASLA çağırmaz)
  - GET    /fapi/v1/premiumIndex   REST_SAMPLED_MARK_PRICE (public)
  - GET    /fapi/v1/exchangeInfo   tickSize/stepSize/minNotional (public)

Hata sınıflandırması (§2.3 UNKNOWN sözleşmesi):
  ExchangeUnavailable  — GET zaman aşımı/ağ: durum BİLİNİYOR (uygulanmadı),
                         güvenle tekrar denenebilir.
  UnknownResult        — POST/DELETE zaman aşımı: emir durumu BİLİNMİYOR.
                         Aynı emir KÖRLEMESİNE tekrar POST EDİLMEZ; client id
                         ile sorgu yapılır (§2.3).
  BinanceApiError      — borsa kesin reddi (kod+mesaj). -2011 ve -2021 için
                         yardımcılar: is_unknown_order() / is_immediately_trigger().
                         GÖREV 2026-12-09 (P0): method/path nitelikleri hatanın
                         hangi uçtan geldiğini taşır (gizli veri YOK);
                         -2015 (kimlik/IP/izin) is_auth_permission_error()
                         ile sınıflanır ve imzalı GET'lerde AUTH_ERROR_BACKOFF_MS
                         geri çekilmesi tetikler (geçici ağ hatası gibi
                         dövülMEZ — 626 RISK_TICK_ERROR olayının VPS kanıtı).
"""
import hashlib
import hmac
import time
import urllib.parse
from typing import Optional

import requests

BASE_URL = "https://fapi.binance.com"

# Binance hata kodları (dokümante semantikler)
CODE_UNKNOWN_ORDER = -2011        # cancel/amend reddi: emir zaten yok (doldu/iptal)
CODE_NO_SUCH_ORDER = -2013        # sorgu uçları: "Order does not exist" (P0 2026-12-18)
CODE_IMMEDIATELY_TRIGGER = -2021  # "Order would immediately trigger"
CODE_TIMESTAMP_RECVWINDOW = -1021  # timestamp, recvWindow dışında (reddedildi)
# "Invalid API-key, IP, or permissions for action" — kimlik/IP/izin; GEÇİCİ DEĞİL
CODE_INVALID_KEY_IP_PERMS = -2015

# GÖREV 2026-12-09 (P0, Aşama 2.3): -2015 sonrası imzalı GET geri çekilmesi.
# -2015 kimlik doğrulama hatasıdır — geçici ağ hatası DEĞİLDİR; tick başına
# tekrar denemek API'yi döver ve olay günlüğünü 626-kayıt ölçeğinde şişirir
# (VPS kanıtı: 52 dk'da 626 RISK_TICK_ERROR). İlk -2015'ten sonra imzalı
# OKUMALAR bu pencere boyunca ExchangeUnavailable yükseltir (mevcut
# EU-yakalama zincirleri zaten fail-closed: feed_down / unverifiable /
# P_PENDING / X_UNCONFIRMED). Mutating (POST/DELETE) emirler geri çekilmeden
# ETKİLENMEZ — her intent zaten benzersiz client id ile idempotent; okuma
# geri çekilmesi intent üretim yollarını da doğal olarak kısar.
AUTH_ERROR_BACKOFF_MS = 60_000

# AŞAMA 7 (2026-11-28) ağ dayanıklılığı sabitleri:
#  - GET transport retry: geçici ağ/5xx hatasında sınırlı yeniden deneme.
#    POST/DELETE (mutating) ASLA transport-seviyesinde yeniden denenmez
#    (§2.3 UnknownResult — körlemesine yeniden POST mükerrer emir üretir).
#  - rate-limit soğuması: Binance futures general-info (DOC): 418 = 429
#    sonrası istek göndermeye devam eden IP'nin auto-ban'ı; ban 2dk-3gün
#    ölçeklenir → ban penceresinde istek göndermek BAN'I UZATIR. Retry-After
#    dokümante DEĞİLDİR (INSUFFICIENT EVIDENCE): varsa saygı duyulur (üst
#    sınır 600s), yoksa belgelenen asgari ban süresi 120s varsayılır.
PUBLIC_GET_RETRY_ATTEMPTS = 3
PUBLIC_GET_RETRY_BACKOFF_S = 1.0
RATE_LIMIT_COOLDOWN_MS_DEFAULT = 120_000
RATE_LIMIT_COOLDOWN_MS_CAP = 600_000


class ExchangeError(Exception):
    """Borsa katmanı hatası (temel)."""


class ExchangeUnavailable(ExchangeError):
    """Ağ/timeout — GET sonrası: istek UYGULANMADI, durum biliniyor."""


class UnknownResult(ExchangeError):
    """POST/DELETE timeout — emir durumu BİLİNMİYOR (§2.3).
    Aynı intent körlemesine tekrar gönderilemez; client id ile çözülür."""

    def __init__(self, method, path, client_id=None, cause=None):
        self.method = method
        self.path = path
        self.client_id = client_id
        self.cause = cause
        super().__init__(f"UNKNOWN_RESULT {method} {path} client_id={client_id} "
                         f"cause={sanitize_exception_text(cause)}")


def sanitize_exception_text(e):
    """ONARIM 2026-12-08 (P0/P1 denetim F2): requests istisnalarının metni
    isteğin TAM URL'sini taşır; imzalı isteklerde sorgu dizgisinde HMAC
    imzası da vardır (API anahtarı header'dadır, sırrı ASLA istisnada
    yoktur; imza recvWindow=5000 sonrası replay işe yaramaz — kalıcı
    loglara yazılması hijyen sorunudur). Metinden '?' sonrası sorgu
    dizgisi kaldırılır; tip adı korunur. canary_account_adapter.redact()
    ile aynı ilke (bağımsız modül, import döngüsü yok)."""
    if e is None:
        return "None"
    s = str(e)
    if "?" in s:
        s = s.partition("?")[0] + "?[QUERY-REDACTED]"
    return f"{type(e).__name__}: {s}"


class BinanceApiError(ExchangeError):
    """Borsa kesin reddi / API hatası (kod + mesaj).

    GÖREV 2026-12-09 (P0, Aşama 2.3): method/path nitelikleri hatanın
    HANGİ uçtan geldiğini loglamayı mümkün kılar (yalnız uç YOLU — sorgu
    dizgisi/imza/anahtar ASLA taşınmaz; sanitize_exception_text ilkesi).
    İsteği yapan katman doldurur; 2 argümanlı kurulum (eski testler,
    FakeExchange) birebir çalışmaya devam eder."""

    def __init__(self, code, msg, method=None, path=None):
        self.code = code
        self.msg = msg
        self.method = method
        self.path = path
        super().__init__(f"BINANCE {code}: {msg}")

    def is_unknown_order(self):
        """Emir borsada YOK semantiği — uçtan bağımsız.

        P0 2026-12-18: Binance -2013 NO_SUCH_ORDER'i ("Order does not
        exist", SORGU uçları: query_order/query_algo_order) -2011'in
        yanına eşler. VPS kanıtı: SOON pos13 — place_protection içindeki
        query_algo_order -2013 döndü, yalnız -2011 tanıyan eski eşleme
        bunu "mevcut algo sorgulanamadı (fail-closed)" PENDING'sine
        düşürdü; cid yazılmadığı için kurtarma yolu da yoktu → 12-17
        18:50Z'den beri protection_unverifiable global latch. -2011
        (CANCEL_REJECTED, cancel/amend) ve -2013 (sorgu) ikisi de
        "emir borsada değil" demek; -2015 gibi kimlik hataları bu
        kümenin DIŞINDA kalır."""
        return self.code in (CODE_UNKNOWN_ORDER, CODE_NO_SUCH_ORDER)

    def is_immediately_trigger(self):
        return self.code == CODE_IMMEDIATELY_TRIGGER

    def is_auth_permission_error(self):
        """-2015: kimlik/IP/izin hatası — geçici ağ hatası GİBİ TEKRAR
        DENENMEMELİ (Aşama 2.3)."""
        return self.code == CODE_INVALID_KEY_IP_PERMS


class BinanceFuturesClient:
    """Tek ağ boğum noktası: _request. Testler bu sınıfı kullanmaz
    (FakeExchange); canlıda api_key/api_secret gerekir. Hesap ayarı
    DEĞİŞTİREN endpoint (POST positionSide/dual, leverage, marginType)
    bu istemcide YOKTUR — salt-okunur + emir gönderimi."""

    def __init__(self, api_key: str, api_secret: str,
                 base_url: str = BASE_URL, timeout: float = 10.0,
                 session=None, clock_ms=None, sleep=None):
        self.api_key = api_key
        self.api_secret = api_secret
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.session = session or requests.Session()
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        self._sleep = sleep or time.sleep
        self._rate_cooldown_until_ms = 0
        self.last_used_weight_1m = None
        self.last_used_weight_ts_ms = None
        # GÖREV 2026-12-09 (P0): -2015 auth-geri-çekilme penceresi (duvar
        # saati ms). İlk -2015 sonrası imzalı GET'ler pencere boyunca
        # ExchangeUnavailable yükseltir (bkz. AUTH_ERROR_BACKOFF_MS).
        self._auth_error_until_ms = 0

    # ---- imza + tek ağ çıkışı ------------------------------------------------
    def _sign(self, params: dict) -> str:
        qs = urllib.parse.urlencode(params)
        sig = hmac.new(self.api_secret.encode(), qs.encode(),
                       hashlib.sha256).hexdigest()
        return f"{qs}&signature={sig}"

    def _enter_rate_cooldown(self, r):
        """AŞAMA 7 (S7-B): 429/418 sonrası soğuma. Ban penceresinde istek
        göndermek ban'ı UZATIR (doc) — soğuma boyunca GET ağa ÇIKMAZ."""
        ms = RATE_LIMIT_COOLDOWN_MS_DEFAULT
        try:
            ra = float(r.headers.get("Retry-After"))
            if ra > 0:
                ms = min(ra * 1000.0, float(RATE_LIMIT_COOLDOWN_MS_CAP))
        except (TypeError, ValueError):
            pass
        self._rate_cooldown_until_ms = max(
            self._rate_cooldown_until_ms,
            self._clock_ms() + ms)

    def _check_rate_cooldown(self):
        remaining = self._rate_cooldown_until_ms - self._clock_ms()
        if remaining > 0:
            raise ExchangeUnavailable(
                f"rate-limit cooldown: {remaining}ms kaldı "
                f"(429/418 sonrası geri çekilme — ban penceresinde "
                f"istek göndermek ban'ı uzatır)")

    def _check_auth_backoff(self):
        """GÖREV 2026-12-09 (P0): -2015 sonrası imzalı GET geri çekilmesi.
        ExchangeUnavailable yükseltir — mevcut EU-yakalama zincirleri
        (feed_down / protection_unverifiable / P_PENDING / X_UNCONFIRMED)
        zaten fail-closed davranır; kimlik düzelene kadar API dövülmez."""
        remaining = self._auth_error_until_ms - self._clock_ms()
        if remaining > 0:
            raise ExchangeUnavailable(
                f"auth-error backoff: {remaining}ms kaldı "
                f"(Binance -2015 Invalid API-key/IP/permissions sonrası "
                f"geri çekilme — kimlik/IP/izini düzeltilmeden tekrar "
                f"deneme anlamsızdır)")

    def _note_auth_error(self, e):
        """-2015 görüldü → geri çekilme penceresini aç (imzalı istekler)."""
        if isinstance(e, BinanceApiError) and e.is_auth_permission_error():
            self._auth_error_until_ms = max(
                self._auth_error_until_ms,
                self._clock_ms() + AUTH_ERROR_BACKOFF_MS)

    def _request(self, http_method: str, path: str, params: Optional[dict],
                 signed: bool, mutating: bool):
        """Tek ağ çıkışı — retry politika katmanı.

        AŞAMA 7 (S7-A/S7-C): mutating OLMAYAN (GET) istekler geçici
        hatalarda sınırlı transport retry alır (ağ/5xx); imzalı GET'ler
        HER denemede TAZE timestamp'imzalanır (-1021 saat kayması kendi
        kendine iyileşir). mutating (POST/DELETE) ASLA transport-
        seviyesinde yeniden denenmez — §2.3 UnknownResult sözleşmesi.
        POST/DELETE soğumayı BYPASS eder: istemci-tarafı emir bloğu YOK
        (ban varsa borsa zaten reddeder — mevcut fail-closed korunur)."""
        if mutating:
            return self._request_once(http_method, path, params,
                                      signed, mutating)
        for attempt in range(1, PUBLIC_GET_RETRY_ATTEMPTS + 1):
            self._check_rate_cooldown()   # soğuma retry tüketMEZ — hemen yükselir
            if signed:
                # GÖREV 2026-12-09 (P0): -2015 geri çekilmesi yalnız imzalı
                # OKUMALARA uygulanır (public uçlar anahtar kullanmaz).
                self._check_auth_backoff()
            try:
                return self._request_once(http_method, path, params,
                                          signed, mutating)
            except BinanceApiError as e:
                # -1021 = istek REDDEDİLDİ (uygulanmadı); imzalı GET
                # salt-okunur → taze timestamp'le tekrar GÜVENLİ
                if e.code == CODE_TIMESTAMP_RECVWINDOW and \
                        attempt < PUBLIC_GET_RETRY_ATTEMPTS:
                    continue
                raise
            except ExchangeUnavailable as e:
                if attempt < PUBLIC_GET_RETRY_ATTEMPTS:
                    self._sleep(PUBLIC_GET_RETRY_BACKOFF_S)
                    continue
                raise e
        raise ExchangeUnavailable(f"{http_method} {path}: retry tükendi")

    def _request_once(self, http_method: str, path: str,
                      params: Optional[dict], signed: bool, mutating: bool):
        params = dict(params or {})
        if signed:
            params["timestamp"] = self._clock_ms()
            params["recvWindow"] = 5000
            url = f"{self.base_url}{path}?{self._sign(params)}"
        else:
            url = f"{self.base_url}{path}"
            if params:
                url += "?" + urllib.parse.urlencode(params)
        headers = {"X-MBX-APIKEY": self.api_key}
        try:
            r = self.session.request(http_method, url, data=None
                                     if not signed else None,
                                     params=None if signed else params,
                                     headers=headers, timeout=self.timeout)
        except requests.RequestException as e:            # timeout/DNS/conn
            if mutating:
                # POST/DELETE → sonuç bilinmiyor (§2.3)
                cid = (params.get("newClientOrderId")
                       or params.get("clientAlgoId")
                       or params.get("origClientOrderId"))
                raise UnknownResult(http_method, path, cid, e)
            raise ExchangeUnavailable(f"{http_method} {path}: "
                                      f"{sanitize_exception_text(e)}")
        # PROVENANCE (2026-12-26): X-MBX-USED-WEIGHT-1M telemetrisi —
        # probe butcesi bu header ile uyumlu (mevcut rate-limit davranisi
        # DEGISMEZ).
        try:
            _w = r.headers.get("X-MBX-USED-WEIGHT-1M")
            if _w is not None:
                self.last_used_weight_1m = int(_w)
                self.last_used_weight_ts_ms = self._clock_ms()
        except (TypeError, ValueError):
            pass
        if r.status_code in (429, 418):
            # AŞAMA 7 (S7-B): rate limit — soğumaya gir (aşağıda istisna
            # yükselir; hata gövdesi ASLA veri gibi döndürülMEZ)
            self._enter_rate_cooldown(r)
        if r.status_code >= 500:
            # sunucu hatası: GET → uygulanmadı; POST → belirsiz
            if mutating:
                cid = (params.get("newClientOrderId")
                       or params.get("clientAlgoId"))
                raise UnknownResult(http_method, path, cid,
                                    RuntimeError(f"HTTP {r.status_code}"))
            raise ExchangeUnavailable(f"{http_method} {path}: "
                                      f"HTTP {r.status_code}")
        try:
            body = r.json()
        except ValueError:
            raise ExchangeUnavailable(f"{http_method} {path}: HTTP "
                                      f"{r.status_code} non-JSON")
        if isinstance(body, dict) and "code" in body and "msg" in body \
                and r.status_code >= 400:
            err = BinanceApiError(body["code"], body["msg"],
                                  method=http_method, path=path)
            # GÖREV 2026-12-09 (P0): -2015 imzalı istekte görüldü → geri
            # çekilme penceresi aç (mutating dahil — okuma yolları kısılır)
            if signed:
                self._note_auth_error(err)
            raise err
        if r.status_code in (429, 418):
            # code/msg taşımayan rate-limit gövdesi — veri DEĞİL, hata
            raise BinanceApiError(-1003, f"HTTP {r.status_code} rate "
                                         f"limit (cooldown'e girildi)",
                                  method=http_method, path=path)
        return body

    # ---- public -----------------------------------------------------------
    def server_time(self):
        return self._request("GET", "/fapi/v1/time", None, False, False)

    def premium_index(self):
        """REST_SAMPLED_MARK_PRICE — tüm semboller (tek istek)."""
        return self._request("GET", "/fapi/v1/premiumIndex", None, False, False)

    def klines(self, symbol, interval="4h", limit=410):
        return self._request("GET", "/fapi/v1/klines",
                             {"symbol": symbol, "interval": interval,
                              "limit": limit}, False, False)

    def book_ticker(self, symbol):
        """En iyi bid/ask (public, imzasız). BLOK31: giriş ANI icra fiyatı —
        BUY→askPrice, SELL→bidPrice; `time` alanı güncellik kapısında
        kullanılır (eski bar açılış fiyatıyla boyutlama hatasının düzeltmesi).
        """
        return self._request("GET", "/fapi/v1/ticker/bookTicker",
                             {"symbol": symbol}, False, False)

    def exchange_info(self):
        return self._request("GET", "/fapi/v1/exchangeInfo", None, False, False)

    def funding_rate(self, symbol, start_ms=None, limit=100):
        p = {"symbol": symbol, "limit": limit}
        if start_ms is not None:
            p["startTime"] = start_ms
        return self._request("GET", "/fapi/v1/fundingRate", p, False, False)

    # ---- imzalı GET (salt-okunur) -------------------------------------------
    def position_risk(self):
        """Flat doğrulamanın TEK kabul edilen kaynağı (§2.1 adım 9, §3 adım 9)."""
        return self._request("GET", "/fapi/v2/positionRisk", None, True, False)

    def account(self):
        return self._request("GET", "/fapi/v2/account", None, True, False)

    def balance(self):
        return self._request("GET", "/fapi/v2/balance", None, True, False)

    def open_orders(self, symbol=None):
        p = {"symbol": symbol} if symbol else {}
        return self._request("GET", "/fapi/v1/openOrders", p, True, False)

    def open_algo_orders(self, symbol=None):
        """Açık CONDITIONAL emirler. NOT (BLOK29 §8 canlı doğrulama):
        gerçek uç /fapi/v1/openAlgoOrders — /fapi/v1/algoOpenOrders
        HTTP 404 döner (2026-11-25 VPS'ten salt-okunur sonda kanıtlandı)."""
        p = {"symbol": symbol} if symbol else {}
        return self._request("GET", "/fapi/v1/openAlgoOrders", p, True, False)

    def query_order(self, symbol, order_id=None, client_order_id=None):
        """clientOrderId ile sorgu — UNKNOWN çözümünün birinci yolu (§2.3)."""
        p = {"symbol": symbol}
        if order_id is not None:
            p["orderId"] = order_id
        if client_order_id is not None:
            p["origClientOrderId"] = client_order_id
        return self._request("GET", "/fapi/v1/order", p, True, False)

    def query_algo_order(self, symbol=None, algo_id=None, client_algo_id=None):
        p = {}
        if symbol:
            p["symbol"] = symbol
        if algo_id is not None:
            p["algoId"] = algo_id
        if client_algo_id is not None:
            p["clientAlgoId"] = client_algo_id
        return self._request("GET", "/fapi/v1/algoOrder", p, True, False)

    def leverage_brackets(self):
        """Gerçek bakım marjı katmanları (§6) — imzalı salt-okunur."""
        return self._request("GET", "/fapi/v1/leverageBracket", None, True,
                             False)

    def position_mode(self):
        """GET /fapi/v1/positionSide/dual — One-way / Hedge sorgusu."""
        return self._request("GET", "/fapi/v1/positionSide/dual", None, True,
                             False)

    def commission_rate(self):
        return self._request("GET", "/fapi/v1/commissionRate", None, True,
                             False)

    def user_trades(self, symbol, start_ms=None, limit=100):
        p = {"symbol": symbol, "limit": limit}
        if start_ms is not None:
            p["startTime"] = start_ms
        return self._request("GET", "/fapi/v1/userTrades", p, True, False)

    def income(self, symbol=None, income_type=None, start_ms=None, limit=100):
        p = {"limit": limit}
        if symbol:
            p["symbol"] = symbol
        if income_type:
            p["incomeType"] = income_type
        if start_ms is not None:
            p["startTime"] = start_ms
        return self._request("GET", "/fapi/v1/income", p, True, False)

    # ---- imzalı POST/DELETE (emir — canlıda yalnız operatör onayı SONRASI) ----
    def new_order(self, symbol, side, type_, quantity=None, price=None,
                  reduce_only=None, client_order_id=None,
                  new_order_resp_type="RESULT", time_in_force=None,
                  position_side=None):
        """Normal emir. reduceOnly yalnız One-way; closePosition ile çakışmaz
        (bu metot closePosition GÖNDERMEZ — koruma için new_algo_order)."""
        p = {"symbol": symbol, "side": side, "type": type_,
             "newOrderRespType": new_order_resp_type}
        if quantity is not None:
            p["quantity"] = quantity
        if price is not None:
            p["price"] = price
        if time_in_force is not None:
            p["timeInForce"] = time_in_force
        if reduce_only is not None:
            p["reduceOnly"] = "true" if reduce_only else "false"
        if position_side is not None:
            p["positionSide"] = position_side
        if client_order_id is not None:
            p["newClientOrderId"] = client_order_id
        return self._request("POST", "/fapi/v1/order", p, True, True)

    def new_algo_order(self, symbol, side, type_, trigger_price,
                       working_type="MARK_PRICE", close_position=None,
                       quantity=None, reduce_only=None, client_algo_id=None,
                       price_protect=None):
        """CONDITIONAL emir (STOP_MARKET/TAKE_PROFIT_MARKET).
        closePosition=true → quantity VE reduceWith ASLA gönderilmez
        (dokümante çakışma). triggerPrice + workingType=MARK_PRICE."""
        p = {"algoType": "CONDITIONAL", "symbol": symbol, "side": side,
             "type": type_, "triggerPrice": trigger_price,
             "workingType": working_type}
        if close_position is not None:
            p["closePosition"] = "true" if close_position else "false"
        if quantity is not None:
            p["quantity"] = quantity
        if reduce_only is not None:
            p["reduceOnly"] = "true" if reduce_only else "false"
        if client_algo_id is not None:
            p["clientAlgoId"] = client_algo_id
        if price_protect is not None:
            p["priceProtect"] = "true" if price_protect else "false"
        return self._request("POST", "/fapi/v1/algoOrder", p, True, True)

    def cancel_order(self, symbol, order_id=None, client_order_id=None):
        p = {"symbol": symbol}
        if order_id is not None:
            p["orderId"] = order_id
        if client_order_id is not None:
            p["origClientOrderId"] = client_order_id
        return self._request("DELETE", "/fapi/v1/order", p, True, True)

    def cancel_algo_order(self, symbol=None, algo_id=None, client_algo_id=None):
        p = {}
        if symbol:
            p["symbol"] = symbol
        if algo_id is not None:
            p["algoId"] = algo_id
        if client_algo_id is not None:
            p["clientAlgoId"] = client_algo_id
        return self._request("DELETE", "/fapi/v1/algoOrder", p, True, True)
