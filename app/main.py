"""Yapı Malzemeleri RFQ & Teklif Karşılaştırma Asistanı — FastAPI ana uygulaması."""

from __future__ import annotations

import asyncio
import csv
import io
import json
from pathlib import Path
from typing import Dict, List, Optional, Set

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from app.cache.db import get_db, now_utc_iso
from app.config import BASE_DIR, logger, mask_filename, settings
from app.connectors.manual_rfq import build_manual_offer
from app.connectors.registry import get_connector_metadata, get_connectors_by_keys
from app.core.comparator import evaluate_item_offers
from app.core.excel_exporter import build_export_csv, build_export_xlsx
from app.core.normalizer import fold_tr
from app.models import (
    BulkQuotesRequest,
    CompareRequest,
    ItemComparisonResponse,
    JobBackupPayload,
    JobDetailResponse,
    JobKPIs,
    JobStatus,
    ManualRFQRequest,
    OfferResult,
    PriceStatus,
    QuoteImportResponse,
    RFQItemState,
    SourceHealthItem,
    UpdateItemsRequest,
)
from app.parsers.docx_parser import parse_docx
from app.parsers.excel_parser import parse_excel_or_csv
from app.parsers.pdf_parser import parse_pdf
from app.parsers.quote_importer import extract_backup_from_xlsx, parse_quote_import_file

APP_DIR = Path(__file__).resolve().parent

app = FastAPI(title=settings.app_name, version="3.0.0")
app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))


def _build_rfq_request_text(
    job_id: str,
    items,
    supplier: str = "",
    delivery_location: str = "",
    deadline: str = "",
    note: str = "",
) -> str:
    lines: List[str] = []
    lines.append(f"TEKLİF İSTEME FORMU (RFQ) — Ref: {job_id}")
    lines.append("=" * 56)
    if supplier.strip():
        lines.append(f"Sayın Yetkili ({supplier.strip()}),")
    else:
        lines.append("Sayın Yetkili,")
    lines.append("")
    lines.append(
        "Aşağıdaki yapı malzemeleri için güncel birim fiyat ve ticari koşullarınızı paylaşmanızı rica ederiz:"
    )
    if delivery_location.strip():
        lines.append(f"Teslim Yeri: {delivery_location.strip()}")
    if deadline.strip():
        lines.append(f"Son Teklif Tarihi: {deadline.strip()}")
    lines.append("")
    for it in items:
        code = f"K-{it.row_index:03d}"
        spec = f" ({it.brand_spec})" if it.brand_spec else ""
        item_note = f" [Not: {it.notes}]" if it.notes else ""
        lines.append(f"- {code} | {it.raw_name}{spec} — {it.quantity:g} {it.unit}{item_note}")
    lines.append("")
    lines.append("Teklifte belirtilmesini rica ettiğimiz bilgiler:")
    lines.append("• Birim fiyat ve para birimi (TRY/USD/EUR)")
    lines.append("• Nakliye durumu (Dahil / Hariç — hariçse tutarı)")
    lines.append("• Ödeme vadesi, teslim süresi ve teklif geçerlilik tarihi")
    if note.strip():
        lines.append(f"• Ek Not: {note.strip()}")
    lines.append("")
    lines.append("İyi çalışmalar dileriz.")
    return "\n".join(lines)


