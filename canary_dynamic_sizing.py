"""canary_dynamic_sizing.py — AŞAMA 5.3: dinamik pozisyon büyüklüğü ve
portföy risk motoru (SALT HESAP — ağ/durum YOK, bütün girdiler parametre).

GÖREV EMRİ AŞAMA 5.3 (2026-12-04) hedef mimarisi:

  1. RİSK BÜTÇESİ = doğrulanmış equity × operatörün onayladığı işlem başına
     risk oranı. Sabit 5/10 USDT bütçeleri DEĞİŞMEZ — onlar canary_risk
     katmanında HARD güvenlik sınırı olarak kalır (guardrail, hedef DEĞİL).
  2. İŞLEM BAŞI TOPLAM RİSK = pozisyon miktarı × stop mesafesi + komisyon +
     slippage + beklenen funding (birim başına risk = stop% + maliyet%).
  3. MİKTAR = izin verilen risk bütçesi / birim başına tahmini kayıp.
     Notional ASLA hedef DEĞİLDİR — risk bütçesinin stop+maliyete bölümü.
  4. TAVANLAR (guardrail, hedef değil): marjin/bakiye yeterliliği,
     sembol notional hard cap (MAX_POSITION_NOTIONAL), toplam portföy risk
     bütçesi, likidasyon mesafesi, korelasyon/yoğunlaşma, Binance
     minNotional/minQty/stepSize filtreleri.
  5. KALDIRIÇ risk bütçesini BÜYÜTMEZ — yalnız IM ve likidasyon mesafesi
     hesabına girer (bracket maksimum kaldıracı).
  6. STRATEJİ KALİTESİ yalnız KESİNTİ yönünde etki eder: confidence
     (OOS kalibrasyonu — canary_brain.calibration_confidence) riski
     ASLA artıramaz (≤ 1 çarpan). STRATEGY_NO_GO korunur; DSR/OOS kapıları
     geçilmeden canlı risk izni VERİLMEZ (operatör kararı ayrı).

OPERATÖR PARAMETRELERİ (§5 — HİÇBİRİ İÇİN VARSAYILAN ÜRETİLMEZ):
  risk_fraction_per_trade     — işlem başı risk oranı (equity kesri)
  portfolio_risk_fraction     — toplam açık risk üst sınırı (equity kesri)
  equity_max_age_ms           — equity anlık görüntüsü güncellik eşiği
  min_liquidation_stop_ratio  — likidasyon mesafesinin stop mesafesine
                                alt sınır oranı (≥ 1; likidasyon stop'tan
                                en az bu kadar uzakta olmalı)
  Eksik/geçersiz → DS_PARAMS_UNCONFIGURED / DS_PARAM_INVALID (fail-closed).
  Önerilen DEĞERLER raporda sunulur; koda YAZILMAZ.

MUHASEBE ENTEGRASYONU (AŞAMA 5.2 sözleşmesi):
  - brüt realized ile net PnL KARIŞTIRILMAZ: motorun tükettiği held risk
    = position_net_loss semantiği (net: −realized + komisyonlar − funding);
  - UNKNOWN/ESTIMATED komisyon kayıtları doğrulanmış gerçek komisyon gibi
    DEĞERLENDİRİLMEZ: held pozisyonların entry_comm_status etiketi denetim
    kaydına taşınır; maliyet oranı girdisi kaynak etiketiyle gelir
    (cost_source — örn. 'TAKER_ESTIMATE');
  - funding ve komisyon birim başı riskte YALNIZ BİR KEZ toplanır
    (roundtrip_cost_pct tek kaynak — canary_brain).

Fail-closed sözleşme: değerlendirilemeyen HER şey RETTİR (sessiz geçiş
YOK); NaN/±Infinity girdileri REDDEDİLİR (Aşama 5.1 sözleşmesinin devamı).
"""
import math
from typing import List, Optional

from canary_liquidation import liquidation_price
from canary_risk import MAX_POSITION_NET_LOSS, MAX_POSITION_NOTIONAL

