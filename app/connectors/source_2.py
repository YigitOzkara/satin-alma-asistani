"""Kaynak 2: Bauhaus Türkiye yapı market bağlayıcısı."""

from __future__ import annotations

import hashlib

from app.connectors.base import BaseConnector, match_demo_product, utc_now_iso
from app.models import MaterialItem, OfferResult, PriceStatus


class BauhausConnector(BaseConnector):
    source_key = "bauhaus"
    source_name = "Bauhaus Türkiye"
    base_url = "https://www.bauhaus.com.tr"
    search_url_template = "https://www.bauhaus.com.tr/search?q={q}"
    category_note = "Teknik yapı malzemeleri, yalıtım, profesyonel el aletleri ve elektrik."
    title_selectors = (".product-title", ".product-card__title", "h3")
    price_selectors = (".product-price", ".price__current", ".price")
    link_selectors = (".product-card a[href]", ".product-title a[href]")

    def _demo_search(self, item: MaterialItem) -> OfferResult:
        title, price, offer_unit, pack_size = match_demo_product(
            item, self.source_key, price_factor=0.98, brand_prefix="Bauhaus"
        )
        slug = hashlib.md5(f"{self.source_key}:{item.raw_name}".encode("utf-8")).hexdigest()[:8]
        return OfferResult(
            source_key=self.source_key,
            source_name=self.source_name,
            is_manual=False,
            product_title=title,
            raw_price=price,
            currency="TRY",
            offer_unit=offer_unit,
            pack_size=pack_size,
            status=PriceStatus.VERIFIED.value,
            source_url=f"{self.base_url}/urun/demo-{slug}",
            fetched_at=utc_now_iso(),
            notes="DEMO_MODE örnek katalog verisi.",
        )
