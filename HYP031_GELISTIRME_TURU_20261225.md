# HYP-031 GELİŞTİRME TURU — AÇIK KUSURLAR, HATALAR, KANIT (2026-12-25)

**Görev:** kaptan denetimi (14:10Z) — F1–F11. **Yöntem:** salt-okunur teşhis
(VPS: `mode=ro` DB okumaları + public GET kline; canlıda emir/restart/DB yazımı YOK).
**Kural:** prereg (`canary_hyp031.py` sabitleri + kilitli JSON) DEĞİŞTİRİLMEDİ;
legacy arm davranışı DEĞİŞMEDİ; yeni eşik icat edilmedi.
**Canlıya alma:** YAPILMADI — bu turun kodu feature branch'tedir, operatör onayı bekler.

Etiketler: **DOĞRULANDI** / **KISMEN** / **KANIT YOK** · her düzeltme RED→GREEN.

---

## 0. BULGU TABLOSU

| # | Bulgu | Kanıt (yeniden üretildi) | Durum | Etiket |
|---|---|---|---|---|
| **F1** | Stop ölçeklemesi/%50 tavan: 40/210 aday tavanlı; tavanlı grupta EV negatif | cycle 174 (aşağıda §1) | Analiz + öneri; **kod değişikliği ERTELENDİ** (operatör kararı) | DOĞRULANDI |
| **F2** | Bütçe aşımı `pos=5.26` iddiası | **Bug DEĞİL**: `risk_allowed=min(...,MAX_POSITION_NET_LOSS)` kırpar; testle kanıt | Kanıt testi (F2a) | DOĞRULANDI (bug yok) |
| **F2b** | 210 CANDIDATE, sizing %100 `SR_NO_RISK_BUDGET` (yanıltıcı kayıt) | cycle 174: 205 `pos=5.00 total=0.00`, 2 `pos=0.00` (RIVER+VVV kendi pozisyonları), 1 `4.75` (NEAR), 1 `4.69` (ONDO), 1 `5.26` (PENGU kârlı kapanmış short) | **DÜZELTİLDİ** (REJECTED + kalıcı neden) | DOĞRULANDI |
| **F2d** | Simetri filtresi brain kaydında görünmüyor | Simetri canary_live'da (1140 `HYP031_DIRECTION_SYMMETRY_SKIP` logu); brain'de 110 long yine CANDIDATE | **DÜZELTİLDİ** (brain kaydı: `HYP031_DIRECTION_OCCUPIED`; funnel `held_directions`/`direction_blocked`) | DOĞRULANDI |
| **F3** | Notional 6–25 USDT, anlamlı boyut değil | §3 tablosu (risk 5/10/20/50) | Tablo + seçenek; **uygulama YOK** (operatör) | DOĞRULANDI |
| **F4** | `SIGNAL_PRICE_DEVIATION_MAX=0.02` HYP-031'de en iyi adayı kalıcı tüketiyor | cycle 166: HOME %3.20 → `BRAIN_SIGNAL_STALE`; sabit legacy 4h bar kapanış kapısı (`canary_live.py:202`) | **DÜZELTİLDİ** (arm'de bilgilendirici; legacy birebir) | DOĞRULANDI |
| **F5** | Spread/maliyet dağılımı + funding uçları | §5: spread med %0.040/max %0.099; maliyet med 37 bps, **max 1299 bps** (SUPERUSDT funding −0.61%/8h) | Sayısal rapor + **yeni bulgu F5b** (maliyet-vs-kenar kapısı yok); kod YOK | DOĞRULANDI |
| **F6** | 168h tutma + hafta rotasyonu testleri | 3 yeni test + mevcut H9/H10 testleri | **TESTLER EKLENDİ** (canlı 31-12/29-12'de doğrulanacak) | DOĞRULANDI (test) |
| **F7** | Canlı 37 bps vs prereg 20 bps tabanı | `forward_eval_hyp031.py` FEE=20.0; kayıt `expected_transaction_costs_pct` canlı değeri taşır | Doküman (bu rapor §7) | DOĞRULANDI |
| **F8** | `sizing` alanları boş; monitoring satırı yok | cycle 174: `sizing={ok:false,reasons:[...]}` | **DÜZELTİLDİ** (`would_be_*` + monitör `brain:hyp031` satırı) | DOĞRULANDI |
| **F9** | 2573 vs 2646 test sayısı | §9: g11 run'ı **129 takipsiz** `test_market_data_recorder_*.py` içeriyordu (izlenen ağaçta 2517 passed); izlenen ağaçta −test YOK | Açıklandı; silinen/atlanan 0 | DOĞRULANDI |
| **F10** | `max_stop_pct`/`min_notional` sınır davranışları | 5 yeni sınır testi (risk ≤5, stop fiyatı >0, tavan+taban birlikte) | **TESTLER EKLENDİ** | DOĞRULANDI |
| **F11** | K1–K4 sonrası beklenen etki (offline replay) | §11: yeni kurallar SKYAI LONG + ZETA SHORT seçerdi (24-12→25-12: −11.2% / −2.6%) | Offline replay (projeksiyon, kanıt değil) | KISMEN |

---

## 1. F1 — STOP ÖLÇEKLEMESİ / %50 TAVANI (P0, analiz)

**Kanıt kaynağı:** `brain.db` cycle 174 (256 kayıt, 210 aday) + `tools/hyp031_stop_analysis_20261225.py`
(salt-okunur; Brownian sıfır-drift bariyer teması: P = 2·(1−Φ(stop/σ_hafta)),
σ_hafta = σ_4h·√42; notional risk 5/pf≈0.9 tabanlı, koruma mesafesi = 5/notional).

**Dağılım (210 aday):** stop min %6.0 · medyan **%32.5** · max %50.0;
**>%30: 122 aday**; **=%50 tavan: 40 aday (%19)**; çiğ stop (tavansız) medyan %68.6, max %151.2.
En iyi 5 LONG (|z| sırası): SKYAI z=+21.77 σ4h=10.15% çiğ stop **131.5%** → 50.0%,
notional 9.00$, koruma mesafesi 55.6%, P(temas) **44.7%**; HOME 35.0%, CLO 20.5%,
AT 38.6%, NOT 22.9% (hepsi tavanlı).

| Grup | n | σ4h med | stop med | notional med | P(temas) ort | brüt/hf | bariyer maliyeti/hf | **EV/hf** |
|---|---|---|---|---|---|---|---|---|
| TÜM | 210 | 2.51% | 32.5% | 13.83$ | 7.4% | 0.241$ | 0.368$ | **−0.126$** |
| tavansız (raw≤50) | 170 | 2.30% | 29.8% | 15.12$ | 4.6% | 0.263$ | 0.228$ | **+0.036$** |
| **tavanlı (raw>50)** | **40** | **5.29%** | **50.0%** | **9.00$** | **19.2%** | 0.148$ | 0.962$ | **−0.814$** |

**Yorum (kanıta dayalı):**
- Stop **dekoratif değil**: FIXED koruma bütçesi 5 USDT ve `SAFE_EXIT` −5 USDT
  nedeniyle fiili bariyer = min(stop, 5/notional) ≈ stop/pf — bu yüzden bariyer
  gerçekten tetiklenir. Sorun tavanın "etkisizleştirmesi" değil, **tavanlı
  (yüksek-vol) adaylarda bariyerin 2σ_hafta'nın altına inmesi** (SKYAI: 0.8σ → %45).
- Tavansız adaylarda stop = 12.96σ_4h = 2σ_hafta → P=4.6% (σ'dan bağımsız sabit
  oran) → EV ≈ +0.04$/hf (≈sıfır; 164 bps kenar 5 USDT bütçede ölçekçe küçük).
- **İyi haber:** top-|z| adaylar yüksek-vol → tavanlı → en kötü EV'li grupta.
  Tek istisna değil genel desen: |z| büyükçe σ büyük (momentum/max faktörleri).
- Skaler etki: **risk R için EV ≈ R·(0.0164/stop − P(temas))** → tavansız +0.005·R/hf;
  tavanlı −0.157·R/hf (risk artırımı tavanlı grupta EV'yi DAHA KÖTÜ yapar).

**Öneri (uygulanmadı — operatör kararı, P0-1 yalnız analiz):**
(i) **Tavanlı adayı reddet** (en tutarlı): `12.96×σ_4h > MAX_STOP_PCT` →
`HYP031_STOP_CAPPED` nedeniyle REJECTED. Eşik ICAT değil: mevcut `MAX_STOP_PCT`'in
türevi (σ_4h > %3.86). Sonuç: strateji yalnız 2σ_hafta stop'u bütçeye sığan
adaylarla işlem yapar; top-|z| yüksek-vol adaylar elenir (prereg'ten sapma →
`results/operator_waiver_*.json`).
(ii) Alternatif: tavanı %80'e çıkarmak (koruma fiyatı >0 sınırı 5/6.25) — SKYAI
P(temas) 44.7%→~22%, yine EV negatif; tek başına yetmez.
(iii) Stop'u holding çıkışına devretmek (stop'suz) **yasaktır** — borsa stop'u
safety invariant'tır (R3/K1); SAFE_EXIT yine −5'te kapatır → bariyer değişmez.

---

## 2. F2 — BÜTÇE/SIZING/SİMETRİ (P0, kod düzeltildi)

**F2a — `pos=5.26 > 5` iddiası → BUG YOK (DOĞRULANDI):**
- `_size_direction`: `pos_rem = max(0.0, 5 − consumed)` — alt kırpma var.
- `consumed` defterden gelir; kapanmış KÂRLI işlem negatif consumed üretir
  (PENGUUSDT short: −0.26 → `pos=5.26`; NEAR 4.75; ONDO 4.69; RIVER/VVV kendi
  pozisyonları → `pos=0.00` — açık pozisyonun kendi (sembol,yön) bütçesi 5 tüketilmiş).
- Üst sınır `SizingBrain.size`: `risk_allowed = min(pos_rem, total_rem,
  MAX_POSITION_NET_LOSS, MAX_CANARY_NET_LOSS)` → risk **asla 5'i aşmaz**.
  Kanıt testi: `TestF2aBudgetCapProof` (pos_rem 5.26 → risk_allowed = 5.0).
- Kırpma eklenmedi (legacy reason metni değişmesin). **Kanıt: test GREEN.**

**F2b — kayıt dürüstlüğü → DÜZELTİLDİ** (commit `96d75ce`):
- `canary_brain_runner._hyp031_record`: sizing `ok=false` ise `sizing_out["reasons"]`
  `rejection_reasons`'a eklenir → kayıt **REJECTED**; funnel
  `rejection_reason_counts["SR_NO_RISK_BUDGET"]` görünür; `candidates` yalnız
  yürütülebilir adayları sayar; tümü blokluysa `decision=NO_TRADE`.
- RED kanıtı (düzeltme öncesi test koşusu): `test_budget_blocked_records_are_rejected_with_reason`
  FAIL (`candidates` 4 beklenende 210 CANDIDATE). GREEN: 16/16.

**F2c — `pos=0.00`:** RIVERUSDT/VVVUSDT kendi açık LONG pozisyonları (yukarıda).

**F2d — simetri kaydı → DÜZELTİLDİ** (commit `96d75ce`):
- Simetri KATMANI: yürütme kapısı **canary_live** (`_brain_tick`, F2d sonrası da
  son söz orada — döngü-başı okuma bayatlayabilir). Brain artık `_held_sides()`
  ile (canary DB mode=ro) açık yönleri okur; o yöndeki adaylar
  `HYP031_DIRECTION_OCCUPIED` → REJECTED; funnel `hyp031.held_directions` +
  `direction_blocked`. Karşı kanat aday kalır.
- RED: `test_direction_occupied_rejects_that_wing_only` FAIL (LONG'lar CANDIDATE'ti).
  GREEN: LONG'lar REJECTED+neden, SHORT'lar CANDIDATE, funnel alanları ✓.
- Legacy: dokunulmadı (brain runner legacy yolu değişmedi; canary_live simetri
  zaten yalnız `_hyp031_arm` dalında).

---

## 3. F3 — BOYUT SEÇENEKLERİ (P1, uygulama YOK — operatör kararı)

Medyan aday (stop %32.5, σ_4h %2.51 → σ_hafta %16.3, P(temas) %4.6):

| risk$/pozisyon | notional$ | brüt/hafta$ | bariyer EV$ | net EV/hafta$ | not |
|---|---|---|---|---|---|
| 5 (mevcut) | 15.37 | 0.253 | 0.228 | +0.025 | — |
| 10 | 30.74 | 0.505 | 0.455 | +0.050 | `MAX_POSITION_NET_LOSS` 5→10 + toplam 10→20 |
| 20 | 61.47 | 1.011 | 0.910 | +0.100 | aynı + `position_stop_budget` tavanı |
| 50 | 100.00 | 1.644 | 2.276 | −0.632 | **notional tavanı (100) bağlar** → bariyer daralır |

**Uyarılar:** (1) bugün koruma stop bütçesi `position_stop_budget` ile
MAX_POSITION_NET_LOSS=5'e bağlı — risk artırımı bu tavan (ve `rm.check_order`
limitleri, `SAFE_EXIT` eşiği) ile BİRLİKTE değişmelidir; (2) tavanlı/yüksek-vol
grupta risk artırımı EV'yi kötüleştirir (F1) → önce F1(i) gerekir;
(3) notional hedef değildir — risk/stop türevidir. 3339 USDT cüzdanda anlamlı
(%2–5) notional için R≈30-60 USDT + notional tavanı >=150 gerekir → operatör kararı.

