"""canary_tf_gate.py — BEŞLİ (5m+15m+1h+4h+1d) ORTAK YÖN KURALI.

GÖREV 2026-12-10 (tam denetim Aşama 5, talimat 8317708 §5) — üçlü
(15m+1h+4h) kapı. P0 ULTRA 2026-12-14 (operatör Cumali, BÖLÜM B) —
kural BEŞ zaman dilimine genişletildi:

  5 dakika, 15 dakika, 1 saat, 4 saat ve 1 GÜN zaman dilimlerinin
  TAMAMASI aynı coin için aynı karar döngüsünde aynı yönü açıkça
  söylemeden hiçbir coin yeni işleme alınmayacak. Bu şart ZORUNLUDUR.

Sözleşme (talimat §5.1-5.5 + P0 ULTRA B2):
  - Geçerli LONG: 5m=15m=1h=4h=1d=LONG (beşi geçerli, güncel, yeterli
    kalitede). Geçerli SHORT: beşi SHORT.
  - Uyuşmazlık/NEUTRAL/NO_SIGNAL/INVALID → kesin RET. 4/5 ÇOĞUNLUK DA
    DAHİL HİÇBİR KISMİ ÇOĞUNLUK KULLANILMAZ — bu modülde çoğunluk kodu
    YAPISAL OLARAK YOKTUR: `ok` yalnız tam-uyum koşuluyla üretilir;
    kısmi uyumdan yön türeten HİÇBİR dal bulunmaz. Puan yüksekliği yön
    uyuşmazlığını GEÇERSİZ KILAMAZ (kalite yalnız tam uyum ÜZERİNDE
    eşik olarak değerlendirilir).
  - Beş TF aynı `decision_cycle_id` ve aynı `decision_cutoff` üzerinden
    değerlendirilir. Her TF kendi en son TAMAMLANMIŞ mumunu kullanır
    (kapanış timestamp'lerinin aynı olması şart değil); 1d için en son
    TAMAMLANMIŞ UTC günlük mum esastır (P0 ULTRA B3).
  - Ret koşulları: kapanmamış mum, veri eksikliği, kline sırası
    bozukluğu/gap, stale veri, hesaplama (indikatör/strateji) hatası,
    döngüler arası taşıma, farklı döngülerden birleştirme, cutoff
    SONRASI kapanan mum (look-ahead).
  - Nihai karar etiketi: FIVE_TF_UNANIMOUS_PASS / FIVE_TF_UNANIMOUS_BLOCK
    (P0 ULTRA B4); makine okunur reason kodları aşağıdaki TF_* ailesi.

Saf fonksiyonlar — ağ/durum YOK; entegrasyon (try_entry/_final_entry_gate)
canary_live.py'dedir. Her ret ZENGİN neden listesiyle döner (operatör tek
görünümde tüm engelleri görür — bilgi gizleme yok). Karar kaydı denetim
için tam TF kanıtı taşır (talimat §5.5).
"""
import math

# ---- zaman dilimleri ---------------------------------------------------------
TF_5M = "5m"
TF_15M = "15m"
TF_1H = "1h"
TF_4H = "4h"
TF_1D = "1d"
TF_INTERVALS = (TF_5M, TF_15M, TF_1H, TF_4H, TF_1D)

INTERVAL_MS = {
    TF_5M: 5 * 60 * 1000,
    TF_15M: 15 * 60 * 1000,
    TF_1H: 60 * 60 * 1000,
    TF_4H: 4 * 60 * 60 * 1000,
    TF_1D: 24 * 60 * 60 * 1000,
}

# Bir TF'nin sinyali ancak kendi aralığının bu katı kadar YAŞINCA stale
# sayılır (15m → 30 dk, 1h → 2 sa, 4h → 8 sa). Her TF kendi son TAMAMLANMIŞ
# mumunu kullanır; mum kapanışından bu katı zaman geçtiyse veri güncel
# DEĞİLDİR (talimat §5.4 "stale veri → elenir").
TF_STALE_FACTOR = 2

# Karar döngüsünün (strategy_tick ~300 sn) izin verilen maksimum yaşı: cutoff
# ile şimdiki zaman arasındaki fark bunu aşarsa kanıt TAŞINMIŞ (eski döngü
# sinyali) sayılır → ret (talimat §5.4 "döngüler arası taşıma → elenir").
DEFAULT_MAX_CYCLE_AGE_MS = 600_000

