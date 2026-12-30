"""Yapı malzemesi kaynak bağlayıcıları için ortak temel sınıf ve yardımcılar."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from abc import ABC, abstractmethod
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import quote_plus, urljoin

import httpx
from bs4 import BeautifulSoup

from app.config import logger, mask_query, settings
from app.core.matcher import compute_confidence
from app.core.normalizer import extract_pack_hint, fold_tr
from app.models import MaterialItem, OfferResult, PriceStatus

_WAF_MARKERS: Tuple[str, ...] = (
    "attention required",
    "access denied",
    "just a moment",
    "cloudflare",
    "güvenlik doğrulaması",
    "hepsiburada | güvenlik",
    "bot detection",
    "cf-browser-verification",
    "g-recaptcha",
    "hcaptcha",
    "turnstile",
)


def _looks_like_waf_or_challenge(html: str) -> bool:
    """HTTP 200 dönen WAF / CAPTCHA / bot meydan okuma sayfalarını tespit eder."""
    if not html:
        return True
    head = html[:12000].lower()
    # Küçük sayfalarda WAF / güvenlik başlığı kontrolü
    if len(html) < 25000:
        if any(m in head for m in _WAF_MARKERS):
            return True
    else:
        title_match = re.search(r"<title[^>]*>(.*?)</title>", head, re.DOTALL)
        if title_match:
            title_txt = title_match.group(1)
            if any(m in title_txt for m in _WAF_MARKERS):
                return True
    return False


def _is_valid_http_url(url: Optional[str]) -> bool:
    if not url:
        return False
    u = url.strip().lower()
    return u.startswith("http://") or u.startswith("https://")


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


# Demo modu için gerçekçi Türkiye yapı malzemesi referans kataloğu
# Her kayıt: (anahtar kelimeler, ürün şablonu, baz_ham_fiyat_TL, teklif_birimi, paket_boyutu)
DEMO_CATALOG: List[Tuple[Tuple[str, ...], str, float, str, float]] = [
    (
        ("cimento", "portland", "cem i", "cem ii"),
        "Portland Çimento 42,5R CEM II 50 kg Torba",
        245.0,
        "torba",
        50.0,
    ),
    (
        ("boya", "silikonlu", "ic cephe", "plastik boya"),
        "Silikonlu Mat İç Cephe Boyası 15 L (20 kg) Kova",
        1690.0,
        "kova",
        20.0,
    ),
    (
        ("seramik", "granit", "porselen", "karo"),
        "Mat Granit Porselen Seramik 60x60 cm (1,44 m2) Kutu",
        468.0,
        "kutu",
        1.44,
    ),
    (
        ("alcipan", "alci levha", "alci plaka"),
        "Standart Beyaz Alçıpan Levha 12,5 mm 120x250 cm (3 m2)",
        179.0,
        "adet",
        1.0,
    ),
    (
        ("saten alci", "siva alci", "alci"),
        "Saten Perdah Alçısı 25 kg Torba",
        155.0,
        "torba",
        25.0,
    ),
    (
        ("laminat", "parke"),
        "8 mm Derzli Laminat Parke (1,89 m2) Paket",
        625.0,
        "paket",
        1.89,
    ),
    (
        ("pvc", "atik su", "boru"),
        "PVC Atık Su Borusu Ø110 mm 2 m Boy",
        235.0,
        "adet",
        1.0,
    ),
    (
        ("kablo", "nym", "ttr", "elektrik"),
        "NYM Antigron Elektrik Kablosu 3x2,5 mm² 100 m Rulo",
        2850.0,
        "rulo",
        1.0,
    ),
    (
        ("silikon", "mastik"),
        "Şeffaf Antibakteriyel Silikon Mastik 310 ml",
        118.0,
        "adet",
        1.0,
    ),
    (
        ("vida", "dubel", "alcipan vida"),
        "Yıldız Başlı Alçıpan Vidası 3,5x35 mm (100 adet) Kutu",
        96.0,
        "kutu",
        100.0,
    ),
    (
        ("eps", "xps", "mantolama", "isi yalitim", "yalitim"),
        "XPS Isı Yalıtım Levhası 5 cm 60x125 cm (6 m2) Paket",
        890.0,
        "paket",
        6.0,
    ),
    (
        ("profil", "kutu profil", "demir"),
        "Galvaniz Kutu Profil 40x40x2 mm 6 m Boy",
        740.0,
        "adet",
        1.0,
    ),
]


def match_demo_product(
    item: MaterialItem,
    source_key: str,
    price_factor: float,
    brand_prefix: str = "",
) -> Tuple[str, float, str, float]:
    """Kalem için demo ürün başlığı, fiyat, teklif birimi ve paket miktarı üretir."""
    query = fold_tr(f"{item.raw_name} {item.brand_spec}")
    best: Optional[Tuple[int, Tuple[Tuple[str, ...], str, float, str, float]]] = None

    for entry in DEMO_CATALOG:
        keywords = entry[0]
        score = sum(1 for kw in keywords if kw in query)
        if score > 0 and (best is None or score > best[0]):
            best = (score, entry)

    if best is not None:
        _, title, base_price, offer_unit, pack_size = best[1]
        # Küçük deterministik sapma (kaynak + ürün bazlı)
        h = int(hashlib.sha256(f"{source_key}:{query}".encode("utf-8")).hexdigest()[:6], 16)
        jitter = ((h % 11) - 5) / 100.0  # -5% .. +5%
        price = round(base_price * price_factor * (1.0 + jitter), 2)
        if brand_prefix and brand_prefix.lower() not in title.lower():
            title = f"{brand_prefix} {title}"
        if item.brand_spec and fold_tr(item.brand_spec) not in fold_tr(title):
            title = f"{title} ({item.brand_spec})"
        return title, price, offer_unit, pack_size

    # Katalog dışı serbest malzeme için deterministik gerçekçi fiyat
    h = int(hashlib.sha256(f"{source_key}:{query}".encode("utf-8")).hexdigest()[:8], 16)
    base_price = 80.0 + (h % 920)
    price = round(base_price * price_factor, 2)
    hint_u, hint_v = extract_pack_hint(f"{item.raw_name} {item.brand_spec}")
    offer_unit = item.unit or "adet"
    pack_size = hint_v if (hint_u and hint_v) else 1.0
    title = f"{brand_prefix} {item.raw_name} {item.brand_spec}".strip()
    return title, price, offer_unit, pack_size


def _parse_price_text(text: str) -> Optional[float]:
    """'1.249,90 TL' gibi metinlerden sayısal TL fiyatı çıkarır."""
    if not text:
        return None
    m = re.search(r"(\d{1,3}(?:[.,]\d{3})*(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,2})?)", text)
    if not m:
        return None
    raw = m.group(1)
    if "," in raw and "." in raw:
        if raw.rfind(",") > raw.rfind("."):
            raw = raw.replace(".", "").replace(",", ".")
        else:
            raw = raw.replace(",", "")
    elif "," in raw:
        parts = raw.split(",")
        if len(parts[-1]) == 2 or len(parts[-1]) == 1:
            raw = raw.replace(",", ".")
        else:
            raw = raw.replace(",", "")
    try:
        val = float(raw)
        return val if val > 0 else None
    except ValueError:
        return None


def extract_product_from_jsonld(html: str, base_url: str) -> Optional[Dict[str, Any]]:
    """Sayfadaki Schema.org JSON-LD Product bloğundan ilk geçerli ürün/fiyatı okur."""
    soup = BeautifulSoup(html, "html.parser")
    for script in soup.find_all("script", type="application/ld+json"):
        raw = script.string or script.get_text()
        if not raw or not raw.strip():
            continue
        try:
            data = json.loads(raw)
        except json.JSONDecodeError:
            continue

        candidates: List[Dict[str, Any]] = []
        if isinstance(data, dict):
            if data.get("@type") == "Product":
                candidates.append(data)
            elif isinstance(data.get("@graph"), list):
                candidates.extend(x for x in data["@graph"] if isinstance(x, dict))
            elif isinstance(data.get("itemListElement"), list):
                for el in data["itemListElement"]:
                    if isinstance(el, dict) and isinstance(el.get("item"), dict):
                        candidates.append(el["item"])
        elif isinstance(data, list):
            candidates.extend(x for x in data if isinstance(x, dict))

        for cand in candidates:
            if cand.get("@type") not in {"Product", "Offer"} and "offers" not in cand:
                continue
            offers = cand.get("offers")
            offer_obj: Optional[Dict[str, Any]] = None
            if isinstance(offers, dict):
                offer_obj = offers
            elif isinstance(offers, list) and offers and isinstance(offers[0], dict):
                offer_obj = offers[0]
            if not offer_obj:
                continue
            price_raw = offer_obj.get("price") or offer_obj.get("lowPrice")
            price = _parse_price_text(str(price_raw)) if price_raw is not None else None
            if not price:
                continue
            title = str(cand.get("name") or "").strip()
            url = str(offer_obj.get("url") or cand.get("url") or "").strip()
            if url:
                url = urljoin(base_url, url)
            if title and price:
                return {"title": title, "price": price, "url": url}
    return None


class BaseConnector(ABC):
    source_key: str = ""
    source_name: str = ""
    base_url: str = ""
    search_url_template: str = ""
    category_note: str = ""
    price_selectors: Tuple[str, ...] = ()
    title_selectors: Tuple[str, ...] = ()
    link_selectors: Tuple[str, ...] = ()

    def __init__(self) -> None:
        self._rate_lock = asyncio.Lock()
        self._last_request_ts = 0.0

    def build_search_url(self, query: str) -> str:
        return self.search_url_template.format(q=quote_plus(query.strip()))

    def build_query(self, item: MaterialItem) -> str:
        parts = [item.raw_name.strip()]
        if item.brand_spec.strip():
            parts.append(item.brand_spec.strip())
        return " ".join(parts)

    async def _respect_rate_limit(self) -> None:
        min_interval = 1.0 / max(0.1, settings.rate_limit_per_source_rps)
        async with self._rate_lock:
            now = time.monotonic()
            elapsed = now - self._last_request_ts
            if elapsed < min_interval:
                await asyncio.sleep(min_interval - elapsed)
            self._last_request_ts = time.monotonic()

    async def _fetch_html(self, url: str) -> str:
        await self._respect_rate_limit()
        headers = {
            "User-Agent": (
                "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                "AppleWebKit/537.36 (KHTML, like Gecko) "
                "Chrome/126.0.0.0 Safari/537.36"
            ),
            "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.7",
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        }
        timeout = httpx.Timeout(settings.request_timeout_seconds)
        limits = httpx.Limits(
            max_connections=max(2, settings.max_concurrent_requests * 2),
            max_keepalive_connections=max(1, settings.max_concurrent_requests),
        )
        max_bytes = settings.max_response_bytes
        chunks: List[bytes] = []
        total = 0
        async with httpx.AsyncClient(
            timeout=timeout,
            limits=limits,
            follow_redirects=True,
            headers=headers,
        ) as client:
            async with client.stream("GET", url) as resp:
                resp.raise_for_status()
                async for chunk in resp.aiter_bytes():
                    if not chunk:
                        continue
                    remaining = max_bytes - total
                    if remaining <= 0:
                        break
                    if len(chunk) > remaining:
                        chunks.append(chunk[:remaining])
                        total += remaining
                        break
                    chunks.append(chunk)
                    total += len(chunk)
                encoding = resp.encoding or "utf-8"
        raw = b"".join(chunks)
        return raw.decode(encoding, errors="replace")

    def _unverified_offer(self, reason: str) -> OfferResult:
        """Doğrulanamayan canlı kaynak sonucu: daima source_url=None, fiyat=None."""
        return OfferResult(
            source_key=self.source_key,
            source_name=self.source_name,
            is_manual=False,
            product_title="",
            raw_price=None,
            currency="TRY",
            offer_unit="",
            pack_size=None,
            normalized_unit=None,
            normalized_unit_price=None,
            confidence_score=0.0,
            status=PriceStatus.UNVERIFIED.value,
            source_url=None,
            fetched_at=utc_now_iso(),
            notes=reason,
            is_cheapest_winner=False,
        )

    def _parse_html_selectors(self, html: str, base_url: str) -> Optional[Dict[str, Any]]:
        soup = BeautifulSoup(html, "html.parser")
        title_el = None
        for sel in self.title_selectors:
            title_el = soup.select_one(sel)
            if title_el and title_el.get_text(strip=True):
                break
        price_el = None
        for sel in self.price_selectors:
            price_el = soup.select_one(sel)
            if price_el and price_el.get_text(strip=True):
                break
        if not title_el or not price_el:
            return None
        price = _parse_price_text(price_el.get_text(" ", strip=True))
        if not price:
            return None
        href = ""
        for sel in self.link_selectors:
            a = soup.select_one(sel)
            if a and a.get("href"):
                href = urljoin(base_url, str(a["href"]))
                break
        if not _is_valid_http_url(href):
            return None
        return {
            "title": title_el.get_text(" ", strip=True),
            "price": price,
            "url": href,
        }

    def _extract_best_product(self, html: str, item: MaterialItem) -> Optional[Dict[str, Any]]:
        """Alt sınıflar tarafından çoklu kart ayrıştırmak için ezilebilir."""
        return extract_product_from_jsonld(html, self.base_url) or self._parse_html_selectors(
            html, self.base_url
        )

    def _pick_best_candidate(
        self,
        candidates: List[Dict[str, Any]],
        item: MaterialItem,
        min_confidence: float = 0.22,
    ) -> Optional[Dict[str, Any]]:
        """Aday ürün kartları içinden güven skoru en yüksek ve ilgili ürünü seçer."""
        best: Optional[Tuple[float, Dict[str, Any]]] = None
        for cand in candidates:
            title = str(cand.get("title") or "").strip()
            price = cand.get("price")
            url = str(cand.get("url") or "").strip()
            if not title or not isinstance(price, (int, float)) or price <= 0:
                continue
            if not _is_valid_http_url(url):
                continue
            score = compute_confidence(item, title, unit_compatible=True)
            if score < min_confidence:
                continue
            if best is None or score > best[0]:
                best = (score, {"title": title, "price": float(price), "url": url})
        return best[1] if best is not None else None

    async def _live_search(self, item: MaterialItem) -> OfferResult:
        query = self.build_query(item)
        search_url = self.build_search_url(query)
        logger.info("Canlı sorgu: source=%s %s", self.source_key, mask_query(query))
        html = await self._fetch_html(search_url)

        if _looks_like_waf_or_challenge(html):
            return self._unverified_offer("WAF / bot koruması algılandı.")

        parsed = self._extract_best_product(html, item)
        if not parsed:
            return self._unverified_offer(
                "Boş sonuç veya sayfa seçicisi eşleşmedi."
            )

        title = str(parsed.get("title") or "").strip()
        price = parsed.get("price")
        direct_url = str(parsed.get("url") or "").strip()
        if not title or not price or float(price) <= 0 or not _is_valid_http_url(direct_url):
            return self._unverified_offer(
                "Doğrudan ürün bağlantısı veya geçerli fiyat çıkarılamadı."
            )

        hint_unit, hint_val = extract_pack_hint(title)
        offer_unit = hint_unit or item.unit or "adet"
        pack_size = hint_val if hint_val else 1.0
        # Ürün başlığında 'torba', 'kutu', 'koli', 'kova' geçiyorsa paket bazlı işaretle
        t_fold = fold_tr(title)
        for pkg_word in ("torba", "kutu", "koli", "kova", "paket", "cuval", "rulo"):
            if pkg_word in t_fold:
                offer_unit = pkg_word
                break

        return OfferResult(
            source_key=self.source_key,
            source_name=self.source_name,
            is_manual=False,
            product_title=title,
            raw_price=float(price),
            currency="TRY",
            offer_unit=offer_unit,
            pack_size=pack_size,
            status=PriceStatus.VERIFIED.value,
            source_url=direct_url,
            fetched_at=utc_now_iso(),
            notes="Canlı kaynak araması ile doğrulandı.",
        )

    @abstractmethod
    def _demo_search(self, item: MaterialItem) -> OfferResult:
        raise NotImplementedError

    async def search(self, item: MaterialItem, demo_mode: Optional[bool] = None) -> OfferResult:
        use_demo = settings.demo_mode if demo_mode is None else demo_mode
        if use_demo:
            return self._demo_search(item)

        try:
            return await self._live_search(item)
        except httpx.TimeoutException:
            logger.warning("Zaman aşımı: source=%s", self.source_key)
            return self._unverified_offer("Zaman aşımı oluştu.")
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code if exc.response is not None else 0
            logger.warning("HTTP engeli/hata: source=%s status=%s", self.source_key, code)
            if code in {401, 403, 406, 451, 503}:
                return self._unverified_offer(f"WAF / Erişim engeli (HTTP {code}).")
            if code == 429:
                return self._unverified_offer("Hız sınırı engeli (HTTP 429).")
            return self._unverified_offer(f"Erişim engeli veya HTTP hatası (HTTP {code}).")
        except httpx.ConnectError:
            logger.warning("Bağlantı hatası: source=%s", self.source_key)
            return self._unverified_offer("Bağlantı kurulamadı.")
        except httpx.RequestError as exc:
            logger.warning("İstek hatası: source=%s err=%s", self.source_key, exc.__class__.__name__)
            return self._unverified_offer(f"Ağ hatası ({exc.__class__.__name__}).")
        except Exception as exc:
            logger.warning("Kaynak hatası: source=%s err=%s", self.source_key, exc.__class__.__name__)
            return self._unverified_offer(f"Fiyat doğrulanamadı ({exc.__class__.__name__}).")

    def metadata(self) -> Dict[str, str]:
        return {
            "source_key": self.source_key,
            "source_name": self.source_name,
            "base_url": self.base_url,
            "category_note": self.category_note,
        }
