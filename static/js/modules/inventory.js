/**
 * Inventory, batch queues, stock-in, stock-out, barcode hub and expiry views.
 */

import { state, nav } from "./state.js";
import {
  $,
  animateValue,
  buildOptions,
  coverLabel,
  daysRing,
  debounce,
  escapeHtml,
  fmtDate,
  integer,
  money,
  setPanelContent,
  statusBadge,
} from "./dom.js";
import { showDispensingAlert, showToast } from "./alerts.js";

const API = window.PharmacyAPI;
const Scanner = window.PharmacyScanner;

/**
 * Charts load as a classic script; read it lazily so a failed bundle cannot
 * break this module at import time.
 * @returns {typeof window.PharmacyCharts}
 */
const charts = () => window.PharmacyCharts;

/* ---------- Shared catalogue cache ---------- */

/**
 * Load the medicine catalogue used by the stock-in / stock-out dropdowns.
 * @param {boolean} [force]
 * @returns {Promise<Array<Record<string, any>>>}
 */
export async function loadCatalogItems(force = false) {
  const now = Date.now();
  if (!force && state.catalogue && now - state.catalogue.ts < 20000) {
    return state.catalogue.items;
  }
  const inventory = await API.getInventory(state.facilityId, "", "all");
  state.catalogue = { ts: now, items: inventory.items || [] };
  return state.catalogue.items;
}

/** Drop the cached catalogue after any successful write. */
export function invalidateCatalogue() {
  state.catalogue = null;
}

/* ---------- Inventory ---------- */

/** Render the inventory table for the active facility and filters. */
export async function loadInventory() {
  const search = $("inventory-search").value;
  const status = $("inventory-filter").value;
  const data = await API.getInventory(state.facilityId, search, status);

  const usableUnits = data.items.reduce((sum, item) => sum + item.usable_units, 0);
  const lowStock = data.items.filter((item) => item.usable_units <= item.min_stock_level).length;
  const batchLines = data.items.reduce((sum, item) => sum + item.batches.length, 0);
  const total = Number(data.total ?? data.count);
  $("inventory-count").textContent =
    total > data.count ? `${data.count} of ${total} medicines` : `${data.count} medicines`;
  $("inv-stat-units").textContent = integer(usableUnits);
  $("inv-stat-low").textContent = integer(lowStock);
  $("inv-stat-batches").textContent = integer(batchLines);

  const tbody = $("inventory-tbody");
  if (!data.items.length) {
    tbody.innerHTML = `<tr><td colspan="7" class="table-empty">No medicines match this filter at the selected facility.</td></tr>`;
    return;
  }

  tbody.innerHTML = data.items
    .map((item) => {
      const meterMax = Math.max(1, item.min_stock_level * 2);
      const pct = Math.min(100, Math.round((item.usable_units / meterMax) * 100));
      const meterClass =
        item.usable_units === 0 ? "is-out" : item.usable_units <= item.min_stock_level ? "is-low" : "";
      const batchChips = item.batches
        .map((batch) => {
          const chipClass =
            batch.expiry_status === "expired"
              ? "chip-expired"
              : batch.expiry_status === "critical"
              ? "chip-critical"
              : "";
          return `<span class="batch-chip ${chipClass}">${escapeHtml(batch.batch_number)}: <strong>${
            batch.quantity
          }u</strong> · ${fmtDate(batch.expiry_date)}</span>`;
        })
        .join("");

      return `
          <tr>
            <td>
              <span class="cell-title">${escapeHtml(item.name)}</span>
              <div class="cell-sub">${escapeHtml(item.generic_name || "—")} · ${escapeHtml(item.category)} · <code>${escapeHtml(
        item.barcode
      )}</code></div>
              <div class="batch-chips">${batchChips || `<span class="cell-sub">No active batches</span>`}</div>
            </td>
            <td>${escapeHtml(item.category)}</td>
            <td>${money(item.unit_rate)}</td>
            <td>
              <div class="stock-cell">
                <div class="stock-line"><strong>${integer(item.usable_units)}</strong><span>u · min ${integer(
        item.min_stock_level
      )}</span></div>
                <div class="stock-meter ${meterClass}"><span style="width:${pct}%"></span></div>
                <span class="meter-caption">${
                  item.expired_units > 0
                    ? `${integer(item.expired_units)} expired units`
                    : `${pct}% of 2× minimum level`
                }</span>
              </div>
            </td>
            <td>
              <div class="expiry-cell">
                ${daysRing(item.earliest_days_to_expiry, item.overall_status === "expired" ? "expired" : item.earliest_days_to_expiry <= 30 ? "critical" : item.earliest_days_to_expiry <= 90 ? "warning" : "safe")}
                <div>
                  <span class="expiry-date">${item.earliest_expiry ? fmtDate(item.earliest_expiry) : "No batch"}</span>
                  <span class="expiry-note">${coverLabel(item.earliest_days_to_expiry)}</span>
                </div>
              </div>
            </td>
            <td>${statusBadge(item.overall_status)}</td>
            <td class="align-right">
              <div class="row-actions">
                <button class="btn btn-outline btn-sm" data-goto-in="${escapeHtml(item.barcode)}">Stock in</button>
                <button class="btn btn-dark btn-sm" data-goto-out="${escapeHtml(item.barcode)}">Dispense</button>
              </div>
            </td>
          </tr>`;
    })
    .join("");

  tbody.querySelectorAll("[data-goto-in]").forEach((button) =>
    button.addEventListener("click", () => nav.switchView("stock-in", { barcode: button.dataset.gotoIn }))
  );
  tbody.querySelectorAll("[data-goto-out]").forEach((button) =>
    button.addEventListener("click", () => nav.switchView("stock-out", { barcode: button.dataset.gotoOut }))
  );
}

