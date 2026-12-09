/** Facility list, global facility selector and the sidebar network summary. */

import { state } from "./state.js";
import { $, createEl, integer, setText, buildOptions } from "./dom.js";

const API = window.PharmacyAPI;

/**
 * Write the health metadata shared by every view (date and currency).
 * @param {Record<string, any>} health Response from `/api/health`.
 * @returns {void}
 */
function applyHealth(health) {
  state.today = health.today;
  state.currency = health.currency || state.currency;
  setText($("today-date"), health.today);
  document.querySelectorAll(".currency-label").forEach((node) => {
    node.textContent = state.currency;
  });
}

/**
 * Replace the facility select options and keep the active facility valid.
 * @param {Array<Record<string, any>>} facilities
 * @returns {void}
 */
function applyFacilityOptions(facilities) {
  state.facilities = facilities;
  const select = $("facility-select");
  buildOptions(select, state.facilities, {
    valueOf: (facility) => facility.id,
    labelOf: (facility) =>
      `${facility.name}${facility.is_primary ? " · primary" : ` · ${facility.distance_km} km`}`,
  });

  const activeExists = state.facilities.some(
    (facility) => facility.id === state.facilityId
  );
  if (!activeExists && state.facilities.length) {
    state.facilityId = state.facilities[0].id;
  }
  if (select) select.value = String(state.facilityId);
}

/**
 * Build one row of the sidebar network list.
 * @param {Record<string, any>} facility
 * @returns {HTMLElement}
 */
function sidebarRow(facility) {
  // Facility names come from the API, so build each row as DOM nodes and set
  // the name with textContent instead of concatenating markup.
  const name = createEl("strong", { text: facility.name });
  const body = createEl("div", { className: "net-row-body" }, [
    name,
    createEl("small", {
      text: `${facility.active_skus} SKUs · ${facility.alert_batches} alerts`,
    }),
  ]);
  return createEl("div", { className: "net-row", attrs: { title: facility.name } }, [
    createEl("span", { className: `status-dot is-${facility.status}` }),
    body,
    createEl("span", {
      className: "net-row-value",
      text: `${integer(facility.usable_units)}u`,
    }),
  ]);
}

/**
 * Load health metadata and the facility list, then refresh shared selectors.
 * @returns {Promise<void>}
 */
export async function loadFacilities() {
  const [health, facilityData] = await Promise.all([
    API.getHealth(),
    API.getFacilities(),
  ]);
  applyHealth(health);
  applyFacilityOptions(facilityData.facilities || []);
  renderSidebarNetwork();
}

/** Render the compact facility list in the sidebar. */
export function renderSidebarNetwork() {
  const container = $("sidebar-network");
  if (!container) return;
  if (!state.facilities.length) {
    container.innerHTML = `<div class="sidebar-net-empty">No facilities registered.</div>`;
    return;
  }
  container.replaceChildren(...state.facilities.map(sidebarRow));
}