---

## 4. F4 — FİYAT SAPMASI KAPISI (P1, kod düzeltildi)

- `SIGNAL_PRICE_DEVIATION_MAX = 0.02` (`canary_live.py:202`, yorum: "taze icra
  fiyatı ↔ sinyal kapanışı sapması") — legacy 4h/scalping semantiği: karar barı
  kapanışına göre kısa pencere. HYP-031'de `dec.price` **döngü-başı anlık
  görüntüsü** (döngü ~10 dk sürer → yazımda bayat), karar fiyat-seviyesi
  tabanlı değil (prereg `entry_timing: open(t+1) → 164.4 aynı`).
- Kanıt: cycle 166 — 72 adaydan 5TF sonrası 2 kaldı; biri HOMEUSDT %3.20 sapma →
  `BRAIN_SIGNAL_STALE` + `BD_PERMANENT_REJECT` (kalıcı).
- **Düzeltme** (`116f7d2`): `entry_source == hyp031` ise sapma → bilgilendirici
  `BRAIN_PRICE_DEVIATION {action: INFO_ONLY_HYP031}`; karar tüketilmez, giriş
  zinciri devam eder. **Yeni eşik yok** (kapı yalnız arm'de kapatıldı).
  Tazelik: `BrainDecisionSource.max_age` + T0/karar-kesiti kapıları (değişmedi).
  Legacy: BİREBİR (kalıcı ret) — `test_legacy_deviation_still_permanent_reject` GREEN.
- RED: `test_hyp031_deviation_does_not_consume_decision` FAIL (eski davranış
  BRAIN_SIGNAL_STALE üretiyordu). GREEN ✓.

---

## 5. F5 — SPREAD / MALİYET (P1, sayısal rapor)

cycle 174 / 210 aday: spread % min 0.000 · med **0.040** · p90 0.081 · max **0.099**
(0.10 kapısı sınırı) · >0.06% (slipaj tabanı 0.03'ü aşar): **53/210**;
qv(M): min 0.34 · med 2.87 · max 2260.

Canlı maliyet (`roundtrip_cost_pct`, hold=42): `2×(0.05+max(0.03, spread/2)) + 0.005×42`
= taban **37 bps**; spread>0.06%'de `37 + spread_bps` → max **41 bps** (spread sınırı).
Dağılım bps: p50 **37.0** · p90 **97.7** · p99 **237** · max **1298.7**.

**F5b — YENİ BULGU (maliyet-vs-kenar kapısı yok):** p90/p99/max'ı üreten şey
spread değil **funding**: `fund = |rate|×100/2 × 42 bar`. Örnekler:
SUPERUSDT short rate −0.61%/8h → **%12.99/hafta**; BMT %3.23; BAT %2.67; O %2.37;
BLUAI %1.77; **EGLDUSDT z=+8.91 (en iyi 8 LONG) %1.73**; 6 aday >164.4 bps
(prereg keşif kenarı), 20 aday >100 bps, 41 aday >60 bps. Tarayıcının
`SC_FUNDING_EXTREME` eşiği %1/8h — %0.61 geçiyor. HYP-031'de `expected_net`
None olduğundan legacy'deki `BR_COSTS_EXCEED_EXPECTED_EDGE` karşılaştırması
YOK → bu adaylar CANDIDATE.
**Öneri (uygulanmadı — waiver):** `expected_transaction_costs_pct >`
prereg keşif kenarı (164.4 bps) olan adayı `BR_COSTS_EXCEED_EXPECTED_EDGE`
ile ele (eşik prereg'den türetiliş: `hyp031_mom_max_turn_robust.json` pooled
net 164.4 bps). Bunun için önce waivers dosyasına yazılmalı.
**Maliyet gerçekçiliği:** model tabanı 2×0.03 slippage medyan yarı-spread'in
(0.02) üstünde → medyanda konservatif; ince isimlerde (qv 0.34–3M) gerçek market
etkisi ölçülemiyor — öneri: `entry_fills` gerçekleşen fiyatın karar-anı
`executable_px`'ine sapmasından gerçek slipaj dağılımı izler (yeni kapı değil, gözlem).

---

## 6. F6 — 168h TUTMA + HAFTA ROTASYONU TESTLERİ (P2)

Eklenen testler (`TestF6HoldingExitExtra`): (1) holding exit idempotent (iki
tetikte tek `HYP031_HOLDING_EXIT`); (2) `RISK_AND_H1` politikasında bile flip
çıkışı yok; (3) tam döngü: hafta-2 giriş → 168h exit (`EXIT_CONFIRMED`) →
hafta-3 yeni slot + yeni kesit girişi. Mevcut H9/H10 testleri (holding expiry,
slot rollover, startup backfill) geçiyor. **Canlı doğrulama:** pos15/pos16
168h dolumu 31-12 08:14/09:50Z; hafta devri (week 1) 29-12 00:00Z — henüz
gerçekleşmedi (KISMEN: test DOĞRULANDI, canlı gözlem bekliyor).

---

## 7. F7 — MALİYET TABANI SÖZLEŞMESİ (P2, doküman)

- Prereg: `fee_roundtrip_bps = 20.0`; forward değerlendirici
  `tools/hyp006/forward_eval_hyp031.py` `FEE = 20.0` — falsification/26-hafta
  verdict'i bu tabanla hesaplanır.
- Canlı: `expected_transaction_costs_pct` = 37–41 bps (spread'e göre) + funding
  uçları (F5b); `expected_net_return_pct = None` (uydurulmaz).
- **Raporlama kuralı:** forward sonuç İKİ tabanla raporlanır — (a) prereg 20 bps
  (falsification kuralı), (b) canlı maliyet (kayıt + ledger gerçek komisyon/funding,
  37 bps taban + funding). Aynı dönem için fark açıkça yazılır.

---

## 8. F8 — GÖZLEMLENEBİLİRLİK (P2, düzeltildi)

- `canary_brain_sizing.SizingBrain.size`: `SR_NO_RISK_BUDGET` + başka neden yoksa
  `would_be_stop_pct`, `would_be_notional`, `would_be_risk_usdt` (tam bütçe
  pos=5/total=10, tavan+taban uygulanır, risk ≤5, **ok/reasons değişmez**).
  Diğer nedenler varken hipotetik üretilmez. Legacy davranış aynı (yalnız yeni
  alanlar). RED (`test_would_be_fields_present_when_budget_blocked` KeyError) → GREEN.
- `deploy/canary_monitor.py`: `_check_hyp031_funnel` → yeni satır `brain:hyp031`
  (bilgilendirici OK/NA): `cycle {id} {decision}: aday=.. (L/S) kartil=.. sizing-atama=..
  yon-simetri=.. spread=..`. Monitör testleri 62/62 geçti.

---

## 9. F9 — TEST SAYISI AÇIKLAMASI (P2)

| Koşum | Kaynak | Toplam | passed | skipped | xfailed |
|---|---|---|---|---|---|
| g10/g11 (12-24) | **worktree** (`tests/` + 13 TAKİPSİZ `test_market_data_recorder_*.py`) | 2765 | 2646 (2517 izlenen + **129 takipsiz**) | 118 | 1 |
| 4170d75 izlenen ağaç (git worktree ile collect) | git-tracked `tests/` | 2636 | (2517 hesap) | 118 | 1 |
| main a6b02cb | git-tracked `tests/` | 2692 | 2573 | 118 | 1 |
| **bu tur sonrası** | git-tracked `tests/` (+16 yeni) | 2708 | **2589** | 118 | 1 |

**Sonuç:** düşüş YOK — g10/g11 sayaçları repo dışı 129 takipsiz testi içeriyordu
(worktree'de `git status` `??` — committe değil, CI'da yok). İzlenen ağaçta
4170d75 → a6b02cb **+56 test** (PR#9/#10/#11: dedup 6, HYP-031 15, H10/H8
eklemeleri, monitor/recorder testleri), silinen/atlanan **0**; bu tur +16.
HYP-031 testleri: entry 40 + remediation 15 + audit-round 16 = 71, hepsi geçiyor.
**Yan bulgu:** worktree'deki 129 takipsiz `test_market_data_recorder_*.py` ve
`market_data_recorder/` committe değil → CI kapsamı dışı (ayrı karar: commit mi,
arşiv mi).

---

## 10. F10 — E1 SINIR TESTLERİ (P2)

`TestF10SafetyBoundaries` + `TestF8*` + `TestF2a*`: σ ∈ {0.5, 2, 5, 11.5}% ×
bütçe {5/10, 3/10, 5/5, 1/10, 5.26/10} → risk ≤ 5 ve koruma stop mesafesi
5/notional < %100 (LONG stop fiyatı > 0) DOĞRULANDI; stop %100'ü aşarı → %50
tavan; küçük bütçede notional tabanı 6.25 (etkin risk 6.25×stop ≤ 5);
tavan+taban birlikte (σ %11.5, bütçe 1) ✓.

---

## 11. F11 — OFFLINE REPLAY: K1–K4 SONRASI BEKLENEN ETKİ (KISMEN — projeksiyon)

`brain.db` cycle 166–173 kayıtlarına yeni kurallar (200k likidite, spread≤0.10,
kanat-içi en güçlü üye önce, |z| sıralı; açık hafta kesiti DONMUŞ) uygulandı:
her döngüde aday 197–216 arası (eski: 72–85); **kanat sıralaması SKYAIUSDT LONG
(z=+21.77) + ZETAUSDT SHORT (z=−3.56)** — 8 döngüde de aynı (kesit donuk).

Public GET kline (24-12 08:15Z → 25-12 11:05Z, 1h, 27 bar):

| Seçim | Sembol | giriş (08:15 açılış) | 11:05 kapanış | yönlü getiri | MFE | MAE |
|---|---|---|---|---|---|---|
| **yeni kural** LONG | SKYAIUSDT | 0.093950 | 0.083410 | **−11.22%** | +8.42% | **−30.95%** |
| **yeni kural** SHORT | ZETAUSDT | 0.022510 | 0.023100 | **−2.62%** | +0.36% | −2.97% |
| gerçek LONG | RIVERUSDT | 1.186900* | 1.236800 | +4.20% | +11.30% | −1.67% |
| gerçek LONG | VVVUSDT | 33.941000* | 32.776000 | −3.43% | +1.90% | −4.84% |

\* 08:15 bar açılışı; gerçek girişler 08:14:50/09:50Z (RIVER gerçek giriş 1.1727).
Yaklaşık uPnL (yeni kurallar): SKYAI notional≈9-10$ → −1.1$; ZETA notional≈9$ →
−0.24$ → **≈ −1.35$** (25-12 11:05 anında); SKYAI MAE −30.95% → **%20.2 eski
stopla stop olurdu (−5$), %50 tavanla olmadı**. Gerçek RIVER/VVV aynı anda ≈ −0.3$.
**Yorum:** tek hafta örneği (n=1) — strateji hakkında kanıt DEĞİLDİR; K1–K4
"doğru sinyali seçmeyi" sağlıyor ama bu örnekte seçilen yüksek-vol aday kötü
gitti (F1 tavanlı-grup uyarısıyla tutarlı). 26 hafta forward verdict belirleyicidir.

---

## 12. COMMIT LİSTESİ / TEST KANITI

- `96d75ce` fix(hyp031): F2 — sizing/yön reddi kayıtta kalıcı; yön simetrisi kaydı
- `116f7d2` fix(hyp031): F4 — fiyat sapması HYP-031'de kararı kalıcı tüketmez
- `7f858c4` feat(hyp031): F8 — hipotetik would_be_* sizing alanları
- (bu commit) deploy/canary_monitor.py (brain:hyp031), `tools/hyp031_stop_analysis_20261225.py`,
  `tests/test_hyp031_audit_round_20261225.py` (16 test), bu rapor

**Test kanıtı:**
- Yeni test dosyası tek başına: **16 passed**; düzeltme öncesi RED koşusu: 5 asıl
  davranış testi FAIL (+1 test fikstür düzeltmesi).
- İlgili paketler (hyp031 entry/remediation/stage5/stage6/tf_gate): **99 passed**.
- Monitör testleri: 62 passed.
- **Tam paket: 2589 passed, 118 skipped, 1 xfailed, 33 subtests** (765 sn, exit 0).
- Lint ratchet: 667/667 PASS (yeni borç yok).

---

## 13. CANLIYA ALMA — OPERATÖR ONAY LİSTESİ (deploy YAPILMADI)

1. Bu branch'in merge + deploy'u (`--restart-brain --renew-grant`).
2. **F1(i):** tavanlı (yüksek-vol) adayların reddi (`HYP031_STOP_CAPPED`) —
   waiver gerekir (`results/operator_waiver_*.json`).
3. **F5b:** maliyet > 164.4 bps aday reddi (prereg kenarı) — waiver.
4. **F3:** risk bütçesi/limit artışı (MAX_POSITION_NET_LOSS vb.) — sayısal tablo §3.
5. **F6:** 29-12 hafta devri + 31-12 168h tutma çıkışının canlı gözlemi.
