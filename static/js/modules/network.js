/**
 * Network availability, the SVG facility map and redistribution transfers.
 *
 * The map is drawn in three steps: project nodes to x/y coordinates, collapse
 * per-medicine flows into one route per facility pair, then build the markup.
 */

import { state } from "./state.js";
import {
  $,
  buildOptions,
  coverLabel,
  debounce,
  escapeHtml,
  fmtDate,
  integer,
  money,
} from "./dom.js";
import { showToast } from "./alerts.js";
import { loadFacilities } from "./facilities.js";
import { loadDashboard } from "./intelligence.js";
import { loadCatalogItems } from "./inventory.js";

const API = window.PharmacyAPI;

/**
 * Execute a transfer from any button, then refresh the network views.
 * @param {Record<string, any>} payload Redistribution request body.
 * @param {HTMLButtonElement} [button] Button to disable while the request runs.
 * @returns {Promise<void>}
 */
async function executeTransfer(payload, button) {
  if (button) button.disabled = true;
  try {
    const result = await API.executeRedistribution(payload);
    showToast(result.message, "success");
    if (result.warning) showToast(result.warning, "warn");
    await loadFacilities();
    await loadNetworkPage();
  } catch (error) {
    console.error(error);
    showToast(error.message, "error");
  } finally {
    if (button) button.disabled = false;
  }
}

/**
 * Fill the manual transfer selects from the facility list and catalogue.
 * @param {Array<Record<string, any>>} catalogue Inventory items.
 * @returns {void}
 */
function buildTransferSelectors(catalogue) {
  const facilityOptions = state.facilities.map((facility) => ({
    id: facility.id,
    name: facility.name,
  }));
  buildOptions($("tr-from"), facilityOptions, {
    valueOf: (facility) => facility.id,
    labelOf: (facility) => facility.name,
  });
  buildOptions($("tr-to"), facilityOptions, {
    valueOf: (facility) => facility.id,
    labelOf: (facility) => facility.name,
  });
  if (state.facilities.length >= 2) {
    const donor =
      state.facilities.find((facility) => facility.id !== state.facilityId) ||
      state.facilities[0];
    $("tr-from").value = String(donor.id);
    $("tr-to").value = String(state.facilityId);
  }
  buildOptions($("tr-med"), catalogue, {
    valueOf: (item) => item.medicine_id,
    labelOf: (item) => item.name,
  });
}

/**
 * Load the whole network view: search, map, recommendations and history.
 * @returns {Promise<void>}
 */
export async function loadNetworkPage() {
  const query = $("network-search").value;
  const onlyAvailable = $("network-only-available").checked;

  const [networkData, recommendations, history, mapData] = await Promise.all([
    API.searchNetwork(query, state.facilityId, onlyAvailable),
    API.getRedistributionRecommendations(),
    API.getTransferHistory(),
    API.searchNetworkMap(),
  ]);

  buildTransferSelectors(await loadCatalogItems());
  renderNetworkMap(mapData, mapData.nodes || []);
  renderRecommendationTable(recommendations.items || []);
  renderAvailabilityGrid(networkData.items || []);
  renderTransferHistory(history.transfers || []);
}

/* ---------- Facility map ---------- */

/**
 * Compute the SVG canvas size and padding for the current breakpoint.
 * @returns {{ width: number, height: number, padX: number, padY: number }}
 */
function mapLayout() {
  const compact = window.innerWidth <= 720;
  return {
    width: compact ? 460 : 860,
    height: compact ? 540 : 420,
    padX: compact ? 72 : 96,
    padY: compact ? 92 : 84,
  };
}

/**
 * Project every facility onto the map canvas.
 * @param {Array<Record<string, any>>} nodes
 * @param {{ width: number, height: number, padX: number, padY: number }} layout
 * @returns {Map<number, { x: number, y: number }>}
 */
