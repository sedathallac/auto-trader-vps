# CANARY V2 — G5 KAPATMA PLANI (BÖLÜM B, 2026-12-23)

Worktree: `~/canary-v2-strategy-p0-closure-20261220-worktree`, dal
`spec/strategy-p0-closure-20261220`, taban `1208297`. Push YOK.
Kaynak: `results/risk_oms_integrity_matrix.json` →
`gate_assessment.blocking_gaps` (5 kalem). Spec:
`spec/inputs/SOURCE_2.10_IMMUTABLE.md` (satır no bu dosyadan).
Canlı emir YASAK; "canlıya hazır" ifadesi bu raporda YOK.

Plan tablosu (makine-okunur): `results/g5_closure_plan.json`.

---

## B1 — Spec referansları (ne isteniyor, satır no ile)

| Bloklayıcı | Spec satırları | Gereksinim (özet) |
|---|---|---|
| 1. epoch/lease fencing | §3.6 s.319-323; §3.4 s.305; §3.3 s.285-287; §12.1 s.829; manifest s.1765-1766; §23.2 s.2073 | Tek OMS signer lideri; monoton epoch; eski lease dolsa bile yeni epoch geçerli olmadan signer emir gönderemez; `fencing_epoch` zorunlu alan |
| 2. `margin_call_response` merdiveni (A3) | §12.6 s.910; §14.1 s.1056; §14.2 s.1102,1109-1111; §14.6 s.1220; §12.2 s.854 | MARGIN_CALL → entry disabled; risk azaltma dene; kabul≠fill; ret/overload → PROTECTION_FAILED/degraded; otomatik top-up YOK |
| 3. A8 operatör-yanıt-yok sayısal politikası | §3.8 s.347; §17.2 s.1349; §12.1 s.830; manifest s.1778-1779; §20.5 s.1964 | Operatör SLA preregister; yanıt yoksa risk büyütülmez, entry disabled, exchange-side protection izlenir; watchdog kendi başına emir göndermez |
| 4. `CAPITAL_RELEASED` close-proof (§14.7) | §14.7 s.1224-1237; §14.2 region A s.1116-1131; §3.2 s.257-281; §8.5 s.623-629; §23.2 s.2071,2083 | Altı guard (s.1230-1235) + idempotency (s.1235); PROVISIONAL PnL sermaye bırakmayı engellemez; PROVISIONAL pozitif PnL risk bütçesini büyütmez (s.1237) |
| 5. fee/funding-unknown (§12.6 s.906) | §12.6 s.906; §12.1 s.833; §8.1 s.589,591; §8.2 s.595; §8.6 s.633-635; §11.7 s.810 | New entry: Disabled affected symbol; existing: Continue protected management; conservative reserve; feeBurn false beklenir; üst sınır yoksa sabit sayı uydurulmaz |

---

## B2 — Bloklayıcı başına kapatma tablosu (özet)

| # | id | Bloklayıcı | Mevcut durum (kanıt) | Kapatma tasarımı (modül/fonksiyon) | İş | Operatör kararı? |
|---|---|---|---|---|---|---|
| 1 | G5-B1 | epoch/lease fencing (R-03 yarısı) | `tests/test_r03_fencing_drill_20261222.py` (4 test, KISMİ-PASS); `canary_entry_auth.py:405,412` flock; `fencing_epoch` üretim kodu 0 eşleşme | `canary_oms_fencing.py`: `FencingEpochStore.bump/current`, `check_permit_epoch`, `stale_leader_cannot_sign`, `signer_submit` | L | **EVET** — `oms_fencing_method`, `leader_lease_ttl_ms`, `fencing_epoch_source` (manifest REQUIRED s.1764-1766) |
| 2 | G5-B2 | `margin_call_response` merdiveni (A3) | `canary_account_uds.py:227-243` olay çözümleme; `tests/test_a3_a8_operator_drills_20261222.py` MarginCallResponseDrill (SPEC DRILL, üretim değil); üretim merdiveni YOK | `canary_margin_call_response.py`: `MarginCallResponder.on_margin_call / next_action / on_reduce_accepted / on_reduce_rejected` + `canary_account_uds.py` köprü | M | **EVET** — `margin_call_response.max_attempts`, `retry_interval_ms`, `total_deadline_ms` (≤ `t_degraded_max_ms`), `exhaustion_target` |
| 3 | G5-B3 | A8 operatör-yanıt-yok sayısal politikası | `canary_watchdog.py:43,281,388-398`; `tests/test_a3_a8_operator_drills_20261222.py` (9 test); sayısal alan YOK | `canary_operator_policy.py`: `validate_operator_unreachable_policy`, `on_operator_unreachable`, `loss_threshold_breach` | M | **EVET** — `operator_unreachable_policy.max_accepted_loss_usdt`, `treat_as`, `operator_response_sla_seconds`, `alarm_escalation_sequence` |
| 4 | G5-B4 | `CAPITAL_RELEASED` close-proof (§14.7) | `grep CAPITAL_RELEASED/close_proof` → 0 dosya (CANARY_V2_PROTECTION_TEST_AUDIT_20261222.md:92) | **YAZILDI:** `canary_capital_release.py` `evaluate_capital_release` (s.74), `pnl_provisional_allows_capital_release` (s.155), `provisional_positive_pnl_creditable` (s.169) + 6 test | S-M | **HAYIR** (s.906/s.1230-1235 metni doğrudan; sabit sayı yok) |
| 5 | G5-B5 | fee/funding-unknown fail-closed (§12.6 s.906) | `grep fee_unknown/funding_unknown` → 0 üretim; yalnız `tools/hyp001/net_prelim.py` araştırma; `canary_exchange.py:403` `commission_rate()` var | **YAZILDI:** `canary_fee_funding_gate.py` `evaluate_fee_funding` (s.141), `_fee_known` (s.79), `_funding_known` (s.96), `_conservative_reserve` (s.116) + 7 test | S | **HAYIR** (§12.6 s.906 metni doğrudan; sabit sayı yok) |

