/* Main frontend controller: connects the nine views to the FastAPI backend.
   All displayed numbers and findings come from the API responses. */

(() => {
  const API = window.PharmacyAPI;
  const Scanner = window.PharmacyScanner;
  const Charts = window.PharmacyCharts;

  const state = {
    facilityId: 1,
    facilityName: "",
    facilities: [],
    expiryCache: [],
    networkMapData: null,
    catalogue: null, // { ts, items } — shared dropdown source, invalidated on writes
    today: "",
    activeView: "dashboard",
    currency: "₹",
  };

  const REDUCE_MOTION = window.matchMedia("(prefers-reduced-motion: reduce)").matches;

  const $ = (id) => document.getElementById(id);

  function escapeHtml(value) {
    return String(value ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function money(value) {
    const amount = Number(value) || 0;
    return `${state.currency}${amount.toLocaleString(undefined, {
      minimumFractionDigits: 2,
      maximumFractionDigits: 2,
    })}`;
  }

  function integer(value) {
    return Math.round(Number(value) || 0).toLocaleString();
  }

  function fmtDate(iso) {
    if (!iso) return "—";
    const [year, month, day] = String(iso).split("T")[0].split("-").map(Number);
    if (!year || !month || !day) return String(iso);
    return new Date(year, month - 1, day).toLocaleDateString(undefined, {
      day: "2-digit",
      month: "short",
      year: "numeric",
    });
  }

  function coverLabel(days) {
    if (days === null || days === undefined) return "—";
    if (days >= 999) return "No demand";
    if (days < 0) return `${Math.abs(days)} days ago`;
    return `${days} days`;
  }

  function animateValue(element, target, formatter = integer) {
    if (!element) return;
    const to = Number(target) || 0;
    if (REDUCE_MOTION) {
      element.textContent = formatter(to);
      return;
    }
    const from = Number(element.dataset.animValue || 0);
    element.dataset.animValue = String(to);
    cancelAnimationFrame(Number(element.dataset.animFrame || 0));
    const start = performance.now();
    const duration = 620;
    const step = (now) => {
      const progress = Math.min(1, (now - start) / duration);
      const eased = 1 - Math.pow(1 - progress, 3);
      element.textContent = formatter(from + (to - from) * eased);
      if (progress < 1) {
        const frame = requestAnimationFrame(step);
        element.dataset.animFrame = String(frame);
      }
    };
    const frame = requestAnimationFrame(step);
    element.dataset.animFrame = String(frame);
  }

  function showToast(message, type = "info") {
    const container = $("toast-container");
    if (!container) return;
    const toast = document.createElement("div");
    toast.className = `toast toast-${type}`;
    toast.textContent = message;
    container.appendChild(toast);
    setTimeout(() => toast.remove(), 5200);
  }

  function showDispensingAlert(alert) {
    const banner = $("dispensing-alert");
    if (!banner) return;
    if (!alert || !alert.message) {
      banner.hidden = true;
      banner.textContent = "";
      banner.classList.remove("is-warning");
      return;
    }
    banner.hidden = false;
    banner.classList.toggle("is-warning", alert.status !== "out_of_stock");
    banner.textContent = `${alert.title}: ${alert.message}`;
  }

  function statusBadge(status) {
    const map = {
      healthy: ["Healthy", "badge-safe"],
      safe: ["Safe", "badge-safe"],
      warning: ["Near expiry", "badge-warning"],
      expiring_soon: ["Expiring soon", "badge-warning"],
      critical: ["Critical", "badge-danger"],
      expired: ["Expired", "badge-danger"],
      low_stock: ["Low stock", "badge-warning"],
      out_of_stock: ["Out of stock", "badge-danger"],
      watch: ["Watch", "badge-info"],
    };
    const [label, className] = map[status] || [status, "badge-neutral"];
    return `<span class="badge ${className}">${escapeHtml(label)}</span>`;
  }

  function daysRing(days, status) {
    if (days === null || days === undefined) {
      return `<div class="days-ring" style="--pct:0"><span>–<small>no batch</small></span></div>`;
    }
    const isExpired = status === "expired" || (typeof days === "number" && days < 0);
    const numeric = typeof days === "number" ? days : 0;
    const pct = isExpired
      ? 100
      : Math.max(4, Math.min(100, Math.round((Math.max(0, numeric) / 180) * 100)));
    const color =
      status === "expired"
        ? "#d84548"
        : status === "critical"
        ? "#d98f24"
        : status === "warning"
        ? "#e0b04b"
        : "#12b3a4";
    const main = isExpired ? Math.abs(numeric) : Math.min(numeric, 999);
    const sub = isExpired ? "ago" : "days";
    return `<div class="days-ring" style="--pct:${pct};--ring:${color}" title="${escapeHtml(
      coverLabel(numeric)
    )}"><span>${main}<small>${sub}</small></span></div>`;
  }

  function setPanelContent(id, html) {
    const element = $(id);
    if (!element) return;
    element.classList.remove("empty-state");
    element.innerHTML = html;
  }

  function debounce(fn, wait = 260) {
    let timer = null;
    return (...args) => {
      clearTimeout(timer);
      timer = setTimeout(() => fn(...args), wait);
    };
  }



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

  function announceView(viewName) {
    const section = document.getElementById(`view-${viewName}`);
    const heading = section?.querySelector("h1");
    const announcer = $("view-announcer");
    if (announcer && heading) {
      announcer.textContent = `${heading.textContent.trim()} view loaded.`;
    }
    if (heading && !heading.contains(document.activeElement)) {
      heading.setAttribute("tabindex", "-1");
      // The section is only just display:block, so focus after the next paint.
      window.requestAnimationFrame(() => heading.focus({ preventScroll: true }));
    }
  }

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

  /* ---------- Shared data ---------- */

  async function loadFacilities() {
    const [health, facilityData] = await Promise.all([API.getHealth(), API.getFacilities()]);
    state.today = health.today;
    state.currency = health.currency || state.currency;
    $("today-date").textContent = health.today;

    document.querySelectorAll(".currency-label").forEach((node) => {
      node.textContent = state.currency;
    });

    state.facilities = facilityData.facilities || [];
    const select = $("facility-select");
    select.innerHTML = state.facilities
      .map(
        (facility) =>
          `<option value="${facility.id}">${escapeHtml(facility.name)}${
            facility.is_primary ? " · primary" : ` · ${facility.distance_km} km`
          }</option>`
      )
      .join("");

    if (!state.facilities.some((facility) => facility.id === state.facilityId) && state.facilities.length) {
      state.facilityId = state.facilities[0].id;
    }
    select.value = String(state.facilityId);

    renderSidebarNetwork();
  }

  function renderSidebarNetwork() {
    const container = $("sidebar-network");
    if (!container) return;
    if (!state.facilities.length) {
      container.innerHTML = `<div class="sidebar-net-empty">No facilities registered.</div>`;
      return;
    }
    container.innerHTML = state.facilities
      .map(
        (facility) => `
        <div class="net-row" title="${escapeHtml(facility.name)}">
          <span class="status-dot is-${escapeHtml(facility.status)}"></span>
          <div class="net-row-body">
            <strong>${escapeHtml(facility.name)}</strong>
            <small>${facility.active_skus} SKUs · ${facility.alert_batches} alerts</small>
          </div>
          <span class="net-row-value">${integer(facility.usable_units)}u</span>
        </div>`
      )
      .join("");
  }

  async function loadCatalogItems(force = false) {
    const now = Date.now();
    if (!force && state.catalogue && now - state.catalogue.ts < 20000) {
      return state.catalogue.items;
    }
    const inventory = await API.getInventory(state.facilityId, "", "all");
    state.catalogue = { ts: now, items: inventory.items || [] };
    return state.catalogue.items;
  }

  function invalidateCatalogue() {
    state.catalogue = null;
  }

  /* ---------- Dashboard ---------- */

  async function loadDashboard() {
    const data = await API.getDashboard(state.facilityId);
    const kpis = data.kpis;
    state.today = data.today;
    state.facilityName = data.facility_name;
    state.currency = data.currency || state.currency;
    $("today-date").textContent = data.today;

    $("hero-facility-name").textContent = data.facility_name;
    animateValue($("kpi-facilities"), kpis.network_facilities);
    animateValue($("kpi-units"), kpis.total_usable_units);
    animateValue($("kpi-expiry"), kpis.expiry_alerts);
    animateValue($("kpi-stockouts"), kpis.critical_stockouts);
    animateValue($("kpi-surplus"), kpis.surplus_units);
    animateValue($("kpi-transfers"), kpis.redistribution_matches);

    $("kpi-units-note").textContent = `${kpis.total_skus} active SKUs · ${money(kpis.supply_value)} on hand`;
    $("kpi-expiry-note").textContent = `${integer(kpis.expiring_soon_units)} units ≤30d · ${integer(
      kpis.expired_units
    )} expired`;
    $("kpi-stockouts-note").textContent = `${kpis.warning_stockouts} more on warning`;

    $("hero-health-ring").style.setProperty("--value", Number(kpis.stock_health_pct) || 0);
    $("hero-health").textContent = `${Math.round(Number(kpis.stock_health_pct) || 0)}%`;
    animateValue($("hero-risk-value"), kpis.value_at_risk, money);
    $("hero-risk-note").textContent = `across ${kpis.expiry_alerts} at-risk batches (90-day window)`;

    const next = kpis.next_stockout;
    if (next) {
      $("hero-next-name").textContent = next.medicine_name;
      $("hero-next-note").textContent = `In ${coverLabel(next.days_remaining)} · ${fmtDate(
        next.predicted_stockout_date
      )}`;
    } else {
      $("hero-next-name").textContent = "No shortage forecast";
      $("hero-next-note").textContent = "Every SKU has cover beyond its warning line.";
    }

    renderSignals(kpis);
    $("trend-foot").textContent = trendFoot(data.charts.consumption_trend.values);
    $("nav-badge-expiry").textContent = kpis.expiry_alerts;
    $("nav-badge-expiry").hidden = kpis.expiry_alerts === 0;
    $("nav-badge-network").textContent = kpis.redistribution_matches;
    $("nav-badge-network").hidden = kpis.redistribution_matches === 0;

    Charts.renderDashboardCharts(data.charts);
    renderDemandLists(
      data.charts.demand_comparison.high_demand || [],
      data.charts.demand_comparison.least_bought || []
    );
    renderDecisionCards("dashboard-decisions", data.top_decisions || []);
  }

  function trendFoot(values) {
    const total = values.reduce((sum, value) => sum + value, 0);
    const average = values.length ? Math.round(total / values.length) : 0;
    return `${integer(total)} units dispensed in 14 days · ${average}/day average`;
  }

  function renderSignals(kpis) {
    const container = $("dashboard-signals");
    if (!container) return;
    const signals = [];
    if (kpis.critical_stockouts > 0) {
      signals.push(
        `<span class="signal is-critical"><span class="signal-dot"></span>${kpis.critical_stockouts} critical stockout${
          kpis.critical_stockouts === 1 ? "" : "s"
        }</span>`
      );
    }
    if (kpis.expiry_alerts > 0) {
      signals.push(
        `<span class="signal is-warning"><span class="signal-dot"></span>${kpis.expiry_alerts} expiry batches flagged</span>`
      );
    }
    if (kpis.redistribution_matches > 0) {
      signals.push(
        `<span class="signal is-healthy"><span class="signal-dot"></span>${kpis.redistribution_matches} redistribution matches</span>`
      );
    }
    if (!signals.length) {
      signals.push(
        `<span class="signal is-healthy"><span class="signal-dot"></span>No active supply risks</span>`
      );
    }
    signals.push(
      `<span class="signal"><span class="signal-dot"></span>${integer(kpis.surplus_units)} surplus units above target cover</span>`
    );
    container.innerHTML = signals.join("");
  }

  function renderDemandLists(high, low) {
    const container = $("demand-summary-lists");
    if (!container) return;
    container.innerHTML = `
      <div class="demand-col">
        <div class="demand-col-head"><span class="demand-mark is-high"></span>Highest demand</div>
        ${
          high.length
            ? high
                .map(
                  (item) => `<div class="demand-item"><span>${escapeHtml(item.name)}</span><strong>${integer(
                    item.sold_30d
                  )} sold</strong></div>`
                )
                .join("")
            : `<p class="muted">No dispensing history.</p>`
        }
      </div>
      <div class="demand-col">
        <div class="demand-col-head"><span class="demand-mark is-low"></span>Least bought</div>
        ${
          low.length
            ? low
                .map(
                  (item) => `<div class="demand-item"><span>${escapeHtml(item.name)}</span><strong>${integer(
                    item.usable_units
                  )}u left</strong></div>`
                )
                .join("")
            : `<p class="muted">No slow movers detected.</p>`
        }
      </div>`;
  }

  function decisionBadge(severity, category) {
    const className = severity === "critical" ? "badge-danger" : severity === "warning" ? "badge-warning" : "badge-info";
    return `<span class="badge ${className}">${escapeHtml(category)}</span>`;
  }

  function renderDecisionCards(targetId, items) {
    const container = $(targetId);
    if (!container) return;
    if (!items.length) {
      container.innerHTML = `<div class="empty-state"><svg class="icon"><use href="#i-shield"></use></svg><p>No active supply or expiry risks detected for this facility.</p></div>`;
      return;
    }
    container.innerHTML = items
      .map(
        (decision) => `
      <article class="decision-card sev-${escapeHtml(decision.severity)}">
        <div class="decision-top">
          <div class="decision-title">${escapeHtml(decision.headline)}</div>
          ${decisionBadge(decision.severity, decision.category)}
        </div>
        <div class="decision-why">${escapeHtml(decision.why)}</div>
        ${
          Array.isArray(decision.evidence) && decision.evidence.length
            ? `<div class="evidence-grid">${decision.evidence
                .map(
                  (item) =>
                    `<span class="evidence-item">${escapeHtml(item.label)}: <strong>${escapeHtml(
                      item.value
                    )}</strong></span>`
                )
                .join("")}</div>`
            : ""
        }
        <div class="decision-action"><strong>Recommended action</strong>${escapeHtml(
          decision.recommended_action
        )}</div>
        ${decision.impact ? `<div class="decision-impact">${escapeHtml(decision.impact)}</div>` : ""}
        <div class="decision-meta">Affected: ${escapeHtml(
          (decision.affected_facilities || []).join(" · ")
        )}</div>
      </article>`
      )
      .join("");
  }

  /* ---------- Inventory ---------- */

  async function loadInventory() {
    const search = $("inventory-search").value;
    const status = $("inventory-filter").value;
    const data = await API.getInventory(state.facilityId, search, status);

    const usableUnits = data.items.reduce((sum, item) => sum + item.usable_units, 0);
    const lowStock = data.items.filter((item) => item.usable_units <= item.min_stock_level).length;
    const batchLines = data.items.reduce((sum, item) => sum + item.batches.length, 0);
    $("inventory-count").textContent = `${data.count} medicines`;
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
      button.addEventListener("click", () => switchView("stock-in", { barcode: button.dataset.gotoIn }))
    );
    tbody.querySelectorAll("[data-goto-out]").forEach((button) =>
      button.addEventListener("click", () => switchView("stock-out", { barcode: button.dataset.gotoOut }))
    );
  }

  /* ---------- Batch tables ---------- */

  function renderBatchListHtml(inventory) {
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

  async function loadStockInPage(prefillBarcode = "") {
    const items = await loadCatalogItems();
    const select = $("in-med-select");
    select.innerHTML =
      `<option value="">— Select a catalogue medicine —</option>` +
      items
        .map(
          (item) =>
            `<option value="${escapeHtml(item.barcode)}">${escapeHtml(item.name)} · ${item.usable_units}u</option>`
        )
        .join("");

    const expiryInput = $("in-expiry");
    if (!expiryInput.value) {
      const nextYear = new Date();
      nextYear.setMonth(nextYear.getMonth() + 12);
      expiryInput.value = nextYear.toISOString().slice(0, 10);
    }

    if (prefillBarcode) {
      $("in-barcode").value = prefillBarcode;
      select.value = prefillBarcode;
      await handleStockInLookup(prefillBarcode);
    }
  }

  async function handleStockInLookup(rawCode) {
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

  async function loadStockOutPage(prefillBarcode = "") {
    const items = await loadCatalogItems();
    const select = $("out-med-select");
    select.innerHTML =
      `<option value="">— Select a medicine at this facility —</option>` +
      items
        .map(
          (item) =>
            `<option value="${escapeHtml(item.barcode)}">${escapeHtml(item.name)} · ${item.usable_units}u usable</option>`
        )
        .join("");

    if (prefillBarcode) {
      $("out-barcode").value = prefillBarcode;
      select.value = prefillBarcode;
      await handleStockOutLookup(prefillBarcode);
    }
  }

  function renderSalePreview(inventory) {
    const preview = $("out-preview");
    preview.classList.remove("hidden");
    const warnings = (inventory.expiry_warnings || [])
      .map((warning) => `<div class="alert-line alert-${escapeHtml(warning.level)}">${escapeHtml(warning.message)}</div>`)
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

  async function handleStockOutLookup(rawCode) {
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

  async function loadScannerPage(prefillBarcode = "") {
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

  async function handleHubScan(rawCode) {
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
        $("btn-hub-register")?.addEventListener("click", () => switchView("stock-in", { barcode: rawCode }));
        return;
      }

      const warnings = (inventory.expiry_warnings || [])
        .map((warning) => `<div class="alert-line alert-${escapeHtml(warning.level)}">${escapeHtml(warning.message)}</div>`)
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

      $("btn-hub-in")?.addEventListener("click", () => switchView("stock-in", { barcode: inventory.barcode }));
      $("btn-hub-out")?.addEventListener("click", () => switchView("stock-out", { barcode: inventory.barcode }));
    } catch (error) {
      console.error(error);
      showToast(error.message, "error");
    }
  }

  /* ---------- Expiry ---------- */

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
      button.addEventListener("click", () => switchView("stock-out", { barcode: button.dataset.expSell }))
    );
    tbody.querySelectorAll("[data-exp-restock]").forEach((button) =>
      button.addEventListener("click", () => switchView("stock-in", { barcode: button.dataset.expRestock }))
    );
  }

  async function loadExpiryPage() {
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
    Charts.renderExpiryHorizon(
      ["0–30 days", "31–60 days", "61–90 days", "91–180 days", "180+ days"],
      buckets
    );

    renderExpiryTable();
  }

  /* ---------- Network ---------- */

  async function loadNetworkPage() {
    const query = $("network-search").value;
    const onlyAvailable = $("network-only-available").checked;

    const [networkData, recommendations, history, mapData] = await Promise.all([
      API.searchNetwork(query, state.facilityId, onlyAvailable),
      API.getRedistributionRecommendations(),
      API.getTransferHistory(),
      API.searchNetworkMap(),
    ]);

    const facilityOptions = state.facilities
      .map((facility) => `<option value="${facility.id}">${escapeHtml(facility.name)}</option>`)
      .join("");
    $("tr-from").innerHTML = facilityOptions;
    $("tr-to").innerHTML = facilityOptions;
    if (state.facilities.length >= 2) {
      const donor = state.facilities.find((facility) => facility.id !== state.facilityId) || state.facilities[0];
      $("tr-from").value = String(donor.id);
      $("tr-to").value = String(state.facilityId);
    }
    const catalogue = await loadCatalogItems();
    $("tr-med").innerHTML = catalogue
      .map((item) => `<option value="${item.medicine_id}">${escapeHtml(item.name)}</option>`)
      .join("");

    renderNetworkMap(mapData, mapData.nodes || []);
    renderRecommendationTable(recommendations.items || []);
    renderAvailabilityGrid(networkData.items || []);
    renderTransferHistory(history.transfers || []);
  }

  function renderNetworkMap(mapData, nodes) {
    const svg = $("network-map");
    if (!svg) return;
    state.networkMapData = mapData;

    const compact = window.innerWidth <= 720;
    const width = compact ? 460 : 860;
    const height = compact ? 540 : 420;
    const padX = compact ? 72 : 96;
    const padY = compact ? 92 : 84;
    const usableNodes = nodes.filter((node) => Number.isFinite(Number(node.lat)) && Number.isFinite(Number(node.lng)));
    const latValues = usableNodes.map((node) => Number(node.lat));
    const lngValues = usableNodes.map((node) => Number(node.lng));
    const minLat = latValues.length ? Math.min(...latValues) : 0;
    const maxLat = latValues.length ? Math.max(...latValues) : 0;
    const minLng = lngValues.length ? Math.min(...lngValues) : 0;
    const maxLng = lngValues.length ? Math.max(...lngValues) : 0;
    const spanLat = maxLat - minLat;
    const spanLng = maxLng - minLng;

    const positions = new Map();
    nodes.forEach((node, index) => {
      if (Number.isFinite(Number(node.lat)) && Number.isFinite(Number(node.lng))) {
        const fx = spanLng > 1e-9 ? (Number(node.lng) - minLng) / spanLng : 0.5;
        const fy = spanLat > 1e-9 ? (maxLat - Number(node.lat)) / spanLat : 0.5;
        const x = padX + fx * (width - padX * 2);
        const y = padY + fy * (height - padY * 2);
        positions.set(node.id, { x, y });
      } else {
        const angle = (index / Math.max(1, nodes.length)) * Math.PI * 2;
        positions.set(node.id, {
          x: width / 2 + Math.cos(angle) * (width / 3),
          y: height / 2 + Math.sin(angle) * (height / 3),
        });
      }
    });

    // Collapse per-medicine recommendations into one route per facility pair,
    // so the map stays readable instead of drawing a bundle of near-identical lines.
    const routeMap = new Map();
    (mapData.flows || []).forEach((flow) => {
      const key = `${flow.from_facility_id}-${flow.to_facility_id}`;
      const existing = routeMap.get(key);
      if (existing) {
        existing.quantity += flow.quantity;
        existing.medicines.push(flow.medicine_name);
        existing.urgent = existing.urgent || flow.urgency === "Urgent";
      } else {
        routeMap.set(key, {
          from_facility_id: flow.from_facility_id,
          to_facility_id: flow.to_facility_id,
          quantity: flow.quantity,
          medicines: [flow.medicine_name],
          urgent: flow.urgency === "Urgent",
        });
      }
    });

    const flows = [...routeMap.values()]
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
        return `<path class="map-flow ${flow.urgent ? "is-urgent" : ""}" d="M ${from.x.toFixed(
          1
        )} ${from.y.toFixed(1)} Q ${controlX.toFixed(1)} ${controlY.toFixed(1)} ${to.x.toFixed(1)} ${to.y.toFixed(
          1
        )}"><title>${escapeHtml(flow.medicines.join(", "))} — ${integer(
          flow.quantity
        )}u total${flow.urgent ? " (urgent)" : ""}</title></path>`;
      })
      .join("");

    const maxUnits = Math.max(1, ...nodes.map((node) => Number(node.usable_units) || 0));
    const nodeMarkup = nodes
      .map((node) => {
        const position = positions.get(node.id);
        if (!position) return "";
        const radius = 18 + Math.round((Number(node.usable_units) / maxUnits) * 12);
        const isActive = node.id === state.facilityId;
        const statusClass = node.status === "critical" ? "is-critical" : node.status === "warning" ? "is-warning" : "";
        const initials = String(node.name)
          .replace(/[^A-Za-z ]/g, "")
          .split(/\s+/)
          .filter(Boolean)
          .slice(0, 2)
          .map((word) => word[0])
          .join("")
          .toUpperCase();
        const shortName = String(node.name).replace(/ (Pharmacy|Medical Store|Care Depot|Community Pharmacy)$/, "");
        return `
          <g class="map-node ${isActive ? "is-active" : ""}" data-facility-id="${node.id}" transform="translate(${position.x.toFixed(
          1
        )},${position.y.toFixed(1)})" tabindex="0" role="button" aria-label="${escapeHtml(node.name)}">
            <title>${escapeHtml(node.name)} — ${integer(node.usable_units)} usable units, ${node.alert_batches} expiry alerts</title>
            <circle class="node-halo" r="${radius + 11}"></circle>
            <circle class="node-core ${statusClass}" r="${radius}"></circle>
            <text class="node-count" y="4">${initials}</text>
            <text class="node-label" y="${radius + 22}">${escapeHtml(shortName.slice(0, 22))}</text>
            <text class="node-sub" y="${radius + 36}">${integer(node.usable_units)}u · ${escapeHtml(
          node.is_primary ? "primary" : `${node.distance_km} km`
        )}</text>
          </g>`;
      })
      .join("");

    svg.setAttribute("viewBox", `0 0 ${width} ${height}`);
    svg.setAttribute("preserveAspectRatio", "xMidYMid meet");
    svg.innerHTML = `${flows}${nodeMarkup}`;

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

    const totals = mapData.totals || {};
    $("map-totals").innerHTML = `
      <span>${totals.facilities || nodes.length} facilities</span>
      <span>${integer(totals.network_usable_units || 0)} units network-wide</span>
      <span>${totals.urgent_transfers || 0} urgent moves</span>`;

    const rail = $("map-facility-list");
    rail.innerHTML = nodes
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

    rail.querySelectorAll("[data-facility-id]").forEach((button) =>
      button.addEventListener("click", () => selectFacility(Number(button.dataset.facilityId)))
    );
  }

  async function selectFacility(facilityId) {
    if (!state.facilities.some((facility) => facility.id === facilityId)) return;
    state.facilityId = facilityId;
    $("facility-select").value = String(facilityId);
    const facility = state.facilities.find((item) => item.id === facilityId);
    showToast(`Active facility switched to ${facility.name}.`);
    await loadNetworkPage();
    await loadDashboard().catch(() => {});
  }

  function renderRecommendationTable(recommendations) {
    const tbody = $("redistribution-recs-tbody");
    tbody.innerHTML = recommendations.length
      ? recommendations
          .map(
            (recommendation) => `
        <tr>
          <td><span class="cell-title">${escapeHtml(recommendation.medicine_name)}</span></td>
          <td>${escapeHtml(recommendation.from_facility_name)}</td>
          <td>${escapeHtml(recommendation.to_facility_name)}</td>
          <td><strong>${integer(recommendation.recommended_qty)}u</strong></td>
          <td>${recommendation.distance_km} km / ${recommendation.estimated_hours}h</td>
          <td>
            <span class="badge ${recommendation.urgency === "Urgent" ? "badge-danger" : "badge-warning"}">${escapeHtml(
              recommendation.urgency
            )}</span>
            ${recommendation.saves_near_expiry ? '<span class="badge badge-info">Saves near-expiry</span>' : ""}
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
        </tr>`
          )
          .join("")
      : `<tr><td colspan="7" class="table-empty">No redistribution is needed right now.</td></tr>`;

    tbody.querySelectorAll("[data-exec-med]").forEach((button) =>
      button.addEventListener("click", async () => {
        button.disabled = true;
        try {
          const result = await API.executeRedistribution({
            from_facility_id: Number(button.dataset.execFrom),
            to_facility_id: Number(button.dataset.execTo),
            medicine_id: Number(button.dataset.execMed),
            quantity: Number(button.dataset.execQty),
            reason: button.dataset.execReason,
          });
          showToast(result.message, "success");
          if (result.warning) showToast(result.warning, "warn");
          await loadFacilities();
          await loadNetworkPage();
        } catch (error) {
          console.error(error);
          showToast(error.message, "error");
        } finally {
          button.disabled = false;
        }
      })
    );
  }

  function renderAvailabilityGrid(items) {
    const grid = $("network-results");
    grid.innerHTML = items.length
      ? items
          .map((medicine) => {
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
                ${medicine.shops
                  .map((shop) => {
                    const canRequest = !shop.is_current_shop && shop.usable_units > 0;
                    const transferQty = Math.min(10, shop.usable_units);
                    return `
                    <div class="shop-row ${shop.is_current_shop ? "is-current" : ""}">
                      <div>
                        <strong>${escapeHtml(shop.facility_name)}</strong>
                        ${shop.is_current_shop ? '<span class="badge badge-safe">Active</span>' : ""}
                        <div class="shop-meta">${escapeHtml(shop.location)} · ${shop.distance_km} km (${shop.transport_hours}h)</div>
                        <div class="shop-meta">${
                          shop.earliest_expiry
                            ? `Earliest expiry ${fmtDate(shop.earliest_expiry)} · ${coverLabel(shop.days_to_expiry)}`
                            : "Out of stock"
                        }</div>
                      </div>
                      <div class="shop-qty">
                        ${integer(shop.usable_units)}u
                        ${
                          canRequest
                            ? `<button class="btn btn-outline btn-sm" style="margin-top:4px;"
                                 data-req-med="${medicine.medicine_id}"
                                 data-req-from="${shop.facility_id}"
                                 data-req-qty="${transferQty}">
                                 Request ${transferQty}u${currentQty <= 10 ? " · urgent" : ""}
                               </button>`
                            : ""
                        }
                      </div>
                    </div>`;
                  })
                  .join("")}
              </div>
            </article>`;
          })
          .join("")
      : `<div class="card"><p class="muted">No medicines match this network search.</p></div>`;

    grid.querySelectorAll("[data-req-med]").forEach((button) =>
      button.addEventListener("click", async () => {
        button.disabled = true;
        try {
          const result = await API.executeRedistribution({
            from_facility_id: Number(button.dataset.reqFrom),
            to_facility_id: state.facilityId,
            medicine_id: Number(button.dataset.reqMed),
            quantity: Number(button.dataset.reqQty),
            reason: "Requested from facility network",
          });
          showToast(result.message, "success");
          await loadFacilities();
          await loadNetworkPage();
        } catch (error) {
          console.error(error);
          showToast(error.message, "error");
        } finally {
          button.disabled = false;
        }
      })
    );
  }

  function renderTransferHistory(transfers) {
    $("transfer-history-tbody").innerHTML = transfers.length
      ? transfers
          .map(
            (transfer) => `
        <tr>
          <td><span class="small">${escapeHtml(String(transfer.created_at).replace("T", " "))}</span></td>
          <td><strong>${escapeHtml(transfer.medicine_name)}</strong></td>
          <td>${escapeHtml(transfer.from_facility_name)}</td>
          <td>${escapeHtml(transfer.to_facility_name)}</td>
          <td><strong>${integer(transfer.quantity)}</strong></td>
          <td><span class="small">${escapeHtml(transfer.reason)}</span></td>
        </tr>`
          )
          .join("")
      : `<tr><td colspan="6" class="table-empty">No redistribution transfers executed yet.</td></tr>`;
  }

  /* ---------- Procurement ---------- */

  async function loadProcurementPage() {
    const summary = await API.getIntelligenceSummary(state.facilityId);
    const procurement = summary.procurement;
    const orders = summary.procurement_orders || [];
    const buys = procurement.buy_recommendations || [];
    const least = procurement.least_bought_advisories || [];

    $("proc-budget-badge").textContent = `Est. budget: ${money(procurement.total_estimated_budget)}`;
    $("proc-count").textContent = integer(buys.length);
    $("proc-immediate").textContent = integer(
      buys.filter((item) => item.priority === "Immediate Order").length
    );
    $("proc-planned").textContent = integer(
      buys.filter((item) => item.priority !== "Immediate Order").length
    );
    $("proc-least").textContent = integer(least.length);

    const buyBody = $("proc-buy-tbody");
    buyBody.innerHTML = buys.length
      ? buys
          .map((item) => {
            const coverDays = Math.min(item.days_remaining >= 999 ? 365 : item.days_remaining, 60);
            const pct = Math.max(4, Math.round((coverDays / 60) * 100));
            const isCritical = item.priority === "Immediate Order";
            return `
          <tr>
            <td>
              <span class="cell-title">${escapeHtml(item.medicine_name)}</span>
              <div class="cell-sub">${escapeHtml(item.demand_tier)} · reorder point ${integer(item.reorder_point)}u</div>
            </td>
            <td>
              <div class="stock-cell">
                <div class="stock-line"><strong>${integer(item.usable_units)}</strong><span>u · target ${integer(
              item.target_stock_units
            )}</span></div>
                <div class="stock-meter ${item.usable_units <= item.reorder_point ? "is-low" : ""}"><span style="width:${pct}%"></span></div>
                <span class="meter-caption">${coverLabel(item.days_remaining)} of cover</span>
              </div>
            </td>
            <td>${item.daily_burn}/day</td>
            <td>${item.lead_time_days}d</td>
            <td><strong>${integer(item.suggested_order_qty)}u</strong></td>
            <td>${money(item.estimated_cost)}</td>
            <td><span class="badge ${isCritical ? "badge-danger" : "badge-warning"}">${escapeHtml(item.priority)}</span></td>
            <td class="align-right">
              <button class="btn btn-primary btn-sm" data-order-med="${item.medicine_id}" data-order-qty="${
              item.suggested_order_qty
            }">Approve order</button>
            </td>
          </tr>`;
          })
          .join("")
      : `<tr><td colspan="8" class="table-empty">No purchase orders are required right now.</td></tr>`;

    buyBody.querySelectorAll("[data-order-med]").forEach((button) =>
      button.addEventListener("click", async () => {
        button.disabled = true;
        try {
          await API.createProcurement({
            facility_id: state.facilityId,
            medicine_id: Number(button.dataset.orderMed),
            suggested_qty: Number(button.dataset.orderQty),
          });
          showToast(`Purchase order for ${button.dataset.orderQty} units saved.`, "success");
          await loadProcurementPage();
        } catch (error) {
          console.error(error);
          showToast(error.message, "error");
          button.disabled = false;
        }
      })
    );

    $("proc-least-tbody").innerHTML = least.length
      ? least
          .map(
            (item) => `
        <tr>
          <td><span class="cell-title">${escapeHtml(item.medicine_name)}</span></td>
          <td>${integer(item.sold_30d)}</td>
          <td>${integer(item.usable_units)}u</td>
          <td>${coverLabel(item.days_remaining)}</td>
          <td><span class="small">${escapeHtml(item.advice)}</span></td>
        </tr>`
          )
          .join("")
      : `<tr><td colspan="5" class="table-empty">No overstocked slow movers detected.</td></tr>`;

    $("proc-orders-tbody").innerHTML = orders.length
      ? orders
          .map(
            (order) => `
        <tr>
          <td><span class="small">${escapeHtml(String(order.created_at).replace("T", " "))}</span></td>
          <td><strong>${escapeHtml(order.medicine_name)}</strong></td>
          <td>${integer(order.suggested_qty)}u</td>
          <td>${money(order.estimated_cost)}</td>
          <td><span class="badge badge-safe">${escapeHtml(order.status)}</span></td>
        </tr>`
          )
          .join("")
      : `<tr><td colspan="5" class="table-empty">No purchase orders placed yet.</td></tr>`;
  }

  /* ---------- Intelligence ---------- */

  async function loadIntelligencePage() {
    const [stockoutResponse, decisionsResponse] = await Promise.all([
      API.getStockoutPredictions(state.facilityId),
      API.getDecisionIntelligence(state.facilityId),
    ]);
    const stockoutItems = stockoutResponse.items || [];
    const decisions = decisionsResponse.items || [];

    Charts.renderIntelligenceCharts(stockoutItems);

    const counts = { critical: 0, warning: 0, watch: 0, healthy: 0 };
    stockoutItems.forEach((item) => {
      if (counts[item.stockout_risk] !== undefined) counts[item.stockout_risk] += 1;
    });
    $("intel-risk-chips").innerHTML = `
      <span class="risk-chip is-critical"><i></i>${counts.critical} critical</span>
      <span class="risk-chip is-warning"><i></i>${counts.warning} warning</span>
      <span class="risk-chip is-watch"><i></i>${counts.watch} watch</span>
      <span class="risk-chip is-healthy"><i></i>${counts.healthy} healthy</span>`;

    const tbody = $("intel-stockout-tbody");
    tbody.innerHTML = stockoutItems.length
      ? stockoutItems
          .map(
            (item) => `
        <tr>
          <td>
            <span class="cell-title">${escapeHtml(item.medicine_name)}</span>
            <div class="cell-sub">${escapeHtml(item.category)} · lead time ${item.lead_time_days}d</div>
          </td>
          <td>${integer(item.usable_units)} <span class="muted">(min ${integer(item.min_stock_level)})</span></td>
          <td>${item.daily_burn}/day <span class="muted">(${integer(item.sold_30d)}/30d)</span></td>
          <td><span class="badge badge-neutral">${escapeHtml(item.demand_tier)}</span></td>
          <td>
            <strong>${coverLabel(item.days_remaining)}</strong>
            <div class="risk-meter"><span style="width:${item.risk_score}%"></span></div>
            <span class="meter-caption">risk score ${item.risk_score}/100</span>
          </td>
          <td>${item.predicted_stockout_date ? fmtDate(item.predicted_stockout_date) : "Stable"}</td>
          <td>${statusBadge(item.stockout_risk)}<div class="cell-sub">${escapeHtml(item.risk_reason)}</div></td>
          <td>
            ${
              item.partner_backups.length
                ? item.partner_backups
                    .slice(0, 3)
                    .map(
                      (partner) =>
                        `<div class="small">${escapeHtml(partner.facility_name)} · ${integer(
                          partner.usable_units
                        )}u · ${partner.distance_km} km</div>`
                    )
                    .join("")
                : `<span class="muted">No surplus partner</span>`
            }
          </td>
        </tr>`
          )
          .join("")
      : `<tr><td colspan="8" class="table-empty">No stockout forecast available.</td></tr>`;

    renderDecisionCards("intel-decisions-stack", decisions);
  }

  /* ---------- Events ---------- */

  function bindEvents() {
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

    // The map projection has a compact portrait variant; redraw on breakpoint changes.
    const rerenderMap = debounce(() => {
      if (state.networkMapData) {
        renderNetworkMap(state.networkMapData, state.networkMapData.nodes || []);
      }
    }, 220);
    window.addEventListener("resize", rerenderMap);

    $("btn-refresh-dashboard").addEventListener("click", () => {
      loadDashboard().catch((error) => showToast(error.message, "error"));
    });

    const debouncedInventory = debounce(() => loadInventory(), 250);
    $("inventory-search").addEventListener("input", debouncedInventory);
    $("inventory-filter").addEventListener("change", () => loadInventory());
    $("expiry-status-filter").addEventListener("change", renderExpiryTable);

    const debouncedNetwork = debounce(() => loadNetworkPage(), 280);
    $("network-search").addEventListener("input", debouncedNetwork);
    $("network-only-available").addEventListener("change", () => loadNetworkPage());

    $("btn-add-facility").addEventListener("click", () => {
      $("add-facility-panel").classList.toggle("hidden");
    });

    $("form-add-facility").addEventListener("submit", async (event) => {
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
    });

    $("form-manual-transfer").addEventListener("submit", async (event) => {
      event.preventDefault();
      const submit = event.submitter;
      if (submit) submit.disabled = true;
      try {
        const result = await API.executeRedistribution({
          from_facility_id: Number($("tr-from").value),
          to_facility_id: Number($("tr-to").value),
          medicine_id: Number($("tr-med").value),
          quantity: Number($("tr-qty").value),
          reason: $("tr-reason").value.trim() || "Manual transfer",
        });
        showToast(result.message, "success");
        if (result.warning) showToast(result.warning, "warn");
        await loadFacilities();
        await loadNetworkPage();
      } catch (error) {
        console.error(error);
        showToast(error.message, "error");
      } finally {
        if (submit) submit.disabled = false;
      }
    });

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
        await loadFacilities();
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

        await loadFacilities();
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

  async function init() {
    bindEvents();
    labelTables();
    toggleMobileSidebar(false);
    document.addEventListener("pharmacy:write", invalidateCatalogue);
    await loadFacilities();
    await loadDashboard();
  }

  document.addEventListener("DOMContentLoaded", () => {
    init().catch((error) => {
      console.error(error);
      showToast(error.message || "Unable to start the dashboard.", "error");
    });
  });
})();
