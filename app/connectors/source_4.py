"""Kaynak 4: Trendyol Yapı Market pazaryeri bağlayıcısı."""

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


class TrendyolConnector(BaseConnector):
    source_key = "trendyol"
    source_name = "Trendyol Yapı Market"
    base_url = "https://www.trendyol.com"
    search_url_template = "https://www.trendyol.com/sr?q={q}"
    category_note = "Yüksek satıcı çeşitliliği ve rekabetçi yapı market/hırdavat pazaryeri."
    enabled = False
    disabled_reason = "Cloudflare WAF engeli (HTTP 403) ve pazaryeri gürültüsü"
    title_selectors = (".prdct-desc-cntnr-name", ".product-down .prdct-desc-cntnr-ttl-w", "h3")
    price_selectors = (".prc-box-dscntd", ".prc-box-sllng", ".price-item")
    link_selectors = (".p-card-chldrn-cntnr a[href]", "a[href*='-p-']")

    def _extract_best_product(self, html: str, item: MaterialItem) -> Optional[Dict[str, Any]]:
        jsonld = extract_product_from_jsonld(html, self.base_url)
        if jsonld and jsonld.get("url"):
            return jsonld

        soup = BeautifulSoup(html, "html.parser")
        candidates: List[Dict[str, Any]] = []
        for card in soup.select(".p-card-wrppr, .p-card-chldrn-cntnr")[:15]:
            link_el = card.select_one("a[href*='-p-'], a[href]")
            title_el = card.select_one(".prdct-desc-cntnr-name, .prdct-desc-cntnr-ttl-w")
            price_el = card.select_one(".prc-box-dscntd, .prc-box-sllng, .price-item")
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
