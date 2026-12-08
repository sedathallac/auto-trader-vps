# VARYANS-ONLY PİLOT ÖN-KAYDI — Talimat F §3

- **Yetki:** TALİMAT F §3 (2026-12-08) — "gerçek canlı aday epizotları
  temel alınarak DEV-only varyans pilotu"
- **Tarih:** 2026-12-08 (UTC); koşumdan ÖNCE yazıldı, DONDURULDU
- **Ön koşullar (talimat):** episode kuralı hash'li
  (4d0f44f9…70dea, TC012) ✓; veri manifesti hash'li
  (replay_brain.db 90b6c7fc…576a; replay_results.db aa790a7a…5e4e,
  TC012) ✓
- **Kayıt:** TC013 (koşumdan önce REGISTERED)

## 1. Birim ve sonuç değişkeni (dondurulmuş)

- **Birim:** FILLED Candidate Episode (TC012 çıkarımı; DEV, run_id=1).
- **Sonuç değişkeni:** episode'un (tek) dolgusunun işlem-düzeyi net
  getirisi: `r_i = 100 · net_pnl_i / notional_i` (% cinsinden, giriş
  notional'ı üzerinde, senaryo maliyetleri NET — replay muhasebe
  sözleşmesi, Aşama 5.2).
- **Hariç tutma (dondurulmuş):** exit_bar_ts NULL olan sansürlü
  işlemler (OPEN_AT_END) ÇIKARILIR — gerçekleşmiş çıkışı yok.
- **Seçim dürüstlüğü:** yalnız kapasite bulan episode'ların sonucu
  vardır (270 dolgu); kapasite-engelli 20.761 episode'un karşı-olgusal
  sonucu ÜRETİLMEZ (exit kuralı icat edilmez — araştırma derecesi
  serbestliğini kapatmak için).
- **Birim uyarısı:** donmuş σ_eski = 16,737 %/işlem "Görev C V0
  (n=12)" etiketiyle A2.1'de donduruldu; getirisi tabanının (notional
  vs marj) Görev C teslimatındaki tanımıyla birebir eşleşmesi bu
  pilotten DOĞRULANAMAZ — karşılaştırma BİRİM-KOŞULLU etiketle
  raporlanır.

## 2. Üretilecek çıktılar (tam liste — talimat §3 izinlileri)

**A. Getiri serisi (FILLED episode'lar; merkez konumu RAPORLANMAZ):**
1. n (kapalı işlem-episode sayısı), s² (ddof=1), s — %/işlem ve
   (%/işlem)² birimlerinde
2. MAD-tabanlı sağlam sigma kestirimi (1,4826 ölçekli)
3. σ² için ki-kare güven aralığı (normallik varsayımı ETİKETLİ;
   ki-kare kuantili Wilson-Hilferty YAKLAŞIMI — etiketli)
4. iid bootstrap ve hareketli-blok bootstrap Yüzde CI'ları — blok
   uzunlukları L ∈ {1, 2, 5, 10, 20, 40} (BLOK UZUNLUĞU DUYARLILIĞI);
   B=2000, seed=20261208 (deterministik)
5. ACF(lag 1-20) + Bartlett bantları (±1,96/√n); Ljung-Box Q
   (lag 5/10/20) kritik değerle karşılaştırmalı (yaklaşık kuantil)
6. Etkin örneklem (Newey-West/Bartlett çekirdeği): K ∈ {5, 10, 20}
   duyarlılığıyla n_eff
7. Sembol kümelemesi: sembol sayısı; tek-yol rastgele etkiler ICC;
   tasarım etkisi ve k_eff_symbol = n/DE
8. Zaman kümelemesi: farklı giriş günleri; gün başına işlem
   dağılımı (dispersiyon indeksi); örtüşen işlem çifti sayısı
   (bir sonrakinin girişi öncekinin çıkışından önce)
9. Aynı-sembol ardışık işlem çifti oranı

**B. Episode akışı (TÜM 21.031 episode; sayım düzeyi, getiri YOK):**
10. Günlük episode sayıları: dispersiyon indeksi; gün-küme
    k_eff_gün = (Σx)²/Σx² (Görev 1 uzlaşısı)
11. Sembol yoğunlaşması: Herfindahl → etkin sembol sayısı
12. (Karşılaştırma) flip-akışı k_eff=205 (Görev 1) yanında gösterilir

**C. Eski/yeni ayrımı (talimat: "yeni ve eski tahmin ayrı gösterilecek"):**
13. σ_eski = 16,737 %/işlem (n=12; donmuş, DEĞİŞTİRİLMEDİ) ve σ_yeni
    kestirimi AYRI alanlarda; yalnız oranı raporlanır; birleştirme/
    ortalama/benimseme YOK.

## 3. YASAK (talimat §3; kod düzeyi garanti)

Ortalama getiri, toplam kâr, PF, isabet oranı (pozitif sayımı DAHİL),
Sharpe, strateji performans sıralaması ÜRETİLMEZ. Getiri serisinin
merkezi (ortalama/medyan) HİÇBİR çıktıda yer almaz; s² hesabı
dahili merkezleme kullanır ama merkezi RAPORLAMAZ. Kod garantisi:
çıktı JSON anahtarları yasaklı metrik adları içermez (test taraması);
pozitif/negatif sayımı yapan kod yolu YOKTUR.

## 4. Yöntem notları (dondurulmuş)

- s²: ddof=1. MAD: median(|x−median|)·1,4826 (medyan RAPORLANMAZ).
- ACF: merkezlenmiş seride standart tahminci; bant ±1,96/√n
  (Bartlett beyaz-gürültü bantları).
- Ljung-Box: Q = n(n+2)Σρ̂_k²/(n−k); χ² kritik değer Wilson-Hilferty
  yaklaşımıyla (etiket: APPROX).
- ki-kare σ² CI'sı: [(n−1)s²/χ²_{.975}, (n−1)s²/χ²_{.025}].
- Blok bootstrap: hareketli blok (son blok kısmi alınmaz — tam
  bloklarla n'e en yakın yeniden örnekleme), her yeniden örneklemede
  s² hesaplanır, yüzdelik CI [2,5; 97,5].
- ICC (tek yol, dengesiz): (MSB−MSW)/(MSB+(m̄₀−1)MSW), m̄₀ düzeltilmiş
  ortalama küme boyutu.
- Determinizm: saf fonksiyon + sabit seed; ham çıktı + gerçek exit
  code + sha256 saklanır.

## 5. Kabul/ret kriteri YOKTUR

Bu pilot bir KESTİRİM üretir; güç/σ/δ KABUL iddiası ÜRETMEZ (talimat
§4: yeni pilot ve episode örneklem büyüklüğü doğrulanmadan kesin
σ/delta/güç iddiası yok). Çıktılar §9 raporda VARIANCE_ONLY_PILOT
bölümüne PROPOSED/MEASURED etiketleriyle taşınır.

## 6. Uygulama bağlama

- Modül: `canary_research/random_entry/variance_pilot_20261208.py`
- Testler: `tests/test_variance_pilot_20261208.py`
- Episode segmentasyonu §2 modülünün İlkel fonksiyonlarıyla
  (build_runs/split_run_by_exits/close_reason) — ayrı uygulama YOK;
  tutarlılık testi build_episodes ile birebirliği doğrular.