/* ---------- Batch tables ---------- */

/**
 * Batch table markup for a barcode lookup result.
 * @param {Record<string, any> | null | undefined} inventory
 * @returns {string}
 */
export function renderBatchListHtml(inventory) {
  if (!inventory || !inventory.found) {
    return `<div class="alert-line alert-info">New barcode — details will be registered when you save the stock-in.</div>`;
  }
  const rows = inventory.batches.length
    ? inventory.batches
        .map(
          (batch) => `
        <tr>
          <td><span class="cell-title">${escapeHtml(batch.batch_number)}</span></td>
          <td>${integer(batch.quantity)}</td>
          <td>${fmtDate(batch.expiry_date)}</td>
          <td>
            <div class="expiry-cell">
              ${daysRing(batch.days_to_expiry, batch.expiry_status)}
              <span class="expiry-note">${coverLabel(batch.days_to_expiry)}</span>
            </div>
          </td>
          <td>${statusBadge(batch.expiry_status)}</td>
        </tr>`
        )
        .join("")
    : `<tr><td colspan="5" class="table-empty">No active batches at this facility.</td></tr>`;

  return `
      <div class="panel-head" style="margin-bottom:10px;">
        <div>
          <span class="cell-title">${escapeHtml(inventory.medicine.name)}</span>
          <div class="cell-sub">${escapeHtml(inventory.medicine.generic_name || "—")} · <code>${escapeHtml(
    inventory.barcode
  )}</code></div>
        </div>
        <div class="map-totals">
          <span>${integer(inventory.usable_units)} usable</span>
          ${inventory.expired_units > 0 ? `<span>${integer(inventory.expired_units)} expired</span>` : ""}
          <span>${money(inventory.medicine.unit_rate)} / unit</span>
        </div>
      </div>
      <div class="table-wrap">
        <table class="data-table" style="min-width:520px;">
          <thead><tr><th>Batch</th><th>Qty</th><th>Expiry</th><th>Countdown</th><th>Status</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>`;
}

/* ---------- Stock in ---------- */

/**
 * Prepare the stock-in view and optionally prefill a barcode.
 * @param {string} [prefillBarcode]
 */
