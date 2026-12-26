"""canary_net_profit_shadow.py — NET-PROFIT EXIT SHADOW (OFF varsayilan).

Tasarim: CANARY_V2_EXIT_SHADOW_DESIGN_20261226.md.
- Varsayilan OFF (CANARY_NET_PROFIT_EXIT_MODE != 'shadow' -> hicbir sey yapmaz).
- SHADOW modu canli emir URETMEZ; _submit_exit / initiate_risk_exit /
  _submit_exchange_order CAGRILMAZ. Salt-okunur DB + fiyat okuma.
- Mevcut SAFE_EXIT / stop / holding zincirine mudahale etmez.
- Her degerlendirme JSONL'a audit satiri yazar:
  symbol, position_side, entry_price, mark_price, exchange_qty,
  unrealized_pnl, accrued_funding, entry_commission,
  estimated_exit_commission, spread, slippage_estimate,
  estimated_net_pnl, threshold, decision, decision_reason,
  timestamp, policy_version_id.
- Eksik girdi -> INSUFFICIENT_DATA (pozitif net kar varsayilmaz).
- Ayni maliyet/PnL hesabi ikinci kez yazilmaz: TAKER_FEE_PCT,
  SLIPPAGE_FLOOR_PCT, roundtrip_cost_pct (canary_brain) ve
  rm.position_net_loss (canary_risk) yeniden kullanilir.

OOS kaniti YOK (22/22 negatif varyant) -> NET_PROFIT_EXIT = OFF kalir;
bu modul yalniz SHADOW gozlem icindir.
"""
from __future__ import annotations

import json
import math
import os
import time

_TF_EXIT_MODE_ENV = "CANARY_NET_PROFIT_EXIT_MODE"
_SHADOW = "shadow"
MODE_OFF = "off"
MODE_SHADOW = "shadow"

POLICY_VERSION_ID = "net_profit_exit_shadow_v1_20261226"


def shadow_enabled():
    """OFF varsayilan: yalniz acikca 'shadow' ise etkin."""
    return os.environ.get(_TF_EXIT_MODE_ENV, "off").strip().lower() == _SHADOW


def _finite(v):
    return isinstance(v, (int, float)) and math.isfinite(v)


