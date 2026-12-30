"""Kaynak 4: Trendyol Yapı Market pazaryeri bağlayıcısı."""

from __future__ import annotations

import hashlib

from app.connectors.base import BaseConnector, match_demo_product, utc_now_iso
from app.models import MaterialItem, OfferResult, PriceStatus


class TrendyolConnector(BaseConnector):
    source_key = "trendyol"
    source_name = "Trendyol Yapı Market"
    base_url = "https://www.trendyol.com"
    search_url_template = "https://www.trendyol.com/sr?q={q}"
    category_note = "Yüksek satıcı çeşitliliği ve rekabetçi yapı market/hırdavat pazaryeri."
    title_selectors = (".prdct-desc-cntnr-name", ".product-down .prdct-desc-cntnr-ttl-w", "h3")
    price_selectors = (".prc-box-dscntd", ".prc-box-sllng", ".price-item")
    link_selectors = (".p-card-chldrn-cntnr a[href]", "a[href*='-p-']")

    def _demo_search(self, item: MaterialItem) -> OfferResult:
        title, price, offer_unit, pack_size = match_demo_product(
            item, self.source_key, price_factor=0.95, brand_prefix=""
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
            source_url=f"{self.base_url}/yapi-market/demo-p-{slug}",
            fetched_at=utc_now_iso(),
            notes="DEMO_MODE örnek pazaryeri verisi.",
        )
