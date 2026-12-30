"""Uygulama yapılandırması ve kurumsal log maskeleme araçları."""

from __future__ import annotations

import hashlib
import logging
import os
import re
from pathlib import Path
from typing import Set

from dotenv import load_dotenv
from pydantic import BaseModel, Field

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent.parent


def _parse_bool(value: str | None, default: bool = False) -> bool:
    if value is None:
        return default
    return value.strip().lower() in {"1", "true", "yes", "evet", "on"}


class Settings(BaseModel):
    app_name: str = Field(
        default_factory=lambda: os.getenv(
            "APP_NAME", "Yapı Malzemeleri RFQ & Teklif Karşılaştırma Asistanı"
        )
    )
    demo_mode: bool = Field(
        default_factory=lambda: _parse_bool(os.getenv("DEMO_MODE"), False)
    )
    request_timeout_seconds: float = Field(
        default_factory=lambda: min(
            15.0, max(1.0, float(os.getenv("REQUEST_TIMEOUT_SECONDS", "6.0")))
        )
    )
    rate_limit_per_source_rps: float = Field(
        default_factory=lambda: min(
            5.0, max(0.2, float(os.getenv("RATE_LIMIT_PER_SOURCE_RPS", "1.0")))
        )
    )
    max_concurrent_requests: int = Field(
        default_factory=lambda: min(
            5, max(1, int(os.getenv("MAX_CONCURRENT_REQUESTS", "3")))
        )
    )
    cache_ttl_seconds: int = Field(
        default_factory=lambda: max(
            0, int(os.getenv("CACHE_TTL_SECONDS", "3600"))
        )
    )
    negative_cache_ttl_seconds: int = Field(
        default_factory=lambda: max(
            0, int(os.getenv("NEGATIVE_CACHE_TTL_SECONDS", "300"))
        )
    )
    max_response_bytes: int = Field(
        default_factory=lambda: max(
            65536, int(os.getenv("MAX_RESPONSE_BYTES", "1500000"))
        )
    )
    max_upload_mb: int = Field(
        default_factory=lambda: max(1, int(os.getenv("MAX_UPLOAD_MB", "10")))
    )
    allowed_extensions: Set[str] = Field(
        default_factory=lambda: {".xlsx", ".xls", ".csv", ".pdf", ".docx"}
    )
    db_path: str = Field(
        default_factory=lambda: os.getenv("DB_PATH")
        or os.getenv("SQLITE_DB_PATH")
        or "/tmp/app.db"
    )
    log_level: str = Field(
        default_factory=lambda: os.getenv("LOG_LEVEL", "INFO").upper()
    )
    ocr_enabled: bool = Field(
        default_factory=lambda: _parse_bool(os.getenv("OCR_ENABLED"), False)
    )

    @property
    def sqlite_db_path(self) -> str:
        return self.db_path

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


settings = Settings()

# Hassas kurumsal veri maskeleme regex kalıpları
_EMAIL_RE = re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b")
_IBAN_RE = re.compile(r"\bTR\d{2}(?:\s?\d{4}){5}\s?\d{2}\b", re.IGNORECASE)
_TR_PHONE_RE = re.compile(
    r"(?:\+?90[\s\-]?)?(?:\(?0?\d{3}\)?[\s\-]?)\d{3}[\s\-]?\d{2}[\s\-]?\d{2}"
)
_VKN_TCKN_RE = re.compile(r"(?<!\d)\d{10,11}(?!\d)")


def mask_sensitive_text(text: str) -> str:
    """Log satırlarındaki e-posta, telefon, IBAN ve VKN/TCKN verilerini maskeler."""
    if not text:
        return ""
    masked = _EMAIL_RE.sub("[EMAIL_MASKELI]", str(text))
    masked = _IBAN_RE.sub("[IBAN_MASKELI]", masked)
    masked = _TR_PHONE_RE.sub("[TELEFON_MASKELI]", masked)
    masked = _VKN_TCKN_RE.sub("[NO_MASKELI]", masked)
    return masked


def mask_filename(filename: str) -> str:
    """Dosya adını loglarda ham proje/müşteri bilgisi sızdırmayacak şekilde maskeler."""
    if not filename:
        return "***"
    p = Path(filename)
    ext = p.suffix.lower()
    digest = hashlib.sha256(p.name.encode("utf-8", errors="ignore")).hexdigest()[:6]
    return f"***_{digest}{ext}"


def mask_query(query: str) -> str:
    """Arama sorgularını loglarda kısa özet olarak maskeler."""
    if not query:
        return ""
    digest = hashlib.sha256(query.encode("utf-8", errors="ignore")).hexdigest()[:8]
    return f"q_hash={digest} len={len(query)}"


class SensitiveDataFilter(logging.Filter):
    """Tüm log mesajlarından hassas kurumsal verileri filtreler."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            rendered = record.getMessage()
            record.msg = mask_sensitive_text(rendered)
            record.args = ()
        except Exception:
            pass
        return True


def configure_logging() -> logging.Logger:
    """Maskeleme filtreli uygulama logger'ını yapılandırır."""
    level = getattr(logging, settings.log_level, logging.INFO)
    logger = logging.getLogger("satin_alma")
    logger.setLevel(level)
    if not logger.handlers:
        handler = logging.StreamHandler()
        handler.setFormatter(
            logging.Formatter(
                "%(asctime)s | %(levelname)s | %(name)s | %(message)s"
            )
        )
        handler.addFilter(SensitiveDataFilter())
        logger.addHandler(handler)
    logger.propagate = False
    return logger


logger = configure_logging()
