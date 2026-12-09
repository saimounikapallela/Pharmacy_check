/**
 * Application shell and view controller.
 *
 * Rendering and data loading live in `modules/`:
 * - alerts.js       toasts, the assertive stock banner, view announcements
 * - facilities.js   facility list, selector and sidebar summary
 * - inventory.js    inventory, stock-in/out, scanner hub, expiry
 * - network.js      network search, SVG map, redistribution
 * - intelligence.js dashboard, procurement, stockout intelligence
 */

import { state, setNavigator } from "./modules/state.js";
import { $, REDUCE_MOTION } from "./modules/dom.js";
import { announceView, showDispensingAlert, showToast } from "./modules/alerts.js";
import { loadFacilities } from "./modules/facilities.js";
import { loadDashboard } from "./modules/intelligence.js";
import {
  initInventoryEvents,
  invalidateCatalogue,
  loadExpiryPage,
  loadInventory,
  loadScannerPage,
  loadStockInPage,
  loadStockOutPage,
} from "./modules/inventory.js";
import { initNetworkEvents, loadNetworkPage } from "./modules/network.js";
import { initIntelligenceEvents, loadIntelligencePage, loadProcurementPage } from "./modules/intelligence.js";

const API = window.PharmacyAPI;
const Scanner = window.PharmacyScanner;

/**
 * Activate one view, reset focus and load its data.
 * @param {string} viewName
 * @param {{ barcode?: string }} [options]
 */
async function switchView(viewName, options = {}) {
  await Scanner.stopCamera();
  toggleMobileSidebar(false);
  state.activeView = viewName;
  document.querySelectorAll(".nav-item").forEach((btn) => {
    const isActive = btn.dataset.view === viewName;
    btn.classList.toggle("active", isActive);
    if (isActive) btn.setAttribute("aria-current", "page");
    else btn.removeAttribute("aria-current");
  });
  announceView(viewName);
  document.querySelectorAll(".view").forEach((section) => {
    section.classList.toggle("active", section.id === `view-${viewName}`);
  });
  showDispensingAlert(null);
  window.scrollTo({ top: 0, behavior: REDUCE_MOTION ? "auto" : "smooth" });
  await refreshActiveView(options);
}

/**
 * Load the data for the active view, reporting failures as a toast.
 * @param {{ barcode?: string }} [options]
 */
async function refreshActiveView(options = {}) {
  const loaders = {
    dashboard: loadDashboard,
    inventory: loadInventory,
    "stock-in": () => loadStockInPage(options.barcode),
    "stock-out": () => loadStockOutPage(options.barcode),
    scanner: () => loadScannerPage(options.barcode),
    expiry: loadExpiryPage,
    network: loadNetworkPage,
    procurement: loadProcurementPage,
    intelligence: loadIntelligencePage,
  };
  const loader = loaders[state.activeView];
  if (!loader) return;
  try {
    await loader();
  } catch (error) {
    console.error(error);
    showToast(error.message || "Unable to load this view.", "error");
  }
}

/**
 * Open or close the off-canvas sidebar on small screens.
 * @param {boolean} open
 */
function toggleMobileSidebar(open) {
  const sidebar = $("sidebar");
  const backdrop = $("sidebar-backdrop");
  const menuBtn = $("btn-mobile-menu");
  sidebar?.classList.toggle("open", open);
  backdrop?.classList.toggle("hidden", !open);
  menuBtn?.setAttribute("aria-expanded", open ? "true" : "false");
  if (sidebar) {
    // Keep the off-canvas menu out of the tab order while it is closed on small screens.
    sidebar.inert = window.matchMedia("(max-width: 1024px)").matches ? !open : false;
  }
}

/** Give unlabelled data tables a name from their panel or view heading. */
function labelTables() {
  document.querySelectorAll("table.data-table").forEach((table) => {
    if (table.hasAttribute("aria-label")) return;
    // Prefer the panel title; fall back to the view heading for tables whose
    // panel has no heading of its own (inventory, for example).
    const panelTitle = table.closest(".panel")?.querySelector(".panel-title")?.textContent.trim();
    const viewTitle = table.closest(".view")?.querySelector("h1")?.textContent.trim();
    const label = panelTitle || viewTitle;
    if (label) table.setAttribute("aria-label", label);
  });
}

/** Bind shell navigation, the facility selector, sidebar and demo reset. */
function bindShellEvents() {
  $("btn-mobile-menu").addEventListener("click", () => toggleMobileSidebar(true));
  $("btn-close-sidebar").addEventListener("click", () => toggleMobileSidebar(false));
  $("sidebar-backdrop").addEventListener("click", () => toggleMobileSidebar(false));

  document.querySelectorAll(".nav-item").forEach((button) =>
    button.addEventListener("click", () => switchView(button.dataset.view))
  );
  document.querySelectorAll("[data-goto]").forEach((button) =>
    button.addEventListener("click", () => switchView(button.dataset.goto))
  );

  $("facility-select").addEventListener("change", (event) => {
    state.facilityId = Number(event.target.value);
    refreshActiveView();
  });

  $("btn-reset-demo").addEventListener("click", async () => {
    if (!window.confirm("Reset all demo data? This restores the seeded inventory, batches and history.")) return;
    try {
      await API.resetDemo();
      state.facilityId = 1;
      await loadFacilities();
      await refreshActiveView();
      showToast("Demo dataset restored.", "success");
    } catch (error) {
      console.error(error);
      showToast(error.message, "error");
    }
  });
}

/** Start the dashboard. */
async function init() {
  setNavigator({ switchView, loadFacilities });
  bindShellEvents();
  labelTables();
  toggleMobileSidebar(false);
  document.addEventListener("pharmacy:write", invalidateCatalogue);
  initInventoryEvents();
  initNetworkEvents();
  initIntelligenceEvents();
  await loadFacilities();
  await loadDashboard();
}

document.addEventListener("DOMContentLoaded", () => {
  init().catch((error) => {
    console.error(error);
    showToast(error.message || "Unable to start the dashboard.", "error");
  });
});
