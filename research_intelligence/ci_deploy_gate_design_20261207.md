# CI/DEPLOY KAPI ZİNCİRİ TASARIMI (Talimat D §3 C2)

Tarih: 2026-12-07 · Worktree: research/integration-20261206
Durum: TASARIM. **UYGULAMA — OPERATÖR ONAYI GEREKLİDİR, HENÜZ UYGULANMADI.**
Hiçbir canlı süreç oluşturulmadı/değiştirilmedi; bu belge yalnızca
`ci_gate.sh` adlı bir kapı zinciri betiğinin nasıl yazılacağını tanımlar.

---

## A. Amaç ve tehdit modeli

Geçmişte bir CI testi `__new__` bypass'ı ile sınıf kurulumunu atladı —
test yeşil göründü, gerçek `__init__` hiç çalışmadı. Bu tasarım o boşluğu
kapatar: **kapı zinciri kırmızıysa deploy YOK; zincir yeşilse bile deploy
operatörün elle kararıdır.** Kapının koruduğu sınıflar (gerçek `__init__`
sahipleri): `LiveCanary` (canary_live.py:560), `RiskManager`
(canary_risk.py:114), `EntryAuthStore` (canary_entry_auth.py),
`BinanceFuturesClient` (canary_exchange.py:112).

Bu bölümün dayandığı gözlem: `tests/test_blok32_quality_entry.py:111`
(`Blok32Base.__new__(Blok32Base)`) bu kalıbın repo içinde yaşayan bir
örneğidir — fixture amaçlı ve suçsuz, ancak aynı kalıp üretim sınıfına
uygulanırsa CI körleşir. — **VERIFIED** (satır referansıyla okundu).

## B. Aşamalı kapı zinciri (sıralı, ilk kırmızıda durur)

Tek betik: `scripts/ci_gate.sh`. Başlık: `set -euo pipefail` (mevcut
`deploy/faz9_gridc0_deploy.sh` kalıbıyla aynı). Her aşama kendi
exit kodunu `artifacts/gate/stage_N.exit` dosyasına yazar; tüm stdout/stderr
`artifacts/gate/stage_N.log` dosyasına `tee` ile aynalanır. `pipefail`
olmadan `cmd | tee` borunun exit kodunu maskeler — bu yüzden zorunlu.

| Aşama | Komut (taslak) | Kırmızı koşul |
|---|---|---|
| G0 py_compile | `python3 -m py_compile <tüm .py dosyaları>` | herhangi bir söz-dizimi hatası |
| G1 lint | `python3 -m flake8 --max-line-length=100 <paket>` | tek ihlal bile |
| G2 import testi | `python3 scripts/import_all.py` | import edilemeyen modül / import anında ağ-anahtar erişimi |
| G3 TAM test paketi | `python3 -m pytest tests/ tests_intelligence/ -q` | 1 başarısız/1 hata yeter |
| G4 GERÇEK constructor testi | `python3 -m pytest tests/ -k "real_constructor" -q` | listedeki sınıflardan biri gerçek `__init__` ile kurulamıyor |

Fail-closed kuralı: aşama listesi sabit sıradadır; bir aşama atlanamaz,
"uyarıyla geç" modu YOKTUR. Betik ilk kırmızı aşamada durur ve o aşamanın
numarasını exit kodu olarak döner (G0→10, G1→11, ..., G4→14); 0 = TAMAM.
Ağ çağrısı ve gerçek anahtar YASAK: betik `BINANCE_KEY`/`BINANCE_SECRET`
set ise G2-G4 öncesi RED verir (anahtar varsa kapı kirli ortamda
çalışıyor demektir). — **PROPOSED**

## C. G2 — import testi tasarımı

`scripts/import_all.py`: repo kökündeki her `.py` modülünü sırayla
`importlib.import_module` ile yükler. İki kırmızı koşul:
(1) ImportError/SyntaxError, (2) import YAN ETKİSİ — modül yüklenirken
dosya yazması, ağa çıkması, `os.environ` okuyup anahtar araması.
Koruma: import öncesi `BINANCE_KEY/BINANCE_SECRET` sandbox ortamdan
silinir; `canary_runner.py:229-230` bu değişkenleri yalnız `main()`
içinde okuduğu için import güvenlidir — bu iddia G2'nin kendi testiyle
kanıtlanır (bkz. §F). — **VERIFIED** (okuma) + **PROPOSED** (betik)

