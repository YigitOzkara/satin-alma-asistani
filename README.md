# Yapı Malzemeleri Satın Alma Asistanı

Kurumsal satın alma birimleri için tek modüler **FastAPI + Python + SQLite** tabanlı malzeme listesi ayrıştırma, çok kaynaklı fiyat arama, normalize birim fiyat karşılaştırma ve **Manuel Teklif / RFQ** web uygulaması.

## Özellikler

- **Çoklu dosya ayrıştırma:** `.xlsx`, `.xls`, `.csv` (`pandas`/`openpyxl`), `.pdf` (`pdfplumber` + taranmış PDF için OCR kancası), `.docx` (`python-docx` tablo + paragraf).
- **Düzenlenebilir önizleme:** Ayrıştırılan kalemler karşılaştırma öncesinde tarayıcıda düzenlenebilir, yeni satır eklenebilir veya silinebilir.
- **5 izole kaynak bağlayıcısı (`app/connectors/`):**
  1. `source_1.py` — **Koçtaş**
  2. `source_2.py` — **Bauhaus Türkiye**
  3. `source_3.py` — **Tekzen**
  4. `source_4.py` — **Trendyol Yapı Market**
  5. `source_5.py` — **Hepsiburada Yapı Market**
- **Hibrit fiyat kuralı:**
  - `DEMO_MODE=true`: Uçtan uca çalışan, deterministik örnek katalog verisi üretir.
  - `DEMO_MODE=false`: Gerçek HTTP / Schema.org JSON-LD + seçici tabanlı istek atar; erişim engeli, zaman aşımı veya seçici kırılmasında sistemi çökertmeden ilgili kaynak için **`"Fiyat doğrulanamadı"`** döndürür.
- **Manuel Teklif / RFQ:** Küçük tedarikçilerden alınan teklifler sonradan fiyat, birim, paket boyutu, not ve URL ile karşılaştırmaya eklenebilir/silinebilir.
- **Normalize birim fiyat & sıkı kazanan kuralı:**
  - Ham fiyat yerine `TL/adet`, `TL/kg`, `TL/m2`, `TL/paket` kıyaslanır.
  - Belirsiz birim dönüşümlerinde **`"Birim uyarısı"`** bayrağı atanır.
  - `source_url` veya `fetched_at` olmayan teklifler asla otomatik **"En Ucuz Kazanan"** olarak işaretlenmez.
- **SQLite TTL önbellek & iş akışı:** `PARSED` → `COMPARED` → `EXPORTED` durum takibi.
- **Tek tıkla dışa aktarım:** `/api/export?job_id=...&format=xlsx|csv` (2 sayfalı biçimlendirilmiş Excel veya UTF-8-SIG CSV).
- **Kurumsal güvenlik:** Dosya boyutu (`MAX_UPLOAD_MB`) ve uzantı kontrolü, `config.py` üzerinden timeout ve rate-limit, loglarda otomatik e-posta/telefon/IBAN/VKN-TCKN/dosya adı maskeleme.

## Klasör Yapısı

```text
satin-alma-asistani/
├── app/
│   ├── main.py
│   ├── config.py
│   ├── models.py
│   ├── parsers/ (excel_parser.py, pdf_parser.py, docx_parser.py)
│   ├── core/ (normalizer.py, matcher.py, comparator.py)
│   ├── connectors/ (base.py, registry.py, source_1.py .. source_5.py, manual_rfq.py)
│   ├── cache/ (db.py)
│   ├── templates/index.html
│   └── static/ (app.js, style.css)
├── sample_data/
├── tests/
├── requirements.txt
├── Dockerfile
├── docker-compose.yml
├── .env.example
└── README.md
```

## Seçilen Kaynaklar ve Gerekçe

| Dosya | Kaynak | Tür | Neden Seçildi? |
| --- | --- | --- | --- |
| `source_1.py` | Koçtaş | Büyük Yapı Market | Türkiye genelinde yaygın ürün gamı; inşaat, boya, seramik ve hırdavat referansı. |
| `source_2.py` | Bauhaus Türkiye | Büyük Yapı Market | Teknik yapı malzemeleri, yalıtım, elektrik ve profesyonel sınıf ürünlerde güçlü. |
| `source_3.py` | Tekzen | Büyük Yapı Market | Yerli yapı market zinciri; genel inşaat, tesisat ve tamamlayıcı kalemler için çeşitlilik sağlar. |
| `source_4.py` | Trendyol Yapı Market | Pazaryeri | Çok satıcılı rekabetçi piyasa fiyatı ve geniş marka/paket boyutu seçeneği. |
| `source_5.py` | Hepsiburada Yapı Market | Pazaryeri | Kurumsal fatura uyumlu tedarikçiler ve yapı market kategorisinde alternatif fiyat karşılaştırması. |

