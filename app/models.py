"""Uygulama veri modelleri (Pydantic v2)."""

from __future__ import annotations

from enum import Enum
from typing import List, Optional

from pydantic import BaseModel, Field, field_validator


class JobStatus(str, Enum):
    PARSED = "PARSED"
    COMPARED = "COMPARED"
    EXPORTED = "EXPORTED"


class PriceStatus(str, Enum):
    VERIFIED = "Fiyat doğrulandı"
    UNVERIFIED = "Fiyat doğrulanamadı"
    UNIT_WARNING = "Birim uyarısı"
    MANUAL = "Manuel Teklif"


class MaterialItem(BaseModel):
    item_id: Optional[str] = None
    row_index: int = 1
    raw_name: str = Field(..., min_length=1, max_length=500)
    brand_spec: str = Field(default="", max_length=300)
    quantity: float = Field(default=1.0, gt=0)
    unit: str = Field(default="adet", max_length=50)
    notes: str = Field(default="", max_length=500)

    @field_validator("raw_name", "brand_spec", "unit", "notes", mode="before")
    @classmethod
    def _strip_text(cls, v: object) -> str:
        if v is None:
            return ""
        return str(v).strip()

    @field_validator("unit", mode="after")
    @classmethod
    def _default_unit(cls, v: str) -> str:
        return v or "adet"


class OfferResult(BaseModel):
    offer_id: Optional[str] = None
    item_id: Optional[str] = None
    source_key: str
    source_name: str
    is_manual: bool = False
    product_title: str = ""
    raw_price: Optional[float] = None
    currency: str = "TRY"
    offer_unit: str = ""
    pack_size: Optional[float] = None
    normalized_unit: Optional[str] = None
    normalized_unit_price: Optional[float] = None
    unit_warning: bool = False
    unit_warning_reason: str = ""
    confidence_score: float = Field(default=0.0, ge=0.0, le=1.0)
    status: str = PriceStatus.UNVERIFIED.value
    source_url: Optional[str] = None
    fetched_at: Optional[str] = None
    notes: str = ""
    is_cheapest_winner: bool = False


class ManualRFQRequest(BaseModel):
    item_id: str = Field(..., min_length=1)
    supplier_name: str = Field(..., min_length=1, max_length=200)
    raw_price: float = Field(..., gt=0)
    offer_unit: str = Field(default="adet", min_length=1, max_length=50)
    pack_size: float = Field(default=1.0, gt=0)
    source_url: Optional[str] = Field(default=None, max_length=1000)
    notes: str = Field(default="", max_length=500)

    @field_validator("source_url", mode="before")
    @classmethod
    def _clean_url(cls, v: object) -> Optional[str]:
        if v is None:
            return None
        s = str(v).strip()
        return s or None


class UpdateItemsRequest(BaseModel):
    items: List[MaterialItem]


class CompareRequest(BaseModel):
    sources: Optional[List[str]] = None
    use_cache: bool = True


class JobSummaryResponse(BaseModel):
    job_id: str
    filename_masked: str
    file_ext: str
    status: str
    item_count: int = 0
    created_at: str
    updated_at: str


class ItemComparisonResponse(BaseModel):
    item: MaterialItem
    offers: List[OfferResult] = Field(default_factory=list)
    winner: Optional[OfferResult] = None
    estimated_line_total: Optional[float] = None


class JobKPIs(BaseModel):
    total_items: int = 0
    verified_items: int = 0
    winner_items: int = 0
    warning_or_unverified_items: int = 0
    estimated_grand_total: float = 0.0
    total_offers: int = 0
    manual_offers: int = 0


class SourceHealthItem(BaseModel):
    source_key: str
    source_name: str
    enabled: bool = True
    state: str = "READY"  # ACTIVE_DATA | ACTIVE_EMPTY | BLOCKED | DISABLED | READY
    label: str = "Aktif / Hazır"
    verified_count: int = 0
    reason: str = ""


class JobDetailResponse(BaseModel):
    job_id: str
    filename_masked: str
    file_ext: str
    status: str
    demo_mode: bool
    warnings: List[str] = Field(default_factory=list)
    created_at: str
    updated_at: str
    items: List[ItemComparisonResponse] = Field(default_factory=list)
    kpis: JobKPIs = Field(default_factory=JobKPIs)
    source_health: List[SourceHealthItem] = Field(default_factory=list)
    all_auto_unverified: bool = False
