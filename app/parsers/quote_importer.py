"""Teklif_Sablonu (XLSX / CSV) geri içe aktarma ve XLSX oturum yedeği okuyucusu."""

from __future__ import annotations

import csv
import io
import re
from typing import Dict, List, Optional, Tuple

from openpyxl import load_workbook

from app.cache.db import now_utc_iso
from app.core.matcher import assess_material_match
from app.core.normalizer import fold_tr, normalize_offer_price
from app.models import (
    JobBackupPayload,
    ManualRFQRequest,
    MaterialItem,
    OfferResult,
    PriceStatus,
    QuoteImportPreviewRow,
)
from app.parsers.excel_parser import parse_number

_QUOTE_COL_ALIASES: Dict[str, Tuple[str, ...]] = {
    "code": ("kalem kodu", "kod", "sira", "no", "item code", "item_id", "code"),
    "raw_name": ("malzeme adi", "malzeme", "urun adi", "urun", "kalem", "aciklama", "item", "name"),
    "brand_spec": ("marka / ozellik", "marka/ozellik", "marka", "ozellik", "spec"),
    "quantity": ("talep miktari", "miktar", "qty", "quantity"),
    "unit": ("talep birimi", "birim"),
    "supplier_name": ("tedarikci adi", "tedarikci", "firma adi", "firma", "supplier"),
    "raw_price": ("birim fiyat", "birim / paket fiyati", "birim/paket fiyati", "teklif fiyati", "fiyat", "price"),
    "currency": ("para birimi", "doviz", "currency"),
    "fx_rate": ("tl kuru", "doviz kuru", "kur", "fx_rate"),
    "offer_unit": ("teklif birimi", "satis birimi", "offer unit"),
    "pack_size": ("paket icerigi", "paket miktari", "paket", "pack size"),
    "shipping_type": ("nakliye durumu", "nakliye (dahil/haric)", "nakliye", "shipping"),
    "shipping_cost": ("nakliye tutari (tl)", "nakliye tutari", "nakliye ucreti", "shipping cost"),
    "payment_terms": ("vade / odeme", "vade / odeme notu", "vade", "odeme", "payment"),
    "delivery_time": ("teslim suresi", "teslimat", "delivery"),
    "valid_until": ("gecerlilik tarihi", "gecerlilik", "son tarih", "valid until"),
    "source_url": ("link", "url", "kaynak linki", "teklif notu / link"),
    "notes": ("not", "notlar", "aciklama 2", "notes"),
}


def _map_quote_headers(headers: List[object]) -> Dict[str, int]:
    mapping: Dict[str, int] = {}
    folded = [fold_tr(str(h or "")).strip(" :.-") for h in headers]
    # 1. Geçiş: tüm alanlar için önce TAM eşleşme (ör. 'birim fiyat'ın 'birim' tarafından çalınmasını önler)
    for field, aliases in _QUOTE_COL_ALIASES.items():
        for idx, col in enumerate(folded):
            if idx in mapping.values() or not col:
                continue
            if col in aliases:
                mapping[field] = idx
                break
    # 2. Geçiş: kalan alanlar için içerik (substring) eşleşmesi
    for field, aliases in _QUOTE_COL_ALIASES.items():
        if field in mapping:
            continue
        for idx, col in enumerate(folded):
            if idx in mapping.values() or not col:
                continue
            if any(a in col for a in aliases):
                mapping[field] = idx
                break
    return mapping


def _read_table_rows(file_bytes: bytes, file_ext: str) -> List[List[str]]:
    ext = file_ext.lower()
    if ext == ".csv":
        decoded = None
        for enc in ("utf-8-sig", "utf-8", "cp1254", "latin-1"):
            try:
                decoded = file_bytes.decode(enc)
                break
            except UnicodeDecodeError:
                continue
        if decoded is None:
            return []
        sample = decoded[:4096]
        try:
            delim = csv.Sniffer().sniff(sample, delimiters=";,\t|").delimiter
        except csv.Error:
            delim = ";" if sample.count(";") >= sample.count(",") else ","
        return [[c.strip() for c in r] for r in csv.reader(io.StringIO(decoded), delimiter=delim)]

    wb = load_workbook(io.BytesIO(file_bytes), data_only=True)
    ws = wb["Teklif_Sablonu"] if "Teklif_Sablonu" in wb.sheetnames else wb.active
    return [
        ["" if v is None else str(v).strip() for v in row]
        for row in ws.iter_rows(values_only=True)
    ]


