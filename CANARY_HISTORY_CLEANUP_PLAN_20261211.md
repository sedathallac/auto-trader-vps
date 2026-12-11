# CANARY — Git Geçmişi Güvenlik Temizliği: PLAN + KARANTİNA UYGULAMASI

Tarih: 2026-12-11 · Başlangıç: `main @ 4b051fa` · Alan: `~/canary-gates-20261211` karantina klonu
**Durum: HAZIR — REMOTE'E HİÇBİR ŞEY YAZILMADI (force-push operatör onayı bekliyor).**

## 1. Bulgular (gitleaks 8.21.2, 442 commit, 14 tespit)

| # | Kural | Commit | Dosya | Sınıflandırma |
|---|---|---|---|---|
| 1–5 | generic-api-key | `ed301332` | `.bash_history` | **GERÇEK sır** — Hummingbot REST API parolası (`HB_PASSWORD`, 5 tekrar) |
| 6–10 | curl-auth-user | `ed301332` | `.bash_history` | **GERÇEK sır** — aynı basic-auth `user:pass` (5 tekrar) |
| 11 | generic-api-key | `ed301332` | `.cache/pip/http-v2/…eth-keyfile…body` | **YANLIŞ POZİTİF** — PyPI `eth-keyfile` paket metadata'sındaki "pubkey" örnek kodu |
| 12 | generic-api-key | `ed301332` | `.config/hummingbot/binance_keys.env` | **GERÇEK sır** — Binance USDⓈ-M API key |
| 13 | generic-api-key | `ed301332` | `.config/hummingbot/binance_keys.env` | **GERÇEK sır** — Binance USDⓈ-M API secret |
| 14 | curl-auth-user | `96e64067` | `tests/test_blok12_heartbeat_identity.py` | **GERÇEK sırrın silinme diff'i** — BLOK12'de dosyadan çıkarıldı, dosya ağaçtan silindi; sır değerleri commit diff'inde kaldı. Aynı HB kimliği (#1–10 ile aynı). |

Etki kapsamı: her iki commit de **24 uzak branch'in atası**; etiket yok. `ed301332`
(10 Kas 2026) ev dizini anlık görüntüsünü yanlışlıkla commit'lemişti.

## 2. Sır durumları — iptal/rotasyon kanıtları (değerler hiçbir yerde gösterilmedi)

- **Binance anahtar çifti: İPTAL DOĞRULANDI (taze kanıt, 2026-12-11).** Sızan
  key/secret ile imzalı salt-okunur istekler: `fapi/v3/balance` → `code:-2015`,
  spot `api/v3/account` → `code:-2015` (geçersiz anahtar). 2026-12-09 rotasyonuyla
  tutarlı. Yerel `~/.config/hummingbot/binance_keys.env` aynı ANAHTARI içeriyor
  (sha256 kıyası aynı) — artık ölü kayıt; temizliği önerilir, dokunulmadı.
- **HB parolası (`furkan_admin` @ Hummingbot REST API :8000): servis ÖLÜ.**
  VPS'te :8000 dinleyen süreç YOK, HB_PASSWORD hiçbir etkin config'te tanımlı
  DEĞİL; bu makinede de servis yok. "Değiştirildi" kanıtlanamıyor (hesabın
  yaşadığı makine silinmiş). **OPERATÖRE BİLDİRİM:** eski bir makinede/container'da
  Hummingbot REST API (:8000) hâlâ çalışıyorsa o kullanıcının parolası
  değiştirilmelidir; bugünkü altyapıda erişilebilir bir uç bulunamadı.
- **Yanlış pozitif (#11):** işlem gerekmez; temizlikte path silme kapsamındadır.

## 3. Karantinada doğrulanmış temizlik prosedürü

Araç: `git-filter-repo` (bot-tooling venv). Yollar silinir, sır değerlerinin
tamamı açık sahte-placeholder ile değiştirilir (blob metin eşleştirme):

```
git filter-repo --invert-paths \
  --path .bash_history \
  --path .config/hummingbot/binance_keys.env \
  --path-glob ".cache/*" \
  --replace-text /tmp/filter-repo-secrets.txt     # 4 satır: key, secret, HB pass, user:pass
```

Kanıtlanan sonuç (`repo-history-clean` klonunda):
- gitleaks tüm ref'lerde: **0 leakage** (önce 14).
- `main` uç AĞAÇ hash'i birebir aynı (`a5e8455e…`) — çalışma içeriği BAYT bazlı değişmedi.
- Commit sayısı aynı (257); tüm branchler aynı oturumda yeniden yazılır.
- Sızan 4 değerin hiçbiri hiçbir blob'ta (`git rev-list --all` araması) yok.
- `.bash_history` / `.cache` / `binance_keys.env` geçmişten tamamen silindi.

## 4. Geri dönüş planı (REMOTE ÖNCESİ)

Tam yedek (tüm ref'ler, doğrulanmış):
`~/canary-gates-20261211/backup/pre-history-rewrite-full-20261211.bundle` (19.6 MB,
`git bundle verify` OK). Geri alma: yedek bundle'ı klonlayıp remote'a aynı
prosedürle geri push etmek.

## 5. Remote işlem gereksinimi — OPERATÖR ONAYI BEKLİYOR

Onay verilirse sırası:
1. Branch protection geçici kapatılır/gevşetilir (main force-push'a izin).
2. Temiz geçmiş force-push: `git push --force-with-lease=main:4b051fa… origin main`
   + aynı oturumda yeniden yazılmış diğer branchler (listesi ek'te) veya
   eski branchler silinip temizlerden yeniden oluşturulur.
3. GitHub eski nesneleri GC'ye bırakır ama **garanti süre vermez**; fork'lar ve
   herkesin yerel klonları eski nesneleri taşımaya devam eder. Kalıcı kaldırmak
   için GitHub Support'a talepler (repo anahtarı + commit listesi) — tek gerçekçi
   çare buydu; anahtarların iptal edilmiş olması bu riski zaten büyük ölçüde
   nötrlemiştir.
4. Koordinasyon: eski klonu olan her makine `git fetch` + yeniden klon;
   açık PR'lar rebase; VPS deploy **bundle** yöntemiyle beslendiği için
   (origin=/tmp/futures-canary.bundle) bu yeniden yazımdan ETKİLENMEZ.
5. Sonra branch protection + required status check'ler geri alınır.

Not: Force-push ONAYSIZ yapılmadı; VPS ve canlı servisler bu işten bağımsızdır.