## Render Free Web Service Deploy

Projede hazır [render.yaml](render.yaml) Blueprint dosyası bulunur:

- `type: web`, `env: python`, `plan: free`
- `buildCommand: pip install -r requirements.txt`
- `startCommand: uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- `DEMO_MODE=true` ve `DB_PATH=/tmp/app.db` (ücretsiz planda restart/uyku sonrası çökme olmaması için geçici `/tmp` dizini otomatik oluşturulur)

GitHub'a push ettikten sonra Render panelinden **New → Blueprint** seçip depoyu bağlamanız yeterlidir.

## Ubuntu VM Kurulumu

### Yöntem 1: `uvicorn` (Doğrudan Python)

```bash
sudo apt update && sudo apt install -y python3-venv python3-pip
cd satin-alma-asistani
cp .env.example .env
# Gerekirse .env içinde DEMO_MODE=true veya false ayarlayın

python3 -m venv .venv
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements.txt

uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Tarayıcıdan açın: `http://<VM_IP>:8000`

### Yöntem 2: `docker compose` (Önerilen — Kalıcı Veri + Otomatik Yeniden Başlatma)

```bash
cd satin-alma-asistani
cp .env.example .env
mkdir -p data
docker compose up -d --build
docker compose logs -f
```

### Yöntem 3: `docker run --restart unless-stopped`

```bash
cd satin-alma-asistani
cp .env.example .env
mkdir -p data
docker build -t satin-alma-asistani:latest .

docker run -d \
  --name satin-alma-asistani \
  --restart unless-stopped \
  -p 8000:8000 \
  --env-file .env \
  -v "$(pwd)/data:/app/data" \
  satin-alma-asistani:latest
```

## `DEMO_MODE=true` Test Adımları

1. Sağlık kontrolünü doğrulayın:
   ```bash
   curl http://127.0.0.1:8000/api/health
   ```
   Beklenen çıktı: `"status": "ok"`, `"demo_mode": true`, 5 kaynak anahtarı.
2. Tarayıcıda `http://<VM_IP>:8000` adresini açın.
3. **"Örnek Liste Yükle (Demo)"** butonuna tıklayın (veya `sample_data/` içindeki `.csv`, `.xlsx`, `.docx`, `.pdf` dosyalarından birini yükleyin).
4. Önizleme tablosunda bir satırın miktarını düzenleyin veya yeni satır ekleyin → **"Değişiklikleri Kaydet"**.
5. **"Fiyatları Ara ve Karşılaştır"** butonuna tıklayın; 5 kaynağın normalize birim fiyatlarını, güven skorlarını, ürün URL'lerini ve en ucuz kazanan etiketini görün.
6. Herhangi bir kalemde **"+ Manuel Teklif / RFQ"** butonuna tıklayın:
   - URL vererek düşük fiyat girin → otomatik kazanan olabilir.
   - URL boş bırakarak düşük fiyat girin → sistem otomatik kazanan işaretlemez.
7. **"Excel (.xlsx) İndir"** veya **"CSV (.csv) İndir"** butonuna tıklayın; üst akış çubuğunun `EXPORTED` durumuna geçtiğini doğrulayın.
8. Otomatik test paketini çalıştırmak için:
   ```bash
   pytest -v tests/test_app.py
   ```

## Notlar

- Canlı modda (`DEMO_MODE=false`) hedef siteler bot koruması, HTTP 403/429 veya seçici değişikliği döndürürse uygulama çökmez; ilgili kalem/kaynak için **`"Fiyat doğrulanamadı"`** durumunu raporlar.
- Taranmış (metin katmansız) PDF'ler yüklendiğinde `app/parsers/pdf_parser.py` içindeki OCR kancası devreye girer ve uyarı gösterir (`OCR_ENABLED=true` ile `pytesseract` + `pdf2image` kurulu ortamda etkinleştirilebilir).