def _parse_optional_price(raw: str) -> Optional[float]:
    s = str(raw or "").strip()
    if not s:
        return None
    cleaned = re.sub(r"[^0-9,.\-]", "", s)
    if not cleaned:
        return None
    if "," in cleaned and "." in cleaned:
        if cleaned.rfind(",") > cleaned.rfind("."):
            cleaned = cleaned.replace(".", "").replace(",", ".")
        else:
            cleaned = cleaned.replace(",", "")
    elif "," in cleaned:
        cleaned = cleaned.replace(",", ".")
    try:
        val = float(cleaned)
        return val if val > 0 else None
    except ValueError:
        return None


def _parse_shipping_type(raw: str) -> str:
    s = fold_tr(raw)
    if "dahil" in s:
        return "dahil"
    if "haric" in s:
        return "haric"
    return "belirtilmedi"


def _match_item(
    raw_code: str,
    raw_name: str,
    items: List[MaterialItem],
) -> Tuple[Optional[MaterialItem], bool]:
    """(eşleşen_kalem, yaklaşık_eşleşme_mi) çiftini döndürür."""
    code = raw_code.strip()
    if code:
        # K-001 veya 1 veya 001 -> row_index
        m = re.fullmatch(r"(?:k[-_]?)?0*(\d+)", code, flags=re.I)
        if m:
            target_idx = int(m.group(1))
            found = next((it for it in items if it.row_index == target_idx), None)
            if found:
                return found, False
        # Doğrudan item_id eşleşmesi
        found_id = next((it for it in items if it.item_id and it.item_id.lower() == code.lower()), None)
        if found_id:
            return found_id, False

    name_fold = fold_tr(raw_name)
    if not name_fold:
        return None, False

    # Tam isim eşleşmesi
    exact = next((it for it in items if fold_tr(it.raw_name) == name_fold), None)
    if exact:
        return exact, False

    # Yaklaşık sıkı eşleşme
    best: Optional[Tuple[float, MaterialItem]] = None
    probe = MaterialItem(row_index=1, raw_name=raw_name, unit="adet")
    for it in items:
        res = assess_material_match(it, raw_name)
        if not res.is_rejected and res.confidence >= 0.70:
            if best is None or res.confidence > best[0]:
                best = (res.confidence, it)
        else:
            res_rev = assess_material_match(probe, it.raw_name)
            if not res_rev.is_rejected and res_rev.confidence >= 0.70:
                if best is None or res_rev.confidence > best[0]:
                    best = (res_rev.confidence, it)
    if best:
        return best[1], True
    return None, False


