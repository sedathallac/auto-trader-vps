# CANARY AŞAMA 9 — TAM TEST MATRİSİ (2026-12-10)

Kapsam: "kalan aşamaları tamamlama" talimatı §7/§9 — bu denetim dalındaki
TÜM koşulabilir testlerin tek koşumda, tek ortamda doğrulanması;
çalıştırılan (geçti/kaldı/atlandı) VE çalıştırılamayan (dosya adı +
teknik neden) ayrı raporlanır.

Tüm koşumlar YEREL ve ÇEVRİMDIŞI: hiçbir test ağ çağrısı yapmadı
(public Binance endpoint'i kullanan yalnız Aşama 5/7 veri TOPLAYICILARI
— koşumdan ayrı, kanıtlanmış); VPS/canlı hesap/emir/DB'ye dokunulmadı;
push/merge/deploy YOK.

## 1. Yürütme ortamı — VERIFIED

| Öğe | Değer |
|---|---|
| Makine / dizin | yerel worktree `~/canary-remaining-20261210/canary-pointintime-20261206` |
| Dal / HEAD | `audit/full-15m-1h-4h-20261209` @ `36db0c4` (koşum anı; çalışma ağacı TEMİZ) |
| Yorumlayıcı | `/usr/bin/python3` — Python 3.12.3 |
| Kütüphaneler | numpy 1.26.4, pytest 9.2.0 (kurulum YOK — sistem pip'ine dokunulmadı) |
| Komut | `/usr/bin/python3 -m pytest <yol> -q` |

## 2. Özet — koşum sonuçları

| # | Konum | Dosya | Toplanan | Geçti | Kaldı | Atlandı | Not |
|---|---|---|---|---|---|---|---|
| 1 | `tests/` (ANA PAKET) | 148 | 2254 | **2155** | 0 | 98 | +1 xfailed, 19 subtests; EXIT 0; nihai koşum 19:10 (bkz. koşum geçmişi) |
| 2 | `tests_intelligence/` | 13 | 128 | **128** | 0 | 0 | EXIT 0; 14:52 |
| 3 | `k4/` | 1 | 4 | **4** | 0 | 0 | EXIT 0; 0,3 sn |
| 4 | kök `test_*.py` (kalıtımsal) | 17 | 194 | **193** | 0 | 0 | 1 HATA (test_c6); EXIT 1; 33 sn |
| 5 | `BOT_KNOWLEDGE_BASE/TESTING/tests/` | 3 | 10 | **10** | 0 | 0 | VPS-hedefli "production-bound"; EXIT 0 |
| | **TOPLAM** | **182** | **2590** | **2490** | 0 | 98 | +1 xfailed, 1 hata, 19 subtests |

**Tek KALAN (başarısız test) YOK.** Tek hata: `test_c6.py` (aşağıda —
koşum ortamı uyumsuzluğu, kod hatası değil; kalıtımsal dosya).

**Ana paket koşum geçmişi (bu aşamada):**

| Koşum | Ne zaman | Sonuç | Not |
|---|---|---|---|
| 1 (`-q`, HEAD 36db0c4) | Aşama 9 açılışı | 2155 passed / 0 failed / 98 skip / EXIT 0 | 20:42 |
| 2 (`-q -rs`, aynı HEAD) | skip gerekçeleri için | 2154 passed / **1 failed** / EXIT 1 | test_r3b_16 titremesi → **gerçek hata olarak kök-nedenlendirildi ve DÜZELTİLDİ** (§9.1, commit 1ce80c9) |
| 3 (nihai, HEAD 1ce80c9) | düzeltme sonrası | **2155 passed / 0 failed / 98 skipped / 1 xfailed / 19 subtests, EXIT 0** (19:10) | titreme giderildi — 0 failed |

Ana paket 2254 toplanan = önceki 2246 (2147+98+1) + bu denetimde eklenen
8 Aşama 7 testi. Sayısal tutarlılık TAM.

## 3. Ana paket (`tests/`) aşama kırılımı — VERIFIED

Bu denetim dalında (`5676c55..36db0c4`) eklenen/güncellenen testler —
hepsi ana paket koşumunda GEÇTİ:

| Commit | Aşama | Test dosyası | İçerik |
|---|---|---|---|
| 1148500 | §3.2 regresyon | `test_exit_query_regression_20261210.py` | -2011 gölgeleme regresyonu (P0-11 dersi) |
| b9875c1 | §4.5 jeton v2 | `test_tf_gate_token_security_20261210.py` | 6-parça jeton, v1 RED, cutoff/mint/TTL |
| b9875c1 | §4.2 sağlayıcı | `test_tf_provider_20261210.py` | üretim TfEvidenceProvider (38 test) |
| 931e01e | §4.2 kural 8-9 | `test_tf_gate_integration_20261210.py` | TF kapısının gerçek veri hattına bağlanması |
| 3ccafbf | §5 Aşama 6 | `test_stage6_universe_selection_20261210.py` | 8 test: döngü bütçesi, TF ön filtresi, cap 2, pin'ler |
| 3ccafbf | §5 (güncelleme) | `test_brain_candidate_ordering_20261202.py` | 4 test yeni erteleme sözleşmesine (11/11) |
| 3ccafbf | §5 (izolasyon) | `test_brain_primary.py` | dedup testi tek adaylı izolasyona alındı |
| 36db0c4 | §6 Aşama 7 | `test_exit_research_20261210.py` | 8 harness testi (X1 look-ahead sözleşmesi dahil) |
| 1ce80c9 | §9 bulgu-düzeltme | `canary_live.py` (_fallback_loss_exit_eval) | R3B-16 titremesinin kök nedeni: kilitsiz UPDATE+commit → `rm._lock` altına (§9.1) |
| 1977f04* | §3 P0 | `test_p0_canary_20261210.py` (+ fake enjeksiyonlar) | 18 senaryolu P0 suiti |
| 18eb309* | §4 | latch suiti | startup SIZE_MISMATCH |

\* önceki oturum commit'leri (zincirde; baseline §3-§4'te doğrulandı).