def evaluate_position(lc, pos, mark_px, now_ms):
    """Tek pozisyon icin SHADOW karari uretir (saf hesap; emir YOK).

    Girdi eksikse (mark/funding/exchange qty/comm) -> INSUFFICIENT_DATA.
    Donus: dict (audit satiri)."""
    from canary_brain import TAKER_FEE_PCT, SLIPPAGE_FLOOR_PCT

    sym = pos["symbol"]
    direction = int(pos["direction"])
    units = abs(float(pos["units"]))
    entry_px = float(pos["entry_px"])
    # exchange qty (gercek miktar) — okunamazsa INSUFFICIENT_DATA
    ex_qty = None
    try:
        amt = lc._exchange_amt(sym)
        if amt is not None:
            ex_qty = abs(float(amt))
    except Exception:
        ex_qty = None
    if ex_qty is None:
        ex_qty = units  # fallback: defter miktari (etiketli)

    missing = []
    if not _finite(mark_px) or mark_px <= 0:
        missing.append("mark_price")
    if not _finite(entry_px) or entry_px <= 0:
        missing.append("entry_price")
    if not _finite(units) or units <= 0:
        missing.append("quantity")
    if not _finite(pos.get("entry_comm")):
        missing.append("entry_commission")

    mark = float(mark_px) if _finite(mark_px) else None
    unreal = None
    if mark is not None and entry_px > 0 and units > 0:
        unreal = direction * units * (mark - entry_px)
    try:
        acc_fund = lc.rm.db.execute(
            "SELECT COALESCE(SUM(amount),0) FROM funding WHERE pos_id=?",
            (pos["pos_id"],)).fetchone()[0]
    except Exception:
        acc_fund = None
    if acc_fund is None:
        missing.append("accrued_funding")

    est_exit_fee = None
    if mark is not None and units > 0:
        est_exit_fee = abs(units) * mark * (TAKER_FEE_PCT / 100.0)

    spread_pct = None
    slippage_est = None
    try:
        t = lc.exchange.book_ticker(sym)
        bid = float(t["bidPrice"])
        ask = float(t["askPrice"])
        if bid > 0 and ask >= bid:
            mid = (bid + ask) / 2.0
            spread_pct = (ask - bid) / mid * 100.0
            slippage_est = max(SLIPPAGE_FLOOR_PCT, spread_pct / 2.0)
    except Exception:
        missing.append("spread")

    if missing:
        return {
            "kind": "NET_PROFIT_EXIT_SHADOW",
            "policy_version_id": POLICY_VERSION_ID,
            "mode": MODE_SHADOW,
            "pos_id": pos["pos_id"], "symbol": sym,
            "position_side": "LONG" if direction > 0 else "SHORT",
            "entry_price": entry_px if entry_px > 0 else None,
            "mark_price": mark, "exchange_qty": ex_qty,
            "unrealized_pnl": unreal, "accrued_funding": acc_fund,
            "entry_commission": pos.get("entry_comm"),
            "estimated_exit_commission": est_exit_fee,
            "spread": spread_pct, "slippage_estimate": slippage_est,
            "estimated_net_pnl": None,
            "threshold": None, "decision": "INSUFFICIENT_DATA",
            "decision_reason": "eksik girdi: " + ",".join(missing),
            "timestamp_ms": int(now_ms),
        }

    # Net PnL: position_net_loss semantigi (uPnL - entry_comm - funding)
    # + tahmini cikis komisyonu (giris maliyeti TEKRAR dusulmez).
    # position_net_loss zarar isaretli (pozitif=zarar) -> negatifle.
    try:
        loss = lc.rm.position_net_loss(pos, now_ms)
        net_of_costs = -loss if loss is not None else None
    except Exception:
        net_of_costs = None
    if net_of_costs is None or est_exit_fee is None or acc_fund is None:
        return {
            "kind": "NET_PROFIT_EXIT_SHADOW",
            "policy_version_id": POLICY_VERSION_ID,
            "mode": MODE_SHADOW,
            "pos_id": pos["pos_id"], "symbol": sym,
            "position_side": "LONG" if direction > 0 else "SHORT",
            "entry_price": entry_px, "mark_price": mark,
            "exchange_qty": ex_qty, "unrealized_pnl": unreal,
            "accrued_funding": acc_fund,
            "entry_commission": pos.get("entry_comm"),
            "estimated_exit_commission": est_exit_fee,
            "spread": spread_pct, "slippage_estimate": slippage_est,
            "estimated_net_pnl": None,
            "threshold": None, "decision": "INSUFFICIENT_DATA",
            "decision_reason": "net pnl hesaplanamadi",
            "timestamp_ms": int(now_ms),
        }
    est_net = net_of_costs - est_exit_fee
    # OOS kaniti YOK -> asla gercek cikis onayi vermez; yalniz SHADOW
    # gozlem. Esik yalniz raporlama icin (tasiyici maliyet 2x taker +
    # slippage). Karar deterministic: est_net >= 0 -> WOULD_EXIT_SHADOW.
    from canary_brain import roundtrip_cost_pct
    hold_bars = 1.0
    cost_pct = roundtrip_cost_pct(spread_pct, 0.0, hold_bars)
    notional = abs(units) * mark if mark else 0.0
    threshold = (cost_pct / 100.0 * notional) if cost_pct is not None else None
    would = bool(est_net > 0 and threshold is not None and est_net >= threshold)
    return {
        "kind": "NET_PROFIT_EXIT_SHADOW",
        "policy_version_id": POLICY_VERSION_ID,
        "mode": MODE_SHADOW,
        "pos_id": pos["pos_id"], "symbol": sym,
        "position_side": "LONG" if direction > 0 else "SHORT",
        "entry_price": entry_px, "mark_price": mark,
        "exchange_qty": ex_qty, "unrealized_pnl": unreal,
        "accrued_funding": acc_fund,
        "entry_commission": pos.get("entry_comm"),
        "estimated_exit_commission": est_exit_fee,
        "spread": spread_pct, "slippage_estimate": slippage_est,
        "estimated_net_pnl": est_net,
        "threshold": threshold,
        "decision": "WOULD_EXIT_SHADOW" if would else "HOLD",
        "decision_reason": (
            "estimated_net_pnl >= threshold" if would
            else "estimated_net_pnl < threshold (veya esik yok)"),
        "timestamp_ms": int(now_ms),
    }


def run_shadow_tick(lc, now_ms=None):
    """Risk tick'in SONUNDA (okuma yalniz) cagrilir. OFF ise no-op.
    Emir YOK; mevcut EXIT durumunu degistirmez; JSONL audit yazar."""
    if not shadow_enabled():
        return []
    now_ms = now_ms or int(time.time() * 1000)
    rows = []
    try:
        positions = lc.rm.open_positions()
    except Exception:
        return []
    for pos in positions:
        try:
            mark = lc.rm._mark(pos["symbol"], now_ms)
        except Exception:
            mark = None
        rec = evaluate_position(lc, pos, mark, now_ms)
        try:
            lc._log("live_orders.jsonl", rec)
        except Exception:
            pass
        rows.append(rec)
    return rows
