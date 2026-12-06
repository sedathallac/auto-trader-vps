"""brain_shadow.py — GÖREV 11 P0-2: Shadow Learning altyapısı (2026-12-02).

GÖLGE TAKİP: seçilen VE reddedilen TÜM beyin adaylarının sanal sinyal
kayıtları + sonuç ölçümü. EMİR YETKİSİ YOKTUR — bu modülde borsa
bağlantısı, emir istemcisi, canary_live veya canary_exchange import'u
BULUNMAZ (test bunu kaynak taramasıyla doğrular). Yalnızca stdlib
(sqlite3/json/hashlib/math) kullanır.

VERİ MODELİ (görev §4):
  shadow_signals — sinyal başına: shadow_id (idempotent kimlik), cycle_id,
    decision_id (ÜRETİM kimliği: canary_brain_adapter.decision_id_for),
    symbol, direction, strategy_version, code_hash, signal_timestamp
    (değerlendirme anı), candle_timestamp (karar barı açılışı),
    feature_snapshot (tam üretim kaydı — momentum/mom_t/trend_confirmation/
    volatility_context/volume_confirmation/sigma_bar/sizing vb.),
    signal_score, expected_return, return_basis, market_regime,
    reference_price, candidate_rank (ÜRETİM sıralama anahtarıyla; 1=en
    iyi), brain_decision, selected, rejection_category, rejection_reason,
    observation_status.
  shadow_outcomes — ufuk başına (4h/24h/7d/30d): reference_price,
    realized_price, direction_signed_return_pct, gross_return_pct,
    commission_est_pct, spread_slippage_est_pct, funding_est_pct,
    net_return_pct, mfe_pct, mae_pct, signal_decay, status
    (PENDING/REALIZED/UNAVAILABLE).

DÜRÜSTLÜK KURALLARI:
  - Üretim kaydında OLMAYAN değer asla UYDURULMAZ → UNKNOWN (NULL).
    (signal_decay: ufuk barında kalite skoru yeniden hesaplanamadığından
    NULL'dur — ölçüm katmanı skor sağlamadıkça.)
  - Tarihsel spread/slippage/funding ölçülmüş DEĞİL → senaryo tahmini
    (etiketli); commission üretim sabitinden tahmin.
  - Gelecek veri geriye-dönük ÖZELLİK olarak KULLANILMAZ: sonuçlar yalnız
    ileriye doğru, ufuk barı kapanınca yazılır (PENDING → REALIZED).
  - Örtüşen ufuklar BAĞIMSIZ DEĞİLDİR — metrics() bunu açıkça raporlar.

RED NEDENİ AYRIŞTIRMASI (görev §4 kategorileri):
  DATA_QUALITY_REJECTED  — veri/pazar kalitesi (stale/likidite/spread/
                           fetch/ısıtma eksik)
  SIGNAL_QUALITY_REJECTED— kalite eşiği/nötr momentum (beyin ret katmanı)
  COST_GATE_REJECTED     — net edge <= 0 (maliyet kapısı)
  POSITION_LIMIT_BLOCKED — yürütme: pozisyon sayısı sınırı (GERÇEK
                           RiskManager.check_order ret metni)
  NOTIONAL_LIMIT_BLOCKED — yürütme: notional sınırı
  RISK_FILTER_REJECTED   — yürütme: HALT/SAFE_EXIT/fail-closed
  DUPLICATE              — aynı kararın ikinci işlenişi
  ENTRY_PAUSE_BLOCKED    — canlı ENTRY_PAUSE (yalnız canlı bağlamda;
                           replay'de ASLA tetiklenmez, kategori mevcut)
  SAME_SYMBOL_BLOCKED    — yürütme: aynı sembol açık/flat-bekleme kapısı

DB AYRIMI: ShadowDB daima KENDİ dosyasına yazar; beyin DB'si yalnız
mode=ro okunur (BrainDecisionSource sözleşmesiyle aynı). Canlı CANARY
DB'sine yazma kodu BU MODÜLDE YOKTUR.
"""
import hashlib
import json
import math
import os
import sqlite3

from canary_brain import TAKER_FEE_PCT, SLIPPAGE_FLOOR_PCT, \
    FUNDING_FLOOR_PER_BAR, DECISION_CANDIDATE
from canary_brain_adapter import decision_id_for, decision_bar_open_ts_for
from canary_brain_runner import BAR_MS

# ---- ufuklar (4h bar cinsinden; 30d = 180 bar) --------------------------------
SHADOW_HORIZONS = {"4h": 1, "24h": 6, "7d": 42, "30d": 180}

