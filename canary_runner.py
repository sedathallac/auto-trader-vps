#!/usr/bin/env python3
"""BLOK29 — LIVE CANARY RUNNER LAUNCHER (deployment tutkalı).

37e3497 çekirdeğini (canary_live/canary_risk/canary_liquidation/
canary_exchange) DEĞİŞTİRMEDEN çalıştırır. Bu dosya yalnızca:
  - env kimlik bilgilerinden BinanceFuturesClient kurar,
  - salt-okunur GET'lerle filtre/katman/marj/bakiye okur ve
    LiquidationModel'i GERÇEK veriyle inşa eder,
  - T0'ı ilk başlangıçta kalıcı olarak kaydeder,
  - SIGTERM/SIGINT ile systemd için düzgün kapanış sağlar.

GÖREV (2026-11-26) — CANARY AI BRAIN ANA SİNYAL KAYNAĞI:
  - İşlem evreni artık sabit 8 sembol DEĞİL: beynin eligible contract
    discovery çıktısı (futures-brain ile AYNI contract_discovery hattı)
    ana sembol evrenidir (~519 LIVE_ELIGIBLE sözleşme; sınır YOK).
  - signal_source=BRAIN_PRIMARY: giriş adayları yalnız futures-brain
    servisinin BRAIN_DB'sinden (salt-okunur) gelir; eski H1 strateji
    döngüsü bağımsız emir AÇAMAZ.
  - Beyin önerisi emir değildir: suggested_notional politika tavanıyla
    kırpılır; son kararı bağımsız CROSS risk kapısı verir.

Emir yetkisi: canary_live.run() içindeki giriş zinciri, tüm kapılar
(LIQUIDATION_RISK_UNVERIFIED, feed, mutabakat, ilk-pozisyon, T0, ENTRY
PAUSE, yön kilitleri) geçilmedikçe emir GÖNDERMEZ (fail-closed).

Ortam değişkenleri:
  BINANCE_KEY / BINANCE_SECRET  (zorunlu)
  CANARY_DB     (varsayılan /var/lib/futures-canary/canary_live.db)
  CANARY_LOG_DIR (varsayılan /var/log/futures-canary)
  BRAIN_DB      (varsayılan /var/lib/futures-canary-brain/brain.db —
                 futures-brain.service ile AYNI dosya, salt-okunur)
  BRAIN_DECISION_MAX_AGE_MS (varsayılan 5h — eski beyin döngüsünden aday
                 VERİLMEZ, fail-closed)
"""
import json
import math
import os
import re
import signal
import sqlite3
import subprocess
import sys
import time

from canary_exchange import BinanceFuturesClient, ExchangeError
from canary_live import LiveCanary, CLIENT_PREFIX
from canary_liquidation import (LiquidationModel, parse_leverage_brackets,
                                POSITION_MODE_ONEWAY, POSITION_MODE_HEDGE)
from canary_account_adapter import BinanceHttpTransport
from canary_account_risk_gate import AccountRiskGate
from canary_brain_adapter import (BrainDecisionSource,
                                  SIGNAL_SOURCE_BRAIN, DEFAULT_MAX_AGE_MS)
from canary_brain import eligible_symbols, MODEL_VERSION
from contract_discovery import discover_contracts, parse_symbol_filters


def _cfg_log(log, name, why):
    """Geçersiz konfig kaydı — operatöre görünür (sessiz yutma YOK)."""
    if log is None:
        return
    log({"t": int(time.time() * 1000), "kind": "ACCOUNT_GATE_CONFIG",
         "error": f"{name} {why} — None (BLOCK varsayılanı)"})


