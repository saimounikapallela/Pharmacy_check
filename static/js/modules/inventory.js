/**
 * Inventory, batch queues, stock-in, stock-out, barcode hub and expiry views.
 *
 * Every view follows the same shape: fetch data, render pre-escaped markup with
 * `renderRows`/`setPanelContent`, then bind the row buttons. Markup builders are
 * split into small helpers so no function grows past a screen.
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
  renderRows,
  setPanelContent,
  statusBadge,
} from "./dom.js";
import { showDispensingAlert, showToast } from "./alerts.js";

const API = window.PharmacyAPI;
const Scanner = window.PharmacyScanner;

/**
 * Read the Chart.js renderer lazily so a failed bundle cannot break this module.
 * @returns {typeof window.PharmacyCharts}
 */
const charts = () => window.PharmacyCharts;

/* ---------- Shared catalogue cache ---------- */

/**
 * Load the medicine catalogue used by the stock-in / stock-out dropdowns.
 * @param {boolean} [force] Skip the 20-second cache.
 * @returns {Promise<Array<Record<string, any>>>} Inventory items for this facility.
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

/**
 * Drop the cached catalogue after any successful write.
 * @returns {void}
 */
export function invalidateCatalogue() {
  state.catalogue = null;
}

/* ---------- Inventory table ---------- */

/**
 * Build the batch chips shown under one medicine name.
 * @param {Array<Record<string, any>>} batches
 * @returns {string} Escaped markup, or an empty string.
 */
function batchChipsHtml(batches) {
  return (batches || [])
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
}

/**
 * Build the medicine name, generic name, barcode and batch chips cell.
 * @param {Record<string, any>} item
 * @returns {string}
 */
function inventoryNameCell(item) {
  const chips = batchChipsHtml(item.batches);
  return `
            <td>
              <span class="cell-title">${escapeHtml(item.name)}</span>
              <div class="cell-sub">${escapeHtml(item.generic_name || "—")} · ${escapeHtml(
                item.category
              )} · <code>${escapeHtml(item.barcode)}</code></div>
              <div class="batch-chips">${chips || `<span class="cell-sub">No active batches</span>`}</div>
            </td>
            <td>${escapeHtml(item.category)}</td>
            <td>${money(item.unit_rate)}</td>`;
}

/**
 * Build the stock meter cell for one inventory row.
 * @param {Record<string, any>} item
 * @returns {string}
 */
function inventoryStockCell(item) {
  const meterMax = Math.max(1, item.min_stock_level * 2);
  const pct = Math.min(100, Math.round((item.usable_units / meterMax) * 100));
  const meterClass =
    item.usable_units === 0
      ? "is-out"
      : item.usable_units <= item.min_stock_level
        ? "is-low"
        : "";
  const caption =
    item.expired_units > 0
      ? `${integer(item.expired_units)} expired units`
      : `${pct}% of 2× minimum level`;
  return `
            <td>
              <div class="stock-cell">
                <div class="stock-line"><strong>${integer(item.usable_units)}</strong><span>u · min ${integer(
                  item.min_stock_level
                )}</span></div>
                <div class="stock-meter ${meterClass}"><span style="width:${pct}%"></span></div>
                <span class="meter-caption">${caption}</span>
              </div>
            </td>`;
}

/**
 * Build the earliest-expiry ring cell for one inventory row.
 * @param {Record<string, any>} item
 * @returns {string}
 */
function inventoryExpiryCell(item) {
  const days = item.earliest_days_to_expiry;
  const ringStatus =
    item.overall_status === "expired"
      ? "expired"
      : days <= 30
        ? "critical"
        : days <= 90
          ? "warning"
          : "safe";
  return `
            <td>
              <div class="expiry-cell">
                ${daysRing(days, ringStatus)}
                <div>
                  <span class="expiry-date">${item.earliest_expiry ? fmtDate(item.earliest_expiry) : "No batch"}</span>
                  <span class="expiry-note">${coverLabel(days)}</span>
                </div>
              </div>
            </td>
            <td>${statusBadge(item.overall_status)}</td>`;
}

