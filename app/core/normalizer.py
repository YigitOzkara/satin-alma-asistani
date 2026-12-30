"""Birim normalizasyon ve Türkçe metin katlama araçları."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Optional, Tuple

_TR_FOLD_MAP = str.maketrans(
    {
        "İ": "i",
        "I": "i",
        "ı": "i",
        "Ş": "s",
        "ş": "s",
        "Ğ": "g",
        "ğ": "g",
        "Ü": "u",
        "ü": "u",
        "Ö": "o",
        "ö": "o",
        "Ç": "c",
        "ç": "c",
        "²": "2",
    }
)


def fold_tr(text: str) -> str:
    """Türkçe karakterleri güvenli biçimde küçük harfe ve ASCII karşılıklarına dönüştürür."""
    if not text:
        return ""
    return re.sub(r"\s+", " ", text.translate(_TR_FOLD_MAP).lower()).strip()


def canonicalize_unit(raw_unit: str) -> Tuple[Optional[str], float]:
    """Ham birim metnini (kanonik_birim, dönüşüm_katsayısı) çiftine çevirir.

    Kanonik birimler: adet, kg, m2, paket
    Bilinmeyen birimlerde (None, 1.0) döndürür.
    """
    u = fold_tr(raw_unit).strip(" .()")
    if not u:
        return None, 1.0

    # Doğrudan eşleştirmeler
    if u in {"adet", "ad", "pcs", "pc", "parca", "tane", "takim", "set", "boy", "unit", "ea"}:
        return "adet", 1.0
    if u in {"kg", "kilogram", "kilo"}:
        return "kg", 1.0
    if u in {"g", "gr", "gram"}:
        return "kg", 0.001
    if u in {"ton", "t"}:
        return "kg", 1000.0
    if u in {"m2", "m^2", "metrekare", "sqm"}:
        return "m2", 1.0
    if u in {"paket", "pkt", "kutu", "koli", "torba", "cuval", "kova", "teneke", "rulo", "bag", "bidon"}:
        return "paket", 1.0

    # Kısmi kontrol (ör. "50 kg torba" gibi bileşik alan gelirse)
    if "m2" in u or "metrekare" in u:
        return "m2", 1.0
    if "kg" in u or "kilo" in u:
        return "kg", 1.0
    if "adet" in u or "pcs" in u:
        return "adet", 1.0
    if any(k in u for k in ("paket", "kutu", "koli", "torba", "cuval", "kova", "rulo")):
        return "paket", 1.0

    return None, 1.0


def _parse_tr_number(raw: str) -> Optional[float]:
    s = raw.strip()
    if not s:
        return None
    # Hem nokta hem virgül varsa son görülen ondalık ayraçtır
    if "," in s and "." in s:
        if s.rfind(",") > s.rfind("."):
            s = s.replace(".", "").replace(",", ".")
        else:
            s = s.replace(",", "")
    elif "," in s:
        s = s.replace(",", ".")
    try:
        val = float(s)
        return val if val > 0 else None
    except ValueError:
        return None


_HINT_PATTERNS = [
    ("m2", re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:m2|m²|m\^2|metrekare)\b", re.IGNORECASE)),
    ("kg", re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:kg|kilogram|kilo)\b", re.IGNORECASE)),
    ("g", re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:gr|gram|g)\b", re.IGNORECASE)),
    ("adet", re.compile(r"(\d+(?:[.,]\d+)?)\s*(?:adet|ad\.|pcs|parca|parça|tane)\b", re.IGNORECASE)),
]


def extract_pack_hint(text: str, target_unit: Optional[str] = None) -> Tuple[Optional[str], Optional[float]]:
    """Ürün başlığından paket içi miktar/ağırlık/alan bilgisini yakalar (ör: '50 kg', '1,44 m2', '100 adet')."""
    if not text:
        return None, None
    folded = fold_tr(text)

    if target_unit == "kg":
        m = _HINT_PATTERNS[1][1].search(folded)
        if m:
            val = _parse_tr_number(m.group(1))
            if val:
                return "kg", val
        m_g = _HINT_PATTERNS[2][1].search(folded)
        if m_g:
            val = _parse_tr_number(m_g.group(1))
            if val:
                return "kg", val * 0.001

    if target_unit == "m2":
        m = _HINT_PATTERNS[0][1].search(folded)
        if m:
            val = _parse_tr_number(m.group(1))
            if val:
                return "m2", val

    if target_unit == "adet":
        m = _HINT_PATTERNS[3][1].search(folded)
        if m:
            val = _parse_tr_number(m.group(1))
            if val:
                return "adet", val

    # Genel arama (m2 -> kg -> adet)
    for unit_key, pat in _HINT_PATTERNS:
        m = pat.search(folded)
        if m:
            val = _parse_tr_number(m.group(1))
            if val:
                if unit_key == "g":
                    return "kg", val * 0.001
                return unit_key, val

    return None, None


@dataclass
class NormalizationResult:
    normalized_unit: Optional[str]
    normalized_unit_price: Optional[float]
    unit_warning: bool
    unit_warning_reason: str = ""
    effective_pack_size: Optional[float] = None


def format_tl_unit(unit: Optional[str]) -> str:
    if not unit:
        return "TL/?"
    return f"TL/{unit}"


def canonical_requested_quantity(quantity: float, requested_unit: str) -> Tuple[Optional[str], float]:
    """Talep edilen miktarı kanonik birime çevirir (ör: 5 ton -> ('kg', 5000.0))."""
    canon, factor = canonicalize_unit(requested_unit)
    return canon, float(quantity) * factor


def normalize_offer_price(
    requested_unit: str,
    raw_price: Optional[float],
    offer_unit: str,
    pack_size: Optional[float],
    product_title: str = "",
) -> NormalizationResult:
    """Ham teklif fiyatını talep edilen birime göre normalize birim fiyata dönüştürür.

    Dönüşüm belirsiz veya uyumsuzsa unit_warning=True döner.
    """
    if raw_price is None or raw_price <= 0:
        return NormalizationResult(
            normalized_unit=None,
            normalized_unit_price=None,
            unit_warning=True,
            unit_warning_reason="Geçerli ham fiyat bulunamadı.",
        )

    req_canon, _ = canonicalize_unit(requested_unit)
    off_canon, off_factor = canonicalize_unit(offer_unit)

    if req_canon is None:
        return NormalizationResult(
            normalized_unit=None,
            normalized_unit_price=None,
            unit_warning=True,
            unit_warning_reason=f"Talep birimi ('{requested_unit}') standart değil; birim uyarısı.",
        )

    if off_canon is None:
        return NormalizationResult(
            normalized_unit=req_canon,
            normalized_unit_price=None,
            unit_warning=True,
            unit_warning_reason=f"Teklif birimi ('{offer_unit}') tanınamadı; manuel kontrol gerekli.",
        )

    # 1) Doğrudan aynı kanonik birim (adet-adet, kg-kg/g/ton, m2-m2, paket-paket)
    if req_canon == off_canon:
        qty = (pack_size if pack_size and pack_size > 0 else 1.0) * off_factor
        if qty <= 0:
            return NormalizationResult(
                normalized_unit=req_canon,
                normalized_unit_price=None,
                unit_warning=True,
                unit_warning_reason="Paket/miktar katsayısı sıfır veya geçersiz.",
            )
        # Eğer talep 'paket' ve teklif 'kutu' gibi farklı ambalaj ismi ise ama ikisi de paketse uyarısız dön
        return NormalizationResult(
            normalized_unit=req_canon,
            normalized_unit_price=round(raw_price / qty, 4),
            unit_warning=False,
            effective_pack_size=round(qty, 4),
        )

    # 2) Teklif 'paket' (torba, kutu, koli, kova vb.), talep ise kg / m2 / adet -> paket içi miktar ara
    if off_canon == "paket" and req_canon in {"kg", "m2", "adet"}:
        if pack_size and pack_size > 0 and pack_size != 1.0:
            return NormalizationResult(
                normalized_unit=req_canon,
                normalized_unit_price=round(raw_price / pack_size, 4),
                unit_warning=False,
                effective_pack_size=round(pack_size, 4),
            )
        hint_unit, hint_val = extract_pack_hint(product_title, target_unit=req_canon)
        if hint_unit == req_canon and hint_val and hint_val > 0:
            return NormalizationResult(
                normalized_unit=req_canon,
                normalized_unit_price=round(raw_price / hint_val, 4),
                unit_warning=False,
                effective_pack_size=round(hint_val, 4),
            )
        # Belirsiz paket içi dönüşüm -> uyarıyla işaretle
        return NormalizationResult(
            normalized_unit=req_canon,
            normalized_unit_price=None,
            unit_warning=True,
            unit_warning_reason=(
                f"Talep '{req_canon}' ancak teklif '{offer_unit}' olarak geldi ve "
                f"içerik ({req_canon}) net belirlenemedi."
            ),
        )

    # 3) Talep 'paket', teklif 'kg'/'m2'/'adet' -> ürün başlığında paket miktarı yoksa belirsiz
    if req_canon == "paket" and off_canon in {"kg", "m2", "adet"}:
        if pack_size and pack_size > 0 and pack_size != 1.0:
            return NormalizationResult(
                normalized_unit="paket",
                normalized_unit_price=round(raw_price * pack_size, 4),
                unit_warning=False,
                effective_pack_size=round(pack_size, 4),
            )
        return NormalizationResult(
            normalized_unit="paket",
            normalized_unit_price=None,
            unit_warning=True,
            unit_warning_reason=(
                f"Talep 'paket', teklif '{offer_unit}' biriminde; paket içi adet/ağırlık belirsiz."
            ),
        )

    # 4) Uyumsuz birimler (ör. m2 vs kg, adet vs kg, vb.)
    return NormalizationResult(
        normalized_unit=req_canon,
        normalized_unit_price=None,
        unit_warning=True,
        unit_warning_reason=(
            f"Birim uyumsuzluğu: talep '{req_canon}', teklif '{offer_unit}' ({off_canon})."
        ),
    )
