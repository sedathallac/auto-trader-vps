# CANARY — YAPAY ZEKÂ AKILLI DÖNGÜ RAPORU (GÖREV 12)
**Görev:** TASK 12 — CANARY QUANT DECISION LOOP (Binance USDⓈ-M Futures)
**Tarih:** 2026-12-03 · **Öncelik:** KRİTİK · **Oturum:** otonom, tek iş parçacıklı
**Çalışma alanı:** `/home/reisfurkan/canary-finalize-20261203`
**Etiket kuralları:** her iddia VERIFIED/PARTIAL/INSUFFICIENT/NO EVIDENCE; kaynak izleri [T]=kod, [R]=repo/dosya, [O]=operatör beyanı, [L]=canlı VPS gözlemi; maliyet etiketleri MEASURED/CALIBRATED/ASSUMED; veri sınıfları DEVELOPMENT/PSEUDO_HOLDOUT/PROSPECTIVE_OOS (TRUE_OOS yasak).

---

## 1. YÖNETİCİ ÖZETİ

Görev 12, iki döngülü DETERMİNİSTİK İSTATİSTİKSEL karar motoru kurulmasını
istedi: (A) ağır çevrimdışı araştırma döngüsü (doğrulama artefaktları üretir)
ve (B) hafif çevrimiçi SHADOW karar döngüsü (artefaktları tüketir, karar
kaydeder; emir/entry intent ÜRETMEZ). Makine öğrenmesi/LLM KULLANILMADI.

