# ARAŞTIRMA VE ÜRETİM KODUNU BİRLEŞTİRME SÜRECİ — Talimat E §11

- **Yetki:** MASTER TALİMAT E §11 (2026-12-07) — üretim hazırlık kapatma programı
- **Tarih:** 2026-12-08
- **Ortam:** worktree `canary-pointintime-20261206`, dal `release/canary-live-readiness-20261207`
- **Sınıflandırma: PROPOSED** (süreç dokümanı; hiçbir birleştirme YAPILMADI ve bu
  görev main merge / VPS deploy / gerçek giriş yetkisi VERMEZ)

## 0. Kural (talimat E §11, bağlayıcı)

**Araştırmada başarı gösteren kod üretime doğrudan KOPYLANAMAZ.** Aşağıdaki
8 adımlı süreç zorunludur:

1. Araştırma kodunun bağımsız incelemesi.
2. Üretim koduna taşınacak değişikliklerin ayrı diff'i.
3. Test coverage.
4. Geri alma planı.
5. Değişiklik risk sınıflandırması.
6. Main merge için **ayrı operatör onayı**.
7. VPS deploy/restart için **ayrı operatör onayı**.
8. Gerçek giriş yetkilendirmesi için **ayrı operatör onayı**.

Bu doküman, adım 1-5'in mevcut dal içeriğine uygulanmış envanteri ve her
aday için devir paketinin şablonudur. Adım 6-8 bu görevde İSTENMEZ ve
İÇERİLMEZ.

## 1. Öncelikli gerçeklik: bugün taşınabilir aday YOK

Talimat E'nin araştırma bölümlerinin sonuçları, herhangi bir araştırma
kodunun "başarı gösterdi" sınıflamasına girmesini **engelliyor**:

| Kapı | Durum (2026-12-08) | Kayıt |
|---|---|---|
| Strateji edge'i | STRATEGY_NO_GO (Görev C: 4/4 varyant LCB_BELOW_COST) | TC-serisi, `canary-gorev-c-oos-20261205` |
| İstatistiksel güç | FAIL (C1@k_eff=205 = 0.038; yöntem-robust) | TC008, §2.3 raporu |
| MME | UNRESOLVED (τ bekliyor; K3 operatör alanları boş; değer ÜRETİLMEDİ) | TC009, §3 raporu |
| Keşif geçişi | KAPALI (§2.4 kontrol listesi; koşul zinciri tamamlanmadı) | `exploration_gate_checklist_20261208.md` |
| Testnet (C5) | UNRESOLVED (credential yok — `WAITING_FOR_OPERATOR_TESTNET_CREDENTIAL`) | C5 planı v2 |

Sonuç: **hiçbir araştırma modülü "başarı gösteren" statüsünde değildir**;
8 adımlı sürecin 1. adımı (birleştirme teklifi) bugün hiçbir aday için
açılmaz. Aşağıdaki envanter, gelecekte teklif açıldığında kullanılacak
sınıflandırmayı önceden kaydeder — herhangi bir adayın onaylandığı
anlamına GELMEZ.

## 2. Aday envanteri (dal `release/canary-live-readiness-20261207` vs `main@153afb6`)

Dalın üretim koduna dokunan tek farkı ve araştırma-servisi katmanları
aşağıdadır (`git diff main...HEAD`; `canary_live.py` DEĞİŞMEDİ):

### Aday A — `canary_brain.py` K1+K2 sert kapıları (v1.1)

- **İçerik:** momentum-tükenmesi (|mom_t| > TRAIN P95 = 2.0642 → RED) ve
  volatilite-tavanı (vol_reg > TRAIN P95 = 1.8014 → RED) kapıları.
  Davranış değişikliği yalnızca RED tarafında: yeni kapılar aday
  ÜRETEMEZ, yalnızca eler; `None` metrik → ret YOK (fail-closed).
- **Adım 1 (bağımsız inceleme):** KISMEN — köken verisi
  (`canary_quality_refs.json` TRAIN ≤2023 P95), yuvarlama ve fail-closed
  yolları commit `f553e5f` öncesi zincirde belgelendi; TALİMAT E kapsamında
  bağımsız (ikinci göz) inceleme YAPILMADI → eksik.
