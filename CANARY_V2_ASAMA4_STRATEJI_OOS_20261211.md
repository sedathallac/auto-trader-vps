# CANARY v2 — AŞAMA 4 TESLİM RAPORU: Strateji Sürümü Kaydı ve OOS

Tarih: 2026-12-11 · Dal: `feat/v2-completion-20261211` · Kayıt:
`strategy_v2_registration_20261211.json` · Parmak izi:
`2303ad3b99bd8349e9114f6149a143c23bcd23052ab9f6c6d1aaf338e7f34dd8`

Operatör talimatı kaynağı: `/home/reisfurkan/.claude/paste-cache/bef3b3bffd4c11c2.txt`
(AŞAMA 4). Önceki OOS kaydı: `CANARY_BOLUM4_OOS_VE_H0_20261211.md` (v1 referansı).

## 1. Yeni strateji sürümü kaydı (ayrı sürüm — v1'in ÜZERİNE YAZILMADI)

**CANARY-STRATEGY-V2-20261211** = yeni TF (15m/1h/4h üçlü yön kapısı) + tam
evren tarayıcısı (üst-iki) + mevcut risk/koruma/EXIT zinciri.

- **Hipotez** (kayıt JSON'unda tam metin): tam USDT-M evreninde
  likidite/spread/funding/tazelik/borsa-süzgeci kapılarından geçen semboller
  deterministik sıralamayla (qv desc, spread asc, |funding| asc, symbol asc)
  üst-iki adaya iner; giriş yalnız 15m/1h/4h ÜÇÜNÜN DE aynı yönü işaret
  etmesiyle açılır (uyuşmazlık = RET, 2/3 çoğunluk YOK). Öne sürülen iddia:
  üç-TF tam uyum + maliyet-kanıtlı aday seçimi maliyet sonrası net pozitif
  avantaj üretir. **KANITLANMAMIŞ** (bkz. §4).
- **Bileşenler + parmak izi**: 7 strateji-tanımlayıcı dosyanın SHA256'si
  (canary_tf_gate, canary_scanner, canary_brain_runner, canary_brain,
  canary_live, canary_risk, contract_discovery) + kanonik spec üzerinden
  `fingerprint_sha256`. Yeniden üretilebilirlik bu oturumda doğrulandı
  (kayıttan türetim = kayıtlı değer, PASS). Commit: bu raporun commit'i.
- **Değişmezler** (invariants, kayıtta sabitlendi): üçlü yön uyumu ZORUNLU;
  üst-iki aday (zorlama YOK); `_brain_candidate_order_key` dondurulmuş;
  429/418 geri çekilme; tarayıcı RED/bayat → yeni aday ÜRETİLMEZ.

## 2. MME ve μ_alt doğrulaması (sayısal + hash + zaman damgalı)

Kaynak: `~/canary-realdata-20261205/pipeline_full/mme_mu_alt_20261206.json`
(sha256 `ce78ec2f…be030c`, mtime 2026-12-06T18:31:39Z — kayda gömüldü).

| Ölçüm | Kayıtlı değer | Bağımsız yeniden türetim (2026-12-11) | Sonuç |
|---|---|---|---|
| MME (daily_frac_per_equity) | 9,7836e-06/gün | C1+C2+C3 tam-duyaruk toplam 9,7835645856e-06 (fark 3,5e-11) | **EŞLEŞTİ** |
| MME (pct_per_trade) | 1,5821 %/işlem | yuvarlanmış bileşenler 0,3023+0,4887+0,791=1,5820 — fark yalnızca 4-ondalık gösterim yuvarlaması | **EŞLEŞTİ (yuvarlama notuyla)** |
| μ_alt | MME'ye eşit | küçültülmediği kayıttan doğrulandı | **EŞLEŞTİ** |

Durum: **PROPOSED_NOT_ADOPTED** — benimseme operatör kararı, bu görevde
değiştirilmedi. Güç analizi değişmedi: gerekli n=449,5 işlem vs gözlenen
maks. 16 → INSUFFICIENT_SAMPLE_SIZE.

## 3. Random-entry benchmark ve maliyet sonrası performans

| Ölçüm | v1 (Görev C, 2026-12-05) | v2 (bu sürüm) |
|---|---|---|
| Random-entry benchmark | C1 = 0,3023 %/işlem (mekanik ayna + ölçülmüş senaryo maliyet medyanı); risk-eşleştirilmiş hurdle = max(nakit, BTC B&H) — `benchmark_hurdle_risk_matched_20261207.json` (PROPOSED) | **NOT_RUN** |
| Maliyet sonrası performans | 4/4 varyant **LCB_BELOW_COST** (−13.369…−20.487 USDT; komisyon+slippage+funding+kapasite dahil; maliyetler kalibre senaryo, ölçülmüş DEĞİL) | **NOT_RUN** |

**v2'nin gerçek-veri koşusu yapılamadı — dürüst gerekçe:** yerel kanıt
dizininde yalnız 4h klines var (`klines_4h*`); yeni sistemin giriş kuralı
15m/1h/4h üçlüsü gerektirir ve 15m/1h verisi MEVCUT DEĞİL (Task 13
DATA_ACCESS_REQUIRED duruşu). Koşu, veri toplama operatör kararıdır.
Uydurulmuş/öngörülmüş performans değeri ÜRETİLMEDİ.

## 4. Dev/holdout ayrımı ve holdout kilidi

- Split v2 (`dev_holdout_split_manifest_v2_20261207.json`): dev_core 274 /
  holdout 113 — **değişmedi, korundu**.
- **Holdout kilidi AÇILMADI**: bu görevde yapılandırma dondurması = strateji
  sürüm kaydının kendisidir (parmak izi + invariants). Talimat: "Holdout
  kilidini yapılandırma dondurulmadan açma" — v2 için henüz OOS koşusu
  yapılmadığından açılacak kanıt da YOK. Holdout üzerinde sinyal sayımı/koşu
  T2/δ kilidiyle sürüyor; tek-seferlik kaynak yakılmadı.
- Nihai holdout OOS = **UNRESOLVED** (operatör girdisi; uydurulmaz).

## 5. Gerçek karar kaydı — OOS sonucu (gizlenmez)

- **STRATEGY_NO_GO SÜRÜYOR.** Dayanak: v1 tam-evren gerçek-veri OOS
  4/4 LCB_BELOW_COST (maliyet dahil); v2 için maliyet sonrası performans
  ÖLÇÜLMEDİ (NOT_RUN) — ölçülmemiş sistem için başarı iddiası üretilemez,
  dolayısıyla GO da üretilemez.
- Net maliyet sonrası avantaj KANITLANMAMIŞ → başarı iddiası YOK.
- **Operatörün canlı faz talebi bu OOS sonucunu GO OLARAK DEĞİŞTİRMEZ.**
  Bu riskin açık kabulüne dair AYRI kayıt:
  `CANARY_V2_RISK_KABULU_KAYDI_20261211.md` (operatör dolduracak boş
  alanlı şablon — bu görevde imza/limit DEĞERİ UYDURULMADI).

## 6. Sonuç

**AŞAMA 4: VERIFIED (kayıt + doğrulama + karar şeffaflığı); v2 performans
ölçümü: NOT_RUN (veri erişimi gerekli); strateji kararı: STRATEGY_NO_GO
(sürdü, gizlenmedi).**