TF_DIRECTION_LONG = 1
TF_DIRECTION_SHORT = -1

# ---- entegrasyon modları (canary_live) ---------------------------------------
# REQUIRED: beşli yön kanıtı OLMADAN ENTRY emri fiziksel olarak ÇIKMAZ
# (LiveCanary varsayılanı — üretim kurulumu bu modla çalışır; kapatma
# bayrağı YOKTUR: talimat §5.5 "bypass edemez").
# OFF: YALNIZ test fabrikası (make_canary) — eski suit senaryoları.
TF_GATE_REQUIRED = "REQUIRED"
TF_GATE_OFF = "OFF"

# NİHAİ gönderim kapısında (_entry_submission_guard) beşli-yön jetonunun
# tazelik penceresi: jeton try_entry kritik bölümünde yazılır, gönderim
# anından itibaren bu pencere içinde geçerlidir (yarış kapılı; sembol+yön
# kapsamlı — başka sembol/yön için kullanılamaz).
TF_GATE_TOKEN_TTL_MS = 120_000


def tf_gate_token_key(symbol):
    """NİHAİ kapı jetonunun live_state anahtarı."""
    return f"tfgate:{symbol}"


# ---- NİHAİ kapı jetonu v2 (kalan-işler talimatı §4.5) -------------------------
# v1 (yön|döngü|zaman) jetonunun KANITLANMIŞ açıkları:
#   - guard decision_cycle_id parçasını KARŞILAŞTIRMIYORDU (yalnız yön+TTL)
#   - jeton TEK KULLANIM DEĞİLDİ — aynı jetonla TTL içinde ikinci ENTRY
#     POST fiziksel olarak mümkündü
#   - jeton intent/client id kapsamına bağlı DEĞİLDİ — başka bir kod
#     yolu kalıntı jetonla POST çıkarabilirdi
# v2 sözleşmesi: jeton SEMBOL (depolama anahtarı) + YÖN + KARAR DÖNGÜSÜ
# kimliği + decision_cutoff + MINT ANI + ENTRY İNTENT client id'ye bağlı;
# guard TÜMÜNÜ doğrular ve jetonu KOŞULLU SILME (compare-and-delete) ile
# ATOMİK olarak tüketir — aynı jetonla ikinci POST mümkün DEĞİLDİR.
# Biçim: "v2|{yön}|{döngü}|{cutoff_ms}|{mint_ms}|{client_id}"
TF_GATE_TOKEN_VERSION = "v2"


def make_tf_gate_token_value(direction, decision_cycle_id, decision_cutoff,
                             minted_ms, client_id):
    """v2 jeton değeri üretir (yalnız try_entry kritik bölümü çağırır).

    Bütün alanlar ZORUNLU: döngü kimliği/intent bağı olmayan jeton
    üretilemez (fail-closed)."""
    if not decision_cycle_id:
        raise ValueError("tf-gate jetonu: decision_cycle_id ZORUNLU")
    if not client_id:
        raise ValueError("tf-gate jetonu: ENTRY intent client id ZORUNLU")
    if not _finite(decision_cutoff) or not _finite(minted_ms):
        raise ValueError("tf-gate jetonu: cutoff/mint ts sayısal olmalı")
    if direction not in (TF_DIRECTION_LONG, TF_DIRECTION_SHORT):
        raise ValueError(f"tf-gate jetonu: geçersiz yön {direction!r}")
    return (f"{TF_GATE_TOKEN_VERSION}|{int(direction)}|"
            f"{decision_cycle_id}|{int(decision_cutoff)}|{int(minted_ms)}|"
            f"{client_id}")


def parse_tf_gate_token(value):
    """v2 jetonunu KATI biçimde çözümler; hertsiz bozuklukta None.

    Eski v1 biçimi (3 alan) bilinçli olarak RED edilir — karşılama
    yapılmaz (yükseltme anında eski jeton geçersizdir)."""
    if not value or not isinstance(value, str):
        return None
    parts = value.split("|")
    if len(parts) != 6 or parts[0] != TF_GATE_TOKEN_VERSION:
        return None
    try:
        direction = int(parts[1])
        cutoff = int(parts[3])
        minted = int(parts[4])
    except (TypeError, ValueError):
        return None
    cycle = parts[2]
    client_id = parts[5]
    if not cycle or not client_id:
        return None
    return {"direction": direction, "decision_cycle_id": cycle,
            "decision_cutoff": cutoff, "minted_ms": minted,
            "client_id": client_id}