export async function loadStockInPage(prefillBarcode = "") {
  const items = await loadCatalogItems();
  const select = $("in-med-select");
  buildOptions(select, items, {
    valueOf: (item) => item.barcode,
    labelOf: (item) => `${item.name} · ${item.usable_units}u`,
    placeholder: "— Select a catalogue medicine —",
  });

  const expiryInput = $("in-expiry");
  if (!expiryInput.value) {
    const nextYear = new Date();
    nextYear.setMonth(nextYear.getMonth() + 12);
    expiryInput.value = nextYear.toISOString().slice(0, 10);
  }

  if (prefillBarcode) {
    $("in-barcode").value = prefillBarcode;
    if (select) select.value = prefillBarcode;
    await handleStockInLookup(prefillBarcode);
  }
}

/**
 * Look up a barcode for the stock-in form.
 * @param {string} rawCode
 */
export async function handleStockInLookup(rawCode) {
  if (!rawCode) return;
  try {
    const result = await API.lookupBarcode(rawCode, state.facilityId);
    const banner = $("in-lookup-info");
    banner.classList.remove("hidden");
    if (result.found && result.medicine) {
      $("in-name").value = result.medicine.name;
      $("in-generic").value = result.medicine.generic_name || "";
      $("in-category").value = result.medicine.category;
      $("in-rate").value = result.medicine.unit_rate;
      $("in-min-stock").value = result.medicine.min_stock_level;
      $("in-med-select").value = result.barcode;
      banner.innerHTML = `Recognised <strong>${escapeHtml(
        result.medicine.name
      )}</strong> — current usable stock <strong>${integer(result.usable_units)}</strong> units.`;
    } else {
      if (result.parsed?.name) $("in-name").value = result.parsed.name;
      if (result.parsed?.rate) $("in-rate").value = result.parsed.rate;
      if (result.parsed?.expiry_date) $("in-expiry").value = result.parsed.expiry_date;
      banner.innerHTML = `New barcode <code>${escapeHtml(
        result.barcode
      )}</code> — enter medicine details and units received.`;
    }
    setPanelContent("in-result-panel", renderBatchListHtml(result));
    $("in-units").focus();
  } catch (error) {
    console.error(error);
    showToast(error.message, "error");
  }
}

/* ---------- Stock out ---------- */

/**
 * Prepare the stock-out view and optionally prefill a barcode.
 * @param {string} [prefillBarcode]
 */
export async function loadStockOutPage(prefillBarcode = "") {
  const items = await loadCatalogItems();
  const select = $("out-med-select");
  buildOptions(select, items, {
    valueOf: (item) => item.barcode,
    labelOf: (item) => `${item.name} · ${item.usable_units}u usable`,
    placeholder: "— Select a medicine at this facility —",
  });

  if (prefillBarcode) {
    $("out-barcode").value = prefillBarcode;
    if (select) select.value = prefillBarcode;
    await handleStockOutLookup(prefillBarcode);
  }
}

/**
 * Render the pre-dispensing stock preview.
 * @param {Record<string, any>} inventory
 */
function renderSalePreview(inventory) {
  const preview = $("out-preview");
  preview.classList.remove("hidden");
  const warnings = (inventory.expiry_warnings || [])
    .map(
      (warning) =>
        `<div class="alert-line alert-${escapeHtml(warning.level)}">${escapeHtml(warning.message)}</div>`
    )
    .join("");
  const partners = (inventory.partner_availability || []).length
    ? `<div class="alert-line alert-info">Partner stock: ${inventory.partner_availability
        .map(
          (partner) =>
            `${escapeHtml(partner.facility_name)} (${integer(partner.usable_units)}u, ${partner.distance_km} km)`
        )
        .join(" · ")}</div>`
    : "";
  preview.innerHTML = `
      <div style="display:flex;justify-content:space-between;gap:12px;align-items:flex-start;flex-wrap:wrap;">
        <div>
          <span class="cell-title">${escapeHtml(inventory.medicine.name)}</span>
          <div class="cell-sub">${money(inventory.medicine.unit_rate)} / unit · ${escapeHtml(
    inventory.medicine.category
  )}</div>
        </div>
        <div class="map-totals">
          <span>${integer(inventory.usable_units)} usable</span>
          ${inventory.expired_units > 0 ? `<span>${integer(inventory.expired_units)} expired</span>` : ""}
        </div>
      </div>
      ${warnings}
      ${partners}`;
}

