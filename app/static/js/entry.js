import { api, ApiError } from "./api.js";
import { clear, h, table, toast } from "./util.js";

const SECTIONS = ["Setup", "Procurement", "Treasury & Billing", "Bulk upload"];

export async function renderEntry(root, ctx) {
  const state = ctx.entryTab || (ctx.entryTab = 0);
  const body = h("div");
  const tabs = h("div", { class: "subtabs" }, SECTIONS.map((s, i) => h("button", { class: i === state ? "active" : "", onclick: () => { ctx.entryTab = i; renderEntry(root, ctx); } }, s)));
  clear(root, h("h2", {}, "Data Entry & Uploads"), tabs, body);
  const forms = await api.get("/api/forms").catch(() => []);
  const pick = (scopes) => forms.filter((f) => scopes.includes(f.scope) && (scopes.includes("project-only") || true));
  if (state === 0) setup(body, ctx, forms);
  if (state === 1) procurement(body, ctx);
  if (state === 2) treasuryBilling(body, ctx, forms);
  if (state === 3) await bulk(body, ctx);
}

const fail = (out) => (e) => { const m = e instanceof ApiError ? e.message : String(e); if (out) out.textContent = m; toast(m, true); };

function fieldInput(f) {
  const common = { name: f.name, required: f.required };
  if (f.type === "choice") return h("select", common, h("option", { value: "" }, f.required ? "choose..." : "(none)"), f.options.map((o) => h("option", { value: o }, o)));
  if (f.type === "boolean") return h("select", common, h("option", { value: "" }, "(none)"), h("option", { value: "true" }, "yes"), h("option", { value: "false" }, "no"));
  const type = f.type === "date" ? "date" : f.type === "datetime" ? "datetime-local" : "text";
  return h("input", { ...common, type, inputmode: f.type === "decimal" || f.type === "integer" ? "decimal" : null, autocomplete: "off" });
}

function collect(form) {
  const out = {};
  for (const el of form.elements) {
    if (!el.name || el.value === "") continue;
    out[el.name] = el.value === "true" ? true : el.value === "false" ? false : el.value;
  }
  return out;
}

function recordForm(spec, ctx) {
  const msg = h("p", { class: "error", role: "alert" });
  const form = h("form", { class: "card" }, h("h3", {}, spec.label),
    h("div", { class: "grid2" }, spec.fields.map((f) => h("label", {}, `${f.name}${f.required ? " *" : ""}`, fieldInput(f)))),
    h("button", { class: "primary", type: "submit" }, "Save"), msg);
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault(); msg.textContent = "";
    try {
      const path = spec.scope === "project" ? `/api/projects/${encodeURIComponent(ctx.project)}/records/${spec.kind}` : `/api/records/${spec.kind}`;
      await api.post(path, collect(form)); toast(`${spec.label} saved`); form.reset();
    } catch (e) { fail(msg)(e); if (e.body && e.body.details) msg.textContent += " " + e.body.details.map((d) => `${d.column}: ${d.message}`).join("; "); }
  });
  return form;
}

function setup(body, ctx, forms) {
  const kinds = forms.filter((f) => f.kind.startsWith("cutover") || f.scope !== "project");
  clear(body, kinds.length ? kinds.map((f) => recordForm(f, ctx)) : h("p", { class: "muted" }, "Master data and cutover baselines can be entered by an Admin or Director."),
    h("p", { class: "muted" }, "Cutover baselines are Day-0 anchors: each can be entered once and never edited."));
}

function simpleForm(title, fields, onSubmit, submitLabel = "Save") {
  const msg = h("p", { class: "error", role: "alert" });
  const form = h("form", { class: "card" }, h("h3", {}, title), h("div", { class: "grid2" }, fields), h("button", { class: "primary", type: "submit" }, submitLabel), msg);
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault(); msg.textContent = "";
    try { await onSubmit(collect(form), form); } catch (e) { fail(msg)(e); if (e.body && e.body.details) msg.textContent += " " + e.body.details.map((d) => `${d.column}: ${d.message}`).join("; "); }
  });
  return form;
}
const input = (name, label, type = "text", required = false) => h("label", {}, label + (required ? " *" : ""), h("input", { name, type, required, autocomplete: "off", inputmode: type === "text" ? null : null }));
const choice = (name, label, options) => h("label", {}, label, h("select", { name }, options.map((o) => h("option", { value: o }, o))));

