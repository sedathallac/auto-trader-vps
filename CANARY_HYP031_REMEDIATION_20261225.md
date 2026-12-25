# CANARY HYP-031 ENTEGRASYON DÜZELTMELERİ (2026-12-25)

**Kapsam:** 2026-12-25 11:05Z kök neden raporunun (`HYP031_KOK_NEDEN_20261225.md`)
K1–K5 maddeleri + entegrasyon simetrisi + rapor dışı bulunan iki ek kusur.
**Talimat:** operatör tam yetkisi ("K1-K3 ve diğer tüm düzeltmelerini kaynak kodda
uygula, VPS'deki loop'ta da uygula").

HYP-031 hesap modülü (`canary_hyp031.py`) ve kilitli prereg **DEĞİŞTİRİLMEDİ**.
Düzeltmeler entegrasyon katmanındadır: giriş kapıları, boyutlama, sıralama, simetri.

---

## 0. UYGULANAN DÜZELTMELER (özet)

| # | Bulgu | Dosya | Düzeltme |
|---|---|---|---|
| K1 | 5TF oybirliği ön filtresi adayların %70–97'sini eliyor; SHORT 17/17 eksik_tf | `canary_live.py` `_tf_gate_required()` | HYP-031 arm'inde beşli kapı UYGULANMAZ (prefilter + verdict + jeton guard'ı aynı koşula bağlı). Legacy arm'de ZORUNLU kalır — davranış birebir. |
| K2 | 5M USDT likidite tabanı SHORT kartilinin %84'ünü öldürüyor | `canary_brain_runner.py` `run_cycle` | Arm'e özgü `BRAIN_HYP031_MIN_QUOTE_VOLUME_24H` (varsayılan **200k** — prereg keşif aralığı 50k–200k; 200k → 156.2 bps). Tarayıcı artefaktının legacy 5M eşikli `BR_ILLIQUID_24H` nedeni bu arm'de DÜŞER; spread + funding nedenleri aynen kalır. Legacy 5M DEĞİŞMEZ. |
| K3 | confidence eski V2 8-sembol kalibrasyonundan (0.2209) geliyordu; stop 2σ_4h haftalık tutmada ~%76 tetiklenme olasılığıyla çelişiyor; canlı stop 5/notional'dan dolayı %24–58 uzaktaydı | `canary_brain_runner.py`, `canary_brain_sizing.py`, `canary_live.py` `_dynamic_sizing` | HYP-031 arm'i: **confidence = 1.0** (sabit; eski V2 kalibrasyonu UYGULANMAZ) + **haftalık ufka ölçekli stop** `stop_sigma_mult = 2 × √42 ≈ 12.96` → 2σ_haftalık. `BRAIN_HYP031_STOP_SIGMA_MULT` ile env'den değiştirilebilir. Legacy sizing motoru DEĞİŞMEZ (`self.sizing`). |
| K4 | Sıralama bozuluyordu + **rapor dışı ek kusur**: eski anahtar z-azalan olduğundan SHORT kanadında EN ZAYIF üye öne geliyordu | `canary_live.py` `_brain_candidate_order_key_hyp031` | Kanat-içi en güçlü üye önce: LONG z azalan, SHORT z ARTAN (en negatif z önce). Kanatlar arası |z| büyükten küçüğe. Eksik skor sonda + BRAIN_ORDER_DEMOTE. |
| K5 | Canlı maliyet 37 bps ≠ prereg 20 bps | `canary_brain_runner.py` | Kod değişikliği YOK: kayıt `expected_transaction_costs_pct`'te canlı (gerçekçi) maliyet zaten görünür; forward raporlamada prereg kıyası bu farkla okunur (yorum + docstring). |
| P1-4 | 2-pozisyon cap'i dolar-nötr stratejide iki LONG'a doldu (RIVER+VVV) | `canary_live.py` `_brain_tick` | **DOLAR-NÖTR SİMETRİ:** HYP-031 arm'inde aynı yönde en fazla 1 açık pozisyon. Aynı yöndeki adaylar `HYP031_DIRECTION_SYMMETRY_SKIP` (RETRYABLE_BLOCK) ile atlanır; karşı bacak değerlendirilir; pozisyon kapanınca yön yeniden açılır. |
| P1-5 | Haftalık rotasyon | — | `_hyp031_holding_exits` (holding_H=168h) + hafta-slotu (`b08decd`) ZATEN mevcut ve doğru; değişiklik gerekmedi. |
| **E1** | **Yeni bulgu (K3 tarafından tetiklenen):** haftalık ölçekli stop yüksek-vol sembolde %100'ü aşarsa (σ_4h > %7.7) koruma stop fiyatı ≤0 → P_FAILED → anında çıkış | `canary_brain_sizing.py` | `max_stop_pct=50`, `min_notional=6.25` (yalnız HYP-031 sizing motoru; legacy fabrika varsayılanları None/0). Koruma stop mesafesi = 5/notional ≤ %80 → stop fiyatı > 0 güvenli. Taban etkin riski 5 USDT'yi AŞMAYACAK biçimde kısılır. |
| **E2** | **Yeni bulgu:** fiyat sapması kapısı (SIGNAL_PRICE_DEVIATION_MAX=%2) haftalık momentum adaylarını 4h'lik beyin anlık görüntüsüyle sınırlıyor (cycle 166: HOME %3.20 → BRAIN_SIGNAL_STALE) | — | Kapsam dışı bırakıldı (raporun K listesinde yok; sinyal tazeliği güvenlik kapısıdır). Not olarak raporlanır. |

---

## 1. CANLI ETKİ ANALİZİ (neden bir sonraki döngüde farklı olacak)

- **Aday havuzu:** ön filtre kapatıldığından her döngüde kartilin TAMAMI
  değerlendirmeye gelir (cycle 166: 72 adayın 70'i 5TF'te eleniyordu). SHORT
  kartilinin 200k üstü üyeleri de yaşar (5M altı %84 → 200k altı %~50 medyan 1.51M).
- **Seçim:** kanat-içi en güçlü üye önce → RIVER (13/128) değil SKYAI/HOME gibi
  en yüksek |z|'li üyeler; SHORT kanadında en negatif z (en güçlü kısa) seçilir.
- **Simetri:** ilk döngü en güçlü LONG'u açar (1 giriş/döngü); sonraki döngü aynı
  yönü atlar, en güçlü SHORT'u açar → **1 LONG + 1 SHORT dolar-nötr portföy**.
- **Boyut/stop:** confidence 1.0 + haftalık stop → notional = min(5/stop, taban 6.25,
  tavan 100) → yaklaşık **6.25–25 USDT** (aksiyonun ~%0.2–0.8'i); koruma stop
  mesafesi ~%20–80 (mevcut 24–58% ile aynı büyüklük, ama artık bilinçli/uyumlu).
- **Mevcut 2 açık pozisyon (RIVER+VVV LONG) riske atılmadı:** deploy sırasında
  pozisyon/emir işlemi yapılmaz; iki pozisyon zaten aynı yönde olduğundan yeni LONG
  adayları simetri kuralıyla 4h'lik ilk döngüde atlanır; biri kapanınca SHORT
  bacak açılabilir. 168h tutma çıkışı normal işler.

## 2. KALAN OPERATÖR KARARLARI (bilinçli sınır içinde kalındı)

1. **Boyut ölçeği:** 5 USDT/pozisyon (MAX_POSITION_NET_LOSS) ve 100 USDT notional
   tavanı operatör-onaylı KESİN sınırlar — DEĞİŞTİRİLMEDİ. Haftalık ufukta
   haftalık σ %17–42 iken 5 USDT stop bütçesi ancak ~6–25 USDT notional üretir
   (beklenen 164 bps/hafta → ~0.1–0.4 USDT/hafta). "Anlamlı boyut" (%2–5 cüzdan)
   için risk bütçesinin yükseltilmesi operatör kararıdır
   (ör. pozisyon başına 25–50 USDT risk → notional 30–120 USDT; tavan da açılmalı).
2. **Fiyat sapması kapısı (E2):** SIGNAL_PRICE_DEVIATION_MAX %2, 4h'lik kesit
   anlık görüntüsüyle sınırlı; haftalık stratejide gevşetilmesi istenirse ayrı
   operatör kararıdır (şu an dokunulmadı).
3. **K5 maliyet:** canlı 37 bps / prereg 20 bps farkı forward değerlendirmede
   açıkça raporlanmalıdır.

## 3. TEST KANITI

- `tests/test_hyp031_remediation_20261225.py` — 15 test (K1: arm kapsamı; K2: 200k
  aday / 100k ret / artefakt nedeni düşer / legacy 5M değişmez; K3: confidence 1.0 +
  √42 stop + stop tavanı/notional tabanı emniyeti; K4: kanat-içi sıralama;
  P1-4: simetri + kapanınca yeniden açılma).
- `tests/test_hyp031_entry_20261224.py` — 40 test (fikstür yeni `_size_direction`
  imzasıyla uyumlu hale getirildi; davranış iddiaları değişmedi).
- Tam paket + lint ratchet: aşağıda "Doğrulama" satırı.

## 4. DEĞİŞEN DOSYALAR

- `canary_live.py` — K1 `_tf_gate_required`, K4 order key, P1-4 simetri filtresi,
  K3 `_dynamic_sizing` arm tutarlılığı.
- `canary_brain_runner.py` — K2 arm likidite tabanı + artefakt nedeni düşürme,
  K3 arm sizing motoru/confidence, env parametreleri.
- `canary_brain_sizing.py` — opsiyonel `max_stop_pct` / `min_notional` (legacy
  fabrikada varsayılan None/0 → davranış BİREBİR).
- `tests/test_hyp031_entry_20261224.py` — fikstür imza uyumu (3 satır).
- `tests/test_hyp031_remediation_20261225.py` — YENİ (15 test).
- `CANARY_HYP031_REMEDIATION_20261225.md` — bu rapor.
