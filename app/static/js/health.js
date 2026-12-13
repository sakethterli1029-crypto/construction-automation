import { api } from "./api.js";
import { sCurve } from "./charts.js";
import { clear, dec, h, inr, kpi, table } from "./util.js";

export async function renderHealth(root, ctx) {
  clear(root, h("p", { class: "muted" }, "Loading..."));
  const q = `as_of=${ctx.asOf}`, p = `/api/projects/${encodeURIComponent(ctx.project)}`;
  const [hl, curve] = await Promise.all([api.get(`${p}/health?${q}`), api.get(`${p}/s-curve?${q}`)]);
  const neg = (v) => v !== null && String(v).startsWith("-");
  const lt1 = (v) => v !== null && Number(v) < 1;
  clear(root,
    h("h2", {}, "Project Health"),
    h("div", { class: "kpis" },
      kpi("CPI (cost)", dec(hl.cost_performance_index), lt1(hl.cost_performance_index) ? "bad" : "good"),
      kpi("SPI(t) (time)", dec(hl.time_performance_index), lt1(hl.time_performance_index) ? "bad" : "good"),
      kpi("SV(t) days", dec(hl.schedule_variance_days), neg(hl.schedule_variance_days) ? "bad" : ""),
      kpi("IEAC(t) days", dec(hl.independent_estimate_at_completion_days)),
      kpi("Projected delay (days)", dec(hl.projected_delay_days), hl.projected_delay_days && !neg(hl.projected_delay_days) && Number(hl.projected_delay_days) > 0 ? "bad" : "good"),
      kpi("Gross margin", hl.gross_margin_pct === null ? "-" : `${hl.gross_margin_pct}%`)),
    h("div", { class: "kpis" },
      kpi("PV", inr(hl.planned_value)), kpi("EV", inr(hl.earned_value)), kpi("AC", inr(hl.actual_cost)),
      kpi("CV (EV - AC)", inr(hl.cost_variance), neg(hl.cost_variance) ? "bad" : ""),
      kpi("SV (EV - PV)", inr(hl.schedule_variance_cost), neg(hl.schedule_variance_cost) ? "bad" : ""),
      kpi("EAC", inr(hl.estimate_at_completion)), kpi("VAC", inr(hl.variance_at_completion), neg(hl.variance_at_completion) ? "bad" : "")),
    h("div", { class: "card" }, h("h3", {}, `Baseline S-curve and status at ${hl.as_of}`), sCurve(curve),
      h("details", {}, h("summary", {}, "Table view"), table(
        [{ label: "Date", key: "date" }, { label: "Planned value", num: true, render: (r) => inr(r.value) }],
        curve.planned_value.filter((_, i) => i % 7 === 0 || i === curve.planned_value.length - 1)))),
    h("div", { class: "card" }, h("h3", {}, "Actual cost roll-up"), table(
      [{ label: "Component", key: "k" }, { label: "Amount", num: true, render: (r) => inr(r.v) }],
      Object.entries(hl.cost_breakdown).map(([k, v]) => ({ k: k.replaceAll("_", " "), v })))),
    h("div", { class: "card" }, h("h3", {}, "Critical path & schedule"),
      hl.slippage_alert_flag ? h("p", { class: "error" }, "Slippage alert: a critical-path task is past its early finish and not complete.") : null,
      table([
        { label: "WBS", key: "wbs_code" }, { label: "Activity", key: "activity_name" },
        { label: "Early start", key: "early_start" }, { label: "Early finish", key: "early_finish" },
        { label: "Float (days)", num: true, key: "total_float_days" },
        { label: "% complete", num: true, render: (r) => dec(r.pct_complete) },
        { label: "Critical", render: (r) => (r.is_critical_path ? h("span", { class: "pill dir" }, "CRITICAL") : "") },
        { label: "Alert", render: (r) => (r.slippage_alert_flag ? h("span", { class: "pill bad" }, "SLIPPING") : "") },
      ], hl.schedule)));
}
