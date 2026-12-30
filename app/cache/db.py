"""SQLite tabanlı TTL fiyat önbelleği ve iş durumu veritabanı."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from app.config import settings
from app.models import JobBackupPayload, JobStatus, MaterialItem, OfferResult

_lock = threading.Lock()


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def now_utc_iso() -> str:
    return now_utc().isoformat()


def _make_cache_key(source_key: str, query_norm: str) -> str:
    raw = f"{source_key.strip().lower()}::{query_norm.strip().lower()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


class Database:
    def __init__(self, db_path: Optional[str] = None) -> None:
        self.db_path = db_path or settings.db_path
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _conn(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path, timeout=30.0, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            conn.execute("PRAGMA foreign_keys=ON;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with _lock, self._conn() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS jobs (
                    job_id TEXT PRIMARY KEY,
                    filename_masked TEXT NOT NULL,
                    file_ext TEXT NOT NULL,
                    status TEXT NOT NULL,
                    warnings_json TEXT NOT NULL DEFAULT '[]',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS job_items (
                    item_id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    row_index INTEGER NOT NULL,
                    raw_name TEXT NOT NULL,
                    brand_spec TEXT NOT NULL DEFAULT '',
                    quantity REAL NOT NULL,
                    unit TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT '',
                    FOREIGN KEY (job_id) REFERENCES jobs(job_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS item_offers (
                    offer_id TEXT PRIMARY KEY,
                    job_id TEXT NOT NULL,
                    item_id TEXT NOT NULL,
                    source_key TEXT NOT NULL,
                    source_name TEXT NOT NULL,
                    supplier_name TEXT NOT NULL DEFAULT '',
                    is_manual INTEGER NOT NULL DEFAULT 0,
                    product_title TEXT NOT NULL DEFAULT '',
                    raw_price REAL,
                    currency TEXT NOT NULL DEFAULT 'TRY',
                    fx_rate REAL NOT NULL DEFAULT 1.0,
                    offer_unit TEXT NOT NULL DEFAULT '',
                    pack_size REAL,
                    normalized_unit TEXT,
                    normalized_unit_price REAL,
                    shipping_type TEXT NOT NULL DEFAULT 'belirtilmedi',
                    shipping_cost REAL NOT NULL DEFAULT 0.0,
                    payment_terms TEXT NOT NULL DEFAULT '',
                    delivery_time TEXT NOT NULL DEFAULT '',
                    valid_until TEXT NOT NULL DEFAULT '',
                    estimated_total_try REAL,
                    unit_warning INTEGER NOT NULL DEFAULT 0,
                    unit_warning_reason TEXT NOT NULL DEFAULT '',
                    confidence_score REAL NOT NULL DEFAULT 0.0,
                    status TEXT NOT NULL,
                    source_url TEXT,
                    fetched_at TEXT,
                    notes TEXT NOT NULL DEFAULT '',
                    is_cheapest_winner INTEGER NOT NULL DEFAULT 0,
                    is_selected INTEGER NOT NULL DEFAULT 0,
                    FOREIGN KEY (job_id) REFERENCES jobs(job_id) ON DELETE CASCADE,
                    FOREIGN KEY (item_id) REFERENCES job_items(item_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS price_cache (
                    cache_key TEXT PRIMARY KEY,
                    source_key TEXT NOT NULL,
                    query_norm TEXT NOT NULL,
                    payload_json TEXT NOT NULL,
                    fetched_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_job_items_job_id ON job_items(job_id);
                CREATE INDEX IF NOT EXISTS idx_item_offers_job_id ON item_offers(job_id);
                CREATE INDEX IF NOT EXISTS idx_item_offers_item_id ON item_offers(item_id);
                CREATE INDEX IF NOT EXISTS idx_price_cache_expires ON price_cache(expires_at);
                """
            )
            self._migrate_columns(conn)

    def _migrate_columns(self, conn: sqlite3.Connection) -> None:
        """Mevcut SQLite veritabanlarını yeni RFQ sütunlarıyla güvenli şekilde günceller."""
        existing = {
            row["name"]
            for row in conn.execute("PRAGMA table_info(item_offers)").fetchall()
        }
        migrations = [
            ("supplier_name", "TEXT NOT NULL DEFAULT ''"),
            ("fx_rate", "REAL NOT NULL DEFAULT 1.0"),
            ("shipping_type", "TEXT NOT NULL DEFAULT 'belirtilmedi'"),
            ("shipping_cost", "REAL NOT NULL DEFAULT 0.0"),
            ("payment_terms", "TEXT NOT NULL DEFAULT ''"),
            ("delivery_time", "TEXT NOT NULL DEFAULT ''"),
            ("valid_until", "TEXT NOT NULL DEFAULT ''"),
            ("estimated_total_try", "REAL"),
            ("is_selected", "INTEGER NOT NULL DEFAULT 0"),
        ]
        for col_name, col_def in migrations:
            if col_name not in existing:
                conn.execute(f"ALTER TABLE item_offers ADD COLUMN {col_name} {col_def}")

    def create_job(
        self,
        filename_masked: str,
        file_ext: str,
        items: List[MaterialItem],
        warnings: Optional[List[str]] = None,
    ) -> str:
        job_id = uuid.uuid4().hex[:12]
        ts = now_utc_iso()
        warnings_json = json.dumps(warnings or [], ensure_ascii=False)
        with _lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO jobs (job_id, filename_masked, file_ext, status, warnings_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    filename_masked,
                    file_ext,
                    JobStatus.PARSED.value,
                    warnings_json,
                    ts,
                    ts,
                ),
            )
            for idx, item in enumerate(items, start=1):
                item_id = item.item_id or uuid.uuid4().hex[:12]
                conn.execute(
                    """
                    INSERT INTO job_items (item_id, job_id, row_index, raw_name, brand_spec, quantity, unit, notes)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        item_id,
                        job_id,
                        idx,
                        item.raw_name,
                        item.brand_spec,
                        float(item.quantity),
                        item.unit,
                        item.notes,
                    ),
                )
        return job_id

    def get_job(self, job_id: str) -> Optional[Dict[str, Any]]:
        with self._conn() as conn:
            row = conn.execute(
                "SELECT * FROM jobs WHERE job_id = ?", (job_id,)
            ).fetchone()
            if not row:
                return None
            return {
                "job_id": row["job_id"],
                "filename_masked": row["filename_masked"],
                "file_ext": row["file_ext"],
                "status": row["status"],
                "warnings": json.loads(row["warnings_json"] or "[]"),
                "created_at": row["created_at"],
                "updated_at": row["updated_at"],
            }

    def list_jobs(self, limit: int = 20) -> List[Dict[str, Any]]:
        with self._conn() as conn:
            rows = conn.execute(
                """
                SELECT j.*, COUNT(i.item_id) AS item_count
                FROM jobs j
                LEFT JOIN job_items i ON i.job_id = j.job_id
                GROUP BY j.job_id
                ORDER BY j.created_at DESC
                LIMIT ?
                """,
                (limit,),
            ).fetchall()
            return [
                {
                    "job_id": r["job_id"],
                    "filename_masked": r["filename_masked"],
                    "file_ext": r["file_ext"],
                    "status": r["status"],
                    "item_count": int(r["item_count"]),
                    "created_at": r["created_at"],
                    "updated_at": r["updated_at"],
                }
                for r in rows
            ]

    def update_job_status(self, job_id: str, status: JobStatus) -> None:
        with _lock, self._conn() as conn:
            conn.execute(
                "UPDATE jobs SET status = ?, updated_at = ? WHERE job_id = ?",
                (status.value, now_utc_iso(), job_id),
            )

    def get_job_items(self, job_id: str) -> List[MaterialItem]:
        with self._conn() as conn:
            rows = conn.execute(
                "SELECT * FROM job_items WHERE job_id = ? ORDER BY row_index ASC",
                (job_id,),
            ).fetchall()
            return [
                MaterialItem(
                    item_id=r["item_id"],
                    row_index=int(r["row_index"]),
                    raw_name=r["raw_name"],
                    brand_spec=r["brand_spec"],
                    quantity=float(r["quantity"]),
                    unit=r["unit"],
                    notes=r["notes"],
                )
                for r in rows
            ]

    def replace_job_items(self, job_id: str, items: List[MaterialItem]) -> List[MaterialItem]:
        """İş kalemlerini günceller; mevcut kalem ID'leri ve manuel teklifler korunur."""
        saved_items: List[MaterialItem] = []
        with _lock, self._conn() as conn:
            existing_ids = {
                r["item_id"]
                for r in conn.execute(
                    "SELECT item_id FROM job_items WHERE job_id = ?", (job_id,)
                ).fetchall()
            }
            kept_ids = set()
            for idx, item in enumerate(items, start=1):
                item_id = (
                    item.item_id
                    if item.item_id and item.item_id in existing_ids
                    else uuid.uuid4().hex[:12]
                )
                kept_ids.add(item_id)
                if item_id in existing_ids:
                    conn.execute(
                        """
                        UPDATE job_items
                        SET row_index = ?, raw_name = ?, brand_spec = ?, quantity = ?, unit = ?, notes = ?
                        WHERE item_id = ? AND job_id = ?
                        """,
                        (
                            idx,
                            item.raw_name,
                            item.brand_spec,
                            float(item.quantity),
                            item.unit,
                            item.notes,
                            item_id,
                            job_id,
                        ),
                    )
                else:
                    conn.execute(
                        """
                        INSERT INTO job_items (item_id, job_id, row_index, raw_name, brand_spec, quantity, unit, notes)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            item_id,
                            job_id,
                            idx,
                            item.raw_name,
                            item.brand_spec,
                            float(item.quantity),
                            item.unit,
                            item.notes,
                        ),
                    )
                saved_items.append(
                    item.model_copy(update={"item_id": item_id, "row_index": idx})
                )

            removed_ids = existing_ids - kept_ids
            for rid in removed_ids:
                conn.execute(
                    "DELETE FROM job_items WHERE item_id = ? AND job_id = ?",
                    (rid, job_id),
                )

            conn.execute(
                "UPDATE jobs SET status = ?, updated_at = ? WHERE job_id = ?",
                (JobStatus.PARSED.value, now_utc_iso(), job_id),
            )
        return saved_items

    def save_item_offers(
        self,
        job_id: str,
        item_id: str,
        offers: List[OfferResult],
        preserve_manual: bool = True,
    ) -> None:
        with _lock, self._conn() as conn:
            if preserve_manual:
                conn.execute(
                    "DELETE FROM item_offers WHERE job_id = ? AND item_id = ? AND is_manual = 0",
                    (job_id, item_id),
                )
                # Manuel teklifleri tekrar eklememek için sadece otomatik teklifleri insert et
                to_insert = [o for o in offers if not o.is_manual]
                for o in offers:
                    if o.is_manual and o.offer_id:
                        conn.execute(
                            """
                            UPDATE item_offers
                            SET normalized_unit = ?, normalized_unit_price = ?,
                                fx_rate = ?, estimated_total_try = ?,
                                unit_warning = ?, unit_warning_reason = ?,
                                confidence_score = ?, status = ?, notes = ?,
                                is_cheapest_winner = ?, is_selected = ?
                            WHERE offer_id = ? AND job_id = ?
                            """,
                            (
                                o.normalized_unit,
                                o.normalized_unit_price,
                                float(o.fx_rate or 1.0),
                                o.estimated_total_try,
                                int(o.unit_warning),
                                o.unit_warning_reason,
                                float(o.confidence_score),
                                o.status,
                                o.notes,
                                int(o.is_cheapest_winner),
                                int(o.is_selected),
                                o.offer_id,
                                job_id,
                            ),
                        )
            else:
                conn.execute(
                    "DELETE FROM item_offers WHERE job_id = ? AND item_id = ?",
                    (job_id, item_id),
                )
                to_insert = offers

            for o in to_insert:
                offer_id = o.offer_id or uuid.uuid4().hex[:12]
                conn.execute(
                    """
                    INSERT INTO item_offers (
                        offer_id, job_id, item_id, source_key, source_name, supplier_name,
                        is_manual, product_title, raw_price, currency, fx_rate, offer_unit,
                        pack_size, normalized_unit, normalized_unit_price, shipping_type,
                        shipping_cost, payment_terms, delivery_time, valid_until,
                        estimated_total_try, unit_warning, unit_warning_reason,
                        confidence_score, status, source_url, fetched_at, notes,
                        is_cheapest_winner, is_selected
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        offer_id,
                        job_id,
                        item_id,
                        o.source_key,
                        o.source_name,
                        o.supplier_name or o.source_name,
                        int(o.is_manual),
                        o.product_title,
                        o.raw_price,
                        o.currency,
                        float(o.fx_rate or 1.0),
                        o.offer_unit,
                        o.pack_size,
                        o.normalized_unit,
                        o.normalized_unit_price,
                        o.shipping_type or "belirtilmedi",
                        float(o.shipping_cost or 0.0),
                        o.payment_terms or "",
                        o.delivery_time or "",
                        o.valid_until or "",
                        o.estimated_total_try,
                        int(o.unit_warning),
                        o.unit_warning_reason,
                        float(o.confidence_score),
                        o.status,
                        o.source_url,
                        o.fetched_at,
                        o.notes,
                        int(o.is_cheapest_winner),
                        int(o.is_selected),
                    ),
                )

    def add_manual_offer(self, job_id: str, offer: OfferResult) -> str:
        offer_id = offer.offer_id or uuid.uuid4().hex[:12]
        with _lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO item_offers (
                    offer_id, job_id, item_id, source_key, source_name, supplier_name,
                    is_manual, product_title, raw_price, currency, fx_rate, offer_unit,
                    pack_size, normalized_unit, normalized_unit_price, shipping_type,
                    shipping_cost, payment_terms, delivery_time, valid_until,
                    estimated_total_try, unit_warning, unit_warning_reason,
                    confidence_score, status, source_url, fetched_at, notes,
                    is_cheapest_winner, is_selected
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    offer_id,
                    job_id,
                    offer.item_id,
                    offer.source_key,
                    offer.source_name,
                    offer.supplier_name or offer.source_name,
                    1,
                    offer.product_title,
                    offer.raw_price,
                    offer.currency,
                    float(offer.fx_rate or 1.0),
                    offer.offer_unit,
                    offer.pack_size,
                    offer.normalized_unit,
                    offer.normalized_unit_price,
                    offer.shipping_type or "belirtilmedi",
                    float(offer.shipping_cost or 0.0),
                    offer.payment_terms or "",
                    offer.delivery_time or "",
                    offer.valid_until or "",
                    offer.estimated_total_try,
                    int(offer.unit_warning),
                    offer.unit_warning_reason,
                    float(offer.confidence_score),
                    offer.status,
                    offer.source_url,
                    offer.fetched_at,
                    offer.notes,
                    int(offer.is_cheapest_winner),
                    int(offer.is_selected),
                ),
            )
            conn.execute(
                "UPDATE jobs SET updated_at = ? WHERE job_id = ?",
                (now_utc_iso(), job_id),
            )
        return offer_id

    def update_manual_offer(self, job_id: str, offer_id: str, offer: OfferResult) -> Optional[str]:
        """Mevcut manuel RFQ teklifini günceller ve item_id döndürür."""
        with _lock, self._conn() as conn:
            row = conn.execute(
                "SELECT item_id FROM item_offers WHERE job_id = ? AND offer_id = ? AND is_manual = 1",
                (job_id, offer_id),
            ).fetchone()
            if not row:
                return None
            item_id = row["item_id"]
            conn.execute(
                """
                UPDATE item_offers
                SET source_name = ?, supplier_name = ?, product_title = ?,
                    raw_price = ?, currency = ?, fx_rate = ?, offer_unit = ?,
                    pack_size = ?, shipping_type = ?, shipping_cost = ?,
                    payment_terms = ?, delivery_time = ?, valid_until = ?,
                    source_url = ?, fetched_at = ?, notes = ?
                WHERE job_id = ? AND offer_id = ? AND is_manual = 1
                """,
                (
                    offer.source_name,
                    offer.supplier_name or offer.source_name,
                    offer.product_title,
                    offer.raw_price,
                    offer.currency,
                    float(offer.fx_rate or 1.0),
                    offer.offer_unit,
                    offer.pack_size,
                    offer.shipping_type or "belirtilmedi",
                    float(offer.shipping_cost or 0.0),
                    offer.payment_terms or "",
                    offer.delivery_time or "",
                    offer.valid_until or "",
                    offer.source_url,
                    offer.fetched_at,
                    offer.notes,
                    job_id,
                    offer_id,
                ),
            )
            conn.execute(
                "UPDATE jobs SET updated_at = ? WHERE job_id = ?",
                (now_utc_iso(), job_id),
            )
            return item_id

    def upsert_manual_offer(self, job_id: str, offer: OfferResult) -> str:
        """Aynı kalem + aynı tedarikçi için mevcut manuel teklifi günceller, yoksa ekler."""
        sup_norm = (offer.supplier_name or offer.source_name).strip().lower()
        with _lock, self._conn() as conn:
            row = conn.execute(
                """
                SELECT offer_id FROM item_offers
                WHERE job_id = ? AND item_id = ? AND is_manual = 1
                  AND LOWER(TRIM(supplier_name)) = ?
                LIMIT 1
                """,
                (job_id, offer.item_id, sup_norm),
            ).fetchone()
            if row:
                offer_id = row["offer_id"]
                conn.execute(
                    """
                    UPDATE item_offers
                    SET source_name = ?, supplier_name = ?, product_title = ?,
                        raw_price = ?, currency = ?, fx_rate = ?, offer_unit = ?,
                        pack_size = ?, shipping_type = ?, shipping_cost = ?,
                        payment_terms = ?, delivery_time = ?, valid_until = ?,
                        source_url = ?, fetched_at = ?, notes = ?
                    WHERE job_id = ? AND offer_id = ? AND is_manual = 1
                    """,
                    (
                        offer.source_name,
                        offer.supplier_name or offer.source_name,
                        offer.product_title,
                        offer.raw_price,
                        offer.currency,
                        float(offer.fx_rate or 1.0),
                        offer.offer_unit,
                        offer.pack_size,
                        offer.shipping_type or "belirtilmedi",
                        float(offer.shipping_cost or 0.0),
                        offer.payment_terms or "",
                        offer.delivery_time or "",
                        offer.valid_until or "",
                        offer.source_url,
                        offer.fetched_at,
                        offer.notes,
                        job_id,
                        offer_id,
                    ),
                )
                conn.execute(
                    "UPDATE jobs SET updated_at = ? WHERE job_id = ?",
                    (now_utc_iso(), job_id),
                )
                return offer_id

        return self.add_manual_offer(job_id, offer)

    def restore_job_backup(self, payload: JobBackupPayload) -> str:
        """JSON veya XLSX yedeğinden yeni bir iş kaydı, kalemler ve teklifler oluşturur."""
        job_id = uuid.uuid4().hex[:12]
        ts = now_utc_iso()
        warnings_json = json.dumps(payload.warnings or [], ensure_ascii=False)
        id_map: Dict[str, str] = {}
        row_map: Dict[int, str] = {}

        with _lock, self._conn() as conn:
            status_val = (
                payload.status
                if payload.status in {s.value for s in JobStatus}
                else JobStatus.PARSED.value
            )
            conn.execute(
                """
                INSERT INTO jobs (job_id, filename_masked, file_ext, status, warnings_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    payload.filename_masked or "yedek_oturum.json",
                    payload.file_ext or ".json",
                    status_val,
                    warnings_json,
                    ts,
                    ts,
                ),
            )
            for idx, item in enumerate(payload.items, start=1):
                new_item_id = uuid.uuid4().hex[:12]
                if item.item_id:
                    id_map[item.item_id] = new_item_id
                row_map[item.row_index or idx] = new_item_id
                row_map[idx] = new_item_id
                conn.execute(
                    """
                    INSERT INTO job_items (item_id, job_id, row_index, raw_name, brand_spec, quantity, unit, notes)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_item_id,
                        job_id,
                        idx,
                        item.raw_name,
                        item.brand_spec,
                        float(item.quantity),
                        item.unit,
                        item.notes,
                    ),
                )

            for o in payload.offers:
                mapped_item_id = id_map.get(o.item_id or "")
                if not mapped_item_id and o.item_id and o.item_id.startswith("ROW:"):
                    try:
                        mapped_item_id = row_map.get(int(o.item_id.split(":", 1)[1]))
                    except ValueError:
                        mapped_item_id = None
                if not mapped_item_id:
                    continue
                new_offer_id = uuid.uuid4().hex[:12]
                conn.execute(
                    """
                    INSERT INTO item_offers (
                        offer_id, job_id, item_id, source_key, source_name, supplier_name,
                        is_manual, product_title, raw_price, currency, fx_rate, offer_unit,
                        pack_size, normalized_unit, normalized_unit_price, shipping_type,
                        shipping_cost, payment_terms, delivery_time, valid_until,
                        estimated_total_try, unit_warning, unit_warning_reason,
                        confidence_score, status, source_url, fetched_at, notes,
                        is_cheapest_winner, is_selected
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        new_offer_id,
                        job_id,
                        mapped_item_id,
                        o.source_key or "manual_rfq",
                        o.source_name,
                        o.supplier_name or o.source_name,
                        int(o.is_manual),
                        o.product_title,
                        o.raw_price,
                        o.currency or "TRY",
                        float(o.fx_rate or 1.0),
                        o.offer_unit,
                        o.pack_size,
                        o.normalized_unit,
                        o.normalized_unit_price,
                        o.shipping_type or "belirtilmedi",
                        float(o.shipping_cost or 0.0),
                        o.payment_terms or "",
                        o.delivery_time or "",
                        o.valid_until or "",
                        o.estimated_total_try,
                        int(o.unit_warning),
                        o.unit_warning_reason,
                        float(o.confidence_score),
                        o.status,
                        o.source_url,
                        o.fetched_at or ts,
                        o.notes,
                        int(o.is_cheapest_winner),
                        int(o.is_selected),
                    ),
                )
        return job_id

    def set_selected_offer(self, job_id: str, offer_id: str) -> Optional[str]:
        """Bir teklifi seçili olarak işaretler; aynı kalemdeki diğer seçim bayraklarını temizler."""
        with _lock, self._conn() as conn:
            row = conn.execute(
                "SELECT item_id, is_selected FROM item_offers WHERE job_id = ? AND offer_id = ?",
                (job_id, offer_id),
            ).fetchone()
            if not row:
                return None
            item_id = row["item_id"]
            new_val = 0 if bool(row["is_selected"]) else 1
            conn.execute(
                "UPDATE item_offers SET is_selected = 0 WHERE job_id = ? AND item_id = ?",
                (job_id, item_id),
            )
            if new_val:
                conn.execute(
                    "UPDATE item_offers SET is_selected = 1 WHERE job_id = ? AND offer_id = ?",
                    (job_id, offer_id),
                )
            conn.execute(
                "UPDATE jobs SET updated_at = ? WHERE job_id = ?",
                (now_utc_iso(), job_id),
            )
            return item_id

    def delete_offer(self, job_id: str, offer_id: str, manual_only: bool = True) -> Optional[str]:
        """Teklifi siler ve etkilenen item_id değerini döndürür."""
        with _lock, self._conn() as conn:
            cond = "AND is_manual = 1" if manual_only else ""
            row = conn.execute(
                f"SELECT item_id FROM item_offers WHERE job_id = ? AND offer_id = ? {cond}",
                (job_id, offer_id),
            ).fetchone()
            if not row:
                return None
            item_id = row["item_id"]
            conn.execute(
                f"DELETE FROM item_offers WHERE job_id = ? AND offer_id = ? {cond}",
                (job_id, offer_id),
            )
            conn.execute(
                "UPDATE jobs SET updated_at = ? WHERE job_id = ?",
                (now_utc_iso(), job_id),
            )
            return item_id

    def update_item_winner_flags(self, job_id: str, offers: List[OfferResult]) -> None:
        with _lock, self._conn() as conn:
            for o in offers:
                if not o.offer_id:
                    continue
                conn.execute(
                    """
                    UPDATE item_offers
                    SET normalized_unit = ?, normalized_unit_price = ?,
                        fx_rate = ?, estimated_total_try = ?,
                        unit_warning = ?, unit_warning_reason = ?,
                        confidence_score = ?, status = ?, notes = ?,
                        is_cheapest_winner = ?, is_selected = ?
                    WHERE offer_id = ? AND job_id = ?
                    """,
                    (
                        o.normalized_unit,
                        o.normalized_unit_price,
                        float(o.fx_rate or 1.0),
                        o.estimated_total_try,
                        int(o.unit_warning),
                        o.unit_warning_reason,
                        float(o.confidence_score),
                        o.status,
                        o.notes,
                        int(o.is_cheapest_winner),
                        int(o.is_selected),
                        o.offer_id,
                        job_id,
                    ),
                )

    def get_job_offers(self, job_id: str, item_id: Optional[str] = None) -> List[OfferResult]:
        with self._conn() as conn:
            if item_id:
                rows = conn.execute(
                    "SELECT * FROM item_offers WHERE job_id = ? AND item_id = ? ORDER BY is_selected DESC, is_cheapest_winner DESC, is_manual DESC, source_name ASC",
                    (job_id, item_id),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM item_offers WHERE job_id = ? ORDER BY is_selected DESC, is_cheapest_winner DESC, is_manual DESC, source_name ASC",
                    (job_id,),
                ).fetchall()
            return [
                OfferResult(
                    offer_id=r["offer_id"],
                    item_id=r["item_id"],
                    source_key=r["source_key"],
                    source_name=r["source_name"],
                    supplier_name=r["supplier_name"] or r["source_name"],
                    is_manual=bool(r["is_manual"]),
                    product_title=r["product_title"],
                    raw_price=r["raw_price"],
                    currency=r["currency"],
                    fx_rate=float(r["fx_rate"] or 1.0),
                    offer_unit=r["offer_unit"],
                    pack_size=r["pack_size"],
                    normalized_unit=r["normalized_unit"],
                    normalized_unit_price=r["normalized_unit_price"],
                    shipping_type=r["shipping_type"] or "belirtilmedi",
                    shipping_cost=float(r["shipping_cost"] or 0.0),
                    payment_terms=r["payment_terms"] or "",
                    delivery_time=r["delivery_time"] or "",
                    valid_until=r["valid_until"] or "",
                    estimated_total_try=r["estimated_total_try"],
                    unit_warning=bool(r["unit_warning"]),
                    unit_warning_reason=r["unit_warning_reason"],
                    confidence_score=float(r["confidence_score"]),
                    status=r["status"],
                    source_url=r["source_url"],
                    fetched_at=r["fetched_at"],
                    notes=r["notes"],
                    is_cheapest_winner=bool(r["is_cheapest_winner"]),
                    is_selected=bool(r["is_selected"]),
                )
                for r in rows
            ]

    def get_cached_offer(self, source_key: str, query_norm: str) -> Optional[OfferResult]:
        cache_key = _make_cache_key(source_key, query_norm)
        ts = now_utc_iso()
        with self._conn() as conn:
            row = conn.execute(
                "SELECT payload_json, expires_at FROM price_cache WHERE cache_key = ?",
                (cache_key,),
            ).fetchone()
            if not row:
                return None
            if row["expires_at"] <= ts:
                conn.execute("DELETE FROM price_cache WHERE cache_key = ?", (cache_key,))
                return None
            data = json.loads(row["payload_json"])
            data.pop("offer_id", None)
            data.pop("item_id", None)
            data["is_cheapest_winner"] = False
            return OfferResult(**data)

    def set_cached_offer(
        self,
        source_key: str,
        query_norm: str,
        offer: OfferResult,
        ttl_seconds: Optional[int] = None,
    ) -> None:
        ttl = settings.cache_ttl_seconds if ttl_seconds is None else ttl_seconds
        if ttl <= 0:
            return
        cache_key = _make_cache_key(source_key, query_norm)
        fetched = offer.fetched_at or now_utc_iso()
        expires = (now_utc() + timedelta(seconds=ttl)).isoformat()
        payload = offer.model_dump(exclude={"offer_id", "item_id", "is_cheapest_winner"})
        with _lock, self._conn() as conn:
            conn.execute(
                """
                INSERT INTO price_cache (cache_key, source_key, query_norm, payload_json, fetched_at, expires_at)
                VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(cache_key) DO UPDATE SET
                    payload_json = excluded.payload_json,
                    fetched_at = excluded.fetched_at,
                    expires_at = excluded.expires_at
                """,
                (
                    cache_key,
                    source_key,
                    query_norm,
                    json.dumps(payload, ensure_ascii=False),
                    fetched,
                    expires,
                ),
            )


_db_instance: Optional[Database] = None


def get_db() -> Database:
    global _db_instance
    if _db_instance is None:
        _db_instance = Database()
    return _db_instance


def reset_db(db_path: Optional[str] = None) -> Database:
    global _db_instance
    _db_instance = Database(db_path)
    return _db_instance