# ---- ret kodları (DS_ = dynamic sizing) -------------------------------------
DS_PARAMS_UNCONFIGURED = "DS_PARAMS_UNCONFIGURED"
DS_PARAM_INVALID = "DS_PARAM_INVALID"
DS_EQUITY_UNAVAILABLE = "DS_EQUITY_UNAVAILABLE"
DS_EQUITY_STALE = "DS_EQUITY_STALE"
DS_EQUITY_INVALID = "DS_EQUITY_INVALID"
DS_STOP_UNAVAILABLE = "DS_STOP_UNAVAILABLE"
DS_STOP_INVALID = "DS_STOP_INVALID"
DS_STOP_BELOW_COSTS = "DS_STOP_BELOW_COSTS"
DS_COSTS_UNAVAILABLE = "DS_COSTS_UNAVAILABLE"
DS_HELD_RISK_UNAVAILABLE = "DS_HELD_RISK_UNAVAILABLE"
DS_NO_PORTFOLIO_BUDGET = "DS_NO_PORTFOLIO_BUDGET"
DS_SYMBOL_CONCENTRATION = "DS_SYMBOL_CONCENTRATION"
DS_MARGIN_UNVERIFIED = "DS_MARGIN_UNVERIFIED"
DS_LIQUIDATION_UNVERIFIED = "DS_LIQUIDATION_UNVERIFIED"
DS_LIQUIDATION_TOO_CLOSE = "DS_LIQUIDATION_TOO_CLOSE"
DS_FILTERS_UNAVAILABLE = "DS_FILTERS_UNAVAILABLE"
DS_FILTER_MIN_QTY = "DS_FILTER_MIN_QTY"
DS_FILTER_MIN_NOTIONAL = "DS_FILTER_MIN_NOTIONAL"
DS_ZERO_SIZE = "DS_ZERO_SIZE"

# komisyon kaynağı etiketleri (Aşama 5.2 entry_comm_status ile hizalı)
COST_SOURCE_TAKER_ESTIMATE = "TAKER_ESTIMATE"   # kalibrasyon taker varsayımı
COST_SOURCE_CONFIRMED = "CONFIRMED_RATE"        # doğrulanmış gerçek oran


def _finite_pos(v) -> bool:
    """Sonlu VE pozitif gerçek sayı (bool hariç — True==1 sahte-sayı YOK)."""
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(float(v)) and float(v) > 0)


class DynamicSizingParams:
    """AŞAMA 5.3 operatör parametreleri — tamamı ZORUNLU, varsayılan YOK.

    Kurucu DEĞER ÜRETMEZ: verilenleri olduğu gibi saklar; geçerlilik
    validate_params'te (kurulumdan bağımsız, tekrar çağrılabilir)."""

    def __init__(self, risk_fraction_per_trade, portfolio_risk_fraction,
                 equity_max_age_ms, min_liquidation_stop_ratio):
        self.risk_fraction_per_trade = risk_fraction_per_trade
        self.portfolio_risk_fraction = portfolio_risk_fraction
        self.equity_max_age_ms = equity_max_age_ms
        self.min_liquidation_stop_ratio = min_liquidation_stop_ratio

    def to_safe_dict(self) -> dict:
        return {
            "risk_fraction_per_trade": self.risk_fraction_per_trade,
            "portfolio_risk_fraction": self.portfolio_risk_fraction,
            "equity_max_age_ms": self.equity_max_age_ms,
            "min_liquidation_stop_ratio": self.min_liquidation_stop_ratio,
        }


