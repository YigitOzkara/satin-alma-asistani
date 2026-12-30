"""Manuel Teklif / RFQ bağlayıcısı (tedarikçi bazlı ticari teklif kaydı)."""

from __future__ import annotations

import uuid
from typing import Optional

from app.connectors.base import utc_now_iso
from app.models import ManualRFQRequest, MaterialItem, OfferResult, PriceStatus


def build_manual_offer(
    req: ManualRFQRequest,
    item: MaterialItem,
    offer_id: Optional[str] = None,
) -> OfferResult:
    """Kullanıcının girdiği tedarikçi teklifini (RFQ) OfferResult nesnesine çevirir."""
    supplier = req.supplier_name.strip()
    currency = req.currency.strip().upper() or "TRY"
    fx_rate = 1.0 if currency == "TRY" else float(req.fx_rate)
    shipping_type = req.shipping_type or "belirtilmedi"
    shipping_cost = float(req.shipping_cost or 0.0) if shipping_type == "haric" else 0.0

    return OfferResult(
        offer_id=offer_id or uuid.uuid4().hex[:12],
        item_id=item.item_id,
        source_key="manual_rfq",
        source_name=supplier,
        supplier_name=supplier,
        is_manual=True,
        product_title=f"{item.raw_name} ({supplier} teklifi)",
        raw_price=float(req.raw_price),
        currency=currency,
        fx_rate=fx_rate,
        offer_unit=req.offer_unit.strip(),
        pack_size=float(req.pack_size),
        shipping_type=shipping_type,
        shipping_cost=shipping_cost,
        payment_terms=req.payment_terms.strip(),
        delivery_time=req.delivery_time.strip(),
        valid_until=req.valid_until.strip(),
        confidence_score=1.0,
        status=PriceStatus.MANUAL.value,
        source_url=req.source_url,
        fetched_at=utc_now_iso(),
        notes=req.notes.strip(),
        is_cheapest_winner=False,
    )
