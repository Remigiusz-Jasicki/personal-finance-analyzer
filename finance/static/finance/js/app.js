/* Interakcje interfejsu i wykresy. Wszystkie dane wykresów pochodzą z adresów /api/. */
"use strict";
document.documentElement.classList.remove("no-js");

const COLORS = ["#257de0", "#f47230", "#00b894", "#f2a600", "#ee7fac", "#008a17", "#6a4ce2", "#ec4647"];
const INCOME = COLORS[0], EXPENSE = COLORS[1], NEUTRAL = "#8a96a8", INK = "#14213b", INK2 = "#51607a", RULE = "#e4e9f1";
const METHOD_COLORS = { naive: COLORS[1], seasonal_naive: COLORS[2], holt_winters: COLORS[6] };
const CSRF = document.querySelector("meta[name=csrf-token]")?.content;

const formatter = (currency, digits = 2) => {
  const format = new Intl.NumberFormat("pl-PL", { style: "currency", currency, minimumFractionDigits: digits,
    maximumFractionDigits: digits, useGrouping: "always" });
  return (value) => format.format(value);
};

/* --- Wykresy --- */
const cache = new Map();
function load(url) {
  if (!cache.has(url)) {
    cache.set(url, fetch(url, { headers: { Accept: "application/json" } }).then((response) => {
      if (!response.ok) throw new Error(response.status);
      return response.json();
    }));
  }
  return cache.get(url);
}

if (window.Chart) {
  Object.assign(Chart.defaults, { responsive: true, maintainAspectRatio: false, color: INK2 });
  Object.assign(Chart.defaults.font, { family: '"Red Hat Text", system-ui, sans-serif', size: 13 });
  Object.assign(Chart.defaults.plugins.legend, { position: "top", align: "start" });
  Object.assign(Chart.defaults.plugins.legend.labels, { boxWidth: 10, boxHeight: 10, padding: 16 });
  // Legenda ma pełne kwadraty także dla linii przerywanych.
  const labels = Chart.defaults.plugins.legend.labels.generateLabels;
  Chart.defaults.plugins.legend.labels.generateLabels = (chart) => labels(chart).map((l) => ({ ...l, lineDash: [], lineWidth: 0 }));
  Object.assign(Chart.defaults.plugins.tooltip, { backgroundColor: INK, padding: 11, boxPadding: 5, cornerRadius: 5 });
  if (matchMedia("(prefers-reduced-motion: reduce)").matches) Chart.defaults.animation = false;
}

function options(currency, { legend = true, horizontal = false } = {}) {
  const full = formatter(currency), short = formatter(currency, 0);
  const value = { beginAtZero: true, border: { display: false }, grid: { color: RULE },
    ticks: { callback: (v) => short(v), maxTicksLimit: 6 } };
  const label = { grid: { display: false }, border: { color: "#aeb9ca" }, ticks: { maxRotation: 0, autoSkipPadding: 14 } };
  if (horizontal) label.ticks.autoSkip = false;
  return {
    indexAxis: horizontal ? "y" : "x", interaction: { mode: "index", axis: horizontal ? "y" : "x", intersect: false },
    scales: horizontal ? { x: value, y: label } : { x: label, y: value },
    plugins: { legend: { display: legend }, tooltip: { callbacks: {
      label: (c) => c.raw == null ? null : ` ${c.dataset.label}: ${full(horizontal ? c.parsed.x : c.parsed.y)}` } } },
  };
}
const bar = (label, data, color) => ({ label, data, backgroundColor: color, borderRadius: 4, maxBarThickness: 26, categoryPercentage: .7, barPercentage: .92 });
const line = (label, data, color, extra = {}) => ({ label, data, borderColor: color, backgroundColor: color, borderWidth: 2, tension: 0, pointRadius: data.length > 30 ? 0 : 3, pointHoverRadius: 5, ...extra });

