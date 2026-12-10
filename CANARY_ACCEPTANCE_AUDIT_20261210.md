# CANARY — BAĞIMSIZ KABUL DENETİMİ (2026-12-10)

Denetlenen teslim: dal `audit/full-15m-1h-4h-20261209` @ `2fad5ae`
("kalan aşamaları tamamlama" talimatının raporları ve commit'leri).
Denetim yöntemi: her iddia kaynak kod / test / commit üzerinden ayrıca
doğrulandı; **hiçbir VERIFIED yalnız özet rapora dayanılarak verilmedi.**
Yeniden yazma/yeniden uygulama YAPILMADI; yalnızca doğrulama koşumları
(§6 deney, §7 testler) çalıştırıldı.

Sınırlar (aynen korundu): push/merge/deploy YOK, restart YOK, Binance
emri/pozisyonu YOK, risk/giriş ayarı DEĞİŞMEDİ, grant/secret işlemi YOK.
Canlı VPS'e DOKUNULMADI.

---

## §1 Teslim bütünlüğü — VERIFIED (2 tutarsızlık bulundu)

- Dal/HEAD/ağaç: `git log` 2fad5ae; `git status --porcelain` → 0 satır
  (TEMİZ). Commit zinciri talimatla örtüşüyor: 1148500 → b9875c1 →
  931e01e → e4a2dfc → 3ccafbf → 36db0c4 → 1ce80c9 → 2fad5ae.
- **Tutarsızlık 1 (belge):** Talimatın atıf yaptığı
  `CANARY_REMAINING_WORK_COMPLETION_TASK.md` diskte HİÇ var olmadı.
  Kök neden zararsız: talimat metni oturum girdisiydi, dosya değil;
  baseline belgesi (`CANARY_REMAINING_WORK_BASELINE_20261210.md`) talimat
  içeriğini kayıt altına almış. Eksik teslim YOK — çelişki rapor
  dilinden kaynaklanıyor.
- **Tutarsızlık 2 (sayı):** Stage 5 TF-gate checkpoint'i jeton
  güvenliği testlerini "22" diye yazar; `pytest --collect-only
  tests/test_tf_gate_token_security_20261210.py` → **18 test** (koşumda
  18/18 geçti). Fark, entegrasyon dosyasındaki ek jeton kapsamının
  checkpoint'e yanlış yazılması; kapsam kaybı YOK.

## §2 P0-5 … P0-13 hata yolları — VERIFIED (kaynak satır bazında)

Her madde kod okumasıyla doğrulandı (canary_live.py @ 2fad5ae):

| Madde | Kanıt |
|---|---|
| P0-5 _verify_protections | canary_live.py:5436 — SL/TP yerleşimi + bekleyen emir taraması |
| P0-6 _drift_check | canary_live.py:5528, çağrı 5337 — drift aşımında koruma güncelleme |
| P0-7 _place_protection | canary_live.py:3332 — SL/TP gönderim + sınıflandırma |
| P0-8 _verify_protection_order | canary_live.py:3461 — emir doğrulama/ret yolu |
| P0-9 initiate_risk_exit | canary_live.py:3624 — risk çıkışı (exit sınıfı ayrımı) |
| P0-10 _check_flat_and_finalize | canary_live.py:3728 — düzleşme teyidi + finalize |
| startup_reconcile | canary_live.py:1009 — açılış mutabakatı |
| HALT_RECON / run_halt_sequence | canary_live.py:4578 — HALT sonrası mutabakat |
| _note_protection_loop_failure | canary_live.py:5008 — koruma döngüsü başarısızlık kaydı |
| -2015 sınıflandırma | canary_exchange.py: `CODE_INVALID_KEY_IP_PERMS=-2015`, `AUTH_ERROR_BACKOFF_MS=60_000` |

### test_r3b_16 SQLite eşzamanlılık kusuru — bağımsız üretim VE DÜZELTME DOĞRULAMASI

- **Pre-fix bağımsız üretim (36db0c4):** geçici worktree'de
  `/tmp/r3b16-prefix-verify` izole tekrarlayıcı → **1/30 denemede
  FAIL** ("OperationalError: database is locked"). Kusur gerçek ve
  teslim öncesi mevcut.
- **Kök neden teslimin teşhisiyle UYUŞUYOR:** rm.db paylaşılan tek
  bağlantı (`check_same_thread=False`, canary_risk.py:116; tüm erişim
  `RLock` ile serileştirilir); `_fallback_loss_exit_eval` UPDATE+commit'i
  (eski konum canary_live.py:4911) kilit DIŞINDAYDI — kanal risk
  kodundaki TEK kilitsiz erişim. Aynı-bağlantı çakışmasında busy-handler
  çalışmaz → anında SQLITE_BUSY.
- **Düzeltme sonrası kanıt:** HEAD 2fad5ae'de `with self.rm._lock:`
  altına alınmış (commit 1ce80c9); izole tekrarlayıcı **0/100 FAIL**.
  R3+R3B ailesi 63 passed + 11 subtests (tam paket içinde).

## §3 TF kanıt sağlayıcısının üretim bağlantısı — VERIFIED

- `canary_runner.py:225 _build_tf_provider(ex)`: `TfEvidenceProvider(ex.klines, manifest)`
  — **ex.klines GERÇEK BinanceFuturesClient public GET metodudur**
  (mock/boş sağlayıcı DEĞİL). `canary_runner.py:292`:
  `tf_evidence_provider=tf_provider` açık bağlama.
- `TfEvidenceProvider.__call__` (canary_tf_provider.py:215+): sembol +
  yön + now_ms + **decision_cycle_id + decision_cutoff** alır; 15m/1h/4h
  üç kanıt; herhangi biri alınamazsa **None** (fail-closed; kısmi kanıt
  YOK). `(symbol, decision_cycle_id)` önbellek — aynı kesitte karar
  değişmez.
- `validate_kline_series`: tekdüze open_ts (gap→RED), kapanmamış mum
  (close_ts > now → RED), look-ahead (close_ts > decision_cutoff →
  RED), stale 2×aralık. Yalnız KAPANMIŞ mumlar.
- Manifest katı doğrulama (TfParamsError → kurulum patlar);
  `CANARY_TF_PARAMS_MANIFEST` env, varsayılan
  `/var/lib/futures-canary/tf_params_manifest.json`; manifest yok →
  (None, neden) → REQUIRED modda girişler BLOKE (fail-closed).

## §4 TF jeton güvenliği — VERIFIED

- Jeton v2 `v2|yön|döngü|cutoff|mint|cid`; anahtar
  `tfgate:{symbol}` (sembol kapsam); `tf_gate_token_verdict` yön /
  intent cid / döngü-aktif / cutoff-gelecek-yaş / mint-gelecek / TTL
  kontrollerinin TAMAMI kodda mevcut.
- `_consume_tf_gate_token`: `DELETE WHERE key=? AND value=?` —
  rowcount==1 koşuluyla **atomik compare-and-delete** (rm._lock
  altında); yarışta ikinci tüketim rowcount=0 → RED.
  `TF_GATE_CURRENT_CYCLE_KEY` aktif döngü çapraz kontrolü; legacy v1 /
  H1 / fallback bypass testlerle kanıtlı RED.
- Testler yalnız sonuç koduna değil **FakeExchange fiziksel POST
  sayısına** bakıyor (post_calls kanıtları; 18/18 geçti — §1'deki
  sayı tutarsızlığına bakınız).

## §5 Stage 6 — evren / seçim / kapılar — VERIFIED

- `_brain_tick` (canary_live.py:5682+): `brain_source.fresh_candidates`
  → dinamik evrenin TÜM uygun sözleşmelerinden aday (sabit Top-N YOK) →
  `_brain_candidate_order_key` deterministik sıralama (eksik metrik
  demote + BRAIN_ORDER_DEMOTE kaydı) → REQUIRED modda TF ön filtresi
  (`tf_prefiltered`, retryable) → `MAX_NEW_ENTRIES_PER_CYCLE` bütçesi
  (FILLED/SUBMITTED/ENTRY_UNKNOWN tüketir; RED/BLOKE tüketmez;
  `CYCLE_ENTRY_BUDGET_SPENT` erteleme).
- Üçlü yön: konsensüs YOKSA ret — puan yön uyuşmazlığını GEÇERSİZ
  KILAMAZ (kod + test_03/04/05 + test_s6_4). LLL/SSS aday yolu
  (test_01/02); 15m SHORT + 1h/4h LONG → kesin ret. Aday yoksa işlem
  yok (fail-closed). Cap 2 pin'li (test_s6_6/7).
- Aynı karar kesiti: üç TF kanıtı aynı `decision_cycle_id` /
  `decision_cutoff` ile hesaplanır (§3 önbellek sözleşmesi).

## §6 Stage 7 — yeniden üretilebilirlik — VERIFIED

- **Yeniden koşum:** `canary_research/exit_models/research_exit_models_20261210.py`
  (RNG_SEED=20261210, ~36 sn) HEAD 2fad5ae'de bağımsız çalıştırıldı →
  `exit_research_results_20261210.json` **byte-özdeş** yeniden üretildi
  (`git diff` → boş; deterministik).
- **İki ara-düzeltme kodda mevcut:** look-ahead `j4 = ts // BAR4 - 1`
  (betik satır 134), fonlama 10× `FUND_PER_15M = 0.00005 / 16.0`
  (satır 82). Sonuç JSON'u düzeltme SONRASI koşumun ürünü.
- Tasarım (meta): 8 donmuş sembol × 15m TAM OHLCV, 2022-01-01..
  2026-12-10, **1.385.620 bar**; train ≤2023 → val 2024 → OOS 2025+
  tek atış; maliyet side 0,0008 + fonlama 0,005%/4h (flat); eşlenik
  bootstrap n=2000, seed 20261210; 22 varyant + taban.
- **Sonuç değişmedi:** 22/22 varyant OOS nokta farkı negatif
  (−0,12..−0,49%/işlem); partial/time:3d/tf_rev:15m istatistiksel
  ZARARLI. **EXIT_EDGE_NOT_PROVEN korundu** — kanıtlanmamış TP/trailing
  canlı davranışa EKLENMEDİ (üretim koduna dokunulmadı).

## §7 Stage 9 — tam koşum + E14 guard replikası — VERIFIED

- Ana paket (HEAD 2fad5ae): 2155 passed / 0 failed / 98 skipped /
  1 xfailed / 19 subtests, EXIT 0 (Stage 9 matrisindeki nihai koşum;
  bu denetimde tekrar doğrulandı).
- **98 skip'in 90'ı (E14 guard) bu denetimde YERELDE KOŞULDU.**
  Orijinal guard betikleri (`/tmp/canary-stage55/run_guarded.sh` +
  sitecustomize) bu makinede mevcut DEĞİL (Stage 9 matrisi §9'da
  belgelenmiş). **Sadık yerel replika** kuruldu:
  `/tmp/e14-guard-replica/guard/sitecustomize.py` (PYTHONPATH üzerinden
  yüklenir) — sitecustomize: `sys._canary55_test_guard=True` (alt
  süreçlere miras), audit-hook ile `/opt/futures-canary` open/os.open/
  sqlite3.connect → RuntimeError, socket.connect dış ağ → RuntimeError
  (loopback serbest), BINANCE anahtarları ortamdan temizlenir. Replika
  dört sözleşmeyi de duman testiyle doğruladı.
- Koşum: `env -u BINANCE_KEY -u BINANCE_SECRET -u BINANCE_API_KEY
  PYTHONPATH=/tmp/e14-guard-replica/guard /usr/bin/python3 -m pytest
  tests/test_entry_auth_5_5_20261204.py -q` →
  **90 passed, 61 subtests passed, 0 failed, EXIT 0** (koşum kanıtı:
  /tmp/e14_guard_replica_run.log). NOT: bayrak-only koşumda (audit-hook
  siziz) 5 başarısızlık TAMAMEN guard altyapı testleriydi (RuntimeError
  yerine TimeoutError/FileNotFoundError/OperationalError/False) — ürün
  kodu hatası DEĞİL; bu, guard'ın gerçekten zorlayıcı olduğunu ayrıca
  kanıtlar.
- Kalan 8 skip: 5 donmuş motor (`~/futures-research/blok22/code/
  h1_engine.py` repo dışı) + 3 S4 kalibrasyon dosyası (repo dışı) —
  bilinçli veri-varlığı kilitleri; E14 sınıfından AYRI.
- NOT-RUN sınıflandırması (bilinçli SKIP ≠ çevresel): E14 = bilinçli
  güvenlik kilidi (artık koşuldu); donmuş motor/S4 = çevresel
  (artefakt bu makinede yok); test_c3/test_fixes = VPS-dönemi kalıtımsal
  (kapsam ana pakette güncel karşılıklarıyla mevcut).
- Ortam: `/usr/bin/python3` 3.12.3, numpy 1.26.4, pytest 9.2.0; kurulum
  YAPILMADI (sistem pip dokunulmadı); VPS DEĞİŞMEDİ.

## §8 Dört ayrı sonuç (talimatın kabul ölçütü)

| # | Konu | Etiket | Dayanak |
|---|---|---|---|
| 1 | **P0 risk/pozisyon güvenliği** | **VERIFIED** | §2: P0-5..P0-13 kaynak satır + test; r3b_16 pre-fix 1/30 bağımsız üretim, post-fix 0/100 |
| 2 | **15m+1h+4h gerçek Brain üretimi** | **VERIFIED** | §3/§4/§5: gerçek ex.klines sağlayıcı, kapanmış mum, jeton, fail-closed zincir |
| 3 | **Tüm evren kaliteye göre seçim** | **VERIFIED (mekanizma)** | §5: dinamik evren, deterministik sıralama, üçlü filtre, bütçe/cap; mekanizma çalışıyor — seçim KALİTESİ 4. maddeye tabidir |
| 4 | **Kârlılığın OOS istatistiksel kanıtı** | **NO EVIDENCE** | §6: TF konsensüs OOS CI sıfırı İÇERİYOR; 22/22 çıkış varyantı tabandan kötü → **STRATEGY_NO_GO KORUNUR** |

Talimat ölçütü gereği: (1) ve (2) TAM oldu — sistemin teknik
tamamlanması ilan edilebilir; ancak (4) kanıt ÜRETİLEMEDİĞİ için
canlıya alma ayrıca operatör kararı olarak kalır (nihai rapor §22).

---

## Sonuç

Kabul denetimi TESLİMİ ONAYLAR: kod, test ve kanıt zinciri iddialarıyla
örtüşüyor; bulunan iki tutarsızlık da belge/sayı düzeyinde (kapsam
kaybı yok). Strateji edge'i dürüstlük etiketiyle KANITSIZ kalıyor —
bu denetimde herhangi bir edge iddiası üretilemedi.