- **Adım 2 (ayrı diff):** VAR — `git diff main...HEAD -- canary_brain.py`
  (+43/−1, tek dosya, izole).
- **Adım 3 (test coverage):** VAR-KISMEN — güncel tam paket 1924 passed /
  1 known-red (placebo FWER, TC001; Aday A ile İLİŞKİSİZ). K1+K2'ye özgü
  birim testler (eşik sınırları, None yolları) henüz ayrı bir test
  dosyasında toplanmadı → devir paketine eklenmelidir.
- **Adım 4 (geri alma planı):** BASİT — tek `git revert`; kapılar yalnız
  elediği için geri alma yeni risk ÜRETMEZ (kaldırılmaları, var olan
  loss-kökü kapılarını geri getirir — risk artışı olarak not edilir).
- **Adım 5 (risk sınıflası):** **ORTA** — üretim karar yüzeyinde davranış
  değişikliği; ama monotnik-RED (yalnız eleme) + fail-closed.
- **Adım 6-8:** İSTENMEDİ. Bu aday main'de DEĞİL; merge operatör kararıdır.

### Aday B — `brain_replay.py` K3 intrabar SL + point-in-time likidite kapısı

- **İçerik:** mark-fiyat tetikleyicili intrabar SL (adım 0, konservatif
  sıralama), dondurulmuş ≤30-gün medyan likidite kuralı (karar anında,
  koleksiyon katmanında DEĞİL), 6'lı demet OHLC doğrulaması.
- **Adım 1:** VAR — `brain_shadow`/`brain_replay` A/B eşdeğerlik testleri
  (Görev 11, 27/27) + Talimat E §2.1 canlı-zincir gap ölçümü (koşuyor).
- **Adım 2:** VAR — izole diff (`brain_replay.py`).
- **Adım 3:** VAR — A/B eşdeğerlik + replay test paketi.
- **Adım 4:** BASİT — `INTRABAR_SL_ENABLED = False` tek anahtarla eski
  close-only semantiğine dönüş (V5 varyantı bu semantiyi izole eder).
