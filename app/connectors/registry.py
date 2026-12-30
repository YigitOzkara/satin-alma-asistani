"""Yapı malzemesi kaynak bağlayıcı kayıt defteri (registry)."""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from app.connectors.base import BaseConnector
from app.connectors.source_1 import KoctasConnector
from app.connectors.source_2 import BauhausConnector
from app.connectors.source_3 import TekzenConnector
from app.connectors.source_4 import TrendyolConnector
from app.connectors.source_5 import HepsiburadaConnector
from app.connectors.source_6 import YapimarkaConnector
from app.connectors.source_7 import KolayYapiConnector
from app.connectors.source_8 import EnsarShopConnector
from app.connectors.source_9 import ElektrikMarketConnector

_CONNECTORS: Dict[str, BaseConnector] = {
    # Aktif yapı malzemesi odaklı kaynaklar
    "yapimarka": YapimarkaConnector(),
    "bauhaus": BauhausConnector(),
    "tekzen": TekzenConnector(),
    "kolayyapi": KolayYapiConnector(),
    "ensarshop": EnsarShopConnector(),
    "elektrikmarket": ElektrikMarketConnector(),
    # Devre dışı (WAF / HTTP 403 veya genel e-ticaret gürültüsü)
    "koctas": KoctasConnector(),
    "trendyol": TrendyolConnector(),
    "hepsiburada": HepsiburadaConnector(),
}


def get_all_connectors(include_disabled: bool = False) -> List[BaseConnector]:
    if include_disabled:
        return list(_CONNECTORS.values())
    return [c for c in _CONNECTORS.values() if c.enabled]


def get_connectors_by_keys(
    keys: Optional[List[str]] = None,
    include_disabled: bool = False,
) -> List[BaseConnector]:
    if not keys:
        return get_all_connectors(include_disabled=include_disabled)
    selected = []
    for k in keys:
        conn = _CONNECTORS.get(k.strip().lower())
        if conn and (include_disabled or conn.enabled):
            selected.append(conn)
    return selected or get_all_connectors(include_disabled=False)


def get_connector_metadata(include_disabled: bool = True) -> List[Dict[str, Any]]:
    items = _CONNECTORS.values() if include_disabled else [c for c in _CONNECTORS.values() if c.enabled]
    return [c.metadata() for c in items]
