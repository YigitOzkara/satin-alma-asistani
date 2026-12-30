"""Kaynak 2: Bauhaus Türkiye yapı market bağlayıcısı."""

from __future__ import annotations

import hashlib

from typing import Any, Dict, List, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from app.connectors.base import (
    BaseConnector,
    _detect_currency,
    _is_direct_product_url,
    _parse_price_text,
    extract_product_from_jsonld,
    match_demo_product,
    utc_now_iso,
)
from app.models import MaterialItem, OfferResult, PriceStatus


class BauhausConnector(BaseConnector):
    source_key = "bauhaus"
    source_name = "Bauhaus Türkiye"
    base_url = "https://www.bauhaus.com.tr"
    search_url_template = "https://www.bauhaus.com.tr/search?q={q}"
    category_note = "Teknik yapı malzemeleri, yalıtım, profesyonel el aletleri ve elektrik."
    title_selectors = (".prodName", ".product-title", ".product-card__title")
    price_selectors = (".priceBox .price", ".product-price", ".price__current")
    link_selectors = ("a[href] .prodDetail", ".product-card a[href]", ".product-title a[href]")

    def _extract_best_product(self, html: str, item: MaterialItem) -> Optional[Dict[str, Any]]:
        jsonld = extract_product_from_jsonld(html, self.base_url)
        if jsonld and jsonld.get("url"):
            return jsonld

        soup = BeautifulSoup(html, "html.parser")
        candidates: List[Dict[str, Any]] = []
        # Gerçek Bauhaus arama kartı yapısı: <a href="/urun-slug"><div class="prodDetail">...
        for detail in soup.select(".prodDetail")[:15]:
            anchor = detail.find_parent("a", href=True)
            if not anchor:
                continue
            name_el = detail.select_one(".prodName")
            price_el = detail.select_one(".priceBox .price, .price")
            if not name_el or not price_el:
                continue
            title = name_el.get_text(" ", strip=True)
            brand_el = detail.select_one(".subInfo")
            if brand_el:
                brand = brand_el.get_text(" ", strip=True)
                if brand and brand.lower() not in title.lower():
                    title = f"{brand} {title}"
            price_txt = price_el.get_text(" ", strip=True)
            currency = _detect_currency(price_txt)
            price = _parse_price_text(price_txt)
            direct_url = urljoin(self.base_url, str(anchor["href"]))
            if not title or not price or currency != "TRY" or not _is_direct_product_url(direct_url, self.base_url):
                continue
            candidates.append(
                {
                    "title": title,
                    "price": price,
                    "currency": currency,
                    "url": direct_url,
                }
            )
        return self._pick_best_candidate(candidates, item)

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
