# CANARY V2 — BÖLÜM 3: HYP-001 Net Uç Noktası Prereg + Ön Çalışma (2026-12-23)

**Kural:** Brüt tavan (medyan 127,97 bps) üst sınırdır — kanıt değil.
Asıl uç nokta: kesitsel reversal sinyalinin NET getirisi (ücret +
kayma + funding sonrası). Bu bölüm prereg (kilitlenmemiş, operatör
onayı bekler) + keşif dilimi ön çalışması (EXPLORATORY) üretir.
**Holdout okunmadı.**

---

## 3.1 — Prereg dosyaları (YENİ, ayrı; eskilere dokunulmadı)

1. **research/prereg_hyp001_net_20261222.json** — HYP-001-NET:
   sabit ızgara (L=24s sıralama, k=10/taraf, H=8s, günlük 00:00 UTC
   sinyal, open[t+1] giriş), kronolojik bölme (keşif %50 — KULLANILDI
   ve beyan edildi; tampon %20; holdout %30 tek-kullanım), δ_min=3 bps,
   güç/MDE analizi, çoklu test kuralı (aile başına tek primary
   endpoint), funding UNKNOWN≠0, taşıma ücreti (funding) pencere
   kesişimi, ücret modeli PROVISIONAL (VIP0 taker 5 bps/taraf,
   duyarlılık ×1,5), kayma hacim-dilimli karekök etki.
2. **research/prereg_hyp002_second_scale_20261223.json** — HYP-002
   (operatörün 2026-12-23 strateji hedefi: saniye saniye al-sat,
   komisyon sonrası kalan cent, 7/24): saniye-ölçeği taker scalping
   maliyet duvarı testi.

Durum: ikisi de **PROPOSED** — operatör onayı sonrası hash'lenip
kilitlenecek. `research/prereg_w21_w24.json` + `.lock.json`
(diğer worktree) DOKUNULMADI.

## 3.2 — HYP-001-NET ön çalışması (EXPLORATORY)

Araç: `tools/hyp001/net_prelim.py` → `results/hyp001_net_prelim.json`.

| Ölçüm | Değer |
|---|---|
| Geçerli gün (toplam) | 811 |
| Keşif dilimi (ilk %50) | 405 gün (2024-10-02 → 2025-11-10) |
| **Brüt ortalama** | **+0,3184 bps** |
| **Net ortalama (funding UNKNOWN)** | **−9,7831 bps** |
| Net CI95 | [−17,6367; −1,9294] |
| t-istatistiği | −2,4415 |
| Net>0 gün payı | %47,41 |
| MDE (α=5%, güç=%80) | 11,2195 bps (> δ_min=3 bps → güç YETERSİZ) |
| Funding UNKNOWN gün payı | **%100** (keşif dilimi funding kapsamı dışı — 0 SAYILMADI) |
| Ücret ×1,5 duyarlılık | −14,7831 bps |
| Kayma ×1,5 duyarlılık | −9,8338 bps (kayma etkisi ihmal edilebilir) |

**Keşif hükmü: `FALSIFIED_IN_SAMPLE`** (CI95 üst ucu −1,93 < 0;
funding hariç alt sınır). Brüt sinyal fiilen sıfır (+0,32 bps); 10 bps
taker ücreti her şeyi yiyor. 127,97 bps'lik "tavan" tamamen
perfect-foresight artefaktıydı — net uç noktada sinyal YOK.

Dürüst kayıtlar: (a) funding etkisi bu dilimde ölçülemedi (veri
2026-07+; holdout diliminde ölçülebilir — ama holdout tek kullanım);
tipik funding büyüklüğü ~1 bps/settlement olduğundan −9,78 sonucunu
tersine çevirmesi olası değil, yine de kesin kanıt değil. (b) MDE
11,2 bps > δ_min → küçük pozitif etkiyi dışlama gücü sınırlı; ancak
CI üst ucu +1,93 bps ile net > +1,93 bps iddiası %95 güvenle
DIŞLANABİLİR. (c) i.i.d. CI — günler arası otokorelasyon hesaba
katılmadı; kümeli CI daha da genişletir (W22 G4b dersi), yani
sonuç aleyhte kaldıkça güçlenir.

## 3.3 — HYP-002: "saniye saniye al-sat, kalan cent, 7/24" (yeni hedef)

Operatör hedefi 2026-12-23'te tanımlandı; ölçülebilir hale getirildi:
**tam-öngörü tavanı** — herhangi bir kuraldan ÖNCE, "geleceği bilsek
bile" 1 saniyelik hareket maliyet duvarını geçiyor mu?

Araç: `tools/hyp002/second_scale_costwall.py` → 
`results/hyp002_second_scale_prelim.json`. Veri: GERÇEK kayıtlar
(mdr-alpha/smoke3/xasset; bookTicker + trade; 4 sembol; ~10 dk/sembol).

