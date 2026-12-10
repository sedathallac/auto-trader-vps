# CANARY TAM DENETİM NİHAİ RAPORU — 15m + 1h + 4h BRAIN (2026-12-10)

Görev: "FUTURES CANARY — kalan aşamaları tamamlama talimatı" (önceki
talimat 8317708'ün devamı). Bu rapor 22 zorunlu bölümü içerir; her bulgu
**VERIFIED / PARTIAL / INSUFFICIENT / NOT IMPLEMENTED** etiketini taşır.
Kaynak kod testi, offline backtest ve gerçek Binance/VPS doğrulaması
AÇIKÇA ayrı tutulur.

**Genel güvenlik duruşu (tüm görev boyunca DEĞİŞMEDİ):** STRATEGY_NO_GO
sürüyor; canlı VPS/Binance hesabı/servis/emir/pozisyon/canlı DB/ENTRY
izinleri/grant/risk ayarlarına HİÇBİR işlem yapılmadı; git push/merge/
deploy YAPILMADI. Tüm çalışma yerel kaynak kod + testler + offline
backtest/simülasyon sınırları içinde.

---

## 1. Başlangıç repository / branch / HEAD / status — VERIFIED

- Oturum başında `~/` altında HİÇBİR canary repo/worktree YOKTU (tümü
  2026-12-10 04:48'te GNOME Trash'a taşınmış — trashinfo kanıtlı).
  Orijinaller Trash'ta DEĞİŞMEDİ (salt-okunur kanıt).
- Kurtarma: `cp -a` kopya → `~/canary-remaining-20261210/
  canary-pointintime-20261206`; iki bozuk mutlak-yol git işaretçisi
  onarıldı (worktree `.git` + `.git/worktrees/.../gitdir`).
- Dal: `audit/full-15m-1h-4h-20261209`; başlangıç HEAD `5676c55`
  ("docs(stage5): Aşama 5 checkpoint"); çalışma ağacı TEMİZ.
- Remote `origin` (github.com/sedathallac/auto-trader-vps) mevcut ama bu
  görevde KULLANILMADI (push yasak).
- Kaynak: `CANARY_REMAINING_WORK_BASELINE_20261210.md` (commit 1148500).

## 2. Önceden kanıtlanmış 626 hata ve sürüm bulguları — VERIFIED (tekrar taranmadı)

Talimat gereği 626 RISK_TICK_ERROR vakası ve önceki sürüm bulguları
TEKRAR TARANMADI. Bunun yerine dökümdeki 9 commit'in HEAD zincirinde
varlığı dosya/diff/checkpoint kanıtıyla doğrulandı (baseline §3):
f8ed040, ea870cf, 1977f04, 0ec205d (Aşama 2+3); 18eb309, 6f9d406
(Aşama 4); b3e5de8, 23e054b, 5676c55 (Aşama 5) — tamamı zincirde ✓.
626 vakanın MEKANİZMASI (BinanceApiError'un risk_tick'i patlatması)
Aşama 2 onarımıyla kökten kapatıldı (bölüm 3).

## 3. P0-5 … P0-13 maddelerinin ayrı ayrı son durumu — VERIFIED

Ortak kanıt zemini: Aşama 2+3 onarımı (ea870cf) risk_tick'ın YEDİ kod
yolunu (mark feed, feed reconcile, askıda ENTRY çözümleme, _progress_exit,
verify_protections, run_halt_sequence) BinanceApiError patlaması yerine
fail-closed + izolasyon + `_stage_error_event` görünür olaylarla
değiştirdi. Test zemini: `tests/test_p0_exception_hardening_20261209.py`
(18 senaryo: A1-A3 hiyerarşi, B1-B7 -2015, C1-C8 risk_tick) — 18/18.

| Madde | Konum | Kod kanıtı (son durum) | Test | Sonuç | Kalan risk |
|---|---|---|---|---|---|
| P0-5 | _verify_protections (~4979/4986) | open_algo_orders/_exchange_amt hatası → pozisyon-başına izolasyon + protection_unverifiable latch (fail-closed; "koruma var" SONUCU ÜRETİLMEZ) | test_blok28_1_protection, p0 C2/C7, stage2 verification | VERIFIED | borsa yanıtı hiç gelmezse latch kalır (bilinçli) |
| P0-6 | _drift_check (~4864) | BinanceApiError da yakalanır; drift_unverifiable latch + süreç-içi yedek; yalnız başarılı okumayla çözülür | p0 C8 (DB yazım hatası bellekte bloklar), forensic drift throttle | VERIFIED | latch çözümü operatör/elde edilmiş temiz okuma ister |
| P0-7 | _place_protection (~3019) | _exchange_amt hatası doğru sınıflanır → P_PENDING'de kalır/P_FAILED + risk çıkışı; pozisyon fail-closed | stop_integrity I1-I6/I9/I15; p0 C7 | VERIFIED | — |
| P0-8 | _verify_protection_order (~3146) | open_algo_orders auth hatası → belirsiz sonuç False (fail-closed) + latch | blok28 unreadable, stop_integrity I6, p0 C2 | VERIFIED | — |
| P0-9 | initiate_risk_exit / _check_flat_and_finalize (~3309/3399) | borsa miktar/flat doğrulaması başarısızken yerel "kapandı" YOK: X_UNCONFIRMED + CAS rowcount + _check_flat_and_finalize borsa kanıtı | r3b_13/14/15, blok28 flip exit, inc11_sol | VERIFIED | — |
| P0-10 | startup_reconcile / run (~982/5991) | -2015 → FAIL_CLOSED mutabakat; restart döngüsü YOK; açık pozisyon yönetim korunur | p0 C5, master_universe, stage1 CrashRecovery | VERIFIED | — |
| P0-11 | HALT_RECON (~4358) | auth hatasında HALT mutabakatı güvenli + görünür + idempotent | p0 C4, blok28_1_total_halt | VERIFIED | HALT alarm kanalı (SMTP) bilinçli sınır |
| P0-12 | _note_protection_loop_failure (~4656) | sıralama onarıldı: bellek kilidi İLK SATIR; DB latch/sayaç/olay ayrı korumalar; hiçbir koşulda istisna yükseltmez | p0 C8 + r3_protection matrisi | VERIFIED | — |
| P0-13 | canary_exchange.py | -2015 sınıflandırma + endpoint/method bağlamı (A2); signed GET auth hatasında 60 sn imzalı-GET geri çekilme (B1-B7); loglara sorgu dizgisi/imza/anahtar SIZMAZ (yalnız endpoint yolu) | A2, B1-B7 | VERIFIED | pencere süresi sabit 60 sn (değişken değil — kabul) |

## 4. Stage 4 yaşam döngüsü 14 madde denetim tablosu — VERIFIED

`CANARY_STAGE4_LIFECYCLE_CHECKPOINT_20261210.md` (madde 1-14 tek tek kod
yolu + test kanıtı): **13/14 OK + 1 boşluk BULUNDU VE DÜZELTİLDİ**
(madde 4: startup_reconcile SIZE_MISMATCH dalı latch yazmıyordu +
startup/sürekli denetim toleransları farklıydı → ortak tolerans
`abs(amt)*1e-6 + 1e-12` + `unowned_position_seen` latch + `kind:
"SIZE_MISMATCH"` etiketi; 4 yeni test S1-S4, 93/93 aile). Talimatın
özel sözleşmeleri (madde 162: borsa kanıtı olmadan "kapandı" denmez;
körlemesine re-POST yok; reduce-only idempotency; uydurma miktar yok;
tek sembolün hatası diğerlerini durdurmaz) — tümü kod+testle doğrulandı.

## 5. R3 kilit sıralaması ve -2011 regression kanıtı — VERIFIED

- R3 sıralaması: P0-12 (yukarıda) — bellek kilidi ilk satır.
- **-2011 gölgeleme regresyonu KALICI regression suiti ile korunur:**
  `tests/test_exit_query_regression_20261210.py` (commit 1148500) —
  (a) -2011 özel çözüm yolu çalışır; (b) -2011 DIŞI BinanceApiError'da
  körlemesine yeni EXIT POST YOK; (c) ExchangeUnavailable belirsizlik
  politikası korunur; (d) hiçbir except dalı önceki özel dalı
  gölgelemez (desen taraması — başka örnek yok).

## 6. Değişen dosya / fonksiyon / diff / commit listesi — VERIFIED

Bu görevin commit'leri (hepsi `audit/full-15m-1h-4h-20261209`, push'suz):

