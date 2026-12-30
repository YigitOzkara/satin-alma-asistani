"""Excel (.xlsx / .xls) ve CSV (.csv) malzeme listesi ayrıştırıcı."""

from __future__ import annotations

import csv
import io
import re
from typing import Dict, List, Optional, Sequence, Tuple

import pandas as pd

from app.core.normalizer import fold_tr
from app.models import MaterialItem

HEADER_ALIASES: Dict[str, Tuple[str, ...]] = {
    "raw_name": (
        "malzeme adi", "malzeme", "urun adi", "urun", "kalem", "aciklama",
        "cinsi", "tanim", "malzeme tanimi", "item", "name", "description", "product",
    ),
    "brand_spec": (
        "marka/ozellik", "marka ozellik", "teknik ozellik", "marka", "ozellik",
        "standart", "ebat", "boyut", "brand", "spec", "specification",
    ),
    "quantity": (
        "miktar", "adet sayisi", "sayi", "qty", "quantity", "amount",
    ),
    "unit": (
        "olcu birimi", "birim", "unit", "uom",
    ),
    "notes": (
        "aciklama 2", "notlar", "not", "mahal", "notes", "note", "remarks",
    ),
}


def parse_number(value: object, default: float = 1.0) -> float:
    """Türkçe virgüllü veya binlik ayraçlı sayıları güvenli biçimde float'a çevirir."""
    if value is None:
        return default
    if isinstance(value, (int, float)):
        if pd.isna(value):
            return default
        return float(value) if float(value) > 0 else default
    s = str(value).strip()
    if not s:
        return default
    cleaned = re.sub(r"[^0-9,.\-]", "", s)
    if not cleaned:
        return default
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        val = float(cleaned)
        return val if val > 0 else default
    except ValueError:
        return default


def map_headers(columns: Sequence[object]) -> Dict[str, int]:
    """Başlık satırını alan -> sütun indeksi sözlüğüne eşler."""
    mapping: Dict[str, int] = {}
    folded_cols = [fold_tr(str(c or "")).strip(" :.-") for c in columns]

    for field, aliases in HEADER_ALIASES.items():
        # Önce tam eşleşme
        for idx, col in enumerate(folded_cols):
            if idx in mapping.values():
                continue
            if col in aliases:
                mapping[field] = idx
                break
        if field in mapping:
            continue
        # Sonra içerik eşleşmesi
        for idx, col in enumerate(folded_cols):
            if idx in mapping.values() or not col:
                continue
            if any(alias in col for alias in aliases):
                mapping[field] = idx
                break
    return mapping


def rows_to_items(rows: List[List[str]]) -> Tuple[List[MaterialItem], List[str]]:
    """Ham satır matrisinden (tablo) MaterialItem listesi üretir."""
    warnings: List[str] = []
    cleaned_rows = [
        [("" if c is None else str(c).strip()) for c in row]
        for row in rows
        if row and any(str(c or "").strip() for c in row)
    ]
    if not cleaned_rows:
        return [], ["Dosyada okunabilir veri satırı bulunamadı."]

    # İlk 5 satır içinde en çok başlık eşleşmesi olan satırı bul
    best_header_idx = -1
    best_map: Dict[str, int] = {}
    for idx in range(min(5, len(cleaned_rows))):
        candidate = map_headers(cleaned_rows[idx])
        if "raw_name" in candidate and len(candidate) > len(best_map):
            best_map = candidate
            best_header_idx = idx

    if best_header_idx >= 0:
        data_rows = cleaned_rows[best_header_idx + 1 :]
        col_map = best_map
    else:
        data_rows = cleaned_rows
        # Konumsal varsayılan: [malzeme, miktar, birim, marka/not] veya [sira, malzeme, ...]
        first_is_index = len(data_rows[0]) >= 3 and re.fullmatch(r"\d+[.)]?", data_rows[0][0]) is not None
        offset = 1 if first_is_index else 0
        col_map = {"raw_name": offset}
        if len(data_rows[0]) > offset + 1:
            col_map["quantity"] = offset + 1
        if len(data_rows[0]) > offset + 2:
            col_map["unit"] = offset + 2
        if len(data_rows[0]) > offset + 3:
            col_map["brand_spec"] = offset + 3
        warnings.append("Standart sütun başlıkları bulunamadı; konumsal eşleştirme uygulandı. Lütfen önizlemede doğrulayın.")

    items: List[MaterialItem] = []
    for row in data_rows:
        def _cell(key: str) -> str:
            idx = col_map.get(key)
            if idx is None or idx >= len(row):
                return ""
            return row[idx].strip()

        raw_name = _cell("raw_name")
        if not raw_name or fold_tr(raw_name) in {"toplam", "genel toplam", "ara toplam", "total"}:
            continue

        # Sıra numarası gibi salt sayısal satırları atla
        if re.fullmatch(r"\d+", raw_name):
            continue

        qty_str = _cell("quantity")
        unit_str = _cell("unit") or "adet"
        brand_str = _cell("brand_spec")
        notes_str = _cell("notes")

        items.append(
            MaterialItem(
                row_index=len(items) + 1,
                raw_name=raw_name,
                brand_spec=brand_str,
                quantity=parse_number(qty_str, default=1.0),
                unit=unit_str,
                notes=notes_str,
            )
        )

    if not items:
        warnings.append("Tablo yapısından geçerli malzeme kalemi çıkarılamadı.")
    return items, warnings


def parse_excel_or_csv(file_bytes: bytes, file_ext: str) -> Tuple[List[MaterialItem], List[str]]:
    """Excel (.xlsx/.xls) veya CSV (.csv) dosyasını ayrıştırır."""
    ext = file_ext.lower()
    warnings: List[str] = []

    if ext == ".csv":
        decoded: Optional[str] = None
        for enc in ("utf-8-sig", "utf-8", "cp1254", "latin-1"):
            try:
                decoded = file_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if decoded is None:
            return [], ["CSV karakter kodlaması okunamadı."]

        sample = decoded[:4096]
        try:
            dialect = csv.Sniffer().sniff(sample, delimiters=";,\t|")
            delim = dialect.delimiter
        except csv.Error:
            delim = ";" if sample.count(";") >= sample.count(",") else ","

        reader = csv.reader(io.StringIO(decoded), delimiter=delim)
        rows = [[cell.strip() for cell in r] for r in reader]
        items, row_warnings = rows_to_items(rows)
        warnings.extend(row_warnings)
        return items, warnings

    # Excel (.xlsx / .xls)
    try:
        if ext == ".xlsx":
            df = pd.read_excel(io.BytesIO(file_bytes), header=None, engine="openpyxl")
        else:
            # .xls eski format desteği
            try:
                df = pd.read_excel(io.BytesIO(file_bytes), header=None)
            except Exception as exc:
                return [], [
                    f"Eski .xls formatı doğrudan okunamadı ({exc.__class__.__name__}). "
                    "Lütfen dosyayı .xlsx veya .csv olarak kaydedip tekrar yükleyin."
                ]
    except Exception as exc:
        return [], [f"Excel dosyası okunurken hata oluştu: {exc.__class__.__name__}"]

    df = df.fillna("")
    rows = [[str(v).strip() for v in row] for row in df.values.tolist()]
    items, row_warnings = rows_to_items(rows)
    warnings.extend(row_warnings)
    return items, warnings
