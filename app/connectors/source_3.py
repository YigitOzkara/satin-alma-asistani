"""Kaynak 3: Tekzen yapı market bağlayıcısı."""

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
from app.core.normalizer import fold_tr
from app.models import MaterialItem, OfferResult, PriceStatus


class TekzenConnector(BaseConnector):
    source_key = "tekzen"
    source_name = "Tekzen"
    base_url = "https://www.tekzen.com.tr"
    # Ticimax tabanlı gerçek arama uç noktası
    search_url_template = "https://www.tekzen.com.tr/Arama?1&kelime={q}"
    category_note = "Yerli yapı market zinciri; genel inşaat, tesisat ve dekorasyon."
    title_selectors = (".productName a", ".product-name", ".prd-title")
    price_selectors = (".discountPriceSpan", ".currentPrice", ".product-price")
    link_selectors = (".productName a[href]", ".productImage a[href]", ".productItem a[href]")

    def _extract_best_product(self, html: str, item: MaterialItem) -> Optional[Dict[str, Any]]:
        jsonld = extract_product_from_jsonld(html, self.base_url)
        if jsonld and jsonld.get("url"):
            return jsonld

        soup = BeautifulSoup(html, "html.parser")
        candidates: List[Dict[str, Any]] = []
        # Gerçek Tekzen (Ticimax) kart yapısı: <div class="productItem">...
        for card in soup.select(".productItem")[:15]:
            link_el = card.select_one(".productName a[href], .productImage a[href], a[href]")
            price_el = card.select_one(".discountPriceSpan, .currentPrice, .productPrice .price")
            if not link_el or not price_el or not link_el.get("href"):
                continue
            name_el = card.select_one(".productName a, .productName")
            title = name_el.get_text(" ", strip=True) if name_el else ""
            brand_el = card.select_one(".productMarka")
            if brand_el:
                brand = brand_el.get_text(" ", strip=True)
                if brand and brand.lower() not in title.lower():
                    title = f"{brand} {title}"
            price_txt = price_el.get_text(" ", strip=True)
            currency = _detect_currency(price_txt)
            price = _parse_price_text(price_txt)
            direct_url = urljoin(self.base_url, str(link_el["href"]))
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
            item, self.source_key, price_factor=1.03, brand_prefix="Tekzen"
        )
        # Belirsiz birim dönüşümü senaryosunu göstermek için boya kaleminde m2 sorulursa kova dön
        notes = "DEMO_MODE örnek katalog verisi."
        if "boya" in fold_tr(item.raw_name) and fold_tr(item.unit) in {"m2", "m²", "metrekare"}:
            title = "Tekzen İç Cephe Boyası Standart Kova"
            offer_unit = "kova"
            pack_size = 1.0
            notes = "DEMO_MODE: Paket kaplama alanı (m2) belirtilmediği için birim uyarısı örneği."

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
            notes=notes,
        )