# guard'ın döngü çapraz kontrolü için live_state anahtarı: strategy_tick
# her döngüde ve try_entry jeton basarken günceller; guard jetonun
# döngüsünün AKTİF döngüyle eşleşmesini ister (eski döngünün jetonu yeni
# döngüye TAŞINAMAZ).
TF_GATE_CURRENT_CYCLE_KEY = "decision_cycle_current"


def tf_gate_token_verdict(tok_value, *, direction, client_order_id, now_ms,
                          current_cycle_id,
                          ttl_ms=TF_GATE_TOKEN_TTL_MS,
                          max_cycle_age_ms=DEFAULT_MAX_CYCLE_AGE_MS):
    """v2 jetonunun NİHAİ kapı doğrulaması — (ok, neden) döner.

    Zorunlu kontroller (hepsi ayrı ret nedeni):
      1. biçim: katı v2 çözümleme (v1/bozuk → ret)
      2. yön: jeton yönü gönderilen emir yönüyle birebir
      3. intent: jeton client id'si gönderilen emrin client id'siyle
         birebir (farklı/eksik intent → ret — jeton başka amaçla
         KULLANILAMAZ)
      4. döngü: jeton döngüsü AKTİF döngüyle birebir (eksik aktif döngü
         bilgisi de ret — fail-closed)
      5. cutoff: gelecek cutoff ret; kanıt yaşı max_cycle_age aşarsa ret
      6. mint: gelecek timestamp ret; TTL aşımı ret
    NOT: tüketim (tek kullanım) bu fonksiyonun DEĞİL, çağıranın atomik
    compare-and-delete'idir (canary_live._consume_tf_gate_token)."""
    tok = parse_tf_gate_token(tok_value)
    if tok is None:
        return False, "jeton biçimi geçersiz (v2 değil/bozuk)"
    if tok["direction"] != direction:
        return False, (f"jeton yönü {direction_name(tok['direction'])} ≠ "
                       f"emir yönü {direction_name(direction)}")
    if not client_order_id or tok["client_id"] != client_order_id:
        return False, (f"jeton intent kapsamı uyuşmuyor "
                       f"({tok['client_id']!r} ≠ {client_order_id!r})")
    if not current_cycle_id:
        return False, "aktif karar döngüsü bilinmiyor (fail-closed)"
    if tok["decision_cycle_id"] != current_cycle_id:
        return False, (f"jeton döngüsü {tok['decision_cycle_id']!r} ≠ aktif "
                       f"döngü {current_cycle_id!r} — eski döngü kanıtı "
                       "taşınamaz")
    if not _finite(now_ms):
        return False, "now sayısal değil"
    if tok["decision_cutoff"] > now_ms:
        return False, (f"jeton cutoff'u gelecekte "
                       f"({tok['decision_cutoff']} > {now_ms})")
    if now_ms - tok["decision_cutoff"] > max_cycle_age_ms:
        return False, (f"jeton kanıtı {now_ms - tok['decision_cutoff']} ms "
                       f"yaşlı (izin {max_cycle_age_ms})")
    if tok["minted_ms"] > now_ms:
        return False, (f"jeton mint ts gelecekte ({tok['minted_ms']} > "
                       f"{now_ms})")
    if now_ms - tok["minted_ms"] > ttl_ms:
        return False, (f"jeton TTL aşımı ({now_ms - tok['minted_ms']} ms > "
                       f"{ttl_ms})")
    return True, ""


# ---- ret neden önekleri (TFG_ = TF gate) -------------------------------------
TFG_MISSING_TF = "eksik_tf"
TFG_CYCLE_MISMATCH = "dongu_uyusmazligi"
TFG_CUTOFF_MISMATCH = "cutoff_uyusmazligi"
TFG_STALE_CYCLE = "eski_dongu_tasimasi"
TFG_FUTURE_CUTOFF = "cutoff_gelecekte"
TFG_SIGNAL_ERROR = "sinyal_hatasi"
TFG_NEUTRAL = "notr_sinyal"
TFG_INVALID_DIRECTION = "gecersiz_yon"
TFG_UNCLOSED_BAR = "kapanmamis_mum"
TFG_STALE_BAR = "stale_veri"
TFG_MALFORMED_BAR = "bozuk_mum"
TFG_GAP = "mum_gapi"
TFG_LOOKAHEAD = "lookahead_mum"
TFG_DIRECTION_MISMATCH = "yon_uyusmazligi"
TFG_QUALITY_BELOW_MIN = "kalite_esik_alti"

