"""tests/test_hyp031_f1_f5b_f3_20261225.py — HYP-031 F1(i), F5b, F3
(2026-12-25 operatör onayı) kabul testleri.

F1(i) — çiğ stop HYP031_MAX_STOP_PCT (%50) tavanını aşan aday REDDEDİLİR
        (HYP031_STOP_CAPPED). Tavan uygulandığında sizing çıktısı
        `STOP_CAPPED:` uyarısı taşır — testin kanıtı. Tavan uygulanmayan
        (tavansız) aday CANDIDATE kalır.
F5b  — canlı maliyet > HYP031_COST_EDGE_MAX_BPS (164.4 bps/hafta = prereg
        keşif kenarı) olan aday REDDEDİLİR (BR_COSTS_EXCEED_EXPECTED_EDGE);
        maliyet ≤ eşik olan aday CANDIDATE kalır.
F3   — risk bütçesi limitleri env ile ayarlanabilir
        (CANARY_MAX_POSITION_NET_LOSS / CANARY_MAX_CANARY_NET_LOSS);
        varsayılan 5.0/10.0 DEĞİŞMEDİ; env=10/20 iken SizingBrain riski
        min(5, 10) yerine 10'a kadar kullanır.
        SizingBrain min_notional floor + 10 risk → etkin risk 10'u AŞMAZ.

Tümü sentetik; ağ YOK, canlıya yazma YOK.
"""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from tests.test_hyp031_entry_20261224 import (  # noqa: E402
    _BrainArmBase, _make_runner, NOW)
from tests.test_hyp031_audit_round_20261225 import _ok_sizing  # noqa: E402
import canary_brain_runner as cbr  # noqa: E402
from canary_brain import BR_COSTS_EXCEED_EXPECTED_EDGE, DECISION_CANDIDATE, \
    DECISION_REJECTED  # noqa: E402
from canary_brain_sizing import SizingBrain  # noqa: E402


def _runner_with_sizing(tmp, now_ms, stop_extra=None):
    r = _make_runner(tmp, now_ms=now_ms)
    if stop_extra is not None:
        r._size_direction = stop_extra
    return r


class _F1Base(_BrainArmBase):

    def _record_for(self, runner, symbol, sizing_out):
        """_hyp031_record'u tek sembol için çağır (sahte sizing ile)."""
        runner._size_direction = lambda *a, **k: sizing_out
        gates = self._gates()
        return runner._hyp031_record(
            symbol, 1, cycle_id=1, now_ms=NOW, week=0, t_anchor=0,
            composite_z=1.0, factors={"mom": 0.1, "max": 0.1, "turn": 1.0},
            gates=gates, exec_reasons={}, engine=self.engine,
            warm=True, bar_ts=self.bar_ts, held_risk={}, held_series={},
            account=None, budget_per={}, budget_total_consumed=0.0)


class TestF1StopCapped(_F1Base):

    def test_capped_candidate_is_rejected_with_reason(self):
        capped = {"ok": True, "reasons": [],
                  "warnings": ["STOP_CAPPED:131.50>50.00"],
                  "capped_by": [], "stop_distance_pct": 50.0,
                  "confidence": 1.0, "portfolio_factor": 0.9,
                  "notional": 9.0, "qty": 0.09, "risk_usdt": 4.5}
        rec = self._record_for(_make_runner(self.tmp.name, now_ms=NOW),
                               "S00USDT", capped)
        assert rec.decision == DECISION_REJECTED, rec.decision
        assert any(str(r).startswith("HYP031_STOP_CAPPED:")
                   for r in rec.rejection_reasons), rec.rejection_reasons

    def test_uncapped_candidate_stays_candidate(self):
        ok = {"ok": True, "reasons": [], "warnings": [], "capped_by": [],
              "stop_distance_pct": 29.8, "confidence": 1.0,
              "portfolio_factor": 0.9, "notional": 15.0, "qty": 0.15,
              "risk_usdt": 4.47}
        rec = self._record_for(_make_runner(self.tmp.name, now_ms=NOW),
                               "S00USDT", ok)
        assert rec.decision == DECISION_CANDIDATE, rec.rejection_reasons
        assert not any("HYP031_STOP_CAPPED" in str(r)
                       for r in rec.rejection_reasons)


