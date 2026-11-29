/* Lightweight Chart.js renderer for Owner and Branch Admin dashboards. Reads JSON from #dash-charts. */
(function () {
  "use strict";
  var el = document.getElementById("dash-charts");
  if (!el || !window.Chart) { return; }
  var data = {};
  try { data = JSON.parse(el.textContent || "{}"); } catch (e) { return; }

  var teal = "#0e7c7b", tealSoft = "rgba(14, 124, 123, 0.16)", coral = "#e05d44",
      amber = "#e0a100", navy = "#2a4365", muted = "#64708a";
  Chart.defaults.font.family = "Figtree, system-ui, -apple-system, sans-serif";
  Chart.defaults.color = muted;

  function inrFmt(v) {
    try { return "₹" + Number(v || 0).toLocaleString("en-IN"); } catch (e) { return "₹" + v; }
  }

  var finCanvas = document.getElementById("chart-finance");
  if (finCanvas && data.finance) {
    new Chart(finCanvas, {
      type: "bar",
      data: {
        labels: data.finance.labels || [],
        datasets: [
          { label: "Fee collection", data: data.finance.income || [], backgroundColor: teal, borderRadius: 6, maxBarThickness: 28 },
          { label: "Expenses", data: data.finance.expense || [], backgroundColor: coral, borderRadius: 6, maxBarThickness: 28 },
        ],
      },
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { position: "bottom", labels: { boxWidth: 12 } }, tooltip: { callbacks: { label: function (c) { return c.dataset.label + ": " + inrFmt(c.parsed.y); } } } },
        scales: { y: { beginAtZero: true, ticks: { callback: inrFmt }, grid: { color: "#edf1f7" } }, x: { grid: { display: false } } },
      },
    });
  }

  var attCanvas = document.getElementById("chart-attendance");
  if (attCanvas && data.attendance) {
    new Chart(attCanvas, {
      type: "line",
      data: {
        labels: data.attendance.labels || [],
        datasets: [{
          label: "Attendance %", data: data.attendance.pct || [],
          borderColor: teal, backgroundColor: tealSoft, fill: true, tension: 0.32, pointRadius: 4, pointBackgroundColor: teal,
        }],
      },
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { display: false }, tooltip: { callbacks: { label: function (c) { return "Attendance: " + c.parsed.y + "%"; } } } },
        scales: { y: { min: 0, max: 100, ticks: { callback: function (v) { return v + "%"; } }, grid: { color: "#edf1f7" } }, x: { grid: { display: false } } },
      },
    });
  }

  var brCanvas = document.getElementById("chart-branches");
  if (brCanvas && data.branches) {
    new Chart(brCanvas, {
      type: "bar",
      data: {
        labels: data.branches.labels || [],
        datasets: [
          { label: "Active students", data: data.branches.students || [], backgroundColor: navy, borderRadius: 6, yAxisID: "y", maxBarThickness: 28 },
          { label: "This month ₹", data: data.branches.income || [], backgroundColor: teal, borderRadius: 6, yAxisID: "y1", maxBarThickness: 28 },
        ],
      },
      options: {
        responsive: true, maintainAspectRatio: false,
        plugins: { legend: { position: "bottom", labels: { boxWidth: 12 } } },
        scales: {
          y: { beginAtZero: true, position: "left", title: { display: true, text: "Students" }, grid: { color: "#edf1f7" } },
          y1: { beginAtZero: true, position: "right", title: { display: true, text: "Collection ₹" }, grid: { drawOnChartArea: false }, ticks: { callback: inrFmt } },
          x: { grid: { display: false } },
        },
      },
    });
  }

  var fnCanvas = document.getElementById("chart-funnel");
  if (fnCanvas && data.funnel) {
    new Chart(fnCanvas, {
      type: "doughnut",
      data: {
        labels: ["Open enquiries", "Admitted", "Lost"],
        datasets: [{ data: data.funnel, backgroundColor: [amber, teal, "#cbd5e1"], borderWidth: 0 }],
      },
      options: {
        responsive: true, maintainAspectRatio: false, cutout: "66%",
        plugins: { legend: { position: "bottom", labels: { boxWidth: 12 } } },
      },
    });
  }

  var feeCanvas = document.getElementById("chart-fees");
  if (feeCanvas && data.fees) {
    new Chart(feeCanvas, {
      type: "doughnut",
      data: {
        labels: ["Collected", "Upcoming dues", "Overdue"],
        datasets: [{ data: data.fees, backgroundColor: [teal, amber, coral], borderWidth: 0 }],
      },
      options: {
        responsive: true, maintainAspectRatio: false, cutout: "66%",
        plugins: { legend: { position: "bottom", labels: { boxWidth: 12 } }, tooltip: { callbacks: { label: function (c) { return c.label + ": " + inrFmt(c.parsed); } } } },
      },
    });
  }
})();