## B3 — Neden 4 ve 5 seçildi (sonuç: 2 kalem kod + test)

- **B4 (close-proof):** saf, offline, karar-to-sözleşme tam (§14.7 s.1230-1235
  altı guard + idempotency + s.1237 ortogonallik). Hiçbir sayısal operatör alanı
  gerektirmez; tüm girdiler kanıt özlüğüyle verilir. Mevcut dosyaları
  değiştirmez (minimal değişiklik).
- **B5 (fee/funding-unknown):** §12.6 s.906'nın iki kolu tek karar
  fonksiyonunda; `feeBurn=False` (§8.2 s.595) ve "üst sınır yoksa sabit sayı
  uydurma" (§8.6 s.635) kuralları ile uyumlu. Sayısal operatör alanı yok.
- Kalan 3 kalem: B1 tasarım işi (A5 + manifest alanları), B2/B3 manifest
  REQUIRED sayısal alanları operatör kararı gerektirir → plan düzeyinde.

## B4 — Yazılan kod + test (B3 sonucu)

Yeni dosyalar (mevcut dosya DEĞİŞTİRİLMEDİ):

| Dosya | Rol | sha256 (ilk 16) | Satır |
|---|---|---|---|
| `canary_capital_release.py` | §14.7 close-proof saf guard | 075b9bc8b3dda311 | 173 |
| `canary_fee_funding_gate.py` | §12.6 s.906 fee/funding-unknown saf karar | a0c1ed155d96c1d5 | 202 |
| `tests/test_capital_release_close_proof_20261223.py` | 6 test (deterministik, offline) | 8080349f48ebee65 | 119 |
| `tests/test_fee_funding_unknown_gate_20261223.py` | 7 test (deterministik, offline) | ae7d864b659aefd4 | 134 |

Test koşumu (yalnız ilgili dosyalar; tüm tests/ paketi ÇALIŞTIRILMADI):

```
python3 -m pytest tests/test_capital_release_close_proof_20261223.py \
                       tests/test_fee_funding_unknown_gate_20261223.py -q
→ 13 passed in 1,10 s
```

flake8 (--max-line-length=100) 4 dosya: temiz. `scripts/import_all.py` ve
`scripts/lint_ratchet.py --check` yeni dosyalar için ihlal ÜRETMEDİ (mevcut
kırmızılar önceden-var: takipsiz `tests/test_market_data_recorder_*.py` +
`.venv-bench/`). Mutasyon sağlaması (kopyada `ok = True` + `unknown = False`
→ 7 failed / 6 passed): testler guard mantığını gerçekten yakalıyor.

## B5 — Kanıt tablosu (iddia → dosya → alan → değer)

| İddia | Dosya | Alan | Değer |
|---|---|---|---|
| 5 bloklayıcı kaynaktan | results/risk_oms_integrity_matrix.json | gate_assessment.blocking_gaps | 5 kalem (kopyalandı) |
| Plan 5 kalem | results/g5_closure_plan.json | items (len) | 5 |
| Kodlanan 2 kalem | results/g5_closure_plan.json | summary.implemented_ids | ["G5-B4", "G5-B5"] |
| Plan-düzeyi 3 kalem | results/g5_closure_plan.json | summary.plan_only_ids | ["G5-B1", "G5-B2", "G5-B3"] |
| Yeni test sayısı | pytest --collect-only | 2 dosya | 13 |
| Test sonucu | pytest -q (2 dosya) | çıktı | 13 passed, 0 failed |
| Yeni modül sayısı | results/g5_closure_plan.json | summary.new_modules | 2 |
| §14.7 guard sayısı | canary_capital_release.py | evaluate_capital_release | 6 guard + idempotency |
| §12.6 s.906 iki kol | canary_fee_funding_gate.py | NEW_ENTRY_DISABLED / EXISTING_CONTINUE_PROTECTED | "Disabled" / "Continue protected management; conservative reserve" |
| Operatör kararı gereken | results/g5_closure_plan.json | items[].operator_decision_required | B1=true, B2=true, B3=true, B4=false, B5=false |
| G5 hükmü (sonra) | results/g5_closure_plan.json | summary.G5_verdict_after | HÂLÂ FAIL — canlı emir YASAK |