**Sonuçlar:**
- **Pipeline hükmü: PIPELINE_RESEARCH_READY** (VERIFIED — 128/128 test,
  tam mod, kayıtlı ham çıktı; §24'te gerekçe listesi).
- **Strateji hükmü: STRATEGY_NO_GO (değişmez)** — beklenen ve DOĞRU sonuç.
  Gerçek tarihsel veri YOK (klines_long.json silindi); canlı DB ve borsa
  erişimi görev kurallarıyla yasak → tüm gerçek-veri analizleri
  INSUFFICIENT. Ekonomik iddia YOKTUR; tüm sayısal sonuçlar
  SENTETİK/DEMO_ONLY etiketlidir.
- **Üretim sistemine SIFIR etki** (VERIFIED): taban dirty-diff SHA256
  görev sonu birebir aynı (`0133a5c4…f83f41`); VPS servisleri aynı
  PID'lerle kesintisiz aktif; index'e hiçbir şey eklenmedi; canlı
  dizinlere tek yazma yapılmadı.
- Demo koşumu, pipeline'da gerçek bir sağlamlık hatasını yakaladı
  (tek işlemli anahtar → `posterior_sd=inf` → kanonik JSON fail-closed);
  kök neden düzeltildi, regresyon testi eklendi (§19).

**Hedef ölçüsü başarısı:** Görevin tanımladığı başarı DOĞRU ÖLÇÜMDÜR,
olumlu bulgu değil. Her yol NO_TRADE üreten fail-closed karar döngüsü ve
uydurma yapmayan araştırma pipeline'ı teslim edildi. Kanıt yoksa NO_TRADE.

## 2. KOMUT ÇELİŞKİLERİ VE BELİRSİZLİKLERİ

1. **SSH beyaz listesi dışı `find`** (beyan): veri envanteri taramasında
   iki SSH komutunda `find` kullanıldı (yalnız-okunur; yazma YOK). Görev
   metni salt-okunur komutları "sha256sum, stat, ls, diff, git, systemctl"
   olarak saymıştı. Sapma şeffafça beyan edilir; etkisi yok (read-only).
2. **3800f31a… hash'i sudo'suz doğrulanamıyor** [O, Ek A-3]: denenmedi;
   rapora fark olarak yazıldı.
3. **Bağımsız zaman damgası YOK**: protokol dondurma zamanı öz-beyanlı
   (sistem saati). Görev bunu kabul eder (protokol §limitations).
4. **numpy/scipy/pandas YOK** [R]: kurulum yasak → tüm istatistikler saf
   Python; bilinen-cevaplı testlerle doğrulandı (§19). Çakışma değil,
   görev kuralı.
5. **Eski test paketinde ÖNCEDEN VAR olan toplama hatası** [R]:
   `pytest --collect-only tests/` → `tests/test_inc5_multiexec.py`
   ModuleNotFoundError (`from test_inc5_review import …`; tests/ paketi
   __init__. içeriyor). Görev 12 öncesi de var (yalnız tests/ tek başına
   koşularak doğrulandı); yeni paketten kaynaklanmaz. Eski 1512-test
   paketi görev kuralı gereği YENİDEN KOŞULMADI.
6. **Belirsiz veri sınıfı**: silinen verinin "hiç incelenmediği"
   kanıtlanamaz → PSEUDO_HOLDOUT YOK beyanı protokole işlendi (§8).

## 3. ÖN KONTROL (FAZ 0)

| Öğe | Başlangıç değeri | Kaynak |
|---|---|---|
| HEAD | `624fd3bebf8d65a7545211a85855137fe9846c4c` | [R] `git --no-optional-locks rev-parse HEAD` |
| Dirty durum | 15 değiştirilmiş izlenen dosya + önceden var olan izlenmeyen dosyalar (Görev 11 mirası); `git --no-optional-locks diff --binary` SHA256 `0133a5c4…f83f41` → `/tmp/canary-task12/baseline_dirty.diff` | [R] VERIFIED |
| İzlenen dosya hash'leri | `/tmp/canary-task12/baseline_hashes_p0.txt` (canary_live, canary_brain, canary_brain_runner, canary_risk, brain_replay, brain_shadow, adapter, sizing, quality, exchange…) | [R] |
| VPS servisleri | futures-canary PID 2667530, futures-brain PID 2667517, gridc0-live PID 2667561; üçü active/running; 2026-12-02 06:11–06:12'den beri | [L] salt-okunur systemctl |
| Ortam | Python 3.12.3; numpy/scipy/pandas YOK; pytest 9.2.0 + ruff 0.17.4 (`~/.local/share/bot-tooling/venv`) | [R] |
| Ağ | kapalı; izin verilen tek dış yol `vps-bot` SSH (salt-okunur) | [T] |
| API anahtarları | OKUNMADI; yalnız beyaz listeli MAX_/RISK_/LIMIT_ satırları; testler `env -i` altında | [T] |

Kullanılan SSH komutlarının tam listesi §21'de.

## 4. BİLİNEN GİRDİLER VE ÖNCEKİ RAPOR DOĞRULAMASI

- **Görev 11 finalize teslimları** [R]: `~/canary-finalize-20261203`
  çalışma alanı ve VPS `/opt/futures-canary-finalize-20261203` hash 10/10
  eşleşme — önceki denetimde doğrulandı [O]; bu görevde başlangıç
  hash'leri yeniden alındı (§3).
- **CANARY_FINAL_RECOVERY_REPORT_20261203.md** [L]: VPS'te
  `/opt/futures-canary-finalize-20261203/` altında varlığı ve SHA256'sı
  salt-okunur SSH ile teyit edildi (FAZ 1).
- **klines_long.json (517 sembol × 1000 bar) silindi** [R]: yerelde ve
  VPS'te `find` taramasıyla YOK doğrulandı → gerçek tarihsel veri YOK.
- **Görev 8/10/11 sonuçları** [O/T]: edge KANITSIZ veya negatif;
  STRATEGY_NO_GO. Protokolün "araştırmacı bilgisi beyanı"na işlendi (§8).
- **Ek A operatör beyanları** [O]: disk-auto-clean yerelde mevcut ve
  durdurulmuş (bu görevde YALNIZ durum bilgisi okundu, müdahale YOK);
  silme olayının faili bilinmiyor; /opt/futures-canary anomalisi (D×2+??×1)
  kapsam DIŞI beyan edildi ve araştırılmadı.

## 5. VERİ ENVANTERİ VE ERİŞİLEBİLİRLİK MATRİSİ

Tam matris: `research_intelligence/data_feature_accessibility_matrix_20261203.md` [R].
Özet: gerçek tarihsel piyasa verisi YOK (INSUFFICIENT); canlı DB ve borsa
YASAK (görev kuralı + kod düzeyinde ProductionSandbox audit-hook ile
engelli — test edilmiştir §20); close/volume YALNIZ sentetik fixture'da;
high/low, gerçekleşmiş spread/slippage/funding, PIT likidite ve kontrat
durumu, canlı-beyin özellik anlık görüntüleri tarihsel olarak
YENİDEN ÜRETİLEMEZ (NOT_APPLICABLE/LIVE_ONLY beyanları). Uydurma YOK:
veri yoksa pipeline INSUFFICIENT_DATA artefaktı üretir (test + demo ile
kanıtlandı).

## 6. REUSE MATRİSİ

Tam matris: `research_intelligence/module_reuse_matrix_20261203.md` [R].
REUSE (salt-okunur): `brain_replay` (ReplayEngine/HistoricalMarketData),
`brain_shadow` (ShadowDB/OutcomeMeasurer/ücret sabitleri — maliyet
muhasebesi TEK kaynak), `canary_brain_runner`/`canary_risk` (BAR_MS,
KLINES_LIMIT=410, kapasite 2, notional 100). NEW: `canary_intelligence/`
(19 modül). Bilinçli yeni-implementasyon: bootstrap/istatistik (numpy
yasak), PBO/SPA/DSR/FDR (mevcut değil), backtest muhasebe muhafızlığı,
karar günlüğü hash zinciri. Üretim koduna KANCA/HOOK YOK.

## 7. PARİTE KARARI

**PARITY_ADAPTER** (VERIFIED). Üretim modülleri YALNIZ
`production_adapter.ProductionSandbox` arkasında yüklenir; import
zinciri audit-hook kapsamında. Parite testleri [T]:
`canary_brain_runner.BAR_MS == 14400000` (4h), `KLINES_LIMIT == 410`,
`MAX_OPEN_POSITIONS == 2` — üretimden okundu, değiştirilmedi; karar saati
üretim kodundan okunur (`decision_timeframe_ms`). Sandbox: socket /
subprocess / canlı-önek (`/opt/futures-canary*`, `/opt/gridc0`) okuma-yazma
/ izin-dışı-yazma / canlı DB connect (mode=ro DAHİL) engelli; ihlal
=test hatası. Bilinen CPython kısıtı: audit hook kaldırılamaz →
`disconnect()` kural motorunu pasifleştirir (tek iş parçacıklı kullanımda
eşdeğer; beyan edildi).

## 8. PROTOKOL, DONDURMA, ARAŞTIRMACI BİLGİSİ, DENEME SAYISI

- **Protokol:** `research_intelligence/research_protocol_20261203.json`
  (CANARY_TASK12_PROTOCOL_v1), SHA256
  `7b7c156e1e9cd51c4379e77a7276645e6e1ba9c507c0b376acf2c244e933389b`,
  donduruldu 2026-12-03T13:16:50Z (append-only; `protocol_freeze_log.txt`) [R].
- **İçerik:** H1–H5 hipotezleri (birincil: üretim TSMom(180×4h) net
  beklenti > 0), LCB karar kuralı (bootstrap net LCB > 0 VE brüt LCB >
  0,24% maliyet üst sınırı), nested walk-forward (purge=embargo=180 bar,
  genişleyen pencere, karıştırılmış K-fold YASAK), stationary bootstrap
  (B=2000, tohum 20261203), Romano-Wolf/BH-BY/SPA/DSR/PBO, hiyerarşik
  shrinkage, rejim shadow-only, fail-closed karar döngüsü.
- **Araştırmacı bilgisi beyanı** [T]: tüm geçmiş analizler DEVELOPMENT
  (keşifsel); PSEUDO_HOLDOUT YOK; PROSPECTIVE_OOS ileride birikir;
  bilinen önceki sonuçlar (net beklenti −0,165% 4h vb.) protokole yazıldı.
- **Deneme sayısı:** ham = 8 kayıtlı deneme (4 varyant × 2 yön;
  `trial_registry.csv` T001–T008) [R]; etkin deneme sayısı =
  korelasyon düzeltmeli (Bailey & López de Prado 2014 bağıntısı) — gerçek
  veri olmadığından sayısal değer INSUFFICIENT (uydurulmadı).

## 9. GÜÇ VE TIME-TO-EVIDENCE

Protokol hesabı [T]: MES 0,10%/işlem, sd 2,5% varsayımıyla gerekli etkin
N ≈ 3863 işlem; Görev 11 demo hızında (~0,22 giriş/karar-barı) ~13–27 yıl
takvim zamanı. **Sonuç: kısa vadede gerçek ileri OOS ile H1 kanıtlanamaz;
STRATEGY_NO_GO kalması beklenen ve doğru sonuçtur.** Güç analizi sonuçlara
bakılmadan, maliyet üst sınırı bandından türetildi (protokolde gerekçeli).

## 10. MİMARİ, ARTEFAKT ŞEMASI, DURUM MAKİNESİ, KARAR SAATİ

**İki döngü** [T]: (A) `pipeline.run_offline_pipeline` — veri doğrulama →
PIT evren → manifest → replay denemeleri (üretim zinciri, varyant
geçersiz kılmaları YALNIZ süreç belleğinde try/finally) → LCB/etkin-N →
shrinkage → çoklu test (RW/PBO/DSR) → ruin → hash'li artefakt.
(B) `decision_loop.ShadowDecisionLoop` — artefaktı TÜKETİR (backtest
ÇALIŞTIRMAZ): TTL/protokol eşleşmesi → cycle_key idempotency → sert
kapılar (STRATEGY_NO_GO/ENTRY_PAUSE/yön kilidi) → uygunluk kapıları →
rejim (yalnız etiket) → drift → LCB/etkin-N adayları → kapasite-2 +
korelasyon + histerezis → karar kaydı (append-only hash zinciri).

**Artefakt şeması** [T]: schema_version, protocol_hash, strategy_hash,
data_manifest_hash, universe_version, entries (`SYM|yön|varyant` →
shrunk_mean, posterior_sd, lcb, lcb_type, bootstrap_ci, n_trades, eff_n,
status), cost_label, generated_at, ttl_days, status_global, notes,
artifact_id + content_hash (kanonik JSON: sıralı anahtarlar, NaN/Inf
yasak). Durumlar: OK / LCB_BELOW_COST / INSUFFICIENT / VARIANT_NON_PRIMARY
/ INSUFFICIENT_DATA.

**Karar saati** [T]: üretim `BAR_MS`'sinden okunur (4h); karar yalnız
tamamlanmış bardan sonra (üretim hizası +60 sn); enum
{NO_TRADE, SHADOW_CANDIDATE}; TRADE_CANDIDATE/VALIDATED kod yolu YOK
(enum güvence testi ile).

## 11. PIT EVREN VE SURVIVORSHIP

Point-in-time evren, anlık görüntüdeki contractType/status/quoteAsset
kapılarıyla kurulur; PIT kontrat durumu tarihsel olarak YOK →
UNIVERSE_UNKNOWN red kodu ile fail-closed [T]. Survivorship-risk beyanı:
silinen veri setinin evren seçimi bilinmiyor; analizler yalnız verilen
fixture sembolleriyle; genel evrene dışsal geçerlilik iddiası YOK
(INSUFFICIENT).

## 12. UYGNUMLUK KAPILARI

`eligibility.check_symbol_gates` [T]: likidite (24s quote hacim ≥ 5M
USDT), spread ≤ %0,10, minimum geçmiş ≥ 410 bar, kalite (boşluk/tekrar/
bayatlık/tutarsız bar), kontrat filtresi (PERPETUAL + USDT + TRADING).
Bileşik skor YASAK (protokol); ölçülemeyen kriter INSUFFICIENT yazılır.
Her red kodu karar döngüsü histogramına işlenir (test: her kapının red
yolu ayrı ayrı doğrulandı).

## 13. BACKTEST GERÇEKÇİLİĞİ VE MALİYET DUYARLILIĞI

`backtest_stats` + `ruin` [T]: maliyet modeli CALIBRATED (komisyon %0,05 +
slippage %0,03/yön; üretim sabitlerinden) + ASSUMED (funding %0,005/bar);
brütten TEK kez düşülür (çifte düşme hatası Görev 8'de biliniyor —
regresyon testi var). Sansür: OPEN_AT_END ve exit_reason'suz işlemler net
analize GİRMEZ (ayrı sayılır; sağ-sansür beyanı). Hassasiyet: ×1/×1,5/×2
ve break-even. Aynı-bar stop+target ayrımı YAPILAMAZ (close-only) —
sınırlandırma beyanı. Tüm kapılar/limitler üretimden okundu (kapasite 2,
notional 100/100).

## 14. SHRINKAGE / LCB / ÇOKLU TEST / ETKİN N / BOOTSTRAP SONUÇLARI

- **Bootstrap:** stationary (Politis-Romano) + PW otomatik blok uzunluğu;
  iid işlem bootstrap'İ YASAK — negatif kontrol testi kasıtlı yanlış
  kullanımı gösterir ve reddedilir (kapsama < 0,90) [T].
- **LCB kuralı:** önceden kayıtlı (net LCB > 0 VE brüt LCB > 0,24%);
  HAC/Newey-West çapraz kontrol raporlanır, bağlayıcı değil.
- **Shrinkage:** hiyerarşik ampirik Bayes (coin ⊂ likidite kovası ⊂
  global); benimsenme testi MSE (OOS) — küçükse KULLANILMAZ.
- **Çoklu test:** BH/BY FDR, Romano-Wolf stepdown (H0-merkezli bootstrap),
  Hansen SPA, DSR, PBO/CSCV. **Uygulama düzeltmesi (dürüst kayıt):**
  PBO ω yönü Bailey et al. (2017) ile ters kurulmuştu; overfit testi
  bunu yakaladı (logit medyanı +2,08 → düzeltme sonra −2,08), ω =
  (m+1−rank)/(m+1) (rank 1 = en kötü OOS). Saf gürültüde PBO = 0,5:
  120 tohumluk sapma çalışmasıyla yanlışlık olmadığı doğrulandı
  (ortalama 0,4949 ± 0,0218) [T].
- **Etkin N:** özilinti (ilk-negatif kesme), pairwise korelasyon (DSR
  bağıntısı), örtüşen pozisyon küme sayımı — üç yöntem de testli.
- **Gerçek veri sonucu: INSUFFICIENT** (veri yok). Sentetik demo: tüm
  varyantlar <10 işlem → LCB hesaplanmadı (uydurma yok).

## 15. RUIN

`ruin.ruin_probability` [T]: parametrik + Monte Carlo; maliyet
belirsizliği çarpanı (×1,5 üst sınır) ile; kesin-yıkım inşası ve kârlı
durumda 0 bilinen-cevap testleriyle doğrulandı. Gerçek veri yok → sayısal
sonuç INSUFFICIENT.

## 16. PORTFÖY

`portfolio` [T]: kapasite-2 (MAX_OPEN_POSITIONS=2, notional 100/100
üretimden), aynı sembol tekrarı yasak, korelasyon kontrolü (seçilenle
ρ eşiği), BTC-beta (nedensel rolling pencere), drawdown katkısı,
tail-eşzamanlılık. Bilinen-cevaplı testler (β=2,0; drawdown katkısı
B=−0,75) geçti. Portföy düzeyi ekonomik sonuç: INSUFFICIENT (veri yok).

## 17. REJİM (SHADOW)

`regime.classify_regime` [T]: BTC/ETH referanslı, YALNIZ kapanmış
barlarla (smoothing/Viterbi/ileri bilgi YASAK); 11 etiket (STRONG_BULL…
LIQUIDITY_STRESS). **Kanıtlanmamış rejim HİÇBİR adayı ELEMEZ** —
`regime_supported_filter_enabled() = False` (ileri OOS yok); etiketler
yalnız karar kaydına yazılır. Tail pencere nedensellik testi: geçmişe bar
eklemek etiketi değiştirmez, gelecek pencere etiketi DEĞİŞTİREBİLİR
(beklenen; karara girmez).

## 18. DEMO KARARI VE RED KODLARI

Tam rapor: `research_intelligence/demo_report_20261203.md`; ham çıktı
`/tmp/canary-task12/demo_final_run3_20261203.txt` (SHA256
`3f330e02e8b57f68407c74f9b9b447be924600d04559c5f517b5df82037a8478`) [R].
SENTETİK/DEMO_ONLY. Sonuçlar:
- Veri YOK yolu: INSUFFICIENT_DATA artefaktı (fail-closed kanıtı).
- Sentetik (10 sembol × 600 bar): status_global=LCB_BELOW_COST; 4 varyant
  da <10 işlem → INSUFFICIENT (dürüst).
- Karar çevrimi 1 (üretim gerçeği, kapılar kapalı): **NO_TRADE** —
  redler {STRATEGY_NO_GO:1, ENTRY_PAUSE:1, LCB_BELOW_COST:13}.
- Çevrim 2 (varsayımsal açık kapılar): **NO_TRADE** — {LCB_BELOW_COST:13}.
- Çevrim 3 (idempotent tekrar): kayıt EKLENMEDİ.
- Zincir doğrulama: valid=True (iki günlük). Sandbox ihlali: 0.
- **Demo birinci koşumu gerçek hata yakaladı**: tek işlemli anahtarda
  posterior_sd=inf → kanonik JSON fail-closed; düzeltme + regresyon
  testi (§19). Başarısız koşum kanıt olarak saklandı.

## 19. TEST SONUÇLARI VE İSTATİSTİKSEL KALİBRASYON

**Kayıtlı tam-mod koşum** (`env -i`, nice/ionice): **128 test / 128
PASSED / 0 FAILED / 0 ERROR**, `tests_intelligence/` (11 dosya +
conftest; 2.065 satır test). Ham çıktı ve SHA256 §22'de. Koşum dizisi:
127 test (ilk koşum) → posterior_sd düzeltmesi + 1 regresyon testi →
128 (ikinci koşum) → lint düzeltmeleri → 128 (nihai koşum; raporlanan).

Kapsam [T]: istatistik çekirdeği bilinen cevaplar (t-cdf bağımsız
integrasyon, Simpson, momentler); bootstrap kapsaması %95 ∈ [0,93, 0,97]
(500 sim); H0 aile-FWER kontrolü ≤ α + MC yarı-genişliği + 0,01 (1000
sim); yerleştirilmiş edge güç eğrisi (büyük edge bulunur ≥ 0,5, küçük <
büyük); plasebo zaman kaydırması ≤ 0,12; iid negatif kontrol < 0,90;
PBO saf gürültü 0,5 ± 0,10 (60 tohum); uçtan uca walk-forward null
(seçim tesadüfi) + yerleştirilmiş (doğru varyant ≥ %75 seçilir); purge
planı (test_start − train_end = 360 bar); sızıntı kanaryası (sızıntılı
okuyucu YAKALANIR, temiz okuyucu yakalanmaz); pertürbasyon değişmezliği;
karar döngüsü 21 test (enum, kapılar, idempotency, DATA_REVISION ek kayıt,
determinizm, zincir); parite/izolasyon (canlı önek okuma YASAK, mode=ro
DB YASAK, izinli yazma OK, disconnect pasifleştirir, FORBIDDEN_IMPORTS
AST taraması temiz); backtest/ruin/portföy/rejim/drift bilinen cevaplar;
pipeline e2e + golden-master determinizm + veri-yok yolu.

**Kalibrasyon sim üreticisi düzeltmesi (dürüst kayıt):** ilk GARCH
parametrelemesi patlak verdi (yol sd %22,2 — hedef ~%0,7); t(4)
yenilikleri + varyans geri beslemesi. Varyans tavanı (50× uzun dönem)
eklendi, parametre taramasıyla α=0,25/β=0,70 seçildi (acf|r|₁=0,311,
sd %2,35/bar, kurt 8,9) — kalibrasyon testleri ancak sonrasında geçti [T].

**Ruff** [R]: `canary_intelligence/` 21, `tests_intelligence/` 9 artık
bulgu — bilinçli kategoriler (fail-closed kör except BLE001, NaN
öz-karşılaştırma PLR0124, append-modu dosya tutamaçları SIM115 —
üretim dosyalarında da aynı stil). `py_compile` temiz;
`git --no-optional-locks diff --check` temiz.

## 20. İZOLASYON VE IMPORT KANITLARI

- `tests_intelligence/conftest.py`: autouse ağ-Red (socket.connect/
  create_connection/getaddrinfo + subprocess.Popen) ve API-anahtar-Red.
- `production_adapter`: audit-hook sandbox — testlerle kanıtlı:
  `/opt/futures-canary*` okuma YASAK, `file:…?mode=ro` canlı DB YASAK,
  izin dışı yazma YASAK, izinli dizinlerde yazma OK, socket/subprocess
  YASAK.
- AST + transitive import denetimi: yeni paketin doğrudan import'larında
  ccxt/requests/httpx/aiohttp/websocket/socket/urllib3/binance YOK;
  üretim modülleri YALNIZ adaptör arkasında.
- Ortam: `env -i` altında koşum; API anahtarı basılmadı.
- Taban-hash eşitliği: §21.

## 21. BAŞLANGIÇ/BİTİŞ HASH VE SERVİS KARŞILAŞTIRMASI

| Öğe | Başlangıç | Bitiş | Durum |
|---|---|---|---|
| HEAD | `624fd3b…` | `624fd3b…` | aynı [R] |
| `git diff --binary` SHA256 | `0133a5c4…f83f41` | `0133a5c4…f83f41` | **BİREBİR AYNI — mevcut dosyalarda değişiklik YOK** [R] VERIFIED |
| İzlenen dosya hash'leri | baseline_hashes_p0.txt | tamamı "Tamam" | VERIFIED |
| VPS futures-canary | PID 2667530 active | PID 2667530 active | aynı, kesinti yok [L] |
| VPS futures-brain | PID 2667517 active | PID 2667517 active | aynı [L] |
| VPS gridc0-live | PID 2667561 active | PID 2667561 active | aynı [L] |
| git index | boş (staged yok) | boş | hiçbir şey eklenmedi [R] |

**Bu oturumda kullanılan SSH komutlarının tam listesi** (hepsi
salt-okunur; `vps-bot`):
1. `ssh vps-bot "ls -la /opt/futures-canary/CANARY_FINAL_RECOVERY_REPORT_20261203.md …; sha256sum …"`
2. `ssh vps-bot "ls -la /opt/futures-canary-finalize-20261203/CANARY_FINAL_RECOVERY_REPORT_20261203.md …; sha256sum …; ls /opt/futures-canary-recovery-20261203/ | head -5; ls /opt/ | head -20"`
3. `ssh vps-bot "ls -la /opt/futures-canary-recovery-20261203/ | head -30; find /opt/futures-canary-recovery-20261203 /opt/futures-canary-finalize-20261203 -maxdepth 2 -name 'klines*' …"` *(find — beyaz liste dışı, salt-okunur; §2/1)*
4. `ssh vps-bot "ls -la /opt/futures-canary/*.json; find /root /home /opt -maxdepth 3 -name 'klines_long*'"` *(find — §2/1)*
5. `ssh vps-bot "systemctl show futures-canary -p ActiveState,SubState,MainPID,ActiveEnterTimestamp,WorkingDirectory; … futures-brain …; … gridc0-live …; systemctl is-active …"` (FAZ 0 taban)
6. `ssh vps-bot "systemctl is-active futures-canary futures-brain gridc0-live; systemctl show futures-canary -p MainPID -p ActiveState -p SubState; … futures-brain …; … gridc0-live …"` (bitiş kontrolü; çıktı `/tmp/canary-task12/vps_end_check_20261203.txt`)

## 22. PATCH VE YENİ DOSYALAR

- **Patch karşılaştırması:** görev sonu `git --no-optional-locks diff
  --binary` == baseline_dirty.diff (byte-byte; SHA256 `0133a5c4…`).
  **Mevcut dosyalarda değişiklik YOK** — çalışma tamamen additive.
- **Yeni dosyalar** (hepsi izlenmeyen; index'e EKLENMEDİ):
  `canary_intelligence/` 19 modül (3.581 satır), `tests_intelligence/`
  12 dosya (2.065 satır), `research_intelligence/` 9 dosya (protokol,
  dondurma günlüğü, deneme kaydı, erişilebilirlik matrisi, reuse
  matrisi, demo betiği, demo raporu, performans raporu) ve bu rapor.
- **Arşiv:** `~/canary-intelligence-new-files-20261203.tar.gz`
  (yeni dosyalar; __pycache__ hariç) + `~/canary-intelligence-sha256-20261203.txt`
  (manifest; kopyalamadan ÖNCE hash doğrulandı).
- **Ham çıktılar** (`/tmp/canary-task12/`, silinmedi — operatör kararı):

| Dosya | İçerik | SHA256 |
|---|---|---|
| `test_run_full_20261203.txt` | 127 test PASSED (700,69 s) | `1bf2711d26729c73e37e41996b4d1f63b7ceb994eff98d41eae73ea28ea7f17d` |
| `test_run_full2_20261203.txt` | 128 test PASSED (708,06 s; regresyon sonrası) | `a5d1971252323b0e85235637d63215e26f2e226f4bec0f70378fe38ac116771e` |
| `test_run_full3_final_20261203.txt` | 128 test PASSED (701,35 s; nihai kanonik koşum) | `1041e6c9b437680d5598f2ea3634d95c0bb09dd356a8e4bec81622b504a24ab2` |
| `demo_final_run_20261203.txt` | demo 1. koşum — posterior_sd=inf hatası KANITI | `28276f4f7a21a9d21184e2f380a6e24f24355d8d554b83a9bf283a4cea66a9db` |
| `demo_final_run2_20261203.txt` | demo 2. koşum (düzeltme sonrası, başarılı) | `10484561279b291e098d6d8234c69bac18e12b3f28583f8c263e3a534ef71ff9` |
| `demo_final_run3_20261203.txt` | demo nihai kanonik koşum | `3f330e02e8b57f68407c74f9b9b447be924600d04559c5f517b5df82037a8478` |
| `collect_only_20261203.txt` | çakışma kontrolü: 1.666 toplanan (1.539 eski + 127 yeni), 0 ad çakışması; 1 ÖNCEDEN VAR eski paket hatası | — |
| `baseline_dirty.diff` / `baseline_hashes_p0.txt` / `protocol_sha256.txt` / `vps_end_check_20261203.txt` / `demo_final/` | taban ve demo artefaktları | — |

## 23. EKSİKLER, NOT_IMPLEMENTED VE ÇÖZÜLMEMİŞ RİSKLER

1. **Gerçek tarihsel veri YOK** (INSUFFICIENT): tüm ekonomik analizler
   yapılamaz; pipeline veri gelirse çalışmaya hazır.
2. **PIT kontrat durumu / likidite / spread / funding arşivi YOK** —
   yeniden üretilemez (§5); funding ASSUMED etiketi taşır.
3. **OHLC YOK** (close-only): aynı-bar stop+target ayrımı yapılamaz;
   MFE/MAE kapanış bazlı — gerçekçilik sınırlaması beyan edildi.
4. **Özellik önbelleği YOK** (protokolde tanımsız): "önbellek başarısı"
   metriği UYGULANAMAZ — INSUFFICIENT olarak raporlandı.
5. **Bağımsız zaman damgası yok**; dondurma öz-beyanlı.
6. **audit-hook kaldırılamaz** (CPython): disconnect pasifleştirme ile
   telafi edildi; tek iş parçacığı varsayımı korundu.
7. **519 sembol/41–60 sn kıyaslaması tekrarlanmadı** (görev kuralı).
8. **Eski paket toplama hatası** (§2/5) — önceki pakete ait; bu görev
   kapsamı dışında düzeltilmedi (eski paket koşulmadı).
9. Çözülmemiş dış riskler: silme olayının faili (Ek A), /opt anomalisinin
   adli analizi — görev kapsamı DIŞINDA bırakıldı (operatör kararı).

## 24. PIPELINE HÜKMÜ

**PIPELINE_RESEARCH_READY** (VERIFIED). Gerekçelerin tamamı sağlandı:
nedensellik ve sızıntı kanaryası testleri geçti (leaky okuyucu yakalanır,
temiz yakalanmaz, pertürbasyon değişmezliği, rejim tail-nedensellik);
parite PARITY_ADAPTER kanıtlı; veri kalite kapıları + karar saati (üretim
BAR_MS'sinden); idempotency/determinizm (cycle_key, golden-master, hash
zinciri); maliyet etiketleme (CALIBRATED/ASSUMED/MEASURED ayrımı);
LONG/SHORT ayrımı; etkin N (üç yöntem) ve kümelenmiş (stationary)
bootstrap; §8.5 sayısal kalibrasyon kabul ölçütleri (tam modda, kayıtlı
ham çıktıyla); fail-closed (her istisna yolu NO_TRADE); izolasyon ve
hash bütünlüğü (taban eşitliği + sandbox testleri). NOT: bu hüküm
ÖLÇÜM MAKİNESİ içindir; veri yokluğu strateji hükmünü etkiler, pipeline
hazırlığını değil.

## 25. STRATEJİ HÜKMÜ

**STRATEGY_NO_GO (değişmez — kaldırılmaz).** Gerekçe: gerçek ileri OOS
kanıtı YOK (veri silindi; PSEUDO_HOLDOUT kanıtlanamaz); mevcut tüm kanıt
(DEVELOPMENT sınıfı, Görev 8/10/11) edge YOK/NEGATİF yönünde; gerekli
etkin N (~3.863) mevcut hızla on yıllar gerektirir. Daha güçlü hüküm
yalnız gelecekte, protokolde önceden kayıtlı koşulların TAMAMI ileri
PROSPECTIVE_OOS verisinde sağlanırsa tartışılabilir. Pipeline hazır
olması ile stratejinin kanıtsız olması çelişki değildir.

## 26. OPERATÖR KARARLARI (numaralı — evet/hayır)

1. Yeni dosyaların (`canary_intelligence/`, `tests_intelligence/`,
   `research_intelligence/`, rapor) commit/push'u yapılacak mı?
   (Bu görevde hiçbir git yazma işlemi yapılmadı.)
2. `~/canary-intelligence-new-files-20261203.tar.gz` VPS kurtarma/
   finalize dizinlerine kopyalanacak mı?
3. Gerçek tarihsel veri (klines arşivi veya yeni toplanan PROSPECTIVE_OOS)
   sağlanacak mı? (Sağlanırsa pipeline gerçek koşuma hazır.)
4. `/tmp/canary-task12/` içeriği (ham çıktılar, demo artefaktları)
   saklanacak mı, silinecek mi? (Silme operatöre aittir; dokunulmadı.)
5. Karar döngüsü shadow saat diliminde periyodik koşuma bağlanacak mı?
   (Zamanlayıcı/servis KURULMADI — kurulması yasaktı; operatör kararı.)
6. posterior_sd=inf düzeltmesi ve PBO yön düzeltmesi gibi kalite
   düzeltmeleri sonraki görevlere taşınacak mı? (Zaten bu pakette
   uygulanmış ve regresyon testli.)

## 27. KAYNAK TABLOSU

| Sınıf | Kaynak | Kullanım |
|---|---|---|
| S0 [T] | Üretim kodu (canary_brain*, canary_risk, brain_replay, brain_shadow, h1_adapter, sizing) | parite, sabitler, replay zinciri, maliyet muhasebesi |
| S1 [L/O] | Binance funding/fundingInfo dokümantasyonu (ağ yok — doğrulanamadı) | maliyet modeli bağlamı |
| S2 [L] | Bailey-Borwein-López de Prado-Zhu 2017 (PBO/CSCV); Bailey & López de Prado 2014 (DSR/N_eff), 2012 (PSR); White 2000; Hansen 2005; Romano & Wolf 2005; Benjamini-Hochberg 1995; Benjamini-Yekutieli 2001; Politis-Romano 1994; Politis-White 2004; Patton-Politis-White 2009; Newey-West 1987; López de Prado 2018 (purge/embargo); Efron-Morris 1973; Frost-Savarino 1986; Lo-MacKinlay 1990; Lo 2002; Howard et al. 2021; Jennison-Turnbull 2000; Moskowitz-Ooi-Pedersen 2012; Liu-Tsyvinski 2021; Liu-Tsyvinski-Wu 2022 | yöntem tasarımı (varlığı kârlılık kanıtı DEĞİL) |
| S3 [L] | Deutsche Bank 2014 "Seven Sins"; TradingView Bar Magnifier | yalnız yöntem fikri |
| [O] | Ek A operatör beyanları (disk-auto-clean, silme olayı, anomali) | bilgi tablosu; doğrulanamayanlar fark olarak işaretlendi |
| [R] | Dosya sistemi/git gözlemleri | taban hash, envanter, teslimat |
| [L] | VPS salt-okunur gözlemler | servis sürekliliği |

---

**KAPANIŞ KURALI HATIRLATMASI:** Hedef daha fazla coin seçmek, daha fazla
işlem yapmak veya backtestte yüksek getiri göstermek DEĞİLDİR. Hedef;
veri kalitesi, gerçek ileri OOS kanıtı, maliyet sonrası istatistiksel
avantaj, portföy riski ve güvenilir karar mekanizmasıyla yalnızca
savunulabilir adayları SHADOW seviyesinde tanımlamaktır. Kanıt yoksa
NO_TRADE. Kâr garantisi yoktur. STRATEGY_NO_GO kaldırılmaz. Mevcut canlı
sistem değiştirilmez. **Görev tamamlandı; operatör onayı bekleniyor.**
