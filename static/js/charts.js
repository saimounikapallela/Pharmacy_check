/* Chart.js visualizations for Dashboard and Intelligence views */

window.PharmacyCharts = (() => {
  const instances = {};

  function destroyIfExists(key) {
    if (instances[key]) {
      instances[key].destroy();
      delete instances[key];
    }
  }

  function renderFallback(canvasId, labels, values) {
    const canvas = document.getElementById(canvasId);
    if (!canvas || !canvas.parentElement) return;
    const total = Math.max(1, values.reduce((a, b) => a + b, 0));
    canvas.parentElement.innerHTML = labels
      .map((lbl, idx) => {
        const pct = Math.round((values[idx] / total) * 100);
        return `<div style="margin-bottom:8px;font-size:0.84rem;">
          <div style="display:flex;justify-content:space-between;"><span>${lbl}</span><strong>${values[idx]} (${pct}%)</strong></div>
          <div style="height:8px;background:#e2e8f0;border-radius:99px;overflow:hidden;">
            <div style="width:${pct}%;height:100%;background:#0d9488;"></div>
          </div>
        </div>`;
      })
      .join("");
  }

  function renderDashboardCharts(chartsData) {
    if (typeof window.Chart === "undefined") {
      renderFallback("chart-expiry-pie", chartsData.expiry_pie.labels, chartsData.expiry_pie.values);
      renderFallback("chart-demand-pie", chartsData.demand_pie.labels, chartsData.demand_pie.values);
      return;
    }

    destroyIfExists("expiryPie");
    const expiryCtx = document.getElementById("chart-expiry-pie");
    if (expiryCtx) {
      instances.expiryPie = new window.Chart(expiryCtx, {
        type: "doughnut",
        data: {
          labels: chartsData.expiry_pie.labels,
          datasets: [
            {
              data: chartsData.expiry_pie.values,
              backgroundColor: ["#16a34a", "#f59e0b", "#ea580c", "#dc2626"],
              borderWidth: 2,
              borderColor: "#ffffff",
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: {
            legend: { position: "bottom", labels: { boxWidth: 12, font: { size: 11 } } },
          },
        },
      });
    }

    destroyIfExists("demandPie");
    const demandCtx = document.getElementById("chart-demand-pie");
    if (demandCtx) {
      instances.demandPie = new window.Chart(demandCtx, {
        type: "pie",
        data: {
          labels: chartsData.demand_pie.labels,
          datasets: [
            {
              data: chartsData.demand_pie.values,
              backgroundColor: ["#0d9488", "#0284c7", "#94a3b8"],
              borderWidth: 2,
              borderColor: "#ffffff",
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: {
            legend: { position: "bottom", labels: { boxWidth: 12, font: { size: 11 } } },
          },
        },
      });
    }

    destroyIfExists("trend");
    const trendCtx = document.getElementById("chart-trend");
    if (trendCtx) {
      instances.trend = new window.Chart(trendCtx, {
        type: "line",
        data: {
          labels: chartsData.consumption_trend.labels,
          datasets: [
            {
              label: "Units Sold",
              data: chartsData.consumption_trend.values,
              borderColor: "#0284c7",
              backgroundColor: "rgba(2, 132, 199, 0.12)",
              fill: true,
              tension: 0.3,
              pointRadius: 3,
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: { legend: { display: false } },
          scales: { y: { beginAtZero: true } },
        },
      });
    }

    destroyIfExists("demandBar");
    const barCtx = document.getElementById("chart-demand-bar");
    if (barCtx) {
      const high = chartsData.demand_comparison.high_demand || [];
      const low = chartsData.demand_comparison.least_bought || [];
      const combined = [...high, ...low];
      instances.demandBar = new window.Chart(barCtx, {
        type: "bar",
        data: {
          labels: combined.map((m) => m.name),
          datasets: [
            {
              label: "30-Day Units Sold",
              data: combined.map((m) => m.sold_30d),
              backgroundColor: combined.map((_m, idx) => (idx < high.length ? "#0d9488" : "#f59e0b")),
              borderRadius: 6,
            },
            {
              label: "Current Usable Stock",
              data: combined.map((m) => m.usable_units),
              backgroundColor: "#cbd5e1",
              borderRadius: 6,
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: { legend: { position: "bottom", labels: { boxWidth: 12 } } },
          scales: {
            x: { ticks: { maxRotation: 30, minRotation: 20, font: { size: 10 } } },
            y: { beginAtZero: true },
          },
        },
      });
    }
  }

  function renderIntelligenceCharts(stockoutItems) {
    const counts = { critical: 0, warning: 0, watch: 0, healthy: 0 };
    stockoutItems.forEach((s) => {
      if (counts[s.stockout_risk] !== undefined) counts[s.stockout_risk] += 1;
    });

    if (typeof window.Chart === "undefined") {
      renderFallback(
        "chart-intel-risk",
        ["Critical (<=7d)", "Warning (<=14d)", "Watch (<=30d)", "Healthy (>30d)"],
        [counts.critical, counts.warning, counts.watch, counts.healthy]
      );
      return;
    }

    destroyIfExists("intelRisk");
    const riskCtx = document.getElementById("chart-intel-risk");
    if (riskCtx) {
      instances.intelRisk = new window.Chart(riskCtx, {
        type: "doughnut",
        data: {
          labels: ["Critical (<=7d)", "Warning (<=14d)", "Watch (<=30d)", "Healthy (>30d)"],
          datasets: [
            {
              data: [counts.critical, counts.warning, counts.watch, counts.healthy],
              backgroundColor: ["#dc2626", "#f59e0b", "#0284c7", "#16a34a"],
              borderWidth: 2,
              borderColor: "#ffffff",
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: { legend: { position: "bottom", labels: { boxWidth: 12 } } },
        },
      });
    }

    destroyIfExists("intelCover");
    const coverCtx = document.getElementById("chart-intel-cover");
    if (coverCtx) {
      const topAtRisk = stockoutItems.slice(0, 7);
      instances.intelCover = new window.Chart(coverCtx, {
        type: "bar",
        data: {
          labels: topAtRisk.map((s) => s.medicine_name),
          datasets: [
            {
              label: "Days of Stock Left",
              data: topAtRisk.map((s) => (s.days_remaining >= 999 ? 60 : s.days_remaining)),
              backgroundColor: "#0d9488",
              borderRadius: 6,
            },
            {
              label: "Supplier Lead Time (Days)",
              data: topAtRisk.map((s) => s.lead_time_days),
              backgroundColor: "#dc2626",
              borderRadius: 6,
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: { legend: { position: "bottom", labels: { boxWidth: 12 } } },
          scales: {
            x: { ticks: { maxRotation: 25, minRotation: 15, font: { size: 10 } } },
            y: { beginAtZero: true },
          },
        },
      });
    }
  }

  return { renderDashboardCharts, renderIntelligenceCharts };
})();