function projectNodes(nodes, layout) {
  const usable = nodes.filter(
    (node) => Number.isFinite(Number(node.lat)) && Number.isFinite(Number(node.lng))
  );
  const latValues = usable.map((node) => Number(node.lat));
  const lngValues = usable.map((node) => Number(node.lng));
  const minLat = latValues.length ? Math.min(...latValues) : 0;
  const maxLat = latValues.length ? Math.max(...latValues) : 0;
  const minLng = lngValues.length ? Math.min(...lngValues) : 0;
  const maxLng = lngValues.length ? Math.max(...lngValues) : 0;
  const spanLat = maxLat - minLat;
  const spanLng = maxLng - minLng;

  const positions = new Map();
  nodes.forEach((node, index) => {
    const hasCoordinates =
      Number.isFinite(Number(node.lat)) && Number.isFinite(Number(node.lng));
    if (!hasCoordinates) {
      const angle = (index / Math.max(1, nodes.length)) * Math.PI * 2;
      positions.set(node.id, {
        x: layout.width / 2 + Math.cos(angle) * (layout.width / 3),
        y: layout.height / 2 + Math.sin(angle) * (layout.height / 3),
      });
      return;
    }
    const fx = spanLng > 1e-9 ? (Number(node.lng) - minLng) / spanLng : 0.5;
    const fy = spanLat > 1e-9 ? (maxLat - Number(node.lat)) / spanLat : 0.5;
    positions.set(node.id, {
      x: layout.padX + fx * (layout.width - layout.padX * 2),
      y: layout.padY + fy * (layout.height - layout.padY * 2),
    });
  });
  return positions;
}

/**
 * Collapse per-medicine flows into one route per facility pair.
 * @param {Array<Record<string, any>>} flows
 * @returns {Array<Record<string, any>>}
 */
function collapseFlows(flows) {
  const routeMap = new Map();
  flows.forEach((flow) => {
    const key = `${flow.from_facility_id}-${flow.to_facility_id}`;
    const existing = routeMap.get(key);
    if (existing) {
      existing.quantity += flow.quantity;
      existing.medicines.push(flow.medicine_name);
      existing.urgent = existing.urgent || flow.urgency === "Urgent";
      return;
    }
    routeMap.set(key, {
      from_facility_id: flow.from_facility_id,
      to_facility_id: flow.to_facility_id,
      quantity: flow.quantity,
      medicines: [flow.medicine_name],
      urgent: flow.urgency === "Urgent",
    });
  });
  return [...routeMap.values()];
}

/**
 * Build the curved flow paths between facilities.
 * @param {Array<Record<string, any>>} flows
 * @param {Map<number, { x: number, y: number }>} positions
 * @returns {string}
 */
function flowPathsHtml(flows, positions) {
  return collapseFlows(flows)
    .filter((flow) => positions.has(flow.from_facility_id) && positions.has(flow.to_facility_id))
    .map((flow, index) => {
      const from = positions.get(flow.from_facility_id);
      const to = positions.get(flow.to_facility_id);
      const midX = (from.x + to.x) / 2;
      const midY = (from.y + to.y) / 2;
      const dx = to.x - from.x;
      const dy = to.y - from.y;
      const length = Math.hypot(dx, dy) || 1;
      const bend = (index % 2 === 0 ? 1 : -1) * Math.min(55, length * 0.2);
      const controlX = midX + (-dy / length) * bend;
      const controlY = midY + (dx / length) * bend;
      const urgentLabel = flow.urgent ? " (urgent)" : "";
      return `<path class="map-flow ${flow.urgent ? "is-urgent" : ""}" d="M ${from.x.toFixed(
        1
      )} ${from.y.toFixed(1)} Q ${controlX.toFixed(1)} ${controlY.toFixed(1)} ${to.x.toFixed(
        1
      )} ${to.y.toFixed(1)}"><title>${escapeHtml(flow.medicines.join(", "))} — ${integer(
        flow.quantity
      )}u total${urgentLabel}</title></path>`;
    })
    .join("");
}

