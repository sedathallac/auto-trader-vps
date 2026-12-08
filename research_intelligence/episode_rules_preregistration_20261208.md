# CANDIDATE EPİZOT KURALLARI ÖN-KAYDI — Talimat F §2

- **Yetki:** TALİMAT F §2 (2026-12-08) — "Önce episode kurallarını
  dokümante et, test ekle, hash'le; SONRA yalnız DEV verisinde
  count-only sayım"
- **Tarih:** 2026-12-08 (UTC); sayım koşumundan ÖNCE yazıldı
- **Kapsam:** Yalnız DEV (TC006 koşumu, run_id=1, karar barları
  [1574640000000, 1735660800000], veri ≤2024-12-31). Primary (113) ve
  ikincil (519/540) holdout mühürlü — bu kurallar holdout üzerinde
  UYGULANMAZ.
- **Durum:** DONDURULDU (bu belge sha256'i trial_registry TC012
  param_hash bileşenidir; koşumdan sonra kural DEĞİŞTİRİLMEZ)

## 0. Veri kaynağı (yapısal doğrulama, sayım DEĞİL)

| Kaynak | İçerik | Yapısal gerçek (sayım öncesi doğrulandı) |
|---|---|---|
| `replay_brain.db.prediction_records` | beyin karar kayıtları | (cycle_id, symbol) başına tek yön; CANDIDATE kayıtları sembol-başına-bar-başına TEK |
| `replay_results.db.replay_decision_ts` | her CANDIDATE için karar barı | 43.628 satır; tüm bar_ts değerleri BAR_MS (14.400.000 ms) hizalı |
| `replay_results.db.replay_entry_attempts` | her CANDIDATE için giriş denemesi | 43.628 satır (270 FILLED + 43.358 REJECTED) — aday ↔ deneme birebir |
| `replay_results.db.replay_trades` | dolgular (exit_bar_ts, exit_reason dahil) | exit_reason değerleri: SL_EXIT, QUALITY_TARGET_FLIP_EXIT, OPEN_AT_END |

Bu doğrulamalar yalnız uygulanabilirlik içindir; hiçbir episode
istatistiği bu belgeden önce hesaplanmadı.

## 1. Episode tanımı (R1)

Bir **Candidate Episode**, (sembol s, yön d) için **ardışık karar
barlarındaki CANDIDATE kayıtlarının maksimal dizisidir**.

- **Ardışık** ⇔ birbirini izleyen adayların bar_ts farkı TAM OLARAK
  1 bar (BAR_MS = 14.400.000 ms)'dır.
- Beyin sembol-başına-bar-başına tek yön üretir (yapısal gerçek);
  dolayısıyla aynı barda (s,+1) ve (s,−1) adayı eşleşemez.

## 2. Başlangıç ve devamlılık (R2-R3)

- **R2 Başlangıç:** Episode başlangıcı, dizinin **ilk uygun aday
  önerisidir** (talimat §2). CANDIDATE(s,d) @ bar b bir episode
  başlatır iff (s,d) için b−BAR_MS barında CANDIDATE YOKTUR.
- **R3 Devamlılık:** CANDIDATE(s,d) @ b mevcut episode'u sürdürür iff
  b = önceki aday barı + BAR_MS (aynı s, aynı d).

## 3. Kapanış koşulları (R4-R6)

Episode'un SON aday barı b_end ise, b_end+1 barının durumuna göre
kapanış nedeni (ilk eşleşen):

| Neden | Koşul | Anlam |
|---|---|---|
| **R4a DIRECTION_CHANGE** | b_end+1'de CANDIDATE(s, −d) var | momentum yön değiştirdi VE yeni yön hemen aday |
| **R4b GATE_CLOSE** | b_end+1'de s için kayıt VAR (REJECTED, herhangi yön) ama CANDIDATE(s,d) yok | uygunluk kapısı kapandı (kalite/maliyet/vol/exhaustion); kapı yeniden açıldığında yeni episode |
| **R5 ABSENT** | b_end+1'de s için hiç kayıt yok (bar grid içinde) | sembol değerlendirilmedi: evren dışı / likidite / veri kesintisi — ayrıştırılmaz, tek sınıf |
| **R5b GRID_END** | b_end = global son karar barı (tüm semboller üzerinde maksimum bar_ts) | sağdan sansürlü |
| **R6 EXIT_SPLIT** | (aşağıda) dolgu çıkışı episode'u böler | cooldown/exit sonrası yeni episode |