class TestF5bCostAboveEdge(_F1Base):
    """F5b — maliyet > 164.4 bps (prereg keşif kenarı) → REJECTED."""

    def _gate_with(self, spread_pct, funding_rate):
        g = self._gates()["S00USDT"]
        # Gate dataclass'ı yerine basit namespace yeterli mi? Alanları
        # kopyala (aşağıda tüm alanlar erişilebilir olmalı)
        import copy
        g2 = copy.copy(g)
        g2.spread_pct = spread_pct
        g2.last_funding_rate = funding_rate
        return g2

    def _record_with_gate(self, gate):
        r = _make_runner(self.tmp.name, now_ms=NOW)
        r._size_direction = _ok_sizing([])
        gates = {s: gate for s in self.syms}
        # S00USDT kartilde; cost hesaplanabilir olsun diye değerler gerçek.
        return r._hyp031_record(
            "S00USDT", 1, cycle_id=1, now_ms=NOW, week=0, t_anchor=0,
            composite_z=1.0, factors={"mom": 0.1, "max": 0.1, "turn": 1.0},
            gates=gates, exec_reasons={}, engine=self.engine,
            warm=True, bar_ts=self.bar_ts, held_risk={}, held_series={},
            account=None, budget_per={}, budget_total_consumed=0.0)

    def test_cost_above_prereg_edge_rejected(self):
        # funding rate = -0.61/100 = -0.0061 (SUPERUSDT örneği) → costs
        # = 2*(0.05+slip) + 42*max(0.005, |rate|*100/2) ≈ 2*0.05+0.1+6.4
        # → >164.4 bps. Geniş spread + yüksek funding: cost hesaplanır.
        gate = self._gate_with(0.05, -0.0061)
        rec = self._record_with_gate(gate)
        assert rec.expected_transaction_costs_pct is not None
        assert rec.expected_transaction_costs_pct * 100.0 > \
            cbr.HYP031_COST_EDGE_MAX_BPS
        assert rec.decision == DECISION_REJECTED, rec.decision
        assert any(str(r).startswith(BR_COSTS_EXCEED_EXPECTED_EDGE)
                   and "bps" in str(r)
                   for r in rec.rejection_reasons), rec.rejection_reasons

    def test_normal_cost_stays_candidate(self):
        gate = self._gate_with(0.05, 0.0001)
        rec = self._record_with_gate(gate)
        assert rec.decision == DECISION_CANDIDATE, rec.rejection_reasons
        assert not any("bps>" in str(r) for r in rec.rejection_reasons)


class TestF3RiskBudgetEnv(unittest.TestCase):
    """F3 — risk limitleri env ile ayarlanabilir; varsayılan DEĞİŞMEDİ."""

    def test_defaults_unchanged(self):
        import canary_risk as cr
        # bu pytest sürecinde env verilmemişse varsayılan 5/10 olmalı
        if not os.environ.get("CANARY_MAX_POSITION_NET_LOSS"):
            assert cr.MAX_POSITION_NET_LOSS == 5.0
        if not os.environ.get("CANARY_MAX_CANARY_NET_LOSS"):
            assert cr.MAX_CANARY_NET_LOSS == 10.0

    def test_env_override_loaded_on_reimport(self):
        """Env override AYRI SÜREÇTE doğrulanır — importlib.reload canary_risk
        modülünü kirletir (diğer modüller 10/20 değerini tutar → CI'da 15
        test kırılır; 2026-12-25 dersi)."""
        import subprocess
        repo = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        code = ("import canary_risk as cr; "
                "print(cr.MAX_POSITION_NET_LOSS, cr.MAX_CANARY_NET_LOSS)")
        env = dict(os.environ)
        env["CANARY_MAX_POSITION_NET_LOSS"] = "10"
        env["CANARY_MAX_CANARY_NET_LOSS"] = "20"
        out = subprocess.run([sys.executable, "-c", code], cwd=repo,
                             env=env, capture_output=True, text=True,
                             timeout=30)
        assert out.returncode == 0, out.stderr
        assert out.stdout.strip() == "10.0 20.0", out.stdout

    def test_sizing_with_10_budget_respects_cap(self):
        """SizingBrain, risk_allowed=min(10,10,10,20)=10 ile notional'ı
        stop%'ye göre hesaplar; efektif risk 10'u AŞMAZ."""
        sb = SizingBrain(stop_sigma_mult=2.0, max_stop_pct=50.0,
                         min_notional=6.25)
        out = sb.size(price=100.0, sigma_bar=0.01, roundtrip_cost_pct=0.37,
                      position_budget_remaining=10.0,
                      total_budget_remaining=20.0, confidence=1.0,
                      held_positions=[], available_balance=1000.0,
                      notional_hard_cap=100.0)
        assert out["ok"] is True, out
        assert out["risk_usdt"] <= 10.0 + 1e-9, out
        # 10/0.02 = 500 → 100 USDT hard cap bağlar (doğru davranış)
        assert out["notional"] <= 100.0 + 1e-9, out
        assert out["notional"] == 10.0 / (out["stop_distance_pct"] / 100.0) \
            or out["notional"] == 100.0

    def test_sizing_with_10_budget_floor_does_not_exceed(self):
        sb = SizingBrain(stop_sigma_mult=12.96, max_stop_pct=50.0,
                         min_notional=6.25)
        out = sb.size(price=100.0, sigma_bar=0.001, roundtrip_cost_pct=0.37,
                      position_budget_remaining=10.0,
                      total_budget_remaining=20.0, confidence=1.0,
                      held_positions=[], available_balance=1000.0,
                      notional_hard_cap=100.0)
        assert out["ok"] is True, out
        assert out["risk_usdt"] <= 10.0 + 1e-9, out
