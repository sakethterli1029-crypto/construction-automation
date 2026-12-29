import { api, ApiError } from "./api.js";
import { clear, h, table, toast } from "./util.js";

// Read-only views over what the field sent and what the office decided. Figures arrive as exact decimal strings.
export async function renderCapture(root, ctx) {
  clear(root, h("p", { class: "muted" }, "Loading..."));
  const p = `/api/projects/${encodeURIComponent(ctx.project)}`;
  const [captures, log] = await Promise.all([api.get(`${p}/field-captures`), api.get(`${p}/approval-log`)]);
  const reload = () => renderCapture(root, ctx);
  clear(root,
    h("h2", {}, "Field captures (WhatsApp, parsed)"),
    captures.length ? captures.map((c) => captureCard(c, ctx, reload)) : h("div", { class: "card muted" }, "No parsed field messages on this project yet."),
    h("h2", { id: "decision-log" }, "Approval decision log"),
    h("div", { class: "card" }, table([
      { label: "When", render: (r) => String(r.created_at).slice(0, 19).replace("T", " ") },
      { label: "Gate", key: "gate_type" }, { label: "Subject", key: "subject_ref" },
      { label: "Decision", render: (r) => h("span", { class: `pill ${r.decision === "APPROVE" ? "good" : "bad"}` }, r.decision) },
      { label: "Decided by", render: (r) => `${r.decided_by} (${r.decided_by_role.replace("_", " ").toLowerCase()})` },
      { label: "Requested by", key: "requested_by" }, { label: "Outcome", key: "result_status" },
      { label: "Idempotency key", render: (r) => h("span", { class: "mono" }, r.idempotency_key) },
    ], log, { empty: "No decision has been recorded yet." })));
}

function confidenceRows(parsed) {
  const body = parsed[parsed.intent ? ({ QA_QC: "qa_qc", WORK_DONE: "work_done", MACHINERY_LOG: "machinery_log", MATERIAL_INWARD: "challan" }[parsed.intent]) : ""] || {};
  return body.field_confidences || [];
}

function captureCard(c, ctx, reload) {
  const parsed = c.parsed || {};
  const conf = confidenceRows(parsed);
  const qc = c.qa_qc || null;
  const msg = h("p", { class: "error", role: "alert" });
  const approve = qc && qc.entry_confirmation_status === "CONFIRMED" && !qc.approved
    ? h("button", { class: "primary", id: "approve-qc", onclick: async () => {
      approve.disabled = true;
      try {
        const r = await api.post(`/api/projects/${encodeURIComponent(ctx.project)}/staging/QC/${encodeURIComponent(c.staging_id)}/approve`);
        toast(r.ncr_id ? `Cube result approved: ${r.ncr_id} opened, linked eMB rows on HOLD_BILLING` : "Cube result approved");
        reload();
      } catch (e) { msg.textContent = e instanceof ApiError ? e.message : String(e); approve.disabled = false; }
    } }, "Approve cube result") : null;
  return h("div", { class: "card capture" },
    h("div", { class: "row" }, h("strong", {}, `${(parsed.intent || "UNKNOWN").replaceAll("_", " ")}`), h("span", { class: "muted" }, `${c.sender || "unknown sender"} · ${String(c.received_at).slice(0, 16).replace("T", " ")} · ${c.message_type}`)),
    c.source_text ? h("blockquote", { class: "wa" }, c.source_text) : null,
    h("div", { class: "grid2" },
      h("div", {}, h("h3", {}, "Parsed JSON"), h("pre", { class: "json" }, JSON.stringify(parsed, null, 2))),
      h("div", {},
        h("h3", {}, "Field confidence (display only)"),
        conf.length ? conf.map((f) => h("div", { class: "conf" }, h("span", {}, f.field.replaceAll("_", " ")), h("progress", { max: 100, value: Math.round(f.confidence * 100) }), h("span", { class: "mono" }, `${Math.round(f.confidence * 100)}%`))) : h("p", { class: "muted" }, "No field scores on this message."),
        c.section_match ? h("p", {}, `Section "${c.section_match.typed}" → `, h("strong", {}, c.section_match.official_section_name || "needs a 1-tap pick"), ` (match ${c.section_match.score}%, ${c.section_match.auto_mapped ? "auto-mapped at ≥85%" : "below the 85% auto-map line"})`) : null,
        qc ? stagedView(qc) : null, msg, approve ? h("div", { class: "row" }, approve) : null)));
}

function stagedView(qc) {
  const held = qc.emb_rows.filter((r) => r.billing_hold_status === "HOLD_BILLING").length;
  return h("div", {},
    h("h3", {}, "Staged record (Decimal)"),
    h("table", {}, h("tbody", {},
      [["status", qc.entry_confirmation_status], ["BOQ item", qc.boq_item_code], ["cube age (days)", qc.cube_test_age_days],
        ["compressive strength (MPa)", qc.compressive_strength_mpa], ["target (MPa)", qc.target_characteristic_strength_mpa ?? "-"],
        ["result", qc.pass_fail_status ?? "awaiting office approval"], ["NCR", qc.ncr_id ?? "-"]]
        .map(([k, v]) => h("tr", {}, h("th", {}, k), h("td", { class: k === "result" && v === "FAIL" ? "bad" : "" }, String(v)))))),
    h("h3", {}, `Linked pour: eMB rows (${held} on HOLD_BILLING)`),
    qc.emb_rows.length ? table([
      { label: "eMB entry", render: (r) => h("span", { class: "mono" }, String(r.emb_entry_id).slice(0, 8)) }, { label: "BOQ item", key: "boq_item_code" },
      { label: "Qty", num: true, render: (r) => `${r.computed_qty} ${r.unit}` },
      { label: "Billing", render: (r) => h("span", { class: `pill ${r.billing_hold_status === "HOLD_BILLING" ? "bad" : "good"}` }, r.billing_hold_status) },
    ], qc.emb_rows) : h("p", { class: "muted" }, "No eMB rows linked yet."));
}
