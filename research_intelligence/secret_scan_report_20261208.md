# REDAKTE SECRET TARAMA RAPORU — Talimat F §8 (2026-12-08)

- **Yetki:** TALİMAT F §8 — "Tracked Git geçmişi üzerinde redacted
  secret scan. Bulgu varsa değerleri ekrana basmadan dosya, commit ve
  satır referansı. Gerekirse .gitignore/secret policy ihlali raporu.
  Gitleaks veya eşdeğer tarayıcı exit code'u. Main'e yönelik hiçbir
  push/merge yok."
- **Tarayıcı:** gitleaks 8.21.2 (`/usr/local/bin/gitleaks`), `git`
  modu, `--redact` (rapor VE terminal çıktısı değerlerden arındırılmış)
- **Tarama kapsamı:** worktree `/home/reisfurkan/canary-pointintime-
  20261206` — HEAD'den erişilebilen TAM tracked geçmiş: **386 commit**
  (1,95 s)
- **GERÇEK EXIT CODE: 1** (bulgu var) — log: `gitleaks_history.log`
- **Kanıt dizini:** `~/canary-realdata-20261205/pipeline_full/
  secret_scan_20261208/` — redakte JSON rapor (sha256 12fc8c92…9f81),
  log (sha256 277a81f7…f23), SHA256MANIFEST
- **Push/merge:** YAPILMADI (talimat §0/§8); bu rapor dahil hiçbir
  itme yapılmayacak — push ayrı operatör kararıdır.

## 1. Bulgu özeti (değerler YAZILMADI — yalnız referanslar)

**Toplam 14 bulgu, 2 commit'te:**

| # | Dosya:satır | Commit | Tarih | Kural |
|---|---|---|---|---|
| 1 | `.config/hummingbot/binance_keys.env:1` | ed30133 | 2026-11-10 | generic-api-key |
| 2 | `.config/hummingbot/binance_keys.env:2` | ed30133 | 2026-11-10 | generic-api-key |
| 3-7 | `.bash_history:30,33,41,143,144` | ed30133 | 2026-11-10 | generic-api-key |
| 8-12 | `.bash_history:18,111,113,116,119` | ed30133 | 2026-11-10 | curl-auth-user |
| 13 | `.cache/pip/http-v2/…/…body:149` | ed30133 | 2026-11-10 | generic-api-key |
| 14 | `tests/test_blok12_heartbeat_identity.py:112` | 96e6406 | 2026-11-21 | curl-auth-user |

## 2. Sınıflandırma (yapısal inceleme — değerler ekrana basılmadan)

### 2.1 KRİTİK — `.config/hummingbot/binance_keys.env` (bulgu 1-2)

- Commit **ed30133** ("chore: faz2 patches (volume 200M,
  open_order_type=1, SNXX preseed)", 2026-11-10, 215 dosya) yanlışlıkla
  ev dizini dotfile'larını track etti (`.bash_history` 215 satır,
  `.cache/`, `.config/`).
- Dosya İKİ alan taşır: `binance_perpetual_api_key` ve
  `binance_perpetual_api_secret`; her ikisinin değeri **65 karakter,
  karma charset, yer-tutucu DEĞİL** (yapısal denetim; değer okundu ama
  hiçbir çıktıda gösterilmedi). Bu profil GERÇEK Binance API anahtar
  materyaline uygundur.
