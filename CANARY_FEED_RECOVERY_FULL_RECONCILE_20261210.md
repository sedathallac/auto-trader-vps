# CANARY — FEED RECOVERY TAM MUTABAKAT VE ENTRY YARIŞI DÜZELTMESİ
**Görev tarihi:** 2026-12-10 · **Dal:** `fix/feed-recovery-full-reconcile-20261210`
**Baz commit:** `5311b3b` (F-c global protection latch — DOKUNULMADI)
**Worktree:** `~/canary-remaining-20261210/canary-feed-reconcile`
**Durum:** Yerel geliştirme + sentetik test. Push/merge/deploy YOK.
**Canlı işlem yetkisi:** YOK (değişmedi).

---

## 1. Eski kusur — kaynak kodla açıklama (baz 5311b3b)

### Kusur A — kesintide eski `reconciled_ok=1` geçerli kalıyordu
`canary_live.py` `risk_tick()` bölüm 1'in kesinti `except` bloğu (baz
satır 5132-5146) yalnızca `feed_down_ts` yazıyordu:

```python
except (ExchangeUnavailable, BinanceApiError) as e:
    ...
    if not self._get_state("feed_down_ts"):
        self._set_state("feed_down_ts", now)
        self.rm._event("FEED_OUTAGE", str(e))
    cyc["feed_down"] = True
    self._log("live_cycles.jsonl", cyc)
    return cyc
```

`reconciled_ok` ve `feed_recovered_pending_reconcile` DOKUNULMUYORDU →
kesintiden ÖNCE edinilmiş mutabakat kanıtı (pozisyonlar kesintiden sonra
değişmiş olabilirdi) girişi açmaya devam ediyordu. `feed_down_ts`
blokeri yalnızca mark feed'i kapsıyordu; imzalı uçlar sağlamsa
`try_entry` geçebilirdi.

### Kusur B — tek başarılı `positionRisk` okuması "tam mutabakat" sayılıyordu
`risk_tick()` bölüm 2 (baz satır 5147-5165):

```python
if self._get_state("feed_recovered_pending_reconcile") == "1":
    try:
        pr_map = self._position_risk_map()          # <-- SADECE bu okuma
        self._set_state("feed_recovered_pending_reconcile", 0)
        self._set_state("reconciled_ok", 1)         # <-- kanıtsız açılış
        self.rm._event("FEED_RECONCILED", "kesinti sonrası mutabakat tamam")
    except (ExchangeUnavailable, BinanceApiError) as e:
        ...
        cyc["reconcile_pending"] = True
        self._log("live_cycles.jsonl", cyc)
        return cyc                                  # <-- erken dönüş (kusur D)
```

`_position_risk_map()` yalnızca positionRisk sonucunu sözlüğe çevirir;
**hiçbir karşılaştırma yapılmaz**: yerel açık pozisyonların borsada var
olup olmadığı, yön/miktar eşleşmesi, sahipsiz pozisyon/emir, askıda
giriş emirleri ve SL koruma doğrulaması DENETLENMİYORDU. `pr_map`
değişkeni hiç kullanılmıyordu (sadece çağrının başarıyor olması
test ediliyordu). `startup_reconcile()` ile sözleşme tutarsızdı.

### Kusur C — iki state geçişi arasında yarış penceresi
`reconciled_ok=1` ve `pending=0` yazımları `canary-risk` thread'inde,
giriş değerlendirmesi `canary-strategy` thread'inde bağımsız yapılır
(`run()` içindeki iki daemon thread). Eski kod `reconciled_ok=1`'i
yazdıktan ANA kadar strateji thread'i nihai kapıdan geçebilirdi;
`_failclosed_state_reasons` her iki anahtarı DA okuduğundan güvenli
olması için yazım sırası önemliydi — eski kodun sırası
(`pending=0` ÖNCE, `reconciled_ok=1` sonra) güvenli taraftaydı ama tek
başarılı okumaya dayandığı için anlamsızdı; asıl yarış kusur B'nin
kanıtsız açılışındaydı.

### Kusur D — recovery hatasında erken dönüş
`except` dalı `return cyc` yapıyordu → risk_tick'in kalanı (funding
mutabakatı, `rm.enforce` SAFE_EXIT/HALT zinciri, `_progress_exit`,
koruma doğrulaması, `_drift_check`) o turda ATLANIYORDU. Uzun süren
recovery'de açık pozisyonların risk yönetimi körleşiyordu.