/**
 * Return the two-letter initials used inside a facility node.
 * @param {string} name
 * @returns {string}
 */
function facilityInitials(name) {
  return String(name)
    .replace(/[^A-Za-z ]/g, "")
    .split(/\s+/)
    .filter(Boolean)
    .slice(0, 2)
    .map((word) => word[0])
    .join("")
    .toUpperCase();
}

/**
 * Shorten a facility name for the map label.
 * @param {string} name
 * @returns {string}
 */
function shortFacilityName(name) {
  return String(name).replace(
    / (Pharmacy|Medical Store|Care Depot|Community Pharmacy)$/,
    ""
  );
}

/**
 * Build the node circle, initials and label for one facility.
 * @param {Record<string, any>} node
 * @param {{ x: number, y: number }} position
 * @param {number} maxUnits
 * @returns {string}
 */
function nodeMarkup(node, position, maxUnits) {
  const radius = 18 + Math.round((Number(node.usable_units) / maxUnits) * 12);
  const isActive = node.id === state.facilityId;
  const statusClass =
    node.status === "critical" ? "is-critical" : node.status === "warning" ? "is-warning" : "";
  const subLabel = node.is_primary ? "primary" : `${node.distance_km} km`;
  return `
          <g class="map-node ${isActive ? "is-active" : ""}" data-facility-id="${node.id}" transform="translate(${position.x.toFixed(
            1
          )},${position.y.toFixed(1)})" tabindex="0" role="button" aria-label="${escapeHtml(node.name)}">
            <title>${escapeHtml(node.name)} — ${integer(node.usable_units)} usable units, ${node.alert_batches} expiry alerts</title>
            <circle class="node-halo" r="${radius + 11}"></circle>
            <circle class="node-core ${statusClass}" r="${radius}"></circle>
            <text class="node-count" y="4">${facilityInitials(node.name)}</text>
            <text class="node-label" y="${radius + 22}">${escapeHtml(shortFacilityName(node.name).slice(0, 22))}</text>
            <text class="node-sub" y="${radius + 36}">${integer(node.usable_units)}u · ${escapeHtml(subLabel)}</text>
          </g>`;
}

/**
 * Build the map nodes markup.
 * @param {Array<Record<string, any>>} nodes
 * @param {Map<number, { x: number, y: number }>} positions
 * @returns {string}
 */
function nodesHtml(nodes, positions) {
  const maxUnits = Math.max(1, ...nodes.map((node) => Number(node.usable_units) || 0));
  return nodes
    .map((node) => {
      const position = positions.get(node.id);
      return position ? nodeMarkup(node, position, maxUnits) : "";
    })
    .join("");
}

/**
 * Write the totals line above the map.
 * @param {Record<string, any>} mapData
 * @param {Array<Record<string, any>>} nodes
 * @returns {void}
 */
function renderMapTotals(mapData, nodes) {
  const totals = mapData.totals || {};
  $("map-totals").innerHTML = `
      <span>${totals.facilities || nodes.length} facilities</span>
      <span>${integer(totals.network_usable_units || 0)} units network-wide</span>
      <span>${totals.urgent_transfers || 0} urgent moves</span>`;
}

/**
 * Build the facility rail shown next to the map.
 * @param {Array<Record<string, any>>} nodes
 * @returns {string}
 */
function facilityRailHtml(nodes) {
  return nodes
    .map(
      (node) => `
      <button class="map-fac ${node.id === state.facilityId ? "is-active" : ""}" data-facility-id="${node.id}">
        <span class="status-dot is-${escapeHtml(node.status)}"></span>
        <div class="fac-body">
          <strong>${escapeHtml(node.name)}</strong>
          <small>${node.active_skus} SKUs · ${node.alert_batches} alerts</small>
        </div>
        <span class="fac-units">${integer(node.usable_units)}u</span>
      </button>`
    )
    .join("");
}