/**
 * Build the action cell for one inventory row.
 * @param {Record<string, any>} item
 * @returns {string}
 */
function inventoryActionsCell(item) {
  return `
            <td class="align-right">
              <div class="row-actions">
                <button class="btn btn-outline btn-sm" data-goto-in="${escapeHtml(item.barcode)}">Stock in</button>
                <button class="btn btn-dark btn-sm" data-goto-out="${escapeHtml(item.barcode)}">Dispense</button>
              </div>
            </td>`;
}

/**
 * Build one inventory table row.
 * @param {Record<string, any>} item
 * @returns {string} Pre-escaped markup.
 */
function inventoryRowHtml(item) {
  return `
          <tr>${inventoryNameCell(item)}${inventoryStockCell(item)}${inventoryExpiryCell(item)}${inventoryActionsCell(item)}
          </tr>`;
}

/**
 * Write the inventory KPI chips above the table.
 * @param {Record<string, any>} data Inventory response.
 * @returns {void}
 */
function renderInventoryStats(data) {
  const usableUnits = data.items.reduce((sum, item) => sum + item.usable_units, 0);
  const lowStock = data.items.filter((item) => item.usable_units <= item.min_stock_level).length;
  const batchLines = data.items.reduce((sum, item) => sum + item.batches.length, 0);
  const total = Number(data.total ?? data.count);
  $("inventory-count").textContent =
    total > data.count ? `${data.count} of ${total} medicines` : `${data.count} medicines`;
  $("inv-stat-units").textContent = integer(usableUnits);
  $("inv-stat-low").textContent = integer(lowStock);
  $("inv-stat-batches").textContent = integer(batchLines);
}

/**
 * Bind the stock-in / dispense buttons inside the inventory table.
 * @param {HTMLElement} tbody
 * @returns {void}
 */
function bindInventoryRowActions(tbody) {
  tbody.querySelectorAll("[data-goto-in]").forEach((button) =>
    button.addEventListener("click", () =>
      nav.switchView("stock-in", { barcode: button.dataset.gotoIn })
    )
  );
  tbody.querySelectorAll("[data-goto-out]").forEach((button) =>
    button.addEventListener("click", () =>
      nav.switchView("stock-out", { barcode: button.dataset.gotoOut })
    )
  );
}

/**
 * Render the inventory table for the active facility and filters.
 * @returns {Promise<void>}
 */
export async function loadInventory() {
  const search = $("inventory-search").value;
  const status = $("inventory-filter").value;
  const data = await API.getInventory(state.facilityId, search, status);

  renderInventoryStats(data);
  const tbody = $("inventory-tbody");
  if (!data.items.length) {
    renderRows(
      tbody,
      `<tr><td colspan="7" class="table-empty">No medicines match this filter at the selected facility.</td></tr>`
    );
    return;
  }

  renderRows(tbody, data.items.map(inventoryRowHtml).join(""));
  bindInventoryRowActions(tbody);
}

/* ---------- Batch tables ---------- */

/**
 * Build the batch rows (or the empty placeholder) for a lookup result.
 * @param {Record<string, any>} inventory
 * @returns {string}
 */
function batchRowsHtml(inventory) {
  if (!inventory.batches.length) {
    return `<tr><td colspan="5" class="table-empty">No active batches at this facility.</td></tr>`;
  }
  return inventory.batches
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
    .join("");
}

/**
 * Build the medicine header shown above a batch table.
 * @param {Record<string, any>} inventory
 * @returns {string}
 */
