"""Kaynak 9: Elektrik Market — yapı elektriği, NYM/TTR kablo ve şalt malzemeleri."""

from __future__ import annotations

import hashlib
from typing import Any, Dict, Optional

from app.connectors.base import (
    BaseConnector,
    _is_direct_product_url,
    extract_ideasoft_products,
    extract_product_from_jsonld,
    match_demo_product,
    utc_now_iso,
)
from app.models import MaterialItem, OfferResult, PriceStatus


class ElektrikMarketConnector(BaseConnector):
    source_key = "elektrikmarket"
    source_name = "Elektrik Market"
    base_url = "https://www.elektrikmarket.com.tr"
    search_url_template = "https://www.elektrikmarket.com.tr/arama/{q}"
    search_uses_path = True
    category_note = "Yapı elektriği, NYM/TTR enerji kabloları, tesisat boruları ve şalt malzemeleri."
    enabled = True

    def _extract_best_product(self, html: str, item: MaterialItem) -> Optional[Dict[str, Any]]:
        jsonld = extract_product_from_jsonld(html, self.base_url)
        if jsonld and _is_direct_product_url(jsonld.get("url"), self.base_url):
            return jsonld
        candidates = extract_ideasoft_products(html, self.base_url)
        return self._pick_best_candidate(candidates, item)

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
            source_url=f"{self.base_url}/urun/demo-{slug}",
            fetched_at=utc_now_iso(),
            notes="DEMO_MODE örnek elektrik yapı malzemesi verisi.",
        )
