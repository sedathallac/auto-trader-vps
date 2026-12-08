# G1 LİNT KAPANIŞ RAPORU — Talimat F §5 (2026-12-08)

- **Yetki:** TALİMAT F §5 (2026-12-08) — "flake8 kurulumu; G1 gerçek
  exit code ile; TC001 yalnız ilgili testte strict xfail; 11 kırmızı
  testin diff'leri main@153afb6'ya karşı; test silme/gevşetme/CostGate
  azaltma YASAK; tam paket yalnız bütün değişikliklerden sonra BİR DEFA"
- **Tarih:** 2026-12-08 (UTC)
- **Kanıt dizini:** `~/canary-realdata-20261205/pipeline_full/
  g1_flake8_20261208/` — ilk koşum logu (704 ihlal, EXIT=1, sha256
  2626f82c…b9c2) + `semantics_verification/` (bu raporun tüm kanıtları,
  SHA256MANIFEST sha256 8adeeb57…055f)
- **Sınıflandırma: VERIFIED** (ratchet + anlam-koruma + diff denetimi;
  tam paket koşumu bilinçli olarak ERTENEDİ — aşağıda)

## 1. Ratchet yöntemi (VERIFIED)

1. **İlk koşum (dal, lint öncesi):** ci_gate.sh G1 komutu birebir
   çalıştırıldı (`/usr/bin/python3 -m flake8 --max-line-length=100
   <dosya listesi>`; flake8 7.5.0, user-site): **704 ihlal, EXIT=1**.
