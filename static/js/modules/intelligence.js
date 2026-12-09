/**
 * Dashboard, procurement plan and stockout intelligence views.
 *
 * Each view fetches one payload, renders pre-escaped markup and binds its row
 * buttons. Markup builders take a single row so they stay short and testable.
 */

import { state } from "./state.js";
import {
  $,
  animateValue,
  coverLabel,
  escapeHtml,
  fmtDate,
  integer,
  money,
  statusBadge,
} from "./dom.js";
import { showToast } from "./alerts.js";

const API = window.PharmacyAPI;

/**
 * Read the Chart.js renderer lazily so a failed bundle cannot break this module.
 * @returns {typeof window.PharmacyCharts}
 */
const charts = () => window.PharmacyCharts;

/* ---------- Dashboard ---------- */

/**
 * Write the hero card (facility name, health ring, value at risk, next stockout).
 * @param {Record<string, any>} data Dashboard payload.
 * @returns {void}
 */
function renderHero(data) {
  const kpis = data.kpis;
  $("hero-facility-name").textContent = data.facility_name;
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
    return;
  }
  $("hero-next-name").textContent = "No shortage forecast";
  $("hero-next-note").textContent = "Every SKU has cover beyond its warning line.";
}

/**
 * Animate the six dashboard KPI counters.
 * @param {Record<string, any>} kpis
 * @returns {void}
 */
function renderKpiCounters(kpis) {
  animateValue($("kpi-facilities"), kpis.network_facilities);
  animateValue($("kpi-units"), kpis.total_usable_units);
  animateValue($("kpi-expiry"), kpis.expiry_alerts);
  animateValue($("kpi-stockouts"), kpis.critical_stockouts);
  animateValue($("kpi-surplus"), kpis.surplus_units);
  animateValue($("kpi-transfers"), kpis.redistribution_matches);
}

/**
 * Write the small notes under the KPI counters.
 * @param {Record<string, any>} kpis
 * @returns {void}
 */
function renderKpiNotes(kpis) {
  $("kpi-units-note").textContent = `${kpis.total_skus} active SKUs · ${money(
    kpis.supply_value
  )} on hand`;
  $("kpi-expiry-note").textContent = `${integer(kpis.expiring_soon_units)} units ≤30d · ${integer(
    kpis.expired_units
  )} expired`;
  $("kpi-stockouts-note").textContent = `${kpis.warning_stockouts} more on warning`;
}

/**
 * Update the sidebar badges for expiry alerts and redistribution matches.
 * @param {Record<string, any>} kpis
 * @returns {void}
 */
function renderNavBadges(kpis) {
  $("nav-badge-expiry").textContent = kpis.expiry_alerts;
  $("nav-badge-expiry").hidden = kpis.expiry_alerts === 0;
  $("nav-badge-network").textContent = kpis.redistribution_matches;
  $("nav-badge-network").hidden = kpis.redistribution_matches === 0;
}

/**
 * Footer summary for the consumption trend chart.
 * @param {number[]} values
 * @returns {string}
 */
function trendFoot(values) {
  const total = values.reduce((sum, value) => sum + value, 0);
  const average = values.length ? Math.round(total / values.length) : 0;
  return `${integer(total)} units dispensed in 14 days · ${average}/day average`;
}

/**
 * Build the KPI signal chips.
 * @param {Record<string, any>} kpis
 * @returns {string[]}
 */