- **Kısmi düzeltme zaten yapılmış:** commit **7ba230f** ("chore
  (security): untrack secrets, cache, backups, reports") dosyaları
  untrack etti ve `.gitignore` artık `.bash_history`, `.config/`,
  `.cache/`, `*.env`, `.env` kapsıyor (satır 28-34, 5).
- **ANCAK blob'lar GEÇMİŞTE yaşamaya devam ediyor:** ed30133 hem HEAD'in
  hem **main@153afb6'nın atasıdır** — bu geçmişi taşıyan HERHANGİ BİR
  push (araştırma dalı dahil, main dahil) bu blob'ları aktarır.
- **Sınıflandırma: FAIL (politika ihlali — geçmişte gerçek-profil
  anahtar materyali; untrack geçmişi temizlemez).**

### 2.2 YÜKSEK — `.bash_history` curl kimlik doğrulama satırları (bulgu 3-12)

- Aynı ed30133 commit'i; 11 satır `generic-api-key`/`curl-auth-user`
  örüntüsü (4'ünde `curl -u` bayrağı doğrulandı; satır uzunlukları
  90-311). Komut satırına yazılmış kimlik bilgisi profili.
- Sınıflandırma: **FAIL** (aynı ihlal kapsamı; değerler incelenmedi,
  yalnız örüntü doğrulandı).

### 2.3 DÜŞÜK — pip önbellek gövdesi (bulgu 13)

- `.cache/pip/http-v2/…` içinde indirilen bir paket gövdesi — üçüncü
  taraf içeriğin yanlış track edilmesi; borsa anahtarı olma olasılığı
  düşük. Sınıflandırma: **INSUFFICIENT** (değer incelenmedi).

### 2.4 MUHTEMEN-FİXTÜR — test dosyası (bulgu 14)

- `96e6406:tests/test_blok12_heartbeat_identity.py:112` — curl benzeri
  dize inşa eden test kodu (maskeli inceleme); dosya HEAD'de YOK
  (sonradan silinmiş). Sınıflandırma: **INSUFFICIENT** (muhtemel test
  fixture; değer doğrulanmadı, dosya artık yok).

## 3. Politika ihlali raporu

- **İhlal 1 (ed30133):** gizli dosyalar (`binance_keys.env`,
  `.bash_history`) track edildi — o anki .gitignore eksikti.
- **Düzeltme (7ba230f):** untrack + .gitignore kapsamı EKLENDİ — mevcut
  durumda tekrar track edilme riski kapatılmış.
- **AÇIK ihlal:** geçmiş blob'ları duruyor; untrack ≠ silme. Repo'dan
  tam arındırma, geçmiş yeniden yazımı gerektirir (bu görevde YAPILMAZ
  — §0 değişmezleri; operatör kararı).

## 4. Operatör kararları (ACİL sıralı öneri — uygulanMAZ, yalnız rapor)

1. **Anahtar İPTALİ (en acil):** hummingbot Binance anahtarının
   (ed30133 blob'undaki profil) ve .bash_history curl kimliklerinin
   borsa/panel üzerinden İPTALİ + yenilerinin üretilmesi. Geçmiş
   yeniden yazılsa bile iptal GÜVENLİ olan yoldur — blob bir kez
   yazıldıysa ele geçirilmiş sayılmalıdır.
2. Push ayrımı: özel depoya araştırma dalı yedeği AYRI operatör
   kararıdır (talimat §8); KRİTİK bulgu çözülmeden (en azından anahtar
   iptali tamamlanmadan) hiçbir push önerilmez — push, blob'ları
   aktarır.
3. Geçmiş arındırma (opsiyonel, operatör kararı): history rewrite
   (filter-repo tarzı) + force-push koordinasyonu — main@153afb6
   değişmezleri nedeniyle bu görevde ele alınmaz.

## 5. Sınıflandırma özeti

| Bölüm | Durum |
|---|---|
| Tarama koşumu (386 commit, redact, gerçek exit code 1) | **VERIFIED** |
| `.config/hummingbot/binance_keys.env` geçmiş blob'u | **FAIL** (gerçek-profil anahtar materyali; untrack edildi ama geçmişte yaşıyor) |
| `.bash_history` kimlik satırları | **FAIL** (aynı kapsam) |
| pip önbellek gövdesi | **INSUFFICIENT** |
| test fixture | **INSUFFICIENT** (muhtemelen zararsız; dosya HEAD'de yok) |
| Push/merge | **YAPILMADI** (değişmez korundu) |

**§8 Sınıflandırması: FAIL** (geçmişte gerçek-profil Binance anahtar
materyali bulundu; değerler hiçbir çıktıda gösterilmedi; remediation
operatör kararına bırakıldı).