def parse_quote_import_file(
    file_bytes: bytes,
    file_ext: str,
    items: List[MaterialItem],
    default_supplier: str = "",
) -> Tuple[List[QuoteImportPreviewRow], List[ManualRFQRequest]]:
    """Teklif_Sablonu (.xlsx / .csv) dosyasını okuyup önizleme satırları ve geçerli RFQ teklifleri üretir."""
    rows = _read_table_rows(file_bytes, file_ext)
    if not rows:
        return [], []

    header_idx = 0
    col_map: Dict[str, int] = {}
    for i in range(min(5, len(rows))):
        cand = _map_quote_headers(rows[i])
        if ("raw_name" in cand or "code" in cand) and len(cand) >= len(col_map):
            col_map = cand
            header_idx = i

    preview_rows: List[QuoteImportPreviewRow] = []
    valid_requests: List[ManualRFQRequest] = []
    def_sup = default_supplier.strip()

    for offset, row in enumerate(rows[header_idx + 1 :], start=header_idx + 2):
        if not row or not any(str(c or "").strip() for c in row):
            continue

        def _get(key: str) -> str:
            idx = col_map.get(key)
            if idx is None or idx >= len(row):
                return ""
            return str(row[idx] or "").strip()

        raw_code = _get("code")
        raw_name = _get("raw_name")
        sup_cell = _get("supplier_name")
        supplier = sup_cell or def_sup
        price_str = _get("raw_price")
        currency = (_get("currency") or "TRY").upper()
        if currency not in {"TRY", "USD", "EUR"}:
            currency = "TRY"
        fx_rate = parse_number(_get("fx_rate"), default=1.0) if currency != "TRY" else 1.0
        offer_unit = _get("offer_unit")
        pack_size = parse_number(_get("pack_size"), default=1.0)
        shipping_type = _parse_shipping_type(_get("shipping_type"))
        shipping_cost = parse_number(_get("shipping_cost"), default=0.0) if shipping_type == "haric" else 0.0
        payment_terms = _get("payment_terms")
        delivery_time = _get("delivery_time")
        valid_until = _get("valid_until")
        notes = _get("notes")
        source_url = _get("source_url") or None

        # Boş şablon satırı: fiyat ve tedarikçi hücresi boşsa sessizce atla
        if not price_str and not sup_cell:
            preview_rows.append(
                QuoteImportPreviewRow(
                    row_num=offset,
                    status="skipped",
                    raw_code=raw_code,
                    raw_name=raw_name,
                    message="Boş şablon satırı atlandı.",
                )
            )
            continue

        matched_item, is_fuzzy = _match_item(raw_code, raw_name, items)
        if not matched_item or not matched_item.item_id:
            preview_rows.append(
                QuoteImportPreviewRow(
                    row_num=offset,
                    status="error",
                    raw_code=raw_code,
                    raw_name=raw_name,
                    supplier_name=supplier,
                    message="Eşleşen malzeme kalemi bulunamadı.",
                )
            )
            continue

        if not supplier:
            preview_rows.append(
                QuoteImportPreviewRow(
                    row_num=offset,
                    status="error",
                    raw_code=raw_code,
                    raw_name=raw_name,
                    matched_item_id=matched_item.item_id,
                    matched_item_name=matched_item.raw_name,
                    message="Tedarikçi adı belirtilmemiş.",
                )
            )
            continue

        parsed_price = _parse_optional_price(price_str)
        if parsed_price is None:
            preview_rows.append(
                QuoteImportPreviewRow(
                    row_num=offset,
                    status="error",
                    raw_code=raw_code,
                    raw_name=raw_name,
                    matched_item_id=matched_item.item_id,
                    matched_item_name=matched_item.raw_name,
                    supplier_name=supplier,
                    message="Geçerli pozitif birim fiyat girilmemiş.",
                )
            )
            continue

        eff_unit = offer_unit or matched_item.unit or "adet"
        warnings: List[str] = []
        if is_fuzzy:
            warnings.append("Yaklaşık isimle eşleşti.")

        if currency != "TRY" and fx_rate <= 1.0:
            norm_unit = None
            norm_price = None
            warnings.append(f"{currency} teklifi için TL döviz kuru girilmelidir.")
        else:
            raw_try = parsed_price * (fx_rate if currency != "TRY" else 1.0)
            norm = normalize_offer_price(
                requested_unit=matched_item.unit,
                raw_price=raw_try,
                offer_unit=eff_unit,
                pack_size=pack_size,
                product_title=raw_name or matched_item.raw_name,
            )
            norm_unit = norm.normalized_unit
            norm_price = norm.normalized_unit_price
            if norm.unit_warning and norm.unit_warning_reason:
                warnings.append(norm.unit_warning_reason)

        status = "warning" if warnings else "matched"
        msg = " | ".join(warnings) if warnings else "Eşleşti ve içe aktarıma hazır."

        preview_rows.append(
            QuoteImportPreviewRow(
                row_num=offset,
                status=status,
                raw_code=raw_code,
                raw_name=raw_name,
                matched_item_id=matched_item.item_id,
                matched_item_name=matched_item.raw_name,
                supplier_name=supplier,
                raw_price=parsed_price,
                currency=currency,
                fx_rate=fx_rate,
                offer_unit=eff_unit,
                pack_size=pack_size,
                shipping_type=shipping_type,
                shipping_cost=shipping_cost,
                payment_terms=payment_terms,
                delivery_time=delivery_time,
                valid_until=valid_until,
                notes=notes,
                normalized_unit_price=norm_price,
                normalized_unit=norm_unit,
                message=msg,
            )
        )

        valid_requests.append(
            ManualRFQRequest(
                item_id=matched_item.item_id,
                supplier_name=supplier,
                raw_price=parsed_price,
                currency=currency,
                fx_rate=fx_rate,
                offer_unit=eff_unit,
                pack_size=pack_size,
                shipping_type=shipping_type,
                shipping_cost=shipping_cost,
                payment_terms=payment_terms,
                delivery_time=delivery_time,
                valid_until=valid_until,
                source_url=source_url,
                notes=notes,
            )
        )

    return preview_rows, valid_requests