def validate_params(p: Optional[DynamicSizingParams]) -> List[str]:
    """Parametre doğrulaması → geçersizlik nedenleri (boş liste = geçerli).

    Kurallar (§5 — rakam uydurma YOK, yalnız tip/aralık sözleşmesi):
      - kesirler: sonlu, 0 < x ≤ 1 (equity'nin tamamından fazlası risk
        edilemez — anlamsız yapılandırma);
      - equity_max_age_ms: gerçek tamsayı (bool hariç), ≥ 0;
      - min_liquidation_stop_ratio: sonlu, ≥ 1 (likidasyon mesafesi stop
        mesafesinin en az 1 katı olmalı — aksi stop'un likidasyonun
        ötesinde olması demektir)."""
    if p is None:
        return [DS_PARAMS_UNCONFIGURED]
    bad = []

    def _frac(name, v):
        if not _finite_pos(v) or float(v) > 1.0:
            bad.append(f"{DS_PARAM_INVALID}:{name}={v!r} (sonlu, 0<x<=1 "
                       "beklenir — operatör onayı olmadan hesap YOK)")

    _frac("risk_fraction_per_trade", p.risk_fraction_per_trade)
    _frac("portfolio_risk_fraction", p.portfolio_risk_fraction)
    if not isinstance(p.equity_max_age_ms, int) or \
            isinstance(p.equity_max_age_ms, bool) or p.equity_max_age_ms < 0:
        bad.append(f"{DS_PARAM_INVALID}:equity_max_age_ms={p.equity_max_age_ms!r} (tamsayı ms >= 0 beklenir)")
    if not _finite_pos(p.min_liquidation_stop_ratio) or \
            float(p.min_liquidation_stop_ratio) < 1.0:
        bad.append(f"{DS_PARAM_INVALID}:min_liquidation_stop_ratio={p.min_liquidation_stop_ratio!r} (sonlu, >= 1.0 "
                   "beklenir — likidasyon stop'tan daha UZAK olmalı)")
    return bad


