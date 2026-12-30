# Yapı Malzemeleri RFQ & Teklif Karşılaştırma Asistanı

Kurumsal satın alma ve keşif ekipleri için **RFQ (Teklif İsteme), Toplu/Şablon Teklif İçe Aktarma ve Dinamik Formüllü Excel Karşılaştırma** odaklı, tek modüler **FastAPI + Python + SQLite** web uygulaması.

## Öne Çıkan Özellikler

1. **RFQ Merkezli Akış (Web Arama İkincildir):**
   - Varsayılan `DEMO_MODE=false` modunda web taraması otomatik veya zorunlu çalışmaz.
   - Kullanıcı dilerse yalnızca tek bir kalemde **"Opsiyonel Web Kontrolü"** (`POST /api/jobs/{job_id}/items/{item_id}/web-check`) çalıştırabilir.
   - *"kum 0.3 mm"*, *"hazır beton"*, *"demir"* gibi açık web fiyatı bulunmayan kalemlerde kırmızı hata yerine sakin **`RFQ Hazır / Teklif Bekleniyor`** durumu gösterilir.
2. **Seçili Satır / Tüm Liste WhatsApp & E-posta RFQ Üretici:**
   - Tablodan seçilen satırlar (`item_ids`) veya tüm liste için tedarikçi adı, teslim yeri, son teklif tarihi ve not içeren kopyalanabilir RFQ metni, `.txt` ve boş `.csv` şablonu üretilir (`GET /api/jobs/{job_id}/rfq-request`).
3. **Tek Ekran Toplu Teklif Girişi & Satır Kopyalama:**
   - Bir tedarikçinin fiyatlarını tek ekrandan (`POST /api/jobs/{job_id}/quotes/bulk`) girin, varsayılan şartları tüm satırlara uygulayın, `↓` ile üst satırı kopyalayın veya karşılaştırma tablosunda **Kopyala** ile başka tedarikçi için teklif çoğaltın.
4. **Teklif Şablonu Geri İçe Aktarma (Import — `.xlsx` / `.csv`):**
   - `/api/export` ile inen **`Teklif_Sablonu`** sayfası doldurulup `POST /api/jobs/{job_id}/quotes/import` üzerinden geri yüklenir.
   - Kalem kodu (`K-001`) veya malzeme adı ile otomatik eşleştirme yapılır.
   - Onay öncesinde **`Eşleşen / Uyarı / Hata / Atlanan`** önizlemesi gösterilir (`confirm=false`), onaylandığında (`confirm=true`) veritabanına kaydedilip karşılaştırma ve Excel formülleri güncellenir.
5. **Formüllü Kurumsal Excel Çıktısı (`/api/export`):**
   - **Sayfa 1 — `Karsilastirma`:** Tedarikçi birim fiyat kolonları + `IFERROR` korumalı dinamik formüller (`MIN`, `MAX`, `AVERAGE`, `IF` ile en düşük teklif, seçilen tedarikçi ve `miktar * birim_fiyat` tutarı).
   - **Sayfa 2 — `Ozet_ve_RFQ`:** Toplam tahmini tutar, en ucuz vs seçilen farkı, tedarikçi bazlı kazanılan kalem sayısı ve kopyalanabilir RFQ metni.
   - **Sayfa 3 — `Teklif_Sablonu`:** Tedarikçiden gelen teklifleri doldurup tekrar sisteme yükleyebileceğiniz temiz şablon.
6. **Oturum Yedekleme & Geri Yükleme (Render Free Uyku/Restart Koruması):**
   - `GET /api/jobs/{job_id}/backup`: Oturumun tam `.json` yedeğini indirir.
   - `POST /api/jobs/restore`: İndirilmiş `.json` veya dışa aktarılmış `.xlsx` yedeğinden tüm kalem ve teklifleri geri yükler.
   - Tarayıcı `localStorage` snapshot'ı sayesinde sunucu restart sonrası tek tıkla **"Son Oturumu Geri Yükle"** bandı çıkar (`POST /api/jobs/restore-json`).

## Render Free Web Service Deploy

[render.yaml](render.yaml): `type: web`, `env: python`, `plan: free`, `DEMO_MODE=false`, `DB_PATH=/tmp/app.db`, `healthCheckPath: /api/health`.

## Yerel Kurulum ve Test

```bash
cd satin-alma-asistani
cp .env.example .env
python3 -m venv .venv
source .venv/bin/activate   # Windows: .\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --host 0.0.0.0 --port 8000
```

Test paketi:

```bash
pytest -v tests/test_app.py
```