def extract_backup_from_xlsx(file_bytes: bytes, filename_masked: str = "yedek.xlsx") -> JobBackupPayload:
    """Dışa aktarılmış .xlsx (Karsilastirma + Teklif_Sablonu) dosyasından oturum yedeği çıkarır."""
    wb = load_workbook(io.BytesIO(file_bytes), data_only=True)
    items: List[MaterialItem] = []
    offers: List[OfferResult] = []
    ts = now_utc_iso()

    if "Karsilastirma" in wb.sheetnames:
        ws = wb["Karsilastirma"]
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        if rows:
            headers = [str(h or "").strip() for h in rows[0]]
            # Tedarikçi kolonları: F (idx=5) ile 'En Düşük Birim (MIN)' arası
            stop_idx = next(
                (i for i, h in enumerate(headers) if "en dusuk birim" in fold_tr(h)),
                len(headers),
            )
            sup_headers = [(i, headers[i]) for i in range(5, stop_idx) if headers[i]]
            for r in rows[1:]:
                code = str(r[0] or "").strip() if len(r) > 0 else ""
                name = str(r[1] or "").strip() if len(r) > 1 else ""
                if not name or fold_tr(name) == "genel toplam" or not code.upper().startswith("K-"):
                    continue
                row_idx = len(items) + 1
                spec = str(r[2] or "").strip() if len(r) > 2 else ""
                qty = parse_number(r[3] if len(r) > 3 else 1.0, default=1.0)
                unit = str(r[4] or "adet").strip() if len(r) > 4 else "adet"
                items.append(
                    MaterialItem(
                        item_id=f"ROW:{row_idx}",
                        row_index=row_idx,
                        raw_name=name,
                        brand_spec=spec,
                        quantity=qty,
                        unit=unit,
                    )
                )
                for col_i, sup_name in sup_headers:
                    if col_i >= len(r):
                        continue
                    val = r[col_i]
                    if val is None or isinstance(val, str):
                        price = _parse_optional_price(str(val or ""))
                    else:
                        price = float(val) if float(val) > 0 else None
                    if price and price > 0:
                        offers.append(
                            OfferResult(
                                item_id=f"ROW:{row_idx}",
                                source_key="manual_rfq",
                                source_name=sup_name,
                                supplier_name=sup_name,
                                is_manual=True,
                                product_title=f"{name} ({sup_name})",
                                raw_price=price,
                                currency="TRY",
                                fx_rate=1.0,
                                offer_unit=unit,
                                pack_size=1.0,
                                shipping_type="belirtilmedi",
                                status=PriceStatus.MANUAL.value,
                                fetched_at=ts,
                                notes="XLSX yedeğinden geri yüklendi.",
                            )
                        )

    if not items and "Teklif_Sablonu" in wb.sheetnames:
        ws = wb["Teklif_Sablonu"]
        rows = [list(r) for r in ws.iter_rows(values_only=True)]
        if rows:
            for r in rows[1:]:
                name = str(r[1] or "").strip() if len(r) > 1 else ""
                if not name:
                    continue
                row_idx = len(items) + 1
                items.append(
                    MaterialItem(
                        item_id=f"ROW:{row_idx}",
                        row_index=row_idx,
                        raw_name=name,
                        brand_spec=str(r[2] or "").strip() if len(r) > 2 else "",
                        quantity=parse_number(r[3] if len(r) > 3 else 1.0, default=1.0),
                        unit=str(r[4] or "adet").strip() if len(r) > 4 else "adet",
                    )
                )

    return JobBackupPayload(
        exported_at=ts,
        filename_masked=filename_masked,
        file_ext=".xlsx",
        status="COMPARED" if offers else "PARSED",
        warnings=["XLSX dosyasından oturum geri yüklendi."],
        items=items,
        offers=offers,
    )