# ---- red kategorisi eşlemesi (BR_* → kategori; bilinmeyen → UNKNOWN) --------
_BR_CATEGORY = {
    "BR_STALE_MARKET_DATA": "DATA_QUALITY_REJECTED",
    "BR_DATA_FETCH_ERROR": "DATA_QUALITY_REJECTED",
    "BR_INSUFFICIENT_HISTORY": "DATA_QUALITY_REJECTED",
    "BR_ILLIQUID_24H": "DATA_QUALITY_REJECTED",
    "BR_SPREAD_TOO_WIDE": "DATA_QUALITY_REJECTED",
    "BR_NOT_IN_UNIVERSE": "DATA_QUALITY_REJECTED",
    "BR_NEUTRAL_MOMENTUM": "SIGNAL_QUALITY_REJECTED",
    "BR_QUALITY_BELOW_THRESHOLD": "SIGNAL_QUALITY_REJECTED",
    "BR_MOMENTUM_EXHAUSTED": "SIGNAL_QUALITY_REJECTED",   # K1 2026-12-05
    "BR_VOL_TOO_HIGH": "RISK_FILTER_REJECTED",            # K2 2026-12-05
    "BR_COSTS_EXCEED_EXPECTED_EDGE": "COST_GATE_REJECTED",
    "BR_INTERNAL_ERROR": "RISK_FILTER_REJECTED",
}

# yürütme katmanı ret metinleri (GERÇEK OrderRejected/engel metinleri)
_EXEC_CATEGORY = (
    ("pozisyon sınırı", "POSITION_LIMIT_BLOCKED"),
    ("pozisyon notional", "NOTIONAL_LIMIT_BLOCKED"),
    ("toplam notional", "NOTIONAL_LIMIT_BLOCKED"),
    ("CANARY_RISK_HALTED", "RISK_FILTER_REJECTED"),
    ("SAFE_EXIT", "RISK_FILTER_REJECTED"),
    ("FAIL_CLOSED", "RISK_FILTER_REJECTED"),
    ("SAME_SYMBOL_OPEN", "SAME_SYMBOL_BLOCKED"),
    ("SAME_SYMBOL_FLAT_WAIT", "SAME_SYMBOL_BLOCKED"),
    ("NO_REF_PRICE", "DATA_QUALITY_REJECTED"),
    ("DUPLICATE_BRAIN_DECISION", "DUPLICATE"),
    ("ENTRY_PAUSE", "ENTRY_PAUSE_BLOCKED"),
)


def classify_rejection(reason: str) -> str:
    """Ret metnini ayrıştırılmış kategoriye çevirir. Üretim BR_* kodları
    önek olarak eşlenir; yürütme katmanı metinleri alt dizi olarak.
    Bilinmeyen → 'UNKNOWN' (uydurma YOK)."""
    if not reason:
        return "UNKNOWN"
    for prefix, cat in _BR_CATEGORY.items():
        if reason.startswith(prefix):
            return cat
    for needle, cat in _EXEC_CATEGORY:
        if needle in reason:
            return cat
    return "UNKNOWN"


def shadow_id_for(decision_id: str, strategy_version: str) -> str:
    """Idempotent gölge kimlik: (karar kimliği, strateji sürümü)'den
    deterministik sha256 — aynı karar ikinci kayıt ÜRETEMEZ."""
    payload = json.dumps([str(decision_id), str(strategy_version)],
                         sort_keys=True)
    return "SH" + hashlib.sha256(payload.encode()).hexdigest()[:24]


class ShadowDB:
    """Gölge araştırma belleği — canlı CANARY DB'sinden TAMAMEN AYRI dosya.

    Yazma YALNIZ bu dosyaya; beyin DB'si çağıran tarafından mode=ro
    okunur (bkz. ShadowRecorder)."""

    SCHEMA = """
    CREATE TABLE IF NOT EXISTS shadow_signals (
        shadow_id TEXT PRIMARY KEY,
        decision_id TEXT NOT NULL UNIQUE,
        cycle_id INTEGER NOT NULL,
        symbol TEXT NOT NULL, direction INTEGER NOT NULL,
        strategy_version TEXT, code_hash TEXT,
        signal_timestamp INTEGER, candle_timestamp INTEGER,
        feature_snapshot TEXT,
        signal_score REAL, expected_return REAL, return_basis TEXT,
        market_regime TEXT, reference_price REAL, candidate_rank INTEGER,
        brain_decision TEXT, selected INTEGER, rejection_category TEXT,
        rejection_reason TEXT, observation_status TEXT NOT NULL);
    CREATE INDEX IF NOT EXISTS idx_shadow_sym ON shadow_signals(symbol);
    CREATE INDEX IF NOT EXISTS idx_shadow_candle ON
        shadow_signals(candle_timestamp);
    CREATE TABLE IF NOT EXISTS shadow_outcomes (
        shadow_id TEXT NOT NULL, horizon TEXT NOT NULL,
        status TEXT NOT NULL, target_bar_ts INTEGER,
        reference_price REAL, realized_price REAL,
        direction_signed_return_pct REAL, gross_return_pct REAL,
        commission_est_pct REAL, spread_slippage_est_pct REAL,
        funding_est_pct REAL, net_return_pct REAL,
        mfe_pct REAL, mae_pct REAL, signal_decay REAL,
        PRIMARY KEY(shadow_id, horizon));
    """

    def __init__(self, db_path: str):
        d = os.path.dirname(os.path.abspath(db_path))
        os.makedirs(d, exist_ok=True)
        self.db_path = db_path
        self.db = sqlite3.connect(db_path)
        self.db.executescript(self.SCHEMA)
        self.db.commit()

    def close(self):
        self.db.close()


