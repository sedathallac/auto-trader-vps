"""canary_tf_gate.py — AŞAMA 5 (P1): 15m + 1h + 4h ÜÇLÜ ORTAK YÖN KURALI.

GÖREV 2026-12-10 (tam denetim Aşama 5, talimat 8317708 §5):

  15 dakika, 1 saat ve 4 saat zaman dilimlerinin ÜÇÜ DE aynı coin için
  aynı karar döngüsünde aynı yönü açıkça söylemeden hiçbir coin yeni
  işleme alınmayacak. Bu şart ZORUNLUDUR.

Sözleşme (talimat §5.1-5.5):
  - Geçerli LONG: 15m=LONG, 1h=LONG, 4h=LONG (üçü geçerli, güncel,
    yeterli kalitede). Geçerli SHORT: üçü SHORT.
  - Uyuşmazlık/NEUTRAL/NO_SIGNAL/INVALID → kesin RET. 2/3 ÇOĞUNLUK
    KESİNLİKLE KULLANILMAZ — bu modülde çoğunluk kodu YAPISAL OLARAK
    YOKTUR: `ok` yalnız `all(...)` tam-uyum koşuluyla üretilir; kısmi
    uyumdan yön türeten HİÇBİR dal bulunmaz. Puan yüksekliği yön
    uyuşmazlığını GEÇERSİZ KILAMAZ (kalite yalnız tam uyum ÜZERİNDE
    eşik olarak değerlendirilir).
  - Üç TF aynı `decision_cycle_id` ve aynı `decision_cutoff` üzerinden
    değerlendirilir. Her TF kendi en son TAMAMLANMIŞ mumunu kullanır
    (kapanış timestamp'lerinin aynı olması şart değil).
  - Ret koşulları: kapanmamış mum, veri eksikliği, kline sırası
    bozukluğu/gap, stale veri, hesaplama (indikatör/strateji) hatası,
    döngüler arası taşıma, farklı döngülerden birleştirme, cutoff
    SONRASI kapanan mum (look-ahead).

Saf fonksiyonlar — ağ/durum YOK; entegrasyon (try_entry/_final_entry_gate)
canary_live.py'dedir. Her ret ZENGİN neden listesiyle döner (operatör tek
görünümde tüm engelleri görür — bilgi gizleme yok). Karar kaydı denetim
için tam TF kanıtı taşır (talimat §5.5).
"""
import math

# ---- zaman dilimleri ---------------------------------------------------------
TF_15M = "15m"
TF_1H = "1h"
TF_4H = "4h"
TF_INTERVALS = (TF_15M, TF_1H, TF_4H)

