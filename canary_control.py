"""canary_control.py — BLOK30 operatör kontrol aracı: ENTRY PAUSE yönetimi.

HALT'tan TAMAMEN BAĞIMSIZ, kalıcı bir "yeni giriş duraklatma" kontrolü.
Global HALT state machine'e, risk limitlerine, koruma emirlerine ve açık
pozisyonlara DOKUNMAZ. Borsa emir/iptal API'sini HİÇ ÇAĞIRMAZ.

Kullanım:
  python canary_control.py status  [--db /var/lib/futures-canary/canary_live.db]
  python canary_control.py pause   --reason "..." [--db PATH] [--timeout S]
  python canary_control.py resume  --confirm [--db PATH] [--reason "..."]
  python canary_control.py direction {long,short} {on,off} [--db PATH]
         [--reason "..."] [--timeout S]      (on için --confirm ZORUNLU)
  python canary_control.py policy {RISK_ONLY,RISK_AND_H1} --confirm
         --reason "..." [--db PATH] [--timeout S]
         (GÖREV 2026-11-27 ENGEL 1: beyin çıkış politikası — resmî yazılım
          yolu; canlı DB'ye doğrudan SQL YASAK)
  python canary_control.py entry-auth status  [--db PATH]
  python canary_control.py entry-auth grant --reason "..." --ttl S
         --confirm "GRANT <süreç-örneği> EXPIRES <UTC süre>"
         [--db PATH] [--timeout S]                (AŞAMA 5.5 R9)
  python canary_control.py entry-auth revoke --reason "..." [--db PATH]
         [--timeout S]                            (AŞAMA 5.5 R9)
  python canary_control.py live-phase status [--db PATH]
  python canary_control.py live-phase set --end UTC_ISO --max-entries N
         --max-loss USDT --reason "..."
         --confirm "LIVE-PHASE <end-epoch-ms> ISLEM <N> KAYIP <USDT>"
         [--db PATH] [--timeout S]         (AŞAMA 2 madde 8, 2026-12-11)

Davranış sözleşmesi:
  status : salt-okunur (DB mode=ro); PAUSE + HALT + risk durumu + bekleyen
           giriş emirlerini (INTENT/SUBMITTED/UNKNOWN) gösterir.
  pause  : devam eden bir giriş zinciri varsa sonucunu BEKLER (ortak
           entry-gate flock kilidi); tamamlandıktan sonra durumu yazar.
           Bekleyen/UNKNOWN giriş emri varsa açıkça raporlar.
  resume : yalnızca PAUSE bayrağını kaldırır (--confirm şart). Global HALT
           sıfırlanmaz, operator_reset/operator_release ÇAĞRILMAZ. Diğer
           güvenlik blokları (HALT, mutabakat, feed, koruma...) aynen
           geçerliliğini sürdürür.
  policy : brain_exit_policy anahtarını YALNIZ geçerli değerlerle yazar
           (--confirm şart; giriş kapısı kilidi altında; audit
           risk_events'e yazılır). HALT/PAUSE/yön kilitleri/pozisyonlara
           DOKUNMAZ. RISK_ONLY = çıkışlar yalnız risk katmanı;
           RISK_AND_H1 = risk katmanı + mevcut H1 hedef-yön çıkışı.
  entry-auth status : salt-okunur (DB mode=ro) — GLOBAL_ENTRY_AUTHORIZED
           durumu (grant/TTL/süreç örneği/bütünlük), audit hash zinciri
           doğrulaması ve diğer giriş kapılarının özeti.
  entry-auth grant  : pozitif ENTRY yetkisi verir (AŞAMA 5.5 R6/R9).
           --reason ve --ttl ZORUNLU; TTL ≤ 7200 s. Onay dizesi
           (--confirm) sürecin örneğini ve beklenen bitiş saatini
           AÇIKÇA içermelidir: "GRANT <instance> EXPIRES <UTC>".
           Etkileşimsiz/varsayılan grant YOKTUR — yanlış dize RED.
  entry-auth revoke : yetkiyi KAPATIR (güvenli yön). DB kilitliyse
           bağımsız marker dosyasıyla da çalışır (revoke kazanır).
  live-phase status : salt-okunur (DB mode=ro) — canlı faz limitleri
           (başlangıç/bitiş, azami yeni işlem, azami kümülatif net kayıp).
  live-phase set    : faz limitlerini yazar (grant ÜRETMEZ). Onay dizesi
           (--confirm) limitleri AÇIKÇA içermelidir:
           "LIVE-PHASE <end-epoch-ms> ISLEM <N> KAYIP <USDT>". Limitler
           TANIMSIZKEN entry-auth grant RED — pozitif ENTRY yetkisinin
           tek yolu olan CLI grant (E6) bu önkoşulu zorunlu kılar
           (require_live_phase). Limit aşımı yalnız YENİ GİRİŞİ durdurur;
           EXIT/REDUCE/PROTECT bağımsız çalışır.

Çıkış kodları: 0 başarı; 2 giriş kapısı kilidi timeout'u (durum DEĞİŞMEDİ);
3 kullanım hatası.
"""
import argparse
import os
import socket
import sys