function procurement(body, ctx) {
  const p = `/api/projects/${encodeURIComponent(ctx.project)}`;
  const po = simpleForm("Purchase order (goes to approval)", [
    input("po_number", "PO number (blank = from indent)"), input("po_date", "PO date", "date", true), input("vendor_id", "Vendor id"),
    input("material_code", "Material code"), input("po_qty", "Quantity (base unit)"), input("po_unit_rate", "Unit rate"), input("source_indent_id", "Source indent id (pre-fills blanks)")],
    async (d, form) => {
      const line = { material_code: d.material_code, po_qty: d.po_qty, po_unit_rate: d.po_unit_rate };
      const r = await api.post(`${p}/purchase-orders`, { po_number: d.po_number, po_date: d.po_date, vendor_id: d.vendor_id, source_indent_id: d.source_indent_id, lines: Object.values(line).some(Boolean) || !d.source_indent_id ? [line] : [] });
      toast(r.approval_request_id ? `PO ${r.po_number} sent for approval` : `PO ${r.po_number} saved; approval not opened: ${r.gate_error}`, !r.approval_request_id); form.reset();
    });
  const inv = simpleForm("Vendor invoice (3-way match, then approval)", [
    input("vendor_id", "Vendor id", "text", true), input("vendor_invoice_no", "Invoice no.", "text", true),
    choice("invoice_category", "Category", ["MATERIAL", "RENTAL", "SUBCONTRACTOR", "SERVICE"]), input("invoice_date", "Invoice date", "date", true),
    input("invoice_amount", "Taxable amount", "text", true), input("gst_amount", "GST amount", "text", true),
    input("po_number", "PO number (material)"), input("challan_no", "Challan no. (material)"), input("material_code", "Material code"),
    input("asset_id", "Asset id (rental)"), input("subcontractor_id", "Subcontractor id"), input("invoice_qty", "Invoice qty"), input("vendor_quote_rates", "Rate")],
    async (d, form) => {
      const r = await api.post(`${p}/vendor-invoices`, d);
      toast(`Invoice recorded: match ${r.three_way_match_status || "not applicable"}${r.approval_request_id ? "; sent for approval" : ""}`); form.reset();
    });
  clear(body, po, inv);
}

function treasuryBilling(body, ctx, forms) {
  const p = `/api/projects/${encodeURIComponent(ctx.project)}`;
  const ra = simpleForm("Draft RA bill (Director approves before client submission)", [input("as_of", "As of", "date", true), input("ra_bill_no", "RA bill no. (optional)")],
    async (d, form) => { const r = await api.post(`${p}/ra-bills`, d); toast(`RA bill ${r.ra_bill_no} drafted, net ${r.net_receivable_amount}`); form.reset(); });
  const st = simpleForm("Subcontractor settlement", [input("subcontractor_id", "Subcontractor id", "text", true), input("period_start", "From", "date", true), input("period_end", "To", "date", true)],
    async (d, form) => { const r = await api.post(`${p}/settlements`, d); toast(`Settlement net payable ${r.net_payable}`); form.reset(); });
  const wanted = ["treasury_transaction", "subcontractor_advance", "petty_cash"];
  clear(body, forms.filter((f) => wanted.includes(f.kind)).map((f) => recordForm(f, ctx)), ra, st);
}

async function bulk(body, ctx) {
  let kinds = [];
  try { kinds = await api.get("/api/uploads"); } catch (e) { return clear(body, h("p", { class: "muted" }, "Bulk uploads are available to Admin and Director.")); }
  const select = h("select", {}, kinds.map((k) => h("option", { value: k.kind }, `${k.label} (${k.kind})`)));
  const result = h("div");
  const file = h("input", { type: "file", accept: ".csv,.xlsx" });
  const area = h("div", { class: "droparea" }, "Drop a .csv or .xlsx file here, or choose one below", h("br"), file);
  const send = async (f) => {
    clear(result, h("p", { class: "muted" }, `Uploading ${f.name}...`));
    try {
      const r = await api.upload(`/api/projects/${encodeURIComponent(ctx.project)}/uploads/${select.value}`, f);
      clear(result, h("p", { class: "pill good" }, `${r.rows_imported} rows imported`)); toast(`${r.rows_imported} rows imported`);
    } catch (e) {
      const errs = (e.body && e.body.errors) || [];
      clear(result, h("p", { class: "error" }, `${e.message}`), errs.length ? table([{ label: "Row", key: "row" }, { label: "Column", render: (r) => r.column || "-" }, { label: "Problem", key: "message" }], errs) : null);
    }
  };
  file.addEventListener("change", () => file.files[0] && send(file.files[0]));
  area.addEventListener("dragover", (e) => { e.preventDefault(); area.classList.add("over"); });
  area.addEventListener("dragleave", () => area.classList.remove("over"));
  area.addEventListener("drop", (e) => { e.preventDefault(); area.classList.remove("over"); if (e.dataTransfer.files[0]) send(e.dataTransfer.files[0]); });
  clear(body, h("div", { class: "card" }, h("h3", {}, "Bulk upload (all rows are checked first; one error imports nothing)"),
    h("div", { class: "row" }, h("label", {}, "What are you uploading?", select),
      h("button", { onclick: () => api.download(`/api/templates/${select.value}.csv`, `${select.value}_template.csv`).catch(fail()) }, "Download template")),
    area, result, h("p", { class: "muted" }, "Uploads only add new records; existing locked rows are never overwritten.")));
}
