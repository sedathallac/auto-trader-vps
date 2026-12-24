# CANARY V2 — BÖLÜM 4: Koruma/OMS/Risk Bütünlüğü (G5 öncesi, 2026-12-23)

**Kaynak:** spec/inputs/SOURCE_2.10_IMMUTABLE.md §12.6 (satır 897+),
§3.7 (satır 325+), §12.7, §13.2–13.5. Yerel, çevrimdışı, deterministik.
Kural: FAIL varsa pilot'a geçiş yasak (§G5).

---

## 4.1 — §12.6 fail-closed matrisi tam kapsam denetimi

Tam matris: **results/risk_oms_integrity_matrix.json** (12 satır, her
satır: new-entry/existing davranış + test kanıtı dosya:satır + açık).

| §12.6 satırı | Durum | Öne çıkan kanıt |
|---|---|---|
| Recorder gap/queue overflow | KISMİ | test_blok28_1_outage:46-203; kayıt-tarafı testleri takipsiz dosyalarda |
| Book unsynchronized | VAR | test_blok28_1_risk_exit:183; test_intrabar_stop:239-268 |
| Clock drift/recvWindow | VAR | test_stop_integrity_5_4; test_blok27_5_timestamp_integrity |
| Private stream disconnected | VAR | test_feed_recovery_full_reconcile; test_canary_account_reconcile:90-95 |
| Unknown order/cancel/amend | VAR | test_c1_order_ids:49; test_actual_orderid_cas; risk_exit:110 |
| **Fee/funding unknown** | **YOK** | dedike test BULUNAMADI — üretim politikası kanıtsız |
| Calibration/model drift | KISMİ | test_dynamic_sizing_5_3:226 (yalnız boyut küçülmesi) |
| Watchdog heartbeat stale/latch | VAR | test_canary_watchdog; fc_global_protection_latch |
| OMS/WAL/disk | VAR | test_real_constructors_ci:68; stage6_brain_db_integrity |
| MARGIN_CALL | KISMİ | UDS çözümleme VAR; üretim yanıtı YOK (A3) |
| Exchange symbol halt | KISMİ | halt_state fail-closed VAR; D6 runtime sınırlı |
| API 429/418 | VAR | test_stage_c_account_gate_request_budget; stage7_resilience |

**Sayı: VAR 7 / KISMİ 4 / YOK 1.** Her hata yolunda new-entry=Disabled
(unötr) davranışının test kanıtı VAR olan 7 satırda; KISMİ olanlarda
kısmi kanıt; fee/funding-unknown satırı hiç kanıtsız.

## 4.2 — Fencing/split-brain drill (R-03): KISMİ-PASS

tests/test_r03_fencing_drill_20261222.py (BÖLÜM 2'de yazıldı, 4 test,
geçti): iki yazıcı gerçek flock protokolüyle — ikinci yazıcı
fail-closed, çöküşte çekirdek kilidi bırakıyor, recovery operatörsüz
ilerliyor; entry_auth ↔ canary_live aynı kilit dosyası (protokol
kimliği doğrulandı).

**Kalan açık (beyan):** epoch/lease fencing YOK — kilit kaybından sonra
eski sahibin borsaya havada giden emrinin geçersiz kılınması
mekanizması tasarlanmadı (A5 tasarımıyla bağlı). R-03'ün bu yarısı
açıktır → G5 bloklayıcı.

## 4.3 — Recovery/uzlaştırma tatbikatı: PASS

