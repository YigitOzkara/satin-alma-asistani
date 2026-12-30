"""Yapı Malzemeleri RFQ & Teklif Karşılaştırma Asistanı — FastAPI ana uygulaması."""

from __future__ import annotations

import asyncio
import csv
import io
from pathlib import Path
from typing import Dict, List, Optional, Set

from fastapi import FastAPI, File, HTTPException, Query, Request, UploadFile
from fastapi.responses import HTMLResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill

from app.cache.db import get_db
from app.config import BASE_DIR, logger, mask_filename, settings
from app.connectors.manual_rfq import build_manual_offer
from app.connectors.registry import get_connector_metadata, get_connectors_by_keys
from app.core.comparator import evaluate_item_offers
from app.core.normalizer import fold_tr
from app.models import (
    CompareRequest,
    ItemComparisonResponse,
    JobDetailResponse,
    JobKPIs,
    JobStatus,
    ManualRFQRequest,
    OfferResult,
    PriceStatus,
    RFQItemState,
    SourceHealthItem,
    UpdateItemsRequest,
)
from app.parsers.docx_parser import parse_docx
from app.parsers.excel_parser import parse_excel_or_csv
from app.parsers.pdf_parser import parse_pdf

APP_DIR = Path(__file__).resolve().parent

app = FastAPI(title=settings.app_name, version="2.0.0")
app.mount("/static", StaticFiles(directory=str(APP_DIR / "static")), name="static")
templates = Jinja2Templates(directory=str(APP_DIR / "templates"))