/**
 * Look up a barcode for the stock-out form.
 * @param {string} rawCode
 */
export async function handleStockOutLookup(rawCode) {
  if (!rawCode) return;
  try {
    const inventory = await API.lookupBarcode(rawCode, state.facilityId);
    const preview = $("out-preview");
    preview.classList.remove("hidden");
    if (!inventory.found) {
      showDispensingAlert(null);
      preview.innerHTML = `<div class="alert-line alert-danger">Barcode <code>${escapeHtml(
        rawCode
      )}</code> is not in the medicine catalogue.</div>`;
      setPanelContent(
        "out-receipt-panel",
        `<div class="alert-line alert-info">Register this medicine in Stock In before dispensing.</div>`
      );
      return;
    }
    $("out-med-select").value = inventory.barcode;
    showDispensingAlert(inventory.stock_alert);
    renderSalePreview(inventory);
    setPanelContent(
      "out-receipt-panel",
      `<div class="panel-kicker" style="margin-bottom:8px;">FEFO queue · earliest expiry first</div>${renderBatchListHtml(
        inventory
      )}`
    );
    $("out-units").focus();
  } catch (error) {
    console.error(error);
    showToast(error.message, "error");
  }
}

/* ---------- Scanner hub ---------- */

/**
 * Prepare the barcode scanner hub.
 * @param {string} [prefillBarcode]
 */
export async function loadScannerPage(prefillBarcode = "") {
  const items = await loadCatalogItems();
  const chips = $("hub-db-chips");
  chips.innerHTML = items
    .map(
      (item) =>
        `<button type="button" class="chip-btn" data-hub-code="${escapeHtml(item.barcode)}">${escapeHtml(
          item.name
        )}</button>`
    )
    .join("");

  chips.querySelectorAll("[data-hub-code]").forEach((button) =>
    button.addEventListener("click", () => {
      $("hub-barcode").value = button.dataset.hubCode;
      handleHubScan(button.dataset.hubCode);
    })
  );

  if (prefillBarcode) {
    $("hub-barcode").value = prefillBarcode;
    await handleHubScan(prefillBarcode);
  }
}

/**
 * Show one scanned medicine in the hub result panel.
 * @param {string} rawCode
 */
