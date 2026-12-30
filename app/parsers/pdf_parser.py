"""PDF (.pdf) malzeme listesi ayrıştırıcı ve OCR kancası."""

from __future__ import annotations

import io
import re
from typing import List, Optional, Tuple

import pdfplumber

from app.config import settings
from app.models import MaterialItem
from app.parsers.excel_parser import parse_number, rows_to_items

_LINE_ITEM_RE = re.compile(
    r"^\s*(?:\d+[.)]\s*)?(.+?)\s+(\d+(?:[.,]\d+)?)\s*"
    r"(adet|ad\.?|kg|gr|gram|ton|m2|m²|paket|pkt|kutu|koli|torba|çuval|cuval|kova|rulo)\b(.*)$",
    re.IGNORECASE,
)


def run_ocr_hook(file_bytes: bytes, ocr_enabled: bool = False) -> Tuple[str, Optional[str]]:
    """Taranmış PDF belgeleri için izole OCR kancası.

    OCR_ENABLED=true ve sistemde pytesseract + pdf2image kuruluysa metin çıkarmayı dener.
    Aksi halde sistemi çökertmeden bilgilendirici uyarı döndürür.
    """
    if not ocr_enabled:
        return (
            "",
            "PDF dosyasında seçilebilir metin katmanı bulunamadı (taranmış belge olabilir). "
            "OCR kancası hazır; OCR_ENABLED=true ile etkinleştirebilir veya satırları manuel ekleyebilirsiniz.",
        )

    try:
        import pytesseract  # type: ignore
        from pdf2image import convert_from_bytes  # type: ignore
    except ImportError:
        return (
            "",
            "OCR_ENABLED=true ancak pytesseract / pdf2image kurulu değil. "
            "Lütfen bu paketleri ve Tesseract OCR motorunu kurun.",
        )

    try:
        images = convert_from_bytes(file_bytes)
        texts = [pytesseract.image_to_string(img, lang="tur+eng") for img in images]
        return "\n".join(texts).strip(), None
    except Exception as exc:
        return "", f"OCR işlemi başarısız oldu ({exc.__class__.__name__})."


def _parse_text_lines(text: str) -> List[MaterialItem]:
    items: List[MaterialItem] = []
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if len(line) < 4:
            continue
        # Boru / sekme / noktalı virgül ayrılmış metin tablosu
        if "|" in line or "\t" in line:
            sep = "|" if "|" in line else "\t"
            parts = [p.strip() for p in line.split(sep) if p.strip()]
            if len(parts) >= 2 and not re.match(r"^(sira|no|malzeme|urun)\b", parts[0], re.IGNORECASE):
                idx = 1 if re.fullmatch(r"\d+[.)]?", parts[0]) and len(parts) >= 3 else 0
                name = parts[idx]
                qty = parse_number(parts[idx + 1], default=1.0) if len(parts) > idx + 1 else 1.0
                unit = parts[idx + 2] if len(parts) > idx + 2 else "adet"
                brand = parts[idx + 3] if len(parts) > idx + 3 else ""
                items.append(
                    MaterialItem(
                        row_index=len(items) + 1,
                        raw_name=name,
                        brand_spec=brand,
                        quantity=qty,
                        unit=unit,
                    )
                )
                continue

        m = _LINE_ITEM_RE.match(line)
        if m:
            name = m.group(1).strip(" -–:;,")
            if len(name) < 2:
                continue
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
    return items


def parse_pdf(file_bytes: bytes, ocr_enabled: Optional[bool] = None) -> Tuple[List[MaterialItem], List[str]]:
    """PDF dosyasından tablo veya metin satırlarını çıkarır; metin yoksa OCR kancasını çağırır."""
    use_ocr = settings.ocr_enabled if ocr_enabled is None else ocr_enabled
    warnings: List[str] = []
    table_rows: List[List[str]] = []
    text_chunks: List[str] = []

    try:
        with pdfplumber.open(io.BytesIO(file_bytes)) as pdf:
            for page in pdf.pages:
                try:
                    tables = page.extract_tables() or []
                    for tbl in tables:
                        for row in tbl:
                            if row:
                                table_rows.append([("" if c is None else str(c).strip()) for c in row])
                except Exception:
                    pass
                try:
                    txt = page.extract_text() or ""
                    if txt.strip():
                        text_chunks.append(txt)
                except Exception:
                    pass
    except Exception as exc:
        return [], [f"PDF dosyası okunamadı ({exc.__class__.__name__})."]

    if table_rows:
        items, row_warnings = rows_to_items(table_rows)
        warnings.extend(row_warnings)
        if items:
            return items, warnings

    full_text = "\n".join(text_chunks).strip()
    if len(full_text) < 20:
        ocr_text, ocr_warning = run_ocr_hook(file_bytes, ocr_enabled=use_ocr)
        if ocr_warning:
            warnings.append(ocr_warning)
        if ocr_text:
            full_text = ocr_text
        else:
            return [], warnings

    items = _parse_text_lines(full_text)
    if not items:
        warnings.append(
            "PDF metninden yapısal malzeme satırı yakalanamadı. Önizlemede satırları manuel ekleyebilirsiniz."
        )
    return items, warnings
