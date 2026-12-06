# CANARY — Talimat B Nihai Raporu
## "DELİST VERİLERİ + RANDOM-ENTRY HARNESS + MULTI-REGIME ARAŞTIRMA HAZIRLIĞI"

Tarih: 2026-12-06 · Dal: `research/integration-20261206` @ `f5d1113`
(temel `53a5568` ← merge `fix/point-in-time-universe-20261206` @ `7f436bb`;
`main@153afb6` ve VPS DOKUNULMADI — push/deploy/restart YOK)

**DURUŞ DEĞİŞMEDİ:** ENTRY_PAUSE ON · Global authorization OFF · HALT ve
yön kilitleri korundu · risk/leverage değişmedi · canary_live.py
değişmedi · otomatik sinyal/canlı emir YOK · keşif koşusu BAŞLATILMADI
(MME/μ_alt benimsenmedi) · sonuçlar strateji performans kanıtı DEĞİL.

---

## 1. Delist verisi (§2 — ONAYLANMIŞ indirme, TAMAMLANDI)

- **413/413 sembol OK** — 4h klines + 4h markPriceKlines + fundingRate
  (Binance Public Data S3, monthly; Aralık 1-5 yalnız daily dosyalarla
  proplandı — monthly henüz yayınlanmadı; 29 sembol probe dışı: son
  monthly ayı < 2026-11).
- **20.221 dosya .CHECKSUM SHA256 VERIFIED** (futures biçimi ayrıştırıcı
  dahil). Funding daily arşivlerde YOK (1.920 NOT_FOUND — kayıtlı).
- Borsa-tarafı delikler UYDURULMADI, kaydedildi: klines'ta 18 sembolde
  iç delik (topl. 16.406 bar; NUUSDT 10.387, ANTUSDT 5.418 dahil),
  mark'ta 271 sembolde 15.542 bar.
- Kanıt: `~/canary-realdata-20261205/data/delist_archive_v1/`
  (`_manifest.json` dosya-düzeyi checksum/URL/tarih; `_stats.json`;
  `_summary_20261206.json`; indirme logu). Eski veri silinmedi/ezilmedi.

## 2. 5 eksik mark verisi (§3 — PARTIAL, dürüst sonuç)

- **Kurtarıldı:** CTUSDT (398 bar), PREDICTUSDT (254 bar) — eski
  bar-sayısı elemesinden kalmışlardı; yalnız-yapısal kurallarla kurtarıldı.
- **Gerçek segment delikleri (kurtarılamadı):** BNTUSDT, OGUSDT,
  RIFUSDT — aralıklar `RETRY_REPORT.json`'da. Üzerine yazma YOK.
- Çıktılar: `~/canary-realdata-20261205/data/mark_retry_20261206/` +
  kanonik `klines_4h_mark/`.

## 3. Çok-rejim kapsam + sembol aralıkları (§4)

- Pilot 930 sembol (v2 517 + delist 413; çakışma 0), pencere sonu
  2026-12-05. Yıl bazlı kapsam (varyans/yaşam döngüsü — getiri YOK):
  2019 (3 sembol) → 2026 (905); medyan günlük varyans 0,0008→0,0053
  arasında rejim değişimi; listelenme dalgaları 76/56/26/99/130/244/296.
- **Caveat:** 2026 `data_endings=905` büyük ölçüde pencere kesmesi
  (2026-12-05), delist göstergesi değil — yorumda ayrıldı.
- Sembol başına erişilebilir başlangıç/bitiş: `pilot_ranges_20261206.json`
  (112 KB). Ortak başlangıca zorlama YOK; `SURVIVORSHIP_BIAS_POSSIBLE_
  OPTIMISTIC` etiketi korundu.

## 4. Random-entry harness (§6 — AYRI modül, ÜRETİM DEĞİŞMEDİ)

`canary_research.random_entry` (commit 56058f3):
- `matched_pool`: `IncrementalLiquidityIndex` — üretim
  `liquidity_point_in_time`'ın O(log) birebir eşdeğeri (pencere üyeliği
  günün İLK GERÇEK barının kapanışına bağlı — koşu-öncesi incelemede
  yakalanan ve düzeltilen kenar durumu); karar-barı σ-çeyrek havuzu
  (üretim EWMA akışı birebir).
