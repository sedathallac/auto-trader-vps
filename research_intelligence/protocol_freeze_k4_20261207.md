# K4 Protokol Dondurma Paketi — Talimat D §1 K4

Tarih: 2026-12-07 (UTC). Yürüten: ajan (Talimat D). Yetki: operatör
Talimat D §1 K4 kararı. Bu belge + SHA256MANIFEST + .ots damgaları
tek bir AYRI yerel commit'tedir (push YOK).

## 1. Dondurulan belgeler ve SHA256'leri

| # | Belge | sha256 | Boyut |
|---|---|---|---|
| 1 | `research_intelligence/protocol_r3_draft_20261207.md` (r3) | `ce0c075717cd1fc8df5fde52e76a8a3c02a1cd6b1aaffea9b95c7ffce85d42bd` | 4.874 B |
| 2 | `research_intelligence/protocol_r3_draft_20261207.json` (r3 makine okunur ek) | `53eb1f439d4866e6a8e2fa97bce98b80e36a27bbdc31125da381a11187774f6d` | 2.588 B |
| 3 | `research_intelligence/protocol_r3_1_draft_20261207.md` (r3.1 — pivot kuralı r3.1.f DAHİL) | `d76b04c04b635a7dc01a60b3c574ae5d46a23d900768303922b62b7e272a0211` | 5.883 B |
| 4 | `research_intelligence/dev_holdout_split_manifest_v2_20261207_FROZEN_COPY.json` (split manifesti v2 donmuş kopya) | `14fdd89a86e526f4a891ffd26fadd6e1bd90c2a874cd58ccddc5082db03f8b26` | 335.453 B |

- #4, `~/canary-realdata-20261205/pipeline_full/dev_holdout_split_manifest_v2_20261207.json`
  dosyasının bayt-bayt kopyasıdır; hash iki konumda da ayrı ayrı
  doğrulandı (14fdd89a…). Registry'deki tüm `data_manifest_sha256`
  alanları bu değere işaret eder.
- r3.1'in içerik durumu: TASLAK (r3.1.e) — bu dondurma, belgenin
  **içeriğinin değişmezlik kanıtını** üretir; "benimsendi" anlamına
  GELMEZ. Benimseme ayrı operatör yazılı kararıdır.
- Split manifesti K2 sonucuyla birlikte zaten fiilen kilitlidir:
  T1 tetiklenmedi → tek seferlik düzeltme hakkı KULLANILMADI
  (deneme kaydı TC004).

## 2. Dondurma kapsamı (K4)

Dondurulan: yukarıdaki 4 belgenin içeriği (değişiklik = yeni belge +
yeni hash + operatör kaydı; mevcut dosyalar ÜZERİNE YAZILMAZ).

DondurulMAYAN (bu paketin kapsamı dışında): deneme kaydı
(trial_registry_ext_20261207.csv — append-only), teslimat raporları,
C1-C7 canlı-hazırlık belgeleri, araştırma scriptleri.

## 3. OpenTimestamps durumu

- `ots` CLI kurulu DEĞİLDİ; Python `opentimestamps==0.5.0` kütüphanesi
  bu oturumda kuruldu (`pip --user --break-system-packages`) ve
  SHA256MANIFEST dosyası 3 calendar sunucusuna gönderilerek damgalandı:
  alice.btc.calendar.opentimestamps.org,
  bob.btc.calendar.opentimestamps.org,
  btc.calendar.catallaxy.com (üçü de başarılı; ham çıktı:
  `~/canary-realdata-20261205/logs/k4_ots_stamp_20261207.log`,
  exit 0). Damga özeti: sha256(SHA256MANIFEST) =
  `5ac1154173b9baa2bf8e46fc95d466999d5c1ac1143c947751db18258762294c`
  (manifest YALNIZCA yukarıdaki 4 donan belgeyi listeler; bu dondurma
  belgesi ve .ots dosyasının kendisi manifestin kapsamı DIŞINDADIR —
  öz-başvuru döngüsü önlenir; v1 dondurma deseniyle aynı).
- Yerel tutarlılık kontrolü: .ots mesajı == sha256(SHA256MANIFEST)
  DOĞRULANDI; 3 `PendingAttestation` mevcut
  (`~/canary-realdata-20261205/logs/k4_ots_verify_local_20261207.log`,
  exit 0).
- **OTS durumu: PENDING** (3 takvim bekleme şahitliği; Bitcoin
  blokzinciri gömülmesi tipik ~24-48 saat; gömülmeden VERIFIED
  DENMEZ — standart gereği PENDING).
- Yükseltme/doğrulama (operatör, ≥48 saat sonra; kütüphane API'si —
  `ots` CLI bu ortamda yok):
  `Timestamp.deserialize(...)` ile `.ots` okunup her calendar için
  `RemoteCalendar(url).upgrade(ts)` çağrılır; Bitcoin `BitcoinBlockHeaderAttestation`
  geldiğinde durum VERIFIED olarak raporlanır (gerçek çıktıya göre).

## 4. Takvim (YALNIZ ÖNERİ — PROPOSED; hiçbir tarih otomatik eylem
   başlatmaz)

r3.1.a'daki önerilen kilometre taşları ve ARA KONTROL NOKTALARI
(UTC):

| Kontrol noktası | Tarih (öneri) | İçerik |
|---|---|---|
| r3/r3.1 benimseme kararı | 2026-12-21 (donma +14g) | Operatör r3.1'i yazılı benimser ya da ret eder; keşif geçişi 1 ancak bu PASS ile başlayabilir (A4 + pivot kuralı 4. madde) |
| Keşif geçişi 1 başlangıç kararı | 2026-12-21 – 2027-01-04 | Yalnız operatör açık onayı; K1-K4 tamamlanmış durumda (bu paket K4'ü kapatır) |
| Geçiş 1 orta kontrol | 2027-03-31 | Koşum bitiş kontrolü; INSUFFICIENT erken sinyali varsa pivot kuralının kapatma sonucu operatöre HATIRLATILIR (otomatik kapatma değil — sonuç durumuna göre yürür) |
| Geçiş 1 sonu + karar | 2027-05-31 | Sonuç raporu; PASS → geçiş 2 kapsamı (önceden kayıtlı ayrı kapsam) operatör onayına sunulur; FAIL/INSUFFICIENT → KANARY kapanır (r3.1.f) |
| Geçiş 2 (koşum) | 2027-06-01 – 2027-06-30 | r3.1.a kilometre taşı |
| Geçiş 2 sonu | **2027-06-30** | r3.1.a: süre aşımı → terk kuralı (r3.4) |
| Nihai doğrulama (tek atış) | **2027-08-31** | r3.1.a: son tarih |

Not: veri penceresi sabittir (2026-12-05'e kadar) — takvim limiti
veri değil DİSİPLİN amaçlıdır (r3.1.a gerekçesi aynen geçerli).

## 5. Etiket

**K4: VERIFIED** (hash'ler iki konumda doğrulandı; OTS damgası
gerçek kanıtla PENDING-standart; takvim kısmı PROPOSED).