def _build_job_detail(job_id: str) -> JobDetailResponse:
    db = get_db()
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="İş kaydı bulunamadı.")

    items = db.get_job_items(job_id)
    all_offers = db.get_job_offers(job_id)
    offers_by_item: Dict[str, List[OfferResult]] = {}
    for offer in all_offers:
        if offer.item_id:
            offers_by_item.setdefault(offer.item_id, []).append(offer)

    item_responses: List[ItemComparisonResponse] = []
    verified_items = 0
    winner_items = 0
    warning_or_unverified_items = 0
    waiting_items = 0
    quoted_items = 0
    compared_items = 0
    distinct_suppliers: Set[str] = set()
    estimated_grand_total = 0.0
    total_offers = 0
    manual_offers = 0

    for item in items:
        item_offers = offers_by_item.get(item.item_id or "", [])
        total_offers += len(item_offers)
        m_count = sum(1 for o in item_offers if o.is_manual)
        manual_offers += m_count

        valid_offers = [
            o for o in item_offers if o.status != PriceStatus.UNVERIFIED.value
        ]
        for o in valid_offers:
            name = (o.supplier_name or o.source_name).strip()
            if name:
                distinct_suppliers.add(name)

        if len(valid_offers) == 0:
            rfq_state = RFQItemState.WAITING.value
            waiting_items += 1
        elif len(valid_offers) == 1 and not any(o.is_selected for o in valid_offers):
            rfq_state = RFQItemState.RECEIVED.value
            quoted_items += 1
        else:
            rfq_state = RFQItemState.COMPARED.value
            compared_items += 1

        winner = next((o for o in item_offers if o.is_cheapest_winner), None)
        est_total: Optional[float] = None
        if winner:
            if winner.estimated_total_try is not None:
                est_total = round(winner.estimated_total_try, 2)
            elif winner.normalized_unit_price is not None:
                est_total = round(winner.normalized_unit_price * item.quantity, 2)
            if est_total is not None:
                estimated_grand_total += est_total
                winner_items += 1

        has_verified = any(
            o.status in {PriceStatus.VERIFIED.value, PriceStatus.MANUAL.value}
            and not o.unit_warning
            for o in item_offers
        )
        if has_verified:
            verified_items += 1
        elif item_offers:
            warning_or_unverified_items += 1

        item_responses.append(
            ItemComparisonResponse(
                item=item,
                offers=item_offers,
                winner=winner,
                estimated_line_total=est_total,
                rfq_state=rfq_state,
                valid_quote_count=len(valid_offers),
                manual_quote_count=m_count,
            )
        )

    kpis = JobKPIs(
        total_items=len(items),
        verified_items=verified_items,
        winner_items=winner_items,
        warning_or_unverified_items=warning_or_unverified_items,
        waiting_items=waiting_items,
        quoted_items=quoted_items,
        compared_items=compared_items,
        supplier_count=len(distinct_suppliers),
        estimated_grand_total=round(estimated_grand_total, 2),
        total_offers=total_offers,
        manual_offers=manual_offers,
    )

    auto_offers_by_source: Dict[str, List[OfferResult]] = {}
    auto_verified_total = 0
    for offer in all_offers:
        if offer.is_manual:
            continue
        auto_offers_by_source.setdefault(offer.source_key, []).append(offer)
        if offer.status in {PriceStatus.VERIFIED.value, PriceStatus.UNIT_WARNING.value}:
            auto_verified_total += 1

    has_auto_run = any(auto_offers_by_source.values())
    source_health: List[SourceHealthItem] = []
    for meta in get_connector_metadata(include_disabled=True):
        s_key = meta["source_key"]
        s_name = meta["source_name"]
        enabled = bool(meta.get("enabled", True))
        d_reason = str(meta.get("disabled_reason") or "")
        s_offers = auto_offers_by_source.get(s_key, [])

        if not enabled and not s_offers:
            source_health.append(
                SourceHealthItem(
                    source_key=s_key,
                    source_name=s_name,
                    enabled=False,
                    state="DISABLED",
                    label="Engellendi / Kapalı",
                    verified_count=0,
                    reason=d_reason,
                )
            )
            continue

        v_count = sum(
            1
            for o in s_offers
            if o.status in {PriceStatus.VERIFIED.value, PriceStatus.UNIT_WARNING.value}
        )
        if v_count > 0:
            source_health.append(
                SourceHealthItem(
                    source_key=s_key,
                    source_name=s_name,
                    enabled=enabled,
                    state="ACTIVE_DATA",
                    label=f"Aktif / Veri Döndü ({v_count})",
                    verified_count=v_count,
                )
            )
        elif s_offers:
            joined_notes = " ".join(o.notes.lower() for o in s_offers)
            if any(k in joined_notes for k in ("waf", "403", "429", "zaman aşımı", "bağlantı")):
                source_health.append(
                    SourceHealthItem(
                        source_key=s_key,
                        source_name=s_name,
                        enabled=enabled,
                        state="BLOCKED",
                        label="Engellendi / Erişim Hatası",
                        verified_count=0,
                        reason=s_offers[0].notes,
                    )
                )
            else:
                source_health.append(
                    SourceHealthItem(
                        source_key=s_key,
                        source_name=s_name,
                        enabled=enabled,
                        state="ACTIVE_EMPTY",
                        label="Aktif / Eşleşme Yok",
                        verified_count=0,
                        reason=s_offers[0].notes,
                    )
                )
        else:
            source_health.append(
                SourceHealthItem(
                    source_key=s_key,
                    source_name=s_name,
                    enabled=enabled,
                    state="ACTIVE_EMPTY" if has_auto_run else "READY",
                    label="Aktif / Sorgulanmadı" if has_auto_run else "Aktif / Hazır",
                    verified_count=0,
                )
            )

    all_auto_unverified = bool(has_auto_run and auto_verified_total == 0)

    return JobDetailResponse(
        job_id=job["job_id"],
        filename_masked=job["filename_masked"],
        file_ext=job["file_ext"],
        status=job["status"],
        demo_mode=settings.demo_mode,
        warnings=job["warnings"],
        created_at=job["created_at"],
        updated_at=job["updated_at"],
        items=item_responses,
        kpis=kpis,
        source_health=source_health,
        all_auto_unverified=all_auto_unverified,
    )