- **Adım 5 (risk sınıflası):** **DÜŞÜK-ÜRETİM-DIŞI** — bu bir REPLAY
  motorudur; canlı emir yolunda (`canary_live.py`) KARŞILIĞI YOKTUR.
  Üretime taşınması söz konusu DEĞİLDİR; taşınacak olan, ondan ELDE
  EDİLECEK KANITLARDIR (ör. intrabar SL'nin kayıp azaltımı), ki bu
  kanıt henüz edge NO_GO nedeniyle üretilemedi.
- **Adım 6-8:** İSTENMEDİ; kapsam dışı (üretim dosyası değil).

### Aday C — CI kapı zinciri (`scripts/ci_gate.sh` + `import_all.py` + `gate_scan.py` + `gate_report.py`)

- **İçerik:** G0-G7 sıralı kapı zinciri (py_compile → lint → import →
  hedefli testler → tam paket → gerçek constructor → güvenlik/invariant
  → rapor/hash); fail-closed; anahtarlı ortamda koşmaz.
- **Adım 1:** VAR — kapı-kendisi testleri (`tests/test_ci_gate_20261208.py`)
  + tasarım dokümanı (`ci_deploy_gate_design_20261207.md`).
- **Adım 2:** VAR — yeni dosyalar, mevcut kod sıfır diff.
- **Adım 3:** VAR-KISMEN — kapı testleri PASS; ANCAK G1 lint INSUFFICIENT
  (flake8 ortamda yok) ve G4 tam paket 1 known-red (TC001) → zincir
  YELLOW/RED ile sonuçlanıyor; "ready" etiketi ALAMAZ (talimat E §5/§12).
- **Adım 4:** BASİT — betikler `scripts/` altında; üretim çalışma
  zamanına bağlı DEĞİL; silinmesi hiçbir canlı davranışı değiştirmez.
- **Adım 5 (risk sınıflası):** **DÜŞÜK** — operasyonel araç; kendi
  başına hiçbir canlı sisteme bağlanmaz (main/VPS YASAK, kodda).
- **Adım 6-8:** İSTENMEDİ. Not: CI zincirinin kendisi ileride main'e
  alınırsa flake8 kurulumu ve known-red testin durumu önce
  çözülmelidir.

### Aday D — C4 yürütme denetim testleri + diğer test katmanları

- **İçerik:** `tests/test_c4_execution_audit_20261207.py` (P1-P20),
  C1 kırmızı-test kapanışları, entry-auth/stop-integrity/sizing
  regression paketleri.
- **Adım 5 (risk sınıflası):** **ÇOK DÜŞÜK** — salt test; üretim kodu
  değiştirmez. main'e alınması düşük riskli, yine de adım 6 onayı
  gerektirir.
- Devir koşulu: kanıt-dosyalı sınıflar (C4 evidence) CI'da SKIP
  davranışıyla taşınabilir — belgelenmiştir.

### Aday E — araştırma/istatistik modülleri (`canary_research/`, `research_intelligence/`, `canary_intelligence/pipeline.py`, `brain_shadow.py`)

- **Adım 5 (risk sınıflası):** **ÜRETİM-DIŞI (taşınmaz)** — ölçüm ve
  araştırma araçları. Üretime taşınacak somut çıktıları (donmuş
  protokol, karar kuralları, MME formülü) henüz UNRESOLVED/PROPOSED
  statüsündedir; §2.4 keşif geçişi kapalıyken hiçbiri "başarı
  gösteren" değildir.

## 3. Devir paketi şablonu (gelecekte teklif açıldığında)

Bir aday için birleştirme teklifi ancak şu paketle açılır:

1. **Bağımsız inceleme raporu** — teklif sahibi dışında bir gözden
   geçiren (ajan döngüsü ya da operatör) tarafından; köken-veri
   zinciri, eşik donma kanıtı, fail-closed yolları.
2. **Ayrı diff** — `git diff main...<aday-dalı> -- <dosya>` tek konu,
   üretim dosyalarına izole.
3. **Test kanıtı** — hedefli testler + TAM paket TEK koşum gerçek
   pytest exit code ile; kanıt-dizini + sha256.
4. **Geri alma planı** — `git revert <sha>` adımı + geri almanın üretim
   riskini nasıl değiştirdiği beyanı.
5. **Risk sınıflaması** — DÜŞÜK / ORTA / YÜKSEK + gerekçe (monotonluk,
   fail-closed'lik, üretim yüzeyi büyüklüğü).
6. **Operatör onayı: main merge** (yazılı).
7. **Operatör onayı: VPS deploy/restart** (yazılı).
8. **Operatör onayı: gerçek giriş yetkilendirmesi** (yazılı; §0
   sınırlarının kalkması DEĞİL — ayrı süreç).

## 4. Bu görevde yapılan / yapılmayan

- YAPILDI: aday envanteri, risk sınıflaması, devir paketi şablonu,
  §11 sürecinin yazılı hâli.
- YAPILMADI (talimat kapsamı dışı): main merge, VPS deploy/restart,
  gerçek giriş yetkilendirmesi, `canary_live.py`/canlı yol değişikliği,
  herhangi bir araştırma kodunun üretime kopyalanması.

## 5. Sonuç

**§11 MERGE SÜRECİ: PROPOSED (dokümante, hiçbir birleştirme yapılmadı).**
Mevcut kanıt durumu (edge NO_GO, güç FAIL, MME UNRESOLVED, keşif geçişi
KAPALI, testnet UNRESOLVED) hiçbir adayı "başarı gösteren" yapmıyor;
8 adımlı sürecin adım 6-8'i bu görevde talep edilmez. Aday A
(`canary_brain.py` K1+K2), birleştirme teklifi açılmaya en hazır izole
değişikliktir; eksikleri (özel birim test dosyası, bağımsız ikinci-göz
incelemesi) devir paketi şablonuna kaydedildi.