def _production_rank_key(rec: dict):
    """ÜRETİM aday sıralama anahtarı (canary_live
    LiveCanary._brain_candidate_order_key ile AYNI mantık — üretim
    fonksiyonunun birebir çağrılması için bkz. rank_candidates; bu kopya
    yalnızca canary_live import'unu gölge kayıt yolundan UZAK tutmak
    içindir [emir yetkisi yokluğu garantisi] ve testle eşdeğerliği
    doğrulanır)."""
    exp = rec.get("expected_net_return_pct")
    score = rec.get("signal_score")
    missing = (exp is None) or (score is None)
    return (1 if missing else 0,
            -(exp if isinstance(exp, (int, float)) else 0.0),
            -(score if isinstance(score, (int, float)) else 0.0),
            rec.get("_decision_id", ""))


def rank_candidates(candidate_records) -> dict:
    """CANDIDATE kayıtlarını ÜRETİM anahtarıyla sıralar → {decision_id:
    rank (1=en iyi)}. canary_live import'u gölge modülünde YOKTUR; eşdeğer
    anahtar _production_rank_key (test: üretim anahtarıyla birebir)."""
    recs = []
    for rec in candidate_records:
        r = dict(rec)
        r["_decision_id"] = r.get("decision_id") or ""
        recs.append(r)
    recs.sort(key=_production_rank_key)
    return {r["_decision_id"]: i for i, r in enumerate(recs, start=1)}


