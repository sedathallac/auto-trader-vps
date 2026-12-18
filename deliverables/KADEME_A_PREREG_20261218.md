# KADEME A ÖN-KAYDI (PREREG) — Agresif Mod Risk Beyni
Tarih: 2026-12-18 · Durum: OPERATÖR ONAYINA SUNULAN DONUK TASLAK
Bağlı modül: `aggression_brain.py` (saf, fail-closed; canlı bağlantı YOK)
Rapor: ~/canary-v2-analysis-20261218/TUM_SISTEM_HARITASI_VE_AGRESIF_BOT_ANALIZI_20261218.md §5-6

## 0. Kapsam ve değişmezlik sözü

Bu belge, 1000 USDT agresif-mod sisteminin İLK canlı kademesinin (Kademe A,
200 USDT) kabul/kullanım ölçütlerini işlemler BAŞLAMADAN önce dondurur.
Kanıt toplanmaya başladıktan sonra bu ölçütler DEĞİŞTİRİLEMEZ (BLOK22
kültürü; peeking yasağı). Değişiklik = yeni prereg belgesi + yeni veri.

## 1. Girdi kabul koşulları (hepsi sağlanmadan Kademe A BAŞLAMAZ)

- [ ] Sinyal katmanı prereg'i ayrıca onaylanmış (hızlı şerit taker/5dk
      NO-GO tespit edildi — fizibilite §7; kalan seçenekler: ≥1h tek-hipotez
      prereg, maker/icra keşfi, V3 ileri-OOS zinciri).
- [ ] Execute katmanı: auto_trader close zinciri (CloseCoordinator/
      CloseIntent/SlPlacement/PositionReserver) + canary_exchange istemcisi
      (Hummingbot KATMANI ÇIKARILMIŞ).
- [ ] Alarm kanalı canlı (kanarya SMTP'si iptal işaretli; yeni sistem
      için kanal KURULMUŞ ve test edilmiş olmalı).
- [ ] Testnet/compare aşaması: ≥4 hafta whale/sinyal verisi (Faz 9
      hedefleri: ≥2000 whale satırı, ≥100 çözülmüş sinyal) toplanmış.
- [ ] Koruma sözleşmesi: her pozisyon borsa SL'i (K1=B) ile AÇILIŞ
      ANINDA korunuyor; koruma doğrulanamazsa giriş kapalı (F-c).
- [ ] Muhasebe: entry_comm dahil tam maliyet muhasebesi (Görev 8 dersi).

## 2. Kademe A donuk parametreleri (aggression_brain.py sabitleri)

| Parametre | Değer |
|---|---|
| Sermaye | 200 USDT (1000'in %20'si; kalan 800 SOĞUK cüzdanda) |
| Taban risk | %1 × kademe sermayesi = 2,0 USDT/işlem (üst sınır) |
| Kanıt çarpanı | clamp(LCB_net/8bp, 0, 1) — LCB okunamazsa 0 (işlem YOK) |
| DD çarpanı | dd<%5→1,0 · %5-10→0,5 · %10-15→0,25 · ≥%15→TAM HALT |
| Toparlanma kuralı | dip'ten ≥3 puan toparlanma kanıtı olmadan çarpan yükselmez |
| Ardışık kayıp | 4 → risk yarıya · 6 → gün kilidi |
| Günlük zarar | −%3 × kademe sermayesi → gün kilidi (ertesi gün otomatik reset) |
| Haftalık zarar | −%6 → hafta kilidi (yalnız operatör kaldırır) |
| Stop | 2×σ(ufuk) (sembol-bazlı ölçüm) |
| Notional tavanı | 75 USDT/pozisyon (Kademe A) |
| Kaldıraç | ÇIKTI; bant [1, 8]; liq-güvenli cap 1/(2·stop+0,005) |
| Brüt toplam | ≤1,0 × kademe sermayesi |
| Açık pozisyon | 2 (3, yalnız LCB>+8bp sonrası operatör kapısı) |

## 3. Terfi ölçütleri ( Kademe A → B; operatör düzeltmesiyle GÜÇLÜ)

Kademe B'ye (toplam 500 USDT) geçiş için ÜÇÜ birden:
1. n ≥ 200 BAĞIMSIZ işlem (ESS — blok/sembol bağımlılığı düşülür;
   k_eff dersi uygulanır),
2. LCB(net, %95) > 0 bp/işlem,
3. kümeli net güven aralığı 0'ı DIŞARIDA bırakıyor ∧ DD ≤ %10.

Üst kademeler (C: 800 / D: 1000) benzer şekilde §5.2'deki donuk
ölçütlerle (n≥400 ∧ LCB>+4bp; n≥600 ∧ LCB>+8bp ∧ Sharpe>0,5).
Kanıt kaybolursa (LCB taban altına düşerse / DD aşılırsa) kademe GERİ
çekilir. Kenar kanıtlanana dek YALNIZCA Kademe A anlamlıdır — üst
kademeler şimdiden devreye SOKULMAZ.

## 4. Kill kriterleri (önceden yazılmış; tetiklenmesi = dur)

- K1: 100 işlemde LCB ≤ 0 → Kademe A'ya dön / A'da kal, kanıt topla.
- K2: 30-işlem penceresi net ≤ −15bp/işlem → dur + operatör incelemesi.
- K3: gerçekleşen slipaj tahminin 2×'ini 3 kez aşarsa → boyut yarıya.
- K4: koruma doğrulanamıyor (latch) → giriş kapalı (mevcut F-c sözleşmesi).

## 5. Ölçüm planı (veri saflığı)

- Her işlem: karar anı girdileri (σ, LCB, çarpanlar, kademe, karar RED/
  GREEN + neden) append-only kayda (SHA256 zincir — forward_observer
  deseni) yazılır; iptal/duzeltme YOK.
- Placebo kontrolü: aynı dönemde random-entry varyantı (Talimat B deseni)
  koşar; gerçek sinyal placebo'dan AYRıŞMIYORSA sistem durur.
- Slipaj: gerçekleşen vs tahmin her işlemde karşılaştırılır (K3 girdisi).
- Raporlama: günlük özet (monitor_live deseni), haftalık kabul
  değerlendirmesi (acceptance_audit deseni).

## 6. Açık bilinçli sınırlar

- Bu prereg sinyal hipotezini İÇERMEZ (sinyal katmanı ayrı prereg).
- Maker icra, funding-timing vb. kapsam DIŞI (keşif konuları).
- 1000 USDT'nin tamamı asla tek aşamada riske girmez; Kademe D'ye ulaşmak
  kanıt ister, garantili DEĞİLDİR — ulaşılamazsa sistem küçük kalır
  (bu bir özellik, hata değil: zarar etmek istemiyoruz).