def _dispatch_parse(file_bytes: bytes, file_ext: str):
    ext = file_ext.lower()
    if ext in {".xlsx", ".xls", ".csv"}:
        return parse_excel_or_csv(file_bytes, ext)
    if ext == ".pdf":
        return parse_pdf(file_bytes)
    if ext == ".docx":
        return parse_docx(file_bytes)
    raise HTTPException(
        status_code=400,
        detail=f"Desteklenmeyen dosya uzantısı: {ext}. İzin verilenler: {', '.join(sorted(settings.allowed_extensions))}",
    )


async def _fetch_web_offer_with_cache(connector, item, use_cache: bool) -> OfferResult:
    db = get_db()
    query_norm = fold_tr(f"{item.raw_name} {item.brand_spec} {item.unit}")
    mode_tag = "demo" if settings.demo_mode else "live"
    cache_key_query = f"{mode_tag}:{query_norm}"

    if use_cache and settings.cache_ttl_seconds > 0:
        cached = db.get_cached_offer(connector.source_key, cache_key_query)
        if cached is not None:
            return cached

    offer = await connector.search(item, demo_mode=settings.demo_mode)

    if use_cache:
        if offer.status != PriceStatus.UNVERIFIED.value and settings.cache_ttl_seconds > 0:
            db.set_cached_offer(
                connector.source_key,
                cache_key_query,
                offer,
                ttl_seconds=settings.cache_ttl_seconds,
            )
        elif (
            offer.status == PriceStatus.UNVERIFIED.value
            and settings.negative_cache_ttl_seconds > 0
        ):
            db.set_cached_offer(
                connector.source_key,
                cache_key_query,
                offer,
                ttl_seconds=settings.negative_cache_ttl_seconds,
            )
    return offer


@app.get("/", response_class=HTMLResponse)
async def index(request: Request):
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "app_name": settings.app_name,
            "demo_mode": settings.demo_mode,
            "sources": get_connector_metadata(include_disabled=True),
            "max_upload_mb": settings.max_upload_mb,
            "allowed_extensions": ", ".join(sorted(settings.allowed_extensions)),
        },
    )


@app.get("/api/health")
async def health():
    return {
        "status": "ok",
        "app_name": settings.app_name,
        "demo_mode": settings.demo_mode,
        "mode": "demo" if settings.demo_mode else "rfq",
        "cache_ttl_seconds": settings.cache_ttl_seconds,
        "negative_cache_ttl_seconds": settings.negative_cache_ttl_seconds,
        "request_timeout_seconds": settings.request_timeout_seconds,
        "max_concurrent_requests": settings.max_concurrent_requests,
        "max_upload_mb": settings.max_upload_mb,
        "sources": [s["source_key"] for s in get_connector_metadata(include_disabled=False)],
        "disabled_sources": [
            s["source_key"] for s in get_connector_metadata(include_disabled=True) if not s["enabled"]
        ],
    }