class ShadowRecorder:
    """Beyin döngüsünün TÜM kayıtlarını (seçilen + reddedilen) gölge
    DB'sine yazar. Beyin DB'si mode=ro okunur — YAZMA YOK.

    execution_results (opsiyonel): {decision_id: {"selected": bool,
    "reason": str}} — yürütüm katmanının (canlı canary VEYA replay
    simülasyonu) kararları. Sağlanmazsa selected=UNKNOWN (NULL) kalır;
    ASLA varsayım uydurulmaz.
    """

    def __init__(self, shadow_db: ShadowDB, *, strategy_version: str,
                 code_hash: str):
        self.db = shadow_db
        self.strategy_version = strategy_version
        self.code_hash = code_hash

    def record_cycle(self, brain_db_path: str, cycle_id: int,
                     execution_results=None) -> dict:
        """Bir döngünün prediction_records'larını gölge DB'sine işler.
        Idempotent: aynı döngü ikinci kez işlenirse HİÇBİR satır
        değişmez (INSERT OR IGNORE + UNIQUE(decision_id))."""
        execution_results = execution_results or {}
        con = sqlite3.connect(
            f"file:{brain_db_path}?mode=ro", uri=True, timeout=10)
        try:
            rows = con.execute(
                "SELECT symbol, direction, record_json FROM"
                " prediction_records WHERE cycle_id=? ORDER BY symbol,"
                " direction", (int(cycle_id),)).fetchall()
        finally:
            con.close()
        records = []
        for symbol, direction, rj in rows:
            try:
                rec = json.loads(rj)
            except (TypeError, ValueError):
                continue          # bozuk kayıt işlenmez (fail-closed)
            rec["symbol"] = symbol
            rec["direction"] = int(direction)
            records.append(rec)
        # aday sıralaması (yalnız CANDIDATE kayıtları)
        cand = [r for r in records
                if r.get("decision") == DECISION_CANDIDATE]
        for r in cand:
            bar_open = decision_bar_open_ts_for(r.get("ts"))
            r["decision_id"] = decision_id_for(bar_open, r["symbol"],
                                               r["direction"])
        ranks = rank_candidates(cand)
        inserted = 0
        with self.db.db:
            for rec in records:
                bar_open = decision_bar_open_ts_for(rec.get("ts"))
                dec_id = decision_id_for(bar_open, rec["symbol"],
                                         rec["direction"])
                sh_id = shadow_id_for(dec_id, self.strategy_version)
                exec_res = execution_results.get(dec_id)
                if exec_res is not None:
                    selected = 1 if exec_res.get("selected") else 0
                    rej_reason = (None if exec_res.get("selected")
                                  else exec_res.get("reason"))
                    rej_cat = (None if exec_res.get("selected")
                               else classify_rejection(rej_reason))
                else:
                    selected = None        # UNKNOWN — uydurma YOK
                    rej_reason = None
                    rej_cat = None
                if rej_cat is None and rec.get("decision") != \
                        DECISION_CANDIDATE:
                    reasons = rec.get("rejection_reasons") or []
                    rej_reason = reasons[0] if reasons else None
                    rej_cat = classify_rejection(rej_reason) \
                        if rej_reason else "UNKNOWN"
                # rowcount INSERT OR IGNORE'te güvenilir DEĞİL (bazı
                # sqlite3 sürümlerinde -1) — total_changes deltası kullan
                _ch0 = self.db.db.total_changes
                self.db.db.execute(
                    "INSERT OR IGNORE INTO shadow_signals (shadow_id,"
                    " decision_id, cycle_id, symbol, direction,"
                    " strategy_version, code_hash, signal_timestamp,"
                    " candle_timestamp, feature_snapshot, signal_score,"
                    " expected_return, return_basis, market_regime,"
                    " reference_price, candidate_rank, brain_decision,"
                    " selected, rejection_category, rejection_reason,"
                    " observation_status) VALUES (?,?,?,?,?,?,?,?,?,?,?,"
                    "?,?,?,?,?,?,?,?,?,?)",
                    (sh_id, dec_id, int(cycle_id), rec["symbol"],
                     rec["direction"], self.strategy_version,
                     self.code_hash, rec.get("ts"), bar_open,
                     json.dumps(rec, sort_keys=True),
                     rec.get("signal_score"),
                     rec.get("expected_net_return_pct"),
                     rec.get("expected_return_basis"),
                     rec.get("regime"), rec.get("price"),
                     ranks.get(dec_id), rec.get("decision"), selected,
                     rej_cat, rej_reason, "PENDING"))
                inserted += self.db.db.total_changes - _ch0
                # ufuk satırları (PENDING — sonuç ölçümü ileride)
                for hz, bars in SHADOW_HORIZONS.items():
                    self.db.db.execute(
                        "INSERT OR IGNORE INTO shadow_outcomes (shadow_id,"
                        " horizon, status, target_bar_ts) VALUES (?,?,?,?)",
                        (sh_id, hz, "PENDING", bar_open + bars * BAR_MS))
        return {"records_seen": len(records), "inserted": inserted,
                "candidates": len(cand)}

    def mark_duplicates(self, decision_ids):
        """Yürütüm katmanının DUPLICATE bulduğu kararları etiketler
        (idempotent — UPDATE, satır yoksa etkisiz)."""
        with self.db.db:
            for dec_id in decision_ids:
                self.db.db.execute(
                    "UPDATE shadow_signals SET selected=0,"
                    " rejection_category='DUPLICATE',"
                    " rejection_reason='DUPLICATE_BRAIN_DECISION' WHERE"
                    " decision_id=? AND selected IS NULL", (dec_id,))