from canary_live import (BRAIN_EXIT_POLICIES, EntryGateBusy,
                         entry_gate_lock_path, read_entry_pause,
                         set_brain_exit_policy, set_entry_pause,
                         set_direction_enabled)
from canary_entry_auth import (EntryAuthStore, MAX_ENTRY_AUTH_TTL_SECONDS,
                               entry_auth_marker_path)

DEFAULT_DB = os.environ.get(
    "CANARY_DB", "/var/lib/futures-canary/canary_live.db")

EXIT_OK, EXIT_GATE_BUSY, EXIT_USAGE = 0, 2, 3


def _who():
    return f"cli:pid={os.getpid()}@{socket.gethostname()}"


def _fmt_ts(ms):
    if not ms:
        return None
    import datetime
    return datetime.datetime.fromtimestamp(
        int(ms) / 1000, tz=datetime.timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S UTC")


def _fmt_entry_paused(v):
    """ONARIM 2026-12-08 (F4): okunamayan DB'de 'duraklatılmamış'
    GÖSTERİLMEZ — None BİLİNMEYOR olarak etiketlenir (görünüm
    fail-closed; karar yolu katı parser kullanır)."""
    if v is None:
        return "BİLİNEMİYOR (DB okunamadı — fail-closed görünüm)"
    return "1 (YENİ GİRİŞLER DURDURULDU)" if v else "0"


def _print_state(st):
    print(f"DB                       : {st['db']}"
          f" (exists={st['exists']})")
    if st.get("error"):
        print(f"DİKKAT                   : {st['error']}")
    print(f"entry-gate kilit dosyası : {entry_gate_lock_path(st['db'])}"
          f"  ← uygulama ve bu araç aynı kilidi paylaşır")
    print(f"entry_paused             : "
          f"{_fmt_entry_paused(st['entry_paused'])}")
    if st.get("entry_pause_last_action"):
        print(f"son işlem                : {st['entry_pause_last_action']}"
              f"  @ {_fmt_ts(st.get('entry_pause_ts'))}"
              f"  by={st.get('entry_pause_by')}")
    if st.get("entry_pause_reason"):
        print(f"neden                    : {st['entry_pause_reason']}")
    print(f"halt_state (global HALT) : {st.get('halt_state')}")
    print(f"rm_status (risk yönetici): {st.get('rm_status')}")
    print(f"worker_pid (çalışan uygulama): {st.get('worker_pid')}")
    pend = st.get("pending_entries") or []
    print(f"bekleyen giriş emirleri  : {len(pend)} "
          "(INTENT/SUBMITTED/UNKNOWN)")
    for p in pend:
        print(f"  - {p['client_id']} {p['symbol']} {p['status']} "
              f"@ {_fmt_ts(p['updated_ts'])}")
    # BLOK32 görev-2: yön canlı giriş izinleri (ham değerle — hatalı ayar
    # görünür; yalnız TAM OLARAK "1" izin verir, diğer her şey KAPALI)
    print(f"LONG canlı giriş izni    : "
          f"{'AÇIK' if st.get('dir_enabled_long') else 'KAPALI'}"
          f" (dir_enabled_long={st.get('dir_enabled_long_raw')!r})")
    print(f"SHORT canlı giriş izni   : "
          f"{'AÇIK' if st.get('dir_enabled_short') else 'KAPALI'}"
          f" (dir_enabled_short={st.get('dir_enabled_short_raw')!r})")
    # GÖREV 2026-11-27 ENGEL 1: beyin çıkış politikası (salt-okunur görünüm)
    pol = st.get("brain_exit_policy")
    print(f"brain_exit_policy        : "
          f"{pol if pol else 'YOK (beyin adayları BLOCKED — C3 kapısı)'}"
          f"{'  ← GEÇERSİZ değer (fail-closed: beyin adayları BLOCKED)'
           if pol is not None and pol not in BRAIN_EXIT_POLICIES else ''}")


def cmd_status(args):
    st = read_entry_pause(args.db)
    _print_state(st)
    print("RESULT: OK (salt-okunur — borsa API'si çağrılmadı)")
    return EXIT_OK


def cmd_pause(args):
    st = read_entry_pause(args.db)          # öncelikli görünüm (bilgi)
    print("PAUSE isteği: yeni girişler durdurulacak. Mevcut pozisyonlar, "
          "koruma emirleri, risk döngüsü ve çıkışlar DOKUNULMAZ.")
    if st.get("pending_entries"):
        print("UYARI: bekleyen/sonucu bilinmeyen giriş emri VAR "
              "(duraklatma bunları iptal ETMEZ, çözümleri risk döngüsünde "
              "izlenir):")
        for p in st["pending_entries"]:
            print(f"  - {p['client_id']} {p['symbol']} {p['status']}")
    try:
        # Giriş kapısı kilidi: devam eden giriş zinciri varsa sonucunu
        # BEKLER; bu satır dönmeden PAUSE 'etkinleşti' DENMEZ.
        r = set_entry_pause(args.db, True, args.reason, _who(),
                            timeout_s=args.timeout)
    except EntryGateBusy as e:
        print(f"HATA: {e}")
        print("RESULT: FAILED — giriş zinciri devam ediyor, PAUSE "
              "yazılmadı (durum DEĞİŞMEDİ). Tekrar deneyin.")
        return EXIT_GATE_BUSY
    print(f"önceki durum             : entry_paused={r['previous']}")
    print(f"yazıldı                  : entry_paused=1 @ "
          f"{_fmt_ts(r['ts'])} by={r['by']}")
    print(f"audit                    : risk_events → ENTRY_PAUSED "
          f"(reason={r['reason']!r})")
    print("RESULT: OK — yeni giriş MARKET emirleri artık engellendi "
          "(kalıcı; restart'a dayanıklı). Resume: "
          "python canary_control.py resume --confirm")
    return EXIT_OK


def cmd_resume(args):
    if not args.confirm:
        print("HATA: resume açık operatör onayı gerektirir — --confirm "
              "bayrağı ekleyin.")
        print("RESULT: FAILED — PAUSE durumu değişmedi.")
        return EXIT_USAGE
    print("RESUME isteği: yalnızca ENTRY PAUSE bayrağı kaldırılacak. "
          "Global HALT sıfırlanMAZ; operator_reset/operator_release "
          "çağrılMAZ; diğer güvenlik blokları geçerliliğini korur.")
    try:
        r = set_entry_pause(args.db, False,
                            args.reason or "operatör resume onayı",
                            _who(), timeout_s=args.timeout)
    except EntryGateBusy as e:
        print(f"HATA: {e}")
        print("RESULT: FAILED — giriş zinciri devam ediyor, RESUME "
              "yazılmadı (durum DEĞİŞMEDİ). Tekrar deneyin.")
        return EXIT_GATE_BUSY
    print(f"önceki durum             : entry_paused={r['previous']}")
    print(f"yazıldı                  : entry_paused=0 @ "
          f"{_fmt_ts(r['ts'])} by={r['by']}")
    print(f"audit                    : risk_events → ENTRY_RESUMED")
    print("NOT: PAUSE kalktı, ancak global HALT/mutabakat/feed/koruma "
          "blokları varsa yeni giriş yine engellenir (bilinçli tasarım).")
    print("RESULT: OK — yeni girişler normal güvenlik kontrollerine tabi "
          "olarak değerlendirilecek.")
    return EXIT_OK


def cmd_direction(args):
    direction = 1 if args.dir == "long" else -1
    enable = (args.state == "on")
    if enable and not args.confirm:
        print("HATA: yön iznini AÇMAK açık operatör onayı gerektirir — "
              "--confirm bayrağı ekleyin.")
        print("RESULT: FAILED — yön izni değişmedi.")
        return EXIT_USAGE
    print(f"YÖN İZNİ isteği: {args.dir.upper()} canlı girişi "
          f"{'AÇILACAK' if enable else 'KAPATILACAK'}. "
          "Mevcut pozisyonlar, koruma emirleri, risk/çıkış döngüleri, "
          "kalite eşikleri ve kalibrasyon DOKUNULMAZ. FLIP_ONLY "
          "politikasında bu kilit uygulanmaz.")
    try:
        r = set_direction_enabled(args.db, direction, enable,
                                  args.reason or
                                  f"operatör {args.dir} "
                                  f"{'enable' if enable else 'disable'}",
                                  _who(), timeout_s=args.timeout)
    except EntryGateBusy as e:
        print(f"HATA: {e}")
        print("RESULT: FAILED — giriş zinciri devam ediyor, yön izni "
              "yazılmadı (durum DEĞİŞMEDİ). Tekrar deneyin.")
        return EXIT_GATE_BUSY
    print(f"önceki değer             : {r['previous']!r}")
    print(f"yazıldı                  : {r['key']}="
          f"{'1' if enable else '0'} @ {_fmt_ts(r['ts'])} by={r['by']}")
    print(f"audit                    : risk_events → {r['action']} "
          f"(dir={r['direction']} reason={r['reason']!r})")
    print("RESULT: OK — " + (
        f"{args.dir.upper()} canlı girişi AÇIK (yalnız "
        "QUALITY_BIDIRECTIONAL politikasında etkin; sinyal kalite/eşik "
        "kapıları aynen geçerli)" if enable else
        f"{args.dir.upper()} canlı girişi KAPALI (fail-closed)"))
    return EXIT_OK


def cmd_policy(args):
    policy = args.value
    if policy not in BRAIN_EXIT_POLICIES:
        print(f"HATA: bilinmeyen brain_exit_policy: {policy!r} — geçerli "
              f"değerler: {', '.join(BRAIN_EXIT_POLICIES)}")
        print("RESULT: FAILED — politika değişmedi.")
        return EXIT_USAGE
    if not args.confirm:
        print("HATA: policy yazımı açık operatör onayı gerektirir — "
              "--confirm bayrağı ekleyin.")
        print("RESULT: FAILED — politika değişmedi.")
        return EXIT_USAGE
    print(f"POLICY isteği: brain_exit_policy={policy} yazılacak. "
          "HALT, ENTRY PAUSE, yön kilitleri, risk durumu, pozisyonlar ve "
          "koruma emirleri DOKUNULMAZ. "
          + ("Çıkışlar: risk katmanı (SL+SAFE_EXIT+HALT) + mevcut H1 "
             "hedef-yön çıkışı." if policy == "RISK_AND_H1" else
             "Çıkışlar: YALNIZ risk katmanı (SL+SAFE_EXIT+HALT); H1 "
             "hedef-yön çıkışı ÇALIŞMAZ."))
    try:
        r = set_brain_exit_policy(args.db, policy, args.reason,
                                  _who(), timeout_s=args.timeout)
    except EntryGateBusy as e:
        print(f"HATA: {e}")
        print("RESULT: FAILED — giriş zinciri devam ediyor, politika "
              "yazılmadı (durum DEĞİŞMEDİ). Tekrar deneyin.")
        return EXIT_GATE_BUSY
    except ValueError as e:
        print(f"HATA: {e}")
        print("RESULT: FAILED — politika değişmedi.")
        return EXIT_USAGE
    print(f"önceki değer             : {r['previous']!r}")
    print(f"yazıldı                  : brain_exit_policy={r['policy']} @ "
          f"{_fmt_ts(r['ts'])} by={r['by']}")
    print(f"audit                    : risk_events → {r['action']} "
          f"(reason={r['reason']!r})")
    print("RESULT: OK — yeni beyin adayları bir sonraki tazelik penceresi "
          "içinde bu politika ile değerlendirilecek (karar anında etkili).")
    return EXIT_OK


# ---------------------------------------------------------------------------
# AŞAMA 5.5 (R9) — bağımsız ENTRY yetkilendirme operatör komutları
# ---------------------------------------------------------------------------
def cmd_entry_auth_status(args):
    """Salt-okunur yetki görünümü (DB mode=ro; marker yalnız varlığıyla)."""
    import time
    store = EntryAuthStore(args.db)
    inst = store.current_process_instance()
    st = store.status(now_ms=int(time.time() * 1000),
                      process_instance=inst)
    print(f"DB                       : {args.db}")
    print(f"iptal marker dosyası     : {entry_auth_marker_path(args.db)}"
          f" (var={'EVET → REVOKED' if os.path.exists(
              entry_auth_marker_path(args.db)) else 'hayır'})")
    print(f"GLOBAL_ENTRY_AUTHORIZED  : "
          f"{'AÇIK' if st.authorized else 'KAPALI'} (code={st.code})")
    if st.detail:
        print(f"detay                    : {st.detail}")
    if st.grant_id:
        print(f"grant_id                 : {st.grant_id}")
        print(f"bitiş                    : {_fmt_ts(st.expires_at_ms)}"
              f" (kalan {max(st.remaining_ms or 0, 0) / 1000:.0f} s)")
    print(f"grant süreç örneği       : {st.process_instance!r}")
    print(f"çalışan süreç örneği     : {inst!r}"
          f"{'  ← UYUŞMUYOR (restart sonrası grant geçersiz)'
            if inst is not None and st.process_instance is not None
            and inst != st.process_instance else ''}")
    print(f"TTL üst sınırı           : {MAX_ENTRY_AUTH_TTL_SECONDS} s")
    ok, msg = store.verify_chain()
    print(f"audit hash zinciri       : "
          f"{'DOĞRULANDI' if ok else 'BOZUK'} ({msg})")
    # diğer giriş kapılarının özeti (aynı salt-okunur okuma)
    st2 = read_entry_pause(args.db)
    print(f"entry_paused             : "
          f"{_fmt_entry_paused(st2['entry_paused'])}")
    print(f"halt_state               : {st2.get('halt_state')}")
    print(f"rm_status                : {st2.get('rm_status')}")
    print(f"LONG/SHORT giriş izni    : "
          f"{'AÇIK' if st2.get('dir_enabled_long') else 'KAPALI'} / "
          f"{'AÇIK' if st2.get('dir_enabled_short') else 'KAPALI'}")
    print("RESULT: OK (salt-okunur — borsa API'si çağrılmadı; "
          "yeni giriş için TÜM kapılar PASS olmalıdır)")
    return EXIT_OK