@app.get("/api/sources")
async def list_sources():
    return {
        "sources": get_connector_metadata(include_disabled=True),
        "demo_mode": settings.demo_mode,
    }


@app.get("/api/sources/health")
async def sources_health():
    return {
        "demo_mode": settings.demo_mode,
        "sources": get_connector_metadata(include_disabled=True),
    }


@app.get("/api/jobs")
async def list_jobs(limit: int = Query(default=20, ge=1, le=100)):
    return {"jobs": get_db().list_jobs(limit=limit)}


@app.get("/api/jobs/{job_id}", response_model=JobDetailResponse)
async def get_job_detail(job_id: str):
    return _build_job_detail(job_id)


@app.post("/api/upload", response_model=JobDetailResponse)
async def upload_file(file: UploadFile = File(...)):
    raw_name = file.filename or "dosya"
    ext = Path(raw_name).suffix.lower()
    if ext not in settings.allowed_extensions:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Desteklenmeyen dosya uzantısı ({ext or 'yok'}). "
                f"İzin verilen uzantılar: {', '.join(sorted(settings.allowed_extensions))}"
            ),
        )

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Yüklenen dosya boş.")
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"Dosya boyutu limiti aşıldı (Maksimum {settings.max_upload_mb} MB).",
        )

    masked = mask_filename(raw_name)
    items, warnings = _dispatch_parse(content, ext)
    job_id = get_db().create_job(
        filename_masked=masked,
        file_ext=ext,
        items=items,
        warnings=warnings,
    )
    logger.info("Dosya ayrıştırıldı: job_id=%s file=%s items=%d warnings=%d", job_id, masked, len(items), len(warnings))
    return _build_job_detail(job_id)


@app.post("/api/load-sample", response_model=JobDetailResponse)
async def load_sample_file():
    sample_path = BASE_DIR / "sample_data" / "ornek_malzeme_listesi.xlsx"
    if not sample_path.exists():
        sample_path = BASE_DIR / "sample_data" / "ornek_malzeme_listesi.csv"
    if not sample_path.exists():
        raise HTTPException(status_code=404, detail="Örnek veri dosyası bulunamadı.")

    ext = sample_path.suffix.lower()
    content = sample_path.read_bytes()
    masked = mask_filename(sample_path.name)
    items, warnings = _dispatch_parse(content, ext)
    job_id = get_db().create_job(
        filename_masked=masked,
        file_ext=ext,
        items=items,
        warnings=warnings,
    )
    logger.info("Örnek dosya yüklendi: job_id=%s items=%d", job_id, len(items))
    return _build_job_detail(job_id)


@app.put("/api/jobs/{job_id}/items", response_model=JobDetailResponse)
async def update_job_items(job_id: str, payload: UpdateItemsRequest):
    db = get_db()
    if not db.get_job(job_id):
        raise HTTPException(status_code=404, detail="İş kaydı bulunamadı.")
    db.replace_job_items(job_id, payload.items)
    logger.info("Kalemler güncellendi: job_id=%s count=%d", job_id, len(payload.items))
    return _build_job_detail(job_id)


@app.get("/api/jobs/{job_id}/rfq-request")
async def generate_rfq_request(
    job_id: str,
    format: str = Query(default="json", pattern="^(json|txt|csv)$"),
    supplier: str = Query(default=""),
    delivery_location: str = Query(default=""),
    deadline: str = Query(default=""),
    note: str = Query(default=""),
    item_ids: str = Query(default=""),
):
    db = get_db()
    if not db.get_job(job_id):
        raise HTTPException(status_code=404, detail="İş kaydı bulunamadı.")
    items = db.get_job_items(job_id)
    if item_ids.strip():
        wanted = {x.strip() for x in item_ids.split(",") if x.strip()}
        filtered = [it for it in items if it.item_id in wanted]
        if filtered:
            items = filtered
    if not items:
        raise HTTPException(status_code=400, detail="RFQ talep listesi için kalem bulunamadı.")

    if format == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf, delimiter=";")
        writer.writerow(
            [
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
        )
        for it in items:
            writer.writerow(
                [
                    f"K-{it.row_index:03d}",
                    it.raw_name,
                    it.brand_spec,
                    it.quantity,
                    it.unit,
                    supplier.strip(),
                    "",
                    "TRY",
                    "1",
                    it.unit,
                    "1",
                    "Dahil",
                    "0",
                    "",
                    "",
                    "",
                    it.notes,
                ]
            )
        csv_bytes = buf.getvalue().encode("utf-8-sig")
        return StreamingResponse(
            io.BytesIO(csv_bytes),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="teklif_sablonu_{job_id}.csv"'
            },
        )

    rfq_text = _build_rfq_request_text(
        job_id=job_id,
        items=items,
        supplier=supplier,
        delivery_location=delivery_location,
        deadline=deadline,
        note=note,
    )
    if format == "txt":
        return StreamingResponse(
            io.BytesIO(rfq_text.encode("utf-8")),
            media_type="text/plain; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="rfq_talep_{job_id}.txt"'
            },
        )

    return {
        "job_id": job_id,
        "supplier": supplier.strip(),
        "item_count": len(items),
        "text": rfq_text,
    }