function signalChips(kpis) {
  const signals = [];
  if (kpis.critical_stockouts > 0) {
    const plural = kpis.critical_stockouts === 1 ? "" : "s";
    signals.push(
      `<span class="signal is-critical"><span class="signal-dot"></span>${kpis.critical_stockouts} critical stockout${plural}</span>`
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
  return signals;
}

/**
 * Render the row of KPI signal chips.
 * @param {Record<string, any>} kpis
 * @returns {void}
 */
function renderSignals(kpis) {
  const container = $("dashboard-signals");
  if (!container) return;
  container.innerHTML = signalChips(kpis).join("");
}

/**
 * Build one demand column (highest demand or least bought).
 * @param {{ heading: string, markClass: string, empty: string, rows: string[] }} options
 * @returns {string}
 */
function demandColumnHtml(options) {
  const body = options.rows.length
    ? options.rows.join("")
    : `<p class="muted">${options.empty}</p>`;
  return `
      <div class="demand-col">
        <div class="demand-col-head"><span class="demand-mark ${options.markClass}"></span>${options.heading}</div>
        ${body}
      </div>`;
}

/**
 * Render highest-demand and least-bought lists.
 * @param {Array<Record<string, any>>} high
 * @param {Array<Record<string, any>>} low
 * @returns {void}
 */
function renderDemandLists(high, low) {
  const container = $("demand-summary-lists");
  if (!container) return;
  const highRows = high.map(
    (item) =>
      `<div class="demand-item"><span>${escapeHtml(item.name)}</span><strong>${integer(
        item.sold_30d
      )} sold</strong></div>`
  );
  const lowRows = low.map(
    (item) =>
      `<div class="demand-item"><span>${escapeHtml(item.name)}</span><strong>${integer(
        item.usable_units
      )}u left</strong></div>`
  );
  container.innerHTML = `${demandColumnHtml({
    heading: "Highest demand",
    markClass: "is-high",
    empty: "No dispensing history.",
    rows: highRows,
  })}${demandColumnHtml({
    heading: "Least bought",
    markClass: "is-low",
    empty: "No slow movers detected.",
    rows: lowRows,
  })}`;
}

/**
 * Severity badge for a decision card.
 * @param {string} severity
 * @param {string} category
 * @returns {string}
 */
function decisionBadge(severity, category) {
  const className =
    severity === "critical"
      ? "badge-danger"
      : severity === "warning"
        ? "badge-warning"
        : "badge-info";
  return `<span class="badge ${className}">${escapeHtml(category)}</span>`;
}

/**
 * Build the evidence grid for a decision card.
 * @param {Array<Record<string, any>>} evidence
 * @returns {string}
 */
function evidenceGridHtml(evidence) {
  if (!Array.isArray(evidence) || !evidence.length) return "";
  const items = evidence
    .map(
      (item) =>
        `<span class="evidence-item">${escapeHtml(item.label)}: <strong>${escapeHtml(
          item.value
        )}</strong></span>`
    )
    .join("");
  return `<div class="evidence-grid">${items}</div>`;
}

/**
 * Build one decision card.
 * @param {Record<string, any>} decision
 * @returns {string}
 */
function decisionCardHtml(decision) {
  const impact = decision.impact
    ? `<div class="decision-impact">${escapeHtml(decision.impact)}</div>`
    : "";
  const affected = escapeHtml((decision.affected_facilities || []).join(" · "));
  return `
      <article class="decision-card sev-${escapeHtml(decision.severity)}">
        <div class="decision-top">
          <div class="decision-title">${escapeHtml(decision.headline)}</div>
          ${decisionBadge(decision.severity, decision.category)}
        </div>
        <div class="decision-why">${escapeHtml(decision.why)}</div>
        ${evidenceGridHtml(decision.evidence)}
        <div class="decision-action"><strong>Recommended action</strong>${escapeHtml(
          decision.recommended_action
        )}</div>
        ${impact}
        <div class="decision-meta">Affected: ${affected}</div>
      </article>`;
}

/**
 * Render decision intelligence cards into a target container.
 * @param {string} targetId
 * @param {Array<Record<string, any>>} items
 * @returns {void}
 */
export function renderDecisionCards(targetId, items) {
  const container = $(targetId);
  if (!container) return;
  if (!items.length) {
    container.innerHTML = `<div class="empty-state"><svg class="icon"><use href="#i-shield"></use></svg><p>No active supply or expiry risks detected for this facility.</p></div>`;
    return;
  }
  container.innerHTML = items.map(decisionCardHtml).join("");
}

/**
 * Load every dashboard KPI, chart and decision card.
 * @returns {Promise<void>}
 */
export async function loadDashboard() {
  const data = await API.getDashboard(state.facilityId);
  const kpis = data.kpis;
  state.today = data.today;
  state.facilityName = data.facility_name;
  state.currency = data.currency || state.currency;
  $("today-date").textContent = data.today;

  renderHero(data);
  renderKpiCounters(kpis);
  renderKpiNotes(kpis);
  renderSignals(kpis);
  $("trend-foot").textContent = trendFoot(data.charts.consumption_trend.values);
  renderNavBadges(kpis);

  charts()?.renderDashboardCharts(data.charts);
  renderDemandLists(
    data.charts.demand_comparison.high_demand || [],
    data.charts.demand_comparison.least_bought || []
  );
  renderDecisionCards("dashboard-decisions", data.top_decisions || []);
}

/* ---------- Procurement ---------- */

/**
 * Write the procurement KPI counters and budget badge.
 * @param {Record<string, any>} procurement
 * @param {Array<Record<string, any>>} buys
 * @param {Array<Record<string, any>>} least
 * @returns {void}
 */
function renderProcurementStats(procurement, buys, least) {
  $("proc-budget-badge").textContent = `Est. budget: ${money(
    procurement.total_estimated_budget
  )}`;
  $("proc-count").textContent = integer(buys.length);
  $("proc-immediate").textContent = integer(
    buys.filter((item) => item.priority === "Immediate Order").length
  );
  $("proc-planned").textContent = integer(
    buys.filter((item) => item.priority !== "Immediate Order").length
  );
  $("proc-least").textContent = integer(least.length);
}

/**
 * Build one purchase recommendation row.
 * @param {Record<string, any>} item
 * @returns {string}
 */
function buyRowHtml(item) {
  const coverDays = Math.min(item.days_remaining >= 999 ? 365 : item.days_remaining, 60);
  const pct = Math.max(4, Math.round((coverDays / 60) * 100));
  const isCritical = item.priority === "Immediate Order";
  return `
          <tr>
            <td>
              <span class="cell-title">${escapeHtml(item.medicine_name)}</span>
              <div class="cell-sub">${escapeHtml(item.demand_tier)} · reorder point ${integer(
                item.reorder_point
              )}u</div>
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
}

/**
 * Approve one purchase order, then reload the plan.
 * @param {HTMLButtonElement} button
 * @returns {Promise<void>}
 */
async function approveOrder(button) {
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
}

/**
 * Build one "least bought" advisory row.
 * @param {Record<string, any>} item
 * @returns {string}
 */
function leastBoughtRowHtml(item) {
  return `
        <tr>
          <td><span class="cell-title">${escapeHtml(item.medicine_name)}</span></td>
          <td>${integer(item.sold_30d)}</td>
          <td>${integer(item.usable_units)}u</td>
          <td>${coverLabel(item.days_remaining)}</td>
          <td><span class="small">${escapeHtml(item.advice)}</span></td>
        </tr>`;
}

/**
 * Build one saved purchase order row.
 * @param {Record<string, any>} order
 * @returns {string}
 */
function orderRowHtml(order) {
  return `
        <tr>
          <td><span class="small">${escapeHtml(String(order.created_at).replace("T", " "))}</span></td>
          <td><strong>${escapeHtml(order.medicine_name)}</strong></td>
          <td>${integer(order.suggested_qty)}u</td>
          <td>${money(order.estimated_cost)}</td>
          <td><span class="badge badge-safe">${escapeHtml(order.status)}</span></td>
        </tr>`;
}

/**
 * Load the procurement plan, saved orders and least-bought advisories.
 * @returns {Promise<void>}
 */
export async function loadProcurementPage() {
  const summary = await API.getIntelligenceSummary(state.facilityId);
  const procurement = summary.procurement;
  const orders = summary.procurement_orders || [];
  const buys = procurement.buy_recommendations || [];
  const least = procurement.least_bought_advisories || [];

  renderProcurementStats(procurement, buys, least);

  const buyBody = $("proc-buy-tbody");
  buyBody.innerHTML = buys.length
    ? buys.map(buyRowHtml).join("")
    : `<tr><td colspan="8" class="table-empty">No purchase orders are required right now.</td></tr>`;
  buyBody
    .querySelectorAll("[data-order-med]")
    .forEach((button) => button.addEventListener("click", () => approveOrder(button)));

  $("proc-least-tbody").innerHTML = least.length
    ? least.map(leastBoughtRowHtml).join("")
    : `<tr><td colspan="5" class="table-empty">No overstocked slow movers detected.</td></tr>`;

  $("proc-orders-tbody").innerHTML = orders.length
    ? orders.map(orderRowHtml).join("")
    : `<tr><td colspan="5" class="table-empty">No purchase orders placed yet.</td></tr>`;
}

/* ---------- Intelligence ---------- */

/**
 * Build the partner backup list for one stockout row.
 * @param {Record<string, any>} item
 * @returns {string}
 */
function partnerBackupsHtml(item) {
  if (!item.partner_backups.length) {
    return `<span class="muted">No surplus partner</span>`;
  }
  return item.partner_backups
    .slice(0, 3)
    .map(
      (partner) =>
        `<div class="small">${escapeHtml(partner.facility_name)} · ${integer(
          partner.usable_units
        )}u · ${partner.distance_km} km</div>`
    )
    .join("");
}

/**
 * Build one stockout forecast row.
 * @param {Record<string, any>} item
 * @returns {string}
 */
function stockoutRowHtml(item) {
  return `
        <tr>
          <td>
            <span class="cell-title">${escapeHtml(item.medicine_name)}</span>
            <div class="cell-sub">${escapeHtml(item.category)} · lead time ${item.lead_time_days}d</div>
          </td>
          <td>${integer(item.usable_units)} <span class="muted">(min ${integer(
            item.min_stock_level
          )})</span></td>
          <td>${item.daily_burn}/day <span class="muted">(${integer(
            item.sold_30d
          )}/30d)</span></td>
          <td><span class="badge badge-neutral">${escapeHtml(item.demand_tier)}</span></td>
          <td>
            <strong>${coverLabel(item.days_remaining)}</strong>
            <div class="risk-meter"><span style="width:${item.risk_score}%"></span></div>
            <span class="meter-caption">risk score ${item.risk_score}/100</span>
          </td>
          <td>${item.predicted_stockout_date ? fmtDate(item.predicted_stockout_date) : "Stable"}</td>
          <td>${statusBadge(item.stockout_risk)}<div class="cell-sub">${escapeHtml(
            item.risk_reason
          )}</div></td>
          <td>${partnerBackupsHtml(item)}</td>
        </tr>`;
}

/**
 * Count the four stockout risk bands.
 * @param {Array<Record<string, any>>} items
 * @returns {{ critical: number, warning: number, watch: number, healthy: number }}
 */
function riskCounts(items) {
  const counts = { critical: 0, warning: 0, watch: 0, healthy: 0 };
  items.forEach((item) => {
    if (counts[item.stockout_risk] !== undefined) counts[item.stockout_risk] += 1;
  });
  return counts;
}

/**
 * Render the four risk chips above the forecast table.
 * @param {Array<Record<string, any>>} items
 * @returns {void}
 */
function renderRiskChips(items) {
  const counts = riskCounts(items);
  $("intel-risk-chips").innerHTML = `
      <span class="risk-chip is-critical"><i></i>${counts.critical} critical</span>
      <span class="risk-chip is-warning"><i></i>${counts.warning} warning</span>
      <span class="risk-chip is-watch"><i></i>${counts.watch} watch</span>
      <span class="risk-chip is-healthy"><i></i>${counts.healthy} healthy</span>`;
}

/**
 * Load stockout predictions, risk chips, the forecast table and decisions.
 * @returns {Promise<void>}
 */
export async function loadIntelligencePage() {
  const [stockoutResponse, decisionsResponse] = await Promise.all([
    API.getStockoutPredictions(state.facilityId),
    API.getDecisionIntelligence(state.facilityId),
  ]);
  const stockoutItems = stockoutResponse.items || [];
  const decisions = decisionsResponse.items || [];

  charts()?.renderIntelligenceCharts(stockoutItems);
  renderRiskChips(stockoutItems);

  const tbody = $("intel-stockout-tbody");
  tbody.innerHTML = stockoutItems.length
    ? stockoutItems.map(stockoutRowHtml).join("")
    : `<tr><td colspan="8" class="table-empty">No stockout forecast available.</td></tr>`;

  renderDecisionCards("intel-decisions-stack", decisions);
}

/**
 * Bind controls that belong to the dashboard and intelligence views.
 * @returns {void}
 */
export function initIntelligenceEvents() {
  $("btn-refresh-dashboard").addEventListener("click", () => {
    loadDashboard().catch((error) => showToast(error.message, "error"));
  });
}