def cmd_entry_auth_grant(args):
    """Pozitif yetki verme — açık onay dizesi ZORUNLU (R9).

    Onay dizesi çalışma zamanında hesaplanır: "GRANT <instance> EXPIRES
    <UTC>". Operatör önce status'u okuyup dizeyi birebir vermelidir;
    etkileşimsiz/varsayılan/yanlış dize → RED (durum değişmez)."""
    import time
    if not args.reason or not str(args.reason).strip():
        print("HATA: --reason ZORUNLU (audit kaydına yazılır).")
        print("RESULT: FAILED — yetki değişmedi.")
        return EXIT_USAGE
    store = EntryAuthStore(args.db)
    inst = store.current_process_instance()
    if not inst:
        print("HATA: çalışan süreç örneği okunamadı (runner ayakta değil?"
              ") — grant YALNIZ canlı süreç örneğine bağlanır (R6).")
        print("RESULT: FAILED — yetki değişmedi.")
        return EXIT_USAGE
    now = int(time.time() * 1000)
    expires_at = now + int(args.ttl) * 1000
    expected = f"GRANT {inst} EXPIRES {_fmt_ts(expires_at)}"
    if not args.confirm or args.confirm.strip() != expected:
        print("HATA: açık onay dizesi eksik/yanlış. Beklenen dize:")
        print(f"  --confirm \"{expected}\"")
        print("(Önce 'entry-auth status' ile süreç örneğini doğrulayın; "
              "etkileşimsiz/varsayılan grant RED'dir — R9.)")
        print("RESULT: FAILED — yetki değişmedi.")
        return EXIT_USAGE
    print(f"GRANT isteği: GLOBAL_ENTRY_AUTHORIZED AÇILACAK "
          f"(TTL {args.ttl} s, süreç örneği {inst!r}). "
          "ENTRY_PAUSE/yön kilitleri/HALT/risk kapıları AYNEN geçerli "
          "kalır; çıkışlar ve korumalar bu yetkiye bağımlı DEĞİLDİR.")
    r = store.grant(operator=_who(), reason=args.reason,
                    ttl_seconds=args.ttl, process_instance=inst,
                    now_ms=now, timeout_s=args.timeout,
                    require_live_phase=True)
    if not r.get("ok"):
        print(f"HATA: {r.get('error')}")
        print("RESULT: FAILED — yetki değişmedi.")
        return EXIT_USAGE
    print(f"grant_id                 : {r['grant_id']}")
    print(f"bitiş                    : {_fmt_ts(r['expires_at_ms'])}"
          f" (TTL {r['ttl_seconds']} s)")
    print(f"audit                    : entry_auth_audit → GRANT "
          f"(operator={_who()!r} reason={args.reason!r})")
    if r.get("warning"):
        print(f"UYARI                    : {r['warning']}")
    print("RESULT: OK — yeni ENTRY emirleri artık 7 kapının TAMAMINDAN "
          "geçtiklerinde değerlendirilecek (yetki tek başına yetmez).")
    return EXIT_OK