@app.post("/api/jobs/{job_id}/items/{item_id}/web-check")
async def item_optional_web_check(
    job_id: str,
    item_id: str,
    payload: Optional[CompareRequest] = None,
):
    """Tek bir kalem için opsiyonel açık web referans kontrolü; boş sonuçta kırmızı hata üretmez."""
    db = get_db()
    if not db.get_job(job_id):
        raise HTTPException(status_code=404, detail="İş kaydı bulunamadı.")
    items = db.get_job_items(job_id)
    target_item = next((it for it in items if it.item_id == item_id), None)
    if not target_item:
        raise HTTPException(status_code=404, detail="Kalem bulunamadı.")

    req = payload or CompareRequest()
    connectors = get_connectors_by_keys(req.sources)
    semaphore = asyncio.Semaphore(settings.max_concurrent_requests)

    async def _run_one(conn):
        async with semaphore:
            return await _fetch_web_offer_with_cache(conn, target_item, req.use_cache)

    auto_offers = await asyncio.gather(*[_run_one(c) for c in connectors])
    existing_manual = [
        o for o in db.get_job_offers(job_id, item_id=item_id) if o.is_manual
    ]
    evaluated = evaluate_item_offers(target_item, list(auto_offers) + existing_manual)
    # Gürültüyü önlemek için doğrulanamayan boş web satırlarını kaydetme
    clean_offers = [
        o for o in evaluated if o.is_manual or o.status != PriceStatus.UNVERIFIED.value
    ]
    found_web_count = sum(1 for o in clean_offers if not o.is_manual)
    db.save_item_offers(job_id, item_id, clean_offers, preserve_manual=True)

    msg = (
        f"{found_web_count} açık web kaynağından referans fiyat bulundu."
        if found_web_count > 0
        else "Açık web kataloğunda uygun ürün bulunamadı — RFQ Hazır / Teklif Bekleniyor."
    )
    return {
        "item_id": item_id,
        "found_count": found_web_count,
        "status": "found" if found_web_count > 0 else RFQItemState.WAITING.value,
        "message": msg,
        "job": _build_job_detail(job_id),
    }


@app.post("/api/jobs/{job_id}/compare", response_model=JobDetailResponse)
async def compare_job(job_id: str, payload: Optional[CompareRequest] = None):
    """Opsiyonel toplu açık web referans kontrolü (varsayılan RFQ akışında zorunlu değildir)."""
    db = get_db()
    if not db.get_job(job_id):
        raise HTTPException(status_code=404, detail="İş kaydı bulunamadı.")

    items = db.get_job_items(job_id)
    if not items:
        raise HTTPException(status_code=400, detail="Karşılaştırılacak malzeme kalemi yok.")

    req = payload or CompareRequest()
    connectors = get_connectors_by_keys(req.sources)
    semaphore = asyncio.Semaphore(settings.max_concurrent_requests)

    async def _run_one(conn, item):
        async with semaphore:
            return await _fetch_web_offer_with_cache(conn, item, req.use_cache)

    existing_manual_by_item: Dict[str, List[OfferResult]] = {}
    for o in db.get_job_offers(job_id):
        if o.is_manual and o.item_id:
            existing_manual_by_item.setdefault(o.item_id, []).append(o)

    for item in items:
        auto_offers = await asyncio.gather(*[_run_one(conn, item) for conn in connectors])
        combined = list(auto_offers) + existing_manual_by_item.get(item.item_id or "", [])
        evaluated = evaluate_item_offers(item, combined)
        db.save_item_offers(job_id, item.item_id or "", evaluated, preserve_manual=True)

    db.update_job_status(job_id, JobStatus.COMPARED)
    return _build_job_detail(job_id)


