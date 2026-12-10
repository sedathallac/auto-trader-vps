# CANARY — BÖLÜM 1: CANLI HESAP DURUMU VE DEFTER-BORSA MUTABAKATI (2026-12-10/11)

Operatör talimatı v2 §1 kapsamı. Tüm sorgular **salt-okunur**; hiçbir
POST/PUT/DELETE yapılmadı, VPS'e/DB'ye hiçbir şey yazılmadı, anahtar
içeriği hiçbir çıktıda görünmedi.

**Sonuç etiketi: VERIFIED_LOCAL** (kod + salt-okunur kanıt; VERIFIED_RUNTIME
deploy olmadığı için tanımlı değil).

## 1. Sonda yöntemi (güvenlik)

- `canary_exchange.BinanceFuturesClient` üzerine **ReadOnlyProbe** sarmalayıcısı:
  `new_order`/`new_algo_order`/`cancel_order`/`cancel_algo_order` override ile
  çağrılırsa PATLAR; `_request` katında `http_method != "GET"` reddi →
  mutasyon ucu **fiziksel olarak imkânsız** (talimat §1 "POST/PUT/DELETE
  mümkün olmasın").
- Tüm istekler stdout'a `REQ GET <path>` satırlarıyla loglandı
  (imza/anahtar ASLA basılmadı).
- Anahtar: yerel shell env anahtarı **-2015 Invalid API-key** verdi (2026-12-09
  rotasyonunda iptal edilen eski anahtar — bilinen durum). Sonda VPS'te,
  servisin kendi ortam dosyasından (`/etc/futures-canary/canary.env`,
  root:600, ssh=root) **yalnız sonda süreci içinde** okundu; dosya içeriği
  aktarılmadı/loglanmadı.
- Defter: `sqlite3` URI `mode=ro` (VPS'te yazma bağlantısı kurulamaz).

Kanıt dosyaları (yerel): `~/canary-opcheck-20261210/` —
`vps_probe_stdout.txt`, `canary_flows_stdout.txt`, `ledger_stdout.txt`,
`reconciliation_report.json`.

## 2. Canlı hesap durumu (imzalı GET, 2026-12-11 ~00:0x UTC)

| Kontrol | Sonuç | Operatör bildirimi | Tutarlı? |
|---|---|---|---|
| Açık pozisyon (`/fapi/v2/positionRisk`, positionAmt≠0) | **0** | 0 | ✓ |
| Açık normal emir (`/fapi/v1/openOrders`) | **0** | 0 | ✓ |
| Açık algo/koruma emri (`/fapi/v1/openAlgoOrders`) | **0** | 0 | ✓ |
| USDT cross cüzdan | 3490.61384609 | — | (bağlam) |

**Fark YOK → durma koşulu tetiklenmedi.**

## 3. Defter-borsa mutabakatı (elle kapatılan poz5 PENGU + pos6 VIRTUAL)

Operatör elle kapatışı: 2026-12-10 23:46:07 UTC (borsa fill ts
1796919970472/476). Botun risk döngüsü kapanışları **kendiliğinden
mutabıklaştırmış** (risk_events: 2× POSITION_CLOSED, 2× PROTECTION_VERIFIED;
live_positions: protection_status=PROTECTION_CANCELED,
exit_status=EXIT_CONFIRMED).

| Alan | PENGUUSDT (pos5, SHORT 5989) | VIRTUALUSDT (pos6, SHORT 71) |
|---|---|---|
| Defter durumu | CLOSED | CLOSED |
| exit_ts eşleşmesi | ✓ (1796919970476) | ✓ (1796919970472) |
| exit_px farkı (defter−borsa) | 0.0 | 0.0 |
| realized farkı | 0.0 | 0.0 |
| giriş komisyonu farkı | 0.0 (CONFIRMED, fill defterinden) | 0.0 (CONFIRMED) |
| çıkış komisyonu farkı | 0.0 | 0.0 |
| funding farkı (6 events) | 0.0 | 0.0 |
| **Net sonuç (borsa)** | **+0.25823918 USDT** | **+0.31065614 USDT** |

**ALL_RECONCILED = true** — düzeltme önerisi gerekmiyor (DB'ye yazma
zaten yapılmadı). Elle kapanışların birleşik net etkisi: **+0.56889532 USDT**.

## 4. Kümülatif kayıp / HALT sayacı

- `total_net_loss` **depolanan sayaç değil**, `positions` tablosunun tamamından
  (kapalı dahil) canlı hesaplanır: realized + funding − giriş/çıkış komisyonu.
- **Manuel kapanış sonucu sayaca DÂHİL**: evet. pos5+pos6 net +0.5689 USDT
  sayaçta yer alıyor (iyileştirici yönde).
- Defter kümülatif net (pos1–6): **−0.79309886 USDT** (MAX_CANARY_NET_LOSS
  eşiğinin çok altında; HALT tetiklenmedi).
- `halt_state=CANARY_ACTIVE`, `canary_state.status=ACTIVE`.
- **Bilinçli not (eski dönem)**: pos1–4 `entry_comm=0, status=UNKNOWN`
  (Aşama 5.2 öncesi) — bu dört eski pozisyonun giriş komisyonu sayaçta YOK;
  kümülatif kayıp hafif **alttahmin** edilir (düzeltilmesi DB yazımı gerektirir
  → operatör onayına; önerilmez, değer küçük).

## 5. Ek gözlem (P0-A canlı kanıtı — bu görevin konusu)

`live_state`: `entry_paused=1`, `entry_auth_state.authorized=0`.
risk_events'te **21× ENTRY_PAUSED**, tümü "monitor ... git:commit=beklenmeyen
commit d50fec2e515a != 8f52527faea7" gerekçeli, her 15 dakikada bir
(systemd timer her çalışmada yeni pid). Bu, Bölüm 1 P0-A'da çözülen
kök nedenin (monitorde sabitlenmiş eski commit beklentisi) **canlı, süregiden
kanıtıdır**. Çözüm kaynak kodda hazırlandı (deploy/release_manifest.py +
deploy/canary_monitor.py); deploy operatör onayına bağlıdır — bu raporda
hiçbir VPS değişikliği yapılmadı.

## 6. Hesap genel not

Hesapta canary dışı işlem aktivitesi de var (canary pos1–6 dışında ~33
sembolde gelir kayıtları — kullanıcının diğer botları). Canary mutabakatı
yalnız kendi pozisyonları (pos1–6) üzerinden yapıldı; canary defteriyle
birebir tutarlı.