export async function handleHubScan(rawCode) {
  if (!rawCode) return;
  try {
    const inventory = await API.lookupBarcode(rawCode, state.facilityId);
    if (!inventory.found) {
      showDispensingAlert(null);
      setPanelContent(
        "hub-scan-result",
        `<div class="alert-line alert-warning">Barcode <code>${escapeHtml(
          inventory.barcode
        )}</code> is not registered yet.</div>
           <div style="margin-top:12px;"><button class="btn btn-primary btn-sm" id="btn-hub-register">Register via Stock In</button></div>`
      );
      $("btn-hub-register")?.addEventListener("click", () => nav.switchView("stock-in", { barcode: rawCode }));
      return;
    }

    const warnings = (inventory.expiry_warnings || [])
      .map(
        (warning) =>
          `<div class="alert-line alert-${escapeHtml(warning.level)}">${escapeHtml(warning.message)}</div>`
      )
      .join("");

    const partners = (inventory.partner_availability || []).length
      ? inventory.partner_availability
          .map(
            (partner) => `
            <div class="shop-row">
              <div>
                <strong>${escapeHtml(partner.facility_name)}</strong>
                <div class="shop-meta">${escapeHtml(partner.location || "")} · ${partner.distance_km} km (${partner.transport_hours}h)</div>
              </div>
              <div class="shop-qty">${integer(partner.usable_units)}u<div class="shop-meta">exp ${fmtDate(
              partner.earliest_expiry
            )}</div></div>
            </div>`
          )
          .join("")
      : `<p class="muted">No partner facility currently holds valid stock.</p>`;

    showDispensingAlert(inventory.stock_alert);
    setPanelContent(
      "hub-scan-result",
      `<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;margin-bottom:12px;">
          <div>
            <span class="cell-title" style="font-size:1rem;">${escapeHtml(inventory.medicine.name)}</span>
            <div class="cell-sub">${escapeHtml(inventory.medicine.generic_name || "—")} · ${escapeHtml(
        inventory.medicine.category
      )} · ${money(inventory.medicine.unit_rate)}</div>
          </div>
          <div class="row-actions">
            <button class="btn btn-primary btn-sm" id="btn-hub-in">Stock in</button>
            <button class="btn btn-dark btn-sm" id="btn-hub-out">Dispense</button>
          </div>
        </div>
        ${warnings}
        ${renderBatchListHtml(inventory)}
        <div class="section-label" style="margin:16px 0 8px;"><h2 style="font-size:0.9rem;">Partner availability</h2><span class="section-line"></span></div>
        <div class="shop-list">${partners}</div>`
    );

    $("btn-hub-in")?.addEventListener("click", () =>
      nav.switchView("stock-in", { barcode: inventory.barcode })
    );
    $("btn-hub-out")?.addEventListener("click", () =>
      nav.switchView("stock-out", { barcode: inventory.barcode })
    );
  } catch (error) {
    console.error(error);
    showToast(error.message, "error");
  }
}

/* ---------- Expiry ---------- */

/** Render the expiry table from the cached batch list and status filter. */
function renderExpiryTable() {
  const filter = $("expiry-status-filter").value;
  const rows = state.expiryCache.filter((item) => filter === "all" || item.expiry_status === filter);
  const tbody = $("expiry-tbody");
  $("expiry-count").textContent = `${rows.length} batches`;

  if (!rows.length) {
    tbody.innerHTML = `<tr><td colspan="8" class="table-empty">No batches match this expiry filter.</td></tr>`;
    return;
  }

  tbody.innerHTML = rows
    .map(
      (item) => `
      <tr>
        <td>
          <span class="cell-title">${escapeHtml(item.medicine_name)}</span>
          <div class="cell-sub">Batch ${escapeHtml(item.batch_number)} · <code>${escapeHtml(item.barcode)}</code></div>
        </td>
        <td><strong>${integer(item.quantity)}</strong></td>
        <td>${fmtDate(item.expiry_date)}</td>
        <td>
          <div class="expiry-cell">
            ${daysRing(item.days_to_expiry, item.expiry_status)}
            <span class="expiry-note">${coverLabel(item.days_to_expiry)}</span>
          </div>
        </td>
        <td>${money(item.value_at_risk)}</td>
        <td>${statusBadge(item.expiry_status)}</td>
        <td><span class="small">${escapeHtml(item.recommended_action)}</span></td>
        <td class="align-right">
          ${
            item.expiry_status !== "expired"
              ? `<button class="btn btn-dark btn-sm" data-exp-sell="${escapeHtml(item.barcode)}">FEFO dispense</button>`
              : `<button class="btn btn-outline btn-sm" data-exp-restock="${escapeHtml(item.barcode)}">Restock</button>`
          }
        </td>
      </tr>`
    )
    .join("");

  tbody.querySelectorAll("[data-exp-sell]").forEach((button) =>
    button.addEventListener("click", () => nav.switchView("stock-out", { barcode: button.dataset.expSell }))
  );
  tbody.querySelectorAll("[data-exp-restock]").forEach((button) =>
    button.addEventListener("click", () => nav.switchView("stock-in", { barcode: button.dataset.expRestock }))
  );
}