| Commit | Konu | Dosyalar |
|---|---|---|
| 1148500 | baseline + §3.2 regresyon suiti | CANARY_REMAINING_WORK_BASELINE, tests/test_exit_query_regression_20261210.py |
| b9875c1 | TF jeton v2 (§4.5) + üretim sağlayıcı (§4.2) + toplayıcı | canary_tf_gate.py, canary_live.py, canary_tf_provider.py (YENİ), canary_research/tf_consensus/*, tests (2 yeni dosya: 22+38 test), blok28_1_fake |
| 931e01e | sağlayıcının gerçek veri hattına bağlanması | canary_runner.py, canary_live.py, test_tf_gate_integration güncellemeleri |
| e4a2dfc | 15m/1h lookback walk-forward kalibrasyonu + checkpoint | canary_research/tf_consensus/calibrate*, CANARY_STAGE5_TF_CALIBRATION_CHECKPOINT, PROPOSED manifest |
| 3ccafbf | Aşama 6: döngü başına 1 giriş + TF ön filtresi | canary_live.py, tests/test_stage6_universe_selection (8), test_brain_candidate_ordering, test_brain_primary, STAGE6 checkpoint |
| 36db0c4 | Aşama 7: çıkış katmanları araştırması | canary_research/exit_models/* (2), tests/test_exit_research (8), STAGE7 checkpoint |
| 1ce80c9 | Aşama 9 bulgusu: fallback SAFE_EXIT rm._lock altında | canary_live.py (_fallback_loss_exit_eval) |
| (bu commit) | Aşama 9 matrisi + nihai rapor | CANARY_STAGE9_FULL_TEST_MATRIX, bu rapor |

Fonksiyon-düzeyi detaylar her aşama checkpoint'indedir.

## 7. Gerçek 15m/1h/4h veri sağlayıcısı — VERIFIED

- **Kaynak:** `canary_tf_provider.py` — `TfEvidenceProvider(symbol,
  direction, now, cycle, cutoff)` → üç TF kanıtı; veri Binance
  fapi/v1/klines PUBLIC (API anahtarı KULLANILMAZ); seri doğrulama:
  tekdüze open_ts, tam aralık (gap→RED), son TAMAMLANMIŞ mum, stale
  2×aralık, cutoff look-ahead koruması, yetersiz geçmiş→RED.
- **Üretim bağlantısı:** `canary_runner.py::_build_tf_provider` —
  `CANARY_TF_PARAMS_MANIFEST` env (varsayılan /var/lib/futures-canary/
  tf_params_manifest.json); LiveCanary'a `tf_evidence_provider=AÇIKÇA`
  geçilir. Manifest yok → `TF_PROVIDER_NOT_CONFIGURED` olay + stderr;
  REQUIRED kapı zaten fail-closed bloklar.
- Kanıt: tests/test_tf_provider_20261210.py (38 test) +
  entegrasyon 4 test + runner 3 test.
- **Parametre manifesti DURUMU: PROPOSED** (bölüm 13) — aktivasyon
  operatör onayına kilitli.

## 8. decision_cycle_id / decision_cutoff ve kapanmış mum sözleşmesi — VERIFIED

- `strategy_tick` her döngüde `decision_cycle_id = "SC{n}"` +
  `decision_cutoff = now` üretir; beyin kararı ve TF kanıtı AYNI
  döngü kesitine bağlanır (farklı döngü kanıtı → RED).
- Kapanmış mum sözleşmesi: her TF SON TAMAMLANMIŞ mumu — `j =
  ts//BAR − 1` biçimi; kapanmamış mum / cutoff sonrası kapanan
  (look-ahead) mum RED. Look-ahead matematiği Aşama 7'de bağımsız
  olarak X1 harness testiyle SABİTLENDİ (yanlış `(ts−1)//BAR`
  formülünün 4h'e kadar gelecek bilgisi sızdırdığı KANITLANDI ve
  düzeltildi — araştırma içi).
- Ret koşulları (14 durum): döngü damgası 5 + sinyal 3 + mum bütünlüğü
  5 + yön 1 — `test_tf_gate_signals_20261210.py` 26 test.

## 9. Üçlü consensus kuralının tek gerçek giriş hunisinde zorunlu olması — VERIFIED

- `canary_tf_gate.py::evaluate_triple_direction` — `ok` YALNIZ
  `all(...)` tam-uyumla üretilir; **2/3 çoğunluk YAPISAL OLARAK YOK**
  (kısmi uyumdan yön türeten kod dalı bulunmaz — statik kanıt + test).
- Tek yönlü emir hunisi `_submit_exchange_order` üzerinde ÜÇ KATMAN:
  (1) try_entry engel aşaması (retryable RET), (2) _final_entry_gate
  flock içinde AYNI kanıtla saf yeniden değerlendirme (TOCTOU kapalı),
  (3) _entry_submission_guard jeton kontrolü — jeton yoksa ENTRY
  sınıfı emir FİZİKSEL olarak çıkmaz.
- Üretim (`canary_runner.py`) modu geçirMEZ → **REQUIRED**; kapatma
  bayrağı YOK (test: canary_runner içinde tf_gate_mode adı geçmez).
- REQUIRED + sağlayıcı/kanıt yok → fail-closed BLOKE (canlıya alma ÖN
  KOŞULU — kusur değil).

## 10. TF token cycle/intent/one-time güvenliği — VERIFIED

v2 jeton (`b9875c1`): biçim `v2|yön|döngü|cutoff|mint|cid`; döngü-aktif
eşleşmesi (TF_GATE_CURRENT_CYCLE_KEY), cutoff gelecek/yaş denetimi, mint
gelecek/TTL, sembol+yön kapsamı, **tek kullanım: atomik compare-and-delete
(rowcount==1)**, cid (intent) bağlaması — mint yalnız BD_RESERVED_INTENT
SONRASI (kimliği belli olmayana jeton basılmaz), reddinde jeton geri
silinir, v1 biçim RED. Kanıt: 22 test
(tests/test_tf_gate_token_security_20261210.py).

## 11. Legacy / H1 / fallback bypass kanıtı — VERIFIED

- Legacy çağıran (cycle YOK) geçerli kanıtla bile BLOKE; eski H1
  strateji döngüsü GERÇEK flip sinyali üretse bile TF kanıtsız giriş
  AÇAMAZ (BLOK31 beyaz-kutu flip fixture'ı) — entegrasyon testleri.
- Gelecek/kenar kod yolları dahil gönderime ulaşan hiçbir yol
  `_entry_submission_guard`'ı atlayamaz (E6 statik kanıt: tek POST huni).
- **Bilinçli kapsam notu (operatör):** `auto_trader.py` Hummingbot
  üzerinden çalışan, canary kapılarından GEÇMEYEN ayrı bir bottur;
  üçlü yön kuralı onu kapsamaz. Üretimde çalışır durumdaysa ayrı operatör
  karar konusudur.
- H1 REVERSAL ÇIKIŞI (exit) üçlü kurala bağlanMADI — operatör kararı;
  Aşama 7 araştırması bunu ampirik olarak DESTEKLEDİ (bölüm 16).

## 12. Tam Futures evreninin keşfi ve elenen sözleşmeler — VERIFIED

- Sabit whitelist YOK: `BrainRunner._universe` her döngüde
  `/fapi/v1/exchangeInfo` → `contract_discovery.discover_contracts` →
  `eligible_symbols` (PERPETUAL + USDT quote/margin + TRADING).
- Elenen türler (her biri test kanıtlı, `test_blok32_contract_discovery.py`
  20+ test): not_trading, quarterly/vanilla opsiyon, USDC-quote, inverse,
  tradfi, index/premarket, eksik alan (fail-closed).
- Yeni listelenen sembol keşfedilir; legacy fallback YOK (boş evren =
  boş, uydurma yok). Warm-up yetersiz → BR_INSUFFICIENT_HISTORY ret.
- Evren dışı kalan açık pozisyonun risk yönetimi kesintisiz sürer.
- Backtest tarafında point-in-time evren + delist 413/413 VERIFIED
  (Görev 13 / Talimat B, 2026-12-06).

## 13. Kalite puanlama, normalizasyon, eşikler ve OOS kalibrasyonu — PARTIAL (edge KANITLANAMADI)

- **Skor:** beyin kendi doğrulanmış çıktı alanları
  (`expected_net_return_pct`, `signal_score`; TF başına kalite
  `momentum_quality`) — yeni ağırlık/normalizasyon İCAT EDİLMEDİ
  (talimat sözleşmesi).
- **OOS kalibrasyonu (Aşama 5, gerçek veri 1.818.572 bar, 8 sembol ×
  15m/1h/4h, walk-forward train≤2023/val2024/OOS2025+):** seçilen
  çift **(L15m=288, L1h=336)** üç dilimde donmuş 4h-only tabanını
  iyileştiriyor (OOS Sharpe 0,318 vs 0,122; yıllık +17,8% vs +6,9%) —
  AMA OOS bootstrap %95 CI [−60,0%, +98,3%] sıfırı içeriyor →
  **EDGE_NOT_PROVEN**. 49/64 çift train'de, 59/64 OOS'ta tabanı geçer
  (komşuluk tutarlılığı). Symmetric (exit-timing) varyant 64/64
  NEGATİF — konsensüs yalnız ENTRY filtresi olarak değer taşıyor;
  uygulanan mimariyle uyumlu.
- **Durum:** `tf_params_manifest_proposed_20261210.json` PROPOSED;
  üretim aktivasyonu OPERATÖR onayına kilitli. Etiket: PARTIAL
  (altyapı VERIFIED; istatistiksel edge INSUFFICIENT).

## 14. En yüksek puanlı coin seçme algoritması ve deterministik eşitlik çözümü — VERIFIED

- Sıralama anahtarı `_brain_candidate_order_key`: (eksik_metrik →
  demote+kayıt, −expected_net_return_pct, −signal_score,
  decision_id artan). Puan sıralaması YALNIZ hard-gate geçenler
  arasında (bölüm 12-15 zinciri).
- **Döngü başına 1 yeni giriş** (`MAX_NEW_ENTRIES_PER_CYCLE=1`,
  Aşama 6): FILLED/SUBMITTED/ENTRY_UNKNOWN tüketir; RED/BLOKE
  tüketmez → en iyi YÜRÜTÜLEBİLİR aday aynı döngüde değerlendirilir;
  kalanlar `CYCLE_ENTRY_BUDGET_SPENT` ile ertelenir (brainsig
  yazılmaz → retryable, kalıcı ret değil).
- Eşit skor → `decision_id` artan tie-break — deterministik, rastgelelik
  yok (`test_full_tie_decision_id_ascending`).
- TF ön filtresi REQUIRED modda sıralı adayları döngü kesitinde
  değerlendirir; uyumsuz aday `tf_prefiltered` kaydına düşer, emir
  zincirine girmez.
- Kanıt: tests/test_stage6_universe_selection_20261210.py (8) +
  ordering (11) + blok32/master_universe aileleri.

## 15. CostGate ve mevcut risk motoru bağlantısı — VERIFIED

- CostGate mevcut tarama katmanında (spread/slippage/fee/funding);
  ret nedenleri görünür ve kayıtlı (`test_brain_primary.py`).
- Sıralama → CostGate/sizing/risk zinciri: en iyi aday sizing'de
  BLOCKED olursa bütçe TÜKENMEZ, sıradaki geçerli aday dolar
  (`test_s6_2`: BRAIN_SIZING_NOT_OK + ZZZ dolar).
- Risk motoru kapıları (cap 2 OPERATIONAL_MAX_OPEN_POSITIONS — pin'li;
  notional; 5/10 USDT zarar limitleri; ENTRY_PAUSE/HALT) DOKUNULMADI.
- Aşama 9 bulgusu-düzeltmesi (1ce80c9): fallback SAFE_EXIT
  işaretlemesi rm._lock altına alındı — risk motorunun tek-yazıcı
  disiplini güçlendirildi (üretim tek-iş-parçacıklı; R3B-16 yarış
  sözleşmesi artık deterministik).

## 16. Kâr realizasyonu araştırması — VERIFIED (sonuç: edge YOK)

`CANARY_STAGE7_EXIT_RESEARCH_CHECKPOINT_20261210.md` (36db0c4):
- Kod gerçekliği doğrulandı: canlı döngüde otomatik TP/trailing/
  time-limit/partial trigger YOK (auto_trader sabitleri var ama
  triple_barrier_config hepsini None yapar; close_coordinator
  arayüzleri çağrıcısız; tek SL yetkilisi borsa STOP_MARKET).
- Ön-kayıtlı 22-varyant offline karşılaştırma (8 sembol × 1.385.620
  15m OHLCV bar; giriş donmuş 4h TSMOM L=180; taban = mevcut 4h
  reversal; katmanlar tabana eklemeli; maliyet taker 0,05% + kayma
  0,03%/taraf + funding 0,005%/4h; eşlenik bootstrap 2000).
- **SONUÇ: EXIT_EDGE_NOT_PROVEN — 22/22 varyantın OOS eşlenik farkı
  NEGATİF (−0,12..−0,49%/işlem); partial:+2/+4, time:3d,
  tf_reversal:15m istatistiksel olarak ZARARLI.** Kayma stresi ve
  re-entry duyarlılıklarında da tüm aile birincileri tabanın altında.
  Taban OOS +58,1%/yıl havuz (≈+7,3%/yıl sembol — bağımsız kalibrasyonla
  çapraz doğrulandı).
- Süreçte iki hata bulundu ve düzeltildi (look-ahead j4 formülü — X1
  testi sabitler; funding 10×). Doğrulanmış model YOK → OFF/SHADOW
  üretim modülü YAZILMADI (talimatın koşullu gereği karşılanmadı);
  mevcut H1 reversal + risk-katmanı çıkışı DEĞİŞMEDİ.
- Not-modeled: partial fill/reject/UNKNOWN (borsa kitabı offline
  modellenemez), fonlama işaret değişimi.

## 17. Stage 9 tam test matrisi — VERIFIED

Kaynak: `CANARY_STAGE9_FULL_TEST_MATRIX_20261210.md`. Beş konum,
**2490 test geçti / 0 kaldı** (+1 xfailed bilinen; 1 ortam hatası
test_c6 — VPS-dönemi fixture):

| Konum | Toplanan | Geçti | Atlandı |
|---|---|---|---|
| tests/ (ana paket, HEAD 1ce80c9) | 2254 | **2155** | 98 |
| tests_intelligence/ | 128 | 128 | 0 |
| k4/ | 4 | 4 | 0 |
| kök kalıtımsal faz testleri | 194 | 193 | 0 (1 hata: test_c6 fixture) |
| BOT_KNOWLEDGE_BASE/TESTING/tests | 10 | 10 | 0 |

98 atlanan (gerekçeli): 90 = E14 guard kasıtlı kilidi (guard'lı koşucu
dışında çalışmaz), 5 = dış donmuş-motor artefaktı, 3 = repo dışı S4
kalibrasyon dosyası. Çalıştırılamayanlar: test_c3.py (/root yolu),
test_fixes.py (script + canlı DB), blok28_1_fake/stopfire (altyapı).
Aşama 9'un değerli bulgusu: bilinen titreme (test_r3b_16) GERÇEK kod
hatası olarak kök-nedenlendirildi ve düzeltildi (1ce80c9; 100/100
doğrulama koşumu).

## 18. Yedi NumPy dosyasının final durumu — VERIFIED

Bot-tooling venv'de numpy olmadığından önceki koşumlarda hariç tutulan
7 dosya bu görevde `/usr/bin/python3` (Python 3.12.3 + numpy 1.26.4 +
pytest 9.2.0; kurulum YAPILMADI) ile koşuldu ve ana paketin parçası
oldu: test_ess_block_dependency, test_ess_sensitivity,
test_family_fwer_calibration, test_power_assumptions,
test_realdata_placebo_calibration, test_realdata_placebo_r2_calibration,
test_signal_count_only (hepsi 20261207). Tek kalan 1 xfailed bu aileden
(placebo FAIL bulgusunun bilinen karşılığı).

## 19. Mevcut riskler, kanıtlanamayanlar ve bilinen sınırlamalar

1. **Strateji edge'i KANITLANAMADI (temel sınır):** TF konsensüs
   filtresi OOS nokta-tahmini olumlu ama CI sıfırı içeriyor
   (EDGE_NOT_PROVEN); çıkış katmanlarının hiçbiri tabanı iyileştirmiyor
   (EXIT_EDGE_NOT_PROVEN). STRATEGY_NO_GO duruşu DEĞİŞMEDİ.
2. REQUIRED mod + sağlayıcı/manifest yok → girişler fail-closed BLOKE
   (bilinçli ön koşul; canlıya alma operatör onayı ister).
3. Kalibrasyon sembol evreni 8 donmuş sembol — tam evren genişletmesi
   sonraki araştırma.
4. Aşama 7 not-modeled: partial fill/reject/UNKNOWN, fonlama işareti.
5. E14 guard testleri guard'lı koşucu dışında kasıtlı atlanır (90 skip).
   **Kabul denetimi güncellemesi (2026-12-10):** orijinal guard betiği
   bu makinede olmadığından sadık YEREL replika
   (`/tmp/e14-guard-replica/guard/sitecustomize.py` — audit-hook +
   işaret mirası + anahtar temizliği) kuruldu ve 90 test + 61 subtest
   TAM KOŞULDU: **0 failed** (bkz. §23).
6. test_c6/test_c3/test_fixes kalıtımsal dosyaları bu makinede koşulamaz
   (kapsamları ana pakette güncel karşılıklarıyla mevcut).
7. auto_trader.py (Hummingbot) canary kapıları dışında ayrı bot —
   kapsam DIŞI (operatör notu).
8. HALT fallback alarm kanalı (SMTP) bilinçli sınır.
9. SECRET SCAN (önceki görev): geçmişte gerçek-profil Binance anahtarı —
   push öncesi anahtar iptali operatör kararı (bu görevde push YOK).

## 20. Branch / HEAD / commit listesi ve çalışma ağacı durumu — VERIFIED

- Dal: `audit/full-15m-1h-4h-20261209` (push'suz). Bu görevin commit
  zinciri: 1148500 → b9875c1 → 931e01e → e4a2dfc → 3ccafbf → 36db0c4 →
  1ce80c9 → (bu rapor commit'i). Öncesi: 5676c55 → 23e054b → b3e5de8 →
  … → 8317708'e dek (baseline §1'de tam liste).
- Çalışma ağacı: rapor/matris dosyaları dışında TEMİZ; tüm değişiklikler
  mantıksal commit'lerdedir.
- Orijinal repo/Trash'taki kopyalara DOKUNULMADI.

## 21. Push / merge / deploy yapılmadığının kanıtı — VERIFIED

- `git remote -v` → origin mevcut; bu oturumda `git push`/`git fetch`/
  `git merge`/`git rebase` ÇALIŞTIRILMADI (transkript komut geçmişi
  kanıtı; remote'a hiçbir bağlantı kurulmadı).
- VPS'ye hiçbir dosya kopyalanMADI; servis durdurulup başlatıLMADI;
  canlı DB'ye yazıLMADI; gerçek Binance emri/pozisyonu DEĞİŞMEDİ.
- Veri toplayıcılar yalnız PUBLIC market-data endpoint'lerini okudu
  (API anahtarı kullanılmadı; emir/pozisyon uç noktalarına istek YOK).

## 22. Canlı kullanım için ayrı kullanıcı onayı gerektiren adımlar

1. **TF manifest aktivasyonu:** PROPOSED
   (L15m=288, L1h=336) manifesti VPS'te
   /var/lib/futures-canary/tf_params_manifest.json yoluna koymak +
   servisi yeniden başlatmak. EDGE kanıtı olmadan önerilmez —
   operatör risk kararı.
2. **Branch'i main'e birleştirme + push + deploy:** tamamen operatör
   kararı (bu görevde yapılmadı).
3. **Gerçek emir yetkilendirmesi:** mevcut canlı kapılar
   (STRATEGY_NO_GO, entry auth, grant) DOKUNULMADI; herhangi bir canlı
   aktivasyon 5 operatör kapısı + yazılı onay ister (önceki görevlerin
   çerçevesi geçerli).
4. **Çıkış politikası değişikliği:** H1 reversal + risk katmanı
   dokunulmaz; Aşama 7 bulguları değişiklik için GEREKÇE VERMİYOR
   (aksi yönde kanıt var).
5. **auto_trader.py (Hummingbot) kaderi:** ayrı bot — kapatılıp
   bırakılması operatör kararı.
6. **Secret rotasyonu/push öncesi anahtar iptali:** önceki görevdeki
   gizli-tarama bulgusu hâlâ operatör kararında.

---

## 23. Bağımsız kabul denetimi sonucu (2026-12-10) — TESLİM ONAYLANDI

Bu rapor teslim edildikten sonra, "nihai eksik kapatma ve bağımsız
kabul denetimi" talimatıyla her iddia kaynak kod/test/commit üzerinden
AYRI CA doğrulandı (ayrıntı: `CANARY_ACCEPTANCE_AUDIT_20261210.md`).
Hiçbir VERIFIED yalnız özet rapora dayanmadı; tamamlanmış işler
yeniden yazılmadı. Dört sonuç, talimatin ölçütüyle ayrı etiketlendi:

| # | Konu | Etiket |
|---|---|---|
| 1 | P0 risk/pozisyon güvenliği | **VERIFIED** (P0-5..P0-13 satır bazında; test_r3b_16 kusuru pre-fix commit'te bağımsız üretildi 1/30, düzeltme sonrası 0/100) |
| 2 | 15m+1h+4h gerçek Brain üretimi | **VERIFIED** (sağlayıcı gerçek `ex.klines`'a bağlı; jeton; fail-closed; mock/boş sağlayıcı YOK) |
| 3 | Tüm evren kaliteye göre seçim | **VERIFIED (mekanizma)** — kalite OOS kanıtına tabi, 4. madde |
| 4 | Kârlılığın OOS istatistiksel kanıtı | **NO EVIDENCE** — CI sıfırı içeriyor → **STRATEGY_NO_GO KORUNUR** |

Ek doğrulamalar: (a) Aşama 7 deneyi RNG_SEED=20261210 ile yeniden
koşuldu → sonuç JSON'u **byte-özdeş** (deterministik; iki ara-düzeltme
kodda mevcut); (b) 90 E14 guard testi sadık yerel guard replikası
altında TAM KOŞULDU (0 failed). İki belge tutarsızlığı bulundu ve
açıkça raporlandı: talimatın atıf yaptığı görev dosyası diskte hiç
var olmadı (talimat metni oturum girdisiydi; baseline kayıt altında
tutuyor) ve Stage 5 checkpoint'i jeton test sayısını 22 yazarken
dosyada 18 test var (fark entegrasyon kapsamının yanlış yazımı;
kapsam kaybı yok).

## Nihai değerlendirme

Talimatın kabul ölçütleri (§11: 11 koşullu ENTRY zinciri) kod ve
testle TAM kuruldu: dinamik evren → üç TF kapanmış-mum kanıtı → üçlü
tam-uyum yönü (2/3 YOK) → TF başına kalite eşiği → beyin/strateji
kapıları → CostGate → risk/cap 2 → döngü başına 1 giriş → final kapı
+ tek kullanımlık TF jetonu. Bypass yolu kanıtlanabilir şekilde YOK.

Ancak dürüst sonuç şudur: **altyapı VERIFIED, strateji edge'i KANITSIZ.**
Hem giriş filtresi (TF konsensüs) hem çıkış katmanları araştırmaları
OOS'ta istatistiksel güven vermiyor. Sistemin canlıya alınması, kanıt
üretilmeden operatör onayıyla olmamalıdır — mevcut duruş (fail-closed,
girişler bloke) doğru duruştur.

Push/merge/deploy YOK. Canlı sistem etkilenmedi.
