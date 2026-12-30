"""Kaynak 5: Hepsiburada Yapı Market pazaryeri bağlayıcısı."""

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


class HepsiburadaConnector(BaseConnector):
    source_key = "hepsiburada"
    source_name = "Hepsiburada Yapı Market"
    base_url = "https://www.hepsiburada.com"
    search_url_template = "https://www.hepsiburada.com/ara?q={q}"
    category_note = "Geniş tedarikçi ağı, kurumsal fatura uyumlu yapı market kategorisi."
    enabled = False
    disabled_reason = "WAF / Güvenlik engeli (HTTP 403) ve pazaryeri gürültüsü"
    title_selectors = ("[data-test-id='product-card-name']", "h3")
    price_selectors = ("[data-test-id='price-current-price']", ".price-value")
    link_selectors = ("a[href*='-p-']", "li[class*='productListContent'] a[href]")

    def _extract_best_product(self, html: str, item: MaterialItem) -> Optional[Dict[str, Any]]:
        jsonld = extract_product_from_jsonld(html, self.base_url)
        if jsonld and jsonld.get("url"):
            return jsonld

        soup = BeautifulSoup(html, "html.parser")
        candidates: List[Dict[str, Any]] = []
        for card in soup.select("li[class*='productListContent'], [data-test-id='product-info-wrapper']")[:15]:
            link_el = card.select_one("a[href*='-p-'], a[href]")
            title_el = card.select_one("[data-test-id='product-card-name'], h3")
            price_el = card.select_one("[data-test-id='price-current-price'], .price-value")
            if not link_el or not title_el or not price_el or not link_el.get("href"):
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
