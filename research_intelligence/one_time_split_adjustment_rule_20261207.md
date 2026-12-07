# Tek Seferlik Split Düzeltme Kuralı — TASLAK (PROPOSED)

Tarih: 2026-12-07 · Yetki: operatör Aşama 2.1 §2 (koşullu hak).
Durum: **PROPOSED — SAYIM BAŞLAMADAN ÖNCE DURULDU** (bkz. §A3).
Bu belge `dev_holdout_split_manifest_v2_20261207.json` bölünmesine
bağlıdır; sha256'i aşağıda kayıtlıdır. Operatör onayı olmadan
UYGULANAMAZ.

---

## A. Kural yapısı (tam tanımlı)

### A.1 Tetikleyici girdileri (İZİN VERİLEN)
Düzeltme tetikleyicisi YALNIZCA şu sayım-öncesi/sayımsal bilgi
sınıflarını kullanabilir:
1. **Sinyal adedi**: hücre başına ham sinyal sayısı, sembol başına
   sayılar, yıllık dağılım, eşzamanlı küme sayıları.
2. **Veri bulunabilirliği**: değerlendirilemeyen sinyal adedi (eksik
   ileri ufuk / eksik bar / katalog dışı), hücre bar kapsamı.
3. **Sembol/takvim kapsaması**: hücredeki veri-içeren sembol sayısı,
   listeleme/delist kaynaklı kapsam daralmaları.
4. **Örneklem yapısı**: ham sinyal sayısına karşı etkin bağımsız
   olay/blok sayısı (zaman kümeleme sonrası).

### A.2 YASAK girdiler
Forward return, PnL, PF, win rate, Sharpe, LCB, drawdown veya HERHANGİ
bir strateji performans ölçüsü — doğrudan VEYA dolaylı (örn.
"getirisi yüksek sembolleri holdout'a taşı") KULLANILAMAZ. Kural
bunu ihlal eden herhangi bir düzeltmeyi GEÇERSİZ sayar.

### A.3 Örneklem yeterlilik eşiği — DAYANAK SORUNU (DURULDU)

Sayım sonrası düzeltmenin tetikleyicisi olan "yeterli örneklem"
eşiğinin sayısal değeri **ATANAMADI**, çünkü:

1. **Etki büyüklüğü (δ) benimsenmedi**: δ ∈ {C1=0,3023; C2=0,4887;
   MME=1,5821} %/işlem senaryoları PROPOSED; operatör hiçbirini
   benimsemedi. Gerekli n, δ'ya ∝ 1/δ² bağlıdır (449,5 ↔ 12.311
   işlem aralığı).
2. **Test B gerçek-veri varsayımları doğrulanmadı**: Test B v2'nin
   δ=+5 %/işlem'i sentetik; σ=16,737 Görev C V0'dan (n=12, düşük
   hassasiyet); varyans payları (30/30/40) ve uygulama gürültüsü
   varsayım. Gerçek piyasa bağımlılığı ancak §4 gerçek-veri placebo
   kalibrasyonuyla kısmen sınanır (o çalışma bu belgeyle aynı
   talimatta, sonuç ayrı raporlanır).
3. Bu ikisi olmadan herhangi bir minimum sinyal eşiği **KEYFÎ**
   olurdu — operatör talimatı §2 bunu açıkça yasaklar.

**Sonuç**: Eşik formülü aşağıda tam tanımlıdır, sayısal değeri
OPERATÖR δ benimsemesine bağlıdır; bu belge PROPOSED olarak sunulur
ve **sinyal sayımına BAŞLANMAZ** (talimat §2 son paragrafı; §8
hash-koşulu da sağlanmamış olur).

### A.4 Tetikleyici formülü (değer OPERATÖRE bağlı)

```
T1 (yapısal yaşayabilirlik — sayısallaştırılabilir):
    tetiklenir ⇔ (birincil holdout hücresinde değerlendirilebilir
    [warm-up + ileri ufuk tam] sinyal taşıyan sembol sayısı < 10)
    VEYA (birincil holdout bar kapsamı < dev çekirdeği sembol-ortalama
    bar kapsamının %20'si)
    Gerekçe: bu eşiklerin altında hücre HERHANGİ bir çıkarımsal
    ifadeyi (hangı δ'de olursa olsun) taşıyamaz — güç değil
    VAROLUŞ eşiğidir.

T2 (istatistiksel yeterlilik — δ benimsenmeden sayısallaştırılamaz):
    tetiklenir ⇔ (etkin bağımsız blok sayısı < n_required(
        δ_ benimsenmiş, σ_ gerçek-veri doğrulanmış, VIF≥1))
    n_required = ((z_α+z_β)·σ/δ)² · VIF_used   [Talimat C §1 denetimi]
    δ_benimsenmiş: YOK → T2 sayısal eşiği YOK

Düzeltme yalnızca T1 veya T2 tetiklenirse VE operatör yazılı onayıyla
uygulanır.
```

### A.5 Prosedür (uygulanırsa)
1. Düzeltme ÖNCESİNDEN bu belge + v2 manifest hash'lenir (aşağıda).
2. Düzeltme tek sefer uygulanır; kapsam yalnız A.1 sınıflarından
   gerekçeyle sınırlıdır (örn. embargo süresi, İKİNCİL 519'den sembol
   taşıma, dönem sınırı — PERFORMANS BAKILMADAN).
3. Yeniden sayım yapılır; nihai split KİLİTLENİR ve hash'lenir.
4. Düzeltme sonrası da yetersizlik sürerse
   `INSUFFICIENT_SAMPLE_SIZE` raporlanır — ÜÇÜNCÜ split değişikliği
   YAPILMAZ.

---

## B. Bu belgenin kanıt zinciri

- sha256 (bu dosya): kayıt anında hesaplanıp rapora yazılır.
- Bağlı manifest: `dev_holdout_split_manifest_v2_20261207.json`
  (sha256 raporda).
- Sayım durumu: **BAŞLATILMADI** — bu belge PROPOSED olduğundan ve
  T2 eşiği operatör δ benimsemesi olmadan tanımlanamadığından
  (talimat §2: "sayıma başlamadan önce dur").