/**
 * Draw the SVG facility map and its side rail.
 * @param {Record<string, any>} mapData
 * @param {Array<Record<string, any>>} nodes
 * @returns {void}
 */
export function renderNetworkMap(mapData, nodes) {
  const svg = $("network-map");
  if (!svg) return;
  state.networkMapData = mapData;

  const layout = mapLayout();
  const positions = projectNodes(nodes, layout);
  svg.setAttribute("viewBox", `0 0 ${layout.width} ${layout.height}`);
  svg.setAttribute("preserveAspectRatio", "xMidYMid meet");
  svg.innerHTML = `${flowPathsHtml(mapData.flows || [], positions)}${nodesHtml(nodes, positions)}`;

  svg.querySelectorAll(".map-node").forEach((node) => {
    const select = () => selectFacility(Number(node.dataset.facilityId));
    node.addEventListener("click", select);
    node.addEventListener("keydown", (event) => {
      if (event.key === "Enter" || event.key === " ") {
        event.preventDefault();
        select();
      }
    });
  });

  renderMapTotals(mapData, nodes);
  const rail = $("map-facility-list");
  rail.innerHTML = facilityRailHtml(nodes);
  rail.querySelectorAll("[data-facility-id]").forEach((button) =>
    button.addEventListener("click", () => selectFacility(Number(button.dataset.facilityId)))
  );
}

/**
 * Switch the active facility and refresh the network and dashboard views.
 * @param {number} facilityId
 * @returns {Promise<void>}
 */
export async function selectFacility(facilityId) {
  if (!state.facilities.some((facility) => facility.id === facilityId)) return;
  state.facilityId = facilityId;
  $("facility-select").value = String(facilityId);
  const facility = state.facilities.find((item) => item.id === facilityId);
  showToast(`Active facility switched to ${facility.name}.`);
  await loadNetworkPage();
  await loadDashboard().catch(() => {});
}

/* ---------- Redistribution tables ---------- */

/**
 * Build one redistribution recommendation row.
 * @param {Record<string, any>} recommendation
 * @returns {string}
 */
function recommendationRowHtml(recommendation) {
  const urgencyClass =
    recommendation.urgency === "Urgent" ? "badge-danger" : "badge-warning";
  const nearExpiry = recommendation.saves_near_expiry
    ? '<span class="badge badge-info">Saves near-expiry</span>'
    : "";
  return `
        <tr>
          <td><span class="cell-title">${escapeHtml(recommendation.medicine_name)}</span></td>
          <td>${escapeHtml(recommendation.from_facility_name)}</td>
          <td>${escapeHtml(recommendation.to_facility_name)}</td>
          <td><strong>${integer(recommendation.recommended_qty)}u</strong></td>
          <td>${recommendation.distance_km} km / ${recommendation.estimated_hours}h</td>
          <td>
            <span class="badge ${urgencyClass}">${escapeHtml(recommendation.urgency)}</span>
            ${nearExpiry}
            <div class="cell-sub" style="margin-top:4px;">${escapeHtml(recommendation.reason)}</div>
          </td>
          <td class="align-right">
            <button class="btn btn-primary btn-sm"
              data-exec-from="${recommendation.from_facility_id}"
              data-exec-to="${recommendation.to_facility_id}"
              data-exec-med="${recommendation.medicine_id}"
              data-exec-qty="${recommendation.recommended_qty}"
              data-exec-reason="${escapeHtml(recommendation.reason)}">
              Execute transfer
            </button>
          </td>
        </tr>`;
}

/**
 * Render the redistribution recommendation table.
 * @param {Array<Record<string, any>>} recommendations
 * @returns {void}
 */
