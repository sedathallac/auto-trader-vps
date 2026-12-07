# T1 YAPISAL KURAL — DONDURULMUŞ (Talimat D / K2)

Tarih: 2026-12-07. Yetki: operatör Talimat D §1 K2 kararı:
"T2 (δ) donduruldu/ertelendi; yalnız T1 yapısal kuralını dondur, SHA256
yaz, sonra SİNYAL SAYIMINI çalıştır."

Bu belge `one_time_split_adjustment_rule_20261207.md` (PROPOSED)
içindeki T1 maddesinin DONDURULMUŞ halidir. O belge DEĞİŞTİRİLMEDİ;
T2 maddesi bu dondurmayla **ERTELENMİŞ/DONDURULMUŞ** kabul edilir
(sayısal δ eşiği YOK — operatör δ benimsemedi).

## 1. T1 tetikleyici formülü (DONDURULDU)

```
T1 (yapısal yaşayabilirlik — varoluş eşiği):
    tetiklenir ⇔ (birincil holdout hücresinde değerlendirilebilir
    [warm-up + ileri ufuk tam] sinyal taşıyan sembol sayısı < 10)
    VEYA (birincil holdout bar kapsamı < dev çekirdeği sembol-ortalama
    bar kapsamının %20'si)
```

Gerekçe: bu eşiklerin altında hücre, hangi δ'de olursa olsun HERHANGİ
bir çıkarımsal ifadeyi taşıyamaz — güç değil VAROLUŞ eşiğidir.

## 2. Tetikleyici girdileri (İZİN VERİLEN — değişmez)

1. Sinyal adedi: hücre başına ham sinyal sayısı, sembol başına
   sayılar, yıllık dağılım, eşzamanlı küme sayıları.
2. Veri bulunabilirliği: değerlendirilemeyen sinyal adedi (eksik ileri
   ufuk / eksik bar / katalog dışı), hücre bar kapsamı.
3. Sembol/takvim kapsaması: hücredeki veri-içeren sembol sayısı,
   listeleme/delist kaynaklı kapsam daralmaları.
4. Örneklem yapısı: ham sinyal sayısına karşı etkin bağımsız
   olay/blok sayısı (zaman kümeleme sonrası).

## 3. YASAK girdiler (değişmez)

Forward return, PnL, PF, win rate, Sharpe, LCB, drawdown veya HERHANGİ
bir strateji performans ölçüsü — doğrudan VEYA dolaylı. Bu kuralı
ihlal eden herhangi bir düzeltme GEÇERSİZDİR.

## 4. T2 durumu

T2 (istatistiksel yeterlilik, n_required = ((z_α+z_β)·σ/δ)²·VIF)
**DONDURULDU/ERTELENDİ** — δ_ benimsenmiş: YOK → T2 sayısal eşiği YOK;
T2 tetikleyicisi bu sayımda ve olası düzeltme kararında KULLANILMAZ.

## 5. Düzeltme prosedürü (T1 tetiklenirse)

1. Düzeltme ÖNCESİNDEN bu belge + v2 manifest hash'lenir.
2. Düzeltme tek sefer uygulanır; kapsam yalnız §2 sınıflarından
   gerekçeyle sınırlıdır (örn. embargo süresi, İKİNCİL 519'den sembol
   taşıma, dönem sınırı — PERFORMANS BAKILMADAN).
3. Düzeltme yalnızca operatör YAZILI ONAYIYLA uygulanır; uygulama
   açıkça kayda geçer, kural yeniden hash'lenir. İKİNCİ düzeltme YOK.
4. Yeniden sayım yapılır; nihai split KİLİTLENİR ve hash'lenir.
5. Düzeltme sonrası da yetersizlik sürerse `INSUFFICIENT_SAMPLE_SIZE`
   raporlanır — üçüncü split değişikliği YAPILMAZ.

## 6. Sayım yetkisi ve sınırları (K2)

- Bu dondurmayla COUNT-ONLY sinyal sayımı YETKİLİDİR.
- Sayım kodu hiçbir forward-return / PnL / net-return / performans
  alanı OKUMAZ (kod seviyesinde doğrulanır; rapor satır referanslı).
- Birincil mühürlü holdout (113) ve 519'luk ikincil mühürlü küme
  AYRI tutulur ve raporlanır.
- Sayım getiri alanlarını görse bile yorum yapmaz; çıktı yalnız
  sayı/kapsam/küme yapısıdır.

## 7. Kanıt zinciri

- Bu belge sha256: commit'te ve Talimat D raporunda kayıtlı.
- Bağlı manifest: `dev_holdout_split_manifest_v2_20261207.json`
  (sha256 14fdd89a86e526f4a891ffd26fadd6e1bd90c2a874cd58ccddc5082db03f8b26).
- Kaynak kural belgesi: `one_time_split_adjustment_rule_20261207.md`
  (sha256 1fde011bfecd253d0682572c88a3acdc4e9bcf65b3ef1bf75d889e90f1e18b04,
  değiştirilmedi).
