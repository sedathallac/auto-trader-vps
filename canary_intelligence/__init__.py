"""canary_intelligence — GÖREV 12 istatistiksel karar motoru paketi.

İKİ DÖNGÜ (§7.1):
  A) Çevrimdışı araştırma döngüsü (ağır): doğrulama artefaktı üretir.
  B) Çevrimiçi SHADOW karar döngüsü (hafif): artefaktı tüketir; YALNIZ
     {NO_TRADE, SHADOW_CANDIDATE} üretir; EMİR/ENTRY INTENT YOKTUR.

ML/LLM YOKTUR. Ağ YOKTUR. Canlı DB'ye yazma YOKTUR (audit-hook ile
sandbox — production_adapter). Üretim modülleri yalnız ProductionAdapter
arkasında yüklenir.

Modül haritası:
  stats_core        saf-Python istatistik çekirdeği (numpy YOK)
  bootstrap         stationary bootstrap + Politis-White blok uzunluğu
  effn              etkin örneklem (kümelenme/özilinti/korelasyon)
  shrinkage         hiyerarşik ampirik-Bayes shrinkage (coin⊂kovak⊂global)
  multiple_testing  BH/BY FDR, Romano-Wolf, SPA, DSR, PBO/CSCV
  backtest_stats    işlem/portföy metrikleri (maliyet etiketli)
  ruin              yıkım olasılığı (takvim-zaman blok bootstrap)
  eligibility       sert uygunluk kapıları (binary PASS/FAIL)
  regime            nedensel rejim etiketleri (yalnız SHADOW)
  portfolio         beta/korelasyon/kapasite kontrolleri
  drift             PSI/KS kayma izleme
  artifact          doğrulama artefaktı şeması (sürümlü, hash'li)
  decision_log      kanonik JSON + append-only hash zinciri
  decision_loop     SHADOW karar döngüsü (durum makinesi, idempotency)
  production_adapter sandbox'lı üretim modülü yükleyici (PARITY guard)
  outcome_resolver  gölge sonuç çözümleyici (brain_shadow yeniden kullanım)
  walkforward       nested walk-forward seçim prosedürü (purge/embargo)
  pipeline          çevrimdışı döngü orkestrasyonu → artefakt
"""
__version__ = "1.0.0-task12"