def _git_head():
    """FORENSİK 2026-11-29 (provenance): çalışma ağacının GERÇEK git
    HEAD'i. env CANARY_COMMIT DEPLOY NİYETİDİR — tek başına çalışan
    kodun o commit olduğunu KANITLAMAZ (canlıda 3 katman STALE bulundu:
    unit=1baf2e0 / env=5236683 / gerçek ağaç=9d46508). RUNNER_START
    artık her ikisini kaydeder; uyuşmazlık logda GÖRÜNÜR olur. Salt-okunur
    (git rev-parse); git yoksa/hata verirse "unavailable" — uydurma SHA
    YAZILMAZ."""
    try:
        out = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=os.path.dirname(os.path.abspath(__file__)),
            capture_output=True, text=True, timeout=5, check=True)
        sha = (out.stdout or "").strip()
        return sha if re.fullmatch(r"[0-9a-f]{40}", sha) else "unavailable"
    except Exception:
        return "unavailable"


def _write_runner_start_mirror(db_path, rec):
    """RUNNER_START kaydının küçük aynası → <db dizini>/runner_start.json.

    2026-12-24 (P3-1): monitor runner:release / entry_source okumaları
    için rotasyon-dayanıklı tek nokta (live_orders.jsonl pencere taraması
    kırılgandı — bkz. canary_runner RUNNER_START açıklaması). Canlı DB
    ile AYNI dizine atomik yazılır (tmp + os.replace); OSError yalnızca
    stderr uyarısı üretir — runner başlangıcı ASLA engellenmez."""
    state_path = os.path.join(os.path.dirname(os.path.abspath(db_path)),
                              "runner_start.json")
    tmp_path = state_path + ".tmp"
    try:
        with open(tmp_path, "w") as f:
            f.write(json.dumps(rec, default=str))
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp_path, state_path)
    except OSError as e:
        print(f"UYARI: runner_start.json aynası yazılamadı ({state_path}: "
              f"{e}) — monitor log taramasına düşer", file=sys.stderr)


def _cfg_int(name, log=None, minimum=None):
    """Env tamsayı eşiği — AŞAMA 4 (S4-A): geçersiz değer REDDEDİLİR.

    float('nan')/int dönüşümü başarıları YANILTZICI değildir ama
    `int(raw)` negatif değeri olduğu gibi kabul ederdi; NaN/Infinity
    tamsayı olamayacağından ValueError yolu zaten None üretir. Negatif
    eşik (minimum altı) anlamsız konfig → None (kapı güvenli varsayılan
    BLOCK üretir). Eşik İCAT EDİLMEZ — yalnız operatör değeri kabul
    edilir ya da hiçbiri."""
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return None
    try:
        v = int(raw)
    except ValueError:
        _cfg_log(log, name, "tamsayı değil")
        return None
    if minimum is not None and v < minimum:
        _cfg_log(log, name, f"minimum {minimum} altında")
        return None
    return v


def _cfg_float(name, log=None, minimum=None):
    """Env float eşiği — AŞAMA 4 (S4-A): NaN/±Infinity/negatif RED.

    Kusur (kaynakta doğrulandı): float('nan') BAŞARILI ayrıştırılır ve
    NaN marjin tamponu `avail < IM + NaN` karşılaştırmasını her zaman
    False yapardı → hesap-seviyesi marjin kontrolleri SESSİZ GEÇERDİ
    (fail-OPEN). Sonlu olmayan ve minimum altındaki değerler None
    döner (kapı güvenli varsayılan BLOCK üretir); AccountRiskGate
    kurucusu AYNI doğrulamayı bağımsız yapar (savunma derinliği)."""
    raw = os.environ.get(name)
    if raw is None or raw.strip() == "":
        return None
    try:
        v = float(raw)
    except ValueError:
        _cfg_log(log, name, "sayı değil")
        return None
    if not math.isfinite(v):
        _cfg_log(log, name, "sonlu değil (NaN/Infinity)")
        return None
    if minimum is not None and v < minimum:
        _cfg_log(log, name, f"minimum {minimum} altında")
        return None
    return v


def _load_t0(db_path):
    """T0 kalıcılığı (§7): restart sonrası geçmiş sinyal yeni emir
    üretemez — T0 ilk başlangıçta yazılır, sonrasında DB'den okunur."""
    if os.path.exists(db_path):
        try:
            con = sqlite3.connect(db_path)
            try:
                row = con.execute(
                    "SELECT value FROM live_state WHERE key='t0'"
                ).fetchone()
                if row:
                    return int(row[0]), False
            finally:
                con.close()
        except sqlite3.Error:
            pass
    return int(time.time() * 1000), True


