# AŞAMA 4 CHECKPOINT — POZİSYON / STOP-LOSS / EMİR YAŞAM DÖNGÜSÜ (P0)

Görev: FUTURES CANARY tam denetim (talimat 8317708). Tarih: 2026-12-10.
Dal: `audit/full-15m-1h-4h-20261209` (push'suz, yerel).
Yöntem: 14 madde × (kod yolu + mevcut test kanıtı + boşluk taraması);
bağımsız okuma ajanı haritası + her kritik iddianın ana süreçte yeniden
doğrulanması.

## 1. Madde madde sonuç

| # | Madde | Kod yolu (canary_live.py) | Test kanıtı | Sonuç |
|---|---|---|---|---|
| 1 | ENTRY oluşturma | try_entry(2235): 4-durum kapı vektörü → _entry_blockers → _dynamic_sizing/_stop_precheck → entry_gate flock + _final_entry_gate → INTENT satırı (cid C281E{seq}) → _submit_exchange_order(2132) → _entry_submission_guard(2072) | blok31_entry_pipeline 22-24; entry_auth_5_5 T1/E6; master_universe_e2e; blok28_1_first_position | OK |
| 2 | UNKNOWN sonuç / körlemesine re-POST yok | canary_exchange._request_once UnknownResult(client_id); try_entry 2513-2522 O_UNKNOWN; _resolve_entry_order(3917, _entry_lock serileştirilmiş) | ena_remediation NoBlindRetry ×3; stage1_partial test_unknown_entry_never_reposts; stage7_network; write_idempotency; r3b_13 | OK |
| 3 | FILLED/PARTIALLY_FILLED | _on_entry_filled(2922) idempotency + notional cap'ler; _manage_partial_entry_remainder(4021) + _apply_entry_fill_growth; entry_fills defteri (canary_risk.note_entry_fill) + _confirm_entry_commission | entry_commission_accounting 01-08; fill_accounting_5_2; stage1_partial 8 test; ena_remediation | OK |
| 4 | Yerel ↔ borsa eşleştirme | startup_reconcile(976) unowned/flat/drift; _drift_check(5248) FLAT_UNRESOLVED/SIZE_MISMATCH/UNOWNED_POSITION + latch; _position_risk_map | master_universe_e2e 3+2 test; forensic_fixes drift throttle; p0 C5/C8; flat_reconcile_v3 | **BOŞLUK → DÜZELTİLDİ** (aşağıda) |
| 5 | SL oluşturma | _place_protection(3061): taze positionRisk ÖNCE (fail-closed P_PENDING), gerçek miktar, stop bütçesi (canary_stop_risk), STOP_MARKET closePosition=true MARK_PRICE, -2021/-2011 sınıflama → P_FAILED + risk çıkışı, hemen doğrulama | stop_integrity_5_4 I1-I6/I9/I15; c4_execution_audit; blok28_1_protection | OK |
| 6 | SL tip/miktar doğrulama | _verify_protection_order(3190): alan-birebir (symbol/side/type/workingType/closePosition + trigger eşitliği); algoStatus==NEW; _stop_contract_check sayısal sözleşme → uyumsuzluk P_FAILED + STOP_CONTRACT_MISMATCH çıkışı; closePosition=true ile miktar ASLA birleşmez | stop_integrity I10/I11/I14; stage2_protection 13 strict test; blok28_1 closeposition testi | OK |
| 7 | closePosition / reduce-only sözleşmesi | koruma: close_position=True(3163) → PROTECT sınıfı (auth'tan bağımsız); çıkış: _submit_exit(3396) reduce_only=True MARKET(3428); -2022 → yeniden sorgu, re-POST yok | entry_auth_5_5 sınıflandırma doğruluk tablosu + E3/E5/T17-18; inc11_sol; blok28_1 flip exit | OK |
| 8 | Algo durum makinesi | P_PENDING/P_VERIFIED(yalnız doğrulamada)/P_FAILED/P_TRIGGERED/P_CANCELED/P_CLEANUP; _verify_protections(30 sn) → _verify_protections_one per-pozisyon izolasyon | blok28_1_protection 4 test; stage2 verification-recovers; r3_protection_fail_closed matris | OK |
| 9 | Stop borsada mevcut mu | open_algo_orders taraması + query_algo_order yedeği; okunamadı → False (fail-closed) + protection_unverifiable latch | blok28_1 2 test; master_universe unreadable; stop_integrity I6; p0 C2 | OK |
| 10 | Kapanışta koruma temizliği | _finalize_close(3523) CLOSED+P_CLEANUP aynı işlemde; _cleanup_protection_verified(3763): -2011 sorgu-kanıtlı, TRIGGERED/FILLED → _finalize_algo_terminal + _verify_linked_order strict; cancel→re-query yarışı; UnknownResult → pending kalır; recover_pending_protection_cleanups restart+risk_tick taraması | protection_cleanup_recovery 12; transaction_triggered 18; algo_filled 15; blok28_1 leftover+race | OK |
| 11 | Restart mutabakatı | startup_reconcile: pr_map+orders+algos (-2015 → FAIL_CLOSED), askıda INTENT/UNKNOWN/FILLED çözümü, temizlik kurtarma, latch'ler; _repair_missing_live_pos_row(4175): cid C281P{pos_id} borsada ara → onar+yönet/doğrula; yok → P_FAILED + reduce-only çıkış | stage1_partial CrashRecovery 5; protection_cleanup 2; p0 C5; blok28_1_outage 2 | OK |
| 12 | Mükerrer close/ENTRY engeli | _finalize_close CAS `WHERE status IN ('OPEN','SAFE_EXIT')` rowcount!=1 → geri al (3574); initiate_risk_exit in-flight erken dönüş; _progress_exit yalnız TERMİNAL emirden yeni intent; try_entry sinyal tüketimi + flock + WorkerLock + pozisyon rezervasyonu | fallback_bypass 4; actual_orderid_cas; r3b_15-18; inc11_sol 11; operational_cap 2; multiprocess 1; stage3_brain 11 | OK |
| 13 | Borsa miktarı ↔ yerel fark | okuma daima positionRisk; çıkış miktarı = abs(amt) (defter değil); koruma gerçek tutarı kapsar; _apply_entry_fill_growth rowcount CAS ile defteri büyütür; SIZE_MISMATCH tespit+latch (otomatik düzeltme YOK — bilinçli fail-closed) | blok28_1 exchange_qty; stop_integrity I2; stage1 growth 3; r3b_12; c4 rounding sweep | OK |
| 14 | Kısmi kapanış + doğrulanmış kalan | _progress_exit(4201): X_UNCONFIRMED → taze positionRisk; X_UNKNOWN + -2011 → intent kapanır + flat kontrol / X_UNCONFIRMED (körlemesine POST yok); -2011 DIŞI → aşama-etiketli bekleme; FILLED+hâlâ açık → partial_remainder yeni intent (cid C281X{pos}n{attempt}); yalnız önceki emir TERMİNAL ise | blok28_1 3 test; r3b_14; inc11; inc121 | OK (−2011 gölgeleme regresyonu bu oturumda düzeltildi — bkz. P0 checkpoint) |

Talimatın özel sözleşmeleri (madde 162): borsada pozisyon duruyorsa yerel
"kapandı" diyemez (CAS + _check_flat_and_finalize borsa kanıtı); kapatma
emri gönderildi = kapandı DEĞİL (X_UNCONFIRMED); UnknownResult'ta körlemesine
MARKET yok (client_id çözümleme); reduce-only idempotency; uydurma miktar
yok; stop doğrulama başarısızlığı → olay + fail-closed; tek sembolün koruma
hatası diğerlerini durdurmaz (Aşama 2.2.E izolasyonu). Hepsi kod ve testle
doğrulandı.

## 2. Bulunan boşluk ve düzeltme (Madde 4)

**Boşluk:** `startup_reconcile` SIZE_MISMATCH dalı (eski 1023-1026) yalnızca
`rec["drift"]` kaydı yazıyordu — **latch YOKTU**. Giriş kilidi ilk
`_drift_check`'e (~5 sn) dek yoktu; oysa aynı fonksiyonun tüm diğer
anomalileri (unowned pozisyon/state_unknown/unowned emir) anında latch'liydi.
Ek kusur: startup karşılaştırması TAM EŞİTLİK (`!=`) iken sürekli denetim
toleranslıydı (float gürültüsünde yanlış kayıt).

**Düzeltme (canary_live.py, commit'leniyor):**
- tolerans sürekli denetimle BİRBİRİ AYNI (`abs(amt)*1e-6 + 1e-12`)
- SIZE_MISMATCH artık `unowned_position_seen` latch'ini set ediyor (sürekli
  denetimle AYNI kilit — temiz _drift_check kanıtıyla açılır)
- rec kaydına `kind: "SIZE_MISMATCH"` etiketi eklendi

**Yeni testler** (`tests/test_startup_size_drift_latch_20261210.py`, 4 test):
S1 anında latch + NİHAİ kapı fiziksel POST kesintisi (risk_tick çağrılmadan);
S2 tolerans-içi float gürültüsü latch ÜRETMEZ; S3 temiz startup kanıtı
önceden set edilmiş latch'i çözer; S4 ortak kilit — borsa düzelince temiz
_drift_check açar. İlgili aileler 93/93; tam suit ayrıca raporlanıyor.

## 3. Test sonuçları
- Yeni: **4/4**; reconcile/drift aileleri: **93/93**
- TAM SUİT (7 numpy bağımlı dosya hariç — venv'de numpy yok, bilinen
  ortam farkı): **1983 passed / 0 failed** / 98 skipped / 19 subtests
  (486 sn)
- flake8 (--max-line-length=100): yeni dosya **0 ihlal**

## 4. Kalan riskler
- SIZE_MISMATCH otomatik düzeltilmez (yalnız tespit+blok) — bilinçli
  fail-closed tasarım, operatör kararı bekler
- Yeniden yerleştirilen koruma (_verify_protections_one) borsa reddederse
  P_FAILED → risk çıkışı zinciri devreye girer; bu zincirin -2015 davranışı
  Aşama 2 C7 ile test edildi
- Bilinen flaşko: test_r3b_16 (paralel yük)

## 5. Sonraki adım
Aşama 5 (P1): 15m+1h+4h üçlü ortak yön kuralı — Brain tek karar motoru,
2/3 çoğunluk YASAK, eski H1-only/legacy yolların bypass etmediğinin kanıtı.
