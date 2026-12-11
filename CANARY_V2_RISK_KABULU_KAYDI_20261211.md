# CANARY v2 — CANLI FAZ RİSK KABULÜ KAYDI (AYRI KAYIT)

Bu kayıt, operatör talimatı v2 AŞAMA 4'ün açık hükmünü yerine getirir:

> "Operatörün canlı faz talebi, OOS sonucunu GO olarak değiştirmez. Bu
> riskin kabul edildiğine dair ayrı kayıt oluştur."

ve AŞAMA 7 hükmüyle bağlantılıdır:

> "Aşağıdaki üç operatör değerini benden iste; kesin değer gelmeden tahmin
> etme: 1. Canlı fazın bitiş tarihi. 2. Azami yeni işlem sayısı. 3. Azami
> kümülatif net kayıp (USDT)." · "Canlı faz onayını ayrıca kaydet. Ajanın
> kendisi limit, grant veya risk kabulü uydurmasına izin verme."

## 1. Kabul edilen risk (ajan tarafından beyan — değiştirilemez gerçekler)

1. **Strateji kararı STRATEGY_NO_GO sürüyor** (AŞAMA 4 raporu §5):
   - v1 tam-evren gerçek-veri OOS: 4/4 varyant LCB_BELOW_COST (maliyet dahil).
   - v2 (üçlü TF + tam evren + üst-iki): maliyet sonrası performans ÖLÇÜLMEDİ
     (15m/1h gerçek veri mevcut değil).
   - Net maliyet sonrası avantaj KANITLANMAMIŞ; başarı iddiası YOK.
2. Canlı faz talebi, yukarıdaki OOS sonucunu GO olarak DEĞİŞTİRMEZ; canlı
   işlem, **kanıtlanmamış avantaj riskinin bilinçli kabulüyle** yürütülür.
3. MME/μ_alt benimsenmesi PROPOSED durumundadır (operatör onayı yok);
   güç analizi INSUFFICIENT_SAMPLE_SIZE.
4. Maliyetler kalibre senaryodur (ölçülmüş DEĞİL): `cost_label = CALIBRATED`.

## 2. Operatör beyanı (BU BÖLÜMÜ SADECE OPERATÖR DOLDURUR)

Ajan bu alanları doldurmaz, tahmin etmez, örnek değer yazmaz. Boş kalan
her alan kaydı GEÇERSİZ kılar; eksik kayıtla canlı faz BAŞLATILAMAZ
(live-phase set onay dizesi bu değerleri zorunlu kılar).

| Alan | Değer (operatör eli yazsın) |
|---|---|
| Canlı faz bitiş tarihi (ISO, UTC) | ______________________ |
| Azami yeni işlem sayısı | ______________________ |
| Azami kümülatif net kayıp (USDT) | ______________________ |
| STRATEGY_NO_GO'yu okuduğumu ve yukarıdaki riskleri kabul ettiğimi beyan ederim | imza/tarih: ______________________ |

## 3. Mekanik bağlantı (kod, bu kaydın üzerine inşa edilmiştir)

- `canary_control.py` → `live-phase set --end <ISO> --max-entries <N>
  --max-loss <USDT>` onay dizesi: `LIVE-PHASE <end-epoch-ms> ISLEM <N>
  KAYIP <USDT>` — yalnız operatör değeriyle yazılabilir.
- `evaluate_live_phase` (canary_entry_auth.py): faz süresi/işlem sayısı/net
  kayıp aşımlarında ENTRY reddedilir; EXIT ve koruma döngüsü etkilenmez.
- Grant zinciri `require_live_phase=True`: limitler tanımsızsa entry grant'ı
  VERİLEMEZ (fail-closed).
- Limitler aşıldığında veya faz bittiğinde sistem kendini durdurur;
  kaldırılması yeni operatör kaydı ister.

## 4. Geçerlilik

Bu kayıt yalnızca doldurulmuş §2 ile geçerlidir. Strateji kararı bu kayıtla
DEĞİŞMEZ: STRATEGY_NO_GO, yeni OOS kanıtı gelene kadar her raporda aynen
tekrarlanır.
