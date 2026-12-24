# CANARY V2 — Koruma/SL/TP/Risk Test Denetimi (BÖLÜM 2, 2026-12-23)

**Görev:** Gerçek para hazırlık planı BÖLÜM 2 (2.1–2.4).
Kural: mevcut testleri silme/gevşetme/atla YOK — hiçbiri
değiştirilmedi. Yeni testler sentetik/offline/deterministik.

---

## 2.1 — Test envanteri (özet)

tests/ dizini 188 girdi. Görevle ilgili koruma/risk test ailesi 33
dosya (tam liste results/protection_test_matrix.json'da dosya
düzeyinde). Ana bloklar: blok25 (fail-closed matrisi, orphan killer,
preopen SL, risk checklist), blok26-28 (yürütme denetimi, risk exit,
total halt, likidasyon), inc serisi (SL status/coverage, orphan,
integration, acceptance), 5.4/5.5 aşamaları (stop bütünlüğü, entry
yetkilendirme), P1/P1b2 (deadlock, TOCTOU yarışı), E1/ENA (çıkış
politikası, flat reconcile), C3 (watchdog).

## 2.2/2.4 — Senaryo matrisi (VAR / KISMİ / YOK)

| # | Senaryo | Durum | Kanıt (dosya: satır) |
|---|---|---|---|
| SL-1 | SL yerleşim/doğrulama, -2013, TOCTOU, deadlock | **VAR** | test_f1_sl_verify; test_k3_sl_placement:37+; test_inc111_sl_coverage; test_inc10_sl_status:51; test_sl_intent_race:48-83; test_sl_intent_multiprocess:35; test_c1_order_ids:49; test_protection_verify_deadlock_p1; test_protection_race_p1b2; test_stop_integrity_5_4 |
| TP-1 | TP/kısmı çıkış/trailing/time-stop | **VAR** | test_e1_exit_policy:22-34; test_inc3_inc9:22; test_blok28_1_risk_exit:157; test_blok28_1_total_halt:153; test_close_coordinator; test_exit_research:150 (sim) |
| FC-1 | Protection fail-closed (R3/S6b) | **VAR** | test_r3_protection_fail_closed:94-667 (tam matris); test_blok25_fc_protection_flag; test_inc10_sl_status; test_blok28_1_risk_exit:183 |
| IB-1 | Intrabar stop / mark−contract | **VAR** | test_intrabar_stop_20261205:139-284; test_blok28_1_risk_exit:290 |
| OR-1 | Orphan/algo/recovery/WAL | **VAR** | test_inc8_orphan:63; test_blok25_fd_orphan_killer:95+; test_algo_filled_verification:97; test_protection_cleanup_recovery:115+; test_real_constructors_ci:68; test_blok28_1_total_halt:176/259 |
| KS-1 | Kill-switch/latch temizliği (§3.7) | **VAR** | test_fc_global_protection_latch:130-224; test_blok28_1_total_halt:92/208; test_canary_watchdog; test_r3:667 |
| FE-1 | Fencing/split-brain (R-03) | **KISMİ** | test_r03_fencing_drill_20261222 (YENİ, 4 test) + test_b1_bypass + test_multiprocess_two_slot_atomicity |
| MC-1 | Margin-call exhaustion (A3) | **KISMİ** | test_canary_account_uds:183; test_blok28_1_liquidation; test_a3_a8_operator_drills (YENİ, sözleşme tatbikatı) |
| OP-1 | Operatör-yanıt-yok (A8) | **KISMİ** | test_a3_a8_operator_drills (YENİ, gerçek watchdog kodu) |
| RE-1 | Reconcile + CAPITAL_RELEASED close-proof | **KISMİ** | test_flat_reconcile_v3:157-323; test_canary_account_reconcile; test_stage2_protection_reconciliation; watchdok TestReconcilePositions — close-proof zinciri KODDA YOK |

**Sayı: VAR 6 / KISMİ 4 / YOK 0.**

## 2.3 — Bu görevde YAZILAN testler (13)