/** Load expiry KPIs, horizon chart and table. */
export async function loadExpiryPage() {
  const [expiryData, inventoryData] = await Promise.all([
    API.getExpiryIntelligence(state.facilityId),
    API.getInventory(state.facilityId, "", "all"),
  ]);
  state.expiryCache = expiryData.items || [];

  let expired = 0;
  let critical = 0;
  let warning = 0;
  let value = 0;
  state.expiryCache.forEach((item) => {
    value += item.value_at_risk;
    if (item.expiry_status === "expired") expired += item.quantity;
    else if (item.expiry_status === "critical") critical += item.quantity;
    else if (item.expiry_status === "warning") warning += item.quantity;
  });

  animateValue($("exp-kpi-expired"), expired);
  animateValue($("exp-kpi-critical"), critical);
  animateValue($("exp-kpi-warning"), warning);
  animateValue($("exp-kpi-value"), value, money);

  const buckets = [0, 0, 0, 0, 0];
  (inventoryData.items || []).forEach((medicine) => {
    medicine.batches.forEach((batch) => {
      if (batch.expiry_status === "expired") return;
      const days = batch.days_to_expiry;
      if (days <= 30) buckets[0] += batch.quantity;
      else if (days <= 60) buckets[1] += batch.quantity;
      else if (days <= 90) buckets[2] += batch.quantity;
      else if (days <= 180) buckets[3] += batch.quantity;
      else buckets[4] += batch.quantity;
    });
  });
  charts()?.renderExpiryHorizon(
    ["0–30 days", "31–60 days", "61–90 days", "91–180 days", "180+ days"],
    buckets
  );

  renderExpiryTable();
}

/* ---------- View events ---------- */