class OutcomeMeasurer:
    """PENDING sinyallerin ufuk sonuçlarını ölçer — yalnız ufuk barı
    KAPANMIŞSA (gelecek veri geriye özellik OLMAZ; ölçüm ileriye doğru).

    price_at(symbol, bar_open_ts) → close | None  (çağıran sağlar;
    replay bağlamında HistoricalMarketData.close_asof, canlı bağlamda
    ileride collector okuyucusu)."""

    def __init__(self, shadow_db: ShadowDB, *, price_at,
                 last_bar_ts_fn):
        self.db = shadow_db
        self.price_at = price_at
        self.last_bar_ts_fn = last_bar_ts_fn   # en son KAPANMIŞ bar açılışı

    def update(self) -> dict:
        """Veri kapsamındaki tüm PENDING ufukları ölç. Ufuk barı veride
        YOKSA (delist/kesinti) UNAVAILABLE — veri UYDURULMAZ."""
        rows = self.db.db.execute(
            "SELECT s.shadow_id, s.symbol, s.direction,"
            " s.candle_timestamp, s.reference_price, o.horizon,"
            " o.target_bar_ts FROM shadow_signals s JOIN shadow_outcomes o"
            " ON s.shadow_id=o.shadow_id WHERE o.status='PENDING'"
        ).fetchall()
        last_bar = self.last_bar_ts_fn()
        realized = unavailable = 0
        with self.db.db:
            for (sh_id, sym, direction, candle_ts, ref_px, hz,
                 target_ts) in rows:
                if target_ts > last_bar:
                    continue                      # ufuk henüz gelmedi
                if ref_px is None or ref_px <= 0:
                    self._mark(sh_id, hz, "UNAVAILABLE")
                    unavailable += 1
                    continue
                exit_px = self.price_at(sym, target_ts)
                entry_ok = self.price_at(sym, candle_ts)
                if exit_px is None or entry_ok is None or \
                        not (exit_px > 0):
                    self._mark(sh_id, hz, "UNAVAILABLE")
                    unavailable += 1
                    continue
                bars = SHADOW_HORIZONS[hz]
                signed = direction * (exit_px / ref_px - 1.0) * 100.0
                gross = signed
                comm = 2.0 * TAKER_FEE_PCT
                slip = 2.0 * SLIPPAGE_FLOOR_PCT
                fund = FUNDING_FLOOR_PER_BAR * bars
                net = gross - comm - slip - fund
                # MFE/MAE: sinyal barı SONRASI .. ufuk barı (close-only)
                mfe = mae = None
                path = []
                ts = candle_ts + BAR_MS
                while ts <= target_ts:
                    c = self.price_at(sym, ts)
                    if c is not None:
                        path.append(c)
                    ts += BAR_MS
                if path:
                    rets = [direction * (c / ref_px - 1.0) * 100.0
                            for c in path]
                    mfe, mae = round(max(rets), 6), round(min(rets), 6)
                self.db.db.execute(
                    "UPDATE shadow_outcomes SET status='REALIZED',"
                    " reference_price=?, realized_price=?,"
                    " direction_signed_return_pct=?, gross_return_pct=?,"
                    " commission_est_pct=?, spread_slippage_est_pct=?,"
                    " funding_est_pct=?, net_return_pct=?, mfe_pct=?,"
                    " mae_pct=?, signal_decay=? WHERE shadow_id=? AND"
                    " horizon=?",
                    (ref_px, exit_px, round(signed, 8), round(gross, 8),
                     comm, slip, round(fund, 8), round(net, 8), mfe, mae,
                     None, sh_id, hz))     # signal_decay: UNKNOWN (NULL)
                realized += 1
        return {"realized": realized, "unavailable": unavailable,
                "still_pending": len(rows) - realized - unavailable}

    def _mark(self, sh_id, hz, status):
        self.db.db.execute(
            "UPDATE shadow_outcomes SET status=? WHERE shadow_id=? AND"
            " horizon=?", (status, sh_id, hz))


# ---- karşılaştırma ölçümleri (görev §4; yetersiz örnek → sonuç YOK) ---------