INTERVAL_MS = {
    TF_15M: 15 * 60 * 1000,
    TF_1H: 60 * 60 * 1000,
    TF_4H: 4 * 60 * 60 * 1000,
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
# REQUIRED: üçlü yön kanıtı OLMADAN ENTRY emri fiziksel olarak ÇIKMAZ
# (LiveCanary varsayılanı — üretim kurulumu bu modla çalışır; kapatma
# bayrağı YOKTUR: talimat §5.5 "bypass edemez").
# OFF: YALNIZ test fabrikası (make_canary) — eski suit senaryoları.
TF_GATE_REQUIRED = "REQUIRED"
TF_GATE_OFF = "OFF"

# NİHAİ gönderim kapısında (_entry_submission_guard) üçlü-yön jetonunun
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


def evaluate_triple_direction(evidence_by_tf, symbol, direction, now_ms,
                              decision_cycle_id, decision_cutoff,
                              max_cycle_age_ms=DEFAULT_MAX_CYCLE_AGE_MS,
                              min_quality_by_tf=None):
    """Üçlü ortak yön değerlendirmesi — TEK saf karar noktası.

    Girdiler:
      evidence_by_tf: {"15m": kanıt, "1h": kanıt, "4h": kanıt} — her kanıt
        make_tf_evidence şemasında (sağlayıcı üretir); kanıt kendi
        `decision_cycle_id`/`decision_cutoff` damgasını TAŞIYABİLİR
        (taşıyorsa karar döngüsüyle birebir eşleşmek zorundadır —
        farklı döngüden gelen sinyal RED, §5.4 "farklı decision_cycle_id").
      direction: istenen yön (+1/−1) — try_entry'nin aday yönü.
      decision_cycle_id / decision_cutoff: bu karar döngüsünün kimliği ve
        kanıt toplama anı (cutoff). Üç TF kanıtı bu ikisi üzerinden
        değerlendirilir.

    Çıktı (dict):
      ok: True YALNIZCA üçü de geçerli+güncel+kalite-eşiği-üstü ve üçü de
          istenen yöne eşitken. 2/3 çoğunluk YOKTUR.
      reasons: ret nedenleri (operatör görünümü; boş liste ↔ ok).
      audit: denetim kaydı (talimat §5.5 kanıt zinciri — ENTRY kaydına
          aynen yazılır): symbol, yön, döngü kimliği, cutoff, TF başına
          sinyal/mum/kalite anlık görüntüsü.
    """
    reasons = []
    audit = {
        "symbol": symbol,
        "requested_direction": direction,
        "decision_cycle_id": decision_cycle_id,
        "decision_cutoff": decision_cutoff,
        "tf": {},
    }

    def _ret():
        return {"ok": False, "reasons": reasons, "audit": audit}

    if not decision_cycle_id:
        reasons.append(f"{TFG_CYCLE_MISMATCH}: karar döngüsü kimliği yok")
        return _ret()
    if not _finite(decision_cutoff) or not _finite(now_ms):
        reasons.append(f"{TFG_CYCLE_MISMATCH}: cutoff/now sayısal değil")
        return _ret()
    if decision_cutoff > now_ms:
        reasons.append(
            f"{TFG_FUTURE_CUTOFF}: cutoff ({decision_cutoff}) şimdiki "
            f"zamandan sonra — karar kanıtı gelecekten okunamaz")
        return _ret()
    if now_ms - decision_cutoff > max_cycle_age_ms:
        reasons.append(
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
            reasons.append(f"{TFG_MISSING_TF}: {tf} sinyali/kıtı YOK")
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
            reasons.append(
                f"{TFG_CYCLE_MISMATCH}: {tf} kanıtı farklı karar döngüsünden "
                f"({ev_cycle} ≠ {decision_cycle_id}) — döngü birleştirme RED")
        ev_cutoff = ev.get("decision_cutoff")
        if ev_cutoff is not None and ev_cutoff != decision_cutoff:
            reasons.append(
                f"{TFG_CUTOFF_MISMATCH}: {tf} kanıt cutoff'u uyuşmuyor "
                f"({ev_cutoff} ≠ {decision_cutoff})")
        # hesaplama hatası (indikatör/strateji) → ret
        if ev.get("error"):
            reasons.append(f"{TFG_SIGNAL_ERROR}: {tf} {ev['error']}")
            continue
        if not _valid_direction(ev.get("direction")):
            # NEUTRAL / NO_SIGNAL / INVALID / eksik — hepsi RET (§5.3)
            reasons.append(
                f"{TFG_NEUTRAL}: {tf} yönü geçerli değil "
                f"({ev.get('direction')!r})")
            continue
        # mum bütünlüğü: tamamlanmış + iyi biçimli + güncel
        open_ts, close_ts = ev.get("bar_open_ts"), ev.get("bar_close_ts")
        if not (_finite(open_ts) and _finite(close_ts)):
            reasons.append(f"{TFG_MALFORMED_BAR}: {tf} mum timestamp'i "
                           "sayısal değil")
            continue
        if close_ts > now_ms:
            reasons.append(f"{TFG_UNCLOSED_BAR}: {tf} mumu kapanmamış "
                           f"(close={close_ts} > now={now_ms})")
            continue
        if close_ts > decision_cutoff:
            reasons.append(
                f"{TFG_LOOKAHEAD}: {tf} mumu cutoff SONRASI kapanmış "
                f"({close_ts} > {decision_cutoff}) — gelecekteki veri")
            continue
        if open_ts + INTERVAL_MS[tf] != close_ts:
            reasons.append(f"{TFG_MALFORMED_BAR}: {tf} mum süresi bozuk "
                           f"(open+aralık ≠ close)")
            continue
        if now_ms - close_ts > TF_STALE_FACTOR * INTERVAL_MS[tf]:
            reasons.append(
                f"{TFG_STALE_BAR}: {tf} verisi stale "
                f"({now_ms - close_ts} ms yaşlı mum)")
            continue
        # kline serisi süreklilik kanıtı (sağlayıcı üretir; kanıtsız → RED)
        if ev.get("series_continuous") is not True:
            reasons.append(f"{TFG_GAP}: {tf} kline serisi süreklilik kanıtı "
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

    # TAM UYUM — tek geçiş yolu (2/3 çoğunluk YAPISAL OLARAK YOKTUR)
    for tf in TF_INTERVALS:
        ev_direction = (evidence_by_tf or {}).get(tf, {}).get("direction")
        if ev_direction != direction:
            reasons.append(
                f"{TFG_DIRECTION_MISMATCH}: {tf}={direction_name(ev_direction)}"
                f" ≠ aday={direction_name(direction)} — üçlü uyum ŞART")
    if reasons:
        return _ret()

    return {"ok": True, "reasons": [], "audit": audit}


def verdict_block_summary(verdict):
    """Ret özeti (ENTRY_BLOCKED olay metni için — kısa, tek satır)."""
    if not isinstance(verdict, dict):
        return "TF kapısı: değerlendirme YOK"
    if verdict.get("ok"):
        return "TF kapısı: üçlü uyum TAM"
    return "TF kapısı RED: " + " | ".join(verdict.get("reasons") or
                                          ["neden yok"])[:300]
