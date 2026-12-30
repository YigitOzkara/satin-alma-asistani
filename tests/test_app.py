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
    assert "RFQ" in r.text
    assert client.get("/static/style.css").status_code == 200
    assert client.get("/static/app.js").status_code == 200


def test_health_and_sources():
    r = client.get("/api/health")
    assert r.status_code == 200
    body = r.json()
    assert body["status"] == "ok"
    assert len(body["sources"]) == 6
    assert set(body["disabled_sources"]) == {"koctas", "trendyol", "hepsiburada"}

    rs = client.get("/api/sources/health")
    assert rs.status_code == 200
    assert len(rs.json()["sources"]) == 9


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
    assert cmp_job["kpis"]["total_offers"] == 24  # 4 kalem x 6 aktif kaynak
    assert cmp_job["kpis"]["winner_items"] >= 3
    assert cmp_job["all_auto_unverified"] is False
    health_map = {s["source_key"]: s for s in cmp_job["source_health"]}
    assert health_map["yapimarka"]["state"] == "ACTIVE_DATA"
    assert health_map["koctas"]["state"] == "DISABLED"

    # Tekzen boya kalemi için birim uyarısı doğrula
    paint_item = cmp_job["items"][3]
    tekzen_offer = next(o for o in paint_item["offers"] if o["source_key"] == "tekzen")
    assert tekzen_offer["unit_warning"] is True
    assert tekzen_offer["status"] == PriceStatus.UNIT_WARNING.value

    # 4. Manuel RFQ - Tedarikçi teklifi web URL'si olmadan da en uygun teklif adayı olabilir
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
    assert no_url_offer["is_cheapest_winner"] is True

    # 5. Daha ucuz başka bir tedarikçi teklifi (URL'li) gelince yeni kazanan olur
    r_rfq_url = client.post(
        f"/api/jobs/{job_id}/manual-rfq",
        json={
            "item_id": first_item_id,
            "supplier_name": "Ege Yapı Tedarik",
            "raw_price": 40.0,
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
        assert len(offers) == 6
        assert all(o["status"] == PriceStatus.UNVERIFIED.value for o in offers)
        assert all(o["source_url"] is None for o in offers)
        assert all(o["is_cheapest_winner"] is False for o in offers)
        assert r_cmp.json()["all_auto_unverified"] is True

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

    # Negatif önbellek: ilk çağrıda 6 aktif kaynak için istek atılır, ikincisinde 0 ek istek atılır
    mock_fail = AsyncMock(side_effect=httpx.TimeoutException("timeout"))
    with patch("app.connectors.base.BaseConnector._fetch_html", new=mock_fail):
        r1 = client.post(f"/api/jobs/{job_id}/compare", json={"use_cache": True})
        assert r1.status_code == 200
        assert mock_fail.await_count == 6
        r2 = client.post(f"/api/jobs/{job_id}/compare", json={"use_cache": True})
        assert r2.status_code == 200
        assert mock_fail.await_count == 6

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
    assert "RFQ &amp; TEKLİF MODU" in r.text
    assert "(Demo)" not in r.text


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
    assert "Ürün Linki ↗" not in app_js or "Link ↗" in app_js
    assert "(Demo)" in app_js


def test_strict_material_matcher_rejects_accessories():
    from app.core.matcher import assess_material_match

    # Negatif aksesuar / yan ürün vakaları (reddedilmeli)
    neg_cases = [
        (MaterialItem(row_index=1, raw_name="Tuğla", unit="adet"), "Geberit Pisuvar Tuğla Duvar Montaj Vidası"),
        (MaterialItem(row_index=1, raw_name="Tuğla", unit="adet"), "8x80 Tuğla Dübeli 100 Adet"),
        (MaterialItem(row_index=1, raw_name="Çimento", unit="kg"), "Silikon Çimento Kalıbı Yuvarlak"),
        (MaterialItem(row_index=1, raw_name="Çimento", unit="kg"), "Plastik Harç ve Çimento Kovası 20 L"),
        (MaterialItem(row_index=1, raw_name="Çimento", unit="kg"), "T-One Cement Çimento Mat Porselen Tezgah"),
        (MaterialItem(row_index=1, raw_name="Demir", unit="adet"), "Demir Boru Askısı Kelepçesi"),
        (MaterialItem(row_index=1, raw_name="Alçıpan Levha", unit="adet"), "Alçıpan Vidası 3,5x35 mm 100 Adet"),
        (MaterialItem(row_index=1, raw_name="İç Cephe Boyası", unit="adet"), "Luna Boya Fırçası No 60"),
        (MaterialItem(row_index=1, raw_name="Silikon Mastik", unit="adet"), "Sıcak Silikon Tabancası 40W"),
        (MaterialItem(row_index=1, raw_name="Laminat Parke", unit="m2"), "Ses Yalıtımı 3mm Parke Altı Şilte"),
        (MaterialItem(row_index=1, raw_name="Laminat Parke", unit="m2"), "Torex Laminat Parke Çivisi Başsız Sarı Fosfat 2x30 mm"),
        (MaterialItem(row_index=1, raw_name="Tuğla", unit="adet"), "BOSCH EXPERT Tuğla ve Ahşap Delme Pançı 32 mm"),
    ]
    for item, title in neg_cases:
        res = assess_material_match(item, title)
        assert res.is_rejected is True, f"Reddedilmeliydi: {item.raw_name} -> {title} ({res})"

    # Pozitif eşleşmeler (>= 0.70 olmalı)
    pos_cases = [
        (MaterialItem(row_index=1, raw_name="Portland Çimento 42,5R", unit="kg"), "Portland Çimento CEM II 42,5R 50 kg Torba"),
        (MaterialItem(row_index=1, raw_name="Alçıpan Vidası", unit="adet"), "Yıldız Başlı Alçıpan Vidası 3,5x35 mm"),
        (MaterialItem(row_index=1, raw_name="İç Cephe Boyası", brand_spec="Beyaz", unit="adet"), "Permolit Beyaz İç Cephe Boyası 12L"),
    ]
    for item, title in pos_cases:
        res = assess_material_match(item, title)
        assert res.is_rejected is False, f"Kabul edilmeliydi: {item.raw_name} -> {title} ({res})"
        assert res.confidence >= 0.70, f"Güven >= 0.70 olmalıydı: {item.raw_name} -> {title} ({res})"


def test_comparator_blocks_auto_winner_below_70_confidence():
    item = MaterialItem(
        item_id="i1",
        row_index=1,
        raw_name="İç Cephe Boyası",
        brand_spec="Beyaz",
        quantity=1,
        unit="adet",
    )
    offers = [
        OfferResult(
            source_key="conflict",
            source_name="Düşük Güven Kaynak",
            product_title="Polisan Dış Cephe Boyası Beyaz 2,5 Lt",  # iç/dış çakışması -> max 0.55
            raw_price=100.0,
            offer_unit="adet",
            pack_size=1.0,
            status=PriceStatus.VERIFIED.value,
            source_url="https://example.com/dis-boya",
            fetched_at=utc_now_iso(),
        ),
        OfferResult(
            source_key="exact",
            source_name="Yüksek Güven Kaynak",
            product_title="Permolit İç Cephe Boyası Beyaz 12 L",
            raw_price=950.0,
            offer_unit="adet",
            pack_size=1.0,
            status=PriceStatus.VERIFIED.value,
            source_url="https://example.com/ic-boya",
            fetched_at=utc_now_iso(),
        ),
    ]
    evaluated = evaluate_item_offers(item, offers)
    winners = [o for o in evaluated if o.is_cheapest_winner]
    assert len(winners) == 1
    assert winners[0].source_key == "exact"
    low_offer = next(o for o in evaluated if o.source_key == "conflict")
    assert low_offer.confidence_score < 0.70
    assert "%70" in low_offer.notes


def test_direct_product_url_and_new_connectors_parsers():
    from app.connectors.base import _is_direct_product_url
    from app.connectors.source_6 import YapimarkaConnector
    from app.connectors.source_7 import KolayYapiConnector

    # Arama/kategori/marka linkleri reddedilmeli
    assert _is_direct_product_url("https://www.yapimarka.com/arama?q=boya", "https://www.yapimarka.com") is False
    assert _is_direct_product_url("https://www.kolayyapi.com/arama/parke", "https://www.kolayyapi.com") is False
    assert _is_direct_product_url("https://www.bauhaus.com.tr/search?q=silikon", "https://www.bauhaus.com.tr") is False
    assert _is_direct_product_url("https://www.kolayyapi.com/kategori/laminat-parke", "https://www.kolayyapi.com") is False
    assert _is_direct_product_url("https://www.kolayyapi.com/marka/agt", "https://www.kolayyapi.com") is False
    # Gerçek ürün linkleri kabul edilmeli
    assert _is_direct_product_url("https://www.yapimarka.com/kalekim-siva-25-kg", "https://www.yapimarka.com") is True
    assert _is_direct_product_url("https://www.kolayyapi.com/urun/vario-clic-unye", "https://www.kolayyapi.com") is True

    ym_html = """
    <html><body><a href="/kalekim-saten-siva-25-kg"><div class="urun-kart">
      <span class="urun-kart-marka">Kalekim</span>
      <h3 class="urun-kart-ad">Bi'Boya İç Cephe Boyası Beyaz 25 Kg</h3>
      <div class="tabular">₺3.000,00</div>
    </div></a></body></html>
    """
    item_boya = MaterialItem(row_index=1, raw_name="İç Cephe Boyası", brand_spec="Beyaz", unit="adet")
    ym_res = YapimarkaConnector()._extract_best_product(ym_html, item_boya)
    assert ym_res is not None
    assert ym_res["price"] == pytest.approx(3000.0)
    assert ym_res["currency"] == "TRY"
    assert ym_res["url"] == "https://www.yapimarka.com/kalekim-saten-siva-25-kg"

    idea_html = """
    <html><body><div class="showcase">
      <div class="showcase-brand"><a>Vario</a></div>
      <div class="showcase-title"><a href="/urun/vario-clic-laminat-parke">Clic 8 mm Laminat Parke</a></div>
      <div class="showcase-price"><div class="showcase-price-old">550,00 TL</div><div class="showcase-price-new">445,46 TL</div></div>
    </div></body></html>
    """
    item_parke = MaterialItem(row_index=1, raw_name="Laminat Parke", unit="m2")
    ky_res = KolayYapiConnector()._extract_best_product(idea_html, item_parke)
    assert ky_res is not None
    assert ky_res["price"] == pytest.approx(445.46)
    assert ky_res["url"] == "https://www.kolayyapi.com/urun/vario-clic-laminat-parke"


def test_default_demo_mode_is_false_and_render_yaml():
    from app.config import Settings

    import os
    old = os.environ.pop("DEMO_MODE", None)
    try:
        assert Settings().demo_mode is False
    finally:
        if old is not None:
            os.environ["DEMO_MODE"] = old

    render_yaml = (SAMPLE_DIR.parent / "render.yaml").read_text(encoding="utf-8")
    assert 'value: "false"' in render_yaml


def test_rfq_request_generator_and_full_supplier_workflow():
    import io
    from openpyxl import load_workbook

    settings.demo_mode = False
    r = client.post(
        "/api/upload",
        files={
            "file": (
                "kesif.csv",
                "Malzeme Adı;Marka/Özellik;Miktar;Birim\nPortland Çimento;50 kg;1000;kg\nGranit Seramik;60x60;20;m2\n".encode(
                    "utf-8"
                ),
                "text/csv",
            )
        },
    )
    assert r.status_code == 200
    job = r.json()
    job_id = job["job_id"]
    assert job["items"][0]["rfq_state"] == "RFQ Hazır / Teklif Bekleniyor"
    assert job["kpis"]["waiting_items"] == 2

    # RFQ talep listesi üretimi (json, txt, csv)
    rq_json = client.get(
        f"/api/jobs/{job_id}/rfq-request?format=json&supplier=Ege+Yapi&delivery_location=Manisa&deadline=2027-01-15"
    )
    assert rq_json.status_code == 200
    assert "Portland Çimento" in rq_json.json()["text"]
    assert "Ege Yapi" in rq_json.json()["text"]

    rq_txt = client.get(f"/api/jobs/{job_id}/rfq-request?format=txt")
    assert rq_txt.status_code == 200
    assert "text/plain" in rq_txt.headers["content-type"]

    rq_csv = client.get(f"/api/jobs/{job_id}/rfq-request?format=csv&supplier=Ege+Yapi")
    assert rq_csv.status_code == 200
    assert "text/csv" in rq_csv.headers["content-type"]
    csv_text = rq_csv.content.decode("utf-8-sig")
    assert "Nakliye Durumu" in csv_text

    item_cimento_id = job["items"][0]["item"]["item_id"]
    item_seramik_id = job["items"][1]["item"]["item_id"]

    # Tedarikçi 1: 1 ton = 4000 TL, nakliye hariç +800 TL -> toplam 4800 TL (4.00 TL/kg malzeme)
    r_q1 = client.post(
        f"/api/jobs/{job_id}/manual-rfq",
        json={
            "item_id": item_cimento_id,
            "supplier_name": "Ege Çimento",
            "raw_price": 4000.0,
            "currency": "TRY",
            "offer_unit": "ton",
            "pack_size": 1.0,
            "shipping_type": "haric",
            "shipping_cost": 800.0,
            "payment_terms": "30 gün vade",
            "delivery_time": "2 iş günü",
            "valid_until": "2027-01-20",
            "notes": "Şantiye teslim",
        },
    )
    assert r_q1.status_code == 200
    ci1 = r_q1.json()["items"][0]
    assert ci1["rfq_state"] == "Teklif Alındı"
    assert ci1["winner"]["normalized_unit_price"] == pytest.approx(4.0)
    assert ci1["estimated_line_total"] == pytest.approx(4800.0)
    offer1_id = ci1["offers"][0]["offer_id"]

    # Tedarikçi 2: 50 kg torba = 225 TL -> 4.50 TL/kg, nakliye dahil -> toplam 4500 TL (< 4800 TL, kazanmalı!)
    r_q2 = client.post(
        f"/api/jobs/{job_id}/manual-rfq",
        json={
            "item_id": item_cimento_id,
            "supplier_name": "Batı Yapı",
            "raw_price": 225.0,
            "currency": "TRY",
            "offer_unit": "torba",
            "pack_size": 50.0,
            "shipping_type": "dahil",
            "shipping_cost": 0.0,
            "payment_terms": "Peşin",
            "delivery_time": "Stoktan",
            "valid_until": "2027-01-10",
            "notes": "Telefon teklifi",
        },
    )
    assert r_q2.status_code == 200
    ci2 = r_q2.json()["items"][0]
    assert ci2["rfq_state"] == "Karşılaştırıldı"
    assert ci2["winner"]["supplier_name"] == "Batı Yapı"
    assert ci2["estimated_line_total"] == pytest.approx(4500.0)

    # Teklif düzenleme (PUT): Ege Çimento nakliyeyi 300 TL yaparsa toplam 4300 TL olup kazanmalı
    r_edit = client.put(
        f"/api/jobs/{job_id}/manual-rfq/{offer1_id}",
        json={
            "item_id": item_cimento_id,
            "supplier_name": "Ege Çimento",
            "raw_price": 4000.0,
            "currency": "TRY",
            "offer_unit": "ton",
            "pack_size": 1.0,
            "shipping_type": "haric",
            "shipping_cost": 300.0,
            "payment_terms": "45 gün vade",
            "delivery_time": "2 iş günü",
            "valid_until": "2027-01-25",
            "notes": "İndirimli nakliye",
        },
    )
    assert r_edit.status_code == 200
    assert r_edit.json()["items"][0]["winner"]["supplier_name"] == "Ege Çimento"
    assert r_edit.json()["items"][0]["estimated_line_total"] == pytest.approx(4300.0)

    # Kullanıcı manuel olarak Batı Yapı'yı seçip sabitleyebilir
    bati_id = next(
        o["offer_id"]
        for o in r_edit.json()["items"][0]["offers"]
        if o["supplier_name"] == "Batı Yapı"
    )
    r_sel = client.post(f"/api/jobs/{job_id}/select-offer/{bati_id}")
    assert r_sel.status_code == 200
    assert r_sel.json()["items"][0]["winner"]["supplier_name"] == "Batı Yapı"
    assert r_sel.json()["items"][0]["winner"]["is_selected"] is True

    # USD teklif: kur girilmezse 'Birim uyarısı', kur=36.5 girilirse TRY'ye normalize edilir
    r_fx_warn = client.post(
        f"/api/jobs/{job_id}/manual-rfq",
        json={
            "item_id": item_seramik_id,
            "supplier_name": "Global Seramik",
            "raw_price": 10.0,
            "currency": "USD",
            "fx_rate": 1.0,
            "offer_unit": "m2",
            "pack_size": 1.0,
            "shipping_type": "dahil",
        },
    )
    assert r_fx_warn.status_code == 200
    ser_offer = r_fx_warn.json()["items"][1]["offers"][0]
    assert ser_offer["unit_warning"] is True
    assert ser_offer["status"] == PriceStatus.UNIT_WARNING.value

    r_fx_ok = client.put(
        f"/api/jobs/{job_id}/manual-rfq/{ser_offer['offer_id']}",
        json={
            "item_id": item_seramik_id,
            "supplier_name": "Global Seramik",
            "raw_price": 10.0,
            "currency": "USD",
            "fx_rate": 36.5,
            "offer_unit": "m2",
            "pack_size": 1.0,
            "shipping_type": "dahil",
        },
    )
    assert r_fx_ok.status_code == 200
    ser_after = r_fx_ok.json()["items"][1]["offers"][0]
    assert ser_after["unit_warning"] is False
    assert ser_after["normalized_unit_price"] == pytest.approx(365.0)
    assert ser_after["estimated_total_try"] == pytest.approx(7300.0)

    # 3 sayfalı formüllü Excel (.xlsx) kontrolü
    r_xlsx = client.get(f"/api/export?job_id={job_id}&format=xlsx")
    assert r_xlsx.status_code == 200
    wb = load_workbook(io.BytesIO(r_xlsx.content), data_only=False)
    assert wb.sheetnames == [
        "Karsilastirma",
        "Ozet_ve_RFQ",
        "Teklif_Sablonu",
    ]
    ws1 = wb["Karsilastirma"]
    headers1 = [c.value for c in ws1[1]]
    assert "Batı Yapı" in headers1
    assert "Ege Çimento" in headers1
    assert "Global Seramik" in headers1
    row2_formulas = " ".join(str(c.value or "") for c in ws1[2])
    for fn in ("=IFERROR(", "MIN(", "MAX(", "AVERAGE(", "IF("):
        assert fn in row2_formulas, f"Formül eksik: {fn}"

    ws2 = wb["Ozet_ve_RFQ"]
    ozet_formulas = " ".join(str(c.value or "") for c in ws2["B"])
    assert "=IFERROR(SUM(" in ozet_formulas
    assert "=IFERROR(B5-B4,0)" in ozet_formulas

    # CSV matris dışa aktarımı kontrolü
    r_csv = client.get(f"/api/export?job_id={job_id}&format=csv")
    assert r_csv.status_code == 200
    csv_out = r_csv.content.decode("utf-8-sig")
    assert "Batı Yapı Teklifi" in csv_out
    assert "Seçilen Tedarikçi" in csv_out


def test_optional_row_web_check_and_selected_rfq_text():
    settings.demo_mode = False
    r = client.post(
        "/api/upload",
        files={
            "file": (
                "beton.csv",
                "Malzeme Adı;Miktar;Birim\nkum 0.3 mm;10;ton\nhazır beton;25;m2\ndemir;500;kg\n".encode("utf-8"),
                "text/csv",
            )
        },
    )
    job = r.json()
    job_id = job["job_id"]
    kum_id = job["items"][0]["item"]["item_id"]
    beton_id = job["items"][1]["item"]["item_id"]

    # Seçili satırlar için RFQ metni
    r_sel_rfq = client.get(f"/api/jobs/{job_id}/rfq-request?format=json&item_ids={kum_id}")
    assert r_sel_rfq.status_code == 200
    txt = r_sel_rfq.json()["text"]
    assert "kum 0.3 mm" in txt
    assert "hazır beton" not in txt

    # Tekil kalem opsiyonel web kontrolü boş sonuçta sakin 'RFQ Hazır / Teklif Bekleniyor' döndürür
    with patch(
        "app.connectors.base.BaseConnector._fetch_html",
        new=AsyncMock(return_value="<html><body><div>Sonuç yok</div></body></html>"),
    ):
        rw = client.post(f"/api/jobs/{job_id}/items/{beton_id}/web-check", json={"use_cache": False})
        assert rw.status_code == 200
        body = rw.json()
        assert body["found_count"] == 0
        assert "RFQ Hazır / Teklif Bekleniyor" in body["message"]
        beton_item = next(ic for ic in body["job"]["items"] if ic["item"]["item_id"] == beton_id)
        assert beton_item["rfq_state"] == "RFQ Hazır / Teklif Bekleniyor"
        assert beton_item["offers"] == []  # Kırmızı gürültü satırı kaydedilmez


def test_bulk_quotes_template_import_and_backup_restore(tmp_path):
    import io
    from openpyxl import load_workbook

    settings.demo_mode = False
    r = client.post(
        "/api/upload",
        files={
            "file": (
                "import_list.csv",
                "Malzeme Adı;Miktar;Birim\nPortland Çimento;100;kg\nGranit Seramik;10;m2\n".encode("utf-8"),
                "text/csv",
            )
        },
    )
    job = r.json()
    job_id = job["job_id"]
    it1, it2 = job["items"][0]["item"]["item_id"], job["items"][1]["item"]["item_id"]

    # Toplu teklif girişi (tek ekran)
    r_bulk = client.post(
        f"/api/jobs/{job_id}/quotes/bulk",
        json={
            "quotes": [
                {
                    "item_id": it1,
                    "supplier_name": "Anadolu Yapı",
                    "raw_price": 5.2,
                    "currency": "TRY",
                    "offer_unit": "kg",
                    "shipping_type": "dahil",
                    "payment_terms": "30 gün",
                    "delivery_time": "2 gün",
                },
                {
                    "item_id": it2,
                    "supplier_name": "Anadolu Yapı",
                    "raw_price": 380.0,
                    "currency": "TRY",
                    "offer_unit": "m2",
                    "shipping_type": "dahil",
                },
            ]
        },
    )
    assert r_bulk.status_code == 200
    assert r_bulk.json()["kpis"]["quoted_items"] == 2

    # Export -> Teklif_Sablonu doldur -> Preview (confirm=false) -> Commit (confirm=true)
    r_xlsx = client.get(f"/api/export?job_id={job_id}&format=xlsx")
    wb = load_workbook(io.BytesIO(r_xlsx.content))
    ws_tpl = wb["Teklif_Sablonu"]
    # Satır 2: Geçerli teklif (daha ucuz!)
    ws_tpl.cell(row=2, column=6, value="Ege Tedarik")
    ws_tpl.cell(row=2, column=7, value=4.8)
    ws_tpl.cell(row=2, column=14, value="Peşin")
    # Satır 3: Birim uyarılı teklif (m2 yerine kova, paket içeriği belirsiz)
    ws_tpl.cell(row=3, column=6, value="Ege Tedarik")
    ws_tpl.cell(row=3, column=7, value=1200)
    ws_tpl.cell(row=3, column=10, value="kova")
    # Satır 4: Eşleşmeyen hatalı satır
    ws_tpl.append(["K-999", "Olmayan Ürün XYZ", "", 1, "adet", "Ege Tedarik", 99, "TRY", 1, "adet", 1, "Dahil", 0, "", "", "", ""])

    filled_buf = io.BytesIO()
    wb.save(filled_buf)
    filled_bytes = filled_buf.getvalue()

    # Önizleme (kaydetmez)
    r_prev = client.post(
        f"/api/jobs/{job_id}/quotes/import?confirm=false",
        files={"file": ("dolu_sablon.xlsx", filled_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert r_prev.status_code == 200
    prev = r_prev.json()
    assert prev["committed"] is False
    assert prev["matched_count"] == 1
    assert prev["warning_count"] == 1
    assert prev["error_count"] == 1

    # Onayla (kaydeder ve karşılaştırmayı günceller)
    r_conf = client.post(
        f"/api/jobs/{job_id}/quotes/import?confirm=true",
        files={"file": ("dolu_sablon.xlsx", filled_bytes, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert r_conf.status_code == 200
    conf = r_conf.json()
    assert conf["committed"] is True
    assert conf["job"]["items"][0]["winner"]["supplier_name"] == "Ege Tedarik"
    assert conf["job"]["items"][0]["rfq_state"] == "Karşılaştırıldı"

    # CSV teklif şablonu import testi
    csv_tpl = "Kalem Kodu;Malzeme Adı;Tedarikçi Adı;Birim Fiyat;Para Birimi;Teklif Birimi;Nakliye Durumu\nK-001;Portland Çimento;Hızlı Nalbur;4.5;TRY;kg;Dahil\n".encode("utf-8-sig")
    r_csv_imp = client.post(
        f"/api/jobs/{job_id}/quotes/import?confirm=true",
        files={"file": ("teklif.csv", csv_tpl, "text/csv")},
    )
    assert r_csv_imp.status_code == 200
    assert r_csv_imp.json()["matched_count"] == 1
    assert r_csv_imp.json()["job"]["items"][0]["winner"]["supplier_name"] == "Hızlı Nalbur"

    # JSON yedek indir -> DB sıfırla -> geri yükle
    r_bak = client.get(f"/api/jobs/{job_id}/backup")
    assert r_bak.status_code == 200
    bak_bytes = r_bak.content

    reset_db(str(tmp_path / "fresh_after_restart.db"))
    assert client.get(f"/api/jobs/{job_id}").status_code == 404

    r_res = client.post(
        "/api/jobs/restore",
        files={"file": ("oturum_yedek.json", bak_bytes, "application/json")},
    )
    assert r_res.status_code == 200
    restored = r_res.json()
    assert restored["kpis"]["total_items"] == 2
    assert restored["items"][0]["winner"]["supplier_name"] == "Hızlı Nalbur"

    # XLSX yedeğinden geri yükleme testi
    r_xlsx_final = client.get(f"/api/export?job_id={restored['job_id']}&format=xlsx")
    r_res_xlsx = client.post(
        "/api/jobs/restore",
        files={"file": ("yedek.xlsx", r_xlsx_final.content, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")},
    )
    assert r_res_xlsx.status_code == 200
    assert r_res_xlsx.json()["kpis"]["total_items"] == 2