def _spearman(xs, ys):
    """Spearman rank korelasyonu (bağımlılık YOK; saf Python)."""
    if len(xs) != len(ys) or len(xs) < 2:
        return None

    def ranks(v):
        order = sorted(range(len(v)), key=lambda i: v[i])
        r = [0.0] * len(v)
        i = 0
        while i < len(order):
            j = i
            while j + 1 < len(order) and v[order[j + 1]] == v[order[i]]:
                j += 1
            avg = (i + j) / 2.0 + 1.0
            for k in range(i, j + 1):
                r[order[k]] = avg
            i = j + 1
        return r
    rx, ry = ranks(xs), ranks(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    cov = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    vx = sum((a - mx) ** 2 for a in rx)
    vy = sum((b - my) ** 2 for b in ry)
    if vx <= 0 or vy <= 0:
        return None
    return cov / math.sqrt(vx * vy)


def shadow_metrics(shadow_db: ShadowDB, horizon: str,
                   *, min_samples: int = 30) -> dict:
    """Seçilen+reddedilen sinyallerin karşılaştırma ölçümleri.

    YETERSİZ ÖRNEK → metrikler None + 'insufficient_samples': True
    (görev kuralı: yetersiz örneklemle SONUÇ/GO ÜRETİLMEZ).
    Örtüşen ufuklar bağımsız DEĞİLDİR — overlap bayrağıyla raporlanır.
    """
    db = shadow_db.db
    rows = db.execute(
        "SELECT s.symbol, s.direction, s.candle_timestamp,"
        " s.signal_score, s.expected_return, s.candidate_rank, s.selected,"
        " s.market_regime, s.brain_decision, o.net_return_pct,"
        " o.mfe_pct, o.mae_pct, o.direction_signed_return_pct FROM"
        " shadow_signals s JOIN shadow_outcomes o ON s.shadow_id="
        " o.shadow_id WHERE o.horizon=? AND o.status='REALIZED'",
        (horizon,)).fetchall()
    out = {"horizon": horizon, "n_realized": len(rows),
           "insufficient_samples": len(rows) < min_samples,
           "min_samples": min_samples,
           "overlap_warning": "örtüşen ufuklar bağımsız DEĞİL — aynı "
                              "sembolün kısa ufukları uzun ufukların "
                              "alt kümeleridir",
           "cost_basis": "senaryo (komisyon 2×0,05 + slippage 2×0,03 + "
                         "funding tabanı/bar) — ölçülmüş DEĞİL",
           "cost_per_signal_pct": {
               "commission_est": round(2.0 * TAKER_FEE_PCT, 6),
               "spread_slippage_est": round(2.0 * SLIPPAGE_FLOOR_PCT, 6),
               "funding_est": round(
                   FUNDING_FLOOR_PER_BAR * SHADOW_HORIZONS[horizon], 6)},
           "measured_costs": None,
           # Görev 11.1 düzeltmesi A — yön-çifti AYNASI dürüst raporlanır:
           # gölge, her sembol-barda İKİ yönü (LONG + SHORT karşıolgusal)
           # kaydeder; bunlar bağımsız strateji İŞLEMİ DEĞİLDİR.
           "independence": {
               "n_signals": len(rows),
               "n_unique_symbol_bars": len({(r[0], r[2])
                                            for r in rows}),
               "n_symbols": len({r[0] for r in rows}),
               "note": "karşıolgusal yön-çiftleri bağımsız işlem gibi "
                       "SAYILMAZ; etkin bağımsız birim ≈ sembol-bar "
                       "(örtüşen pencereler nedeniyle daha da az)"},
           "pooled_metrics_note": "tüm-sinyal (pooled) net/MFE/MAE "
                                  "ortalamaları yön-çifti aynasıdır: "
                                  "LONG ve SHORT aynı sembol-barda "
                                  "birbirini iptal eder (net ≈ −maliyet "
                                  "mekanik); anlamlı değer yön-bazlı "
                                  "'long'/'short' kırılımlarıdır"}
    # yön-çifti ayna kimliği doğrulaması: tam çiftlerde
    # net(LONG) + net(SHORT) = −2 × (sinyal başı senaryo maliyeti)
    pairs = {}
    for r in rows:
        if r[9] is not None:
            pairs.setdefault((r[0], r[2]), {})[r[1]] = r[9]
    complete = [v for v in pairs.values() if 1 in v and -1 in v]
    per_cost = (2.0 * TAKER_FEE_PCT + 2.0 * SLIPPAGE_FLOOR_PCT
                + FUNDING_FLOOR_PER_BAR * SHADOW_HORIZONS[horizon])
    if complete:
        pair_sums = [v[1] + v[-1] for v in complete]
        mean_sum = sum(pair_sums) / len(pair_sums)
        out["mirror_pair_check"] = {
            "complete_pairs": len(complete),
            "mean_net_long_plus_net_short": round(mean_sum, 8),
            "expected_mechanical_value": round(-2.0 * per_cost, 8),
            "verified": abs(mean_sum - (-2.0 * per_cost)) < 1e-6,
            "note": "kimlik: tam çiftte brüt getiriler iptal olur, yalnız "
                    "maliyetler kalır — pooled net'in 'performans' DEĞİL "
                    "mekanik artefakt olduğunun kanıtı"}
    else:
        out["mirror_pair_check"] = {"complete_pairs": 0, "verified": None}
    if len(rows) < min_samples:
        return out
    nets = [r[9] for r in rows if r[9] is not None]
    sel = [r for r in rows if r[6] == 1]
    sel_nets = [r[9] for r in sel if r[9] is not None]
    rej = [r for r in rows if r[6] == 0]
    rej_nets = [r[9] for r in rej if r[9] is not None]
    wins = [n for n in nets if n > 0]
    losses = [n for n in nets if n < 0]
    # drawdown: zaman sıralı kümülatif net (seçilen sinyaller)
    cum, dd, peak = 0.0, 0.0, 0.0
    for r in sorted(sel, key=lambda r: (r[2], r[0])):
        if r[9] is None:
            continue
        cum += r[9]
        peak = max(peak, cum)
        dd = min(dd, cum - peak)
    # rank IC / Spearman: adaylar arasında skor↔realize net (döngü içi)
    ics = []
    per_cycle = {}
    for r in rows:
        if r[5] is not None and r[9] is not None:
            per_cycle.setdefault(r[2], []).append(r)
    for cyc, rs in per_cycle.items():
        if len(rs) < 3:
            continue
        ic = _spearman([-(x[5]) for x in rs], [x[9] for x in rs])
        if ic is not None:
            ics.append(ic)
    # kalibrasyon hatası: beklenen − realize (CANDIDATE'lar)
    cal_err = None
    cal_rows = [(r[4], r[9]) for r in rows
                if r[4] is not None and r[9] is not None
                and r[8] == DECISION_CANDIDATE]
    if cal_rows:
        cal_err = round(sum(e - n for e, n in cal_rows) / len(cal_rows), 6)
    # LONG/SHORT ve rejim kırılımları — MFE/MAE de kırılımda verilir:
    # gölge her sembolün İKİ yönünü de kaydeder, bu yüzden tüm-sinyal
    # ortalamasında MFE/MAE yön-çiftlerinde iptal olur (≈0) — anlamlı
    # değer yön-bazlıdır.
    def _split(pred):
        sub = [r for r in rows if r[9] is not None and pred(r)]
        if not sub:
            return {"n": 0}
        mfes = [r[10] for r in sub if r[10] is not None]
        maes = [r[11] for r in sub if r[11] is not None]
        return {"n": len(sub),
                "mean_net_pct": round(sum(r[9] for r in sub) / len(sub), 6),
                "mean_mfe_pct": round(sum(mfes) / len(mfes), 6) if mfes
                else None,
                "mean_mae_pct": round(sum(maes) / len(maes), 6) if maes
                else None}
    out.update({
        "net_expectancy_pct": round(sum(nets) / len(nets), 6)
        if nets else None,
        "selected_net_expectancy_pct":
            round(sum(sel_nets) / len(sel_nets), 6) if sel_nets else None,
        "rejected_net_expectancy_pct":
            round(sum(rej_nets) / len(rej_nets), 6) if rej_nets else None,
        "n_selected": len(sel_nets), "n_rejected": len(rej_nets),
        "profit_factor": round(sum(wins) / abs(sum(losses)), 6)
        if losses and sum(losses) != 0 else
        (None if not wins else float("inf")),
        "hit_rate": round(len(wins) / len(nets), 6) if nets else None,
        "max_drawdown_pct_points": round(dd, 6),
        "mean_mfe_pct": round(sum(r[10] for r in rows
                                  if r[10] is not None) /
                              max(1, sum(1 for r in rows if r[10] is not
                                         None)), 6),
        "mean_mae_pct": round(sum(r[11] for r in rows
                                  if r[11] is not None) /
                              max(1, sum(1 for r in rows if r[11] is not
                                         None)), 6),
        "rank_ic_mean": round(sum(ics) / len(ics), 6) if ics else None,
        "rank_ic_cycles": len(ics),
        "calibration_error_pct": cal_err,
        "long": _split(lambda r: r[1] > 0),
        "short": _split(lambda r: r[1] < 0),
        "regimes": {reg: _split(lambda r, reg=reg: r[7] == reg)
                    for reg in sorted({r[7] or "UNKNOWN" for r in rows})},
    })
    return out


# ---- ufuk mutabakatı (Görev 11.1 düzeltmesi C) --------------------------------

def outcome_accounting(shadow_db: ShadowDB) -> dict:
    """Gölge DB ufuk kayıtlarının TAM sayım mutabakatı.

    Beklenen değişmez: her sinyal için ufuk başına TAM OLARAK bir sonuç
    satırı → toplam satır = sinyal sayısı × ufuk sayısı (ör. 13.556 sinyal
    × 4 ufuk = 54.224). Ölçüm passları arasında GEÇİCİ PENDING'ler normaldir
    (ufuk barı henüz kapanmamıştır); REALIZED+UNAVAILABLE+PENDING toplamı
    daima değişmeze eşit olmalıdır. Eksik/fazla satır = kayıt kaybı veya
    çift yazım → accounting_complete=False.
    """
    db = shadow_db.db
    n_signals = db.execute(
        "SELECT COUNT(*) FROM shadow_signals").fetchone()[0]
    per_horizon = {}
    for hz in SHADOW_HORIZONS:
        counts = dict(db.execute(
            "SELECT status, COUNT(*) FROM shadow_outcomes WHERE horizon=?"
            " GROUP BY status", (hz,)).fetchall())
        counts["total"] = sum(counts.values())
        counts["expected"] = n_signals
        counts["complete"] = counts["total"] == n_signals
        per_horizon[hz] = counts
    total_rows = db.execute(
        "SELECT COUNT(*) FROM shadow_outcomes").fetchone()[0]
    expected_rows = n_signals * len(SHADOW_HORIZONS)
    return {
        "n_signals": n_signals,
        "horizons": sorted(SHADOW_HORIZONS),
        "expected_outcome_rows": expected_rows,
        "actual_outcome_rows": total_rows,
        "accounting_complete": total_rows == expected_rows,
        "per_horizon": per_horizon,
        "note": "REALIZED sayıları ölçüm passlarıyla KÜMÜLATİF birikir; "
                "tek bir pass'ın realized sayısı TOPLAM DEĞİLDİR "
                "(Görev 11.1: 24.800 + 29.424 = 54.224)",
    }


# ---- bağımsız yeniden hesaplama (Görev 11.1 düzeltmesi D) ---------------------

def audit_recompute(shadow_db: ShadowDB, price_at, *, tolerance: float = 1e-6,
                    max_rows=None) -> dict:
    """REALIZED ufuk sonuçlarını ham fiyat yolundan BAĞIMSIZ yeniden
    hesaplar ve kayıtlı değerlerle karşılaştırır (denetim aracı).

    price_at(symbol, bar_open_ts) → close | None — ölçümün kullandığı
    fonksiyonla AYNI veri kaynağı verilmelidir (bağımsız hesap, bağımsız
    VERİ DEMEK DEĞİLDİR; veri kaynağı aynıdır, formül yolu bağımsızdır).
    Sonuç: satır bazlı uyuşmazlık listesi + özet. Uyuşmazlık = kayıtlı
    değer ile yeniden hesaplanan değer tolerance üstünde farklı.
    Fiyat yolu artık okunamıyorsa satır DENETLENEMEZ olarak işaretlenir
    (uydurma YOK)."""
    db = shadow_db.db
    rows = db.execute(
        "SELECT s.shadow_id, s.symbol, s.direction, s.candle_timestamp,"
        " s.reference_price, o.horizon, o.target_bar_ts,"
        " o.direction_signed_return_pct, o.gross_return_pct,"
        " o.net_return_pct, o.mfe_pct, o.mae_pct FROM shadow_signals s"
        " JOIN shadow_outcomes o ON s.shadow_id=o.shadow_id"
        " WHERE o.status='REALIZED'").fetchall()
    if max_rows is not None:
        rows = rows[:int(max_rows)]
    mismatches = []
    checked = 0
    unverifiable = 0
    for (sh_id, sym, direction, candle_ts, ref_px, hz, target_ts,
         signed_st, gross_st, net_st, mfe_st, mae_st) in rows:
        exit_px = price_at(sym, target_ts)
        entry_ok = price_at(sym, candle_ts)
        if exit_px is None or entry_ok is None or ref_px is None \
                or not (ref_px > 0) or not (exit_px > 0):
            unverifiable += 1
            mismatches.append({"shadow_id": sh_id, "horizon": hz,
                               "field": "PRICE_PATH", "stored": None,
                               "recomputed": None,
                               "note": "fiyat yolu okunamıyor — "
                                       "DENETLENEMEZ"})
            continue
        checked += 1
        bars = SHADOW_HORIZONS[hz]
        signed = direction * (exit_px / ref_px - 1.0) * 100.0
        comm = 2.0 * TAKER_FEE_PCT
        slip = 2.0 * SLIPPAGE_FLOOR_PCT
        fund = FUNDING_FLOOR_PER_BAR * bars
        net = signed - comm - slip - fund
        path = []
        ts = candle_ts + BAR_MS
        while ts <= target_ts:
            c = price_at(sym, ts)
            if c is not None:
                path.append(c)
            ts += BAR_MS
        rets = [direction * (c / ref_px - 1.0) * 100.0 for c in path]
        mfe = round(max(rets), 6) if rets else None
        mae = round(min(rets), 6) if rets else None
        for field, stored, recomputed in (
                ("direction_signed_return_pct", signed_st,
                 round(signed, 8)),
                ("gross_return_pct", gross_st, round(signed, 8)),
                ("net_return_pct", net_st, round(net, 8)),
                ("mfe_pct", mfe_st, mfe), ("mae_pct", mae_st, mae)):
            if stored is None or recomputed is None:
                if stored != recomputed:
                    mismatches.append({"shadow_id": sh_id, "horizon": hz,
                                       "field": field, "stored": stored,
                                       "recomputed": recomputed})
                continue
            if abs(stored - recomputed) > tolerance:
                mismatches.append({"shadow_id": sh_id, "horizon": hz,
                                   "field": field, "stored": stored,
                                   "recomputed": recomputed})
    return {"rows_examined": len(rows), "recomputed": checked,
            "unverifiable": unverifiable, "mismatch_count": len(
                [m for m in mismatches if m["field"] != "PRICE_PATH"]),
            "mismatches": mismatches,
            "clean": not any(m["field"] != "PRICE_PATH"
                             for m in mismatches)}
