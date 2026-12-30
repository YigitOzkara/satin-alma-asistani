"""Yapı malzemesi kaynak bağlayıcı kayıt defteri (registry)."""

from __future__ import annotations

from typing import Dict, List, Optional

from app.connectors.base import BaseConnector
from app.connectors.source_1 import KoctasConnector
from app.connectors.source_2 import BauhausConnector
from app.connectors.source_3 import TekzenConnector
from app.connectors.source_4 import TrendyolConnector
from app.connectors.source_5 import HepsiburadaConnector

_CONNECTORS: Dict[str, BaseConnector] = {
    "koctas": KoctasConnector(),
    "bauhaus": BauhausConnector(),
    "tekzen": TekzenConnector(),
    "trendyol": TrendyolConnector(),
    "hepsiburada": HepsiburadaConnector(),
}


def get_all_connectors() -> List[BaseConnector]:
    return list(_CONNECTORS.values())


def get_connectors_by_keys(keys: Optional[List[str]] = None) -> List[BaseConnector]:
    if not keys:
        return get_all_connectors()
    selected = []
    for k in keys:
        conn = _CONNECTORS.get(k.strip().lower())
        if conn:
            selected.append(conn)
    return selected or get_all_connectors()


def get_connector_metadata() -> List[Dict[str, str]]:
    return [c.metadata() for c in _CONNECTORS.values()]