@app.post("/api/jobs/{job_id}/manual-rfq", response_model=JobDetailResponse)
async def add_manual_rfq(job_id: str, payload: ManualRFQRequest):
    db = get_db()
    if not db.get_job(job_id):
        raise HTTPException(status_code=404, detail="İş kaydı bulunamadı.")

    items = db.get_job_items(job_id)
    target_item = next((it for it in items if it.item_id == payload.item_id), None)
    if not target_item:
        raise HTTPException(status_code=404, detail="İlgili malzeme kalemi bulunamadı.")

    manual_offer = build_manual_offer(payload, target_item)
    db.add_manual_offer(job_id, manual_offer)

    item_offers = db.get_job_offers(job_id, item_id=payload.item_id)
    evaluated = evaluate_item_offers(target_item, item_offers)
    db.update_item_winner_flags(job_id, evaluated)

    if db.get_job(job_id)["status"] == JobStatus.PARSED.value:
        db.update_job_status(job_id, JobStatus.COMPARED)
    return _build_job_detail(job_id)


@app.post("/api/jobs/{job_id}/quotes/bulk", response_model=JobDetailResponse)
async def add_bulk_quotes(job_id: str, payload: BulkQuotesRequest):
    db = get_db()
    if not db.get_job(job_id):
        raise HTTPException(status_code=404, detail="İş kaydı bulunamadı.")
    items_map = {it.item_id: it for it in db.get_job_items(job_id) if it.item_id}
    touched_ids: Set[str] = set()

    for req in payload.quotes:
        target = items_map.get(req.item_id)
        if not target:
            continue
        offer = build_manual_offer(req, target)
        if payload.upsert_by_supplier:
            db.upsert_manual_offer(job_id, offer)
        else:
            db.add_manual_offer(job_id, offer)
        touched_ids.add(req.item_id)

    for iid in touched_ids:
        item_offers = db.get_job_offers(job_id, item_id=iid)
        evaluated = evaluate_item_offers(items_map[iid], item_offers)
        db.update_item_winner_flags(job_id, evaluated)

    if touched_ids and db.get_job(job_id)["status"] == JobStatus.PARSED.value:
        db.update_job_status(job_id, JobStatus.COMPARED)
    logger.info("Toplu teklif kaydedildi: job_id=%s count=%d", job_id, len(payload.quotes))
    return _build_job_detail(job_id)


@app.post("/api/jobs/{job_id}/quotes/import", response_model=QuoteImportResponse)
async def import_quotes_template(
    job_id: str,
    file: UploadFile = File(...),
    confirm: bool = Query(default=False),
    default_supplier: str = Query(default=""),
):
    db = get_db()
    if not db.get_job(job_id):
        raise HTTPException(status_code=404, detail="İş kaydı bulunamadı.")

    raw_name = file.filename or "teklif.xlsx"
    ext = Path(raw_name).suffix.lower()
    if ext not in {".xlsx", ".csv"}:
        raise HTTPException(
            status_code=400,
            detail="Teklif şablonu içe aktarımı yalnızca .xlsx ve .csv dosyalarını destekler.",
        )

    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Yüklenen dosya boş.")
    if len(content) > settings.max_upload_bytes:
        raise HTTPException(
            status_code=413,
            detail=f"Dosya boyutu limiti aşıldı (Maksimum {settings.max_upload_mb} MB).",
        )

    items = db.get_job_items(job_id)
    preview_rows, valid_requests = parse_quote_import_file(
        file_bytes=content,
        file_ext=ext,
        items=items,
        default_supplier=default_supplier,
    )

    matched_cnt = sum(1 for r in preview_rows if r.status == "matched")
    warning_cnt = sum(1 for r in preview_rows if r.status == "warning")
    error_cnt = sum(1 for r in preview_rows if r.status == "error")
    skipped_cnt = sum(1 for r in preview_rows if r.status == "skipped")

    job_detail: Optional[JobDetailResponse] = None
    if confirm and valid_requests:
        items_map = {it.item_id: it for it in items if it.item_id}
        touched: Set[str] = set()
        for req in valid_requests:
            target = items_map.get(req.item_id)
            if not target:
                continue
            offer = build_manual_offer(req, target)
            db.upsert_manual_offer(job_id, offer)
            touched.add(req.item_id)
        for iid in touched:
            item_offers = db.get_job_offers(job_id, item_id=iid)
            evaluated = evaluate_item_offers(items_map[iid], item_offers)
            db.update_item_winner_flags(job_id, evaluated)
        db.update_job_status(job_id, JobStatus.COMPARED)
        job_detail = _build_job_detail(job_id)
        logger.info("Teklif şablonu içe aktarıldı: job_id=%s imported=%d", job_id, len(valid_requests))

    return QuoteImportResponse(
        committed=bool(confirm and valid_requests),
        matched_count=matched_cnt,
        warning_count=warning_cnt,
        error_count=error_cnt,
        skipped_count=skipped_cnt,
        rows=preview_rows,
        job=job_detail,
    )


