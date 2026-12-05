"""Repo-kökü test izolasyonu: balina order-book örneklemesi gerçek sleep(5) yapmasın (testler yavaşlamasın).
whale_engine.fetch_whale_inputs sleep/clock'u parametreyle de alır; bu fixture yalnız varsayılan time.sleep'i susturur.

GÖREV 9 §5 (2026-12-02) — SIZINTI DÜZELTMESİ (kök neden):
ESKİ davranış: monkeypatch.setattr(whale_engine.time, "sleep", ...) —
whale_engine.time PAYLAŞILAN stdlib time modülü NESNESİDİR; attribute
set etmek tüm sürecin time.sleep'ini no-op yapar. Sonuç: pytest altında
her testte gerçek sleep çalışmazdı. Bilinen kurban:
tests/test_sl_intent_race.py::test_race_without_intent_places_double_sl
— FakeExchange.place_sl içindeki time.sleep(0.02) TOCTOU yarış penceresini
açar; no-op sleep ile pencere kapanır, ikinci thread'in kontrolü ilk
yerleştirmeden SONRA çalışır → beklenen ÇİFTE SL oluşmaz (deterministik
RED: 8/8 pytest fail; conftest'siz doğrudan çalıştırma 5/5 count=2 —
yarış gerçekte VAR, gösterim altyapı hatasıyla bastırılıyordu).

YENİ davranış: whale_engine'in 'time' ADINA modül-yerel bir shim takılır
(gerçek time üyeleri kopyalanır, yalnız sleep no-op). Global time.sleep
DOKUNULMAZ — testlerin zamanlama semantiği dürüst kalır. whale_engine'in
sleep(5) örneklemesi hâlâ susturulur (fixture'ın asıl amacı).
"""
import types

import pytest

import whale_engine


@pytest.fixture(autouse=True)
def _no_real_book_sampling_sleep(monkeypatch):
    real = whale_engine.time
    shim = types.ModuleType("time_no_sleep")
    for key, value in vars(real).items():
        if key != "sleep":
            setattr(shim, key, value)
    shim.sleep = lambda _s: None
    monkeypatch.setattr(whale_engine, "time", shim)