function renderRecommendationTable(recommendations) {
  const tbody = $("redistribution-recs-tbody");
  tbody.innerHTML = recommendations.length
    ? recommendations.map(recommendationRowHtml).join("")
    : `<tr><td colspan="7" class="table-empty">No redistribution is needed right now.</td></tr>`;

  tbody.querySelectorAll("[data-exec-med]").forEach((button) =>
    button.addEventListener("click", () =>
      executeTransfer(
        {
          from_facility_id: Number(button.dataset.execFrom),
          to_facility_id: Number(button.dataset.execTo),
          medicine_id: Number(button.dataset.execMed),
          quantity: Number(button.dataset.execQty),
          reason: button.dataset.execReason,
        },
        button
      )
    )
  );
}

/**
 * Build the "request transfer" button for one partner shop.
 * @param {Record<string, any>} shop
 * @param {Record<string, any>} medicine
 * @param {number} currentQty Units held by the active facility.
 * @returns {string}
 */
function requestTransferButtonHtml(shop, medicine, currentQty) {
  const canRequest = !shop.is_current_shop && shop.usable_units > 0;
  if (!canRequest) return "";
  const transferQty = Math.min(10, shop.usable_units);
  const urgent = currentQty <= 10 ? " · urgent" : "";
  return `<button class="btn btn-outline btn-sm" style="margin-top:4px;"
                                 data-req-med="${medicine.medicine_id}"
                                 data-req-from="${shop.facility_id}"
                                 data-req-qty="${transferQty}">
                                 Request ${transferQty}u${urgent}
                               </button>`;
}

/**
 * Build one partner shop row inside an availability card.
 * @param {Record<string, any>} shop
 * @param {Record<string, any>} medicine
 * @param {number} currentQty
 * @returns {string}
 */
function shopRowHtml(shop, medicine, currentQty) {
  const expiryLine = shop.earliest_expiry
    ? `Earliest expiry ${fmtDate(shop.earliest_expiry)} · ${coverLabel(shop.days_to_expiry)}`
    : "Out of stock";
  const activeBadge = shop.is_current_shop
    ? '<span class="badge badge-safe">Active</span>'
    : "";
  return `
                    <div class="shop-row ${shop.is_current_shop ? "is-current" : ""}">
                      <div>
                        <strong>${escapeHtml(shop.facility_name)}</strong>
                        ${activeBadge}
                        <div class="shop-meta">${escapeHtml(shop.location)} · ${shop.distance_km} km (${shop.transport_hours}h)</div>
                        <div class="shop-meta">${expiryLine}</div>
                      </div>
                      <div class="shop-qty">
                        ${integer(shop.usable_units)}u
                        ${requestTransferButtonHtml(shop, medicine, currentQty)}
                      </div>
                    </div>`;
}

/**
 * Build one cross-facility availability card.
 * @param {Record<string, any>} medicine
 * @returns {string}
 */
function availabilityCardHtml(medicine) {
  const current = medicine.shops.find((shop) => shop.is_current_shop);
  const currentQty = current ? current.usable_units : 0;
  return `
            <article class="card">
              <div class="card-head">
                <div>
                  <h3>${escapeHtml(medicine.name)}</h3>
                  <div class="cell-sub">${escapeHtml(medicine.category)} · ${money(medicine.unit_rate)} · <code>${escapeHtml(
                    medicine.barcode
                  )}</code></div>
                </div>
                <span class="badge badge-info">${integer(medicine.total_network_usable)}u network</span>
              </div>
              <div class="shop-list">
                ${medicine.shops.map((shop) => shopRowHtml(shop, medicine, currentQty)).join("")}
              </div>
            </article>`;
}

/**
 * Render cross-facility availability cards.
 * @param {Array<Record<string, any>>} items
 * @returns {void}
 */
