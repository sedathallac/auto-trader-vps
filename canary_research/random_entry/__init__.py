"""canary_research.random_entry — eşleştirilmiş rastgele-giriş benchmark'u.

Talimat 2026-12-06 §6 (AYRI MODÜL). Üretim dosyaları DEĞİŞTİRİLMEZ:
brain_replay.py / canary_brain.py / canary_live.py bu modülce yalnız
İÇE AKTARILIP ÇAĞRILIR. Otomatik sinyal/canlı emir ÜRETMEZ.

Bileşenler:
  matched_pool.MatchedPoolBuilder — karar-barı likidite+sigma havuzu
  schedule.RandomScheduleBuilder   — eşleştirilmiş rastgele aday planı
  schedule.RandomCandidateSource   — BrainDecisionSource arayüzü
  harness.RandomEntryHarness       — tek koşu (ÜRETİM SimulationExecution)
  harness.run_monte_carlo          — N sim (yalnız operatör başlatır)
"""

from canary_research.random_entry.matched_pool import (
    MatchedPoolBuilder, IncrementalLiquidityIndex,
    LIQ_THRESHOLD_USDT)
from canary_research.random_entry.schedule import (
    RandomScheduleBuilder, RandomCandidateSource, load_signal_attempts,
    sigma_quartile, RANDOM_MODEL_VERSION)
from canary_research.random_entry.harness import (
    RandomEntryHarness, RandomEntryConfig, monte_carlo_summary,
    run_monte_carlo)

__all__ = [
    "MatchedPoolBuilder", "IncrementalLiquidityIndex",
    "LIQ_THRESHOLD_USDT", "RandomScheduleBuilder",
    "RandomCandidateSource", "load_signal_attempts", "sigma_quartile",
    "RANDOM_MODEL_VERSION", "RandomEntryHarness", "RandomEntryConfig",
    "monte_carlo_summary", "run_monte_carlo",
]
