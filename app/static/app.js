(() => {
  const LS_KEY = "rfq_session_snapshot_v3";
  let currentJob = null;
  let editingOfferId = null;
  let lastImportFile = null;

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

  function formatMoney(val, currency) {
    if (val === null || val === undefined || isNaN(val)) return "-";
    const sym = currency === "USD" ? "$" : currency === "EUR" ? "€" : "TL";
    return (
      Number(val).toLocaleString("tr-TR", {
        minimumFractionDigits: 2,
        maximumFractionDigits: 2,
      }) +
      " " +
      sym
    );
  }

  function saveLocalSnapshot(job) {
    try {
      if (!job || !job.items || !job.items.length) return;
      const flatOffers = [];
      job.items.forEach((ic) => {
        (ic.offers || []).forEach((o) => {
          if (o.status !== "Fiyat doğrulanamadı") flatOffers.push(o);
        });
      });
      const snapshot = {
        backup_version: "1.0",
        exported_at: new Date().toISOString(),
        filename_masked: job.filename_masked || "oturum.xlsx",
        file_ext: job.file_ext || ".xlsx",
        status: job.status || "PARSED",
        warnings: job.warnings || [],
        items: job.items.map((ic) => ic.item),
        offers: flatOffers,
      };
      localStorage.setItem(LS_KEY, JSON.stringify(snapshot));
    } catch (e) {}
  }

  function checkLocalRecovery() {
    try {
      const raw = localStorage.getItem(LS_KEY);
      if (!raw || currentJob) return;
      const snap = JSON.parse(raw);
      if (snap && Array.isArray(snap.items) && snap.items.length > 0) {
        el("recoveryBanner").classList.remove("hidden");
      }
    } catch (e) {}
  }

  function shippingBadgeHtml(o) {
    if (o.shipping_type === "dahil") return `<span class="badge badge-verified">Dahil</span>`;
    if (o.shipping_type === "haric") {
      const extra =
        o.shipping_cost && o.shipping_cost > 0
          ? ` (+${formatTL(o.shipping_cost)})`
          : " (tutar yok)";
      return `<span class="badge badge-warning">Hariç${escapeHtml(extra)}</span>`;
    }
    return `<span class="muted">Belirtilmedi</span>`;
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
    }, 5500);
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
    } catch (e) {}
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

  function getSelectedItemIds() {
    return Array.from(el("previewBody").querySelectorAll(".row-select-cb:checked"))
      .map((cb) => cb.closest("tr").dataset.itemId)
      .filter(Boolean);
  }

  function updateSelectedBadge() {
    const ids = getSelectedItemIds();
    const badge = el("selectedCountBadge");
    if (badge) badge.textContent = ids.length > 0 ? `(${ids.length} seçili)` : "(Tümü)";
  }

  function createPreviewRow(item, rowNum) {
    const tr = document.createElement("tr");
    tr.dataset.itemId = item.item_id || "";
    const units = ["adet", "kg", "ton", "m2", "paket", "torba", "kutu", "kova", "rulo"];
    const currentUnit = (item.unit || "adet").trim();
    const unitOptions = units.includes(currentUnit.toLowerCase())
      ? units
      : [currentUnit, ...units];
    const code = `K-${String(rowNum).padStart(3, "0")}`;

    tr.innerHTML = `
      <td><input type="checkbox" class="row-select-cb" /></td>
      <td class="row-code">${code}</td>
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
    tr.querySelector(".row-select-cb").addEventListener("change", updateSelectedBadge);
    tr.querySelector(".btn-del-row").addEventListener("click", () => {
      tr.remove();
      renumberPreviewRows();
      updateSelectedBadge();
    });
    return tr;
  }

  function renumberPreviewRows() {
    el("previewBody")
      .querySelectorAll("tr")
      .forEach((tr, i) => {
        const cell = tr.querySelector(".row-code");
        if (cell) cell.textContent = `K-${String(i + 1).padStart(3, "0")}`;
      });
  }

  function collectPreviewItems() {
    const items = [];
    el("previewBody")
      .querySelectorAll("tr")
      .forEach((tr, idx) => {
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

  function rfqStateBadge(state) {
    if (state === "Karşılaştırıldı") {
      return `<span class="badge badge-state-compared">Karşılaştırıldı</span>`;
    }
    if (state === "Teklif Alındı") {
      return `<span class="badge badge-state-received">Teklif Alındı</span>`;
    }
    return `<span class="badge badge-state-rfq-ready">RFQ Hazır / Teklif Bekleniyor</span>`;
  }

  function renderBulkQuoteTable() {
    const tbody = el("bulkQuoteBody");
    tbody.innerHTML = "";
    if (!currentJob || !currentJob.items) return;

    const selected = new Set(getSelectedItemIds());
    const targetItems =
      selected.size > 0
        ? currentJob.items.filter((ic) => selected.has(ic.item.item_id))
        : currentJob.items;

    const units = ["adet", "kg", "ton", "m2", "paket", "torba", "kutu", "kova", "rulo"];
    targetItems.forEach((ic, idx) => {
      const it = ic.item;
      const tr = document.createElement("tr");
      tr.dataset.itemId = it.item_id;
      const unitOpts = units.includes(it.unit.toLowerCase()) ? units : [it.unit, ...units];
      tr.innerHTML = `
        <td><code>K-${String(it.row_index).padStart(3, "0")}</code></td>
        <td><strong>${escapeHtml(it.raw_name)}</strong><div class="muted" style="font-size:0.72rem">${escapeHtml(
        it.quantity
      )} ${escapeHtml(it.unit)}</div></td>
        <td><input type="number" class="blk-price" step="0.01" min="0" placeholder="0.00" /></td>
        <td><select class="blk-unit">${unitOpts
          .map(
            (u) =>
              `<option value="${escapeHtml(u)}" ${
                u.toLowerCase() === it.unit.toLowerCase() ? "selected" : ""
              }>${escapeHtml(u)}</option>`
          )
          .join("")}</select></td>
        <td><select class="blk-ship">
          <option value="dahil">Dahil</option>
          <option value="haric">Hariç</option>
          <option value="belirtilmedi">Belirtilmedi</option>
        </select></td>
        <td><input type="text" class="blk-pay" placeholder="Vade" /></td>
        <td><input type="text" class="blk-del" placeholder="Teslim" /></td>
        <td><input type="text" class="blk-note" placeholder="Not" /></td>
        <td>${
          idx > 0
            ? `<button type="button" class="btn btn-outline btn-xs btn-copy-above" title="Üst satırın şartlarını kopyala">↓</button>`
            : ""
        }</td>
      `;
      const copyBtn = tr.querySelector(".btn-copy-above");
      if (copyBtn) {
        copyBtn.addEventListener("click", () => {
          const prev = tr.previousElementSibling;
          if (!prev) return;
          tr.querySelector(".blk-ship").value = prev.querySelector(".blk-ship").value;
          tr.querySelector(".blk-pay").value = prev.querySelector(".blk-pay").value;
          tr.querySelector(".blk-del").value = prev.querySelector(".blk-del").value;
          tr.querySelector(".blk-note").value = prev.querySelector(".blk-note").value;
          if (!tr.querySelector(".blk-price").value) {
            tr.querySelector(".blk-price").value = prev.querySelector(".blk-price").value;
          }
        });
      }
      tbody.appendChild(tr);
    });
  }

  function renderResults(job) {
    const sec = el("resultsSection");
    if (!job.items || !job.items.length) {
      sec.classList.add("hidden");
      return;
    }
    sec.classList.remove("hidden");

    const k = job.kpis || {};
    el("kpiTotalItems").textContent = k.total_items ?? 0;
    el("kpiWaitingItems").textContent = k.waiting_items ?? 0;
    el("kpiQuotedCompared").textContent = (k.quoted_items ?? 0) + (k.compared_items ?? 0);
    el("kpiGrandTotal").textContent = formatTL(k.estimated_grand_total ?? 0);

    const list = el("comparisonList");
    list.innerHTML = "";

    job.items.forEach((ic) => {
      const item = ic.item;
      const winner = ic.winner;
      const card = document.createElement("div");
      card.className = "item-card";

      const visibleOffers = (ic.offers || []).filter(
        (o) => o.status !== "Fiyat doğrulanamadı"
      );

      const winnerSummary = winner
        ? `<span class="winner-pill">${
            winner.is_selected ? "Seçilen" : "En Uygun"
          }: ${escapeHtml(winner.supplier_name || winner.source_name)} • ${formatTL(
            winner.normalized_unit_price
          )}/${escapeHtml(winner.normalized_unit || item.unit)} • Toplam: ${formatTL(
            ic.estimated_line_total
          )}</span>`
        : "";

      const rowsHtml = visibleOffers.length
        ? visibleOffers
            .map((o) => {
              let rowCls = "";
              if (o.is_selected || o.is_cheapest_winner) rowCls = "winner-row";
              else if (o.status === "Birim uyarısı") rowCls = "warn-row";

              const normText =
                o.normalized_unit_price !== null && o.normalized_unit_price !== undefined
                  ? `<strong>${formatTL(o.normalized_unit_price)}/${escapeHtml(
                      o.normalized_unit || item.unit
                    )}</strong>`
                  : `<span class="muted">-</span>`;

              const totText =
                o.estimated_total_try !== null && o.estimated_total_try !== undefined
                  ? `<strong>${formatTL(o.estimated_total_try)}</strong>`
                  : `<span class="muted">-</span>`;

              const fxLine =
                o.currency && o.currency !== "TRY"
                  ? `<div class="muted" style="font-size:0.72rem">Kur: ${escapeHtml(o.fx_rate)} TL</div>`
                  : "";

              const termsParts = [];
              if (o.payment_terms) termsParts.push(`Vade: ${escapeHtml(o.payment_terms)}`);
              if (o.delivery_time) termsParts.push(`Teslim: ${escapeHtml(o.delivery_time)}`);
              if (o.valid_until) termsParts.push(`Geç.: ${escapeHtml(o.valid_until)}`);
              const termsHtml = termsParts.length
                ? termsParts.map((t) => `<div>${t}</div>`).join("")
                : `<span class="muted">-</span>`;

              const isDemoLink = Boolean(job.demo_mode) && !o.is_manual;
              const linkHtml = o.source_url
                ? `<a href="${escapeHtml(o.source_url)}" target="_blank" rel="noopener noreferrer">Link ↗</a>${
                    isDemoLink ? ' <span class="badge-demo-link">(Demo)</span>' : ""
                  }`
                : "";

              let statusBadge = "";
              if (o.is_selected) statusBadge = `<span class="badge badge-winner">Seçilen Teklif</span>`;
              else if (o.is_cheapest_winner) statusBadge = `<span class="badge badge-winner">En Uygun</span>`;
              else if (o.status === "Birim uyarısı") statusBadge = `<span class="badge badge-warning">Birim Uyarısı</span>`;
              else if (o.is_manual) statusBadge = `<span class="badge badge-manual">Tedarikçi RFQ</span>`;
              else statusBadge = `<span class="badge badge-verified">Web Referans</span>`;

              const noteText = o.unit_warning_reason || o.notes || "";
              const canSelect =
                !o.unit_warning &&
                o.normalized_unit_price !== null &&
                o.status !== "Fiyat doğrulanamadı";

              const actions = [];
              if (canSelect) {
                actions.push(
                  `<button type="button" class="btn ${
                    o.is_selected ? "btn-secondary" : "btn-outline"
                  } btn-xs btn-select-offer" data-offer-id="${escapeHtml(o.offer_id)}">${
                    o.is_selected ? "Seçili" : "Seç"
                  }</button>`
                );
              }
              if (o.is_manual) {
                actions.push(
                  `<button type="button" class="btn btn-outline btn-xs btn-dup-rfq" data-offer-id="${escapeHtml(
                    o.offer_id
                  )}" title="Bu teklifi yeni tedarikçi için kopyala">Kopyala</button>`
                );
                actions.push(
                  `<button type="button" class="btn btn-outline btn-xs btn-edit-rfq" data-offer-id="${escapeHtml(
                    o.offer_id
                  )}">Düzenle</button>`
                );
                actions.push(
                  `<button type="button" class="btn btn-danger-outline btn-del-rfq" data-offer-id="${escapeHtml(
                    o.offer_id
                  )}">Sil</button>`
                );
              }

              return `
                <tr class="${rowCls}">
                  <td>
                    <strong>${escapeHtml(o.supplier_name || o.source_name)}</strong>
                    <div class="muted" style="font-size:0.75rem">${
                      o.is_manual ? "Tedarikçi Teklifi (RFQ)" : escapeHtml(o.product_title)
                    }</div>
                    ${linkHtml ? `<div>${linkHtml}</div>` : ""}
                  </td>
                  <td>
                    ${formatMoney(o.raw_price, o.currency)}
                    <div class="muted" style="font-size:0.74rem">${escapeHtml(o.offer_unit || "")}${
                o.pack_size && o.pack_size !== 1 ? ` (${o.pack_size})` : ""
              }</div>
                    ${fxLine}
                  </td>
                  <td>${normText}</td>
                  <td>${shippingBadgeHtml(o)}</td>
                  <td>${totText}</td>
                  <td style="font-size:0.78rem">${termsHtml}</td>
                  <td>
                    ${statusBadge}
                    ${
                      noteText
                        ? `<div class="muted" style="font-size:0.74rem; margin-top:3px;">${escapeHtml(
                            noteText
                          )}</div>`
                        : ""
                    }
                  </td>
                  <td class="action-cell">${actions.join(" ")}</td>
                </tr>
              `;
            })
            .join("")
        : `<tr class="empty-quote-row">
            <td colspan="8">
              <strong>RFQ Hazır / Teklif Bekleniyor</strong> — bu kalem için henüz tedarikçi teklifi girilmedi.
              <button type="button" class="btn btn-quick-rfq" style="margin-left:10px" data-item-id="${escapeHtml(
                item.item_id
              )}">+ Teklif Gir</button>
            </td>
          </tr>`;

      card.innerHTML = `
        <div class="item-card-header">
          <div class="item-title-block">
            <div class="item-title-row">
              <h3><code>K-${String(item.row_index).padStart(3, "0")}</code> ${escapeHtml(item.raw_name)}</h3>
              ${rfqStateBadge(ic.rfq_state)}
            </div>
            <span class="muted">${escapeHtml(item.brand_spec || "Genel özellik")} • Talep: <strong>${escapeHtml(
              item.quantity
            )} ${escapeHtml(item.unit)}</strong>${item.notes ? " • " + escapeHtml(item.notes) : ""}</span>
          </div>
          <div class="item-header-right">
            ${winnerSummary}
            <button type="button" class="btn btn-outline btn-sm btn-web-check" data-item-id="${escapeHtml(
              item.item_id
            )}" title="Açık web kaynaklarında opsiyonel referans ara">Opsiyonel Web Kontrolü</button>
            <button type="button" class="btn btn-primary btn-sm btn-open-rfq" data-item-id="${escapeHtml(
              item.item_id
            )}">+ Teklif Ekle</button>
          </div>
        </div>
        <div class="table-wrap">
          <table class="offers-table">
            <thead>
              <tr>
                <th>Tedarikçi / Kaynak</th>
                <th>Teklif Fiyatı</th>
                <th>Normalize Birim</th>
                <th>Nakliye</th>
                <th>Toplam Maliyet</th>
                <th>Vade / Teslim / Geç.</th>
                <th>Durum &amp; Not</th>
                <th>İşlem</th>
              </tr>
            </thead>
            <tbody>${rowsHtml}</tbody>
          </table>
        </div>
      `;

      card.querySelectorAll(".btn-open-rfq, .btn-quick-rfq").forEach((btn) => {
        btn.addEventListener("click", () => openRfqModal({ itemId: btn.dataset.itemId }));
      });
      card.querySelectorAll(".btn-web-check").forEach((btn) => {
        btn.addEventListener("click", () => runItemWebCheck(btn.dataset.itemId, btn));
      });
      card.querySelectorAll(".btn-edit-rfq").forEach((btn) => {
        btn.addEventListener("click", () => {
          const offer = visibleOffers.find((x) => x.offer_id === btn.dataset.offerId);
          if (offer) openRfqModal({ itemId: item.item_id, offer });
        });
      });
      card.querySelectorAll(".btn-dup-rfq").forEach((btn) => {
        btn.addEventListener("click", () => {
          const offer = visibleOffers.find((x) => x.offer_id === btn.dataset.offerId);
          if (offer) openRfqModal({ itemId: item.item_id, copyFrom: offer });
        });
      });
      card.querySelectorAll(".btn-select-offer").forEach((btn) => {
        btn.addEventListener("click", () => toggleSelectOffer(btn.dataset.offerId));
      });
      card.querySelectorAll(".btn-del-rfq").forEach((btn) => {
        btn.addEventListener("click", () => deleteManualRfq(btn.dataset.offerId));
      });

      list.appendChild(card);
    });
  }

  function renderJob(job) {
    currentJob = job;
    saveLocalSnapshot(job);
    el("recoveryBanner").classList.add("hidden");
    el("jobMeta").textContent = `İş: ${job.job_id} • ${job.filename_masked} • ${job.status}`;
    updateStepper(job.status);
    renderWarnings(job.warnings);

    el("previewSection").classList.remove("hidden");
    const tbody = el("previewBody");
    tbody.innerHTML = "";
    (job.items || []).forEach((ic, i) => {
      tbody.appendChild(createPreviewRow(ic.item, i + 1));
    });
    el("selectAllRowsCb").checked = false;
    updateSelectedBadge();

    renderResults(job);
    refreshRecentJobs();

    if (!el("rfqGeneratorBox").classList.contains("hidden")) loadRfqText();
    if (!el("bulkQuotePanel").classList.contains("hidden")) renderBulkQuoteTable();
  }

  async function runItemWebCheck(itemId, btn) {
    if (!currentJob) return;
    const oldText = btn.textContent;
    btn.disabled = true;
    btn.textContent = "Kontrol Ediliyor...";
    try {
      const res = await fetch(
        `/api/jobs/${currentJob.job_id}/items/${itemId}/web-check`,
        { method: "POST", headers: { "Content-Type": "application/json" }, body: "{}" }
      );
      const data = await res.json();
      if (!res.ok) {
        showToast(data.detail || "Opsiyonel web kontrolü tamamlanamadı.", "info");
        return;
      }
      renderJob(data.job);
      showToast(data.message, data.found_count > 0 ? "success" : "info");
    } catch (e) {
      showToast("Açık web kaynağına erişilemedi — RFQ Hazır / Teklif Bekleniyor.", "info");
    } finally {
      btn.disabled = false;
      btn.textContent = oldText;
    }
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
      showToast(
        `${data.kpis.total_items} kalem okundu — RFQ Hazır / Teklif Bekleniyor.`,
        "success"
      );
    } catch (e) {
      showToast("Sunucuya bağlanılamadı.", "error");
    }
  }

  async function loadSample() {
    showToast("Örnek keşif listesi yükleniyor...", "info");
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
      showToast("Malzeme listesi kaydedildi.", "success");
    } else {
      currentJob = data;
      saveLocalSnapshot(data);
    }
    return data;
  }

  function buildRfqQueryParams(format) {
    const p = new URLSearchParams();
    p.set("format", format);
    const sup = el("rfqGenSupplier").value.trim();
    const loc = el("rfqGenLocation").value.trim();
    const ddl = el("rfqGenDeadline").value.trim();
    const note = el("rfqGenNote").value.trim();
    const selIds = getSelectedItemIds();
    if (sup) p.set("supplier", sup);
    if (loc) p.set("delivery_location", loc);
    if (ddl) p.set("deadline", ddl);
    if (note) p.set("note", note);
    if (selIds.length > 0) p.set("item_ids", selIds.join(","));
    return p.toString();
  }

  async function loadRfqText() {
    if (!currentJob) return;
    const res = await fetch(
      `/api/jobs/${currentJob.job_id}/rfq-request?${buildRfqQueryParams("json")}`
    );
    if (!res.ok) return;
    const data = await res.json();
    el("rfqGenOutput").value = data.text || "";
  }

  async function submitBulkQuotes() {
    if (!currentJob) return;
    const defaultSup = el("bulkSupplier").value.trim();
    const quotes = [];
    el("bulkQuoteBody")
      .querySelectorAll("tr")
      .forEach((tr) => {
        const price = parseFloat(tr.querySelector(".blk-price").value);
        if (isNaN(price) || price <= 0) return;
        quotes.push({
          item_id: tr.dataset.itemId,
          supplier_name: defaultSup,
          raw_price: price,
          currency: "TRY",
          fx_rate: 1.0,
          offer_unit: tr.querySelector(".blk-unit").value,
          pack_size: 1.0,
          shipping_type: tr.querySelector(".blk-ship").value,
          shipping_cost: 0.0,
          payment_terms: tr.querySelector(".blk-pay").value.trim(),
          delivery_time: tr.querySelector(".blk-del").value.trim(),
          valid_until: "",
          notes: tr.querySelector(".blk-note").value.trim(),
        });
      });

    if (!defaultSup) {
      showToast("Lütfen tedarikçi adını girin.", "error");
      el("bulkSupplier").focus();
      return;
    }
    if (!quotes.length) {
      showToast("En az bir satır için pozitif birim fiyat girin.", "error");
      return;
    }

    const res = await fetch(`/api/jobs/${currentJob.job_id}/quotes/bulk`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ quotes, upsert_by_supplier: true }),
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Toplu teklif kaydedilemedi.", "error");
      return;
    }
    renderJob(data);
    showToast(`${quotes.length} teklif kaydedildi ve karşılaştırma güncellendi.`, "success");
  }

  async function runQuoteImport(confirm) {
    if (!currentJob) return;
    const fileInput = el("importQuoteFileInput");
    const file = confirm ? lastImportFile : fileInput.files && fileInput.files[0];
    if (!file) {
      showToast("Lütfen önce doldurulmuş .xlsx veya .csv şablon dosyası seçin.", "error");
      return;
    }
    lastImportFile = file;
    const formData = new FormData();
    formData.append("file", file);
    const defSup = el("importDefaultSupplier").value.trim();
    const qs = new URLSearchParams({ confirm: confirm ? "true" : "false" });
    if (defSup) qs.set("default_supplier", defSup);

    const res = await fetch(`/api/jobs/${currentJob.job_id}/quotes/import?${qs}`, {
      method: "POST",
      body: formData,
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Teklif şablonu okunamadı.", "error");
      return;
    }

    const sum = el("importSummaryBadges");
    sum.classList.remove("hidden");
    sum.innerHTML = `
      <span class="badge badge-verified">Eşleşen: ${data.matched_count}</span>
      <span class="badge badge-warning">Uyarı: ${data.warning_count}</span>
      <span class="badge badge-unverified">Hata: ${data.error_count}</span>
      <span class="badge badge-state-rfq-ready">Atlanan (boş): ${data.skipped_count}</span>
    `;

    const wrap = el("importPreviewWrap");
    const tbody = el("importPreviewBody");
    wrap.classList.remove("hidden");
    tbody.innerHTML = (data.rows || [])
      .map((r) => {
        let cls = "";
        let stLabel = r.status;
        if (r.status === "matched") {
          cls = "winner-row";
          stLabel = `<span class="badge badge-verified">Eşleşti</span>`;
        } else if (r.status === "warning") {
          cls = "warn-row";
          stLabel = `<span class="badge badge-warning">Uyarı</span>`;
        } else if (r.status === "error") {
          cls = "unverified-row";
          stLabel = `<span class="badge badge-unverified">Hata</span>`;
        } else {
          stLabel = `<span class="muted">Atlandı</span>`;
        }
        const normTxt =
          r.normalized_unit_price !== null && r.normalized_unit_price !== undefined
            ? `${formatTL(r.normalized_unit_price)}/${escapeHtml(r.normalized_unit || "")}`
            : "-";
        const terms = [r.shipping_type, r.payment_terms, r.delivery_time]
          .filter(Boolean)
          .join(" · ");
        return `
          <tr class="${cls}">
            <td>${r.row_num}</td>
            <td>${stLabel}</td>
            <td>${escapeHtml(r.matched_item_name || r.raw_name || "-")}</td>
            <td>${escapeHtml(r.supplier_name || "-")}</td>
            <td>${r.raw_price !== null ? formatMoney(r.raw_price, r.currency) : "-"}</td>
            <td>${normTxt}</td>
            <td style="font-size:0.75rem">${escapeHtml(terms || "-")}</td>
            <td style="font-size:0.75rem">${escapeHtml(r.message)}</td>
          </tr>
        `;
      })
      .join("");

    const canCommit = data.matched_count + data.warning_count > 0;
    el("confirmImportBtn").classList.toggle("hidden", !canCommit || confirm);

    if (confirm && data.job) {
      renderJob(data.job);
      showToast(
        `${data.matched_count + data.warning_count} teklif içe aktarıldı ve Excel matrisi güncellendi.`,
        "success"
      );
    } else if (canCommit) {
      showToast("Önizleme hazır. Kontrol edip 'Onayla ve Karşılaştırmaya Uygula'ya basın.", "info");
    } else {
      showToast("İçe aktarılacak geçerli teklif satırı bulunamadı.", "error");
    }
  }

  function syncCurrencyFields() {
    const isFx = el("rfqCurrency").value !== "TRY";
    el("rfqFxWrap").classList.toggle("hidden", !isFx);
    if (!isFx) el("rfqFxRate").value = "1";
  }

  function syncShippingFields() {
    const isHaric = el("rfqShippingType").value === "haric";
    el("rfqShipCostWrap").classList.toggle("hidden", !isHaric);
    if (!isHaric) el("rfqShippingCost").value = "0";
  }

  function openRfqModal({ itemId = null, offer = null, copyFrom = null, keepSupplier = "" } = {}) {
    if (!currentJob || !currentJob.items || !currentJob.items.length) return;
    editingOfferId = offer ? offer.offer_id : null;

    const sel = el("rfqItemSelect");
    sel.innerHTML = currentJob.items
      .map(
        (ic) =>
          `<option value="${escapeHtml(ic.item.item_id)}" data-unit="${escapeHtml(
            ic.item.unit
          )}">K-${String(ic.item.row_index).padStart(3, "0")} ${escapeHtml(
            ic.item.raw_name
          )} (${escapeHtml(ic.item.quantity)} ${escapeHtml(ic.item.unit)})</option>`
      )
      .join("");
    sel.value = itemId || currentJob.items[0].item.item_id;
    sel.disabled = Boolean(offer);

    const opt = sel.selectedOptions[0];
    const u = opt ? opt.dataset.unit : "adet";
    el("rfqItemId").value = sel.value;
    el("rfqItemLabel").textContent = `Talep birimi: ${u}`;

    const src = offer || copyFrom;
    if (offer) {
      el("rfqModalTitle").textContent = "Tedarikçi Teklifini Düzenle";
      el("rfqSubmitBtn").textContent = "Güncelle";
      el("rfqNextWrap").classList.add("hidden");
    } else if (copyFrom) {
      el("rfqModalTitle").textContent = "Teklifi Kopyala (Yeni Tedarikçi)";
      el("rfqSubmitBtn").textContent = "Yeni Teklif Olarak Kaydet";
      el("rfqNextWrap").classList.remove("hidden");
    } else {
      el("rfqModalTitle").textContent = "Tedarikçi Teklifi Gir (RFQ)";
      el("rfqSubmitBtn").textContent = "Teklifi Kaydet";
      el("rfqNextWrap").classList.remove("hidden");
    }

    if (src) {
      el("rfqSupplier").value = copyFrom ? "" : src.supplier_name || src.source_name || "";
      el("rfqPrice").value = src.raw_price ?? "";
      el("rfqCurrency").value = src.currency || "TRY";
      el("rfqFxRate").value = src.fx_rate ?? 1;
      el("rfqUnit").value = src.offer_unit || u;
      el("rfqPackSize").value = src.pack_size ?? 1;
      el("rfqShippingType").value = src.shipping_type || "dahil";
      el("rfqShippingCost").value = src.shipping_cost ?? 0;
      el("rfqPaymentTerms").value = src.payment_terms || "";
      el("rfqDeliveryTime").value = src.delivery_time || "";
      el("rfqValidUntil").value = src.valid_until || "";
      el("rfqUrl").value = src.source_url || "";
      el("rfqNotes").value = src.notes || "";
    } else {
      el("rfqSupplier").value = keepSupplier || "";
      el("rfqPrice").value = "";
      el("rfqCurrency").value = "TRY";
      el("rfqFxRate").value = "1";
      el("rfqUnit").value = [
        "adet", "kg", "ton", "m2", "paket", "torba", "kutu", "kova", "rulo",
      ].includes(u.toLowerCase())
        ? u.toLowerCase()
        : "adet";
      el("rfqPackSize").value = "1";
      el("rfqShippingType").value = "dahil";
      el("rfqShippingCost").value = "0";
      el("rfqPaymentTerms").value = "";
      el("rfqDeliveryTime").value = "";
      el("rfqValidUntil").value = "";
      el("rfqUrl").value = "";
      el("rfqNotes").value = "";
    }

    syncCurrencyFields();
    syncShippingFields();
    el("rfqModal").classList.remove("hidden");
    setTimeout(() => (keepSupplier ? el("rfqPrice").focus() : el("rfqSupplier").focus()), 50);
  }

  function closeRfqModal() {
    editingOfferId = null;
    el("rfqModal").classList.add("hidden");
  }

  async function submitRfq(e) {
    e.preventDefault();
    if (!currentJob) return;
    const itemId = el("rfqItemId").value;
    const supplier = el("rfqSupplier").value.trim();
    const payload = {
      item_id: itemId,
      supplier_name: supplier,
      raw_price: parseFloat(el("rfqPrice").value),
      currency: el("rfqCurrency").value,
      fx_rate: parseFloat(el("rfqFxRate").value) || 1.0,
      offer_unit: el("rfqUnit").value,
      pack_size: parseFloat(el("rfqPackSize").value) || 1.0,
      shipping_type: el("rfqShippingType").value,
      shipping_cost: parseFloat(el("rfqShippingCost").value) || 0.0,
      payment_terms: el("rfqPaymentTerms").value.trim(),
      delivery_time: el("rfqDeliveryTime").value.trim(),
      valid_until: el("rfqValidUntil").value.trim(),
      source_url: el("rfqUrl").value.trim() || null,
      notes: el("rfqNotes").value.trim(),
    };

    const isEdit = Boolean(editingOfferId);
    const url = isEdit
      ? `/api/jobs/${currentJob.job_id}/manual-rfq/${editingOfferId}`
      : `/api/jobs/${currentJob.job_id}/manual-rfq`;
    const res = await fetch(url, {
      method: isEdit ? "PUT" : "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Teklif kaydedilemedi.", "error");
      return;
    }

    const goNext = !isEdit && el("rfqContinueNext").checked;
    renderJob(data);
    showToast(isEdit ? "Teklif güncellendi." : "Tedarikçi teklifi kaydedildi.", "success");

    if (goNext) {
      const idx = data.items.findIndex((ic) => ic.item.item_id === itemId);
      if (idx >= 0 && idx + 1 < data.items.length) {
        openRfqModal({ itemId: data.items[idx + 1].item.item_id, keepSupplier: supplier });
        return;
      }
    }
    closeRfqModal();
  }

  async function toggleSelectOffer(offerId) {
    if (!currentJob || !offerId) return;
    const res = await fetch(`/api/jobs/${currentJob.job_id}/select-offer/${offerId}`, {
      method: "POST",
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Teklif seçimi güncellenemedi.", "error");
      return;
    }
    renderJob(data);
    showToast("Seçilen teklif güncellendi.", "success");
  }

  async function deleteManualRfq(offerId) {
    if (!currentJob || !offerId) return;
    const res = await fetch(`/api/jobs/${currentJob.job_id}/manual-rfq/${offerId}`, {
      method: "DELETE",
    });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Teklif silinemedi.", "error");
      return;
    }
    renderJob(data);
    showToast("Teklif silindi.", "info");
  }

  async function exportFile(format) {
    if (!currentJob) return;
    window.location.href = `/api/export?job_id=${encodeURIComponent(
      currentJob.job_id
    )}&format=${format}`;
    setTimeout(async () => {
      try {
        const res = await fetch(`/api/jobs/${currentJob.job_id}`);
        if (res.ok) renderJob(await res.json());
      } catch (e) {}
    }, 800);
  }

  async function restoreBackupFile(file) {
    const formData = new FormData();
    formData.append("file", file);
    const res = await fetch("/api/jobs/restore", { method: "POST", body: formData });
    const data = await res.json();
    if (!res.ok) {
      showToast(data.detail || "Yedek geri yüklenemedi.", "error");
      return;
    }
    renderJob(data);
    showToast(`Oturum yedekten geri yüklendi (${data.kpis.total_items} kalem).`, "success");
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

  el("selectAllRowsCb").addEventListener("change", (e) => {
    el("previewBody")
      .querySelectorAll(".row-select-cb")
      .forEach((cb) => {
        cb.checked = e.target.checked;
      });
    updateSelectedBadge();
  });

  el("addRowBtn").addEventListener("click", () => {
    const tbody = el("previewBody");
    tbody.appendChild(
      createPreviewRow({ raw_name: "", quantity: 1, unit: "adet" }, tbody.children.length + 1)
    );
  });
  el("saveItemsBtn").addEventListener("click", () => saveItems(false));
  el("exportXlsxBtn").addEventListener("click", () => exportFile("xlsx"));
  el("exportCsvBtn").addEventListener("click", () => exportFile("csv"));
  el("downloadXlsxTplBtn").addEventListener("click", () => exportFile("xlsx"));

  el("toggleRfqGenBtn").addEventListener("click", async () => {
    const box = el("rfqGeneratorBox");
    box.classList.toggle("hidden");
    el("bulkQuotePanel").classList.add("hidden");
    el("importTemplatePanel").classList.add("hidden");
    if (!box.classList.contains("hidden")) {
      await saveItems(true);
      await loadRfqText();
    }
  });
  el("toggleBulkQuoteBtn").addEventListener("click", async () => {
    const box = el("bulkQuotePanel");
    box.classList.toggle("hidden");
    el("rfqGeneratorBox").classList.add("hidden");
    el("importTemplatePanel").classList.add("hidden");
    if (!box.classList.contains("hidden")) {
      await saveItems(true);
      renderBulkQuoteTable();
    }
  });
  el("toggleImportBtn").addEventListener("click", () => {
    const box = el("importTemplatePanel");
    box.classList.toggle("hidden");
    el("rfqGeneratorBox").classList.add("hidden");
    el("bulkQuotePanel").classList.add("hidden");
  });

  el("applyBulkDefaultsBtn").addEventListener("click", () => {
    const st = el("bulkShipType").value;
    const pay = el("bulkPayment").value.trim();
    const del = el("bulkDelivery").value.trim();
    el("bulkQuoteBody")
      .querySelectorAll("tr")
      .forEach((tr) => {
        tr.querySelector(".blk-ship").value = st;
        if (pay) tr.querySelector(".blk-pay").value = pay;
        if (del) tr.querySelector(".blk-del").value = del;
      });
    showToast("Varsayılan şartlar tüm satırlara uygulandı.", "info");
  });
  el("closeBulkPanelBtn").addEventListener("click", () => el("bulkQuotePanel").classList.add("hidden"));
  el("saveBulkQuotesBtn").addEventListener("click", submitBulkQuotes);

  el("previewImportBtn").addEventListener("click", () => runQuoteImport(false));
  el("confirmImportBtn").addEventListener("click", () => runQuoteImport(true));

  el("refreshRfqTextBtn").addEventListener("click", async () => {
    await saveItems(true);
    await loadRfqText();
  });
  el("copyRfqTextBtn").addEventListener("click", async () => {
    const txt = el("rfqGenOutput").value;
    if (!txt) return;
    try {
      await navigator.clipboard.writeText(txt);
      showToast("RFQ metni panoya kopyalandı (WhatsApp / E-posta hazır).", "success");
    } catch (e) {
      el("rfqGenOutput").select();
      document.execCommand("copy");
      showToast("RFQ metni kopyalandı.", "success");
    }
  });
  el("downloadRfqTxtBtn").addEventListener("click", () => {
    if (!currentJob) return;
    window.location.href = `/api/jobs/${currentJob.job_id}/rfq-request?${buildRfqQueryParams("txt")}`;
  });
  el("downloadRfqCsvBtn").addEventListener("click", () => {
    if (!currentJob) return;
    window.location.href = `/api/jobs/${currentJob.job_id}/rfq-request?${buildRfqQueryParams("csv")}`;
  });

  // Yedekleme & geri yükleme
  el("backupDownloadBtn").addEventListener("click", () => {
    if (!currentJob) {
      showToast("İndirilecek aktif bir oturum yok.", "info");
      return;
    }
    window.location.href = `/api/jobs/${currentJob.job_id}/backup`;
  });
  el("backupRestoreBtn").addEventListener("click", () => el("backupFileInput").click());
  el("backupFileInput").addEventListener("change", (e) => {
    if (e.target.files && e.target.files[0]) {
      restoreBackupFile(e.target.files[0]);
      e.target.value = "";
    }
  });
  el("restoreFromLocalBtn").addEventListener("click", async () => {
    try {
      const raw = localStorage.getItem(LS_KEY);
      if (!raw) return;
      const res = await fetch("/api/jobs/restore-json", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: raw,
      });
      const data = await res.json();
      if (!res.ok) {
        showToast(data.detail || "Tarayıcı yedeği geri yüklenemedi.", "error");
        return;
      }
      renderJob(data);
      showToast("Son oturum tarayıcı hafızasından geri yüklendi.", "success");
    } catch (e) {
      showToast("Geri yükleme hatası.", "error");
    }
  });
  el("dismissRecoveryBtn").addEventListener("click", () => {
    el("recoveryBanner").classList.add("hidden");
  });

  el("closeRfqModal").addEventListener("click", closeRfqModal);
  el("cancelRfqBtn").addEventListener("click", closeRfqModal);
  el("rfqForm").addEventListener("submit", submitRfq);
  el("rfqCurrency").addEventListener("change", syncCurrencyFields);
  el("rfqShippingType").addEventListener("change", syncShippingFields);

  el("rfqItemSelect").addEventListener("change", (e) => {
    const opt = e.target.selectedOptions[0];
    if (!opt) return;
    el("rfqItemId").value = opt.value;
    const u = opt.dataset.unit || "adet";
    el("rfqItemLabel").textContent = `Talep birimi: ${u}`;
    if (
      ["adet", "kg", "ton", "m2", "paket", "torba", "kutu", "kova", "rulo"].includes(
        u.toLowerCase()
      )
    ) {
      el("rfqUnit").value = u.toLowerCase();
    }
  });

  el("recentJobsSelect").addEventListener("change", async (e) => {
    const id = e.target.value;
    if (!id) return;
    const res = await fetch(`/api/jobs/${id}`);
    if (res.ok) renderJob(await res.json());
  });

  refreshRecentJobs().then(checkLocalRecovery);
})();
