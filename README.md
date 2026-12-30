# Yapı Malzemeleri RFQ & Teklif Karşılaştırma Asistanı

Kurumsal satın alma ve keşif ekipleri için **RFQ (Teklif İsteme) & Tedarikçi Teklif Karşılaştırma** odaklı, tek modüler **FastAPI + Python + SQLite** web uygulaması.

> Saha araştırmasında yapı malzemesi satıcılarının büyük kısmının açık web fiyatı yerine teklif (RFQ) ile çalıştığı doğrulandığı için uygulama varsayılan olarak **`DEMO_MODE=false` (RFQ & Teklif Modu)** ile çalışır. Açık web kaynakları yalnızca opsiyonel **"Referans Fiyat Kontrolü"** olarak sunulur.

## Temel Akış

1. **Keşif / Malzeme Listesi Yükle:** `.xlsx`, `.xls`, `.csv`, `.pdf` (`pdfplumber` + OCR kancası) veya `.docx` yüklenir; satırlar tarayıcıda düzenlenir, eklenir veya silinir.
2. **Tedarikçi RFQ Talep Listesi Üret:** Tek tıkla tedarikçiye gönderilecek **Teklif İsteme Formu** üretilir (kopyalanabilir metin, `.txt`, ve doldurulabilir tedarikçi şablonu `.csv`).
3. **Teklif Girişi & Düzenleme:** Her malzeme kalemi için birden fazla tedarikçiden teklif eklenir/düzenlenir:
   - Tedarikçi adı, birim/paket fiyatı, para birimi (`TRY` / `USD` / `EUR` + TL kuru)
   - Teklif birimi (`adet`, `kg`, `ton`, `m2`, `paket`, `torba`, `kutu`, `kova`, `rulo`) ve paket içeriği
   - Nakliye durumu (`Dahil` / `Hariç` + nakliye tutarı TL)
   - Vade / ödeme notu, teslim süresi, teklif geçerlilik tarihi, kaynak linki ve notlar
   - Çok satırlı hızlı giriş için *"Kaydettikten sonra aynı tedarikçiyle sonraki kaleme geç"* seçeneği
4. **Yan Yana Kıyaslama & Durum Takibi:**
   - Kalem durumları: **`Teklif Bekleniyor`** → **`Teklif Alındı`** → **`Karşılaştırıldı`**
   - Birim normalizasyonu (`ton → kg`, `torba → kg`, `kutu → m2` vb.), döviz dönüşümü ve **toplam maliyet (malzeme + hariçse nakliye)** üzerinden en uygun teklif öne çıkarılır; kullanıcı dilediği teklifi **`Seç`** ile sabitleyebilir.
   - Eksik döviz kuru veya uyumsuz birimlerde **`Birim uyarısı`** verilir.
5. **Teklif Matrisi Dışa Aktarım (`/api/export`):**
   - **Excel (`.xlsx`):** 3 çalışma sayfası — `Seçilen Teklif Özeti`, `Tedarikçi Teklif Matrisi` (yan yana) ve `Tüm Teklif Detayları`.
   - **CSV (`.csv`):** UTF-8-SIG, `;` ayraçlı yan yana tedarikçi teklif matrisi ve seçilen teklif özeti.
6. **Opsiyonel Referans Fiyat Kontrolü:**
   - Açılabilir panel altında erişilebilir 6 yapı malzemesi odaklı kaynak (`Yapımarka`, `Bauhaus Türkiye`, `Tekzen`, `Kolay Yapı`, `EnsarShop Yapı Market`, `Elektrik Market`); WAF/403 engelli 3 kaynak (`Koçtaş`, `Trendyol`, `Hepsiburada`) kapalıdır.
   - Sıkı anti-aksesuar filtresi ve `< 0.70` güven skoru kuralı uygulanır; doğrulanamayan web satırları ana tabloyu kirletmeden gizlenir.

## Render Free Web Service Deploy

Projede hazır [render.yaml](render.yaml) Blueprint dosyası bulunur:

- `type: web`, `env: python`, `plan: free`
- `buildCommand`: `pip install -r requirements.txt`
- `startCommand`: `uvicorn app.main:app --host 0.0.0.0 --port $PORT`
- `healthCheckPath`: `/api/health`
- `envVars`: `DEMO_MODE=false` (RFQ & Teklif Modu), `DB_PATH=/tmp/app.db`, `REQUEST_TIMEOUT_SECONDS=6.0`, `MAX_CONCURRENT_REQUESTS=3`, `CACHE_TTL_SECONDS=3600`, `NEGATIVE_CACHE_TTL_SECONDS=300`, `PYTHON_VERSION=3.12.6`.

## Yerel Kurulum ve Çalıştırma

```bash
cd satin-alma-asistani
cp .env.example .env
python3 -m venv .venv
source .venv/bin/activate   # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Test paketini çalıştırmak için:

```bash
pytest -v tests/test_app.py
```

## Önemli API Uç Noktaları

- `GET /api/health` — servis durumu ve aktif mod (`rfq` / `demo`)
- `POST /api/upload` · `POST /api/load-sample` — keşif/malzeme listesi yükleme
- `PUT /api/jobs/{job_id}/items` — kalem düzenleme/ekleme/silme
- `GET /api/jobs/{job_id}/rfq-request?format=json|txt|csv` — tedarikçi RFQ talep listesi üretimi
- `POST /api/jobs/{job_id}/manual-rfq` — tedarikçi teklifi ekleme
- `PUT /api/jobs/{job_id}/manual-rfq/{offer_id}` — tedarikçi teklifi düzenleme
- `DELETE /api/jobs/{job_id}/manual-rfq/{offer_id}` — tedarikçi teklifi silme
- `POST /api/jobs/{job_id}/select-offer/{offer_id}` — tercih edilen teklifi seçme/sabitleme
- `POST /api/jobs/{job_id}/compare` — opsiyonel açık web referans fiyat kontrolü
- `GET /api/export?job_id={id}&format=xlsx|csv` — tedarikçi teklif matrisi ve özet dışa aktarımı
