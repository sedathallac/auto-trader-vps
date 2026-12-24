# CANARY CANLI LOOP SAĞLAĞINLAŞTIRMA — 2026-12-24

Girdi: operatörün 2026-12-24 14:49–15:16 UTC tam sağlık taraması (salt-okunur)
+ "uçtan uca tara, eksik ve hataları kaynak kod ve canlıda düzelt; commit
push merge restart ne gerekliyse yap; bu loop'taki her şeye tam yetki"
talimatı. Emir GÖNDERİLMEDİ; pozisyon/emir uçlarına dokunulmadı.

## Bulgular → düzeltmeler

### P2-1 · forward-recorder geçiş çökmesi — DÜZELTİLDİ
**Kanıt** (VPS journal, futures-forward-recorder):
2026-12-24 07:03:01Z / 09:03:02Z / 18:06:01Z —
`forward_recorder.py:284 AttributeError: 'str' object has no attribute 'get'`
(bugün 3 tekrar; her çökme kalan sembolleri o geçişte atlıyordu; ana
döngü `except Exception` + 60sn sonra toparlıyor).

**Kök neden**: `/futures/data/basis` bazı sembollerde hata gövdesi döndürdü
(dict `{"code":…,"msg":…}` ya da düz metin). `for r in rows` dict
ANAHTARLARI (str) üzerinde döndü; `r.get("contractType")` AttributeError
üretti; uç-başı except demeti (RuntimeError/ValueError/KeyError/TypeError)
AttributeError'ı YAKALAMIYORDU → tüm `run_pass` çöktü.

**Düzeltme** (`deploy/forward_recorder.py` — üretim kopyasının tek kaynak
kodu; ek olarak `_get_dict_rows`/`_get_kline_rows` şekil denetimi,
`fetch_universe`/`fetch_funding_info` doğrulaması, except demetleri
genişletildi). Veri bütünlüğü etkisi YOK: PIT filtreleri/dedupe sözleşmesi
değişmedi; hata gövdesi artık uç-başı hata sayacı olarak sayılıyor.

**Süreç açığı (kapandı)**: üretim kaydedicisi `/opt/futures-forward-recorder/
forward_recorder.py` HİÇBİR repoda sürüm kontrolünde değildi (tek kopya
VPS'te, 2026-12-15'ten beri). Artık `deploy/forward_recorder.py` +
`deploy/futures-forward-recorder.service` repo'da; deploy'da birebir
eş tutulur.

### P3-1 · monitor kronik runner:release UNKNOWN — DÜZELTİLDİ
**Kanıt**: `tail -c 524288 /var/log/futures-canary/live_orders.jsonl |
grep -c RUNNER_START` → 0. Son RUNNER_START (09:45:08Z) 512KB pencerenin
dışında; kaydın liq_verified sözlüğü TEK SATIRI ~500KB. Birim her 15dk
exit 1 "FAILED" görünümü (DEGRADED); repo-health-scanner da işaretliyor.

**Kök neden**: sabit 512KB ileri pencere varsayımı ("son 512 KB yeterli")
yanlıştı — RUNNER_START yalnız restart'ta yazılır, aradaki trafik kaydı
pencereden saatlerde çıkarıyor. Log rotasyonu (P3-2) kaydı dosyadan
tamamen silerdi.

**Düzeltme** (iki katman):
1. `canary_runner._write_runner_start_mirror` — RUNNER_START kaydının
   aynası her başlangıçta canlı DB dizinine ATOMİK yazılır
   (`runner_start.json`; tmp + os.replace + fsync). Yazım hatası ölümcül
   DEĞİL (stderr uyarısı; runner akışı etkilenmez).
2. `deploy/canary_monitor.py` — okuma zinciri: önce ayna (rotasyon-
   dayanıklı), yoksa BOT_LOG'ta GERİYE DOĞRU 4MB'lık parça taraması
   (kayıt satırı parça sınırını aşabildiğinden eksik satır kuyruğu
   birleştirilir). Hiçbiri yoksa None → UNKNOWN (tahmin ÜRETİLMEZ).

Yan not: monitorün "RUNNER_START kaydinda entry_source alani yok" NA
metni bayattı — kayıt `entry_source: hyp031` içeriyor; yeni okuma zinciri
doğru etiketi görür.

### P3-2 · log rotasyonu yok — DÜZELTİLDİ
**Kanıt**: `/var/log/futures-canary` 407MB (live_orders 236MB +
strategy_cycles 117MB + live_cycles 72MB); yalnızca monitor logrotate'luydu.

