# TASK 11 BAĞIMSIZ METRİK DENETİM RAPORU — DÜZELTME VE DOĞRULAMA
Tarih: 2026-12-03 · Çalışma alanı: `~/canary-finalize-20261203` (entegrasyon; kurtarma
kopyalarına dokunulmadı) · Tüm düzeltmeler commit'siz, operatör onayı bekler.

Görev 11.1 bağımsız denetiminde belirlenen kusurların kod düzeyinde giderilmesi.
Kapsam: `brain_replay.py`, `brain_shadow.py`,
`tests/test_brain_replay_shadow_20261202.py`. Testler: **27/27 GEÇTİ** (iki ayrı
koşumda; kanıt: `test_sonuclari_20261203.txt`).

---

## A — LONG/SHORT AYNA GÖZLEMLERİ (yön-çifti iptali) → DÜZELTİLDİ

**Kusur (11.1 bulgusu):** gölge, her sembol-barda İKİ yönü (LONG + SHORT
karşıolgusal) kaydeder; tüm-sinyal (pooled) ortalamalarda bu çiftler birbirini
iptal eder → pooled net ≈ −maliyet (mekanik artefakt); 13.556 sinyal bağımsız
13.556 işlem gibi sunulabiliyordu.

**Düzeltme (`brain_shadow.py::shadow_metrics`):**
- `independence` bloğu: `n_signals`, `n_unique_symbol_bars`, `n_symbols` +
  açık not: karşıolgusal yön-çiftleri bağımsız işlem SAYILMAZ; etkin bağımsız
  birim ≈ sembol-bar (13.556 sinyal ↔ ~6.778 sembol-bar; örtüşen pencereler
  nedeniyle daha da az).
- `mirror_pair_check`: tam yön-çiftlerinde `net(LONG)+net(SHORT)` = −2×(sinyal
  başı senaryo maliyeti) mekanik kimliği HESAPLANIR ve `verified` bayrağıyla
  kanıtlanır (pooled net'in performans değil artefakt olduğunun sayısal kanıtı).
- `pooled_metrics_note`: pooled net/MFE/MAE'nin ayna artefaktı olduğu açıkça
  etiketlendi; anlamlı kırılım `long`/`short` (zaten vardı).
- `rejected_net_expectancy_pct` + `n_selected`/`n_rejected`: seçilen yön ile
  reddedilen yön AYRI raporlanır.
- `cost_per_signal_pct` (comm/slip/fund ayrı) + `measured_costs: None`.

**Test kanıtı:** `test_22_mirror_pair_accounting` — tam çiftlerde kimlik
`verified=True`, `|mean_sum − (−2×maliyet)| < 1e-6`; bağımsız-birim sayıları
ve notlar doğrulanır. — VERIFIED

## B — REPLAY BİTİŞİNDE AÇIK POZİSYONLAR → DÜZELTİLDİ

**Kusur:** `force_close_all` run sonunda açık pozisyonları son barda YAPAY
kapatıyordu (END_OF_RUN) → gerçekleşmemiş PnL üretiliyor, gerçek çıkışlarla
karışıyordu (11.1 örneği: 2 END_OF_RUN +1,34 net yapay).

**Düzeltme (`brain_replay.py`):**
- `force_close_all` KALDIRILDI → `mark_open_at_end` (sansürleme):
  - `close_position` ÇAĞRILMAZ — sim defterinde pozisyon AÇIK kalır
    (gerçekleşmiş ledger PnL yazılmaz);
  - `replay_trades` satırı `exit_reason='OPEN_AT_END'`: gerçekleşmiş PnL ve
    maliyet alanları (gross/net/slippage/commission/funding/ledger_realized)
    **NULL**, dolgu fiyatı **NULL**; yalnız son-bar kapanış REFERANSI
    (`exit_ref_px`), MFE/MAE (close-only yol) ve maliyet-siz mark-to-market
    brüt değer (`unrealized_pnl_mark`, yeni sütun) kaydedilir;
  - MFE/MAE ile gerçekleşmiş PnL alanları tamamen ayrıştı.
- `trade_accounting()`: gerçekleşmiş (SL/SAFE/FLIP) ve sansürlü işlemler AYRI
  toplam; maliyetler SENARYO etiketli; `measured_costs: None` (uydurma YOK).

**Test kanıtı:** `test_21_open_at_end_censoring` (NULL alanları, defter açık
kalır, muhasebe ayrımı), `test_26_trade_accounting_cost_labels`,
`test_17` güncellendi (gerçek çıkışlarda net_pnl VAR, sansürlerde YOK). — VERIFIED

## C — UFUK KAYITLARI VE SAYAÇLAR → DOĞRULANDI + ARAÇ EKLENDİ

**Bulgu (11.1):** 13.556 sinyal × 4 ufuk = **54.224** bekelen toplam; rapor
29.424'ü (yalnız 2. ölçüm passının kendi realized sayımı) vurgulamıştı;
metrikler zaten ufuk-başına n=13.556 üzerinden doğru hesaplanıyordu.

**Düzeltme (`brain_shadow.py::outcome_accounting`):** DB durumundan KÜMÜLATİF
mutabakat üretir: `actual_outcome_rows == n_signals × 4` değişmezi,
ufuk-başına REALIZED/UNAVAILABLE/PENDING sayıları ve `accounting_complete`
bayrağı; not: pass'lar arası PENDING geçişi sayımı BOZMAZ (24.800 + 29.424 =
54.224 dersi kod düzeyine taşındı).