function batchPanelHeadHtml(inventory) {
  const expired =
    inventory.expired_units > 0
      ? `<span>${integer(inventory.expired_units)} expired</span>`
      : "";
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
          ${expired}
          <span>${money(inventory.medicine.unit_rate)} / unit</span>
        </div>
      </div>`;
}

/**
 * Batch table markup for a barcode lookup result.
 * @param {Record<string, any> | null | undefined} inventory
 * @returns {string} Pre-escaped markup.
 */
export function renderBatchListHtml(inventory) {
  if (!inventory || !inventory.found) {
    return `<div class="alert-line alert-info">New barcode — details will be registered when you save the stock-in.</div>`;
  }
  return `${batchPanelHeadHtml(inventory)}
      <div class="table-wrap">
        <table class="data-table" style="min-width:520px;">
          <thead><tr><th>Batch</th><th>Qty</th><th>Expiry</th><th>Countdown</th><th>Status</th></tr></thead>
          <tbody>${batchRowsHtml(inventory)}</tbody>
        </table>
      </div>`;
}

/* ---------- Stock in ---------- */

/**
 * Fill the stock-in form from a barcode lookup result.
 * @param {Record<string, any>} result Lookup payload.
 * @returns {void}
 */
function fillStockInForm(result) {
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
    return;
  }
  if (result.parsed?.name) $("in-name").value = result.parsed.name;
  if (result.parsed?.rate) $("in-rate").value = result.parsed.rate;
  if (result.parsed?.expiry_date) $("in-expiry").value = result.parsed.expiry_date;
  banner.innerHTML = `New barcode <code>${escapeHtml(
    result.barcode
  )}</code> — enter medicine details and units received.`;
}

/**
 * Prepare the stock-in view and optionally prefill a barcode.
 * @param {string} [prefillBarcode]
 * @returns {Promise<void>}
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
 * Look up a barcode for the stock-in form and show its batches.
 * @param {string} rawCode Barcode or QR payload.
 * @returns {Promise<void>}
 */
export async function handleStockInLookup(rawCode) {
  if (!rawCode) return;
  try {
    const result = await API.lookupBarcode(rawCode, state.facilityId);
    fillStockInForm(result);
    setPanelContent("in-result-panel", renderBatchListHtml(result));
    $("in-units").focus();
  } catch (error) {
    console.error(error);
    showToast(error.message, "error");
  }
}

/* ---------- Stock out ---------- */

/**
 * Build the expiry-warning lines for a stock preview.
 * @param {Array<Record<string, any>>} [warnings]
 * @returns {string}
 */
function warningLinesHtml(warnings = []) {
  return warnings
    .map(
      (warning) =>
        `<div class="alert-line alert-${escapeHtml(warning.level)}">${escapeHtml(warning.message)}</div>`
    )
    .join("");
}

/**
 * Build the partner availability summary line for a sale preview.
 * @param {Record<string, any>} inventory
 * @returns {string}
 */
function partnerSummaryHtml(inventory) {
  const partners = inventory.partner_availability || [];
  if (!partners.length) return "";
  const names = partners
    .map(
      (partner) =>
        `${escapeHtml(partner.facility_name)} (${integer(partner.usable_units)}u, ${partner.distance_km} km)`
    )
    .join(" · ");
  return `<div class="alert-line alert-info">Partner stock: ${names}</div>`;
}

/**
 * Render the pre-dispensing stock preview.
 * @param {Record<string, any>} inventory
 * @returns {void}
 */
function renderSalePreview(inventory) {
  const preview = $("out-preview");
  preview.classList.remove("hidden");
  const expired =
    inventory.expired_units > 0
      ? `<span>${integer(inventory.expired_units)} expired</span>`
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
          ${expired}
        </div>
      </div>
      ${warningLinesHtml(inventory.expiry_warnings)}
      ${partnerSummaryHtml(inventory)}`;
}

/**
 * Prepare the stock-out view and optionally prefill a barcode.
 * @param {string} [prefillBarcode]
 * @returns {Promise<void>}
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
 * Show the "not in the catalogue" state for the stock-out view.
 * @param {string} rawCode
 * @returns {void}
 */
function renderUnknownDispenseCode(rawCode) {
  showDispensingAlert(null);
  $("out-preview").innerHTML = `<div class="alert-line alert-danger">Barcode <code>${escapeHtml(
    rawCode
  )}</code> is not in the medicine catalogue.</div>`;
  setPanelContent(
    "out-receipt-panel",
    `<div class="alert-line alert-info">Register this medicine in Stock In before dispensing.</div>`
  );
}