/* Każda funkcja zwraca konfigurację Chart.js albo tekst komunikatu dla pustych danych. */
const CHARTS = {
  categories(d) {
    if (!d.categories.length) return "Brak wydatków w wybranym okresie.";
    // Kategorie poza paletą łączymy w jedną, neutralną część.
    const main = d.categories.slice(0, 8), rest = d.categories.slice(8).reduce((sum, c) => sum + c.amount, 0);
    const labels = main.map((c) => c.name), values = main.map((c) => c.amount), colors = main.map((c) => COLORS[c.color]);
    if (rest) { labels.push("Pozostałe"); values.push(rest); colors.push(NEUTRAL); }
    const total = values.reduce((a, b) => a + b, 0), money = formatter(d.currency);
    return { type: "doughnut", data: { labels, datasets: [{ data: values, backgroundColor: colors, borderColor: "#fff", borderWidth: 2 }] },
      options: { cutout: "64%", plugins: { legend: { display: false }, tooltip: { callbacks: {
        label: (c) => ` ${money(c.raw)} (${(c.raw / total * 100).toLocaleString("pl-PL", { maximumFractionDigits: 1 })}%)` } } } } };
  },
  flow(d) {
    if (d.empty) return "Brak przychodów i wydatków w wybranym okresie.";
    return { type: "bar", data: { labels: d.series.labels, datasets: [bar("Przychody", d.series.income, INCOME), bar("Wydatki", d.series.expense, EXPENSE)] }, options: options(d.currency) };
  },
  expenses(d) {
    if (!d.expense) return "Brak wydatków w wybranym okresie.";
    return { type: "line", data: { labels: d.series.labels, datasets: [line("Wydatki", d.series.expense, EXPENSE)] }, options: options(d.currency, { legend: false }) };
  },
  compare(d) {
    if (!d.labels.length) return "Brak wydatków w wybranych miesiącach.";
    const colors = ["#a9b6c9", EXPENSE], money = formatter(d.currency);
    return { type: "bar", data: { labels: d.labels, datasets: d.series.map((s, i) => bar(`${s.label}, razem ${money(s.total)}`, s.values, colors[i])) },
      options: options(d.currency, { horizontal: true }) };
  },
  budgets(d) {
    if (!d.rows.length) return "Brak budżetów w tym miesiącu.";
    const states = { ok: "#1d56a8", near: "#d18b00", over: "#cf3434" };
    const config = options(d.currency, { horizontal: true, legend: false });
    config.plugins.tooltip.callbacks.afterBody = (items) => `Wykorzystanie: ${d.rows[items[0].dataIndex].percent.toLocaleString("pl-PL")}%`;
    return { type: "bar", data: { labels: d.rows.map((r) => r.name), datasets: [
      { ...bar("Wydano", d.rows.map((r) => r.spent), d.rows.map((r) => states[r.state])), order: 1 },
      { ...bar("Limit", d.rows.map((r) => r.limit), "#cfd7e3"), order: 2 }] }, options: config };
  },
  forecast(d) {
    const months = [...new Set([...d.history.map((h) => h[0]), ...d.forecasts.flatMap((f) => Object.keys(f.values))])].sort();
    const past = Object.fromEntries(d.history), last = d.history.at(-1);
    const names = new Intl.DateTimeFormat("pl-PL", { month: "short", year: "numeric" });
    const labels = months.map((m) => names.format(new Date(`${m}-15T12:00`)));
    const datasets = [line("Rzeczywiste wydatki", months.map((m) => past[m] ?? null), INK, { pointRadius: 0 })];
    for (const f of d.forecasts) {
      // Linia prognozy zaczyna się w ostatnim znanym punkcie, żeby zachować ciągłość.
      datasets.push(line(f.label, months.map((m) => f.values[m] ?? (m === last[0] ? last[1] : null)), METHOD_COLORS[f.method],
        { borderDash: [5, 4], pointRadius: months.map((m) => (f.values[m] == null ? 0 : 4)) }));
    }
    const config = options(d.currency);
    config.plugins.tooltip.filter = (item) => item.datasetIndex === 0 || months[item.dataIndex] !== last[0];
    return { type: "line", data: { labels, datasets }, options: config };
  },
};

async function draw(canvas) {
  const box = canvas.parentElement;
  box.querySelector(".message")?.remove();
  Chart.getChart(canvas)?.destroy();
  const say = (text) => {
    const message = document.createElement("div");
    message.className = "message";
    message.textContent = text;
    canvas.hidden = true;
    box.append(message);
  };
  try {
    const config = CHARTS[canvas.dataset.chart](await load(canvas.dataset.url));
    if (typeof config === "string") return say(config);
    canvas.hidden = false;
    new Chart(canvas, config);
  } catch {
    cache.delete(canvas.dataset.url);
    say("Nie udało się wczytać danych wykresu. Odśwież stronę.");
  }
}
document.fonts.ready.then(() => document.querySelectorAll("canvas[data-chart]").forEach(draw));

