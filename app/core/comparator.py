"""Birim fiyat, döviz kuru, nakliye ve toplam maliyet bazlı RFQ kıyaslama çekirdeği."""

from __future__ import annotations

from typing import List, Optional

from app.core.matcher import MIN_WINNER_CONFIDENCE, assess_material_match
from app.core.normalizer import canonical_requested_quantity, normalize_offer_price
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
    """Bir kalem için tüm tedarikçi (RFQ) ve opsiyonel web tekliflerini değerlendirir.

    İŞ KURALLARI:
    - Dövizli tekliflerde (USD/EUR) TL kuru zorunludur; kur yoksa 'Birim uyarısı' verilir.
    - Ham fiyat değil, normalize birim fiyat (TL/adet, TL/kg, TL/m2, TL/paket) ve
      toplam maliyet (malzeme + hariçse nakliye tutarı) kıyaslanır.
    - Tedarikçi RFQ teklifleri web URL'si olmasa da kazanan adayıdır.
    - Otomatik web referans teklifleri: sıkı eşleştirme, URL, zaman damgası ve >= 0.70 güven skoru zorunludur.
    - Kullanıcı bir teklifi elle seçtiyse (is_selected=True), uygun olduğu sürece o öne çıkar.
    """
    _, canon_qty = canonical_requested_quantity(item.quantity, item.unit)
    evaluated: List[OfferResult] = []

    for offer in offers:
        o = offer.model_copy(deep=True)
        o.item_id = item.item_id
        o.is_cheapest_winner = False
        o.supplier_name = o.supplier_name or o.source_name

        if o.raw_price is None or o.status == PriceStatus.UNVERIFIED.value:
            o.normalized_unit = None
            o.normalized_unit_price = None
            o.estimated_total_try = None
            o.confidence_score = 0.0
            evaluated.append(o)
            continue

        # 1) Döviz -> TRY dönüşümü
        curr = (o.currency or "TRY").upper()
        o.currency = curr
        fx_warning = ""
        if curr != "TRY":
            if o.fx_rate is None or o.fx_rate <= 0 or o.fx_rate == 1.0:
                fx_warning = f"{curr} teklifi için TL döviz kuru girilmelidir."
                raw_price_try: Optional[float] = None
            else:
                raw_price_try = float(o.raw_price) * float(o.fx_rate)
        else:
            o.fx_rate = 1.0
            raw_price_try = float(o.raw_price)

        if fx_warning:
            o.normalized_unit = None
            o.normalized_unit_price = None
            o.estimated_total_try = None
            o.unit_warning = True
            o.unit_warning_reason = fx_warning
            o.status = PriceStatus.UNIT_WARNING.value
            evaluated.append(o)
            continue

        # 2) Birim normalizasyonu (ton -> kg, torba -> kg, kutu -> m2 vb.)
        norm = normalize_offer_price(
            requested_unit=item.unit,
            raw_price=raw_price_try,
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

        # 3) Toplam maliyet hesabı (malzeme + nakliye hariçse girilen nakliye tutarı)
        if o.normalized_unit_price is not None and not o.unit_warning:
            material_total = o.normalized_unit_price * canon_qty
            ship_add = float(o.shipping_cost or 0.0) if o.shipping_type == "haric" else 0.0
            o.estimated_total_try = round(material_total + ship_add, 2)
        else:
            o.estimated_total_try = None

        # 4) Manuel RFQ vs. opsiyonel web referans teklifi değerlendirmesi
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
                o.estimated_total_try = None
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

            if not _has_valid_url(o.source_url) or not _has_timestamp(o.fetched_at):
                warning_note = "URL veya zaman damgası eksik (otomatik kazanan adayı değil)."
                if warning_note not in o.notes:
                    o.notes = f"{o.notes} | {warning_note}".strip(" |")

        evaluated.append(o)

    # 5) Kazanan / seçilen teklif belirleme
    eligible = [
        o
        for o in evaluated
        if (
            o.normalized_unit_price is not None
            and o.normalized_unit_price > 0
            and o.estimated_total_try is not None
            and not o.unit_warning
            and (
                (o.is_manual and o.status == PriceStatus.MANUAL.value)
                or (
                    not o.is_manual
                    and o.status == PriceStatus.VERIFIED.value
                    and _has_valid_url(o.source_url)
                    and _has_timestamp(o.fetched_at)
                    and o.confidence_score >= MIN_WINNER_CONFIDENCE
                )
            )
        )
    ]

    if eligible:
        selected = next((o for o in eligible if o.is_selected), None)
        if selected is not None:
            selected.is_cheapest_winner = True
        else:
            eligible.sort(
                key=lambda x: (
                    x.estimated_total_try if x.estimated_total_try is not None else float("inf"),
                    1 if (x.shipping_type == "haric" and (x.shipping_cost or 0.0) == 0.0) else 0,
                    x.normalized_unit_price if x.normalized_unit_price is not None else float("inf"),
                    0 if x.is_manual else 1,
                    -x.confidence_score,
                )
            )
            eligible[0].is_cheapest_winner = True

    # Görüntüleme sırası: seçili/en uygun en üstte -> geçerli RFQ -> web referans -> birim uyarısı -> doğrulanamayan
    def _sort_bucket(x: OfferResult) -> int:
        if x.is_selected or x.is_cheapest_winner:
            return 0
        if x.is_manual and x.status == PriceStatus.MANUAL.value:
            return 1
        if x.status == PriceStatus.VERIFIED.value:
            return 2
        if x.status == PriceStatus.UNIT_WARNING.value:
            return 3
        return 4

    evaluated.sort(
        key=lambda x: (
            _sort_bucket(x),
            x.estimated_total_try if x.estimated_total_try is not None else float("inf"),
            x.normalized_unit_price if x.normalized_unit_price is not None else float("inf"),
            -x.confidence_score,
            x.source_name,
        )
    )
    return evaluated
