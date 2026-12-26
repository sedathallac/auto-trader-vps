"""canary_live.py — BLOK28.1: Futures LIVE Canary runtime (RC — EMİR GÖNDERMEZ
bu görevde; canlı başlatma ayrı operatör onayı).

Mimari (görev §0-§7):
  - İKİ bağımsız döngü: strategy_loop (300s, H1 sinyal) + risk_loop (yeni
    Mark Price güncellemesi başına, en fazla 5s kadans; 300s'i BEKLEMEZ).
  - Tekil worker: flock dosya kilidi + DB lease (aynı DB'de ikinci instance
    başlamayı reddeder).
  - Pozisyon bazlı risk çıkışı: -5 USDT → EXIT_PENDING → reduce-only MARKET
    çıkış → positionRisk ile FLAT doğrulaması → ancak sonra CLOSED.
    H1 flip BEKLENMEZ (§2).
  - Toplam -10 USDT → kalıcı HALT state machine:
    CANARY_ACTIVE → CANARY_HALT_INTENT → CANARY_RISK_HALTED →
    CANARY_EXITING_ALL → CANARY_EXIT_RECONCILIATION → CANARY_FLAT_VERIFIED →
    CANARY_HALT_LOCKED (yalnız operatör).
  - UNKNOWN emir (POST timeout): körlemesine tekrar gönderilmez; client id ile
    sorgulanır, positionRisk/açık emirlerle çözülür (§2.3).
  - Borsa tarafı koruma: her pozisyon için STOP_MARKET CONDITIONAL
    (closePosition=true, workingType=MARK_PRICE, triggerPrice=-5 USDT bütçesinden);
    borsada DOĞRULANANA dek pozisyon PROTECTED sayılmaz; koruma kurulamazsa
    giriş yok + reduce-only çıkış (§5).
  - Likidasyon: LiquidationModel (gerçek leverageBracket) doğrulaması olmadan
    giriş yok (§6) → LIQUIDATION_RISK_UNVERIFIED.
  - Restart: önce exchange mutabakatı → sahiplik → risk DB → en son giriş
    değerlendirmesi (§4.2).
  - F-a…F-g eşdeğerleri: çıkış sonrası artık koruma emri çözümü (F-a), flat
    doğrulamadan CLOSED yazılmaz (F-b), doğrulanamayan koruma kapsamı girişi
    bloklar (F-c), kesinti 'pozisyon yok' OKUNMAZ (F-d), -2021 sınıflandırılır
    (F-e), koruma/çıkış taze positionRisk okur (F-g).


BLOK32 (2026-11-25, operatör strateji kararı): giriş politikası
QUALITY_BIDIRECTIONAL — çift yönlü LONG/SHORT quality-based
target-following. Girişler yalnızca momentum flip'ine bağlı DEĞİL: her YENİ
kapalı mumpda mevcut hedef yön (engine target) bağımsız LONG/SHORT kalite
skoruyla doğrulanır (canary_quality.py — kalibre edilmiş eşikler, hysteresis
episode makinesi, fail-closed bileşen hesabı). Kalite eşiği geçilmedikçe
emir YOK; flip tek başına giriş hakkı VERMEZ (flip tüketilir + görünür
QUALITY_INSUFFICIENT_FLIP kaydı). Reversal (One-way): ters sinyalde ÖNCE
reduce-only çıkış → borsada flat doğrulama → ancak sonraki barlarda yeni
yön değerlendirmesi; aynı sembolde ikinci pozisyon ASLA açılmaz.
FLIP_ONLY politikası (kanonik araştırma davranışı) entry_policy bayrağıyla
korunur — legacy testler ve flip-only semantiği değişmez.

Operatör limitleri canary_risk.RiskManager'da merkezî ve değiştirilemez.
"""
import contextlib
import fcntl
import json
import math
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Optional

from canary_risk import (RiskManager, OrderRejected, MAX_OPEN_POSITIONS,
                         MAX_POSITION_NOTIONAL, MAX_TOTAL_NOTIONAL,
                         MAX_POSITION_NET_LOSS, MAX_CANARY_NET_LOSS,
                         MARK_STALE_S, STATUS_HALTED, _LOSS_EPS)
from canary_exchange import (ExchangeError, ExchangeUnavailable,
                             UnknownResult, BinanceApiError)
from canary_liquidation import (LiquidationModel,
                                LIQUIDATION_RISK_UNVERIFIED,
                                parse_leverage_brackets)
from h1_adapter import H1SignalEngine
from canary_brain import (TAKER_FEE_PCT, CALIBRATION_8SYM,
                          calibration_confidence, roundtrip_cost_pct,
                          eligible_symbols)
from contract_discovery import discover_contracts, parse_symbol_filters
from canary_brain_adapter import (SIGNAL_SOURCE_H1, SIGNAL_SOURCE_BRAIN,
                                  BrainDecisionSource,
                                  decision_bar_open_ts_for)
from canary_dynamic_sizing import (DynamicSizingParams, dynamic_size,
                                   validate_params,
                                   DS_STOP_UNAVAILABLE,
                                   DS_EQUITY_STALE, DS_EQUITY_UNAVAILABLE,
                                   DS_COSTS_UNAVAILABLE,
                                   DS_HELD_RISK_UNAVAILABLE,
                                   DS_MARGIN_UNVERIFIED)
from canary_entry_auth import (AuthStatus, EntryAuthStore,
                               EntryNotAuthorized,
                               classify_order, evaluate_state_gates,
                               parse_flag_strict,
                               evaluate_live_phase,
                               LP_DB_ERROR, LP_INTEGRITY_FAIL,
                               LP_LIMITS_MISSING,
                               ORDER_CLASS_ENTRY,
                               GATE_FINAL, GATE_RISK, GATE_STRATEGY,
                               GATE_PASS, GATE_RED, GATE_SKIPPED,
                               FLAG_FALSE, FLAG_TRUE, FLAG_UNKNOWN)
from canary_stop_risk import (contract_tolerance_usdt,
                              position_stop_budget, protection_usable_budget,
                              stop_applicable, stop_loss_estimate,
                              stop_trigger_price, tick_grid_equal)
from canary_tf_gate import (evaluate_unanimous_direction,
                            verdict_block_summary,
                            tf_gate_token_key, TF_GATE_REQUIRED,
                            TF_GATE_OFF, TF_GATE_TOKEN_TTL_MS,
                            make_tf_gate_token_value, tf_gate_token_verdict,
                            TF_GATE_CURRENT_CYCLE_KEY,
                            FIVE_TF_UNANIMOUS_BLOCK)
from canary_entry_source import (ENTRY_SOURCE_LEGACY, ENTRY_SOURCE_HYP031,
                                 validate_entry_source)
from canary_hyp031 import (HOLD_H as _HYP031_HOLD_H,  # 168h tutma sözleşmesi
                           HYP031_STATUS_OK, resolve_week)
import canary_quality as cq

# LEGACY 8 sembollük sabit evren — yalnız FLIP_ONLY/legacy testler ve
# reference kayıt için durur. Üretim (BRAIN_PRIMARY) evreni canary_runner
# beynin eligible contract discovery çıktısından kurar (görev §1: eski
# liste yeni işlem evreninin belirleyicisi DEĞİLDİR).
# GÖREV 2026-11-27 §3.10: bu sabit LiveCanary kurulum yolunda ARTIK
# varsayılan DEĞİLDİR — symbols parametresi ZORUNLUDUR (aşağıda None
# kontrolü); 8 sembole sessiz geri dönüş fiziksel olarak imkânsız.
SYMBOLS = ["BTCUSDT", "ETHUSDT", "ADAUSDT", "BNBUSDT", "DOGEUSDT",
           "LINKUSDT", "SOLUSDT", "XRPUSDT"]

# GÖREV 2026-11-27 §3.7/§11: beyin modunda çıkış semantiği — operatör
# live_state onay kapısı (C3, fail-closed). İki geçerli değer:
#   RISK_ONLY   — çıkışlar YALNIZ risk katmanında (girişte STOP_MARKET SL
#                 + −5 SAFE_EXIT + −10 HALT); H1 hedef-çıkış çalışmaz.
#   RISK_AND_H1 — risk katmanı + MEVCUT H1 hedef-yön çıkış mekanizması
#                 (operatör sözleşmesi 2026-11-27: "mevcut H1 target-exit
#                 mekanizması BRAIN modunda da çalışmalıdır" — yeni eşik/
#                 trailing/TP ICAT EDILMEZ; _quality_target_exits aynen).
# Operatör brain_exit_policy yazmadıkça beyin adayları emir zincirine
# GİRMEZ: exit belirsizliği sessiz dormansi değil, somut teknik blokerdir.
BRAIN_EXIT_POLICY_KEY = "brain_exit_policy"
BRAIN_EXIT_POLICY_RISK_ONLY = "RISK_ONLY"
BRAIN_EXIT_POLICY_RISK_AND_H1 = "RISK_AND_H1"
BRAIN_EXIT_POLICIES = (BRAIN_EXIT_POLICY_RISK_ONLY,
                       BRAIN_EXIT_POLICY_RISK_AND_H1)

# AŞAMA 5.3 (2026-12-04) — pozisyon büyüklüğü modu: operatör canary_state
# onay kapısı (brain_exit_policy deseniyle aynı — fail-closed). İki değer:
#   FIXED_NOTIONAL (varsayılan/anahtar yok) — mevcut kanonik davranış:
#                 CANARY_NOTIONAL×(1−ENTRY_SIZE_BUFFER) sabit hedef, beyin
#                 önerisi yalnız tavana kadar KISILARAK kabul edilir.
#   DYNAMIC_RISK  — equity×operatör oranı risk bütçesi / stop+maliyet
#                 birim riski (canary_dynamic_sizing). sizing_params YOKSA
#                 ya da herhangi bir girdi doğrulanamazsa giriş ENGELLENİR
#                 (sabit boyuta sessiz dönüş YOKTUR — fail-closed).
# Hard notional/loss limitleri (100/100/5/10 USDT) her iki modda da
# guardrail olarak ÇALIŞMAYA DEVAM EDER (hedef değil, güvenlik tavanı).
SIZING_MODE_KEY = "sizing_mode"
SIZING_MODE_FIXED = "FIXED_NOTIONAL"
SIZING_MODE_DYNAMIC = "DYNAMIC_RISK"
# dinamik modda GERİ ALINABİLİR (veri geçiciliği) DS ret kodları — beyin
# kararı tazelik penceresi içinde yeniden değerlendirilir; kalanlar kalıcı
# (yapılandırma/filtre/kısıt kaynaklı)
DS_RETRYABLE_CODES = (DS_EQUITY_STALE, DS_EQUITY_UNAVAILABLE,
                      DS_COSTS_UNAVAILABLE, DS_HELD_RISK_UNAVAILABLE,
                      DS_MARGIN_UNVERIFIED)

# AŞAMA 3 (P1) 2026-11-28 — beyin kararı dedup YAŞAM DÖNGÜSÜ değerleri
# (brainsig:{decision_id} anahtarının DEĞERİ). Eski biçim (yalnız yön
# sayısı "-1"/"1") tüketilmiş sayılır (fail-closed: tanınmayan değer
# yeniden çalıştırma İZİNİ vermez).
#   NEW                → anahtar YOK (hiç değerlendirilmedi)
#   RETRYABLE_BLOCK    → geri alınabilir engel (pause/yön kilidi/T0/HALT/
#                        gate meşgul/fiyat geçici yok) — karar TAZESEN
#                        korunur, tazelik penceresi içinde yeniden denene
#                       bilir; "@ts" soneğuyle yeniden deneme zamanı taşınır
#   RESERVED-INTENT    → giriş INTENT'i deftere yazıldı (cid ayrıldı) —
#                        KALICI tüketim (mükerrer POST önlenir)
#   SUBMITTED          → POST başarılı
#   UNKNOWN            → POST belirsiz (çözümleme defter üzerinden)
#   FILLED             → giriş doldu (terminal)
#   PERMANENT_REJECT   → kalıcı ret (sapma/aşırı bayat/polika tanımsız/
#                        kayıt ret nedenleri/boyutlama geçersiz/borsa reddi)
BD_RETRYABLE_BLOCK = "RETRYABLE_BLOCK"
BD_RESERVED_INTENT = "RESERVED-INTENT"
BD_SUBMITTED = "SUBMITTED"
BD_UNKNOWN = "UNKNOWN"
BD_FILLED = "FILLED"
BD_PERMANENT_REJECT = "PERMANENT_REJECT"
# RETRYABLE_BLOCK yeniden deneme aralığı — her strateji döngüsünde tekrar
# değerlendirme kayıt/olay selini önler (tazelik penceresi 5h ile sınırlı)
BRAIN_DECISION_RETRY_MS = 300_000
# BLOK29.1 (2026-11-25): hedef notional TEK MERKEZİ KAYNAK'TAN türetilir —
# canary_risk.MAX_POSITION_NOTIONAL (100 USDT). Burada ayrı sayı YOKTUR;
# operatör limiti değişirse yalnızca canary_risk.py güncellenir.
CANARY_NOTIONAL = MAX_POSITION_NOTIONAL

# ---- PROVIZYONEL politika parametreleri (operatör onayı bekliyor — §14) ----
MARK_STALE_AFTER_SECONDS = MARK_STALE_S          # 30s (BLOK28.0'dan devralınan)
STRATEGY_LOOP_S = 300.0                           # H1 sinyal döngüsü
RISK_LOOP_S = 5.0                                 # mark örnekleme temposu

BAR_MS = 4 * 3600 * 1000
WARMUP_BARS = 400

# BLOK31 (2026-11-25): giriş ANI fiyat/boyutlama güvenliği — eski bar
# açılış fiyatıyla saatler sonra MARKET emir gönderme hatasının düzeltmesi.
# NOTIONAL_SLIPPAGE_TOL KALDIRILDI: fill sonrası %1 tolerans, 100 USDT
# operatör hard cap'ini fiilen 101'e çıkarıyordu; artık hard cap = 100
# (ihlal → reduce-only çıkış + açık ihlal kaydı) ve qty, slippage payıyla
# AŞAĞI boyutlanır (ENTRY_SIZE_BUFFER).
PRICE_STALE_MS = 30_000             # bookTicker güncelliği (MARK_STALE_S hizalı)
SIGNAL_PRICE_DEVIATION_MAX = 0.02   # taze icra fiyatı ↔ sinyal kapanışı sapması
ENTRY_SIZE_BUFFER = 0.01            # MARKET slippage payı — qty aşağı boyutlanır

# HALT state machine (§3)
HALT_ACTIVE = "CANARY_ACTIVE"
HALT_INTENT = "CANARY_HALT_INTENT"
HALT_RISK = "CANARY_RISK_HALTED"
HALT_EXITING_ALL = "CANARY_EXITING_ALL"
HALT_RECON = "CANARY_EXIT_RECONCILIATION"
HALT_FLAT_VERIFIED = "CANARY_FLAT_VERIFIED"
HALT_LOCKED = "CANARY_HALT_LOCKED"
HALT_STATES = (HALT_ACTIVE, HALT_INTENT, HALT_RISK, HALT_EXITING_ALL,
               HALT_RECON, HALT_FLAT_VERIFIED, HALT_LOCKED)

# R3-P0 (2026-12-09): koruma sağlığı durumları. Kabul denetimi bulgusu:
# HALT tetiği operatör bayrağına (enforce_fail_halt_enabled) bağlı bırakılınca
# güvenli giriş engeli de isteğe bağlı hâle geliyordu — koruma döngüsü kırıkken
# ENTRY emri fiziksel gönderiliyordu (denetim S6a-c/S6b). Koruma sağlığı artık
# HALT'tan BAĞIMSIZ zorunlu bir giriş kapısıdır (fail-closed).
PROTECTION_HEALTHY = "HEALTHY"
PROTECTION_UNHEALTHY = "PROTECTION_UNHEALTHY"
PROTECTION_STATE_UNKNOWN = "PROTECTION_STATE_UNKNOWN"

CLIENT_PREFIX = "C281"               # sahiplik kanıtı: clientOrderId öneki

# emir durumları (live_orders.status)
O_INTENT = "INTENT"                  # kaydedildi, gönderilmedı
O_SUBMITTED = "SUBMITTED"
O_UNKNOWN = "UNKNOWN"                # POST timeout — §2.3
O_FILLED = "FILLED"
O_PARTIAL = "PARTIALLY_FILLED"
O_CANCELED = "CANCELED"
O_REJECTED = "REJECTED"
O_TRIGGERED = "TRIGGERED"            # algo koruma tetiklendi

# P1 2026-12-17 — koruma emri satırının PERİYODİK doğrulama/retry kümesi.
# "NEW": borsanın algo kabul yanıtı _upsert_order'a algoStatus YAZAR;
# yeniden yerleşim sonrası satır NEW kalır ve eski küme (INTENT/UNKNOWN/
# SUBMITTED) onu DIŞLADIĞINDAN doğrulama sonsuza dek çalışmıyordu
# (ASTER vakası: P_PENDING + NEW → ölü kilit). TERMINAL durumlar
# (TRIGGERED/FILLED/CANCELED/EXPIRED/REJECTED) bilinçli olarak DIŞIDADIR
# — yeniden doğrulanmaz, O_REJECTED ayrıca P_FAILED çıkışına gider.
_PROTECTION_RETRY_ORDER_STATUSES = (O_INTENT, O_UNKNOWN, O_SUBMITTED, "NEW")

# live_positions.protection_status
P_PENDING = "PROTECTION_PENDING"
P_VERIFIED = "PROTECTED"
P_FAILED = "PROTECTION_FAILED_EXIT_PENDING"
P_TRIGGERED = "PROTECTION_TRIGGERED"
P_CANCELED = "PROTECTION_CANCELED"
# GÖREV 2026-11-28 (recovery): muhasebe kapanışıyla AYNI transaction'da
# yazılan pending işaret — CLOSED pozisyonun koruma emri temizliği borsa
# tarafından DOĞRULANANA kadar kalır; restart sonrası recovery bu işaretten
# kalan işi bulur (yeni tablo/kolon YOK — mevcut protection_status kolonu
# üzerinde yeni enum DEĞERİ)
P_CLEANUP = "PROTECTION_CLEANUP_PENDING"

# live_positions.exit_status
X_NONE = "NONE"
X_PENDING = "EXIT_PENDING"
X_UNKNOWN = "EXIT_UNKNOWN"
X_PARTIAL = "EXIT_PARTIAL"
X_UNCONFIRMED = "EXIT_PENDING_UNCONFIRMED"   # kesinti — flat iddia EDİLMEZ
X_CONFIRMED = "EXIT_CONFIRMED"

# GÖREV 2026-12-01 (atomik pozisyon giriş kilidi) + DÜZELTME 2026-12-02:
# OPERASYONEL giriş sınırı — RiskManager'ın MAX_OPEN_POSITIONS=2 RİSK
# sabitinden AYRI ve BAĞIMSIZ bir operasyonel kaptır. Operatörün açık ve
# bağlayıcı talimatı: MAKSİMUM 2 EŞZAMANLI AÇIK Futures pozisyonu (ilk
# değer 1'di; 2026-12-02 düzeltmesiyle 2). İki kavram bilinçli olarak
# ayrı tutulur: (1) rm.MAX_OPEN_POSITIONS=2 → risk katmanının hard limiti
# (DEĞİŞMEDİ); (2) bu sabit → operasyonel faz sınırı (slot hesabı bekleyen
# emirleri de sayar — rm'den DAHA SIKI görünebilir). Artırılması AYRI
# operatör onayı ister — çalışma anında yapılandırma dosyası/env ile
# yükseltilebilir DEĞİLDİR (yanlışlıkla açılamasın); yalnız kod incelemeli
# değişiklikle (bu sabit) veya canary_runner'a bilinçli parametreyle
# değiştirilir. BLOK işlevi için ret etiketi: OPERATIONAL_POSITION_CAP.
OPERATIONAL_MAX_OPEN_POSITIONS = 2

# AŞAMA 6 (§5, 2026-12-10): 15m KARAR DÖNGÜSÜ başına YENİ coin girişi
# bütçesi. Beyin adayları kalite sırasıyla işlenir; en iyi aday
# gönderime ulaştığında (FILLED/SUBMITTED/UNKNOWN) aynı döngünün kalan
# adayları işlenmez (CYCLE_ENTRY_BUDGET_SPENT — bir sonraki 15m
# döngüsünde taze kanıtla yeniden değerlendirilirler). RED/BLOKE olan
# aday bütçe TÜKETMEZ. 2 pozisyon cap'i (yukarıdaki operasyonel limit +
# risk katmanı hard cap'ı) bundan BAĞIMSIZ olarak korunur — bu sabit
# yalnız döngü-içi yeni giriş hızını sınırlar.
MAX_NEW_ENTRIES_PER_CYCLE = 1

# BÖLÜM 2 (P0, 2026-12-10): CANLI evren periyodik yenileme aralığı.
# Kurulum anındaki keşiften SONRA yeni listelenen kontratlar da evrene
# girebilsin (restart beklemeden). Yenileme: exchangeInfo keşfi → yeni
# sembollerin süzgeçleri + likidasyon girdileri → self.symbols/filters/
# liq ATOMİK yeniden bağlanır (dict/list yeniden bağlama — risk thread'i
# okurken yarı-güncelleme görmez). Fail-closed: keşif/hesap verisi
# alınamazsa MEVCUT evren KORUNUR (UNIVERSE_REFRESH_FAILED olayı; eski 8
# sembole dönüş YOK — evren yalnız KÜÇÜLMEZ/büyür, asla boşalmaz).
# Alt sınır 15 dk: 2 vCPU VPS'te kontrolsüz keşif sıklığı YOK (exchangeInfo
# ağırlığı 1; positionRisk/leverageBracket imzalı salt-okunur GET'ler).
UNIVERSE_REFRESH_MIN_INTERVAL_MS = 15 * 60 * 1000
UNIVERSE_REFRESH_INTERVAL_MS = max(
    int(os.environ.get("CANARY_UNIVERSE_REFRESH_MS",
                       str(4 * 60 * 60 * 1000))),
    UNIVERSE_REFRESH_MIN_INTERVAL_MS)

# operasyonel slot için "kapanışı TAMAMLANMIŞ" sayılan koruma durumları:
# P_CANCELED (temizlik doğrulandı), P_TRIGGERED (stop tetiklendi — bağlı
# normal emir doğrulaması _finalize_algo_terminal'de), P_FAILED (koruma
# hiç yerleşmemiş — borsada temizlenecek şey YOK). Bunların DIŞINDAKİ her
# değer (P_PENDING/P_VERIFIED/P_CLEANUP/...) CLOSED pozisyonda dahi slotu
# DOLU tutar (fail-closed — görev §3A).
_PROTECTION_DONE_STATES = (P_CANCELED, P_TRIGGERED, P_FAILED)

LIVE_SCHEMA = """
CREATE TABLE IF NOT EXISTS live_orders (
    client_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,              -- ENTRY / EXIT / PROTECTION
    symbol TEXT NOT NULL,
    pos_id INTEGER,
    attempt INTEGER NOT NULL DEFAULT 1,
    exchange_id TEXT,
    status TEXT NOT NULL,
    params TEXT,
    result TEXT,
    created_ts INTEGER NOT NULL,
    updated_ts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS live_positions (
    pos_id INTEGER PRIMARY KEY,
    symbol TEXT NOT NULL,
    protection_client_id TEXT,
    protection_status TEXT NOT NULL DEFAULT 'PROTECTION_PENDING',
    exit_client_id TEXT,
    exit_status TEXT NOT NULL DEFAULT 'NONE',
    exit_reason TEXT,
    updated_ts INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS live_state (
    key TEXT PRIMARY KEY, value TEXT NOT NULL);
"""


class WorkerLockHeld(Exception):
    """Tekil risk worker kilidi başkasında (§4.2)."""


class EntryGateBusy(Exception):
    """Ortak giriş-kapısı kilidi (flock) timeout içinde alınamadı —
    fail-closed: emir GÖNDERİLMEZ (BLOK30 §4)."""


# ============================================================================
# BLOK30 — KALICI ENTRY PAUSE (operatör kontrolü; HALT'tan TAMAMEN BAĞIMSIZ)
#
#   entry_paused=0 → yeni girişler mevcut TÜM güvenlik kontrollerine tabidir
#   entry_paused=1 → yeni giriş emirleri engellenir; risk döngüsü, SAFE_EXIT,
#                    -5/-10 limitleri, HALT state machine, koruma doğrulama,
#                    strateji ÇIKIŞLARI ve mevcut pozisyon yönetimi ÇALIŞIR
#
# Durum live_state tablosunda kalıcıdır (restart sıfırlayamaz); yalnızca
# operatör aracı (canary_control.py resume) kaldırabilir. HALT mekanizmasına
# (halt_state / rm.status) DOKUNULMAZ — PAUSE global HALT'ı bastırmaz.
#
# Eşzamanlılık (§4): uygulama süreci ile CLI süreci arasındaki TEK
# senkronizasyon noktası, DB ile aynı dizinde tutulan ortak OS kilidi
# `<db>.entry-gate.lock` (fcntl.flock)'tir. Giriş zinciri bu kilidi INTENT
# kaydı + new_order() + sonuç yazımı boyunca TUTAR; operatör pause/resume
# yazımı da AYNI kilidi almadan durum değiştirMEZ. Böylece "kontrol sonrası
# emir öncesi PAUSE açıldı" yarış penceresi kapanır. Python threading
# kilidi ayrı süreci serileştiremeyeceği için flock ZORUNLUDUR.
# Kilit sıralaması: entry chain → _entry_lock (thread) → entry-gate (flock)
# → sqlite yazımı; pause/resume → entry-gate (flock) → sqlite yazımı.
# Deadlock yok: flock hiçbir zaman thread kilitleri bekleyen bir yolda
# tutulmaz; risk döngüsü ve çıkışlar bu kilide DOKUNMAZ.
# ============================================================================
ENTRY_PAUSE_KEY = "entry_paused"

# BLOK32 görev-2: yön başına (LONG/SHORT) bağımsız canlı giriş izni.
# Kalıcı live_state anahtarları; değer TAM OLARAK "1" ise o yönün canlı
# girişi AÇIK. Eksik, "0", hatalı veya bilinmeyen her değer KAPALI
# (fail-closed — hiçbir ayar hatası girişi AÇAMAZ). Varsayılan: KAPALI.
# Yalnız QUALITY_BIDIRECTIONAL politikasına uygulanır; FLIP_ONLY kanonik
# araştırma davranışı ve legacy regresyonları DEĞİŞMEZ.
DIR_ENABLED_KEY_LONG = "dir_enabled_long"
DIR_ENABLED_KEY_SHORT = "dir_enabled_short"
DIRECTION_DISABLED_LONG = "DIRECTION_DISABLED_LONG"
DIRECTION_DISABLED_SHORT = "DIRECTION_DISABLED_SHORT"


def _direction_ok(d):
    """AŞAMA 2 (P0) 2026-11-28: pozisyon/DB yönü yalnızca GERÇEK tam
    sayı -1/+1 olabilir. Python'da True == 1 ve False == 0 olduğundan
    `d not in (-1, 1)` boolean'ları (ve 1.0 float'ı) REDDETMEZ —
    bool/float tip kontrolü ZORUNLU (ek talimat madde 4)."""
    return (isinstance(d, int) and not isinstance(d, bool)
            and d in (-1, 1))


def _dir_enabled_key(direction):
    return DIR_ENABLED_KEY_LONG if direction > 0 else DIR_ENABLED_KEY_SHORT


def _direction_disabled_label(direction):
    return DIRECTION_DISABLED_LONG if direction > 0 else DIRECTION_DISABLED_SHORT


def set_direction_enabled(db_path, direction, enabled, reason, by,
                          timeout_s=120.0):
    """Operatör yön-izni yazımı — giriş kapısı kilidi ALTINDA
    (set_entry_pause deseni). enabled=True yalnız "1", False yalnız "0"
    yazar; başka değer ASLA yazılmaz. Yalnız dir_enabled_* anahtarlarını
    ve audit kaydını yazar; halt_state, rm durumu, kalite eşikleri,
    pozisyonlar ve koruma emirlerine DOKUNMAZ."""
    key = _dir_enabled_key(direction)
    action = "DIRECTION_ENABLED" if enabled else "DIRECTION_DISABLED"
    with entry_gate(db_path, timeout_s=timeout_s):
        db = sqlite3.connect(str(db_path), timeout=30)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS live_state ("
                       "key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS risk_events ("
                       "ts INTEGER NOT NULL, kind TEXT NOT NULL, detail TEXT)")
            now = int(time.time() * 1000)
            row = db.execute("SELECT value FROM live_state WHERE key=?",
                             (key,)).fetchone()
            prev = row[0] if row else None
            db.execute("INSERT INTO live_state VALUES (?,?) ON CONFLICT"
                        "(key) DO UPDATE SET value=excluded.value",
                        (key, "1" if enabled else "0"))
            db.execute("INSERT INTO risk_events VALUES (?,?,?)",
                       (now, action,
                        f"dir={direction} by={by} reason={reason}"))
            db.commit()
        finally:
            db.close()
    return {"action": action, "direction": direction, "key": key,
            "enabled": bool(enabled), "previous": prev, "ts": now,
            "by": str(by), "reason": str(reason or "")}


def set_brain_exit_policy(db_path, policy, reason, by, timeout_s=120.0):
    """Operatör beyin çıkış politikası yazımı — giriş kapısı kilidi ALTINDA
    (set_direction_enabled deseni; GÖREV 2026-11-27 ENGEL 1 resmî mekanizma).
    policy YALNIZ BRAIN_EXIT_POLICIES değerlerinden biri olabilir; başka
    değer ASLA yazılmaz (ValueError — fail-closed). Yalnız
    brain_exit_policy anahtarını ve audit kaydını yazar; halt_state, rm
    durumu, ENTRY PAUSE, yön kilitleri, pozisyonlar ve koruma emirlerine
    DOKUNMAZ. Canlı DB'ye doğrudan SQL yerine BU işlev kullanılır."""
    policy = str(policy or "")
    if policy not in BRAIN_EXIT_POLICIES:
        raise ValueError(
            f"bilinmeyen brain_exit_policy: {policy!r} — geçerli "
            f"değerler: {', '.join(BRAIN_EXIT_POLICIES)}")
    with entry_gate(db_path, timeout_s=timeout_s):
        db = sqlite3.connect(str(db_path), timeout=30)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS live_state ("
                       "key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS risk_events ("
                       "ts INTEGER NOT NULL, kind TEXT NOT NULL, detail TEXT)")
            now = int(time.time() * 1000)
            row = db.execute("SELECT value FROM live_state WHERE key=?",
                             (BRAIN_EXIT_POLICY_KEY,)).fetchone()
            prev = row[0] if row else None
            db.execute("INSERT INTO live_state VALUES (?,?) ON CONFLICT"
                        "(key) DO UPDATE SET value=excluded.value",
                        (BRAIN_EXIT_POLICY_KEY, policy))
            db.execute("INSERT INTO risk_events VALUES (?,?,?)",
                       (now, "BRAIN_EXIT_POLICY_SET",
                        f"policy={policy} by={by} reason={reason}"))
            db.commit()
        finally:
            db.close()
    return {"action": "BRAIN_EXIT_POLICY_SET", "policy": policy,
            "previous": prev, "ts": now, "by": str(by),
            "reason": str(reason or "")}


def entry_gate_lock_path(db_path):
    """Ortak giriş-kapısı kilit dosyası (DB ile aynı dizin)."""
    return str(db_path) + ".entry-gate.lock"


@contextlib.contextmanager
def entry_gate(db_path, timeout_s=None):
    """Giriş kapısı kilidi (flock). timeout_s=None → süresiz bekleme;
    aksi halde deadline dolarsa EntryGateBusy (çağıran fail-closed davranır).
    Aynı süreçte farklı fd'lerden alınan flock'ler birbirini ENGELLER —
    süreç içi pause/entry yarışı da aynı kapıdan geçer."""
    path = entry_gate_lock_path(db_path)
    f = open(path, "w")
    deadline = None if timeout_s is None else time.monotonic() + timeout_s
    try:
        while True:
            try:
                fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except OSError:
                if deadline is not None and time.monotonic() >= deadline:
                    raise EntryGateBusy(
                        f"entry-gate kilidi {timeout_s}s içinde alınamadı: "
                        f"{path}")
                time.sleep(0.02)
        try:
            yield f
        finally:
            fcntl.flock(f.fileno(), fcntl.LOCK_UN)
    finally:
        f.close()


def set_entry_pause(db_path, paused, reason, by, timeout_s=120.0):
    """Operatör ENTRY PAUSE/RESUME yazımı — giriş kapısı kilidi ALTINDA.

    Devam eden bir giriş zinciri varsa (INTENT + new_order + sonuç yazımı)
    sonucunu BEKLER; kilit `timeout_s` içinde boşalmazsa EntryGateBusy
    verir ve durum DEĞİŞMEZ ( erken 'etkinleşti' bildirimi YOK).
    Sadece entry_paused* anahtarlarını yazar; halt_state, rm durumu,
    koruma emirleri ve pozisyonlara DOKUNMAZ."""
    action = "ENTRY_PAUSED" if paused else "ENTRY_RESUMED"
    with entry_gate(db_path, timeout_s=timeout_s):
        db = sqlite3.connect(str(db_path), timeout=30)
        try:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("CREATE TABLE IF NOT EXISTS live_state ("
                       "key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS risk_events ("
                       "ts INTEGER NOT NULL, kind TEXT NOT NULL, detail TEXT)")
            now = int(time.time() * 1000)
            row = db.execute("SELECT value FROM live_state WHERE key=?",
                             (ENTRY_PAUSE_KEY,)).fetchone()
            prev = row[0] if row else "0"
            for k, v in ((ENTRY_PAUSE_KEY, "1" if paused else "0"),
                         ("entry_pause_ts", str(now)),
                         ("entry_pause_by", str(by)),
                         ("entry_pause_reason", str(reason or "")),
                         ("entry_pause_last_action", action)):
                db.execute("INSERT INTO live_state VALUES (?,?) ON CONFLICT"
                            "(key) DO UPDATE SET value=excluded.value", (k, v))
            db.execute("INSERT INTO risk_events VALUES (?,?,?)",
                       (now, action, f"by={by} reason={reason}"))
            db.commit()
        finally:
            db.close()
    return {"action": action, "paused": bool(paused), "previous": prev,
            "ts": now, "by": str(by), "reason": str(reason or "")}


# GÖREV 2026-11-27 (SQL identifier hardening): read_entry_pause içindeki
# iç get() tablo adını f-string ile SQL'e gömer — identifier ALLOWLIST ile
# sınırlıdır; değer her zaman ? parametresi olarak gider.
_STATE_READ_TABLES = ("live_state", "canary_state")


def _read_state_value(db, k, table="live_state"):
    """live_state/canary_state anahtar-değer okuma (salt-okur). Tablo adı
    allowlist dışıysa ValueError — bilinmeyen identifier SQL'e ASLA
    gömülmez (injection/yanlış-tablo yazımı kapalı)."""
    if table not in _STATE_READ_TABLES:
        raise ValueError(
            f"izin verilmeyen state tablosu: {table!r} "
            f"(izinli: {', '.join(_STATE_READ_TABLES)})")
    try:
        row = db.execute(f"SELECT value FROM {table} WHERE key=?",
                         (k,)).fetchone()
        return row[0] if row else None
    except sqlite3.Error:
        return None


def read_entry_pause(db_path):
    """Salt-okunur PAUSE/HALT/pending-entry görünümü (status aracı).
    mode=ro ile açılır — hiçbir şey YAZMAZ, borsa API'si ÇAĞIRMAZ.

    ONARIM 2026-12-08 (P0/P1 denetim F4): durum tablosu olmayan/okunamayan
    DB'de entry_paused=False (duraklatılmamış) GÖSTERİLMEZ — değer None +
    'error' alanı (görünüm fail-closed; karar yolu zaten katı parser
    kullanır, bu yalnız operatör görünürlüğü düzeltmesidir)."""
    out = {"db": str(db_path), "exists": os.path.exists(str(db_path)),
           "entry_paused": False}
    if not out["exists"]:
        return out
    try:
        db = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
    except sqlite3.Error as e:
        out["entry_paused"] = None
        out["error"] = f"DB açılamadı: {e}"
        return out
    try:
        # F4: live_state tablosu gerçekten okunabiliyor mu? (boş/bozuk
        # dosyada sqlite_master sorgusu sqlite3.Error üretir)
        try:
            tbl = db.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name='live_state'").fetchone()
        except sqlite3.Error as e:
            tbl = None
            out["error"] = f"live_state okunamadı: {e}"
        if tbl is None:
            out["entry_paused"] = None
            out.setdefault(
                "error", "live_state tablosu yok — entry_paused BİLİNMEYOR "
                         "(fail-closed görünüm)")
            return out

        def get(k, table="live_state"):
            # tablo adı allowlist'ten geçer (bkz. _read_state_value) —
            # {table} yalnız izinli identifier olabilir
            return _read_state_value(db, k, table)
        out["entry_paused"] = (get(ENTRY_PAUSE_KEY) or "0") == "1"
        # BLOK32 görev-2: yön canlı giriş izinleri (salt-okunur görünüm).
        # Ham değer de gösterilir — hatalı ayar görünür/kayda geçer.
        out["dir_enabled_long_raw"] = get(DIR_ENABLED_KEY_LONG)
        out["dir_enabled_short_raw"] = get(DIR_ENABLED_KEY_SHORT)
        out["dir_enabled_long"] = (get(DIR_ENABLED_KEY_LONG) == "1")
        out["dir_enabled_short"] = (get(DIR_ENABLED_KEY_SHORT) == "1")
        # GÖREV 2026-11-27 ENGEL 1: beyin çıkış politikası (salt-okunur)
        out["brain_exit_policy"] = get(BRAIN_EXIT_POLICY_KEY)
        out["entry_pause_ts"] = get("entry_pause_ts")
        out["entry_pause_by"] = get("entry_pause_by")
        out["entry_pause_reason"] = get("entry_pause_reason")
        out["entry_pause_last_action"] = get("entry_pause_last_action")
        out["halt_state"] = get("halt_state") or "CANARY_ACTIVE"
        out["rm_status"] = get("status", table="canary_state")
        out["worker_pid"] = get("worker_pid")
        try:
            rows = db.execute(
                "SELECT client_id, symbol, status, updated_ts FROM "
                "live_orders WHERE kind='ENTRY' AND status IN "
                "('INTENT','SUBMITTED','UNKNOWN') ORDER BY updated_ts"
            ).fetchall()
            out["pending_entries"] = [dict(zip(
                ("client_id", "symbol", "status", "updated_ts"), r))
                for r in rows]
        except sqlite3.Error:
            out["pending_entries"] = []
        return out
    finally:
        db.close()


class LiveCanary:
    """Mainnet canary release candidate. Tüm borsa erişimi `exchange`
    soyutlamasından (BinanceFuturesClient | FakeExchange) geçer."""

    def __init__(self, db_path, exchange, symbols=None, t0_ms=None,
                 filters=None, liq_model: Optional[LiquidationModel] = None,
                 clock_ms=None, log_dir=None, entry_policy=None,
                 signal_source=SIGNAL_SOURCE_H1,
                 brain_source: Optional[BrainDecisionSource] = None,
                 operational_max_positions=None,
                 sizing_params: Optional[DynamicSizingParams] = None,
                 tf_gate_mode=TF_GATE_REQUIRED,
                 tf_evidence_provider=None,
                 entry_source=ENTRY_SOURCE_LEGACY):
        self.db_path = str(db_path)
        self.dir = Path(log_dir or os.path.dirname(self.db_path))
        self.dir.mkdir(parents=True, exist_ok=True)
        self.exchange = exchange
        # GÖREV 2026-11-27 §3.3/§3.10: evren ZORUNLU argüman — eski 8
        # sembollük legacy listeye sessiz geri dönüş YOK. Boş evrenle
        # kurulum hatası (fail-closed; canary_runner zaten boş discovery
        # üzerinde FATAL verir, bu ikinci savunma katmanıdır).
        if not symbols:
            raise ValueError(
                "symbols bos/gelmedi — islem evreni acikta verilmeli "
                "(canary_runner discovery ciktisi ya da test evreni); "
                "legacy 8 sembol listesine otomatik dusus YOK")
        self.symbols = list(symbols)
        self.t0_ms = int(t0_ms) if t0_ms is not None else 0
        self.filters = filters or {}       # {symbol: {tickSize, stepSize,...}}
        self.liq = liq_model or LiquidationModel()   # boş → UNVERIFIED
        # BÖLÜM 2 (P0, 2026-12-10): GİRİŞ yetki evreni + yenileme zamanı.
        # _universe_entry_symbols: güncel keşifte TRADING olan semboller —
        # yeni GİRİŞ yalnız buradan (delist edilen sembolün AÇIK POZİSYONU
        # risk yönetiminde kalır ama yeni giriş alamaz). Kurulumda evrenin
        # kendisiyle başlar; refresh_universe güncel keşifle değiştirir.
        # _universe_last_refresh_ms: yenileme zamanlayıcısı (None → ilk
        # strategy_tick'te denenir).
        self._universe_entry_symbols = set(self.symbols)
        self._universe_last_refresh_ms = None
        self._clock_ms = clock_ms or (lambda: int(time.time() * 1000))
        self.rm = RiskManager(self.db_path)
        self.db = sqlite3.connect(self.db_path, check_same_thread=False,
                                  timeout=30)
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.executescript(LIVE_SCHEMA)
        self.db.commit()   # init: _lock henüz yok (satır ~592) — tek thread
        self.engine = H1SignalEngine(self.symbols)
        # BLOK32: giriş politikası. Üretim varsayılanı QUALITY_BIDIRECTIONAL
        # (operatör kararı 2026-11-25); FLIP_ONLY kanonik araştırma
        # davranışıdır (legacy testler bu bayrakla çalışır — davranışları
        # BLOK30/31/31.1 ile birebir aynı kalır).
        self.entry_policy = entry_policy or cq.ENTRY_POLICY_QUALITY
        if self.entry_policy not in (cq.ENTRY_POLICY_QUALITY,
                                     cq.ENTRY_POLICY_FLIP_ONLY):
            raise ValueError(f"bilinmeyen entry_policy: {entry_policy!r}")
        # GÖREV §1/§2 (2026-11-26): sinyal kaynağı. BRAIN_PRIMARY modunda
        # giriş adayları YALNIZ CANARY AI BRAIN'den (futures-brain.service
        # BRAIN_DB) gelir; eski 8 sembollük yerel H1 motoru giriş ÜRETEMEZ
        # (yalnız savunma-derinliği olarak kilitlenir — çıkış/risk/koruma
        # altyapısı aynen çalışır). H1_LOCAL: legacy davranış (testler).
        self.signal_source = signal_source
        if self.signal_source not in (SIGNAL_SOURCE_H1,
                                      SIGNAL_SOURCE_BRAIN):
            raise ValueError(f"bilinmeyen signal_source: {signal_source!r}")
        if self.signal_source == SIGNAL_SOURCE_BRAIN and \
                brain_source is None:
            raise ValueError("BRAIN_PRIMARY modu brain_source ister "
                             "(BrainDecisionSource)")
        # P0 ULTRA (BÖLÜM F/§8, 2026-12-14): GİRİŞ karar kaynağı etiketi.
        # OPERATÖR KARARI 2026-12-23: "v2" (Academic V2) arşive kaldırıldı
        # (archive/v2/) — validate_entry_source "v2" için bilinçli RED
        # verir (legacy'ye sessiz geri düşüş YOK, fail-closed).
        # canary_brain_runner CANARY_ENTRY_SOURCE env'iyle AYNI etiketi
        # okur; iki taraf farklı arm edilemez.
        self.entry_source = validate_entry_source(entry_source)
        self.brain_source = brain_source
        # GÖREV 2026-12-10 (P1, Aşama 5): 15m+1h+4h ÜÇLÜ ORTAK YÖN KURALI.
        # REQUIRED (varsayılan — üretim kurulumu): üç TF de aynı karar
        # döngüsünde aynı yönü söylemeden ENTRY emri FİZİKSEL olarak çıkamaz
        # (talimat §5). Kapıyı kapatma bayrağı YOKTUR (§5.5 "eski H1-only
        # yolu... bypass edemez"); OFF yalnız test fabrikasındadır
        # (make_canary — eski suit senaryoları; üretim kurulumu
        # canary_runner LiveCanary'ı bu parametresiz kurar → REQUIRED).
        # tf_evidence_provider: (symbol, direction, now_ms, cycle_id,
        # cutoff) → {"15m": kanıt, "1h": ..., "4h": ...} sağlayıcısı.
        # Sağlayıcı YOK / hata / kanıt YOK → fail-closed RET (üfleme değil
        # KANIT beklenir). Sağlayıcı bağlama kararı (hangi sinyal tanımı,
        # hangi parametreler) Aşama 6 / Brain V2 kalibrasyonundadır.
        if tf_gate_mode not in (TF_GATE_REQUIRED, TF_GATE_OFF):
            raise ValueError(f"bilinmeyen tf_gate_mode: {tf_gate_mode!r}")
        self.tf_gate_mode = tf_gate_mode
        self.tf_evidence_provider = tf_evidence_provider
        # GÖREV 2026-12-01 + DÜZELTME 2026-12-02: operasyonel giriş sınırı
        # (operatör talimatı: maksimum 2 eşzamanlı açık pozisyon). None →
        # modül sabiti OPERATIONAL_MAX_OPEN_POSITIONS (=2). Üretim
        # (canary_runner) parametre GEÇMEZ → daima sabit değeri. Testler
        # katmanları izole etmek için bilinçli olarak farklı değer verebilir;
        # hangi testin neden verdiği her çağrı yerinde yorumlanmıştır.
        # bool/float/0/negatif RED (fail-closed).
        if operational_max_positions is None:
            self.operational_max_positions = OPERATIONAL_MAX_OPEN_POSITIONS
        else:
            if (not isinstance(operational_max_positions, int)
                    or isinstance(operational_max_positions, bool)
                    or operational_max_positions < 1):
                raise ValueError(
                    "operational_max_positions pozitif tam sayı olmalı "
                    f"(gelendi: {operational_max_positions!r}) — fail-closed")
            self.operational_max_positions = operational_max_positions
        # AŞAMA 5.3: dinamik boyutlama operatör parametreleri (runner env'den
        # kurulur; None → dinamik mod kullanılamaz → sizing_mode=DYNAMIC_RISK
        # iken her giriş DS_PARAMS_UNCONFIGURED ile ENGELLENİR — fail-closed)
        self.sizing_params = sizing_params
        # kalite modeli: engine durumunu OKUR (closes/var), kendi hacim/
        # sigma penceresini canlı + warmup replay barlarıyla besler
        self.quality = cq.QualityModel(self.engine)
        self._lock = threading.RLock()          # canaryLive tabloları
        self._entry_lock = threading.RLock()    # giriş zinciri serileştirme
        # GÖREV 2026-11-28 recovery: koruma-temizliği kalan-iş taraması —
        # eşzamanlı iki recovery'nin çift event/çift iptal üretmemesi için
        self._cleanup_lock = threading.Lock()
        # P1-B2 2026-12-17: koruma YERLEŞİM zinciri (durum okuma → imzalı
        # GET → intent/cid yazımı → POST → borsa kabul kaydı) process-içi
        # tek RLock altında — canary-strategy (giriş dolması →
        # _on_entry_filled) ve canary-risk (kayıp-koruma kurtarması →
        # _recover_lost_protection) thread'leri AYNI koruma kimliği için
        # eşzamanlı POST üretemez (bağımsız kabul denetimi 2026-12-17
        # bulgusu: GET→POST arası TOCTOU penceresi). RLock: kurtarma →
        # yerleşim iç içe kazanım. Çok-process: acquire_worker_lock
        # (flock, non-blocking) aynı DB için İKİNCİ süreci zaten reddeder.
        self._protection_placement_lock = threading.RLock()
        self._lockfile = None
        self._stop = threading.Event()
        self._last_bar = {}
        for s in self.symbols:
            v = self._get_state(f"last_bar:{s}")
            if v is not None:
                self._last_bar[s] = int(v)
        self._warmed = set()
        # BRAIN_PRIMARY: son beyin döngüsü değerlendirme özeti (izleme;
        # STRATEGY_CYCLE kaydına girer — iki servisin aynı kararı
        # kullandığının kanıt kaynağı)
        self._last_brain_tick = None
        # R3-P0 (2026-12-09): koruma sağlığı — süreç-içi kanıt. Yeni süreç
        # HİÇBİR doğrulama kanıtıyla başlamaz (fail-closed): kalıcı latch
        # DB'den okunur, güncellik ise YALNIZ bu sürecin kendi başarılı
        # koruma değerlendirmesiyle kazanılır. Üretim run() akışı ilk risk
        # tick'ini döngü thread'lerinden ÖNCE atar → strateji yolu ilk
        # doğrulamadan önce entry deneyemez. DB'deki latch DEĞİŞTİRİLMEZ
        # (restart'a dayanıklı kilit miras alınır, sıfırlanmaz).
        self._protection_last_ok_wall = None
        self._protection_lock_memory = False
        # GÖREV 2026-12-09 (P0, Aşama 2.2.G): drift_unverifiable latch'inin
        # süreç-içi yedeği — DB latch yazımı SQLite lock vb. ile başarısız
        # olursa BU süreç yine de fail-closed kalır (protection kilidiyle
        # aynı desen). Restart sonrası DB latch okunur.
        self._drift_unverifiable_memory = False
        # GÖREV 2026-12-10 (P0, feed recovery §3.A/§3.C): feed kesintisi
        # sonrası TAM mutabakat pending latch'inin süreç-içi yedeği
        # (drift kilidiyle aynı desen). İLK kesinti tespitinde ÖNCE bu
        # yazılır; temizleyen TEK yol _feed_recovery_reconcile'ın TÜM
        # kontrolleri geçmesidir (feed geri dönünce kendiliğinden AÇILMAZ).
        # DB latch yazımı SQLite hatasıyla başarısız olsa da bu süreç
        # girişi fail-closed tutar (restart sonrası DB latch okunur).
        self._feed_pending_reconcile_memory = False
        # uzun süren çözülemez recovery'de olay selini önle (POSITION_DRIFT
        # 17.280 satır/gün dersi): FEED_RECONCILE_PENDING yalnız imza
        # değişince veya 10 dakikada bir yazılır
        self._feed_recovery_last_sig = None
        self._feed_recovery_last_event_ts = 0
        # R3B (2026-12-09): fallback re-kick'inin pozisyon başına EN FAZ
        # bir kez denenmesi (çıkış akışı başlamadan kalan SAFE_EXIT+X_NONE
        # penceresinde her tick initiate çağrısını tekrarlamamak için)
        self._fallback_rekick_seen = set()
        # restart güvenliği (§4.2): mutabakat BU SÜREÇ tarafından yeniden
        # kanıtlanmalı — önceki sürecin reconciled_ok değeri miras ALINMAZ
        self._set_state("reconciled_ok", 0)
        self._set_state("feed_recovered_pending_reconcile", 0)
        if self._get_state("halt_state") is None:
            self._set_state("halt_state", HALT_ACTIVE)
        # AŞAMA 5.5 (R6/R12): bağımsız ENTRY yetkilendirme deposu.
        # Additive migration (grant ÜRETMEZ — satır yokluğu = OFF);
        # süreç örneği (boot:pid) her kurulumda YENİ yazılır → restart
        # eski grant'i otomatik geçersiz kılar (instance eşleşmesi).
        self.entry_auth = EntryAuthStore(self.db_path)
        try:
            self.entry_auth.ensure_schema()
        except sqlite3.Error:
            pass    # şema kurulamadı → status OKUMASI da OFF döner (fail-closed)
        self._process_instance = f"{self._now()}:{os.getpid()}"
        self._set_state("entry_auth_instance", self._process_instance)

    # ---- düşük seviye durum ------------------------------------------------
    def _get_state(self, key):
        with self._lock:
            row = self._db_fetchone("SELECT value FROM live_state WHERE key=?",
                                  (key,))
            return row[0] if row else None

    def _set_state(self, key, value):
        with self._lock:
            self._db_execute("INSERT INTO live_state VALUES (?,?) ON CONFLICT"
                            "(key) DO UPDATE SET value=excluded.value",
                            (key, str(value)))
            self._db_commit()

    def _now(self):
        return self._clock_ms()

    def _log(self, name, obj):
        try:
            with open(self.dir / name, "a") as f:
                f.write(json.dumps(obj, default=str) + "\n")
        except OSError:
            pass

    @property
    def halt_state(self):
        # ONARIM 2026-12-08 (P0/P1 denetim F1): `or HALT_ACTIVE` kalıbı bozuk/
        # boş ("") değeri sessizce CANARY_ACTIVE'e indiriyordu — katı ham
        # okuma yalnız _evaluate_state_gate_records'te uygulanıyordu.
        # _entry_blockers/_entry_submission_guard/_final_entry_gate/risk_tick
        # HALT kontrolleri bu özelliği kullanır. Artık yalnız eksik anahtar
        # (None) varsayılan ACTIVE'dir; başka her değer (bozuk boş dize
        # dahil) OLDUĞU GİBİ döner → `!= HALT_ACTIVE` kontrolleri engeller
        # (fail-closed sıkılaştırma; meşru HALT_* değerleri non-empty).
        hs = self._get_state("halt_state")
        return HALT_ACTIVE if hs is None else hs

    @property
    def entry_paused(self):
        """BLOK30: kalıcı operatör ENTRY PAUSE bayrağı. Anahtar yoksa
        varsayılan 0'dır; constructor/startup/restart ASLA sıfırlamaz —
        yalnızca operatör aracı (resume) kaldırır."""
        return str(self._get_state(ENTRY_PAUSE_KEY) or "0") == "1"

    def _dir_enabled(self, direction):
        """BLOK32 görev-2: yön canlı giriş izni (fail-closed). Kalıcı
        dir_enabled_* anahtarının değeri TAM OLARAK "1" ise izin VAR;
        eksik, "0", hatalı veya bilinmeyen her değer KAPALI'dır — hiçbir
        durumda girişi AÇMAZ. Varsayılan (anahtar yok): KAPALI.
        FLIP_ONLY politikasına uygulanmaz (kanonik araştırma davranışı ve
        legacy regresyonlar değişmez); üretim politikası
        QUALITY_BIDIRECTIONAL'da zorunludur."""
        if self.entry_policy != cq.ENTRY_POLICY_QUALITY:
            return True
        return self._get_state(_dir_enabled_key(direction)) == "1"

    # ---- BLOK32: kalıcı kalite episode durum makinesi -----------------------
    # qep:{symbol}:{direction} = ARMED | ENGAGED (live_state tablosunda —
    # restart/süreç ölümü durumunda DA kaybolmaz; §6 "Process belleğinde
    # kaybolan state canlı girişin tekrarına yol açmamalı").
    # ARMED   → skor θ_d'yi geçince giriş adayı doğabilir
    # ENGAGED → bu episode'da emir ÇIKTI; yeniden silahlanma YALNIZ skor
    #           θ_d − h_d altına düştüğünde (hysteresis — eşik kenarı
    #           gir-çık davranışı engellenir). Çıkış episode'u yeniden
    #           silahlamaz: aynı sinyalde otomatik yeniden giriş YOK.
    def _episode_engaged(self, symbol, direction):
        return self._get_state(f"qep:{symbol}:{direction}") == "ENGAGED"

    def _episode_set(self, symbol, direction, engaged):
        self._set_state(f"qep:{symbol}:{direction}",
                        "ENGAGED" if engaged else "ARMED")

    def _transition_halt(self, new_state, detail=""):
        """Atomik (BEGIN IMMEDIATE) ve kalıcı HALT geçişi (§3 adım 1)."""
        with self._lock:
            self._db_commit()
            self._db_execute("BEGIN IMMEDIATE")
            try:
                cur = self._db_fetchone(
                    "SELECT value FROM live_state WHERE key='halt_state'"
                )
                old = cur[0] if cur else HALT_ACTIVE
                self._db_execute(
                    "INSERT INTO live_state VALUES ('halt_state',?) "
                    "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (new_state,))
                self._db_commit()
            except Exception:
                self._db_rollback()
                raise
        self.rm._event("HALT_TRANSITION", f"{old} -> {new_state} {detail}")

    # ---- tekil worker kilidi (§4.2) ------------------------------------------
    def acquire_worker_lock(self):
        lockpath = self.db_path + ".worker.lock"
        f = open(lockpath, "w")
        try:
            fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            f.close()
            raise WorkerLockHeld(
                f"tekil risk worker kilidi tutuluyor: {lockpath}")
        f.write(f"{os.getpid()}\n")
        f.flush()
        self._lockfile = f
        self._set_state("worker_pid", os.getpid())
        self._set_state("worker_lease_ts", self._now())

    def release_worker_lock(self):
        """İdempotent + thread-safe (run() finally ve dışarıdan stop yarışı)."""
        with self._lock:
            f = self._lockfile
            self._lockfile = None
            if f is not None:
                try:
                    fcntl.flock(f.fileno(), fcntl.LOCK_UN)
                finally:
                    f.close()

    # ---- emir kayıtları -------------------------------------------------------
    def _db_execute(self, sql, params=()):
        """Tüm live_orders/live_positions/live_state erişimi bu kilitten
        geçer (risk thread + strategy thread aynı sqlite bağlantısını
        paylaşır — eşzamanlı kullanım InterfaceError üretir).

        GÖREV 9 §11 (2026-12-02) — imleç-sıfırlama yarışı düzeltmesi:
        execute+fetch AYRI kilitlemede bırakılırsa, başka thread'in
        commit/rollback'i açık imleci SIFIRLAR → fetchone None/kısa satır
        döndürür (kanıt: stres 800 iterasyonda TypeError 'NoneType' not
        subscriptable, SELECT COUNT(*) için!; tam suitte KeyError
        'protection_status'). Bu yüzden OKUMALAR _db_fetchone/_db_fetchall
        ile TEK kilik atomda yapılır; commit/rollback de _db_commit/
        _db_rollback üzerinden AYNI kilitile serileştirilir (RiskManager
        zaten bu deseni kullanıyor — canary_risk.py:135)."""
        with self._lock:
            return self.db.execute(sql, params)

    def _db_fetchone(self, sql, params=()):
        """execute + fetchone TEK kilit altında (atomik) — eşzamanlı
        commit/rollback imleci sıfırlarken fetch None düşemez."""
        with self._lock:
            return self.db.execute(sql, params).fetchone()

    def _db_fetchall(self, sql, params=()):
        """execute + fetchall TEK kilit altında (atomik)."""
        with self._lock:
            return self.db.execute(sql, params).fetchall()

    def _db_commit(self):
        """commit aynı _lock altında — açık imleçleri sıfırlayamaz."""
        with self._lock:
            self.db.commit()

    def _db_rollback(self):
        """rollback aynı _lock altında — açık imleçleri sıfırlayamaz."""
        with self._lock:
            self.db.rollback()

    def _order_row(self, client_id):
        row = self._db_fetchone(
            "SELECT * FROM live_orders WHERE client_id=?", (client_id,)
        )
        if row is None:
            return None
        keys = ["client_id", "kind", "symbol", "pos_id", "attempt",
                "exchange_id", "status", "params", "result", "created_ts",
                "updated_ts"]
        return dict(zip(keys, row))

    def _upsert_order(self, client_id, kind, symbol, status, pos_id=None,
                      attempt=1, params=None, result=None, exchange_id=None):
        """P1 2026-12-17 — params artık çakışmada da yazılır: yeniden
        yerleşimde (deterministik C281P{pos_id} cid'i SATIR YENİLEMEZ)
        borsanın KABUL ETTİĞİ trigger/algo kimliği eski kayıtta donuyordu
        (ASTER vakası: params 0.46 ↔ borsa 0.4602 → doğrulama sonsuz
        RED). params=None → SQL NULL → COALESCE eski değeri KORUR (status
        güncellemeleri ENTRY/EXIT params'ını silmez); params verilirse
        (yalnız koruma yerleşimi verir) YERİNE yazılır — status/exchange_id
        /params/result TEK ifadede ATOMİK güncellenir."""
        now = self._now()
        self._db_execute(
            "INSERT INTO live_orders (client_id, kind, symbol, pos_id, "
            "attempt, exchange_id, status, params, result, created_ts, "
            "updated_ts) VALUES (?,?,?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(client_id) DO UPDATE SET status=excluded.status, "
            "exchange_id=COALESCE(excluded.exchange_id, exchange_id), "
            "params=COALESCE(excluded.params, params), "
            "result=COALESCE(excluded.result, result), "
            "pos_id=COALESCE(excluded.pos_id, pos_id), "
            "updated_ts=excluded.updated_ts",
            (client_id, kind, symbol, pos_id, attempt, exchange_id, status,
             json.dumps(params) if params else None,
             json.dumps(result or {}), now, now))
        self._db_commit()

    def _live_pos_row(self, pos_id):
        row = self._db_fetchone(
            "SELECT * FROM live_positions WHERE pos_id=?",
            (pos_id,))
        if row is None:
            return None
        keys = ["pos_id", "symbol", "protection_client_id",
                "protection_status", "exit_client_id", "exit_status",
                "exit_reason", "updated_ts"]
        return dict(zip(keys, row))

    # GÖREV 2026-11-27 (SQL identifier hardening): _update_live_pos alan
    # adları f-string ile SQL'e gömülür — allowlist GERÇEK şemadan
    # (CREATE TABLE live_positions) gelir; pos_id/symbol kimlik,
    # updated_ts bu metodun kendisi tarafından yazılır. Değerler her
    # zaman ? parametresidir. Bilinmeyen alan adı REDDEDİLİR.
    _LIVE_POS_UPDATE_COLS = frozenset({
        "protection_client_id", "protection_status",
        "exit_client_id", "exit_status", "exit_reason"})

    def _update_live_pos(self, pos_id, commit=True, **fields):
        """commit=False: güncellemeyi açık transaction'da bırak — çağıran
        kendi commit/rollback'i ile başka tablo güncellemeleriyle ATOMİK
        birleştirir (bkz. _finalize_close, görev 2026-11-28 C)."""
        if not fields:
            return
        bad = sorted(set(fields) - self._LIVE_POS_UPDATE_COLS)
        if bad:
            raise ValueError(
                f"live_positions bilinmeyen sütun(lar): {bad} (izinli: "
                f"{sorted(self._LIVE_POS_UPDATE_COLS)})")
        sets = ", ".join(f"{k}=?" for k in fields)
        self._db_execute(f"UPDATE live_positions SET {sets}, "
                         f"updated_ts=? WHERE pos_id=?",
                         (*fields.values(), self._now(), pos_id))
        if commit:
            self._db_commit()

    # ---- borsa okuma yardımcıları ----------------------------------------------
    def _position_risk_map(self):
        """positionRisk → {symbol: row} — SÜZGESİZ (görev 2026-11-27 §3.3/§3.6).

        Evren daralıp canary pozisyonunun sembolü evren dışında kalsa bile
        (delist/restart sonrası discovery değişimi) mutabakat, drift ve çıkış
        akışları o sembolü görmeye DEVAM eder. Yabancı pozisyonlar (FAZ9/
        GridC0/manual) HER sembolde görünür → UNOWNED_POSITION → giriş
        bloğu (sahiplik kanıtı olmayan pozisyon gizlenmez).
        Hata → ExchangeUnavailable yükselir (çağıran fail-closed davranır —
        kesinti ASLA 'pozisyon yok' olmaz)."""
        rows = self.exchange.position_risk()
        return {r["symbol"]: r for r in rows if r.get("symbol")}

    def _exchange_amt(self, symbol, pr_map=None):
        """Borsadaki gerçek pozisyon miktarı (positionRisk). pr_map verilmediyse
        kendisi çeker (hata → ExchangeUnavailable yükselir)."""
        if pr_map is None:
            pr_map = self._position_risk_map()
        pr = pr_map.get(symbol)
        if pr is None:
            return None
        return float(pr.get("positionAmt", 0) or 0)

    # =========================================================================
    # STARTUP MUTABAKATI (§4.2: restart → önce mutabakat, en son girişler)
    # =========================================================================
    def startup_reconcile(self, emit_event=True):
        """Borsa ↔ defter TAM mutabakatı. GÖREV 2026-12-10 (P0, feed
        recovery §3.B): emit_event=False yalnızca _feed_recovery_reconcile
        içi yeniden çağrıda kullanılır — risk_tick 5 sn kadansıyla
        startup_reconcile'ı çağırınca STARTUP_RECONCILE/RECONCILE_FAILED
        olay seli üretiyordu (POSITION_DRIFT 17.280 satır/gün dersi);
        recovery kendi imza-tabanlı FEED_RECONCILE_PENDING olayını yazar.
        Mutabakat KAPSAMI ve latch davranışı parametreden ETKİLENMEZ."""
        now = self._now()
        rec = {"t": now, "kind": "STARTUP_RECONCILE"}
        try:
            pr_map = self._position_risk_map()
            open_orders = self.exchange.open_orders()
            try:
                open_algos = self.exchange.open_algo_orders()
            except (ExchangeUnavailable, BinanceApiError):
                open_algos = []
                rec["algo_orders_unreadable"] = True
        except (ExchangeUnavailable, BinanceApiError) as e:
            # GÖREV 2026-12-09 (P0, Aşama 2.2.B): imzalı GET'lerde
            # BinanceApiError (ör. -2015) da FAIL_CLOSED — eskiden bu
            # istisna run()'ı öldürürdü (systemd restart döngüsü).
            rec["result"] = "FAIL_CLOSED"
            rec["error"] = str(e)
            # GÖREV 2026-12-10 (feed recovery): hata kodunu da taşı —
            # recovery katmanı RECONCILE_API_ERROR olayında raporlar
            rec["error_code"] = getattr(e, "code", None)
            self._set_state("reconciled_ok", 0)
            if emit_event:
                self._log("live_cycles.jsonl", rec)
                self.rm._event("RECONCILE_FAILED", str(e))
            return rec

        our_cids = {o.get("clientOrderId") for o in open_orders
                    if (o.get("clientOrderId") or "").startswith(CLIENT_PREFIX)}
        our_algos = {o.get("clientAlgoId") for o in open_algos
                     if (o.get("clientAlgoId") or "").startswith(CLIENT_PREFIX)}
        unowned_pos, unowned_ord = [], []

        # 1) borsa pozisyonları — sahiplik (§3: kanıt yoksa DOKUNMA)
        for sym, row in pr_map.items():
            if abs(float(row.get("positionAmt", 0) or 0)) < 1e-12:
                continue
            ours = [p for p in self.rm.open_positions() if p["symbol"] == sym]
            if not ours:
                unowned_pos.append(sym)          # canary dışı — dokunma
        # 2) bizim defterdeki açık pozisyonlar borsada var mı
        state_unknown = []
        for pos in self.rm.open_positions():
            sym = pos["symbol"]
            amt = self._exchange_amt(sym, pr_map)
            if amt is None:
                state_unknown.append(sym)
            elif abs(amt) < 1e-12:
                # borsa flat, defter açık → çöz (koruma tetiklenmiş olabilir)
                resolved = self._resolve_unexpected_flat(pos, pr_map)
                if not resolved:
                    state_unknown.append(sym)
            elif abs(pos["direction"] * pos["units"] - amt) > \
                    abs(amt) * 1e-6 + 1e-12:
                # GÖREV 2026-12-10 (P0, Aşama 4 madde 4): startup
                # SIZE_MISMATCH eskiden yalnız rec kaydıydı — latch YOKTU →
                # ilk _drift_check'e (~5 sn) dek giriş kilidi yoktu; diğer
                # tüm startup anomalileri (unowned/state_unknown) ise anında
                # latch'liydi. Artık sürekli denetimle AYNI tolerans (eski
                # tam-eşitlik karşılaştırması float gürültüsünde yanlış
                # kayıt üretirdi; latch'e bağlanınca yanlış BLOK üretirdi)
                # ve AYNI latch (unowned_position_seen — temiz _drift_check
                # kanıtıyla açılır).
                rec.setdefault("drift", []).append(
                    {"symbol": sym, "kind": "SIZE_MISMATCH",
                     "ledger": pos["direction"] * pos["units"],
                     "exchange": amt})
        # 3) bizim INTENT/UNKNOWN emirler → çöz (GÖREV 2026-11-27 kusur 1:
        #    FILLED ama deftere işlenmemiş pos_id'siz emirler DAHİL — ENA)
        for row in self._db_fetchall(
                "SELECT client_id, kind, symbol, status, pos_id FROM "
                "live_orders WHERE status IN ('INTENT','SUBMITTED',"
                "'UNKNOWN','PARTIALLY_FILLED') OR (status='FILLED' AND "
                "(pos_id IS NULL OR pos_id=''))"):
            cid, kind, sym, status, pos_id = row
            if kind == "ENTRY" and (
                    status in ("UNKNOWN", "SUBMITTED", "PARTIALLY_FILLED")
                    or (status == "FILLED" and not pos_id)):
                self._resolve_entry_order(cid, sym)
        # 4) sahipliği kanıtlanamayan açık emirler
        for o in open_orders:
            cid = o.get("clientOrderId") or ""
            if not cid.startswith(CLIENT_PREFIX):
                unowned_ord.append({o.get("symbol"): cid})
        for o in open_algos:
            cid = o.get("clientAlgoId") or ""
            if not cid.startswith(CLIENT_PREFIX):
                unowned_ord.append({o.get("symbol"): f"algo:{cid}"})

        ok = not state_unknown and not unowned_pos
        # GÖREV 2026-11-28 recovery: önceki çalışmada commit sonrası
        # yarım kalan koruma temizlikleri (CLOSED + P_CLEANUP) — restart
        # sonrası görünür pending işaretten bulunur ve DOĞRULAMALI akışla
        # tamamlanır (idempotent; risk döngüsü de her tick yeniden tarar)
        try:
            rec["protection_cleanups"] = \
                self.recover_pending_protection_cleanups(now)
        except Exception as e:
            rec["protection_cleanup_error"] = str(e)
        self._set_state("reconciled_ok", 1 if ok else 0)
        # GÖREV 2026-12-10 (P0, Aşama 4): SIZE_MISMATCH de latch'ler (yukarıdaki
        # yorum) — unowned pozisyonla AYNI kilit; temiz kanıtla çözülür.
        self._set_state("unowned_position_seen",
                        1 if (unowned_pos or rec.get("drift")) else 0)
        self._set_state("position_state_unknown", 1 if state_unknown else 0)
        # GÖREV 2026-11-27 §3.6: sahipliği kanıtlanamayan açık EMİR de
        # giriş kilididir. Algo emirleri OKUNAMADIYSA kanıt yok demektir —
        # fail-closed: latch 1 yazılır, ancak sonraki başarılı+temiz
        # _unowned_order_check açar.
        unowned_order = bool(unowned_ord) or bool(
            rec.get("algo_orders_unreadable"))
        self._set_state("unowned_order_seen", 1 if unowned_order else 0)
        self._set_state("last_unowned_order_check", now)
        self._set_state("reconciled_ts", now)
        # HYP-031 hafta slotu geri dolgusu (2026-12-24): fix ÖNCESİ
        # açılmış açık pozisyonların slotlarını yazar — aksi halde
        # deploy sonrası ilk SL çıkışında eski churn geri dönerdi.
        # Mutabakat kararı (ok/FLAGS) etkilemez; hata kayda girer.
        try:
            rec["hyp031_slot_backfill"] = \
                self._hyp031_week_slot_backfill(now)
        except Exception as e:
            rec["hyp031_slot_backfill"] = {"n": 0, "error": str(e)}
        rec.update({"result": "OK" if ok else "FLAGS",
                    "unowned_positions": unowned_pos,
                    "unowned_orders": unowned_ord,
                    "position_state_unknown": state_unknown,
                    "our_open_orders": sorted(our_cids | our_algos)})
        if emit_event:
            self._log("live_cycles.jsonl", rec)
            self.rm._event("STARTUP_RECONCILE",
                           json.dumps(rec, default=str)[:400])
        return rec

    def _feed_recovery_reconcile(self, now):
        """GÖREV 2026-12-10 (P0, feed recovery §3.B): feed kesintisi
        sonrası TAM mutabakat — startup_reconcile sözleşmesiyle TUTARLI.
        Eski kusur: tek başarılı positionRisk okuması (karşılaştırma/defter/
        koruma doğrulaması YOK) reconciled_ok=1 + pending=0 yazıyordu.

        9 kontrol (§3.B):
        (1) Binance'teki tüm sıfır olmayan pozisyonlar sahiplikle
        (2) yerel açık pozisyonlar borsada mevcut
        (3) yön + miktar karşılaştırması (SIZE_MISMATCH dahil)
        (4) eksik/fazla/sahipsiz/miktar uyuşmayan pozisyonlar
        (5) normal açık emirlerin sahipliği
        (6) algo koruma emirlerinin okunabilirliği + sahipliği
        (7) askıda ENTRY intent/unknown emirlerin çözümü
        (8) tüm açık pozisyonların gerçek SL korumalarının doğrulanması
            (kadans sıfırlanır ve _verify_protections ZORLA çalışır —
            bayat last_protection_check kanıt DEĞİLDİR)
        (9) F-c global protection latch dahil TÜM fail-closed
            latch'lerinin kapalı olması
        (1-6) startup_reconcile gövdesi; (7) sonraki ek sorgu; (8-9)
        aşağıda. Okunamayan/eksik/uyuşmayan/UNKNOWN/PENDING herhangi bir
        bileşen → recovery TAMAMLANMIŞ SAYILMAZ.

        Başarıda güvenli yazım sırası (§3.C — yarış penceresi YOK):
        reconciled_ok=1 ÖNCE (tek başına açmaz), sonra pending=0, en son
        süreç-içi bellek yedeği False. Nihai kapı
        (_failclosed_state_reasons → _entry_submission_guard) İKİ durumu
        DA okur → her ara durumda en az bir bloker aktif. DB yazım hatası
        → kalan bloker fail-closed tutar (§4 senaryo 9).
        """
        out = {"t": now, "kind": "FEED_RECONCILE", "recovered": False}

        def _incomplete(reason, **kw):
            out["reason"] = reason
            out.update(kw)
            # Başarısız hiçbir recovery sonucu SUCCESS olarak raporlanamaz.
            out["recovered"] = False
            # §4 senaryo 7: positionRisk BAŞARILI ama tam mutabakat
            # BAŞARISIZ → reconciled_ok 1 OLMAZ. startup'un `ok`'ı
            # SIZE_MISMATCH'i kapsamıyordu — burada açıkça kapatılır.
            try:
                self._set_state("reconciled_ok", 0)
            except sqlite3.Error as e:
                self._stage_error_event(
                    "FEED_RECONCILE_LATCH_WRITE_ERROR",
                    "risk_tick.feed_reconcile", e,
                    note="reconciled_ok=0 yazılamadı — bellek yedeği "
                         "ve pending latch bloke tutar")
            # olay seli önle (POSITION_DRIFT 17.280 satır/gün dersi):
            # FEED_RECONCILE_PENDING yalnız imza değişince veya 10
            # dakikada bir — neden döngüsü cyc["feed_reconcile"] üzerinden
            # her tick görünür kalır
            if self._feed_recovery_last_sig != reason or \
                    now - (self._feed_recovery_last_event_ts or 0) \
                    >= 600_000:
                self._feed_recovery_last_sig = reason
                self._feed_recovery_last_event_ts = now
                self.rm._event("FEED_RECONCILE_PENDING",
                               json.dumps(out, default=str)[:400])
            return out

        # --- kontroller (1)-(6): startup_reconcile gövdesi ---
        try:
            rec = self.startup_reconcile(emit_event=False)
        except Exception as e:            # noqa: BLE001 — fail-closed backstop
            # startup kendi API hatalarını yakalar; buraya yalnız beklenmeyen
            # (DB vb.) hatalar düşer — fail-closed
            self._stage_error_event("FEED_RECONCILE_ERROR",
                                    "risk_tick.feed_reconcile", e,
                                    note="mutabakat çalıştırılamadı")
            return _incomplete(f"reconcile_exception:{type(e).__name__}",
                               error=str(e))
        if rec.get("result") == "FAIL_CLOSED":
            code = rec.get("error_code")
            if code is not None:
                # C4 sözleşmesi: RECONCILE_API_ERROR aşama+kod etiketli
                self._stage_error_event(
                    "RECONCILE_API_ERROR", "risk_tick.feed_reconcile",
                    BinanceApiError(code, rec.get("error") or ""),
                    note="mutabakat beklemede (fail-closed)")
            else:
                self.rm._event(
                    "RECONCILE_FAILED",
                    f"stage=risk_tick.feed_reconcile: "
                    f"{rec.get('error', '')} — mutabakat beklemede "
                    "(fail-closed)")
            return _incomplete(f"api_error:{code}", error_code=code)
        if rec.get("result") != "OK":
            return _incomplete(
                "flags:unowned_pos={}|state_unknown={}|size_mismatch={}"
                "|unowned_ord={}|algo_unreadable={}".format(
                    bool(rec.get("unowned_positions")),
                    bool(rec.get("position_state_unknown")),
                    bool(rec.get("drift")),
                    bool(rec.get("unowned_orders")),
                    bool(rec.get("algo_orders_unreadable"))),
                startup="FLAGS")

        # --- kontrol (7): askıda ENTRY intent/unknown emir kalmadı ---
        pend = self._db_fetchall(
            "SELECT client_id FROM live_orders WHERE kind='ENTRY' AND ("
            "status IN ('INTENT','SUBMITTED','UNKNOWN','PARTIALLY_FILLED') "
            "OR (status='FILLED' AND (pos_id IS NULL OR pos_id='')))")
        if pend:
            return _incomplete("entry_orders_pending",
                               pending=[r[0] for r in pend])

        # --- kontroller (2)-(4) taze kanıtla LATCH ÇÖZÜMÜ: _drift_check
        #     drift_unverifiable / unowned_position_seen latch'lerini
        #     YALNIZ kendi başarılı okumasıyla açar. Önceki turun (recovery
        #     başarısızken tick devam etti — §3.D) bayat latch'i
        #     recovery'yi bir tur geciktiriyordu; burada taze kanıt
        #     üretilir. Okunamama → recovery tamamlanmamış sayılır.
        try:
            self._drift_check(now)
        except (ExchangeUnavailable, BinanceApiError) as e:
            # positionRisk okunamıyor — startup da okuyamamış olmalıydı;
            # savunma yolu (tick'in kendi drift bölümü latch'i atar)
            self._stage_error_event("DRIFT_API_ERROR",
                                    "risk_tick.feed_reconcile", e,
                                    note="recovery sırasında drift "
                                         "okunamadı — beklemede kalır")
            return _incomplete(f"drift_unreadable:{type(e).__name__}")
        except sqlite3.Error as e:
            return _incomplete("drift_write_error", error=str(e))

        # --- kontrol (8): açık pozisyonların SL koruması gerçekten
        #     doğrulanmış mı — kadansı sıfırla, taramayı ZORLA çalıştır
        #     (F-c _verify_protections tur-sonu toplu latch kararı verir)
        try:
            self._set_state("last_protection_check", 0)
            self._verify_protections(now)
        except sqlite3.Error as e:
            return _incomplete("protection_verify_write_error",
                               error=str(e))

        # --- kontrol (9): TÜM fail-closed latch'leri kapalı mı
        #     (F-c global protection latch dahil) ---
        latches = {k: str(self._get_state(k) or "0")
                   for k in ("unowned_position_seen", "unowned_order_seen",
                             "position_state_unknown", "drift_unverifiable",
                             "protection_unverifiable")}
        bad = sorted(k for k, v in latches.items() if v == "1")
        if self._drift_unverifiable_memory:
            bad.append("drift_unverifiable_memory")
        if bad:
            return _incomplete("latch:" + ",".join(bad), **latches)

        # --- TÜM kontroller geçti: güvenli yazım sırası (§3.C) ---
        try:
            self._set_state("reconciled_ok", 1)
            self._set_state("feed_recovered_pending_reconcile", 0)
        except sqlite3.Error as e:
            self._stage_error_event("FEED_RECONCILE_LATCH_WRITE_ERROR",
                                    "risk_tick.feed_reconcile", e,
                                    note="recovery latch çözülemedi — "
                                         "fail-closed kalınır")
            return _incomplete("latch_write_error", error=str(e))
        # En son bellek yedeği temizlenir. Bu adıma kadar recovery başarılı
        # olarak raporlanmaz.
        self._feed_pending_reconcile_memory = False
        out["recovered"] = True
        self._feed_recovery_last_sig = None
        self.rm._event("FEED_RECONCILED", "kesinti sonrası TAM mutabakat "
                       "tamam (9 kontrol)")
        return out

    def _resolve_unexpected_flat(self, pos, pr_map):
        """Defter açık, borsa flat: nihai durumu emirlerden/trade'lerden çöz.
        Çözülemezse False (POSITION_STATE_UNKNOWN → giriş bloğu).

        GÖREV 2026-11-27 devam (ENA pos 1): çözüm userTrades dalı prot_cid
        VARLIĞINA bağlıydı — koruma hiç yerleşmemişse (PROTECTION_NO_
        POSITION → P_FAILED) manuel kapanış kalıcı çözümsüz kalıyordu.
        Artık giriş emri provenance'ı + userTrades TAM-kapanış kanıtı
        prot_cid OLMADAN da çalışır; kanıt yoksa CLOSED YAZILMAZ.

        GÖREV 2026-11-28 kusur A (fallback bypass): strict matcher None
        döndürdüğünde eski prot_cid dalı ÇALIŞMAZ. ENTRY emir kaydı
        VARSA yalnız matcher sonucu geçerlidir — kanıt yoksa UNRESOLVED
        (FLAT_UNRESOLVED izi korunur; başarısızlık başka yoldan sessizce
        başarıya ÇEVİRİLMEZ). ENTRY kaydı YOKSA ayrı legacy yolu
        (`_match_close_via_protection_order`) yalnız koruma emrinin
        BAĞIMSIZ borsa kanıtıyla çalışır; kanıt eksikse UNRESOLVED."""
        if pos["status"] != "OPEN":
            return True        # zaten kapatıldı — çift kayıt/çift PnL yok
        lp = self._live_pos_row(pos["pos_id"]) or {}
        exit_cid = lp.get("exit_client_id")
        prot_cid = lp.get("protection_client_id")
        exit_px, exit_comm = None, 0.0
        # çıkış emirimiz dolduysa fill'inden (kendi emrimizin kanıtlı yanıtı)
        if exit_cid:
            o = self._order_row(exit_cid)
            if o and o["status"] == O_FILLED and o.get("result"):
                r = json.loads(o["result"])
                exit_px = float(r.get("avgPrice") or 0) or None
                # AŞAMA 5.2: RESULT yanıtı fills[]/commission taşımaz →
                # 0 DEĞİL muhafazakâr taker tahmini (bkz.
                # _exit_comm_from_response); gerçek değer userTrades
                # matcher yoluyla zaten kesinleşiyorsa bu dal kullanılmaz
                exit_comm = self._exit_comm_from_response(
                    r, float(r.get("executedQty") or 0) * (exit_px or 0),
                    exit_cid, pos["symbol"])
        if exit_px is None:
            # A) ENTRY kaydı VAR → yalnız strict matcher sonucu geçerlidir;
            #    eski prot_cid fallback bu durumda ASLA çalışmaz (kusur A)
            if self._entry_order_row(pos["pos_id"]) is not None:
                matched = self._match_close_fills_from_history(pos)
                if matched is None:
                    return False   # kanıt yok → UNRESOLVED (dönüşüm YOK)
                exit_px, exit_comm, exit_ts = matched
                # GÖREV 2026-11-28 B: finalize SONUCU doğrulanır — CAS
                # kaybedilirse güncel DB durumu yeniden okunur
                return self._finalize_close_verified(
                    pos, exit_px, exit_comm, exit_ts,
                    source="user_trades_provenance")
            # B) ENTRY kaydı YOK → legacy yol: koruma emrinin BAĞIMSIZ
            #    borsa kanıtı (provenance + tetiklenme + tam kapanış)
            matched = self._match_close_via_protection_order(pos, prot_cid)
            if matched is None:
                return False
            exit_px, exit_comm, exit_ts = matched
            return self._finalize_close_verified(
                pos, exit_px, exit_comm, exit_ts,
                source="protection_trigger_provenance")
        # kanıtlı çıkış-emri fill'i (exit_cid) — doğrudan finalize
        return self._finalize_close_verified(
            pos, exit_px, exit_comm, self._now(), source="startup_reconcile")

    def _finalize_close_verified(self, pos, exit_px, exit_comm, now_ms,
                                 source=""):
        """_finalize_close'u çağır ve SONUCUNU DOĞRULA (görev 2026-11-28
        B — dönüş değeri artık yok sayılamaz). Başarı → True. CAS
        kaybedilirse (None) güncel DB durumu YENİDEN OKUNUR:
          - status=CLOSED → kapanışı başka bir çağrı zaten tamamlamıştır
            (başarı SAYILIR; ikinci kez PnL/event/muhasebe/koruma temizliği
            YAPILMAZ — _finalize_close None dönerken hiçbiri üretilmedi);
          - OPEN / SAFE_EXIT / başka durum → uzlaştırma başarılı SAYILMAZ
            (False → UNRESOLVED; kanıtlı kapanış deftere işlenmemiş)."""
        # review fix: kanit kaynagina gore exit_comm_status dogru yazilir
        # (userTrades/protection provenance -> CONFIRMED; startup_reconcile
        # yanit-tahmini -> ESTIMATED). Varsayilan UNKNOWN korunur.
        _status = "UNKNOWN"
        if source in ("user_trades_provenance",
                      "protection_trigger_provenance"):
            _status = "CONFIRMED"
        elif source == "startup_reconcile":
            _status = "ESTIMATED"
        if self._finalize_close(pos, exit_px, exit_comm, now_ms,
                                source=source,
                                exit_comm_status=_status) is not None:
            return True
        row = self._db_fetchone(
            "SELECT status FROM positions WHERE pos_id=?",
            (pos["pos_id"],))
        return bool(row and row[0] == "CLOSED")

    def _entry_order_row(self, pos_id):
        """pos_id'ye bağlı ENTRY emir kaydı (strict matcher'ın ön koşulu).
        None = ENTRY kaydı yok (legacy pozisyon → koruma-kanıtı yolu)."""
        return self._db_fetchone(
            "SELECT client_id, result FROM live_orders WHERE kind='ENTRY' "
            "AND pos_id=? ORDER BY rowid LIMIT 1", (pos_id,))

    def _select_close_trades(self, pos, trades, window_start,
                             link_order_id=None):
        """Ters-yön kapanış adayları + ilgisiz işlem savunması (görev
        2026-11-28 §5 + katı alan düzeltmesi). Miktar toplamının pozisyon
        miktarına eşit çıkması TEK BAŞINA kapanış kanıtı DEĞİLDİR:
          - yön disiplini: pozisyon direction yalnız GERÇEK tam sayı
            -1/+1 kabul — True/False (True==1) ve 1.0 float DAHİL başka
            her değer fail-closed (kanıt YOK);
          - sembol provenance: penceredeki HER işlemin symbol alanı
            pozisyon sembolüyle birebir uyuşmalı — endpoint sembol
            filtresine güvenilmez, uyuşmayan kayıt kanıt YOK (fail-closed);
          - buyer disiplini: kapanış penceresindeki her işlemin buyer
            alanı GERÇEKTEN boolean olmalı (eksik/None/string "false" →
            kanıt YOK; eski kod eksik alanda False VARSAYIYORDU);
            LONG kapanışı buyer=False (SELL), SHORT kapanışı buyer=True
            (BUY) — aynı yön atlanır, kapanış adayı DEĞİLDİR;
          - orderId disiplini: bağlantı emri biliniyorsa (link_order_id —
            tetiklenen koruma emri) her adayın orderId'si ona EŞİT
            olmalıdır; bilinmiyorsa tüm adaylar AYNI TEK orderId'yi
            taşımalıdır (tek emrin fill'leri — manuel strict yolun farklı
            kanıt koşulu korunur). orderId'siz ya da çok-emirli aday
            kümesi → kanıt YOK (varsayım üretilmez, fail-closed);
          - positionSide disiplini: her kapanış adayında ZORUNLU — BOTH
            yalnız AÇIKÇA varsa kabul (tek-yönlü mod); LONG/SHORT hedge
            tarafı pozisyon yönüyle birebir; eksik/boş/bilinmeyen →
            kanıt YOK (gerçek userTrades yanıtı positionSide'ı HER ZAMAN
            taşır).
        userTrades yanıtında reduceOnly ALANI YOKTUR (emir sorgusu
        alanıdır) — emir bağı orderId ile kurulur.
        Dönüş: aday listesi (boş olabilir) veya None = kanıt kurulamadı."""
        # kural 1: pozisyon yönü yalnız GERÇEK tam sayı -1/+1 —
        # True/False (True==1) ve 1.0 float REDDOLUR, fail-closed
        if not _direction_ok(pos["direction"]):
            return None
        closes = []
        order_ids = set()
        for t in trades:
            if not isinstance(t, dict):
                return None
            # AŞAMA 2 (P0): işlem sembolü provenance — endpoint sembol
            # filtresine GÜVENİLMEZ; kayıt pozisyon sembolüyle UYUŞMAZSA
            # kanıt YOK (veri kirliliği, fail-closed)
            if t.get("symbol") != pos["symbol"]:
                return None
            try:
                tt = int(t.get("time") or 0)
            except (TypeError, ValueError):
                return None
            if tt <= window_start:
                continue
            # buyer ZORUNLU boolean: eksik/None/string → kanıt YOK
            buyer = t.get("buyer")
            if not isinstance(buyer, bool):
                return None
            if buyer == (pos["direction"] > 0):
                continue                  # aynı yön — kapanış adayı değil
            oid = t.get("orderId")
            if link_order_id is not None:
                if oid is None or str(oid) != str(link_order_id):
                    return None   # ilgisiz/atfedilemeyen işlem — kanıt YOK
            else:
                if oid is None:
                    return None   # orderId yok → ayrım kurulamıyor
                order_ids.add(str(oid))
                if len(order_ids) > 1:
                    return None   # birden çok emir → hangisi kapattı? kanıt YOK
            # positionSide ZORUNLU: BOTH yalnız AÇIKÇA varsa kabul;
            # LONG/SHORT pozisyon tarafıyla birebir; eksik/boş/bilinmeyen
            # → kanıt YOK (fail-closed)
            ps = t.get("positionSide")
            if ps == "BOTH":
                pass             # açık BOTH → tek-yönlü mod, kabul
            elif ps in ("LONG", "SHORT"):
                if ps != ("LONG" if pos["direction"] > 0 else "SHORT"):
                    return None    # başka tarafın (hedge) işlemi
            else:
                return None        # eksik/boş/bilinmeyen — kanıt YOK
            closes.append(t)
        return closes

    def _match_close_via_protection_order(self, pos, prot_cid):
        """ENTRY emir kaydı OLMAYAN (legacy) pozisyonlar için kapanış
        kanıtı. Dönüş (exit_px, exit_comm, exit_ts) veya None — None =
        kanıt YOK; çağıran pozisyonu CLOSED YAPMAZ (tahminle kapanış YOK).

        Kanıt zinciri (görev 2026-11-28 §3.B — yalnız mevcut arayüzlerin
        gerçekten sağladığı bağımsız kanıt; uydurma YOK, emir POST YOK):
          1. koruma emri borsadan sorgulanır (query_algo_order):
             clientAlgoId ↔ defter prot_cid, sembol ve taraf ↔ pozisyon
             yönü YENİDEN doğrulanır; yalnız prot_cid'nin VARLIĞI kanıt
             DEĞİLDİR;
          2. emir GERÇEKTEN tetiklenmiş/gerçekleşmiş olmalı
             (algoStatus/status TRIGGERED ya da FILLED);
          3. tetiklenen GERÇEK emrin kimliği (actualOrderId — Binance
             Query Algo Order yanıtı; plain "orderId" alanı YOKTUR)
             ZORUNLUDUR: eksik/boş/sıfır/geçersiz → UNRESOLVED;
             userTrades'teki kapanış fill'lerinin orderId'si bu emirle
             BİREBİR eşleşmelidir (`_select_close_trades` link_order_id);
          4. TAM kapanış: fill toplamı == |units| (eksik/fazla = kanıt YOK);
          5. fiyat VWAP, komisyon toplamı ve zaman — gerçek kayıtlardan."""
        if not prot_cid:
            return None
        # kural 1 (katı alan düzeltmesi): pozisyon yönü yalnız GERÇEK
        # tam sayı -1/+1 kabul — True/False (True==1), 1.0 float, 0,
        # bilinmeyen, bozuk fail-closed: kanıt YOK, pozisyon CLOSED
        # YAPILMAZ
        if not _direction_ok(pos["direction"]):
            return None
        want_side = "SELL" if pos["direction"] > 0 else "BUY"
        try:
            algo = self.exchange.query_algo_order(
                symbol=pos["symbol"], client_algo_id=prot_cid)
        except (ExchangeUnavailable, BinanceApiError):
            return None
        if not isinstance(algo, dict):
            return None
        if algo.get("clientAlgoId") != prot_cid or \
                str(algo.get("symbol")) != pos["symbol"] or \
                algo.get("side") != want_side:
            return None               # provenance uyuşmazlığı — kanıt YOK
        # algo positionSide (hedge modu): beklenen tarafa uymalı; BOTH/boş
        # → tek-yönlü mod, bilgi taşımaz (varsayım ÜRETİLMEZ)
        aps = algo.get("positionSide")
        if aps not in (None, "", "BOTH") and \
                aps != ("LONG" if pos["direction"] > 0 else "SHORT"):
            return None               # karşı tarafın koruması — kanıt YOK
        st = algo.get("algoStatus") or algo.get("status")
        if st not in ("TRIGGERED", "FILLED"):
            return None     # tetiklenme/gerçekleşme KANITI yok
        # GÖREV 2026-11-28 A: tetiklenen GERÇEK emrin kimliği Binance
        # Query Algo Order yanıtında actualOrderId alanındadır (tetiklenme-
        # diyse BOŞ string). Yanıtta plain "orderId" alanı YOKTUR — eski
        # algo.get("orderId") okuması gerçek yanıtta HER ZAMAN None'du ve
        # legacy yol kanıtsız tek-emir VARSAYIMINA düşüyordu. Artık
        # actualOrderId ZORUNLUDUR: eksik/boş/sıfır/geçersiz → UNRESOLVED;
        # link_order_id=None üzerinden tek-emir varsayımı bu yolda ASLA
        # kullanılamaz (strict manuel kapanış yolunun farklı kanıt
        # gereksinimi korunur — bkz. _match_close_fills_from_history).
        actual_oid = algo.get("actualOrderId")
        if actual_oid is None:
            return None      # alan yok — tetiklenen emir kanıtı YOK
        try:
            actual_oid_n = int(str(actual_oid).strip())
        except (TypeError, ValueError):
            return None      # boş/geçersiz kimlik — kanıt YOK
        if actual_oid_n <= 0:
            return None      # tetiklenMEMİŞ (boş/0) — kanıt YOK
        try:
            trades = self.exchange.user_trades(pos["symbol"],
                                               start_ms=pos["entry_ts"])
        except (ExchangeUnavailable, BinanceApiError):
            return None
        # userTrades.orderId ↔ actualOrderId BİREBİR eşleşmeli — her aday
        # fill tetiklenen GERÇEK emre ait olmalı (farklı emir → kanıt YOK)
        closes = self._select_close_trades(pos, trades, pos["entry_ts"],
                                           link_order_id=actual_oid_n)
        if not closes:
            return None
        close_qty, notional, exit_comm, exit_ts = 0.0, 0.0, 0.0, 0
        for t in closes:
            try:
                q = float(t.get("qty") or 0)
                p = float(t.get("price") or 0)
                exit_comm += float(t.get("commission") or 0)
                exit_ts = max(exit_ts, int(t.get("time") or 0))
            except (TypeError, ValueError):
                return None
            if p <= 0 or q <= 0:
                return None
            close_qty += q
            notional += q * p
        tol = max(1e-9, 1e-6 * abs(pos["units"]))
        if close_qty <= 0 or abs(close_qty - abs(pos["units"])) > tol \
                or exit_ts <= 0:
            return None
        return notional / close_qty, exit_comm, exit_ts

    def _match_close_fills_from_history(self, pos):
        """userTrades'ten KANITLI kapanış eşleştirmesi (ENA pos 1 kök nedeni:
        manuel kapanış, prot_cid yokluğunda ve benimseme-saatli entry_ts
        penceresinde çözülemiyordu). Dönüş (exit_px, exit_comm, exit_ts)
        veya None — None = kanıt YOK; çağıran pozisyonu CLOSED YAPMAZ.

        Kanıt zinciri (uydurma fiyat/PnL/zaman YOK; yeni emir POST YOK —
        yalnız salt-okunur userTrades GET):
          1. defterdeki pos_id'li ENTRY emri → saklanan borsa yanıtı;
             clientOrderId/symbol/side ↔ defter provenance YENİDEN doğrulanır;
          2. gerçek giriş fill zamanı emir kaydından (fills[].time >
             updateTime > defter entry_ts) — benimseme saati DEĞİL;
          3. userTrades'te girişten SONRA TERS yönlü fill'ler;
          4. TAM kapanış: ters fill miktar toplamı == giriş executedQty
             (kısmi kapanış/eksik geçmiş/miktar çelişkisi CLOSED sayılmaz);
          5. çıkış fiyatı VWAP, komisyon toplamı ve zaman — tamamı gerçek
             işlem kayıtlarından.
        GÖREV 2026-11-28 §5: aday seçimi `_select_close_trades` üzerinden
        (orderId tek-emir disiplini + positionSide) — ilgisiz aynı-sembol
        işlemi miktar toplamını tesadüfen tamamlasa bile kapanış KANITI
        SAYILMAZ."""
        row = self._entry_order_row(pos["pos_id"])
        if row is None:
            return None
        cid, result_json = row
        try:
            r = json.loads(result_json or "{}")
        except (TypeError, ValueError):
            return None
        if not isinstance(r, dict):
            return None
        # 1) provenance: saklanan yanıt gerçekten bu defter satırının emri mi
        if r.get("clientOrderId") != cid or r.get("symbol") != pos["symbol"]:
            return None
        side = r.get("side")
        if side not in ("BUY", "SELL"):
            return None
        if (1 if side == "BUY" else -1) != pos["direction"]:
            return None
        entry_qty = float(r.get("executedQty") or 0)
        if entry_qty <= 0:
            return None
        # 2) gerçek giriş fill zamanı: benimseme vakasında defter
        # entry_ts'inden ÖNCEdir (kök nedenin ta kendisi)
        window_start = self._entry_fill_ts(r, pos["entry_ts"])
        if window_start <= 0:
            return None
        # 3) işlem geçmişi (salt-okunur GET)
        try:
            trades = self.exchange.user_trades(pos["symbol"],
                                               start_ms=window_start)
        except (ExchangeUnavailable, BinanceApiError):
            return None
        # ilgisiz işlem savunması: orderId tek-emir disiplini + positionSide
        closes = self._select_close_trades(pos, trades, window_start)
        if closes is None:
            return None
        # 4) TAM kapanış kanıtı (eksiği/fazlası = kanıt YOK)
        close_qty = 0.0
        notional = 0.0
        exit_comm = 0.0
        exit_ts = 0
        for t in closes:
            try:
                q = float(t.get("qty") or 0)
                p = float(t.get("price") or 0)
                close_qty += q
                notional += q * p
                exit_comm += float(t.get("commission") or 0)
                exit_ts = max(exit_ts, int(t.get("time") or 0))
            except (TypeError, ValueError):
                return None
            if p <= 0:
                return None
        tol = max(1e-9, 1e-6 * entry_qty)
        if close_qty <= 0 or abs(close_qty - entry_qty) > tol or \
                abs(close_qty - abs(pos["units"])) > tol or exit_ts <= 0:
            return None
        # 5) gerçek kayıtlardan fiyat/komisyon/zaman
        return notional / close_qty, exit_comm, exit_ts

    def _entry_fill_ts(self, resp, fallback_ms):
        """Gerçek fill zamanı: fills[].time > updateTime > fallback (işleme
        anı). Benimseme/çözümleme vakasında fallback fill'den çok SONRA
        olabilir (ENA pos 1: fill 08:06, benimseme 17:45) — userTrades
        penceresi, funding sync ve defter entry_ts GERÇEK fill zamanına
        göre kurulmalı. Geçersiz/gelecek değer fallback'e döner (uydurma
        zaman YOK)."""
        ts = 0
        if isinstance(resp, dict):
            for f in resp.get("fills") or []:
                try:
                    ts = max(ts, int(f.get("time") or 0))
                except (TypeError, ValueError):
                    continue
            if ts <= 0:
                try:
                    ts = int(resp.get("updateTime") or 0)
                except (TypeError, ValueError):
                    ts = 0
        if ts <= 0 or ts > fallback_ms:
            return fallback_ms
        return ts

    def _entry_window_start(self, pos):
        """userTrades pencere başlangıcı: ENTRY emrinin GERÇEK fill zamanı
        (fills[].time > updateTime — FORENSİK 2026-11-29). ENTRY kaydı
        yoksa/okunamıyorsa defter entry_ts (benimseme saati olabilen
        değer — yalnız son çare)."""
        row = self._entry_order_row(pos["pos_id"])
        if row is not None:
            try:
                r = json.loads(row[1] or "{}")
            except (TypeError, ValueError):
                r = {}
            if isinstance(r, dict):
                ts = self._entry_fill_ts(r, pos["entry_ts"])
                if ts > 0:
                    return ts
        return pos["entry_ts"]

    # =========================================================================
    # GİRİŞ ZİNCİRİ (§5, §7)
    # =========================================================================
    def _executable_price(self, symbol, direction, now_ms=None):
        """Giriş ANINDA icra edilebilir fiyat (BLOK31 §2.3): BUY→ask,
        SELL→bid (bookTicker, public). Geçersiz/stale/çapraz fiyat →
        (None, neden) — fail-closed; emir ASLA eski bar fiyatıyla
        gönderilmez."""
        now_ms = now_ms or self._now()
        try:
            t = self.exchange.book_ticker(symbol)
        except ExchangeUnavailable as e:
            return None, f"bookTicker okunamadı ({type(e).__name__}: {e})"
        except Exception as e:
            return None, f"bookTicker beklenmeyen hata ({type(e).__name__}: {e})"
        try:
            bid = float(t["bidPrice"])
            ask = float(t["askPrice"])
            ts = int(t.get("time") or 0)
        except (KeyError, TypeError, ValueError):
            return None, "bookTicker alanları okunamadı"
        if bid <= 0 or ask <= 0 or ask < bid:
            return None, f"bookTicker geçersiz (bid={bid} ask={ask})"
        if ts <= 0 or now_ms - ts > PRICE_STALE_MS:
            return None, (f"bookTicker stale ({(now_ms - ts) / 1000:.0f}s"
                          f" > {PRICE_STALE_MS // 1000}s)")
        px = ask if direction > 0 else bid
        return px, {"bid": bid, "ask": ask, "ts": ts}

    def _attempt_due_flip(self, symbol, now_ms, states=None):
        """Engine'deki due flip'i KARAR ANINDA (bar kapanışı = sonraki bar
        açılışı) taze icra fiyatıyla değerlendirir (BLOK31 — eski bar
        açılış fiyatıyla ~4 saat sonra MARKET gönderme hatasının düzeltmesi):
          - karar penceresi (karar barı kapanışı + 1 bar) KAPANDIYSA → flip
            tüketilir + MISSED_FLIP kaydı (fail-closed; eski sinyal icra
            edilmez, oynatılmaz)
          - taze fiyat alınamıyorsa → flip TUTULUR, sonraki tike retry
            (FLIP_PRICE_RETRY kaydı; sinyal kaybolmaz)
          - sapma kapısı (taze fiyat ↔ sinyal kapanışı) aşılıyorsa → flip
            tüketilir + MISSED_FLIP kaydı
        Başarıda (symbol, direction, px, karar barı ts, qv, sinyal kapanışı)
        olayı döner; emir zinciri (try_entry) strategy_tick'te çağrılır."""
        # GÖREV §1: BRAIN_PRIMARY modunda eski H1 motoru giriş ÜRETEMEZ
        # (savunma-derinliği — strategy_tick bu yolu zaten çağırmaz)
        if self.signal_source == SIGNAL_SOURCE_BRAIN:
            return None
        S = self.engine._state(symbol)
        if not S["pend"] or S["pend"] == S["dir"]:
            return None
        direction = S["pend"]
        bar_ts = S["pend_bar_ts"]
        sig_px = S["pend_price"]
        decision_ts = (bar_ts or 0) + BAR_MS
        st = states.get(symbol) if states else None

        def _note(decision, reason):
            if st is not None:
                st["decision"] = decision
                st["decision_reason"] = reason
                st["flip_detected"] = True

        # 1) karar penceresi: flip, karar barından SONRAKİ barın açılışında
        #    icra edilir; o bar kapandıysa pencere geçmiştir → MISSED
        if now_ms - decision_ts > BAR_MS:
            self.engine.begin_bar(symbol, sig_px or 0.0)      # tüket
            reason = (f"karar penceresi kapandı (karar yaşı "
                      f"{(now_ms - decision_ts) / 3600000:.1f}h > "
                      f"{BAR_MS / 3600000:.0f}h)")
            self._log("live_orders.jsonl",
                      {"t": now_ms, "kind": "MISSED_FLIP", "symbol": symbol,
                       "bar_ts": bar_ts, "direction": direction,
                       "signal_px": sig_px, "reason": reason,
                       "execute": False})
            _note("SIGNAL_STALE", reason)
            return None
        # 2) taze icra fiyatı (BUY→ask, SELL→bid; freshness kapılı)
        px, pmeta = self._executable_price(symbol, direction, now_ms)
        if px is None:
            self._log("live_orders.jsonl",
                      {"t": now_ms, "kind": "FLIP_PRICE_RETRY",
                       "symbol": symbol, "bar_ts": bar_ts,
                       "reason": pmeta})
            _note("PRICE_UNAVAILABLE", pmeta)
            return None
        # 3) sapma kapısı: taze fiyat sinyal kapanışından çok uçtuysa girme
        if sig_px and abs(px - sig_px) / sig_px > SIGNAL_PRICE_DEVIATION_MAX:
            dev = abs(px - sig_px) / sig_px
            self.engine.begin_bar(symbol, px)                 # tüket
            reason = (f"fiyat sapma kapısı: taze {px:.6f} vs sinyal kapanışı "
                      f"{sig_px:.6f} (%{dev * 100:.2f} > "
                      f"{SIGNAL_PRICE_DEVIATION_MAX * 100:.0f})")
            self._log("live_orders.jsonl",
                      {"t": now_ms, "kind": "MISSED_FLIP", "symbol": symbol,
                       "bar_ts": bar_ts, "direction": direction,
                       "signal_px": sig_px, "executable_px": px,
                       "reason": reason, "execute": False})
            _note("PRICE_DEVIATION", reason)
            return None
        # 3.5) BLOK32 kalite kapısı (yalnız QUALITY_BIDIRECTIONAL): flip tek
        #    başına giriş hakkı VERMEZ — yeni hedef yönün kalite skoru
        #    eşiği geçmeli VE episode silahlanmış olmalı. Kalibrasyon
        #    semantiği (~/blok32-calibration simulate()): hedef defteri
        #    (engine dir) flip'te KOŞULSUZ ilerler; EMİR yalnız kalite
        #    geçince çıkar. Kalitesi yetersiz flip TÜKETİLİR + görünür
        #    QUALITY_INSUFFICIENT_FLIP kaydı (fail-closed; eski sinyal
        #    oynatılmaz, sonraki barlar hedef-yön takibiyle tekrar
        #    değerlendirir).
        qinfo = None
        if self.entry_policy == cq.ENTRY_POLICY_QUALITY:
            # BLOK32 görev-2: yön canlı giriş kilidi (fail-closed). Flip
            # yolu da bu kilide tabidir — kilitli yön için emir ÇIKMAZ;
            # flip YİNE tüketilir (hedef ilerler, kalitesi yetersiz flip
            # semantiğiyle aynı) ve görünür DIRECTION_DISABLED_FLIP kaydı
            # yazılır. Ters yönlük AÇIK pozisyonun çıkışı (reduce-only)
            # kilidden ETKİLENMEZ — kilit yalnız GİRİŞLERİ kapatır.
            if not self._dir_enabled(direction):
                self.engine.begin_bar(symbol, px)      # tüket (hedef ilerler)
                reason = (f"yön kilidi: {direction} yönü canlı girişe "
                          "KAPALI (dir_enabled_* anahtarı '1' değil — "
                          "fail-closed; varsayılan KAPALI)")
                self._log("live_orders.jsonl",
                          {"t": now_ms, "kind": "DIRECTION_DISABLED_FLIP",
                           "symbol": symbol, "bar_ts": bar_ts,
                           "direction": direction, "signal_px": sig_px,
                           "executable_px": px, "reason": reason,
                           "execute": False})
                _note(_direction_disabled_label(direction), reason)
                return None
            qinfo = self.quality.compute(symbol, direction)
            engaged = self._episode_engaged(symbol, direction)
            if qinfo is None or engaged or not qinfo["quality_pass"]:
                self.engine.begin_bar(symbol, px)      # tüket (hedef ilerler)
                if qinfo is None:
                    reason = ("kalite hesaplanamadı (fail-closed: bileşen "
                              "penceresi dolmadı / veri eksik)")
                elif engaged:
                    reason = (f"episode ENGAGED (hysteresis) — yeniden giriş "
                              f"için skor {qinfo['quality_threshold'] - cq.hysteresis(direction):.1f}"
                              f" altına inmeli (skor {qinfo['quality_score']})")
                else:
                    reason = (f"kalite skoru {qinfo['quality_score']} < eşik "
                              f"{qinfo['quality_threshold']} — "
                              f"{qinfo['signal_reason']}")
                rec = {"t": now_ms, "kind": "QUALITY_INSUFFICIENT_FLIP",
                       "symbol": symbol, "bar_ts": bar_ts,
                       "direction": direction, "signal_px": sig_px,
                       "executable_px": px, "reason": reason,
                       "episode": "ENGAGED" if engaged else "ARMED",
                       "execute": False}
                if qinfo is not None:
                    rec.update({k: qinfo[k] for k in
                                ("quality_score", "quality_threshold",
                                 "momentum_strength", "trend_confirmation",
                                 "volatility_context", "volume_confirmation")})
                self._log("live_orders.jsonl", rec)
                _note("QUALITY_INSUFFICIENT", reason)
                return None
        # 4) ICRA: flip karar anında (= icra barı açılışı) taze fiyatla
        #    tüketilir; dir ilerler. Sonuç (executed/blocked) try_entry'de.
        d = self.engine.begin_bar(symbol, px)
        d.execution_ts = decision_ts
        d.ref_price = px
        if st is not None:
            st["decision"] = ("QUALITY_VALID_LONG" if direction > 0 else
                              "QUALITY_VALID_SHORT") \
                if self.entry_policy == cq.ENTRY_POLICY_QUALITY \
                else "SIGNAL_VALID"
            st["current_executable_price"] = px
            st["price_source"] = "bookTicker"
            st["price_age_ms"] = now_ms - pmeta.get("ts", now_ms)
            st["flip_detected"] = True
            if qinfo is not None:
                for k in ("quality_score", "quality_threshold",
                          "quality_pass", "momentum_strength",
                          "trend_confirmation", "volatility_context",
                          "volume_confirmation", "signal_reason"):
                    st[k] = qinfo[k]
                st["signal_timestamp"] = now_ms
                st["signal_bar_timestamp"] = bar_ts
                st["quality_episode"] = "ENGAGED" if \
                    self._episode_engaged(symbol, direction) else "ARMED"
        return (symbol, direction, px, bar_ts, None, sig_px)

    def _operational_entry_slots(self):
        """GÖREV 2026-12-01 — operasyonel giriş slotu hesabı (fail-closed).

        Yalnızca AÇIK pozisyona bakmak YETERLİ DEĞİL (denetim bulgusu:
        SHIB+AAVE aynı brain grubundan 3.6 sn arayla açıldı — MAX_OPEN_
        POSITIONS=2 ikincisine izin vermişti). Bir slot şununlarla DOLU:

        A. Pozisyonlar:
           - status OPEN / SAFE_EXIT (çıkış süren dahil);
           - bilinmeyen status (fail-closed);
           - CLOSED ama kapanışı TAM kanıtlanmamış: muhasebe işareti
             X_CONFIRMED değil VEYA koruma temizliği tamamlanmamış
             (P_CLEANUP pending / temizlik-sonrası durum yok / satır
             yok) → slot DOLU ("borsa flat doğrulanmamış" +
             "protection cleanup tamamlanmamış" kuralları).
        B. Bekleyen giriş rezervasyonları (live_orders kind=ENTRY):
           INTENT / SUBMITTED / UNKNOWN / NEW / PARTIALLY_FILLED.
        C. Dolmuş ama deftere tam bağlanmamış giriş: FILLED + pos_id
           henüz NULL.

        ÇİFT SAYIM YOK: aynı mantıksal pozisyon (pos_id bağı) hem pozisyon
        hem ENTRY emri olarak bir KEZ sayılır. Terminal durumu
        DOĞRULANMIŞ CANCELED/REJECTED/EXPIRED emir slot tutmaz; UNKNOWN
        ve her türlü belirsizlik sloti SERBEST BIRAKMAZ.

        Dönüş: (dolu_slot_sayısı, detay_listesi). Salt-DB okuma —
        bellek-durumu YOK (restart sonrası açık rezervasyon yeniden
        bulunur; görev §4.16)."""
        detail = []
        occupying = set()
        for pos_id, status in self._db_fetchall(
                "SELECT pos_id, status FROM positions"):
            if status in ("OPEN", "SAFE_EXIT"):
                occupying.add(pos_id)
                detail.append(f"pos{pos_id}:{status}")
                continue
            if status == "CLOSED":
                lp = self._live_pos_row(pos_id)
                if lp is not None and lp["exit_status"] == X_CONFIRMED:
                    pcid = lp.get("protection_client_id")
                    pstat = lp.get("protection_status")
                    if pcid is None or pstat in _PROTECTION_DONE_STATES:
                        continue          # tam kanıtlı kapanış — slot serbest
                occupying.add(pos_id)
                detail.append(
                    f"pos{pos_id}:CLOSED-kapanis-tam-kanitli-degil"
                    f"({lp['exit_status'] if lp else 'satir-yok'}/"
                    f"{lp['protection_status'] if lp else '-'})")
                continue
            # bilinmeyen pozisyon durumu → fail-closed: slot dolu
            occupying.add(pos_id)
            detail.append(f"pos{pos_id}:bilinmeyen-durum({status!r})")
        # B/C: bekleyen / ilişkilendirilmemiş giriş emirleri
        pending_sts = (O_INTENT, O_SUBMITTED, O_UNKNOWN, "NEW", O_PARTIAL)
        rows = self._db_fetchall(
            "SELECT client_id, pos_id, status FROM live_orders "
            "WHERE kind='ENTRY' AND (status IN ("
            + ",".join("?" * len(pending_sts)) + ")"
            + " OR (status=? AND pos_id IS NULL))",
            pending_sts + (O_FILLED,))
        n_orders = 0
        for cid, pos_id, status in rows:
            if pos_id is not None and pos_id in occupying:
                continue          # aynı mantıksal pozisyon — çift sayım YOK
            n_orders += 1
            detail.append(f"entry:{cid}:{status}")
        return len(occupying) + n_orders, detail

    def _operational_cap_reason(self, occ, detail):
        """Operasyonel cap ret etiketi (görev §5: açık gerekçe)."""
        return ("OPERATIONAL_POSITION_CAP "
                f"(operasyonel pozisyon sınırı "
                f"{self.operational_max_positions}, dolu slot {occ} — "
                + "; ".join(detail)[:180] + ")")

    def _tf_gate_required(self):
        """Aşama 5: beşli yön kapısı bu kurulumda ZORUNLU mu?

        HYP-031 (2026-12-25 K1 düzeltmesi — kök neden raporu): haftalık
        kesitsel momentum stratejisi 5m+15m+1h+4h+1d oybirliği ön
        filtresiyle yapısal olarak çelişir (cycle 166–172: adayların
        %70–97'si elendi, SHORT kartilinin 17/17'si "eksik_tf" → kısa
        bacak hiç açılmadı). Bu kapı HYP-031 arm'inde UYGULANMAZ; legacy
        arm'de davranış BİREBİR korunur."""
        if self.entry_source == ENTRY_SOURCE_HYP031:
            return False
        return self.tf_gate_mode == TF_GATE_REQUIRED

    def _mint_tf_gate_token(self, symbol, direction, decision_cycle_id,
                            decision_cutoff, client_id, now_ms):
        """§4.5 (kalan işler): v2 NİHAİ kapı jetonu basar.

        Yalnız try_entry kritik bölümünde, BÜTÜN kapılar geçtikten ve
        intent client id sahiplenildikten SONRA çağrılır. Jeton sembol
        (depolama anahtarı) + yön + karar döngüsü + cutoff + mint anı +
        ENTRY intent client id'ye bağlıdır; guard hepsini doğrular ve
        jetonu TEK KULLANIM tüketir (compare-and-delete). Aktif döngü
        anahtarı da burada güncellenir — guard'ın çapraz kontrolü için
        (eski döngünün jetonu yeni döngüye taşınamaz)."""
        val = make_tf_gate_token_value(direction, decision_cycle_id,
                                       decision_cutoff, now_ms, client_id)
        self._set_state(tf_gate_token_key(symbol), val)
        self._set_state(TF_GATE_CURRENT_CYCLE_KEY, decision_cycle_id)

    def _consume_tf_gate_token(self, symbol, token_value):
        """§4.5: jetonu ATOMİK tek kullanım tüketir (compare-and-delete).

        DELETE ... WHERE key=? AND value=? rowcount==1 → jeton BU değerle
        mevcuttu ve ŞİMDİ tüketildi. rowcount==0 → başka bir gönderim
        aynı jetonu ZATEN tüketmiş (yarış) → ret. Bu, aynı jetonla ikinci
        ENTRY POST'unu fiziksel olarak imkânsız kılar."""
        with self._lock:
            cur = self._db_execute(
                "DELETE FROM live_state WHERE key=? AND value=?",
                (tf_gate_token_key(symbol), str(token_value)))
            self._db_commit()
            return getattr(cur, "rowcount", 0) == 1

    def _tf_gate_verdict(self, symbol, direction, now_ms,
                         decision_cycle_id, decision_cutoff,
                         evidence=None):
        """P0 ULTRA (BÖLÜM B): 5m+15m+1h+4h+1d BEŞLİ ortak yön değerlendirmesi.

        REQUIRED modda: kanıt (evidence) parametreyle verilmişse onu,
        yoksa tf_evidence_provider'dan alınanı değerlendirir. Sağlayıcı
        YOK / sağlayıcı hatası / kanıt YOK → fail-closed RET (ret üflemek
        değil KANIT beklemek). OFF modda None döner (yalnız test
        fabrikası — üretim kurulumu REQUIRED'dır).

        Dönen değer canary_tf_gate.evaluate_unanimous_direction sözleşmesi:
        {ok, verdict, reasons, reason_codes, audit} — audit ENTRY kaydına
        aynen yazılır (§5.5 denetim izi); verdict = FIVE_TF_UNANIMOUS_PASS
        / FIVE_TF_UNANIMOUS_BLOCK (P0 ULTRA B4)."""
        if not self._tf_gate_required():
            return None
        if evidence is None and self.tf_evidence_provider is not None:
            try:
                evidence = self.tf_evidence_provider(
                    symbol, direction, now_ms, decision_cycle_id,
                    decision_cutoff)
            except Exception as e:
                try:
                    self.rm._event(
                        "TF_GATE_PROVIDER_ERROR",
                        f"{symbol} {type(e).__name__}: {e}"[:300]
                        + " — kanıt alınamadı, fail-closed RET")
                except Exception:
                    pass
                evidence = None
            if evidence is None:
                # sağlayıcı sessiz None (seri reddi/veri yok) — istisna
                # gibi GÖRÜNÜR olmalı (operatör tanıklığı; fail-closed
                #RET zaten uygulanır)
                try:
                    detail = getattr(self.tf_evidence_provider,
                                     "last_error", None) or "kanıt yok"
                    self.rm._event(
                        "TF_GATE_PROVIDER_ERROR",
                        f"{symbol} sağlayıcı kanıt ÜRETMEDİ: "
                        f"{str(detail)[:280]} — fail-closed RET")
                except Exception:
                    pass
        return evaluate_unanimous_direction(
            evidence_by_tf=evidence, symbol=symbol, direction=direction,
            now_ms=now_ms, decision_cycle_id=decision_cycle_id,
            decision_cutoff=decision_cutoff)

    def _failclosed_state_reasons(self):
        """GÖREV 2026-12-09 (P0, Aşama 2.2/3): hesap/veri bütünlüğü
        latch'lerinin fail-closed giriş engelleri. Hem _entry_blockers
        (brain/H1 yolları engelleri ERKEN görür — retryable) hem
        _entry_submission_guard (NİHAİ kelam: gönderime en yakın kontrol)
        AYNI listeyi kullanır → tek zorunlu gönderim kapısına ulaşan
        hiçbir yol bu latch'leri atlamadan ENTRY gönderemez (S6 dersleri:
        fiziksel POST kanıtıyla doğrulanır)."""
        reasons = []
        if self._get_state("feed_down_ts"):
            reasons.append("Mark Price feed kesintide (fail-closed)")
        if str(self._get_state("reconciled_ok") or "0") != "1":
            reasons.append("startup mutabakatı tamam değil")
        if str(self._get_state("unowned_position_seen") or "0") == "1":
            reasons.append("sahipliği kanıtlanamayan pozisyon/emir var "
                           "(yeni giriş engelli)")
        if str(self._get_state("unowned_order_seen") or "0") == "1":
            reasons.append("sahipliği kanıtlanamayan açık EMİR var "
                           "(C281 öneksiz regular/algo emir — yeni giriş "
                           "engelli)")
        if str(self._get_state("position_state_unknown") or "0") == "1":
            reasons.append("pozisyon durumu bilinmiyor (fail-closed)")
        # GÖREV 2026-12-09 (P0, Aşama 2.2.G): defter↔borsa mutabakatı
        # okunamıyorsa (positionRisk hatası — EU VE BinanceApiError) yeni
        # giriş fail-closed. Latch yalnız BAŞARILI drift okumasıyla çözülür.
        # Bellek yedeği: DB latch yazımı başarısız olsa da bu süreçte bloke.
        if self._drift_unverifiable_memory or \
                str(self._get_state("drift_unverifiable") or "0") == "1":
            reasons.append("defter↔borsa mutabakatı okunamıyor (drift "
                           "fail-closed)")
        # GÖREV 2026-12-10 (P0, feed recovery §3.A/§3.C): kesinti
        # sonrası TAM mutabakat pending latch'i — DB anahtarı VE süreç-içi
        # bellek yedeği birlikte kontrol edilir (drift kilidiyle aynı
        # desen): DB latch yazımı SQLite hatasıyla başarısız olsa da süreç
        # girişi fail-closed tutar. "mutabakat bekleniyor" alt-dizisi
        # mevcut test sözleşmelerini korur.
        if self._feed_pending_reconcile_memory or \
                self._get_state("feed_recovered_pending_reconcile") == "1":
            reasons.append("feed kesintisi/geri dönüşü — tam mutabakat "
                           "bekleniyor (fail-closed)")
        if str(self._get_state("protection_unverifiable") or "0") == "1":
            reasons.append("koruma emri doğrulanamıyor (F-c fail-closed)")
        return reasons

    def _entry_blockers(self, symbol, direction, bar_ts, now_ms):
        """Giriş öncesi tüm kapılar — ret nedenleri listesi (boş = geçer)."""
        reasons = []
        # R3-P0 (2026-12-09): koruma sağlığı — erken görünür engel (NİHAİ
        # zorlayıcı kontrol _entry_submission_guard'da; burası brain/H1
        # yollarının blocker GÖRMESİ içindir — retryable, karar tüketilmez).
        pstate, preason = self._protection_health()
        if pstate != PROTECTION_HEALTHY:
            reasons.append(f"{pstate} ({preason}) — koruma sağlığı "
                           "doğrulanmış değil, yeni giriş fail-closed "
                           "(R3-P0)")
        if self.rm.status == STATUS_HALTED or \
                self.halt_state != HALT_ACTIVE:
            reasons.append(f"HALT ({self.rm.status}/{self.halt_state})")
        # BLOK30: operatör ENTRY PAUSE — HALT'tan BAĞIMSIZ kontrol; yalnızca
        # yeni GİRİŞLERİ engeller (risk/çıkış/koruma döngüleri çalışır)
        if self.entry_paused:
            reasons.append("ENTRY_PAUSED (operatör giriş duraklatması — "
                           "mevcut pozisyon yönetimi ve çıkışlar çalışır)")
        # AŞAMA 2 madde 8 (2026-12-11): canlı faz limitleri — görünür engel
        # (NİHAİ zorlayıcı kontrol _entry_submission_guard'da). Faz aşımı
        # yalnız YENİ GİRİŞİ durdurur; EXIT/REDUCE/PROTECT bağımsız.
        lp_block = self._live_phase_block(now_ms)
        if lp_block is not None:
            reasons.append(f"{lp_block[0]} ({lp_block[1]}) — canlı faz "
                           "limiti aşıldı/okunamadı, yeni giriş fail-closed")
        # BLOK32 görev-2: yön canlı giriş kilidi — GERÇEK EMİR GÖNDERİLMEDEN
        # ÖNCE ortak kontrol. Flip ve quality target-following giriş
        # yollarının İKİSİ de try_entry → buraya ulaşır (sinyal katmanındaki
        # kontrollerin tamamı savunma-derinliği; burası ortak zorlayıcı).
        # Fail-closed: dir_enabled_* anahtarı TAM OLARAK "1" değilse KAPALI.
        if self.entry_policy == cq.ENTRY_POLICY_QUALITY and \
                not self._dir_enabled(direction):
            reasons.append(
                f"{_direction_disabled_label(direction)} "
                f"(yön kilidi: {direction} yönü canlı girişe KAPALI — "
                "dir_enabled_* anahtarı '1' değil, fail-closed; varsayılan "
                "KAPALI, yalnız açık operatör izni açar)")

        # BLOK31: T0 kapısı KARAR ZAMANINA göre — bar_ts karar barının
        # AÇILIŞI; karar, kapanışta (bar_ts + BAR_MS) verilir. T0'dan önce
        # AÇILIP T0'dan sonra KAPANAN barın sinyali T0 sonrası ilk GEÇERLİ
        # sinyaldir (eski kod ot <= t0 kontrolüyle bunu yanlışlıkla
        # engelliyor ve dedup nedeniyle kalıcı kaybediyordu).
        if bar_ts + BAR_MS <= self.t0_ms:
            reasons.append(f"T0 öncesi/eski sinyal (karar {bar_ts + BAR_MS} "
                           f"<= t0 {self.t0_ms}) — eski -1x8 hedefleri emir "
                           "oluşturamaz")
        # GÖREV 2026-12-09 (P0): veri bütünlüğü latch'leri ortak listeden —
        # NİHAİ kontrol (_entry_submission_guard) AYNI listeyi kullanır.
        reasons.extend(self._failclosed_state_reasons())
        # BÖLÜM 2 (P0, 2026-12-10): güncel keşif evreni kapısı — delist
        # edilen / yeniden listelenmeyen sembole yeni giriş YOK (fail-closed).
        # Açık pozisyon yönetimi bu kapıdan BAĞIMSIZ sürer (çıkış/SL/koruma);
        # NİHAİ zorlayıcı kontrol _entry_submission_guard'da da vardır.
        if symbol not in self._universe_entry_symbols:
            reasons.append(
                f"UNIVERSE_SYMBOL_NOT_TRADABLE: {symbol} güncel keşif "
                "evreninde değil (delist/askıda) — yeni giriş fail-closed "
                "(BÖLÜM 2; açık pozisyon varsa çıkış/risk yönetimi SÜRER)")
        # likidasyon kapısı (§6) — mark okuması rm.check_order CROSS
        # kapısında yapılır (buradaki ölü atama 2026-12-14 lint taramasıyla
        # kaldırıldı; liq.verify kendi model verisini kullanır)
        ok, reason = self.liq.verify(symbol)
        if not ok:
            reasons.append(reason)
        # ilk pozisyon kuralı (§7): ilk fill+koruma doğrulanmadan ikinci yok
        opens = self.rm.open_positions()
        pending_entries = self._db_fetchone(
            "SELECT COUNT(*) FROM live_orders WHERE kind='ENTRY' AND status "
            "IN ('INTENT','SUBMITTED','UNKNOWN','PARTIALLY_FILLED')"
        )[0]
        first_verified = str(self._get_state("first_position_verified")
                             or "0") == "1"
        if (opens or pending_entries) and not first_verified:
            reasons.append("ilk pozisyonun fill+koruma doğrulaması bekleniyor")
        if pending_entries:
            reasons.append("bekleyen giriş emri var (tek giriş zinciri)")
        # GÖREV 2026-12-01 (+2026-12-02 düzeltme: sınır 2): OPERASYONEL
        # pozisyon kilidi — ERKEN kontrol
        # (net ret nedeni; NİHAİ zorlayıcı kontrol _final_entry_gate'te
        # entry-gate flock'u ALTINDA yeniden yapılır — kontrol ile emir
        # arasındaki yarış penceresi kapalı). Kayıt ölçüsü: mevcut
        # ENTRY_BLOCKED akışı girişim-başlıdır (brain yolu _brain_retry_due
        # tazelik penceresiyle, H1 yolu sinyal dedup'ıyla kısıtlı) —
        # tick-başına kontrolden DB büyümez.
        occ, slot_detail = self._operational_entry_slots()
        if occ >= self.operational_max_positions:
            reasons.append(self._operational_cap_reason(occ, slot_detail))
        # §5: doğrulanmış borsa-koruması olmayan açık pozisyon varken
        # yeni pozisyon AÇILMAZ
        for p in opens:
            lp = self._live_pos_row(p["pos_id"])
            if lp is None or lp["protection_status"] != P_VERIFIED:
                reasons.append(f"{p['symbol']} pozisyonu korumasız/"
                               "koruma doğrulanmamış (PROTECTED değil)")
                break
        # BLOK32 (yalnız QUALITY_BIDIRECTIONAL): aynı sembolde ikinci pozisyon
        # YOK — One-way reversal protokolü (§7): ters sinyalde ÖNCE reduce-only
        # çıkış → borsada flat doğrulama → koruma/defter mutabakatı → ancak
        # sonraki barlarda yeni yön değerlendirmesi. Çıkışı süren veya durumu
        # belirsiz pozisyon üzerine ters emir ASLA gönderilmez. (FLIP_ONLY
        # kanonik davranış değişmez.)
        if self.entry_policy == cq.ENTRY_POLICY_QUALITY:
            for p in opens:
                if p["symbol"] == symbol:
                    lp = self._live_pos_row(p["pos_id"]) or {}
                    reasons.append(
                        f"{symbol} pozisyonu açık (çıkış durumu "
                        f"{lp.get('exit_status', 'bilinmiyor')}) — quality "
                        "politika: aynı sembolde ikinci pozisyon yok, reversal "
                        "önce çıkışın flat doğrulamasını ister")
                    break
        # G5 kapı entegrasyonu (opt-in, 2026-12-23): CANARY_G5_GATE=1 ise
        # beş G5 bloklayıcısının (fencing/margin-call/operator/fee-funding)
        # karar katmanı _entry_blockers'a bağlanır. Varsayılan KAPALI →
        # mevcut davranış birebir korunur. Manifest yoksa fail-closed DENY.
        if str(os.environ.get("CANARY_G5_GATE") or "0") == "1":
            try:
                import canary_g5_gate as _g5
                _mraw = os.environ.get("CANARY_G5_MANIFEST")
                _manifest = json.loads(_mraw) if _mraw else {}
                _ev = {
                    "fencing": {},
                    "margin": {"open_state": bool(opens),
                               "margin_call": False},
                    "operator": {"now_ms": now_ms, "last_response_ms": None,
                                 "realized_loss_usdt": 0.0},
                    "release": {},
                    "fee_fund": {},
                }
                _d = _g5.evaluate_g5_entry_gate(_manifest, _ev)
                if not _d.allow:
                    reasons.append("G5_GATE_DENY: " + "; ".join(_d.reasons))
            except Exception as _e:  # fail-closed
                reasons.append(f"G5_GATE_ERROR: {type(_e).__name__}")
        return reasons

    def _sizing(self, symbol, ref_px, notional=CANARY_NOTIONAL):
        """Qty hesabı: stepSize'a aşağı yuvarla; minQty/minNotional ve
        MAX_POSITION_NOTIONAL operatör limiti içinde değilse None + neden
        (§7: keyfi seçim YOK — borsa filtresi izin vermiyorsa giriş
        engellenir)."""
        f = self.filters.get(symbol)
        if not f or not ref_px:
            return None, f"{symbol} filtre bilgisi yok"
        # AŞAMA 5 (S5-A) 2026-11-28: NaN/±Infinity girdi TÜM aşağı akış
        # karşılaştırmalarını sessizce False yapardı (minQty/minNotional/
        # MAX_POSITION_NOTIONAL) → qty="nan" string'i borsaya POST
        # edilirdi. Sonlu VE pozitif değilse fail-closed red.
        if not math.isfinite(ref_px) or ref_px <= 0:
            return None, f"{symbol} icra fiyatı geçersiz ({ref_px})"
        if not math.isfinite(notional) or notional <= 0:
            return None, f"{symbol} hedef notional geçersiz ({notional})"
        step = float(f["stepSize"])
        min_qty = float(f["minQty"])
        min_notional = float(f["minNotional"] or 0)
        qty = math.floor((notional / ref_px) / step) * step
        qty = round(qty, 12)
        if qty < min_qty:
            return None, (f"{symbol} minQty {min_qty} > hesaplanan {qty} "
                          f"({MAX_POSITION_NOTIONAL} USDT limiti içinde "
                          "boyutlanamıyor)")
        actual = qty * ref_px
        if actual < min_notional:
            return None, (f"{symbol} minNotional {min_notional} > {actual:.2f}")
        if actual > MAX_POSITION_NOTIONAL + 1e-9:
            return None, (f"{symbol} yuvarlama sonrası notional "
                          f"{actual:.2f} > {MAX_POSITION_NOTIONAL}")
        prec = int(f.get("quantityPrecision", 8))
        return f"{qty:.{prec}f}", None

    # ---- AŞAMA 5.3: equity-risk tabanlı dinamik boyutlama -------------------

    def _sizing_mode(self):
        """Operatör boyutlama modu (canary_state.sizing_mode; anahtar yok =
        FIXED_NOTIONAL — kanonik davranış). Bilinmeyen değer → FIXED
        (fail-safe: dinamik mod YALNIZ açık onayla çalışır)."""
        mode = str(self._get_state(SIZING_MODE_KEY) or SIZING_MODE_FIXED)
        return mode if mode in (SIZING_MODE_FIXED, SIZING_MODE_DYNAMIC) \
            else SIZING_MODE_FIXED

    def _dynamic_sizing(self, symbol, direction, ref_px, now_ms,
                        stop_pct=None):
        """canary_dynamic_sizing.dynamic_size için CANLI girdi toplama.

        Equity kaynağı: rm.account_gate (runner bağlar) REST baseline'ı —
        cross wallet + cross uPnL (AccountGate denetimiyle aynı tanım);
        güncellik equity_max_age_ms parametresiyle kapılı (age=None → STALE).

        Maliyet: canary_brain.roundtrip_cost_pct TEK KAYNAK — spread
        bookTicker'dan (taze icra fiyatının kaynağı), funding premiumIndex
        lastFundingRate'dan, tutma süresi OOS kalibrasyonundan
        (CALIBRATION_8SYM). Bileşen eksik → maliyet hesaplanamıyor → RET.

        Held risk: position_net_loss (NET semantik — brüt realized ile
        KARIŞTIRILMAZ; Aşama 5.2) + tahmini çıkış komisyonu (taker —
        ETİKETLİ tahmin). entry_comm_status etiketleri denetime taşınır
        (UNKNOWN/ESTIMATED doğrulanmış gibi DEĞERLENDİRİLMEZ).

        Korelasyon: bu dikişte None (konservatif 1.0 harcırah) — bar serisi
        korelasyon kaynağı beyin tarama katmanındadır; üretim şartı olarak
        raporlanır (eksik = harcırahın ÜSTÜ, fail-safe yön).
        """
        def _ret(reasons):
            return {"ok": False, "reasons": list(reasons), "audit": {}}

        # 0) operatör parametreleri — EN ÖNCE (canlı veri toplamadan):
        #    eksik/geçersiz konfigün ret nedeni karışMASIN (parametresiz
        #    dinamik mod equity/stop retleriyle MASKÖLENMEZ)
        bad_params = validate_params(self.sizing_params)
        if bad_params:
            return _ret(bad_params)

        # 1) stop: dinamik mod stop mesafesi OLMADAN boyutlandıramaz (H1
        #    yolu stop üretmez → RET; sabit moda sessiz dönüş YOK)
        if stop_pct is None:
            return _ret([DS_STOP_UNAVAILABLE])
        # 2) equity: AccountGate baseline (runner bağlıysa)
        gate = getattr(self.rm, "account_gate", None)
        if gate is None:
            return _ret([DS_EQUITY_UNAVAILABLE +
                         ":account_gate bağlı değil (runner)"])
        try:
            baseline = gate._baseline()
        except Exception as e:
            return _ret([f"{DS_EQUITY_UNAVAILABLE}:baseline:{type(e).__name__}"])
        t2 = getattr(baseline, "totals_v2", None)
        b3 = getattr(baseline, "balance_v3", None)
        if t2 is None or b3 is None:
            return _ret([DS_EQUITY_UNAVAILABLE +
                         ":totals_v2/balance_v3 bileşeni yok"])
        try:
            equity = (t2.totalCrossWalletBalance + t2.totalCrossUnPnl)
            avail = b3.usdt().availableBalance
        except Exception as e:
            return _ret([f"{DS_EQUITY_UNAVAILABLE}:parse:{type(e).__name__}"])
        age = gate._age_ms(baseline, now_ms)
        # 3) maliyet: spread (bookTicker) + funding (premiumIndex) + hold
        try:
            book = self.exchange.book_ticker(symbol)
            bid, ask = float(book["bidPrice"]), float(book["askPrice"])
        except Exception as e:
            return _ret([f"{DS_COSTS_UNAVAILABLE}:bookTicker:{type(e).__name__}"])
        mid = (bid + ask) / 2.0
        if not (mid > 0) or not math.isfinite(mid):
            return _ret([f"{DS_COSTS_UNAVAILABLE}:spread=geçersiz book"])
        spread_pct = (ask - bid) / mid * 100.0
        rate = None
        try:
            for row in (self.exchange.premium_index() or []):
                if row.get("symbol") == symbol:
                    rate = float(row.get("lastFundingRate"))
                    break
        except (TypeError, ValueError, ExchangeUnavailable):
            rate = None
        hold_bars = CALIBRATION_8SYM[direction]["oos_hold_bars"]
        if self.entry_source == ENTRY_SOURCE_HYP031:
            # 2026-12-25 K3 tutarlılığı: HYP-031 arm'i — sabit
            # confidence=1.0 ve holding_H (42×4h bar) tutma ufku; eski V2
            # 8-sembol kalibrasyonu bu arm'e UYGULANMAZ.
            hold_bars = _HYP031_HOLD_H / 4.0
            confidence = 1.0
        else:
            confidence = calibration_confidence(direction)
        costs = roundtrip_cost_pct(spread_pct, rate, hold_bars)
        if costs is None:
            return _ret([DS_COSTS_UNAVAILABLE +
                         ":roundtrip hesaplanamadı (spread/funding/hold)"])
        # 4) held pozisyonlar: close-out NET risk + 5.2 etiketleri
        # AŞAMA 5.4 §4: taşınan risk yalnız ANLIK zarardan hesaplanmaz —
        # stop'a kadar gerçekleşEBİLECEK zarar (koruma emrinin gerçek
        # trigger'ından stop_loss_estimate) ile anlık close-out zararının
        # EN BÜYÜĞÜ alınır. Koruma trigger'ı okunamıyorsa konservatif stop
        # bütçesi ETİKETLE kullanılır (eksik veri → risk SIFIR SAYILMAZ).
        held = []
        for pos in self.rm.open_positions():
            loss = self.rm.position_net_loss(pos, now_ms)
            if loss is None:
                return _ret([f"{DS_HELD_RISK_UNAVAILABLE}:{pos['symbol']} net zarar hesaplanamıyor (mark yok/stale)"])

            mark = self.rm._mark(pos["symbol"], now_ms) or pos["entry_px"]
            cur_notional = abs(pos["units"]) * mark
            # tahmini çıkış komisyonu — taker oranı, ETİKETLİ tahmin
            loss += cur_notional * TAKER_FEE_PCT / 100.0
            st_risk, st_note = self._held_stop_through_risk(pos)
            held.append({"symbol": pos["symbol"], "corr": None,
                         "risk_usdt": max(0.0, loss, st_risk),
                         "stop_risk_note": st_note,
                         "comm_status": (pos.get("entry_comm_status")
                                         or "UNKNOWN")})
        # 5) kanıt gücü (OOS kalibrasyon — yalnız KESİNTİ yönünde)
        # K3 (2026-12-25): confidence yukarıda arm'e göre belirlendi
        # (legacy: calibration_confidence; HYP-031: sabit 1.0).
        # 6) bracket + filtre
        brackets = (self.liq.brackets or {}).get(symbol)
        return dynamic_size(
            symbol=symbol, direction=direction, price=ref_px,
            stop_pct=stop_pct, roundtrip_cost_pct=costs,
            cost_source="TAKER_ESTIMATE", equity=equity,
            equity_age_ms=age, params=self.sizing_params,
            confidence=confidence, held_positions=held,
            available_balance=avail, brackets=brackets,
            filters=self.filters.get(symbol))

    # ---- AŞAMA 5.5: bağımsız ENTRY yetkilendirmesi (R2/R3/R4/R7) ----------

    def _entry_auth_status(self, now_ms=None):
        """GLOBAL_ENTRY_AUTHORIZED kararı — her hata OFF (fail-closed).
        Marker dosyası, DB hatası, bütünlük, instance, TTL, saat kayması
        tümü status() içinde denetlenir (canary_entry_auth)."""
        try:
            st = self.entry_auth.status(
                now_ms=now_ms if now_ms is not None else self._now(),
                process_instance=self._process_instance)
        except Exception as e:      # depo okunamadı → OFF (asla fail-open)
            return AuthStatus(False, "EA_DB_ERROR",
                              f"depo okuma hatası: {type(e).__name__}: {e}")
        if not isinstance(st, AuthStatus):
            # E2 (AŞAMA 5.5): depo beklenmedik dönüş (None vb.) → asla
            # fail-open; AttributeError yerine kontrollü OFF.
            return AuthStatus(False, "EA_DB_ERROR",
                              f"depo beklenmedik dönüş: {type(st).__name__}")
        return st

    def _live_phase_block(self, now_ms=None):
        """Canlı faz limiti denetimi (Aşama 2 madde 8, 2026-12-11).

        Operatörün yazdığı son tarih / azami yeni işlem / azami kümülatif
        net kayıp. Dönüş: None (engel yok) veya (kod, detay). Faz
        TANIMSIZSA sessiz-geçer — ANCAK grant AKTİFken tanımsızlık RED
        (P1, denetim 2026-12-11: silme/kayıp fail-open olamaz);
        tanımlıyken okuma/hesap hatası RED (fail-closed). Yalnızca YENİ
        GİRİŞİ etkiler — EXIT/REDUCE/PROTECT bağımsız (§6/§7 sözleşmesi).
        """
        try:
            lp = self.entry_auth.live_phase_status()
        except Exception as e:
            return (LP_DB_ERROR, f"faz limiti okunamadı: "
                                 f"{type(e).__name__}: {e}")
        if lp is None:
            # P1 (bağımsız kabul denetimi 2026-12-11): grant AKTİFKEN
            # limit satırı tanımsızsa bu silme/DROP/kayıp durumudur (grant
            # zinciri require_live_phase=True ile yalnız limitler VARKEN
            # grant verir) → RED. Grant YOKSA tanımsızlığın girişi zaten
            # ENTRY_AUTH katmanı engeller → sessiz-geçiş kalır.
            auth = self._entry_auth_status()
            if auth.authorized:
                return (LP_LIMITS_MISSING,
                        "grant aktif ama canlı faz limitleri TANIMSIZ — "
                        "satır silme/kayıp şüphesi (denetim P1, fail-closed)")
            return None                     # faz tanımsız → kapı sessiz
        if lp in ("DB_ERROR", "SCHEMA_INVALID"):
            return (LP_INTEGRITY_FAIL,
                    f"faz limit satırı okunamadı/doğrulanamadı ({lp})")
        now = now_ms if now_ms is not None else self._now()
        try:
            entries_used, net_loss = self.rm.phase_usage(
                lp["phase_start_ms"], now)
        except Exception as e:
            return (LP_DB_ERROR, f"faz kullanımı hesaplanamadı: "
                                 f"{type(e).__name__}: {e}")
        ok, code, detail = evaluate_live_phase(lp, now, entries_used,
                                               net_loss)
        if ok:
            return None
        return (code, detail)

    def _evaluate_state_gate_records(self, direction, now_ms):
        """R2: 4 durum kapısının KISA DEVRESİZ değerlendirilmesi (pause /
        bağımsız yetki / yön kilidi / HALT) — biri RED olsa bile TAMAMI
        değerlendirilir ve kapı vektörüne yazılır."""
        auth = self._entry_auth_status(now_ms)
        quality = self.entry_policy == cq.ENTRY_POLICY_QUALITY
        # R13 (AŞAMA 5.5): halt_state ANAHTAR YOKLUĞU normal varsayılan
        # (CANARY_ACTIVE); ama BOŞ/BOZUK DEĞER asla varsayılana
        # dönüştürülmez — 'or' kısayolu '' değerini gizlice geçerli
        # sayardı; eksiklik ile bozulma ayrık tutulur (fail-closed).
        hs = self._get_state("halt_state")
        return evaluate_state_gates(
            entry_pause_raw=self._get_state(ENTRY_PAUSE_KEY),
            auth_authorized=auth.authorized, auth_code=auth.code,
            dir_enabled_raw=self._get_state(_dir_enabled_key(direction))
            if quality else None,
            halt_state_raw=HALT_ACTIVE if hs is None else hs,
            rm_status=self.rm.status, halt_active_value=HALT_ACTIVE,
            now_ms=now_ms, read_ts_ms=now_ms,
            dir_gate_applies=quality), auth

    @staticmethod
    def _gate_vec_add(rec, gate, result, raw=None, reason=""):
        rec.setdefault("gate_vector", []).append(
            {"gate": gate, "result": result, "raw": raw, "reason": reason})

    @staticmethod
    def _gate_vec_close(rec):
        """Vektörü 7 kapıya tamamla — ulaşılamayan kapılar NOT_REACHED
        (bilgi GİZLENMEZ; NOT_REACHED kapılar ALLOW vermez)."""
        by = {g["gate"] for g in rec.get("gate_vector", [])}
        for g in (GATE_STRATEGY, GATE_RISK, GATE_FINAL):
            if g not in by:
                rec.setdefault("gate_vector", []).append(
                    {"gate": g, "result": GATE_SKIPPED,
                     "raw": None, "reason": "yukarı akış RED — ulaşılmadı"})

    def _entry_submission_guard(self, symbol, direction,
                                client_order_id=None):
        """R3/R4: ENTRY sınıfı emir için ZORUNLU geçiş — entry-gate
        flock'ı ALTINDA çağrılır (try_entry kritik bölümü). Üst katmanın
        ALLOW'una güvenilmez (TOCTOU): yetki/pause/yön/HALT burada SON KEZ
        yeniden okunur. Kilit veya okuma hatası → EntryNotAuthorized
        (emir GÖNDERİLMEZ).

        §4.5 (kalan işler): client_order_id — jetonun intent kapsamı;
        ENTRY sınıfı emirlerin client id'si zorunlu olarak taşınır ve
        v2 tf-gate jetonu BU intent'e bağlı doğrulanır.

        R3-P0 (2026-12-09): koruma sağlığı da burada SON KEZ doğrulanır —
        kritik risk koruması (rm.enforce) çalışmıyorsa/sonucu bozuksa/sağlık
        DB'den doğrulanamıyorsa yeni ENTRY emri GÖNDERİLMEZ. HALT bayrağından
        BAĞIMSIZDIR (enforce_fail_halt_enabled=0 iken de etkin); yalnız ENTRY
        sınıfını etkiler (REDUCE/PROTECT bağımsız kalır)."""
        auth = self._entry_auth_status()
        if not auth.authorized:
            self.rm._event("ENTRY_AUTH_BLOCKED",
                           f"{symbol} {auth.code}: {auth.detail}")
            raise EntryNotAuthorized(auth.code, auth.detail)
        p = parse_flag_strict(self._get_state(ENTRY_PAUSE_KEY))
        if p != FLAG_FALSE:
            raise EntryNotAuthorized("ENTRY_PAUSE",
                                     f"pause durumu {p}")
        # AŞAMA 2 madde 8 (2026-12-11): canlı faz limitleri — NİHAİ kelam.
        # Operatörün yazdığı son tarih / azami yeni işlem / azami kümülatif
        # net kayıp aşıldıysa (veya tanımlıyken okunamıyorsa) yeni ENTRY
        # emri ÇIKMAZ. Yalnız ENTRY sınıfı — açık pozisyonun ÇIKIŞ/REDUCE/
        # PROTECT akışı bağımsız kalır (§6/§7 sözleşmesi).
        lp_block = self._live_phase_block()
        if lp_block is not None:
            try:
                self.rm._event("ENTRY_LIVE_PHASE_BLOCKED",
                               f"{symbol} {lp_block[0]}: {lp_block[1]}")
            except Exception:
                pass
            raise EntryNotAuthorized(lp_block[0], lp_block[1])
        if self.entry_policy == cq.ENTRY_POLICY_QUALITY:
            d = parse_flag_strict(
                self._get_state(_dir_enabled_key(direction)))
            if d != FLAG_TRUE:
                raise EntryNotAuthorized("DIRECTION_DISABLED",
                                         f"yön kilidi {direction}: {d}")
        if self.rm.status == STATUS_HALTED or \
                self.halt_state != HALT_ACTIVE:
            raise EntryNotAuthorized("HALT",
                                     f"{self.rm.status}/{self.halt_state}")
        # BÖLÜM 2 (P0, 2026-12-10): NİHAİ delist kapısı — sembol güncel
        # keşif evreninde değilse (delist/askıda) ENTRY emri ÇIKMAZ.
        # _entry_blockers'la AYNI sözleşme; gönderim kapısına ulaşan hiçbir
        # yol (eski sinyal, bloker-atlayan yarış, gelecek kod yolu) delist
        # sembole ENTRY gönderemez. Yalnız ENTRY sınıfı — açık pozisyonun
        # ÇIKIŞ/REDUCE/PROTECT akışı bağımsız kalır.
        if symbol not in self._universe_entry_symbols:
            try:
                self.rm._event(
                    "ENTRY_UNIVERSE_BLOCKED",
                    f"{symbol} güncel keşif evreninde değil (delist/askıda)")
            except Exception:
                pass
            raise EntryNotAuthorized(
                "UNIVERSE_SYMBOL_NOT_TRADABLE",
                f"{symbol} güncel keşif evreninde değil (delist/askıda) — "
                "NİHAİ kapı (BÖLÜM 2)")
        # R3-P0: NİHAİ kelam — gönderime en yakın kontrol. Diğer kapılar
        # geçilmiş olsa bile koruma sağlığı doğrulanmadıysa emir ÇIKMAZ.
        pstate, preason = self._protection_health()
        if pstate != PROTECTION_HEALTHY:
            try:
                self.rm._event("ENTRY_PROTECTION_BLOCKED",
                               f"{symbol} {pstate}: {preason}")
            except Exception:
                pass
            raise EntryNotAuthorized(pstate, preason)
        # GÖREV 2026-12-09 (P0, Aşama 2.2/3): veri bütünlüğü latch'leri de
        # NİHAİ kontrolde (drift / feed / mutabakat / sahiplik / koruma
        # doğrulaması). _entry_blockers'la AYNI liste — gönderim kapısına
        # ulaşan hiçbir yol bu latch'leri atlamadan ENTRY gönderemez.
        # Latch okumasının kendi başarısızlığı da fail-closed (guard sözleşmesi).
        try:
            fc_reasons = self._failclosed_state_reasons()
        except Exception as e:
            raise EntryNotAuthorized(
                "STATE_READ_ERROR", f"veri bütünlüğü latch'i okunamadı: {e}")
        if fc_reasons:
            try:
                self.rm._event("ENTRY_STATE_BLOCKED",
                               f"{symbol} {' | '.join(fc_reasons)[:300]}")
            except Exception:
                pass
            raise EntryNotAuthorized(
                "DATA_INTEGRITY", " | ".join(fc_reasons)[:300])
        # AŞAMA 5 (P1) 2026-12-10 + §4.5 (kalan işler) + P0 ULTRA 2026-12-14
        # (BÖLÜM B4): beşli yön jetonu v2 — REQUIRED modda ENTRY sınıfı
        # emir, try_entry kritik bölümünde basilmiş, TAZE, YÖN+DÖNGÜ+INTENT
        # kapsamlı ve HENÜZ TÜKETİLMEMİŞ jeton ister. Jeton yok/bozuk/eski/
        # yön-döngü-intent uyuşmaz / zaten tüketilmiş → emir ÇIKMAZ. Bu,
        # gönderim kapısına ulaşan HİÇBİR yolun (eski H1-only / legacy /
        # fallback / gelecek kod yolları dahil) BEŞLİ (5m+15m+1h+4h+1d)
        # kanıtsız ENTRY gönderememesinin FİZİKSEL garantisidir (§5.5 bypass
        # yasağı + P0 ULTRA B4 merkezi son kontrol). Tüketim
        # compare-and-delete ile ATOMİKTİR: aynı jetonla ikinci ENTRY POST
        # mümkün değildir.
        if self._tf_gate_required():
            try:
                tok = self._get_state(tf_gate_token_key(symbol))
                cur_cycle = self._get_state(TF_GATE_CURRENT_CYCLE_KEY)
            except Exception as e:
                raise EntryNotAuthorized(
                    "STATE_READ_ERROR",
                    f"tf-gate jetonu/döngü durumu okunamadı: {e}")
            tok_ok, tok_reason = tf_gate_token_verdict(
                tok, direction=direction,
                client_order_id=client_order_id, now_ms=self._now(),
                current_cycle_id=cur_cycle)
            if tok_ok:
                tok_ok = self._consume_tf_gate_token(symbol, tok)
                if not tok_ok:
                    tok_reason = ("jeton zaten tüketildi (compare-and-delete "
                                  "rowcount=0) — tek kullanım sözleşmesi")
            if not tok_ok:
                try:
                    self.rm._event(
                        "ENTRY_TF_GATE_BLOCKED",
                        f"{symbol} yön {direction} cid {client_order_id!r}: "
                        f"beşli yön jetonu reddi ({tok_reason}) — "
                        f"{FIVE_TF_UNANIMOUS_BLOCK}: "
                        "5m+15m+1h+4h+1d kanıtsız ENTRY ÇIKMAZ")
                except Exception:
                    pass
                raise EntryNotAuthorized(
                    "TF_GATE",
                    f"beşli yön (5m+15m+1h+4h+1d) kanıt jetonu geçersiz "
                    f"({FIVE_TF_UNANIMOUS_BLOCK}) — {tok_reason}")

    def _submit_exchange_order(self, symbol, side, type_, *,
                               quantity=None, reduce_only=None,
                               close_position=None, client_order_id=None,
                               client_algo_id=None,
                               new_order_resp_type="RESULT",
                               trigger_price=None, working_type=None,
                               price_protect=None, intent=None):
        """R3/R4: TEK zorunlu emir gönderim kapısı.

        canary_live içindeki TÜM emir gönderimleri (giriş / çıkış / koruma)
        bu metottan geçer — exchange.new_order / new_algo_order YALNIZCA
        burada çağrılır (E6 statik allowlist). Emir sınıfı PARAMETRELERE
        göre belirlenir (çağıran etiketine güvenilmez): closePosition →
        PROTECT, reduceOnly → REDUCE, ikisi de yok → ENTRY (one-way modda
        reduce-only olmayan BUY/SELL exposure artırabilir / ters geçebilir
        — konservatif). ENTRY sınıfı yetki geçidine tabidir; PROTECT ve
        REDUCE bağımsızdır (R7 — yetki deposu, pause, TTL'e bağımlı
        DEĞİLDİR)."""
        cls = classify_order(order_type=type_, reduce_only=reduce_only,
                             close_position=close_position)
        if cls == ORDER_CLASS_ENTRY:
            # one-way: reduce-only OLMAYAN BUY→LONG / SELL→SHORT pozisyon
            # yönü kabul edilir (ters geçme = ENTRY — R4/R5)
            self._entry_submission_guard(symbol,
                                         1 if side == "BUY" else -1,
                                         client_order_id=client_order_id)
        if trigger_price is not None or close_position is not None \
                or client_algo_id is not None:
            return self.exchange.new_algo_order(
                symbol, side, type_, trigger_price,
                working_type=working_type or "MARK_PRICE",
                close_position=close_position, quantity=quantity,
                reduce_only=reduce_only, client_algo_id=client_algo_id,
                price_protect=price_protect)
        return self.exchange.new_order(
            symbol, side, type_, quantity=quantity, reduce_only=reduce_only,
            client_order_id=client_order_id,
            new_order_resp_type=new_order_resp_type)

    def _resting_entry_policy(self, now_ms=None):
        """R7: pause/revoke sonrası dolmamış exposure-artırıcı ENTRY
        emir politikası. Varsayılan YALNIZ görünür alarm; borsa iptali
        YALNIZ operatör açık bayrağıyla (live_state:
        resting_entry_cancel_enabled TAM OLARAK '1'). İptal riski
        AZALTICI olduğundan yetki GEREKTİRMEZ; partial dolan kısım
        korunur (yalnız kalan iptal edilir); koruma/TP (PROTECT) emirleri
        ASLA iptal edilmez; iptal teyidi yoksa ENTRY kapalı + alarm."""
        now = now_ms if now_ms is not None else self._now()
        auth = self._entry_auth_status(now)
        paused = parse_flag_strict(self._get_state(ENTRY_PAUSE_KEY)) \
            != FLAG_FALSE
        if auth.authorized and not paused:
            return None
        try:
            rows = self._db_execute(
                "SELECT client_id, symbol, status FROM live_orders WHERE"
                " kind='ENTRY' AND status IN ('INTENT','SUBMITTED',"
                "'UNKNOWN','PARTIALLY_FILLED')").fetchall()
        except sqlite3.Error:
            rows = []
        if not rows:
            return None
        orders = [dict(zip(("client_id", "symbol", "status"), r))
                  for r in rows]
        cancel_enabled = parse_flag_strict(
            self._get_state("resting_entry_cancel_enabled")) == FLAG_TRUE
        reason = auth.code if not auth.authorized else "ENTRY_PAUSED"
        out = {"reason": reason, "orders": orders,
               "cancel_enabled": cancel_enabled, "canceled": []}
        self.rm._event("ENTRY_RESTING_POLICY",
                       f"{len(orders)} bekleyen giriş emri — {reason} "
                       f"(iptal {'AÇIK' if cancel_enabled else
                                'KAPALI — yalnız alarm'})")
        if cancel_enabled:
            for o in orders:
                try:
                    self.exchange.cancel_order(o["symbol"],
                                               client_order_id=o["client_id"])
                    self._upsert_order(o["client_id"], "ENTRY", o["symbol"],
                                       O_CANCELED)
                    out["canceled"].append(o["client_id"])
                except (ExchangeUnavailable, UnknownResult,
                        BinanceApiError):
                    # iptal teyidi yok → ENTRY kapalı kalır + alarm (R7)
                    self.rm._event(
                        "ENTRY_RESTING_CANCEL_UNCONFIRMED",
                        f"{o['client_id']} iptal teyidi YOK — giriş kapısı"
                        " kapalı kalır")
        return out

    def try_entry(self, symbol, direction, ref_px, bar_ts, now_ms=None,
                  qv=None, signal_px=None, decision_id=None, notional=None,
                  stop_pct=None, decision_cycle_id=None,
                  decision_cutoff=None, tf_evidence=None):
        """Tam giriş zinciri (§5 adım 1-9). ref_px = İCRA ANI fiyatı
        (BLOK31: strateji yolu bookTicker ask/bid getirir; eski bar açılışı
        ASLA kullanılmaz); signal_px = sinyal barı kapanışı (sapma kaydı).
        Ret/engel her durumda kayda geçer.

        AŞAMA 5.3: stop_pct (YÜZDE-NOKTA) — dinamik boyutlama modunun stop
        mesafesi girdisi (beyin kararının sigma tabanlı stop'u). Sabit
        modda YOK SAYILIR (mevcut davranış değişmez).

        GÖREV §2 (2026-11-26): decision_id verilirse (BRAIN_PRIMARY yolu)
        idempotency çapası budur — brainsig:{decision_id} kalıcı anahtarı
        aynı beyin kararının ikinci kez emir üretmesini engeller; karar
        kimliği emir params'ına ve denetim kaydına yazılır (beyin kaydından
        execution değerlendirmesine izlenebilirlik). notional: beyin önerisi
        (suggested_notional) — SADECE politika tavanına kadar kabul edilir;
        nihai boyut _sizing (borsa filtreleri) + rm.check_order (CROSS risk
        kapısı) tarafından belirlenir (AI önerisi doğrudan emir DEĞİLDİR).

        AŞAMA 5 (P1) 2026-12-10 + P0 ULTRA 2026-12-14: decision_cycle_id/
        decision_cutoff — bu girişin karar döngüsü kimliği/kanıt toplama
        anı (strategy_tick üretir, beşli yön kapısı bu ikisi üzerinden
        değerlendirir; §5.5). tf_evidence: çağıranın (beyin/karar
        katmanı) döngü başında topladığı beşli TF kanıtı — verilmezse
        tf_evidence_provider aranır. Beşli uyumsuzluk/kanıt yokluğu →
        RET (geri alınabilir)."""
        now_ms = now_ms or self._now()
        rec = {"t": now_ms, "kind": "LIVE_ENTRY_ATTEMPT", "symbol": symbol,
               "direction": direction, "bar_ts": bar_ts, "ref_px": ref_px,
               "signal_px": signal_px, "signal_source": self.signal_source,
               # BÖLÜM F (monitor §8.2): giriş karar kaynağı etiketi —
               # entry:v2_source kontrolü arm iken bu alandan okur.
               "entry_source": self.entry_source}
        if decision_id:
            rec["decision_id"] = decision_id
        out = [rec]
        if direction == 0:
            rec["result"] = "FLAT_TARGET"
            return out
        # sinyal dedup (aynı sinyal ikinci kez işlem oluşturamaz — §7).
        # BRAIN_PRIMARY: dedup kararı decision_id üzerinden (beyin kaydına
        # birebir izlenebilir); H1 yolu kanonik sig:{symbol}:{bar_ts}.
        # AŞAMA 3 (P1) 2026-11-28: beyin yolunda tüketim YAŞAM DÖNGÜSÜLÜDÜR
        # — yalnız RESERVED-INTENT/SUBMITTED/UNKNOWN/FILLED/
        # PERMANENT_REJECT (ve tanınmayan/eski değerler) DUPLICATE sayılır;
        # RETRYABLE_BLOCK (pause/yön kilidi/T0/HALT/gate) tazelik penceresi
        # içinde yeniden değerlendirilebilir. Anahtar burada YAZILMAZ —
        # tüketim yalnız ilerleme noktalarında (INTENT/POST/kesin ret)
        # yazılır. H1 yolu DEĞİŞMEDİ (anında tüketim — kanonik davranış).
        sig_key = (f"brainsig:{decision_id}" if decision_id
                   else f"sig:{symbol}:{bar_ts}")
        with self._lock:
            if decision_id:
                if self._brain_sig_consumed(decision_id):
                    rec["result"] = "DUPLICATE_BRAIN_DECISION"
                    return out
                if not self._brain_retry_due(decision_id, now_ms):
                    rec["result"] = "BRAIN_DECISION_RETRY_WAIT"
                    return out
            else:
                if self._get_state(sig_key) is not None:
                    rec["result"] = "DUPLICATE_SIGNAL"
                    return out
                self._set_state(sig_key, str(direction))
        # AŞAMA 5.5 (R2): 4 durum kapısı (pause / BAĞIMSIZ YETKİ / yön
        # kilidi / HALT) KISA DEVRESİZ değerlendirilir — biri RED olsa
        # bile TAMAMI vektöre yazılır. Strateji kapıları da (salt-okunur)
        # HER durumda değerlendirilir: ret kararında operatör TÜM engelleri
        # (eski _entry_blockers listesi + yeni kapı nedenleri) tek görünümde
        # görür — bilgi gizleme YOK. Yetki kapısı pozitif izindir: grant
        # yoksa/TTL dolduysa/instance uyuşmazsa giriş RED (durum
        # değişebilir → geri alınabilir engel).
        gate_dec, _auth = self._evaluate_state_gate_records(direction,
                                                            now_ms)
        rec["gate_vector"] = gate_dec.vector()
        blockers = self._entry_blockers(symbol, direction, bar_ts, now_ms)
        # R2: strateji kapısı vektöre yazılır (RED olsa bile sonraki
        # aşamalar NOT_REACHED olarak GÖRÜNÜR kalır)
        self._gate_vec_add(rec, GATE_STRATEGY,
                           GATE_RED if blockers else GATE_PASS,
                           raw=list(blockers)[:8],
                           reason=" | ".join(blockers)[:200])
        if not gate_dec.allowed:
            if not self._brain_retryable_block(decision_id, now_ms):
                # eşzamanlı ikinci değerlendirme: karar bu arada ilerleme
                # noktasına ulaşmış (INTENT/POST/kesin ret) — bloker
                # listesindekiler kararın KENDİ ilerlemesiydi
                self._gate_vec_close(rec)
                rec["result"] = "DUPLICATE_BRAIN_DECISION"
                self._log("live_orders.jsonl", rec)
                return out
            self._gate_vec_close(rec)
            rec["result"] = "BLOCKED"
            rec["blockers"] = gate_dec.reasons() + blockers
            self._log("live_orders.jsonl", rec)
            self.rm._event("ENTRY_BLOCKED",
                           f"{symbol} {' | '.join(rec['blockers'])[:300]}")
            self.entry_auth.audit_decision(
                allowed=False, gate_vector=rec["gate_vector"],
                symbol=symbol, direction=direction, now_ms=now_ms)
            return out
        if blockers:
            # AŞAMA 3: _entry_blockers engelleri geri alınabilir (pause/
            # yön kilidi/T0/HALT/sahiplik/mutabakat) → karar tüketilMEZ.
            # 2026-12-11: yazım _brain_retryable_block üzerinden —
            # eşzamanlı ikinci değerlendirme burada kazananın INTENT
            # satırını bloker olarak GÖREBİLİR (bekleyen giriş emri /
            # açık pozisyon); bu durumda karar DUPLICATE etiketlenir ve
            # kazananın rezervasyonu EZİLMEZ (yarış kapanışı)
            if not self._brain_retryable_block(decision_id, now_ms):
                rec["result"] = "DUPLICATE_BRAIN_DECISION"
                self._log("live_orders.jsonl", rec)
                return out
            rec["result"] = "BLOCKED"
            rec["blockers"] = blockers
            self._log("live_orders.jsonl", rec)
            self.rm._event("ENTRY_BLOCKED",
                           f"{symbol} {' | '.join(blockers)[:300]}")
            return out
        # AŞAMA 5 (P1) 2026-12-10 + P0 ULTRA 2026-12-14 (BÖLÜM B):
        # 5m+15m+1h+4h+1d BEŞLİ ORTAK YÖN KAPISI.
        # REQUIRED modda kanıt (çağırandan VEYA sağlayıcıdan) değerlendirilir;
        # uyumsuzluk/eksik/stale/bozuk → RET (geri alınabilir — sonraki
        # döngüde yeni kanıtla yeniden değerlendirilir). Karar kaydı tam TF
        # kanıtını taşır (§5.5 denetim izi); NİHAİ kapı kritik bölümde
        # AYNI kanıt üzerinde yeniden değerlendirir (kanıt karar döngüsünün
        # kesitidir — yeniden FETCH edilmez, TOCTOU kapalı) + jeton yazar
        # (_entry_submission_guard).
        tf_ev = tf_evidence
        if tf_ev is None and self._tf_gate_required() and \
                self.tf_evidence_provider is not None:
            try:
                tf_ev = self.tf_evidence_provider(
                    symbol, direction, now_ms, decision_cycle_id,
                    decision_cutoff)
            except Exception as e:
                try:
                    self.rm._event(
                        "TF_GATE_PROVIDER_ERROR",
                        f"{symbol} {type(e).__name__}: {e}"[:300]
                        + " — kanıt alınamadı, fail-closed RET")
                except Exception:
                    pass
                tf_ev = None
        if tf_ev is None and self._tf_gate_required() and \
                self.tf_evidence_provider is not None and \
                tf_evidence is None:
            # sağlayıcı çağrıldı ama kanıt ÜRETİLEMEDİ (seri reddi/veri
            # yok) — sessiz fail YOK: kalıcı olay (§4.2 görünürlük)
            try:
                detail = getattr(self.tf_evidence_provider,
                                 "last_error", None) or "kanıt yok"
                self.rm._event(
                    "TF_GATE_PROVIDER_ERROR",
                    f"{symbol} sağlayıcı kanıt ÜRETEMEDİ: "
                    f"{str(detail)[:280]} — fail-closed RET")
            except Exception:
                pass
        tf_verdict = self._tf_gate_verdict(
            symbol, direction, now_ms, decision_cycle_id, decision_cutoff,
            evidence=tf_ev)
        if tf_verdict is not None:
            rec["tf_gate"] = {
                "ok": tf_verdict["ok"],
                "verdict": tf_verdict.get("verdict"),
                "reasons": tf_verdict["reasons"],
                "reason_codes": tf_verdict.get("reason_codes") or [],
                "audit": tf_verdict["audit"]}
            if not tf_verdict["ok"]:
                if not self._brain_retryable_block(decision_id, now_ms):
                    rec["result"] = "DUPLICATE_BRAIN_DECISION"
                    self._log("live_orders.jsonl", rec)
                    return out
                rec["result"] = "BLOCKED"
                rec["blockers"] = tf_verdict["reasons"]
                self._log("live_orders.jsonl", rec)
                self.rm._event(
                    "ENTRY_BLOCKED",
                    f"{symbol} {verdict_block_summary(tf_verdict)[:300]}")
                return out
        # BRAIN_PRIMARY: beyin önerilen notional yalnız politika tavanına
        # KADAR kabul edilir (AI önerisi doğrudan emir haline GETİRİLMEZ —
        # görev §2); hiçbir durumda operatör 100 USDT hard cap'ini aşamaz.
        # H1 yolu ve önerisiz beyin kaydı kanonik politika boyutunu kullanır.
        target_notional = CANARY_NOTIONAL * (1 - ENTRY_SIZE_BUFFER)
        # AŞAMA 5.4: dinamik modda sizing'in stop sözleşmesi İCRA stop'una
        # bağlanır — emir params'ı pozisyon-başı net stop-risk bütçesini
        # (effective_risk_usdt; MAX_POSITION_NET_LOSS üst sınırıyla) taşır,
        # _on_entry_filled bunu positions.stop_risk_usdt'ye yazar,
        # _place_protection koruma bütçesi BU değer olur (tek sözleşme —
        # teorik sizing riski = fiili koruma riski). FIXED modda None →
        # koruma −5 USDT bütçe sözleşmesi (önceki davranış birebir).
        dyn_stop_risk = None
        # AŞAMA 5.3 (2026-12-04): operatör sizing_mode=DYNAMIC_RISK onayıyla
        # equity-risk tabanlı dinamik boyutlama. Beyin önerisi ve sabit
        # politika boyutu bu modda YOK SAYILIR — motor çıktısı TEK yetkili
        # (yine _sizing filtreleri + rm.check_order hard limitlerinden
        # geçer). Motor ret → giriş ENGELLENİR (sabit boyuta sessiz dönüş
        # YOKTUR — fail-closed); veri geçiciliği kaynaklı retler geri
        # alınabilir (tazelik penceresi içinde yeniden değerlendirilir).
        if self._sizing_mode() == SIZING_MODE_DYNAMIC:
            dyn = self._dynamic_sizing(symbol, direction, ref_px, now_ms,
                                       stop_pct=stop_pct)
            rec["dynamic_sizing"] = {
                k: dyn.get(k) for k in ("ok", "reasons", "capped_by")}
            if not dyn.get("ok"):
                retryable = any(r.startswith(DS_RETRYABLE_CODES)
                                for r in dyn.get("reasons") or [])
                if retryable:
                    if not self._brain_retryable_block(decision_id,
                                                       now_ms):
                        rec["result"] = "DUPLICATE_BRAIN_DECISION"
                        self._log("live_orders.jsonl", rec)
                        return out
                else:
                    self._brain_sig_write(decision_id,
                                          BD_PERMANENT_REJECT, now_ms)
                rec["result"] = "BLOCKED"
                rec["blockers"] = list(dyn.get("reasons") or [])
                self._log("live_orders.jsonl", rec)
                self.rm._event(
                    "ENTRY_BLOCKED",
                    f"{symbol} dinamik boyutlama red: "
                    f"{' | '.join(rec['blockers'])[:300]}")
                return out
            # AŞAMA 5.4 §3: stop uygulanabilirlik ÖN KONTROLÜ — hesaplanan
            # sigma stop mesafesi güncel mark'ın yanlış tarafına düşüyorsa
            # koruma stop'u yerleştirilemez (-2021) → pozisyon AÇMA kararı
            # ENGELLENİR (fill-sonrası acil çıkış maliyetinden önce). Mark
            # okunamıyorsa yerleşim anındaki borsa reddi fail-closed yolu
            # korunur (mevcut sözleşme).
            pre = self._stop_precheck(symbol, direction, ref_px, stop_pct,
                                      now_ms)
            if pre:
                # piyasa koşulu kaynaklı → geri alınabilir engel (tazelik
                # penceresi içinde yeniden değerlendirilir)
                if not self._brain_retryable_block(decision_id, now_ms):
                    rec["result"] = "DUPLICATE_BRAIN_DECISION"
                    self._log("live_orders.jsonl", rec)
                    return out
                rec["result"] = "BLOCKED"
                rec["blockers"] = [pre]
                self._log("live_orders.jsonl", rec)
                self.rm._event("ENTRY_BLOCKED", f"{symbol} {pre}")
                return out
            target_notional = dyn["notional"]
            _er = dyn.get("effective_risk_usdt")
            if (_er is not None and isinstance(_er, (int, float))
                    and math.isfinite(_er) and _er > 0):
                # hard sınır: koruma icrası MAX_POSITION_NET_LOSS'u aşamaz
                # (motor da risk_final'i aynı tavana kısıt — çift güvence)
                dyn_stop_risk = min(float(_er), MAX_POSITION_NET_LOSS)
            rec["dynamic_sizing"]["effective_risk_usdt"] = _er
        elif notional is not None:
            # AŞAMA 5 (S5-A) 2026-11-28: NaN `<= 0` karşılaştırması False
            # üretir — sessizce min(nan, tavan)=nan boyutlamaya düşer ve
            # _sizing "nan" qty üretirdi; ±Infinity de öneri olarak
            # anlamsızdır. Sonlu VE pozitif değilse red.
            if not (notional > 0) or not math.isfinite(notional):
                # AŞAMA 3: kayıt sabit bir bozukluk → kalıcı ret
                self._brain_sig_write(decision_id, BD_PERMANENT_REJECT)
                rec["result"] = "BLOCKED"
                rec["blockers"] = [f"BRAIN_SIZING_INVALID:notional="
                                   f"{notional}"]
                self._log("live_orders.jsonl", rec)
                self.rm._event("ENTRY_BLOCKED",
                               f"{symbol} beyin notional gecersiz ({notional})")
                return out
            target_notional = min(float(notional), target_notional)
        qty_str, err = self._sizing(symbol, ref_px, target_notional)
        if err:
            # AŞAMA 3: borsa filtresi kaynaklı hata sembol için kararlıdır
            # → kalıcı ret (tazelik penceresi içinde düzelmez)
            self._brain_sig_write(decision_id, BD_PERMANENT_REJECT)
            rec["result"] = "BLOCKED"
            rec["blockers"] = [err]
            self._log("live_orders.jsonl", rec)
            self.rm._event("ENTRY_BLOCKED", f"{symbol} {err}")
            return out
        qty = float(qty_str)
        rec["qty"] = qty_str
        rec["notional"] = round(qty * ref_px, 6)
        with self._entry_lock:
            # AŞAMA 3 (P1): yapısal yarış kapanışı — tüketim artık ilerleme
            # noktasında yazıldığından, aynı karar için eşzamanlı ikinci
            # değerlendirme burada (tek giriş kilidi altında) son kez
            # kontrol edilir: bu noktaya kadar başkası RESERVED-INTENT+
            # yazdıysa ikinci POST ASLA gönderilmez.
            if decision_id and self._brain_sig_consumed(decision_id):
                rec["result"] = "DUPLICATE_BRAIN_DECISION"
                self._log("live_orders.jsonl", rec)
                return out
            # BLOK30 §4: ortak giriş kapısı (flock) — operatör CLI'si ile
            # aynı kilidi paylaşır. INTENT kaydı + new_order() + sonuç
            # yazımı bu kritik bölümün İÇİNDE tamamlanır; kapı ALTINDA
            # PAUSE/HALT durumu SON KEZ yeniden okunur (kontrol ile emir
            # arasındaki yarış penceresi kapalı). Kilit alınamazsa emir
            # GÖNDERİLMEZ (fail-closed).
            try:
                with entry_gate(self.db_path, timeout_s=30.0):
                    gate_blockers = self._final_entry_gate(
                        direction, symbol=symbol, tf_evidence=tf_ev,
                        decision_cycle_id=decision_cycle_id,
                        decision_cutoff=decision_cutoff, now_ms=now_ms)
                    self._gate_vec_add(rec, GATE_FINAL,
                                       GATE_RED if gate_blockers
                                       else GATE_PASS,
                                       raw=list(gate_blockers),
                                       reason=" | ".join(
                                           gate_blockers)[:200])
                    if gate_blockers:
                        # AŞAMA 3: kapı altı yeniden okuma (pause/HALT/yön)
                        # → geri alınabilir engel, tüketilMEZ.
                        # 2026-12-11: flock ALTINDAYIZ — eşzamanlı ilerleme
                        # yazımı da flock altında olduğundan buradaki
                        # tüketim kontrolü atomiktir; üstteki entry_lock
                        # kontrolünden sonra başka SÜREÇ kararın ilerlemesini
                        # tamamlayıp bırakmış olabilir (rezervasyon EZİLEMEZ)
                        if decision_id and \
                                self._brain_sig_consumed(decision_id):
                            rec["result"] = "DUPLICATE_BRAIN_DECISION"
                            self._log("live_orders.jsonl", rec)
                            return out
                        self._brain_sig_write(decision_id,
                                              BD_RETRYABLE_BLOCK, now_ms)
                        rec["result"] = "BLOCKED"
                        rec["blockers"] = gate_blockers
                        self._log("live_orders.jsonl", rec)
                        self.rm._event(
                            "ENTRY_BLOCKED",
                            f"{symbol} {' | '.join(gate_blockers)[:300]}")
                        return out
                    # AŞAMA 5 (P1) + §4.5: v2 beşli yön jetonu AŞAĞIDA,
                    # intent client id sahiplenildikten SONRA basilir
                    # (eski konum risk kapısı reddinde YETKİ BIRAKIYORDU —
                    # jeton intent'e bağlı DEĞİLDİ ve tüketilmiyordu).
                    try:
                        # atomik risk kapısı (canary_risk kural 10)
                        self.rm.check_order(symbol, direction,
                                            qty * ref_px, now_ms)
                        self._gate_vec_add(rec, GATE_RISK, GATE_PASS,
                                           raw=f"notional="
                                               f"{qty * ref_px:.2f}")
                    except OrderRejected as e:
                        self._gate_vec_add(rec, GATE_RISK, GATE_RED,
                                           raw=str(e)[:200],
                                           reason=str(e)[:200])
                        # AŞAMA 3: risk kapısı kesin retti → kalıcı ret
                        self._brain_sig_write(decision_id,
                                              BD_PERMANENT_REJECT)
                        rec["result"] = f"REJECTED: {e}"
                        self._log("live_orders.jsonl", rec)
                        return out
                    # intent KAYIT ÖNCESİ (idempotency anchor — §2.3)
                    seq = self._db_fetchone(
                        "SELECT COUNT(*)+1 FROM live_orders "
                        "WHERE kind='ENTRY'")[0]
                    cid = f"{CLIENT_PREFIX}E{seq}"
                    _eparams = {"side": "BUY" if direction > 0 else "SELL",
                                "quantity": qty_str,
                                "type": "MARKET",
                                "decision_id": decision_id,
                                "signal_source": self.signal_source}
                    if dyn_stop_risk is not None:
                        # AŞAMA 5.4: stop sözleşmesi bütçesi emir kaydıyla
                        # taşınır → fill sonrası positions.stop_risk_usdt
                        # (_on_entry_filled). FIXED modda alan YOKTUR.
                        _eparams["stop_risk_usdt"] = dyn_stop_risk
                    self._upsert_order(cid, "ENTRY", symbol, O_INTENT,
                                       params=_eparams)
                    # AŞAMA 3: INTENT deftere yazıldı → karar KALICI olarak
                    # ayrıldı (cid sahiplendi; mükerrer POST önlenir)
                    self._brain_sig_write(decision_id, BD_RESERVED_INTENT)
                    # §4.5 (kalan işler): v2 beşli yön jetonu — intent
                    # sahiplenildikten HEMEN SONRA, gönderimden HEMEN ÖNCE
                    # basilir (arada yalnızca gönderim kapısı var). Jeton
                    # yön+döngü+cutoff+mint+BU cid'ye bağlı; guard
                    # doğrulayıp ATOMİK tüketir. Yetki geçidi reddederse
                    # (aşağıdaki except) jeton geri silinir — kalıcı yetki
                    # BIRAKMAZ.
                    if self._tf_gate_required():
                        # 2026-12-15 düzeltmesi: mint damgası GERÇEK mint
                        # anıdır — try_entry'e taşınan now_ms strateji
                        # döngüsünün BAŞINDA yakalanır; 140 adaylı deneysel
                        # döngülerde sıralı değerlendirme (5TF kanıtı,
                        # fiyat, hesap kapıları, -1003 geri çekilmeleri)
                        # o damgayı TTL'in (120s) ötesinde bayatlatıyordu
                        # → jeton "yaşlı doğuyordu" (cycle 111: 39/40 BLOCK
                        # "TTL aşımı 160244 ms"). Bağlar (yön+döngü+cutoff+
                        # intent) ve cutoff-yaş bütçesi (600s, döngü başından)
                        # DEĞİŞMEDİ; yalnızca minted_ms artık mint anı.
                        self._mint_tf_gate_token(
                            symbol, direction, decision_cycle_id,
                            decision_cutoff, cid, self._now())
                    try:
                        # AŞAMA 5.5 (R3/R4): TEK zorunlu gönderim kapısı —
                        # ENTRY sınıfı burada yetki/pause/yön/HALT'ı SON
                        # KEZ doğrular (flock altında; TOCTOU kapalı)
                        resp = self._submit_exchange_order(
                            symbol, "BUY" if direction > 0 else "SELL",
                            "MARKET", quantity=qty_str,
                            client_order_id=cid, intent="ENTRY")
                    except EntryNotAuthorized as e:
                        # R3: geçiş RED → rezervasyon GERİ ALINIR (INTENT
                        # satırı REJECTED; pending taramasına girmez)
                        # §4.5: jeton guard tarafından tüketilmemiş olabilir
                        # (reddin nedeni jetonun kendisiyse) → kalıntı yetki
                        # BIRAKMAZ; silme hatası TT'L sınırlıdır (cid de
                        # REJECTED olur — intent sahipliği kapanır).
                        if self._tf_gate_required():
                            try:
                                self._set_state(tf_gate_token_key(symbol), "")
                            except Exception:
                                pass
                        self._upsert_order(
                            cid, "ENTRY", symbol, O_REJECTED,
                            result={"code": "ENTRY_NOT_AUTHORIZED",
                                    "msg": f"{e.code}: {e.detail}"[:250]})
                        self._brain_sig_write(decision_id,
                                              BD_RETRYABLE_BLOCK, now_ms)
                        rec["result"] = f"BLOCKED (yetki geçidi: {e.code})"
                        rec["blockers"] = [f"ENTRY_AUTH:{e.code}:"
                                           f"{e.detail}"[:200]]
                        self._log("live_orders.jsonl", rec)
                        self.rm._event("ENTRY_BLOCKED",
                                       f"{symbol} yetki geçidi RED: "
                                       f"{e.code} {e.detail}"[:300])
                        self.entry_auth.audit_decision(
                            allowed=False, gate_vector=rec["gate_vector"],
                            symbol=symbol, direction=direction,
                            now_ms=now_ms)
                        return out
                    except UnknownResult as e:
                        self._upsert_order(cid, "ENTRY", symbol, O_UNKNOWN,
                                           result={"error": str(e)})
                        # AŞAMA 3: belirsiz POST → tüketildi (çözümleme
                        # defterden; yeniden POST YOK — Aşama 1 sözleşmesi)
                        self._brain_sig_write(decision_id, BD_UNKNOWN)
                        rec["result"] = "ENTRY_UNKNOWN (client id ile " \
                                        "çözülecek)"
                        self._log("live_orders.jsonl", rec)
                        return out
                    except BinanceApiError as e:
                        self._upsert_order(cid, "ENTRY", symbol, O_REJECTED,
                                           result={"code": e.code,
                                                   "msg": e.msg})
                        # AŞAMA 3: borsa kesin reddi → kalıcı ret
                        self._brain_sig_write(decision_id,
                                              BD_PERMANENT_REJECT)
                        rec["result"] = f"REJECTED: {e}"
                        self._log("live_orders.jsonl", rec)
                        return out
                    # AŞAMA 1 (P0) 2026-11-28: "NEW" yazılabilir durumdu ama
                    # hiçbir çözümleme taraması NEW seçmiyordu (emir sonsuza
                    # dek izlenmezdi) → SUBMITTED'a normalleştir; ham yanıt
                    # result alanında korunur.
                    st = resp.get("status", O_SUBMITTED)
                    if st == "NEW":
                        st = O_SUBMITTED
                    self._upsert_order(cid, "ENTRY", symbol, st,
                                       exchange_id=str(resp.get("orderId")),
                                       result=resp)
                    # AŞAMA 3: POST başarılı → karar tüketildi (SUBMITTED;
                    # anında dolduysa _on_entry_filled FILLED'a yazar)
                    self._brain_sig_write(decision_id, BD_SUBMITTED)
                    self.entry_auth.audit_decision(
                        allowed=True, gate_vector=rec["gate_vector"],
                        symbol=symbol, direction=direction, now_ms=now_ms)
                    rec["entry_client_id"] = cid
                    if resp.get("status") == O_FILLED:
                        rec.update(self._on_entry_filled(cid, resp, symbol,
                                                         direction, now_ms))
                    else:
                        rec["result"] = f"entry status {resp.get('status')} " \
                                        "— risk döngüsü izleyecek"
            except EntryGateBusy as e:
                # AŞAMA 3: kapı meşgul → geçici engel, tüketilMEZ.
                # 2026-12-11: kilidi tutan süreç bu kararın ilerlemesini
                # (INTENT + BD_RESERVED_INTENT) YAZIYOR olabilir — blind
                # RETRYABLE yazımı o rezervasyonu EZERDİ. Yazım atlanır
                # (fail-closed: durum değişmez, karar sonraki döngüde
                # yeniden değerlendirilir; throttle feda edilir, güvenlik
                # korunur).
                if decision_id:
                    try:
                        self.rm._event(
                            "BRAIN_SIG_WRITE_SKIPPED",
                            f"{decision_id} RETRYABLE_BLOCK yazımı atlandı "
                            f"(entry-gate kilidi meşgul) — karar durumu "
                            "değişmedi, sonraki döngüde yeniden "
                            "değerlendirilir")
                    except Exception:
                        pass
                rec["result"] = "BLOCKED"
                rec["blockers"] = [f"entry-gate kilidi meşgul ({e})"]
                self._log("live_orders.jsonl", rec)
                return out
        self._log("live_orders.jsonl", rec)
        return out

    def _final_entry_gate(self, direction=0, symbol=None, tf_evidence=None,
                          decision_cycle_id=None, decision_cutoff=None,
                          now_ms=None):
        """Kapı kilidi ALTINDA son kabul kontrolü (BLOK30 §4). PAUSE durumu
        bu sürecin DB bağlantısından YENİDEN okunur — erken _entry_blockers
        kontrolünden sonra değişmiş olabilir. HALT da yeniden doğrulanır.
        BLOK32 görev-2: yön canlı giriş izni de burada YENİDEN okunur
        (sinyal değerlendirmesi ile emir arasındaki yarış penceresi kapalı).

        GÖREV 2026-12-01 (+2026-12-02 düzeltme: sınır 2): OPERASYONEL pozisyon
        kilidinin NİHAİ zorlayıcı kontrolü BURADADIR — entry-gate flock'u +
        _entry_lock altında, INTENT yazımından hemen önce. Böylece (a)
        eşzamanlı ikinci thread aynı süreçte, (b) ikinci SÜREÇ (flock
        cross-process) slotu aynı anda boş GÖREMEZ: kontrol → INTENT yazımı →
        commit → POST sırasının tamamı aynı kritik bölümde; INTENT satırı
        commit edilir edilmez diğer her girişin slot sorgusu onu görür
        (SQLite WAL, bağlantı başına yeni okuma transaction'ı). Rezervasyon
        = commit edilmiş ENTRY INTENT satırı (tek doğruluk kaynağı; ayrı
        rezervasyon tablosu/satırı YOK — kopamaz). Boş liste = geçer.

        AŞAMA 5.5 (R6/R13): bağımsız ENTRY yetkisi de burada YENİDEN
        okunur; PAUSE katı parser ile (bilinmeyen değer RED — R13).

        R3-P0 (2026-12-09): koruma sağlığı da flock altında YENİDEN
        okunur — HALT bayrağından bağımsız fail-closed giriş engeli.

        AŞAMA 5 (P1) 2026-12-10 + P0 ULTRA 2026-12-14 (BÖLÜM B4):
        5m+15m+1h+4h+1d beşli yön kanıtı da burada YENİDEN
        değerlendirilir (saf fonksiyon — ağ YOK; kanıt karar
        döngüsünün kesiti olduğundan yeniden FETCH edilmez, aynı kanıt
        üzerindeki değerlendirme TOCTOU kapalı olacak şekilde tekrar
        çalışır). REQUIRED modda beşli uyumsuzluk → ret; geçerse jeton
        try_entry kritik bölümünde yazılır.
        """
        reasons = []
        pstate, preason = self._protection_health()
        if pstate != PROTECTION_HEALTHY:
            reasons.append(f"{pstate} ({preason}) — koruma sağlığı "
                           "doğrulanmış değil, yeni giriş fail-closed "
                           "(R3-P0)")
        p = parse_flag_strict(self._get_state(ENTRY_PAUSE_KEY))
        if p == FLAG_TRUE:
            reasons.append("ENTRY_PAUSED (operatör giriş duraklatması)")
        elif p == FLAG_UNKNOWN:
            reasons.append("ENTRY_PAUSED (değer BİLİNMEYOR — RED)")
        if self.rm.status == STATUS_HALTED or \
                self.halt_state != HALT_ACTIVE:
            reasons.append(f"HALT ({self.rm.status}/{self.halt_state})")
        if direction != 0 and not self._dir_enabled(direction):
            reasons.append(
                f"{_direction_disabled_label(direction)} "
                f"(yön kilidi: {direction} canlı girişe KAPALI — "
                "dir_enabled_* anahtarı '1' değil, fail-closed)")
        occ, slot_detail = self._operational_entry_slots()
        if occ >= self.operational_max_positions:
            reasons.append(self._operational_cap_reason(occ, slot_detail))
        auth = self._entry_auth_status()
        if not auth.authorized:
            reasons.append(f"ENTRY_AUTH ({auth.code}: {auth.detail}) — "
                           "bağımsız giriş yetkisi YOK")
        # AŞAMA 5 (P1) + P0 ULTRA: beşli yön yeniden değerlendirmesi
        # (kapı altı).
        if self._tf_gate_required():
            tfv = evaluate_unanimous_direction(
                evidence_by_tf=tf_evidence, symbol=symbol or "",
                direction=direction,
                now_ms=now_ms if now_ms is not None else self._now(),
                decision_cycle_id=decision_cycle_id,
                decision_cutoff=decision_cutoff)
            if not tfv["ok"]:
                reasons.append(
                    f"TF_GATE ({verdict_block_summary(tfv)})")
        return reasons

    # ---- fill doğrulama (GÖREV 2026-11-27 kusur 1 — ENA vakası) -----------
    def _fill_provenance_ok(self, cid, symbol, resp):
        """Fill sahiplik kanıtı: yanıt gerçekten BİZİM emrimize mi ait?
        clientOrderId + symbol + side (defter params'ından) BİRLİKTE ve
        HAZIR OLARAK doğrulanır — yalnız C281 öneki KANIT DEĞİLDİR.
        Bağımsız inceleme M-1: alan YOKSA da kanıt YOKTUR (fail-closed;
        'yoksa atla' DEĞİL). Uyuşmazlık/eksik → alarm (risk event) +
        False; pozisyon ASLA benimsenmez."""
        params = {}
        o = self._order_row(cid)
        if o is not None:
            try:
                params = json.loads(o.get("params") or "{}")
            except (TypeError, ValueError):
                params = {}
        problems = []
        if resp.get("clientOrderId") != cid:
            problems.append(f"clientOrderId {resp.get('clientOrderId')!r} "
                            f"!= {cid!r}")
        if resp.get("symbol") != symbol:
            problems.append(f"symbol {resp.get('symbol')!r} != {symbol!r}")
        expected_side = params.get("side")
        if expected_side not in ("BUY", "SELL"):
            problems.append(f"defter params side geçersiz/eksik: "
                            f"{expected_side!r}")
        elif resp.get("side") != expected_side:
            problems.append(f"side {resp.get('side')!r} != {expected_side!r}")
        if problems:
            self._log("live_orders.jsonl",
                      {"t": self._now(), "kind": "FILL_PROVENANCE_MISMATCH",
                       "client_id": cid, "symbol": symbol,
                       "problems": problems})
            self.rm._event("FILL_PROVENANCE_MISMATCH",
                           f"{cid} {symbol}: " + "; ".join(problems)
                           + " — sahiplik KANITLANAMADI, pozisyon benimsenmedi")
            return False
        return True

    def _confirm_fill_from_exchange(self, cid, symbol):
        """POST yanıtı fill alanlarını (executedQty/avgPrice) taşımıyorsa
        emri SALT-OKUNUR sorgula (origClientOrderId). ASLA yeniden POST
        edilmez (§2.3). Sahiplik kanıtlanamazsa/sorgu başarısızsa None
        döner — çağıran deftere YAZMAZ, emir çözümleme döngüsüne kalır."""
        try:
            resp = self.exchange.query_order(symbol, client_order_id=cid)
        except (ExchangeUnavailable, BinanceApiError) as e:
            self._log("live_orders.jsonl",
                      {"t": self._now(), "kind": "FILL_CONFIRM_QUERY_FAILED",
                       "client_id": cid, "symbol": symbol,
                       "error": f"{type(e).__name__}: {e}"})
            return None
        if not self._fill_provenance_ok(cid, symbol, resp):
            return None
        # AŞAMA 1 (P0): EXPIRED_IN_MATCH (IOC kalıntısı) de fill taşıyan
        # terminal durumdur — sette YOKTU (fill kaybı).
        if resp.get("status") not in (O_FILLED, O_PARTIAL, "EXPIRED",
                                      "EXPIRED_IN_MATCH", O_CANCELED):
            return None                     # hâlâ çalışıyor / hiç dolmadı
        qty = float(resp.get("executedQty") or 0)
        avg = float(resp.get("avgPrice") or 0)
        if avg <= 0 < qty:
            # avgPrice yoksa cumQuote'tan türet (tek kaynak: borsa yanıtı)
            cum = float(resp.get("cumQuote") or 0)
            if cum > 0:
                avg = cum / qty
                resp = dict(resp, avgPrice=str(avg))
        if qty <= 0 or avg <= 0:
            return None
        return resp

    # ---- AŞAMA 5.2 (GÖREV 8 P0 2026-12-02'den taşındı): giriş komisyonu
    # muhasebesi --------------------------------------------------------------

    def _exit_comm_from_response(self, resp, notional, cid, symbol):
        """Çıkış komisyonu — AŞAMA 5.2 (GÖREV 8 P0'dan bağımsız bulgu):
        newOrderRespType=RESULT yanıtı fills[]/commission TAŞIMAZ →
        _resolve_unexpected_flat'in exit_cid dalı eski kodda
        `float(r.get("commission") or sum(fills) or 0)` ile 0.0 üretiyordu
        (komisyon KAYBI — pozisyon zararı alkalanırdı). Entry tarafındaki
        _entry_comm_from_response ile simetrik sözleşme (0 YASAK):
        gerçek değer yanıtTA varsa o; yoksa muhafazakâr taker tahmini.
        exit_comm için ayrı durum defteri (exit_comm_status) YOK — tahmin
        kalıcıdır ve EXIT_COMM_ESTIMATED olayıyla görünür; şema kararı
        operatöre raporlandı."""
        try:
            c = float(resp.get("commission") or 0)
        except (TypeError, ValueError):
            c = 0.0
        if c > 0:
            return c
        total = 0.0
        for f in (resp.get("fills") or []):
            if not isinstance(f, dict):
                continue
            try:
                total += float(f.get("commission") or 0)
            except (TypeError, ValueError):
                pass
        if total > 0:
            return total
        est = notional * TAKER_FEE_PCT / 100.0
        self.rm._event(
            "EXIT_COMM_ESTIMATED",
            f"{cid} {symbol}: çıkış yanıtı fills[]/commission taşımıyor "
            "(newOrderRespType=RESULT) → komisyon muhafazakâr taker "
            f"tahminiyle yazıldı ({est:.6f} = {TAKER_FEE_PCT}%×"
            f"{notional:.4f}); 0 YAZILMADI")
        return est

    def _entry_comm_from_response(self, resp, notional, cid, symbol):
        """Giriş komisyonu + KAYNAK etiketi. Kök neden (Aşama 5.2 kanıtı —
        üretim 4 pozisyon): canary_exchange.new_order
        newOrderRespType=RESULT ile gönderir → Binance POST yanıtı fills[]
        TAŞIMAZ → eski kod sum([]) = 0.0 yazıyordu ve pozisyon zararı
        gerçek komisyon kadar ALKALANIYORDU.

        Yeni sözleşme (0 YASAK):
          - fills[] mevcut + tamamı USDT + orderId biliniyor → GERÇEK
            toplam, CONFIRMED; her fill entry_fills defterine
            (order_id, trade_id) kimliğiyle idempotent yazılır;
          - fills[] yok VEYA USDT dışı komisyon varlığı → muhafazakâr
            taker tahmini (TAKER_FEE_PCT × notional — kalibrasyonla aynı
            varsayım), UNKNOWN. USDT dışı varlık OTOMATİK çevrilMEZ (kur
            verisi yok — tahmin kalır, etiket kaynağı gösterir).
          Doğrulama: _confirm_entry_commission (risk döngüsü, salt-okunur
          userTrades orderId eşleşmesi).
        Dönüş: (comm, status)."""
        fills = [f for f in (resp.get("fills") or []) if isinstance(f, dict)]
        order_id = resp.get("orderId")
        if fills and order_id is not None:
            non_usdt = [f for f in fills
                        if (f.get("commissionAsset") or "USDT") != "USDT"]
            if not non_usdt:
                total = 0.0
                for i, f in enumerate(fills):
                    try:
                        c = float(f.get("commission") or 0)
                        q = float(f.get("qty") or 0)
                        p = float(f.get("price") or 0)
                    except (TypeError, ValueError):
                        c = q = p = 0.0
                    total += c
                    self.rm.note_entry_fill(
                        order_id, f.get("tradeId") or f.get("id") or i,
                        symbol=symbol, price=p, qty=q, commission=c,
                        commission_asset=(f.get("commissionAsset")
                                          or "USDT"),
                        ts=f.get("time"))
                return total, "CONFIRMED"
            self.rm._event(
                "ENTRY_COMM_NON_USDT",
                f"{cid} {symbol}: fill komisyonu USDT dışı varlıkla "
                f"({', '.join(sorted({str(f.get('commissionAsset')) for f
                                       in non_usdt}))}) geldi — otomatik "
                "kur çevrimi YOK; taker tahmini + UNKNOWN yazıldı")
        # fills yok / orderId bilinmiyor / USDT dışı → tahmin (ASLA 0)
        est = notional * TAKER_FEE_PCT / 100.0
        self.rm._event(
            "ENTRY_COMM_ESTIMATED",
            f"{cid} {symbol}: POST yanıtı fills[] taşımıyor "
            "(newOrderRespType=RESULT) → komisyon muhafazakâr taker "
            f"tahminiyle yazıldı ({est:.6f} = {TAKER_FEE_PCT}%×"
            f"{notional:.4f}); entry_comm_status=UNKNOWN — 0 YAZILMADI, "
            "userTrades doğrulaması risk döngüsünde")
        return est, "UNKNOWN"

    # ENTRY_COMM_PROBE_* (2026-12-26) — CANARY kaynakli gerekce:
    # * Binance USD-M docs: GET /fapi/v1/userTrades weight = 5 (per symbol).
    # * IP request-weight limit 2400/dk (proje: canary_brain_runner.py:23;
    #   canary_research WEIGHT_CEILING=2000). Ayni IP'de futures-brain
    #   (BRAIN_WEIGHT_BUDGET_1M=400/dk tampon) + futures-canary + scanner +
    #   recorder paylasir. Canary_live ayri surec; merkezi RateScheduler
    #   yalniz brain_runner'dadir (canary_live onu import ETMEZ — ayri
    #   exchange istemcisi + kendi risk-loop'u). Bu yuzden ayrilmis, acikca
    #   sinirli probe payi: 60 weight/dk = 12 userTrades cagrisi/dk
    #   (~2400'in %2.5'i; brain 400 + canary normal yuku ~200-300 altinda
    #   pay birakir) ve 4 cagri/pass (60s kadans -> 4*5=20 weight, 60'in
    #   altinda). Header telemetrisi canary_exchange.last_used_weight_1m
    #   ile izlenir; asilirsa exchange 429/418 cooldown'u (mevcut S7-B)
    #   fail-closed devreye girer.
    ENTRY_COMM_PROBE_MAX_CALLS_PER_PASS = 4
    ENTRY_COMM_PROBE_WEIGHT_PER_CALL = 5
    ENTRY_COMM_PROBE_WEIGHT_BUDGET_60S = 60
    # Binance USD-M docs: GET /fapi/v1/userTrades returns only the last
    # 3 CALENDAR MONTHS (not a fixed 90 days: months differ 28-31 days).
    # Older fills are permanently unreachable -> an old position's entry
    # fill history cannot be obtained (UNRECONCILABLE). Calendar-month
    # computation avoids early-misclassification (e.g. 92-day 3-month span
    # would be wrongly marked UNRECONCILABLE by a 90-day constant).
    ENTRY_COMM_USER_TRADES_HISTORY_MS = 90 * 86400 * 1000  # legacy (deprecated)
    ENTRY_COMM_PROBE_SYMBOL_PAGE_LIMIT = 1000

    @staticmethod
    def _three_calendar_months_back_ms(now_ms):
        """Return epoch ms for the same day/time three CALENDAR months
        before now_ms (clamped to month end if the day does not exist).
        Binance userTrades history window = last 3 calendar months."""
        import calendar
        import datetime as _dt
        dt = _dt.datetime.fromtimestamp(int(now_ms) / 1000.0,
                                        tz=_dt.timezone.utc)
        y = dt.year
        m = dt.month - 3
        while m <= 0:
            m += 12
            y -= 1
        last_day = calendar.monthrange(y, m)[1]
        day = min(dt.day, last_day)
        back = dt.replace(year=y, month=m, day=day)
        return int(back.timestamp() * 1000)

    def _entry_comm_history_cutoff(self, now_ms):
        """Calendar-month-aware cutoff (3 months back)."""
        return self._three_calendar_months_back_ms(now_ms)

    def _probe_entry_commissions(self, now=None, owner=None):
        """ENTRY entry_comm reconciliation queue.

        State machine:
          UNKNOWN         -> retryable
          ESTIMATED       -> retryable (stays in the queue until the real
                             commission is found; the value remains a
                             provisional estimate for PnL)
          CONFIRMED       -> TERMINAL (never re-queried, never overwritten)
          RETRYABLE_ERROR -> retried at persisted next_retry_at
          UNRECONCILABLE  -> only on a proven permanent obstacle (userTrades
                             90-day history limit; terminal_reason +
                             terminal_at persisted)

        Constraints:
          - DB claim (BEGIN IMMEDIATE via RM.probe_claim): a position is
            never queried by two workers at once; expired claim TTL allows
            safe recovery.
          - next_retry_at > now -> not queried (persisted; survives restart).
          - per-pass call cap + rolling-60s weight budget (userTrades
            weight 5); no blocking sleep; budget exhaustion -> deferred.
          - CLOSED-first, pos_id order; bounded batch -> no starvation
            (deferred records remain queued, never lost).
          - symbol grouping: one userTrades call per symbol per pass
            (symbol/date-range cache).
          - Binance 3-month history limit: if the fill window is older than
            the cutoff and no evidence exists -> UNRECONCILABLE (never a
            silent zero fee).
        Returns {"confirmed": [...], "calls": N, "deferred": M,
                 "unreconcilable": [...], "errors": N}."""
        if now is None:
            now = self._now()
        if owner is None:
            import socket
            owner = f"pid={os.getpid()}:{socket.gethostname()}"
        out = {"confirmed": [], "calls": 0, "deferred": 0,
               "unreconcilable": [], "errors": 0}
        # due pending ids: UNKNOWN/ESTIMATED, non-terminal, retry due
        due = self.rm.probe_due_ids(now)
        if not due:
            return out
        # global (shared-IP) rolling-60s weight budget in DB (BEGIN IMMEDIATE):
        # ALL worker processes sharing this DB/IP share ONE window.
        # header telemetry: if X-MBX-USED-WEIGHT-1M is high, defer (safe).
        hdr = self._probe_ip_header_used(now)
        if hdr is not None and hdr >= self.ENTRY_COMM_PROBE_HEADER_DEFER_WEIGHT:
            out["deferred"] = len(due)
            out["header_deferred"] = True
            return out
        # cooldown (429/418) from exchange client -> defer (do not hammer)
        if self._probe_in_exchange_cooldown(now):
            out["deferred"] = len(due)
            out["cooldown_deferred"] = True
            return out
        # symbol cache for this pass: (symbol, window_start) -> trades list
        sym_cache = {}
        for pid in due:
            if out["calls"] >= self.ENTRY_COMM_PROBE_MAX_CALLS_PER_PASS:
                out["deferred"] += 1
                continue
            # review fix: claim FIRST, reserve only for claimed work — a
            # skipped (None/CONFIRMED/claimed-by-other) position must not
            # consume a shared-quota weight slot.
            pos = self.rm._pos(pid)
            if pos is None:
                continue
            if (pos.get("entry_comm_status") or "UNKNOWN") == "CONFIRMED":
                continue
            cl = self.rm.probe_claim(pid, owner, now)
            if not cl.get("claimed"):
                out["deferred"] += 1
                continue
            resv = self.rm.probe_ip_reserve(
                now, self.ENTRY_COMM_PROBE_WEIGHT_PER_CALL, owner,
                self.ENTRY_COMM_PROBE_WEIGHT_BUDGET_60S,
                header_weight=hdr,
                header_hard_cap=self.ENTRY_COMM_PROBE_HEADER_DEFER_WEIGHT)
            if not resv.get("reserved"):
                out["deferred"] += 1
                if resv.get("reason") == "header_high":
                    out["header_deferred"] = True
                self.rm.probe_cancel_claim(pid, owner, now)
                continue
            try:
                res = self._confirm_entry_commission(
                    pos, now, symbol_cache=sym_cache,
                    now_for_history=now)
            except Exception as e:
                out["errors"] += 1
                self.rm.probe_release(pid, owner, now,
                                      error_class=type(e).__name__)
                self.rm._event("ENTRY_COMM_PROBE_ERROR",
                               f"{pos['symbol']}: {type(e).__name__}: {e}")
                continue
            calls_delta = int(res.get("calls", 0)) if isinstance(res, dict) \
                else 0
            if calls_delta:
                out["calls"] += calls_delta
            after = self.rm._pos(pid)
            status = (after.get("entry_comm_status") or "UNKNOWN")
            if status == "CONFIRMED":
                out["confirmed"].append(pid)
                if after.get("status") == "CLOSED":
                    self._refresh_closed_position_net(pid, now)
                self.rm.probe_release(pid, owner, now, error_class=None,
                                      retry_delay_ms=0)
            elif isinstance(res, dict) and res.get("unreconcilable"):
                out["unreconcilable"].append(pid)
                self.rm.probe_release(
                    pid, owner, now,
                    error_class="UNRECONCILABLE",
                    terminal_status="UNRECONCILABLE",
                    terminal_reason=res.get("reason") or "history_limit")
            else:
                err = res.get("error_class") if isinstance(res, dict) else None
                self.rm.probe_release(pid, owner, now,
                                      error_class=err or "PENDING")
        return out

    def _entry_comm_probe_call_count(self):
        return int(getattr(self, "_entry_comm_user_trades_calls", 0))

    # header defer threshold: X-MBX-USED-WEIGHT-1M >= this -> defer probe.
    # IP limit 2400/min (project refs). brain 400 budget + canary normal load
    # ~200-300; defer threshold 1000 leaves wide safe margin while catching
    # abnormal usage (e.g. external traffic on shared IP).
    ENTRY_COMM_PROBE_HEADER_DEFER_WEIGHT = 1000

    def _probe_ip_header_used(self, now_ms):
        """Fresh X-MBX-USED-WEIGHT-1M header (from exchange client or DB
        meta written by earlier workers); None if unavailable -> safe
        (budget rules still apply)."""
        w = getattr(self.exchange, "last_used_weight_1m", None)
        ts = getattr(self.exchange, "last_used_weight_ts_ms", None)
        if w is not None and ts is not None and \
                int(now_ms) - int(ts) <= 60_000:
            try:
                self.rm.probe_ip_note_used_weight(int(w), int(ts))
            except Exception:
                pass
            return int(w)
        try:
            return self.rm.probe_ip_used_weight_header(int(now_ms))
        except Exception:
            return None

    def _probe_in_exchange_cooldown(self, now_ms):
        """True if exchange client is in 429/418 cooldown (or auth backoff)
        -> probe must not hammer the API (existing S7-B semantics)."""
        for attr in ("_rate_cooldown_until_ms", "_auth_error_until_ms"):
            try:
                until = int(getattr(self.exchange, attr, 0) or 0)
            except (TypeError, ValueError):
                until = 0
            if until > int(now_ms):
                return True
        return False

    def _refresh_closed_position_net(self, pos_id, now=None):
        """Kapanmis pozisyonda entry_comm CONFIRMED'a gecince exit_audit
        net_realized_pnl'i guncelle (idempotent). positions.realized
        bruttur; net loss position_net_loss'tan okunur."""
        try:
            pos = self.rm._pos(pos_id)
            rows = self.rm.get_exit_audit(pos_id)
            fund = self.rm.db.execute(
                "SELECT COALESCE(SUM(amount),0) FROM funding WHERE pos_id=?",
                (pos_id,)).fetchone()[0]
            for a in rows:
                net = ((pos.get("realized") or 0)
                       - (pos.get("entry_comm") or 0)
                       - (a.get("commission") or 0) + (fund or 0))
                self.rm.note_exit_audit(
                    pos_id, a["exit_client_id"], net_realized_pnl=net,
                    funding=fund, commission=a.get("commission"),
                    realized_pnl=pos.get("realized"))
        except Exception:
            pass

    def _confirm_entry_commission(self, pos, now, symbol_cache=None,
                                  now_for_history=None):
        """UNKNOWN/ESTIMATED giris komisyonunu userTrades'ten DOGRULA.
        (ASAMA 5.2 — GOREV 8 P0'dan tasindi; 2026-12-26 retryable ESTIMATED
        + kalici retry state + 3 ay erisim siniri + sembol gruplama.)

        Kanit zinciri (uydurma deger YOK; yalniz salt-okunur userTrades GET):
          1. defterdeki pos_id'li ENTRY emrinin saklanmis yaniti -> orderId
             + provenance (clientOrderId/symbol/side <-> defter);
          2. userTrades penceresi GERCEK fill zamanindan baslar;
          3. yalniz orderId'si giris emrine ESIT + sembolu uyusan + yonu
             tutan fill'ler adaydir;
          4. miktar capraz dogrulamasi: aday fill miktar toplami ==
             saklanan executedQty (eksik gecmis -> kanit YOK, retryable);
          5. tamami USDT -> fill'ler entry_fills'e idempotent yazilir +
             positions.entry_comm KESIN toplamla CONFIRMED yazilir;
             USDT disi varlik -> ESTIMATED (tahmin; retryable);
             aday YOK -> UNKNOWN (retryable);
             startTime 3 ay (90 gun) sinirindan eski -> UNRECONCILABLE.
        CONFIRMED asla ezilmez (set_entry_comm korumasi).
        Donus: {"status": ..., "calls": N, ...} (probe butcesi icin)."""
        if (pos.get("entry_comm_status") or "UNKNOWN") == "CONFIRMED":
            return {"status": "CONFIRMED", "calls": 0}
        row = self._entry_order_row(pos["pos_id"])
        if row is None:
            return {"status": "NO_ORDER_ROW", "calls": 0}
        cid, result_json = row
        try:
            r = json.loads(result_json or "{}")
        except (TypeError, ValueError):
            return {"status": "BAD_ORDER_JSON", "calls": 0}
        if not isinstance(r, dict):
            return {"status": "BAD_ORDER_JSON", "calls": 0}
        if r.get("clientOrderId") != cid or r.get("symbol") != pos["symbol"]:
            return {"status": "PROVENANCE_MISMATCH", "calls": 0}
        side = r.get("side")
        if side not in ("BUY", "SELL"):
            return {"status": "BAD_SIDE", "calls": 0}
        if (1 if side == "BUY" else -1) != pos["direction"]:
            return {"status": "DIRECTION_MISMATCH", "calls": 0}
        order_id = r.get("orderId")
        if order_id is None:
            return {"status": "NO_ORDER_ID", "calls": 0}
        entry_qty = float(r.get("executedQty") or 0)
        if entry_qty <= 0:
            return {"status": "NO_QTY", "calls": 0}
        window_start = self._entry_fill_ts(r, pos["entry_ts"])
        if window_start <= 0:
            return {"status": "NO_WINDOW", "calls": 0}
        now_ref = int(now_for_history if now_for_history is not None
                      else now)
        cutoff = self._entry_comm_history_cutoff(now_ref)
        if window_start < cutoff:
            return {"status": "UNRECONCILABLE", "unreconcilable": True,
                    "reason": "userTrades_90day_history_limit",
                    "error_class": "UNRECONCILABLE", "calls": 0}
        calls = 0
        cache_key = (pos["symbol"], int(window_start))
        if symbol_cache is not None and cache_key in symbol_cache:
            trades = symbol_cache[cache_key]
        else:
            try:
                self._entry_comm_user_trades_calls = (
                    self._entry_comm_probe_call_count() + 1)
                calls += 1
                trades = self.exchange.user_trades(pos["symbol"],
                                                   start_ms=window_start)
                if symbol_cache is not None:
                    symbol_cache[cache_key] = trades
            except ExchangeUnavailable:
                return {"status": "EXCHANGE_UNAVAILABLE",
                        "error_class": "ExchangeUnavailable", "calls": calls}
            except BinanceApiError:
                return {"status": "API_ERROR",
                        "error_class": "BinanceApiError", "calls": calls}
        matched = []
        for t in trades:
            if not isinstance(t, dict):
                continue
            if t.get("symbol") != pos["symbol"]:
                continue
            if str(t.get("orderId")) != str(order_id):
                continue
            buyer = t.get("buyer")
            if not isinstance(buyer, bool) or \
                    buyer != (pos["direction"] > 0):
                continue
            ps = t.get("positionSide")
            if ps in ("LONG", "SHORT") and \
                    ps != ("LONG" if pos["direction"] > 0 else "SHORT"):
                continue
            matched.append(t)
        if not matched:
            return {"status": "NO_MATCH", "error_class": "PENDING",
                    "calls": calls}
        qty_sum = 0.0
        non_usdt = False
        for t in matched:
            try:
                qty_sum += float(t.get("qty") or 0)
            except (TypeError, ValueError):
                return {"status": "BAD_QTY", "calls": calls}
            if (t.get("commissionAsset") or "USDT") != "USDT":
                non_usdt = True
        tol = max(1e-9, 1e-6 * entry_qty)
        if abs(qty_sum - entry_qty) > tol:
            self.rm._event(
                "ENTRY_COMM_INCOMPLETE_HISTORY",
                f"{cid} {pos['symbol']}: userTrades fill miktari "
                f"({qty_sum}) saklanan executedQty ({entry_qty}) "
                "tutmuyor — dogrulama YAPILMADI, UNKNOWN kaldi")
            return {"status": "INCOMPLETE", "error_class": "PENDING",
                    "calls": calls}
        if non_usdt:
            self.rm.set_entry_comm(pos["pos_id"], pos["entry_comm"],
                                   "ESTIMATED")
            self.rm._event(
                "ENTRY_COMM_NON_USDT",
                f"{cid} {pos['symbol']}: giris komisyonu USDT disi "
                "varlikla kesinlesti — kur cevrimi YAPILMADI, taker "
                "tahmini ESTIMATED (retryable) olarak kaldi")
            return {"status": "ESTIMATED_NON_USDT", "calls": calls}
        for i, t in enumerate(matched):
            try:
                c = float(t.get("commission") or 0)
                q = float(t.get("qty") or 0)
                p = float(t.get("price") or 0)
            except (TypeError, ValueError):
                return {"status": "BAD_FILL", "calls": calls}
            self.rm.note_entry_fill(
                order_id, t.get("tradeId") or t.get("id") or i,
                symbol=pos["symbol"], price=p, qty=q, commission=c,
                commission_asset=t.get("commissionAsset") or "USDT",
                ts=t.get("time"))
        totals = self.rm.entry_fill_totals(order_id)
        self.rm.set_entry_comm(pos["pos_id"], totals["commission"],
                               "CONFIRMED")
        self.rm._event(
            "ENTRY_COMM_CONFIRMED",
            f"{cid} {pos['symbol']}: giris komisyonu userTrades'ten "
            f"dogrulandi — {totals['fills']} fill, kesin toplam "
            f"{totals['commission']:.6f} USDT (tahminden "
            f"{totals['commission'] - pos['entry_comm']:+.6f})")
        return {"status": "CONFIRMED", "calls": calls}

    def _on_entry_filled(self, cid, resp, symbol, direction, now_ms):
        """Gerçek fill → defter + koruma zinciri (§5 adım 2-9).

        GÖREV 2026-11-27 kusur 1 (ENA vakası): POST yanıtı
        executedQty/avgPrice taşımıyorsa bu 'fill yok' DEĞİLDİR — emir
        client id ile SALT-OKUNUR sorgulanır ve GERÇEK fill oradan
        doğrulanır (yeniden POST YOK). Defter pozisyonu ancak miktar
        kesinleşince açılır; sahiplik (clientOrderId/symbol/side)
        kanıtlanmadan pozisyon BENİMSNENMEZ. Aynı fill ikinci kez
        (yinelenen olay/restart/çözümleme döngüsü) işlenmez."""
        # idempotency: emir zaten defterde → yeniden pozisyon AÇILMAZ
        existing = self._order_row(cid)
        if existing is not None and existing.get("pos_id"):
            return {"pos_id": existing["pos_id"],
                    "result": "DUPLICATE_FILL (defterde zaten var — "
                              "yeniden işlenmedi)"}
        qty = float(resp.get("executedQty") or 0)
        avg = float(resp.get("avgPrice") or 0)
        if qty <= 0 or avg <= 0:
            confirmed = self._confirm_fill_from_exchange(cid, symbol)
            if confirmed is None:
                # deftere yazma; emir çözümleme döngüsünde yeniden ele
                # alınır (read-only sorgu) — körlemesine tekrar POST YOK
                return {"result": "FILL_UNCONFIRMED (POST yanıtı "
                                  "executedQty/avgPrice taşımıyor; borsa "
                                  "sorgusu da doğrulayamadı — risk döngüsü "
                                  "izleyecek)"}
            resp = confirmed
            qty = float(resp["executedQty"] or 0)
            avg = float(resp["avgPrice"] or 0)
            # AŞAMA 5.2 (GÖREV 8 P0'dan taşındı): sorgu yolu fills[]
            # taşımaz → komisyon 0 SAYILMAZ (eski davranış zararı
            # alkalıyordu); muhafazakâr taker tahmini yazılır ve UNKNOWN
            # etiketiyle sonraki risk döngüsünde userTrades'ten doğrulanır
            # (_confirm_entry_commission)
            if not resp.get("fills"):
                self.rm._event(
                    "FILL_CONFIRMED_FROM_QUERY",
                    f"{cid} {symbol}: fill borsa sorgusundan doğrulandı "
                    f"(qty={qty} avg={avg}); komisyon henüz bilinmiyor → "
                    "muhafazakâr taker tahminiyle yazıldı "
                    "(entry_comm_status=UNKNOWN, 0 DEĞİL)")
        # AŞAMA 3 (P1) 2026-11-28: giriş fill'i kesinleşti → beyin kararı
        # yaşam döngüsü FILLED (terminal). decision_id emrin params
        # kaydından okunur (yalnız beyin girişlerinde taşınır); DUPLICATE_
        # FILL yolunda da idempotent'tir.
        try:
            _o = self._order_row(cid)
            _did = (json.loads(_o["params"]).get("decision_id")
                    if _o is not None and _o.get("params") else None)
            # AŞAMA 5.4: dinamik mod stop sözleşmesi bütçesi (emir
            # params'ından — FIXED modda alan yok → None → koruma −5)
            _srsk = (json.loads(_o["params"]).get("stop_risk_usdt")
                     if _o is not None and _o.get("params") else None)
        except (TypeError, ValueError):
            _did = None
            _srsk = None
        # bozuk/anlamsız değer → sözleşme YOK sayılır (koruma bütçesi
        # MAX_POSITION_NET_LOSS'a düşer — sistem hard limiti içinde kalır)
        if (_srsk is not None
                and (not isinstance(_srsk, (int, float))
                     or not math.isfinite(_srsk) or _srsk <= 0)):
            _srsk = None
        if _did:
            self._brain_sig_write(_did, BD_FILLED)
        # AŞAMA 5.2 (GÖREV 8 P0'dan taşındı) — giriş komisyonu KAYNAK
        # etiketiyle: fills[] yoksa (üretim: newOrderRespType=RESULT)
        # 0 DEĞİL muhafazakâr tahmin + UNKNOWN; userTrades doğrulaması
        # risk döngüsünde (_confirm_entry_commission).
        comm, comm_status = self._entry_comm_from_response(
            resp, qty * avg, cid, symbol)
        notional = qty * avg
        # GÖREV 2026-11-27 devam (ENA pos 1): defter entry_ts İŞLEM ANI
        # değil GERÇEK fill zamanıdır (fills[].time > updateTime > now) —
        # benimseme vakasında ikisi saatler ayrık olabilir ve userTrades
        # penceresi yanlış kurulur.
        entry_ts = self._entry_fill_ts(resp, now_ms)
        # fill sonrası notional kontrolü (§8) — BLOK31: HARD cap (100).
        # Eski %1 tolerans (NOTIONAL_SLIPPAGE_TOL) sınırın fiilen 101'e
        # çıkmasına izin veriyordu; ihlal artık açık kayıt + reduce-only
        # çıkış üretir ve "sınır içinde" gibi RAPORLANMAZ.
        if notional > MAX_POSITION_NOTIONAL + 1e-9:
            pos_id = self.rm.open_position(symbol, direction, notional, avg,
                                           entry_ts, comm,
                                           entry_comm_status=comm_status,
                                           stop_risk_usdt=_srsk)
            self._db_execute("INSERT OR REPLACE INTO live_positions "
                            "(pos_id, symbol, protection_status, exit_status,"
                            " updated_ts) VALUES (?,?,?,?,?)",
                            (pos_id, symbol, P_FAILED, X_NONE, now_ms))
            self._db_commit()
            # result=resp: fill yanıtı (executedQty/avgPrice/komisyon) sonraki
            # pos_id güncellemesiyle EZİLMEZ — denetim izi kalıcı (BLOK31 §6).
            # AŞAMA 1 (P0): durum kaynağın GERÇEK durumudur (FILLED yazmak
            # kısmi dolmuş emri taramalardan düşürürdü — kalan yönetimi
            # _manage_partial_entry_remainder'e kalırdı)
            self._upsert_order(cid, "ENTRY", symbol,
                               resp.get("status") or O_FILLED,
                               pos_id=pos_id, result=resp)
            self.rm._event("OVER_LIMIT_NOTIONAL",
                           f"{symbol} fill notional {notional:.4f} > "
                           f"{MAX_POSITION_NOTIONAL} (HARD cap) — reduce-only "
                           "çıkış başlatıldı")
            self.initiate_risk_exit(pos_id, "OVER_LIMIT_NOTIONAL")
            return {"pos_id": pos_id, "result":
                    "OVER_LIMIT_EXIT: fill notional limiti aştı"}
        pos_id = self.rm.open_position(symbol, direction, notional, avg,
                                       entry_ts, comm,
                                       entry_comm_status=comm_status,
                                       stop_risk_usdt=_srsk)
        # AŞAMA 1 (P0): gerçek durum yazılır (kısmi fill deftere işlense bile
        # emir borsada PARTIALLY_FILLED kalabilir — taramadan düşmez)
        self._upsert_order(cid, "ENTRY", symbol,
                           resp.get("status") or O_FILLED,
                           pos_id=pos_id, result=resp)
        total_n = self.rm.total_notional(now_ms)
        if total_n is not None and total_n > MAX_TOTAL_NOTIONAL + 1e-9:
            self._db_execute("INSERT OR REPLACE INTO live_positions "
                            "(pos_id, symbol, protection_status, exit_status,"
                            " updated_ts) VALUES (?,?,?,?,?)",
                            (pos_id, symbol, P_FAILED, X_NONE, now_ms))
            self._db_commit()
            self.rm._event("OVER_LIMIT_TOTAL_NOTIONAL",
                           f"toplam fill notional {total_n:.4f} > "
                           f"{MAX_TOTAL_NOTIONAL} (HARD cap) — reduce-only "
                           "çıkış başlatıldı")
            self.initiate_risk_exit(pos_id, "OVER_LIMIT_TOTAL_NOTIONAL")
            return {"pos_id": pos_id, "result":
                    "OVER_LIMIT_EXIT: toplam notional limiti aştı"}
        self._db_execute("INSERT OR REPLACE INTO live_positions "
                        "(pos_id, symbol, protection_status, exit_status, "
                        "updated_ts) VALUES (?,?,?,?,?)",
                        (pos_id, symbol, P_PENDING, X_NONE, now_ms))
        self._db_commit()
        self.rm._event("ENTRY_FILLED", f"{symbol} pos={pos_id} qty={qty} "
                       f"avg={avg} comm={comm} ({comm_status})")
        prot = self._place_protection(pos_id, now_ms)
        return {"pos_id": pos_id, "result": "FILLED", "protection": prot}

    def _place_protection(self, pos_id, now_ms):
        """STOP_MARKET CONDITIONAL koruma (§5). −5 USDT bütçesinden
        triggerPrice; closePosition=true; workingType=MARK_PRICE.

        P1-B2 2026-12-17 — EŞZAMANLILIK KAPANIŞI: yerleşim zincirinin
        TAMAMI (koruma kaydı/intent durumunu yeniden okuma → imzalı GET
        → intent+client algo kimliği yazımı → POST → borsa kabul yanıtını
        ve gerçek algo kimliğini DB'ye kayıt → durum netleştirme) tek
        process-içi _protection_placement_lock (RLock) altında yürür.
        canary-strategy (giriş dolması) ve canary-risk (kayıp-koruma
        kurtarması) thread'leri aynı koruma kimliği için eşzamanlı POST
        üretemez: ikinci gelen, kilidi aldıktan sonra durumu YENİDEN
        okur — bu arada ilki yerleşimi tamamlamışsa mevcut emri BULUR
        ve yeniden kullanır (mükerrer stop YOK)."""
        with self._protection_placement_lock:
            return self._place_protection_unlocked(pos_id, now_ms)

    def _place_protection_unlocked(self, pos_id, now_ms):
        """_place_protection'un kilitsiz gövdesi (yalnız
        _protection_placement_lock altında çağrılır — doğrudan çağrma
        YOK; tüm çağrı noktaları kilitli sarmalayıcıdan geçer).

        AŞAMA 5.4: bütçe/trigger/uygulanabilirlik matematiği TEK KAYNAK
        modüle taşındı (canary_stop_risk — birebir aynı formüller).
        Dinamik modda pozisyonun stop_risk_usdt'si (sizing sözleşmesi)
        bütçedir; FIXED modda/veri yoksa MAX_POSITION_NET_LOSS (önceki
        davranış birebir). Yerleşim bağlamı (qty/bütçe/komisyon/funding/
        tick) emir params'ına yazılır — _verify_protection_order borsadan
        ECHO gelen trigger'ı BU sözleşmeyle yeniden doğrular."""
        pos = self.rm._pos(pos_id)
        symbol, direction = pos["symbol"], pos["direction"]
        entry, qty = pos["entry_px"], pos["units"]
        # F-g: koruma yerleşiminden ÖNCE gerçek pozisyonu taze oku
        try:
            amt = self._exchange_amt(symbol)
        except (ExchangeUnavailable, BinanceApiError):
            # GÖREV 2026-12-09 (P0, Aşama 2.2.F): -2015 ailesi de kesintiyle
            # AYNI yolu izler — P_PENDING (sonraki tick yeniden denenir);
            # körlemesine emir YOK, uydurma miktar YOK.
            self._update_live_pos(pos_id, protection_status=P_PENDING)
            return {"status": P_PENDING, "note": "positionRisk okunamadı"}
        if amt is None or abs(amt) < 1e-12 or direction * amt < 0:
            self._update_live_pos(pos_id, protection_status=P_FAILED)
            self.initiate_risk_exit(pos_id, "PROTECTION_NO_POSITION")
            return {"status": P_FAILED}
        qty = abs(amt)                        # gerçek miktar (§5 adım 2-3)
        # AŞAMA 5.4: koruma bütçesi — TEK sözleşme (dinamik: pozisyonun
        # stop_risk_usdt'si; FIXED: MAX_POSITION_NET_LOSS). hard sınır
        # her durumda MAX_POSITION_NET_LOSS (position_stop_budget).
        budget = position_stop_budget(pos)
        funding = self._db_fetchone(  # rm tablosundan (aynı DB dosyası)
            "SELECT COALESCE(SUM(amount),0) FROM funding WHERE pos_id=?",
            (pos_id,))[0]
        fee_rate = (pos["entry_comm"] / (qty * entry)) if entry else 0
        est_exit_comm = fee_rate * qty * entry
        # AŞAMA 5.4: usable formülü canary_stop_risk'ten (tek kaynak;
        # birebir: budget − entry_comm − est_exit_comm + funding).
        # funding: cf negatif = ödenmiş → zarar; pozitif = alınmış
        ub = protection_usable_budget(budget, pos["entry_comm"],
                                      est_exit_comm, funding)
        if not ub["ok"]:
            self._update_live_pos(pos_id, protection_status=P_FAILED)
            self.initiate_risk_exit(pos_id, "STOP_BUDGET_YOK")
            return {"status": P_FAILED, "note": ub["reason"]
                    + " — anında çıkış"}
        usable = ub["usable"]
        f = self.filters.get(symbol) or {}
        tick = float(f.get("tickSize") or 0)
        # AŞAMA 5.4: trigger hesabı canary_stop_risk'ten (birebir:
        # dist = usable/qty; entry∓dist; toward_entry yuvarlama — loss
        # küçülür, güvenli yön). tick yok → uydurma YOK, fail-closed.
        tr = stop_trigger_price(direction, entry, usable, qty, tick)
        if not tr["ok"]:
            self._update_live_pos(pos_id, protection_status=P_FAILED)
            self.initiate_risk_exit(pos_id, "STOP_FIYATI_HESAPLANAMADI")
            return {"status": P_FAILED, "note": tr["reason"]}
        stop = tr["trigger"]
        # stop, güncel mark'ın doğru tarafında mı? (değilse -2021 gelir)
        mark = self.rm._mark(symbol, now_ms)
        if mark is not None:
            sa = stop_applicable(direction, entry, stop, mark)
            # ST_NOT_APPLICABLE (mark okunamadı/geçersiz) → yerleşim
            # denenir, borsa -2021 reddi fail-closed yolu üretir (önceki
            # davranış birebir); WRONG_SIDE/INVALID → anında çıkış
            if not sa["ok"] and \
                    not sa["reason"].startswith("ST_NOT_APPLICABLE"):
                self._update_live_pos(pos_id, protection_status=P_FAILED)
                self.initiate_risk_exit(pos_id, "STOP_MARK_OTESINDE")
                return {"status": P_FAILED,
                        "note": sa["reason"] + " — anında çıkış"}
        side = "SELL" if direction > 0 else "BUY"
        cid = f"{CLIENT_PREFIX}P{pos_id}"
        # P1 2026-12-17 — MÜKERRER STOP KORUMASI: yeniden yerleşimden ÖNCE
        # mevcut algo emri İMZALI GET ile sorgulanır (open_algo_orders
        # listesi YETERLİ KANIT DEĞİLDİR: yalnız NEW döndürür, sayfa bayat
        # /eksik olabilir). cid deterministik olduğundan (C281P{pos_id})
        # yeniden POST, borsada hâlâ YAŞAYAN bir emrin ÜZERİNE yazılırsa
        # mükerrer stop doğar. NEW → yerleştirme YOK (mevcut emir gerçektir
        # — kayıt borsadan tazelenir, doğrulama akışı devralır); terminal
        # (TRIGGERED/FILLED/CANCELED/EXPIRED/REJECTED) → değiştirme GÜVENLİ;
        # -2011 (emir borsada YOK) → yerleştirme GÜVENLİ; başka API hatası
        # → fail-closed: bu turda yerleştirme YOK (P_PENDING, sonraki tick
        # yeniden denenir — körlemesine POST asla).
        try:
            existing = self.exchange.query_algo_order(
                symbol=symbol, client_algo_id=cid)
        except BinanceApiError as e:
            if not e.is_unknown_order():
                self._update_live_pos(pos_id, protection_status=P_PENDING)
                self._stage_error_event(
                    "PROTECTION_PLACE_GUARD_ERROR",
                    "place_protection.query_algo", e, symbol=symbol,
                    pos_id=pos_id, client_id=cid,
                    note="mevcut koruma sorgulanamadı — bu turda "
                         "yerleştirme YOK (fail-closed)")
                return {"status": P_PENDING,
                        "note": "mevcut algo sorgulanamadı (fail-closed)"}
            existing = None                      # -2011: borsada emir YOK
        except ExchangeUnavailable as e:
            self._update_live_pos(pos_id, protection_status=P_PENDING)
            self._stage_error_event(
                "PROTECTION_PLACE_GUARD_ERROR",
                "place_protection.query_algo", e, symbol=symbol,
                pos_id=pos_id, client_id=cid,
                note="mevcut koruma sorgulanamadı — bu turda "
                     "yerleştirme YOK (fail-closed)")
            return {"status": P_PENDING,
                    "note": "mevcut algo sorgulanamadı (fail-closed)"}
        if isinstance(existing, dict) and \
                existing.get("clientAlgoId") == cid and \
                (existing.get("algoStatus") or existing.get("status")) \
                == "NEW":
            # mevcut emir YAŞIYOR — yenisini ÜRETME. Kaydı borsa
            # gerçekliğinden tazele (atomik tek yazım) ve doğrulamayı
            # devral (trigger uyuşmazlığı/sözleşme kontrolü orada).
            # P0 2026-12-18 (bağımsız inceleme P1-1): cid'yi live_positions'a
            # DA yaz — bu yol cid'siz çağrıldığında (PENDING+cid=NULL retry
            # dalı, DB cid kaybı) cid YAZILMADAN kalırsa sonraki tur
            # P_VERIFIED+cid=None → open_algo_orders'ta None eşleşmez →
            # _recover_lost_protection(None) → skip-existing → VERIFIED
            # ... PENDING↔VERIFIED sonsuz salınımı, latch hiç açılmaz
            # (pos13 ölü kilidi sınıfının komşu durumda yeniden doğuşu).
            self._upsert_order(cid, "PROTECTION", symbol, "NEW",
                               pos_id=pos_id,
                               exchange_id=str(existing.get("algoId")
                                               or ""),
                               result=existing,
                               params=self._skip_existing_params(
                                   pos, side, existing, qty, budget,
                                   pos["entry_comm"], est_exit_comm,
                                   funding, tick))
            self._update_live_pos(pos_id, protection_client_id=cid)
            self.rm._event(
                "PROTECTION_PLACE_SKIPPED_EXISTING",
                json.dumps({"pos_id": pos_id, "symbol": symbol, "cid": cid,
                            "algo_id": str(existing.get("algoId")),
                            "trigger": existing.get("triggerPrice")
                            or existing.get("stopPrice"),
                            "note": "borsada yaşayan koruma bulundu — "
                                    "mükerrer stop üretilmedi"})[:400])
            res = self._verify_protection_order_detailed(pos_id, cid)
            return {"status": P_VERIFIED if res["verified"] else P_PENDING,
                    "client_id": cid, "verified": res["verified"],
                    "note": "mevcut algo emri kullanıldı (mükerrer stop yok)"}
        # AŞAMA 5.4 §3: stop sözleşmesi bağlamı — borsadan ECHO gelen
        # trigger'ın yeniden doğrulaması BU verilerle yapılır (yerleşim
        # anı sabitidir; sonraki funding/komisyon değişimi rm.enforce ve
        # held-risk muhasebesinin konusudur). Eski kayıtlarda alan yok →
        # sayısal yeniden kontrol atlanır, alan-birebir doğrulama yine
        # zorunludur. P1 2026-12-17: bu sözlük yerleşim SONRASI upsert'te
        # borsa ECHO'suyla birleştirilip TEK ifadeyle atomik yazılır.
        placed_params = {
            "type": "STOP_MARKET", "side": side,
            "triggerPrice": stop,
            "workingType": "MARK_PRICE",
            "closePosition": True,
            "contractQty": qty,
            "stopBudget": budget,
            "entryComm": pos["entry_comm"],
            "estExitComm": est_exit_comm,
            "fundingAtPlace": funding,
            "tickSize": tick}
        self._upsert_order(cid, "PROTECTION", symbol, O_INTENT, pos_id=pos_id,
                           params=placed_params)
        self._update_live_pos(pos_id, protection_client_id=cid,
                              protection_status=P_PENDING)
        try:
            # AŞAMA 5.5 (R3/R4): koruma emri de TEK gönderim kapısından —
            # closePosition=true → PROTECT sınıfı → yetki kapısına tabi
            # DEĞİL (R7: koruma EXIT'in bağımsızlığını korur)
            resp = self._submit_exchange_order(
                symbol, side, "STOP_MARKET", trigger_price=stop,
                working_type="MARK_PRICE", close_position=True,
                client_algo_id=cid, intent="PROTECT")
        except UnknownResult as e:
            self._upsert_order(cid, "PROTECTION", symbol, O_UNKNOWN,
                               pos_id=pos_id, result={"error": str(e)})
            return {"status": P_PENDING, "note": "UNKNOWN — sorgu ile çözülecek"}
        except BinanceApiError as e:
            # F-e: -2021 sınıflandırılır → PROTECTION_FAILED + çıkış,
            # kontrolsüz retry YOK
            self._upsert_order(cid, "PROTECTION", symbol, O_REJECTED,
                               pos_id=pos_id,
                               result={"code": e.code, "msg": e.msg})
            if e.is_immediately_trigger() or e.is_unknown_order():
                self._update_live_pos(pos_id, protection_status=P_FAILED)
                self.initiate_risk_exit(pos_id, f"PROTECTION_{e.code}")
                return {"status": P_FAILED, "code": e.code}
            self._update_live_pos(pos_id, protection_status=P_FAILED)
            self.initiate_risk_exit(pos_id, f"PROTECTION_{e.code}")
            return {"status": P_FAILED, "code": e.code}
        # P1 2026-12-17 — borsanın KABUL ETTİĞİ gerçek fiyat ve algo kimliği
        # KALICI KAYDA geçirilir (ASTER vakası: yeniden yerleşim params'ı
        # güncellemiyordu → eski 0.46 donuk kalıyordu). ECHO alanı yoksa
        # (endpoint yanıtı fiyat taşımıyorsa) GÖNDERİLEN fiyat kalır —
        # doğrulama yine tick-grid karşılaştırmasıyla yapılır. status +
        # exchange_id + params + result TEK INSERT..ON CONFLICT ifadesinde
        # ATOMİK yazılır (yarı-güncellenmiş kayıt penceresi YOK).
        accepted_params = dict(placed_params)
        echo_trig = resp.get("triggerPrice") or resp.get("stopPrice")
        if echo_trig is not None:
            try:
                accepted_params["triggerPrice"] = float(echo_trig)
                accepted_params["triggerPriceSource"] = "exchange_echo"
            except (TypeError, ValueError):
                pass          # echo okunamadı — gönderilen fiyat kalır
        accepted_params["exchangeAlgoId"] = str(resp.get("algoId"))
        self._upsert_order(cid, "PROTECTION", symbol,
                           resp.get("algoStatus", O_SUBMITTED), pos_id=pos_id,
                           exchange_id=str(resp.get("algoId")), result=resp,
                           params=accepted_params)
        verified = self._verify_protection_order(pos_id, cid)
        return {"status": P_VERIFIED if verified else P_PENDING,
                "trigger_price": stop, "client_id": cid,
                "stop_budget": budget, "verified": verified}

    def _skip_existing_params(self, pos, side, existing, qty, budget,
                              entry_comm, est_exit_comm, funding, tick):
        """P0 2026-12-18 (inceleme P1-1 sert varyantı): skip-existing
        yolunda live_orders satırı yoksa/params'sızsa doğrulama
        no_recorded_trigger ile KALICI PENDING üretiyordu. Params'ı
        YERLEŞİM BAĞLAMINDAN (pozisyon + borsa kaydı) yeniden inşa et:
        trigger borsa kaydından (K1: borsa SL otoritesi), sözleşme
        bağlamı (stopBudget/entryComm/estExitComm/tickSize) pozisyon
        gerçekliğinden. Alan-birebir + stop-sözleşme kontrolleri
        değişmez; yalnızca 'bizim gönderdiğimiz fiyat' kanıtı bu
        senaryoda zaten YOK (kayıt silinmiş) — sözleşme kontrolü
        asıl korumadır ve borsa trigger'ıyla yeniden sınanır."""
        try:
            trig = float(existing.get("triggerPrice")
                         or existing.get("stopPrice") or 0)
        except (TypeError, ValueError):
            trig = 0
        return {
            "type": "STOP_MARKET", "side": side,
            "triggerPrice": trig,
            "workingType": "MARK_PRICE",
            "closePosition": True,
            "contractQty": qty,
            "stopBudget": budget,
            "entryComm": entry_comm,
            "estExitComm": est_exit_comm,
            "fundingAtPlace": funding,
            "tickSize": tick,
            "triggerPriceSource": "skip_existing_exchange_record",
        }

    def _verify_protection_order(self, pos_id, cid):
        """Koruma emrinin borsada GERÇEKTEN açık ve doğru olduğunu doğrula
        (§5 adım 7-9). Doğrulanmadan pozisyon PROTECTED sayılmaz.
        P1 2026-12-17: bool sarmalayıcı — zengin sonuç için
        _verify_protection_order_detailed."""
        return self._verify_protection_order_detailed(pos_id,
                                                      cid)["verified"]

    def _verify_protection_order_detailed(self, pos_id, cid):
        """P1 2026-12-17 — koruma doğrulamasının AYRINTILI sonucu.

        Dönüş: {verified, reason, absent, found, resynced}.
          verified — pozisyon BU TURDA P_VERIFIED yapılabilir;
          reason   — makine-okunur sonuç kodu (ok / exchange_read_failed /
                     not_found / terminal_status:<st> / unknown_status /
                     field_mismatch:<alan> / bad_price / no_tick /
                     trigger_mismatch / trigger_mismatch_no_context /
                     stop_contract_mismatch);
          absent   — emrin borsada AKTİF OLMADIĞI sorguyla KANITLANDI
                     (-2011 ya da terminal durum): yeniden yerleşim
                     yoluna çıkılabilir (mükerrer stop riski YOK);
          found    — borsadan okunan algo kaydı (kanıt);
          resynced — DB kaydı borsa gerçekliğine göre tazelendi.

        Fiyat karşılaştırması: float 1e-12 birebir kontrol YERİNE
        canary_stop_risk.tick_grid_equal — Decimal + sembolün GERÇEK
        tickSize'ı (önce canlı filtreler, yoksa yerleşim bağlamı).
        0.46 ile 0.4602 (tick 0.0001) FARKLI grid noktalarıdır; keyfî
        toleransla eşit KABUL EDİLMEZ. Uyuşmazlıkta önce stop-risk
        SÖZLEŞMESİ borsa trigger'ıyla yeniden doğrulanır: sözleşme
        TUTUYORSA DB kaydı borsanın kabul ettiği fiyata ATOMİK tazelenir
        (PROTECTION_TRIGGER_RESYNC — K1: borsa SL otoritesi); tutmuyorsa
        mevcut fail-closed çıkış yolu (STOP_CONTRACT_MISMATCH)."""
        pos = self.rm._pos(pos_id)
        absent = False
        found = None
        resynced = False

        def _fail(reason, note=""):
            self.rm._event(
                "PROTECTION_VERIFY_FAILED",
                json.dumps({"pos_id": pos_id,
                            "symbol": pos["symbol"] if pos else None,
                            "cid": cid, "reason": reason,
                            "note": note})[:400])
            return {"verified": False, "reason": reason, "absent": absent,
                    "found": found, "resynced": resynced}

        if pos is None or pos.get("status") not in ("OPEN", "SAFE_EXIT"):
            # açık pozisyonla İLİŞKİ yok — koruma bu pozisyonu korumaz
            return _fail("field_mismatch:position_not_open")
        try:
            for o in self.exchange.open_algo_orders(symbol=pos["symbol"]):
                if o.get("clientAlgoId") == cid:
                    found = o
                    break
            if found is None:
                try:
                    q = self.exchange.query_algo_order(
                        symbol=pos["symbol"], client_algo_id=cid)
                    if isinstance(q, dict) and q.get("clientAlgoId") == cid:
                        found = q
                    else:
                        absent = True
                except BinanceApiError as e:
                    if e.is_unknown_order():
                        # emir borsada YOK — SORGUYLA doğrulandı
                        absent = True
                    else:
                        return _fail("exchange_read_failed", str(e)[:120])
                except ExchangeUnavailable as e:
                    return _fail("exchange_read_failed", str(e)[:120])
        except (ExchangeUnavailable, BinanceApiError) as e:
            # GÖREV 2026-12-09 (P0, Aşama 2.2.F): okuma hatası = emir YOK
            # DEĞİL — doğrulanamıyor (fail-closed). PROTECTED sayılmaz.
            return _fail("exchange_read_failed", str(e)[:120])
        if found is None:
            if absent:
                return {"verified": False, "reason": "not_found",
                        "absent": True, "found": None, "resynced": False}
            return _fail("not_found_unproven")
        # AŞAMA 2 (P0) 2026-11-28 — S2-A: yalnız ÇALIŞAN (NEW) algo emri
        # doğrulanır. TRIGGERED/FILLED/CANCELED/EXPIRED/REJECTED terminal
        # algo HÂLÂ AKTİF STOP SAYILMAZ; durum okunamıyorsa (alan yok /
        # boş / bilinmeyen) kanıt YOK (fail-closed). open_algo_orders
        # yolu zaten yalnız NEW döndürür; bu kontrol query fallback'in
        # terminal algo'yu P_VERIFIED yapmasını kapatır. P1: terminal
        # durum = emrin AKTİF OLMADIĞININ kanıtı → absent (yeniden
        # yerleşim yoluna çıkabilir; pozisyon durumu _recover_lost_
        # protection'ta positionRisk ile ayrıştırılır).
        fst = found.get("algoStatus") or found.get("status")
        if fst != "NEW":
            if fst:
                return {"verified": False,
                        "reason": f"terminal_status:{fst}",
                        "absent": True, "found": found,
                        "resynced": False}
            return _fail("unknown_status")
        o = self._order_row(cid)
        want = json.loads(o["params"]) if o and o.get("params") else {}
        trig = found.get("triggerPrice") or found.get("stopPrice")
        try:
            trig_f = float(trig)
        except (TypeError, ValueError):
            return _fail("bad_price")
        # P1 2026-12-17 — S2-A genişletmesi: alan denetimi DB params'ına
        # DEĞİL POZİSYON GERÇEKLİĞİNE karşı yapılır (bayat params'a
        # güvenilmez): yön, tip, çalışma türü, closePosition, sembol VE
        # trigger'ın zarar tarafında olması (LONG: trigger < entry,
        # SHORT: trigger > entry — aksi halde stop HİÇ tetiklenmez, kayıp
        # sınırsız olur). closePosition gerçek yanıtta boolean VEYA
        # "true"/"false" string olabilir.
        expected_side = "SELL" if pos["direction"] > 0 else "BUY"
        fcp = found.get("closePosition")
        fcp_true = fcp is True or (
            isinstance(fcp, str) and fcp.strip().lower() == "true")
        entry_px = float(pos["entry_px"] or 0)
        loss_side_ok = (
            entry_px > 0
            and ((pos["direction"] > 0 and trig_f < entry_px)
                 or (pos["direction"] < 0 and trig_f > entry_px)))
        field_checks = (
            ("symbol", str(found.get("symbol")) == pos["symbol"]),
            ("side", str(found.get("side")) == expected_side),
            ("type", str(found.get("type") or found.get("orderType")
                         or "") == "STOP_MARKET"),
            ("workingType", str(found.get("workingType") or "")
             == "MARK_PRICE"),
            ("closePosition", fcp_true is True),
            ("trigger_loss_side", loss_side_ok),
        )
        for fname, fok in field_checks:
            if not fok:
                return _fail(f"field_mismatch:{fname}")
        # P1 2026-12-17 — trigger eşitliği: Decimal + GERÇEK tickSize
        # (canlı filtreler önce; yoksa yerleşim bağlamı tick'i). Kayıtta
        # triggerPrice YOKSA eşitlik KANITLANAMAZ (fail-closed).
        want_trig = want.get("triggerPrice")
        if want_trig is None:
            return _fail("no_recorded_trigger")
        tick = (self.filters.get(pos["symbol"]) or {}).get("tickSize")
        if tick is None:
            tick = want.get("tickSize")
        tg = tick_grid_equal(trig, want_trig, tick)
        if not tg["ok"]:
            return _fail("no_tick", tg["reason"])
        if not tg["equal"]:
            # GERÇEK fiyat uyuşmazlığı — keyfî tolerans YOK. Önce görünür
            # olay, sonra stop-risk SÖZLEŞMESİ borsa trigger'ıyla sınanır.
            self.rm._event(
                "PROTECTION_TRIGGER_MISMATCH",
                json.dumps({"pos_id": pos_id, "symbol": pos["symbol"],
                            "cid": cid,
                            "algo_id": str(found.get("algoId")),
                            "db_trigger": want_trig,
                            "exchange_trigger": trig,
                            "tick": tick,
                            "grid_db": tg["grid_index_a"],
                            "grid_exchange": tg["grid_index_b"]})[:400])
        # AŞAMA 5.4 §3/§7 — stop sözleşmesi BÜTÜNLÜĞÜ: borsadan ECHO
        # gelen trigger, yerleşim anındaki sözleşme bağlamıyla
        # (params'a yazıldı) yeniden hesaplanır. Tahmini toplam kayıp
        # pozisyonun stop bütçesini yuvarlama toleransını (tick×qty)
        # AŞARSA emir DOĞRULANMAZ — koruma teorik risk sözleşmesini
        # karşılamıyordur → fail-closed çıkış + alarm. Bağlam
        # taşımayan eski kayıtlarda sayısal yeniden kontrol atlanır
        # (alan-birebir doğrulama zaten GEÇTİ; yerleşim formülü aynı).
        cc = self._stop_contract_check(pos, cid, trig_f, want)
        if cc is not None:
            self._update_live_pos(pos_id, protection_status=P_FAILED)
            self.rm._event("STOP_CONTRACT_MISMATCH",
                           f"pos {pos_id} {pos['symbol']} algo {cid} "
                           f"trigger {trig_f}: {cc}")
            self.initiate_risk_exit(pos_id, "STOP_CONTRACT_MISMATCH")
            return _fail("stop_contract_mismatch", cc)
        if not tg["equal"]:
            # uyuşmazlık + sözleşme TUTUYOR: borsadaki stop risk sözleşmesini
            # karşılıyor — DB'deki donuk kopya defter hatasıdır. Kayıt
            # borsanın kabul ettiği gerçek fiyata ATOMİK tazelenir (K1:
            # borsa SL otoritesi). Yeniden doğrulama sonraki turda eşit
            # çıkar; bu turda verified=True yazmak güvenlidir (sözleşme
            # yukarıda KANITLANDI, alan denetimi geçti). BAĞLAM TAŞIMAYAN
            # (5.4 öncesi) kayıtta sözleşme KANITLANAMAZ → tazeleme YOK,
            # fail-closed (belirsizlik eşitlik sayılmaz).
            ctx_keys = ("contractQty", "stopBudget", "entryComm",
                        "estExitComm", "tickSize")
            try:
                ctx_tick_ok = float(want.get("tickSize")) > 0 and \
                    math.isfinite(float(want.get("tickSize")))
            except (TypeError, ValueError):
                ctx_tick_ok = False
            if not all(want.get(k) is not None for k in ctx_keys) \
                    or not ctx_tick_ok:
                return _fail("trigger_mismatch_no_context")
            resync = dict(want)
            resync["triggerPrice"] = trig_f
            resync["triggerPriceSource"] = "exchange_resync"
            resync["exchangeAlgoId"] = str(found.get("algoId"))
            self._upsert_order(cid, "PROTECTION", pos["symbol"], "NEW",
                               pos_id=pos_id,
                               exchange_id=str(found.get("algoId") or ""),
                               result=found, params=resync)
            resynced = True
            self.rm._event(
                "PROTECTION_TRIGGER_RESYNC",
                json.dumps({"pos_id": pos_id, "symbol": pos["symbol"],
                            "cid": cid,
                            "algo_id": str(found.get("algoId")),
                            "old_trigger": want_trig, "new_trigger": trig_f,
                            "tick": tick,
                            "note": "DB kaydı borsanın kabul ettiği "
                                    "fiyata tazelendi (sözleşme doğrulandı)"
                            })[:400])
        self._update_live_pos(pos_id, protection_status=P_VERIFIED)
        self._set_state("first_position_verified", 1)
        self.rm._event("PROTECTION_VERIFIED",
                       f"pos {pos_id} {pos['symbol']} algo {cid} "
                       f"trigger {trig_f}")
        return {"verified": True, "reason": "ok", "absent": False,
                "found": found, "resynced": resynced}

    def _stop_contract_check(self, pos, cid, trig_f, want):
        """AŞAMA 5.4 — koruma emrinin stop-risk SÖZLEŞMESİNİ karşıladığının
        sayısal doğrulaması (§3: teorik hesap ↔ gerçek borsa stop'u).

        Borsadan okunan trigger, yerleşim anındaki bağlamla (contractQty/
        stopBudget/entryComm/estExitComm/fundingAtPlace/tickSize —
        _place_protection params'a yazar) stop_loss_estimate'a verilir;
        tahmini kayıp bütçe + tick×qty toleransını aşarsa ihlal metni
        döner. Bağlam eksikse (5.4 öncesi kayıt) None — kontrol atlanır
        (alan-birebir doğrulama ayrıca zorunludur). None = sözleşme TUTUYOR."""
        try:
            ctx_qty = float(want["contractQty"])
            ctx_budget = float(want["stopBudget"])
            ctx_entry_comm = float(want["entryComm"])
            ctx_exit_comm = float(want["estExitComm"])
            ctx_funding = float(want.get("fundingAtPlace") or 0)
            ctx_tick = float(want["tickSize"])
        except (KeyError, TypeError, ValueError):
            return None            # eski kayıt / bağlam yok — atla
        est = stop_loss_estimate(pos["direction"], ctx_qty, pos["entry_px"],
                                 trig_f, ctx_entry_comm, ctx_exit_comm,
                                 ctx_funding)
        if not est.get("ok"):
            return f"stop_loss_estimate hesaplanamadı: {est.get('reason')}"
        tol = contract_tolerance_usdt(ctx_qty, ctx_tick)
        if tol is None:
            return None            # tolerans kanıtlanamıyor — atla
        if est["loss_usdt"] > ctx_budget + tol:
            return (f"echo trigger {trig_f} → tahmini kayıp "
                    f"{est['loss_usdt']:.6f} USDT > stop bütçesi "
                    f"{ctx_budget:.6f} + tolerans {tol:.6f} (tick×qty)")
        return None

    def _stop_precheck(self, symbol, direction, ref_px, stop_pct, now_ms):
        """AŞAMA 5.4 §3 — dinamik mod GİRİŞ ÖNCESİ stop uygulanabilirlik
        kontrolü. Sigma stop mesafesi (sizing'in kullandığı) güncel mark'ın
        yanlış tarafına düşüyorsa koruma yerleştirilemez → pozisyon AÇMA
        kararı ENGELLENİR. None = engel yok; string = bloker kodu.
        Mark okunamıyorsa engel YOK — yerleşim anındaki borsa reddi
        (-2021 → P_FAILED → risk çıkışı) fail-closed yoludur."""
        if stop_pct is None:
            return "STOP_PRECHECK:stop_pct yok (dinamik mod stop'suz işlem üretemez)"
        if not (isinstance(stop_pct, (int, float))
                and not isinstance(stop_pct, bool)
                and math.isfinite(stop_pct) and stop_pct > 0):
            return f"STOP_PRECHECK:stop_pct={stop_pct!r} geçersiz"
        mark = self.rm._mark(symbol, now_ms)
        if mark is None:
            return None
        stop_est = ref_px * (1 - stop_pct / 100.0) if direction > 0 \
            else ref_px * (1 + stop_pct / 100.0)
        sa = stop_applicable(direction, ref_px, stop_est, mark)
        if sa["ok"] or sa["reason"].startswith("ST_NOT_APPLICABLE"):
            return None
        return f"STOP_PRECHECK_{sa['reason']}"

    def _held_stop_through_risk(self, pos):
        """AŞAMA 5.4 §4 — pozisyonun stop'a KADAR gerçekleşebilecek zarar
        tahmini (koruma emrinin GERÇEK trigger'ından, yerleşim bağlamıyla).

        Dönüş (risk_usdt, etiket): koruma emri/param okunamazsa
        konservatif stop bütçesi (position_stop_budget — üst sınır)
        ETİKETLE döner — eksik veri riski SIFIR SAYMAZ (görev §4)."""
        try:
            lp = self._live_pos_row(pos["pos_id"])
            cid = (lp or {}).get("protection_client_id")
            o = self._order_row(cid) if cid else None
            want = (json.loads(o["params"])
                    if o is not None and o.get("params") else {})
            est = stop_loss_estimate(
                pos["direction"], float(want["contractQty"]),
                pos["entry_px"], float(want["triggerPrice"]),
                float(want["entryComm"]), float(want["estExitComm"]),
                float(want.get("fundingAtPlace") or 0))
            if est.get("ok"):
                return float(est["loss_usdt"]), "protection_trigger"
        except (KeyError, TypeError, ValueError):
            pass
        return position_stop_budget(pos), \
            "budget_fallback(konservatif ust sinir)"

    # =========================================================================
    # POZİSYON BAZLI RİSK ÇIKIŞI (§2.1) — H1 flip BEKLEMEZ
    # =========================================================================
    def initiate_risk_exit(self, pos_id, reason):
        """-5 USDT (veya koruma/limit ihlali) → EXIT_PENDING → reduce-only
        çıkış. Gerçek miktar positionRisk'ten okunur (F-g)."""
        now = self._now()
        lp = self._live_pos_row(pos_id)
        if lp is None:
            pos = self.rm._pos(pos_id)
            self._db_execute("INSERT OR REPLACE INTO live_positions "
                            "(pos_id, symbol, protection_status, exit_status,"
                            " updated_ts) VALUES (?,?,?,?,?)",
                            (pos_id, pos["symbol"], P_PENDING, X_NONE, now))
            self._db_commit()
            lp = self._live_pos_row(pos_id)
        if lp["exit_status"] in (X_PENDING, X_UNKNOWN, X_PARTIAL, X_UNCONFIRMED,
                                 X_CONFIRMED):
            return {"pos_id": pos_id, "note": f"çıkış akışı zaten "
                    f"{lp['exit_status']}"}
        pos = self.rm._pos(pos_id)
        try:
            amt = self._exchange_amt(pos["symbol"])
        except (ExchangeUnavailable, BinanceApiError) as e:
            # kesinti/kimlik hatası: flat İDDİA EDİLMEZ — bekle (§3 bağlantı
            # kesilirse). GÖREV 2026-12-09 (P0): BinanceApiError da aynı
            # fail-closed yolu izler (çıkış X_UNCONFIRMED — sonraki tick).
            self._update_live_pos(pos_id, exit_status=X_UNCONFIRMED,
                                  exit_reason=f"{reason} (feed down: {e})")
            self.rm._event("EXIT_PENDING_UNCONFIRMED",
                           f"pos {pos_id} {reason} — positionRisk okunamadı")
            return {"pos_id": pos_id, "status": X_UNCONFIRMED}
        if amt is None:
            self._update_live_pos(pos_id, exit_status=X_UNCONFIRMED,
                                  exit_reason=reason)
            return {"pos_id": pos_id, "status": X_UNCONFIRMED}
        if abs(amt) < 1e-12:
            # zaten flat (koruma tetiklenmiş olabilir) → çöz
            resolved = self._resolve_unexpected_flat(pos, {})
            return {"pos_id": pos_id, "note": "borsa zaten flat",
                    "resolved": resolved}
        self._submit_exit(pos_id, abs(amt), reason)
        lp = self._live_pos_row(pos_id)
        return {"pos_id": pos_id, "status": lp["exit_status"],
                "reason": reason}

    def _submit_exit(self, pos_id, qty, reason):
        """Reduce-only MARKET çıkış — yeni idempotent intent (yalnızca
        DOĞRULANMIŞ kalan miktar için). Körlemesine tekrar POST edilmez."""
        pos = self.rm._pos(pos_id)
        symbol, direction = pos["symbol"], pos["direction"]
        side = "SELL" if direction > 0 else "BUY"
        f = self.filters.get(symbol) or {}
        step = float(f.get("stepSize") or 0) or None
        if step:
            qty = math.floor(qty / step) * step
            prec = int(f.get("quantityPrecision", 8))
            qty_str = f"{qty:.{prec}f}"
        else:
            qty_str = f"{qty:.8f}"
        attempt = (self._db_fetchone(
            "SELECT COALESCE(MAX(attempt),0)+1 FROM live_orders WHERE "
            "kind='EXIT' AND pos_id=?", (pos_id,))[0])
        cid = f"{CLIENT_PREFIX}X{pos_id}n{attempt}"
        self._upsert_order(cid, "EXIT", symbol, O_INTENT, pos_id=pos_id,
                           attempt=attempt,
                           params={"side": side, "quantity": qty_str,
                                   "reduceOnly": True, "type": "MARKET"})
        self._update_live_pos(pos_id, exit_client_id=cid, exit_status=X_PENDING,
                              exit_reason=reason)
        try:
            self.rm.note_exit_audit(
                pos_id, cid, symbol=symbol, side=side, exit_reason=reason,
                requested_qty=float(qty_str), created_at=self._now())
        except Exception:
            pass
        self.rm._event("EXIT_INTENT",
                       f"pos {pos_id} {symbol} qty {qty_str} reason {reason}")
        try:
            # AŞAMA 5.5 (R3/R4/R7): çıkış emri de TEK gönderim kapısından —
            # reduceOnly=true → REDUCE sınıfı → yetkiye/pause'a bağımlı
            # DEĞİL (R7: EXIT bağımsızlığı)
            resp = self._submit_exchange_order(
                symbol, side, "MARKET", quantity=qty_str, reduce_only=True,
                client_order_id=cid, intent="EXIT")
        except UnknownResult as e:
            self._upsert_order(cid, "EXIT", symbol, O_UNKNOWN, pos_id=pos_id,
                               attempt=attempt, result={"error": str(e)})
            self._update_live_pos(pos_id, exit_status=X_UNKNOWN)
            self.rm._event("EXIT_UNKNOWN",
                           f"pos {pos_id} {cid} — client id ile çözülecek")
            return cid
        except BinanceApiError as e:
            self._upsert_order(cid, "EXIT", symbol, O_REJECTED, pos_id=pos_id,
                               attempt=attempt,
                               result={"code": e.code, "msg": e.msg})
            # -2022 reduceOnly reddi: pozisyon zaten flat olabilir → yeniden
            # sorgula (körlemesine tekrar gönderme)
            self._update_live_pos(pos_id, exit_status=X_UNCONFIRMED)
            self.rm._event("EXIT_REJECTED", f"pos {pos_id} {e}")
            return cid
        self._upsert_order(cid, "EXIT", symbol, resp.get("status", O_SUBMITTED),
                           pos_id=pos_id, attempt=attempt,
                           exchange_id=str(resp.get("orderId")), result=resp)
        try:
            exq = float(resp.get("executedQty") or 0)
            req = float(qty_str)
            self.rm.note_exit_audit(
                pos_id, cid, exchange_order_id=str(resp.get("orderId")),
                executed_qty=exq, remaining_qty=max(0.0, req - exq),
                avg_exit_price=(float(resp.get("avgPrice") or 0) or None),
                submitted_at=self._now(),
                final_state=str(resp.get("status") or O_SUBMITTED))
        except Exception:
            pass
        if resp.get("status") == O_FILLED:
            self._check_flat_and_finalize(pos_id)
        elif resp.get("status") == O_PARTIAL:
            self._update_live_pos(pos_id, exit_status=X_PARTIAL)
        else:
            self._update_live_pos(pos_id, exit_status=X_PENDING)
        return cid

    def _check_flat_and_finalize(self, pos_id):
        """FLAT doğrulaması positionRisk ile (§2.1 adım 12-13; F-b).
        Flat DOĞRULANMADAN CLOSED yazılmaz."""
        pos = self.rm._pos(pos_id)
        if pos["status"] == "CLOSED":
            return True                # zaten kapatıldı — üzerine yazma
        try:
            amt = self._exchange_amt(pos["symbol"])
        except (ExchangeUnavailable, BinanceApiError):
            # GÖREV 2026-12-09 (P0): okunamayan durumda flat İDDİA EDİLMEZ
            # (F-b) — BinanceApiError da dahil; sahte CLOSED yazımı YOK.
            self._update_live_pos(pos_id, exit_status=X_UNCONFIRMED)
            return False
        if amt is None or abs(amt) >= 1e-12:
            return False
        lp = self._live_pos_row(pos_id)
        exit_px, exit_comm = None, 0.0
        cid = lp.get("exit_client_id")
        if cid:
            o = self._order_row(cid)
            if o and o.get("result"):
                r = json.loads(o["result"])
                exit_px = float(r.get("avgPrice") or 0) or None
                # AŞAMA 5.2: RESULT yanıtı fills[]/commission taşımaz →
                # 0 DEĞİL muhafazakâr taker tahmini (bkz.
                # _exit_comm_from_response)
                exit_comm = self._exit_comm_from_response(
                    r, float(r.get("executedQty") or 0) * (exit_px or 0),
                    cid, pos["symbol"])
                exit_comm_status = "ESTIMATED"
        if exit_px is None:
            # FORENSİK 2026-11-29 (ENA pos 1): kanıt kalitesi yükseltildi.
            # Eski gevşek fallback defter entry_ts penceresini kullanıyordu
            # — benimsenmiş pozisyonda entry_ts BENİMSEME saati olduğundan
            # kapanış fill'i pencere DIŞINDA kalır, nötr fiyatla (realized
            # 0) YANLIŞ muhasebe yazılırdı. Yeni sıra: ENTRY kaydı varsa
            # strict matcher (gerçek fill penceresi + tam-kapanış miktar
            # kanıtı + VWAP); sonra gevşek fallback — o da GERÇEK fill
            # zamanı penceresiyle; en son nötr fiyat (tasarım korunur).
            matched = None
            if self._entry_order_row(pos_id) is not None:
                matched = self._match_close_fills_from_history(pos)
            if matched is not None:
                exit_px, exit_comm, close_ts = matched
                self._finalize_close(pos, exit_px, exit_comm, close_ts,
                                     source="flat_verified",
                                     exit_comm_status="CONFIRMED")
                return True
            window_start = self._entry_window_start(pos)
            try:
                trades = self.exchange.user_trades(pos["symbol"],
                                                   start_ms=window_start)
                closes = [t for t in trades
                          if int(t.get("time", 0)) > window_start
                          and t.get("buyer", False) != (pos["direction"] > 0)]
                if closes:
                    exit_px = float(closes[-1]["price"])
                    exit_comm = sum(float(t.get("commission", 0))
                                    for t in closes)
                    exit_comm_status = "CONFIRMED"
            except (ExchangeUnavailable, BinanceApiError):
                pass
        if exit_px is None:
            exit_px = pos["entry_px"]      # kanıt yok: nötr fiyatla kapat,
            exit_comm = exit_comm          # durum yine kayda geçer
        self._finalize_close(pos, exit_px, exit_comm, self._now(),
                             source="flat_verified",
                             exit_comm_status=locals().get(
                                 "exit_comm_status", "ESTIMATED"))
        return True

    def _finalize_close(self, pos, exit_px, exit_comm, now_ms, source="",
                        exit_comm_status="UNKNOWN"):
        """Kapanış muhasebesi — GÖREV 2026-11-28 kusur B: ATOMİK çift
        kapanış koruması. Muhasebenin TAMAMI (status→CLOSED + exit_px/
        exit_ts/exit_comm/realized) TEK koşullu UPDATE'te yapılır
        (compare-and-set: WHERE pos_id=? AND status IN ('OPEN',
        'SAFE_EXIT')). rowcount != 1 → pozisyon zaten kapatılmış: PnL,
        ledger kapanışı, POSITION_CLOSED event'i, risk toplamı ve koruma
        temizliği TEKRARLANMAZ (None döner). Eşzamanlı iki çağrıdan
        yalnız BİRİ geçer — koruma bellek-durumu kontrolü değil,
        veritabanı koşuludur (aynı sqlite bağlantısı self._lock altında
        serileşir; ikinci UPDATE kapatılmış satırı eşleştiremez).

        GÖREV 2026-11-28 C (commit-sonrası dayanıklılık): X_CONFIRMED
        işareti (live_positions.exit_status) muhasebe UPDATE'i ile AYNI
        SQLite transaction'ında yazılır ve tek commit ile kalıcılaşır —
        işaret muhasebeden ASLA kopamaz (commit öncesi çökme → rollback,
        pozisyon OPEN kalır, sonraki döngü temiz retry; commit sonrası
        çökme → ikisi de kalıcı). _progress_exit X_CONFIRMED gördüğü
        pozisyonu atlar → yarı-kalıp işaret çıkış akışını TEKRAR
        ilerletmez. Commit SONRASI adımlar farklı bağlantı (rm.db) veya
        DIŞ Binance API oldukları için aynı transaction'a ALINAMAZ:
          - rm.enforce: idempotent, her risk tick'inde DB'den yeniden
            hesaplanır → sonraki tick toparlar (kural 9 korunur);
          - POSITION_CLOSED event'i: temizlikten ÖNCE yazılır — P_CLEANUP
            pending'i varken kaybolduysa recovery (kalan-temizlik taraması)
            yokluğu tespit edip YENİDEN yazar (denetim izi kaybı kapanır);
          - koruma temizliği: dış DELETE (cancel_algo_order) —
            DOĞRULAMALI akış (`_cleanup_protection_verified`); tamamlanana
            kadar P_CLEANUP pending'i KALICI olarak durur (restart sonrası
            görülür; Binance erişilemezse sonraki döngü yeniden dener).

        Not: rm.close_position (canary_risk) koşulsuz UPDATE'tir; koşullu
        güncelleme görev kapsamı gereği burada, canary_live katmanında
        uygulanır. UPDATE + commit + enforce sırası rm.close_position
        ile birebir korunur (realized formülü de aynı)."""
        realized = (pos["direction"] * pos["units"] *
                    (exit_px - pos["entry_px"]))
        # GÖREV 2026-11-28 (kusur 1): koşullu positions UPDATE + rowcount
        # kontrolü + live_positions işaretleri + TEK commit aynı
        # `with self._lock:` kritik bölümünde. `_db_execute`/`_update_live_pos`
        # RLock'u reentrant edinir. Eski yapıda UPDATE ile lock bloğu arasında
        # boşluk vardı: `_db_execute` kilidi bırakıyordu ve başka thread aynı
        # SQLite bağlantısında commit yapan işlem (_set_state/_upsert_order)
        # yaparak positions.status=CLOSED'ı X_CONFIRMED/P_CLEANUP yazılmadan
        # kalıcı hale getirebiliyordu. Artık UPDATE'ten commit'e kadar kilit
        # sürekli tutulur — araya girip transaction'ı commit etmek imkânsız.
        with self._lock:
            try:
                cur = self._db_execute(
                    "UPDATE positions SET status='CLOSED', exit_px=?, "
                    "exit_ts=?, exit_comm=?, exit_comm_status=?, realized=? "
                    "WHERE pos_id=? AND status IN ('OPEN','SAFE_EXIT')",
                    (exit_px, now_ms, exit_comm, exit_comm_status, realized,
                     pos["pos_id"]))
                if cur.rowcount != 1:
                    # AŞAMA 10 (2026-11-29): 0 satırlık UPDATE bile deferred
                    # yazma transaction'ı AÇAR — kapatılmazsa self.db'nin
                    # dosya kilidi açık kalır ve AYRI bağlantı rm.db'nin
                    # (canary_risk; default 5sn busy timeout) yazıları
                    # 'database is locked' ile düşer (kanıt:
                    # test_concurrent_finalize_single_winner — kazanan
                    # rm._event'te kilit hatası alıyordu). rollback işlem
                    # yapmaz (0 satır), yalnız transaction'ı kapatır.
                    self._db_rollback()
                    return None      # zaten CLOSED — hiçbir yan etki YOK
                # cleanup_cid + P_CLEANUP işareti aynı korumalı
                # transaction'dan okunur/yazılır (işaret muhasebeden
                # kopamaz; recovery bu işaretten kalan işi bulur)
                lp = self._live_pos_row(pos["pos_id"]) or {}
                cleanup_cid = lp.get("protection_client_id")
                fields = {"exit_status": X_CONFIRMED}
                if cleanup_cid:
                    # koruma emri temizlenene kadar iş PENDING
                    fields["protection_status"] = P_CLEANUP
                self._update_live_pos(pos["pos_id"], commit=False, **fields)
                self._db_commit()
            except Exception:
                self._db_rollback()   # muhasebe + işaretler hep birlikte geri
                raise
        # ---- commit SONRASI (farklı bağlantı / dış API) -------------------
        # R3-P0 (2026-12-09): kural-9 yeniden değerlendirmesi istisna
        # korumalı — muhasebe ZATEN commit edildi; enforce kırıkken burada
        # patlamak kapanan pozisyonun EXIT akışını (initiate_risk_exit
        # çağıranlarını) düşürür ve POSITION_CLOSED olayını + koruma
        # temizliğini kaybettirir. Yeniden değerlendirme idempotent:
        # sonraki risk tick'i toparlar (yukarıdaki docstring sözleşmesi).
        # Hata görünür şekilde not edilir → kalıcı ENTRY kilidi set olur.
        try:
            self.rm.enforce(now_ms)  # risk azaltan kapanış (kural 9) — tek kez
        except Exception as e:
            try:
                self._note_protection_loop_failure(
                    "ENFORCE_ERROR", "enforce_fail_consecutive", e)
            except Exception:
                # sayaç yazımı da patladı — muhasebe zarar GÖRMEDİ; hata
                # cyc/jsonl kayıtlarında zaten görünür olacak
                pass
        self.rm._event("POSITION_CLOSED",
                       f"pos {pos['pos_id']} {pos['symbol']} realized "
                       f"{realized:.6f} exit_px {exit_px} ({source})")
        # F-a: flat DOĞRULANDIKTAN SONRA koruma emrini güvenli temizle —
        # DOĞRULAMALI akış; başarısızsa P_CLEANUP pending KALIR (recovery)
        if cleanup_cid:
            self._cleanup_protection_verified(
                pos["pos_id"], lp.get("symbol") or pos["symbol"], cleanup_cid)
        self._record_exit_audit_final(pos, exit_px, exit_comm, realized,
                                      exit_comm_status, now_ms)
        return realized

    def _record_exit_audit_final(self, pos, exit_px, exit_comm, realized,
                                 exit_comm_status, now_ms):
        """EXIT audit satirini final kapanisla tamamla (idempotent).
        Post-fill gercek degerler userTrades'ten alinir; yoksa tahmin.
        funding toplami funding tablosundan gelir (ikinci kez yazilmaz)."""
        pos_id = pos["pos_id"]
        lp = self._live_pos_row(pos_id) or {}
        cid = lp.get("exit_client_id") or f"external-pos{pos_id}"
        try:
            fund = self.rm.db.execute(
                "SELECT COALESCE(SUM(amount),0) FROM funding WHERE pos_id=?",
                (pos_id,)).fetchone()[0]
        except Exception:
            fund = 0.0
        # review fix: net'i post-commit DB satirindan hesapla (pos pre-snapshot
        # olabilir); realized=0.0 falsy fallback'i yerine live deger.
        live_pos = {}
        try:
            live_pos = self.rm._pos(pos_id) or {}
        except Exception:
            live_pos = {}
        base_realized = live_pos.get("realized")
        if base_realized is None:
            base_realized = realized
        base_entry = live_pos.get("entry_comm")
        if base_entry is None:
            base_entry = pos.get("entry_comm") or 0
        net = (base_realized - base_entry - (exit_comm or 0) + (fund or 0))
        # review fix: kapanis kaniti tahmine dayaniyorsa final_state
        # "CONFIRMED" YAZILMAZ (kanit-durumu dogru raporlanir).
        _final_state = ("CONFIRMED" if exit_comm_status == "CONFIRMED"
                        else "ESTIMATED_FEE")
        try:
            self.rm.note_exit_audit(
                pos_id, cid, symbol=pos["symbol"], side=(
                    "SELL" if pos["direction"] > 0 else "BUY"),
                exit_reason=lp.get("exit_reason"), requested_qty=abs(pos["units"]),
                executed_qty=abs(pos["units"]), remaining_qty=0.0,
                avg_exit_price=exit_px, realized_pnl=realized,
                commission=exit_comm, funding=fund, net_realized_pnl=net,
                confirmed_at=now_ms, final_state=_final_state,
                exchange_order_id=(self._order_row(cid) or {}).get(
                    "exchange_id") if cid else None)
        except Exception:
            pass

    def _cleanup_protection_after_flat(self, pos_id):
        """Flat doğrulanan pozisyonun koruma emrini temizle (§3 adım 10;
        F-a). GÖREV 2026-11-28 recovery: artık DOĞRULAMALI akışın
        (`_cleanup_protection_verified`) sarmalayıcısı — eski uygulamanın
        'kanıt yoksa tetiklenmiş kabul' varsayımı kaldırıldı; emrin gerçek
        durumu Binance'ten salt-okunur sorguyla doğrulanır."""
        lp = self._live_pos_row(pos_id)
        if not lp:
            return
        cid = lp.get("protection_client_id")
        if not cid:
            return
        return self._cleanup_protection_verified(pos_id, lp["symbol"], cid)

    def _verify_linked_order(self, symbol, actual_oid, direction=None):
        """TRIGGERED/FILLED algo'nun actualOrderId ile bağlı normal emrini
        SALT-OKUNUR sorgula ve kimliğini doğrula (GÖREV 2026-11-28 kusur 2
        + algo-FILLED düzeltmesi + katı alan düzeltmesi). Dönüş:
        DOĞRULANMIŞ emir dict'i veya None (sorgu hatası / kimlik reddi /
        yanıt tanınmadı → çağıran pending korur — fail-closed).

        Kimlik doğrulaması: sorgulanan orderId + symbol yanıtta BİREBİR
        eşleşmeli (başka sembole/orderId'ye ait emir RED). direction
        verildiyse KESİN doğrulama: (a) yön yalnız -1/+1 kabul — başka
        değer fail-closed red; (b) side ZORUNLU, BUY/SELL olmalı ve
        pozisyonun KAPANIŞ yönüyle birebir eşleşmeli (SHORT→BUY,
        LONG→SELL; eksik/boş/bilinmeyen/ters RED); (c) positionSide
        ZORUNLU — BOTH yalnız yanıtta AÇIKÇA varsa kabul (tek-yönlü
        mod), LONG/SHORT pozisyon tarafıyla birebir eşleşmeli; eksik/
        boş/bilinmeyen RED (gerçek GET /fapi/v1/order yanıtı side ve
        positionSide'ı HER ZAMAN taşır). clientOrderId yanıtta varsa
        kayda alınır; bizim defterimizde aynı clientOrderId'li ve FARKLI
        exchange_id'li emir varsa kimlik ÇELİŞKİSİ → red (emri algo
        motoru yerleştirdi — bizim başka emrimizin kimliğini taşıyamaz)."""
        try:
            o = self.exchange.query_order(symbol=symbol, order_id=actual_oid)
        except (ExchangeUnavailable, BinanceApiError):
            return None          # sorgu başarısız → kanıt YOK (pending)
        if not isinstance(o, dict):
            return None
        if str(o.get("orderId") or "") != str(actual_oid) or \
                o.get("symbol") != symbol:
            return None          # başka emir — kimlik reddi
        if direction is not None:
            # DB'den gelen yön yalnız GERÇEK tam sayı -1/+1 kabul —
            # True/False (True==1), 1.0 float, 0, bilinmeyen, bozuk →
            # fail-closed red (ek talimat madde 4)
            if not _direction_ok(direction):
                return None
            # side ZORUNLU ve kesin: eksik/None/boş/bilinmeyen değer RED
            # (gerçek GET /fapi/v1/order yanıtı side'ı HER ZAMAN taşır);
            # pozisyonun KAPANIŞ yönüyle birebir — SHORT pozisyon BUY,
            # LONG pozisyon SELL ile kapanır
            side = o.get("side")
            if side not in ("BUY", "SELL"):
                return None
            if side != ("BUY" if direction < 0 else "SELL"):
                return None      # yön çelişkisi → red
            # positionSide ZORUNLU ve kesin: BOTH yalnız yanıtta AÇIKÇA
            # varsa kabul (tek-yönlü mod); LONG/SHORT hedge modu — pozisyon
            # tarafıyla birebir; eksik/boş/bilinmeyen RED
            pside = o.get("positionSide")
            if pside == "BOTH":
                pass             # açık BOTH → tek-yönlü mod, kabul
            elif pside in ("LONG", "SHORT"):
                if pside != ("SHORT" if direction < 0 else "LONG"):
                    return None  # taraf çelişkisi → red
            else:
                return None      # eksik/boş/bilinmeyen → red
        coid = o.get("clientOrderId")
        if coid:
            row = self._order_row(coid)
            if row is not None and row["exchange_id"] not in \
                    (None, "", str(actual_oid)):
                return None      # clientOrderId bizim başka emrimizde — çelişki
        return o

    def _finalize_algo_terminal(self, pos_id, symbol, cid, st, algo):
        """Algo terminal durumu (TRIGGERED/FILLED) için DOĞRULAMALI nihai
        durum yazımı (GÖREV 2026-11-28 kusur 2 + algo-FILLED düzeltmesi).
        Dönüş: True = temizlik tamam; False = pending korunur.

        TRIGGERED ve FILLED durumlarının İKİSİ de aynı bağımsız normal
        emir doğrulama zincirinden geçer — sorgusuz başarı yolu TAMAMEN
        KALDIRILDI (önceki görevin şartı: algo FILLED semantiği resmî
        şemadan kesin doğrulanamıyorsa normal emir SORGULANMADAN cleanup
        tamamlanmış SAYILMAZ). Binance Query Algo Order şemasında tetiklenen
        normal emir yalnız actualOrderId ile bildirilir (yanıtta plain
        orderId alanı YOKTUR) — actualOrderId ZORUNLUDUR; bağlı emir
        query_order ile sorgulanır: NEW/PARTIALLY_FILLED → AÇIK emir →
        cleanup TAMAM DEĞİL (pending); FILLED → P_TRIGGERED;
        CANCELED/EXPIRED/REJECTED → canlı emir kalmadı → P_CANCELED
        (mevcut enum mimarisi: koruma satırı için O_TRIGGERED/O_CANCELED)."""
        # actualOrderId ZORUNLU (eksik/boş/sıfır/geçersiz → tetiklenen
        # emir kanıtı YOK → pending) — TRIGGERED ve FILLED için ORTAK
        actual_oid = algo.get("actualOrderId")
        if actual_oid is None:
            return False
        try:
            actual_oid_n = int(str(actual_oid).strip())
        except (TypeError, ValueError):
            return False
        if actual_oid_n <= 0:
            return False
        # pozisyon yönü — side/positionSide doğrulaması için (satır yoksa
        # fail-closed: pending)
        prow = self._db_fetchone(
            "SELECT direction FROM positions WHERE pos_id=?",
            (pos_id,))
        if not prow:
            return False
        o = self._verify_linked_order(symbol, actual_oid_n,
                                      direction=prow[0])
        if o is None:
            return False         # sorgu hatası / kimlik reddi → pending
        lst = o.get("status")
        proof = {"actualOrderId": str(actual_oid_n),
                 "linkedClientOrderId": o.get("clientOrderId") or "",
                 "linkedStatus": lst}
        if lst == "FILLED":
            # tetiklenen koruma emri GERÇEKLEŞTİ — yanlış canceled YAZILMAZ
            self._upsert_order(cid, "PROTECTION", symbol, O_TRIGGERED,
                               pos_id=pos_id, result=proof)
            self._update_live_pos(pos_id, protection_status=P_TRIGGERED)
            return True
        if lst in ("CANCELED", "EXPIRED", "REJECTED"):
            # tetiklendi ama bağlı emir kapanmış — borsada canlı emir YOK
            self._upsert_order(cid, "PROTECTION", symbol, O_CANCELED,
                               pos_id=pos_id, result=proof)
            self._update_live_pos(pos_id, protection_status=P_CANCELED)
            return True
        # NEW / PARTIALLY_FILLED / bilinmeyen durum → bağlı emir AÇIK
        return False             # cleanup tamam DEĞİL — pending korunur

    def _cleanup_protection_verified(self, pos_id, symbol, cid):
        """Koruma emri temizliği — DOĞRULAMALI ve idempotent (GÖREV
        2026-11-28 recovery). Yalnızca verilen pos_id/symbol/cid üçlüsü
        üzerinde çalışır; kimlikler DB'den YENİDEN doğrulanır; emrin
        gerçek durumu Binance'ten SORGULANIR — iptal sonucu ASLA
        varsayılmaz, yanlış nihai durum YAZILMAZ.

        Dönüş: True = temizlik tamam (doğrulanmış nihai durum yazıldı,
        P_CLEANUP temizlendi); False = bekleyen (Binance erişilemedi /
        sonuç bilinmiyor) — P_CLEANUP KORUNUR, sonraki döngü ya da
        restart sonrası recovery yeniden dener."""
        # kural 10: pozisyon CLOSED değilse temizlik YOK
        row = self._db_fetchone(
            "SELECT status FROM positions WHERE pos_id=?",
            (pos_id,))
        if not row or row[0] != "CLOSED":
            return False
        # kural 4: yalnız bu pos_id/symbol/cid — defter kimliği yeniden oku
        lp = self._live_pos_row(pos_id)
        if not lp or lp.get("protection_client_id") != cid or \
                lp.get("symbol") != symbol:
            return False
        # kural 5: emrin GERÇEK durumu — salt-okunur sorgu (varsayım YOK)
        try:
            algo = self.exchange.query_algo_order(symbol=symbol,
                                                  client_algo_id=cid)
        except ExchangeUnavailable:
            return False           # kural 7: erişilemiyor → pending KALIR
        except BinanceApiError as e:
            if e.is_unknown_order():
                # emir borsada YOK — SORGU ile doğrulandı; canlı emir
                # kalmadı (nihai durum: iptal/hiç yok)
                self._upsert_order(cid, "PROTECTION", symbol, O_CANCELED,
                                   pos_id=pos_id,
                                   result={"code": e.code, "msg": e.msg,
                                           "note": "not on exchange "
                                                   "(query-verified)"})
                self._update_live_pos(pos_id, protection_status=P_CANCELED)
                return True
            return False           # bilinmeyen hata → pending korunur
        if not isinstance(algo, dict):
            return False
        st = algo.get("algoStatus") or algo.get("status")
        # kural 6: zaten terminal durumda → iptal GEREKMEZ; GERÇEK durum
        # yazılır (yanlış canceled YAZILMAZ)
        if st in ("TRIGGERED", "FILLED"):
            # GÖREV 2026-11-28 (kusur 2 + algo-FILLED düzeltmesi):
            # TRIGGERED ve FILLED → bağlı normal emrin GERÇEK durumu
            # actualOrderId üzerinden salt-okunur sorguyla doğrulanır;
            # sorgusuz başarı yolu YOK (bkz. _finalize_algo_terminal)
            return self._finalize_algo_terminal(pos_id, symbol, cid, st,
                                                algo)
        if st in ("CANCELED", "EXPIRED", "REJECTED"):
            self._upsert_order(cid, "PROTECTION", symbol, O_CANCELED,
                               pos_id=pos_id)
            self._update_live_pos(pos_id, protection_status=P_CANCELED)
            return True
        # hâlâ CANLI (NEW vb.) → iptal et; sonucu DOĞRULA
        try:
            self.exchange.cancel_algo_order(symbol=symbol,
                                            client_algo_id=cid)
        except BinanceApiError as e:
            if not e.is_unknown_order():
                self.rm._event("PROTECTION_CANCEL_ERROR",
                               f"pos {pos_id} {cid} {e}")
                return False      # pending korunur — sonraki döngü retry
            # cancel/fill yarışı: emir yok — nihai durumu TEKRAR SORGULA
            # (kural 5: varsayım YOK; kanıt gelmezse pending kalır)
            try:
                q = self.exchange.query_algo_order(symbol=symbol,
                                                   client_algo_id=cid)
            except (ExchangeUnavailable, BinanceApiError):
                return False
            qst = (q.get("algoStatus") or q.get("status")) \
                if isinstance(q, dict) else None
            if qst in ("TRIGGERED", "FILLED"):
                # kusur 2: yarış sonrası TRIGGERED/FILLED da aynı
                # DOĞRULAMALI zincirle işlenir (bağlı normal emir sorgulanır)
                return self._finalize_algo_terminal(pos_id, symbol, cid,
                                                    qst, q)
            if qst in ("CANCELED", "EXPIRED", "REJECTED"):
                self._upsert_order(cid, "PROTECTION", symbol, O_CANCELED,
                                   pos_id=pos_id)
                self._update_live_pos(pos_id, protection_status=P_CANCELED)
                return True
            return False          # durum bilinmiyor → pending korunur
        except UnknownResult:
            return False          # iptal sonucu bilinmiyor → pending;
            # sonraki denemede sorgu terminal durumu gösterir (idempotent)
        # iptal başarılı (DELETE yanıtı onayladı) → nihai durum
        self._upsert_order(cid, "PROTECTION", symbol, O_CANCELED,
                           pos_id=pos_id)
        self._update_live_pos(pos_id, protection_status=P_CANCELED)
        return True

    def recover_pending_protection_cleanups(self, now_ms=None):
        """GÖREV 2026-11-28 recovery — commit sonrası koruma temizliği
        KALAN İŞ taraması. `_finalize_close` muhasebeyi commit ettikten
        sonra servis kesilirse / temizlik başarısız olursa, CLOSED
        pozisyonun koruma emri borsada yatık kalabilir (aynı sembolde
        yeni pozisyon için tehlike — kural 9). Pending işaret
        (live_positions.protection_status = P_CLEANUP) muhasebe kapanışıyla
        AYNI transaction'da yazıldığından restart sonrası GÖRÜNÜR.

        Bu akış normal pozisyon yönetiminden AYRI ve açıkça tanımlıdır:
        _progress_exit'in X_CONFIRMED atlama davranışı DEĞİŞMEZ; yalnız
        CLOSED + P_CLEANUP satırları işlenir. İki çağrı yolu da (startup
        + risk döngüsü) idempotent: _cleanup_lock eşzamanlı çağrıları
        serileştirir, işlenmiş satır P_CLEANUP olmadığından yeniden
        seçilmez.

        Ek denetim toparlaması: pending satırda POSITION_CLOSED event'i
        kaybolmuşsa (commit ile event arasında kesinti) muhasebe satırından
        YENİDEN yazılır (varlık kontrolüyle — çift kayıt YOK)."""
        now = now_ms if now_ms is not None else self._now()
        with self._cleanup_lock:
            rows = self._db_fetchall(
                "SELECT lp.pos_id, lp.symbol, lp.protection_client_id "
                "FROM live_positions lp JOIN positions p "
                "ON p.pos_id = lp.pos_id "
                "WHERE lp.protection_status=? AND p.status='CLOSED'",
                (P_CLEANUP,))
            done = []
            for pos_id, symbol, cid in rows:
                # önce denetim izi: POSITION_CLOSED kaybolduysa yeniden yaz
                self._ensure_position_closed_event(pos_id, symbol)
                ok = self._cleanup_protection_verified(pos_id, symbol, cid)
                done.append({"pos_id": pos_id, "cid": cid, "done": ok})
            if done:
                self.rm._event(
                    "PROTECTION_CLEANUP_RECOVERY",
                    json.dumps({"t": now, "items": done})[:400])
            return done

    def _ensure_position_closed_event(self, pos_id, symbol):
        """PENDING temizliği olan CLOSED pozisyonun POSITION_CLOSED denetim
        kaydı yoksa (commit→event arası kesinti) muhasebe satırından
        YENİDEN yaz. Varlık kontrolü idempotent — çift kayıt YOK."""
        n = self._db_fetchone(
            "SELECT COUNT(*) FROM risk_events WHERE kind='POSITION_CLOSED' "
            "AND detail LIKE ?", (f"%pos {pos_id} {symbol}%",))
        if n and n[0] > 0:
            return
        row = self._db_fetchone(
            "SELECT realized, exit_px FROM positions WHERE pos_id=? AND "
            "status='CLOSED'", (pos_id,))
        if not row:
            return
        self.rm._event(
            "POSITION_CLOSED",
            f"pos {pos_id} {symbol} realized {row[0]:.6f} "
            f"exit_px {row[1]} (recovered)")

    # ---- UNKNOWN / partial çözümleme (§2.3) ---------------------------------
    def _resolve_entry_order(self, cid, symbol):
        """ENTRY UNKNOWN/SUBMITTED → client id ile sorgu; körlemesine tekrar
        POST edilmez. GÖREV 2026-11-27 kusur 1 (ENA vakası): status=FILLED
        ama defterde pos_id'si olmayan emirler de burada yeniden ele alınır
        — fill kaybı (deftersiz + korumasız pozisyon) kapanmaz kalmasın.

        Bağımsız diff incelemesi C-1: bu metod RISK iş parçacığından
        çağrılır; try_entry (strateji iş parçacığı) aynı emri _entry_lock
        ALTINDA işlerken bu yol kilitsiz aynı fill'i İKİNCİ KEZ deftere
        yazabilir (çift pozisyon + çift koruma). Tüm çözümleme bu kilit
        altında serileştirilir (RLock — try_entry zaten tutuyorsa aynı
        iş parçacığında reentrant, kilitlenme yok)."""
        with self._entry_lock:
            self._resolve_entry_order_locked(cid, symbol)

    def _resolve_entry_order_locked(self, cid, symbol):
        o = self._order_row(cid)
        if o is None:
            return
        filled_unprocessed = (o["status"] == O_FILLED and not o.get("pos_id"))
        if not filled_unprocessed and o["status"] not in (
                O_UNKNOWN, O_SUBMITTED, O_INTENT, O_PARTIAL):
            return
        try:
            resp = self.exchange.query_order(symbol, client_order_id=cid)
        except (ExchangeUnavailable, BinanceApiError) as e:
            if isinstance(e, BinanceApiError) and e.is_unknown_order():
                if filled_unprocessed:
                    # defter FILLED diyor ama borsa emri bilinmiyor → asla
                    # CANCELED'a temizlenmez (gerçek fill saklanabilir)
                    self.rm._event(
                        "FILLED_ORDER_MISSING_ON_EXCHANGE",
                        f"{cid} {symbol}: defterde FILLED (defter dışı) ama "
                        "borsa emri bilinmiyor — pozisyon benimsenmedi; "
                        "drift kontrolü fail-closed bloğu korur")
                else:
                    # emir hiç var olmadı (INTENT aşamasında kaldıysa) → temizle
                    self._upsert_order(cid, "ENTRY", symbol, O_CANCELED,
                                       result={"code": e.code, "msg": e.msg})
            return
        status = resp.get("status")
        if filled_unprocessed and status not in (O_FILLED, O_PARTIAL,
                                                 "EXPIRED", "EXPIRED_IN_MATCH",
                                                 O_CANCELED):
            # bağımsız inceleme L-1: defter FILLED iken sorgu terminal
            # OLMAYAN durum döndürürse (çelişki) satırın durumu EZİLMEZ —
            # NEW yazılsaydı emir hiçbir çözümleme döngüsünce yeniden
            # seçilmezdi (fill kaybı geri dönerdi). FILLED kalır, iz kalır.
            self.rm._event(
                "FILLED_STATUS_CONTRADICTION",
                f"{cid} {symbol}: defterde FILLED ama sorgu {status!r} "
                "döndü — durum korunuyor, döngü yeniden ele alacak")
            return
        # AŞAMA 1 (P0) 2026-11-28: NEW → SUBMITTED normalizasyonu (NEW hiçbir
        # tarama listesinde yoktu; ham yanıt result'ta korunur).
        if status == "NEW":
            status = O_SUBMITTED
        self._upsert_order(cid, "ENTRY", symbol, status,
                           exchange_id=str(resp.get("orderId")), result=resp)
        # terminal duruma ulaşmış ama KISMEN dolmuş giriş → gerçek fill'i
        # deftere işle (executedQty > 0); borsada sahipsiz pozisyon kalmasın.
        # Sahiplik kanıtı (clientOrderId/symbol/side) aranmadan pozisyon
        # benimsenmez (GÖREV 2026-11-27 kusur 1 madde 7/8).
        # AŞAMA 1 (P0): EXPIRED_IN_MATCH (IOC kalıntısı) da fill taşıyan
        # terminal durumdur — sette YOKTU (fill kaybı).
        if not o.get("pos_id") and status in (O_FILLED, O_PARTIAL, "EXPIRED",
                                              "EXPIRED_IN_MATCH",
                                              O_CANCELED) and \
                float(resp.get("executedQty") or 0) > 0 and \
                self._fill_provenance_ok(cid, symbol, resp):
            self._process_late_entry_fill(cid, resp, symbol)
        # AŞAMA 1 (P0) 2026-11-28 — kısmi dolmuş GİRİŞ emrinin kalan yönetimi:
        # ek fill'ler KÜMÜLATİF executedQty'den deftere işlenir; hâlâ açık
        # kalan miktar iptal edilir (yalnız sahipliği kanıtlanmış emir;
        # cancel/fill yarışında yeniden sorgu; belirsizlikte ikinci POST yok).
        if status == O_PARTIAL or o.get("pos_id"):
            self._manage_partial_entry_remainder(cid, symbol, resp)

    def _process_late_entry_fill(self, cid, resp, symbol):
        """Restart/UNKNOWN sonrası geç bulunan giriş fill'i — deftere işle ve
        koruma zincirini başlat. Bağımsız inceleme M-1: yön yalnız defter
        params'ındaki GEÇERLİ side'dan çıkar; side eksik/bozuksa LONG/SHORT
        TAHMİN EDİLMEZ (yanlış tarafta stop olan pozisyon benimsenmez) —
        sahiplik reddi + alarm."""
        params = json.loads(self._order_row(cid)["params"] or "{}")
        side = params.get("side")
        if side not in ("BUY", "SELL"):
            self._log("live_orders.jsonl",
                      {"t": self._now(), "kind": "FILL_PROVENANCE_MISMATCH",
                       "client_id": cid, "symbol": symbol,
                       "problems": [f"defter params side geçersiz/eksik: "
                                    f"{side!r} — yön çıkarılamaz"]})
            self.rm._event("FILL_PROVENANCE_MISMATCH",
                           f"{cid} {symbol}: defter params side "
                           f"{side!r} — yön çıkarılamaz, pozisyon "
                           "benimsenmedi")
            return
        direction = 1 if side == "BUY" else -1
        rec = self._on_entry_filled(cid, resp, symbol, direction, self._now())
        self._log("live_orders.jsonl", {"t": self._now(),
                                        "kind": "LATE_ENTRY_FILL",
                                        "client_id": cid, **rec})

    # ---- AŞAMA 1 (P0) 2026-11-28: kısmi giriş kalan yönetimi ---------------
    def _manage_partial_entry_remainder(self, cid, symbol, resp):
        """Kısmi dolmuş GİRİŞ emrinin kalan yönetimi (AŞAMA 1, P0).

        Kaynak kusuru (2026-11-28): pozisyon deftere işlendiğinde (pos_id
        set) `_resolve_entry_order_locked` ek fill'leri ASLA işlemıyordu
        ve açık kalan miktarı iptal etmiyordu — emir çalışmaya devam
        eder, borsa pozisyonu defterin ötesinde büyür (drift yalnız
        bayrak), notional kapısı ve koruma bütçe mesafesi atlanırdı.

        Sözleşme:
        - ek fill'ler KÜMÜLATİF executedQty'den deftere işlenir
          (idempotent: delta<=0 → işlem yok);
        - açık kalan miktar İPTAL edilir — yalnız SAHİPLİĞİ KANITLANMIŞ
          emir (defter satırı kind='ENTRY' + client id ile sorgu +
          provenance); yabancı emre DOKUNULMAZ;
        - cancel/fill yarışı: iptal -2011 (bilinmeyen emir — zaten
          terminal) döndürürse veya başarılıysa YENİ sorgu yapılır,
          KÜMÜLATİF miktar esas alınır;
        - belirsiz sonuç (UnknownResult/ExchangeUnavailable) → dokunma,
          giriş POST'u YOK; sonraki risk döngüsü yeniden dener;
        - kısmi pozisyon KORUMASIZ BIRAKILMAZ: koruma closePosition=true
          olduğundan gerçek pozisyonun tamamını kapsar — koruma emri
          iptal EDİLMEZ (korumasız pencere YOK)."""
        o = self._order_row(cid)
        if o is None or not cid.startswith(CLIENT_PREFIX):
            return                      # sahiplik kanıtı yok → dokunma
        if not self._fill_provenance_ok(cid, symbol, resp):
            return                      # kanıt yok → fail-closed dokunma
        pos_id = o.get("pos_id")
        if pos_id:
            self._apply_entry_fill_growth(cid, symbol, pos_id, resp)
        if resp.get("status") != O_PARTIAL:
            return                      # kalan açık emir yok
        orig = float(resp.get("origQty") or 0)
        if orig <= 0:
            # origQty gerçek yanıtta her zaman VAR; yoksa (savunma) defter
            # params'ındaki GÖNDERİLEN miktar esas alınır — kalanı
            # bilinmeden 'kalan yok' varsayımı fail-open olurdu
            try:
                params = json.loads(o.get("params") or "{}")
            except (TypeError, ValueError):
                params = {}
            try:
                orig = float(params.get("quantity") or 0)
            except (TypeError, ValueError):
                orig = 0
        executed = float(resp.get("executedQty") or 0)
        if orig - executed <= 1e-12:
            return                      # kalan yok (veri tutarsızlığı)
        try:
            cresp = self.exchange.cancel_order(symbol, client_order_id=cid)
        except BinanceApiError as e:
            if not e.is_unknown_order():
                return                  # iptal başarısız → sonraki döngü
            # -2011: emir zaten terminal (yarışta doldu/iptal oldu) →
            # nihai durumu ve KÜMÜLATİF miktarı yeniden sorgula
        except (UnknownResult, ExchangeUnavailable):
            return                      # sonuç bilinmiyor → ikinci POST yok
        else:
            self._upsert_order(cid, "ENTRY", symbol,
                               cresp.get("status") or O_CANCELED,
                               result=cresp)
        # cancel/fill yarışı: nihai durum + kümülatif fill yeniden sorgu
        try:
            final = self.exchange.query_order(symbol, client_order_id=cid)
        except (ExchangeUnavailable, BinanceApiError):
            return                      # sonraki döngü tamamlar
        if not self._fill_provenance_ok(cid, symbol, final):
            return
        self._upsert_order(cid, "ENTRY", symbol, final.get("status"),
                           result=final)
        if pos_id:
            self._apply_entry_fill_growth(cid, symbol, pos_id, final)

    def _apply_entry_fill_growth(self, cid, symbol, pos_id, resp):
        """Kısmi girişin KÜMÜLATİF fill'ini deftere işle (idempotent).

        executedQty defter units'ten BÜYÜDÜYSE pozisyon gerçek kümülatif
        miktara güncellenir (avgPrice = kümülatif VWAP; komisyon mevcut
        orandan tahmin edilerek eklenir — sorgu fills[] taşımaz),
        notional kapısı yeniden uygulanır. Koruma closePosition=true →
        gerçek pozisyonun tamamını kapsar (korumasız pencere YOK); stop
        mesafesi eski miktarla hesaplı kalabilir → event ile görünür."""
        pos = self.rm._pos(pos_id)
        if pos is None or pos["status"] not in ("OPEN", "SAFE_EXIT"):
            return
        exec_qty = float(resp.get("executedQty") or 0)
        avg = float(resp.get("avgPrice") or 0)
        if avg <= 0 < exec_qty:
            cum = float(resp.get("cumQuote") or 0)
            if cum > 0:
                avg = cum / exec_qty
        if exec_qty <= 0 or avg <= 0:
            return
        cur_units = abs(pos["units"])
        delta = exec_qty - cur_units
        if delta <= 1e-12:
            return                      # yeni fill yok (idempotent)
        # komisyon tahmini (muhafazakâr): mevcut giriş oranını delta'ya uygula
        # AŞAMA 5.2 (GÖREV 8 P0'dan taşındı): eski kayıtlarda entry_comm=0
        # (RESULT respType kusuru) ORANI DA 0 yapıyordu → ek fill komisyonsuz
        # büyüyordu. Oran 0/bilinmiyorsa taker tahmin oranı kullanılır.
        fee_rate = (pos["entry_comm"] / (cur_units * pos["entry_px"])) \
            if pos["entry_px"] and cur_units and pos["entry_comm"] > 0 \
            else TAKER_FEE_PCT / 100.0
        add_comm = fee_rate * delta * avg
        # ek fill'lerin komisyonu TAHMİN → kaynağı UNKNOWN'a düşür
        # (karışım: eski kesin + yeni tahmin; set_entry_comm force'lu —
        # sonraki _confirm_entry_commission turu TÜM fill'leri yeniden
        # toplar ve kesin değeri yazar)
        with self._lock:
            cur = self._db_execute(
                "UPDATE positions SET units=?, entry_px=?, entry_comm=?, "
                "entry_comm_status='UNKNOWN' "
                "WHERE pos_id=? AND status IN ('OPEN','SAFE_EXIT')",
                (exec_qty, avg, pos["entry_comm"] + add_comm, pos_id))
            self._db_commit()
            if cur.rowcount != 1:
                return                  # eşzamanlı kapanış kazandı → dokunma
        self.rm._event(
            "ENTRY_FILL_GROWTH",
            f"{cid} {symbol}: kümülatif fill {cur_units:.6f} → "
            f"{exec_qty:.6f} (delta {delta:.6f}, avg {avg:.6f}) — defter "
            "gerçek miktara güncellendi; koruma closePosition=true olduğu "
            "için gerçek pozisyonun tamamını kapsıyor (korumasız pencere "
            "yok; stop mesafesi eski bütçeyle hesaplı kalabilir)")
        notional = exec_qty * avg
        if notional > MAX_POSITION_NOTIONAL + 1e-9:
            self.rm._event("OVER_LIMIT_NOTIONAL",
                           f"{symbol} kümülatif fill notional {notional:.4f}"
                           f" > {MAX_POSITION_NOTIONAL} (HARD cap) — "
                           "reduce-only çıkış başlatıldı")
            self.initiate_risk_exit(pos_id, "OVER_LIMIT_NOTIONAL")

    def _repair_missing_live_pos_row(self, pos_id):
        """AŞAMA 1 (P0): pozisyon deftere işlendi ama live_positions satırı
        yazılamadan kesilme (crash penceresi). Koruma emri borsada VAR
        olabilir (cid = C281P{pos_id} deterministik) → satır onarılır ve
        normal doğrulama akışına girer; koruma OKUNAMADIYSA hiçbir şey
        yazılmaz (sonraki döngü retry); okundu ve YOKSA pozisyon
        korumasızdır → P_FAILED + reduce-only çıkış (sessizce kabul
        EDİLMEZ)."""
        pos = self.rm._pos(pos_id)
        if pos is None or pos["status"] not in ("OPEN", "SAFE_EXIT"):
            return
        want = f"{CLIENT_PREFIX}P{pos_id}"
        try:
            algos = self.exchange.open_algo_orders(symbol=pos["symbol"])
        except ExchangeUnavailable:
            return                      # okunamıyor → kanıt yok, retry
        found = any(a.get("clientAlgoId") == want for a in algos)
        if found:
            self._db_execute(
                "INSERT OR REPLACE INTO live_positions (pos_id, symbol, "
                "protection_client_id, protection_status, exit_status, "
                "updated_ts) VALUES (?,?,?,?,?,?)",
                (pos_id, pos["symbol"], want, P_PENDING, X_NONE,
                 self._now()))
            self._db_commit()
            self.rm._event(
                "LIVE_POS_ROW_REPAIRED",
                f"pos={pos_id}: live_positions satırı eksikti (crash "
                f"penceresi) — koruma emri {want} borsada bulundu, "
                "doğrulama akışına alındı")
            # doğrulamayı HEMEN çalıştır (P_PENDING'te beklemesin;
            # _verify_protection_order P_VERIFIED'yi kalıcı yazar)
            self._verify_protection_order(pos_id, want)
        else:
            self._db_execute(
                "INSERT OR REPLACE INTO live_positions (pos_id, symbol, "
                "protection_status, exit_status, updated_ts) "
                "VALUES (?,?,?,?,?)",
                (pos_id, pos["symbol"], P_FAILED, X_NONE, self._now()))
            self._db_commit()
            self.rm._event(
                "LIVE_POS_ROW_MISSING_UNPROTECTED",
                f"pos={pos_id}: live_positions satırı YOK ve koruma emri "
                "bulunamadı — pozisyon korumasız, reduce-only çıkış "
                "başlatıldı")
            self.initiate_risk_exit(pos_id, "LIVE_POS_ROW_MISSING")

    def _progress_exit(self, pos_id):
        """Bir pozisyonun çıkış akışını ilerlet (risk loop her tick)."""
        lp = self._live_pos_row(pos_id)
        if lp is None or lp["exit_status"] in (X_NONE, X_CONFIRMED):
            return
        pos = self.rm._pos(pos_id)
        cid = lp.get("exit_client_id")
        if lp["exit_status"] == X_UNCONFIRMED:
            # kesinti sonrası: taze positionRisk ile devam
            try:
                amt = self._exchange_amt(pos["symbol"])
            except (ExchangeUnavailable, BinanceApiError):
                return
            if amt is None:
                return
            if abs(amt) < 1e-12:
                self._check_flat_and_finalize(pos_id)
            else:
                self._submit_exit(pos_id, abs(amt),
                                  lp.get("exit_reason") or "unconfirmed")
            return
        if lp["exit_status"] == X_UNKNOWN and cid:
            try:
                resp = self.exchange.query_order(pos["symbol"],
                                                 client_order_id=cid)
            except BinanceApiError as e:
                # NOT (2026-12-09 düzeltme): BinanceApiError maddesi
                # ÖNCE gelmek zorunda — önceki genişletme (tuple içinde
                # BinanceApiError) -2011'i de yutup 'never applied → yeni
                # intent' kurtarma yolunu ölü kod yapıyordu.
                if e.is_unknown_order():
                    # emir borsada HİÇ YOK (istek ulaşmamış) → intent'i kapat,
                    # positionRisk'e bak (körlemesine tekrar gönderme)
                    self._upsert_order(cid, "EXIT", pos["symbol"], O_CANCELED,
                                       pos_id=pos_id,
                                       result={"code": e.code,
                                               "msg": e.msg,
                                               "note": "never applied"})
                    try:
                        amt = self._exchange_amt(pos["symbol"])
                    except (ExchangeUnavailable, BinanceApiError):
                        return
                    if amt is not None and abs(amt) < 1e-12:
                        self._check_flat_and_finalize(pos_id)
                    else:
                        self._update_live_pos(pos_id, exit_status=X_UNCONFIRMED)
                else:
                    # GÖREV 2026-12-09 (P0): -2011 DIŞI BinanceApiError (ör.
                    # -2015) — bu turda çözülemez → bekle; körlemesine
                    # yeniden çıkış POST'u YOK. Görünür olay (aşama etiketli).
                    self._stage_error_event(
                        "EXIT_QUERY_API_ERROR", "progress_exit.query_order",
                        e, symbol=pos["symbol"], pos_id=pos_id, client_id=cid,
                        note="çıkış emri sorgulanamadı — sonraki tick")
                return
            except ExchangeUnavailable:
                return
            status = resp.get("status")
            self._upsert_order(cid, "EXIT", pos["symbol"], status,
                               pos_id=pos_id, result=resp)
            try:
                exq = float(resp.get("executedQty") or 0)
                req = float((self._order_row(cid) or {}).get("params") and
                            (json.loads((self._order_row(cid) or {}).get(
                                "params") or "{}") or {}).get("quantity") or
                            abs(pos["units"]))
                self.rm.note_exit_audit(
                    pos_id, cid, executed_qty=exq,
                    remaining_qty=max(0.0, req - exq),
                    avg_exit_price=(float(resp.get("avgPrice") or 0) or None),
                    final_state=str(status))
            except Exception:
                pass
            if status == O_FILLED:
                if not self._check_flat_and_finalize(pos_id):
                    # doldu ama hâlâ açık → kalan için YENİ intent (doğrulanmış)
                    try:
                        amt = self._exchange_amt(pos["symbol"])
                    except (ExchangeUnavailable, BinanceApiError):
                        return
                    if amt and abs(amt) >= 1e-12:
                        self._submit_exit(pos_id, abs(amt), "partial_remainder")
            elif status == O_CANCELED:
                self._update_live_pos(pos_id, exit_status=X_UNCONFIRMED)
            return
        # PENDING/PARTIAL: pozisyon hâlâ açık mı → kalan miktar takibi
        try:
            amt = self._exchange_amt(pos["symbol"])
        except (ExchangeUnavailable, BinanceApiError):
            return
        if amt is None:
            return
        if abs(amt) < 1e-12:
            self._check_flat_and_finalize(pos_id)
            return
        # kalan açık: yalnızca mevcut çıkış emri TERMİNAL durumdaysa VE
        # DOĞRULANMIŞ kalan için yeni idempotent intent aç (§2.3 — körlemesine
        # yeniden gönderme; emir yoldaysa bekle)
        o = self._order_row(cid) if cid else None
        if o is not None and o["status"] == O_PARTIAL:
            # kısmi dolmuş emrin kalanı iptal oldu mu → sorgula
            try:
                resp = self.exchange.query_order(pos["symbol"],
                                                 client_order_id=cid)
                self._upsert_order(cid, "EXIT", pos["symbol"],
                                   resp.get("status"), pos_id=pos_id,
                                   result=resp)
                o = self._order_row(cid)
            except (ExchangeUnavailable, BinanceApiError):
                return
        in_flight = o is not None and o["status"] in (
            "INTENT", "SUBMITTED", "UNKNOWN", "NEW", "PARTIALLY_FILLED")
        if not in_flight:
            self._submit_exit(pos_id, abs(amt), "partial_remainder")

    # =========================================================================
    # TOPLAM HALT — BÜTÜN POZİSYONLARI KAPATMA (§3)
    # =========================================================================
    def run_halt_sequence(self):
        """-10 USDT HALT zinciri. Her risk tick ilerler; restart güvenli
        (durum kalıcı). Bilinmeyen emir/pozisyon varsa HALT DEVAM EDER."""
        state = self.halt_state
        halted = self.rm.status == STATUS_HALTED
        if state == HALT_ACTIVE:
            if halted:
                self._transition_halt(HALT_INTENT, "toplam net zarar -10")
            return
        if state == HALT_INTENT:
            # yalnız CANARY'YE AİT bekleyen giriş emirlerini iptal et (§3 adım
            # 4-5); sahiplik kanıtı: C281 öneki
            for row in self._db_fetchall(
                    "SELECT client_id, symbol, status, pos_id FROM "
                    "live_orders WHERE kind='ENTRY' AND status IN "
                    "('INTENT','SUBMITTED','UNKNOWN','PARTIALLY_FILLED')"
                    ):
                cid, sym, st, pos_id = row
                if st in (O_UNKNOWN, O_SUBMITTED):
                    try:
                        resp = self.exchange.query_order(sym,
                                                         client_order_id=cid)
                        if resp.get("status") == O_FILLED:
                            self._upsert_order(cid, "ENTRY", sym, O_FILLED,
                                               result=resp)
                            if not pos_id:
                                # UNKNOWN girişin geç fill'i → DEFTERE İŞLE
                                # (pozisyon EXITING_ALL'da çıkışa girecek)
                                self._process_late_entry_fill(cid, resp, sym)
                            continue
                    except (ExchangeUnavailable, BinanceApiError):
                        pass                   # çözülemedi → HALT devam eder
                try:
                    self.exchange.cancel_order(sym, client_order_id=cid)
                    self._upsert_order(cid, "ENTRY", sym, O_CANCELED)
                except BinanceApiError as e:
                    if e.is_unknown_order():
                        # cancel/fill yarışı → nihai durum sorgula
                        try:
                            resp = self.exchange.query_order(
                                sym, client_order_id=cid)
                            self._upsert_order(cid, "ENTRY", sym,
                                               resp.get("status"),
                                               result=resp)
                            if resp.get("status") == O_FILLED and not pos_id:
                                self._process_late_entry_fill(cid, resp, sym)
                        except (ExchangeUnavailable, BinanceApiError):
                            return            # UNKNOWN → HALT devam eder
                    else:
                        return                # iptal başarısız → HALT devam
                except (UnknownResult, ExchangeUnavailable):
                    return                    # sonuç bilinmiyor → HALT devam
            self._transition_halt(HALT_RISK, "giriş emirleri temizlendi")
            return
        if state == HALT_RISK:
            self._transition_halt(HALT_EXITING_ALL, "tüm pozisyonlar çıkışa")
            return
        if state == HALT_EXITING_ALL:
            pending = False
            for pos in self.rm.open_positions():
                lp = self._live_pos_row(pos["pos_id"])
                st = lp["exit_status"] if lp else X_NONE
                if st == X_NONE:
                    self.initiate_risk_exit(pos["pos_id"], "TOTAL_HALT")
                    pending = True
                elif st != X_CONFIRMED:
                    self._progress_exit(pos["pos_id"])
                    pending = True
            if not pending:
                self._transition_halt(HALT_RECON, "tüm çıkışlar doğrulandı")
            return
        if state == HALT_RECON:
            # tüm semboller flat + kanca emir yok (yeniden sorgu — §3 adım 11)
            try:
                pr_map = self._position_risk_map()
                for pos in self.rm.open_positions():
                    amt = self._exchange_amt(pos["symbol"], pr_map)
                    if amt and abs(amt) >= 1e-12:
                        self._transition_halt(HALT_EXITING_ALL,
                                              "recon: pozisyon hâlâ açık")
                        return
                # defterde olmayan ama C281 girişinden doğan pozisyon var mı?
                # (late fill işlenmemiş → EXITING_ALL'a dön)
                for sym, row in pr_map.items():
                    if abs(float(row.get("positionAmt", 0) or 0)) < 1e-12:
                        continue
                    if any(p["symbol"] == sym
                           for p in self.rm.open_positions()):
                        continue
                    unledgered = self._db_fetchone(
                        "SELECT client_id FROM live_orders WHERE kind="
                        "'ENTRY' AND symbol=? AND status IN ('FILLED',"
                        "'PARTIALLY_FILLED') AND pos_id IS NULL",
                        (sym,))
                    if unledgered:
                        self._transition_halt(HALT_EXITING_ALL,
                                              f"recon: {sym} late-fill "
                                              "pozisyonu defterde yok")
                        return
                    # sahiplik kanıtı YOK → canary dışı: DOKUNMA (yalnız not)
                    self.rm._event("HALT_UNOWNED_POSITION_NOTED",
                                   f"{sym} canary dışı pozisyon — dokunulmadı")
                algos = self.exchange.open_algo_orders()
                ours_open = [o for o in algos if (o.get("clientAlgoId")
                             or "").startswith(CLIENT_PREFIX)]
                # flat pozisyonların koruma artıkları → güvenli temizle
                for o in ours_open:
                    cid = o["clientAlgoId"]
                    prow = self._db_fetchone(
                        "SELECT pos_id FROM live_orders WHERE client_id=?",
                        (cid,))
                    if prow:
                        pos_id = prow[0]
                        if not self.rm.open_positions() or not any(
                                p["pos_id"] == pos_id
                                for p in self.rm.open_positions()):
                            try:
                                self.exchange.cancel_algo_order(
                                    symbol=o.get("symbol"),
                                    client_algo_id=cid)
                            except (BinanceApiError, UnknownResult,
                                    ExchangeUnavailable):
                                pass
                unknown_orders = self._db_fetchone(
                    "SELECT COUNT(*) FROM live_orders WHERE status IN "
                    "('UNKNOWN','INTENT','SUBMITTED')")[0]
                if unknown_orders:
                    return                  # UNKNOWN var → HALT devam eder
                self._transition_halt(HALT_FLAT_VERIFIED,
                                      "tüm semboller flat doğrulandı")
            except (ExchangeUnavailable, BinanceApiError):
                # GÖREV 2026-12-09 (P0): kimlik/kesinti hatası → HALT
                # beklemeye devam eder (flat İDDİA EDİLMEZ)
                pass                          # kesinti → beklemeye devam
            return
        if state == HALT_FLAT_VERIFIED:
            self._transition_halt(HALT_LOCKED,
                                  "HALT kilitli — yalnız operatör açar")
            return
        # HALT_LOCKED: son durum — otomatik hiçbir şey sıfırlamaz

    def operator_release(self):
        """HALT serbest bırakma — YALNIZ operatör aracı (kod otomatik
        ÇAĞIRMAZ; rm.operator_reset ile birlikte kullanılır)."""
        with self._lock:
            self._set_state("halt_state", HALT_ACTIVE)
        self.rm._event("OPERATOR_RELEASE", "HALT state machine operatör "
                                       "onayıyla sıfırlandı")

    # =========================================================================
    # RISK LOOP (§4.2 — strategy loop'tan BAĞIMSIZ)
    # =========================================================================
    # ONARIM 2026-12-08 (F3): ardışık koruma-döngüsü hatası eşiği. HALT
    # yalnız operatör bayrağıyla (enforce_fail_halt_enabled='1'); eşik
    # değeri risk limiti DEĞİLDİR — hata sayısıdır (3 ardışık hata =
    # koruma zinciri ~15sn'dir çalışmıyor demektir; risk tick'i 5sn'de
    # bir atar). Varsayılan KAPALI: sayaç + görünür olay her durumda
    # çalışır, HALT tetiği operatör onayına tabidir.
    ENFORCE_FAIL_HALT_THRESHOLD = 3

    # R3-P0 (2026-12-09): koruma güncellik eşiği — DUVAR SAATİ saniyesi.
    # risk_tick 5 sn'de bir atar; 60 sn (12 missed tick) içinde tek başarılı
    # değerlendirme bile yoksa koruma döngüsü güncel DEĞİLDİR (sessizce ölmüş
    # thread dahil) → PROTECTION_STATE_UNKNOWN → yeni ENTRY engellenir. Duvar
    # saati bilinçli: FakeClock testleri saati günler ileri alabilir; koruma
    # güncelliği üretimde GERÇEK zamanla ölçülür.
    PROTECTION_STALE_S = 60.0

    def _protection_health(self):
        """R3-P0: TEK ve tutarlı koruma sağlığı durumu.

        Dönüş: (durum, neden). Durumlar:
          PROTECTION_HEALTHY        — koruma doğrulanmış VE güncel
          PROTECTION_UNHEALTHY      — koruma döngüsü hatası kilidi aktif
          PROTECTION_STATE_UNKNOWN  — sağlık doğrulanamıyor (DB okuma
                                      hatası / geçersiz latch / bu süreçte
                                      hiç doğrulama yok / doğrulama bayat)

        Fail-closed: HEALTHY olmayan HER durum yeni ENTRY'yi engeller
        (_entry_submission_guard / _final_entry_gate / _entry_blockers).
        HALT bayrağından bağımsızdır. Yalnız ENTRY sınıfını etkiler —
        REDUCE/PROTECT (çıkış/koruma) emirleri bağımsızdır (kabul C)."""
        try:
            latch = self._get_state("protection_entry_lock")
        except Exception as e:
            return (PROTECTION_STATE_UNKNOWN,
                    f"koruma kilidi DB'den okunamadı: "
                    f"{type(e).__name__}: {e}")
        if latch == "1":
            return (PROTECTION_UNHEALTHY,
                    "koruma döngüsü hatası — kalıcı ENTRY kilidi "
                    "(operatör kurtarması gerekir: "
                    "operator_protection_recovery)")
        if self._protection_lock_memory:
            # DB latch okunamadı/0 ama süreç kilidi yerinde — bu süreçte
            # yazım başarısız olmuş olabilir; fail-closed yönü aynı
            return (PROTECTION_UNHEALTHY,
                    "koruma döngüsü hatası — süreç-içi kilit (DB latch "
                    "yazımı başarısız olmuş olabilir)")
        if latch not in (None, "", "0"):
            return (PROTECTION_STATE_UNKNOWN,
                    f"koruma kilidi değeri geçersiz: {latch!r}")
        if self._protection_last_ok_wall is None:
            return (PROTECTION_STATE_UNKNOWN,
                    "bu süreçte koruma sağlığı henüz doğrulanmadı "
                    "(ilk risk tick'i / operatör kurtarması bekleniyor)")
        age = time.time() - self._protection_last_ok_wall
        if age > self.PROTECTION_STALE_S:
            return (PROTECTION_STATE_UNKNOWN,
                    f"son doğrulanmış koruma değerlendirmesi {age:.0f} sn "
                    f"önce (tazelik eşiği {self.PROTECTION_STALE_S:.0f} sn) "
                    "— koruma döngüsü güncel değil")
        return (PROTECTION_HEALTHY, "")

    def _protection_mark_ok(self):
        """R3-P0: başarılı koruma değerlendirmesinin kanıtı. Süreç-içi
        güncellik işareti (duvar saati) + gözlemlenebilirlik için DB'ye
        son-başarılı zamanı. DB yazımı YALNIZ gözlemlenebilirliktir; başarısız
        olursa olay yazılır — bellek işareti geçerli kalır (enforce GERÇEKTEN
        çalıştı; kilit kararını bellek + DB latch belirler, bu alan değil).
        Tamamen istisna-güvenlidir (çağıran try bloğunu bozmaz)."""
        self._protection_last_ok_wall = time.time()
        try:
            self._set_state("protection_last_ok_wall",
                            str(int(self._protection_last_ok_wall * 1000)))
        except Exception as e:
            try:
                self.rm._event("PROTECTION_HEALTH_WRITE_ERROR",
                               f"{type(e).__name__}: {e}")
            except Exception:
                pass

    def _protection_lock(self, reason):
        """R3-P0: kalıcı ENTRY kilidi (fail-closed). İLK kritik koruma
        hatasında set edilir (3 hata beklenMEZ — sayaç yalnız ek HALT
        politikası içindir). DB yazımı + süreç-içi bellek yedeği: DB
        yazılamasa bile BU süreç kilitli kalır; restart sonrası DB
        okunamıyorsa guard UNKNOWN ile engeller. Başarılı risk tick'i
        kilidi AÇMAZ — yalnız operator_protection_recovery açar."""
        self._protection_lock_memory = True
        written, db_err = True, ""
        try:
            self._set_state("protection_entry_lock", "1")
            self._set_state("protection_lock_reason", str(reason)[:300])
            self._set_state("protection_lock_ts", str(self._now()))
        except Exception as e:
            written, db_err = False, f"{type(e).__name__}: {e}"
        try:
            self.rm._event(
                "PROTECTION_ENTRY_LOCK",
                f"{reason} — yeni ENTRY kilitlendi (kalıcı; kurtarma: "
                f"operator_protection_recovery)"
                + ("" if written else f" [DB YAZIMI BAŞARISIZ: {db_err}]"))
        except Exception:
            pass
        self._log("live_cycles.jsonl",
                  {"t": self._now(), "kind": "PROTECTION_ENTRY_LOCK",
                   "reason": str(reason)[:300], "db_written": written})

    @staticmethod
    def _validate_enforce_actions(actions):
        """R3-P0: rm.enforce SONUÇ sözleşmesi doğrulaması. Beklenen: liste;
        elemanlar dict; her elemanda dolu bir 'action' string'i; SAFE_EXIT
        aksiyonu pos_id taşır. Bozuk/eksik/beklenmeyen tip → neden metni
        (None = geçerli). ESKİ DAVRANIŞ: None/liste-olmayan sonuç
        risk_tick'i TypeError ile patlatırdı (kabul denetimi S3) — artık
        görünür ENFORCE_ERROR + kalıcı giriş kilidi."""
        if not isinstance(actions, list):
            return (f"enforce sonucu liste değil: "
                    f"{type(actions).__name__}: {actions!r}")[:200]
        for i, a in enumerate(actions):
            if not isinstance(a, dict):
                return (f"enforce sonucu[{i}] dict değil: "
                        f"{type(a).__name__}")[:200]
            act = a.get("action")
            if not isinstance(act, str) or not act:
                return f"enforce sonucu[{i}] 'action' eksik: {a!r}"[:200]
            if act == "SAFE_EXIT" and not a.get("pos_id"):
                return f"SAFE_EXIT aksiyonu pos_id taşımıyor: {a!r}"[:200]
        return None

    def _fallback_loss_exit_eval(self, now_ms):
        """R3B-P0 (2026-12-09) — S6b: rm.enforce HATA verdiğinde/bozuk sonuç
        döndürdüğünde AÇIK POZİSYONLARIN onaylı -5 zarar limiti
        değerlendirmesi KAYBOLMASIN. rm.enforce YENİDEN ÇAĞRILMAZ (hata
        gizlenmez/hatalı sonuç kabul edilmez); mevcut onaylı politikanın
        PARÇALARI bağımsız değerlendirmede yeniden kullanılır:

          - rm.open_positions() — defter (okunamazsa istisna → çağıran
            kalıcı PROTECTION_EXIT_UNVERIFIED yazar; uydurma EXIT YOK)
          - rm.position_net_loss — uPnL(mark) + komisyon + funding; mark
            yok/stale ise None → o pozisyon için çıkış YOK (fail-closed;
            uydurma fiyat/miktar ASLA kullanılmaz)
          - MAX_POSITION_NET_LOSS - _LOSS_EPS eşiği (DEĞİŞMEDİ)
          - initiate_risk_exit — idempotent çıkış: gerçek miktar borsadan
            (positionRisk), reduceOnly MARKET, lot yuvarlama, benzersiz
            client id, exit_status idempotency → mükerrer emir YOK

        Dönen SAFE_EXIT eylemleri risk_tick'in MEVCUT tüketim döngüsüne
        eklenir. ENTRY kilidi AÇMAZ (_protection_mark_ok ÇAĞRILMAZ), HALT
        politikasına DOKUNMAZ (toplam -10 HALT yalnız sağlıklı enforce
        tetikler — bilinçli sınır; giriş zaten R3 latch'iyle kilitli).

        Ek kapatılan pencere: SAFE_EXIT işaretlenmiş ama çıkış akışı hiç
        başlamamış pozisyonlar (kural-9 enforce çağrılarının dönüş değeri
        atılır — işaretleme ile tüketim arasındaki çökme penceresi) eylem
        yeniden tetiklenir; initiate_risk_exit idempotent olduğu için
        çift emir ÜRETMEZ."""
        out = []
        unverified = []
        for pos in self.rm.open_positions():
            if pos["status"] == "OPEN":
                try:
                    loss = self.rm.position_net_loss(pos, now_ms)
                except Exception as e:
                    unverified.append(f"pos {pos['pos_id']}: "
                                      f"{type(e).__name__}: {e}")
                    continue
                if loss is None:
                    unverified.append(f"pos {pos['pos_id']} "
                                      f"{pos['symbol']}: zarar hesaplanamıyor"
                                      " (mark yok/stale)")
                    continue
                if not math.isfinite(loss):
                    # NaN/inf işaretli zarar veri GÜVENİLMEZLİĞİDİR — eşik
                    # karşılaştırması sessizce False olur, körlemesine
                    # güvenilmez EXIT gönderilmez; kalıcı olay
                    unverified.append(f"pos {pos['pos_id']} "
                                      f"{pos['symbol']}: zarar değeri "
                                      f"sonlu değil ({loss!r})")
                    continue
                if loss >= MAX_POSITION_NET_LOSS - _LOSS_EPS:
                    # rm._lock ALTINDA yaz: rm.db PAYLAŞILAN tek bağlantıdır
                    # (check_same_thread=False); canary_risk'teki her erişim
                    # bu RLock ile serileştirilir. Kilitsiz UPDATE+commit başka
                    # bir tick'in aktif ifadesiyle aynı bağlantıda çakışıp
                    # anında "database is locked" (SQLITE_BUSY — aynı-bağlantı
                    # çakışmasında busy-handler çalışMAZ) üretirdi; R3B-16
                    # yarış sözleşmesi ("yarışta istisna OLMAMALI") bunu yasaklar.
                    # RLock + çağrıcı kilitsiz → kilitlenme riski yok.
                    with self.rm._lock:
                        marked = self.rm.db.execute(
                            "UPDATE positions SET status='SAFE_EXIT' "
                            "WHERE pos_id=? AND status='OPEN'",
                            (pos["pos_id"],)).rowcount
                        self.rm.db.commit()
                    if marked:
                        self.rm._event(
                            "POSITION_LOSS_LIMIT",
                            f"pos {pos['pos_id']} {pos['symbol']} net zarar "
                            f"-{loss:.4f} → SAFE_EXIT (koruma döngüsü "
                            "arızalı — bağımsız değerlendirme; yeni risk "
                            "yok, güvenli çıkış uygulanır)")
                        out.append({"pos_id": pos["pos_id"],
                                    "action": "SAFE_EXIT",
                                    "source": "fallback"})
            elif pos["status"] == "SAFE_EXIT":
                # işaret var ama çıkış akışı hiç başlamadıysa yeniden tetikle
                # (pos_id başına bir kez — initiate_risk_exit idempotent,
                # ancak tekrar tekrar çağırmaya gerek yok)
                lp = self._live_pos_row(pos["pos_id"])
                if (lp is None or lp["exit_status"] == X_NONE) and \
                        pos["pos_id"] not in self._fallback_rekick_seen:
                    self._fallback_rekick_seen.add(pos["pos_id"])
                    out.append({"pos_id": pos["pos_id"], "action": "SAFE_EXIT",
                                "source": "fallback_rekick"})
        if unverified:
            self.rm._event(
                "PROTECTION_EXIT_UNVERIFIED",
                ("; ".join(unverified))[:500] + " — veri güvenilir değil, "
                "çıkış gönderilmedi; ENTRY kilidi sürüyor")
        return out

    def operator_protection_recovery(self, operator, reason=""):
        """R3-P0: koruma giriş kilidinin TEK açma yolu — İZOLE operatör
        işlemi (canary_control/canary_runner'dan ÇAĞRILMAZ; kasıtlı olarak
        hiçbir üretim kontrolüne bağlanmadı — statik test kanıtlar).

        Yalnızca koruma ŞİMDİ kanıtla çalışıyorsa açar: (1) rm.enforce
        istisnasız, (2) sonuç sözleşmeye uygun, (3) açık pozisyonların
        tamamı değerlendirilebilir (FAIL_CLOSED_NO_DATA yok). Doğrulama
        GERÇEK enforce değerlendirmesidir — ürettiği SAFE_EXIT işaretleri
        korumanın çalıştığının kanıtıdır ve risk_tick'teki gibi işlenir.

        Başarılı risk tick'i kilidi OTOMATİK AÇMAZ; kurtarma bilinçli
        operatör eylemidir ve denetim izi (PROTECTION_RECOVERY: operator/
        reason) yazar. HALT durumu AYRI operatör sürecidir — buraya
        DOKUNULMAZ (rm.operator_release + operator_release)."""
        operator = str(operator or "").strip()
        if not operator:
            return {"recovered": False,
                    "reason": "operatör kimliği zorunludur"}
        try:
            actions = self.rm.enforce(self._now())
        except Exception as e:
            return {"recovered": False,
                    "reason": f"koruma hâlâ hatalı: "
                              f"{type(e).__name__}: {e}"}
        bad = self._validate_enforce_actions(actions)
        if bad is not None:
            return {"recovered": False,
                    "reason": f"koruma sonucu geçersiz: {bad}"}
        if any(isinstance(a, dict)
               and a.get("action") == "FAIL_CLOSED_NO_DATA"
               for a in actions):
            return {"recovered": False,
                    "reason": "açık pozisyon zararı hesaplanamıyor (mark "
                              "yok/stale) — önce veri sağlığını düzeltin"}
        try:
            self._set_state("protection_entry_lock", "0")
            self._set_state("protection_lock_reason", "")
            for key in ("enforce_fail_consecutive",
                        "risk_tick_fail_consecutive"):
                self._set_state(key, "0")
        except Exception as e:
            # kilit temizlenemedi → bellek kilidi yerinde kalır (fail-closed)
            return {"recovered": False,
                    "reason": f"kilit temizlenemedi: "
                              f"{type(e).__name__}: {e}"}
        self._protection_lock_memory = False
        self._protection_mark_ok()
        self.rm._event("PROTECTION_RECOVERY",
                       f"operatör={operator} reason={str(reason)[:200]} — "
                       "koruma ENTRY kilidi operatör onayıyla açıldı")
        for a in actions:
            if isinstance(a, dict) and a.get("action") == "SAFE_EXIT":
                self.initiate_risk_exit(a["pos_id"], "POSITION_LOSS_LIMIT")
        return {"recovered": True, "verified_actions": actions}

    def _note_protection_loop_failure(self, event_kind, counter_key, err):
        """F3: koruma zinciri hatasını GÖRÜNÜR kıl + ardışık say.
        risk_events'e yazar (ENFORCE_ERROR / RISK_TICK_FAIL); operatör
        bayrağı açıksa eşik aşımında kalıcı risk HALT (fail-closed yönü).

        R3-P0 (2026-12-09): her kritik koruma hatası ayrıca KALICI ENTRY
        kilidini set eder (ilk hatada; HALT bayrağından bağımsız). Kilidi
        yalnız operator_protection_recovery açar.

        GÖREV 2026-12-09 (Aşama 3.2 — sıralama onarımı): İLK kritik koruma
        hatasında kilit, sayaç ve olay kaydından BAĞIMSIZ derhal devreye
        girer. Eski sıralama (sayaç oku → sayaç yaz → olay yaz → kilit)
        SQLite lock / DB yazım hatasında kilide HİÇ ulaşamıyordu ve
        çağıranlar istisnayı yutuyordu → ilk kritik hatada giriş kilidi
        DEVREYE GİRMEZDİ. Yeni sıralama: (1) süreç-içi bellek kilidi
        ÖNCE (_protection_lock ilk satırında), (2) kalıcı DB latch denenir,
        (3) sayaç/olay kayıtları AYRI korumalarla — biri patlarsa kilit
        yerinde kalır ve eksiklik görünür olayla kayda geçer. Bu fonksiyon
        artık HİÇBİR koşulda istisna yükseltmez (çağıran yutma sözleşmesi
        korunur ama artık gerekmez)."""
        # (1)+(2) KİLİT ÖNCE — sayaç/olay kaydından bağımsız. _protection_lock
        # kendi içinde: bellek kilidi İLK satırda set, DB latch + olay + jsonl
        # her biri ayrı try'da. Buradaki dış try savunma-derinliğidir.
        try:
            self._protection_lock(f"{event_kind}: {type(err).__name__}: {err}")
        except Exception:
            pass    # teorik olarak erişilmez; bellek kilidi zaten atıldı
        # (3) sayaç — okuma/yazma ayrı korumalı; yazılamazsa kilit yerinde
        n = 1
        try:
            n = int(self._get_state(counter_key) or 0) + 1
        except Exception as e:
            # sayaç OKUNAMADI (DB hatası dahil) — 1'den başla; kilit zaten atılı
            try:
                self.rm._event(
                    f"{event_kind}_COUNTER_READ_ERROR",
                    f"{counter_key}: {type(e).__name__}: {e} — sayaç 1'den "
                    "sayılmaya devam ediyor; ENTRY kilidi zaten aktif")
            except Exception:
                pass
        try:
            self._set_state(counter_key, str(n))
        except Exception as e:
            # sayaç YAZILAMADI — kilit atılmış durumda; eksiklik görünür
            try:
                self.rm._event(
                    f"{event_kind}_COUNTER_WRITE_ERROR",
                    f"{counter_key}={n}: {type(e).__name__}: {e} — sayaç "
                    "yazılamadı; ENTRY kilidi zaten aktif")
            except Exception:
                pass
        try:
            self.rm._event(event_kind,
                           f"ardışık {n}: {type(err).__name__}: {err}")
        except Exception:
            pass    # olay yazılamadı — hata cyc/jsonl kaydında görünür
        # HALT bayrağı politikası (mevcut sözleşme) — okuma/yazım hatası bu
        # zinciri de bozmasın; her adım kendi korumasında
        try:
            flag = parse_flag_strict(
                self._get_state("enforce_fail_halt_enabled"))
            if n >= self.ENFORCE_FAIL_HALT_THRESHOLD and flag == FLAG_TRUE \
                    and self.rm.status != STATUS_HALTED:
                self.rm._halt(f"enforce/risk_tick ardışık {n} hata "
                              f"(operatör bayrağı enforce_fail_halt_enabled)")
        except Exception:
            pass
        return n

    def _note_risk_loop_failure(self, err):
        """risk_tick'in TAMAMININ patlaması (enforce'a ulaşamadan) —
        aynı sözleşme, ayrı sayaç anahtarı."""
        return self._note_protection_loop_failure(
            "RISK_TICK_FAIL", "risk_tick_fail_consecutive", err)

    def _stage_error_event(self, kind, stage, err, symbol=None, pos_id=None,
                           client_id=None, note=""):
        """GÖREV 2026-12-09 (P0, Aşama 2.3): aşama etiketli güvenli hata
        olayı. Alanlar: risk aşaması, endpoint (yalnız YOL — sorgu dizgisi/
        imza/anahtar ASLA yoktur), HTTP yöntemi, hata sınıfı, Binance kodu,
        symbol, pos_id, client id (borsanın zaten gördüğü C281 öneki —
        gizli DEĞİL) ve bağlam notu. Hiçbir koşulda istisna yükseltmez."""
        try:
            code = getattr(err, "code", None)
            path = getattr(err, "path", None)
            method = getattr(err, "method", None)
            detail = (f"stage={stage} err={type(err).__name__}"
                      + (f" code={code}" if code is not None else "")
                      + (f" endpoint={method} {path}" if path else "")
                      + (f" symbol={symbol}" if symbol else "")
                      + (f" pos={pos_id}" if pos_id is not None else "")
                      + (f" cid={client_id}" if client_id else "")
                      + (f" {note}" if note else "")
                      + f": {err}")[:500]
            self.rm._event(kind, detail)
        except Exception:
            pass

    # ---- BÖLÜM 2 (P0, 2026-12-10): canlı evren periyodik yenileme ---------

    def _maybe_refresh_universe(self, now_ms):
        """Evren yenileme zamanlayıcısı (strategy_tick başında çağrılır).

        UNIVERSE_REFRESH_INTERVAL_MS'de bir kez dener. Hata/boş keşif
        durumunda mevcut evren KORUNUR (fail-closed) ve bir sonraki
        aralığa kadar yeniden denenmez — 2 vCPU VPS'te hata döngüsü /
        kontrolsüz keşif sıklığı YOK."""
        if self._universe_last_refresh_ms is not None and \
                now_ms - self._universe_last_refresh_ms < \
                UNIVERSE_REFRESH_INTERVAL_MS:
            return
        self._universe_last_refresh_ms = now_ms
        try:
            self.refresh_universe(now_ms)
        except Exception as e:                     # noqa: BLE001 — fail-closed
            self._stage_error_event(
                "UNIVERSE_REFRESH_FAILED", "universe_refresh", e,
                note="mevcut evren KORUNUR — evren değişmez, eski 8 "
                     "sembole dönüş yok (fail-closed)")

    def refresh_universe(self, now_ms=None):
        """Canlı evreni yeniden keşfeder ve ATOMİK yeniden bağlar (BÖLÜM 2).

        canary_runner kurulumuyla AYNI hat: exchangeInfo →
        contract_discovery.discover_contracts → canary_brain.eligible_symbols
        → contract_discovery.parse_symbol_filters; likidasyon girdileri
        leverageBracket + positionRisk'ten tazelenir (yeni sembollerde
        liq.verify/evaluate buna muhtaçtır).

        ATOMİKLİK: tüm yeni koleksiyonlar HAZIRLANIR ve yalnız en sonda
        rebinding ile bağlanır (self.symbols/filters/liq/engine/
        _universe_entry_symbols) — risk thread'i okurken yarı-güncellenmiş
        koleksiyon GÖREMEZ.

        AÇIK POZİSYON KORUMASI: pozisyonlu sembol evrenden ASLA çıkarılmaz
        (delist olsa bile uPnL/SAFE_EXIT/koruma izlemesi sürer; eski
        süzgeçleri korunur — çıkış emirleri tick/step yuvarlaması kaybetmez).
        Yeni GİRİŞ yalnız güncel keşif evreninden (_universe_entry_symbols;
        _entry_blockers + _entry_submission_guard delist kapısı).

        Fail-closed: keşif boşsa / borsa çağrıları patlarsa istisna
        yükselir → çağıran mevcut evreni korur. Dönen: özet dict."""
        now = now_ms or self._now()
        info = self.exchange.exchange_info()
        res = discover_contracts(fapi_info=info, dapi_info=None)
        discovered = eligible_symbols(res)
        if not discovered:
            raise ValueError(
                "discovery boş döndü — evren YENİLENMEZ (fail-closed; "
                "mevcut evren korunur)")
        discovered_set = set(discovered)
        new_filters = parse_symbol_filters(info, discovered)
        # likidasyon girdileri (yeni semboller için verify/evaluate gerekli;
        # imzalı salt-okunur GET'ler — canary_runner kurulumuyla aynı)
        lb = parse_leverage_brackets(self.exchange.leverage_brackets())
        margin_modes, leverages = {}, {}
        for r in self.exchange.position_risk():
            sym = r.get("symbol")
            if not sym:
                continue
            margin_modes[sym] = str(r.get("marginType", "")).lower()
            try:
                leverages[sym] = int(r.get("leverage", 0))
            except (TypeError, ValueError):
                pass
        with self._lock:
            prev_set = set(self.symbols)
            prev_entry = set(self._universe_entry_symbols)
            open_syms = {p["symbol"] for p in self.rm.open_positions()}
            # evren: güncel keşif ∪ açık-pozisyonlu semboller (asla düşmez)
            new_symbols = sorted(discovered_set | open_syms)
            # süzgeçler: keşif sembolleri taze; evren-dışı POZİSYONLU sembol
            # eski süzgeçlerini korur (çıkış yuvarlaması) — yeni girişi zaten
            # delist kapısı bloklar
            merged_filters = dict(new_filters)
            for s in sorted(open_syms - discovered_set):
                if s in self.filters:
                    merged_filters[s] = self.filters[s]
            new_liq = LiquidationModel(
                brackets_by_symbol={**self.liq.brackets, **lb},
                margin_modes={**self.liq.margin_modes, **margin_modes},
                leverages={**self.liq.leverages, **leverages},
                position_mode=self.liq.position_mode,
                wallet_usdt=self.liq.wallet_usdt,
                other_positions_upnl=self.liq.other_upnl)
            # motor: yalnız BÜYÜT (mevcut sembol durumu asla sıfırlanmaz)
            engine_added = self.engine.ensure_symbols(new_symbols)
            # ATOMİK rebinding — hepsi tek kilit bölümünde, hazırlanan
            # koleksiyonlarla (yarı-güncelleme penceresi yok)
            self.symbols = new_symbols
            self.filters = merged_filters
            self.liq = new_liq
            self._universe_entry_symbols = discovered_set
            # hesap-seviyesi risk kapısının bracket kopyası da tazelensin
            # (varsa — kurulumda liq.brackets'ten kopyalanmıştı)
            gate = getattr(self.rm, "account_gate", None)
            if gate is not None:
                gate.brackets_by_symbol = {**gate.brackets_by_symbol, **lb}
            added = sorted(discovered_set - prev_set)
            removed_entries = sorted(prev_entry - discovered_set)
            retained = sorted(open_syms - discovered_set)
        summary = {"t": now, "kind": "UNIVERSE_REFRESHED",
                   "discovered_symbols": len(discovered_set),
                   "entry_universe_symbols": len(discovered_set),
                   "universe_symbols": len(new_symbols),
                   "added": added,
                   "removed_from_entry": removed_entries,
                   "retained_open_position_symbols": retained,
                   "engine_state_added": engine_added,
                   "interval_ms": UNIVERSE_REFRESH_INTERVAL_MS}
        self._log("live_orders.jsonl", summary)
        self.rm._event(
            "UNIVERSE_REFRESHED",
            f"evren yenilendi: {len(discovered_set)} keşif sembolü / "
            f"{len(new_symbols)} evren sembolü (+{len(added)} yeni, "
            f"{len(removed_entries)} girişten düştü, {len(retained)} "
            "pozisyonlu sembol korundu)")
        return summary

    def risk_tick(self, now_ms=None):
        now = now_ms or self._now()
        cyc = {"t": now, "kind": "RISK_TICK",
               "entry_paused": self.entry_paused}   # BLOK30 izleme
        # 1) Mark Price (REST_SAMPLED) — feed sağlık durumu kalıcı.
        # GÖREV 2026-11-27 §3.3: mark güncellemesi evren ∪ AÇIK POZİSYON
        # sembolleri için yapılır — pozisyonun sembolü evrenden düşse bile
        # (delist/restart) uPnL/SAFE_EXIT izlemesi mark'sız kalmaz.
        try:
            wanted = set(self.symbols)
            for pos in self.rm.open_positions():
                wanted.add(pos["symbol"])
            rows = self.exchange.premium_index()
            marks_n = 0
            for r in rows:
                if r.get("symbol") in wanted:
                    self.rm.update_mark(r["symbol"],
                                        float(r["markPrice"]),
                                        int(r["time"]))
                    marks_n += 1
            if self._get_state("feed_down_ts"):
                # GÖREV 2026-12-10 (feed recovery §3.C): bellek yedeği ÖNCE
                # yazılır — aşağıdaki DB latch yazımı patlarsa da süreç
                # tam mutabakat tamamlanana dek girişi bloke eder.
                self._feed_pending_reconcile_memory = True
                try:
                    self._set_state("feed_down_ts", "")      # temizle
                    self._set_state("feed_recovered_pending_reconcile", 1)
                except sqlite3.Error as latch_err:
                    self._stage_error_event(
                        "FEED_RECOVER_LATCH_WRITE_ERROR", "risk_tick.mark_feed",
                        latch_err, note="feed_down_ts kalıcı — girişler "
                                        "fail-closed kalır")
                self.rm._event("FEED_RECOVERED", "mark akışı geri döndü — "
                               "tam mutabakat gerekli")
            cyc["marks_n"] = marks_n
        except (ExchangeUnavailable, BinanceApiError) as e:
            # GÖREV 2026-12-09 (P0, Aşama 2.2.A): BinanceApiError da (ör.
            # rate-limit -1003 gövdesi) mark akışını aynı fail-closed yoluna
            # sokar — eskiden BinanceApiError tüm risk_tick'i patlatırdı
            # (enforce/çıkış/koruma o turda atlanırdı; 626 RISK_TICK_ERROR
            # vakasının mekanizması).
            if isinstance(e, BinanceApiError):
                self._stage_error_event("MARK_FEED_API_ERROR", "risk_tick.mark",
                                        e, note="mark feed kesinti sayılır")
            # GÖREV 2026-12-10 (P0, feed recovery §3.A): İLK kesinti
            # tespitinde eski reconciled_ok=1 geçersizdir — mutabakat
            # kanıtı kesintiden ÖNCE edinildi, sonrasında olabilirdi her
            # şey. Bellek yedeği ÖNCE, sonra DB latch'leri; yazım
            # hatasında süreç yine de fail-closed kalır. Her kesinti
            # tick'inde idempotent yazılır (restart sırasında feed down
            # olan durumda constructor'ın sıfırladığı pending'i de
            # yeniden kurar → feed dönünce recovery kaçırılmaz).
            self._feed_pending_reconcile_memory = True
            try:
                self._set_state("reconciled_ok", 0)
                self._set_state("feed_recovered_pending_reconcile", 1)
            except sqlite3.Error as latch_err:
                self._stage_error_event(
                    "FEED_OUTAGE_LATCH_WRITE_ERROR", "risk_tick.mark_feed",
                    latch_err, note="bellek yedeği girişi bloke tutar")
            if not self._get_state("feed_down_ts"):
                self._set_state("feed_down_ts", now)
                self.rm._event("FEED_OUTAGE", str(e))   # kalıcı olay (§9)
            cyc["feed_down"] = True
            self._log("live_cycles.jsonl", cyc)
            return cyc                     # fail-closed: hesap yok, iptal yok
        # 2) feed geri döndüyse ÖNCE TAM mutabakat (§5: normalleşmeden risk
        #    yok). GÖREV 2026-12-10 (P0, feed recovery §3.B/§3.C): eskiden
        #    TEK başarılı positionRisk okuması tam mutabakat SAYILIYORDU
        #    (karşılaştırma/defter/koruma doğrulaması YOKTU) ve API
        #    hatasında erken dönüş enforce/çıkış/korumayı atlıyordu. Artık
        #    _feed_recovery_reconcile startup_reconcile ile tutarlı 9
        #    kontrol çalıştırır; latch DB'de VE süreç belleğinde tutulur
        #    (güvenli yazım sırası: reconciled_ok=1 → pending=0 → bellek
        #    False — nihai kapı ikisini de okur, geçiş yarışı YOK).
        if self._get_state("feed_recovered_pending_reconcile") == "1" or \
                self._feed_pending_reconcile_memory:
            try:
                rec = self._feed_recovery_reconcile(now)
            except Exception as e:        # noqa: BLE001 — fail-closed backstop
                # beklenmeyen hata — recovery tamamlanmamış sayılır;
                # bellek yedeği + DB latch girişi bloke tutar
                self._stage_error_event("FEED_RECONCILE_ERROR",
                                        "risk_tick.feed_reconcile", e,
                                        note="tam mutabakat bu turda "
                                             "tamamlanmadı")
                cyc["feed_reconcile"] = "ERROR"
                cyc["reconcile_pending"] = True
            else:
                cyc["feed_reconcile"] = ("OK" if rec.get("recovered")
                                         else str(rec.get("reason",
                                                          "PENDING")))
                if not rec.get("recovered"):
                    cyc["reconcile_pending"] = True
            # §3.D: recovery tamamlanamadıysa erken dönüş YOK — risk_tick'in
            # kalanı (enforce/SAFE_EXIT/koruma/çıkış) ÇALIŞMAYA DEVAM EDER;
            # ENTRY bloke ≠ REDUCE/PROTECT/SAFE_EXIT engelleme.
        # 3) funding mutabakatı (gerçek income kayıtları — ~60s'de bir)
        if now - int(self._get_state("last_funding_sync") or 0) > 60_000:
            self._sync_funding(now)
        # 3.1) AŞAMA 5.2 (GÖREV 8 P0'dan taşındı): UNKNOWN giriş
        # komisyonlarını salt-okunur userTrades'ten doğrula (~60s'de bir;
        # orderId kanıtı). enforce'tan ÖNCE çalışır → kesinleşen komisyon
        # AYNI tick'in risk kararına girer (zarar alkalanmaz). CONFIRMED
        # asla ezilmez.
        if now - int(self._get_state("last_entry_comm_probe") or 0) \
                > 60_000:
            self._set_state("last_entry_comm_probe", now)
            try:
                self._probe_entry_commissions(now)
            except Exception as e:
                self.rm._event("ENTRY_COMM_PROBE_ERROR",
                               f"{type(e).__name__}: {e}")
        # 3.6) yabancı açık emir gözetimi (görev 2026-11-27 §3.6):
        # CLIENT_PREFIX taşımayan açık emir (regular/algo) → giriş kilidi.
        # ~60 saniyede bir yeniden okunur; okunamayan bileşen varsa latch
        # KANITSIZ temizlenmez (fail-closed).
        if now - int(self._get_state("last_unowned_order_check") or 0) \
                > 60_000:
            self._unowned_order_check(now)
        # 3.5) askıda kalan giriş emirlerini çöz (§2.3: client id ile sorgu;
        # çözülmeden yeni giriş zinciri ilerleyemez). GÖREV 2026-11-27 kusur
        # 1: FILLED ama deftere işlenmemiş (pos_id'siz) emirler DAHİL — ENA
        # vakasında bu emir hiç yeniden ele alınmıyordu.
        for row in self._db_fetchall(
                "SELECT client_id, symbol FROM live_orders WHERE kind="
                "'ENTRY' AND (status IN ('UNKNOWN','SUBMITTED',"
                "'PARTIALLY_FILLED') OR (status='FILLED' AND (pos_id IS "
                "NULL OR pos_id='')))"):
            # GÖREV 2026-12-09 (P0, Aşama 2.2.C): tek emrin çözümleme
            # hatası (borsa VEYA defter kaynaklı) risk_tick'in kalanını
            # (enforce/çıkış/koruma) devre dışı bırakamaz — emir başına
            # görünür olay, döngü devam eder. Borsa hataları zaten
            # _resolve_entry_order_locked içinde sınıflanır (UNKNOWN emir
            # körlemesine yeniden POST EDİLMEZ — §2.3).
            try:
                self._resolve_entry_order(row[0], row[1])
            except (ExchangeUnavailable, BinanceApiError) as e:
                self._stage_error_event(
                    "ENTRY_RESOLVE_ERROR", "risk_tick.resolve_entry", e,
                    symbol=row[1], client_id=row[0],
                    note="askıda giriş emri bu turda çözülemedi")
            except Exception as e:
                self._stage_error_event(
                    "ENTRY_RESOLVE_ERROR", "risk_tick.resolve_entry", e,
                    symbol=row[1], client_id=row[0],
                    note="beklenmeyen hata — sonraki tick yeniden denenir")
        # 3.7) AŞAMA 5.5 (R7): pause/revoke sonrası dolmamış giriş emri
        # politikası (~60s'de bir; varsayılan YALNIZ görünür alarm — iptal
        # bayrağı operatör kararı). Çıkış/koruma akışlarından BAĞIMSIZ ve
        # onları etkilemez.
        if now - int(self._get_state("last_resting_policy_check") or 0) \
                > 60_000:
            self._set_state("last_resting_policy_check", now)
            try:
                pol = self._resting_entry_policy(now)
                if pol:
                    cyc["resting_entry_policy"] = pol
            except Exception as e:
                self.rm._event("RESTING_POLICY_ERROR",
                               f"{type(e).__name__}: {e}")
        # 4) limit değerlendirme (SAFE_EXIT / HALT tetikleri)
        result_bad = None
        enforce_failed = False
        try:
            actions = self.rm.enforce(now)
            # R3-P0 (2026-12-09): SONUÇ sözleşmesi — eksik/bozuk/beklenmeyen
            # tipte sonuç, koruma değerlendirmesinin TAMAMLANMADIĞI anlamına
            # gelir → aşağıda aynı fail-closed yoluna girer (eskiden None
            # sonuç TypeError ile patlatırdı; kabul denetimi S3).
            result_bad = self._validate_enforce_actions(actions)
            if result_bad is None:
                # ONARIM 2026-12-08 (F3): başarılı enforce ardışık hata
                # sayacını sıfırlar (yalnız ART ARDA hata sayılır).
                try:
                    self._set_state("enforce_fail_consecutive", "0")
                except sqlite3.Error:
                    pass
                # R3-P0: başarılı değerlendirme koruma güncelliğini kanıtlar
                # (giriş KİLİDİNİ açmaz — yalnız güncellik işaretler)
                self._protection_mark_ok()
        except Exception as e:
            actions = [{"action": "ENFORCE_ERROR", "error": str(e)}]
            enforce_failed = True
            # ONARIM 2026-12-08 (P0/P1 denetim F3): yutulan enforce hatası
            # risk-limit çıkışlarını (SAFE_EXIT/HALT tetikleri) süreç ayakta
            # kalırken sessizce devre dışı bırakırdı. Artık (a) her hata
            # görünür risk olayı, (b) ART ARDA hata sayılır. HALT yalnız
            # operatör bayrağıyla (enforce_fail_halt_enabled TAM OLARAK '1';
            # varsayılan KAPALI → mevcut davranış birebir korunur).
            # OPERATÖR ONAYI GEREKLİ alanıdır (bkz. onarım raporu F3).
            try:
                self._note_protection_loop_failure(
                    "ENFORCE_ERROR", "enforce_fail_consecutive", e)
            except Exception:
                pass   # sayaç yazılamadı — döngü yaşasın; hata zaten cyc'de
        else:
            if result_bad is not None:
                # R3-P0: sonuç bozuk → koruma değerlendirmesi TAMAMLANMADI:
                # görünür olay + sayaç + KALICI giriş kilidi (çökme YOK)
                actions = [{"action": "ENFORCE_ERROR", "error": result_bad}]
                enforce_failed = True
                try:
                    self._note_protection_loop_failure(
                        "ENFORCE_ERROR", "enforce_fail_consecutive",
                        ValueError(result_bad))
                except Exception:
                    pass
        # 4.1) R3B-P0 (2026-12-09) — S6b: koruma döngüsü arızalıyken AÇIK
        # POZİSYONLARIN onaylı -5 zarar limiti değerlendirmesi kaybolmasın.
        # Yalnızca enforce BAŞARISIZ olduğunda çalışır; rm.enforce yeniden
        # çağrılmaz, ENTRY kilidi açılmaz, HALT politikası değişmez.
        # Değerlendirme de yapılamıyorsa kalıcı görünür kayıt — uydurma
        # EXIT YOK; ENTRY kilidi zaten aktif (R3 latch).
        if enforce_failed:
            try:
                actions.extend(self._fallback_loss_exit_eval(now))
            except Exception as e:
                self.rm._event(
                    "PROTECTION_EXIT_UNVERIFIED",
                    f"bağımsız zarar değerlendirmesi yapılamadı: "
                    f"{type(e).__name__}: {e} — açık pozisyonların güvenliği "
                    "doğrulanamıyor; ENTRY kilidi sürüyor")
        cyc["risk_actions"] = actions
        for a in actions:
            if isinstance(a, dict) and a.get("action") == "SAFE_EXIT":
                self.initiate_risk_exit(a["pos_id"], "POSITION_LOSS_LIMIT")
        # 5) HALT zinciri (varsa ilerlet; tetik enforce'tan gelmiş olabilir)
        if self.rm.status == STATUS_HALTED and self.halt_state == HALT_ACTIVE:
            self._transition_halt(HALT_INTENT,
                                  f"toplam net zarar -10 ({self.rm.status})")
        if self.halt_state != HALT_ACTIVE:
            try:
                self.run_halt_sequence()
            except (ExchangeUnavailable, BinanceApiError) as e:
                # GÖREV 2026-12-09 (P0): HALT defter işlemlerinin borsa
                # hatası çıkış akışlarını durdurmasın — HALT sonraki tick
                # ilerlemeye devam eder (durum kalıcı).
                self._stage_error_event(
                    "HALT_SEQUENCE_ERROR", "risk_tick.halt_sequence", e,
                    note="HALT ilerlemesi sonraki tick sürer")
            cyc["halt_state"] = self.halt_state
        # 6) çıkış akışları + koruma doğrulama + drift
        # GÖREV 2026-12-09 (P0, Aşama 2.2.D + Aşama 4): tek pozisyonun çıkış
        # hatası DİĞER pozisyonların risk kontrollerini devre dışı bırakmaz —
        # pozisyon başına izolasyon + görünür olay; hatalı pozisyonun çıkış
        # durumu kendi fail-closed durumunda (X_UNCONFIRMED vb.) kalır.
        for pos in self.rm.open_positions():
            try:
                self._progress_exit(pos["pos_id"])
            except (ExchangeUnavailable, BinanceApiError) as e:
                self._stage_error_event(
                    "EXIT_PROGRESS_ERROR", "risk_tick.progress_exit", e,
                    symbol=pos["symbol"], pos_id=pos["pos_id"],
                    note="bu pozisyonun çıkışı sonraki tick yeniden denenir")
        # 6.3) HYP-031 arm'i: holding_H (168h) tutma çıkışı (prereg
        # holding_H=168h; haftalık kesitsel momentum sözleşmesinin ÇIKIŞ
        # kuralı — bakım: giriş kaynağı arm'ine özgü).
        if self.entry_source == ENTRY_SOURCE_HYP031:
            try:
                self._hyp031_holding_exits(now)
            except Exception as e:
                cyc["hyp031_hold_exit_error"] = f"{type(e).__name__}: {e}"
        # 6.4) GÖREV 2026-11-28 recovery: commit sonrası koruma temizliği
        # KALAN İŞLERİ (CLOSED + P_CLEANUP) — her tick idempotent taranır;
        # Binance erişilemezse pending KALIR, sonraki tick yeniden dener.
        # Normal pozisyon yönetiminden AYRI akıştır (_progress_exit'e
        # dokunmaz). Tarama DB-select'tir; pending yoksa ağ çağrısı YOK.
        try:
            self.recover_pending_protection_cleanups(now)
        except Exception as e:
            cyc["protection_cleanup_error"] = str(e)
        self._verify_protections(now)
        try:
            self._drift_check(now)
        except (ExchangeUnavailable, BinanceApiError) as e:
            # GÖREV 2026-12-09 (P0, Aşama 2.2.G): BinanceApiError (imzalı
            # positionRisk — -2015 ailesi) da drift'i doğrulanamıyor yapar;
            # okunamayan durum ASLA 'pozisyon yok' okunmaz (F-c/F-d).
            # Latch: kalıcı drift_unverifiable=1 → _entry_blockers fail-closed
            # (eski davranış yalnız cyc alanı yazıyordu — blokete bağlı
            # DEĞİLDİ; okunamayan mutabakat girişi engellemeli). Bellek
            # yedeği ÖNCE; DB yazımı başarısız olsa da korumalı (_protection
            # kilidiyle aynı sıralama dersi — latch yazımı patlamamalı).
            # Olay yalnız İLK oluşumda (5 sn'lik tick başına olay yazımı —
            # POSITION_DRIFT taşması dersi; latch her tick yeniden set
            # edilir, gözlemlenebilirlik kısılır, güvenlik KISILMAZ).
            first_drift_fail = not self._drift_unverifiable_memory
            self._drift_unverifiable_memory = True
            try:
                self._set_state("drift_unverifiable", 1)
            except Exception as db_err:
                self._stage_error_event(
                    "DRIFT_LATCH_WRITE_ERROR", "risk_tick.drift_check",
                    db_err,
                    note="bellek yedeği aktif — süreç yine de fail-closed")
            if isinstance(e, BinanceApiError) and first_drift_fail:
                self._stage_error_event(
                    "DRIFT_API_ERROR", "risk_tick.drift_check", e,
                    note="mutabakat okunamadı — giriş fail-closed")
            cyc["drift_unverifiable"] = True   # F-c: okunamadı → blok nedeni
        cyc["open_positions"] = len(self.rm.open_positions())
        cyc["rm_status"] = self.rm.status
        # NET-PROFIT EXIT SHADOW (OFF varsayilan): salt-okunur gozlem,
        # emir URETMEZ, mevcut EXIT/stop/holding zincirine dokunmaz.
        try:
            if self._net_profit_shadow_enabled():
                cyc["net_profit_shadow"] = self._net_profit_shadow_tick(now)
        except Exception as e:
            cyc["net_profit_shadow_error"] = f"{type(e).__name__}: {e}"
        self._log("live_cycles.jsonl", cyc)
        return cyc

    @staticmethod
    def _net_profit_shadow_enabled():
        import canary_net_profit_shadow as _nps
        return _nps.shadow_enabled()

    def _net_profit_shadow_tick(self, now_ms):
        """SHADOW degerlendirmesi: yalniz okuma + JSONL audit. Donus
        ozet satirlari (karar listesi). Emir gonderilmez."""
        import canary_net_profit_shadow as _nps
        return _nps.run_shadow_tick(self, now_ms)

    def _unowned_order_check(self, now):
        """Açık emir sahiplik taraması (görev 2026-11-27 §3.6).

        openOrders + openAlgoOrders içinde CLIENT_PREFIX (C281) taşımayan
        tek bir açık emir varsa unowned_order_seen latch'i atanır →
        _entry_blockers yeni girişi ENGELLER. Bilinmeyen sahipli emir
        kanıtlanmış temizlik olmaksızın sessizce yok sayılmaz.
        Fail-closed: bir bileşen okunamazsa latch KANITSIZ TEMİZLENMEZ
        (yalnızca iki okuma de başarılı ve temizse 0 yazılır).

        BÖLÜM 18 inceleme düzeltmesi: bu kontrol imzalı uçtan gelen
        BinanceApiError'da (-2015/-1021/4xx) istisna YAYMAZ — yayarsa
        risk_tick'in ÇIKIŞ değerlendirme bölümleri (SAFE_EXIT enforce,
        HALT zinciri, koruma doğrulama) o turda atlanır ve kalıcı hatada
        çıkış izlemesi süresiz körleşir. Okunamayan tarama latch'i
        değiştirmez, sessizce geri döner (kanıt gelince tekrar denenir)."""
        try:
            open_orders = self.exchange.open_orders()
        except ExchangeError:
            return None
        try:
            open_algos = self.exchange.open_algo_orders()
            algos_ok = True
        except ExchangeError:
            open_algos = []
            algos_ok = False
        unowned = [o.get("clientOrderId") or f"nosid:{o.get('symbol')}"
                   for o in open_orders
                   if not (o.get("clientOrderId") or "").
                   startswith(CLIENT_PREFIX)]
        unowned += [f"algo:{a.get('clientAlgoId') or a.get('symbol')}"
                    for a in open_algos
                    if not (a.get("clientAlgoId") or "").
                    startswith(CLIENT_PREFIX)]
        clean = not unowned and algos_ok
        # latch yalnız KANITLA düşer; okunamayan algo taraması varken
        # mevcut 'görüldü' durumu korunur
        if clean or str(self._get_state("unowned_order_seen")
                        or "0") != "1":
            self._set_state("unowned_order_seen", 1 if unowned else 0)
        self._set_state("last_unowned_order_check", now)
        if unowned:
            self.rm._event("UNOWNED_ORDER", ",".join(unowned)[:300])
        return {"unowned_orders": unowned, "algos_ok": algos_ok}

    def _sync_funding(self, now):
        """Gerçek FUNDING_FEE income kayıtlarını rm defterine yaz
        (INSERT OR REPLACE — çift sayım yok)."""
        for pos in self.rm.open_positions():
            try:
                rows = self.exchange.income(symbol=pos["symbol"],
                                            income_type="FUNDING_FEE",
                                            start_ms=pos["entry_ts"],
                                            limit=100)
            except (ExchangeUnavailable, BinanceApiError):
                continue
            for r in rows:
                ts = int(r.get("time", 0))
                if ts <= pos["entry_ts"]:
                    continue
                # Binance income: pozitif = alınmış, negatif = ödenmiş.
                # rm funding amount semantiği AYNI yönde (pozitif = alınmış,
                # negatif = ödenmiş/zarar) → doğrudan yaz
                income = float(r.get("income", 0) or 0)
                self.rm.note_funding(pos["pos_id"], ts, income)
        self._set_state("last_funding_sync", now)

    def _verify_protections(self, now):
        """Açık pozisyonların koruma emirleri borsada hâlâ açık mı?
        (F-c: doğrulanamıyorsa YENİ GİRİŞ bloke olur; hiçbir şey iptal
        edilmez.) PENDING/UNKNOWN koruma → çöz ve doğrula; kaybolduysa →
        yeniden yerleştir (taze positionRisk okuyarak — F-g); başarısızsa
        çıkış.

        GÖREV 2026-12-09 (P0, Aşama 2.2.E + Aşama 4): tek SEMBOLUN koruma
        doğrulama hatası diğer pozisyonların kontrolünü devre dışı
        bırakamaz — pozisyon başına izolasyon; borsa hatasında
        protection_unverifiable latch'i set edilir (giriş fail-closed) ve
        döngü devam eder.

        GÖREV F-c (2026-12-10) — GLOBAL latch sözleşmesi: latch tek bir
        pozisyonun BAŞARILI sorgusuyla TEMİZLENMEZ. Temizleme YALNIZCA
        aynı doğrulama turunda TÜM açık pozisyonların beklenen aktif
        Binance koruma emirleri doğrulandığında olur; herhangi bir
        pozisyon başarısız/eksik/UNKNOWN/PENDING ise fail-closed KALIR
        (pozisyon sıralamasından BAĞIMSIZ). rm.enforce başarısı Binance
        koruma doğrulamasının yerine GEÇMEZ — bu latch'i temizleyen tek
        yol bu döngüdür. Açık pozisyon yoksa engel yoktur (boş evren
        doğrulanmış sayılır; kapanış sonrası kalıcı takılan kilit önlenir)."""
        if now - int(self._get_state("last_protection_check") or 0) < 30_000:
            return
        self._set_state("last_protection_check", now)
        all_verified = True
        for pos in self.rm.open_positions():
            try:
                if not self._verify_protections_one(pos, now):
                    all_verified = False
            except (ExchangeUnavailable, BinanceApiError) as e:
                # okunamadı → latch (F-c); diğer pozisyonlar DEVAM eder
                all_verified = False
                self._set_state("protection_unverifiable", 1)
                self._stage_error_event(
                    "PROTECTION_VERIFY_ERROR",
                    "verify_protections", e, symbol=pos["symbol"],
                    pos_id=pos["pos_id"],
                    note="koruma doğrulanamıyor — giriş fail-closed")
            except Exception as e:
                # beklenmeyen hata: yine izole — latch + görünür olay
                all_verified = False
                self._set_state("protection_unverifiable", 1)
                self._stage_error_event(
                    "PROTECTION_VERIFY_ERROR",
                    "verify_protections", e, symbol=pos["symbol"],
                    pos_id=pos["pos_id"],
                    note="beklenmeyen hata — giriş fail-closed")
        # F-c global kararı: turun SONUNDA, TÜM pozisyonların sonucuna
        # göre. Hata yollarındaki anında latch=1 yazımları fail-closed
        # acele yazımıdır; buradaki toplu yazım NİHAİ değerdir (aynı
        # yönde idempotent). all_verified=True iken bu yazım başarısız
        # olursa latch 1 kalır — güvenli (fail-closed) yön.
        self._set_state("protection_unverifiable",
                        0 if all_verified else 1)

    def _verify_protections_one(self, pos, now):
        """_verify_protections'un tek pozisyonluk gövdesi (izolasyon).

        GÖREV F-c (2026-12-10): dönüş değeri BU TURDA pozisyonun korumasının
        Binance'te doğrulanıp doğrulanmadığıdır — True YALNIZCA beklenen
        koruma emrinin açık algo listesinde (aktif) bulunduğu turda.
        Başarısız/eksik/UNKNOWN/PENDING/yeniden yerleşim yolları False
        döner; protection_unverifiable latch'ine KARAR VERMEZ (topluluk
        kararı _verify_protections'un sonunda, TÜM pozisyonlar üzerinden).
        Eski kusur: başarılı tek sorgu latch'i anında 0 yapıyordu — başka
        bir pozisyon doğrulanamamış olsa bile (sıralamaya bağlı güvenlik
        deliği)."""
        lp = self._live_pos_row(pos["pos_id"])
        if lp is None:
            # AŞAMA 1 (P0) 2026-11-28: pozisyon deftere işlendi ama
            # live_positions satırı yazılamadan kesilme (crash penceresi)
            # — eskiden sessizce ATLANIYORDU (koruma hiç doğrulanmaz,
            # alarm yok). Onar + normal akışa al; korumasızsa çıkış.
            self._repair_missing_live_pos_row(pos["pos_id"])
            lp = self._live_pos_row(pos["pos_id"])
            if lp is None:
                return False       # satır yok → doğrulanamaz (eksik)
        cid = lp.get("protection_client_id")
        if lp["protection_status"] == P_PENDING and not cid:
            # P0 2026-12-18 — SOON pos13 vakası: yerleşim guard'ı
            # query_algo_order -2013 (NO_SUCH_ORDER) hatasıyla karşılaşmış,
            # eski is_unknown_order eşlemesi bunu tanımadığından
            # "mevcut algo sorgulanamadı (fail-closed)" P_PENDING'sine
            # düşmüş ama cid YAZILMAMIŞTIR (cid yalnız POST başarısında
            # yazılır). cid'siz PENDING için kurtarma yolu YOKTU:
            # _recover_lost_protection cid ister, aşağıdaki PENDING dalı
            # da cid'siz atlanır → pozisyon ömür boyu doğrulanamaz,
            # protection_unverifiable global latch TÜM girişleri bloklar
            # (VPS kanıtı: 12-17 18:50Z'den beri). Onarım: cid'siz PENDING
            # = yerleşimin borsaya hiç başarılı kancası yok → yeniden
            # yerleştir (_place_protection imzalı GET korumasıyla girer —
            # borsada yaşayan bir algo bulunursa mükerrer stop ÜRETİLMEZ).
            # Bu tur yine doğrulanmış SAYILMAZ (fail-closed dönüş
            # sözleşmesi korunur); doğrulama sonraki turda cid üzerinden
            # normal akışla yapılır.
            res = self._place_protection(pos["pos_id"], now)
            # P0 2026-12-18 (inceleme P1-1): POST ve skip-existing yolları
            # client_id döndürür — cid'yi BURADA da yaz (savunma ikinci
            # katman: skip-existing kök yazımı + bu yazım).
            if not hasattr(self, "_prot_no_cid_fails"):
                self._prot_no_cid_fails = {}
            rcid = res.get("client_id")
            n_fail = None
            if rcid:
                self._update_live_pos(pos["pos_id"],
                                      protection_client_id=rcid)
                self._prot_no_cid_fails.pop(pos["pos_id"], None)
            else:
                # P2-2 (inceleme): kalıcı hatada sınırsız sessiz retry
                # YOK — ardışık başarısızlık sayacı; her 20. denemede
                # görünür PROTECTION_RETRY_EXHAUSTED alarmı (retry DEVAM
                # EDER — koruma eksikken denemeyi bırakmak güvenli değil;
                # −5 SAFE_EXIT bağımsız korumayı sürdürür).
                n_fail = 1 + self._prot_no_cid_fails.get(pos["pos_id"], 0)
                self._prot_no_cid_fails[pos["pos_id"]] = n_fail
                if n_fail % 20 == 0:
                    self.rm._event(
                        "PROTECTION_RETRY_EXHAUSTED",
                        json.dumps({"pos_id": pos["pos_id"],
                                    "symbol": pos["symbol"],
                                    "attempts": n_fail,
                                    "note": "cid'siz koruma retry'i 20'nin "
                                            "katında hâlâ başarısız — "
                                            "operatör müdahalesi"})[:400])
            self.rm._event(
                "PROTECTION_RETRY_NO_CID",
                json.dumps({"pos_id": pos["pos_id"],
                            "symbol": pos["symbol"],
                            "cid": rcid,
                            "status": res.get("status"),
                            "attempt": n_fail,
                            "note": res.get("note", "")})[:400])
            if res.get("status") == P_FAILED:
                self.initiate_risk_exit(pos["pos_id"],
                                        "PROTECTION_LOST")
            return False
        if lp["protection_status"] == P_PENDING and cid:
            o = self._order_row(cid)
            if o and o["status"] == O_REJECTED:
                self._update_live_pos(pos["pos_id"],
                                      protection_status=P_FAILED)
                self.initiate_risk_exit(pos["pos_id"],
                                        "PROTECTION_REJECTED")
                return False       # reddedildi → bu turda doğrulanmış değil
            # P1 2026-12-17 — ASTER vakası: yeniden yerleşim sonrası emir
            # satırı durumu borsadan gelen "NEW" olur; retry kümesi
            # (INTENT/UNKNOWN/SUBMITTED) NEW'İ DIŞLADIĞINDAN doğrulama
            # HİÇ çalışmıyor, PENDING sonsuza dek donuyordu. NEW artık
            # kapsamda; TERMINAL durumlar (TRIGGERED/FILLED/CANCELED/
            # EXPIRED/REJECTED) kapsam DIŞI kalır (yeniden doğrulanmaz).
            if o and o["status"] in _PROTECTION_RETRY_ORDER_STATUSES:
                # tam sözleşme doğrulaması (alan-birebir + stop sözleşmesi)
                res = self._verify_protection_order_detailed(
                    pos["pos_id"], cid)
                if res["verified"]:
                    return True
                if res["absent"]:
                    # emrin borsada AKTİF OLMADIĞI sorguyla kanıtlandı
                    # (-2011 / terminal) → kayıp-koruma kurtarma yolu
                    # (yeniden yerleşim ÖNCE imzalı GET korumasından geçer
                    # — mükerrer stop YOK)
                    return self._recover_lost_protection(pos, cid, now)
                return False       # uyuşmazlık/okuma hatası → fail-closed
        if lp["protection_status"] != P_VERIFIED:
            return False           # PENDING/UNKNOWN/... → doğrulanmış değil
        try:
            still = any(o.get("clientAlgoId") == cid
                        for o in self.exchange.open_algo_orders(
                            symbol=pos["symbol"]))
        except (ExchangeUnavailable, BinanceApiError) as e:
            self._set_state("protection_unverifiable", 1)  # F-c (acele)
            self._stage_error_event(
                "PROTECTION_VERIFY_ERROR", "verify_protections.open_algos",
                e, symbol=pos["symbol"], pos_id=pos["pos_id"],
                note="koruma doğrulanamıyor — giriş fail-closed")
            return False
        if not still:
            return self._recover_lost_protection(pos, cid, now)
        return True

    def _recover_lost_protection(self, pos, cid, now):
        """P1 2026-12-17 — beklenen koruma emri borsada artık AKTİF DEĞİL
        (open listede yok / sorgu -2011 / terminal durum). Tetiklenmiş
        olabilir → pozisyon durumu positionRisk ile AYRIŞTIRILIR:
        flat → P_TRIGGERED + kapanış finalize; açık → yeniden yerleşim
        (_place_protection İMZALI GET korumasıyla — mevcut yaşayan algo
        bulunursa mükerrer stop ÜRETİLMEZ). Yeniden yerleşim sonucu
        yapılandırılmış PROTECTION_RETRY olayıyla kayda geçer.

        P1-B2 2026-12-17 — EŞZAMANLILIK: 'absent' kararı bu metodun
        DIŞINDA verilir (_verify_protection_order_detailed'ın kilitsiz
        doğrulama sorgusuyla) — bu arada başka worker (canary-strategy
        giriş dolması yolu) AYNI cid'nin yerleşimini tamamlamış olabilir.
        Kurtarma, _protection_placement_lock'i ALDIKTAN SONRA durumu
        YENİDEN kontrol eder: borsada yaşayan emir bulunursa yeniden
        yerleşim YAPILMAZ, mevcut emir kayda tazelenir ve doğrulama
        devralınır (PROTECTION_PLACE_SKIPPED_EXISTING — path alanı
        kurtarma-yeniden-kontrol olarak işaretlenir).

        Dönüş her zaman False: bu turda koruma doğrulanmış DEĞİL
        (fail-closed; yeniden yerleşim PENDING olur, ancak sonraki turda
        doğrulanabilir) — _verify_protections_one'un önceki gövdesinin
        birebir taşımasıdır."""
        with self._protection_placement_lock:
            # --- P1-B2: kilidi aldıktan sonra durumu YENİDEN doğrula ---
            # (karar kilitsiz verildiyse bu arada yerleşim gerçekleşmiş
            # olabilir; -2011/terminal → karar GEÇERLİ, kurtarma sürer)
            try:
                existing = self.exchange.query_algo_order(
                    symbol=pos["symbol"], client_algo_id=cid)
            except BinanceApiError as e:
                if not e.is_unknown_order():
                    # okunamadı → fail-closed: bu turda kurtarma YOK
                    # (yeniden yerleşme kararı bayat/kanıtsız bilgiyle
                    # VERİLEMEZ)
                    self._stage_error_event(
                        "PROTECTION_RECOVERY_RECHECK_ERROR",
                        "recover_lost_protection.query_algo", e,
                        symbol=pos["symbol"], pos_id=pos["pos_id"],
                        client_id=cid,
                        note="kurtarma öncesi yeniden sorgu okunamadı — "
                             "bu turda kurtarma YOK (fail-closed)")
                    return False
                existing = None              # -2011: borsada emir YOK
            except ExchangeUnavailable as e:
                self._stage_error_event(
                    "PROTECTION_RECOVERY_RECHECK_ERROR",
                    "recover_lost_protection.query_algo", e,
                    symbol=pos["symbol"], pos_id=pos["pos_id"],
                    client_id=cid,
                    note="kurtarma öncesi yeniden sorgu okunamadı — "
                         "bu turda kurtarma YOK (fail-closed)")
                return False
            if isinstance(existing, dict) and \
                    existing.get("clientAlgoId") == cid and \
                    (existing.get("algoStatus") or existing.get("status")) \
                    == "NEW":
                # başka worker yerleşimi TAMAMLADI → mevcut emri kullan,
                # ikinci POST ÜRETME (mükerrer stop kapanışı)
                self._upsert_order(cid, "PROTECTION", pos["symbol"], "NEW",
                                   pos_id=pos["pos_id"],
                                   exchange_id=str(existing.get("algoId")
                                                   or ""),
                                   result=existing)
                self.rm._event(
                    "PROTECTION_PLACE_SKIPPED_EXISTING",
                    json.dumps({"pos_id": pos["pos_id"],
                                "symbol": pos["symbol"], "cid": cid,
                                "algo_id": str(existing.get("algoId")),
                                "trigger": existing.get("triggerPrice")
                                or existing.get("stopPrice"),
                                "path": "recovery_recheck",
                                "note": "kurtarma yeniden kontrolünde "
                                        "yaşayan koruma bulundu — "
                                        "mükerrer stop üretilmedi"})[:400])
                # mevcut emrin sözleşme doğrulamasını devral (başarı
                # P_VERIFIED yazar); bu tur yine doğrulanmış SAYILMAZ
                # (fail-closed dönüş sözleşmesi korunur)
                self._verify_protection_order_detailed(pos["pos_id"], cid)
                return False
            # --- mevcut gövde (birebir): karar geçerli → kurtarma sürer ---
            try:
                amt = self._exchange_amt(pos["symbol"])
            except (ExchangeUnavailable, BinanceApiError):
                return False
            if amt is None or abs(amt) < 1e-12:
                self._update_live_pos(pos["pos_id"],
                                      protection_status=P_TRIGGERED)
                self._check_flat_and_finalize(pos["pos_id"])
            else:
                # koruma kaybolmuş ama pozisyon açık → YENİDEN yerleştir
                self._update_live_pos(pos["pos_id"],
                                      protection_status=P_PENDING)
                res = self._place_protection(pos["pos_id"], now)
                self.rm._event(
                    "PROTECTION_RETRY",
                    json.dumps({"pos_id": pos["pos_id"],
                                "symbol": pos["symbol"], "cid": cid,
                                "status": res.get("status"),
                                "note": res.get("note", "")})[:400])
                if res.get("status") == P_FAILED:
                    self.initiate_risk_exit(pos["pos_id"],
                                            "PROTECTION_LOST")
            return False

    def _drift_check(self, now):
        """Defter ↔ borsa pozisyon tutarlılığı (F-c/F-d: okunamayan durum
        ASLA 'pozisyon yok' okunmaz; drift → giriş bloğu)."""
        pr_map = self._position_risk_map()
        drift = []
        for pos in self.rm.open_positions():
            amt = self._exchange_amt(pos["symbol"], pr_map)
            if amt is None:
                continue
            if abs(amt) < 1e-12:
                resolved = self._resolve_unexpected_flat(pos, pr_map)
                if not resolved:
                    drift.append({"symbol": pos["symbol"],
                                  "kind": "FLAT_UNRESOLVED"})
            elif abs(pos["direction"] * pos["units"] - amt) > \
                    abs(amt) * 1e-6 + 1e-12:
                drift.append({"symbol": pos["symbol"], "kind": "SIZE_MISMATCH",
                              "ledger": pos["direction"] * pos["units"],
                              "exchange": amt})
        for sym, row in pr_map.items():
            if abs(float(row.get("positionAmt", 0) or 0)) >= 1e-12 and \
                    not any(p["symbol"] == sym
                            for p in self.rm.open_positions()):
                drift.append({"symbol": sym, "kind": "UNOWNED_POSITION"})
        if drift:
            self._set_state("unowned_position_seen", 1)
            # FORENSİK 2026-11-29 (ENA pos 1 canlı ölçümü): sürekli drift
            # her tick'te (~5 sn) AYNI kaydı basıyordu — 17.280 satır/gün,
            # risk_events sınırsız büyüyor. Kayıt artık yalnız İLK
            # oluşumda (imza değişimi) + 10 dakikada bir kalp atışında;
            # GİRİŞ KİLİDİ (unowned_position_seen) her tick yeniden set
            # edilir — gözlemlenebilirlik kısılır, güvenlik KISILMAZ.
            sig = json.dumps(drift)[:300]
            last_sig = self._get_state("last_drift_event_sig") or ""
            try:
                last_ts = int(self._get_state("last_drift_event_ts") or 0)
            except (TypeError, ValueError):
                last_ts = 0
            if sig != last_sig or now - last_ts >= 600_000:
                self.rm._event("POSITION_DRIFT", sig)
                self._set_state("last_drift_event_sig", sig)
                self._set_state("last_drift_event_ts", now)
        else:
            # temiz durumda latch'i çöz (aksi halde giriş sonsuza dek bloke
            # kalırdı); yalnız bu tick'in kanıtıyla sıfırlanır
            self._set_state("unowned_position_seen", 0)
        # GÖREV 2026-12-09 (P0): drift okundu (pr_map başarılı) — okunamama
        # latch'i ancak BU kanıtla çözülür (fail-closed çözülme yok). Yalnız
        # latch'liyken yaz (tick başına gereksiz DB yazımı olmasın); bellek
        # yedeği her durumda temizlenir (kanıt bu süreçte görüldü).
        self._drift_unverifiable_memory = False
        if str(self._get_state("drift_unverifiable") or "0") != "0":
            try:
                self._set_state("drift_unverifiable", 0)
            except Exception as db_err:
                self._stage_error_event(
                    "DRIFT_LATCH_WRITE_ERROR", "drift_check.clear", db_err,
                    note="latch DB'de 1 kalabilir — sonraki tick yeniden "
                         "çözmeye çalışır")
        return drift

    # =========================================================================
    # STRATEGY LOOP (§4.1 — 300s H1; risk loop'u BEKLEMEZ)
    # =========================================================================
    # ========================================================================
    # GÖREV §2 (2026-11-26): CANARY AI BRAIN → EXECUTION yolu (BRAIN_PRIMARY)
    #
    # Beynin BRAIN_DB'deki son döngüsündeki CANDIDATE kayıtları (LONG ve
    # SHORT ayrı) giriş zincirine taşınır. Her aday kanonik try_entry
    # zincirinden geçer: ENTRY PAUSE, HALT, yön kilidi, T0, mutabakat,
    # sahiplik, likidasyon, ilk-pozisyon, boyutlama (borsa filtreleri),
    # CROSS risk kapısı (AccountRiskGate + canary_risk bütçeleri), flock
    # giriş kapısı, idempotency (brainsig:{decision_id}).
    # Beyin önerisi emir DEĞİLDİR: suggested_notional yalnız politika
    # tavanına kadar kabul edilir; son kararı bağımsız risk kapısı verir.
    # ========================================================================
    def _brain_sig(self, decision_id):
        """AŞAMA 3 (P1): brainsig:{decision_id} anahtarının yaşam döngüsü
        durumunu çözümle → (state, ts). state=None → NEW (hiç
        değerlendirilmedi). Değer "STATE@ts" biçimindedir; "@" içermeyen
        değer (eski biçim yön sayısı DAHİL) bozulmuş/eski kabul edilir ve
        ts=None döner — tüketim kararı çağıranındadır (tanınmayan değer
        tüketilmiş sayılır, fail-closed)."""
        v = self._get_state(f"brainsig:{decision_id}")
        if v is None:
            return None, None
        state, sep, ts_s = str(v).partition("@")
        if not sep or not state:
            return str(v), None
        try:
            return state, int(ts_s)
        except ValueError:
            # Durum kısmı tanınır (ör. RETRYABLE_BLOCK) ama zaman damgası
            # okunamıyor → durumu koru, ts=None: tüketim kararı değişmez,
            # yalnız throttle gevşer (aşağıda due=True).
            return state, None

    def _brain_sig_consumed(self, decision_id):
        """Karar KALICI olarak tüketilmiş mi? (NEW/RETRYABLE_BLOCK =
        False → yeniden değerlendirilebilir)."""
        state, _ = self._brain_sig(decision_id)
        return state is not None and state != BD_RETRYABLE_BLOCK

    def _brain_retry_due(self, decision_id, now_ms):
        """Kararın (re)değerlendirme zamanı geldi mi? NEW (hiç
        değerlendirilmemiş) → hemen due. RETRYABLE_BLOCK → ts yoksa
        due (yalnız throttle gevşer), varsa BRAIN_DECISION_RETRY_MS
        aralık. Diğer durumlar bu noktaya gelemez (consumed kontrolü
        önce gelir) — savunmacı False."""
        state, ts = self._brain_sig(decision_id)
        if state is None:
            return True
        if state != BD_RETRYABLE_BLOCK:
            return False
        return ts is None or now_ms - ts >= BRAIN_DECISION_RETRY_MS

    def _brain_sig_write(self, decision_id, state, now_ms=None):
        """Karar yaşam döngüsü durumu yaz (RETRYABLE_BLOCK zaman damgası
        taşır; terminal durumlar düz değer)."""
        if not decision_id:
            return
        v = state
        if state == BD_RETRYABLE_BLOCK:
            t = int(now_ms if now_ms is not None else self._now())
            v = f"{state}@{t}"
        with self._lock:
            self._set_state(f"brainsig:{decision_id}", v)

    def _brain_retryable_block(self, decision_id, now_ms,
                               timeout_s=30.0):
        """Kilitsiz bölgeden RETRYABLE_BLOCK yazımı — eşzamanlı ilerleme
        yarışının kapanışı (2026-12-11, test_concurrent_same_decision_
        single_order flaky'sinin kök nedeni).

        Sorun: try_entry'in erken brainsig kontrolü ile entry_lock
        altındaki nihai kontrolü arasında kararın durumu YAZILMAZ
        (tasarım: tüketim yalnız ilerleme noktalarında yazılır). Aynı
        kararın eşzamanlı ikinci değerlendirmesi bu aralıkta bloker
        listesinde kararın KENDİ ilerlemesini görebilir (bekleyen giriş
        emri / açık pozisyon — kazananın INTENT satırı) ve blind
        BD_RETRYABLE_BLOCK yazarak kazananın BD_RESERVED_INTENT
        rezervasyonunu EZEBİLİRDİ: tüketilmiş karar yeniden açılır,
        tazelik penceresi dolduğunda ikinci POST'a kadar gider (§2
        ihlali). Kazananın INTENT satırı + brainsig rezervasyonu
        entry-gate flock'u ALTINDA yazılır; bu yazım da AYNI flock'u
        alır → ya ilerlemenin TAMAMINI görür ya hiçbirini.

        True  → RETRYABLE_BLOCK yazıldı (bloker gerçek; çağıran BLOCKED
                etiketiyle devam eder).
        False → karar bu arada tüketilmiş; çağıran
                DUPLICATE_BRAIN_DECISION etiketiyle çıkar (duruma
                DOKUNULMAZ). decision_id yoksa True (H1 yolu değişmez).
        Kilit alınamazsa (EntryGateBusy) yazılmaz ve True döner —
        fail-closed: throttle'suz yeniden değerlendirme, durum bozulması
        riskinden önceliklidir; olay kayda geçer.

        Not: _brain_tick adayları sıralı değerlendirir ve flock yalnız
        her adayın try_entry kritik bölümü için tutulur — üretimde bu
        noktaya gelindiğinde flock boştur (bekleme yalnız eşzamanlı
        ikinci değerlendirme yarışında ortaya çıkar)."""
        if not decision_id:
            return True
        try:
            with entry_gate(self.db_path, timeout_s=timeout_s):
                if self._brain_sig_consumed(decision_id):
                    return False
                self._brain_sig_write(decision_id, BD_RETRYABLE_BLOCK,
                                      now_ms)
                return True
        except EntryGateBusy as e:
            try:
                self.rm._event(
                    "BRAIN_SIG_WRITE_SKIPPED",
                    f"{decision_id} RETRYABLE_BLOCK yazımı atlandı "
                    f"(entry-gate kilidi alınamadı: {e}) — karar durumu "
                    "değişmedi, sonraki döngüde yeniden değerlendirilir")
            except Exception:
                pass
            return True

    # GÖREV 2026-12-02 §2 (P0): aday işleniş sırası artık ALFABETİK DEĞİL.
    # Eski davranış: sorted(key=decision_id) — sembol adı alfabetik öncelik
    # kazandırıyordu (1000SHIBUSDT/AAVEUSDT slotları bu yüzden aldı; bkz.
    # ~/canary-brain-root-cause-audit-20261202.md P0-1). Yeni sıra:
    # (1) eksik/güvenilmez metrik → SONA düşürülür + BRAIN_ORDER_DEMOTE
    # kaydı (sessiz terfi YOK); (2) expected_net_return_pct azalan;
    # (3) signal_score azalan; (4) decision_id artan (deterministik
    # tie-break). NOT: bu sıralama bir TAHMİN GÜCÜ iddiası DEĞİLDİR —
    # §3 analizi skor↔ileri getiri IC'lerinin tüm CI'larının sıfırı
    # kapsadığını gösterdi; amaç yalnızca keyfi alfabetik önceliği
    # kaldırıp işleniş sırasını sistemin KENDİ kabul ölçütleriyle
    # (net beklenen getiri + kalite skoru) hizalamaktır. Karar
    # kimliği/idempotency anahtarı (decision_id, brainsig:) DEĞİŞMEDİ —
    # sıralama anahtarı kimlikle KARIŞTIRILMADI (sıralama yalnızca
    # işleniş önceliğidir; tüketim/kalıcılık mekanizması aynı).
    @staticmethod
    def _brain_candidate_order_key(dec):
        exp = dec.expected_net_return_pct
        score = ((dec.record or {}).get("signal_score")
                 if isinstance(dec.record, dict) else None)
        missing = (exp is None) or (score is None)
        return (1 if missing else 0,
                -(exp if isinstance(exp, (int, float)) else 0.0),
                -(score if isinstance(score, (int, float)) else 0.0),
                dec.decision_id)

    @staticmethod
    def _brain_candidate_order_key_hyp031(dec):
        """HYP-031 aday sıralaması — KANAT-İÇİ en güçlü üye önce:
        LONG kanadı composite_z AZALAN (en yüksek z önce), SHORT kanadı
        composite_z ARTAN (en negatif z = en güçlü short önce). İki kanat
        arasında sıra |composite_z| büyükten küçüğe (en güçlü mutlak sinyal
        önce). 2026-12-25 düzeltmesi: eski anahtar tüm adayları z azalan
        sıralıyordu — LONG kanadında doğruydu ama SHORT kanadında EN ZAYIF
        üyeyi öne alıyordu (kısa bacak hiç açılmazken görünmeyen kusur).
        Eksik skor → sona + BRAIN_ORDER_DEMOTE. Legacy anahtarın donmuş
        sözleşmesinden AYRI varyanttır: hyp031 kayıtlarında expected_net
        YOKTUR (uydurulmaz — kenar iddiası kesitsel kompozittedir).
        Karar kimliği/idempotency anahtarı (decision_id, brainsig:)
        DEĞİŞMEDİ."""
        score = ((dec.record or {}).get("signal_score")
                 if isinstance(dec.record, dict) else None)
        if not isinstance(score, (int, float)):
            return (1, 0.0, dec.decision_id)
        # küçük değer = önce: LONG → -z (en yüksek z); SHORT → +z (en
        # negatif z). Kanatlar arası karşılaştırma |z|'yi sıralar.
        wing_rank = -score if dec.direction > 0 else score
        return (0, wing_rank, dec.decision_id)

    # HYP-031 HAFTA SLOTU (2026-12-24 mimari düzeltme — churn kapanışı):
    # kesitsel faktörler T_R çapa barında DONAR; aynı haftanın her 4h
    # döngüsü AYNI kartil adaylarını YENİ decision_id ile üretir (kimlik
    # karar barına bağlıdır — brainsig dedup'u KARAR-başınadır, hafta-
    # boyu DEĞİL). Donmuş sinyal + risk katmanı çıkışlarının (SL /
    # holding 168h) birleşimi churn döngüsü açardı: hafta içinde SL ile
    # çıkan sembol donmuş kartilde kaldığı sürece her döngüde YENİDEN
    # girerdi (ücret spirali; prereg'in haftalık tutma sözleşmesine
    # aykırı). Düzeltme: sembol-başına HAFTALIK giriş slotu — emir
    # GÖNDERİLEN (FILLED/SUBMITTED/UNKNOWN) sembolün hafta slotu tükenir;
    # hafta değişince yeni slot (doğal rotasyon). Engellenen/bütçe-
    # harcanan aday slot TÜKETMEZ (sonraki döngüler kartili sırayla
    # doldurur). Bilinçli eşleme (belgeli): prereg holding_H=168h üretimde
    # holding çıkışı + risk katmanıdır; slot yalnız YENİDEN GİRİŞİ o
    # hafta boyunca kilitler — çıkış katmanına DOKUNMAZ.
    @staticmethod
    def _hyp031_week_slot_key(week, symbol):
        """Hafta slotu anahtarı — (hafta, sembol). Yön KASITLI dahil
        DEĞİL: kartil bacağı sembol-başına haftada TEKdir; tükenen slot
        o hafta HER İKİ yönü de kilitler (donmuş kesitte yön değişimi
        spec dışıdır — long→SL→short churn'i de kapanır)."""
        return f"hyp031slot:{week}:{symbol}"

    def _hyp031_week_slot_consumed(self, week, symbol):
        """Slot tükeniş kontrolü (live_state — restart'a dayanıklı;
        brainsig yaşam döngüsüyle AYNI depo)."""
        return self._get_state(
            self._hyp031_week_slot_key(week, symbol)) is not None

    def _hyp031_week_slot_consume(self, week, symbol, now_ms,
                                  decision_id):
        """Slot tüketimi — yalnız İLERLEME noktasında çağrılır (emir
        gönderildi: FILLED/SUBMITTED/UNKNOWN; döngü bütçe koşuluyla
        birebir). Değer provenance taşır (decision_id@ts)."""
        with self._lock:
            self._set_state(self._hyp031_week_slot_key(week, symbol),
                            f"{decision_id}@{int(now_ms)}")

    def _hyp031_week_slot_backfill(self, now_ms):
        """Geri dolgu — slot düzeltmesinden ÖNCE açılmış pozisyonlar.
        Açık pozisyon = o sembol o hafta ZATEN girmiş demektir (fikir
        birliği: slot yalnız yeniden girişi kilitler); ama fix öncesi
        girişlerin slot kaydı yoktur → deploy/restart sonrası ilk SL
        çıkışında eski churn dönerdi. Mutabakat ucu her açık pozisyonun
        entry_ts haftasına (henüz yoksa) slot yazar — idempotent,
        legacy (hyp031 olmayan) modda no-op, değer provenance olarak
        startup:{pos_id} taşır. İstisna YUTULMAZ (mutabakat bozulmasın);
        hata kayda girer."""
        if self.entry_source != ENTRY_SOURCE_HYP031:
            return {"n": 0, "error": None}
        written, err = [], None
        try:
            for pos in self.rm.open_positions():
                st, wk, _ = resolve_week(int(pos["entry_ts"]))
                if (st == HYP031_STATUS_OK
                        and not self._hyp031_week_slot_consumed(
                            wk, pos["symbol"])):
                    self._hyp031_week_slot_consume(
                        wk, pos["symbol"], now_ms,
                        f"startup:{pos['pos_id']}")
                    written.append({"symbol": pos["symbol"], "week": wk})
        except Exception as e:  # bilinçli: mutabakat akışı korunur
            err = str(e)
        return {"n": len(written), "written": written, "error": err}

    def _brain_tick(self, now_ms, decision_cycle_id=None,
                    decision_cutoff=None):
        """Bir strateji döngüsünde beyin adaylarını değerlendirir.

        AŞAMA 5 (P1) + P0 ULTRA: decision_cycle_id/decision_cutoff — bu
        strateji döngüsünün kimliği/kesiti; beşli yön kapısı adayları bu
        ikisi üzerinden değerlendirir (§5.4: beş TF aynı döngü
        kesitinde)."""
        fresh = self.brain_source.fresh_candidates(now_ms)
        tick = {"t": now_ms, "kind": "BRAIN_TICK",
                "signal_source": SIGNAL_SOURCE_BRAIN,
                "brain_cycle_id": fresh.get("cycle_id"),
                "brain_cycle_ts": fresh.get("cycle_ts"),
                "brain_age_ms": fresh.get("age_ms"),
                "brain_ok": fresh.get("ok"),
                "brain_reasons": fresh.get("reasons"),
                "candidates_seen": len(fresh.get("candidates") or []),
                "evaluated": []}
        self._last_brain_tick = tick
        out = []
        if not fresh.get("ok"):
            # fail-closed: taze/doğrulanmış aday YOK → emir YOK (NO_TRADE
            # beyin kararındadır; burada sinyal İCAT EDİLMEZ)
            self._log("live_orders.jsonl", tick)
            return out
        # GENELLEŞTİRİLMİŞ kaynak guard'ı (V2 T4 deseni, HYP-031
        # 2026-12-24): legacy DIŞI giriş kaynağı arm'indeyken kaydı AYNI
        # etiketi taşımayan aday emir zincirine ALINMAZ (fail-closed). İki
        # süreç (brain runner + canary_live) AYNI CANARY_ENTRY_SOURCE'u
        # okur; uyuşmazlık = yanlış yapılandırma → RETRYABLE_BLOCK
        # (bekleme penceresi içinde doğru kaynaklı yeni döngü yeniden
        # değerlendirilir — yeni sinyal yeni bardadır). Bu katman, legacy
        # ENTRY motorunun yanlışlıkla karar kaynağı olmasını önleyen TEK
        # kod seviyesi savunmadır. "v2" kurulumda reddedilir
        # (validate_entry_source) — burada ayrıca ele alınmaz.
        if self.entry_source != ENTRY_SOURCE_LEGACY:
            _src_ok = []
            _mismatched = []
            for d in fresh["candidates"]:
                r = d.record if isinstance(d.record, dict) else {}
                if r.get("source") == self.entry_source:
                    _src_ok.append(d)
                    continue
                # yarış-güvenli RETRYABLE_BLOCK (tüketilmiş kararı EZMEZ —
                # _brain_retryable_block sözleşmesi; bkz. 2026-12-11 P0)
                _wrote = self._brain_retryable_block(d.decision_id, now_ms)
                _mismatched.append({
                    "decision_id": d.decision_id, "symbol": d.symbol,
                    "direction": d.direction,
                    "record_source": r.get("source"),
                    "already_consumed": not _wrote})
                self._log("live_orders.jsonl", {
                    "t": now_ms, "kind": "ENTRY_SOURCE_MISMATCH",
                    "decision_id": d.decision_id, "symbol": d.symbol,
                    "direction": d.direction,
                    "record_source": r.get("source"),
                    "expected_entry_source": self.entry_source,
                    "action": ("RETRYABLE_BLOCK" if _wrote
                               else "ALREADY_CONSUMED_NO_REWRITE"),
                    "note": "entry_source arm'i ile aday kaynağı "
                            "uyusmuyor — emir zincirine alinmaz "
                            "(legacy'ye geri dusus YOK)"})
                self.rm._event(
                    "ENTRY_SOURCE_MISMATCH",
                    f"{d.symbol} aday kaynak uyusmazligi "
                    f"({d.decision_id}) — RETRYABLE_BLOCK")
            fresh["candidates"] = _src_ok
            tick["entry_source_mismatched"] = _mismatched
        # deterministik sıra: kalite ölçütleri (eksik metrik → sonda) —
        # sabit Top-N YOK, bütün adaylar değerlendirilir; sınırı risk
        # kapısı koyar (bkz. _brain_candidate_order_key). Eksik metrikli
        # aday sessizce öne ÇIKARILMAZ: demote kaydı + son sıra.
        # HYP-031 arm'inde sıralama composite_z (signal_score) üzerindedir
        # (kayıtta expected_net YOKTUR — uydurulmaz; V2 varyant deseni).
        _hyp031_arm = self.entry_source == ENTRY_SOURCE_HYP031
        _order_key = (self._brain_candidate_order_key_hyp031
                      if _hyp031_arm else self._brain_candidate_order_key)
        ordered = sorted(fresh["candidates"], key=_order_key)
        demoted = [d.decision_id for d in ordered if _order_key(d)[0] == 1]
        if demoted:
            self._log("live_orders.jsonl", {
                "t": now_ms, "kind": "BRAIN_ORDER_DEMOTE",
                "reason": ("missing_composite_z_signal_score" if _hyp031_arm
                           else "missing_expected_net_or_signal_score"),
                "demoted_decision_ids": demoted,
                "note": "eksik metrikli adaylar sıranın SONUNA alındı "
                        "(değerlendirildi, öncelik verilmedi)"})
        # HYP-031 hafta slotu ön filtresi (churn kapanışı — bkz.
        # _hyp031_week_slot_key): bu haftasında ZATEN emir gönderilmiş
        # sembol emir zincirine ALINMAZ. Slot haftası KAYIT ts'sinden
        # çözülür (değerlendirme anı DEĞİL — sinyalin haftası esastır;
        # hafta değişince eski kaydın tazelik penceresi zaten dolar).
        # Hafta çözülemezse (arşik/gelecekte-ts'li kayıt) filtre
        # UYGULANMAZ — var olan kapılar kararlıdır, yeni engel icat
        # edilmez. Atlanan aday RETRYABLE_BLOCK ile işaretlenir (kaynak-
        # guard deseni: eşzamanlı değerlendirme yarışını kapatır; kalıcı
        # ret semantiği YOK — hafta değişince yeni kayıt yeni karardır).
        hyp031_slot_skipped = []
        if _hyp031_arm:
            _slot_ok = []
            for d in ordered:
                _sst, _swk, _ = resolve_week(d.ts)
                if (_sst == HYP031_STATUS_OK
                        and self._hyp031_week_slot_consumed(
                            _swk, d.symbol)):
                    _wrote = self._brain_retryable_block(d.decision_id,
                                                         now_ms)
                    hyp031_slot_skipped.append({
                        "decision_id": d.decision_id, "symbol": d.symbol,
                        "direction": d.direction, "week": _swk,
                        "already_consumed": not _wrote})
                    self._log("live_orders.jsonl", {
                        "t": now_ms, "kind": "HYP031_WEEK_SLOT_SKIP",
                        "decision_id": d.decision_id, "symbol": d.symbol,
                        "direction": d.direction, "week": _swk,
                        "action": ("RETRYABLE_BLOCK" if _wrote
                                   else "ALREADY_CONSUMED_NO_REWRITE"),
                        "note": "bu sembol bu HYP-031 haftasında zaten "
                                "giris yapti — hafta sonuna dek yeniden "
                                "girmez (haftalik tutma sozlesmesi)"})
                    self.rm._event(
                        "HYP031_WEEK_SLOT_SKIP",
                        f"{d.symbol} hafta slotu tukenmis (week={_swk}, "
                        f"{d.decision_id}) — yeniden giris yok")
                    continue
                _slot_ok.append(d)
            ordered = _slot_ok
            tick["hyp031_week_slot_skipped"] = hyp031_slot_skipped
            # P1-4 (2026-12-25, kök neden raporu): DOLAR-NÖTR SİMETRİ —
            # HYP-031 arm'inde aynı yönde en fazla 1 açık pozisyon.
            # 2-pozisyon cap'i dolar-nötr stratejide ancak 1 LONG + 1 SHORT
            # ile anlamlıdır; aksi halde ilk iki slot aynı kanattan dolar
            # (canlı gözlem: RIVER+VVV iki LONG — kısa bacak yok).
            # Açık pozisyonu olan yöndeki aday bu döngüde değerlendirilmez
            # (RETRYABLE_BLOCK — kalıcı ret YOK; karşı bacak adayı sırayla
            # değerlendirilir; pozisyon kapanınca o yön yeniden açılır).
            _open_dirs = {}
            for _p in self.rm.open_positions():
                _open_dirs[_p["direction"]] = \
                    _open_dirs.get(_p["direction"], 0) + 1
            _dir_skipped = []
            if _open_dirs:
                _sym_ok = []
                for d in ordered:
                    if _open_dirs.get(d.direction, 0) >= 1:
                        _wrote = self._brain_retryable_block(
                            d.decision_id, now_ms)
                        _dir_skipped.append({
                            "decision_id": d.decision_id,
                            "symbol": d.symbol, "direction": d.direction,
                            "already_consumed": not _wrote})
                        self._log("live_orders.jsonl", {
                            "t": now_ms,
                            "kind": "HYP031_DIRECTION_SYMMETRY_SKIP",
                            "decision_id": d.decision_id,
                            "symbol": d.symbol,
                            "direction": d.direction,
                            "action": ("RETRYABLE_BLOCK" if _wrote
                                       else "ALREADY_CONSUMED_NO_REWRITE"),
                            "note": "aynı yönde açık pozisyon var — "
                                    "dolar-nötr simetri (1 LONG + 1 SHORT)"
                        })
                        self.rm._event(
                            "HYP031_DIRECTION_SYMMETRY_SKIP",
                            f"{d.symbol} yön {d.direction} — aynı yönde "
                            "açık pozisyon (1L+1S simetri)")
                        continue
                    _sym_ok.append(d)
                ordered = _sym_ok
            tick["hyp031_direction_skipped"] = _dir_skipped
        # AŞAMA 6 (§5) — beşli konsensüs ÖN FİLTRESİ: REQUIRED modda bu
        # döngünün kesitinde TF kapısını GEÇMEYEN aday emir zincirine
        # ALINMAZ (kalite sıralaması yalnız YÜRÜTÜLEBİLİR adaylar arasında
        # anlamlıdır). Kanıt sağlayıcı (symbol, cycle) önbelleğinden
        # gelir; try_entry AYNI kanıtla yeniden değerlendirir (çifte
        # değerlendirme tutarlı — TOCTOU yok). Ön filtrelenen aday KALICI
        # olarak işaretlenMEZ: yeni döngüde yeni kanıtla yeniden
        # değerlendirilir (retryable, brainsig yazılmaz).
        tf_prefiltered = []
        if self._tf_gate_required():
            _pre_ok = []
            for d in ordered:
                v = self._tf_gate_verdict(
                    d.symbol, d.direction, now_ms, decision_cycle_id,
                    decision_cutoff)
                if v is not None and v.get("ok"):
                    _pre_ok.append(d)
                else:
                    tf_prefiltered.append({
                        "decision_id": d.decision_id, "symbol": d.symbol,
                        "direction": d.direction,
                        "reasons": ((v or {}).get("reasons")
                                    or ["tf_gate değerlendirilemedi"])})
            ordered = _pre_ok
        tick["tf_prefiltered"] = tf_prefiltered
        tick["entry_budget"] = MAX_NEW_ENTRIES_PER_CYCLE
        # AŞAMA 6 (§5) — döngü başına YENİ giriş bütçesi: kalite sırasıyla
        # işle; gönderime ulaşan (FILLED/SUBMITTED/UNKNOWN) İLK aday
        # bütçeyi tüketir, kalan adaylar bu döngüde işlenmez. RED/BLOKE
        # aday bütçe TÜKETMEZ (en iyi YÜRÜTÜLEBİLİR aday seçilir).
        _budget = MAX_NEW_ENTRIES_PER_CYCLE
        _spent_by = None
        for dec in ordered:
            if _budget <= 0:
                tick["evaluated"].append({
                    "decision_id": dec.decision_id, "symbol": dec.symbol,
                    "direction": dec.direction,
                    "result": "CYCLE_ENTRY_BUDGET_SPENT",
                    "blockers": ["bu karar döngüsünün yeni giriş bütçesi "
                                 "tüketildi (Aşama 6: max "
                                 f"{MAX_NEW_ENTRIES_PER_CYCLE}/döngü)"]})
                continue
            recs = self._apply_brain_decision(dec, now_ms,
                                              decision_cycle_id,
                                              decision_cutoff)
            out.extend(recs)
            _res = str(recs[0].get("result")) if recs else ""
            tick["evaluated"].append({
                "decision_id": dec.decision_id, "symbol": dec.symbol,
                "direction": dec.direction,
                "result": recs[0].get("result") if recs else None,
                "blockers": recs[0].get("blockers") if recs else None})
            if _res == "FILLED" or _res.startswith("entry status") \
                    or _res.startswith("ENTRY_UNKNOWN"):
                _budget -= 1
                _spent_by = dec.decision_id
                # HYP-031 hafta slotu tüketimi — bütçe koşuluyla BİREBİR
                # aynı ilerleme noktası (emir GÖNDERİLDİ). Hafta kayıt
                # ts'sinden; çözülemezse slot YAZILMAZ (yeniden giriş
                # kapısı açık kalır — asla yanlışlıkla kilitlenmez).
                if _hyp031_arm:
                    _cst, _cwk, _ = resolve_week(dec.ts)
                    if _cst == HYP031_STATUS_OK:
                        self._hyp031_week_slot_consume(
                            _cwk, dec.symbol, now_ms, dec.decision_id)
        tick["entry_spent_by"] = _spent_by
        self._log("live_orders.jsonl", tick)
        return out

    def _apply_brain_decision(self, dec, now_ms, decision_cycle_id=None,
                              decision_cutoff=None):
        """Tek beyin adayını giriş zincirine taşır (dedup → boyut doğrulama
        → taze fiyat → sapma kapısı → try_entry).

        AŞAMA 5 (P1): döngü kimliği/kesiti beşli yön kapısına taşınır."""
        # AŞAMA 3 (P1): karar barının açılışı — kimlik alanı + T0 kapısı
        # bu değer üzerinden kurulur (değerlendirme anı dec.ts DEĞİL;
        # doğrudan kurulumlarda alan yoksa ts'den türetilir)
        bar_open = dec.decision_bar_open_ts or decision_bar_open_ts_for(
            dec.ts)
        rec = {"t": now_ms, "kind": "BRAIN_DECISION", "execute": True,
               "decision_id": dec.decision_id, "symbol": dec.symbol,
               "direction": dec.direction, "brain_ts": dec.ts,
               "decision_bar_open_ts": bar_open,
               "cycle_id": dec.cycle_id, "model_version": dec.model_version,
               "signal_source": SIGNAL_SOURCE_BRAIN,
               # BÖLÜM F: giriş karar kaynağı denetim alanları (guard §8
               # zaten kaynağı doğruladı; burada yalnız görünürlük var)
               "entry_source": self.entry_source,
               "record_source": dec.source,
               "v2_model_version": dec.v2_model_version,
               "v2_composite_z": dec.v2_composite_z,
               "v2_mode": dec.v2_mode,
               "expected_net_return_pct": dec.expected_net_return_pct,
               "expected_transaction_costs_pct":
                   dec.expected_transaction_costs_pct,
               "calibrated_probability": dec.calibrated_probability,
               "probability_is_calibrated": dec.probability_is_calibrated,
               "prediction_uncertainty_pct": dec.prediction_uncertainty_pct,
               "stop_distance_pct": dec.stop_distance_pct,
               "suggested_notional": dec.suggested_notional,
               "suggested_quantity": dec.suggested_quantity,
               "rejection_reasons": list(dec.rejection_reasons),
               "brain_price": dec.price}
        out = [rec]
        # idempotency (erken kontrol — AŞAMA 3 yaşam döngüsü): yalnız
        # KALICI tüketilmiş kararlar (RESERVED-INTENT/SUBMITTED/UNKNOWN/
        # FILLED/PERMANENT_REJECT) DUPLICATE'dir; RETRYABLE_BLOCK'lu karar
        # tazelik penceresi içinde YENİDEN değerlendirilir (throttle:
        # BRAIN_DECISION_RETRY_MS). Yeni sinyal yeni bardadır.
        with self._lock:
            if self._brain_sig_consumed(dec.decision_id):
                rec["result"] = "DUPLICATE_BRAIN_DECISION"
                self._log("live_orders.jsonl", rec)
                return out
            if not self._brain_retry_due(dec.decision_id, now_ms):
                rec["result"] = "BRAIN_DECISION_RETRY_WAIT"
                self._log("live_orders.jsonl", rec)
                return out
        # GÖREV 2026-11-27 §3.7/§11 (ENGEL 1 güncellemesi): beyin çıkış
        # semantiği somut teknik blokerdir. İki geçerli operatör onayı:
        # RISK_ONLY (çıkışlar yalnız risk katmanı: SL+SAFE_EXIT+HALT) ve
        # RISK_AND_H1 (risk katmanı + mevcut H1 hedef-yön çıkışı — operatör
        # sözleşmesi 2026-11-27). Onay YOKSA beyin adayı emir zincirine
        # GİRMEZ. Yeni çıkış politikası icat EDİLMİYOR — mevcut mekanizmalar
        # açık ve denetlenebilir bir kapıya bağlanıyor (fail-closed).
        _policy = str(self._get_state(BRAIN_EXIT_POLICY_KEY) or "")
        if _policy not in BRAIN_EXIT_POLICIES:
            # try_entry dedup sözleşmesiyle tutarlı: BIR KEZ değerlendirilen
            # karar — bloklansa bile — bir daha emir zincirine GİRMEZ; politika
            # sonradan yazılsa bile eski karar oynatılmaz (yeni sinyal yeni
            # döngüdedir). AŞAMA 3: kalıcı ret olarak işaretlenir.
            self._brain_sig_write(dec.decision_id, BD_PERMANENT_REJECT)
            rec["result"] = "BLOCKED"
            rec["blockers"] = [
                "BRAIN_EXIT_POLICY_UNDEFINED: beyin pozisyonları için "
                "tanımlı çıkış katman(lar)ı operatör onayı gerektirir "
                f"({', '.join(BRAIN_EXIT_POLICIES)}); onay yok — beyin "
                "adayı emir zincirine alınmaz (görev §3.7)"]
            self._log("live_orders.jsonl", rec)
            self.rm._event(
                "ENTRY_BLOCKED",
                f"{dec.symbol} beyin cikis politikasi onaylanmadi "
                f"({dec.decision_id}) — BRAIN_EXIT_POLICY_UNDEFINED")
            return out
        # beyin kaydındaki ret nedenleri varsa aday zaten geçersiz
        if dec.rejection_reasons:
            # AŞAMA 3: kayıt sabiti — kalıcı ret (her döngüde yeniden
            # değerlendirilmez)
            self._brain_sig_write(dec.decision_id, BD_PERMANENT_REJECT)
            rec["result"] = "BLOCKED"
            rec["blockers"] = [f"BRAIN_REJECTION:{r}"
                               for r in dec.rejection_reasons]
            self._log("live_orders.jsonl", rec)
            return out
        # boyutlama önerisi yok/geçersiz → fail-closed (AI önerisi olmadan
        # politika boyutu icat EDİLMEZ — öneri ile emir ayrımı §2)
        sizing = dec.sizing or {}
        if not sizing.get("ok") or not (dec.suggested_notional or 0) > 0:
            # AŞAMA 3: kayıt sabiti — kalıcı ret
            self._brain_sig_write(dec.decision_id, BD_PERMANENT_REJECT)
            rec["result"] = "BLOCKED"
            rec["blockers"] = ["BRAIN_SIZING_NOT_OK:"
                               + ",".join(sizing.get("reasons") or
                                          ["sizing_yok"])]
            self._log("live_orders.jsonl", rec)
            self.rm._event("ENTRY_BLOCKED",
                           f"{dec.symbol} beyin boyutlamasi gecersiz "
                           f"({dec.decision_id})")
            return out
        # AŞAMA 5 (S5-C) 2026-11-28 — beyin-canlı stop tutarlılığı
        # GÖRÜNÜRLÜĞÜ: beyin stop'u sigma tabanlıdır (notional = risk/stop
        # türetimi), canary SL'i −MAX_POSITION_NET_LOSS USDT bütçe
        # mesafesidir. Beyin stop riski 5'in altındaysa canlı SL daha
        # GENİŞTİR → fiili en kötü durum beyin niyetini aşar (operatör
        # 5 USDT pozisyon limiti yine korunur). Davranış DEĞİŞMEZ —
        # tutarsızlık kayda görünür olur (denetlenebilirlik; stop
        # yerleştirme/parametre değişikliği DEĞİLDİR).
        if dec.stop_distance_pct and dec.suggested_notional:
            _bstop_risk = dec.suggested_notional * (
                float(dec.stop_distance_pct) / 100.0)
            if math.isfinite(_bstop_risk) and _bstop_risk > 0:
                rec["brain_stop_risk_usdt"] = round(_bstop_risk, 6)
                if _bstop_risk < MAX_POSITION_NET_LOSS:
                    rec["stop_consistency_note"] = (
                        f"canlı SL (-{MAX_POSITION_NET_LOSS} USDT bütçe "
                        "mesafesi) beyin stop'undan GENİŞ — fiili en kötü "
                        f"durum {MAX_POSITION_NET_LOSS} USDT'ye kadar; "
                        f"beyin niyeti {_bstop_risk:.4f} USDT "
                        f"(stop_distance_pct={dec.stop_distance_pct})")
        # taze icra fiyatı (BUY→ask, SELL→bid; freshness kapılı)
        px, pmeta = self._executable_price(dec.symbol, dec.direction, now_ms)
        if px is None:
            # AŞAMA 3: fiyat kaynağı geçici yanıt vermedi → geri alınabilir
            # engel (tazelik penceresi içinde yeniden denenir)
            self._brain_sig_write(dec.decision_id, BD_RETRYABLE_BLOCK,
                                  now_ms)
            rec["result"] = "PRICE_UNAVAILABLE"
            rec["blockers"] = [f"bookTicker: {pmeta}"]
            self._log("live_orders.jsonl", rec)
            return out
        # sapma kapısı: taze fiyat beyin tarama fiyatından çok uçtuysa
        # karar ömrü dolmuş sayılır → KALICI olarak tüketilir (eski sinyal
        # oynatılmaz — MISSED_FLIP semantiği; sonraki döngü taze karar verir)
        if dec.price and \
                abs(px - dec.price) / dec.price > SIGNAL_PRICE_DEVIATION_MAX:
            dev = abs(px - dec.price) / dec.price
            if self.entry_source == ENTRY_SOURCE_HYP031:
                # F4 (2026-12-25 kaptan denetimi): HYP-031 haftalık kesitsel
                # momentumda karar FİYAT-SEVİYESİ tabanlı DEĞİLDİR (prereg:
                # entry timing open(t+1) → duyarsız; 164.4 bps aynı). Kayıt
                # fiyatı döngü-başı anlık görüntüsüdür (döngü ~10 dk sürer,
                # anında bayatlar) — legacy 2% bandı bu arm'e uygulanmaz;
                # aksi halde gün içi normal hareket en iyi adayı KALICI
                # tüketiyordu (cycle 166: HOME %3.20 → BRAIN_SIGNAL_STALE).
                # Karar tüketilmez; sapma kayda bilgilendirici düşer.
                # Tazelik: döngü yaşı (BrainDecisionSource max_age) + T0/
                # karar-kesiti kapıları (değişmedi). Yeni eşik İCAD EDİLMEDİ.
                rec["price_deviation_pct"] = round(dev * 100.0, 4)
                self._log("live_orders.jsonl", {
                    "t": now_ms, "kind": "BRAIN_PRICE_DEVIATION",
                    "decision_id": dec.decision_id, "symbol": dec.symbol,
                    "direction": dec.direction,
                    "brain_price": dec.price, "executable_px": px,
                    "deviation_pct": round(dev * 100.0, 4),
                    "threshold_pct": SIGNAL_PRICE_DEVIATION_MAX * 100.0,
                    "action": "INFO_ONLY_HYP031",
                    "note": "HYP-031: haftalık kesitsel stratejide karar "
                            "fiyat-seviyesi tabanlı değil (prereg open(t+1)"
                            ") — sapma kalıcı ret DEĞİL (bilgilendirici)"})
            else:
                # AŞAMA 3: kalıcı ret (eski sinyal oynatılmaz)
                self._brain_sig_write(dec.decision_id, BD_PERMANENT_REJECT)
                rec["result"] = "BRAIN_SIGNAL_STALE"
                rec["executable_px"] = px
                rec["blockers"] = [f"fiyat sapması: taze {px:.6f} vs beyin "
                                   f"{dec.price:.6f} (%{dev * 100:.2f} > "
                                   f"{SIGNAL_PRICE_DEVIATION_MAX * 100:.0f}) — "
                                   "karar kalıcı olarak tüketildi"]
                self._log("live_orders.jsonl", rec)
                return out
        rec["executable_px"] = px
        # AŞAMA 3 (T0 düzeltmesi): try_entry'e karar barının AÇILIŞI
        # geçirilir (dec.ts değerlendirme anıdır — eski davranış T0
        # kapısını bir bar gevşek bırakıyordu: bar_ts+BAR_MS<=t0 kuralı
        # bar açılışı üzerinden kurulmuş BLOK31 sözleşmesidir)
        recs = self.try_entry(dec.symbol, dec.direction, px, bar_open,
                              now_ms, signal_px=dec.price,
                              decision_id=dec.decision_id,
                              notional=dec.suggested_notional,
                              stop_pct=(float(dec.stop_distance_pct)
                                        if dec.stop_distance_pct
                                        is not None else None),
                              decision_cycle_id=decision_cycle_id,
                              decision_cutoff=decision_cutoff)
        # try_entry sonucu BRAIN_DECISION kaydına da bağlanır (denetim
        # izi: beyin kaydı → execution değerlendirmesi tek kayıtta görünür)
        rec["result"] = recs[0].get("result")
        rec["blockers"] = recs[0].get("blockers")
        rec["qty"] = recs[0].get("qty")
        out.extend(recs)
        return out

    def _brain_h1_target_exit_tick(self, now_ms):
        """GÖREV 2026-11-27 ENGEL 1 (operatör sözleşmesi): BRAIN_PRIMARY +
        RISK_AND_H1 — mevcut H1 hedef-yön çıkış mekanizması beyin
        pozisyonları için DE çalışır. Yeni mekanizma/eşik YOKTUR:
        _evaluate (motor besleme; BRAIN modunda giriş olayı ÜRETMEZ —
        _attempt_due_flip/_quality_evaluate guard'ları) + mevcut
        _quality_target_exits (kalibrasyon semantiği aynen). Yalnız AÇIK
        POZİSYONLU sembollerin kline'ları çekilir (519 evrenin tamamı
        değil — çıkış izleme pozisyon radarıyla sınırlı; kline çekimi
        olmazsa o sembol için hedef-yön çıkışı o tur değerlendirilemez,
        risk katmanı çıkışları (SL/SAFE_EXIT/HALT) her durumda sürer)."""
        exit_syms = sorted({p["symbol"] for p in self.rm.open_positions()})
        tick = {"t": now_ms, "kind": "BRAIN_H1_EXIT_TICK",
                "policy": BRAIN_EXIT_POLICY_RISK_AND_H1,
                "exit_symbols": exit_syms}
        if not exit_syms:
            tick["note"] = "acik pozisyon yok — kline cekilmedi"
            self._log("live_orders.jsonl", tick)
            return
        klines_by_sym, fetch_errors = {}, {}
        for s in exit_syms:
            try:
                rows = self.exchange.klines(s)
                klines_by_sym[s] = [(int(k[0]), float(k[1]),
                                     float(k[4]), float(k[7]))
                                    for k in rows]
            except ExchangeUnavailable as e:
                fetch_errors[s] = f"{type(e).__name__}: {e}"
            except Exception as e:
                # parse/beklenmeyen hata da sembol bazında fail-closed
                # (BLOK31 §5 deseni) — çıkış kararına VERİSİZ girilmez
                fetch_errors[s] = f"{type(e).__name__}: {e}"
        tick["kline_errors"] = sorted(fetch_errors)
        # motor besleme: BRAIN modunda _evaluate giriş olayı üretmez;
        # dönen olaylar varsa (savunma katmanı ihlali) ASLA işlenmez
        events, states = self._evaluate(now_ms, klines_by_sym, fetch_errors)
        tick["h1_events_discarded"] = len(events)
        if self.entry_policy == cq.ENTRY_POLICY_QUALITY:
            self._quality_target_exits(now_ms, states)
        tick["positions_after"] = [
            {"symbol": p["symbol"], "direction": p["direction"],
             "exit_status": (self._live_pos_row(p["pos_id"]) or {})
             .get("exit_status")}
            for p in self.rm.open_positions()]
        self._log("live_orders.jsonl", tick)

    def strategy_tick(self, now_ms=None, klines_by_sym=None):
        now = now_ms or self._now()
        # BÖLÜM 2 (P0, 2026-12-10): canlı evren periyodik yenilemesi —
        # gerçek exchangeInfo keşfiyle yeni listelenen kontratlar evrene
        # girer, delist/askıda olanlar GİRİŞ evreninden düşer (açık
        # pozisyonlu semboller her durumda korunur). Keşif hatası → mevcut
        # evren korunur (fail-closed; UNIVERSE_REFRESH_FAILED olay kaydı).
        self._maybe_refresh_universe(now)
        # AŞAMA 5 (P1) 2026-12-10: bu strateji döngüsünün KARAR KİMLİĞİ ve
        # KESİTİ (cutoff). Üçlü yön kapısı (15m+1h+4h) her adayı bu ikisi
        # üzerinden değerlendirir (§5.4: üç TF aynı karar döngüsünde; kanıt
        # döngü başında toplanır, taşıma/birleştirme RED). Kimlik mevcut
        # strategy_cycle_seq sayaç üzerine kurulur (SC{n}) — tek karar
        # kimliği zinciri korunur (§5.5).
        _cycle_seq = int(self._get_state("strategy_cycle_seq") or 0) + 1
        decision_cycle_id = f"SC{_cycle_seq}"
        decision_cutoff = now
        # §4.5 (kalan işler): aktif karar döngüsü kalıcı anahtara yazılır —
        # NİHAİ kapı jetonunun döngü çapraz kontrolü (eski döngünün jetonu
        # yeni döngüye TAŞINAMAZ; try_entry jeton basarken de güncellenir).
        self._set_state(TF_GATE_CURRENT_CYCLE_KEY, decision_cycle_id)
        # GÖREV §1/§4 (2026-11-26): BRAIN_PRIMARY modunda giriş adayları
        # YALNIZ yeni beyinden gelir — eski 8 sembollük H1 strateji döngüsü
        # (kline çekimi + flip/quality değerlendirmesi) ÇALIŞMAZ, dolayısıyla
        # eski strateji bağımsız emir AÇAMAZ. Risk döngüsü, çıkışlar, koruma
        # doğrulaması, HALT/PAUSE ve mutabakat aynen sürer (risk_tick).
        if self.signal_source == SIGNAL_SOURCE_BRAIN:
            out = self._brain_tick(now, decision_cycle_id, decision_cutoff)
            # GÖREV 2026-11-27 ENGEL 1: RISK_AND_H1 onayında mevcut H1
            # hedef-yön çıkışı beyin pozisyonları için de çalışır (yukarıda
            # _brain_h1_target_exit_tick). H1 GİRİŞ yolları inert kalır.
            if str(self._get_state(BRAIN_EXIT_POLICY_KEY) or "") == \
                    BRAIN_EXIT_POLICY_RISK_AND_H1:
                self._brain_h1_target_exit_tick(now)
            seq = _cycle_seq
            self._set_state("strategy_cycle_seq", seq)
            self._log("strategy_cycles.jsonl",
                      {"t": now, "kind": "STRATEGY_CYCLE", "cycle_id": seq,
                       "written_by": "canary-strategy",
                       "signal_source": SIGNAL_SOURCE_BRAIN,
                       "entry_policy": self.entry_policy,
                       "entry_paused": self.entry_paused,
                       "halt_state": self.halt_state,
                       "rm_status": self.rm.status,
                       "universe_symbols": len(self.symbols),
                       "brain": self._last_brain_tick})
            return out
        fetch_errors = {}
        if klines_by_sym is None:
            klines_by_sym = {}
            for s in self.symbols:
                try:
                    rows = self.exchange.klines(s)
                    klines_by_sym[s] = [(int(k[0]), float(k[1]),
                                         float(k[4]), float(k[7]))
                                        for k in rows]
                except ExchangeUnavailable as e:
                    fetch_errors[s] = f"{type(e).__name__}: {e}"
                except Exception as e:
                    # parse/beklenmeyen hata da sembol bazında fail-closed —
                    # eskiden sessizce yutuluyordu (BLOK31 §5)
                    fetch_errors[s] = f"{type(e).__name__}: {e}"
        events, states = self._evaluate(now, klines_by_sym, fetch_errors)
        # BLOK32: hedef yönü değişmiş açık pozisyonları çıkışa al (QUALITY
        # politikası — flip tüketildiğinde koşulsuz; kalibrasyon semantiği).
        # Olay döngüsünden ÖNCE çalışır: reversal protokolünün çıkış bacağı.
        if self.entry_policy == cq.ENTRY_POLICY_QUALITY:
            self._quality_target_exits(now, states)
        out = []
        for (symbol, direction, ref_px, bar_ts, qv, signal_px) in events:
            # strateji çıkışı (flip'in kapanış bacağı — risk AZALTAN,
            # HALT'ta da serbest; reduce-only)
            for pos in self.rm.open_positions():
                if pos["symbol"] == symbol and \
                        pos["direction"] == -direction and direction != 0:
                    lp = self._live_pos_row(pos["pos_id"])
                    if lp and lp["exit_status"] in (X_NONE, X_CONFIRMED):
                        self.initiate_risk_exit(pos["pos_id"],
                                                "H1_FLIP_STRATEGY_EXIT")
            if direction != 0:
                # BLOK32 reversal protokolü (yalnız QUALITY): aynı sembolde
                # açık pozisyon varken ters yönde emir ASLA gönderilmez —
                # önce reduce-only çıkış, borsada flat doğrulama, koruma/
                # defter mutabakatı; yeni yön SONRAKİ barlarda değerlendirilir
                # (§7 "Korumasız veya çıkış durumu belirsiz pozisyon üzerine
                # yeni ters yönlü emir gönderme").
                open_on_sym = [p for p in self.rm.open_positions()
                               if p["symbol"] == symbol]
                if self.entry_policy == cq.ENTRY_POLICY_QUALITY and open_on_sym:
                    if states.get(symbol) is not None:
                        states[symbol]["entry_result"] = "REVERSAL_EXIT_FIRST"
                        states[symbol]["final_decision"] = \
                            "REVERSAL_EXIT_FIRST"
                        states[symbol]["decision_reason"] = (
                            "quality politika: aynı sembolde açık pozisyon — "
                            "önce çıkış + flat doğrulaması, sonra yeni yön")
                    continue
                recs = self.try_entry(symbol, direction, ref_px, bar_ts,
                                      now, qv, signal_px=signal_px,
                                      decision_cycle_id=decision_cycle_id,
                                      decision_cutoff=decision_cutoff)
                out.extend(recs)
                if states.get(symbol) is not None:
                    res = recs[0].get("result")
                    states[symbol]["entry_result"] = res
                    states[symbol]["entry_blockers"] = recs[0].get("blockers")
                    states[symbol]["sizing_result"] = recs[0].get("qty")
                    prot = recs[0].get("protection")
                    if isinstance(prot, dict):
                        states[symbol]["protection_status"] = prot.get(
                            "status")
                    # §8 final_decision: giriş zinciri sonucu etikete bağlanır
                    if res == "FILLED":
                        states[symbol]["final_decision"] = "FILL_CONFIRMED"
                    elif isinstance(res, str) and res.startswith("REJECTED"):
                        states[symbol]["final_decision"] = "ORDER_REJECTED"
                    elif res == "BLOCKED":
                        # BLOK32 (yalnız QUALITY): blok nedeni ayrıştırılır —
                        # operatör PAUSE'u ve global HALT kendi karar
                        # durumlarıyla görünür (§5 karar durumları listesi)
                        if self.entry_policy == cq.ENTRY_POLICY_QUALITY:
                            bl = " ".join(recs[0].get("blockers") or [])
                            if "ENTRY_PAUSED" in bl:
                                states[symbol]["final_decision"] = \
                                    "ENTRY_PAUSED"
                            elif "HALT" in bl:
                                states[symbol]["final_decision"] = \
                                    "GLOBAL_HALT"
                            elif "DIRECTION_DISABLED" in bl:
                                # BLOK32 görev-2: yön kilidi — emir
                                # gönderilmedi, karar yönsel etiketle görünür
                                states[symbol]["final_decision"] = \
                                    _direction_disabled_label(direction)
                            else:
                                states[symbol]["final_decision"] = \
                                    "ENTRY_BLOCKED"
                        else:
                            states[symbol]["final_decision"] = "ENTRY_BLOCKED"
                    elif isinstance(res, str) and "UNKNOWN" in res:
                        states[symbol]["final_decision"] = "ENTRY_UNKNOWN"
                    else:
                        states[symbol]["final_decision"] = (
                            "ORDER_SUBMITTED" if self.entry_policy ==
                            cq.ENTRY_POLICY_QUALITY else "ENTRY_ATTEMPTED")
                    # BLOK32: emir ÇIKTI ise episode ENGAGED (kalıcı — restart
                    # sonrası da aynı sinyal episode'u tekrar emir ÜRETEMEZ).
                    # BLOCKED/DUPLICATE kalırsa ARMED kalır: sonraki barlar
                    # engel kalkınca tekrar değerlendirir (hedef-yön takibi).
                    if self.entry_policy == cq.ENTRY_POLICY_QUALITY:
                        order_out = (res == "FILLED"
                                     or (isinstance(res, str) and (
                                         res.startswith("REJECTED")
                                         or "UNKNOWN" in res
                                         or res.startswith("entry status"))))
                        if order_out:
                            self._episode_set(symbol, direction, True)
        # BLOK31 §5: her strateji döngüsü GÖRÜNÜR — başarı/başarısızlık ve
        # sembol bazlı durum ayrık kayda geçer (thread'in bu kaydı yazması
        # döngünün çalıştığının kendisidir). BLOK31.1 §8: döngü-düzeyi
        # kapı durumları (PAUSE/HALT/risk/mutabakat/feed) da kayıtta.
        seq = _cycle_seq
        self._set_state("strategy_cycle_seq", seq)
        self._log("strategy_cycles.jsonl",
                  {"t": now, "kind": "STRATEGY_CYCLE", "cycle_id": seq,
                   "written_by": "canary-strategy",
                   "entry_policy": self.entry_policy,
                   "entry_paused": self.entry_paused,
                   "halt_state": self.halt_state,
                   "rm_status": self.rm.status,
                   "reconciliation_status":
                       str(self._get_state("reconciled_ok") or "0"),
                   "feed_status": ("DOWN" if self._get_state("feed_down_ts")
                                   else "OK"),
                   "fetch_errors": fetch_errors,
                   "symbols": [states[s] for s in self.symbols
                               if states.get(s) is not None]})
        return out

    def _evaluate(self, now_ms, klines_by_sym, fetch_errors=None):
        """Shadow/paper semantiği: warmup replay execute'siz; YENİ barların
        sinyali KARAR ANINDA (bar kapanışı = sonraki bar açılışı) taze icra
        fiyatıyla değerlendirilir (BLOK31); kalıcı last_bar dedup;
        penceresi geçen flip MISSED (fail-closed). (symbol, direction,
        px, karar barı ts, qv, sinyal kapanışı) olayları + sembol bazlı
        durum haritası döner.

        BLOK31.1 düzeltmeleri:
          - `warmup` log alanının semantiği: true = warmup HENÜZ tamamlan-
            mamış (eskiden `s in _warmed` yazılıyordu — tamamlanmış semboller
            için de true okunuyordu). Tamamlanma `warmup_complete` /
            `warmup_state` alanlarından açıkça görünür; eksikse `warmup_missing_bars`
            + `warmup_reason` söyler. Engine durumu DEĞİŞTİRİLMEDİ — yalnızca
            doğru etiketlendirme.
          - `last_processed_bar_before` / `_after`: döngü kaydı artık işleme
            öncesi VE sonrası durumu taşır (eskiden yalnızca öncesi yazılıp
            sonrası sanılıyordu — cycle35 tutarsızlığının kök nedeni).
          - kanonik §7 bar sırası (BLOK31.1): canlı barda end_bar'dan ÖNCE,
            o barın açılışında due olan flip pop edilir. İcra penceresi
            (karar barından sonraki bar) kapanmışsa flip MISSED tüketilir —
            eskiden end_bar önce çalıştığı için momentum geri dönerse due
            flip sessizce iptal oluyor, engine dir'i kanonik akıştan
            sapabiliyordu.
        """
        decisions = []
        states = {}
        warmup_events, live_events = [], []
        attempted = set()
        newly_warmed = set()
        for s in self.symbols:
            kl = klines_by_sym.get(s)
            if kl is None:
                states[s] = {"symbol": s, "interval": "4h",
                             "engine_direction_before":
                                 self.engine.direction(s)}
                continue
            if not kl:
                # boş kline yanıtı veri hatasıdır — NO_NEW_CLOSED_BAR olarak
                # sessizce geçilmez (§8: veri hatası ayrıştırılır, fail-closed)
                states[s] = {"symbol": s, "interval": "4h",
                             "engine_direction_before":
                                 self.engine.direction(s),
                             "decision": "DATA_FETCH_ERROR",
                             "decision_reason":
                                 "kline yanıtı boş (veri hatası — fail-closed)"}
                continue
            last = self._last_bar.get(s)
            cold = s not in self._warmed
            n_new = 0
            latest_closed = None
            for (ot, o, c, qv) in kl:
                if ot + BAR_MS > now_ms:
                    continue                      # açık mum ASLA girdi değil
                latest_closed = ot if latest_closed is None \
                    else max(latest_closed, ot)
                if last is not None and ot <= last and not cold:
                    continue
                if cold and (last is None or ot <= last):
                    warmup_events.append((ot, s, o, c, qv))
                else:
                    live_events.append((ot, s, o, c, qv))
                    n_new += 1
            states[s] = {"symbol": s, "interval": "4h",
                         "bar_count": len(kl), "new_bar_count": n_new,
                         "latest_closed_bar": latest_closed,
                         "last_processed_bar_before": last,
                         "engine_direction_before":
                             self.engine.direction(s)}
        warmup_events.sort(key=lambda e: (e[0], e[1]))
        live_events.sort(key=lambda e: (e[0], e[1]))   # deterministik seçim:
        # kronolojik (bar_ts, symbol) sıra + limit kapısı — var olan,
        # test edilmiş shadow politikası (§7: yeni kural icat edilmedi)
        warm_last = {}
        for (ot, s, o, c, qv) in warmup_events:
            self.engine.begin_bar(s, o)
            self.engine.end_bar(s, ot, c)
            # BLOK32: kalite modelinin hacim/sigma penceresi warmup replay
            # ile kurulur (restart sonrası geçmiş pencere kendini yeniden
            # kurar — ek kalıcı durum YOK; episode/sig anahtarları DB'de)
            if self.entry_policy == cq.ENTRY_POLICY_QUALITY:
                S = self.engine._state(s)
                self.quality.feed(s, qv, math.sqrt(S["var"])
                                  if S["var"] is not None and S["var"] > 0
                                  else None)
            warm_last[s] = ot
        for s, ot in warm_last.items():
            if s not in self._warmed:
                newly_warmed.add(s)
            self._warmed.add(s)
            self._set_last(s, ot)
        qv_by = {}
        for (ot, s, o, c, qv) in live_events:
            # BLOK32: bu yinelemede bu sembol için flip olayı ÜRETİLDİ mi?
            # (bar açılışındaki kanonik deneme VEYA end_bar sonrası deneme
            # — hangisinden gelirse gelsin, o sembolün bu tikteki giriş
            # kararı flip yolunun tekelindedir; kalite değerlendirmesi
            # yinelenmez)
            sym_flip_fired = False
            # KANONİK §7 SIRASI (BLOK31.1): bu barın AÇILIŞINDA (ot) due
            # olan flip, end_bar'dan ÖNCE nihai olarak çözülür — ya taze
            # fiyatla İCRA ya da MISSED (fail-closed). end_bar'ın sig!=dir
            # karşılaştırması ilerlememiş dir üzerinden yapıldığı için bu
            # koruma olmadan momentum geri dönerse due flip SESSİZCE iptal
            # oluyor (ya da sig!=dir ise üzerine yazılıyordu) — engine
            # target book'i kanonik akıştan sapıyordu. Penceresi kesinlikle
            # geçmiş flip doğrudan MISSED; sınır anında (karar yaşı == 1
            # bar) hâlâ geçerli sayılır ve taze fiyatla denenir; fiyat
            # alınamazsa icra barı kapanmak üzere olduğundan flip MISSED
            # tüketilir (bir sonraki tikte sessiz iptal yerine görünür kayıt).
            S = self.engine._state(s)
            if S["pend"] and (S["pend_bar_ts"] or 0) + BAR_MS <= ot:
                if now_ms > (S["pend_bar_ts"] or 0) + 2 * BAR_MS:
                    self._consume_overdue_flip(s, ot, now_ms, states)
                else:
                    ev = self._attempt_due_flip(s, now_ms, states)
                    if ev is not None:
                        decisions.append(ev)
                        sym_flip_fired = True
                    S = self.engine._state(s)
                    if S["pend"] and \
                            (S["pend_bar_ts"] or 0) + BAR_MS <= ot:
                        # attempt flip'i tüketemedi (fiyat alınamadı) —
                        # pencere bu barın kapanışıyla kapanır → MISSED
                        self._consume_overdue_flip(s, ot, now_ms, states)
            self._set_last(s, ot)
            qv_by[s] = qv
            # (c)+(e): EWMA + BU kapanışta sinyal → pend hemen değerlendirme
            # alır (karar anı = bu barın kapanışı = sonraki barın açılışı)
            self.engine.end_bar(s, ot, c)
            if self.entry_policy == cq.ENTRY_POLICY_QUALITY:
                S = self.engine._state(s)
                self.quality.feed(s, qv, math.sqrt(S["var"])
                                  if S["var"] is not None and S["var"] > 0
                                  else None)
            if s not in self._warmed:
                newly_warmed.add(s)
            self._warmed.add(s)
            attempted.add(s)
            ev = self._attempt_due_flip(s, now_ms, states)
            if ev is not None:
                decisions.append(ev)
                sym_flip_fired = True
            # BLOK32: hedef-yön takibi — bu tikte bu sembol için flip olayı
            # ÜRETİLMEDİYSE mevcut hedef yön yeni kapalı mumpdan kalite
            # skoruna bağlanır (flip GEREKMEZ — operatör kararı §5)
            if self.entry_policy == cq.ENTRY_POLICY_QUALITY and not sym_flip_fired:
                self._quality_evaluate(s, ot, c, now_ms, states, decisions)
        # önceki tiklerden kalan due flip'ler (fiyat retry / restart sonrası
        # warmup sınırı): (karar barı, symbol) kronolojik deterministik sıra
        leftover = [s for s in self.symbols
                    if self.engine.pending(s) and s not in attempted]
        leftover.sort(key=lambda s: (self.engine._state(s)["pend_bar_ts"]
                                     or 0, s))
        for s in leftover:
            ev = self._attempt_due_flip(s, now_ms, states)
            if ev is not None:
                decisions.append(ev)
        # sembol bazlı durum etiketleri (gözlemlenebilirlik — BLOK31 §5,
        # BLOK31.1 §7/§8: before/after, warmup semantiği, hedef değişimi)
        for s, row in states.items():
            row["signal_direction"] = self.engine.direction(s)
            row["signal_pending"] = self.engine.pending(s)
            row["engine_direction_after"] = self.engine.direction(s)
            row["target_changed"] = (row.get("engine_direction_before")
                                     != row["engine_direction_after"])
            row["last_processed_bar_after"] = self._last_bar.get(s)
            S = self.engine._state(s)
            if S["pend"]:
                row["signal_timestamp"] = S["pend_bar_ts"]
                row["signal_price_reference"] = S["pend_price"]
                row["signal_age_ms"] = now_ms - (S["pend_bar_ts"] or 0) \
                    - BAR_MS
            warmed = s in self._warmed and self.engine.warm(s)
            row["warmup_complete"] = warmed
            row["warmup"] = not warmed     # BLOK31.1: true = warmup SÜRÜYOR
            row["warmup_state"] = ("WARMUP_COMPLETE" if warmed
                                   else "WARMUP_INCOMPLETE")
            if not warmed:
                missing = max(0, self.engine.lookback - S["n"])
                row["warmup_missing_bars"] = missing
                row["warmup_reason"] = (
                    f"n={S['n']} < lookback {self.engine.lookback}"
                    if missing else
                    "EWMA varyans henüz hesaplanamadı (var None/0)")
            if row.get("decision"):
                row["final_decision"] = row["decision"]
                continue
            if s in (fetch_errors or {}):
                row["decision"] = "DATA_FETCH_ERROR"
                row["decision_reason"] = fetch_errors[s]
            elif "bar_count" not in row:
                row["decision"] = "NO_KLINES"
                row["decision_reason"] = "bu tikte kline verisi sağlanmadı"
            elif not warmed:
                row["decision"] = "WARMUP_INCOMPLETE"
                row["decision_reason"] = row.get("warmup_reason")
            elif s in newly_warmed:
                row["decision"] = "WARMUP_COMPLETE"
                row["decision_reason"] = "warmup replay bu döngüde tamamlandı"
            elif self.engine.pending(s):
                row["decision"] = "PRICE_UNAVAILABLE"
                row["decision_reason"] = "due flip taze fiyat bekliyor (retry)"
            elif row.get("new_bar_count"):
                row["decision"] = "TARGET_UNCHANGED"
                row["decision_reason"] = ("yeni kapalı bar işlendi, hedef "
                                          "yön değişmedi (flip yok)")
            else:
                row["decision"] = "NO_NEW_CLOSED_BAR"
                row["decision_reason"] = "işlenecek yeni kapalı bar yok"
            row["final_decision"] = row["decision"]
        if warmup_events:
            # BLOK31.1: kayıt sembol bazlı tamamlanma durumu da taşır —
            # `bars_replayed` yalnızca bu süreçte replay edilen bar sayısıdır
            # (restart başına bir kez; 409 kapalı bar × 8 sembol = 3272),
            # engine warmup tamamlanması ayrıca doğrulanır
            per_sym = {s: (s in self._warmed and self.engine.warm(s))
                       for s in self.symbols}
            self._log("live_orders.jsonl",
                      {"t": now_ms, "kind": "WARMUP_DONE",
                       "bars_replayed": len(warmup_events), "execute": False,
                       "symbols_warmed": per_sym,
                       "all_warm": all(per_sym.values())})
        return decisions, states

    def _consume_overdue_flip(self, symbol, bar_ot, now_ms, states=None):
        """BLOK31.1 (§7 kanonik sıra): end_bar'dan ÖNCE, karar penceresi
        KESİNLİKLE kapanmış (> 1 bar) pending flip'i tüketir → MISSED
        (fail-closed; eski sinyal asla oynatılmaz). Bu tüketim olmadan
        end_bar'ın sig!=dir karşılaştırması ilerlememiş dir üzerinden
        yapılıyor ve momentum geri dönerse due flip SESSİZCE iptal
        oluyordu (engine target book'i kanonik akıştan sapıyordu)."""
        S = self.engine._state(symbol)
        direction = S["pend"]
        bar_ts = S["pend_bar_ts"]
        sig_px = S["pend_price"]
        self.engine.begin_bar(symbol, sig_px or 0.0)      # pop + dir ilerler
        reason = (f"karar penceresi kapandı (kanonik sıra koruması — karar "
                  f"yaşı {(now_ms - (bar_ts or 0) - BAR_MS) / 3600000:.1f}h "
                  f">= {BAR_MS / 3600000:.0f}h; end_bar öncesi tüketildi)")
        self._log("live_orders.jsonl",
                  {"t": now_ms, "kind": "MISSED_FLIP", "symbol": symbol,
                   "bar_ts": bar_ts, "direction": direction,
                   "signal_px": sig_px, "reason": reason, "execute": False,
                   "source": "canonical_order_guard"})
        st = states.get(symbol) if states else None
        if st is not None:
            st["decision"] = "SIGNAL_STALE"
            st["decision_reason"] = reason
            st["flip_detected"] = True

    # =========================================================================
    # BLOK32 — QUALITY-BASED TARGET-FOLLOWING (operatör kararı 2026-11-25)
    # =========================================================================
    def _quality_evaluate(self, symbol, bar_ot, close_px, now_ms, states,
                          decisions):
        """Her YENİ kapalı mumpda mevcut hedef yönü (engine target — flip
        GEREKMEZ) bağımsız kalite skorundan geçer. Kalibrasyon semantiği
        (~/blok32-calibration simulate(), OOS'e DEĞİŞMEDEN taşıdı):
          - episode ARMED + skor >= θ_d  → giriş adayı (taze icra fiyatıyla)
          - episode ENGAGED + skor < θ_d − h_d → yeniden silahlanma (hysteresis)
          - çıkış episode'u yeniden silahlamaz (aynı sinyalde yeniden giriş yok)
        Fail-closed: bileşen hesaplanamıyorsa skor yok → giriş yok + neden.
        Bekleyen (çözülmemiş) flip varken değerlendirme YOK — o anki geçiş
        flip yolunun tekelindedir. Kalitesi yetersizse NOTHING (emir yok)."""
        # GÖREV §1: BRAIN_PRIMARY modunda eski H1 kalite yolu giriş ÜRETEMEZ
        # (savunma-derinliği — strategy_tick bu yolu zaten çağırmaz)
        if self.signal_source == SIGNAL_SOURCE_BRAIN:
            return
        S = self.engine._state(symbol)
        if S["pend"]:
            return                      # çözülmemiş flip — flip yolu sahiplikte
        d = S["dir"]
        if d == 0 or not self.engine.warm(symbol):
            return
        st = states.get(symbol)
        if st is not None:
            st["target"] = "TARGET_LONG" if d > 0 else "TARGET_SHORT"
            st["target_direction"] = d
        q = self.quality.compute(symbol, d)
        th = cq.threshold(d)
        hy = cq.hysteresis(d)
        engaged = self._episode_engaged(symbol, d)
        # BLOK32 görev-2: yön canlı giriş kilidi (fail-closed). Kalite
        # skoru yine hesaplanır ve döngü kaydında GÖRÜNÜR kalır (operatör
        # izin kararına veri sağlar), ancak kilitli yön için emir zinciri
        # ASLA tetiklenmez ve karar açıkça DIRECTION_DISABLED_* olur.
        if not self._dir_enabled(d):
            if st is not None:
                if q is not None:
                    for k in ("quality_score", "quality_threshold",
                              "quality_pass", "momentum_strength",
                              "trend_confirmation", "volatility_context",
                              "volume_confirmation"):
                        st[k] = q[k]
                    st["signal_reason"] = q["signal_reason"]
                    st["signal_timestamp"] = now_ms
                    st["signal_bar_timestamp"] = bar_ot
                st["quality_episode"] = "ENGAGED" if engaged else "ARMED"
                st["decision"] = _direction_disabled_label(d)
                st["decision_reason"] = (
                    f"yön kilidi: {d} hedefi canlı girişe KAPALI "
                    "(dir_enabled_* anahtarı '1' değil — fail-closed; "
                    "varsayılan KAPALI)")
            return
        if q is None:
            if st is not None and st.get("decision") is None:
                st["decision"] = "QUALITY_INSUFFICIENT"
                st["decision_reason"] = ("kalite hesaplanamadı (fail-closed: "
                                         "bileşen penceresi dolmadı / veri "
                                         "eksik) — {0} hedefi doğrulanamadı"
                                         .format("TARGET_LONG" if d > 0
                                                 else "TARGET_SHORT"))
            return
        # §3 sinyal nesnesi alanları — yalnız GERÇEK hesaplanan bileşenler
        if st is not None:
            for k in ("quality_score", "quality_threshold", "quality_pass",
                      "momentum_strength", "trend_confirmation",
                      "volatility_context", "volume_confirmation"):
                st[k] = q[k]
            st["signal_reason"] = q["signal_reason"]
            st["signal_timestamp"] = now_ms
            st["signal_bar_timestamp"] = bar_ot
            st["quality_episode"] = "ENGAGED" if engaged else "ARMED"
        if engaged:
            # hysteresis: yeniden silahlanma YALNIZ skor θ−h altına inince
            if q["quality_score"] < th - hy:
                self._episode_set(symbol, d, False)
                if st is not None:
                    st["quality_episode"] = "ARMED"
                    st["quality_rearmed"] = True
                    st["quality_rearm_reason"] = (
                        f"skor {q['quality_score']} < θ−h "
                        f"({th:.1f}−{hy:.1f}={th - hy:.1f}) — episode yeniden "
                        "silahlandı (hysteresis)")
            elif st is not None and st.get("decision") is None:
                st["decision"] = "QUALITY_INSUFFICIENT"
                st["decision_reason"] = (f"episode ENGAGED (hysteresis) — "
                                         f"skor {q['quality_score']}")
            return
        if not q["quality_pass"]:
            if st is not None and st.get("decision") is None:
                st["decision"] = "QUALITY_INSUFFICIENT"
                st["decision_reason"] = (f"kalite skoru {q['quality_score']} < "
                                         f"eşik {th} — {q['signal_reason']}")
            return
        # kalite GEÇTİ → giriş adayı. Aynı sembolde açık pozisyon varsa giriş
        # YOK (reversal protokolü §7: önce çıkış + borsada flat doğrulama;
        # ters yön kalitesi pozisyonu çıkışa süren hedef değişiminde zaten
        # _quality_target_exits ile başlatılır).
        if any(p["symbol"] == symbol for p in self.rm.open_positions()):
            if st is not None and st.get("decision") is None:
                st["decision"] = ("QUALITY_VALID_LONG" if d > 0 else
                                  "QUALITY_VALID_SHORT")
                st["decision_reason"] = (f"kalite geçti ({q['quality_score']} "
                                         f">= {th}) ama sembolde pozisyon "
                                         "açık — reversal: önce çıkış")
            return
        # aynı bar için sinyal anahtarı zaten tükendiyse ikinci deneme YOK
        # (§6: aynı kalite olayında ikinci MARKET yok)
        if self._get_state(f"sig:{symbol}:{bar_ot}") is not None:
            return
        px, pmeta = self._executable_price(symbol, d, now_ms)
        if px is None:
            if st is not None and st.get("decision") is None:
                st["decision"] = "PRICE_UNAVAILABLE"
                st["decision_reason"] = (f"kalite geçti ({q['quality_score']}) "
                                         f"ama icra fiyatı yok: {pmeta}")
            return
        if abs(px - close_px) / close_px > SIGNAL_PRICE_DEVIATION_MAX:
            dev = abs(px - close_px) / close_px
            if st is not None and st.get("decision") is None:
                st["decision"] = "PRICE_DEVIATION"
                st["decision_reason"] = (f"taze {px:.6f} vs bar kapanışı "
                                         f"{close_px:.6f} (%{dev * 100:.2f} > "
                                         f"{SIGNAL_PRICE_DEVIATION_MAX * 100:.0f})")
            return
        self._log("live_orders.jsonl",
                  {"t": now_ms, "kind": "QUALITY_SIGNAL", "symbol": symbol,
                   "bar_ts": bar_ot, "direction": d,
                   "quality_score": q["quality_score"],
                   "quality_threshold": th,
                   "momentum_strength": q["momentum_strength"],
                   "trend_confirmation": q["trend_confirmation"],
                   "volatility_context": q["volatility_context"],
                   "volume_confirmation": q["volume_confirmation"],
                   "signal_reason": q["signal_reason"],
                   "signal_timestamp": now_ms,
                   "signal_bar_timestamp": bar_ot,
                   "executable_px": px, "signal_px": close_px,
                   "execute": True})
        if st is not None:
            st["decision"] = ("QUALITY_VALID_LONG" if d > 0 else
                              "QUALITY_VALID_SHORT")
            st["decision_reason"] = (f"kalite geçti: {q['quality_score']} >= "
                                     f"{th} — giriş zinciri tetiklendi")
            st["current_executable_price"] = px
            st["price_source"] = "bookTicker"
            st["price_age_ms"] = now_ms - pmeta.get("ts", now_ms)
        decisions.append((symbol, d, px, bar_ot, None, close_px))

    def _hyp031_holding_exits(self, now_ms):
        """HYP-031 arm'i: holding_H (168h) tutma çıkışı (prereg holding_H).

        Giriş kaynağı arm'ine özgü ÇIKIŞ kuralı — her açık pozisyon
        entry_ts + HOLD_H*3600000'e ulaşınca reduce-only çıkışa alınır
        (idempotent; initiate_risk_exit zaten sürüyorsa dokunmaz).
        Çıkış zamanı birebir prereg holding_H'ye dayanır — uydurma eşik
        YOK; haftalık rotasyonun doğal karşılığı: holding sonunda
        pozisyon kapanır, sonraki haftanın kesiti yeniden değerlendirilir.
        Risk katmanı (SL/SAFE_EXIT/HALT) bundan bağımsız sürer."""
        hold_ms = _HYP031_HOLD_H * 3600000
        for pos in self.rm.open_positions():
            lp = self._live_pos_row(pos["pos_id"])
            if lp and lp["exit_status"] not in (X_NONE, X_CONFIRMED):
                continue          # çıkış akışı zaten sürüyor — dokunma
            entry_ts = pos.get("entry_ts")
            if entry_ts is None:
                continue
            elapsed = now_ms - int(entry_ts)
            if elapsed < hold_ms:
                continue
            res = self.initiate_risk_exit(pos["pos_id"],
                                          "HYP031_HOLDING_EXIT")
            self._log("live_orders.jsonl", {
                "t": now_ms, "kind": "HYP031_HOLDING_EXIT",
                "pos_id": pos["pos_id"], "symbol": pos["symbol"],
                "direction": pos["direction"], "elapsed_ms": elapsed,
                "hold_ms": hold_ms, "result": res,
                "reason": "prereg holding_H=168h doldu — reduce-only çıkış"})

    def _quality_target_exits(self, now_ms, states=None):
        """BLOK32 (yalnız QUALITY politika): hedef yön değiştiğinde (flip
        TÜKETİLDİ — kalite geçsin geçmesin; kalibrasyon semantiği: çıkış
        flip'te koşulsuz) açık ters pozisyonu reduce-only çıkışa al.
        One-way reversal protokolünün ÇIKIŞ bacağı (§7); yeni giriş yalnız
        borsada flat doğrulaması + koruma/defter mutabakatından SONRAki
        barlarda değerlendirilir (same-symbol kapısı bunu zorlar —
        rm pozisyonu yalnız flat-doğrulanmış kapanışta defterden düşer).
        FLIP_ONLY'da çıkışlar olay tabanlı kalır (değişiklik YOK).

        HYP-031 arm'i (2026-12-24): legacy H1 hedef-flip çıkışı GEÇERSİZ —
        HYP-031 pozisyonlarının çıkışı kendi tutma sözleşmesidir
        (holding_H=168h, _hyp031_holding_exits) + risk katmanı (SL/HALT).
        Legacy motor yönü HYP-031 yönüyle çelişince yanlış erken çıkış
        üretilmesin diye bu yol arm'de kapatılır."""
        if self.entry_source == ENTRY_SOURCE_HYP031:
            return
        for pos in self.rm.open_positions():
            sym = pos["symbol"]
            d = self.engine.direction(sym)
            if d == 0 or pos["direction"] == d:
                continue
            lp = self._live_pos_row(pos["pos_id"])
            if lp and lp["exit_status"] not in (X_NONE, X_CONFIRMED):
                continue          # çıkış akışı zaten sürüyor — dokunma
            res = self.initiate_risk_exit(pos["pos_id"],
                                          "QUALITY_TARGET_FLIP_EXIT")
            self._log("live_orders.jsonl",
                      {"t": now_ms, "kind": "QUALITY_REVERSAL_EXIT",
                       "symbol": sym, "pos_id": pos["pos_id"],
                       "position_direction": pos["direction"],
                       "target_direction": d, "result": res,
                       "reason": "hedef yön değişti (flip tüketildi) — "
                                 "reduce-only çıkış; flat doğrulama sonrası "
                                 "yeni yön değerlendirmesi"})
            if states.get(sym) is not None:
                states[sym]["reversal_exit_initiated"] = True

    def _set_last(self, symbol, ot):
        self._last_bar[symbol] = ot
        self._set_state(f"last_bar:{symbol}", str(ot))

    # =========================================================================
    # ÇALIŞTIRMA — iki bağımsız döngü (§4)
    # =========================================================================
    def run(self, strategy_interval=STRATEGY_LOOP_S,
            risk_interval=RISK_LOOP_S, on_started=None):
        """İki thread: risk loop strategy loop'u BEKLEMEZ. Başlangıçta
        önce risk + mutabakat (§4.2 restart sırası)."""
        self.acquire_worker_lock()
        # GÖREV 2026-12-09 (P0, Aşama 2.2.B): startup mutabakatı borsa
        # hatasıyla çökerse FAIL_CLOSED kaydıyla döner; buradaki koruma
        # BEKLENMEYEN hatalar (defter/DB) içindir — reconciled_ok=0 kalır
        # (constructor'da sıfırlanır) → giriş bloklu, risk döngüsü yaşar.
        try:
            self.startup_reconcile()
        except Exception as e:
            self._stage_error_event(
                "RECONCILE_CRASH", "run.startup_reconcile", e,
                note="mutabakat beklenmeyen hatayla çöktü — reconciled_ok=0, "
                     "giriş fail-closed")
            try:
                self._set_state("reconciled_ok", 0)
            except Exception:
                pass
        # ilk risk tick'ini beklemeden at (process start: ÖNCE risk)
        try:
            self.risk_tick()
        except Exception as e:
            self._log("live_cycles.jsonl", {"t": self._now(),
                                            "kind": "RISK_TICK_ERROR",
                                            "error": str(e)})
            # ONARIM 2026-12-08 (F3): tam-tick hatası da görünür + sayılır
            try:
                self._note_risk_loop_failure(e)
            except Exception:
                pass

        def _risk_loop():
            while not self._stop.is_set():
                t0 = time.time()
                try:
                    self.risk_tick()
                except Exception as e:
                    self._log("live_cycles.jsonl",
                              {"t": self._now(), "kind": "RISK_TICK_ERROR",
                               "error": f"{type(e).__name__}: {e}"})
                    # ONARIM 2026-12-08 (F3): tam-tick hatası görünür +
                    # ardışık sayaç (HALT yalnız operatör bayrağıyla)
                    try:
                        self._note_risk_loop_failure(e)
                    except Exception:
                        pass
                else:
                    try:
                        self._set_state("risk_tick_fail_consecutive", "0")
                    except sqlite3.Error:
                        pass
                elapsed = time.time() - t0
                self._stop.wait(max(0.0, risk_interval - elapsed))

        def _strategy_loop():
            while not self._stop.is_set():
                t0 = time.time()
                try:
                    self.strategy_tick()
                except Exception as e:
                    self._log("live_cycles.jsonl",
                              {"t": self._now(),
                               "kind": "STRATEGY_TICK_ERROR",
                               "error": f"{type(e).__name__}: {e}"})
                elapsed = time.time() - t0
                self._stop.wait(max(0.0, strategy_interval - elapsed))

        tr = threading.Thread(target=_risk_loop, name="canary-risk",
                              daemon=True)
        ts = threading.Thread(target=_strategy_loop, name="canary-strategy",
                              daemon=True)
        tr.start()
        ts.start()
        if on_started:
            on_started(self)
        try:
            while tr.is_alive() and ts.is_alive():
                time.sleep(0.5)
        finally:
            self.stop()
            # GÖREV 2026-11-27 §12 (flaky temp-dir yarışı root-cause):
            # run() DÖNGÜ THREAD'LERİ TAMAMEN BİTMEDEN dönmemelidir —
            # eskiden izleyici döngü 'and' koşuluyla bir thread ölünce
            # dönerken, diğeri hâlâ risk_tick/strategy_tick ortasında
            # olabiliyor ve test tearDown'unun dizin temizliğiyle
            # çakışıyordu (OSError 39 / c8eac63'te de görülen yarış).
            # İzleyici semantiği değişmez (bir döngü ölürse stop), ama
            # dönüş ÖNCE her iki thread'in bitmesini bekler (≤5s).
            tr.join(5.0)
            ts.join(5.0)
        return 0

    def stop(self):
        self._stop.set()
        self.release_worker_lock()