# ---- makine okunur nihai reason kodları (P0 ULTRA 2026-12-14 B4) --------------
# Nihai karar etiketleri + TF_* kod ailesi: ENTRY kaydındaki tf_gate bloğu
# `verdict` + `reason_codes` alanlarını taşır. Kodlar TFG_* insan-dizesi
# nedenlerinden TÜRETİLİR — ayrı bir karar yolu DEĞİLDİR (kapı mantığı
# değişmez; yalnız denetim etiketlenir).
FIVE_TF_UNANIMOUS_PASS = "FIVE_TF_UNANIMOUS_PASS"
FIVE_TF_UNANIMOUS_BLOCK = "FIVE_TF_UNANIMOUS_BLOCK"
TF_CONFLICT_CODE = {tf: f"TF_{tf.upper()}_CONFLICT" for tf in TF_INTERVALS}
TF_NEUTRAL_CODE = "TF_NEUTRAL"
TF_DATA_INSUFFICIENT_CODE = "TF_DATA_INSUFFICIENT"
TF_STALE_CODE = "TF_STALE"
TF_WARMUP_INCOMPLETE_CODE = "TF_WARMUP_INCOMPLETE"
TF_CANDLE_NOT_CLOSED_CODE = "TF_CANDLE_NOT_CLOSED"
TF_VERSION_MISMATCH_CODE = "TF_VERSION_MISMATCH"

# TFG öneki → makine kodu eşlemesi (B4 sözleşmesi; çift yönlü belge):
#   yön uyumsuzluğu          → TF_{5M|15M|1H|4H|1D}_CONFLICT (TF'ye özgü)
#   notr_sinyal              → TF_NEUTRAL
#   eksik_tf/sinyal_hatasi/
#   bozuk_mum/mum_gapi       → TF_DATA_INSUFFICIENT
#   stale_veri/eski_dongu    → TF_STALE
#   kapanmamis_mum/
#   lookahead_mum            → TF_CANDLE_NOT_CLOSED
#   dongu/cutoff uyuşmazlığı → TF_VERSION_MISMATCH (kanıt provenansı)
# Sağlayıcı katmanı hatası (canary_live TF_GATE_PROVIDER_ERROR) ayrıca
# TF_WARMUP_INCOMPLETE üretebilir (error metni 'yetersiz bar' içeriyorsa).
TFG_TO_REASON_CODE = {
    TFG_MISSING_TF: TF_DATA_INSUFFICIENT_CODE,
    TFG_CYCLE_MISMATCH: TF_VERSION_MISMATCH_CODE,
    TFG_CUTOFF_MISMATCH: TF_VERSION_MISMATCH_CODE,
    TFG_STALE_CYCLE: TF_STALE_CODE,
    TFG_FUTURE_CUTOFF: TF_VERSION_MISMATCH_CODE,
    TFG_SIGNAL_ERROR: TF_DATA_INSUFFICIENT_CODE,
    TFG_NEUTRAL: TF_NEUTRAL_CODE,
    TFG_UNCLOSED_BAR: TF_CANDLE_NOT_CLOSED_CODE,
    TFG_STALE_BAR: TF_STALE_CODE,
    TFG_MALFORMED_BAR: TF_DATA_INSUFFICIENT_CODE,
    TFG_GAP: TF_DATA_INSUFFICIENT_CODE,
    TFG_LOOKAHEAD: TF_CANDLE_NOT_CLOSED_CODE,
    TFG_DIRECTION_MISMATCH: None,      # TF'ye özgü: TF_CONFLICT_CODE[tf]
    TFG_QUALITY_BELOW_MIN: None,       # kalite eşiği ayrı sözleşme (Aşama 6)
}