@app.put("/api/jobs/{job_id}/manual-rfq/{offer_id}", response_model=JobDetailResponse)
async def edit_manual_rfq(job_id: str, offer_id: str, payload: ManualRFQRequest):
    db = get_db()
    if not db.get_job(job_id):
        raise HTTPException(status_code=404, detail="İş kaydı bulunamadı.")

    items = db.get_job_items(job_id)
    target_item = next((it for it in items if it.item_id == payload.item_id), None)
    if not target_item:
        raise HTTPException(status_code=404, detail="İlgili malzeme kalemi bulunamadı.")

    updated_offer = build_manual_offer(payload, target_item, offer_id=offer_id)
    affected_item_id = db.update_manual_offer(job_id, offer_id, updated_offer)
    if not affected_item_id:
        raise HTTPException(status_code=404, detail="Düzenlenecek teklif kaydı bulunamadı.")

    item_offers = db.get_job_offers(job_id, item_id=affected_item_id)
    evaluated = evaluate_item_offers(target_item, item_offers)
    db.update_item_winner_flags(job_id, evaluated)
    return _build_job_detail(job_id)


@app.post("/api/jobs/{job_id}/select-offer/{offer_id}", response_model=JobDetailResponse)
async def select_offer(job_id: str, offer_id: str):
    db = get_db()
    if not db.get_job(job_id):
        raise HTTPException(status_code=404, detail="İş kaydı bulunamadı.")

    affected_item_id = db.set_selected_offer(job_id, offer_id)
    if not affected_item_id:
        raise HTTPException(status_code=404, detail="Seçilecek teklif bulunamadı.")

    items = db.get_job_items(job_id)
    target_item = next((it for it in items if it.item_id == affected_item_id), None)
    if target_item:
        item_offers = db.get_job_offers(job_id, item_id=affected_item_id)
        evaluated = evaluate_item_offers(target_item, item_offers)
        db.update_item_winner_flags(job_id, evaluated)

    if db.get_job(job_id)["status"] == JobStatus.PARSED.value:
        db.update_job_status(job_id, JobStatus.COMPARED)
    return _build_job_detail(job_id)


@app.delete("/api/jobs/{job_id}/manual-rfq/{offer_id}", response_model=JobDetailResponse)
async def delete_manual_rfq(job_id: str, offer_id: str):
    db = get_db()
    if not db.get_job(job_id):
        raise HTTPException(status_code=404, detail="İş kaydı bulunamadı.")

    affected_item_id = db.delete_offer(job_id, offer_id, manual_only=True)
    if not affected_item_id:
        raise HTTPException(status_code=404, detail="Manuel teklif kaydı bulunamadı.")

    items = db.get_job_items(job_id)
    target_item = next((it for it in items if it.item_id == affected_item_id), None)
    if target_item:
        remaining = db.get_job_offers(job_id, item_id=affected_item_id)
        evaluated = evaluate_item_offers(target_item, remaining)
        db.update_item_winner_flags(job_id, evaluated)
    return _build_job_detail(job_id)