- `schedule`: Görev C girişimlerinin YAPISAL alanlarından (bar_ts/rank/
  notional — getiri OKUNMAZ) eşleştirilmiş rastgele plan: zaman
  kümelemesi birebir, likidite+σ çeyreği havuzdan, notional taşınır,
  yön simetrik tohumlu, stop = 2×σ_bar (üretim kuralı).
  `sigma_quartile` RANK tabanlı yapıldı (değer-karşılaştırması bucket
  atamasıyla çelişirdi — koşu öncesi düzeltildi).
- `harness`: `RandomEntryHarness` — ÜRETİM `SimulationExecution`
  kapı/çıkış/maliyet/risk zinciri DEĞİŞMEDİ; yalnız aday kaynağı
  `RandomCandidateSource`. BrainRunner ÇALIŞTIRILMAZ. `run_monte_carlo`
  SAĞLANIR, ÇAĞRILMAZ (tohum 20261206 + 5.000 sim önceden sabit).
- `brain_replay.py` / `canary_brain.py` / `canary_live.py` DEĞİŞMEDİ.

## 5. Kalibrasyon (§7 — parametreler ön-kayıtlı, TEK-ATIŞ)

`tests/test_random_entry_calibration_20261206.py` (commit e20a5fb);
loglar `~/canary-realdata-20261205/logs/test_random_entry_calibration_
20261206{,_rerun_harness}.log`.

- **Test A (null FPR): GEÇTİ** — hipotez-düzeyi FPR **0,0813** (hedef
  0,05; tolerans [0,020, 0,085]); aile FWER (Romano-Wolf) **0,0650**.
  **Dikkat:** FPR üst sınıra YAKIN — küçük-n (12) bootstrap LCB hafif
  anti-konservatif; PASS yorumlarında bu sapma göz önünde tutulmalı.
- **Test B (güç): GEÇTİ** — 0,880 ≥ 0,80 (+5%/işlem, n=100, K=200).
- Denklik/eşleştirme/determinizm nirengileri: **13/13**.
- **Şeffaf olay kaydı:** İlk tek-atış koşusunda 3 deterministik test,
  TEST-YARDIMCISININ SQL hatasıyla düştü (`replay_entry_attempts.status`
  → doğru sütun `result`). Hata düzeltildi; YALNIZCA o üç test yeniden
  koşuldu (3/3 OK). **Test A ve Test B yeniden koşulMADI** — tek-atış
  sonuçları yukarıdaki gibidir. Aynı hata `mme_mu_alt.py`'de de vardı;
  o script ilk koşusundan ÖNCE düzeltildi.
- Simetrik-yürüyüş ayna nirengisi (20 sim): ortalama brüt ≈ 0, ortalama
  maliyet %0,15-0,50 bandında, muhasebe kimliği net=brüt−maliyetler
  işlem-düzeyinde tuttu.

## 6. §8 pilot + MME/μ_alt (ÖNERİ — BENİMSENMEDİ)

- **Pilot** (getiri/PnL/win rate/sıralama ÜRETMEZ): 930 sembol;
  σ_4h medyan **2,463 %/bar**, σ_daily medyan **5,367 %/gün**, VR6
  medyan 0,813, günlük otokorelasyonlar küçük/negatif (VIF 0,869).
  `pilot_variance_20261206.json`.
- **Üç bileşenli MME (ÖNERİ):** C1 0,3023 (benchmark) + C2 0,4887
  (maliyet belirsizliği: slip üst +0,12; funding üst P90/2×30 bar) +
  C3 0,7910 (rejim/canlı marj — C1+C2'nin %100'ü, operatör onayı
  gerekir) → **MME = μ_alt = 1,5821 %/işlem** (günlük equity fraksiyonu
  9,78×10⁻⁶). N azaltmak için KÜÇÜLTÜLMEDİ. +%50 maliyet senaryosu
  (0,1512) ALTERNATİF olarak sunuldu. `mme_mu_alt_20261206.json`
  (status: PROPOSED_NOT_ADOPTED).
- **Güç:** gerekli N ≈ **449,5 işlem** (varyant başına) / **4288,6 gün**
  vs mevcut 16 işlem / 166,5 gün → **INSUFFICIENT_SAMPLE_SIZE**.
  0,323%'ün doğrudan MME kabul edilmedi; n=12 σ'sı pilot KABUL
  EDİLMEDİ (σ ayrı 930-sembol pilotundan türetildi).

