# GÖREV F-c — GLOBAL PROTECTION LATCH DÜZELTMESİ (2026-12-10)

Dal: `fix/fc-global-protection-latch` (baz: kabul commit'i `36f4c75`,
dal `audit/full-15m-1h-4h-20261209` ÜZERİNDE DEĞİŞİKLİK YAPILMADI).
Worktree: `~/canary-remaining-20261210/canary-fc-latch` (ayrı, temiz).

Sınırlar aynen korundu: VPS/Binance/DB/servis/grant/secret işlemi YOK;
push/merge/deploy/restart YOK; canlı risk ayarı DEĞİŞMEDİ.

---

## 1. Eski davranış (kusur)

`_verify_protections_one` (canary_live.py), P_VERIFIED durumdaki HER
pozisyon için `open_algo_orders(symbol)` sorgusu başarılı olunca
**kosulsuz** `protection_unverifiable = 0` yazıyordu:

```python
still = any(o.get("clientAlgoId") == cid
            for o in self.exchange.open_algo_orders(symbol=...))
self._set_state("protection_unverifiable", 0)   # ← kusur: tek başına temizler
```

İki sonuç:
1. **Sıralamaya bağlı güvenlik deliği:** iki açık pozisyonda ilkinin
   sorgusu hata verip (latch=1) ikincisinin sorgusu başarılı olursa
   latch 0'a DÜŞÜYORDU → doğrulanmamış pozisyon varken ENTRY kilidi
   açılıyordu. (Hata sonradan geliyorsa — yani hata veren pozisyon
   yinelemede İLK sıradaysa. Hata veren pozisyon SON sıradaysa latch
   1 kalıyordu: davranış POZİSYON SIRASINA bağlıydı.)
2. **Kaybolan koruma da temizliyordu:** sorgu başarılı döner ama
   beklenen koruma emri listede YOKSA (`still=False`) latch YİNE 0
   yapılıyordu — koruma kaybolmuş/yeniden yerleşiyor pozisyon varken
   giriş açılıyordu.

PENDING/UNKNOWN korumalı pozisyonlar latch'e DOKUNMUYORDU (0 da 1 de
yazmıyordu) → önceki turdan kalan 0, doğrulanmamış pozisyonla birlikte
açık kalabiliyordu.

## 2. Yeni davranış (sözleşme)

- `_verify_protections_one` **dönüş değeri** döndürür: `True` YALNIZCA
  bu turda pozisyonun beklenen aktif Binance koruma emri açık algo
  listesinde bulunduğunda. Başarısız/eksik satır/UNKNOWN/PENDING/
  reddedildi/yeniden yerleşim yolları `False` döner. Latch'e KARAR
  VERMEZ.
- `_verify_protections` turun SONUNDA TOPLU karar verir:
  `protection_unverifiable = 0` ⟺ **aynı turda TÜM açık pozisyonlar
  doğrulandı**. Herhangi biri doğrulanamadıysa 1 (fail-closed;
  pozisyon sıralamasından bağımsız). Açık pozisyon yoksa engel yoktur
  (boş evren = doğrulandı; kapanış sonrası kalıcı takılan kilit önlenir).
- Hata yollarındaki anında `latch=1` yazımları korundu (fail-closed
  acele yazımı; toplu yazım NİHAİ değer, aynı yönde idempotent).