Önceki oturum aşama koşumları (baseline belgesinden): Stage 2+3 18/18;
Stage 4 4/4 + aile 93/93; Stage 5 26+16=42/42. Bunların hepsi ana paketin
parçası olarak bu koşumda yeniden GEÇTİ.

## 4. tests_intelligence/ — VERIFIED

`canary_intelligence` paketi (Görev 12 karar döngüsü): 13 dosya,
**128/128 geçti** (14:52 — bootstrap/istatistik testleri hesap-yoğun).
PIPELINE_RESEARCH_READY statüsünün test temeli sağlam.

## 5. k4/ — VERIFIED

`k4/test_k4_open_coin_sl_intent.py`: **4/4 geçti** (0,3 sn). Kökteki
aynı adlı dosya da kalıtımsal koşumda geçti (k4/ paketi ile birlikte).

## 6. Kök `test_*.py` — kalıtımsal faz testleri — KISMİ

Nitelik: VPS-dönemi spot-bot faz testleri (faz 3-9; leverage/scan/
whale/strategy/confirm motorları). Ana canary paketinin (`tests/`)
ÖNCESİNDEN kalma; korunmayan sürüm. Bu makinede koşuldu:

- **193/194 geçti** — mevcut `leverage_engine`/`risk_engine`/
  `scan_engine`/`strategy_engine`/`whale_engine` modülleriyle uyumlu.
- **1 HATA**: `test_c6.py::test_run_once_c6` — `fixture 'label' not
  found`: dosya VPS'teki özel bir fixture bekliyor (parametreli script
  dönüşümü yarım). Kod hatası değil; koşum ortamı uyumsuzluğu.
- Kalıtımsal koşumda yerel SQLite DB'leri kullanıldı (repo içi/ağ
  yok; `tests/conftest.py` izolasyonu bu dosyaları KAPSAMAZ — yerel
  dosya yazımı offline sınırlar içinde).

## 7. BOT_KNOWLEDGE_BASE/TESTING/tests/ — VERIFIED

VPS'te çalıştırılmak üzere yazılmış "production-bound" testler
(`risk_engine` gerçek kod doğrulamaları; başlıklarında "RUN ON ZORIN"
notu). Bu makinede koşuldu: **10/10 geçti** — `risk_engine`'in bu
kopyadaki gerçek kodu VPS üretim sözleşmelerini (record_trade
idempotansı, notional tavanı, devre kesici) karşılıyor.

## 8. ÇALIŞTIRILAMAYAN testler (dosya + teknik neden)

| Dosya | Neden |
|---|---|
| `test_c3.py` | Toplama HATASI: `PermissionError: '/root/tmp…'` — VPS'e özgü mutlak yol (`sys.path.insert(0,'/root')` + /root altında geçici DB). Bu makinede /root erişilemez; kod VPS ortamı varsayıyor. |
| `test_fixes.py` | pytest testi DEĞİL (fonksiyon yok): import anında çalışan script; canlı `risk_state` SQLite şeması gerektirir → `TypeError: '>' not supported … None` (RiskEngine DB yükleyemeyince None döner). VPS-dönemi doğrulama scripti. |
| `tests/blok28_1_fake.py` | Test değil — FakeExchange ALTYAPISI (Binance USDⓈ-M semantik simülatörü); 10+ test dosyası import eder (koşumda dolaylı kullanıldı). |
| `tests/blok28_1_stopfire.py` | Test değil — fixture zenginleştirici (tetiklenmiş algo emri/userTrades sahne tamamlama); test dosyaları import eder. |

