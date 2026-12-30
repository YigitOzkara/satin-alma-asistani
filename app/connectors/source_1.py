"""Kaynak 1: Koçtaş yapı market bağlayıcısı."""

from __future__ import annotations

import hashlib

from app.connectors.base import BaseConnector, match_demo_product, utc_now_iso
from app.models import MaterialItem, OfferResult, PriceStatus


class KoctasConnector(BaseConnector):
    source_key = "koctas"
    source_name = "Koçtaş"
    base_url = "https://www.koctas.com.tr"
    search_url_template = "https://www.koctas.com.tr/search/?text={q}"
    category_note = "Türkiye geneli büyük yapı market; inşaat, boya, seramik ve hırdavat."
    title_selectors = (".product-item__name", "h3.product-name", "a.product-title")
    price_selectors = (".product-item__price", ".price-sales", ".product-price")
    link_selectors = (".product-item a[href]", "a.product-title[href]")

    def _demo_search(self, item: MaterialItem) -> OfferResult:
        title, price, offer_unit, pack_size = match_demo_product(
            item, self.source_key, price_factor=1.00, brand_prefix="Koçtaş"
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