def dynamic_size(*, symbol: str, direction: int, price: float,
                 stop_pct: Optional[float],
                 roundtrip_cost_pct: Optional[float],
                 cost_source: str, equity: Optional[float],
                 equity_age_ms: Optional[int], params: DynamicSizingParams,
                 confidence: Optional[float] = None,
                 held_positions: Optional[List[dict]] = None,
                 available_balance: Optional[float] = None,
                 brackets: Optional[List[dict]] = None,
                 filters: Optional[dict] = None,
                 notional_hard_cap: float = MAX_POSITION_NOTIONAL,
                 risk_hard_cap: float = MAX_POSITION_NET_LOSS,
                 wallet_eff: Optional[float] = None) -> dict:
    """Dinamik pozisyon büyüklüğü hesabı (saf fonksiyon).

    Girdiler:
      price              — icra anı fiyatı (bookTicker taze)
      stop_pct           — stop mesafesi (YÜZDE-NOKTA; sigma tabanlı beyin
                           stop'u ya da operatör stop'u — motor stop'un
                           NEREDEN geldiğini değil NE KADAR olduğunu ister)
      roundtrip_cost_pct — gidiş-dönüş maliyet (YÜZDE-NOKTA; canary_brain
                           .roundtrip_cost_pct tek kaynak: komisyon +
                           slippage + beklenen funding)
      cost_source        — maliyet oranı kaynağı etiketi (Aşama 5.2 hizası)
      equity             — doğrulanmış hesap equity'si (cross wallet+uPnL)
      equity_age_ms      — equity REST alımının yaşı (None = bilinmiyor →
                           STALE, fail-closed)
      params             — DynamicSizingParams (operatör onaylı)
      confidence         — kanıt gücü [0,1] (None → kesinti YOK + uyarı;
                           ASLA > 1 çarpan ÜRETİLMEZ — STRATEGY_NO_GO)
      held_positions     — [{symbol, corr|None, risk_usdt, comm_status}]
                           açık pozisyon başına: adayla korelasyon (None =
                           konservatif 1.0), close-out net riski (position_
                           net_loss + tahmini çıkış komisyonu), entry
                           komisyonu kaynak etiketi (5.2)
      available_balance  — borsa availableBalance (None → marjin tavanı
                           doğrulanamıyor → RET; AccountGate ile hizalı)
      brackets           — aday sembolin parse edilmiş leverage bracket'ları
      filters            — {stepSize, minQty, minNotional, quantityPrecision}
      notional_hard_cap  — sembol notional hard cap (guardrail; varsayılan
                           MAX_POSITION_NOTIONAL — operatör politikası)
      risk_hard_cap      — pozisyon başı TOPLAM net risk hard cap (USDT).
                           AŞAMA 5.4: koruma stop'u (canary_stop_risk)
                           pozisyonun stop_risk_usdt'sini BÜTÇE olarak
                           kullanır ve bu değer MAX_POSITION_NET_LOSS'U
                           AŞAMAZ — sizing bu tavana uyarsa teorik risk =
                           fiili koruma riski (tek sözleşme). risk_final
                           bu cap'i ASLA aşamaz (guardrail, hedef DEĞİL).
      wallet_eff         — likidasyon modeli cross cüzdanı (None → equity)

    Dönüş: {ok, reasons, warnings, notional, qty, qty_str, audit} —
    audit tam ayrıştırmayı taşır (bütçe → kesintiler → tavanlar → filtre).
    """
    warnings: List[str] = []
    capped_by: List[str] = []
    audit: dict = {"kind": "DYNAMIC_SIZING", "symbol": symbol,
                   "direction": direction, "price": price,
                   "cost_source": cost_source}

    # ---- 0) parametreler (operatör onayı — eksik/geçersiz → RET) --------
    param_reasons = validate_params(params)
    if param_reasons:
        return _out(False, param_reasons, warnings, audit)

    # ---- 1) girdi doğrulaması (NaN/±inf/boyut — Aşama 5.1 sözleşmesi) ---
    if not _finite_pos(price):
        return _out(False, [f"DS_INVALID_INPUT:price={price!r}"], warnings,
                    audit)
    if direction not in (1, -1) or isinstance(direction, bool):
        return _out(False, [f"DS_INVALID_INPUT:direction={direction!r}"],
                    warnings, audit)

    # ---- 2) equity: doğrulanmış + taze (stale → RET) ---------------------
    if equity is None:
        return _out(False, [DS_EQUITY_UNAVAILABLE], warnings, audit)
    if not _finite_pos(equity):
        return _out(False, [f"{DS_EQUITY_INVALID}:equity={equity!r}"],
                    warnings, audit)
    if equity_age_ms is None:
        return _out(False, [f"{DS_EQUITY_STALE}:alım zamanı bilinmiyor"],
                    warnings, audit)
    if equity_age_ms > params.equity_max_age_ms:
        return _out(False, [f"{DS_EQUITY_STALE}:{equity_age_ms}ms > {params.equity_max_age_ms}ms"], warnings, audit)
    audit["equity"] = equity
    audit["equity_age_ms"] = equity_age_ms

    # ---- 3) stop + maliyet (birim başına risk) ---------------------------
    if stop_pct is None:
        return _out(False, [DS_STOP_UNAVAILABLE], warnings, audit)
    if not _finite_pos(stop_pct):
        return _out(False, [f"{DS_STOP_INVALID}:stop_pct={stop_pct!r}"],
                    warnings, audit)
    if roundtrip_cost_pct is None or not _finite_pos(roundtrip_cost_pct):
        return _out(False, [DS_COSTS_UNAVAILABLE], warnings, audit)
    if stop_pct <= roundtrip_cost_pct:
        # maliyetten dar stop = mekanik zarar (canary_brain_sizing sözleşmesi)
        return _out(False, [f"{DS_STOP_BELOW_COSTS}:stop={stop_pct:.3f}%<=maliyet={roundtrip_cost_pct:.3f}%"],
                    warnings, audit)
    stop_frac = stop_pct / 100.0
    cost_frac = roundtrip_cost_pct / 100.0
    # birim başına risk = stop + maliyet (komisyon+slippage+funding TEK KEZ)
    per_unit_risk_frac = stop_frac + cost_frac
    audit["stop_pct"] = stop_pct
    audit["roundtrip_cost_pct"] = roundtrip_cost_pct
    audit["per_unit_risk_pct"] = per_unit_risk_frac * 100.0

    # ---- 4) kanıt gücü kesintisi (yalnız AŞAĞI — ASLA yukarı) ------------
    if confidence is None:
        warnings.append("confidence verilmedi — kalite kesintisi uygulanmadı "
                        "(operatör risk oranı sınırı geçerli)")
        conf_scale = 1.0
    else:
        if not _finite_pos(confidence) and confidence != 0.0:
            return _out(False, [f"DS_INVALID_INPUT:confidence={confidence!r}"], warnings, audit)
        conf_scale = max(0.0, min(1.0, float(confidence)))
        audit["confidence"] = conf_scale

    # ---- 5) portföy risk bütçesi (kalan) ---------------------------------
    held = list(held_positions or [])
    held_risk_total = 0.0
    corr_weighted = 0.0
    for h in held:
        r = h.get("risk_usdt")
        if r is None or not math.isfinite(float(r)) or float(r) < 0:
            return _out(False, [f"{DS_HELD_RISK_UNAVAILABLE}:{h.get('symbol')} risk={r!r}"],
                        warnings, audit)
        r = float(r)
        held_risk_total += r
        corr = h.get("corr")
        if corr is None:
            corr = 1.0            # hesaplanamadı → konservatif
            warnings.append(f"{h.get('symbol')}: korelasyon hesaplanamadı — "
                            "1.0 sayıldı (konservatif)")
        else:
            corr = abs(float(corr))
            if not math.isfinite(corr):
                return _out(False, [f"DS_INVALID_INPUT:corr={h.get('corr')!r}"],
                            warnings, audit)
        corr_weighted += corr * r
        # Aşama 5.2 hizası: UNKNOWN/ESTIMATED komisyon doğrulanmış gibi
        # değerlendirilMEZ — etiket denetime taşınır, değer muhafazakârdır
        cs = h.get("comm_status") or "UNKNOWN"
        if cs != "CONFIRMED":
            warnings.append(f"{h.get('symbol')}: held entry_comm_status={cs} — komisyon tahmin/etiketli (doğrulanmış "
                            "gibi DEĞİL)")
    portfolio_budget = equity * params.portfolio_risk_fraction
    portfolio_remaining = portfolio_budget - held_risk_total
    audit["portfolio_budget"] = portfolio_budget
    audit["held_risk_total"] = held_risk_total
    audit["portfolio_remaining"] = portfolio_remaining
    if portfolio_remaining <= 0:
        return _out(False, [f"{DS_NO_PORTFOLIO_BUDGET}:kalan={portfolio_remaining:.4f} (tüketilen={held_risk_total:.4f})"],
                    warnings, audit)

    # ---- 6) risk bütçesi → kesintiler → nihai risk ------------------------
    risk_budget = equity * params.risk_fraction_per_trade
    audit["risk_budget_gross"] = risk_budget
    risk_scaled = risk_budget * conf_scale
    audit["risk_after_confidence"] = risk_scaled
    # korelasyon harcırahı: açık pozisyon riskiyle örtüşen aday bütçesi
    # kısılır (1/(1 + Σ|corr|×risk/portföy bütçesi) — SizingBrain formülü)
    portfolio_factor = 1.0 / (1.0 + corr_weighted / portfolio_budget)
    audit["portfolio_factor"] = portfolio_factor
    # AŞAMA 5.4: risk_hard_cap — pozisyon başı net risk, koruma stop'unun
    # icra edebileceği MAX_POSITION_NET_LOSS sözleşmesini AŞAMAZ. Aşsaydı
    # teorik sizing riski ile fiili koruma stop'u tutarsız kalırdı (stop
    # teoriyi karşılayamazdı). Bu mevcut operatör hard limitidir (icat değil).
    if not _finite_pos(risk_hard_cap) or float(risk_hard_cap) <= 0:
        return _out(False, [f"DS_INVALID_INPUT:risk_hard_cap={risk_hard_cap!r}"],
                    warnings, audit)
    audit["risk_hard_cap"] = float(risk_hard_cap)
    risk_final = min(risk_scaled, portfolio_remaining,
                     float(risk_hard_cap)) * portfolio_factor
    audit["risk_final"] = risk_final
    if risk_final <= 0:
        return _out(False, [DS_ZERO_SIZE + ":risk_final<=0"], warnings, audit)

    # ---- 7) sembol yoğunlaşması (kalite politikası paritesi) --------------
    if any(h.get("symbol") == symbol for h in held):
        return _out(False, [f"{DS_SYMBOL_CONCENTRATION}:{symbol} pozisyonu zaten açık — aynı sembolde ikinci pozisyon YOK"],
                    warnings, audit)

    # ---- 8) notional = risk / birim başına risk (hedef DEĞİL — türev) -----
    notional = risk_final / per_unit_risk_frac
    audit["notional_uncapped"] = notional

    # ---- 9) tavanlar (guardrail) ------------------------------------------
    # 9a) sembol notional hard cap — güvenlik üst sınırı
    if notional > notional_hard_cap:
        notional = float(notional_hard_cap)
        capped_by.append(f"POLICY_NOTIONAL_CAP:{notional_hard_cap}")
    # 9b) marjin yeterliliği: bracket IM ≤ availableBalance (kaldıraç riski
    # BÜYÜTMEZ — yalnız IM hesabına girer). Bakiye bilinmiyorsa RET
    # (AccountGate ile hizalı — SizingBrain'in 'UNVERIFIED uyarı'sından
    # DAHA KATI bilinçli seçim: canlı equity-risk modunda marjin kanıtsız
    # geçmez).
    if available_balance is None:
        return _out(False, [DS_MARGIN_UNVERIFIED + ":availableBalance yok"],
                    warnings, audit, capped_by)
    if not _finite_pos(available_balance):
        return _out(False, [f"DS_INVALID_INPUT:available_balance={available_balance!r}"], warnings, audit,
                    capped_by)
    audit["available_balance"] = available_balance
    if brackets:
        br = None
        for b in brackets:
            if b["floor"] <= notional < b["cap"]:
                br = b
                break
        if br is None:
            return _out(False, [f"DS_MARGIN_UNVERIFIED:notional {notional:.2f} bracket dışı"], warnings,
                        audit, capped_by)
        max_lev = max(1, br.get("max_leverage") or 1)
        im = notional / max_lev
        audit["candidate_im"] = im
        if im > available_balance:
            notional = available_balance * max_lev
            if notional > notional_hard_cap:
                notional = float(notional_hard_cap)
            capped_by.append(f"AVAILABLE_BALANCE_CAP:im={im:.4f}>avail={available_balance:.4f}")
            audit["candidate_im"] = notional / max_lev
    else:
        return _out(False, [DS_MARGIN_UNVERIFIED + ":bracket verisi yok"],
                    warnings, audit, capped_by)
    if notional <= 0:
        return _out(False, [DS_ZERO_SIZE + ":tavan sonrası notional<=0"],
                    warnings, audit, capped_by)

    # ---- 10) likidasyon mesafesi (stop likidasyonun doğru tarafında +
    # yeterince uzakta olmalı — oran operatör parametresi) ------------------
    qty0 = notional / price
    wallet = wallet_eff if wallet_eff is not None else equity
    liq_px = liquidation_price(direction, qty0, price, wallet, brackets)
    if liq_px is None or not _finite_pos(liq_px):
        # liquidation_price None ⇔ (qty>0 + bracket geçerli iken) çözüm
        # adayının işareti negatif ⇔ pozisyon HİÇBİR pozitif fiyatta
        # likide EDİLEMEZ (cross cüzdan notional'ı aşıyor). Likidasyon
        # kapısı için bu EN GÜVENLİ durumdur — stop her zaman likidasyondan
        # önce çalışır → mesafe kontrolü GEÇER (audit notuyla görünür;
        # 'doğrulanamadı' REDDİ ile KARIŞTIRILMAZ — üretim cross cüzdanı
        # ~3.5k USDT iken ≤100 USDT notional bu durumdadır).
        audit["liquidation_px"] = None
        audit["liquidation_note"] = (
            "UN_LIQUIDATABLE:notional<=cross_cuzdan — pozitif fiyatta "
            "likidasyon imkansiz (guvenli durum, mesafe kontrolu gecti)")
    else:
        liq_dist_pct = abs(liq_px - price) / price * 100.0
        audit["liquidation_px"] = liq_px
        audit["liquidation_distance_pct"] = liq_dist_pct
        if liq_dist_pct < stop_pct * params.min_liquidation_stop_ratio:
            return _out(False, [f"{DS_LIQUIDATION_TOO_CLOSE}:likidasyon mesafesi {liq_dist_pct:.3f}% < stop {stop_pct:.3f}% × {params.min_liquidation_stop_ratio}"],
                        warnings, audit, capped_by)

    # ---- 11) Binance filtreleri (step/minQty/minNotional) -----------------
    if not filters:
        return _out(False, [DS_FILTERS_UNAVAILABLE], warnings, audit,
                    capped_by)
    try:
        step = float(filters["stepSize"])
        min_qty = float(filters["minQty"])
        min_notional = float(filters.get("minNotional") or 0)
        prec = int(filters.get("quantityPrecision", 8))
    except (KeyError, TypeError, ValueError):
        return _out(False, [DS_FILTERS_UNAVAILABLE + ":bozuk filtre"],
                    warnings, audit, capped_by)
    if not _finite_pos(step):
        return _out(False, [DS_FILTERS_UNAVAILABLE + ":stepSize geçersiz"],
                    warnings, audit, capped_by)
    # float-gürültü tamponu: 0.7/0.001 = 699.999… floor'u 699 üretirdi —
    # step sınırındaki ikili-temsil hatası adayı HAKSIZ küçültmesin
    # (epsilon bir step'in milyarda biri — gerçek filtre sınırı etkilemez)
    qty = math.floor((notional / price) / step + 1e-9) * step
    qty = round(qty, 12)
    if qty <= 0 or qty < min_qty:
        return _out(False, [f"{DS_FILTER_MIN_QTY}:minQty={min_qty} > hesaplanan {qty}"], warnings, audit, capped_by)
    actual = qty * price
    if actual < min_notional:
        return _out(False, [f"{DS_FILTER_MIN_NOTIONAL}:minNotional={min_notional} > {actual:.4f}"], warnings,
                    audit, capped_by)
    if actual > notional_hard_cap + 1e-9:
        return _out(False, [f"DS_NOTIONAL_CAP:yuvarlama sonrası {actual:.2f} > {notional_hard_cap}"], warnings, audit,
                    capped_by)

    # ---- 12) etkin risk (nihai notional ile — tek kez) ---------------------
    effective_risk = actual * per_unit_risk_frac
    audit["notional_final"] = actual
    audit["qty"] = qty
    audit["effective_risk_usdt"] = effective_risk
    audit["capped_by"] = list(capped_by)
    audit["comm_status_held"] = [h.get("comm_status") or "UNKNOWN"
                                 for h in held]
    return _out(True, [], warnings, audit, capped_by,
                notional=actual, qty=qty, qty_str=f"{qty:.{prec}f}",
                effective_risk_usdt=effective_risk)


def _out(ok, reasons, warnings, audit, capped_by=None, **extra) -> dict:
    d = {"ok": ok, "reasons": list(reasons), "warnings": list(warnings),
         "capped_by": list(capped_by or []), "audit": audit}
    d.update(extra)
    return d
