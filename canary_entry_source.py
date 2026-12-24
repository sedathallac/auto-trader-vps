"""GİRİŞ karar kaynağı etiketleri — canary_live / canary_brain_runner /
canary_runner arasındaki TEK sözleşme noktası.

P0 ULTRA (BÖLÜM F, 2026-12-14) ile "v2" (Academic V2 kompozit) kaynağı
eklenmişti. OPERATÖR KARARI 2026-12-23: V2 arşive kaldırıldı
(archive/v2/) — araştırma kabulü RED (placebo kritik FAIL; SUPPORTED
faktör 0/28) ve weights artefaktı üretilemez durumdaydı (C3/C7).
"v2" etiketi bilinçli olarak TANINMAYAN değer olarak reddedilir:
sessizce legacy'ye geri düşüş YOK (fail-closed; signal_source K1
deseni). Yeni karar kaynakları (ör. HYP-031) buraya AÇIKÇA eklenmeli
ve iki süreç (brain runner + canary_live) AYNI etiketi okumalı.
"""
from __future__ import annotations

ENTRY_SOURCE_LEGACY = "legacy"
# HYP-031 (2026-12-24): haftalık kesitsel momentum (mom+max+turn kompozit,
# kartil long/short) — kilitli prereg
# research/prereg_hyp031_mommax_turn_20261223.json; hesap modülü
# canary_hyp031.py (parametreler DONMUŞ; spec sapması = kabul RED).
ENTRY_SOURCE_HYP031 = "hyp031"

# Geçerli giriş karar kaynakları (canary_live + canary_brain_runner
# kurulum doğrulaması bu kümenin DIŞINA hızlı hata verir).
ENTRY_SOURCES = ("legacy", ENTRY_SOURCE_HYP031)

# Arşive kaldırılan kaynaklar — bilinçli RED, ayrı hata iletisiyle
# (operatör CANARY_ENTRY_SOURCE'i bilinçli güncellemeli).
ARCHIVED_ENTRY_SOURCES = ("v2",)


def validate_entry_source(value: str) -> str:
    """Giriş kaynağı etiketini doğrular; geçerliyse aynen döner.

    Arşivlenmiş değer → açık reddetme iletisi (nereye bakacağını
    söyleyen); bilinmeyen değer → genel hata. Her ikisi de ValueError
    (kurulumda hızlı hata — sessiz varsayılan dönüş YOK)."""
    if value in ARCHIVED_ENTRY_SOURCES:
        raise ValueError(
            f"entry_source={value!r} ARŞİVE KALDIRILDI (operatör kararı "
            "2026-12-23; archive/v2/) — CANARY_ENTRY_SOURCE'i "
            f"güncelleyin (geçerli: {', '.join(ENTRY_SOURCES)}). "
            "Legacy'ye sessiz geri düşüş YOK (fail-closed).")
    if value not in ENTRY_SOURCES:
        raise ValueError(
            f"bilinmeyen entry_source: {value!r} "
            f"({', '.join(ENTRY_SOURCES)} olmalı)")
    return value
