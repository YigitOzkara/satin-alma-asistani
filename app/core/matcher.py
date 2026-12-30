"""Ürün başlığı eşleştirme ve güven skoru (confidence_score) hesabı."""

from __future__ import annotations

import re
from typing import Set

from app.core.normalizer import fold_tr
from app.models import MaterialItem

_STOP_WORDS: Set[str] = {
    "ve", "ile", "icin", "veya", "adet", "paket", "kutu", "koli", "torba",
    "kova", "tip", "tipi", "sinif", "standart", "urun", "malzeme", "ml",
    "cm", "mm", "kg", "gr", "m2", "lt", "l",
}
_TOKEN_RE = re.compile(r"[a-z0-9]+(?:[x.,][a-z0-9]+)?")
_DIM_RE = re.compile(r"\b\d+(?:[x.,]\d+)?\b")


def _tokenize(text: str) -> Set[str]:
    folded = fold_tr(text)
    tokens = _TOKEN_RE.findall(folded)
    return {t for t in tokens if len(t) > 1 and t not in _STOP_WORDS}


def compute_confidence(
    item: MaterialItem,
    product_title: str,
    unit_compatible: bool = True,
) -> float:
    """0.0 ile 1.0 arasında ürün eşleşme güven skoru hesaplar."""
    if not product_title:
        return 0.0

    query_text = f"{item.raw_name} {item.brand_spec}".strip()
    q_tokens = _tokenize(query_text)
    t_tokens = _tokenize(product_title)

    if not q_tokens or not t_tokens:
        return 0.25 if unit_compatible else 0.1

    intersection = q_tokens & t_tokens
    union = q_tokens | t_tokens
    recall = len(intersection) / len(q_tokens)
    jaccard = len(intersection) / len(union)

    # Sayısal ölçü / ebat eşleşme bonusu (ör: 50, 60x60, 25, 3x2.5)
    q_dims = set(_DIM_RE.findall(fold_tr(query_text)))
    t_dims = set(_DIM_RE.findall(fold_tr(product_title)))
    dim_bonus = 0.0
    if q_dims:
        dim_overlap = len(q_dims & t_dims) / len(q_dims)
        dim_bonus = 0.18 * dim_overlap

    # Marka/özellik eşleşme bonusu
    brand_bonus = 0.0
    if item.brand_spec:
        b_tokens = _tokenize(item.brand_spec)
        if b_tokens:
            brand_bonus = 0.12 * (len(b_tokens & t_tokens) / len(b_tokens))

    base_score = 0.50 * recall + 0.25 * jaccard + dim_bonus + brand_bonus
    if not unit_compatible:
        base_score *= 0.65

    return round(max(0.05, min(0.99, base_score)), 2)
