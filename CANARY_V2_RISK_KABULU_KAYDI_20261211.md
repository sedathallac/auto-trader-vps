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
| Canlı faz bitiş tarihi (ISO, UTC) | 2027-03-11T00:00:00Z |
| Azami yeni işlem sayısı | 40 |
| Azami kümülatif net kayıp (USDT) | 150 |
| STRATEGY_NO_GO'yu okuduğumu ve yukarıdaki riskleri kabul ettiğimi beyan ederim | imza/tarih: Cumali, 2026-12-11 |

Değerler operatör (Cumali) tarafından 2026-12-11 tarihli doğrudan mesajla
bildirildi; TF manifest aktivasyon onayı da aynı mesajda verildi:
`AKTIVE b0dc63e6d107 OPERATOR Cumali`.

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

## 5. Operatör talimat kayıtları (ajan tutanağı — §2'yi DOLDURMAZ)

Ajan, aldığı talimatları tarih ve içerikle buraya kaydeder. Bu bölüm
operatör beyanı DEĞİLDİR; §2'deki değer alanlarını doldurmaz ve canlı
fazı başlatma yetkisi vermez.

### 2026-12-11 — "SON DÜZELTME VE CANLI İŞLEM TALİMATI"

Operatör açık hedefi: botun gerçek Binance USDⓈ-M Futures işlemlerini
başlatması. Talimatla gelen somut kararlar:

1. **SMTP tamamen iptal edildi** — kurulum/parola istenmeyecek; alarm
   kanalı eksikliği canlı işlem için zorunlu kapı olmayacak; monitor bu
   tercihi arıza ile karıştırmayacak şekilde gösterecek (uygulama:
   `ALERT_CHANNEL=CANCELLED` işareti → `alert:kanal NA`).
2. **Ajan, zorunlu zarar limiti değerlerini UYDURMAYACAK** (talimat
   maddesi 7): canlı faz üç değeri (bitiş tarihi / azami yeni işlem /
   azami kümülatif net kayıp USDT) operatör tanımlıdır; §2 hâlâ BOŞTUR.
3. **EDGE_NOT_PROVEN / STRATEGY_NO_GO durumu değiştirilmez**; operatörün
   canlı başlatma kararı ile stratejinin kanıtlanmamış olması AYRI
   kaydedilir (bu bölüm + §1).
4. TF manifesti (`tf_params_manifest_proposed_20261210.json`,
   sha256 `b0dc63e6d107…`) tasarım gereği PROPOSED kalır; aktivasyon
   açık operatör onay dizesi ister (`AKTIVE <sha12> OPERATOR <ad>`).

**Sonuç (ajan tespiti):** §2 dolmadığı sürece `live_phase_limits`
yazılamaz → grant verilemez (fail-closed zincir) → ENTRY açılamaz.
Bu, talimatın kendisinin koruduğu zorunlu duruştur; ajan tarafından
aşılamaz.

### 2026-12-11 — §2 operatör beyanı alındı ("gerçek para ile işlemi başlat")

Operatör (Cumali) 2026-12-11 tarihli mesajıyla §2'nin üç değerini ve risk
kabul beyanını bildirdi (yukarıdaki tabloya işlendi) ve aynı mesajda TF
manifest aktivasyon onay dizesini verdi. Ajan bu değerleri aynen
uyguladı: `live-phase set` (onay dizesiyle) + TF manifest aktivasyonu
(`AKTIVE b0dc63e6d107 OPERATOR Cumali`) + grant + kontrollü ENTRY resume.
Strateji kararı DEĞİŞMEDİ: STRATEGY_NO_GO, yeni OOS kanıtı gelene kadar
her raporda aynen tekrarlanır.
