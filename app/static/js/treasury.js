import { api, ApiError } from "./api.js";
import { meter } from "./charts.js";
import { clear, dec, h, inr, kpi, table, toast } from "./util.js";

export async function renderTreasury(root, ctx) {
  clear(root, h("p", { class: "muted" }, "Loading..."));
  const p = `/api/projects/${encodeURIComponent(ctx.project)}`;
  const t = await api.get(`${p}/treasury?as_of=${ctx.asOf}`);
  const bgText = t.sanctioned_bg_limit === null ? "BG limits are visible to Admin / Director only" : `${inr(t.active_bg_exposure)} used of ${inr(t.sanctioned_bg_limit)} (headroom ${inr(t.available_bg_headroom)})`;
  const bgPct = t.sanctioned_bg_limit && Number(t.sanctioned_bg_limit) > 0 ? (Number(t.active_bg_exposure) / Number(t.sanctioned_bg_limit)) * 100 : 0;
  const from = h("input", { type: "date", value: `${ctx.asOf.slice(0, 4)}-01-01` }), to = h("input", { type: "date", value: ctx.asOf });
  const fail = (e) => toast(e instanceof ApiError ? e.message : String(e), true);
  const exp = (label, path, name) => h("button", { onclick: () => api.download(`${p}/exports/${path}`.replace("{from}", from.value).replace("{to}", to.value), name).catch(fail) }, label);
  clear(root,
    h("h2", {}, "Treasury & Commercial"),
    h("div", { class: "kpis" },
      kpi("Unbilled work value", inr(t.unbilled_work_value)), kpi("Cumulative billed", inr(t.cumulative_billed_amount)),
      kpi("Locked retention", inr(t.locked_retention_balance)), kpi("Overdue receivables", inr(t.overdue_receivables_aging), Number(t.overdue_receivables_aging) > 0 ? "bad" : "good"),
      kpi("Total outstanding", inr(t.total_outstanding_receivable)), kpi("Gross margin", t.gross_margin_pct === null ? "-" : `${t.gross_margin_pct}%`)),
    h("div", { class: "grid2" },
      meter("Bank guarantee headroom", bgText, bgPct, t.available_bg_headroom !== null && String(t.available_bg_headroom).startsWith("-")),
      meter("CC / OD utilisation", t.cc_od_utilization_pct === null ? "no limit on file" : `${t.cc_od_utilization_pct}% (${inr(t.cc_od_drawn_amount)} of ${inr(t.sanctioned_cc_od_limit)})`, t.cc_od_utilization_pct || 0, Number(t.cc_od_utilization_pct) > 90)),
    h("div", { class: "card" }, h("h3", {}, "Receivables aging (days past due)"), table(
      [{ label: "Bucket", key: "b" }, { label: "Outstanding", num: true, render: (r) => inr(r.v) }],
      Object.entries(t.aging_buckets).map(([b, v]) => ({ b, v }))),
      t.aging_lines.length ? table([
        { label: "RA bill", key: "ra_bill_no" }, { label: "Net receivable", num: true, render: (r) => inr(r.net_receivable_amount) },
        { label: "Received", num: true, render: (r) => inr(r.received_amount) }, { label: "Outstanding", num: true, render: (r) => inr(r.outstanding) },
        { label: "Due", key: "due_date" }, { label: "Days overdue", num: true, key: "overdue_days" }, { label: "Bucket", key: "bucket" }], t.aging_lines) : null),
    h("div", { class: "card" }, h("h3", {}, "180-day GST input-tax-credit warnings"), table([
      { label: "Invoice", key: "vendor_invoice_no" }, { label: "ITC due", key: "gst_180_day_itc_due_date" }, { label: "Days left", num: true, key: "days_left" },
      { label: "GST", num: true, render: (r) => inr(r.gst_amount) }, { label: "Unpaid", num: true, render: (r) => inr(r.unpaid_amount) },
      { label: "", render: (r) => h("span", { class: `pill ${r.status === "OVERDUE" ? "bad" : "dir"}` }, r.status) }], t.itc_alerts, { empty: "No invoice is close to losing its input tax credit." })),
    h("div", { class: "card" }, h("h3", {}, "RA bills"), table([
      { label: "No.", key: "ra_bill_no" }, { label: "As of", key: "as_of" }, { label: "Status", key: "ra_bill_approval_status" },
      { label: "Gross", num: true, render: (r) => inr(r.current_bill_gross_amount) }, { label: "Retention", num: true, render: (r) => inr(r.retention_deduction) },
      { label: "TDS (IT)", num: true, render: (r) => inr(r.it_tds_deduction) }, { label: "TDS (GST)", num: true, render: (r) => inr(r.gst_tds_deduction) },
      { label: "BOCW cess", num: true, render: (r) => inr(r.bocw_cess_deduction) }, { label: "Net receivable", num: true, render: (r) => inr(r.net_receivable_amount) },
    ], t.ra_bills, { empty: "No RA bill drafted yet." })),
    h("div", { class: "card" }, h("h3", {}, "Exports"),
      h("div", { class: "row" }, h("label", {}, "From", from), h("label", {}, "To", to),
        exp("EoT dossier (JSON)", "eot?from={from}&to={to}", "eot_dossier.json"),
        exp("Vouchers CSV", "vouchers?from={from}&to={to}&fmt=csv", "vouchers.csv"),
        exp("Vouchers JSON", "vouchers?from={from}&to={to}&fmt=json", "vouchers.json"),
        exp("Tally Prime XML", "vouchers?from={from}&to={to}&fmt=tally", "vouchers_tally.xml"))));
}