function renderAvailabilityGrid(items) {
  const grid = $("network-results");
  grid.innerHTML = items.length
    ? items.map(availabilityCardHtml).join("")
    : `<div class="card"><p class="muted">No medicines match this network search.</p></div>`;

  grid.querySelectorAll("[data-req-med]").forEach((button) =>
    button.addEventListener("click", () =>
      executeTransfer(
        {
          from_facility_id: Number(button.dataset.reqFrom),
          to_facility_id: state.facilityId,
          medicine_id: Number(button.dataset.reqMed),
          quantity: Number(button.dataset.reqQty),
          reason: "Requested from facility network",
        },
        button
      )
    )
  );
}

/**
 * Build one transfer history row.
 * @param {Record<string, any>} transfer
 * @returns {string}
 */
function transferHistoryRowHtml(transfer) {
  return `
        <tr>
          <td><span class="small">${escapeHtml(String(transfer.created_at).replace("T", " "))}</span></td>
          <td><strong>${escapeHtml(transfer.medicine_name)}</strong></td>
          <td>${escapeHtml(transfer.from_facility_name)}</td>
          <td>${escapeHtml(transfer.to_facility_name)}</td>
          <td><strong>${integer(transfer.quantity)}</strong></td>
          <td><span class="small">${escapeHtml(transfer.reason)}</span></td>
        </tr>`;
}

/**
 * Render recent completed transfers.
 * @param {Array<Record<string, any>>} transfers
 * @returns {void}
 */
function renderTransferHistory(transfers) {
  $("transfer-history-tbody").innerHTML = transfers.length
    ? transfers.map(transferHistoryRowHtml).join("")
    : `<tr><td colspan="6" class="table-empty">No redistribution transfers executed yet.</td></tr>`;
}

/* ---------- Events ---------- */

/**
 * Submit the "register partner facility" form.
 * @param {SubmitEvent} event
 * @returns {Promise<void>}
 */
async function submitFacility(event) {
  event.preventDefault();
  const submit = event.submitter;
  if (submit) submit.disabled = true;
  try {
    await API.createFacility({
      name: $("fac-name").value.trim(),
      location: $("fac-location").value.trim(),
      distance_km: Number($("fac-distance").value),
      transport_hours: Number($("fac-hours").value),
      contact: $("fac-contact").value.trim(),
    });
    event.target.reset();
    $("add-facility-panel").classList.add("hidden");
    await loadFacilities();
    await loadNetworkPage();
    showToast("Partner facility registered.", "success");
  } catch (error) {
    console.error(error);
    showToast(error.message, "error");
  } finally {
    if (submit) submit.disabled = false;
  }
}

/**
 * Submit the manual transfer form.
 * @param {SubmitEvent} event
 * @returns {Promise<void>}
 */
async function submitManualTransfer(event) {
  event.preventDefault();
  const submit = event.submitter;
  await executeTransfer(
    {
      from_facility_id: Number($("tr-from").value),
      to_facility_id: Number($("tr-to").value),
      medicine_id: Number($("tr-med").value),
      quantity: Number($("tr-qty").value),
      reason: $("tr-reason").value.trim() || "Manual transfer",
    },
    submit
  );
}

/** Bind network search, map resize, facility form and manual transfer form. */
export function initNetworkEvents() {
  const debouncedNetwork = debounce(() => loadNetworkPage(), 200);
  $("network-search").addEventListener("input", debouncedNetwork);
  $("network-only-available").addEventListener("change", () => loadNetworkPage());

  // The map projection has a compact portrait variant; redraw on breakpoint changes.
  const rerenderMap = debounce(() => {
    if (state.networkMapData) {
      renderNetworkMap(state.networkMapData, state.networkMapData.nodes || []);
    }
  }, 220);
  window.addEventListener("resize", rerenderMap);

  $("btn-add-facility").addEventListener("click", () => {
    $("add-facility-panel").classList.toggle("hidden");
  });
  $("form-add-facility").addEventListener("submit", submitFacility);
  $("form-manual-transfer").addEventListener("submit", submitManualTransfer);
}