- `rm.enforce` başarısı bu latch'i ASLA temizlemez: latch'i 0 yapabilen
  TEK yol bu doğrulama döngüsüdür (operatör kurtarması
  `protection_entry_lock`'a özgüdür, ayrı mekanizma — dokunulmadı).
- ENTRY nihai kapısı değişmedi (zaten `_failclosed_state_reasons`
  listesinde latch'i fiziksel POST'tan hemen önce kontrol ediyordu);
  artık latch DOĞRU değer taşıdığı için engel gerçektir.

## 3. Değişen dosyalar

| Dosya | Değişiklik |
|---|---|
| `canary_live.py` | `_verify_protections` (toplu latch kararı + 48/-12 satır diff), `_verify_protections_one` (dönüş değeri + tek-başına temizlemenin kaldırılması) |
| `tests/test_fc_global_protection_latch_20261210.py` | YENİ — 4 test + 8 subtest (zorunlu senaryoların tamamı) |
| `tests/test_entry_auth_5_5_20261204.py` | e3 kurulum güncellemesi (aşağıda — kusura gizlice yaslanan akış) |

**e3 gerekçesi (E14 bataryası):** `test_e3_all_exit_paths_never_touch_auth_store`
kurulumunda koruma kasıtlı düşürülüp yeniden yerleştirildikten SONRA
ikinci pozisyon açılıyordu. Eski kodda bu giriş, TAM OLARAK F-c kusurundan
(kayıp-koruma sorgusunun latch'i hatalı temizlemesinden) mümkündü. Yeni
sözleşmede yeniden yerleşen koruma ancak SONRAKİ doğrulama turunda onaylanır
→ kurulum bir tur ekledi (saat +61 sn, mark tazeleme, `_verify_protections`,
latch=0 onayı). e3'ün R7 iddiası (çıkış yolları yetki deposuna DOKUNMAZ)
değişmedi; yalnız kurulum yeni sözleşmeye uyarlandı.

Tam diff: commit'e ekli (canary_live.py 48 ekleme / 12 silme; yalnız bu
iki fonksiyon).

## 4. Zorunlu regresyon senaryoları → kanıtlar

| Zorunlu senaryo | Test | Sonuç (fix SONRASI) | Sonuç (fix ÖNCESİ, 36f4c75) |
|---|---|---|---|
| İlk pozisyon sorgusu hata, ikinci başarılı → latch 1 | `test_partial_query_failure_keeps_latch_both_orderings` (fail_idx=0, iki sıralama) | GEÇTİ | **FAIL** ('0' != '1') — kusur yakalandı |
| İlk başarılı, ikinci hata → latch 1 | aynı test (fail_idx=1) | GEÇTİ | geçti (davranış sıralamaya bağlıydı — tutarsızlığın kendisi) |
| Binance sorgusu başarılı ama beklenen koruma listede yok → latch 1 | `test_query_ok_missing_order_keeps_latch` (4 kombinasyon) | GEÇTİ | **FAIL** ('0' != '1') — 4/4 |
| Tüm açık pozisyonlar doğrulanınca → latch 0 | `test_all_verified_clears_and_recovery_roundtrip` + `_open_two_verified` başlangıç onayı | GEÇTİ | kısmi (roundtrip FAIL) |
| Her iki pozisyon sıralaması | tüm subTest'ler `order=("ETHUSDT","SOLUSDT")` × `("SOLUSDT","ETHUSDT")` | GEÇTİ (8 subtest) | fail_idx=0 her iki sıralamada FAIL |
| Giriş denemesinde fiziksel POST sıfır | `test_entry_blocked_zero_physical_posts_capacity_free` (`_entry_posts(ex, base) == 0`; ayrıca NİHAİ kapıda `EntryNotAuthorized`) | GEÇTİ | **FAIL** |
| Giriş kapasitesinin müsait olduğu kanutu | aynı test: slot 1/2 boş + notional 50+25 ≤ 100 + blockers'ta cap/notional YOK + latch çözülünce AYNI giriş FILLED (1 POST) | GEÇTİ | **FAIL** |

Ek kanıtlar (requirement 4): entry-blok testi, latch 1 iken
`protection_entry_lock` ∈ {None,"0"} ve `enforce_fail_consecutive` ∈
{None,"0"} olduğunu doğrular — rm.enforce sağlığı İYİ ama giriş YİNE
bloke: enforce başarısı Binance koruma doğrulamasının yerine GEÇMEZ.
Ayrıca kısmi-hata testi, hata veren pozisyonda görünür
`PROTECTION_VERIFY_ERROR` olayı + başarılı pozisyonun PROTECTED
kalmasıyla izolasyonu (2026-12-09 sözleşmesi) korur.

Pre-fix üretim yöntemi: geçici worktree @36f4c75, yeni test dosyası
orada koşuldu → **8 failed, 2 passed** (geçen 2'si fail_idx=1
kombinasyonları — sıralamaya bağlı eski davranış). Düzeltme sonrası:
**4 passed, 8 subtests passed, 0 failed**.

## 5. Test çıktıları

- Yeni dosya (fix dalı): `4 passed, 8 subtests passed`
- Pre-fix (36f4c75): `8 failed, 2 passed, 2 subtests passed` (geçen
  2'si fail_idx=1 — sıralamaya bağlı eski davranış)
- Tam ana paket (`tests/`): **2159 passed / 0 failed / 98 skipped /
  1 xfailed / 27 subtests, EXIT 0** (18:49; önceki 2155 + 4 yeni;
  sıfır regresyon)
- E14 yetkilendirme bataryası (guard replikası altında — ana pakette
  kasıtlı skip): **90 passed + 61 subtests, 0 failed** (e3 kurulum
  güncellemesi sonrası; öncesinde e3 kalıyordu — §3 gerekçesi)
- Statik: `py_compile` OK; ruff — canary_live.py 106 hata (baz ile
  AYNI, sıfır yeni); yeni test dosyası 8 bulgu (I001 import sırası =
  kardeş test dosyalarıyla aynı desen, F841 giderildi)

## 6. Üretim etkisi

- FAIL-CLOSED yönde sıkılaşma: kısmi doğrulama başarısızlığında ve
  koruma kaybında giriş kilidi artık GERÇEKTEN kapalı kalır.
- Açık pozisyonu olmayan makinede eski kalıcı takılma riski ortadan
  kalktı (boş evren latch'i temizler).
- Tek pozisyonlu makine davranışı değişmedi (tek pozisyon doğrulanınca
  latch 0 — mevcut testler aynen geçti).
- Giriş/çıkış/koruma gönderim yolları, jeton sistemi, operatör
  kurtarma yolu (`protection_entry_lock`) DEĞİŞMEDİ.
