(() => {
  let currentJob = null;

  const el = (id) => document.getElementById(id);

  function escapeHtml(str) {
    if (str === null || str === undefined) return "";
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function formatTL(val) {
    if (val === null || val === undefined || isNaN(val)) return "-";
    return (
      Number(val).toLocaleString("tr-TR", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      }) + " TL"
    );
  }

  function formatTimestamp(iso) {
    if (!iso) return "-";
    const d = new Date(iso);
    if (isNaN(d.getTime())) return iso;
    return d.toLocaleString("tr-TR", {
      day: "2-digit",
      month: "2-digit",
      year: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  }

  function showToast(msg, type = "info") {
    const area = el("toastArea");
    const div = document.createElement("div");
    div.className = `toast toast-${type}`;
    div.textContent = msg;
    area.innerHTML = "";
    area.appendChild(div);
    setTimeout(() => {
      if (div.parentNode === area) div.remove();
    }, 6000);
  }

  function updateStepper(status) {
    const steps = ["PARSED", "COMPARED", "EXPORTED"];
    const idx = steps.indexOf(status);
    ["stepParsed", "stepCompared", "stepExported"].forEach((id, i) => {
      const node = el(id);
      node.classList.remove("active", "done");
      if (idx === -1) return;
      if (i < idx) node.classList.add("done");
      if (i === idx) node.classList.add(i === steps.length - 1 ? "done" : "active");
    });
  }

  async function refreshRecentJobs() {
    try {
      const res = await fetch("/api/jobs");
      const data = await res.json();
      const sel = el("recentJobsSelect");
      const prev = sel.value;
      sel.innerHTML = `<option value="">Geçmiş iş seçin...</option>`;
      (data.jobs || []).forEach((j) => {
        const opt = document.createElement("option");
        opt.value = j.job_id;
        opt.textContent = `${j.job_id} • ${j.filename_masked} (${j.item_count} kalem • ${j.status})`;
        sel.appendChild(opt);
      });
      if (currentJob) sel.value = currentJob.job_id;
      else if (prev) sel.value = prev;
    } catch (e) {
      // sessiz geç
    }
  }

  function renderWarnings(warnings) {
    const box = el("warningsBox");
    if (!warnings || !warnings.length) {
      box.classList.add("hidden");
      box.innerHTML = "";
      return;
    }
    box.classList.remove("hidden");
    box.innerHTML =
      "<strong>Ayrıştırma Uyarıları:</strong><ul>" +
      warnings.map((w) => `<li>${escapeHtml(w)}</li>`).join("") +
      "</ul>";
  }

  function createPreviewRow(item, rowNum) {
    const tr = document.createElement("tr");
    tr.dataset.itemId = item.item_id || "";
    const units = ["adet", "kg", "m2", "paket", "torba", "kutu", "kova", "rulo"];
    const currentUnit = (item.unit || "adet").trim();
    const unitOptions = units.includes(currentUnit.toLowerCase())
      ? units
      : [currentUnit, ...units];

    tr.innerHTML = `
      <td class="row-num">${rowNum}</td>
      <td><input type="text" class="inp-name" value="${escapeHtml(item.raw_name || "")}" placeholder="Malzeme adı" /></td>
      <td><input type="text" class="inp-brand" value="${escapeHtml(item.brand_spec || "")}" placeholder="Marka / Ebat" /></td>
      <td><input type="number" class="inp-qty" step="0.01" min="0.01" value="${escapeHtml(item.quantity ?? 1)}" /></td>
      <td>
        <select class="inp-unit">
          ${unitOptions
            .map(
              (u) =>
                `<option value="${escapeHtml(u)}" ${
                  u.toLowerCase() === currentUnit.toLowerCase() ? "selected" : ""
                }>${escapeHtml(u)}</option>`
            )
            .join("")}
        </select>
      </td>
      <td><input type="text" class="inp-notes" value="${escapeHtml(item.notes || "")}" placeholder="Opsiyonel not" /></td>
      <td><button type="button" class="btn btn-danger-outline btn-del-row">Sil</button></td>
    `;
    tr.querySelector(".btn-del-row").addEventListener("click", () => {
      tr.remove();
      renumberPreviewRows();
    });
    return tr;
  }

  function renumberPreviewRows() {
    el("previewBody")
      .querySelectorAll("tr")
      .forEach((tr, i) => {
        const numCell = tr.querySelector(".row-num");
        if (numCell) numCell.textContent = String(i + 1);
      });
  }

  function collectPreviewItems() {
    const rows = Array.from(el("previewBody").querySelectorAll("tr"));
    const items = [];
    rows.forEach((tr, idx) => {
      const name = tr.querySelector(".inp-name").value.trim();
      if (!name) return;
      const qtyVal = parseFloat(tr.querySelector(".inp-qty").value);
      items.push({
        item_id: tr.dataset.itemId || null,
        row_index: idx + 1,
        raw_name: name,
        brand_spec: tr.querySelector(".inp-brand").value.trim(),
        quantity: isNaN(qtyVal) || qtyVal <= 0 ? 1 : qtyVal,
        unit: tr.querySelector(".inp-unit").value || "adet",
        notes: tr.querySelector(".inp-notes").value.trim(),
      });
    });
    return items;
  }

  function reasonTagFromNotes(notes) {
    if (!notes) return "";
    const low = String(notes).toLowerCase();
    if (low.includes("aksesuar") || low.includes("yan ürün") || low.includes("ana ürün kelimesi")) {
      return "Eşleşme Reddedildi";
    }
    if (low.includes("waf") || low.includes("403") || low.includes("bot") || low.includes("erişim engeli")) {
      return "WAF / Erişim Engeli";
    }
    if (low.includes("429") || low.includes("hız sınırı")) {
      return "Hız Sınırı (429)";
    }
    if (low.includes("zaman aşımı") || low.includes("timeout")) {
      return "Zaman Aşımı";
    }
    if (low.includes("bağlantı")) {
      return "Bağlantı Hatası";
    }
    if (low.includes("boş sonuç") || low.includes("seçici") || low.includes("ürün bağlantısı")) {
      return "Sonuç / Seçici Yok";
    }
    return "Doğrulama Yok";
  }

  function statusBadgeHtml(offer) {
    let cls = "badge-unverified";
    if (offer.status === "Fiyat doğrulandı") cls = "badge-verified";
    else if (offer.status === "Manuel Teklif") cls = "badge-manual";
    else if (offer.status === "Birim uyarısı") cls = "badge-warning";

    let html = `<span class="badge ${cls}">${escapeHtml(offer.status)}</span>`;
    if (offer.status === "Fiyat doğrulanamadı") {
      const rTag = reasonTagFromNotes(offer.notes);
      if (rTag) {
        html += `<span class="badge badge-reason">${escapeHtml(rTag)}</span>`;
      }
    }
    if (offer.is_cheapest_winner) {
      html += `<span class="badge badge-winner">En Ucuz Kazanan</span>`;
    }
    return html;
  }

  function renderSourceHealth(healthList) {
    const bar = el("sourceHealthBar");
    if (!bar) return;
    if (!healthList || !healthList.length) {
      bar.classList.add("hidden");
      bar.innerHTML = "";
      return;
    }
    bar.classList.remove("hidden");
    const pills = healthList
      .map((s) => {
        let cls = "health-ready";
        let icon = "○";
        if (s.state === "ACTIVE_DATA") {
          cls = "health-ok";
          icon = "●";
        } else if (s.state === "BLOCKED") {
          cls = "health-blocked";
          icon = "▲";
        } else if (s.state === "DISABLED") {
          cls = "health-disabled";
          icon = "✕";
        }
        const tip = s.reason ? ` title="${escapeHtml(s.reason)}"` : "";
        return `<span class="health-pill ${cls}"${tip}>${icon} <strong>${escapeHtml(
          s.source_name
        )}:</strong> ${escapeHtml(s.label)}</span>`;
      })
      .join("");
    bar.innerHTML = `<span class="health-bar-title">Kaynak Durumu:</span>${pills}`;
  }

  function renderResults(job) {
    const sec = el("resultsSection");
    const hasOffers = (job.items || []).some((ic) => (ic.offers || []).length > 0);
    if (!hasOffers) {
      sec.classList.add("hidden");
      return;
    }
    sec.classList.remove("hidden");

    renderSourceHealth(job.source_health || []);

    const cta = el("allUnverifiedCta");
    if (cta) {
      if (job.all_auto_unverified) cta.classList.remove("hidden");
      else cta.classList.add("hidden");
    }

    const k = job.kpis || {};
    el("kpiTotalItems").textContent = k.total_items ?? 0;
    el("kpiWinnerItems").textContent = k.winner_items ?? 0;
    el("kpiGrandTotal").textContent = formatTL(k.estimated_grand_total ?? 0);
    el("kpiWarnItems").textContent = k.warning_or_unverified_items ?? 0;

    const list = el("comparisonList");
    list.innerHTML = "";

    job.items.forEach((ic) => {
      const item = ic.item;
      const winner = ic.winner;
      const card = document.createElement("div");
      card.className = "item-card";

      const winnerSummary = winner
        ? `<span class="winner-pill">En Uygun: ${escapeHtml(winner.source_name)} • ${formatTL(
            winner.normalized_unit_price
          )}/${escapeHtml(winner.normalized_unit || item.unit)} (Tah. ${formatTL(
            ic.estimated_line_total
          )})</span>`
        : `<span class="no-winner-pill">Otomatik kazanan yok (URL/tarih/birim kontrolü)</span>`;

      const unverifiedCount = (ic.offers || []).filter(
        (o) => o.status === "Fiyat doğrulanamadı"
      ).length;
      const unverifiedBadge =
        unverifiedCount > 0
          ? `<span class="badge badge-unverified-count">${unverifiedCount} doğrulanamadı</span>`
          : "";

      const rowsHtml = (ic.offers || [])
        .map((o) => {
          let rowCls = "";
          if (o.is_cheapest_winner) rowCls = "winner-row";
          else if (o.status === "Birim uyarısı") rowCls = "warn-row";
          else if (o.status === "Fiyat doğrulanamadı") rowCls = "unverified-row";

          const normText =
            o.normalized_unit_price !== null && o.normalized_unit_price !== undefined
              ? `<strong>${formatTL(o.normalized_unit_price)}/${escapeHtml(
                  o.normalized_unit || item.unit
                )}</strong>`
              : `<span class="muted">-</span>`;

          const isDemoLink = Boolean(job.demo_mode) && !o.is_manual;
          const urlHtml = o.source_url
            ? `<a href="${escapeHtml(o.source_url)}" target="_blank" rel="noopener noreferrer">Ürün Linki ↗</a>${
                isDemoLink
                  ? ' <span class="badge-demo-link" title="Örnek/demo bağlantı">(Demo)</span>'
                  : ""
              }`
            : `<span class="muted">URL yok</span>`;

          const confPct = Math.round((o.confidence_score || 0) * 100);
          const confHtml = `
            <div class="conf-bar" title="Eşleşme Güven Skoru">
              <div class="conf-track"><div class="conf-fill" style="width:${confPct}%"></div></div>
              <span>${confPct}%</span>
            </div>
          `;

          const noteLine = o.unit_warning_reason || o.notes || "";
          let actionHtml = "";
          if (o.is_manual) {
            actionHtml = `<button type="button" class="btn btn-danger-outline btn-del-rfq" data-offer-id="${escapeHtml(
              o.offer_id
            )}">Sil</button>`;
          } else if (o.status === "Fiyat doğrulanamadı") {
            actionHtml = `<button type="button" class="btn btn-quick-rfq" data-item-id="${escapeHtml(
              item.item_id
            )}" data-item-name="${escapeHtml(item.raw_name)}" data-item-unit="${escapeHtml(
              item.unit
            )}">+ Manuel Teklif Gir</button>`;
          }

          return `
            <tr class="${rowCls}">
              <td>
                <strong>${escapeHtml(o.source_name)}</strong>
                <div class="muted">${escapeHtml(o.product_title || "-")}</div>
                ${noteLine ? `<div class="muted" style="font-size:0.75rem">${escapeHtml(noteLine)}</div>` : ""}
              </td>
              <td>${o.raw_price !== null ? formatTL(o.raw_price) : "-"}<div class="muted">${escapeHtml(
                o.offer_unit || ""
              )}${o.pack_size && o.pack_size !== 1 ? ` (${o.pack_size})` : ""}</div></td>
              <td>${normText}</td>
              <td>${confHtml}</td>
              <td>${statusBadgeHtml(o)}</td>
              <td>${urlHtml}<div class="muted" style="font-size:0.72rem">${formatTimestamp(
                o.fetched_at
              )}</div></td>
              <td>${actionHtml}</td>
            </tr>
          `;
        })
        .join("");

      card.innerHTML = `
        <div class="item-card-header">
          <div class="item-title-block">
            <h3>${item.row_index}. ${escapeHtml(item.raw_name)}</h3>
            <span class="muted">${escapeHtml(item.brand_spec || "Genel özellik")} • Talep: <strong>${escapeHtml(
              item.quantity
            )} ${escapeHtml(item.unit)}</strong>${item.notes ? " • " + escapeHtml(item.notes) : ""}</span>
          </div>
          <div class="item-header-right">
            ${winnerSummary}
            ${unverifiedBadge}
            <button type="button" class="btn btn-outline btn-sm btn-open-rfq" data-item-id="${escapeHtml(
              item.item_id
            )}" data-item-name="${escapeHtml(item.raw_name)}" data-item-unit="${escapeHtml(item.unit)}">
              + Manuel Teklif / RFQ
            </button>
          </div>
        </div>
        <div class="table-wrap">
          <table class="offers-table">
            <thead>
              <tr>
                <th>Kaynak / Ürün</th>
                <th>Ham Fiyat</th>
                <th>Normalize Birim Fiyat</th>
                <th>Güven Skoru</th>
                <th>Durum</th>
                <th>Bağlantı &amp; Tarih</th>
                <th></th>
              </tr>
            </thead>
            <tbody>${rowsHtml || `<tr><td colspan="7" class="muted">Teklif bulunamadı.</td></tr>`}</tbody>
          </table>
        </div>
      `;

      card.querySelector(".btn-open-rfq").addEventListener("click", (e) => {
        const btn = e.currentTarget;
        openRfqModal(btn.dataset.itemId, btn.dataset.itemName, btn.dataset.itemUnit);
      });

      card.querySelectorAll(".btn-quick-rfq").forEach((btn) => {
        btn.addEventListener("click", (e) => {
          const b = e.currentTarget;
          openRfqModal(b.dataset.itemId, b.dataset.itemName, b.dataset.itemUnit);
        });
      });

      card.querySelectorAll(".btn-del-rfq").forEach((btn) => {
        btn.addEventListener("click", async () => {
          await deleteManualRfq(btn.dataset.offerId);
        });
      });

      list.appendChild(card);
    });
  }

  function renderJob(job) {
    currentJob = job;
    el("jobMeta").textContent = `İş: ${job.job_id} • ${job.filename_masked} • ${job.status}`;
    updateStepper(job.status);
    renderWarnings(job.warnings);

    // Önizleme tablosunu doldur
    const previewSec = el("previewSection");
    const tbody = el("previewBody");
    previewSec.classList.remove("hidden");
    tbody.innerHTML = "";
    (job.items || []).forEach((ic, i) => {
      tbody.appendChild(createPreviewRow(ic.item, i + 1));
    });

    renderResults(job);
    refreshRecentJobs();
  }

  async function uploadFile(file) {
    const formData = new FormData();
    formData.append("file", file);
    showToast("Dosya yükleniyor ve ayrıştırılıyor...", "info");
    try {
      const res = await fetch("/api/upload", { method: "POST", body: formData });
      const data = await res.json();
      if (!res.ok) {
        showToast(data.detail || "Dosya yükleme hatası.", "error");
        return;
      }
      renderJob(data);
      showToast(`${data.kpis.total_items} kalem başarıyla okundu.`, "success");
    } catch (e) {
      showToast("Sunucuya bağlanılamadı.", "error");
    }
  }

  async function loadSample() {
    showToast("Örnek malzeme listesi yükleniyor...", "info");
    try {
      const res = await fetch("/api/load-sample", { method: "POST" });
      const data = await res.json();
      if (!res.ok) {
        showToast(data.detail || "Örnek dosya yüklenemedi.", "error");
        return;
      }
      renderJob(data);
      showToast(`Örnek liste yüklendi (${data.kpis.total_items} kalem).`, "success");
    } catch (e) {
      showToast("Örnek dosya yüklenirken hata oluştu.", "error");
    }
  }

  async function saveItems(silent = false) {
    if (!currentJob) return null;
    const items = collectPreviewItems();
    const res = await fetch(`/api/jobs/${currentJob.job_id}/items`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ items }),
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Kalemler kaydedilemedi.", "error");
      return null;
    }
    if (!silent) {
      renderJob(data);
      showToast("Kalem değişiklikleri kaydedildi.", "success");
    } else {
      currentJob = data;
    }
    return data;
  }

  async function runCompare() {
    if (!currentJob) return;
    const btn = el("compareBtn");
    btn.disabled = true;
    btn.textContent = "Fiyatlar Aranıyor...";
    try {
      await saveItems(true);
      const selectedSources = Array.from(
        document.querySelectorAll(".source-checkbox:checked")
      ).map((cb) => cb.value);

      const res = await fetch(`/api/jobs/${currentJob.job_id}/compare`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sources: selectedSources, use_cache: true }),
      });
      const data = await res.json();
      if (!res.ok) {
        showToast(data.detail || "Karşılaştırma hatası.", "error");
        return;
      }
      renderJob(data);
      showToast("Fiyat karşılaştırması tamamlandı.", "success");
    } catch (e) {
      showToast("Karşılaştırma sırasında hata oluştu.", "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Fiyatları Ara ve Karşılaştır";
    }
  }

  function openRfqModal(itemId, itemName, itemUnit) {
    const sel = el("rfqItemSelect");
    const items = (currentJob && currentJob.items) ? currentJob.items : [];
    if (sel && items.length) {
      sel.innerHTML = items
        .map(
          (ic) =>
            `<option value="${escapeHtml(ic.item.item_id)}" data-name="${escapeHtml(
              ic.item.raw_name
            )}" data-unit="${escapeHtml(ic.item.unit)}">${ic.item.row_index}. ${escapeHtml(
              ic.item.raw_name
            )} (${escapeHtml(ic.item.unit)})</option>`
        )
        .join("");
      sel.value = itemId || items[0].item.item_id;
    }
    const activeOpt = sel && sel.selectedOptions ? sel.selectedOptions[0] : null;
    const finalId = itemId || (activeOpt ? activeOpt.value : "");
    const finalName = itemName || (activeOpt ? activeOpt.dataset.name : "");
    const finalUnit = itemUnit || (activeOpt ? activeOpt.dataset.unit : "adet");

    el("rfqItemId").value = finalId;
    el("rfqItemLabel").textContent = `Kalem: ${finalName} (Talep birimi: ${finalUnit})`;
    el("rfqSupplier").value = "";
    el("rfqPrice").value = "";
    el("rfqUnit").value = ["adet", "kg", "m2", "paket", "torba", "kutu", "kova", "rulo"].includes(
      finalUnit.toLowerCase()
    )
      ? finalUnit.toLowerCase()
      : "adet";
    el("rfqPackSize").value = "1";
    el("rfqUrl").value = "";
    el("rfqNotes").value = "";
    el("rfqModal").classList.remove("hidden");
    setTimeout(() => el("rfqSupplier").focus(), 50);
  }

  function closeRfqModal() {
    el("rfqModal").classList.add("hidden");
  }

  async function submitRfq(e) {
    e.preventDefault();
    if (!currentJob) return;
    const payload = {
      item_id: el("rfqItemId").value,
      supplier_name: el("rfqSupplier").value.trim(),
      raw_price: parseFloat(el("rfqPrice").value),
      offer_unit: el("rfqUnit").value,
      pack_size: parseFloat(el("rfqPackSize").value) || 1.0,
      source_url: el("rfqUrl").value.trim() || null,
      notes: el("rfqNotes").value.trim(),
    };
    const res = await fetch(`/api/jobs/${currentJob.job_id}/manual-rfq`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Manuel teklif eklenemedi.", "error");
      return;
    }
    closeRfqModal();
    renderJob(data);
    showToast("Manuel RFQ teklifi karşılaştırmaya eklendi.", "success");
  }

  async function deleteManualRfq(offerId) {
    if (!currentJob || !offerId) return;
    const res = await fetch(`/api/jobs/${currentJob.job_id}/manual-rfq/${offerId}`, {
      method: "DELETE",
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Manuel teklif silinemedi.", "error");
      return;
    }
    renderJob(data);
    showToast("Manuel teklif silindi.", "info");
  }

  async function exportFile(format) {
    if (!currentJob) return;
    const url = `/api/export?job_id=${encodeURIComponent(currentJob.job_id)}&format=${format}`;
    window.location.href = url;
    setTimeout(async () => {
      try {
        const res = await fetch(`/api/jobs/${currentJob.job_id}`);
        if (res.ok) {
          renderJob(await res.json());
        }
      } catch (e) {}
    }, 800);
  }

  // Olay dinleyicileri
  const dropzone = el("dropzone");
  const fileInput = el("fileInput");

  el("browseBtn").addEventListener("click", (e) => {
    e.stopPropagation();
    fileInput.click();
  });
  el("loadSampleBtn").addEventListener("click", (e) => {
    e.stopPropagation();
    loadSample();
  });
  dropzone.addEventListener("click", () => fileInput.click());
  fileInput.addEventListener("change", (e) => {
    if (e.target.files && e.target.files[0]) {
      uploadFile(e.target.files[0]);
      fileInput.value = "";
    }
  });
  ["dragenter", "dragover"].forEach((evt) => {
    dropzone.addEventListener(evt, (e) => {
      e.preventDefault();
      dropzone.classList.add("dragover");
    });
  });
  ["dragleave", "drop"].forEach((evt) => {
    dropzone.addEventListener(evt, (e) => {
      e.preventDefault();
      dropzone.classList.remove("dragover");
    });
  });
  dropzone.addEventListener("drop", (e) => {
    if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files[0]) {
      uploadFile(e.dataTransfer.files[0]);
    }
  });

  el("addRowBtn").addEventListener("click", () => {
    const tbody = el("previewBody");
    tbody.appendChild(createPreviewRow({ raw_name: "", quantity: 1, unit: "adet" }, tbody.children.length + 1));
  });
  el("saveItemsBtn").addEventListener("click", () => saveItems(false));
  el("compareBtn").addEventListener("click", runCompare);
  el("exportXlsxBtn").addEventListener("click", () => exportFile("xlsx"));
  el("exportCsvBtn").addEventListener("click", () => exportFile("csv"));

  el("closeRfqModal").addEventListener("click", closeRfqModal);
  el("cancelRfqBtn").addEventListener("click", closeRfqModal);
  el("rfqForm").addEventListener("submit", submitRfq);
  const rfqSel = el("rfqItemSelect");
  if (rfqSel) {
    rfqSel.addEventListener("change", (e) => {
      const opt = e.target.selectedOptions[0];
      if (!opt) return;
      el("rfqItemId").value = opt.value;
      const u = opt.dataset.unit || "adet";
      el("rfqItemLabel").textContent = `Kalem: ${opt.dataset.name} (Talep birimi: ${u})`;
      if (["adet", "kg", "m2", "paket", "torba", "kutu", "kova", "rulo"].includes(u.toLowerCase())) {
        el("rfqUnit").value = u.toLowerCase();
      }
    });
  }
  const ctaBtn = el("ctaOpenRfqBtn");
  if (ctaBtn) {
    ctaBtn.addEventListener("click", () => {
      if (currentJob && currentJob.items && currentJob.items.length) {
        const first = currentJob.items[0].item;
        openRfqModal(first.item_id, first.raw_name, first.unit);
      }
    });
  }

  el("recentJobsSelect").addEventListener("change", async (e) => {
    const id = e.target.value;
    if (!id) return;
    const res = await fetch(`/api/jobs/${id}`);
    if (res.ok) renderJob(await res.json());
  });

  refreshRecentJobs();
})();
