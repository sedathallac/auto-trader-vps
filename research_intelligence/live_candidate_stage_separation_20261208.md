# CANLI ADAY ZİNCİRİ AŞAMA AYRIMI — Talimat F §1

- **Yetki:** TALİMAT F §1 (2026-12-08) — "H1 flip sinyalini canlı strateji
  olarak kabul etme; canlı zincirin devam-bazlı giriş semantiğini araştırma
  adapter/replay ile ayrı olarak temsil et"
- **Tarih:** 2026-12-08 (UTC)
- **Ortam:** worktree `canary-pointintime-20261206`, dal
  `release/canary-live-readiness-20261207`
- **Sınıflandırma: VERIFIED** (kaynak satır referanslarıyla izlendi;
  `canary_live.py` DEĞİŞTİRİLMEDİ)

## 0. Temel ilke

Canlı strateji = **devam-bazlı aday üretimi**: momentum işareti sürdüğü
HER 4h karar barında sembol yeniden değerlendirilir ve aday ÜRETEBİLİR.
H1 flip (işaret değişimi) yalnız olası episode'ların başlangıç
anlarından biridir — Talimat E §2.1 ölçümü bunu doğruladı: 31.857
flip'in flip barında yalnız 1'i aday çıkar; zincirin 43.628 aday kaydı
devam-bazlıdır. H1 flip sinyali canlı strateji olarak KABUL EDİLMEZ.

## 1. Sekiz aşamanın kaynak eşlemesi

Üretim kodundan okunan zorunlu sıra (her aşama RED ise sonrakiler
NOT_REACHED; ret nedenleri kayda geçer — bilgi gizleme yok):

| # | Aşama | Üretim kaynağı | Ret kodları |
|---|---|---|---|
| 1 | **Ham aday değerlendirmesi** — evren üyeliği, veri tazeliği/geçerliliği, warmup, nötr momentum | `canary_brain.py:567-572` (`warm`, `quality is None`, `mom == 0`); `gate_market_data` `canary_brain.py:410-484` (eksik/NaN fiyat, yaş, zaman geçerliliği) | BR_NOT_IN_UNIVERSE, BR_STALE_MARKET_DATA, BR_INSUFFICIENT_HISTORY, BR_NEUTRAL_MOMENTUM |
| 2 | **Momentum/kalite puanı** — quality_score ≥ theta; ters yön momentumu ayrı kodla görünür | `canary_brain.py:574-580` | BR_QUALITY_BELOW_THRESHOLD (score/momentum_opposite) |
| 3 | **Likidite kapısı** — 24s qv eşiği (üretim) / donmuş point-in-time ≤30-gün medyan (araştırma replay) | üretim: `canary_brain.py:481` (BR_ILLIQUID_24H), `:484` (spread); replay: `brain_replay.py` FROZEN 2026-12-06 §4 kuralı — `liquidity_point_in_time` karar anında | BR_ILLIQUID_24H, BR_SPREAD_TOO_WIDE |
| 4 | **Volatilite ve exhaustion kapıları** — K1 \|mom_t\| > TRAIN P95; K2 vol_reg > TRAIN P95 (kalite GEÇSE bile) | `canary_brain.py:578-596` (K1 2026-12-05, K2 2026-12-05; None → ret YOK, fail-closed) | BR_MOMENTUM_EXHAUSTED, BR_VOL_TOO_HIGH |
| 5 | **CostGate** — roundtrip maliyet vs kalibre beklenen edge; net ≤ 0 RED (NaN dahil fail-closed); getiri tabanı bilinmiyorsa üretim YOK | `canary_brain.py:598-615` (`roundtrip_cost_pct`, `net_edge_pct`, Görev 9 §4 tek-düşürme) | BR_COSTS_EXCEED_EXPECTED_EDGE |
| 6 | **Stop/risk uygunluğu** — CROSS risk kapısı (rm.check_order: toplam notional/net kayıp limitleri) + stop sözleşmesi (dinamik sizing stop_pct → positions.stop_risk_usdt → `_place_protection` tek bütçe sözleşmesi) | `canary_live.py:2095+` try_entry docstring (nihai boyut = `_sizing` + `rm.check_order`); `canary_live.py:2938-2950` (koruma bütçesi tek sözleşme); `canary_stop_risk.py` (ST_* fail-closed) | OrderRejected (CROSS risk); koruma: ST_NO_BUDGET vb. |
| 7 | **Pozisyon/slot uygunluğu** — operasyonel kapasite 2 (flock altında nihai), aynı sembol tek pozisyon (QUALITY politikası), flat-doğrulama bekleme, bekleyen giriş, ilk-pozisyon doğrulaması | `canary_live.py:1729-1738` (kapasite erken kontrol), `:1741-1751` (korumasız pozisyon), `:1752-1765` (same-symbol/reversal), `_final_entry_gate` `canary_live.py:2441-2478` (entry-gate flock ALTINDA nihai zorlayıcı) | pozisyon sınırı / SAME_SYMBOL_OPEN / SAME_SYMBOL_FLAT_WAIT / bekleyen giriş |
| 8 | **Nihai aday ve emir uygunluğu** — dedup (brainsig:{decision_id}), 4 durum kapısı (PAUSE/BAĞIMSIZ YETKİ/yön kilidi/HALT — kısa devresiz vektör), `_sizing` borsa filtreleri, INTENT→POST→fill sahiplik kanıtı→koruma yerleştirme | `canary_live.py:2095-2310` (try_entry tam zinciri), `:2302` (`_final_entry_gate`), `_fill_provenance_ok` `:2506+` | DUPLICATE_*, BLOCKED (gate vektörü), ENTRY_AUTH, filtre redleri |

