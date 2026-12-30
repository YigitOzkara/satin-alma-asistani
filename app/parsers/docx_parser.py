"""Word (.docx) tablo ve paragraf malzeme listesi ayrıştırıcı."""

from __future__ import annotations

import io
import re
from typing import List, Set, Tuple

from docx import Document

from app.core.normalizer import fold_tr
from app.models import MaterialItem
from app.parsers.excel_parser import parse_number, rows_to_items

_PARA_ITEM_RE = re.compile(
    r"^\s*(?:[-•*]|\d+[.)])?\s*(.+?)\s*[-–:]?\s*(\d+(?:[.,]\d+)?)\s*"
    r"(adet|ad\.?|kg|gr|gram|ton|m2|m²|paket|pkt|kutu|koli|torba|çuval|cuval|kova|rulo)\b(.*)$",
    re.IGNORECASE,
)


def parse_docx(file_bytes: bytes) -> Tuple[List[MaterialItem], List[str]]:
    """DOCX belgesindeki hem tabloları hem de liste/madde paragraflarını ayrıştırır."""
    warnings: List[str] = []
    items: List[MaterialItem] = []
    seen_names: Set[str] = set()

    try:
        doc = Document(io.BytesIO(file_bytes))
    except Exception as exc:
        return [], [f"Word (.docx) dosyası okunamadı ({exc.__class__.__name__})."]

    # 1) Tabloları oku
    for table in doc.tables:
        rows = [[cell.text.strip().replace("\n", " ") for cell in row.cells] for row in table.rows]
        if not rows:
            continue
        tbl_items, tbl_warnings = rows_to_items(rows)
        for it in tbl_items:
            key = fold_tr(it.raw_name)
            if key not in seen_names:
                seen_names.add(key)
                it.row_index = len(items) + 1
                items.append(it)
        warnings.extend(tbl_warnings)

    # 2) Paragrafları oku (tablolarda olmayan madde/liste kalemleri)
    for para in doc.paragraphs:
        text = para.text.strip()
        if len(text) < 5:
            continue
        # Başlık satırı gibi sadece metin ise ve miktar/birim içermiyorsa atla
        if "|" in text:
            parts = [p.strip() for p in text.split("|") if p.strip()]
            if len(parts) >= 2:
                name = parts[0]
                key = fold_tr(name)
                if key not in seen_names and not re.match(r"^(malzeme|urun|sira)\b", key):
                    seen_names.add(key)
                    items.append(
                        MaterialItem(
                            row_index=len(items) + 1,
                            raw_name=name,
                            quantity=parse_number(parts[1], default=1.0),
                            unit=parts[2] if len(parts) > 2 else "adet",
                            brand_spec=parts[3] if len(parts) > 3 else "",
                        )
                    )
                continue

        m = _PARA_ITEM_RE.match(text)
        if m:
            name = m.group(1).strip(" -–:;,")
            if len(name) < 3:
                continue
            key = fold_tr(name)
            if key in seen_names:
                continue
            seen_names.add(key)
            qty = parse_number(m.group(2), default=1.0)
            unit = m.group(3).strip()
            rest = m.group(4).strip(" -–:;,")
            items.append(
                MaterialItem(
                    row_index=len(items) + 1,
                    raw_name=name,
                    brand_spec=rest,
                    quantity=qty,
                    unit=unit,
                )
            )

    # Tablolar başarılıysa gereksiz "satır yakalanamadı" uyarılarını temizle
    if items:
        warnings = [w for w in warnings if "çıkarılamadı" not in w and "bulunamadı" not in w]
    else:
        warnings.append("Word belgesinde tablo veya miktarlı malzeme satırı bulunamadı.")

    return items, warnings
