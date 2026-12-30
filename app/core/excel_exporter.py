"""Dinamik Excel formüllü kurumsal karşılaştırma ve RFQ şablonu dışa aktarıcı."""

from __future__ import annotations

import csv
import io
from typing import Dict, List, Optional, Set, Tuple

from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from app.core.normalizer import canonicalize_unit
from app.models import JobDetailResponse, OfferResult, PriceStatus

# Kurumsal renk paleti
_NAVY = "0F2942"
_TEAL = "0D7C7B"
_SUBHEADER = "E8F1FB"
_WINNER_BG = "E6F4EA"
_INPUT_BG = "EBF5FF"
_WARN_BG = "FFF4E5"
_TOTAL_BG = "F1F5F9"

_THIN = Side(style="thin", color="CBD5E1")
_BORDER = Border(left=_THIN, right=_THIN, top=_THIN, bottom=_THIN)


def shipping_label(o: OfferResult) -> str:
    if o.shipping_type == "dahil":
        return "Nakliye Dahil"
    if o.shipping_type == "haric":
        if o.shipping_cost and o.shipping_cost > 0:
            return f"Hariç (+{o.shipping_cost:.2f} TL)"
        return "Nakliye Hariç"
    return "Belirtilmedi"


def _collect_suppliers(detail: JobDetailResponse) -> Tuple[List[str], int]:
    """Geçerli teklifi bulunan benzersiz tedarikçi listesini ve en az 3 kolonluk sayıyı döner."""
    suppliers: List[str] = []
    seen: Set[str] = set()
    for ic in detail.items:
        for o in ic.offers:
            if o.status == PriceStatus.UNVERIFIED.value:
                continue
            sup = (o.supplier_name or o.source_name).strip()
            if sup and sup not in seen:
                seen.add(sup)
                suppliers.append(sup)
    real_count = len(suppliers)
    # Boş keşif listesinde bile formüllü karşılaştırma hazır olsun
    idx = 1
    while len(suppliers) < 3:
        placeholder = f"Tedarikçi {idx}"
        if placeholder not in seen:
            suppliers.append(placeholder)
            seen.add(placeholder)
        idx += 1
    return suppliers, real_count


def _offer_for_supplier(offers: List[OfferResult], sup: str) -> Optional[OfferResult]:
    matching = [
        o
        for o in offers
        if o.status != PriceStatus.UNVERIFIED.value
        and (o.supplier_name or o.source_name).strip() == sup
    ]
    if not matching:
        return None
    matching.sort(
        key=lambda x: (
            0 if (x.is_selected or x.is_cheapest_winner) else 1,
            x.estimated_total_try if x.estimated_total_try is not None else float("inf"),
        )
    )
    return matching[0]


def _unit_price_in_requested_unit(o: OfferResult, req_unit: str) -> Optional[float]:
    """Normalize birim fiyatı (kanonik TL/kg, TL/m2 vb.) talep birimine (ör. TL/ton) çevirir."""
    if o.normalized_unit_price is None or o.unit_warning:
        return None
    _, req_factor = canonicalize_unit(req_unit)
    return round(float(o.normalized_unit_price) * req_factor, 4)


def _nested_if_min_supplier(
    row: int,
    sup_names: List[str],
    sup_cols: List[str],
    min_col: str,
) -> str:
    """En düşük fiyatı veren tedarikçiyi dinamik Excel IF formülü ile döndürür."""
    if len(sup_names) > 8:
        # Çok fazla tedarikçi varsa sadeleştirilmiş sabit fallback yerine INDEX/MATCH kullan
        first_c, last_c = sup_cols[0], sup_cols[-1]
        return (
            f'=IFERROR(IF({min_col}{row}>0,'
            f'INDEX(${first_c}$1:${last_c}$1,1,MATCH({min_col}{row},{first_c}{row}:{last_c}{row},0)),'
            f'"RFQ Hazır / Teklif Bekleniyor"),"RFQ Hazır / Teklif Bekleniyor")'
        )
    expr = '"RFQ Hazır / Teklif Bekleniyor"'
    for name, col in reversed(list(zip(sup_names, sup_cols))):
        safe_name = name.replace('"', "'")
        expr = f'IF(AND(ISNUMBER({col}{row}),{col}{row}={min_col}{row}),"{safe_name}",{expr})'
    return f"=IFERROR(IF({min_col}{row}>0,{expr},\"RFQ Hazır / Teklif Bekleniyor\"),\"RFQ Hazır / Teklif Bekleniyor\")"