def cmd_live_phase_status(args):
    """Canlı faz limitleri — salt-okunur görünüm (Aşama 2 madde 8)."""
    store = EntryAuthStore(args.db)
    lp = store.live_phase_status()
    if lp is None:
        print("canlı faz limitleri   : TANIMSIZ (grant RED — önce "
              "'live-phase set' gerekir)")
        print("RESULT: OK (salt-okunur)")
        return EXIT_OK
    if lp in ("DB_ERROR", "SCHEMA_INVALID"):
        print(f"canlı faz limitleri   : OKUNAMADI ({lp}) — fail-closed")
        print("RESULT: OK (salt-okunur; faz verisi doğrulanamıyor)")
        return EXIT_OK
    print("canlı faz limitleri   :")
    print(f"  faz başlangıcı      : {_fmt_ts(lp['phase_start_ms'])}")
    print(f"  faz bitişi          : {_fmt_ts(lp['phase_end_ms'])}")
    print(f"  azami yeni işlem    : {lp['max_new_entries']}")
    print(f"  azami küm. net kayıp: {lp['max_cum_net_loss_usdt']} USDT")
    print(f"  yazan/neden         : {lp['set_by']!r} / {lp['reason']!r}")
    print("RESULT: OK (salt-okunur)")
    return EXIT_OK


