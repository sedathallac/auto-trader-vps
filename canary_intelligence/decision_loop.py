"""decision_loop.py — çevrimiçi SHADOW karar döngüsü (hafif).

GÖREV 12 §7.9-§7.10: artefaktı TÜKETİR (ağır backtest ÇALIŞTIRMAZ,
yeniden tahmin etmez). Yalnızca {NO_TRADE, SHADOW_CANDIDATE} üretir;
TRADE_CANDIDATE/VALIDATED kod yolu YOKTUR. Emir/entry intent ÜRETMEZ —
SHADOW_CANDIDATE yalnız shadow tablosuna yazılan varsayımsal kayıttır.

Karar saati: üretim kodundan okunur (canary_brain_runner.BAR_MS —
beklenen 4h; farklıysa raporlanır, DEĞİŞTİRİLMEZ). Karar yalnız
tamamlanmış bardan sonra. cycle_key idempotency + DATA_REVISION.

FAIL-CLOSED: her hata/eksik/bayatlık → NO_TRADE (istisna YOK —
yakalanır, red koduna yazılır). Kanıt yetersizliği başarısızlık DEĞİL.
"""
from __future__ import annotations

import os
import time

from . import eligibility, portfolio
from . import regime as regime_mod
from .artifact import artifact_expired, load_artifact, verify_protocol_match
from .decision_log import DecisionLog
from .drift import check_drift

# ---- çıktı sabitleri (enum; TRADE_CANDIDATE/VALIDATED YOK) --------------------
DECISION_NO_TRADE = "NO_TRADE"
DECISION_SHADOW_CANDIDATE = "SHADOW_CANDIDATE"
VALID_DECISIONS = (DECISION_NO_TRADE, DECISION_SHADOW_CANDIDATE)

# red kodları (§7.9 — eksiksiz liste)
REJECTION_CODES = [
    "DATA_STALE", "DATA_GAP", "DATA_INCONSISTENT", "DATA_REVISION",
    "INSUFFICIENT_HISTORY", "UNIVERSE_UNKNOWN", "INELIGIBLE_LIQUIDITY",
    "SPREAD_TOO_WIDE", "LIVE_ONLY_FEATURE_UNAVAILABLE", "NO_SIGNAL",
    "INSUFFICIENT_EFFECTIVE_N", "LCB_BELOW_COST", "ARTIFACT_STALE",
    "ARTIFACT_MISSING", "PROTOCOL_MISMATCH", "DRIFT_ALERT",
    "CORRELATED_WITH_SELECTED", "CAPACITY_FULL", "STRATEGY_NO_GO",
    "ENTRY_PAUSE", "DIRECTION_LOCKED", "LOOP_TIMEOUT", "LOOP_ERROR",
    "REGIME_UNSUPPORTED",
]

# histerezis (protokol §decision_loop — değiştirilemez)
HYSTERESIS = {"min_wait_bars_between_entries": 1,
              "entry_threshold": "LCB > 0 (artifact)",
              "stay_threshold": "LCB > 0 (artifact)"}


def decision_timeframe_ms(repo_dir: str) -> int:
    """Zaman dilimi ÜRETİM KODUNDAN okunur (4h beklenir; değiştirilmez)."""
    import importlib.util
    p = os.path.join(repo_dir, "canary_brain_runner.py")
    spec = importlib.util.spec_from_file_location("_ci_runner_tf", p)
    mod = importlib.util.module_from_spec(spec)
    # yalnız sabit okunur; modül gövdesi ağ/DB içermez (audit: tests)
    spec.loader.exec_module(mod)
    return int(mod.BAR_MS)