@app.get("/api/jobs/{job_id}/backup")
async def download_job_backup(job_id: str):
    """Render Free uyku/restart riskine karşı oturumun tam JSON yedeğini indirir."""
    db = get_db()
    job = db.get_job(job_id)
    if not job:
        raise HTTPException(status_code=404, detail="İş kaydı bulunamadı.")
    items = db.get_job_items(job_id)
    offers = db.get_job_offers(job_id)
    payload = JobBackupPayload(
        backup_version="1.0",
        exported_at=now_utc_iso(),
        filename_masked=job["filename_masked"],
        file_ext=job["file_ext"],
        status=job["status"],
        warnings=job["warnings"],
        items=items,
        offers=offers,
    )
    body = json.dumps(payload.model_dump(), ensure_ascii=False, indent=2).encode("utf-8")
    return StreamingResponse(
        io.BytesIO(body),
        media_type="application/json; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="oturum_yedek_{job_id}.json"'
        },
    )


@app.post("/api/jobs/restore", response_model=JobDetailResponse)
async def restore_job_from_file(file: UploadFile = File(...)):
    """İndirilmiş .json veya .xlsx yedeğinden oturumu ve teklifleri geri yükler."""
    raw_name = file.filename or "yedek.json"
    ext = Path(raw_name).suffix.lower()
    if ext not in {".json", ".xlsx"}:
        raise HTTPException(
            status_code=400,
            detail="Geri yükleme için .json veya .xlsx yedek dosyası seçin.",
        )
    content = await file.read()
    if not content:
        raise HTTPException(status_code=400, detail="Yedek dosyası boş.")

    try:
        if ext == ".json":
            payload = JobBackupPayload(**json.loads(content.decode("utf-8")))
        else:
            payload = extract_backup_from_xlsx(content, filename_masked=mask_filename(raw_name))
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Yedek dosyası okunamadı ({exc.__class__.__name__}).")

    if not payload.items:
        raise HTTPException(status_code=400, detail="Yedek dosyasında malzeme kalemi bulunamadı.")

    db = get_db()
    new_job_id = db.restore_job_backup(payload)
    for item in db.get_job_items(new_job_id):
        item_offers = db.get_job_offers(new_job_id, item_id=item.item_id)
        if item_offers:
            evaluated = evaluate_item_offers(item, item_offers)
            db.update_item_winner_flags(new_job_id, evaluated)
    return _build_job_detail(new_job_id)


@app.post("/api/jobs/restore-json", response_model=JobDetailResponse)
async def restore_job_from_json(payload: JobBackupPayload):
    """Tarayıcı localStorage oturum snapshot'ından tek tıkla geri yükleme."""
    if not payload.items:
        raise HTTPException(status_code=400, detail="Geri yüklenecek kalem bulunamadı.")
    db = get_db()
    new_job_id = db.restore_job_backup(payload)
    for item in db.get_job_items(new_job_id):
        item_offers = db.get_job_offers(new_job_id, item_id=item.item_id)
        if item_offers:
            evaluated = evaluate_item_offers(item, item_offers)
            db.update_item_winner_flags(new_job_id, evaluated)
    return _build_job_detail(new_job_id)


@app.get("/api/export")
async def export_job(
    job_id: str = Query(..., min_length=1),
    format: str = Query(default="xlsx", pattern="^(xlsx|csv)$"),
):
    detail = _build_job_detail(job_id)
    db = get_db()
    db.update_job_status(job_id, JobStatus.EXPORTED)
    logger.info("Dışa aktarım yapıldı: job_id=%s format=%s", job_id, format)

    if format == "csv":
        csv_bytes = build_export_csv(detail)
        return StreamingResponse(
            io.BytesIO(csv_bytes),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="rfq_karsilastirma_{job_id}.csv"'
            },
        )

    rfq_text = _build_rfq_request_text(
        job_id=job_id,
        items=[ic.item for ic in detail.items],
    )
    xlsx_bytes = build_export_xlsx(detail, rfq_text=rfq_text)
    return StreamingResponse(
        io.BytesIO(xlsx_bytes),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="rfq_karsilastirma_{job_id}.xlsx"'
        },
    )
