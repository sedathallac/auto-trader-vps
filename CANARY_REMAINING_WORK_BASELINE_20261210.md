# CANARY KALAN İŞLER — BAŞLANGIÇ DOĞRULAMASI (BASELINE)

Görev: "FUTURES CANARY — kalan aşamaları tamamlama talimatı" (kullanıcı
mesajı; diskte ayrı `CANARY_REMAINING_WORK_COMPLETION_TASK.md` YOKTUR —
talimat metni bu oturumun girdisidir). Tarih: 2026-12-10.

## 1. Repository / branch / HEAD / remote / status

- **Bulgu (kritik, ortam):** oturum başında `~/` altında HİÇBİR canary
  repo/çalışma ağacı YOKTU. `~/canary-finalize-20261203` (ana repo) ve
  `~/canary-pointintime-20261206` (aktif worktree) dahil TÜM canary-*
  dizinleri 2026-12-10 04:48:54'te GNOME Trash'a taşınmış
  (`~/.local/share/Trash/info/*.trashinfo` kanıtı). Trash'taki
  orijinallere DOKUNULMADI.
- **Kurtarma (yıkıcı olmayan):** her iki ağaç `cp -a` ile
  `~/canary-remaining-20261210/` altına KOPYALANDI; kopyalarda bozulan
  iki mutlak-yol git işaretçisi onarıldı (worktree `.git` dosyası +
  `.git/worktrees/.../gitdir`). Orijinaller Trash'ta değişmedir.
- **Çalışma ağacı:** `~/canary-remaining-20261210/canary-pointintime-20261206`
- **Branch:** `audit/full-15m-1h-4h-20261209`
- **HEAD:** `5676c55` — "docs(stage5): Aşama 5 checkpoint raporu — üçlü yön kapısı"
- **remote:** `origin → https://github.com/sedathallac/auto-trader-vps.git`
  (fetch/push; bu görevde KULLANILMADI — push yasak)
- **git status:** TEMİZ (porcelain boş; stash yok)
- **Commit zinciri (HEAD'den geriye):** 5676c55 → 23e054b → b3e5de8 →
  6f9d406 → 18eb309 → 0ec205d → 1977f04 → ea870cf → f8ed040 → 8317708 →
  8f52527 (R3B) → …
- Diğer worktree'ler (Trash'ta, `prunable`): canary-baseline-20261205
  @153afb6 (detached), canary-costgate-5.1-20261204 @2748702
  [fix/stop-integrity-5.4], canary-lossfix-20261205 @f86b6fc, 
  canary-stage55-worktree @207e1f9 [stage-5.5-entry-authorization].

## 2. Önceki checkpoint dosyaları — MEVCUT (VERIFIED)

Worktree kökünde üçü de bulundu:
- `CANARY_P0_CHECKPOINT_20261210.md` (dal @1977f04 raporu)
- `CANARY_STAGE4_LIFECYCLE_CHECKPOINT_20261210.md`
- `CANARY_STAGE5_TF_GATE_CHECKPOINT_20261210.md`

## 3. Dökümdeki commit'lerin HEAD'de varlığı (VERIFIED)

Bildirilen 9 commit'in TAMAMI `audit/full-15m-1h-4h-20261209` zincirinde:

| Aşama | Commit | Konu | Durum |
|---|---|---|---|
| 2+3 | f8ed040 | canary_exchange -2015 geri çekilme | zincirde ✓ |
| 2+3 | ea870cf | canary_live exception sertleştirme + R3 sıralaması | zincirde ✓ |
| 2+3 | 1977f04 | 18 senaryolu P0 test suiti + fake enjeksiyonlar | zincirde ✓ |
| 2+3 | 0ec205d | P0 checkpoint raporu | zincirde ✓ |
| 4 | 18eb309 | startup SIZE_MISMATCH anında latch | zincirde ✓ |
| 4 | 6f9d406 | Stage 4 checkpoint | zincirde ✓ |
| 5 | b3e5de8 | canary_tf_gate.py saf üçlü yön modülü | zincirde ✓ |
| 5 | 23e054b | üç katmanlı zorlama (live entegrasyon) | zincirde ✓ |
| 5 | 5676c55 | Stage 5 checkpoint | HEAD ✓ |

## 4. Çalışma ağacının korunması

- Trash'taki orijinaller salt-okunur kanıt olarak bırakıldı (değişiklik
  YOK; sadece okundu).
- Tüm yeni iş KOPYA worktree üzerinde; mantıksal commit yapılacak,
  push/merge YOK.
