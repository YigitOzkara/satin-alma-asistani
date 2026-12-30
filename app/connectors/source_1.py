"""Kaynak 1: Koçtaş yapı market bağlayıcısı."""

from __future__ import annotations

import hashlib

from typing import Any, Dict, List, Optional
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from app.connectors.base import (
    BaseConnector,
    _parse_price_text,
    extract_product_from_jsonld,
    match_demo_product,
    utc_now_iso,
)
from app.models import MaterialItem, OfferResult, PriceStatus


class KoctasConnector(BaseConnector):
    source_key = "koctas"
    source_name = "Koçtaş"
    base_url = "https://www.koctas.com.tr"
    search_url_template = "https://www.koctas.com.tr/search/?text={q}"
    category_note = "Türkiye geneli büyük yapı market; inşaat, boya, seramik ve hırdavat."
    enabled = False
    disabled_reason = "Akamai WAF erişim engeli (HTTP 403)"
    title_selectors = (".product-item__name", "h3.product-name", "a.product-title")
    price_selectors = (".product-item__price", ".price-sales", ".product-price")
    link_selectors = (".product-item a[href]", "a.product-title[href]")

    def _extract_best_product(self, html: str, item: MaterialItem) -> Optional[Dict[str, Any]]:
        jsonld = extract_product_from_jsonld(html, self.base_url)
        if jsonld:
            return jsonld

        soup = BeautifulSoup(html, "html.parser")
        candidates: List[Dict[str, Any]] = []
        for card in soup.select(".product-item, .product-list-item")[:15]:
            title_el = card.select_one(".product-item__name, h3.product-name, a.product-title")
            price_el = card.select_one(".product-item__price, .price-sales, .product-price")
            link_el = card.select_one("a[href]")
            if not title_el or not price_el or not link_el or not link_el.get("href"):
                continue
            price = _parse_price_text(price_el.get_text(" ", strip=True))
            if not price:
                continue
            candidates.append(
                {
                    "title": title_el.get_text(" ", strip=True),
                    "price": price,
                    "url": urljoin(self.base_url, str(link_el["href"])),
                }
            )
        return self._pick_best_candidate(candidates, item) or self._parse_html_selectors(
            html, self.base_url
        )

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