class ShadowDecisionLoop:
    """Tek çevrim: girdiler → kapılar → karar kaydı.

    TÜM dış girdiler enjekte edilir (ağ YOK, canlı DB YOK):
      market_snapshot(now_ms) → {symbol: {closed_bars, quote_volume_24h,
        spread_pct, contract_type, quote_asset, status, returns}}
      control_state() → {strategy_no_go, entry_pause,
        direction_locks: {LONG: bool, SHORT: bool}}
      open_positions() → [{symbol, notional}]
      btc_history(), alt_history() → rejim (opsiyonel)
    """

    def __init__(self, *, repo_dir: str, artifact_path: str,
                 protocol_hash: str, work_dir: str,
                 market_snapshot, control_state, open_positions,
                 btc_history=None, alt_history=None,
                 strategy_no_go_default: bool = True,
                 log_path: str | None = None,
                 top_near_miss: int = 5,
                 code_commit: str = "", dirty_diff_hash: str = ""):
        self.repo_dir = repo_dir
        self.artifact_path = artifact_path
        self.protocol_hash = protocol_hash
        self.work_dir = work_dir
        self.market_snapshot = market_snapshot
        self.control_state = control_state
        self.open_positions = open_positions
        self.btc_history = btc_history
        self.alt_history = alt_history
        self.strategy_no_go_default = strategy_no_go_default
        self.top_near_miss = top_near_miss
        self.code_commit = code_commit
        self.dirty_diff_hash = dirty_diff_hash
        os.makedirs(work_dir, exist_ok=True)
        self.log = DecisionLog(log_path or os.path.join(
            work_dir, "decision_log.jsonl"))
        self.bar_ms = decision_timeframe_ms(repo_dir)
        self.timeframe_note = ("4h (üretim BAR_MS)" if self.bar_ms
                               == 4 * 3600 * 1000 else
                               f"BEKLENMEYEN: {self.bar_ms} ms — rapor "
                               "edilir, DEĞİŞTİRİLMEZ")
        self._last_entry_bar = None

    # ---- ana giriş ------------------------------------------------------------
    def run_cycle(self, *, now_ms: int, cycle_timeout_s: float = 60.0
                  ) -> dict:
        """Bir karar çevrimi. Her istisna → NO_TRADE (fail-closed).

        Dönüş: {final_decision, cycle_id, rejection_codes, near_misses}.
        """
        t_start = time.monotonic()
        rejection_histogram: dict = {}
        near_misses = []

        def _rej(code):
            rejection_histogram[code] = rejection_histogram.get(code, 0) + 1

        decision_time = time.strftime("%Y-%m-%dT%H:%M:%SZ",
                                      time.gmtime(now_ms / 1000.0))
        # ---- 0) artefakt + protokol (fail-closed)
        try:
            artifact = load_artifact(self.artifact_path)
            if artifact_expired(artifact):
                return self._record(now_ms, decision_time, t_start,
                                    DECISION_NO_TRADE,
                                    rejection_histogram, near_misses,
                                    artifact=None,
                                    extra_rejections=["ARTIFACT_STALE"])
            if not verify_protocol_match(artifact, self.protocol_hash):
                return self._record(now_ms, decision_time, t_start,
                                    DECISION_NO_TRADE,
                                    rejection_histogram, near_misses,
                                    artifact=None,
                                    extra_rejections=["PROTOCOL_MISMATCH"])
        except FileNotFoundError:
            return self._record(now_ms, decision_time, t_start,
                                DECISION_NO_TRADE, rejection_histogram,
                                near_misses, artifact=None,
                                extra_rejections=["ARTIFACT_MISSING"])
        except ValueError as exc:
            code = "ARTIFACT_STALE" if "TTL" in str(exc) else "LOOP_ERROR"
            return self._record(now_ms, decision_time, t_start,
                                DECISION_NO_TRADE, rejection_histogram,
                                near_misses, artifact=None,
                                extra_rejections=[code],
                                error=str(exc))

        # ---- 1) cycle_key + idempotency
        last_closed_bar = (now_ms // self.bar_ms - 1) * self.bar_ms
        # karar anı: bar kapanışından SONRA (üretim hizası: +60 sn)
        if now_ms < last_closed_bar + self.bar_ms:
            # bar henüz kapanmamış olabilir — güvenli yol
            # (sayım extra_rejections ile tek sefer yapılır)
            return self._record(now_ms, decision_time, t_start,
                                DECISION_NO_TRADE, rejection_histogram,
                                near_misses, artifact=artifact,
                                extra_rejections=["DATA_STALE"])
        cycle_key = {
            "timeframe": self.bar_ms,
            "last_closed_bar_time": last_closed_bar,
            "strategy_hash": artifact["strategy_hash"],
            "artifact_hash": artifact["artifact_id"],
            "protocol_hash": artifact["protocol_hash"],
            "data_manifest_hash": artifact["data_manifest_hash"],
        }
        prior = self.log.find_by_cycle_key(cycle_key)
        if prior is not None:
            # idempotent: aynı anahtar → mevcut kayıt döner (yeni kayıt YOK)
            return {"final_decision": prior["decision"]["final_decision"],
                    "cycle_id": prior["decision"]["cycle_id"],
                    "rejection_codes": prior["decision"]
                    .get("rejection_histogram", {}),
                    "near_misses": prior["decision"].get("near_misses", []),
                    "idempotent_replay": True,
                    "seq": prior["seq"]}
        # DATA_REVISION: aynı (timeframe, bar) farklı data_manifest
        for rec in self.log.read_all():
            ck = rec["decision"].get("cycle_key", {})
            if (ck.get("timeframe") == self.bar_ms
                    and ck.get("last_closed_bar_time") == last_closed_bar
                    and ck.get("data_manifest_hash")
                    != cycle_key["data_manifest_hash"]):
                _rej("DATA_REVISION")
                # üzerine yazma yok — ek kayıt + uyarı ile devam (§7.9)
                break

        # ---- 2) sert üst kapılar (salt-okunur; DEĞİŞTİRİLMEZ)
        try:
            ctrl = self.control_state() or {}
        except Exception:
            ctrl = {}
        strategy_no_go = bool(ctrl.get("strategy_no_go",
                                       self.strategy_no_go_default))
        entry_pause = bool(ctrl.get("entry_pause", True))
        dir_locks = ctrl.get("direction_locks",
                             {"LONG": True, "SHORT": True})
        if strategy_no_go:
            _rej("STRATEGY_NO_GO")
        if entry_pause:
            _rej("ENTRY_PAUSE")

        # ---- 3) pazar anlık görüntüsü + kalite kapıları
        try:
            snap = self.market_snapshot(now_ms) or {}
        except Exception as exc:
            _rej("LOOP_ERROR")
            return self._record(now_ms, decision_time, t_start,
                                DECISION_NO_TRADE, rejection_histogram,
                                near_misses, artifact=artifact,
                                cycle_key=cycle_key, error=repr(exc))
        if time.monotonic() - t_start > cycle_timeout_s:
            # sayım extra_rejections ile tek sefer yapılır
            return self._record(now_ms, decision_time, t_start,
                                DECISION_NO_TRADE, rejection_histogram,
                                near_misses, artifact=artifact,
                                cycle_key=cycle_key,
                                extra_rejections=["LOOP_TIMEOUT"])
        universe_n = len(snap)
        eligible = {}
        gate_rejections = {}
        for sym, info in snap.items():
            g = eligibility.check_symbol_gates(
                symbol=sym,
                quote_volume_24h=info.get("quote_volume_24h"),
                spread_pct=info.get("spread_pct"),
                closed_bars=info.get("closed_bars"),
                contract_type=info.get("contract_type"),
                quote_asset=info.get("quote_asset"),
                status=info.get("status"))
            if g["eligible"]:
                eligible[sym] = (sym, info)
            else:
                for r in g["rejections"]:
                    code = r.split(":")[0] if r.startswith("INSUFFICIENT") \
                        else r
                    _rej(code if code in REJECTION_CODES else "NO_SIGNAL")
                gate_rejections[sym] = g["rejections"]
        # veri kalitesi (sembol bazlı bar kontrolü)
        for sym, info in snap.items():
            bars = info.get("bars") or []
            if bars:
                dq = eligibility.check_data_quality(
                    bars, bar_ms=self.bar_ms, now_ms=now_ms)
                for p in dq["problems"]:
                    code = p.split(":")[0]
                    _rej(code if code in REJECTION_CODES else
                         "DATA_INCONSISTENT")

        # ---- 4) rejim (yalnız etiket; aday ELEMEZ)
        regime_info = {"labels": [], "confidence": 0.0,
                       "insufficient": ["regime_data"]}
        if self.btc_history is not None:
            try:
                regime_info = regime_mod.classify_regime(
                    self.btc_history(now_ms) or [],
                    self.alt_history(now_ms) if self.alt_history else None)
            except Exception:
                regime_info = {"labels": [], "confidence": 0.0,
                               "insufficient": ["regime_error"]}

        # ---- 5) drift kontrolü (fail-closed → DRIFT_ALERT)
        drift_info = {}
        try:
            psi_v = None
            ks_p = None
            stale = None
            ref = snap.get("BTCUSDT", {}).get("returns") or []
            # hızlı PSI:BTC referans getiri dağılımı artefakt notundaki
            # referansa karşı (yoksa None — ölçülmez, uydurma YOK)
            art_ref = (artifact.get("notes") or {}).get(
                "reference_return_dist")
            if ref and art_ref:
                from .drift import ks_2sample, psi
                psi_v = psi(art_ref, ref)
                ks_p = ks_2sample(art_ref, ref).get("p")
            age_days = (now_ms / 1000.0 - _utc_to_epoch(
                artifact["generated_at"])) / 86400.0
            if snap:
                last_bar_seen = max(
                    (info.get("last_bar_ts", 0) for info in snap.values()),
                    default=0)
                stale = ((now_ms - (last_bar_seen + self.bar_ms))
                         / self.bar_ms) if last_bar_seen else None
            drift_info = check_drift(psi_value=psi_v, ks_p=ks_p,
                                     artifact_age_days=age_days,
                                     data_staleness_bars=stale)
            if drift_info["drift"]:
                _rej("DRIFT_ALERT")
        except Exception as exc:
            drift_info = {"drift": True, "alerts": [f"drift_error:{exc}"]}
            _rej("DRIFT_ALERT")

        # ---- 6) adaylar: artefakt LCB'si + kapılar + histerezis
        candidates = []
        entries = artifact.get("entries", {})
        for key, e in entries.items():
            # anahtar formatı: "SYMBOL|direction|variant" (JSON dizge
            # anahtar; demet anahtar JSON'da temsil edilemez)
            if isinstance(key, str):
                parts = key.split("|")
                if len(parts) != 3:
                    continue
                sym, direction, variant = parts
            else:
                sym, direction, variant = key
            if sym not in eligible:
                continue
            dir_name = "LONG" if int(direction) > 0 else "SHORT"
            if dir_locks.get(dir_name, True):
                _rej("DIRECTION_LOCKED")
                continue
            if e.get("status") != "OK":
                _rej(e.get("status", "NO_SIGNAL")
                     if e.get("status") in REJECTION_CODES
                     else "LCB_BELOW_COST")
                continue
            lcb = e.get("lcb")
            if lcb is None or lcb <= 0.0:
                _rej("LCB_BELOW_COST")
                near_misses.append({
                    "symbol": sym, "direction": dir_name,
                    "variant": variant, "lcb": lcb,
                    "reason": "LCB <= 0"})
                continue
            if (e.get("eff_n") or 0) < 30:
                _rej("INSUFFICIENT_EFFECTIVE_N")
                near_misses.append({
                    "symbol": sym, "direction": dir_name,
                    "variant": variant, "lcb": lcb,
                    "eff_n": e.get("eff_n"),
                    "reason": "etkin N < 30"})
                continue
            candidates.append({"symbol": sym, "direction": dir_name,
                               "variant": variant,
                               "lcb": round(float(lcb), 8),
                               "shrunk_mean": e.get("shrunk_mean"),
                               "eff_n": e.get("eff_n"),
                               "bootstrap_ci": e.get("bootstrap_ci"),
                               "cost_label": artifact.get("cost_label")})
        # varsayılan sıralama: artefakt LCB'si (kanıtlanmış IC YOK)
        candidates.sort(key=lambda c: -(c["lcb"] or 0.0))

        # ---- 7) portföy kapasitesi + korelasyon (kapasite 2 DEĞİŞMEZ)
        try:
            opens = self.open_positions() or []
        except Exception:
            opens = []
        selected = []
        for cand in candidates:
            cap = portfolio.capacity_check(
                opens + [{"symbol": s["symbol"],
                          "notional": 100.0} for s in selected],
                same_symbol=cand["symbol"],
                new_notional=100.0)
            if not cap["ok"]:
                for r in cap["reasons"]:
                    _rej(r if r in REJECTION_CODES else "CAPACITY_FULL")
                near_misses.append({**cand, "reason": ";".join(cap["reasons"])})
                continue
            # korelasyon kontrolü (açık pozisyonlarla)
            corr_blocked = False
            cand_rets = snap.get(cand["symbol"], {}).get("returns") or []
            for op in opens + selected:
                op_rets = snap.get(op["symbol"], {}).get("returns") or []
                if cand_rets and op_rets:
                    cc = portfolio.correlation_check(cand_rets, op_rets)
                    if cc.get("correlated"):
                        _rej("CORRELATED_WITH_SELECTED")
                        near_misses.append({**cand,
                                            "reason": "CORRELATED_WITH_"
                                                      "SELECTED "
                                                      f"(rho={cc['correlation']})"})
                        corr_blocked = True
                        break
            if corr_blocked:
                continue
            # histerezis: minimum bekleme
            if (self._last_entry_bar is not None
                    and last_closed_bar - self._last_entry_bar
                    < HYSTERESIS["min_wait_bars_between_entries"]
                    * self.bar_ms
                    and selected):
                _rej("NO_SIGNAL")
                near_misses.append({**cand, "reason": "histerezis min-bekleme"})
                continue
            selected.append(cand)
            if len(selected) >= 2:      # kapasite 2 — sabit
                break

        # ---- 8) üst kapılar açıksa aday YOK (fail-closed)
        final = DECISION_NO_TRADE
        if strategy_no_go or entry_pause:
            if selected:
                for c in selected:
                    near_misses.append({**c, "reason":
                                        "STRATEGY_NO_GO/ENTRY_PAUSE"})
                selected = []
        elif drift_info.get("drift"):
            if selected:
                for c in selected:
                    near_misses.append({**c, "reason": "DRIFT_ALERT"})
                selected = []
        elif selected:
            final = DECISION_SHADOW_CANDIDATE
            self._last_entry_bar = last_closed_bar

        return self._record(
            now_ms, decision_time, t_start, final, rejection_histogram,
            near_misses[:self.top_near_miss], artifact=artifact,
            cycle_key=cycle_key, regime=regime_info, drift=drift_info,
            eligible=eligible, universe_n=universe_n,
            gate_rejections=gate_rejections, selected=selected,
            strategy_no_go=strategy_no_go, entry_pause=entry_pause,
            dir_locks=dir_locks)

    # ---- kayıt -----------------------------------------------------------------
    def _record(self, now_ms, decision_time, t_start, final,
                rejection_histogram, near_misses, *, artifact=None,
                cycle_key=None, regime=None, drift=None, eligible=None,
                universe_n=0, gate_rejections=None, selected=None,
                strategy_no_go=True, entry_pause=True, dir_locks=None,
                extra_rejections=None, error=None):
        if final not in VALID_DECISIONS:
            raise AssertionError(f"geçersiz karar değeri {final!r} — "
                                 "enum yalnız NO_TRADE/SHADOW_CANDIDATE")
        if extra_rejections:
            for r in extra_rejections:
                rejection_histogram[r] = rejection_histogram.get(r, 0) + 1
        last_closed_bar = (now_ms // self.bar_ms - 1) * self.bar_ms
        decision = {
            "cycle_id": f"CY-{now_ms // self.bar_ms}-{(artifact or {}).get('artifact_id', 'NOART')[:8]}",
            "cycle_key": cycle_key or {
                "timeframe": self.bar_ms,
                "last_closed_bar_time": last_closed_bar,
                "strategy_hash": (artifact or {}).get("strategy_hash"),
                "artifact_hash": (artifact or {}).get("artifact_id"),
                "protocol_hash": self.protocol_hash,
                "data_manifest_hash": (artifact or {}).get(
                    "data_manifest_hash")},
            "decision_time": decision_time,
            "last_closed_bar_time": last_closed_bar,
            "timeframe": self.timeframe_note,
            "regime": regime or {"labels": [], "confidence": 0.0,
                                 "insufficient": ["not_evaluated"]},
            "data_quality": {"universe_n": universe_n,
                             "eligible_n": len(eligible or {}),
                             "gate_rejected_n": len(gate_rejections or {})},
            "counts": {"universe": universe_n,
                       "eligible": len(eligible or {}),
                       "deep_analyzed": len(selected or []),
                       "rejected": len(gate_rejections or {})},
            "rejection_histogram": dict(sorted(
                rejection_histogram.items())),
            "hard_gates": {"STRATEGY_NO_GO": strategy_no_go,
                           "ENTRY_PAUSE": entry_pause,
                           "direction_locks": dir_locks or {}},
            "code_state": {"commit": self.code_commit,
                           "dirty_diff_hash": self.dirty_diff_hash},
            "protocol_hash": self.protocol_hash,
            "artifact_id": (artifact or {}).get("artifact_id"),
            "artifact_status_global": (artifact or {}).get(
                "status_global"),
            "data_manifest_hash": (artifact or {}).get(
                "data_manifest_hash"),
            "cost_label": (artifact or {}).get("cost_label"),
            "candidates": selected or [],
            "near_misses": near_misses,
            "hysteresis": HYSTERESIS,
            "drift": drift or {},
            "error": error,
            "final_decision": final,
        }
        # önceki döngüden fark (yalnız özet alanlar)
        prev = None
        for rec in self.log.read_all():
            prev = rec["decision"]
        if prev is not None:
            decision["diff_from_previous"] = {
                "final_changed": prev.get("final_decision") != final,
                "candidates_changed":
                    prev.get("candidates") != (selected or []),
                "prev_final": prev.get("final_decision")}
        telemetry = {"duration_s": round(time.monotonic() - t_start, 6),
                     "wall_clock_utc": time.strftime(
                         "%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                     "host": os.uname().nodename}
        rec = self.log.append(decision, telemetry)
        return {"final_decision": final,
                "cycle_id": decision["cycle_id"],
                "rejection_codes": decision["rejection_histogram"],
                "near_misses": near_misses, "seq": rec["seq"],
                "payload_hash": rec["payload_hash"]}


def _utc_to_epoch(s: str) -> float:
    return time.mktime(time.strptime(s, "%Y-%m-%dT%H:%M:%SZ")) - \
        time.timezone