def _parse_utc_iso(s):
    """'YYYY-MM-DD' veya 'YYYY-MM-DDTHH:MM' (UTC) → epoch ms; hata → None."""
    for fmt in ("%Y-%m-%dT%H:%M", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            import datetime
            dt = datetime.datetime.strptime(s, fmt).replace(
                tzinfo=datetime.timezone.utc)
            return int(dt.timestamp() * 1000)
        except ValueError:
            continue
    return None


def cmd_live_phase_set(args):
    """Canlı faz limitlerini yaz — açık onay dizesi ZORUNLU.

    Onay dizesi çalışma zamanında hesaplanır:
      "LIVE-PHASE <end-epoch-ms> ISLEM <N> KAYIP <USDT>"
    Operatör dizeyi birebir vermelidir; yanlış/etkileşimsiz dize RED."""
    import time
    end_ms = _parse_utc_iso(args.end)
    if end_ms is None:
        print("HATA: --end UTC ISO biçiminde olmalı "
              "(YYYY-MM-DD veya YYYY-MM-DDTHH:MM).")
        print("RESULT: FAILED — limitler değişmedi.")
        return EXIT_USAGE
    try:
        n = int(args.max_entries)
        loss = float(args.max_loss)
    except ValueError:
        print("HATA: --max-entries tam sayı, --max-loss sayı olmalı.")
        print("RESULT: FAILED — limitler değişmedi.")
        return EXIT_USAGE
    if not args.reason or not str(args.reason).strip():
        print("HATA: --reason ZORUNLU (audit kaydına yazılır).")
        print("RESULT: FAILED — limitler değişmedi.")
        return EXIT_USAGE
    expected = f"LIVE-PHASE {end_ms} ISLEM {n} KAYIP {args.max_loss}"
    if not args.confirm or args.confirm.strip() != expected:
        print("HATA: açık onay dizesi eksik/yanlış. Beklenen dize:")
        print(f"  --confirm \"{expected}\"")
        print("(Limitler operatör kararıdır; ajan/kod uydurmaz — "
              "talimat Aşama 7.)")
        print("RESULT: FAILED — limitler değişmedi.")
        return EXIT_USAGE
    store = EntryAuthStore(args.db)
    print(f"LIVE-PHASE isteği: bitiş {_fmt_ts(end_ms)}, azami {n} yeni "
          f"işlem, azami kümülatif net kayıp {args.max_loss} USDT. "
          "Limit aşımı yalnız YENİ GİRİŞİ durdurur; EXIT/koruma bağımsız.")
    r = store.set_live_phase(
        phase_end_ms=end_ms, max_new_entries=n, max_cum_net_loss_usdt=loss,
        operator=_who(), reason=args.reason,
        now_ms=int(time.time() * 1000), timeout_s=args.timeout)
    if not r.get("ok"):
        print(f"HATA: {r.get('error')}")
        print("RESULT: FAILED — limitler değişmedi.")
        return EXIT_USAGE
    print(f"faz başlangıcı          : {_fmt_ts(r['phase_start_ms'])}")
    print(f"faz bitişi              : {_fmt_ts(r['phase_end_ms'])}")
    print("audit                   : entry_auth_audit → LIVE_PHASE_SET "
          f"(operator={_who()!r} reason={args.reason!r})")
    print("RESULT: OK — grant bu aşamadan sonra limitler tanımlıyken "
          "verilebilir (require_live_phase).")
    return EXIT_OK


def cmd_entry_auth_revoke(args):
    """Yetki kapatma (güvenli yön). DB kilitliyse marker kanalı devrede."""
    if not args.reason or not str(args.reason).strip():
        print("HATA: --reason ZORUNLU (audit kaydına yazılır).")
        print("RESULT: FAILED.")
        return EXIT_USAGE
    print("REVOKE isteği: GLOBAL_ENTRY_AUTHORIZED KAPATILACAK. "
          "Mevcut pozisyonlar, koruma emirleri, çıkışlar ve risk döngüsü "
          "DOKUNULMAZ (R7: EXIT bağımsızdır).")
    store = EntryAuthStore(args.db)
    r = store.revoke(operator=_who(), reason=args.reason,
                     timeout_s=args.timeout)
    if not r.get("ok"):
        print(f"HATA: {r.get('error')}")
        print("RESULT: FAILED.")
        return EXIT_USAGE
    print(f"kanal                    : {r['channel']}")
    print(f"iptal marker             : {entry_auth_marker_path(args.db)}")
    print("audit                    : entry_auth_audit → REVOKE "
          f"(operator={_who()!r} reason={args.reason!r})")
    print("RESULT: OK — yeni ENTRY emirleri reddedilir (marker bağımsız "
          "kanaldır; grant yeniden AÇMAK açık operatör onayı ister).")
    return EXIT_OK


def main(argv=None):
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--db", default=DEFAULT_DB,
                        help=f"canary DB yolu (varsayılan: {DEFAULT_DB} "
                             f"veya $CANARY_DB)")
    ap = argparse.ArgumentParser(
        prog="canary_control.py", parents=[common],
        description="Futures canary ENTRY PAUSE operatör aracı (BLOK30)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("status", parents=[common],
                   help="salt-okunur durum görünümü")
    p_pause = sub.add_parser("pause", parents=[common],
                             help="yeni girişleri durdur")
    p_pause.add_argument("--reason", required=True,
                         help="PAUSE nedeni (audit kaydına yazılır)")
    p_pause.add_argument("--timeout", type=float, default=120.0,
                         help="giriş zinciri bekleme süresi sn "
                              "(default 120)")
    p_resume = sub.add_parser("resume", parents=[common],
                              help="PAUSE bayrağını kaldır")
    p_resume.add_argument("--confirm", action="store_true",
                          help="açık operatör onayı (ZORUNLU)")
    p_resume.add_argument("--reason", default=None,
                          help="RESUME nedeni (audit kaydına yazılır)")
    p_resume.add_argument("--timeout", type=float, default=120.0,
                          help="giriş zinciri bekleme süresi sn")
    p_dir = sub.add_parser("direction", parents=[common],
                           help="LONG/SHORT canlı giriş izni (BLOK32)")
    p_dir.add_argument("dir", choices=["long", "short"],
                       help="yön (long=+1, short=-1)")
    p_dir.add_argument("state", choices=["on", "off"],
                       help="on=izin ver (fail-closed varsayılan KAPALI), "
                            "off=kapat")
    p_dir.add_argument("--confirm", action="store_true",
                       help="izin AÇMA için açık operatör onayı (ZORUNLU)")
    p_dir.add_argument("--reason", default=None,
                       help="audit kaydına yazılacak neden")
    p_dir.add_argument("--timeout", type=float, default=120.0,
                       help="giriş zinciri bekleme süresi sn")
    p_pol = sub.add_parser("policy", parents=[common],
                           help="beyin çıkış politikası yaz "
                                "(GÖREV 2026-11-27 ENGEL 1)")
    p_pol.add_argument("value", choices=list(BRAIN_EXIT_POLICIES),
                       help="RISK_ONLY=yalnız risk katmanı; "
                            "RISK_AND_H1=risk katmanı + mevcut H1 "
                            "hedef-yön çıkışı")
    p_pol.add_argument("--confirm", action="store_true",
                       help="açık operatör onayı (ZORUNLU)")
    p_pol.add_argument("--reason", default=None,
                       help="audit kaydına yazılacak neden")
    p_pol.add_argument("--timeout", type=float, default=120.0,
                       help="giriş zinciri bekleme süresi sn")
    # AŞAMA 5.5 (R9): bağımsız ENTRY yetkilendirme komutları
    p_ea = sub.add_parser("entry-auth", parents=[common],
                          help="GLOBAL_ENTRY_AUTHORIZED yönetimi "
                               "(AŞAMA 5.5)")
    ea_sub = p_ea.add_subparsers(dest="ea_cmd", required=True)
    ea_sub.add_parser("status", parents=[common],
                      help="salt-okunur yetki + kapı özeti")
    p_eag = ea_sub.add_parser("grant", parents=[common],
                              help="pozitif ENTRY yetkisi ver (TTL ≤ 7200 s)")
    p_eag.add_argument("--reason", required=True,
                       help="grant nedeni (audit kaydına yazılır)")
    p_eag.add_argument("--ttl", type=int, required=True,
                       help=f"geçerlilik süresi saniye "
                            f"(1..{MAX_ENTRY_AUTH_TTL_SECONDS})")
    p_eag.add_argument("--confirm", default=None,
                       help="açık onay dizesi: "
                            "\"GRANT <süreç-örneği> EXPIRES <UTC>\"")
    p_eag.add_argument("--timeout", type=float, default=120.0,
                       help="giriş zinciri bekleme süresi sn")
    p_ear = ea_sub.add_parser("revoke", parents=[common],
                              help="yetkiyi KAPAT (güvenli yön)")
    p_ear.add_argument("--reason", required=True,
                       help="revoke nedeni (audit kaydına yazılır)")
    p_ear.add_argument("--timeout", type=float, default=120.0,
                       help="giriş zinciri bekleme süresi sn")
    # AŞAMA 2 madde 8 (2026-12-11): canlı faz limitleri CLI'sı
    p_lp = sub.add_parser(
        "live-phase", parents=[common],
        help="canlı faz limitleri (bitiş/azami işlem/azami net kayıp) — "
             "grant bu limitler TANIMLIYKEN verilebilir")
    lp_sub = p_lp.add_subparsers(dest="lp_cmd", required=True)
    lp_sub.add_parser("status", parents=[common],
                      help="salt-okunur faz limiti görünümü")
    p_lps = lp_sub.add_parser("set", parents=[common],
                              help="faz limitlerini yaz "
                                   "(grant ÜRETMEZ; açık onay dizesi "
                                   "ZORUNLU)")
    p_lps.add_argument("--end", required=True,
                       help="faz bitişi UTC ISO "
                            "(YYYY-MM-DD veya YYYY-MM-DDTHH:MM)")
    p_lps.add_argument("--max-entries", required=True,
                       help="azami yeni işlem sayısı (≥ 1)")
    p_lps.add_argument("--max-loss", required=True,
                       help="azami kümülatif net kayıp USDT (> 0)")
    p_lps.add_argument("--reason", required=True,
                       help="audit kaydına yazılacak operatör nedeni")
    p_lps.add_argument("--confirm", default=None,
                       help="açık onay dizesi: "
                            "\"LIVE-PHASE <end-epoch-ms> ISLEM <N> "
                            "KAYIP <USDT>\"")
    p_lps.add_argument("--timeout", type=float, default=120.0,
                       help="giriş zinciri bekleme süresi sn")
    args = ap.parse_args(argv)
    if args.cmd == "entry-auth":
        return {"status": cmd_entry_auth_status,
                "grant": cmd_entry_auth_grant,
                "revoke": cmd_entry_auth_revoke}[args.ea_cmd](args)
    if args.cmd == "live-phase":
        return {"status": cmd_live_phase_status,
                "set": cmd_live_phase_set}[args.lp_cmd](args)
    return {"status": cmd_status, "pause": cmd_pause,
            "resume": cmd_resume, "direction": cmd_direction,
            "policy": cmd_policy}[args.cmd](args)


if __name__ == "__main__":
    sys.exit(main())
