import { api, ApiError, session, setExpiredHandler } from "./api.js";
import { renderCapture } from "./capture.js";
import { renderEntry } from "./entry.js";
import { renderHealth } from "./health.js";
import { renderInbox } from "./inbox.js";
import { renderStock } from "./stock.js";
import { renderTreasury } from "./treasury.js";
import { clear, h, toast } from "./util.js";

const RENDER = { inbox: renderInbox, capture: renderCapture, health: renderHealth, stock: renderStock, treasury: renderTreasury, entry: renderEntry };
const ctx = { project: "", asOf: new Date().toISOString().slice(0, 10), tab: "inbox" };
const $ = (id) => document.getElementById(id);

function show(loggedIn) { $("login").hidden = loggedIn; $("app").hidden = !loggedIn; }

async function refreshTab() {
  const root = $(`tab-${ctx.tab}`);
  try { await RENDER[ctx.tab](root, ctx); } catch (e) {
    if (e instanceof ApiError && e.status === 401) return;
    clear(root, h("div", { class: "card" }, h("p", { class: "error" }, e instanceof ApiError ? e.message : `Something went wrong: ${e}`)));
  }
}

function selectTab(name) {
  ctx.tab = name;
  document.querySelectorAll(".tabs button").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll(".tabpanel").forEach((p) => (p.hidden = p.id !== `tab-${name}`));
  refreshTab();
}

async function start() {
  try {
    const me = await api.get("/api/me");
    $("whoami").textContent = `${me.full_name} - ${me.role.replace("_", " ").toLowerCase()}`;
    const sel = $("project");
    clear(sel, me.project_ids.map((p) => h("option", { value: p }, p)));
    ctx.project = sel.value;
    $("as-of").value = ctx.asOf;
    show(true);
    selectTab(ctx.tab);
  } catch (e) {
    if (e instanceof ApiError && e.status === 403) { session.clear(); $("login-error").textContent = "This account may not use the dashboard (office roles only)."; }
    show(false);
  }
}

setExpiredHandler(() => { show(false); toast("Your session expired. Please sign in again.", true); });
document.querySelectorAll(".tabs button").forEach((b) => b.addEventListener("click", () => selectTab(b.dataset.tab)));
$("project").addEventListener("change", (e) => { ctx.project = e.target.value; refreshTab(); });
$("as-of").addEventListener("change", (e) => { ctx.asOf = e.target.value || ctx.asOf; refreshTab(); });
$("logout").addEventListener("click", () => { session.clear(); show(false); });
$("login-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  $("login-error").textContent = "";
  const f = new FormData(ev.target);
  try { await api.login(f.get("email"), f.get("password")); ev.target.reset(); await start(); }
  catch (e) { $("login-error").textContent = e.status === 401 ? "Wrong email or password." : "Could not sign in. Try again."; }
});

if (session.get()) start(); else show(false);