| Sembol | Spread (medyan) | Gidiş-dönüş maliyet | 1s hareket medyan | 1s \|ΔP\|>maliyet payı |
|---|---|---|---|---|
| BTCUSDT | 0,0218 bps | 10,04 bps (0,0603 $/60$) | 0,0216–0,0435 bps | **0 / 580** |
| ETHUSDT | 0,0659 bps | 10,13 bps | 0,0659 bps | **0 / 573** |
| SOLUSDT | 1,6893 bps | 13,38 bps | 0,0 bps | **0 / 503** |
| BNBUSDT | 0,2236 bps | 10,45 bps | 0,2235 bps | **0 / 228** |

**Keşif hükmü: `INCONCLUSIVE_DATA`** (kayıt ~10 dk, tek rejim) — ama
işaret ezici: 1 saniyede medyan hareket maliyetin **~250–500 kat
altında**; tam-öngörü payı 4/4 sembolde **0**. 60 saniyede bile pay
%0–7,6. 60$'lık emir üst-seviye derinliği ASLA aşmıyor (BNB'de bile
%4,3) — problem likidite değil, **komisyon**. "Komisyon sonrası kalan
cent'i kapatmak" için her döngüde saniyeler içinde ~12 bps brüt hareket
gerekir; gözlemlenen medyan 0,02–0,2 bps.

**Mühendislik yorumu (öneri, karar değil):** Bu hedef taker olarak
matematiksel olarak ölüdür; kanıt preridge bağlandı ve doğrulayıcı
koşum için ≥7 gün kesintisiz kayıt ön koşulu kondu. Yaşayan iki yol:
(a) **maker modu** (2 bps/taraf + spread ödenmez → maliyet duvarı ~4
bps'a iner; dolum/adverse-selection riski D4 quote-shadow ile ölçülür);
(b) **daha uzun ufuklar** (HYP-001-NET dâhil prereg disipliniyle).
7/24 çalışma operasyonel olarak sistemde zaten var (watchdog,
recovery, kill-switch) — hedefin bu yarısı uygulanabilir.

## Kanıt tablosu

| İddia | Dosya | Alan | Değer |
|---|---|---|---|
| Prereg HYP-001-NET | research/prereg_hyp001_net_20261222.json | status | PROPOSED (kilit bekliyor) |
| Prereg HYP-002 | research/prereg_hyp002_second_scale_20261223.json | status | PROPOSED |
| Net ortalama | results/hyp001_net_prelim.json | exploration_slice.net_bps_mean | −9,7831 bps |
| Net CI95 | results/hyp001_net_prelim.json | exploration_slice.net_bps_ci95 | [−17,6367; −1,9294] |
| Brüt ortalama | results/hyp001_net_prelim.json | exploration_slice.gross_bps_mean | +0,3184 bps |
| MDE | results/hyp001_net_prelim.json | exploration_slice.mde_bps_power80 | 11,2195 bps |
| Funding UNKNOWN | results/hyp001_net_prelim.json | exploration_slice.funding_unknown_day_share | 1,0 |
| Keşif hükmü HYP-001 | results/hyp001_net_prelim.json | verdict | FALSIFIED_IN_SAMPLE |
| 1s tam-öngörü payı | results/hyp002_second_scale_prelim.json | symbols.*.moves.1s.share_move_gt_cost | 0,0 (4/4 sembol) |
| Gidiş-dönüş maliyet | results/hyp002_second_scale_prelim.json | symbols.*.round_trip_cost_bps | 10,04–13,38 bps |
| Spread (gerçek) | results/hyp002_second_scale_prelim.json | symbols.*.spread.spread_bps_median | BTC 0,0218 bps |
| Keşif hükmü HYP-002 | results/hyp002_second_scale_prelim.json | — | INCONCLUSIVE_DATA (işaret: 4/4 sembolde pay 0) |
| Holdout durumu | — | — | HİÇ okunmadı (tek-kullanım koruması) |

## DOĞRULANMADI

- Prereg'ler kilitlenmedi (operatör onayı bekliyor) → bu bölümdeki
  hükümler KEŞİF hükmüdür, doğrulayıcı kanıt değildir.
- Ücret sabiti (5 bps/taraf) PROVISIONAL: resmî Binance ücret sayfası
  JS-render olduğu için web'den doğrulanamadı (denendi); funding
  mekaniği resmî FAQ'dan doğrulandı (00/08/16 UTC settlement,
  notional×oran, tavan ±%2 veya 0,75×MMR). Hesap-specific ücret
  kanıtı canlı kararın ön koşuludur (B5).
- HYP-002 kayıtları tek günün ~10 dakikası (tek rejim); doğrulayıcı
  koşum ≥7 gün kayıt gerektirir (prereg'de ön koşul olarak kilitli).
- Kayma modeli (karekök etki, k=10 bps) beyanlı varsayımdır; kayıtlı
  order-book derinliğiyle kalibre edilmedi (yalnız üst-seviye var).