def build_export_xlsx(detail: JobDetailResponse, rfq_text: str = "") -> bytes:
    """3 çalışma sayfalı kurumsal ve formüllü .xlsx çalışma kitabı üretir."""
    wb = Workbook()
    header_fill = PatternFill(start_color=_NAVY, end_color=_NAVY, fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True, size=10)
    sub_fill = PatternFill(start_color=_SUBHEADER, end_color=_SUBHEADER, fill_type="solid")
    sub_font = Font(color=_NAVY, bold=True, size=10)
    winner_fill = PatternFill(start_color=_WINNER_BG, end_color=_WINNER_BG, fill_type="solid")
    input_fill = PatternFill(start_color=_INPUT_BG, end_color=_INPUT_BG, fill_type="solid")
    warn_fill = PatternFill(start_color=_WARN_BG, end_color=_WARN_BG, fill_type="solid")
    total_fill = PatternFill(start_color=_TOTAL_BG, end_color=_TOTAL_BG, fill_type="solid")
    total_font = Font(color=_NAVY, bold=True, size=10)

    suppliers, _ = _collect_suppliers(detail)
    m_sup = len(suppliers)
    sup_start_idx = 6  # F kolonu
    sup_cols = [get_column_letter(sup_start_idx + i) for i in range(m_sup)]
    s_first, s_last = sup_cols[0], sup_cols[-1]

    min_idx = sup_start_idx + m_sup
    max_idx = min_idx + 1
    avg_idx = min_idx + 2
    sel_sup_idx = min_idx + 3
    sel_up_idx = min_idx + 4
    min_tot_idx = min_idx + 5
    sel_tot_idx = min_idx + 6
    notes_idx = min_idx + 7

    c_min = get_column_letter(min_idx)
    c_max = get_column_letter(max_idx)
    c_avg = get_column_letter(avg_idx)
    c_sel_sup = get_column_letter(sel_sup_idx)
    c_sel_up = get_column_letter(sel_up_idx)
    c_min_tot = get_column_letter(min_tot_idx)
    c_sel_tot = get_column_letter(sel_tot_idx)

    # =========================================================================
    # SAYFA 1: Karsilastirma (Dinamik Excel Formülleri)
    # =========================================================================
    ws1 = wb.active
    ws1.title = "Karsilastirma"
    headers1 = (
        ["Kalem Kodu", "Malzeme Adı", "Marka / Özellik", "Miktar", "Birim"]
        + suppliers
        + [
            "En Düşük Birim (MIN)",
            "En Yüksek Birim (MAX)",
            "Ortalama Birim (AVERAGE)",
            "Seçilen Tedarikçi",
            "Seçilen Birim Fiyat (TL)",
            "En Düşük Tutar (TL)",
            "Seçilen Teklif Tutarı (TL)",
            "Ticari Şartlar & Notlar",
        ]
    )
    ws1.append(headers1)
    for col_i in range(1, len(headers1) + 1):
        cell = ws1.cell(row=1, column=col_i)
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        cell.border = _BORDER
    ws1.row_dimensions[1].height = 30

    sup_col_map: Dict[str, str] = dict(zip(suppliers, sup_cols))
    selected_count_by_sup: Dict[str, int] = {s: 0 for s in suppliers}
    total_extra_shipping = 0.0

    for idx, ic in enumerate(detail.items, start=2):
        it = ic.item
        code = f"K-{it.row_index:03d}"
        row_vals: List[object] = [code, it.raw_name, it.brand_spec, float(it.quantity), it.unit]

        offer_notes: List[str] = []
        winner_sup_name = ""
        is_pinned = False

        for sup in suppliers:
            o = _offer_for_supplier(ic.offers, sup)
            if o:
                up = _unit_price_in_requested_unit(o, it.unit)
                row_vals.append(up)
                if o.unit_warning and o.unit_warning_reason:
                    offer_notes.append(f"{sup}: {o.unit_warning_reason}")
                if o.is_selected or o.is_cheapest_winner:
                    winner_sup_name = sup
                    is_pinned = bool(o.is_selected)
                    parts = [shipping_label(o)]
                    if o.shipping_type == "haric" and o.shipping_cost:
                        total_extra_shipping += float(o.shipping_cost)
                    if o.payment_terms:
                        parts.append(f"Vade: {o.payment_terms}")
                    if o.delivery_time:
                        parts.append(f"Teslim: {o.delivery_time}")
                    if o.valid_until:
                        parts.append(f"Geç.: {o.valid_until}")
                    if o.notes:
                        parts.append(o.notes)
                    offer_notes.append(f"{sup} → " + " · ".join(parts))
            else:
                row_vals.append(None)

        if winner_sup_name in selected_count_by_sup:
            selected_count_by_sup[winner_sup_name] += 1

        # Dinamik Excel formülleri (tümü IFERROR korumalı)
        f_min = f"=IFERROR(IF(COUNT({s_first}{idx}:{s_last}{idx})>0,MIN({s_first}{idx}:{s_last}{idx}),0),0)"
        f_max = f"=IFERROR(IF(COUNT({s_first}{idx}:{s_last}{idx})>0,MAX({s_first}{idx}:{s_last}{idx}),0),0)"
        f_avg = f"=IFERROR(IF(COUNT({s_first}{idx}:{s_last}{idx})>0,AVERAGE({s_first}{idx}:{s_last}{idx}),0),0)"

        if is_pinned and winner_sup_name in sup_col_map:
            p_col = sup_col_map[winner_sup_name]
            safe_w = winner_sup_name.replace('"', "'")
            f_sel_sup: object = f'=IFERROR(IF(ISNUMBER({p_col}{idx}),"{safe_w}","Seçim Bekliyor"),"Seçim Bekliyor")'
            f_sel_up = f"=IFERROR(IF(ISNUMBER({p_col}{idx}),{p_col}{idx},{c_min}{idx}),0)"
        else:
            f_sel_sup = _nested_if_min_supplier(idx, suppliers, sup_cols, c_min)
            f_sel_up = f"=IFERROR(IF({c_min}{idx}>0,{c_min}{idx},0),0)"

        f_min_tot = f"=IFERROR(IF({c_min}{idx}>0,D{idx}*{c_min}{idx},0),0)"
        f_sel_tot = f"=IFERROR(IF({c_sel_up}{idx}>0,D{idx}*{c_sel_up}{idx},0),0)"

        row_vals.extend(
            [
                f_min,
                f_max,
                f_avg,
                f_sel_sup,
                f_sel_up,
                f_min_tot,
                f_sel_tot,
                " | ".join(offer_notes) if offer_notes else it.notes,
            ]
        )
        ws1.append(row_vals)

        for col_i in range(1, len(headers1) + 1):
            c = ws1.cell(row=idx, column=col_i)
            c.border = _BORDER
            if col_i == 4:
                c.number_format = "#,##0.00"
            elif col_i in range(sup_start_idx, sup_start_idx + m_sup):
                c.number_format = '#,##0.00 "TL"'
                c.fill = input_fill
                if winner_sup_name and suppliers[col_i - sup_start_idx] == winner_sup_name:
                    c.fill = winner_fill
            elif col_i in {min_idx, max_idx, avg_idx, sel_up_idx, min_tot_idx, sel_tot_idx}:
                c.number_format = '#,##0.00 "TL"'
            if col_i in {sel_sup_idx, sel_tot_idx} and winner_sup_name:
                c.fill = winner_fill

    last_item_row = max(2, len(detail.items) + 1)
    tot_row = last_item_row + 1
    ws1.cell(row=tot_row, column=2, value="GENEL TOPLAM").font = total_font
    ws1.cell(row=tot_row, column=min_tot_idx, value=f"=IFERROR(SUM({c_min_tot}2:{c_min_tot}{last_item_row}),0)").number_format = '#,##0.00 "TL"'
    ws1.cell(row=tot_row, column=sel_tot_idx, value=f"=IFERROR(SUM({c_sel_tot}2:{c_sel_tot}{last_item_row}),0)").number_format = '#,##0.00 "TL"'
    for col_i in range(1, len(headers1) + 1):
        c = ws1.cell(row=tot_row, column=col_i)
        c.fill = total_fill
        c.font = total_font
        c.border = _BORDER
    ws1.freeze_panes = "F2"

    # =========================================================================
    # SAYFA 2: Ozet_ve_RFQ
    # =========================================================================
    ws2 = wb.create_sheet(title="Ozet_ve_RFQ")
    ws2.append(["RFQ & KARŞILAŞTIRMA ÖZET RAPORU", ""])
    ws2.merge_cells("A1:E1")
    ws2["A1"].fill = header_fill
    ws2["A1"].font = Font(color="FFFFFF", bold=True, size=12)
    ws2["A1"].alignment = Alignment(horizontal="left", vertical="center")
    ws2.row_dimensions[1].height = 26

    ws2.append(["Metrik", "Değer", "Açıklama"])
    for col_i in range(1, 4):
        c = ws2.cell(row=2, column=col_i)
        c.fill = sub_fill
        c.font = sub_font
        c.border = _BORDER

    summary_rows = [
        ("Toplam Kalem Sayısı", f"=IFERROR(COUNTA(Karsilastirma!A2:A{last_item_row}),0)", "Keşif listesindeki kalem adedi", "0"),
        ("En Ucuz Teklifler Toplamı (TL)", f"=IFERROR(SUM(Karsilastirma!{c_min_tot}2:{c_min_tot}{last_item_row}),0)", "Her kalemin MIN birim fiyat toplamı", '#,##0.00 "TL"'),
        ("Seçilen Teklifler Toplamı (TL)", f"=IFERROR(SUM(Karsilastirma!{c_sel_tot}2:{c_sel_tot}{last_item_row}),0)", "Seçilen/sabitlenen tedarikçiler toplamı", '#,##0.00 "TL"'),
        ("En Ucuz vs Seçilen Farkı (TL)", "=IFERROR(B5-B4,0)", "Pozitif değer seçilen tercihin ek maliyetidir", '#,##0.00 "TL"'),
        ("Fark Oranı (%)", "=IFERROR(IF(B4>0,(B5-B4)/B4,0),0)", "En ucuz toplama göre yüzde fark", "0.00%"),
        ("Ek Nakliye Toplamı (Hariç, TL)", round(total_extra_shipping, 2), "Seçilen tekliflerde belirtilen hariç nakliye", '#,##0.00 "TL"'),
        ("Genel Tahmini Tutar (TL)", "=IFERROR(B5+B8,0)", "Seçilen malzeme + ek nakliye toplamı", '#,##0.00 "TL"'),
    ]
    for r_idx, (label, formula, desc, num_fmt) in enumerate(summary_rows, start=3):
        ws2.cell(row=r_idx, column=1, value=label).font = Font(bold=True)
        val_cell = ws2.cell(row=r_idx, column=2, value=formula)
        val_cell.number_format = num_fmt
        ws2.cell(row=r_idx, column=3, value=desc)
        for col_i in range(1, 4):
            ws2.cell(row=r_idx, column=col_i).border = _BORDER
        if r_idx in {6, 9}:
            for col_i in range(1, 4):
                ws2.cell(row=r_idx, column=col_i).fill = winner_fill if r_idx == 9 else warn_fill

    # Tedarikçi Bazlı Kazanılan Kalem Özeti
    sup_sec_start = 11
    ws2.cell(row=sup_sec_start, column=1, value="TEDARİKÇİ BAZLI TEKLİF & KAZANILAN KALEM ÖZETİ").font = sub_font
    ws2.merge_cells(start_row=sup_sec_start, start_column=1, end_row=sup_sec_start, end_column=4)
    ws2.cell(row=sup_sec_start, column=1).fill = sub_fill

    hdr_row = sup_sec_start + 1
    for col_i, h in enumerate(
        ["Tedarikçi Adı", "Teklif Verilen Kalem", "En Ucuz Olduğu Kalem", "Seçilen Kalem Sayısı"],
        start=1,
    ):
        c = ws2.cell(row=hdr_row, column=col_i, value=h)
        c.fill = header_fill
        c.font = header_font
        c.border = _BORDER

    for offset, (sup, col_let) in enumerate(zip(suppliers, sup_cols), start=1):
        rr = hdr_row + offset
        ws2.cell(row=rr, column=1, value=sup).border = _BORDER
        c_cnt = ws2.cell(
            row=rr,
            column=2,
            value=f"=IFERROR(COUNT(Karsilastirma!{col_let}2:{col_let}{last_item_row}),0)",
        )
        c_min_win = ws2.cell(
            row=rr,
            column=3,
            value=f"=IFERROR(SUMPRODUCT((Karsilastirma!{col_let}2:{col_let}{last_item_row}=Karsilastirma!{c_min}2:{c_min}{last_item_row})*(Karsilastirma!{c_min}2:{c_min}{last_item_row}>0)),0)",
        )
        c_sel_cnt = ws2.cell(row=rr, column=4, value=selected_count_by_sup.get(sup, 0))
        for cc in (c_cnt, c_min_win, c_sel_cnt):
            cc.border = _BORDER
            cc.alignment = Alignment(horizontal="center")

    # Kopyalanabilir RFQ Metni
    rfq_start = hdr_row + len(suppliers) + 2
    ws2.cell(row=rfq_start, column=1, value="KOPYALANABİLİR RFQ METNİ (WhatsApp / E-posta)").font = sub_font
    ws2.merge_cells(start_row=rfq_start, start_column=1, end_row=rfq_start, end_column=5)
    ws2.cell(row=rfq_start, column=1).fill = sub_fill
    for line_i, line in enumerate((rfq_text or "").splitlines(), start=1):
        rr = rfq_start + line_i
        cell = ws2.cell(row=rr, column=1, value=line)
        ws2.merge_cells(start_row=rr, start_column=1, end_row=rr, end_column=5)
        cell.alignment = Alignment(wrap_text=True)

    # =========================================================================
    # SAYFA 3: Teklif_Sablonu (Geri İçe Aktarıma Tam Uyumlu Şablon)
    # =========================================================================
    ws3 = wb.create_sheet(title="Teklif_Sablonu")
    headers3 = [
        "Kalem Kodu",
        "Malzeme Adı",
        "Marka / Özellik",
        "Talep Miktarı",
        "Talep Birimi",
        "Tedarikçi Adı",
        "Birim Fiyat",
        "Para Birimi",
        "TL Kuru",
        "Teklif Birimi",
        "Paket İçeriği",
        "Nakliye Durumu",
        "Nakliye Tutarı (TL)",
        "Vade / Ödeme",
        "Teslim Süresi",
        "Geçerlilik Tarihi",
        "Not",
    ]
    ws3.append(headers3)
    for col_i in range(1, len(headers3) + 1):
        c = ws3.cell(row=1, column=col_i)
        c.fill = PatternFill(start_color=_TEAL, end_color=_TEAL, fill_type="solid")
        c.font = header_font
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        c.border = _BORDER
    ws3.row_dimensions[1].height = 28

    for r_i, ic in enumerate(detail.items, start=2):
        it = ic.item
        ws3.append(
            [
                f"K-{it.row_index:03d}",
                it.raw_name,
                it.brand_spec,
                float(it.quantity),
                it.unit,
                "",  # Tedarikçi Adı (doldurulacak)
                None,  # Birim Fiyat (doldurulacak)
                "TRY",
                1.0,
                it.unit,
                1.0,
                "Dahil",
                0.0,
                "",
                "",
                "",
                "",
            ]
        )
        for col_i in range(1, len(headers3) + 1):
            cell = ws3.cell(row=r_i, column=col_i)
            cell.border = _BORDER
            if col_i >= 6:
                cell.fill = input_fill
    ws3.freeze_panes = "C2"

    # Otomatik sütun genişlikleri
    for ws in (ws1, ws2, ws3):
        for col_cells in ws.columns:
            col_letter = get_column_letter(col_cells[0].column)
            max_len = 12
            for cell in col_cells:
                val = str(cell.value or "")
                if val.startswith("="):
                    continue
                if len(val) > max_len:
                    max_len = len(val)
            ws.column_dimensions[col_letter].width = min(max_len + 3, 42)
    ws2.column_dimensions["A"].width = 40
    ws2.column_dimensions["B"].width = 24
    ws2.column_dimensions["C"].width = 36

    out = io.BytesIO()
    wb.save(out)
    out.seek(0)
    return out.getvalue()


