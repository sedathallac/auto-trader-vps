# CANARY V2 — NET-PROFIT EXIT STATUS (2026-12-26)

**Karar:** `NET_PROFIT_EXIT = OFF`. Rastgele TP/trailing eklenmedi.

## Önceki kanıt (yeniden doğrulandı)
- 22 ön-kayıtlı EXIT varyantının tamamı OOS'ta negatif (en iyi tp=6%: −311%; 4 anlamlı zararlı).
- Kod tabanında net-profit/take-profit/trailing/ATR exit **yok** (`grep`: 0 sonuç).
- Mevcut exit: holding 168h (`_hyp031_holding_exits`), SAFE_EXIT −5, HALT, borsa stop, risk-budget, legacy flip (HYP-031'de kapalı).

## Yapılan
- `roundtrip_cost_pct`, `position_net_loss`, `_exit_comm_from_response`, `_dynamic_sizing` maliyet modeli yeniden kullanıldı; ikinci kez yazılmadı.
- Yeni EXIT politikası **aktif edilmedi** (OOS pozitif + istatistiksel yeterli + maliyet dayanıklı değil → `KANITLANMADI`).
- SHADOW modülü eklenir (bkz. `CANARY_V2_SHADOW_EXIT_IMPLEMENTATION_20261226.md`).

## Sonuç
- OOS'ta maliyetlerden sonra pozitif net-profit exit politikası: **KANITLANMADI**.
- **Etiket:** NOT_IMPLEMENTED (aktif politika), NO_EVIDENCE (OOS pozitif).
- **Canlıya geçiş şartı:** yeni ön-kayıtlı deney + purged walk-forward + OOS + lockbox; bu görev dışı.
