#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""position_sizing_stressed_20261207.py — TALİMAT D / §3 C4:
Pozisyon boyutu SAF FONKSİYONU — risk bütçesi ÷ stresli stop.

KURAL (talimat D §3 C4):
  boyut = risk_bütçesi / stresli-stop kayıp oranı
  stresli-stop kayıp oranı (notional yüzdesi) =
      temel stop mesafesi (entry→stop)
    + gap payı                (stop düzeyini AŞAN atlama)
    + slippage payı           (çıkış dolgu kayması, yön başına)
    + komisyon                (giriş + çıkış taker)
    + funding                 (bar başına × beklenen tutma barı)

  - SAF fonksiyon: girdiler → çıktı; I/O/durum/global YOK.
  - Fail-closed: geçersiz girdi (≤0, NaN, inf, stop==entry, negatif
    stres parametresi) → ValueError; sayı ÜRETİLMEZ.
  - Canlı emir ve canlı kod entegrasyonu YOKTUR (araştırma fonksiyonu;
    üretim sizing motoru canary_brain_sizing.py'de ayrıdır ve
    DEĞİŞTİRİLMEDİ).

Kullanım: python3 -I ile import edilip
  size_position_stressed(...) çağrılır; birim testleri
  tests/test_position_sizing_stressed_20261207.py.
"""
import math


def size_position_stressed(
    *,
    risk_budget_usdt: float,
    entry_price: float,
    stop_price: float,
    gap_pct: float,
    slippage_pct: float,
    commission_pct: float,
    funding_per_bar_pct: float,
    expected_hold_bars: int,
) -> dict:
    """Pozisyon boyutu — risk bütçesi ÷ stresli stop (saf fonksiyon).

    Parametreler (yüzde değerler 0.05 = %0.05):
      risk_budget_usdt     : bu pozisyonda kaybedilebilecek azami para
      entry_price / stop_price : planlanan giriş ve stop fiyatı
      gap_pct              : stop'un ÖTESİNE atlama payı (notional %)
      slippage_pct         : çıkış dolgu kayması (tek yön, notional %)
      commission_pct       : TOPLAM giriş+çıkış komisyonu (notional %)
      funding_per_bar_pct  : bar başına funding (notional %, işaret-
                             siz üst-tahmin; short'da da pozitif alınır)
      expected_hold_bars   : beklenen tutma süresi (bar)

    Dönüş:
      {"notional_usdt", "qty_base", "base_stop_distance_pct",
       "stressed_stop_distance_pct", "stress_components_pct",
       "loss_at_stressed_stop_usdt", "risk_budget_usdt"}

    Hedef sabiti: stresli senaryoda (gap + slippage + komisyon +
    funding dahil) kayıp TAM risk_budget_usdt olur.
    """
    # ---- fail-closed girdi doğrulaması --------------------------------
    def _chk(x, name, positive=True):
        if isinstance(x, bool) or not isinstance(x, (int, float)):
            raise ValueError(f"{name}: sayı değil ({x!r})")
        if math.isnan(x) or math.isinf(x):
            raise ValueError(f"{name}: NaN/inf kabul edilmez")
        if positive and x <= 0:
            raise ValueError(f"{name}: pozitif olmalı (aldı: {x})")

    _chk(risk_budget_usdt, "risk_budget_usdt")
    _chk(entry_price, "entry_price")
    _chk(stop_price, "stop_price")
    # stres parametreleri ≥ 0: sıfır SERBEST (stres yok), negatif YASAK
    for name, v in (("gap_pct", gap_pct), ("slippage_pct", slippage_pct),
                    ("commission_pct", commission_pct),
                    ("funding_per_bar_pct", funding_per_bar_pct)):
        _chk(v, name, positive=False)
        if v < 0:
            raise ValueError(f"{name}: negatif olamaz (aldı: {v})")
    if not isinstance(expected_hold_bars, int) or isinstance(
            expected_hold_bars, bool):
        raise ValueError("expected_hold_bars: tam sayı olmalı")
    if expected_hold_bars < 0:
        raise ValueError("expected_hold_bars: negatif olamaz")
    if entry_price == stop_price:
        raise ValueError("stop_price == entry_price (sıfır mesafe — "
                         "boyut tanımsız; fail-closed)")

    # ---- temel stop mesafesi ------------------------------------------
    base_stop_distance_pct = abs(entry_price - stop_price) / entry_price

    # ---- stres bileşenleri (hepsi notional yüzdesi) --------------------
    funding_total_pct = funding_per_bar_pct * expected_hold_bars
    stress = {
        "base_stop_distance_pct": base_stop_distance_pct * 100.0,
        "gap_pct": gap_pct,
        "slippage_exit_pct": slippage_pct,
        "commission_roundtrip_pct": commission_pct,
        "funding_total_pct": funding_total_pct,
    }
    stressed_frac = (base_stop_distance_pct
                     + (gap_pct + slippage_pct + commission_pct
                        + funding_total_pct) / 100.0)
    if stressed_frac <= 0:
        raise ValueError("stresli stop mesafesi ≤ 0 — boyut tanımsız "
                         "(fail-closed)")

    # ---- boyut ---------------------------------------------------------
    notional_usdt = risk_budget_usdt / stressed_frac
    qty_base = notional_usdt / entry_price

    return {
        "notional_usdt": notional_usdt,
        "qty_base": qty_base,
        "base_stop_distance_pct": round(stress["base_stop_distance_pct"], 6),
        "stressed_stop_distance_pct": round(stressed_frac * 100.0, 6),
        "stress_components_pct": {k: round(v, 6)
                                  for k, v in stress.items()},
        "loss_at_stressed_stop_usdt": notional_usdt * stressed_frac,
        "risk_budget_usdt": risk_budget_usdt,
    }
