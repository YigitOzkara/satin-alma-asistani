"""Kaynak 6: Yapımarka — yapı kimyasalları, sıva, yalıtım, boya ve vitrifiye."""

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


class YapimarkaConnector(BaseConnector):
    source_key = "yapimarka"
    source_name = "Yapımarka"
    base_url = "https://www.yapimarka.com"
    search_url_template = "https://www.yapimarka.com/arama?q={q}"
    category_note = "Yapı kimyasalları, sıva/derz/yapıştırıcı, su ve ısı yalıtımı, boya ve vitrifiye."
    enabled = True

    def _extract_best_product(self, html: str, item: MaterialItem) -> Optional[Dict[str, Any]]:
        jsonld = extract_product_from_jsonld(html, self.base_url)
        if jsonld and _is_direct_product_url(jsonld.get("url"), self.base_url):
            return jsonld

        soup = BeautifulSoup(html, "html.parser")
        candidates: List[Dict[str, Any]] = []
        # Gerçek Yapımarka kart yapısı: <a href="/urun-slug"><div class="urun-kart">...
        for card in soup.select(".urun-kart")[:20]:
            anchor = card.find_parent("a", href=True)
            if not anchor:
                continue
            direct_url = urljoin(self.base_url, str(anchor["href"]))
            if not _is_direct_product_url(direct_url, self.base_url):
                continue

            name_el = card.select_one("h3.urun-kart-ad, .urun-kart-ad")
            if not name_el:
                continue
            title = name_el.get_text(" ", strip=True)
            brand_el = card.select_one(".urun-kart-marka")
            if brand_el:
                brand = brand_el.get_text(" ", strip=True)
                if brand and brand.lower() not in title.lower():
                    title = f"{brand} {title}"

            price_el = card.select_one(".tabular")
            if not price_el:
                continue
            price_txt = price_el.get_text(" ", strip=True)
            currency = _detect_currency(price_txt)
            price = _parse_price_text(price_txt)
            if not title or not price or currency != "TRY":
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
            item, self.source_key, price_factor=0.96, brand_prefix="Kalekim"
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
            source_url=f"{self.base_url}/urun-demo-{slug}",
            fetched_at=utc_now_iso(),
            notes="DEMO_MODE örnek yapı market verisi.",
        )
