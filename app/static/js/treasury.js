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
    t.ra_bills.map((b) => raBillCard(b, p, fail)),
    h("div", { class: "card" }, h("h3", {}, "Exports"),
      h("div", { class: "row" }, h("label", {}, "From", from), h("label", {}, "To", to),
        exp("EoT dossier (JSON)", "eot?from={from}&to={to}", "eot_dossier.json"),
        exp("Vouchers CSV", "vouchers?from={from}&to={to}&fmt=csv", "vouchers.csv"),
        exp("Vouchers JSON", "vouchers?from={from}&to={to}&fmt=json", "vouchers.json"),
        exp("Tally Prime XML", "vouchers?from={from}&to={to}&fmt=tally", "vouchers_tally.xml"))));
}

// ---- RA bill card: client download + line-by-line eMB reconciliation (all figures come from the server as strings) ----
function raBillCard(bill, p, fail) {
  const draft = bill.ra_bill_approval_status === "DRAFT";
  const base = `${p}/ra-bills/${encodeURIComponent(bill.ra_bill_no)}`;
  const file = (ext) => `RA_Bill_${bill.project_id}_${bill.ra_bill_no}${draft ? "_DRAFT" : ""}.${ext}`;
  const download = (fmt, label) => h("button", { onclick: () => api.download(`${base}/export?fmt=${fmt}`, file(fmt)).catch(fail) },
    draft ? `${label} - DRAFT watermark` : label);
  const body = h("div", {}, h("p", { class: "muted" }, "Loading..."));
  let loaded = false;
  const details = h("details", { class: "recon", ontoggle: async () => {
    if (!details.open || loaded) return;
    try { clear(body, reconView(await api.get(`${base}/reconciliation`))); loaded = true; } catch (e) { clear(body, h("span", { class: "error" }, e instanceof ApiError ? e.message : String(e))); }
  } }, h("summary", {}, "eMB reconciliation: what is in this bill, what is held, what is not in eMB yet"), body);
  return h("div", { class: "card" },
    h("div", { class: "row" }, h("strong", {}, `RA bill ${bill.ra_bill_no}`), h("span", {}, `as of ${bill.as_of}`),
      h("span", { class: `pill ${draft ? "esc" : "dir"}` }, bill.ra_bill_approval_status), h("strong", {}, inr(bill.net_receivable_amount))),
    h("div", { class: "row" }, download("pdf", "Download RA Bill (PDF)"), download("xlsx", "Download RA Bill (Excel)")),
    details);
}

function reconView(r) {
  const allMatch = r.by_item.every((i) => i.matches);
  const n = r.not_in_emb;
  return h("div", {},
    h("h4", {}, `Included in this RA bill (${r.included.length} eMB rows, ${inr(r.included_total_amount)})`),
    h("p", {}, h("span", { class: `pill ${allMatch ? "good" : "bad"}` }, allMatch ? "Reconciled with the bill lines" : "Variance against the bill lines: see item check"),
      ` rows dated ${r.window.after_exclusive ? "after " + r.window.after_exclusive + " and " : ""}up to ${r.window.through_inclusive}`),
    table([
      { label: "eMB entry", render: (x) => h("span", { class: "mono" }, x.emb_entry_id) }, { label: "Date", key: "day" },
      { label: "Section", key: "section_name" }, { label: "WBS", key: "wbs_code" }, { label: "BOQ item", key: "boq_item_code" },
      { label: "Type", key: "entry_type" }, { label: "Qty", num: true, render: (x) => `${x.signed_qty} ${x.unit}` },
      { label: "Rate", num: true, render: (x) => inr(x.unit_rate) }, { label: "Amount", num: true, render: (x) => inr(x.amount) },
    ], r.included, { empty: "No eMB row is included in this bill." }),
    h("h4", {}, "Item check: eMB rows vs the bill lines"),
    table([
      { label: "BOQ item", key: "boq_item_code" }, { label: "eMB qty", num: true, key: "included_qty" }, { label: "Bill qty", num: true, key: "bill_qty" },
      { label: "Qty variance", num: true, key: "variance_qty" }, { label: "eMB amount", num: true, render: (x) => inr(x.included_amount) },
      { label: "Bill amount", num: true, render: (x) => inr(x.bill_amount) }, { label: "", render: (x) => h("span", { class: `pill ${x.matches ? "good" : "bad"}` }, x.matches ? "OK" : "VARIANCE") },
    ], r.by_item, { empty: "No lines." }),
    h("h4", {}, `Excluded / held: HOLD_BILLING (${r.held.length} rows, ${inr(r.held_total_amount)})`),
    table([
      { label: "eMB entry", render: (x) => h("span", { class: "mono" }, x.emb_entry_id) }, { label: "Date", key: "day" }, { label: "Section", key: "section_name" },
      { label: "BOQ item", key: "boq_item_code" }, { label: "Qty", num: true, render: (x) => `${x.signed_qty} ${x.unit}` },
      { label: "Amount held", num: true, render: (x) => inr(x.amount) }, { label: "Why it is held", key: "reason" },
    ], r.held, { empty: "No approved eMB row is on HOLD_BILLING." }),
    h("h4", {}, "Not yet in eMB (work-done entries awaiting approval)"),
    h("p", {}, `${n.pending_count} PENDING (site has not confirmed) and ${n.confirmed_count} CONFIRMED (waiting for the billing engineer): ${n.total_count} in total.`),
    n.entries.length ? table([
      { label: "Date", render: (x) => String(x.timestamp).slice(0, 10) }, { label: "Status", key: "status" }, { label: "Section", key: "section_name" },
      { label: "BOQ item", key: "boq_item_code" }, { label: "eMB row", render: (x) => x.emb_status || "none yet" },
    ], n.entries) : null,
    n.list_truncated ? h("p", { class: "muted" }, "Only the first entries are listed.") : null);
}
