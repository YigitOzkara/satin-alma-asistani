"""Yapı Malzemeleri Satın Alma Asistanı — uçtan uca ve birim testleri."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, patch

import httpx
import pytest
from fastapi.testclient import TestClient

from app.cache.db import reset_db
from app.config import mask_filename, mask_sensitive_text, settings
from app.connectors.base import utc_now_iso
from app.core.comparator import evaluate_item_offers
from app.core.normalizer import normalize_offer_price
from app.main import app
from app.models import MaterialItem, OfferResult, PriceStatus
from app.parsers.pdf_parser import parse_pdf

SAMPLE_DIR = Path(__file__).resolve().parent.parent / "sample_data"


@pytest.fixture(autouse=True)
def isolated_db(tmp_path):
    db_file = tmp_path / "test_satin_alma.db"
    reset_db(str(db_file))
    old_demo = settings.demo_mode
    settings.demo_mode = True
    yield
    settings.demo_mode = old_demo


client = TestClient(app)


def test_index_and_static_assets():
    r = client.get("/")
    assert r.status_code == 200
    assert "Yapı Malzemeleri Satın Alma Asistanı" in r.text
    assert client.get("/static/style.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200


def test_health_and_sources():
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert len(body["sources"]) == 5


def test_log_masking():
    raw = "Musteri test@firma.com.tr tel 0532 123 45 67 VKN 1234567890 IBAN TR12 0006 1005 1978 6457 8413 26"
    masked = mask_sensitive_text(raw)
    assert "test@firma.com.tr" not in masked
    assert "0532 123 45 67" not in masked
    assert "1234567890" not in masked
    assert "TR12" not in masked
    fname = mask_filename("musteri_ozel_proje_teklif.xlsx")
    assert "musteri_ozel" not in fname
    assert fname.endswith(".xlsx")


def test_unit_normalization_and_warning():
    res_kg = normalize_offer_price(
        requested_unit="kg",
        raw_price=250.0,
        offer_unit="torba",
        pack_size=50.0,
        product_title="Çimento 50 kg Torba",
    )
    assert not res_kg.unit_warning
    assert res_kg.normalized_unit == "kg"
    assert res_kg.normalized_unit_price == pytest.approx(5.0)

    res_m2 = normalize_offer_price(
        requested_unit="m2",
        raw_price=432.0,
        offer_unit="kutu",
        pack_size=None,
        product_title="Granit Seramik 60x60 cm (1,44 m2) Kutu",
    )
    assert not res_m2.unit_warning
    assert res_m2.normalized_unit == "m2"
    assert res_m2.normalized_unit_price == pytest.approx(300.0)

    res_warn = normalize_offer_price(
        requested_unit="m2",
        raw_price=1500.0,
        offer_unit="kova",
        pack_size=1.0,
        product_title="İç Cephe Boyası Standart Kova",
    )
    assert res_warn.unit_warning
    assert res_warn.normalized_unit_price is None


def test_strict_cheapest_winner_requires_url_and_timestamp():
    item = MaterialItem(item_id="i1", row_index=1, raw_name="Portland Çimento", quantity=100, unit="kg")
    offers = [
        OfferResult(
            source_key="no_url",
            source_name="URL Yok Kaynak",
            product_title="Portland Çimento 50 kg Torba",
            raw_price=100.0,  # En ucuz ama URL yok!
            offer_unit="torba",
            pack_size=50.0,
            status=PriceStatus.VERIFIED.value,
            source_url=None,
            fetched_at=utc_now_iso(),
        ),
        OfferResult(
            source_key="no_ts",
            source_name="Tarih Yok Kaynak",
            product_title="Portland Çimento 50 kg Torba",
            raw_price=110.0,  # İkinci en ucuz ama fetched_at yok!
            offer_unit="torba",
            pack_size=50.0,
            status=PriceStatus.VERIFIED.value,
            source_url="https://example.com/cimento",
            fetched_at=None,
        ),
        OfferResult(
            source_key="valid",
            source_name="Doğrulanmış Kaynak",
            product_title="Portland Çimento 50 kg Torba",
            raw_price=240.0,
            offer_unit="torba",
            pack_size=50.0,
            status=PriceStatus.VERIFIED.value,
            source_url="https://example.com/cimento-dogru",
            fetched_at=utc_now_iso(),
        ),
    ]
    evaluated = evaluate_item_offers(item, offers)
    winners = [o for o in evaluated if o.is_cheapest_winner]
    assert len(winners) == 1
    assert winners[0].source_key == "valid"


def test_upload_validation_extension_and_size():
    r = client.post(
        "/api/upload",
        files={"file": ("malware.exe", b"abc", "application/octet-stream")},
    )
    assert r.status_code == 400

    old_limit = settings.max_upload_mb
    settings.max_upload_mb = 1
    try:
        big_bytes = b"a" * (1024 * 1024 + 10)
        r2 = client.post(
            "/api/upload",
            files={"file": ("buyuk.csv", big_bytes, "text/csv")},
        )
        assert r2.status_code == 413
    finally:
        settings.max_upload_mb = old_limit


@pytest.mark.parametrize(
    "filename",
    [
        "ornek_malzeme_listesi.csv",
        "ornek_malzeme_listesi.xlsx",
        "ornek_malzeme_listesi.docx",
        "ornek_malzeme_listesi.pdf",
    ],
)
def test_upload_all_sample_formats(filename):
    path = SAMPLE_DIR / filename
    assert path.exists(), f"Örnek dosya eksik: {path}"
    r = client.post(
        "/api/upload",
        files={"file": (filename, path.read_bytes(), "application/octet-stream")},
    )
    assert r.status_code == 200
    data = r.json()
    assert data["status"] == "PARSED"
    assert data["kpis"]["total_items"] >= 5


def test_scanned_pdf_triggers_ocr_hook_warning():
    # Minimal boş sayfa PDF (seçilebilir metin yok)
    empty_pdf = (
        b"%PDF-1.4\n1 0 obj << /Type /Catalog /Pages 2 0 R >> endobj\n"
        b"2 0 obj << /Type /Pages /Kids [3 0 R] /Count 1 >> endobj\n"
        b"3 0 obj << /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] >> endobj\n"
        b"xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n"
        b"0000000058 00000 n \n0000000115 00000 n \n"
        b"trailer << /Size 4 /Root 1 0 R >>\nstartxref\n188\n%%EOF\n"
    )
    items, warnings = parse_pdf(empty_pdf, ocr_enabled=False)
    assert items == []
    assert any("OCR" in w for w in warnings)


def test_end_to_end_demo_edit_compare_rfq_export():
    # 1. Örnek yükle
    r = client.post("/api/load-sample")
    assert r.status_code == 200
    job = r.json()
    job_id = job["job_id"]
    assert job["status"] == "PARSED"

    # 2. Satır düzenle + yeni satır ekle
    edited_items = [ic["item"] for ic in job["items"][:3]]
    edited_items[0]["quantity"] = 250
    edited_items.append(
        {
            "row_index": 4,
            "raw_name": "Silikonlu Boya",
            "brand_spec": "İç Cephe",
            "quantity": 100,
            "unit": "m2",  # Tekzen'de 'Birim uyarısı' senaryosunu tetikler
            "notes": "Test kalemi",
        }
    )
    r_edit = client.put(f"/api/jobs/{job_id}/items", json={"items": edited_items})
    assert r_edit.status_code == 200
    assert r_edit.json()["kpis"]["total_items"] == 4

    # 3. Karşılaştır (DEMO_MODE=true)
    r_cmp = client.post(f"/api/jobs/{job_id}/compare", json={"use_cache": True})
    assert r_cmp.status_code == 200
    cmp_job = r_cmp.json()
    assert cmp_job["status"] == "COMPARED"
    assert cmp_job["kpis"]["total_offers"] == 20  # 4 kalem x 5 kaynak
    assert cmp_job["kpis"]["winner_items"] >= 3

    # Tekzen boya kalemi için birim uyarısı doğrula
    paint_item = cmp_job["items"][3]
    tekzen_offer = next(o for o in paint_item["offers"] if o["source_key"] == "tekzen")
    assert tekzen_offer["unit_warning"] is True
    assert tekzen_offer["status"] == PriceStatus.UNIT_WARNING.value

    # 4. Manuel RFQ - URL'siz çok ucuz teklif kazanan OLMAMALI
    first_item_id = cmp_job["items"][0]["item"]["item_id"]
    r_rfq_no_url = client.post(
        f"/api/jobs/{job_id}/manual-rfq",
        json={
            "item_id": first_item_id,
            "supplier_name": "Küçük Nalbur",
            "raw_price": 50.0,
            "offer_unit": "torba",
            "pack_size": 50.0,
            "source_url": None,
            "notes": "Telefon fiyatı",
        },
    )
    assert r_rfq_no_url.status_code == 200
    first_offers = r_rfq_no_url.json()["items"][0]["offers"]
    no_url_offer = next(o for o in first_offers if "Küçük Nalbur" in o["source_name"])
    assert no_url_offer["is_cheapest_winner"] is False

    # 5. Manuel RFQ - URL'li çok ucuz teklif kazanan OLMALI
    r_rfq_url = client.post(
        f"/api/jobs/{job_id}/manual-rfq",
        json={
            "item_id": first_item_id,
            "supplier_name": "Ege Yapı Tedarik",
            "raw_price": 150.0,
            "offer_unit": "torba",
            "pack_size": 50.0,
            "source_url": "https://egeyapi.example.com/teklif-1",
            "notes": "Yazılı teklif",
        },
    )
    assert r_rfq_url.status_code == 200
    first_after = r_rfq_url.json()["items"][0]
    assert "Ege Yapı Tedarik" in first_after["winner"]["source_name"]

    # 6. Manuel RFQ sil
    del_id = first_after["winner"]["offer_id"]
    r_del = client.delete(f"/api/jobs/{job_id}/manual-rfq/{del_id}")
    assert r_del.status_code == 200
    assert "Ege Yapı Tedarik" not in r_del.json()["items"][0]["winner"]["source_name"]

    # 7. XLSX ve CSV export -> EXPORTED
    r_xlsx = client.get(f"/api/export?job_id={job_id}&format=xlsx")
    assert r_xlsx.status_code == 200
    assert "spreadsheetml" in r_xlsx.headers["content-type"]

    r_csv = client.get(f"/api/export?job_id={job_id}&format=csv")
    assert r_csv.status_code == 200
    assert "text/csv" in r_csv.headers["content-type"]

    r_final = client.get(f"/api/jobs/{job_id}")
    assert r_final.json()["status"] == "EXPORTED"


def test_live_mode_graceful_failure_returns_unverified():
    settings.demo_mode = False
    r = client.post(
        "/api/upload",
        files={
            "file": (
                "tek.csv",
                "Malzeme Adı;Miktar;Birim\nÇimento 50 kg;100;kg\n".encode("utf-8"),
                "text/csv",
            )
        },
    )
    job_id = r.json()["job_id"]

    # 1) Timeout
    with patch(
        "app.connectors.base.BaseConnector._fetch_html",
        new=AsyncMock(side_effect=httpx.TimeoutException("timeout")),
    ):
        r_cmp = client.post(f"/api/jobs/{job_id}/compare", json={"use_cache": False})
        assert r_cmp.status_code == 200
        offers = r_cmp.json()["items"][0]["offers"]
        assert len(offers) == 5
        assert all(o["status"] == PriceStatus.UNVERIFIED.value for o in offers)
        assert all(o["source_url"] is None for o in offers)
        assert all(o["is_cheapest_winner"] is False for o in offers)

    # 2) HTTP 403 / WAF
    req = httpx.Request("GET", "https://example.com")
    resp_403 = httpx.Response(403, request=req)
    with patch(
        "app.connectors.base.BaseConnector._fetch_html",
        new=AsyncMock(
            side_effect=httpx.HTTPStatusError("forbidden", request=req, response=resp_403)
        ),
    ):
        r_cmp2 = client.post(f"/api/jobs/{job_id}/compare", json={"use_cache": False})
        assert r_cmp2.status_code == 200
        offers2 = r_cmp2.json()["items"][0]["offers"]
        assert all(o["source_url"] is None for o in offers2)
        assert all("403" in o["notes"] for o in offers2)

    # 3) HTTP 200 WAF challenge page
    with patch(
        "app.connectors.base.BaseConnector._fetch_html",
        new=AsyncMock(return_value="<html><title>Attention Required! | Cloudflare</title><body></body></html>"),
    ):
        r_cmp3 = client.post(f"/api/jobs/{job_id}/compare", json={"use_cache": False})
        assert r_cmp3.status_code == 200
        offers3 = r_cmp3.json()["items"][0]["offers"]
        assert all(o["status"] == PriceStatus.UNVERIFIED.value for o in offers3)
        assert all(o["source_url"] is None for o in offers3)
        assert all("WAF" in o["notes"] for o in offers3)


def test_bauhaus_and_tekzen_html_parsers():
    from app.connectors.source_2 import BauhausConnector
    from app.connectors.source_3 import TekzenConnector

    item = MaterialItem(item_id="i1", row_index=1, raw_name="Silikon Mastik", quantity=2, unit="adet")

    bauhaus_html = """
    <html><body><ul><li>
      <a href="/tytan-professional-silikon-mastik-280ml-61622687">
        <div class="prodDetail">
          <h3 class="prodName">Anti Küf Silikon Mastik 280 ml Beyaz</h3>
          <span class="subInfo">Tytan Professional</span>
          <div class="priceBox"><span class="price">269,00 TL</span></div>
        </div>
      </a>
    </li></ul></body></html>
    """
    tekzen_html = """
    <html><body>
      <div class="productItem">
        <div class="productImage"><a href="/tkk-silikon-mastik-354821">img</a></div>
        <div class="productDetail">
          <div class="productMarka">TKK</div>
          <div class="productName"><a href="/tkk-silikon-mastik-354821">Silikonize Mastik Beyaz 310 ml</a></div>
          <div class="productPrice"><span class="discountPriceSpan">₺145,50</span></div>
        </div>
      </div>
    </body></html>
    """

    b_parsed = BauhausConnector()._extract_best_product(bauhaus_html, item)
    assert b_parsed is not None
    assert b_parsed["price"] == pytest.approx(269.0)
    assert b_parsed["url"] == "https://www.bauhaus.com.tr/tytan-professional-silikon-mastik-280ml-61622687"
    assert "Tytan Professional" in b_parsed["title"]

    t_parsed = TekzenConnector()._extract_best_product(tekzen_html, item)
    assert t_parsed is not None
    assert t_parsed["price"] == pytest.approx(145.50)
    assert t_parsed["url"] == "https://www.tekzen.com.tr/tkk-silikon-mastik-354821"
    assert "TKK" in t_parsed["title"]


def test_live_mode_negative_and_positive_sqlite_cache():
    settings.demo_mode = False
    r = client.post(
        "/api/upload",
        files={
            "file": (
                "cache_test.csv",
                "Malzeme Adı;Miktar;Birim\nSilikon Mastik;5;adet\n".encode("utf-8"),
                "text/csv",
            )
        },
    )
    job_id = r.json()["job_id"]

    # Negatif önbellek: ilk çağrıda 5 istek atılır, ikincisinde 0 ek istek atılır
    mock_fail = AsyncMock(side_effect=httpx.TimeoutException("timeout"))
    with patch("app.connectors.base.BaseConnector._fetch_html", new=mock_fail):
        r1 = client.post(f"/api/jobs/{job_id}/compare", json={"use_cache": True})
        assert r1.status_code == 200
        assert mock_fail.await_count == 5
        r2 = client.post(f"/api/jobs/{job_id}/compare", json={"use_cache": True})
        assert r2.status_code == 200
        assert mock_fail.await_count == 5

    # Pozitif önbellek: Bauhaus için gerçek kart HTML'i ikinci çağrıda önbellekten gelir
    bauhaus_html = """
    <html><body><a href="/silikon-test-123"><div class="prodDetail">
      <h3 class="prodName">Silikon Mastik Beyaz</h3>
      <div class="priceBox"><span class="price">199,00 TL</span></div>
    </div></a></body></html>
    """
    r_pos = client.post(
        "/api/upload",
        files={
            "file": (
                "cache_pos.csv",
                "Malzeme Adı;Miktar;Birim\nSilikon Mastik Beyaz;3;adet\n".encode("utf-8"),
                "text/csv",
            )
        },
    )
    job_pos_id = r_pos.json()["job_id"]
    mock_ok = AsyncMock(return_value=bauhaus_html)
    with patch("app.connectors.base.BaseConnector._fetch_html", new=mock_ok):
        rp1 = client.post(
            f"/api/jobs/{job_pos_id}/compare",
            json={"sources": ["bauhaus"], "use_cache": True},
        )
        assert rp1.status_code == 200
        assert mock_ok.await_count == 1
        offer = rp1.json()["items"][0]["offers"][0]
        assert offer["status"] == PriceStatus.VERIFIED.value
        assert offer["is_cheapest_winner"] is True
        assert offer["source_url"] == "https://www.bauhaus.com.tr/silikon-test-123"

        rp2 = client.post(
            f"/api/jobs/{job_pos_id}/compare",
            json={"sources": ["bauhaus"], "use_cache": True},
        )
        assert rp2.status_code == 200
        assert mock_ok.await_count == 1  # Önbellekten geldi!


def test_config_render_free_limits_clamping(monkeypatch):
    from app.config import Settings

    monkeypatch.delenv("REQUEST_TIMEOUT_SECONDS", raising=False)
    monkeypatch.delenv("MAX_CONCURRENT_REQUESTS", raising=False)
    s_def = Settings()
    assert s_def.request_timeout_seconds == pytest.approx(6.0)
    assert s_def.max_concurrent_requests == 3
    assert s_def.negative_cache_ttl_seconds == 300

    monkeypatch.setenv("REQUEST_TIMEOUT_SECONDS", "99")
    monkeypatch.setenv("MAX_CONCURRENT_REQUESTS", "50")
    s_hi = Settings()
    assert s_hi.request_timeout_seconds == pytest.approx(15.0)
    assert s_hi.max_concurrent_requests == 5


def test_demo_badge_hidden_in_live_mode_template():
    settings.demo_mode = False
    r = client.get("/")
    assert r.status_code == 200
    assert "CANLI MOD" in r.text
    assert "(Demo)" not in r.text
    assert "Canlı Mod Notu:" in r.text


def test_db_path_env_default_and_override(monkeypatch):
    from app.config import Settings

    monkeypatch.delenv("DB_PATH", raising=False)
    monkeypatch.delenv("SQLITE_DB_PATH", raising=False)
    s_default = Settings()
    assert s_default.db_path == "/tmp/app.db"
    assert s_default.sqlite_db_path == "/tmp/app.db"

    monkeypatch.setenv("DB_PATH", "/tmp/custom_render.db")
    s_custom = Settings()
    assert s_custom.db_path == "/tmp/custom_render.db"
    assert s_custom.sqlite_db_path == "/tmp/custom_render.db"


def test_render_deployment_files_and_demo_badge():
    root = SAMPLE_DIR.parent
    gitignore = (root / ".gitignore").read_text(encoding="utf-8")
    for entry in ("venv/", "__pycache__/", ".env", "*.db", "*.sqlite3", ".DS_Store"):
        assert entry in gitignore

    render_yaml = (root / "render.yaml").read_text(encoding="utf-8")
    assert "type: web" in render_yaml
    assert "env: python" in render_yaml
    assert "pip install -r requirements.txt" in render_yaml
    assert "uvicorn app.main:app --host 0.0.0.0 --port $PORT" in render_yaml
    assert "DEMO_MODE" in render_yaml
    assert "DB_PATH" in render_yaml

    app_js = (root / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert "Ürün Linki ↗" in app_js
    assert "(Demo)" in app_js