def _build_universe(ex):
    """Ana sembol evreni — BEYNİN eligible contract discovery çıktısı.

    futures-brain.service ile AYNI hattı kullanır (contract_discovery.
    discover_contracts + canary_brain.eligible_symbols): fapi
    exchangeInfo'dan PERPETUAL + USDT quote + USDT margin + TRADING
    sözleşmeler. Sabit 8 sembol listesi BURADA KULLANILMAZ; aday sınırı
    (Top-8/10/20) YOK. Evren kurulamazsa boş döner → çağıran FATAL ile
    durur (eski 8 sembole sessiz geri dönüş YOK — fail-closed)."""
    info = ex.exchange_info()
    res = discover_contracts(fapi_info=info, dapi_info=None)
    return eligible_symbols(res), res


def _build_filters(ex, symbols):
    """Evren sembolleri için gerçek exchangeInfo filtreleri (public GET).
    Evren dışı sembol süzgesi YOK — beyin evreninin tamamı işlenebilir;
    hiçbir uygun sembol eski 8 sembol listesi nedeniyle dışarıda KALMAZ.
    BÖLÜM 2 (2026-12-10): ayrıştırma contract_discovery.parse_symbol_filters
    üzerinden — canary_live evren yenilemesiyle AYNI kod."""
    info = ex.exchange_info()
    return parse_symbol_filters(info, symbols)


def _build_liq_model(ex):
    """Gerçek leverageBracket + positionRisk + positionSide/dual + bakiye
    (§5/§6 — hepsi imzalı salt-okunur GET). positionRisk'ten sembol
    süzgesi YOK: pozisyonu olan her sembol (yabancı dahil) görünür."""
    lb = ex.leverage_brackets()
    pr = ex.position_risk()
    pm = ex.position_mode()
    bal = ex.balance()
    margin_modes = {}
    leverages = {}
    for r in pr:
        sym = r.get("symbol")
        if sym:
            margin_modes[sym] = str(r.get("marginType", "")).lower()
            try:
                leverages[sym] = int(r.get("leverage", 0))
            except (TypeError, ValueError):
                pass
    wallet = None
    for b in bal:
        if b.get("asset") == "USDT":
            # cross likidasyon için etkin cüzdan: crossWalletBalance
            wallet = float(b.get("crossWalletBalance")
                           or b.get("balance") or 0.0)
    one_way = (pm.get("dualSidePosition") is False)
    mode = POSITION_MODE_ONEWAY if one_way else POSITION_MODE_HEDGE
    liq = LiquidationModel(
        brackets_by_symbol=parse_leverage_brackets(lb),
        margin_modes=margin_modes, leverages=leverages,
        position_mode=mode, wallet_usdt=wallet)
    return liq, {"one_way": one_way, "wallet_usdt": wallet,
                 "margin_modes": margin_modes, "leverages": leverages}


def _build_tf_provider(ex):
    """AŞAMA 5 (§4.2 kural 8): ÜRETİM TF kanıt sağlayıcısını kurar.

    Parametreler KALİBRE EDİLMİŞ manifestten gelir (CANARY_TF_PARAMS_MANIFEST
    env; kodda lookback/halflife İCAT EDİLMEZ). Manifest yok/bozuksa
    sağlayıcı BAĞLANMAZ → (None, neden) döner; REQUIRED TF kapısı zaten
    fail-closed ENTRY bloklar (kural 9: sessiz çalışma YOK — neden
    operatör olay kaydında görünür).

    Dönen: (provider | None, neden | None, manifest_yolu)"""
    from canary_tf_provider import TfEvidenceProvider, TfParamsError
    manifest = os.environ.get(
        "CANARY_TF_PARAMS_MANIFEST",
        "/var/lib/futures-canary/tf_params_manifest.json")
    try:
        return TfEvidenceProvider(ex.klines, manifest), None, manifest
    except TfParamsError as e:
        return None, f"{e}", manifest