`test_c3.py` ve `test_fixes.py` koşulamadı ama kapsam kaybı YOK: her
ikisinin konusu (risk_state DB geçişi, C1 notional tavanı) ana pakette
`test_blok_*`, `test_c1_order_ids.py` ve BOT_KNOWLEDGE_BASE
testlerince güncel sürümle kapsanıyor.

## 9. Atlanan 98 test — gerekçeler — VERIFIED

`-rs` gerekçeli tam koşumdan (dosya-düzeyi toplama):

| Adet | Gerekçe | Sınıf |
|---|---|---|
| **90** | `E14 GUARD ATIATILDI — test oturumu guard altında değil; koşu /tmp/canary-stage55/run_guarded.sh ile yapılmalı` | **KASITLI güvenlik kilidi**: Aşama 5.5 giriş-yetkilendirmesi E14 testleri yalnız guard'lı koşucu altında çalışır (yetkilendirme yollarını sıradan oturumda çalıştırmamak için bilinçli tasarım). Sessiz kapsam kaybı DEĞİL. |
| **5** | `frozen engine not found: ~/futures-research/blok22/code/h1_engine.py` | Dış donmuş-motor artefaktı bu makinede yok (blok22 dönemi H1 motoru; repo dışı yol). |
| **3** | `kalibrasyon dosyası repo dışında (opsiyonel kilit)` | S4 kalibrasyon dosyası (test_stage_e_s4) — repo dışı veri-varlık kilidi. |

**Toplam: 98.** Üç gerekçe de veri/varlık-varlığı koşullu korumasıdır;
gizli/atıl kapsam YOK.

## 9.1. Koşum sırasında yakalanan ve DÜZELTİLEN gerçek hata — VERIFIED

Tam paket ikinci koşumu (`-rs`) **1 FAILED** verdi (ilk koşumda geçmişti):
`test_r3b_open_position_safe_exit_20261209.py::TestIdempotencyAndRaces::
test_r3b_16_concurrent_ticks_no_duplicate` — 12/12 tick
`OperationalError: database is locked`.

**Bu, koşum hatası değil GERÇEK kod hatasıydı** (titreme/flare):

- **Yeniden üretim**: izolede 1/6 ve 1/20 denemede FAIL; tam pakette
  sistem yüküyle birlikte görünürlüğü artar (~%5).
- **Kök neden (kanıtlı)**: `rm.db` PAYLAŞILAN tek SQLite bağlantısıdır
  (`check_same_thread=False`; canary_risk'te her erişim `RLock` ile
  serileştirilir). `_fallback_loss_exit_eval`'deki SAFE_EXIT
  UPDATE+commit çifti (canary_live.py:4911) `rm._lock` DIŞINDA
  çalışıyordu — **kanal_risk'teki tek kilitsiz erişim**. Eşzamanlı
  tick'lerde iki iş parçacığının ifadeleri aynı bağlantıda çakışınca
  SQLite anında SQLITE_BUSY döner (aynı-bağlantı çakışmasında
  busy-handler ÇAĞRILMAZ; timeout beklenmez).
- **Belirleyici deney**: hata anında TAZE bağlantı DB'ye anında
  yazabiliyor → dosya-düzeyi kilit YOK; paylaşılan-bağlantı iç durumu.
- **Üretim etkisi**: DOLAYLI — üretim `risk_tick`'i tek-iş-parçacıklı
  (hata tetiklenmez); R3B-16'nın "yarışta istisna OLMAMALI" sözleşmesi
  ihlal ediliyordu.
- **Düzeltme**: UPDATE+commit `with self.rm._lock:` altına alındı
  (commit `1ce80c9`; RLock + kilitsiz çağrıcı → kilitlenme riski yok).
- **Doğrulama**: 100/100 izole koşum 0 FAIL (öncesi ~%5); R3+R3B
  ailesi 63 passed + 11 subtests.

## 10. xfailed / subtests

- 1 xfailed: `test_realdata_placebo_calibration_20261207.py` — bilinen
  beklenen-başarısızlık (placebo FAIL bulgusunun test karşılığı).
- 19 subtests: parametreli alt senaryolar (pytest-subtests) — hepsi
  geçti.

## 11. Sonuç

- **2490 test geçti, 0 kaldı** (5 konum; tek hata ortam-uyumsuzluğu).
- Ana paket EXIT 0 — kabul ölçütü karşılandı.
- Kalıtımsal/VPS-dönemi dosyalar dürüstçe etiketlendi; koşulamayanların
  kapsamı ana pakette güncel karşılıklarıyla MEVCUT.
- Skip'ler veri-bağımlı koşullu korumalardır (§9 tablosu) — sessiz
  kapsam kaybı YOK; her biri kasıtlı veri-varlığı kilidi.

Push/merge/deploy YOK. Canlı sistem etkilenmedi.
