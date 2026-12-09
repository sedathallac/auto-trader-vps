# P0 CHECKPOINT — Aşama 2+3 (exception sertleştirme + R3 sıralaması)

Görev: FUTURES CANARY — P0 risk onarımı, tam kaynak kod denetimi, 15m+1h+4h
brain (talimat kaydı: 8317708). Tarih: 2026-12-10.
Dal: `audit/full-15m-1h-4h-20261209` @ `1977f04` (push'suz, yerel).

## 1. Tamamlanan işler

### Aşama 2 (P0) — risk tick + Binance hata yönetimi
- **Exception hiyerarşisi doğrulandı:** `ExchangeUnavailable` (GET güvenle
  retry) ve `BinanceApiError` (code, msg, method, path) KARDEŞ sınıflar —
  `except ExchangeUnavailable` BinanceApiError'ı yakalamaz. `UnknownResult`
  (POST/DELETE timeout) client_id ile çözülür.
- **-2015 geri çekilmesi (canary_exchange.py):** `AUTH_ERROR_BACKOFF_MS =
  60_000` — imzalı -2015 sonrası pencere boyunca imzalı GET'ler ağa ÇIKMAZ;
  public GET ve mutating istekler bypass eder (kurtarma yolu açık kalır);
  signed mutating -2015 pencereyi açar; -2015 DIŞI kodlar açmaz.
- **risk_tick yolları A-G (canary_live.py):** mark feed, feed reconcile,
  askıda ENTRY çözümleme, _progress_exit, verify_protections,
  run_halt_sequence — tümünde BinanceApiError patlaması yerine fail-closed
  yollar + pozisyon/emir başına izolasyon + `_stage_error_event` aşama
  etiketli görünür olaylar (endpoint yolu taşınır; sorgu dizgisi/imza/
  anahtar ASLA).

### Aşama 3 (P0) — R3 kalıcı ENTRY kilidi gerçek fail-closed
- **Sıralama onarımı:** `_note_protection_loop_failure` — kilit ÖNCE (bellek
  kilidi ilk satır), DB latch/sayaç/olay AYRI korumalarla. Eski sıralama
  SQLite lock'ta kilide hiç ulaşamıyordu. Artık hiçbir koşulda istisna
  yükseltmez.
- **drift_unverifiable latch:** kalıcı DB latch + süreç-içi bellek yedeği;
  yalnız başarılı drift okumasıyla çözülür; DRIFT_API_ERROR yalnız İLK
  oluşumda (olay taşması dersi); latch DB yazım hatası blokeyi korur.
- **NİHAİ gönderim kapısı:** `_failclosed_state_reasons()` — 8 veri-bütünlüğü
  latch'inin ortak listesi hem `_entry_blockers` hem `_entry_submission_guard`
  tarafından kullanılır → tek zorunlu gönderim kapısına ulaşan hiçbir yol
  (gelecek/kenar kod yolları dahil) latch'leri atlayamaz. Latch okuma hatası
  → `EntryNotAuthorized("STATE_READ_ERROR")` fail-closed.

## 2. Bulunan ve düzeltilen kusurlar (bu oturumda)
1. **NİHAİ kapı boşluğu (tasarım):** `_entry_submission_guard` veri-bütünlüğü
   latch'lerini kontrol etmiyordu — production açık değildi (try_entry önce
   _entry_blockers'e takılır) ama tek zorunlu kapı sözleşmesi ihlalindeydi.
   → ortak liste + guard kontrolü (savunma derinliği).
2. **REGRESYON (benim değişikliğimden, düzeltildi):** `_progress_exit`
   query_order genişletmem `except BinanceApiError: if is_unknown_order()`
   (-2011) maddesini gölgeledi → "never applied → yeni doğrulanmış intent"
   kurtarma yolu ölü kod → çıkış zinciri SAFE_EXIT/CANARY_EXITING_ALL'da
   takılır. Kanıt: 2 test HEAD worktree'de geçiyor, working tree'de
   başarısız. Düzeltme: BinanceApiError maddesi öne alındı; -2011 dışı
   kodlar EXIT_QUERY_API_ERROR ile görünür bekleme. Aynı gölgeleme deseni
   tüm dosyada tarandı — başka örnek yok.

## 3. Değişen dosyalar
| Dosya | Commit | İçerik |
|---|---|---|
| canary_exchange.py | f8ed040 | -2015 geri çekilme + hata nitelikleri |
| canary_live.py | ea870cf | Aşama 2.2 A-G + sıralama onarımı + NİHAİ kapı + regresyon düzeltmesi |
| tests/blok28_1_fake.py | 1977f04 | api/public_api/order/algo hata enjeksiyonları |
| tests/test_p0_exception_hardening_20261209.py | 1977f04 | YENİ — 18 senaryolu suit (A1-A3, B1-B7, C1-C8) |

## 4. Test sonuçları
- Yeni suit: **18/18** (hiçbiri gerçek Binance API'ye istek göndermez;
  ENTRY kanıtı yalnız FakeExchange.post_calls üzerinde)
- Etkilenen dosyalar: blok28_1 risk_exit + total_halt + P0 suiti **40/40**
- TAM SUİT (7 numpy bağımlı dosya hariç — venv'de numpy yok, bilinen ortam
  farkı): **1979 passed / 0 failed** / 98 skipped / 19 subtests (487 sn)
  — ilk koşuda 2 regresyon yakalandı, düzeltme sonrası temiz
- flake8 (--max-line-length=100): canary_live 30, blok28_1_fake 1 (ikisi de
  HEAD bazıyla EŞİT), canary_exchange 0, yeni dosya 0 → **sıfır yeni ihlal**

## 5. Kalan riskler / bilinçli sınırlar
- Bilinen flaşko: test_r3b_16_concurrent_ticks_no_duplicate (paralel yük
  altında; izole geçer — kayıtlı not)
- B3/B7 testleri FakeSession ile gerçek istemciyi sarmalar — ağ katmanı
  kendisi mock'suz, ama hiçbir istek gönderilmez
- HALT fallback alarm kanalı ve canlı SMTP bilinçli sınır (önceki görevlerin
  kapsamı)
- **Güvenlik duruşu DEĞİŞMEDİ:** STRATEGY_NO_GO sürüyor; push/merge/deploy/
  canlı işlem YAPILMADI; canlı VPS'e DOKUNULMADI

## 6. Sonraki adım
Aşama 4 (P0): pozisyon/stop-loss/emir yaşam döngüsü 14 maddelik uçtan uca
denetim (çoğu mekanizma mevcut — doğrulama testleriyle kanıtlama).