def build_export_csv(detail: JobDetailResponse) -> bytes:
    """Yan yana tedarikçi teklif matrisi ve seçilen teklif özetini UTF-8-SIG CSV olarak üretir."""
    suppliers, real_count = _collect_suppliers(detail)
    active_suppliers = suppliers[:real_count] if real_count > 0 else []

    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=";")
    header = ["Kalem Kodu", "Malzeme Adı", "Marka/Özellik", "Miktar", "Talep Birimi", "RFQ Durumu"]
    for sup in active_suppliers:
        header.append(f"{sup} Teklifi")
    header.extend(
        [
            "Seçilen Tedarikçi",
            "Normalize Birim Fiyat (TL)",
            "Nakliye",
            "Toplam Maliyet (TL)",
            "Vade / Ödeme",
            "Teslim Süresi",
            "Geçerlilik Tarihi",
            "Notlar",
        ]
    )
    writer.writerow(header)

    for ic in detail.items:
        it = ic.item
        row = [f"K-{it.row_index:03d}", it.raw_name, it.brand_spec, it.quantity, it.unit, ic.rfq_state]
        for sup in active_suppliers:
            o = _offer_for_supplier(ic.offers, sup)
            if o and o.normalized_unit_price is not None:
                row.append(
                    f"{o.normalized_unit_price:.2f} TL/{o.normalized_unit} | Toplam: {o.estimated_total_try:.2f} TL"
                )
            elif o:
                row.append(f"{o.raw_price} {o.currency} ({o.status})")
            else:
                row.append("")
        w = ic.winner
        row.extend(
            [
                (w.supplier_name or w.source_name) if w else "RFQ Hazır / Teklif Bekleniyor",
                round(w.normalized_unit_price, 2) if (w and w.normalized_unit_price is not None) else "",
                shipping_label(w) if w else "",
                ic.estimated_line_total if ic.estimated_line_total is not None else "",
                w.payment_terms if w else "",
                w.delivery_time if w else "",
                w.valid_until if w else "",
                " | ".join(x for x in [w.notes if w else "", w.source_url if w else ""] if x),
            ]
        )
        writer.writerow(row)

    return buf.getvalue().encode("utf-8-sig")