def main():
    db_path = os.environ.get("CANARY_DB",
                             "/var/lib/futures-canary/canary_live.db")
    log_dir = os.environ.get("CANARY_LOG_DIR", "/var/log/futures-canary")
    key = os.environ.get("BINANCE_KEY")
    secret = os.environ.get("BINANCE_SECRET")
    if not key or not secret:
        print("FATAL: BINANCE_KEY/BINANCE_SECRET yok", file=sys.stderr)
        return 2
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    os.makedirs(log_dir, exist_ok=True)

    ex = BinanceFuturesClient(key, secret)
    t0, first_start = _load_t0(db_path)

    # ANA SEMBOL EVRENİ (görev §1): beynin eligible contract discovery
    # çıktısı (~519). Boşsa BAŞLAMA — eski 8 sembole geri dönüş YOK.
    universe, discovery = _build_universe(ex)
    if not universe:
        print("FATAL: beyin evreni kurulamadı (discovery boş) — eski 8 "
              "sembol listesine geri DÖNÜLMÜYOR", file=sys.stderr)
        return 2

    # salt-okunur kurulum verileri (kapılar burada da fail-closed:
    # eksik veri → model UNVERIFIED → canary_live girişi bloklar)
    filters = _build_filters(ex, universe)
    liq, acct_info = _build_liq_model(ex)
    verify = {s: liq.verify(s)[0] for s in universe}

    # beyin karar kaynağı — futures-brain.service BRAIN_DB (salt-okunur;
    # execution beynin araştırma belleğine ASLA yazmaz)
    brain_db = os.environ.get("BRAIN_DB",
                              "/var/lib/futures-canary-brain/brain.db")
    brain = BrainDecisionSource(
        db_path=brain_db,
        max_age_ms=int(os.environ.get("BRAIN_DECISION_MAX_AGE_MS",
                                      str(DEFAULT_MAX_AGE_MS))),
        expected_model_version=MODEL_VERSION)

    # AŞAMA 5 (§4.2) + P0 ULTRA (BÖLÜM B) 2026-12-14: BEŞLİ (5m/15m/1h/4h/1d)
    # TF kapısını GERÇEK veri hattına bağla — sağlayıcı kurulumu (manifest
    # yok/sürüm-2 değil → None + neden; REQUIRED kapı fail-closed ENTRY
    # bloklar, sessiz çalışma YOK)
    tf_provider, tf_provider_reason, tf_manifest = _build_tf_provider(ex)

    # P0 ULTRA (BÖLÜM F/§8, 2026-12-14): GİRİŞ karar kaynağı — CANARY_ENTRY_SOURCE
    # env (canary_brain_runner AYNI etiketi okur; iki süreç farklı arm
    # edilemez). Varsayılan "legacy" (mevcut quality hattı). OPERATÖR
    # KARARI 2026-12-23: "v2" arşive kaldırıldı (archive/v2/) —
    # validate_entry_source bilinçli REDder (legacy'ye sessiz geri
    # düşüş YOK, fail-closed).
    from canary_entry_source import (ENTRY_SOURCE_LEGACY,
                                     validate_entry_source)
    entry_source = os.environ.get("CANARY_ENTRY_SOURCE", ENTRY_SOURCE_LEGACY)
    try:
        validate_entry_source(entry_source)
    except ValueError as e:
        print(f"FATAL: {e}", file=sys.stderr)
        sys.exit(2)
    lc = LiveCanary(db_path, ex, symbols=universe, t0_ms=t0,
                    filters=filters, liq_model=liq, log_dir=log_dir,
                    signal_source=SIGNAL_SOURCE_BRAIN, brain_source=brain,
                    tf_evidence_provider=tf_provider,
                    entry_source=entry_source)
    lc._log("live_orders.jsonl", {
        "t": int(time.time() * 1000), "kind": "ENTRY_SOURCE_CONFIGURED",
        "entry_source": entry_source,
        "note": "giris karar kaynagi etiketi (CANARY_ENTRY_SOURCE; brain "
                "runner ayni etiketi okur — iki taraf farkli arm "
                "edilemez). v2 kaynagi arsive kaldirildi (2026-12-23)"})
    if tf_provider is not None:
        lc._log("live_orders.jsonl", {
            "t": int(time.time() * 1000),
            "kind": "TF_PROVIDER_ATTACHED",
            "manifest": tf_manifest,
            "params": tf_provider.params,
            "note": "besli TF kapisi (5m/15m/1h/4h/1d) GERCEK kline "
                    "hattina bagli (kanit saglayici uretim "
                    "konfigurasyonunda)"})
    else:
        lc._log("live_orders.jsonl", {
            "t": int(time.time() * 1000),
            "kind": "TF_PROVIDER_NOT_CONFIGURED",
            "manifest": tf_manifest,
            "reason": tf_provider_reason,
            "note": "TF kanit saglayicisi KURULAMADI — REQUIRED TF kapisi "
                    "tum yeni ENTRY'leri fail-closed BLOKLAR (sessiz "
                    "calisma YOK; talimat §4.2 kural 9)"})
        print(f"TF_PROVIDER_NOT_CONFIGURED: {tf_provider_reason} — "
              "TF kapısı yeni ENTRY'leri bloklar", file=sys.stderr)

    # AŞAMA 5.3: dinamik boyutlama operatör parametreleri — YALNIZ env'den;
    # hiçbiri ayarlı DEĞİLSE sizing_params=None (sizing_mode=DYNAMIC_RISK
    # iken her giriş DS_PARAMS_UNCONFIGURED ile ENGELLENİR — fail-closed;
    # kaynak kodda eşik/oran icat EDİLMEZ, öneriler raporda).
    #   CANARY_SIZING_RISK_FRACTION_PER_TRADE (equity kesri, 0<x<=1)
    #   CANARY_SIZING_PORTFOLIO_RISK_FRACTION (equity kesri, 0<x<=1)
    #   CANARY_SIZING_EQUITY_MAX_AGE_MS (tamsayı ms >= 0)
    #   CANARY_SIZING_MIN_LIQUIDATION_STOP_RATIO (>= 1.0)
    from canary_dynamic_sizing import DynamicSizingParams, validate_params
    _sizing_cfg_log = lambda rec: lc._log("live_orders.jsonl", rec)  # noqa: E731
    _sp = DynamicSizingParams(
        _cfg_float("CANARY_SIZING_RISK_FRACTION_PER_TRADE",
                   log=_sizing_cfg_log),
        _cfg_float("CANARY_SIZING_PORTFOLIO_RISK_FRACTION",
                   log=_sizing_cfg_log),
        _cfg_int("CANARY_SIZING_EQUITY_MAX_AGE_MS",
                 log=_sizing_cfg_log, minimum=0),
        _cfg_float("CANARY_SIZING_MIN_LIQUIDATION_STOP_RATIO",
                   log=_sizing_cfg_log))
    if validate_params(_sp):
        # eksik/geçersiz → params BAĞLANMAZ (dinamik mod kullanılamaz;
        # neden kayda geçti — sessiz yok sayma YOK)
        _sp = None
    lc.sizing_params = _sp
    lc._log("live_orders.jsonl", {
        "t": int(time.time() * 1000), "kind": "SIZING_PARAMS_ATTACHED",
        "configured": _sp is not None,
        "note": "AŞAMA 5.3 dinamik boyutlama parametreleri operatör env "
                "konfiginden; eksikse sizing_mode=DYNAMIC_RISK girisleri "
                "DS_PARAMS_UNCONFIGURED ile engellenir (fail-closed)"})
    if first_start:
        lc._set_state("t0", str(t0))

    # B.1 İŞ 4: hesap-seviyesi CROSS risk kapısını bağla.
    # Eşikler YALNIZ operatör konfiginden (env); ayarlı DEĞİLSE kapı
    # güvenli varsayılan BLOCK üretir (kaynak kodda eşik icat EDİLMEZ).
    # Öneriler (dayanak canary_account_risk_gate docstring):
    #   CANARY_ACCOUNT_MAX_AGE_MS=30000, CANARY_ACCOUNT_MARGIN_BUFFER_USDT=50
    # (görev §3: öneri operatör onayı OLMADAN canlı ayara YAZILMAZ)
    # AŞAMA 4 (S4-A): modül-seviyesi doğrulayıcılar NaN/±Infinity/
    # negatif eşiği REDDEDER (None → BLOCK) ve gerekçeyi kayda yazar.
    _cfg_event_log = lambda rec: lc._log("live_orders.jsonl", rec)  # noqa: E731

    gate = AccountRiskGate(
        BinanceHttpTransport(key, secret),
        brackets_by_symbol=liq.brackets,   # kurulumda fetch edildi (ekstra çağrı YOK)
        client_prefix=CLIENT_PREFIX,
        max_age_ms=_cfg_int("CANARY_ACCOUNT_MAX_AGE_MS", log=_cfg_event_log,
                            minimum=0),
        margin_buffer_usdt=_cfg_float(
            "CANARY_ACCOUNT_MARGIN_BUFFER_USDT", log=_cfg_event_log,
            minimum=0))
    lc.rm.account_gate = gate
    lc._log("live_orders.jsonl", {
        "t": int(time.time() * 1000), "kind": "ACCOUNT_GATE_ATTACHED",
        "max_age_ms_configured": gate.max_age_ms is not None,
        "margin_buffer_configured": gate.margin_buffer_usdt is not None,
        "bracket_symbols": len(gate.brackets_by_symbol),
        "note": "esikler operatör env konfiginden; yoksa guvenli "
                "varsayilan BLOCK (canli giris izni DEGILDIR)"})
    brain_cycle = brain.latest_cycle()
    runner_start_rec = {
        "t": int(time.time() * 1000), "kind": "RUNNER_START",
        "first_start": first_start, "t0": t0,
        "signal_source": SIGNAL_SOURCE_BRAIN,
        "entry_source": entry_source,
        "brain_model_version_expected": MODEL_VERSION,
        "brain_db": brain_db,
        "brain_latest_cycle": brain_cycle,
        "universe_symbols": len(universe),
        "universe_discovery": {
            "coins": discovery.coin_count,
            "contracts_fapi": sum(
                1 for coin in discovery.coins for c in coin.contracts
                if c.venue == "fapi"),
            "eligible": len(universe)},
        "filters_loaded": len(filters),
        "liq_verified": verify, "account": acct_info,
        "entry_policy": lc.entry_policy,
        "entry_paused": lc.entry_paused,
        "commit": os.environ.get("CANARY_COMMIT", "unspecified"),
        "git_head": _git_head()}
    lc._log("live_orders.jsonl", runner_start_rec)
    # 2026-12-24 (P3-1): RUNNER_START aynası — küçük, rotasyon-dayanıklı
    # durum dosyası. Monitorün runner:release/entry_source okumaları daha
    # önce live_orders.jsonl'nin son 512KB'lık penceresini tarıyordu;
    # liq_verified sözlüğü TEK SATIRI ~500KB ve günlük trafik kaydı
    # saatlerde pencere dışına taşıyor (kronik UNKNOWN kanıtı
    # 2026-12-24) — log rotasyonu ise kaydı tamamen siler. Ayna her
    # başlangıçta ATOMİK yazılır (geçici dosya + os.replace); başarısızlık
    # yalnızca uyarı niteliğindedir, ana akış ASLA etkilenmez.
    _write_runner_start_mirror(db_path, runner_start_rec)

    def _shutdown(signum, frame):
        lc._log("live_orders.jsonl", {"t": int(time.time() * 1000),
                                      "kind": "RUNNER_SIGNAL",
                                      "signal": signum})
        lc.stop()
        sys.exit(0)

    signal.signal(signal.SIGTERM, _shutdown)
    signal.signal(signal.SIGINT, _shutdown)
    return lc.run()


if __name__ == "__main__":
    sys.exit(main())
