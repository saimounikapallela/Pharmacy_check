/** Dashboard, procurement plan and stockout intelligence views. */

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

/** Read the Chart.js renderer lazily so a failed bundle cannot break this module. */
const charts = () => window.PharmacyCharts;

/* ---------- Dashboard ---------- */

/** Load every dashboard KPI, chart and decision card. */
export async function loadDashboard() {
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

  charts()?.renderDashboardCharts(data.charts);
  renderDemandLists(
    data.charts.demand_comparison.high_demand || [],
    data.charts.demand_comparison.least_bought || []
  );
  renderDecisionCards("dashboard-decisions", data.top_decisions || []);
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
 * Render the row of KPI signal chips.
 * @param {Record<string, any>} kpis
 */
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

/**
 * Render highest-demand and least-bought lists.
 * @param {Array<Record<string, any>>} high
 * @param {Array<Record<string, any>>} low
 */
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

/**
 * Severity badge for a decision card.
 * @param {string} severity
 * @param {string} category
 * @returns {string}
 */
function decisionBadge(severity, category) {
  const className =
    severity === "critical" ? "badge-danger" : severity === "warning" ? "badge-warning" : "badge-info";
  return `<span class="badge ${className}">${escapeHtml(category)}</span>`;
}

/**
 * Render decision intelligence cards into a target container.
 * @param {string} targetId
 * @param {Array<Record<string, any>>} items
 */
export function renderDecisionCards(targetId, items) {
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

/* ---------- Procurement ---------- */

/** Load the procurement plan, saved orders and least-bought advisories. */
export async function loadProcurementPage() {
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
  $("proc-planned").textContent = integer(buys.filter((item) => item.priority !== "Immediate Order").length);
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

/** Load stockout predictions, risk chips, the forecast table and decisions. */
export async function loadIntelligencePage() {
  const [stockoutResponse, decisionsResponse] = await Promise.all([
    API.getStockoutPredictions(state.facilityId),
    API.getDecisionIntelligence(state.facilityId),
  ]);
  const stockoutItems = stockoutResponse.items || [];
  const decisions = decisionsResponse.items || [];

  charts()?.renderIntelligenceCharts(stockoutItems);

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

/** Bind controls that belong to the dashboard and intelligence views. */
export function initIntelligenceEvents() {
  $("btn-refresh-dashboard").addEventListener("click", () => {
    loadDashboard().catch((error) => showToast(error.message, "error"));
  });
}