def provider_error_reason_code(error_text):
    """Sağlayıcı katmanı hata metninden makine kodu (fail-closed RET yolu).

    'yetersiz bar' → TF_WARMUP_INCOMPLETE; 'stale' → TF_STALE;
    'kapanmamış' → TF_CANDLE_NOT_CLOSED; diğerleri → TF_DATA_INSUFFICIENT.
    """
    t = str(error_text or "")
    if "yetersiz bar" in t:
        return TF_WARMUP_INCOMPLETE_CODE
    if "stale" in t:
        return TF_STALE_CODE
    if "kapanmamış" in t or "kapanmamis" in t:
        return TF_CANDLE_NOT_CLOSED_CODE
    return TF_DATA_INSUFFICIENT_CODE



def _finite(v) -> bool:
    """Sonlu gerçek sayı (bool hariç)."""
    return (isinstance(v, (int, float)) and not isinstance(v, bool)
            and math.isfinite(float(v)))


def _valid_direction(v) -> bool:
    return v in (TF_DIRECTION_LONG, TF_DIRECTION_SHORT)


def direction_name(direction) -> str:
    """+1 → 'LONG', −1 → 'SHORT' (kayıt/denetim etiketi)."""
    return {TF_DIRECTION_LONG: "LONG", TF_DIRECTION_SHORT: "SHORT"}.get(
        direction, f"YÖN({direction})")


def make_tf_evidence(tf, direction, bar_open_ts, bar_close_ts,
                     quality=None, signal_ts=None, error=None,
                     series_continuous=None, decision_cycle_id=None,
                     decision_cutoff=None):
    """TF kanıt kaydı üretir (test/sağlayıcı tarafı için yardımcı).

    series_continuous: sağlayıcının kline SERİSİ süreklilik kanıtı —
    ardışık mumlarda close→open zinciri ve tekdüze artan timestamp
    doğrulanmışsa True. None/False → kanıt YOK → fail-closed ret
    (TFG_GAP). Kanıtsız süreklilik KABUL EDİLMEZ.

    decision_cycle_id/decision_cutoff: kanıtın TOPLANDIĞI karar döngüsü
    damgası — taşıyorsa değerlendirme döngüsüyle birebir eşleşmek
    zorundadır (farklı döngüden sinyal RED, §5.4).
    """
    return {
        "tf": tf,
        "direction": direction,
        "bar_open_ts": bar_open_ts,
        "bar_close_ts": bar_close_ts,
        "quality": quality,
        "signal_ts": signal_ts,
        "error": error,
        "series_continuous": series_continuous,
        "decision_cycle_id": decision_cycle_id,
        "decision_cutoff": decision_cutoff,
    }