**Test kanıtı:** `test_23_outcome_accounting` — gerçek ölçülmüş gölge DB
üzerinde 4 ufukta toplam = sinyal×4, kümülatif değişmez. — VERIFIED

## D — BAĞIMSIZ YENİDEN HESAPLAMA → ARAÇ EKLENDİ

**Düzeltme (`brain_shadow.py::audit_recompute`):** REALIZED ufuk satırlarını
ham fiyat yolundan bağımsızformülle yeniden hesaplayıp kayıtlı değerlerle
karşılaştırır (signed/gross/net/MFE/MAE); okunamayan fiyat yolu
DENETLENEMEZ olarak işaretlenir (uydurma YOK). Idempotent ölçüm:
`test_25_idempotent_remeasurement` (ikinci `update()` koşumu hiçbir değeri
değiştirmez).

**Test kanıtı:** `test_24_audit_recompute` — temiz DB'de 0 uyuşmazlık;
bilinçli bozulma (net+0.5) yakalanır, hangi satır/alanda olduğu raporlanır. —
VERIFIED

## E — GÜVENLİK VE İZOLASYON → DOĞRULANDI (değişiklik gerekmedi)

- **Shadow emir yetkisi YOK:** kaynak taraması (import düzeyi: requests/
  canary_live/canary_exchange/websocket/place_order/create_order/submit_order
  YASAK) + beyin DB'si SHA-değişmezlik testi (test_15, aynen korundu).
- **Replay canlı emir yetkisi YOK:** borsa istemcisi yok; `canary_live`
  YALNIZ statik `LiveCanary._brain_candidate_order_key` için import edilir —
  sınıf ÖRNEKLENMEZ. YENİ test `test_27_replay_source_isolation` bunu
  kanıtlar ("LiveCanary(" geçmiyor).
- **Ayrı araştırma DB'leri:** replay üç DB'si + shadow DB'si ayrı dosyalar;
  beyin DB mode=ro (test_08/15).
- **Strateji kopyası YOK:** gerçek BrainRunner.run_cycle zinciri tarihsel
  girdilerle çağrılır (modül docstring'i + test_05 golden-master paritesi).
- **Maliyet dürüstlüğü:** gross/net AYRI; senaryo maliyetler etiketli;
  ölçülmüş maliyet = None (test_26).
- `STRATEGY_NO_GO` KORUNDU — kanıt olmadan kârlılık iddiası ÜRETİLMEDİ. — VERIFIED

---

## Değişmeyenler (bilinçli)

- Üretim koduna (canary_live, canary_risk, canary_brain*) DOKUNULMADI —
  düzeltmeler yalnız araştırma katmanında (brain_replay/brain_shadow + testler).
- Risk parametreleri, ENTRY_PAUSE, yön kilitleri, 2-slot cap: DEĞİŞMEDİ
  (test_08 sabit eşitlemeleri + test_16/koşum 3'ün 25 testi).
- Önceden-var 19 ruff bulgusu (stil düzeyi) orijinal Görev 11 kodunda
  bilinçli olarak bırakıldı (gereksiz refactoring yasağı); yeni eklenen
  kodun ruff kaydı TEMİZ.