2. **Baseline:** main@153afb6 temiz worktree'de (`/tmp/
   canary-g1-baseline-153afb6`) aynı komut: **630 satır** (629 gerçek
   ihlal + 1 E902 "canary_research/ yok" dizin satırı — o commit'te
   dizin mevcut değildi; adil sayım 629).
3. **Düzeltme:** YENİ (dosya, ihlal-kodu) anahtarlarında baseline'da
   olmayan her ihlal giderildi. Üretim dosyaları
   (`canary_live.py` vb.) ve baseline'da zaten ihlal taşıyan ortak
   dosyalar DOKUNULMADI (korunan borç); yalnız dalda EKLENMİŞ
   araştırma/test dosyalarındaki yeni ihlaller düzeltildi.
4. **Son koşum:** dal **629 ihlal** = baseline 629; **YENİ
   (dosya,code) anahtar sayısı SIFIR** (`/tmp/g1_final.log`).
5. `canary_live.py`'nin 30 ihlali (talimat §5: değiştirilmez)
   aynen korundu.

Düzeltme sınıfları: E402 noqa ×27 (bilinçli `sys.path.insert` sonrası
import kalıbı — dosya başı yorum blokları gerekli); F401 kullanılmayan
import temizliği ×14 dosya; F841 ölü atama silme ×7; E741 `l` → `lag`
/ `ln` yeniden adlandırma ×2; E731 lambda → `def` ×3; stil (E122/E127/
E131/E302/E305/E306/F541/E501) ×10.

## 2. Anlam-koruma doğrulaması (VERIFIED — 13/13)

Lint düzenlenen her araştırma betiği, orijinal argümanlarıyla
`--out /tmp`'ye yeniden koşuldu (donmuş artifact'ler ASLA ezilmedi);
çıktılar donmuş artifact'lerle **bayt-bayt sha256** karşılaştırıldı.

| Betik | Donmuş artifact | Sonuç |
|---|---|---|
| talimat_c_sample_size_audit (v2) | 270171eb… | **BİREBİR** |
| talimat_c_sample_size_audit (v1) | 5b436a1c… | fark **LİNT DEĞİL** — bkz. not |
| benchmark_hurdle_risk_matched | f5d70ae7… | **BİREBİR** |
| mme_c2_sensitivity | 1299b145… | **BİREBİR** |
| signal_count_only | eccc7959… | **BİREBİR** (usr-python3) |
| dev_holdout_split v1 | f30a0f0f… | **BİREBİR** |
| dev_holdout_split_v2 | 14fdd89a… | **BİREBİR** |
| pilot_variance | 7a087d01… | **BİREBİR** (ranges-out /tmp'ye) |
| live_chain_gap aggregate | c85bfd93… | **BİREBİR** |
| variance_pilot (TC014) | 94833142… | **BİREBİR** |
| mme_power_sensitivity (TC015) | 10fae830… | **BİREBİR** |
| mme_daily_units (TC009) | 05801b34… | **BİREBİR** |
| power_assumptions (TC008) | 3c31a098… | **BİREBİR** (usr-python3) |

**talimat_c v1 notu:** v1 artifact'ı (5b436a1c…) betiğin **2eb3e43**
sürümüyle birebir yeniden üretildi; 28737fc (Talimat C A2 — VIF kuralı)
betiği commit'lenmiş meşru şekilde değiştirdi ve v2 artifact (270171eb…)
oluştu. HEAD (lint öncesi) çıktısı da lint sonrası çıktı da 270171eb…
— lint'in çıktıya etkisi YOK. (Registry'de her koşum kendi betik
sha256'iyle kayıtlı; lint sonrası betik sha256'leri değişmiştir —
bkz. §5 TC016 dürüst kayıt notu.)

**Ortam notu:** signal_count_only ve power_assumptions numpy
gerektirir; `python3 -I` user-site'i izole ettiğinden koşum
yorumlayıcısı `/usr/bin/python3`'tür (ci_gate.sh PY ile aynı; orijinal
koşumların yorumlayıcısı).

**Test tarafı:** lint düzenlenen 14 test dosyasının tamamı tek koşumda
**184 passed** (`edited_test_files_run.log`); tüm düzenlenen dosyalar
py_compile temiz.

## 3. TC001 strict xfail (VERIFIED)

`tests/test_realdata_placebo_calibration_20261207.py::
TestRealDataPlaceboFWER::test_placebo_fwer_single_shot` —
**yalnız bu teste** `@pytest.mark.xfail(strict=True)` eklendi, reason
alanında değişmez TC001 kaydına atıf (trial_registry_ext_20261207.csv
satır 2: `PLACEBO_RANDOM_ENTRY_NULL`, result_status=**FAIL**,
2026-12-07, gerçek-veri placebo marjinal red — Test A/B v2
benimsenmez).

- İddialar, seed (20261210) ve eşikler DEĞİŞMEDİ (silme/gevşetme YOK).
- strict: beklenmedik geçiş (XPASS) yine BAŞARISIZ sayılır.
- Kanıt koşumu: **1 xfailed in 75,75 s, EXIT=0**
  (`tc001_strict_xfail_run.log`).

## 4. 11 kırmızı test — diff denetimi main@153afb6'ya karşı (VERIFIED)

Talimat E'de kapatılan 11 başarısızlığın ÜÇ commit'i denetlendi;
**her biri yalnız TEK bir test dosyasına dokunuyor** (üretim dosyası
YOK; `git show --stat`):

| Commit | Test dosyası | Diff | Kırmızı test |
|---|---|---|---|
| b2c5c9c | test_brain_candidate_ordering_20261202.py | +18 | #1-#4 |
| 428376b | test_costgate_5_1_20261204.py | +37/−15 | #5-#8 |
| 9b7c460 | test_multiprocess_two_slot_atomicity_20261202.py | +21/−2 | #9-#11 |

Kök nedenler (commit mesajları + diff içerik denetimi):

- **#1-#4 (BA_CLOCK_FUTURE):** fixture `_tick()` FakeClock'u NOW'a
  ilerletmiyordu → cycle_ts gelecekte → üretimin Aşama 5.5 R8
  fail-closed reddi doğru çalışıyordu, TEST uyumsuzdu. Düzeltme:
  `test_brain_primary._brain_tick` desenini fixture'a taşıdı
  (idempotent NOW ilerletme + mark/bookTicker/premium tazeleme).
  **Test silme/gevşetme YOK — reddin kendisi doğrulanmaya DEVAM
  ediyor** (evaluate çağrıları ve redd iddiaları aynen duruyor).
- **#5-#8 (CostGate):** 153afb6 birleşmesi Görev 9 TEK-düşürme
  maliyet sözleşmesini getirdi (net = gross − max(0, costs −
  embedded)); 5.1 testleri eski çifte-düşürme beklentisiyle yazılmıştı
  (birleşme-doğu test borcu). Düzeltme: fixture rate ve beklenen net
  değerleri YENİ sözleşmeye güncellendi; **RED yolu korundu ve
  KESİNLEŞTİRİLDİ** (r1/r2: rate 0.0002→0.0003 ile gerçek RED +
  net=−0.633 kesin iddiası eklendi; r9 HUMA: çifte-düşürme beklentisi
  düzeltildi — Görev 8 §5 S4 kanıtı). **CostGate azaltma YOK** —
  redd zinciri aynen sınanıyor, beklentiler üretime hizalandı.
- **#9-#11 (çok-süreçli slot yarışı):** grant süreç-ÖRNEĞİNE bağlı ve
  entry_auth_state SİNGLETON; üç çocuk kendi örneğine grant yazınca
  INSTANCE_MISMATCH ile testin amacına (flock + cap=2 atomikliği)
  ulaşılamıyordu. Düzeltme: fixture üç çocuğun örnek kimliğini
  paylaşır — gerçek kurulum + gerçek grant yolu + status() TAM
  doğrulama zinciri (HMAC + instance + TTL) işletilir; ölçülen
  sonuç TAM 1 FILLED + 2 cap-ret. Yetki-instance bağlaması
  sözleşmesi test_entry_auth_5_5'te DEĞİŞMEDİĞİ gibi AYRICA kanıtlı.

**Güncel durum:** üç dosyanın dalda koşumu **35 passed + 3 subtests,
EXIT=0** (`closure_test_files_run.log`). Üretim dosyalarında
(`canary_*.py`, brain_replay.py) bu üç commit içinde değişiklik YOK.

## 5. TC016 — dürüst kayıt notu (registry)

Lint düzeltmeleri önceki trial satırlarında (TC008/TC009/TC012-TC015)
kayıtlı betik sha256'lerini geçersiz kılar: bu hashler **git
geçmişindeki commit'lerden doğrulanabilir** (her koşum kendi commit'i
üzerinden) ve §2'deki birebir yeniden-koşum, anlamın korunduğunu
kanıtlar. TC016 satırı bu durumu açıkça kaydeder.

**TC015 satır onarımı (dürüst kayıt):** §4 oturumundaki printf
biçim-karakteri hatası TC015 satırını yapısal olarak bozmuştu (scope
alanı "~2,"de kesik, tarih alanı boş, sonunda 3 fazladan sütun; CSV
alan sayısı 13/10). Bu kapanışta satır 10-alan şemasına onarıldı:
scope metni tamamlandı, tarih 2026-12-08, status COMPLETED_VERIFIED,
artifact sha256 değişmedi (10fae830…3df1), uzun açıklama ve ön-kayıt
notu birebir korundu. İçerik değişikliği YOK — yalnız yapı.

## 6. Açık kapılar

1. **Tam paket (G0-G7) tek koşum** — talimat gereği BÜTÜN değişiklikler
   (§6 watchdog, §7 testnet, §8 secret taraması) bittikten SONRA BİR
   DEFA koşulacak (~39 dk); bu raporda koşulMADI.
2. Baseline worktree `/tmp/canary-g1-baseline-153afb6` temizlik için
   bekliyor (tüm işler sonrası kaldırılacak).

**§5 Sınıflandırması: VERIFIED** (ratchet 629=629, yeni ihlal SIFIR;
anlam-koruma 13/13 birebir; TC001 strict xfail; 11-test diff denetimi
test-tarafı-kanıtlı). Tam paket koşumu ertelenmiş durumda ve §9
raporunda ayrıca raporlanacaktır.
