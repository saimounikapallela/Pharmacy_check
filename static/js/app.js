/* Main frontend controller connecting all 9 pages to the FastAPI backend */

(() => {
  const API = window.PharmacyAPI;
  const Scanner = window.PharmacyScanner;
  const Charts = window.PharmacyCharts;

  const state = {
    facilityId: 1,
    facilities: [],
    catalogItems: [],
    expiryCache: [],
    today: "",
    activeView: "dashboard",
  };

  function escapeHtml(str) {
    return String(str ?? "")
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#39;");
  }

  function showToast(message, type = "info") {
    const container = document.getElementById("toast-container");
    const el = document.createElement("div");
    el.className = `toast ${type === "error" ? "toast-error" : type === "warn" ? "toast-warn" : ""}`;
    el.textContent = message;
    container.appendChild(el);
    setTimeout(() => el.remove(), 4800);
  }

  function statusBadge(status) {
    const map = {
      healthy: ["Healthy", "badge-safe"],
      safe: ["Safe", "badge-safe"],
      warning: ["Near Expiry", "badge-warning"],
      expiring_soon: ["Expiring Soon", "badge-warning"],
      critical: ["Critical", "badge-danger"],
      expired: ["Expired", "badge-danger"],
      low_stock: ["Low Stock", "badge-warning"],
      out_of_stock: ["Out of Stock", "badge-danger"],
      watch: ["Watch", "badge-info"],
    };
    const [label, cls] = map[status] || [status, "badge-neutral"];
    return `<span class="badge ${cls}">${escapeHtml(label)}</span>`;
  }

  function toggleMobileSidebar(open) {
    document.getElementById("sidebar").classList.toggle("open", open);
    document.getElementById("sidebar-backdrop").classList.toggle("hidden", !open);
  }

  async function switchView(viewName, options = {}) {
    await Scanner.stopCamera();
    toggleMobileSidebar(false);
    state.activeView = viewName;
    document.querySelectorAll(".nav-item").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.view === viewName);
    });
    document.querySelectorAll(".view").forEach((sec) => {
      sec.classList.toggle("active", sec.id === `view-${viewName}`);
    });
    await refreshActiveView(options);
  }

  async function refreshActiveView(options = {}) {
    try {
      if (state.activeView === "dashboard") {
        await loadDashboard();
      } else if (state.activeView === "inventory") {
        await loadInventory();
      } else if (state.activeView === "stock-in") {
        await loadStockInPage(options.barcode);
      } else if (state.activeView === "stock-out") {
        await loadStockOutPage(options.barcode);
      } else if (state.activeView === "scanner") {
        await loadScannerPage(options.barcode);
      } else if (state.activeView === "expiry") {
        await loadExpiryPage();
      } else if (state.activeView === "network") {
        await loadNetworkPage();
      } else if (state.activeView === "procurement") {
        await loadProcurementPage();
      } else if (state.activeView === "intelligence") {
        await loadIntelligencePage();
      }
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  async function loadFacilities() {
    const [health, facData] = await Promise.all([API.getHealth(), API.getFacilities()]);
    state.today = health.today;
    document.getElementById("today-date").textContent = health.today;

    state.facilities = facData.facilities || [];
    const sel = document.getElementById("facility-select");
    sel.innerHTML = state.facilities
      .map(
        (f) =>
          `<option value="${f.id}">${escapeHtml(f.name)}${f.is_primary ? " (Primary)" : ` (${f.distance_km} km)`}</option>`
      )
      .join("");
    if (!state.facilities.some((f) => f.id === state.facilityId) && state.facilities.length) {
      state.facilityId = state.facilities[0].id;
    }
    sel.value = String(state.facilityId);
  }

  async function loadCatalogItems() {
    const inv = await API.getInventory(state.facilityId, "", "all");
    state.catalogItems = inv.items || [];
    return state.catalogItems;
  }

  function renderDecisionCards(targetId, items) {
    const el = document.getElementById(targetId);
    if (!items.length) {
      el.innerHTML = `<p class="muted">No active supply or expiry risks detected for this facility.</p>`;
      return;
    }
    el.innerHTML = items
      .map(
        (d) => `
      <div class="decision-card sev-${escapeHtml(d.severity)}">
        <div class="decision-title">
          <strong>${escapeHtml(d.headline)}</strong>
          <span class="badge badge-${d.severity === "critical" ? "danger" : d.severity === "warning" ? "warning" : "info"}">${escapeHtml(d.category)}</span>
        </div>
        <div class="decision-meta"><strong>Why:</strong> ${escapeHtml(d.why)}</div>
        <div class="decision-meta"><strong>Affected:</strong> ${d.affected_facilities.map(escapeHtml).join(" | ")}</div>
        <div class="decision-action">Action: ${escapeHtml(d.recommended_action)}</div>
      </div>`
      )
      .join("");
  }

  /* ---------- 1. DASHBOARD ---------- */
  async function loadDashboard() {
    const data = await API.getDashboard(state.facilityId);
    state.today = data.today;
    document.getElementById("today-date").textContent = data.today;

    const k = data.kpis;
    document.getElementById("kpi-skus").textContent = k.total_skus;
    document.getElementById("kpi-units").textContent = k.total_usable_units;
    document.getElementById("kpi-expiry").textContent = `${k.expiring_soon_units} / ${k.expired_units}`;
    document.getElementById("kpi-stockouts").textContent = k.critical_stockouts;
    document.getElementById("kpi-transfers").textContent = k.redistribution_matches;

    Charts.renderDashboardCharts(data.charts);

    const high = data.charts.demand_comparison.high_demand || [];
    const low = data.charts.demand_comparison.least_bought || [];
    document.getElementById("demand-summary-lists").innerHTML = `
      <div>
        <strong>Highest Demand (Prioritize):</strong>
        <ul>${high.map((m) => `<li>${escapeHtml(m.name)} (${m.sold_30d} sold/30d)</li>`).join("")}</ul>
      </div>
      <div>
        <strong>Least Bought (Avoid Over-Stock):</strong>
        <ul>${low.map((m) => `<li>${escapeHtml(m.name)} (${m.sold_30d} sold/30d, ${m.usable_units}u left)</li>`).join("")}</ul>
      </div>
    `;

    renderDecisionCards("dashboard-decisions", data.top_decisions || []);
  }

  /* ---------- 2. INVENTORY ---------- */
  async function loadInventory() {
    const search = document.getElementById("inventory-search").value;
    const status = document.getElementById("inventory-filter").value;
    const data = await API.getInventory(state.facilityId, search, status);

    const tbody = document.getElementById("inventory-tbody");
    if (!data.items.length) {
      tbody.innerHTML = `<tr><td colspan="8" class="muted">No medicines found for this filter in the database.</td></tr>`;
      return;
    }

    tbody.innerHTML = data.items
      .map((item) => {
        const expText = item.earliest_expiry
          ? `${item.earliest_expiry} (${item.earliest_days_to_expiry < 0 ? `${Math.abs(item.earliest_days_to_expiry)}d ago` : `in ${item.earliest_days_to_expiry}d`})`
          : "No batches";

        const batchChips = item.batches
          .map((b) => {
            const cls = b.expiry_status === "expired" ? "chip-expired" : b.expiry_status === "critical" ? "chip-critical" : "";
            return `<span class="batch-chip ${cls}">${escapeHtml(b.batch_number)}: <strong>${b.quantity}</strong>u &bull; ${escapeHtml(b.expiry_date)} (${b.days_to_expiry}d)</span>`;
          })
          .join("");

        return `
          <tr>
            <td>
              <strong>${escapeHtml(item.name)}</strong>
              <div class="muted">${escapeHtml(item.generic_name)} &bull; <code>${escapeHtml(item.barcode)}</code></div>
              <div class="batch-chips">${batchChips}</div>
            </td>
            <td>${escapeHtml(item.category)}</td>
            <td>$${Number(item.unit_rate).toFixed(2)}</td>
            <td><strong>${item.usable_units}</strong> <span class="muted">(min ${item.min_stock_level})</span></td>
            <td>${item.expired_units > 0 ? `<span class="badge badge-danger">${item.expired_units}</span>` : "0"}</td>
            <td>${escapeHtml(expText)}</td>
            <td>${statusBadge(item.overall_status)}</td>
            <td>
              <div style="display:flex;gap:6px;flex-wrap:wrap;">
                <button class="btn btn-outline btn-sm" data-goto-in="${escapeHtml(item.barcode)}">+ In</button>
                <button class="btn btn-accent btn-sm" data-goto-out="${escapeHtml(item.barcode)}">Sell</button>
              </div>
            </td>
          </tr>`;
      })
      .join("");

    tbody.querySelectorAll("[data-goto-in]").forEach((btn) =>
      btn.addEventListener("click", () => switchView("stock-in", { barcode: btn.dataset.gotoIn }))
    );
    tbody.querySelectorAll("[data-goto-out]").forEach((btn) =>
      btn.addEventListener("click", () => switchView("stock-out", { barcode: btn.dataset.gotoOut }))
    );
  }

  /* ---------- 3. STOCK IN PAGE ---------- */
  function renderBatchListHtml(inv) {
    if (!inv || !inv.found) return `<p class="muted">New barcode &mdash; will be registered on submit.</p>`;
    const batchesHtml = inv.batches.length
      ? inv.batches
          .map(
            (b) => `
          <tr>
            <td><strong>${escapeHtml(b.batch_number)}</strong></td>
            <td>${b.quantity}</td>
            <td>${escapeHtml(b.expiry_date)}</td>
            <td>${b.days_to_expiry}d</td>
            <td>${statusBadge(b.expiry_status)}</td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="5" class="muted">No active batches at this facility.</td></tr>`;

    return `
      <div style="margin-bottom:12px;">
        <strong>${escapeHtml(inv.medicine.name)}</strong> (<code>${escapeHtml(inv.barcode)}</code>)
        <div class="muted">Usable: <strong>${inv.usable_units}</strong>u &bull; Expired: <strong>${inv.expired_units}</strong>u &bull; Rate: $${Number(inv.medicine.unit_rate).toFixed(2)}</div>
      </div>
      <div class="table-wrap">
        <table class="data-table">
          <thead><tr><th>Batch</th><th>Qty</th><th>Expiry</th><th>Days</th><th>Status</th></tr></thead>
          <tbody>${batchesHtml}</tbody>
        </table>
      </div>`;
  }

  async function loadStockInPage(prefillBarcode = "") {
    const items = await loadCatalogItems();
    const sel = document.getElementById("in-med-select");
    sel.innerHTML = `<option value="">-- Select medicine from database --</option>` +
      items.map((m) => `<option value="${escapeHtml(m.barcode)}">${escapeHtml(m.name)} (${escapeHtml(m.barcode)}) - ${m.usable_units}u</option>`).join("");

    const expInput = document.getElementById("in-expiry");
    if (!expInput.value) {
      const def = new Date();
      def.setMonth(def.getMonth() + 12);
      expInput.value = def.toISOString().slice(0, 10);
    }

    if (prefillBarcode) {
      document.getElementById("in-barcode").value = prefillBarcode;
      sel.value = prefillBarcode;
      await handleStockInLookup(prefillBarcode);
    }
  }

  async function handleStockInLookup(rawCode) {
    if (!rawCode) return;
    try {
      const res = await API.lookupBarcode(rawCode, state.facilityId);
      const infoBanner = document.getElementById("in-lookup-info");
      infoBanner.classList.remove("hidden");
      if (res.found && res.medicine) {
        document.getElementById("in-name").value = res.medicine.name;
        document.getElementById("in-generic").value = res.medicine.generic_name || "";
        document.getElementById("in-category").value = res.medicine.category;
        document.getElementById("in-rate").value = res.medicine.unit_rate;
        document.getElementById("in-min-stock").value = res.medicine.min_stock_level;
        document.getElementById("in-med-select").value = res.barcode;
        infoBanner.innerHTML = `Recognized <strong>${escapeHtml(res.medicine.name)}</strong> &mdash; Current usable stock: <strong>${res.usable_units}</strong> units.`;
      } else {
        if (res.parsed?.name) document.getElementById("in-name").value = res.parsed.name;
        if (res.parsed?.rate) document.getElementById("in-rate").value = res.parsed.rate;
        if (res.parsed?.expiry_date) document.getElementById("in-expiry").value = res.parsed.expiry_date;
        infoBanner.innerHTML = `New barcode <code>${escapeHtml(res.barcode)}</code> &mdash; Enter medicine details and units received.`;
      }
      document.getElementById("in-result-panel").innerHTML = renderBatchListHtml(res);
      document.getElementById("in-units").focus();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  /* ---------- 4. STOCK OUT PAGE ---------- */
  async function loadStockOutPage(prefillBarcode = "") {
    const items = await loadCatalogItems();
    const sel = document.getElementById("out-med-select");
    sel.innerHTML = `<option value="">-- Select medicine from active facility --</option>` +
      items.map((m) => `<option value="${escapeHtml(m.barcode)}">${escapeHtml(m.name)} (${m.usable_units}u usable)</option>`).join("");

    if (prefillBarcode) {
      document.getElementById("out-barcode").value = prefillBarcode;
      sel.value = prefillBarcode;
      await handleStockOutLookup(prefillBarcode);
    }
  }

  async function handleStockOutLookup(rawCode) {
    if (!rawCode) return;
    const preview = document.getElementById("out-preview");
    const receipt = document.getElementById("out-receipt-panel");
    try {
      const res = await API.lookupBarcode(rawCode, state.facilityId);
      preview.classList.remove("hidden");
      if (!res.found) {
        preview.innerHTML = `<div class="alert-line alert-danger">Barcode <code>${escapeHtml(rawCode)}</code> not found in SQLite catalog.</div>`;
        receipt.innerHTML = `<p class="muted">Register this medicine in Stock In first.</p>`;
        return;
      }

      document.getElementById("out-med-select").value = res.barcode;
      const warningsHtml = (res.expiry_warnings || [])
        .map((w) => `<div class="alert-line alert-${escapeHtml(w.level)}">${escapeHtml(w.message)}</div>`)
        .join("");

      const partnerHtml = res.partner_availability.length
        ? `<div class="alert-line alert-info">Partner Shops with Stock: ${res.partner_availability
            .map((p) => `${escapeHtml(p.facility_name)} (${p.usable_units}u, ${p.distance_km}km)`)
            .join(" | ")}</div>`
        : "";

      preview.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:center;gap:10px;">
          <div>
            <strong>${escapeHtml(res.medicine.name)}</strong>
            <div class="muted">Rate: $${Number(res.medicine.unit_rate).toFixed(2)} / unit</div>
          </div>
          <div>
            <span class="badge ${res.usable_units > 0 ? "badge-safe" : "badge-danger"}">Usable: ${res.usable_units}u</span>
            ${res.expired_units > 0 ? `<span class="badge badge-danger">Expired: ${res.expired_units}u</span>` : ""}
          </div>
        </div>
        ${warningsHtml}
        ${partnerHtml}
      `;
      receipt.innerHTML = `<h4>FEFO Deduction Queue (Earliest Expiry First)</h4>` + renderBatchListHtml(res);
      document.getElementById("out-units").focus();
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  /* ---------- 5. BARCODE SCANNER HUB ---------- */
  async function loadScannerPage(prefillBarcode = "") {
    const items = await loadCatalogItems();
    const chipsEl = document.getElementById("hub-db-chips");
    chipsEl.innerHTML = `<span class="muted" style="font-size:0.78rem;align-self:center;">Database Medicines:</span>` +
      items
        .map(
          (m) =>
            `<button type="button" class="chip-btn" data-hub-code="${escapeHtml(m.barcode)}">${escapeHtml(m.name)}</button>`
        )
        .join("");

    chipsEl.querySelectorAll("[data-hub-code]").forEach((btn) =>
      btn.addEventListener("click", () => {
        document.getElementById("hub-barcode").value = btn.dataset.hubCode;
        handleHubScan(btn.dataset.hubCode);
      })
    );

    if (prefillBarcode) {
      document.getElementById("hub-barcode").value = prefillBarcode;
      await handleHubScan(prefillBarcode);
    }
  }

  async function handleHubScan(rawCode) {
    if (!rawCode) return;
    const out = document.getElementById("hub-scan-result");
    try {
      const res = await API.lookupBarcode(rawCode, state.facilityId);
      if (!res.found) {
        out.innerHTML = `
          <div class="alert-line alert-warning">Barcode <code>${escapeHtml(res.barcode)}</code> is not registered yet.</div>
          <div style="margin-top:12px;">
            <button class="btn btn-primary btn-sm" id="btn-hub-register">Register via Stock In &rarr;</button>
          </div>`;
        document.getElementById("btn-hub-register").addEventListener("click", () =>
          switchView("stock-in", { barcode: rawCode })
        );
        return;
      }

      const warnings = (res.expiry_warnings || [])
        .map((w) => `<div class="alert-line alert-${escapeHtml(w.level)}">${escapeHtml(w.message)}</div>`)
        .join("");

      const partners = res.partner_availability.length
        ? res.partner_availability
            .map(
              (p) =>
                `<div class="shop-row"><span><strong>${escapeHtml(p.facility_name)}</strong> (${p.distance_km} km)</span><span><strong>${p.usable_units}u</strong> (exp ${escapeHtml(p.earliest_expiry || "-")})</span></div>`
            )
            .join("")
        : `<p class="muted">No partner facilities hold stock.</p>`;

      out.innerHTML = `
        <div style="display:flex;justify-content:space-between;align-items:flex-start;gap:12px;margin-bottom:12px;">
          <div>
            <h3>${escapeHtml(res.medicine.name)}</h3>
            <div class="muted">${escapeHtml(res.medicine.generic_name)} &bull; ${escapeHtml(res.medicine.category)} &bull; $${Number(res.medicine.unit_rate).toFixed(2)}</div>
          </div>
          <div style="display:flex;gap:6px;">
            <button class="btn btn-primary btn-sm" id="btn-hub-in">+ Stock In</button>
            <button class="btn btn-accent btn-sm" id="btn-hub-out">Sell (Stock Out)</button>
          </div>
        </div>
        ${warnings}
        ${renderBatchListHtml(res)}
        <h4 style="margin-top:14px;">Availability in Other Facilities</h4>
        <div class="shop-list">${partners}</div>
      `;

      document.getElementById("btn-hub-in").addEventListener("click", () =>
        switchView("stock-in", { barcode: res.barcode })
      );
      document.getElementById("btn-hub-out").addEventListener("click", () =>
        switchView("stock-out", { barcode: res.barcode })
      );
    } catch (err) {
      showToast(err.message, "error");
    }
  }

  /* ---------- 6. EXPIRY TRACKING ---------- */
  function renderExpiryTable() {
    const filter = document.getElementById("expiry-status-filter").value;
    const rows = state.expiryCache.filter((e) => filter === "all" || e.expiry_status === filter);
    const tbody = document.getElementById("expiry-tbody");

    if (!rows.length) {
      tbody.innerHTML = `<tr><td colspan="8" class="muted">No batches match this expiry filter.</td></tr>`;
      return;
    }

    tbody.innerHTML = rows
      .map(
        (e) => `
      <tr>
        <td><strong>${escapeHtml(e.medicine_name)}</strong><div class="muted">Batch ${escapeHtml(e.batch_number)} &bull; <code>${escapeHtml(e.barcode)}</code></div></td>
        <td><strong>${e.quantity}</strong></td>
        <td>${escapeHtml(e.expiry_date)}</td>
        <td>${e.days_to_expiry < 0 ? `${Math.abs(e.days_to_expiry)}d ago` : `in ${e.days_to_expiry}d`}</td>
        <td>$${e.value_at_risk.toFixed(2)}</td>
        <td>${statusBadge(e.expiry_status)}</td>
        <td>${escapeHtml(e.recommended_action)}</td>
        <td>
          ${
            e.expiry_status !== "expired"
              ? `<button class="btn btn-accent btn-sm" data-exp-sell="${escapeHtml(e.barcode)}">FEFO Sell</button>`
              : `<button class="btn btn-outline btn-sm" data-exp-restock="${escapeHtml(e.barcode)}">Restock</button>`
          }
        </td>
      </tr>`
      )
      .join("");

    tbody.querySelectorAll("[data-exp-sell]").forEach((b) =>
      b.addEventListener("click", () => switchView("stock-out", { barcode: b.dataset.expSell }))
    );
    tbody.querySelectorAll("[data-exp-restock]").forEach((b) =>
      b.addEventListener("click", () => switchView("stock-in", { barcode: b.dataset.expRestock }))
    );
  }

  async function loadExpiryPage() {
    const data = await API.getExpiryIntelligence(state.facilityId);
    state.expiryCache = data.items || [];

    let expired = 0;
    let critical = 0;
    let warning = 0;
    let value = 0;
    state.expiryCache.forEach((e) => {
      value += e.value_at_risk;
      if (e.expiry_status === "expired") expired += e.quantity;
      else if (e.expiry_status === "critical") critical += e.quantity;
      else if (e.expiry_status === "warning") warning += e.quantity;
    });

    document.getElementById("exp-kpi-expired").textContent = expired;
    document.getElementById("exp-kpi-critical").textContent = critical;
    document.getElementById("exp-kpi-warning").textContent = warning;
    document.getElementById("exp-kpi-value").textContent = `$${value.toFixed(2)}`;
    renderExpiryTable();
  }

  /* ---------- 7. NETWORK REDISTRIBUTION ---------- */
  async function loadNetworkPage() {
    const query = document.getElementById("network-search").value;
    const onlyAvail = document.getElementById("network-only-available").checked;

    const [netData, recsData, histData, items] = await Promise.all([
      API.searchNetwork(query, state.facilityId, onlyAvail),
      API.getRedistributionRecommendations(),
      API.getTransferHistory(),
      loadCatalogItems(),
    ]);

    // Populate manual transfer selects from real DB facilities & medicines
    const facOpts = state.facilities
      .map((f) => `<option value="${f.id}">${escapeHtml(f.name)}</option>`)
      .join("");
    document.getElementById("tr-from").innerHTML = facOpts;
    document.getElementById("tr-to").innerHTML = facOpts;
    if (state.facilities.length >= 2) {
      document.getElementById("tr-from").value = String(state.facilities[1].id);
      document.getElementById("tr-to").value = String(state.facilityId);
    }
    document.getElementById("tr-med").innerHTML = items
      .map((m) => `<option value="${m.medicine_id}">${escapeHtml(m.name)}</option>`)
      .join("");

    // Smart redistribution recommendations table
    const recs = recsData.items || [];
    const recsBody = document.getElementById("redistribution-recs-tbody");
    recsBody.innerHTML = recs.length
      ? recs
          .map(
            (r) => `
          <tr>
            <td><strong>${escapeHtml(r.medicine_name)}</strong></td>
            <td>${escapeHtml(r.from_facility_name)}</td>
            <td>${escapeHtml(r.to_facility_name)}</td>
            <td><strong>${r.recommended_qty}u</strong></td>
            <td>${r.distance_km} km / ${r.estimated_hours}h</td>
            <td>
              <span class="badge badge-${r.urgency === "Urgent" ? "danger" : "warning"}">${escapeHtml(r.urgency)}</span>
              ${r.saves_near_expiry ? '<span class="badge badge-info">Saves Near-Expiry</span>' : ""}
              <div class="muted" style="margin-top:4px;">${escapeHtml(r.reason)}</div>
            </td>
            <td>
              <button class="btn btn-primary btn-sm"
                data-exec-from="${r.from_facility_id}"
                data-exec-to="${r.to_facility_id}"
                data-exec-med="${r.medicine_id}"
                data-exec-qty="${r.recommended_qty}"
                data-exec-reason="${escapeHtml(r.reason)}">
                Execute Transfer
              </button>
            </td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="7" class="muted">No automated redistribution transfers needed right now.</td></tr>`;

    recsBody.querySelectorAll("[data-exec-med]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        try {
          const res = await API.executeRedistribution({
            from_facility_id: Number(btn.dataset.execFrom),
            to_facility_id: Number(btn.dataset.execTo),
            medicine_id: Number(btn.dataset.execMed),
            quantity: Number(btn.dataset.execQty),
            reason: btn.dataset.execReason,
          });
          showToast(res.message);
          await loadNetworkPage();
        } catch (err) {
          showToast(err.message, "error");
        }
      })
    );

    // Cross-facility availability grid
    const grid = document.getElementById("network-results");
    grid.innerHTML = netData.items.length
      ? netData.items
          .map((med) => {
            const currentShop = med.shops.find((s) => s.is_current_shop);
            const currentQty = currentShop ? currentShop.usable_units : 0;
            return `
            <div class="card">
              <div class="card-head">
                <div>
                  <h3>${escapeHtml(med.name)}</h3>
                  <div class="muted">${escapeHtml(med.category)} &bull; $${med.unit_rate.toFixed(2)} &bull; <code>${escapeHtml(med.barcode)}</code></div>
                </div>
                <span class="badge badge-info">Network: ${med.total_network_usable}u</span>
              </div>
              <div class="shop-list">
                ${med.shops
                  .map((s) => {
                    const canRequest = !s.is_current_shop && s.usable_units > 0;
                    const transferQty = Math.min(10, s.usable_units);
                    return `
                    <div class="shop-row ${s.is_current_shop ? "is-current" : ""}">
                      <div>
                        <strong>${escapeHtml(s.facility_name)}</strong> ${s.is_current_shop ? '<span class="badge badge-safe">Active</span>' : ""}
                        <div class="muted">${escapeHtml(s.location)} &bull; ${s.distance_km} km (${s.transport_hours}h)</div>
                        <div class="muted">${s.earliest_expiry ? `Earliest exp: ${escapeHtml(s.earliest_expiry)} (${s.days_to_expiry}d)` : "Out of stock"}</div>
                      </div>
                      <div style="text-align:right;">
                        <div><strong>${s.usable_units}</strong> units</div>
                        ${
                          canRequest
                            ? `<button class="btn btn-primary btn-sm" style="margin-top:4px;"
                                 data-req-med="${med.medicine_id}"
                                 data-req-from="${s.facility_id}"
                                 data-req-qty="${transferQty}">
                                 Get ${transferQty}u${currentQty <= 10 ? " (Urgent)" : ""}
                               </button>`
                            : ""
                        }
                      </div>
                    </div>`;
                  })
                  .join("")}
              </div>
            </div>`;
          })
          .join("")
      : `<div class="card muted">No medicines match this network search.</div>`;

    grid.querySelectorAll("[data-req-med]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        try {
          const res = await API.executeRedistribution({
            from_facility_id: Number(btn.dataset.reqFrom),
            to_facility_id: state.facilityId,
            medicine_id: Number(btn.dataset.reqMed),
            quantity: Number(btn.dataset.reqQty),
            reason: "Requested from Facility Network",
          });
          showToast(res.message);
          await loadNetworkPage();
        } catch (err) {
          showToast(err.message, "error");
        }
      })
    );

    const transfers = histData.transfers || [];
    document.getElementById("transfer-history-tbody").innerHTML = transfers.length
      ? transfers
          .map(
            (t) => `
          <tr>
            <td>${escapeHtml(t.created_at.replace("T", " "))}</td>
            <td><strong>${escapeHtml(t.medicine_name)}</strong></td>
            <td>${escapeHtml(t.from_facility_name)}</td>
            <td>${escapeHtml(t.to_facility_name)}</td>
            <td><strong>${t.quantity}</strong></td>
            <td>${escapeHtml(t.reason)}</td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="6" class="muted">No redistribution transfers executed yet.</td></tr>`;
  }

  /* ---------- 8. PROCUREMENT ---------- */
  async function loadProcurementPage() {
    const summary = await API.getIntelligenceSummary(state.facilityId);
    const proc = summary.procurement;
    const orders = summary.procurement_orders || [];

    document.getElementById("proc-budget-badge").textContent =
      `Est. Budget: $${proc.total_estimated_budget.toFixed(2)}`;

    const buyBody = document.getElementById("proc-buy-tbody");
    buyBody.innerHTML = proc.buy_recommendations.length
      ? proc.buy_recommendations
          .map(
            (p) => `
          <tr>
            <td><strong>${escapeHtml(p.medicine_name)}</strong><div class="muted">${escapeHtml(p.demand_tier)}</div></td>
            <td>${p.usable_units}u (${p.days_remaining}d)</td>
            <td>${p.daily_burn}/day</td>
            <td>${p.lead_time_days}d</td>
            <td><strong>${p.suggested_order_qty}u</strong></td>
            <td>$${p.estimated_cost.toFixed(2)}</td>
            <td><span class="badge badge-${p.priority === "Immediate Order" ? "danger" : "warning"}">${escapeHtml(p.priority)}</span></td>
            <td>
              <button class="btn btn-primary btn-sm" data-order-med="${p.medicine_id}" data-order-qty="${p.suggested_order_qty}">
                Approve Order
              </button>
            </td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="8" class="muted">No immediate purchase orders required.</td></tr>`;

    buyBody.querySelectorAll("[data-order-med]").forEach((btn) =>
      btn.addEventListener("click", async () => {
        try {
          await API.createProcurement({
            facility_id: state.facilityId,
            medicine_id: Number(btn.dataset.orderMed),
            suggested_qty: Number(btn.dataset.orderQty),
          });
          showToast(`Purchase order for ${btn.dataset.orderQty} units saved to SQLite.`);
          await loadProcurementPage();
        } catch (err) {
          showToast(err.message, "error");
        }
      })
    );

    document.getElementById("proc-least-tbody").innerHTML = proc.least_bought_advisories.length
      ? proc.least_bought_advisories
          .map(
            (lb) => `
          <tr>
            <td><strong>${escapeHtml(lb.medicine_name)}</strong></td>
            <td>${lb.sold_30d}</td>
            <td>${lb.usable_units}</td>
            <td>${lb.days_remaining >= 999 ? "999+" : lb.days_remaining}d</td>
            <td>${escapeHtml(lb.advice)}</td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="5" class="muted">No overstocked slow-movers detected.</td></tr>`;

    document.getElementById("proc-orders-tbody").innerHTML = orders.length
      ? orders
          .map(
            (o) => `
          <tr>
            <td>${escapeHtml(o.created_at.replace("T", " "))}</td>
            <td><strong>${escapeHtml(o.medicine_name)}</strong></td>
            <td>${o.suggested_qty}u</td>
            <td>$${Number(o.estimated_cost).toFixed(2)}</td>
            <td><span class="badge badge-safe">${escapeHtml(o.status)}</span></td>
          </tr>`
          )
          .join("")
      : `<tr><td colspan="5" class="muted">No purchase orders placed yet.</td></tr>`;
  }

  /* ---------- 9. INTELLIGENCE ---------- */
  async function loadIntelligencePage() {
    const [stockoutRes, decisionsRes] = await Promise.all([
      API.getStockoutPredictions(state.facilityId),
      API.getDecisionIntelligence(state.facilityId),
    ]);
    const stockoutItems = stockoutRes.items || [];
    const decisions = decisionsRes.items || [];

    Charts.renderIntelligenceCharts(stockoutItems);

    document.getElementById("intel-stockout-tbody").innerHTML = stockoutItems
      .map(
        (s) => `
      <tr>
        <td><strong>${escapeHtml(s.medicine_name)}</strong><div class="muted">Lead time: ${s.lead_time_days}d</div></td>
        <td>${s.usable_units} <span class="muted">(min ${s.min_stock_level})</span></td>
        <td>${s.daily_burn}/day <span class="muted">(${s.sold_30d}/30d)</span></td>
        <td>${escapeHtml(s.demand_tier)}</td>
        <td><strong>${s.days_remaining >= 999 ? "999+" : s.days_remaining}d</strong></td>
        <td>${escapeHtml(s.predicted_stockout_date || "Stable")}</td>
        <td>${statusBadge(s.stockout_risk)}</td>
        <td>${
          s.partner_backups.length
            ? s.partner_backups
                .map((p) => `${escapeHtml(p.facility_name)} (${p.usable_units}u, ${p.distance_km}km)`)
                .join("<br>")
            : '<span class="muted">None</span>'
        }</td>
      </tr>`
      )
      .join("");

    renderDecisionCards("intel-decisions-stack", decisions);
  }

  /* ---------- GLOBAL EVENTS ---------- */
  function bindEvents() {
    document.getElementById("btn-mobile-menu").addEventListener("click", () => toggleMobileSidebar(true));
    document.getElementById("btn-close-sidebar").addEventListener("click", () => toggleMobileSidebar(false));
    document.getElementById("sidebar-backdrop").addEventListener("click", () => toggleMobileSidebar(false));

    document.querySelectorAll(".nav-item").forEach((btn) =>
      btn.addEventListener("click", () => switchView(btn.dataset.view))
    );
    document.querySelectorAll("[data-goto]").forEach((btn) =>
      btn.addEventListener("click", () => switchView(btn.dataset.goto))
    );

    document.getElementById("facility-select").addEventListener("change", (e) => {
      state.facilityId = Number(e.target.value);
      refreshActiveView();
    });

    document.getElementById("btn-refresh-dashboard").addEventListener("click", () => loadDashboard());
    document.getElementById("inventory-search").addEventListener("input", () => loadInventory());
    document.getElementById("inventory-filter").addEventListener("change", () => loadInventory());
    document.getElementById("expiry-status-filter").addEventListener("change", () => renderExpiryTable());

    document.getElementById("network-search").addEventListener("input", () => loadNetworkPage());
    document.getElementById("network-only-available").addEventListener("change", () => loadNetworkPage());

    document.getElementById("btn-add-facility").addEventListener("click", () => {
      document.getElementById("add-facility-panel").classList.toggle("hidden");
    });

    document.getElementById("form-add-facility").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        await API.createFacility({
          name: document.getElementById("fac-name").value,
          location: document.getElementById("fac-location").value,
          distance_km: Number(document.getElementById("fac-distance").value),
          transport_hours: Number(document.getElementById("fac-hours").value),
          contact: document.getElementById("fac-contact").value,
        });
        e.target.reset();
        document.getElementById("add-facility-panel").classList.add("hidden");
        await loadFacilities();
        await loadNetworkPage();
        showToast("Partner facility registered in database.");
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    document.getElementById("form-manual-transfer").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await API.executeRedistribution({
          from_facility_id: Number(document.getElementById("tr-from").value),
          to_facility_id: Number(document.getElementById("tr-to").value),
          medicine_id: Number(document.getElementById("tr-med").value),
          quantity: Number(document.getElementById("tr-qty").value),
          reason: document.getElementById("tr-reason").value.trim() || "Manual transfer",
        });
        showToast(res.message);
        await loadNetworkPage();
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    // Stock In bindings
    const inBarcode = document.getElementById("in-barcode");
    Scanner.bindBarcodeInput(inBarcode, handleStockInLookup);
    document.getElementById("btn-lookup-in").addEventListener("click", () => handleStockInLookup(inBarcode.value.trim()));
    document.getElementById("in-med-select").addEventListener("change", (e) => {
      if (e.target.value) {
        inBarcode.value = e.target.value;
        handleStockInLookup(e.target.value);
      }
    });
    document.getElementById("btn-cam-in").addEventListener("click", () =>
      Scanner.toggleCamera(
        "reader-in",
        (code) => {
          inBarcode.value = code;
          handleStockInLookup(code);
        },
        (msg) => showToast(msg, "warn")
      )
    );
    document.getElementById("btn-reset-in-form").addEventListener("click", () => {
      document.getElementById("in-lookup-info").classList.add("hidden");
    });
    document.getElementById("form-stock-in").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await API.stockIn({
          facility_id: state.facilityId,
          barcode: inBarcode.value.trim(),
          name: document.getElementById("in-name").value.trim(),
          generic_name: document.getElementById("in-generic").value.trim(),
          category: document.getElementById("in-category").value.trim(),
          rate: Number(document.getElementById("in-rate").value),
          expiry_date: document.getElementById("in-expiry").value,
          units: Number(document.getElementById("in-units").value),
          batch_number: document.getElementById("in-batch").value.trim(),
          min_stock_level: Number(document.getElementById("in-min-stock").value || 25),
        });
        showToast(res.message);
        document.getElementById("in-result-panel").innerHTML =
          `<div class="alert-line alert-safe">${escapeHtml(res.message)}</div>` +
          renderBatchListHtml(res.inventory);
        document.getElementById("in-units").value = "";
        document.getElementById("in-batch").value = "";
        await loadStockInPage();
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    // Stock Out bindings
    const outBarcode = document.getElementById("out-barcode");
    Scanner.bindBarcodeInput(outBarcode, handleStockOutLookup);
    document.getElementById("btn-lookup-out").addEventListener("click", () => handleStockOutLookup(outBarcode.value.trim()));
    document.getElementById("out-med-select").addEventListener("change", (e) => {
      if (e.target.value) {
        outBarcode.value = e.target.value;
        handleStockOutLookup(e.target.value);
      }
    });
    document.getElementById("btn-cam-out").addEventListener("click", () =>
      Scanner.toggleCamera(
        "reader-out",
        (code) => {
          outBarcode.value = code;
          handleStockOutLookup(code);
        },
        (msg) => showToast(msg, "warn")
      )
    );
    document.getElementById("form-stock-out").addEventListener("submit", async (e) => {
      e.preventDefault();
      try {
        const res = await API.stockOut({
          facility_id: state.facilityId,
          barcode: outBarcode.value.trim(),
          units: Number(document.getElementById("out-units").value),
          notes: document.getElementById("out-notes").value.trim(),
        });
        showToast(res.message);
        (res.expiry_warnings || []).forEach((w) => showToast(w, "warn"));
        if (res.low_stock_alert) showToast(res.low_stock_alert, "warn");

        const batchSummary = (res.deducted_batches || [])
          .map((b) => `<li>Batch <strong>${escapeHtml(b.batch_number)}</strong>: -${b.deducted}u (exp ${escapeHtml(b.expiry_date)}, ${b.days_to_expiry}d left)</li>`)
          .join("");
        const warnHtml = (res.expiry_warnings || [])
          .map((w) => `<div class="alert-line alert-warning">${escapeHtml(w)}</div>`)
          .join("");
        const lowHtml = res.low_stock_alert
          ? `<div class="alert-line alert-danger">${escapeHtml(res.low_stock_alert)}</div>`
          : "";

        document.getElementById("out-receipt-panel").innerHTML = `
          <div class="alert-line alert-safe">${escapeHtml(res.message)}</div>
          ${warnHtml}${lowHtml}
          <h4 style="margin-top:10px;">FEFO Batches Deducted</h4>
          <ul>${batchSummary}</ul>
          ${renderBatchListHtml(res.inventory)}
        `;
        await handleStockOutLookup(outBarcode.value.trim());
        await loadStockOutPage();
      } catch (err) {
        showToast(err.message, "error");
      }
    });

    // Barcode Scanner Hub bindings
    const hubBarcode = document.getElementById("hub-barcode");
    Scanner.bindBarcodeInput(hubBarcode, handleHubScan);
    document.getElementById("btn-hub-lookup").addEventListener("click", () => handleHubScan(hubBarcode.value.trim()));
    document.getElementById("btn-cam-hub").addEventListener("click", () =>
      Scanner.toggleCamera(
        "reader-hub",
        (code) => {
          hubBarcode.value = code;
          handleHubScan(code);
        },
        (msg) => showToast(msg, "warn")
      )
    );

    document.getElementById("btn-reset-demo").addEventListener("click", async () => {
      try {
        await API.resetDemo();
        await loadFacilities();
        await refreshActiveView();
        showToast("Database seeded data restored.");
      } catch (err) {
        showToast(err.message, "error");
      }
    });
  }

  async function init() {
    bindEvents();
    await loadFacilities();
    await loadDashboard();
  }

  document.addEventListener("DOMContentLoaded", () => {
    init().catch((err) => showToast(err.message, "error"));
  });
})();
