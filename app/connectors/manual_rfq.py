"""Manuel Teklif / RFQ bağlayıcısı (küçük tedarikçi/dükkan teklifleri)."""

from __future__ import annotations

import uuid

from app.connectors.base import utc_now_iso
from app.models import ManualRFQRequest, MaterialItem, OfferResult, PriceStatus


def build_manual_offer(req: ManualRFQRequest, item: MaterialItem) -> OfferResult:
    """Kullanıcının girdiği manuel teklif / RFQ kaydını OfferResult nesnesine çevirir."""
    note_parts = []
    if req.notes.strip():
        note_parts.append(req.notes.strip())
    if not req.source_url:
        note_parts.append("Kaynak URL belirtilmedi (otomatik kazanan adayı değil).")

    return OfferResult(
        offer_id=uuid.uuid4().hex[:12],
        item_id=item.item_id,
        source_key="manual_rfq",
        source_name=f"Manuel RFQ: {req.supplier_name.strip()}",
        is_manual=True,
        product_title=f"{item.raw_name} ({req.supplier_name.strip()} teklifi)",
        raw_price=float(req.raw_price),
        currency="TRY",
        offer_unit=req.offer_unit.strip(),
        pack_size=float(req.pack_size),
        confidence_score=1.0,
        status=PriceStatus.MANUAL.value,
        source_url=req.source_url,
        fetched_at=utc_now_iso(),
        notes=" | ".join(note_parts),
        is_cheapest_winner=False,
    )