def evaluate_unanimous_direction(evidence_by_tf, symbol, direction, now_ms,
                                 decision_cycle_id, decision_cutoff,
                                 max_cycle_age_ms=DEFAULT_MAX_CYCLE_AGE_MS,
                                 min_quality_by_tf=None):
    """Beşli (5m+15m+1h+4h+1d) ortak yön değerlendirmesi — TEK saf karar
    noktası. (Tarihsel adı: evaluate_triple_direction — üçlü dönemden
    beri yaşayan alias aşağıda.)

    Girdiler:
      evidence_by_tf: {"5m": kanıt, "15m": kanıt, "1h": kanıt,
        "4h": kanıt, "1d": kanıt} — her kanıt make_tf_evidence şemasında
        (sağlayıcı üretir); kanıt kendi `decision_cycle_id`/
        `decision_cutoff` damgasını TAŞIYABİLİR (taşıyorsa karar döngüsüyle
        birebir eşleşmek zorundadır — farklı döngüden gelen sinyal RED,
        §5.4 "farklı decision_cycle_id").
      direction: istenen yön (+1/−1) — try_entry'nin aday yönü.
      decision_cycle_id / decision_cutoff: bu karar döngüsünün kimliği ve
        kanıt toplama anı (cutoff). Beş TF kanıtı bu ikisi üzerinden
        değerlendirilir.

    Çıktı (dict):
      ok: True YALNIZCA beşi de geçerli+güncel+kalite-eşiği-üstü ve beşi de
          istenen yöne eşitken. 4/5 dahil HİÇBİR kısmi çoğunluk YOKTUR.
      verdict: FIVE_TF_UNANIMOUS_PASS / FIVE_TF_UNANIMOUS_BLOCK (P0 ULTRA
          B4 nihai karar etiketi — DB kaydı ve process exit aynı kararı
          yansıtır).
      reasons: ret nedenleri (operatör görünümü; boş liste ↔ ok).
      reason_codes: makine okunur TF_* kodları (B4; TFG_TO_REASON_CODE
          eşlemesinden türetilir — ayrı karar yolu DEĞİLDİR).
      audit: denetim kaydı (talimat §5.5 kanıt zinciri — ENTRY kaydına
          aynen yazılır): symbol, yön, döngü kimliği, cutoff, TF başına
          sinyal/mum/kalite anlık görüntüsü.
    """
    reasons = []
    reason_codes = []
    audit = {
        "symbol": symbol,
        "requested_direction": direction,
        "decision_cycle_id": decision_cycle_id,
        "decision_cutoff": decision_cutoff,
        "tf": {},
    }

    def _add(tfg, text, tf=None):
        """İnsan nedeni + makine kodunu birlikte kaydet (tek kaynak)."""
        reasons.append(text)
        if tfg == TFG_DIRECTION_MISMATCH and tf is not None:
            reason_codes.append(TF_CONFLICT_CODE[tf])
        else:
            code = TFG_TO_REASON_CODE.get(tfg)
            if code is not None:
                reason_codes.append(code)

    def _ret():
        return {"ok": False, "verdict": FIVE_TF_UNANIMOUS_BLOCK,
                "reasons": reasons, "reason_codes": reason_codes,
                "audit": audit}

    if not decision_cycle_id:
        _add(TFG_CYCLE_MISMATCH, f"{TFG_CYCLE_MISMATCH}: karar döngüsü "
             "kimliği yok")
        return _ret()
    if not _finite(decision_cutoff) or not _finite(now_ms):
        _add(TFG_CYCLE_MISMATCH, f"{TFG_CYCLE_MISMATCH}: cutoff/now "
             "sayısal değil")
        return _ret()
    if decision_cutoff > now_ms:
        _add(TFG_FUTURE_CUTOFF,
             f"{TFG_FUTURE_CUTOFF}: cutoff ({decision_cutoff}) şimdiki "
             f"zamandan sonra — karar kanıtı gelecekten okunamaz")
        return _ret()
    if now_ms - decision_cutoff > max_cycle_age_ms:
        _add(TFG_STALE_CYCLE,
             f"{TFG_STALE_CYCLE}: kanıt {now_ms - decision_cutoff} ms yaşlı "
             f"(izin: {max_cycle_age_ms}) — döngüler arası taşıma RED")
        return _ret()
    if not _valid_direction(direction):
        reasons.append(f"{TFG_INVALID_DIRECTION}: aday yön geçersiz "
                       f"({direction})")
        return _ret()

    min_q = min_quality_by_tf or {}

    for tf in TF_INTERVALS:
        ev = (evidence_by_tf or {}).get(tf)
        if not isinstance(ev, dict):
            _add(TFG_MISSING_TF, f"{TFG_MISSING_TF}: {tf} sinyali/kıtı YOK")
            continue
        snap = {"direction": ev.get("direction"),
                "bar_open_ts": ev.get("bar_open_ts"),
                "bar_close_ts": ev.get("bar_close_ts"),
                "quality": ev.get("quality"),
                "error": ev.get("error")}
        audit["tf"][tf] = snap
        # kanıt kendi döngü damgasını taşıyorsa BİREBİR eşleşmeli
        ev_cycle = ev.get("decision_cycle_id")
        if ev_cycle is not None and ev_cycle != decision_cycle_id:
            _add(TFG_CYCLE_MISMATCH,
                 f"{TFG_CYCLE_MISMATCH}: {tf} kanıtı farklı karar döngüsünden "
                 f"({ev_cycle} ≠ {decision_cycle_id}) — döngü birleştirme RED")
        ev_cutoff = ev.get("decision_cutoff")
        if ev_cutoff is not None and ev_cutoff != decision_cutoff:
            _add(TFG_CUTOFF_MISMATCH,
                 f"{TFG_CUTOFF_MISMATCH}: {tf} kanıt cutoff'u uyuşmuyor "
                 f"({ev_cutoff} ≠ {decision_cutoff})")
        # hesaplama hatası (indikatör/strateji) → ret
        if ev.get("error"):
            _add(TFG_SIGNAL_ERROR, f"{TFG_SIGNAL_ERROR}: {tf} {ev['error']}")
            continue
        if not _valid_direction(ev.get("direction")):
            # NEUTRAL / NO_SIGNAL / INVALID / eksik — hepsi RET (§5.3)
            _add(TFG_NEUTRAL,
                 f"{TFG_NEUTRAL}: {tf} yönü geçerli değil "
                 f"({ev.get('direction')!r})")
            continue
        # mum bütünlüğü: tamamlanmış + iyi biçimli + güncel
        open_ts, close_ts = ev.get("bar_open_ts"), ev.get("bar_close_ts")
        if not (_finite(open_ts) and _finite(close_ts)):
            _add(TFG_MALFORMED_BAR, f"{TFG_MALFORMED_BAR}: {tf} mum "
                 "timestamp'i sayısal değil")
            continue
        if close_ts > now_ms:
            _add(TFG_UNCLOSED_BAR, f"{TFG_UNCLOSED_BAR}: {tf} mumu "
                 f"kapanmamış (close={close_ts} > now={now_ms})")
            continue
        if close_ts > decision_cutoff:
            _add(TFG_LOOKAHEAD,
                 f"{TFG_LOOKAHEAD}: {tf} mumu cutoff SONRASI kapanmış "
                 f"({close_ts} > {decision_cutoff}) — gelecekteki veri")
            continue
        if open_ts + INTERVAL_MS[tf] != close_ts:
            _add(TFG_MALFORMED_BAR, f"{TFG_MALFORMED_BAR}: {tf} mum süresi "
                 f"bozuk (open+aralık ≠ close)")
            continue
        if now_ms - close_ts > TF_STALE_FACTOR * INTERVAL_MS[tf]:
            _add(TFG_STALE_BAR,
                 f"{TFG_STALE_BAR}: {tf} verisi stale "
                 f"({now_ms - close_ts} ms yaşlı mum)")
            continue
        # kline serisi süreklilik kanıtı (sağlayıcı üretir; kanıtsız → RED)
        if ev.get("series_continuous") is not True:
            _add(TFG_GAP, f"{TFG_GAP}: {tf} kline serisi süreklilik kanıtı "
                 "YOK (gap/sıra bozukluğu ihtimali — fail-closed)")
            continue
        # kalite eşiği (Aşama 5: taban yok; Aşama 6 kalibre edilmiş taban
        # bağlar — puan YÜKSEKLİĞİ yön uyusuzluğunu asla geçersiz kılamaz)
        q = ev.get("quality")
        floor = min_q.get(tf)
        if floor is not None:
            if not _finite(q) or float(q) < float(floor):
                reasons.append(
                    f"{TFG_QUALITY_BELOW_MIN}: {tf} kalite "
                    f"({q}) < taban ({floor})")

    if reasons:
        return _ret()

    # TAM UYUM — tek geçiş yolu (4/5 dahil kısmi çoğunluk YAPISAL OLARAK
    # YOKTUR; beşinin de aday yönle birebir eşleşmesi ŞART)
    for tf in TF_INTERVALS:
        ev_direction = (evidence_by_tf or {}).get(tf, {}).get("direction")
        if ev_direction != direction:
            _add(TFG_DIRECTION_MISMATCH,
                 f"{TFG_DIRECTION_MISMATCH}: {tf}={direction_name(ev_direction)}"
                 f" ≠ aday={direction_name(direction)} — beşli uyum ŞART",
                 tf=tf)
    if reasons:
        return _ret()

    return {"ok": True, "verdict": FIVE_TF_UNANIMOUS_PASS,
            "reasons": [], "reason_codes": [], "audit": audit}


# Tarihsel ad (2026-12-10 üçlü dönem) — geriye dönük uyumluluk için korunur;
# karar noktası YUKARIDAKİ beşli değerlendirmenin kendisidir.
evaluate_triple_direction = evaluate_unanimous_direction


def verdict_block_summary(verdict):
    """Ret özeti (ENTRY_BLOCKED olay metni için — kısa, tek satır)."""
    if not isinstance(verdict, dict):
        return "TF kapısı: değerlendirme YOK"
    if verdict.get("ok"):
        return "TF kapısı: beşli uyum TAM (FIVE_TF_UNANIMOUS_PASS)"
    codes = verdict.get("reason_codes") or []
    return (f"TF kapısı RED (FIVE_TF_UNANIMOUS_BLOCK"
            f"{'; ' + ','.join(codes) if codes else ''}): "
            + " | ".join(verdict.get("reasons") or
                         ["neden yok"])[:300])
