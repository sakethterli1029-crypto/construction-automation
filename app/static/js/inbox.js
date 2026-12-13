import { api, ApiError } from "./api.js";
import { clear, h, inr, toast } from "./util.js";

export async function renderInbox(root, ctx) {
  clear(root, h("p", { class: "muted" }, "Loading approvals..."));
  const items = await api.get(`/api/approvals?project_id=${encodeURIComponent(ctx.project)}`);
  document.getElementById("inbox-count").textContent = items.length || "";
  if (!items.length) return clear(root, h("div", { class: "card" }, h("h2", {}, "Approval Inbox"), h("p", { class: "muted" }, "Nothing is waiting for you on this project.")));
  clear(root, h("h2", {}, "Approval Inbox"), items.map((it) => card(it, ctx, () => renderInbox(root, ctx))));
}

function card(it, ctx, reload) {
  const body = h("div", { class: "muted" }, "Open to see the evidence.");
  const note = h("textarea", { rows: 2, placeholder: it.requires_resolution_note ? "Resolution note (required for a mismatched invoice)" : "Note (optional)" });
  const msg = h("p", { class: "error", role: "alert" }, it.last_error || "");
  const act = async (decision) => {
    buttons.forEach((b) => (b.disabled = true));
    try {
      const r = await api.decide(it.approval_request_id, decision, note.value, undefined);
      toast(`${it.label} ${r.status.toLowerCase()}${r.replayed ? " (already recorded)" : ""}`);
      reload();
    } catch (e) {
      msg.textContent = e instanceof ApiError ? e.message : String(e);
      buttons.forEach((b) => (b.disabled = !it.can_decide));
    }
  };
  const approve = h("button", { class: "primary", onclick: () => act("APPROVE"), disabled: !it.can_decide }, "Approve");
  const reject = h("button", { class: "danger", onclick: () => act("REJECT") }, "Reject");
  const buttons = [approve, reject];
  const evidence = h("button", { onclick: async () => {
    try { clear(body, evidenceView(await api.get(`/api/approvals/${it.approval_request_id}`))); } catch (e) { clear(body, h("span", { class: "error" }, e.message)); }
  } }, "Show evidence");
  return h("div", { class: "card" },
    h("div", { class: "row" }, h("strong", {}, it.label), h("span", {}, it.subject_ref),
      it.subject_amount_inr ? h("strong", {}, inr(it.subject_amount_inr)) : null,
      it.director_only ? h("span", { class: "pill dir" }, "DIRECTOR only") : null,
      it.escalated_to_director ? h("span", { class: "pill esc" }, "Escalated to Director") : null),
    h("p", { class: "muted" }, `Requested by ${it.requested_by} on ${it.created_at.slice(0, 16).replace("T", " ")}`),
    it.can_decide ? null : h("p", { class: "muted" }, it.cannot_decide_reason || "You cannot approve this."),
    evidence, body, note, msg, h("div", { class: "row" }, approve, reject));
}

function evidenceView(d) {
  const ev = d.evidence || {};
  const photos = ev.photos || [];
  const facts = Object.entries(ev).filter(([k]) => k !== "photos");
  return h("div", {},
    h("table", {}, h("tbody", {}, facts.map(([k, v]) => h("tr", {}, h("th", {}, k.replaceAll("_", " ")),
      h("td", {}, Array.isArray(v) ? v.map((x) => h("div", {}, typeof x === "object" ? JSON.stringify(x) : x)) : (v === null ? "-" : String(v))))))),
    photos.length ? h("div", { class: "photos" }, photos.map((p) => p.signed_url
      ? h("a", { href: p.signed_url, target: "_blank", rel: "noopener noreferrer", title: `${p.label} (link expires in ${p.expires_in_seconds}s)` },
        h("img", { src: p.signed_url, alt: p.label, loading: "lazy" })) : h("span", { class: "muted" }, `${p.label}: unavailable`))) : h("p", { class: "muted" }, "No photos attached."));
}
