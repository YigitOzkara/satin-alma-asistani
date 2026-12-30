"""Kaynak 5: Hepsiburada Yapı Market pazaryeri bağlayıcısı."""

from __future__ import annotations

import hashlib

from app.connectors.base import BaseConnector, match_demo_product, utc_now_iso
from app.models import MaterialItem, OfferResult, PriceStatus


class HepsiburadaConnector(BaseConnector):
    source_key = "hepsiburada"
    source_name = "Hepsiburada Yapı Market"
    base_url = "https://www.hepsiburada.com"
    search_url_template = "https://www.hepsiburada.com/ara?q={q}"
    category_note = "Geniş tedarikçi ağı, kurumsal fatura uyumlu yapı market kategorisi."
    title_selectors = ("[data-test-id='product-card-name']", "h3")
    price_selectors = ("[data-test-id='price-current-price']", ".price-value")
    link_selectors = ("a[href*='-p-']", "li[class*='productListContent'] a[href]")

    def _demo_search(self, item: MaterialItem) -> OfferResult:
        title, price, offer_unit, pack_size = match_demo_product(
            item, self.source_key, price_factor=0.97, brand_prefix=""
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
            source_url=f"{self.base_url}/demo-urun-p-{slug}",
            fetched_at=utc_now_iso(),
            notes="DEMO_MODE örnek pazaryeri verisi.",
        )