## D. G4 — GERÇEK constructor testi ve __new__ YASAĞI

Şart: korunan sınıflar `__new__` bypass'ı OLMADAN gerçek `__init__` ile
kurulabilmelidir. Somut referans testler (taslak):
- `LiveCanary(db_path=tmp, exchange=FakeExchange(), symbols=["TESTUSDT"])`
  → canary_live.py:560 imzası; boş evren RED (575-579), `entry_policy`
  doğrulaması (597-599), `operational_max_positions` fail-closed (621-630),
  `EntryAuthStore.ensure_schema` (665-669) hepsi GERÇEK yoldan çalışmalı.
- `RiskManager(tmp_db)` → canary_risk.py:114; şema + geçişler (126-141).
- `BinanceFuturesClient(api_key="x"*16, api_secret="y"*16, base_url=...)`
  → canary_exchange.py:112; SADECE imza kurulumu, hiçbir istek ATMAZ.

YASAK (kod inceleme kuralı + otomatik tarama): test dosyalarında
korunan sınıflar için `Cls.__new__(Cls)` veya `object.__new__` kullanımı.
Tarama iki katmanlı: (1) `grep -rn "__new__" tests/` allowlist dışı
eşleşme → G4 RED; (2) AST taraması — `__new__` sonucunun
`LiveCanary/RiskManager/EntryAuthStore/BinanceFuturesClient` tipine
atanması → RED. Mevcut `test_blok32_quality_entry.py:111` örneği
allowlist'e alınır (fixture sınıfı, üretim sınıfı değil). — **PROPOSED**

## E. Kanıt saklama ve deploy bağlantısı

Her koşu `artifacts/gate/gate_report.json` üretir: commit SHA
(`git rev-parse HEAD`), tarih, aşama exit kodları, pytest özeti
(geçen/toplam), `__new__` tarama eşleşme sayısı. Kapı TAMAM olmadan
deploy YOK: deploy betiği başında `gate_report.json` var mı + tüm
aşamalar 0 mı + raporun commit SHA'sı deploy edilecek ağaçla eşleşiyor
mu kontrolü (yanlış ağaçtan alınan yeşil rapor saldırısı). Rapordaki
SHA uyuşmazsa deploy RED. Kapı yeşil olsa bile deploy ayrıca operatör
ELLE kararıdır — kapı gerekli koşul, yeterli koşul değil. — **PROPOSED**

## F. Kapının kendisini test eden testler (ÖNERİLER)

1. `test_gate_new_bypass_detected`: `__new__` içeren sahte test dosyası
   eklenince tarama RED verir (tarama fonksiyonu saf, dosya sistemi
   üzerinde çalışır).
2. `test_gate_new_allowlist`: allowlist'li mevcut dosya RED üretmez.
3. `test_gate_import_no_env_key`: `BINANCE_KEY` set iken import_all
   RED döner.
4. `test_gate_full_suite_red_propagates`: sahte başarısız test geçici
   dizinde çalıştırılınca zincir exit kodu 13 (G3) olur.
5. `test_gate_report_sha_binding`: farklı SHA'lı raporla deploy
   önkoşul kontrolü RED verir.
6. `test_gate_pipefail`: `false | tee` zinciri içinde 0 dönerse
   (pipefail yoksa) test RED — betiğin başlık satırını doğrular.
— **PROPOSED**

## G. Mevcut durum ve açık kapılar

- Test paketi: `tests/` 129 dosya + `tests_intelligence/` 12 dosya;
  son bilinen bütün koşu Aşama 5.5'te 1625 geçen/8 seçili ( bellek
  kaydı; bu worktree'de yeniden KOŞULMADI). — **INSUFFICIENT** (taze
  koşu kanıtı yok; kapı kurulunca G3 bunu her koşuda üretecek).
- flake8: Aşama 5.5 raporunda INSUFFICIENT işaretlenmişti; G1 eşiği
  (0 ihlal) bugün kırmızıya düşebilir — bilinçli: kapı mevcut durum
  gizlemez, gösterir. — **INSUFFICIENT**
- `scripts/ci_gate.sh`, `scripts/import_all.py`, G4 test dosyası ve
  rapor şeması YAZILMADI. — **UYGULAMA — OPERATÖR ONAYI GEREKLİDİR,
  HENÜZ UYGULANMADI.**