- `~/canary-realdata-20261205` veri paketi de Trash'taydı; testlerin
  mutlak-yol bağımlılığı (`~/canary-realdata-20261205/pipeline_full/...`)
  için geçici SİMLİNK kuruldu (orijinal Trash'ta duruyor, silinmedi).

## 5. Önceki test sonuçları — YALNIZ RAPORLANMIŞ KANIT

Önceki dökümdeki sayılar bu bölümde rapor edilen kanıtlardır; bu oturumda
yeniden koşulan testler §6'da ayrıca verilir:
- Stage 2+3: 18/18 yeni suit; 40/40 ilişkili; tam suit 1979/0 (numpy hariç)
- Stage 4: 4/4 (S1-S4); 93/93 aile; tam suit 1983/0 (numpy hariç)
- Stage 5: 26+16=42/42; tam suit 2025/0 (numpy hariç)

## 6. YEDİ NumPy bağımlı test dosyası — bu oturumda KOŞULDU

Dosyalar ve önceki hariç tutulma nedeni: bot-tooling venv'de numpy YOK;
proje requirements'larında numpy TANIMLI DEĞİL (grep: requirements.txt,
requirements-futures-canary.txt — kapsam dışı). Ancak testlerin kendi
koşum başlıkları `/usr/bin/python3` (numpy 1.26; repo kökünden) ile
koşmayı öngörüyor — sistem Python 3.12.3 + numpy 1.26.4 + pytest 9.2.0
MEVCUT ve İZOLE yerel ortamdır (kurulum YAPILMADI; bot-tooling venv'ye
ve üretime DOKUNULMADI).

| # | Dosya | Sonuç (/usr/bin/python3 -m pytest) |
|---|---|---|
| 1 | tests/test_ess_block_dependency_20261207.py | passed |
| 2 | tests/test_ess_sensitivity_20261207.py | passed |
| 3 | tests/test_family_fwer_calibration_20261207.py | passed |
| 4 | tests/test_power_assumptions_20261207.py | passed |
| 5 | tests/test_realdata_placebo_calibration_20261207.py | passed |
| 6 | tests/test_realdata_placebo_r2_calibration_20261207.py | passed* |
| 7 | tests/test_signal_count_only_20261207.py | passed |

**Toplam: 45 passed / 0 failed / 8 skipped / 1 xfailed (~5 dk).**

\* İlk koşuda 1 FAILED: `FileNotFoundError:
~/canary-realdata-20261205/pipeline_full/dev_holdout_split_manifest_v2_
20261207.json` — VERİ dizini Trash'a taşınmıştı (kod hatası değil).
Symlink sonrası aynı test **342.75 sn'de passed**. `test_realdata_
placebo_r2_calibration` tek başına ~5.7 dk sürer (FWER tek-atış simülasyonu).

Not: `~/canary-realdata-20261205` içindeki veri kanıt zinciri için
kritik JSON'lara erişim symlink üzerinden sağlandı; symlink görev
sonunda kaldırılmayacak (operatör Trash'taki orijinalleri geri
yükleyene dek test koşularının çalışabilirliği için) — kaldırma
operatör kararıdır.

## 7. Bu oturumun yeni bağımsız doğrulamaları (bölüm 3 ön bulguları)

- P0 suiti + Stage 4 latch suiti: **22/22 passed** (2.66 sn)
- R3/R3B aileleri (risk_exit, total_halt, safe_exit, fail_closed):
  **85 passed + 11 subtests** (21.53 sn)
- ea870cf ve f8ed040 diff'leri satır satır okundu — P0-5…P0-13
  değişikliklerinin kod düzeyinde varlığı doğrulandı (ayrıntı nihai
  raporda madde madde).
- **YENİ GAP kapatıldı:** talimat §3.2'nin "-2011 dışı BinanceApiError'da
  körlemesine EXIT POST yok" iddiası HİÇBİR testle kanıtlanmamıştı →
  `tests/test_exit_query_regression_20261210.py` (5 test: R1 -2011 kurtarma
  yolu, R2/R2b -2015/-1003 körlemesine POST yok + EXIT_QUERY_API_ERROR,
  R3 EU bekle politikası, R4 AST tabanlı except-gölgeleme statik taraması).
  **5/5 passed**; R4 mutasyon testi orijinal regresyon desenini yakalıyor.

## 8. Tam suit (bu oturum, taze koşu)

Kuşuluyor (bot-tooling venv, numpy'siz 143 dosya): sonuç tamamlandığında
nihai raporda güncellenecek. Önceki rapor: 2025/0/98 skip.

## 9. Sınırlar

- Canlı VPS/Binance/servis/emir/pozisyon/DB'ye DOKUNULMADI.
- push/merge/deploy YAPILMADI.
- STRATEGY_NO_GO duruşu DEĞİŞMEDİ.
