# CANARY V2 — PROVENANCE FIX REPORT (2026-12-26)

**Önceki bulgu:** Karar anındaki REST kline sürümü saklanmıyordu; yalnız audit özeti (direction/bar ts/quality) vardı; recorder (4h) ile canlı karar arasında doğrudan FK yok.

## Değiştirilen dosyalar
- **Yeni:** `canary_decision_provenance.py` — `canonical_bars_hash(rows, interval_ms)` (kanonik o/h/l/c/qv + bar open_ts SHA256), `build_provenance(...)` (decision_id, cycle_id, symbol, timeframe, bar_open_ts, bar_close_ts, market_data_source, retrieval_ts, data_freshness_ms, source_hash, missing, manifest_version, strategy_version, feature_snapshot_ref), `manifest_version_of(path)`.
- **`canary_tf_provider.py`:** her TF kanıt sözlüğüne `provenance` alanı eklendi (source_hash, retrieval_ts, market_data_source, manifest_version, strategy_version). Karar mantığı/davranışı **değişmedi** (ek alan; mevcut alanlar korunur).
- `TfEvidenceProvider.__init__` manifest version ve `CANARY_STRATEGY_VERSION` (varsayılan `hyp031-v2`) okur.

## Timeframe kararı
- Karar motoru: legacy arm 5TF (5m/15m/1h/4h/1d), HYP-031 arm yalnız 4h (`_tf_gate_required()` arm guard).
- 5m/15m/1h/1d için körlemesine recorder eklenmedi (disk maliyeti 5m ~150k satır/gün/520 sembol). Onun yerine karar anındaki kline serisinin **source_hash + retrieval_ts** özeti evidence içinde kalıcılaşır; tam seri gerekirse hash ile doğrulanabilir.
- Recorder runtime/API bütçesi değiştirilmedi.

## Testler
`tests/test_decision_provenance_20261226.py::TestProvenanceHash` — 3 PASS (hash deterministik/duyarlı, build alanları, missing bayrağı). Mevcut TF testleri: `test_tf_provider_20261210.py`, `test_five_tf_unanimous_gate_20261214.py` — 55 PASS.

## Kalan risk
- 5m/15m/1h tam bar serisi hâlâ saklanmıyor (yalnız hash). Tam replay için recorder'a eklenmesi ayrı karar.
- **Etiket:** VERIFIED_FIXED (provenance alanları + hash), PARTIAL (tam kline serisi saklanmıyor).