## B6 — Açık kalanlar (dürüst beyan)

1. **Entegrasyon YOK:** `canary_capital_release.py` ve `canary_fee_funding_gate.py`
   saf karar katmanı olarak eklendi; `canary_risk.py` / `canary_live.py` /
   `canary_account_reconcile.py` gibi üretim akışına BAĞLANMADI (görev: mevcut
   dosya değişikliği minimized). Canlıya geçiş için bu entegrasyon ayrı iş.
2. **B1/B2/B3 açık:** epoch fencing tasarımı (A5), margin_call_response üretim
   merdiveni ve A8 sayısal politika yalnız plan düzeyinde; operatör kararı
   (manifest REQUIRED alanları) olmadan kapatılamaz.
3. **G5 hükmü değişmedi:** FAIL. Canlı emir YASAK; "canlıya hazır" ifadesi
   kullanılmadı.
4. Bağımsız reviewer doğrulaması YOK; tüm sayılar dosya+alan+komut çıktısından.

## DOĞRULANMADI

- Spec referans satır numaraları `SOURCE_2.10_IMMUTABLE.md` okumasından
  alındı; bağımsız satır-doğrulaması yapılmadı.
- `canary_entry_auth.py:405,412` ve `canary_account_uds.py:227-243` gibi
  mevcut kanıt satırları grep ile eşleştirildi; üretim akışına etkisi
  ölçülmedi.
- Modül entegrasyonu yapılmadığı için gerçek çağrı zincirinde çalışma
  kanıtı YOK (yalnız izole birim testleri).

---

## BÖLÜM B2 (2026-12-23, bu ek) — B1/B2/B3 karar katmanları + orkestratör

**Commit'ler:** `c3539ab` (B1/B2/B3 modülleri + 15 test), `c09a000`
(canary_g5_gate orkestratör + 7 test).

### Yeni modüller (saf karar katmanı; ağ/DB/saat YOK)

| Bloklayıcı | Modül | Satır | Test |
|---|---|---:|---:|
| G5-B1 epoch/lease fencing | `canary_oms_fencing.py` | 194 | 7 |
| G5-B2 margin_call_response | `canary_margin_call_response.py` | 229 | 4 |
| G5-B3 A8 operator unreachable | `canary_operator_policy.py` | 184 | 4 |
| (orkestratör) | `canary_g5_gate.py` | 180 | 7 |

- **B1** (§3.6/§3.4/§3.3): `validate_fencing_manifest`,
  `check_epoch_monotonic`, `check_permit_epoch`, `stale_leader_cannot_sign`,
  `signer_submit`, `evaluate_signer_gate`. Epoch monoton değil / lease
  geçersiz / manifest eksik → `SIGNER_DENIED` (fail-closed).
- **B2** (§14.1/§14.2/§12.6/§14.6): `validate_margin_call_manifest`,
  `MarginCallResponder` (on_margin_call → RETRY/EXHAUSTED, reduce accepted
  → EMERGENCY_REDUCTION, rejected → PROTECTION_FAILED + terminal latch,
  filled → CLOSE_PARTIAL / CLOSED_PENDING_RECON), `evaluate_margin_call`.
- **B3** (§3.8/§17.2): `validate_operator_unreachable_policy` (manifest
  REQUIRED alanları; sayı UYDURMAZ), `on_operator_unreachable` (SLA aşımı
  → entry_disabled, risk artırma YOK), `loss_threshold_breach`,
  `evaluate_operator_unreachable`.
- **Orkestratör** `canary_g5_gate.evaluate_g5_entry_gate(manifest, evidence)`:
  5 bloklayıcının HEPSİ allow ise `G5_ALLOW`; herhangi biri deny → `G5_DENY`,
  `per_blocker` raporlanır. **B4 (close-proof) release anına özgüdür —
  entry'yi bloklamaz**, raporlanır.

### KALAN İŞ (canlıya geçiş için hâlâ yetersiz)
1. **ÜRETİM ENTEGRASYONU YOK:** `canary_g5_gate.evaluate_g5_entry_gate`
   çağrısı `canary_live._entry_blockers` içine bağlanmadı (mevcut dosya
   değişikliği minimal tutuldu). Bu bağlanmadan kapılar canlı akışta
   etkisizdir.
2. **Operatör manifest alanları REQUIRED:** fencing (oms_fencing_method,
   leader_lease_ttl_ms, fencing_epoch_source), margin_call_response
   (max_attempts, retry_interval_ms, total_deadline_ms, exhaustion_target),
   operator (operator_response_sla_seconds, alarm_escalation_sequence,
   operator_unreachable_policy) → boşsa doğrulama RED, fail-closed.
3. **G5 hükmü değişmedi: FAIL** — karar katmanı tamam, entegrasyon yok,
   canlı emir YASAK.