## 7. Protocol v1 (§9 — EK r2, dondurma TUTULDU)

`research_intelligence/protocol_v1_pointintime_20261206.{md,json}` EK r2
(commit f5d1113): §8 türetimi + kalibrasyon kanıtı + delist verisi
güncellemesi eklendi; durum **DRAFT_FREEZE_HELD** (benimseme
operatöre). SHA256MANIFEST yenilendi; **OpenTimestamps bekleyen kanıtı**
alındı (manifest özeti `6b32710d…98a6d88` → a.pool.opentimestamps.org;
yalnız özet gönderildi; `.ots` Bitcoin onayı sonrası `ots upgrade/
verify` ile tamamlanır — CLI bu makinede yok).

## 8. Bağımsız inceleme (§10 — Talimat A kapsamında TAMAM)

`7f436bb` yeni inceleyiciye denetletildi: **İNCELEME_OLUMLU (şartlı)** —
P0/P1 yok. Şartlar (OPERATÖR KARARI bekliyor, tek taraflı
uygulanMADI): **P2-A** kısmi gün pencere yuvası (üretim davranışı;
`brain_replay.py:367`); **P2-B** kolektör var-dosya ihlalinde `{sym}.json`
diskte kalıyor; **P2-C** `run_realdata_pipeline` v1 öntanımlıları +
`_catalog` sayma hatası. P3 D-H takip listesinde. Merge
`research/integration-20261206`'a YEREL yapıldı; main'e merge/push YOK.

## 9. Test/doğrulama kanıtleri

| Kanıt | Sonuç |
|---|---|
| Delist indirme | 413/413 OK; 20.221 checksum VERIFIED |
| §7 tek-atış (13 test) | Test A/B GEÇTİ; 3 altyapı testi SQL hatası → düzeltme → yalnız o 3 yeniden → OK |
| Denklik (indeks ≡ üretim) | sweep + sınır durumları OK (P2-A paritesi) |
| Harness determinizm | aynı tohum → özdeş trade/attempt satırları |
| Ayna (20 sim) | brüt ≈ 0; maliyet bandı içinde; kimlik tuttu |
| Bilinen 11 önceden-var suit hatası | YENİDEN KOŞULMADI (talimat gereği) |
| flake8 | **INSUFFICIENT** — bu ortamda kurulu değil |

## 10. Bilinmeyenler / açık kapılar

1. **MME/μ_alt benimsenmedi** → keşif koşusu (baseline/fixed/random-entry
   karşılaştırması, §11) operatör başlatana kadar KAPALI.
2. **INSUFFICIENT_SAMPLE_SIZE** — güçlü test için gerekli N mevcut
   pencerede karşılanamıyor; çözüm yolları protokol §6'da (pencere
   genişletme / hipotez değişikliği / EXPLORATORY etiketi) operatör kararı.
3. Test A FPR'nin sınıra yakınlığı — kapı yorumunda dikkate alınmalı.
4. Collector `--mark-dir` hatası (çıktı `out_dir`'e gidiyor) DÜZELTİLMEDİ
   — üretim dosyası, kapsam dışı; kazara dizin temizlendi, veri
   `mark_retry_20261206/` + kanonik `klines_4h_mark/` altında.
5. `.ots` kanıtı BEKLİYOR (Bitcoin onayı ~12-48 saat; sonra
   `ots upgrade`).
6. P2-A/B/C inceleme şartları operatör onayında.
7. `research_intelligence/realdata_tools/logs/` kanıt logları repo
   dışına arşivlendi, commit edilmedi.

## 11. Commit zinciri (research/integration-20261206, YEREL)

```
f5d1113 docs(protocol): EK r2 — Talimat B §8 MME türetimi + OTS kanıtı
e0748a7 docs: point-in-time raporu (Talimat A)
e20a5fb test(research): §7 kalibrasyon + Test A/B (tek-atış kanıtlı)
8733836 feat(realdata): 413-sembol delist arşiv indirici
56058f3 feat(research): random-entry benchmark modülü
53a5568 merge: point-in-time evren düzeltmesi (İNCELEME_OLUMLU)
```

---

**TAMAMLANDI — DURUYORUM. Operatör kararını bekliyorum.**
(Benimseme bekleyen kararlar: MME/μ_alt; P2-A/B/C; keşif koşusu
başlangıcı; dalın main'e alınması/push — hiçbiri tek taraflı yapılmadı.)