### tests/test_r03_fencing_drill_20261222.py (4 test) — R-03 tatbikatı
İki yazıcı senaryosu ÜRETİM flock protokolüyle (entry_gate_flock +
canary_live.entry_gate aynı kilit dosyası):
1. `test_entry_auth_and_live_share_lock_file` — iki modülün kilit yolu
   özdeş (tek-yazıcı protokolü; aksi halde gerçek split-brain).
2. `test_second_writer_fail_closed_while_holder_alive` — A tutarken B
   `TimeoutError` alır; emir yoluna giremez.
3. `test_holder_crash_kernel_releases_and_recovery_proceeds` — A
   `os._exit(137)` ile ölür (unlock YOK); çekirdek flock'u bırakır, B
   kapıyı alır (recovery operatörsüz ilerler).
4. `test_clean_release_allows_next_writer` — temiz bırakma sonrası
   sıradaki yazıcı.

**Bilinçli kalıntı (test kapsamı dışı, beyan):** flock epoch/lease
tabanlı fencing DEĞİLDİR — kilit kaybından sonra eski sahibin borsaya
havada olan emrinin geçersiz kılınması YOK. R-03'ün bu yarısı A5'e
bağlı olarak G5'te açık kalır; bu rapor onu kapatılmış göstermez.

### tests/test_a3_a8_operator_drills_20261222.py (9 test)
**A3 margin-call exhaustion (5 test, SÖZLEŞME TATBİKATI — üretim
kod değil):** D1-D7 paketindeki `margin_call_response` alt şemasının
yürütülebilir özeti: REQUIRED alan doğrulaması (0/None → ValueError;
sayı uydurma yok), deneme tavanı, son tarihin tavanı kesmesi, tükenmenin
tam-pozisyon acil azaltmayı TAM BİR KEZ tetikleyip kilitlemesi,
denemeler arası interval. Sahte saat — gerçek zaman/rastgelelik yok.

**A8 operatör-yanıt-yok (4 test, GERÇEK canary_watchdog kodu):**
ARMED config + drift → 2 çevrimde `RECONCILE_FAIL` terminal + P0
`OPERATOR_KILL_DECISION`; operatör sessizken 5 çevrim + drift çözülse
bile terminalde kalır; eylem kümesi yalnız ALARM/OPERATOR_KILL_DECISION
(otonom kill/restart YOK); çıkış yalnız `operator_reset()`.

Sonuç: **13 passed** (pytest, 2026-12-23).

## Kısmi kalanların kapı etkisi

- FE-1 epoch fencing, MC-1 üretim merdiveni, OP-1 sayısal politika,
  RE-1 CAPITAL_RELEASED close-proof: dördü de **G5'i bloklar**.
  MC-1/OP-1 sayısal alanları operatör kararı gerektirir (uydurma sayı
  yasak); RE-1 kodun hiç yazılmamış olması nedeniyle yeni iş öğesidir
  (Net-Profit Rotation'un ön koşulu). Bu dört boşluk kapatılmadan G5
  PASS alamaz → pilot yasak (§28.13).

## Kanıt tablosu

| İddia | Dosya | Alan/satır | Değer |
|---|---|---|---|
| Senaryo matrisi | results/protection_test_matrix.json | categories | 10 kategori: 6 VAR / 4 KISMİ / 0 YOK |
| Yeni test sayısı | results/protection_test_matrix.json | summary.new_tests | 13 |
| Yeni test sonucu | results/protection_test_matrix.json | summary.new_tests_result | 13 passed |
| Silinen/gevşetilen test | results/protection_test_matrix.json | summary.deleted_or_weakened | 0 |
| Fencing tatbikatı | tests/test_r03_fencing_drill_20261222.py | 4 test | passed |
| A3/A8 tatbikatı | tests/test_a3_a8_operator_drills_20261222.py | 9 test | passed |
| Close-proof kod yokluğu | tests/ + kök *.py grep 'CAPITAL_RELEASED\|close_proof' | eşleşme | 0 dosya |

## DOĞRULANMADI

- 188 dosyalık envanterin tamamı satır satır okunmadı; dosya adı +
  sınıf/fonksiyon imzaları + hedefli grep ile sınıflandırıldı.
  Yanlış etiket riski: düşük ama sıfır değil.
- Tam regresyon bu bölümde çalıştırılmadı (BÖLÜM 6'da tek seferde
  koşulacak: results/regression_g6.txt).