**Düzeltme**: `deploy/logrotate-futures-canary` (weekly, rotate 12,
compress, delaycompress, copytruncate, dateext). copytruncate güvenli:
yazan süreç dosyayı her kayıtta yeniden açar (`canary_live._log`).
RUNNER_START okuması rotasyondan etkilenmez (P3-1 aynası).

### P3-3 · b08decd GitHub main'inde değil — DÜZELTİLDİ (bu release ile)
VPS HEAD b08decd (2026-12-24 hafta-slotu düzeltmesi) GitHub main
(1208297, 2026-12-17) üzerinde değildi. Bu dal b08decd üzerine inşa
edildi; PR ile main'e merge edildi ve VPS'e ff-only deploy yapıldı.
VPS dal adı (`fix/protection-no-such-order-p0-20261218`) içerikle
uyuşsuz diye kozmetik bulgu olarak kaldı — dal `prod` olarak yeniden
adlandırıldı (deploy aracı ff-merge yolu değişmedi).

### P4 · venv'de dev kütüphaneleri eksik — DÜZELTİLDİ (VPS tarafı)
repo-health-scanner günlük "E" gürültüsü: canary venv'inde
hypothesis/numpy/pg8000/psycopg/psycopg2/pytest eksik (yalnız test ve
araştırma dosyalarının import'ları; üretime etkisi YOKTU). Venv'e
kuruldu → tarayıcı sinyali temizlendi + VPS üzerinde test koşusu
(E14 guard) mümkün hale geldi.

### Ek gözlem (müdahale YOK)
- 2026-12-24 11:02/11:33Z borsa ağ timeout'ları (fapi premiumIndex,
  urllib3 ReadTimeout) — geçici; bot ve scanner kendini toparladı,
  tarama anında taze veri kanıtlı. Kod suçu YOK.
- 2026-12-24 09:39/09:45Z monitor 2× CRITICAL: sabahki b08decd deploy'unda
  manifest güncellemesi restart'tan SONRA yapılmış → kimlik uyuşmazlığı
  penceresi açılmış (operatör 09:49:29Z resume ile kapattı; mevcut
  manifest b08decd — çözülmüş). deploy_canary_release.py prosedürü
  (timer stop → merge → manifest → restart) zaten sıralamayı doğru
  yapıyor; bu seferki el yapımı deploy sırası sapmıştı.

## Testler
- Yeni: `tests/test_forward_recorder_p21_20261224.py` (16 test — şekil
  denetimi birim + çökme senaryoları + veri yolu/PIT korunumu),
  `tests/test_monitor_runner_state_20261224.py` (13 test — ayna önceliği,
  512KB-ötesi geriye tarama, parça sınırı aşan dev satır, rotasyon
  senaryosu, atomik/ölümcül-olmayan ayna yazıcı).
- Güncellenen: `tests/test_release_monitor_20261210.py` — yeni
  `CANARY_MONITOR_RUNNER_STATE` env anahtarı izolasyona eklendi (testler
  üretim durum dosyasını OKUMAZ — canlı yol reddi kapsamı genişledi).
- Lint ratchet: yeni ihlal 0 (worktree'de görülen 8 ihlal, sürüm kontrolü
  DIŞINDAKİ tests/test_market_data_recorder_* dosyalarına ait — başka
  oturumun izlenmeyen çalışmaları; commit'e dahil değil).

## VPS deploy adımları (bu release ile uygulanan sıra)
1. `deploy_canary_release.py --target <sha> --execute --renew-grant`
   (ff-merge + atomik manifest + bot restart + grant yeni örneğe;
   restart güvenli: koruma borsada algo SL, ENTRY pause kalıcı bayrak).
2. `deploy/forward_recorder.py` → `/opt/futures-forward-recorder/`
   (md5 doğrulaması) + `systemctl restart futures-forward-recorder`.
3. `deploy/logrotate-futures-canary` → `/etc/logrotate.d/futures-canary`
   (`logrotate -d` doğrulaması + bir zorla çevrim).
4. venv dev paketleri kuruldu.
5. `monitor --check-only` → runner:release OK (aynadan), genel HEALTHY.

## Güvenlik duruşu (değişmeyen)
STRATEGY_NO_GO sürüyor; canlı işlem yetkisi zinciri (grant, faz limitleri,
5TF kapısı, HYP-031 haftalık kesit) değişmedi. Bu release yalnız gözlem/
kayıt/monitor dayanıklılığı düzeltir — strateji koduna DOKUNMAZ.
