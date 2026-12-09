/* Chart.js visualisations for dashboard, expiry and intelligence views.
   Every chart has a DOM fallback so the dashboard still reads if the local
   Chart.js bundle fails to load. */

window.PharmacyCharts = (() => {
  const instances = {};
  const FONT = 'system-ui, -apple-system, "Segoe UI", Roboto, sans-serif';
  const DISPLAY = '"Segoe UI Semibold", system-ui, -apple-system, Roboto, sans-serif';
  const INK = "#0c1c2c";
  const MUTED = "#7d93a6";
  const GRID = "#edf2f7";
  const PALETTE = {
    teal: "#12b3a4",
    tealLight: "#2dd4bf",
    navy: "#143a56",
    sky: "#2d7cd0",
    amber: "#d98f24",
    red: "#d84548",
    slate: "#b9cbd9",
    green: "#128a63",
  };

  const centerTextPlugin = {
    id: "centerText",
    afterDraw(chart, _args, opts) {
      if (!opts || !opts.enabled) return;
      const area = chart.chartArea;
      if (!area) return;
      const { ctx } = chart;
      const x = (area.left + area.right) / 2;
      const y = (area.top + area.bottom) / 2;
      ctx.save();
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.fillStyle = INK;
      ctx.font = `600 23px ${DISPLAY}`;
      ctx.fillText(String(opts.value || "0"), x, y - 7);
      ctx.fillStyle = MUTED;
      ctx.font = `500 10.5px ${FONT}`;
      ctx.fillText(String(opts.label || ""), x, y + 13);
      ctx.restore();
    },
  };

  const svgEscape = (value) =>
    String(value ?? "").replace(/[&<>"']/g, (ch) =>
      ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch])
    );

  // Canvas charts are opaque to assistive tech, so mirror each dataset into a
  // visually hidden table that screen readers can traverse.
  function renderA11yTable(canvasId, caption, rows) {
    const canvas = document.getElementById(canvasId);
    if (!canvas || !canvas.parentElement || !rows.length) return;
    const tableId = `${canvasId}-a11y`;
    let table = document.getElementById(tableId);
    if (!table) {
      table = document.createElement("table");
      table.id = tableId;
      table.className = "sr-only";
      canvas.parentElement.appendChild(table);
    }
    table.innerHTML =
      `<caption>${svgEscape(caption)}</caption>` +
      rows
        .map((row, rowIndex) => {
          const cells = row
            .map((cell) =>
              rowIndex === 0
                ? `<th scope="col">${svgEscape(cell)}</th>`
                : `<td>${svgEscape(cell)}</td>`
            )
            .join("");
          return `<tr>${cells}</tr>`;
        })
        .join("");
  }

  let configured = false;

  function configureDefaults() {
    if (configured || typeof window.Chart === "undefined") return;
    const Chart = window.Chart;
    Chart.defaults.font.family = FONT;
    Chart.defaults.font.size = 11;
    Chart.defaults.color = MUTED;
    Chart.defaults.plugins.legend.labels.usePointStyle = true;
    Chart.defaults.plugins.legend.labels.boxWidth = 7;
    Chart.defaults.plugins.legend.labels.boxHeight = 7;
    Chart.defaults.plugins.legend.labels.padding = 14;
    Chart.defaults.plugins.legend.labels.font = { size: 11, family: FONT };
    Chart.defaults.plugins.tooltip.backgroundColor = "rgba(7, 26, 46, 0.95)";
    Chart.defaults.plugins.tooltip.padding = 10;
    Chart.defaults.plugins.tooltip.cornerRadius = 8;
    Chart.defaults.plugins.tooltip.titleFont = { size: 11, family: FONT, weight: "600" };
    Chart.defaults.plugins.tooltip.bodyFont = { size: 11, family: FONT };
    Chart.defaults.plugins.tooltip.displayColors = true;
    Chart.defaults.plugins.tooltip.boxPadding = 4;
    Chart.register(centerTextPlugin);
    configured = true;
  }

  function destroyIfExists(key) {
    if (instances[key]) {
      instances[key].destroy();
      delete instances[key];
    }
  }

  function hideFallback(canvas) {
    const node = canvas.parentElement?.querySelector(`#${canvas.id}-fallback`);
    if (node) node.remove();
    canvas.style.display = "";
  }

  function showFallback(canvasId, labels, values, colors) {
    const canvas = document.getElementById(canvasId);
    if (!canvas || !canvas.parentElement) return;
    hideFallback(canvas);
    canvas.style.display = "none";
    const total = Math.max(1, values.reduce((a, b) => a + (Number(b) || 0), 0));
    const wrap = document.createElement("div");
    wrap.className = "chart-fallback";
    wrap.id = `${canvasId}-fallback`;
    wrap.innerHTML = labels
      .map((label, index) => {
        const value = Number(values[index]) || 0;
        const pct = Math.round((value / total) * 100);
        const color = (colors && colors[index]) || PALETTE.teal;
        return `<div class="chart-fallback-row">
          <div><span>${label}</span><strong>${value.toLocaleString()} (${pct}%)</strong></div>
          <div class="chart-fallback-bar"><span style="width:${pct}%;background:${color}"></span></div>
        </div>`;
      })
      .join("");
    canvas.parentElement.appendChild(wrap);
  }

  function baseScales(horizontal) {
    const category = {
      grid: { display: false, drawBorder: false },
      border: { display: false },
      ticks: { color: MUTED, font: { size: 10.5 }, maxRotation: 0, autoSkipPadding: 8 },
    };
    const value = {
      beginAtZero: true,
      border: { display: false },
      grid: { color: GRID, drawBorder: false },
      ticks: { color: MUTED, font: { size: 10.5 }, precision: 0, maxTicksLimit: 5 },
    };
    return horizontal
      ? { x: value, y: { ...category, ticks: { ...category.ticks, maxRotation: 0 } } }
      : { x: category, y: value };
  }

  function doughnutOptions(centerValue, centerLabel) {
    return {
      responsive: true,
      maintainAspectRatio: false,
      cutout: "68%",
      layout: { padding: 4 },
      plugins: {
        legend: { position: "bottom", labels: { padding: 12 } },
        centerText: { enabled: true, value: centerValue, label: centerLabel },
        tooltip: {
          callbacks: {
            label: (ctx) => {
              const values = ctx.dataset.data || [];
              const total = values.reduce((a, b) => a + (Number(b) || 0), 0) || 1;
              const pct = Math.round((Number(ctx.raw) / total) * 100);
              return ` ${ctx.label}: ${Number(ctx.raw).toLocaleString()} (${pct}%)`;
            },
          },
        },
      },
    };
  }

  function renderDashboardCharts(chartsData) {
    const Chart = window.Chart;
    configureDefaults();

    const expiry = chartsData.expiry_pie || { labels: [], values: [] };
    const demand = chartsData.demand_pie || { labels: [], values: [] };
    const timeline = chartsData.expiry_timeline || { labels: [], values: [] };
    const trend = chartsData.consumption_trend || { labels: [], values: [] };
    const comparison = chartsData.demand_comparison || { high_demand: [], least_bought: [] };

    renderA11yTable("chart-expiry-pie", "Expiry status mix (units)", [
      ["Expiry status", "Units"],
      ...expiry.labels.map((label, index) => [label, expiry.values[index] ?? 0]),
    ]);
    renderA11yTable("chart-demand-pie", "Demand classification (medicines)", [
      ["Demand tier", "Medicines"],
      ...demand.labels.map((label, index) => [label, demand.values[index] ?? 0]),
    ]);
    renderA11yTable("chart-expiry-timeline", "Units by expiry window", [
      ["Expiry window", "Units"],
      ...timeline.labels.map((label, index) => [label, timeline.values[index] ?? 0]),
    ]);
    renderA11yTable("chart-trend", "14-day consumption trend", [
      ["Day", "Units dispensed"],
      ...trend.labels.map((label, index) => [label, trend.values[index] ?? 0]),
    ]);
    renderA11yTable("chart-demand-bar", "High movers and least-bought medicines", [
      ["Medicine", "30-day units sold", "Current usable stock"],
      ...[...comparison.high_demand, ...comparison.least_bought].map((item) => [
        item.name,
        item.sold_30d,
        item.usable_units,
      ]),
    ]);

    if (Chart === undefined) {
      showFallback("chart-expiry-pie", expiry.labels, expiry.values, [
        PALETTE.green, PALETTE.amber, PALETTE.red, "#8f1f22",
      ]);
      showFallback("chart-demand-pie", demand.labels, demand.values, [
        PALETTE.teal, PALETTE.sky, PALETTE.slate,
      ]);
      showFallback("chart-expiry-timeline", timeline.labels, timeline.values, [
        PALETTE.red, PALETTE.amber, "#e0b04b", PALETTE.sky, PALETTE.teal,
      ]);
      showFallback("chart-trend", trend.labels, trend.values, trend.values.map(() => PALETTE.teal));
      showFallback(
        "chart-demand-bar",
        [...comparison.high_demand, ...comparison.least_bought].map((m) => m.name),
        [...comparison.high_demand, ...comparison.least_bought].map((m) => m.sold_30d),
        []
      );
      return;
    }

    const expiryTotal = expiry.values.reduce((a, b) => a + b, 0);
    destroyIfExists("expiryPie");
    const expiryCanvas = document.getElementById("chart-expiry-pie");
    if (expiryCanvas) {
      hideFallback(expiryCanvas);
      instances.expiryPie = new Chart(expiryCanvas, {
        type: "doughnut",
        data: {
          labels: expiry.labels,
          datasets: [{
            data: expiry.values,
            backgroundColor: [PALETTE.green, PALETTE.amber, PALETTE.red, "#8f1f22"],
            borderWidth: 0,
            hoverOffset: 5,
            spacing: 2,
          }],
        },
        options: doughnutOptions(expiryTotal.toLocaleString(), "units on hand"),
      });
    }

    const demandTotal = demand.values.reduce((a, b) => a + b, 0);
    destroyIfExists("demandPie");
    const demandCanvas = document.getElementById("chart-demand-pie");
    if (demandCanvas) {
      hideFallback(demandCanvas);
      instances.demandPie = new Chart(demandCanvas, {
        type: "doughnut",
        data: {
          labels: demand.labels,
          datasets: [{
            data: demand.values,
            backgroundColor: ["#0d9488", "#2d7cd0", "#b9cbd9"],
            borderWidth: 0,
            hoverOffset: 5,
            spacing: 2,
          }],
        },
        options: doughnutOptions(demandTotal.toLocaleString(), "medicines"),
      });
    }

    destroyIfExists("expiryTimeline");
    const timelineCanvas = document.getElementById("chart-expiry-timeline");
    if (timelineCanvas) {
      hideFallback(timelineCanvas);
      instances.expiryTimeline = new Chart(timelineCanvas, {
        type: "bar",
        data: {
          labels: timeline.labels,
          datasets: [{
            label: "Units",
            data: timeline.values,
            backgroundColor: ["#d84548", "#d98f24", "#e0b04b", "#2d7cd0", "#12b3a4"],
            borderRadius: 6,
            maxBarThickness: 34,
          }],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          plugins: { legend: { display: false } },
          scales: baseScales(false),
        },
      });
    }

    destroyIfExists("trend");
    const trendCanvas = document.getElementById("chart-trend");
    if (trendCanvas) {
      hideFallback(trendCanvas);
      const ctx = trendCanvas.getContext("2d");
      const gradient = ctx.createLinearGradient(0, 0, 0, 280);
      gradient.addColorStop(0, "rgba(45, 212, 191, 0.3)");
      gradient.addColorStop(0.7, "rgba(45, 212, 191, 0.06)");
      gradient.addColorStop(1, "rgba(45, 212, 191, 0)");
      instances.trend = new Chart(trendCanvas, {
        type: "line",
        data: {
          labels: trend.labels,
          datasets: [{
            label: "Units dispensed",
            data: trend.values,
            borderColor: PALETTE.teal,
            backgroundColor: gradient,
            fill: true,
            tension: 0.38,
            borderWidth: 2.4,
            pointRadius: 0,
            pointHoverRadius: 4,
            pointHoverBackgroundColor: "#ffffff",
            pointHoverBorderColor: PALETTE.teal,
          }],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          interaction: { mode: "index", intersect: false },
          plugins: { legend: { display: false } },
          scales: baseScales(false),
        },
      });
    }

    destroyIfExists("demandBar");
    const barCanvas = document.getElementById("chart-demand-bar");
    if (barCanvas) {
      hideFallback(barCanvas);
      const high = comparison.high_demand || [];
      const low = comparison.least_bought || [];
      const combined = [...high, ...low];
      instances.demandBar = new Chart(barCanvas, {
        type: "bar",
        data: {
          labels: combined.map((m) => m.name),
          datasets: [
            {
              label: "30-day units sold",
              data: combined.map((m) => m.sold_30d),
              backgroundColor: combined.map((_m, index) =>
                index < high.length ? PALETTE.teal : PALETTE.amber
              ),
              borderRadius: 5,
              maxBarThickness: 22,
            },
            {
              label: "Current usable stock",
              data: combined.map((m) => m.usable_units),
              backgroundColor: "#d5e2ec",
              borderRadius: 5,
              maxBarThickness: 22,
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          indexAxis: "y",
          plugins: { legend: { position: "bottom" } },
          scales: baseScales(true),
        },
      });
    }
  }

  function renderExpiryHorizon(labels, values, colors) {
    const Chart = window.Chart;
    configureDefaults();
    renderA11yTable("chart-expiry-horizon", "At-risk units by expiry window", [
      ["Expiry window", "Units"],
      ...labels.map((label, index) => [label, values[index] ?? 0]),
    ]);
    if (Chart === undefined) {
      showFallback("chart-expiry-horizon", labels, values, colors);
      return;
    }
    destroyIfExists("expiryHorizon");
    const canvas = document.getElementById("chart-expiry-horizon");
    if (!canvas) return;
    hideFallback(canvas);
    instances.expiryHorizon = new Chart(canvas, {
      type: "bar",
      data: {
        labels,
        datasets: [{
          label: "Units",
          data: values,
          backgroundColor: colors || [PALETTE.red, PALETTE.amber, "#e0b04b", PALETTE.sky, PALETTE.teal],
          borderRadius: 6,
          maxBarThickness: 48,
        }],
      },
      options: {
        responsive: true,
        maintainAspectRatio: false,
        plugins: { legend: { display: false } },
        scales: baseScales(false),
      },
    });
  }

  function renderIntelligenceCharts(stockoutItems) {
    const Chart = window.Chart;
    configureDefaults();

    const counts = { critical: 0, warning: 0, watch: 0, healthy: 0 };
    stockoutItems.forEach((item) => {
      if (counts[item.stockout_risk] !== undefined) counts[item.stockout_risk] += 1;
    });
    const riskLabels = ["Critical (≤7d)", "Warning (≤14d)", "Watch (≤30d)", "Healthy (>30d)"];
    const riskValues = [counts.critical, counts.warning, counts.watch, counts.healthy];
    const riskColors = [PALETTE.red, PALETTE.amber, PALETTE.sky, PALETTE.teal];

    if (Chart === undefined) {
      showFallback("chart-intel-risk", riskLabels, riskValues, riskColors);
      const top = stockoutItems.slice(0, 7);
      showFallback(
        "chart-intel-cover",
        top.map((item) => item.medicine_name),
        top.map((item) => item.lead_time_days),
        top.map(() => PALETTE.red)
      );
      return;
    }

    renderA11yTable("chart-intel-risk", "Stockout risk distribution (SKUs)", [
      ["Risk band", "Medicines"],
      ...riskLabels.map((label, index) => [label, riskValues[index] ?? 0]),
    ]);
    renderA11yTable("chart-intel-cover", "Days of stock cover versus supplier lead time", [
      ["Medicine", "Days of cover", "Supplier lead time (days)"],
      ...stockoutItems
        .slice(0, 7)
        .map((item) => [
          item.medicine_name,
          item.days_remaining >= 999 ? "no demand" : item.days_remaining,
          item.lead_time_days,
        ]),
    ]);

    destroyIfExists("intelRisk");
    const riskCanvas = document.getElementById("chart-intel-risk");
    if (riskCanvas) {
      hideFallback(riskCanvas);
      instances.intelRisk = new Chart(riskCanvas, {
        type: "doughnut",
        data: {
          labels: riskLabels,
          datasets: [{
            data: riskValues,
            backgroundColor: riskColors,
            borderWidth: 0,
            hoverOffset: 5,
            spacing: 2,
          }],
        },
        options: doughnutOptions(String(stockoutItems.length), "SKUs assessed"),
      });
    }

    destroyIfExists("intelCover");
    const coverCanvas = document.getElementById("chart-intel-cover");
    if (coverCanvas) {
      hideFallback(coverCanvas);
      const top = stockoutItems.slice(0, 7);
      instances.intelCover = new Chart(coverCanvas, {
        type: "bar",
        data: {
          labels: top.map((item) => item.medicine_name),
          datasets: [
            {
              label: "Days of cover",
              data: top.map((item) => (item.days_remaining >= 999 ? 90 : Math.min(item.days_remaining, 120))),
              backgroundColor: PALETTE.teal,
              borderRadius: 5,
              maxBarThickness: 16,
              rawDays: top.map((item) => item.days_remaining),
            },
            {
              label: "Supplier lead time",
              data: top.map((item) => item.lead_time_days),
              backgroundColor: "#e4a3a4",
              borderRadius: 5,
              maxBarThickness: 16,
            },
          ],
        },
        options: {
          responsive: true,
          maintainAspectRatio: false,
          indexAxis: "y",
          plugins: {
            legend: { position: "bottom" },
            tooltip: {
              callbacks: {
                label: (ctx) => {
                  if (ctx.datasetIndex === 0) {
                    const raw = (ctx.dataset.rawDays || [])[ctx.dataIndex];
                    return ` Days of cover: ${raw >= 999 ? "no demand" : `${raw} days`}`;
                  }
                  return ` Supplier lead time: ${ctx.raw} days`;
                },
              },
            },
          },
          scales: baseScales(true),
        },
      });
    }
  }

  return { renderDashboardCharts, renderExpiryHorizon, renderIntelligenceCharts };
})();