/**
 * Look up a barcode for the stock-out form and show the FEFO queue.
 * @param {string} rawCode Barcode or QR payload.
 * @returns {Promise<void>}
 */
export async function handleStockOutLookup(rawCode) {
  if (!rawCode) return;
  try {
    const inventory = await API.lookupBarcode(rawCode, state.facilityId);
    $("out-preview").classList.remove("hidden");
    if (!inventory.found) {
      renderUnknownDispenseCode(rawCode);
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
 * Build the partner shop rows for the hub result panel.
 * @param {Record<string, any>} inventory
 * @returns {string}
 */
function partnerShopRowsHtml(inventory) {
  const partners = inventory.partner_availability || [];
  if (!partners.length) {
    return `<p class="muted">No partner facility currently holds valid stock.</p>`;
  }
  return partners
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
    .join("");
}

/**
 * Build the hub result markup for a registered medicine.
 * @param {Record<string, any>} inventory
 * @returns {string}
 */
function hubResultHtml(inventory) {
  return `<div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap;margin-bottom:12px;">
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
        ${warningLinesHtml(inventory.expiry_warnings)}
        ${renderBatchListHtml(inventory)}
        <div class="section-label" style="margin:16px 0 8px;"><h2 style="font-size:0.9rem;">Partner availability</h2><span class="section-line"></span></div>
        <div class="shop-list">${partnerShopRowsHtml(inventory)}</div>`;
}

/**
 * Bind the stock-in / dispense buttons inside the hub result panel.
 * @param {string} barcode
 * @returns {void}
 */
function bindHubActions(barcode) {
  $("btn-hub-in")?.addEventListener("click", () => nav.switchView("stock-in", { barcode }));
  $("btn-hub-out")?.addEventListener("click", () => nav.switchView("stock-out", { barcode }));
}

/**
 * Show an unregistered barcode in the hub panel.
 * @param {string} barcode
 * @param {string} rawCode Code the operator scanned.
 * @returns {void}
 */
function renderUnknownHubCode(barcode, rawCode) {
  showDispensingAlert(null);
  setPanelContent(
    "hub-scan-result",
    `<div class="alert-line alert-warning">Barcode <code>${escapeHtml(
      barcode
    )}</code> is not registered yet.</div>
           <div style="margin-top:12px;"><button class="btn btn-primary btn-sm" id="btn-hub-register">Register via Stock In</button></div>`
  );
  $("btn-hub-register")?.addEventListener("click", () =>
    nav.switchView("stock-in", { barcode: rawCode })
  );
}

/**
 * Prepare the barcode scanner hub.
 * @param {string} [prefillBarcode]
 * @returns {Promise<void>}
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
 * @param {string} rawCode Barcode or QR payload.
 * @returns {Promise<void>}
 */
export async function handleHubScan(rawCode) {
  if (!rawCode) return;
  try {
    const inventory = await API.lookupBarcode(rawCode, state.facilityId);
    if (!inventory.found) {
      renderUnknownHubCode(inventory.barcode, rawCode);
      return;
    }
    showDispensingAlert(inventory.stock_alert);
    setPanelContent("hub-scan-result", hubResultHtml(inventory));
    bindHubActions(inventory.barcode);
  } catch (error) {
    console.error(error);
    showToast(error.message, "error");
  }
}

/* ---------- Expiry ---------- */

/**
 * Build one expiry table row.
 * @param {Record<string, any>} item
 * @returns {string}
 */
function expiryRowHtml(item) {
  const action =
    item.expiry_status !== "expired"
      ? `<button class="btn btn-dark btn-sm" data-exp-sell="${escapeHtml(item.barcode)}">FEFO dispense</button>`
      : `<button class="btn btn-outline btn-sm" data-exp-restock="${escapeHtml(item.barcode)}">Restock</button>`;
  return `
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
        <td class="align-right">${action}</td>
      </tr>`;
}

/**
 * Bind the FEFO dispense and restock buttons in the expiry table.
 * @param {HTMLElement} tbody
 * @returns {void}
 */
function bindExpiryRowActions(tbody) {
  tbody.querySelectorAll("[data-exp-sell]").forEach((button) =>
    button.addEventListener("click", () =>
      nav.switchView("stock-out", { barcode: button.dataset.expSell })
    )
  );
  tbody.querySelectorAll("[data-exp-restock]").forEach((button) =>
    button.addEventListener("click", () =>
      nav.switchView("stock-in", { barcode: button.dataset.expRestock })
    )
  );
}

/** Render the expiry table from the cached batch list and status filter. */
function renderExpiryTable() {
  const filter = $("expiry-status-filter").value;
  const rows = state.expiryCache.filter(
    (item) => filter === "all" || item.expiry_status === filter
  );
  const tbody = $("expiry-tbody");
  $("expiry-count").textContent = `${rows.length} batches`;

  if (!rows.length) {
    renderRows(
      tbody,
      `<tr><td colspan="8" class="table-empty">No batches match this expiry filter.</td></tr>`
    );
    return;
  }

  renderRows(tbody, rows.map(expiryRowHtml).join(""));
  bindExpiryRowActions(tbody);
}

/**
 * Sum expiry units and value for the KPI cards.
 * @param {Array<Record<string, any>>} items
 * @returns {{ expired: number, critical: number, warning: number, value: number }}
 */
function expiryTotals(items) {
  const totals = { expired: 0, critical: 0, warning: 0, value: 0 };
  items.forEach((item) => {
    totals.value += item.value_at_risk;
    if (item.expiry_status === "expired") totals.expired += item.quantity;
    else if (item.expiry_status === "critical") totals.critical += item.quantity;
    else if (item.expiry_status === "warning") totals.warning += item.quantity;
  });
  return totals;
}

/**
 * Bucket non-expired inventory units for the expiry horizon chart.
 * @param {Array<Record<string, any>>} items
 * @returns {number[]} Five bucket totals.
 */
function expiryBuckets(items) {
  const buckets = [0, 0, 0, 0, 0];
  items.forEach((medicine) => {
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
  return buckets;
}

/**
 * Load the expiry KPIs, horizon chart and table.
 * @returns {Promise<void>}
 */
export async function loadExpiryPage() {
  const [expiryData, inventoryData] = await Promise.all([
    API.getExpiryIntelligence(state.facilityId),
    API.getInventory(state.facilityId, "", "all"),
  ]);
  state.expiryCache = expiryData.items || [];

  const totals = expiryTotals(state.expiryCache);
  animateValue($("exp-kpi-expired"), totals.expired);
  animateValue($("exp-kpi-critical"), totals.critical);
  animateValue($("exp-kpi-warning"), totals.warning);
  animateValue($("exp-kpi-value"), totals.value, money);

  charts()?.renderExpiryHorizon(
    ["0–30 days", "31–60 days", "61–90 days", "91–180 days", "180+ days"],
    expiryBuckets(inventoryData.items || [])
  );

  renderExpiryTable();
}

/* ---------- Stock-in events ---------- */

/**
 * Render the receipt panel after a successful stock-in.
 * @param {Record<string, any>} result Stock-in response.
 * @returns {void}
 */
function renderStockInReceipt(result) {
  setPanelContent(
    "in-result-panel",
    `<div class="alert-line alert-safe">${escapeHtml(result.message)}</div>${renderBatchListHtml(
      result.inventory
    )}`
  );
}

/**
 * Submit the stock-in form, refresh data and report the result.
 * @param {SubmitEvent} event
 * @param {HTMLInputElement} barcodeInput
 * @returns {Promise<void>}
 */
async function submitStockIn(event, barcodeInput) {
  event.preventDefault();
  const submit = event.submitter;
  if (submit) submit.disabled = true;
  try {
    const result = await API.stockIn({
      facility_id: state.facilityId,
      barcode: barcodeInput.value.trim(),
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
    renderStockInReceipt(result);
  } catch (error) {
    console.error(error);
    showToast(error.message, "error");
  } finally {
    if (submit) submit.disabled = false;
  }
}

/**
 * Reset the stock-in form back to its empty state.
 * @param {HTMLInputElement} barcodeInput
 * @returns {void}
 */
function resetStockInForm(barcodeInput) {
  // The barcode field and catalogue select sit outside the form element.
  barcodeInput.value = "";
  $("in-med-select").value = "";
  $("in-lookup-info").classList.add("hidden");
  setPanelContent(
    "in-result-panel",
    `<div class="empty-state"><svg class="icon"><use href="#i-box"></use></svg><p>Scan or select a medicine to inspect current batches, or save a stock-in to see the refreshed queue.</p></div>`
  );
}

/** Bind the stock-in form, camera button and lookup controls. */
function initStockInEvents() {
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
  $("btn-reset-in-form").addEventListener("click", () => resetStockInForm(barcodeIn));
  $("form-stock-in").addEventListener("submit", (event) => submitStockIn(event, barcodeIn));
}

/* ---------- Stock-out events ---------- */

/**
 * Build the receipt panel markup after a successful dispense.
 * @param {Record<string, any>} result Stock-out response.
 * @returns {string}
 */
function stockOutReceiptHtml(result) {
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
  return `<div class="alert-line alert-safe">${escapeHtml(result.message)}</div>
           ${warnings}${low}
           <div class="panel-kicker" style="margin:12px 0 6px;">FEFO batches deducted</div>
           <div class="evidence-grid">${batches}</div>
           <div class="panel-kicker" style="margin:14px 0 6px;">Remaining batch queue</div>
           ${renderBatchListHtml(result.inventory)}`;
}

/**
 * Submit the stock-out form, refresh data and report the result.
 * @param {SubmitEvent} event
 * @param {HTMLInputElement} barcodeInput
 * @returns {Promise<void>}
 */
async function submitStockOut(event, barcodeInput) {
  event.preventDefault();
  const submit = event.submitter;
  if (submit) submit.disabled = true;
  try {
    const result = await API.stockOut({
      facility_id: state.facilityId,
      barcode: barcodeInput.value.trim(),
      units: Number($("out-units").value),
      notes: $("out-notes").value.trim() || "Customer dispensing",
    });
    showToast(result.message, "success");
    (result.expiry_warnings || []).forEach((warning) => showToast(warning, "warn"));
    if (result.low_stock_alert) showToast(result.low_stock_alert, "warn");
    showDispensingAlert(result.stock_alert);

    await nav.loadFacilities();
    await loadStockOutPage();
    renderSalePreview(result.inventory);
    setPanelContent("out-receipt-panel", stockOutReceiptHtml(result));
  } catch (error) {
    console.error(error);
    showToast(error.message, "error");
  } finally {
    if (submit) submit.disabled = false;
  }
}

/** Bind the dispensing form, camera button and lookup controls. */
function initStockOutEvents() {
  const barcodeOut = $("out-barcode");
  Scanner.bindBarcodeInput(barcodeOut, handleStockOutLookup);
  $("btn-lookup-out").addEventListener("click", () =>
    handleStockOutLookup(barcodeOut.value.trim())
  );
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
  $("form-stock-out").addEventListener("submit", (event) => submitStockOut(event, barcodeOut));
}

/* ---------- Scanner events ---------- */

/** Bind the scanner hub lookup and camera controls. */
function initScannerEvents() {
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

/* ---------- View events ---------- */

/**
 * Bind every control that belongs to the inventory and dispensing views.
 * @returns {void}
 */
export function initInventoryEvents() {
  const debouncedInventory = debounce(() => loadInventory(), 200);
  $("inventory-search").addEventListener("input", debouncedInventory);
  $("inventory-filter").addEventListener("change", () => loadInventory());
  $("expiry-status-filter").addEventListener("change", renderExpiryTable);
  initStockInEvents();
  initStockOutEvents();
  initScannerEvents();
}