- Restart/WAL: test_blok28_1_total_halt:176 (restart halt'ı korur);
  test_real_constructors_ci:68 (WAL).
- Orphan emir/algo: test_inc8_orphan; test_blok25_fd_orphan_killer;
  test_algo_filled_verification (orphan algo dolum doğrulaması).
- Geç fill: test_flat_reconcile_v3_entryprice:162-206 (gerçek fill ts +
  VWAP; tekrarlı mutabakat çift kayıt YOK); kısmı/çok-kapatma ÇÖZÜMSÜZ
  (fail-closed, :246-266).
- Recovery sırası: test_blok28_1_outage:107 (recovery reconcile'dan
  ÖNCE giriş yok); :137 (POSITIONRISK düşükken giriş blok);
  :203 (outage sırasında borsa-tarafı koruma çalışır).

## 4.4 — Kill-switch + latch temizliği (§3.7): PASS (bir granülarlik notuyla)

- Total halt: −%10 → tüm pozisyon çıkışı + restart korunumu +
  operatör release'siz giriş YOK (test_blok28_1_total_halt:92-226).
- Latch temizliği: yalnız TAM doğrulama turuyla (fc_global_protection_
  latch:202 recovery roundtrip; kısmi sorgu başarısızlığı latch'i
  tutar :130).
- Operatör yokluğu: terminal durum yalnız operator_reset ile çıkar
  (test_a3_a8_operator_drills — YENİ; watchdog terminal-içinde-kalma
  + otonom eylem yasağı doğrulandı).
- **Not:** §3.7'nin latch kapsam ayrımı (GLOBAL/ACCOUNT/SYMBOL/SIDE) ve
  sebep-bazlı temizlik granülerliği üretim latch'inde tam
  karşılanmayabilir (tek-dosya global latch) — ayrıntı denetimi gerekir.

## 4.5 — PASS/FAIL ölçümü

**G5 hükmü: FAIL — pilot'a geçiş YASAK.** Bloklayan açık kalemler
(results/risk_oms_integrity_matrix.json → gate_assessment):
1. epoch/lease fencing (R-03 yarısı) uygulanmadı;
2. üretim margin_call_response merdiveni (A3) kodda yok;
3. A8 operatör-yanıt-yok sayısal politikası kodda yok;
4. CAPITAL_RELEASED close-proof zinciri (§14.7) kodda hiç yok;
5. fee/funding-unknown fail-closed politikası (§12.6 satır 6) kanıtsız.

Bu beş kalemin 1–4'ü BÖLÜM 1 matrisiyle tutarlı (A3/A5/A7/A8 PARTIAL,
close-proof yok); 5'i bu bölümde yeni tespit edildi.

## Kanıt tablosu

| İddia | Dosya | Alan | Değer |
|---|---|---|---|
| §12.6 kapsamı | results/risk_oms_integrity_matrix.json | section_12_6_matrix | 12 satır: 7 VAR / 4 KISMİ / 1 YOK |
| Fencing drill | tests/test_r03_fencing_drill_20261222.py | 4 test | passed (KISMİ-PASS; epoch yok) |
| A3/A8 drill | tests/test_a3_a8_operator_drills_20261222.py | 9 test | passed |
| G5 hükmü | results/risk_oms_integrity_matrix.json | gate_assessment.G5_verdict | FAIL — pilot yasak |
| Bloklayan sayısı | results/risk_oms_integrity_matrix.json | gate_assessment.blocking_gaps | 5 |
| Spec kaynağı | spec/inputs/SOURCE_2.10_IMMUTABLE.md | §12.6 satır 897-912 | doğrudan okundu |

## DOĞRULANMADI

- §12.6 satır kanıtları dosya adı + sınıf/fonksiyon imzası +
  hedefli grep ile eşleştirildi; her testin içerik düzeyinde satır
  satır doğrulaması yapılmadı (yanlış etiket riski düşük).
- Latch kapsam granülerliği (§3.7 GLOBAL/ACCOUNT/SYMBOL/SIDE) kod
  okumasiyle doğrulanmadı — not olarak bırakıldı.
- Bu bölümün drill'leri sentetik/offline; gerçek süreç çökertme
  (kill -9 canlı süreç üzerinde) yapılmadı — alt süreç os._exit(137)
  ile simüle edildi.
