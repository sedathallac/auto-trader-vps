# CANARY AŞAMA 5 (P1) CHECKPOINT — 15m + 1h + 4h ÜÇLÜ ORTAK YÖN KAPISI

Tarih: 2026-12-10 · Dal: `audit/full-15m-1h-4h-20261209` (push'suz) ·
Talimat: 8317708 §5 (Aşama 5) + §9.1 + §10.2 + §11 yasakları

## 1. Kapsam ve sonuç

| Madde | Durum |
|---|---|
| §5 üçlü ortak yön kuralı (TAM uyum şart) | **TAMAMLANDI** |
| §5.1 geçerli LONG/SHORT tanımı | TAMAMLANDI (saf modül) |
| §5.2 2/3 çoğunluk YASAK | **YAPISAL OLARAK YOK** (`ok` yalnız `all(...)` tam-uyum koşuluyla üretilir; kısmi uyumdan yön türeten dal bulunmaz) |
| §5.3 puan yüksekliği yön uyuşmazlığını geçersiz kılamaz | TAMAMLANDI (kalite YALNIZ tam uyum ÜZERİNDE eşik; test 05b) |
| §5.4 üç TF aynı karar döngüsü + ret koşulları (14 durum) | TAMAMLANDI (decision_cycle_id + decision_cutoff + mum bütünlüğü) |
| §5.5 bypass yasağı (eski H1-only/legacy/fallback) | TAMAMLANDI (üç katmanlı zorlama + jeton) |
| §9.1 16 sinyal testi | **26 test GEÇTİ** (16 zorunlu + 10 sözleşme kenarı) |
| §10.2 sırası (sinyal → aday → ENTRY) | İZLENDİ (sinyal testleri önce, entegrasyon sonra) |

**Tam suit: 2025 passed / 0 failed / 98 skipped** (önceki 1983 + 42 yeni;
7 numpy dosyası venv'de numpy olmadığından hariç — bilinen istisna).
flake8 `--max-line-length=100`: değişen dosyalarda bazla birebir (36);
yeni dosyalarda **0** ihlal.

## 2. Mimari — üç katmanlı zorlama

```
strategy_tick ──► decision_cycle_id=SC{n} + decision_cutoff=now
                    │
canary_tf_gate.py (SAF MODÜL — ağ/durum YOK)
  evaluate_triple_direction(evidence_by_tf, symbol, direction, now,
                            cycle_id, cutoff) → {ok, reasons, audit}
                    │
  KATMAN 1  try_entry engel aşaması: kanıt (çağıran VEYA sağlayıcı)
            değerlendirilir; RET → BD_RETRYABLE_BLOCK (geri alınabilir —
            sonraki döngüde YENİ kanıtla yeniden değerlendirilir),
            rec["tf_gate"] = {ok, reasons, audit} (§5.5 kanıt zinciri)
                    │
  KATMAN 2  _final_entry_gate (flock KRİTİK BÖLÜM İÇİNDE): AYNI kanıt
            üzerinde saf YENİDEN değerlendirme — kanıt yeniden FETCH
            edilmez (karar döngüsü kesiti; TOCTOU kapalı)
                    │
  KATMAN 3  _entry_submission_guard jetonu: try_entry kritik bölümünde
            YALNIZ tam geçişten sonra yazılır (`tfgate:{symbol}` =
            "yön|döngü|zaman"); sembol+yön kapsamlı, TTL 120 sn.
            Jeton yok/eski/yön uyuşmaz → EntryNotAuthorized("TF_GATE")
            → ENTRY sınıfı emir FİZİKSEL olarak ÇIKMAZ
```

Emir gönderimi zaten tek hunidir (`_submit_exchange_order` — E6 statik
kanıt); üçüncü katman bu huninin ENTRY sınıfına jeton şartı ekler.
Gönderime ulaşan HİÇBİR kod yolu (eski H1-only / legacy / fallback /
gelecek) kanıtsız ENTRY gönderemez.

## 3. Mod sözleşmesi (operatör kararı gereken nokta)

| Kurulum | tf_gate_mode | Davranış |
|---|---|---|
| **Üretim** (`canary_runner.py`) | geçirMEZ → **REQUIRED** | kapı ZORUNLU; kapatma bayrağı YOK (§5.5) |
| Test fabrikası (`make_canary`) | varsayılan **OFF** | yalnız eski suit senaryoları; REQUIRED senaryoları açıkça ister |

Statik kanıt: `canary_runner.py` içinde `tf_gate_mode` ADI GEÇMEZ
(test_tf_gate_integration_20261210.py::test_canary_runner_does_not_pass_
tf_gate_mode). Bilinmeyen mod → ValueError (sessiz yok sayma yok).

**Operatör notu 1 — REQUIRED + sağlayıcı yok:** canary_runner şu an
`tf_evidence_provider` BAĞLAMAZ. Bu bilinçli ve mandate'in amaçladığı
davranıştır: TF kanıtı üreten karar katmanı (15m/1h sinyal tanımı +
parametreler) Aşama 6 / Brain V2 kalibrasyon kararıdır — rastgele sinyal
tanımı icat EDİLMEDİ. Sonuç: REQUIRED modda ve sağlayıcı bağlanana kadar
girişler fail-closed BLOKE kalır (kanıt YOK → ret). Bu, canlıya almanın
ÖN KOŞULUDUR, bir kusur DEĞİLDİR.

**Operatör notu 2 — auto_trader.py kapsam DIŞI:** `auto_trader.py`
Hummingbot üzerinden çalışan, canary kapılarından GEÇMEYEN ayrı bir
bottur; üçlü yön kuralı onu kapsamaz. Üretimde çalışır durumdaysa bu
ayrı bir operatör karar konusudur (Aşama 12 raporunda da belirtilir).

## 4. Ret koşulları (hepsi kanıtlandı — §5.4)

Döngü damgası: kimlik yok / kanıt farklı döngüden / cutoff uyuşmaz /
eski taşıma (>600 sn) / gelecek cutoff. Sinyal: hesaplama hatası
(indikatör/strateji), NEUTRAL/NO_SIGNAL/INVALID yön. Mum bütünlüğü:
kapanmamış, cutoff sonrası kapanan (look-ahead), bozuk süre, stale
(2× aralık), seri süreklilik kanıtı yok (gap — fail-closed). Yön:
tek TF uyuşmazlığı (kalite 100 olsa bile). Kalite tabanı: Aşama 5'te
taban YOK (mekanizma test edildi; taban değerleri Aşama 6 kalibrasyonu).

## 5. Test kanıtları

**tests/test_tf_gate_signals_20261210.py — 26 test (talimat 9.1'in 16
maddesi + 10 kenar):** LLL/SSS geçiş; SLL/LSL/LLS ret; puan-100-ret;
SSN/NO_SIGNAL/INVALID ret; eksik 4h; stale 1h; kapanmamış mum; gap +
kanıtsız seri; farklı cycle; eski taşıma; farklı cutoff; indikatör/
strateji hatası; look-ahead; gelecek cutoff; bozuk mum; kalite tabanı
(mekanizma); taban yokken geçiş; özet yardımcıları.

**tests/test_tf_gate_integration_20261210.py — 16 test:**
- fail-closed: kanıt+sağlayıcı yok → BLOKE, POST YOK; sağlayıcı
  istisnası → BLOKE + TF_GATE_PROVIDER_ERROR kalıcı olay
- TAM uyum: LLL → FILLED + POST + jeton yazımı + §5.5 audit zinciri
- uyuşmazlık: LLS → BLOKE; YENİ döngüde LLL → FILLED (retryable)
- sağlayıcı sözleşmesi: imza (symbol, direction, now, cycle, cutoff)
- NİHAİ kapı jetonu: yok/yön-uyuşmaz/TTL-aşımı → EntryNotAuthorized
  ("TF_GATE"); taze+yön-uyumlu jeton → POST çıkar (pozitif yol)
- bypass yasağı: legacy çağıran (cycle yok) geçerli kanıtla bile
  BLOKE; eski H1 strateji döngüsü GERÇEK flip sinyali üretse bile TF
  kanıtsız giriş AÇAMAZ (BLOK31 beyaz-kutu flip fixture'ı)
- mod sözleşmesi: LiveCanary varsayılan REQUIRED (canary_runner statik
  kanıt); make_canary varsayılan OFF; bilinmeyen mod ValueError

**Regresyon onarımı:** test_blok28_1_loops.py (restart) +
test_multiprocess_two_slot_atomicity_20261202.py doğrudan LiveCanary
kuruyorlardı → yeni REQUIRED varsayılanı giriş senaryolarını bloke
ediyordu. Bu testler TF kapısını DEĞİL restart/atomiklik katmanını
ölçer → `tf_gate_mode=TF_GATE_OFF` eklendi (açık gerekçe yorumuyla;
TF katmanı ayrı dosyada kanıtlanır). make_canary'lı 1983 senaryo zaten
fabrika varsayılanı OFF'la korunuyor.

## 6. Değişen dosyalar

| Dosya | Değişiklik |
|---|---|
| `canary_tf_gate.py` | YENİ — saf modül (değerlendirme + jeton anahtarı + mod sabitleri) |
| `canary_live.py` | `__init__` (tf_gate_mode/tf_evidence_provider + doğrulama), `_tf_gate_required`, `_tf_gate_verdict`, try_entry (imza + KATMAN 1 + kritik bölümde jeton), `_final_entry_gate` (KATMAN 2), `_entry_submission_guard` (KATMAN 3), strategy_tick (SC{n} kimliği + cutoff aktarımı), `_brain_tick`/`_apply_brain_decision` (aktarım) |
| `tests/blok28_1_fake.py` | make_canary: tf_gate_mode (varsayılan OFF, yalnız test fabrikası) + tf_evidence_provider |
| `tests/test_tf_gate_signals_20261210.py` | YENİ — 26 sinyal testi |
| `tests/test_tf_gate_integration_20261210.py` | YENİ — 16 entegrasyon testi |
| `tests/test_blok28_1_loops.py`, `tests/test_multiprocess_two_slot_atomicity_20261202.py` | TF kapısı katmanını test etmeyen senaryolara tf_gate_mode=OFF |

## 7. Güvenlik duruşu (DEĞİŞMEDİ)

- STRATEGY_NO_GO sürüyor; push/merge/deploy YOK; canlı VPS/Binance/
  servis/emir/pozisyon/DB üzerine HİÇBİR işlem yapılmadı.
- Testler tamamen FakeExchange + geçici DB (gerçek Binance API'ye emir
  gönderen kod ÇALIŞTIRILMADI; kanıt sözleşmesi: post_calls).
- Risk parametreleri (Aşama 8) DOKUNULMADI: kaldıraç, boyut, 5/10 USDT
  zarar limitleri, cap 2, ENTRY_PAUSE, HALT, grant, CostGate eşikleri.
- H1 reversal çıkışı ve mevcut stop-loss/SAFE_EXIT/acil çıkışlar
  ZAYIFLATILMADI (Aşama 7 kapsamında; kullanıcı onayı olmadan
  değiştirilmez).

## 8. Sıradaki adımlar

- **Aşama 6 (P1):** tam evren taraması + kalite puanlama + en iyi aday
  seçimi (9.2'nin 8 testi); üçlü yön ZORUNLU ön filtre; sağlayıcının
  sinyal tanımı/parametreleri burada kalibre edilir.
- **Aşama 7 (P2):** kâr realizasyonu araştırması (OFF/SHADOW; H1
  reversal çıkışının üçlü kuralla ilişkisi raporlanır).
- **Aşama 12:** CANARY_FULL_AUDIT_15M_1H_4H_REPORT.md — operatör notları
  1-2 ve "REQUIRED + sağlayıcı yok → girişler fail-closed" burada da
  açıkça yer alacak.