---

## 2. Yeni recovery akışı

### 2.1 İlk kesinti tespiti (§3.A) — `risk_tick()` bölüm 1 kesinti bloğu
1. **ÖNCE** süreç-içi bellek yedeği: `self._feed_pending_reconcile_memory = True`
   (drift kilidiyle aynı desen; DB yazımı patlasa bile bu süreç
   fail-closed kalır).
2. `try: _set_state("reconciled_ok", 0); _set_state("feed_recovered_pending_reconcile", 1)`
   — sqlite hatasında `FEED_OUTAGE_LATCH_WRITE_ERROR` görünür olayı;
   bellek yedeği bloke tutar.
3. Mevcut `feed_down_ts`/`FEED_OUTAGE` mantığı DEĞİŞMEDİ.
4. Her kesinti tick'inde idempotent yazılır: restart sırasında feed down
   olan durumda constructor'ın sıfırladığı pending latch'i yeniden
   kurulur → feed dönünce recovery KAÇIRILMAZ (eski kodda bu durumda
   giriş reconciled_ok=0'a süresiz takılırdı — fail-closed ama ölü;
   liveness iyileştirmesi).

Feed geri dönüşünde (bölüm 1 başarı dalı) bellek yedeği yine ÖNCE
yazılır, sonra `feed_down_ts=""` + `pending=1`; yazım hatasında
`FEED_RECOVER_LATCH_WRITE_ERROR` olayı. **Kilit feed geri dönünce
kendiliğinden AÇILMAZ** — temizleyen tek yol tam mutabakattır.

### 2.2 Tam mutabakat (§3.B) — yeni `_feed_recovery_reconcile(now)`
`startup_reconcile()` **gövdesini yeniden kullanır** (aynı sözleşme;
kopya-YOK) ve 9 kontrolü sırayla çalıştırır:

| # | Kontrol | Mekanizma |
|---|---------|-----------|
| 1 | Binance'teki tüm sıfır olmayan pozisyonlar sahiplikle | `startup_reconcile` (1) |
| 2 | Yerel açık pozisyonlar borsada mevcut | `startup_reconcile` (2) |
| 3 | Yön + miktar karşılaştırması | `startup_reconcile` (2, SIZE_MISMATCH) |
| 4 | Eksik/fazla/sahipsiz/miktar uyuşmayan pozisyonlar | (1)+(2)+(3) kombinasyonu |
| 5 | Normal açık emirlerin sahipliği | `startup_reconcile` (4) |
| 6 | Algo koruma emirlerinin okunabilirliği + sahipliği | `startup_reconcile` (4, `algo_orders_unreadable`) |
| 7 | Askıda ENTRY intent/unknown emirlerin çözümü | `startup_reconcile` (3) + ek sorgu: kalan `INTENT/SUBMITTED/UNKNOWN/PARTIALLY_FILLED` veya `FILLED`+`pos_id`'siz ENTRY satırı → tamamlanmamış |
| 8 | Tüm açık pozisyonların gerçek Binance SL korumalarının doğrulanması | kadans sıfırlama (`last_protection_check=0`) + `_verify_protections(now)` ZORLA çağrı — bayat kanıt KABUL EDİLMEZ; F-c tur-sonu toplu latch kararı |
| 9 | F-c global protection latch dahil TÜM latch'ler kapalı | `unowned_position_seen`, `unowned_order_seen`, `position_state_unknown`, `drift_unverifiable`(+bellek yedeği), `protection_unverifiable` hepsi "0" olmalı |

Ek olarak kontroller (2)-(4) `_drift_check(now)` ile taze kanıtla
tekrar çalışır — önceki turun bayat `drift_unverifiable` latch'i
recovery'yi gereksiz bir tur geciktirmesin diye (latch'i açan MEKANİZMA
değişmedi: yalnız kendi başarılı okuması).

**Başarısızlık yolları** (hepsi `recovered=False` döner):
- `startup_reconcile` FAIL_CLOSED → `RECONCILE_API_ERROR` (aşama+kod
  etiketli — C4 sözleşmesi korunur) veya `RECONCILE_FAILED` olayı
- result FLAGS (sahipsiz pozisyon / state_unknown / sahipsiz emir /
  algo okunamıyor) → `flags:...` nedeni