Aşama 1-5 **beyin katmanıdır** (aday ÜRETİMİ); 6-8 **icra katmanıdır**
(aday TÜKETİMİ). Kapasite (7) aday üretiminden AYRIDIR: beyin her
geçer sembolü aday olarak kaydeder; slot kırmızısı ayrı durum olarak
`replay_entry_attempts.reject_reason` içinde yaşar (Talimat F §2
gereği silinmez).

## 2. Araştırma adapter'ında temsil (replay)

`brain_replay.py` ReplayEngine + `canary_research/random_entry/
live_chain_gap_20261207.py` sürücüsü:

| Aşama | Adapter temsili | Üretimden sapma (belgeli) |
|---|---|---|
| 1-5 | **GERÇEK `BrainScanner.evaluate`** — üretim sınıfı doğrudan koşar (icat YOK); funnel alanları aşama sayılarını taşır | likidite: üretim 24s qv → replay donmuş point-in-time 30-gün medyan (2026-12-06 §4 operatör kuralı; kayıtta `liquidity_point_in_time`) |
| 6 | **GERÇEK `RiskManager.submit_order`** ("GERÇEK kapı", `brain_replay.py:962`); stop sözleşmesi SimulationExecution'da (SL tetik mark/close ayrımı, K3) | CROSS risk = gerçek; stop icrası simülasyon (mark verisi yoksa close vekili — k3_partial etiketi) |
| 7 | `_entries` `brain_replay.py:946-954`: same-symbol/flat-wait kapıları üretim semantiğiyle; kapasite `rm.submit_order` içinden | ENTRY_PAUSE / bağımsız yetki / HALT / yön kilidi modellenMEZ (araştırma replay — her zaman açık; üretimde bunlar operatör katmanıdır) |
| 8 | notional cap (öneri ≤ ENTRY_NOTIONAL_CAP), fill = senaryo slippage; emir YOK | borsa emir filtreleri (lot/tick) modellenmez — notional bazlı dolgu (C4 denetimi üretim `_sizing`'i ayrıca doğruladı) |

Aday sıralaması üretim anahtarıyla (`LiveCanary._brain_candidate_order_key`,
`brain_replay.py:916-917`) — sıralama icat edilmedi.

## 3. Doğrulama kanıtları

- Talimat E §2.1 tam koşumu (TC006): huni alanları aşama bazında sayılı
  (`replay_cycle_events.funnel_json`: universe_eligible → liquid →
  history_warm → scored → candidates; `eliminated_by_reason` beyin-öncesi
  elemeler); `prediction_records.rejection_reasons` aşama 1-5 kırmızıları;
  `replay_entry_attempts.reject_reason` aşama 6-7 kırmızıları.
- A/B eşdeğerlik testleri (Görev 11, 27/27) + FastHistoricalMarketData
  semantik-özdeşlik testleri (9/9).
- Bu doküman `canary_live.py`/üretim dosyalarında DEĞİŞİKLİK yapmadan
  yazıldı; tüm satır referansları dal HEAD'inden okundu.

## 4. Sonuç

**§1: VERIFIED.** Canlı aday zinciri 8 aşamaya ayrıldı; her aşamanın
üretim kaynağı ve ret kodları belgelendi; araştırma adapter'ının her
aşamayı nasıl temsil ettiği ve üretimden belgeli sapmaları (likidite
kuralı, operatör katmanı kapıları, simüle stop icrası) listelendi.
H1 flip sinyali canlı strateji olarak KABUL EDİLMEDİ — episode
kurgusu (§2) devam-bazlı aday kayıtları üzerine kurulacak.
