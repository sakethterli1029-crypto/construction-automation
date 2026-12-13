// Hand-built SVG chart: baseline S-curve (planned value) with the status-date EV and AC points.
// Geometry only uses Number(); every printed figure is the API's exact decimal string.
import { h, inr } from "./util.js";

const NS = "http://www.w3.org/2000/svg";
const svg = (tag, attrs = {}, ...kids) => {
  const el = document.createElementNS(NS, tag);
  for (const [k, v] of Object.entries(attrs)) el.setAttribute(k, v);
  kids.flat().forEach((k) => el.append(k.nodeType ? k : document.createTextNode(k)));
  return el;
};

function compactInr(value) {
  const n = Number(value);
  if (n >= 1e7) return `${(n / 1e7).toFixed(2)} Cr`;
  if (n >= 1e5) return `${(n / 1e5).toFixed(1)} L`;
  return String(Math.round(n));
}

export function sCurve(data) {
  const W = 720, H = 300, m = { l: 64, r: 120, t: 14, b: 30 };
  const pts = data.planned_value.map((p) => ({ d: p.date, t: Date.parse(p.date), v: Number(p.value), raw: p.value }));
  const box = h("div", { class: "chartbox" });
  if (!pts.length) return h("p", { class: "muted" }, "No baseline WBS yet, so there is no S-curve.");
  const t0 = pts[0].t, t1 = Math.max(pts[pts.length - 1].t, Date.parse(data.as_of));
  const vmax = Math.max(Number(data.budget_at_completion), ...pts.map((p) => p.v)) * 1.05;
  const x = (t) => m.l + ((t - t0) / (t1 - t0 || 1)) * (W - m.l - m.r);
  const y = (v) => H - m.b - (v / vmax) * (H - m.t - m.b);
  const root = svg("svg", { viewBox: `0 0 ${W} ${H}`, class: "chart", role: "img", "aria-label": "Planned value S-curve with earned value and actual cost at the status date" });

  for (let i = 0; i <= 4; i++) {
    const v = (vmax / 4) * i;
    root.append(svg("line", { x1: m.l, x2: W - m.r, y1: y(v), y2: y(v), class: "grid" }), svg("text", { x: m.l - 6, y: y(v) + 4, "text-anchor": "end" }, compactInr(v)));
  }
  const ticks = 5;
  for (let i = 0; i < ticks; i++) {
    const t = t0 + ((t1 - t0) / (ticks - 1)) * i;
    root.append(svg("text", { x: x(t), y: H - 10, "text-anchor": "middle" }, new Date(t).toISOString().slice(0, 7)));
  }
  root.append(svg("line", { x1: m.l, x2: W - m.r, y1: H - m.b, y2: H - m.b, class: "axis" }));
  root.append(svg("path", { d: pts.map((p, i) => `${i ? "L" : "M"}${x(p.t).toFixed(1)},${y(p.v).toFixed(1)}`).join(""), class: "line s1" }));
  const last = pts[pts.length - 1];
  root.append(svg("text", { x: x(last.t) + 6, y: y(last.v) + 4 }, "Planned (PV)"));

  const st = data.status, sx = x(Date.parse(data.as_of));
  root.append(svg("line", { x1: sx, x2: sx, y1: m.t, y2: H - m.b, class: "cross" }));
  for (const [cls, label, val] of [["dot1", "Earned (EV)", st.earned_value], ["dot2", "Actual (AC)", st.actual_cost]]) {
    root.append(svg("circle", { cx: sx, cy: y(Number(val)), r: 5, class: cls }));
  }
  const labels = [["Earned (EV)", st.earned_value], ["Actual (AC)", st.actual_cost]].sort((a, b) => Number(b[1]) - Number(a[1]));
  let prev = -99;
  for (const [label, val] of labels) {
    const ly = Math.max(y(Number(val)) + 4, prev + 14); prev = ly;
    root.append(svg("text", { x: sx + 9, y: ly }, `${label} ${compactInr(val)}`));
  }

  const tip = h("div", { class: "tip", hidden: true });
  const cross = svg("line", { y1: m.t, y2: H - m.b, class: "cross", visibility: "hidden" });
  root.append(cross);
  const hit = svg("rect", { x: m.l, y: m.t, width: W - m.l - m.r, height: H - m.t - m.b, fill: "transparent" });
  hit.addEventListener("mousemove", (e) => {
    const r = root.getBoundingClientRect();
    const px = ((e.clientX - r.left) / r.width) * W;
    const t = t0 + ((px - m.l) / (W - m.l - m.r)) * (t1 - t0);
    const p = pts.reduce((a, b) => (Math.abs(b.t - t) < Math.abs(a.t - t) ? b : a));
    cross.setAttribute("x1", x(p.t)); cross.setAttribute("x2", x(p.t)); cross.setAttribute("visibility", "visible");
    tip.hidden = false; tip.textContent = `${p.d}: PV ${inr(p.raw)}`;
    tip.style.left = `${(x(p.t) / W) * r.width + 10}px`; tip.style.top = "8px";
  });
  hit.addEventListener("mouseleave", () => { tip.hidden = true; cross.setAttribute("visibility", "hidden"); });
  root.append(hit);

  const legend = h("div", { class: "legend" },
    h("span", {}, h("i"), "PV baseline"), h("span", {}, "● EV at status date"), h("span", {}, "● AC at status date"));
  legend.firstChild.firstChild.style.background = "var(--series-1)";
  box.append(legend, root, tip);
  return box;
}

export function meter(label, valueText, ratioPct, bad = false) {
  const fill = h("span");
  fill.style.width = `${Math.max(0, Math.min(100, Number(ratioPct) || 0))}%`;
  return h("div", { class: "card" }, h("div", { class: "row" }, h("strong", {}, label), h("span", { class: "muted" }, valueText)),
    h("div", { class: `meter ${bad ? "bad" : ""}`, role: "img", "aria-label": `${label}: ${valueText}` }, fill));
}
