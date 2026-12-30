"""Kaynak 3: Tekzen yapı market bağlayıcısı."""

from __future__ import annotations

import hashlib

from app.connectors.base import BaseConnector, match_demo_product, utc_now_iso
from app.core.normalizer import fold_tr
from app.models import MaterialItem, OfferResult, PriceStatus


class TekzenConnector(BaseConnector):
    source_key = "tekzen"
    source_name = "Tekzen"
    base_url = "https://www.tekzen.com.tr"
    search_url_template = "https://www.tekzen.com.tr/arama?q={q}"
    category_note = "Yerli yapı market zinciri; genel inşaat, tesisat ve dekorasyon."
    title_selectors = (".product-name", ".prd-title", "h3.title")
    price_selectors = (".product-price", ".prd-price", ".price")
    link_selectors = (".product-item a[href]", ".prd-link[href]")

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