Not: REJECTED kaydı yön −d ile gelse bile kapanış sınıfı GATE_CLOSE'tur
(yön DEĞİŞTİ ama yeni yön aday OLMADI; DIRECTION_CHANGE yalnız karşı
yön CANDIDATE'iyle).

## 4. Exit / cooldown sonrası yeni episode (R6)

- Episode içi bir deneme FILLED ise ve işlem exit_bar_ts = b_x'te
  kapanırsa: **episode b_x barında kapanır** (kapanış nedeni
  EXIT_SPLIT); b_x'ten SONRAKİ ilk (s,d) aday barı YENİ episode
  başlatır.
- b_x barındaki aday (varsa) ESKİ episode'a aittir: replay döngü
  sırası önce çıkışları işler sonra girişleri; aynı-bar yeniden giriş
  SAME_SYMBOL_FLAT_WAIT kapasite sınıfına takılır (kapasite episode
  üretimini etkilemez — §6).
- Çıkış barı run'ın son aday barından SONRA gerçekleşmişse bölme
  YOKTUR (bölünecek aday kalmamıştır); kapanış nedeni R4/R5 kalır.
- exit_bar_ts NULL (OPEN_AT_END, sansürlü işlem) → bölme YOKTUR;
  episode durumu FILLED_CENSORED olarak işaretlenir.
- Aynı run içinde ikinci bir dolgu çıkışı olursa her çıkış kendi
  bölmesini yapar (segment yapısı).

## 5. Tekrar adaylarının deduplikasyonu (R7)

- Episode başına **tekrar aday sayısı** = aday sayısı − 1.
- Episode sayımı tekrarları TEK birim olarak sayar (dedup).
- Giriş denemeleri aday-bazında kalır ve episode'a eşlenir (bir
  episode içinde ilk red sonrası sonraki tekrar doldurabilir —
  devam-bazlı giriş semantiği, §1 dokümanı).

## 6. Kapasite ayrımı (R8)

- **Kapasite sınıfı red nedenleri (dondurulmuş liste):** `pozisyon
  sınırı*` önekli, `SAME_SYMBOL_OPEN`, `SAME_SYMBOL_FLAT_WAIT`,
  `toplam notional*` önekli.
- Kapasite redleri aday üretimini VE episode bölünmesini **ETKİLEMEZ**
  (aday kayıtları kapasiteden bağımsız üretilir; talimat: "kapasite
  aday üretiminden ayrılacak").
- Episode durumu (fill_status):
  - **FILLED** — ≥1 deneme FILLED (exit NULL ise FILLED_CENSORED);
  - **CAPACITY_BLOCKED** — dolgu yok VE TÜM redler kapasite sınıfı;
  - **OTHER_BLOCKED** — dolgu yok VE ≥1 kapasite-dışı red (mevcut
    veride beklenmez; kural yine de tanımlı — silme YOK).
- Kapasite-nedeniyle-engellenen episode sayısı ayrıca raporlanır
  (silinmez, ayrı durum).

## 7. Sayım kapsamı ve veri (R9)

- Kaynak: TC006 koşum dizini `~/canary-realdata-20261205/
  pipeline_full/live_chain_gap_full_20261207/` (replay_brain.db,
  replay_results.db; run_id=1). Bu dizin DEV-dilimlidır (holdout
  yükleme katmanında kesildi — TC006 kaydı).
- Grid uçları: karar bar_ts min/max = [1574640000000,
  1735660800000]; BAR_MS = 14.400.000.
- Determinizm: saf fonksiyon (DB içerik sabit → çıktı sabit);
  semboller ve barlar sıralı işlenir.

## 8. İzinli çıktılar (tam liste — fazlası ÜRETİLMEZ)

1. Toplam ve **yıllık episode sayısı** (toplam / yıl; takvim yılı
   bazında döküm; yıl = episode başlangıç barının kapanış UTC yılı)
2. **Sembol/yön grubu:** yön bazında (LONG/SHORT) episode sayısı;
   sembol başına episode sayısı dağılım istatistikleri (kaç sembol
   ≥1 episode; sembol-başına min/medyan/maks)
3. **Süre dağılımı:** episode uzunluğu (aday bar sayısı) histogramı
4. **Tekrarlanan aday sayısı:** toplam tekrar; episode-başına tekrar
   dağılımı
5. **Kapasite-nedeniyle-engellenen episode sayısı** (fill_status
   dağılımı + kapasite redli deneme sayıları, neden bazında)
6. **Kalite/maliyet/likidite kapılarında elenen aday sayıları:**
   REJECTED kayıtlarının rejection_reason dökümü (aday-üretim aşaması;
   neden öneki bazında; bir kayıt birden fazla neden taşıyabilir)
7. Kapanış nedeni dağılımı (DIRECTION_CHANGE / GATE_CLOSE / ABSENT /
   GRID_END / EXIT_SPLIT)
8. fill_status × kapanış nedeni çapraz tablosu (episode sayıları)

## 9. YASAK çıktılar (talimat §2; kod düzeyinde garanti)

Forward return, PnL, PF, win rate, Sharpe, strateji performans
sıralaması HESAPLANMAZ. **Kod garantisi:** çıkarım modülü fiyat ve
getiri sütunlarını OKUMAZ — yalnız karar/bar/deneme/çıkış-ZAMANI
sütunları kullanılır; testler yasaklı tanımlayıcıların (pnl, px,
mfe, mae, win, sharpe…) modül kaynağında bulunmadığını doğrular.

## 10. Uygulama bağlama

- Modül: `canary_research/random_entry/candidate_episodes_20261208.py`
- Testler: `tests/test_candidate_episodes_20261208.py`
- Her ikisinin sha256'i TC012 param_hash bileşenidir (registry'de).
- Koşum: tek seferlik, ham JSON + log + gerçek exit code kaydı;
  sonuç registry'ye ÖNCE REGISTERED (ön-kayıt), koşumdan sonra
  COMPLETED olarak işlenir.
