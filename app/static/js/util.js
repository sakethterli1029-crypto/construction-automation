// Display helpers. Amounts arrive from the API as exact decimal strings; the UI only formats them (no arithmetic).
export function h(tag, attrs = {}, ...children) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) el.addEventListener(k.slice(2), v);
    else if (k === "class") el.className = v;
    else if (k === "value") el.value = v;
    else el.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    el.append(c.nodeType ? c : document.createTextNode(String(c)));       // text nodes only: nothing is parsed as HTML
  }
  return el;
}
export function clear(el, ...children) { el.replaceChildren(...children.flat().filter(Boolean)); return el; }

/** "1234567.5" -> "12,34,567.50" (Indian grouping) by string manipulation only. */
export function inr(value, { symbol = true } = {}) {
  if (value === null || value === undefined || value === "") return "-";
  const s = String(value);
  const neg = s.startsWith("-");
  const [int, frac = ""] = (neg ? s.slice(1) : s).split(".");
  const last3 = int.slice(-3), rest = int.slice(0, -3);
  const grouped = (rest ? rest.replace(/\B(?=(\d{2})+(?!\d))/g, ",") + "," : "") + last3;
  const out = grouped + "." + (frac + "00").slice(0, Math.max(2, frac.length));
  return (neg ? "-" : "") + (symbol ? "₹" : "") + out;
}
export const dec = (v, none = "-") => (v === null || v === undefined ? none : String(v));
export const pct = (v) => (v === null || v === undefined ? "-" : `${v}%`);

let toastTimer;
export function toast(message, isError = false) {
  const box = document.getElementById("toast");
  const t = h("div", { class: isError ? "err" : "" }, message);
  box.append(t);
  clearTimeout(toastTimer);
  setTimeout(() => t.remove(), isError ? 9000 : 4000);
}

export function table(columns, rows, { empty = "Nothing to show." } = {}) {
  if (!rows.length) return h("p", { class: "muted" }, empty);
  return h("div", { class: "tablewrap" }, h("table", {},
    h("thead", {}, h("tr", {}, columns.map((c) => h("th", { class: c.num ? "num" : "" }, c.label)))),
    h("tbody", {}, rows.map((r) => h("tr", {}, columns.map((c) => {
      const v = c.render ? c.render(r) : r[c.key];
      return h("td", { class: c.num ? "num" : "" }, v === null || v === undefined ? "-" : v);
    }))))));
}

export function kpi(label, value, tone = "") { return h("div", { class: `kpi ${tone}` }, h("div", { class: "v" }, value), h("div", { class: "l" }, label)); }
export function uuid() { return crypto.randomUUID ? crypto.randomUUID() : String(Date.now()) + Math.random().toString(16).slice(2); }
