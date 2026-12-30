(() => {
  let currentJob = null;
  let editingOfferId = null;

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

  function shippingBadgeHtml(o) {
    if (o.shipping_type === "dahil") {
      return `<span class="badge badge-verified">Dahil</span>`;
    }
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

  function createPreviewRow(item, rowNum) {
    const tr = document.createElement("tr");
    tr.dataset.itemId = item.item_id || "";
    const units = ["adet", "kg", "ton", "m2", "paket", "torba", "kutu", "kova", "rulo"];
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

  function rfqStateBadge(state) {
    if (state === "Karşılaştırıldı") {
      return `<span class="badge badge-state-compared">Karşılaştırıldı</span>`;
    }
    if (state === "Teklif Alındı") {
      return `<span class="badge badge-state-received">Teklif Alındı</span>`;
    }
    return `<span class="badge badge-state-waiting">Teklif Bekleniyor</span>`;
  }

  function renderSourceHealth(healthList) {
    const bar = el("sourceHealthBar");
    if (!bar) return;
    const anyChecked = (healthList || []).some(
      (s) => s.state === "ACTIVE_DATA" || s.state === "BLOCKED"
    );
    if (!anyChecked) {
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
    bar.innerHTML = `<span class="health-bar-title">Referans Kaynaklar:</span>${pills}`;
  }

  function renderResults(job) {
    const sec = el("resultsSection");
    if (!job.items || !job.items.length) {
      sec.classList.add("hidden");
      return;
    }
    sec.classList.remove("hidden");

    renderSourceHealth(job.source_health || []);

    const k = job.kpis || {};
    el("kpiTotalItems").textContent = k.total_items ?? 0;
    el("kpiWaitingItems").textContent = k.waiting_items ?? 0;
    el("kpiQuotedCompared").textContent =
      (k.quoted_items ?? 0) + (k.compared_items ?? 0);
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
      const hiddenUnverifiedCount = (ic.offers || []).length - visibleOffers.length;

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
              if (o.is_selected) {
                statusBadge = `<span class="badge badge-winner">Seçilen Teklif</span>`;
              } else if (o.is_cheapest_winner) {
                statusBadge = `<span class="badge badge-winner">En Uygun</span>`;
              } else if (o.status === "Birim uyarısı") {
                statusBadge = `<span class="badge badge-warning">Birim Uyarısı</span>`;
              } else if (o.is_manual) {
                statusBadge = `<span class="badge badge-manual">Tedarikçi RFQ</span>`;
              } else {
                statusBadge = `<span class="badge badge-verified">Web Referans</span>`;
              }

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
              Henüz teklif girilmedi — <strong>Teklif Bekleniyor</strong>.
              <button type="button" class="btn btn-quick-rfq" style="margin-left:10px" data-item-id="${escapeHtml(
                item.item_id
              )}">+ İlk Tedarikçi Teklifini Gir</button>
            </td>
          </tr>`;

      const hiddenFoot =
        hiddenUnverifiedCount > 0
          ? `<div class="unverified-footnote">Opsiyonel web referans kontrolünde ${hiddenUnverifiedCount} kaynakta uygun eşleşme/erişim bulunamadı (kalem gürültüsünü önlemek için gizlendi).</div>`
          : "";

      card.innerHTML = `
        <div class="item-card-header">
          <div class="item-title-block">
            <div class="item-title-row">
              <h3>${item.row_index}. ${escapeHtml(item.raw_name)}</h3>
              ${rfqStateBadge(ic.rfq_state)}
            </div>
            <span class="muted">${escapeHtml(item.brand_spec || "Genel özellik")} • Talep: <strong>${escapeHtml(
              item.quantity
            )} ${escapeHtml(item.unit)}</strong>${item.notes ? " • " + escapeHtml(item.notes) : ""}</span>
          </div>
          <div class="item-header-right">
            ${winnerSummary}
            <button type="button" class="btn btn-outline btn-sm btn-open-rfq" data-item-id="${escapeHtml(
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
        ${hiddenFoot}
      `;

      card.querySelectorAll(".btn-open-rfq, .btn-quick-rfq").forEach((btn) => {
        btn.addEventListener("click", () => {
          openRfqModal({ itemId: btn.dataset.itemId });
        });
      });

      card.querySelectorAll(".btn-edit-rfq").forEach((btn) => {
        btn.addEventListener("click", () => {
          const offer = visibleOffers.find((x) => x.offer_id === btn.dataset.offerId);
          if (offer) openRfqModal({ itemId: item.item_id, offer });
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
    el("jobMeta").textContent = `İş: ${job.job_id} • ${job.filename_masked} • ${job.status}`;
    updateStepper(job.status);
    renderWarnings(job.warnings);

    const previewSec = el("previewSection");
    const tbody = el("previewBody");
    previewSec.classList.remove("hidden");
    tbody.innerHTML = "";
    (job.items || []).forEach((ic, i) => {
      tbody.appendChild(createPreviewRow(ic.item, i + 1));
    });

    renderResults(job);
    refreshRecentJobs();

    if (!el("rfqGeneratorBox").classList.contains("hidden")) {
      loadRfqText();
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
        `${data.kpis.total_items} kalem okundu. RFQ talep listesi üretebilir veya teklif girebilirsiniz.`,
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
    if (sup) p.set("supplier", sup);
    if (loc) p.set("delivery_location", loc);
    if (ddl) p.set("deadline", ddl);
    if (note) p.set("note", note);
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

  async function runCompare() {
    if (!currentJob) return;
    const btn = el("compareBtn");
    btn.disabled = true;
    btn.textContent = "Referans Fiyatlar Aranıyor...";
    try {
      await saveItems(true);
      const selectedSources = Array.from(
        document.querySelectorAll(".source-checkbox:checked:not(:disabled)")
      ).map((cb) => cb.value);

      const res = await fetch(`/api/jobs/${currentJob.job_id}/compare`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ sources: selectedSources, use_cache: true }),
      });
      const data = await res.json();
      if (!res.ok) {
        showToast(data.detail || "Referans fiyat kontrolü başarısız.", "error");
        return;
      }
      renderJob(data);
      showToast("Opsiyonel referans fiyat kontrolü tamamlandı.", "info");
    } catch (e) {
      showToast("Referans fiyat kontrolünde hata oluştu.", "error");
    } finally {
      btn.disabled = false;
      btn.textContent = "Referans Fiyatları Çek";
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

  function openRfqModal({ itemId = null, offer = null, keepSupplier = "" } = {}) {
    if (!currentJob || !currentJob.items || !currentJob.items.length) return;
    editingOfferId = offer ? offer.offer_id : null;

    const sel = el("rfqItemSelect");
    sel.innerHTML = currentJob.items
      .map(
        (ic) =>
          `<option value="${escapeHtml(ic.item.item_id)}" data-name="${escapeHtml(
            ic.item.raw_name
          )}" data-unit="${escapeHtml(ic.item.unit)}">${ic.item.row_index}. ${escapeHtml(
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

    if (offer) {
      el("rfqModalTitle").textContent = "Tedarikçi Teklifini Düzenle";
      el("rfqSubmitBtn").textContent = "Güncelle";
      el("rfqNextWrap").classList.add("hidden");
      el("rfqSupplier").value = offer.supplier_name || offer.source_name || "";
      el("rfqPrice").value = offer.raw_price ?? "";
      el("rfqCurrency").value = offer.currency || "TRY";
      el("rfqFxRate").value = offer.fx_rate ?? 1;
      el("rfqUnit").value = offer.offer_unit || u;
      el("rfqPackSize").value = offer.pack_size ?? 1;
      el("rfqShippingType").value = offer.shipping_type || "dahil";
      el("rfqShippingCost").value = offer.shipping_cost ?? 0;
      el("rfqPaymentTerms").value = offer.payment_terms || "";
      el("rfqDeliveryTime").value = offer.delivery_time || "";
      el("rfqValidUntil").value = offer.valid_until || "";
      el("rfqUrl").value = offer.source_url || "";
      el("rfqNotes").value = offer.notes || "";
    } else {
      el("rfqModalTitle").textContent = "Tedarikçi Teklifi Gir (RFQ)";
      el("rfqSubmitBtn").textContent = "Teklifi Kaydet";
      el("rfqNextWrap").classList.remove("hidden");
      el("rfqSupplier").value = keepSupplier || "";
      el("rfqPrice").value = "";
      el("rfqCurrency").value = "TRY";
      el("rfqFxRate").value = "1";
      el("rfqUnit").value = [
        "adet",
        "kg",
        "ton",
        "m2",
        "paket",
        "torba",
        "kutu",
        "kova",
        "rulo",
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
        openRfqModal({
          itemId: data.items[idx + 1].item.item_id,
          keepSupplier: supplier,
        });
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
    tbody.appendChild(
      createPreviewRow({ raw_name: "", quantity: 1, unit: "adet" }, tbody.children.length + 1)
    );
  });
  el("saveItemsBtn").addEventListener("click", () => saveItems(false));
  el("compareBtn").addEventListener("click", runCompare);
  el("exportXlsxBtn").addEventListener("click", () => exportFile("xlsx"));
  el("exportCsvBtn").addEventListener("click", () => exportFile("csv"));

  el("toggleRfqGenBtn").addEventListener("click", async () => {
    const box = el("rfqGeneratorBox");
    box.classList.toggle("hidden");
    if (!box.classList.contains("hidden")) {
      await saveItems(true);
      await loadRfqText();
    }
  });
  el("refreshRfqTextBtn").addEventListener("click", async () => {
    await saveItems(true);
    await loadRfqText();
  });
  el("copyRfqTextBtn").addEventListener("click", async () => {
    const txt = el("rfqGenOutput").value;
    if (!txt) return;
    try {
      await navigator.clipboard.writeText(txt);
      showToast("RFQ talep metni panoya kopyalandı.", "success");
    } catch (e) {
      el("rfqGenOutput").select();
      document.execCommand("copy");
      showToast("RFQ talep metni kopyalandı.", "success");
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

  el("topAddQuoteBtn").addEventListener("click", () => openRfqModal());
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

  refreshRecentJobs();
})();