- askıda ENTRY emri → `entry_orders_pending`
- drift okunamadı → `drift_unreadable:...`
- koruma doğrulaması yazım hatası → `protection_verify_write_error`
- herhangi bir latch açık → `latch:<latch adları>`
- latch yazım hatası → `latch_write_error`

Her başarısızlıkta `reconciled_ok=0` **yeniden yazılır** (§4 senaryo 7:
positionRisk başarılı ama tam mutabakat başarısız → `reconciled_ok`
1 OLMAZ — startup'un `ok`'ı SIZE_MISMATCH'i kapsamıyordu).

**Olay seli önleme** (POSITION_DRIFT 17.280 satır/gün dersi):
`FEED_RECONCILE_PENDING` olayı yalnız neden imzası değişince veya 10
dakikada bir yazılır; neden her tick `cyc["feed_reconcile"]` üzerinden
`live_cycles.jsonl`'de görünür kalır. `startup_reconcile` artık
`emit_event=True` parametresi alır (varsayılan — mevcut çağıranlar
DEĞİŞMEZ); recovery içi çağrıda `emit_event=False` ile
STARTUP_RECONCILE/RECONCILE_FAILED olay seli engellenir. Mutabakat
kapsamı ve latch davranışı parametreden etkilenmez.

### 2.3 Yarış yok (§3.C) — güvenli yazım sırası
Tüm kontroller geçtikten sonra:
1. `_set_state("reconciled_ok", 1)` — tek başına açmaz (`pending` hâlâ 1)
2. `_set_state("feed_recovered_pending_reconcile", 0)` — bellek yedeği
   hâlâ True
3. `self._feed_pending_reconcile_memory = False` — en son

Nihai kapı `_failclosed_state_reasons` (hem `_entry_blockers` hem
`_entry_submission_guard`/`_final_entry_gate` — fiziksel POST'tan önce
NİHAİ kontrol, entry-gate flock'u altında) İKİ durumu da birlikte
okur → geçişlerin HER birinde en az bir bloker aktif; "hepsi izin
veriyor" ⟺ mutabakat tamam. **Ek flock GEREKMEZ** (risk_tick'in çıkış
akışı 30 sn bloklanmazdı); mevcut kilit sıralaması (entry chain →
_entry_lock → entry-gate flock → sqlite) korunur, deadlock YOK.
DB yazımı patlarsa kalan bloker(ler) fail-closed tutar.

### 2.4 Erken dönüş YOK (§3.D)
`risk_tick()` bölüm 2 artık `return` YAPMAZ: recovery tamamlanamadıysa
`cyc["reconcile_pending"]=True` yazılır ve döngü devam eder — funding
mutabakatı, entry komisyon doğrulaması, yabancı emir gözetimi, askıda
giriş çözümü, `rm.enforce` (SAFE_EXIT/HALT), `_progress_exit`, koruma
doğrulaması, `_drift_check` ÇALIŞIR. ENTRY bloke ≠ REDUCE/PROTECT/
SAFE_EXIT engelleme. (Bölüm 1'deki kesinti erken dönüşü AYNEN KORUNUR —
kesintide hesap yapılamaz, kör çıkış/iptal YOK sözleşmesi.)

### 2.5 Korunan sözleşmeler (§5)
- Startup reconciliation sözleşmesi DEĞİŞMEDİ (gövde aynen yeniden
  kullanılır; yalnız olay yazımı parametrelenir).
- F-c global protection latch DEĞİŞMEDİ (kontrol 8-9 onu ZORUNLU kılar).
- TF gate REQUIRED + token güvenliği DEĞİŞMEDİ (dokunulmadı).
- `protection_entry_lock` operatör kurtarma sözleşmesi DEĞİŞMEDİ.
- EXIT/REDUCE/PROTECT/SAFE_EXIT bağımsızlığı KORUNDU (+regresyon testi).
- Yeni risk ayarı EKLENMEDİ; yeni statik sembol listesi/evren OLUŞTURULMADI.
- Constructor'ın restart'ta `reconciled_ok=0`/`pending=0` yazması
  KORUNDU (startup_reconcile boot'ta yeniden kanıtlar).

---

## 3. Değişen dosyalar

| Dosya | Değişiklik |
|-------|-----------|
| `canary_live.py` | +264/−27 satır — 6 düzenleme (aşağıda) |
| `tests/test_feed_recovery_full_reconcile_20261210.py` | YENİ — 11 zorunlu senaryo + §3.D testi (11 test) |

`canary_live.py` düzenlemeleri:
1. **Constructor (~736):** `_feed_pending_reconcile_memory`,
   `_feed_recovery_last_sig`, `_feed_recovery_last_event_ts` alanları.
2. **`startup_reconcile(emit_event=True)`:** iki olay/log yazımı
   `if emit_event:` altında; FAIL_CLOSED dalına `rec["error_code"]`.
3. **Yeni `_feed_recovery_reconcile(now)`** (startup_reconcile'dan
   sonra): 9 kontrol + `_incomplete` yardımcısı + güvenli yazım sırası.
4. **`_failclosed_state_reasons`:** pending blokeri bellek yedeğiyle
   birlikte kontrol edilir; metin "mutabakat bekleniyor" alt-dizisini
   korur (mevcut test sözleşmeleri).
5. **`risk_tick()` kesinti bloğu:** bellek-önce + `reconciled_ok=0` +
   `pending=1` yazımı (sqlite hatasında görünür olay).
6. **`risk_tick()` bölüm 2:** `_feed_recovery_reconcile` çağrısı;
   erken dönüş YOK; `cyc["feed_reconcile"]`/`cyc["reconcile_pending"]`.

Tam diff: `git diff 5311b3b -- canary_live.py` (264 ekleme / 27 silme).

---

## 4. Yeni test senaryoları ve FİZİKSEL POST kanıtları

Dosya: `tests/test_feed_recovery_full_reconcile_20261210.py`
Ortam: FakeExchange + geçici SQLite (ağ YOK, canlı DB YOK, gerçek
emir YOK). Kanıt sözleşmesi: `try_entry()` dönüş değeri TEK BAŞINA
kanıt SAYILMAZ — `_entry_posts(ex, base)` (fiziksel `new_order` POST'u,
reduce-only hariç) esas alınır. Kapasite kanıtı: her bloke senaryosunda
bloker listesinde `OPERATIONAL_POSITION_CAP` ve `notional` YOK
(engel YALNIZ recovery latch'i; pozisyon 50 + deneme 25 ≤ 100 cap).

| Senaryo | Test | Fiziksel kanıt |
|---------|------|----------------|
| (1) kesinti anında reconciled_ok=1 temizlenir + ENTRY bloke | `test_s1_outage_clears_stale_reconciled_ok_and_blocks` | 0 ENTRY POST; blockers "kesintide"+"mutabakat bekleniyor"; pending latch feed dönüşünde KENDİLİĞİNDEN çözülmez |
| (2) positionRisk yerel pozisyonu içermiyor | `test_s2_positionrisk_missing_local_position_blocks` | 0 ENTRY POST; `position_state_unknown=1` |
| (3)+(7) miktar uyuşmazlığı; okuma BAŞARILI ama reconciled_ok 1 OLMAZ | `test_s3_size_mismatch_blocks_and_reconciled_ok_not_set` | 0 ENTRY POST; `reconciled_ok=="0"`; `unowned_position_seen=1` |
| (4) defterde olmayan Binance pozisyonu | `test_s4_unowned_exchange_position_blocks` | 0 ENTRY POST; `flags:unowned_pos=True` |
| (5a) algo sorgusu okunamıyor | `test_s5a_algo_orders_unreadable_blocks` | 0 ENTRY POST; `unowned_order_seen=1` |
| (5b) sahipliği belirsiz yabancı emir | `test_s5b_foreign_open_order_blocks` | 0 ENTRY POST; `unowned_order_seen=1` |
| (6) açık pozisyonun koruması doğrulanamıyor | `test_s6_protection_unverifiable_blocks` | 0 ENTRY POST; `protection_unverifiable=1` (zorla doğrulama — kontrol 8) |
| (8) tam mutabakat başarılı → latch çözülür + giriş | `test_s8_full_reconcile_success_releases_latch_and_entry` | 1 ENTRY POST (FILLED); pending=0, reconciled_ok=1, bellek False; kapasite müsait |
| (9) DB yazım hatası → eski reconciled_ok=1 girişi AÇMAZ | `test_s9_db_write_error_no_entry_via_stale_reconciled_ok` | 0 ENTRY POST (DB'de reconciled_ok="1" KALIRKEN); `FEED_OUTAGE_LATCH_WRITE_ERROR` olayı; DB düzelince recovery tamamlanır + 1 ENTRY POST |
| (10)+(11) eşzamanlılık + aynı koşulun yeniden denenmesi | `test_s10_concurrent_entry_during_recovery_zero_physical_posts` | barrier'da beklerken 0 ENTRY POST (KESİNLİKLE sıfır); release sonrası 1 ENTRY POST (FILLED) |
| §3.D pending iken SAFE_EXIT çalışır | `test_s3d_pending_recovery_does_not_stop_safe_exit` | 1 EXIT POST (reduce-only) + EXIT_UNKNOWN→EXIT_CONFIRMED çözümü SONRAKİ tick'te; giriş hâlâ 0 ENTRY POST + BLOCKED |

### Eşzamanlılık testinin gerçek sonucu (§8)
`startup_reconcile` instance üzerinde bariyer sarmalayıcısıyla
değiştirilir (entered/release `threading.Event`). `canary-risk`
thread'i (üretimdeki risk döngüsünün aynısı) recovery'nin kontrol
noktasında bekletilirken ana thread (üretimde `canary-strategy`)
`try_entry` dener:
- **Barrier'da:** sonuç BLOCKED, bloker "mutabakat bekleniyor",
  kapasite müsait (cap/notional blokerleri YOK), **fiziksel ENTRY POST
  sayısı 0**.
- **Release sonrası:** risk thread'i mutabakatı tamamlar (pending=0,
  bellek False), AYNI giriş koşulu (bar ilerletilmiş — sinyal özdeşliği
  dedup'ı ayrı kapıdır) FILLED, **fiziksel POST 1**.
- Risk thread'i hatasız tamamlandı (errors listesi boş), deadlock YOK.

### DB hata senaryosunun sonucu (§8)
`_set_state` monkeypatch'i yalnız `reconciled_ok` ve
`feed_recovered_pending_reconcile` anahtarlarında
`sqlite3.OperationalError` yükseltir. Kesinti tick'i:
- DB latch yazımı PATLAR → `FEED_OUTAGE_LATCH_WRITE_ERROR` görünür olayı
- DB'de ESKİ `reconciled_ok="1"` kalır
- **Giriş YİNE DE BLOCKED + 0 fiziksel POST** — süreç-içi bellek yedeği
  fail-closed tutar (§3.C/§4-9 sözleşmesinin kanıtı)
- DB düzelince tek tick'te tam mutabakat tamamlanır → giriş FILLED.

---

## 5. Pre-fix üretim kanıtı (F-c disiplini)

Yeni test dosyası **baz 5311b3b** üzerinde (temiz worktree
`/tmp/prefix-feed-reconcile-20261210`, koşumdan sonra silindi) koştu:

```
/usr/bin/python3 -m pytest tests/test_feed_recovery_full_reconcile_20261210.py -q
→ 11 failed in 7.92s
```

Üretilen kusur kanıtları (ham pytest çıktısından):
- `AssertionError: None is not true : kesinti anında reconciled_ok
  temizlenmeli` — **kusur A** (s1)
- `6 × AssertionError: None is not true` (`reconcile_pending`) —
  **kusur B** (s2, s3, s4, s5a, s5b, s6: kısmi mutabakat senaryolarında
  eski kod pending'i tek positionRisk başarısıyla çözüyordu; not: bu
  testler düzeltilmiş davranışta BEKLENEN şekilde pending True ister —
  pre-fix'te `None`, yani recovery tamamlanmış sayılıyordu)
- `AssertionError: '1' != '0'` — **kusur B** (s7: reconciled_ok kanıtsız 1)
- `AssertionError: None != 'OK'` — kusur B (s8: feed_reconcile anahtarı yok)
- `AssertionError: False is not true : risk thread recovery'e ulaşmalı`
  — **kusur B** (s10: pre-fix'te recovery çağrısı hiç yok)
- `AttributeError: 'LiveCanary' object has no attribute
  '_feed_pending_reconcile_memory'` — kusur C bellek yedeği (s9)

Aynı testler düzeltilmiş kodda: **11 passed**.

---

## 6. Test koşumları — ham kanıtlar

| # | Komut | Sonuç |
|---|-------|-------|
| 1 | `/usr/bin/python3 -m pytest tests/test_feed_recovery_full_reconcile_20261210.py -q` | **11 passed** in 2.86s |
| 2 | `/usr/bin/python3 -m pytest tests/test_feed_recovery_full_reconcile_20261210.py tests/test_blok28_1_outage.py tests/test_p0_exception_hardening_20261209.py tests/test_fc_global_protection_latch_20261210.py -q` | **41 passed, 8 subtests passed** in 11.59s |
| 3 | `/usr/bin/python3 -m pytest tests/test_feed_recovery_full_reconcile_20261210.py tests/test_blok28_1_outage.py tests/test_p0_exception_hardening_20261209.py tests/test_fc_global_protection_latch_20261210.py tests/test_startup_size_drift_latch_20261210.py tests/test_multiprocess_two_slot_atomicity_20261202.py tests/test_sl_intent_multiprocess.py tests/test_stage2_protection_reconciliation_20261128.py tests/test_flat_reconcile_v3_entryprice_20261127.py tests/test_canary_account_reconcile.py -q` | **103 passed, 11 subtests passed** in 17.93s, EXIT=0 |
| 4 | `/usr/bin/python3 -m pytest tests/ -q` (ana paket) | **2170 passed, 98 skipped, 1 xfailed, 27 subtests passed** in 1447.97s, EXIT=0 (baz 5311b3b: 2159 passed — 11 yeni test eklendi, sıfır regresyon) |
| 5 | `ruff check canary_live.py` | **105 errors** (baz 5311b3b: **106** — sıfır YENİ bulgu; 2 yeni BLE001 bilinçli fail-closed backstop'lar `# noqa: BLE001` ile etiketlendi) |
| 6 | `ruff check tests/test_feed_recovery_full_reconcile_20261210.py` | **All checks passed!** |
| 7 | `/usr/bin/python3 -m py_compile canary_live.py` | COMPILE_OK |
| 8 | Pre-fix: baz 5311b3b üzerinde yeni testler | **11 failed** (bkz. §5) |

Koşulmayan testler: YOK — §6'da istenen tüm paketler koşuldu ve
PASSED gösterilen her koşumun gerçek çıktısı yukarıdadır. E14 guard
replikası bu görevde gerekmedi (canary_live.py doğrudan test edildi;
koşum ortamı izole TemporaryDirectory).

---

## 7. Açık kalan riskler ve bilinçli sınırlar

1. **Recovery sırasında koruma YENİDEN YERLEŞTİRİLEBİLİR** (kontrol 8,
   `_verify_protections` → F-g sözleşmesi): kapanmış/kaybolmuş koruma
   recovery sırasında yeniden POST edilebilir. Bu bilinçli — §3.D
   (koruma yerleştirme DURDURULMAMALI) gereği.
2. **Restart-during-outage liveness iyileştirmesi** bellek yedeğine
   dayanır: süreç ölürse DB latch'i kalır ve boot'taki
   startup_reconcile yeniden kanıtlar (fail-closed korunur).
3. **Bölüm 1'deki kesinti erken dönüşü KORUNDU** (hesap yok → kör
   çıkış/iptal YOK sözleşmesi): mark feed kesintideyken SAFE_EXIT
   uygulanamaz — bilinçli sınır (BLOK28.1 §3).
4. **Olay dedup'ı süreç-içidir**: restart sıfırlar (10 dk penceresi
   yeniden başlar) — gözlemlenebilirlik etkisi sınırlı, güvenlik etkisi
   YOK.
5. **`emit_event=False` yalnız recovery içi çağrıda kullanılır**;
   boot/run() yolu ve tüm mevcut çağıranlar varsayılanla DEĞİŞMEDİ.
6. **Koşulmayan/kanıtlanamayan**: gerçek Binance davranışı (sentetik
   FakeExchange), çok süreçli canlı yarış (yalnız thread düzeyinde
   kanıtlandı; multiprocess cap atomiklik testleri #3'te ayrıca geçti).

---

## 8. Operatör onayı

Bu rapor + commit teslim edildi. **Entegrasyon (push/merge/deploy/VPS)
işlemi, kanıtlar incelenene ve operatör onayı verilene dek
YAPILMAYACAKTIR.** F-c commit'ine (5311b3b) amend/dokunma YOK.
