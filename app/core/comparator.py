"""Birim fiyat bazlı kıyaslama ve sıkı 'en ucuz kazanan' kuralı."""

from __future__ import annotations

from typing import List, Optional

from app.core.matcher import MIN_WINNER_CONFIDENCE, assess_material_match
from app.core.normalizer import normalize_offer_price
from app.models import MaterialItem, OfferResult, PriceStatus


def _has_valid_url(url: Optional[str]) -> bool:
    if not url:
        return False
    u = url.strip().lower()
    return u.startswith("http://") or u.startswith("https://")


def _has_timestamp(fetched_at: Optional[str]) -> bool:
    return bool(fetched_at and fetched_at.strip())


def evaluate_item_offers(
    item: MaterialItem,
    offers: List[OfferResult],
) -> List[OfferResult]:
    """Bir kalem için tüm teklifleri normalize eder, sıkı eşleştirir ve kazananı seçer.

    KRİTİK İŞ KURALLARI:
    - Ham fiyat değil, normalize birim fiyat (TL/adet, TL/kg, TL/m2, TL/paket) kıyaslanır.
    - Aksesuar/yan ürün veya ana kelimesi eksik başlıklar reddedilir ('Fiyat doğrulanamadı').
    - source_url veya fetched_at yoksa otomatik 'en ucuz kazanan' KESİNLİKLE işaretlenmez.
    - Otomatik tekliflerde güven skoru < 0.70 ise otomatik 'en ucuz kazanan' seçilmez.
    - Dönüşüm belirsizse 'Birim uyarısı' bayrağı atanır.
    """
    evaluated: List[OfferResult] = []
    for offer in offers:
        o = offer.model_copy(deep=True)
        o.item_id = item.item_id
        o.is_cheapest_winner = False

        if o.raw_price is None or o.status == PriceStatus.UNVERIFIED.value:
            o.normalized_unit = None
            o.normalized_unit_price = None
            o.confidence_score = 0.0
            evaluated.append(o)
            continue

        norm = normalize_offer_price(
            requested_unit=item.unit,
            raw_price=o.raw_price,
            offer_unit=o.offer_unit,
            pack_size=o.pack_size,
            product_title=o.product_title,
        )
        o.normalized_unit = norm.normalized_unit
        o.normalized_unit_price = norm.normalized_unit_price
        o.unit_warning = norm.unit_warning
        o.unit_warning_reason = norm.unit_warning_reason
        if norm.effective_pack_size is not None and (o.pack_size is None or o.pack_size == 1.0):
            o.pack_size = norm.effective_pack_size

        if o.is_manual:
            o.confidence_score = 1.0 if o.confidence_score <= 0 else o.confidence_score
            if o.unit_warning:
                o.status = PriceStatus.UNIT_WARNING.value
            else:
                o.status = PriceStatus.MANUAL.value
        else:
            assessment = assess_material_match(
                item=item,
                product_title=o.product_title,
                unit_compatible=not o.unit_warning,
            )
            o.confidence_score = assessment.confidence
            if assessment.is_rejected:
                o.status = PriceStatus.UNVERIFIED.value
                o.normalized_unit = None
                o.normalized_unit_price = None
                o.source_url = None
                if assessment.reason and assessment.reason not in o.notes:
                    o.notes = f"{o.notes} | {assessment.reason}".strip(" |")
                evaluated.append(o)
                continue

            if assessment.reason and assessment.reason not in o.notes:
                o.notes = f"{o.notes} | {assessment.reason}".strip(" |")

            if o.unit_warning:
                o.status = PriceStatus.UNIT_WARNING.value
            else:
                o.status = PriceStatus.VERIFIED.value

            if o.confidence_score < MIN_WINNER_CONFIDENCE:
                low_note = "Güven skoru < %70 (otomatik kazanan seçilmedi)."
                if low_note not in o.notes:
                    o.notes = f"{o.notes} | {low_note}".strip(" |")

        # URL veya zaman damgası eksikliği uyarısı
        if not _has_valid_url(o.source_url) or not _has_timestamp(o.fetched_at):
            warning_note = "URL veya zaman damgası eksik (otomatik kazanan adayı değil)."
            if warning_note not in o.notes:
                o.notes = f"{o.notes} | {warning_note}".strip(" |")

        evaluated.append(o)

    # Sıkı kazanan uygunluk filtresi
    eligible = [
        o
        for o in evaluated
        if (
            o.normalized_unit_price is not None
            and o.normalized_unit_price > 0
            and not o.unit_warning
            and o.status in {PriceStatus.VERIFIED.value, PriceStatus.MANUAL.value}
            and _has_valid_url(o.source_url)
            and _has_timestamp(o.fetched_at)
            and (o.is_manual or o.confidence_score >= MIN_WINNER_CONFIDENCE)
        )
    ]

    if eligible:
        eligible.sort(
            key=lambda x: (
                x.normalized_unit_price if x.normalized_unit_price is not None else float("inf"),
                -x.confidence_score,
            )
        )
        eligible[0].is_cheapest_winner = True

    # Görüntüleme sırası: kazanan en üstte, sonra normalize fiyata göre artan, sonra uyarı/doğrulanamayan
    evaluated.sort(
        key=lambda x: (
            0 if x.is_cheapest_winner else 1,
            0 if x.normalized_unit_price is not None else 1,
            x.normalized_unit_price if x.normalized_unit_price is not None else float("inf"),
            -x.confidence_score,
            x.source_name,
        )
    )
    return evaluated
