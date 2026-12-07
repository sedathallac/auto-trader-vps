# CANARY CANLI-ÖNCESİ KONTROL LİSTESİ (Talimat D §3 C7) — ŞABLON

Tarih: 2026-12-07 · Worktree: research/integration-20261206
Durum: **ŞABLON — DOLDURULMADI.** Doldurma OPERATÖRÜN işidir; ajan dolduramaz,
öneri yazamaz, madde işaretleyemez. Her madde KANIT İSTER: "evet" cevabı
KABUL EDİLMEZ — yalnızca kanıt dosyası/log/çıktı referansı kabul edilir
(yol + tarih + ilgili satır/alan). Kanıtsız madde = BOŞ sayılır = kapı
KAPALI kalır.

**UYGULAMA — OPERATÖR ONAYI GEREKLİDİR, HENÜZ UYGULANMADI.** Bu doküman
hiçbir süreci başlatmaz/durdurmaz; yalnızca şablondur.

Kanıt referansı yazım kuralı: `[KANIT]: <dosya-yolu> @ <tarih-saat> —
<ne görüldüğü>`.

---

## 1. Test paketi TAM yeşil

Şart: `pytest tests/ tests_intelligence/ -q` tam koşu, 0 başarısız/0 hata;
geçen/toplam sayı kanıtta görünür. Tek dosya/seçili koşu KABUL DEĞİL.
- [ ] `[KANIT]:` ________
- Etiket: **PROPOSED** (şablon maddesi; son bilinen bütün koşu kanıtı
  bu worktree'de YOK — **INSUFFICIENT**)

## 2. CI kapısı geçti

Şart: ci_deploy_gate_design_20261207.md §E'deki `gate_report.json` —
tüm aşamalar (G0-G4) exit 0, rapor commit SHA'sı deploy edilecek ağaçla
eşleşiyor, `__new__` taraması 0 eşleşme.
- [ ] `[KANIT]:` ________
- Etiket: **PROPOSED** (kapı betiği henüz YAZILMADI)

## 3. Watchdog / izleme çalışıyor

Şart: watchdog/monitor süreci çalışır durumda; son koşu çıktısında
HEALTHY (veya OK) durumu ve timestamp. Salt-okunur izleyici referansı:
monitor_live.py (çıkış kodları 0/1/2, satır 16).
- [ ] `[KANIT]:` ________
- Etiket: **PROPOSED** (şablon; mevcut watchdog kanıtı toplanmadı)

## 4. Testnet uçtan uca akış

Şart: testnet anahtarıyla tam döngü kanıtı — sinyal → giriş kararı →
emir → doluş kaydı (entry_comm dahil) → stop yerleşimi → çıkış →
muhasebe. En az bir tam döngü, log/order-id zinciri kesintisiz.
- [ ] `[KANIT]:` ________
- Etiket: **INSUFFICIENT** (testnet credential kapısı hâlâ açık —
  FAZ9 kaydından bilinmektedir; bu worktree'de kanıt YOK)

## 5. Risk limitleri doğrulama

Şart: RiskManager sözleşmesi kod+koşu ile doğrulanmış: kapasite 2
(canary_risk.py:35, 467), pozisyon notional 100 USDT (:36, 471), toplam
notional 100 (:37), pozisyon zarar kesici −5 (:38), toplam halt −10
(:39, 456). Kanıt: ilgili testlerin tam koşumdaki yeşil çıktısı +
(canlı öncesi) `rm.status()` çıktısında ACTIVE durumu.
- [ ] `[KANIT]:` ________
- Etiket: **PROPOSED** (kod sabitleri VERIFIED; koşu kanıtı şablonu)

## 6. Mutabakat (borsa ↔ pozisyon)

Şart: canary_account_reconcile çıktısında VERIFIED; borsa REST
baseline'ı ile yerel pozisyon tablosu uyuşuyor; restart sonrası
`reconciled_ok` bu süreçte yeniden kanıtlanmış (canary_live.py:655-657 —
önceki sürecin değeri miras ALINMAZ).
- [ ] `[KANIT]:` ________
- Etiket: **PROPOSED** (şablon maddesi)

## 7. Alarm kanalı çalışıyor

Şart: alarm kanalına (e-posta/SMTP veya eşdeğeri) gönderilen TEST
mesajının alıcı tarafında teslim kanıtı; halt/pause/risk olaylarında
kanalın tetikleneceğine dair bir örnek log.
- [ ] `[KANIT]:` ________
- Etiket: **INSUFFICIENT** (SMTP alarm kimlik bilgisi hâlâ
  beklenmektedir — Görev C kaydı; kanıt YOK)

## 8. API anahtarı politikası karşılandı

Şart: api_key_policy_20261207.md §B maddelerinin operatör panel
kanıtı — trade-only, withdraw KAPALI, IP kısıtlaması aktif; maskeleme
taraması (§E) 0 eşleşme; testnet/mainnet anahtar ayrımı kanıtı.
- [ ] `[KANIT]:` ________
- Etiket: **PROPOSED** (politika henüz yürürlükte DEĞİL)

## 9. Strateji keşif/protokol kapıları çözülmüş

Şart: STRATEGY_NO_GO duruşunun KALDIRILDIĞINA dair operatör karar
kaydı — kanıt: strateji keşif kapısını AÇAN tarihli operatör yazısı +
dayandığı kanıt raporu (edge/LCB sonuçları). Kapı çözülmeden bu madde
doldurulamaz; NO_GO hâlâ geçerliyse canlıya geçiş zaten SÖZ KONUSU
DEĞİLDİR (karar zinciri: canary_intelligence/decision_loop.py:197).
- [ ] `[KANIT]:` ________
- Etiket: **INSUFFICIENT** (mevcut duruş STRATEGY_NO_GO — bellek
  kaydı; bu worktree'de çözüm kanıtı YOK)

## 10. Operatör risk beyanı ALANLARI DOLU

Şart: aşağıdaki üç sayısal alan operatörçe elle doldurulmuş; boş/yersiz
("bilmiyorum" vb.) doldurulmuş madde KABUL DEĞİL:
- Min. yıllık net getiri beklentisi: ________ USDT (veya %)
- Maks. kabul edilebilir düşüş: ________ USDT (veya %)
- Öğrenme/batılma bütçesi: ________ USDT
- `[KANIT]:` ________
- Etiket: **PROPOSED** (alanlar bu şablonda bilinçli BOŞ)

## 11. SON MADDE — global authorization ON

Global ENTRY yetkisinin AÇILMASI yalnızca OPERATÖR ELLE kararıyladır:
`canary_control.py entry-auth grant --reason "..." --ttl S`
(canary_control.py:18; TTL üst sınırı 7200 s — canary_entry_auth.py:62;
grant'sız durum OFF'tur, migration/config/env ON YAPAMAZ —
canary_entry_auth.py:13-16). **Ajan önerebilir, AÇAMAZ.** Bu madde
doldurulmadan önce 1-10 tamamen kanıtlı olmalıdır.
- [ ] `[KANIT]:` ________ (grant komutu çalıştıran operatör, zaman,
  TTL, reason ve grant audit kaydının referansı)
- Etiket: **PROPOSED** (mekanizmada zaten imkânsız kılınmıştır;
  bu madde süreci değil, KARAR KAYDINI şart koşar)

---

Doldurma sonrası tüm maddeler kanıtlı DEĞİLSE: canlıya geçiş YOK.
Bu şablon dolduruldu diye hiçbir kapı otomatik açılmaz — son söz
operatöründür (madde 11).