document.querySelectorAll("form[data-compare]").forEach((form) => {
  form.addEventListener("submit", (event) => {
    event.preventDefault();
    const canvas = document.getElementById(form.dataset.compare);
    canvas.dataset.url = `${form.action}?${new URLSearchParams(new FormData(form))}`;
    draw(canvas);
  });
});

/* --- Interfejs --- */
const toggle = document.querySelector(".menu-toggle");
toggle?.addEventListener("click", () => {
  const open = document.getElementById("menu").classList.toggle("open");
  toggle.setAttribute("aria-expanded", open);
  toggle.textContent = open ? "Zamknij" : "Menu";
});

// Pola dat pokazujemy tylko przy własnym zakresie.
document.querySelectorAll("select[data-custom]").forEach((select) => {
  const targets = document.querySelectorAll(select.dataset.custom);
  const update = () => targets.forEach((el) => { el.hidden = select.value !== "custom"; });
  select.addEventListener("change", () => {
    update();
    if (select.dataset.autosubmit !== undefined && select.value !== "custom") select.form.requestSubmit();
  });
  update();
});
document.querySelectorAll("select[data-submit]").forEach((s) => s.addEventListener("change", () => s.form.requestSubmit()));

// Ręczna zmiana kategorii na liście transakcji.
document.querySelectorAll("select[data-category-url]").forEach((select) => {
  let saved = select.value;
  select.addEventListener("change", async () => {
    const status = select.closest("tr").querySelector("[data-source]");
    select.disabled = true;
    try {
      const response = await fetch(select.dataset.categoryUrl, { method: "POST", headers: { "X-CSRFToken": CSRF },
        body: new URLSearchParams({ category: select.value }) });
      const data = await response.json();
      if (!response.ok) throw new Error(data.error);
      saved = select.value = String(data.category);
      status.textContent = data.source;
    } catch (error) {
      select.value = saved;
      status.textContent = error instanceof TypeError || error instanceof SyntaxError ? "Nie zapisano" : error.message;
    } finally {
      select.disabled = false;
    }
  });
});

// Formularz transakcji: kategorie zgodne z typem i pola potrzebne tylko przy transferze.
const form = document.querySelector("[data-transaction-form]");
if (form) {
  const category = form.querySelector("[name=category]");
  const account = form.querySelector("[name=account]"), target = form.querySelector("[name=to_account]");
  const all = category ? [...category.options] : [];
  const update = () => {
    const type = form.querySelector("[name=transaction_type]:checked")?.value, transfer = type === "internal_transfer";
    form.querySelectorAll("[data-only]").forEach((el) => { el.hidden = (el.dataset.only === "transfer") !== transfer; });
    const label = form.querySelector("label[for=id_account]");
    if (label) label.textContent = transfer && target ? "Z rachunku" : "Rachunek";
    if (category) {
      const selected = category.value;
      category.replaceChildren(...all.filter((o) => !o.value || o.dataset.type === type));
      category.value = [...category.options].some((o) => o.value === selected) ? selected : "";
    }
    const received = form.querySelector("[data-received]");
    if (received && target) {
      const currency = (s) => s.selectedOptions[0]?.textContent.match(/\((\w{3})\)$/)?.[1];
      received.hidden = !(transfer && account.value && target.value && currency(account) !== currency(target));
    }
  };
  form.addEventListener("change", update);
  update();
}

document.querySelectorAll("[data-check-all]").forEach((button) => button.addEventListener("click", () => {
  const boxes = [...document.querySelectorAll("input[name=duplicate]")], on = boxes.some((b) => !b.checked);
  boxes.forEach((b) => { b.checked = on; });
}));
// Chroni przed podwójnym wysłaniem, np. importu.
document.querySelectorAll("form[method=post]").forEach((f) => f.addEventListener("submit", (event) => {
  if (f.dataset.sent) { event.preventDefault(); return; }
  f.dataset.sent = "1";
}));
addEventListener("pageshow", () => document.querySelectorAll("form[data-sent]").forEach((f) => delete f.dataset.sent));
document.querySelectorAll(".swatch[data-color]").forEach((s) => { s.style.background = s.dataset.color ? COLORS[s.dataset.color] : NEUTRAL; });