/** Bind every control that belongs to the inventory and dispensing views. */
export function initInventoryEvents() {
  const debouncedInventory = debounce(() => loadInventory(), 250);
  $("inventory-search").addEventListener("input", debouncedInventory);
  $("inventory-filter").addEventListener("change", () => loadInventory());
  $("expiry-status-filter").addEventListener("change", renderExpiryTable);

  /* Stock in */
  const barcodeIn = $("in-barcode");
  Scanner.bindBarcodeInput(barcodeIn, handleStockInLookup);
  $("btn-lookup-in").addEventListener("click", () => handleStockInLookup(barcodeIn.value.trim()));
  $("in-med-select").addEventListener("change", (event) => {
    if (!event.target.value) return;
    barcodeIn.value = event.target.value;
    handleStockInLookup(event.target.value);
  });
  $("btn-cam-in").addEventListener("click", () =>
    Scanner.toggleCamera(
      "reader-in",
      (code) => {
        barcodeIn.value = code;
        handleStockInLookup(code);
      },
      (message) => showToast(message, "warn")
    )
  );
  $("btn-reset-in-form").addEventListener("click", () => {
    // The barcode field and catalogue select sit outside the form element.
    barcodeIn.value = "";
    $("in-med-select").value = "";
    $("in-lookup-info").classList.add("hidden");
    setPanelContent(
      "in-result-panel",
      `<div class="empty-state"><svg class="icon"><use href="#i-box"></use></svg><p>Scan or select a medicine to inspect current batches, or save a stock-in to see the refreshed queue.</p></div>`
    );
  });
  $("form-stock-in").addEventListener("submit", async (event) => {
    event.preventDefault();
    const submit = event.submitter;
    if (submit) submit.disabled = true;
    try {
      const result = await API.stockIn({
        facility_id: state.facilityId,
        barcode: barcodeIn.value.trim(),
        name: $("in-name").value.trim(),
        generic_name: $("in-generic").value.trim(),
        category: $("in-category").value.trim() || "General",
        rate: Number($("in-rate").value),
        expiry_date: $("in-expiry").value,
        units: Number($("in-units").value),
        batch_number: $("in-batch").value.trim(),
        min_stock_level: Number($("in-min-stock").value || 25),
      });
      showToast(result.message, "success");
      (result.warnings || []).forEach((warning) => showToast(warning, "warn"));
      $("in-units").value = "";
      $("in-batch").value = "";
      await nav.loadFacilities();
      await loadStockInPage();
      setPanelContent(
        "in-result-panel",
        `<div class="alert-line alert-safe">${escapeHtml(result.message)}</div>${renderBatchListHtml(
          result.inventory
        )}`
      );
    } catch (error) {
      console.error(error);
      showToast(error.message, "error");
    } finally {
      if (submit) submit.disabled = false;
    }
  });

  /* Stock out */
  const barcodeOut = $("out-barcode");
  Scanner.bindBarcodeInput(barcodeOut, handleStockOutLookup);
  $("btn-lookup-out").addEventListener("click", () => handleStockOutLookup(barcodeOut.value.trim()));
  $("out-med-select").addEventListener("change", (event) => {
    if (!event.target.value) return;
    barcodeOut.value = event.target.value;
    handleStockOutLookup(event.target.value);
  });
  $("btn-cam-out").addEventListener("click", () =>
    Scanner.toggleCamera(
      "reader-out",
      (code) => {
        barcodeOut.value = code;
        handleStockOutLookup(code);
      },
      (message) => showToast(message, "warn")
    )
  );
  $("form-stock-out").addEventListener("submit", async (event) => {
    event.preventDefault();
    const submit = event.submitter;
    if (submit) submit.disabled = true;
    try {
      const result = await API.stockOut({
        facility_id: state.facilityId,
        barcode: barcodeOut.value.trim(),
        units: Number($("out-units").value),
        notes: $("out-notes").value.trim() || "Customer dispensing",
      });
      showToast(result.message, "success");
      (result.expiry_warnings || []).forEach((warning) => showToast(warning, "warn"));
      if (result.low_stock_alert) showToast(result.low_stock_alert, "warn");
      showDispensingAlert(result.stock_alert);

      const batches = (result.deducted_batches || [])
        .map(
          (batch) =>
            `<div class="evidence-item" style="display:block;">Batch ${escapeHtml(batch.batch_number)}: −${
              batch.deducted
            }u · expiry ${fmtDate(batch.expiry_date)} · ${coverLabel(batch.days_to_expiry)}</div>`
        )
        .join("");
      const warnings = (result.expiry_warnings || [])
        .map((warning) => `<div class="alert-line alert-warning">${escapeHtml(warning)}</div>`)
        .join("");
      const low = result.stock_alert
        ? `<div class="alert-line ${
            result.stock_alert.status === "out_of_stock" ? "alert-danger" : "alert-warning"
          }"><strong>${escapeHtml(result.stock_alert.title)}</strong> — ${escapeHtml(
            result.stock_alert.message
          )}</div>`
        : "";

      await nav.loadFacilities();
      await loadStockOutPage();
      renderSalePreview(result.inventory);
      setPanelContent(
        "out-receipt-panel",
        `<div class="alert-line alert-safe">${escapeHtml(result.message)}</div>
           ${warnings}${low}
           <div class="panel-kicker" style="margin:12px 0 6px;">FEFO batches deducted</div>
           <div class="evidence-grid">${batches}</div>
           <div class="panel-kicker" style="margin:14px 0 6px;">Remaining batch queue</div>
           ${renderBatchListHtml(result.inventory)}`
      );
    } catch (error) {
      console.error(error);
      showToast(error.message, "error");
    } finally {
      if (submit) submit.disabled = false;
    }
  });

  /* Scanner hub */
  const barcodeHub = $("hub-barcode");
  Scanner.bindBarcodeInput(barcodeHub, handleHubScan);
  $("btn-hub-lookup").addEventListener("click", () => handleHubScan(barcodeHub.value.trim()));
  $("btn-cam-hub").addEventListener("click", () =>
    Scanner.toggleCamera(
      "reader-hub",
      (code) => {
        barcodeHub.value = code;
        handleHubScan(code);
      },
      (message) => showToast(message, "warn")
    )
  );
}