def _shipping_label(o: OfferResult) -> str:
    if o.shipping_type == "dahil":
        return "Nakliye Dahil"
    if o.shipping_type == "haric":
        if o.shipping_cost and o.shipping_cost > 0:
            return f"Hariç (+{o.shipping_cost:.2f} TL)"
        return "Nakliye Hariç (tutar belirtilmedi)"
    return "Belirtilmedi"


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
    lines.append("=" * 60)
    if supplier.strip():
        lines.append(f"Sayın Yetkili ({supplier.strip()}),")
    else:
        lines.append("Sayın Yetkili,")
    lines.append("")
    lines.append(
        "Aşağıda listelenen yapı malzemeleri için fiyat ve ticari koşulları içeren "
        "güncel teklifinizi paylaşmanızı rica ederiz."
    )
    if delivery_location.strip():
        lines.append(f"Teslim Yeri: {delivery_location.strip()}")
    if deadline.strip():
        lines.append(f"Son Teklif Tarihi: {deadline.strip()}")
    lines.append("")
    lines.append("MALZEME LİSTESİ:")
    lines.append("-" * 60)
    for it in items:
        spec = f" | Özellik: {it.brand_spec}" if it.brand_spec else ""
        item_note = f" | Not: {it.notes}" if it.notes else ""
        lines.append(
            f"{it.row_index}. {it.raw_name} — {it.quantity:g} {it.unit}{spec}{item_note}"
        )
    lines.append("-" * 60)
    lines.append("TEKLİFİNİZDE BELİRTİLMESİ RİCA OLUNAN BİLGİLER:")
    lines.append("- Birim / paket fiyatı ve para birimi (TRY / USD / EUR)")
    lines.append("- Satış birimi ve paket içeriği (ör. 50 kg torba, 1,44 m2 kutu)")
    lines.append("- Nakliye durumu (Dahil / Hariç — hariçse yaklaşık nakliye tutarı)")
    lines.append("- Ödeme vadesi / koşulları")
    lines.append("- Teslim süresi / stok durumu")
    lines.append("- Teklif geçerlilik tarihi")
    if note.strip():
        lines.append("")
        lines.append(f"Ek Not: {note.strip()}")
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

    # Opsiyonel web kaynak sağlık özeti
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
):
    db = get_db()
    if not db.get_job(job_id):
        raise HTTPException(status_code=404, detail="İş kaydı bulunamadı.")
    items = db.get_job_items(job_id)
    if not items:
        raise HTTPException(status_code=400, detail="RFQ talep listesi için kalem bulunamadı.")

    if format == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf, delimiter=";")
        writer.writerow(
            [
                "Sıra",
                "Malzeme Adı",
                "Marka / Özellik",
                "Miktar",
                "Birim",
                "Kalem Notu",
                "Tedarikçi Adı",
                "Birim / Paket Fiyatı",
                "Para Birimi (TRY/USD/EUR)",
                "Teklif Birimi",
                "Paket İçeriği",
                "Nakliye (Dahil/Hariç)",
                "Nakliye Tutarı (TL)",
                "Vade / Ödeme Notu",
                "Teslim Süresi",
                "Geçerlilik Tarihi",
                "Teklif Notu / Link",
            ]
        )
        for it in items:
            writer.writerow(
                [
                    it.row_index,
                    it.raw_name,
                    it.brand_spec,
                    it.quantity,
                    it.unit,
                    it.notes,
                    supplier.strip(),
                    "",
                    "TRY",
                    it.unit,
                    "1",
                    "",
                    "",
                    "",
                    "",
                    "",
                    "",
                ]
            )
        csv_bytes = buf.getvalue().encode("utf-8-sig")
        return StreamingResponse(
            io.BytesIO(csv_bytes),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="rfq_talep_{job_id}.csv"'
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


@app.post("/api/jobs/{job_id}/compare", response_model=JobDetailResponse)
async def compare_job(job_id: str, payload: Optional[CompareRequest] = None):
    """Opsiyonel açık web kaynaklarından referans fiyat kontrolü yapar ve mevcut RFQ teklifleriyle kıyaslar."""
    db = get_db()
    if not db.get_job(job_id):
        raise HTTPException(status_code=404, detail="İş kaydı bulunamadı.")

    items = db.get_job_items(job_id)
    if not items:
        raise HTTPException(status_code=400, detail="Karşılaştırılacak malzeme kalemi yok.")

    req = payload or CompareRequest()
    connectors = get_connectors_by_keys(req.sources)
    semaphore = asyncio.Semaphore(settings.max_concurrent_requests)

    async def _fetch_one(connector, item) -> OfferResult:
        query_norm = fold_tr(f"{item.raw_name} {item.brand_spec} {item.unit}")
        mode_tag = "demo" if settings.demo_mode else "live"
        cache_key_query = f"{mode_tag}:{query_norm}"

        if req.use_cache and settings.cache_ttl_seconds > 0:
            cached = db.get_cached_offer(connector.source_key, cache_key_query)
            if cached is not None:
                return cached

        async with semaphore:
            offer = await connector.search(item, demo_mode=settings.demo_mode)

        if req.use_cache:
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

    # Tüm mevcut manuel RFQ tekliflerini koru
    existing_manual_by_item: Dict[str, List[OfferResult]] = {}
    for o in db.get_job_offers(job_id):
        if o.is_manual and o.item_id:
            existing_manual_by_item.setdefault(o.item_id, []).append(o)

    for item in items:
        tasks = [_fetch_one(conn, item) for conn in connectors]
        auto_offers = await asyncio.gather(*tasks)
        combined = list(auto_offers) + existing_manual_by_item.get(item.item_id or "", [])
        evaluated = evaluate_item_offers(item, combined)
        db.save_item_offers(job_id, item.item_id or "", evaluated, preserve_manual=True)

    db.update_job_status(job_id, JobStatus.COMPARED)
    logger.info(
        "Referans fiyat kontrolü tamamlandı: job_id=%s items=%d sources=%d demo=%s",
        job_id,
        len(items),
        len(connectors),
        settings.demo_mode,
    )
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

    logger.info("Tedarikçi teklifi (RFQ) eklendi: job_id=%s item_id=%s", job_id, payload.item_id)
    return _build_job_detail(job_id)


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

    logger.info("Tedarikçi teklifi güncellendi: job_id=%s offer_id=%s", job_id, offer_id)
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

    logger.info("Teklif seçimi güncellendi: job_id=%s offer_id=%s", job_id, offer_id)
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

    logger.info("Manuel RFQ silindi: job_id=%s offer_id=%s", job_id, offer_id)
    return _build_job_detail(job_id)


@app.get("/api/export")
async def export_job(
    job_id: str = Query(..., min_length=1),
    format: str = Query(default="xlsx", pattern="^(xlsx|csv)$"),
):
    detail = _build_job_detail(job_id)
    db = get_db()
    db.update_job_status(job_id, JobStatus.EXPORTED)
    logger.info("Dışa aktarım yapıldı: job_id=%s format=%s", job_id, format)

    # Matriste yer alacak tedarikçi/kaynak listesi (doğrulanmamış gürültü hariç)
    matrix_suppliers: List[str] = []
    seen_sup: Set[str] = set()
    for ic in detail.items:
        for o in ic.offers:
            if o.status == PriceStatus.UNVERIFIED.value:
                continue
            sup = (o.supplier_name or o.source_name).strip()
            if sup and sup not in seen_sup:
                seen_sup.add(sup)
                matrix_suppliers.append(sup)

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

    if format == "csv":
        buf = io.StringIO()
        writer = csv.writer(buf, delimiter=";")
        header = [
            "Sıra",
            "Malzeme Adı",
            "Marka/Özellik",
            "Miktar",
            "Talep Birimi",
            "RFQ Durumu",
        ]
        for sup in matrix_suppliers:
            header.append(f"{sup} Teklifi")
        header.extend(
            [
                "Seçilen Tedarikçi",
                "Normalize Birim Fiyat (TL)",
                "Normalize Birim",
                "Nakliye",
                "Toplam Maliyet (TL)",
                "Vade / Ödeme",
                "Teslim Süresi",
                "Geçerlilik Tarihi",
                "Notlar / Link",
            ]
        )
        writer.writerow(header)

        for ic in detail.items:
            row = [
                ic.item.row_index,
                ic.item.raw_name,
                ic.item.brand_spec,
                ic.item.quantity,
                ic.item.unit,
                ic.rfq_state,
            ]
            for sup in matrix_suppliers:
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
                    (w.supplier_name or w.source_name) if w else "Seçilmedi",
                    round(w.normalized_unit_price, 2)
                    if (w and w.normalized_unit_price is not None)
                    else "",
                    f"TL/{w.normalized_unit}" if (w and w.normalized_unit) else "",
                    _shipping_label(w) if w else "",
                    ic.estimated_line_total if ic.estimated_line_total is not None else "",
                    w.payment_terms if w else "",
                    w.delivery_time if w else "",
                    w.valid_until if w else "",
                    " | ".join(x for x in [w.notes if w else "", w.source_url if w else ""] if x),
                ]
            )
            writer.writerow(row)

        csv_bytes = buf.getvalue().encode("utf-8-sig")
        return StreamingResponse(
            io.BytesIO(csv_bytes),
            media_type="text/csv; charset=utf-8",
            headers={
                "Content-Disposition": f'attachment; filename="rfq_matris_{job_id}.csv"'
            },
        )

    # Excel (.xlsx) — 3 çalışma sayfası
    wb = Workbook()
    header_fill = PatternFill(start_color="0F2942", end_color="0F2942", fill_type="solid")
    header_font = Font(color="FFFFFF", bold=True)
    winner_fill = PatternFill(start_color="E6F4EA", end_color="E6F4EA", fill_type="solid")
    warn_fill = PatternFill(start_color="FFF4E5", end_color="FFF4E5", fill_type="solid")

    # Sayfa 1: Seçilen Teklif Özeti
    ws1 = wb.active
    ws1.title = "Seçilen Teklif Özeti"
    headers1 = [
        "Sıra",
        "Malzeme Adı",
        "Marka / Özellik",
        "Miktar",
        "Talep Birimi",
        "RFQ Durumu",
        "Seçilen Tedarikçi",
        "Teklif Fiyatı",
        "Para Birimi",
        "Normalize Birim Fiyat (TL)",
        "Normalize Birim",
        "Nakliye",
        "Toplam Maliyet (TL)",
        "Vade / Ödeme",
        "Teslim Süresi",
        "Geçerlilik Tarihi",
        "Notlar / Link",
    ]
    ws1.append(headers1)
    for cell in ws1[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for ic in detail.items:
        w = ic.winner
        ws1.append(
            [
                ic.item.row_index,
                ic.item.raw_name,
                ic.item.brand_spec,
                ic.item.quantity,
                ic.item.unit,
                ic.rfq_state,
                (w.supplier_name or w.source_name) if w else "Teklif Bekleniyor",
                w.raw_price if w else None,
                w.currency if w else "",
                round(w.normalized_unit_price, 2)
                if (w and w.normalized_unit_price is not None)
                else None,
                f"TL/{w.normalized_unit}" if (w and w.normalized_unit) else "",
                _shipping_label(w) if w else "",
                ic.estimated_line_total,
                w.payment_terms if w else "",
                w.delivery_time if w else "",
                w.valid_until if w else "",
                " | ".join(x for x in [w.notes if w else "", w.source_url if w else ""] if x),
            ]
        )
        cur_row = ws1[ws1.max_row]
        fill = winner_fill if w else warn_fill
        for c in cur_row:
            c.fill = fill

    # Sayfa 2: Tedarikçi Teklif Matrisi (yan yana)
    ws2 = wb.create_sheet(title="Tedarikçi Teklif Matrisi")
    headers2 = ["Sıra", "Malzeme Adı", "Marka / Özellik", "Miktar", "Talep Birimi"]
    for sup in matrix_suppliers:
        headers2.append(f"{sup} - Birim (TL)")
        headers2.append(f"{sup} - Toplam & Şartlar")
    headers2.extend(["Seçilen Tedarikçi", "Seçilen Toplam (TL)", "Notlar"])
    ws2.append(headers2)
    for cell in ws2[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for ic in detail.items:
        row_vals = [
            ic.item.row_index,
            ic.item.raw_name,
            ic.item.brand_spec,
            ic.item.quantity,
            ic.item.unit,
        ]
        winner_col_indices: List[int] = []
        col_cursor = 6
        for sup in matrix_suppliers:
            o = _offer_for_supplier(ic.offers, sup)
            if o and o.normalized_unit_price is not None:
                unit_txt = f"{o.normalized_unit_price:.2f} TL/{o.normalized_unit}"
                terms = [_shipping_label(o)]
                if o.payment_terms:
                    terms.append(f"Vade: {o.payment_terms}")
                if o.delivery_time:
                    terms.append(f"Teslim: {o.delivery_time}")
                if o.valid_until:
                    terms.append(f"Geç.: {o.valid_until}")
                tot_txt = f"{o.estimated_total_try:.2f} TL | " + " · ".join(terms)
                row_vals.extend([unit_txt, tot_txt])
                if o.is_cheapest_winner or o.is_selected:
                    winner_col_indices.extend([col_cursor, col_cursor + 1])
            elif o:
                row_vals.extend([o.status, o.unit_warning_reason or o.notes])
            else:
                row_vals.extend(["-", "-"])
            col_cursor += 2

        w = ic.winner
        row_vals.extend(
            [
                (w.supplier_name or w.source_name) if w else "",
                ic.estimated_line_total,
                w.notes if w else ic.item.notes,
            ]
        )
        ws2.append(row_vals)
        for ci in winner_col_indices:
            ws2.cell(row=ws2.max_row, column=ci).fill = winner_fill

    # Sayfa 3: Tüm Teklif Detayları
    ws3 = wb.create_sheet(title="Tüm Teklif Detayları")
    headers3 = [
        "Sıra",
        "Malzeme Adı",
        "Tedarikçi / Kaynak",
        "Tür",
        "Ham Fiyat",
        "Para Birimi",
        "TL Kuru",
        "Teklif Birimi",
        "Paket İçeriği",
        "Normalize Birim Fiyat (TL)",
        "Birim",
        "Nakliye",
        "Nakliye Tutarı (TL)",
        "Toplam Maliyet (TL)",
        "Vade / Ödeme",
        "Teslim Süresi",
        "Geçerlilik Tarihi",
        "Birim Uyarısı",
        "Durum",
        "Seçilen",
        "Link / Kaynak URL",
        "Tarih (UTC)",
        "Notlar",
    ]
    ws3.append(headers3)
    for cell in ws3[1]:
        cell.fill = header_fill
        cell.font = header_font
        cell.alignment = Alignment(horizontal="center", vertical="center")

    for ic in detail.items:
        for o in ic.offers:
            if o.status == PriceStatus.UNVERIFIED.value:
                continue
            ws3.append(
                [
                    ic.item.row_index,
                    ic.item.raw_name,
                    o.supplier_name or o.source_name,
                    "Tedarikçi RFQ" if o.is_manual else "Web Referans",
                    o.raw_price,
                    o.currency,
                    o.fx_rate,
                    o.offer_unit,
                    o.pack_size,
                    round(o.normalized_unit_price, 2) if o.normalized_unit_price is not None else None,
                    f"TL/{o.normalized_unit}" if o.normalized_unit else "",
                    _shipping_label(o),
                    o.shipping_cost,
                    o.estimated_total_try,
                    o.payment_terms,
                    o.delivery_time,
                    o.valid_until,
                    o.unit_warning_reason if o.unit_warning else "",
                    o.status,
                    "EVET" if (o.is_cheapest_winner or o.is_selected) else "",
                    o.source_url or "",
                    o.fetched_at or "",
                    o.notes,
                ]
            )
            if o.is_cheapest_winner or o.is_selected:
                for c in ws3[ws3.max_row]:
                    c.fill = winner_fill
            elif o.unit_warning:
                for c in ws3[ws3.max_row]:
                    c.fill = warn_fill

    for ws in (ws1, ws2, ws3):
        for col in ws.columns:
            max_len = max((len(str(c.value or "")) for c in col), default=10)
            ws.column_dimensions[col[0].column_letter].width = min(max(max_len + 2, 12), 45)

    out = io.BytesIO()
    wb.save(out)
    out.seek(0)
    return StreamingResponse(
        out,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={
            "Content-Disposition": f'attachment; filename="rfq_matris_{job_id}.xlsx"'
        },
    )
