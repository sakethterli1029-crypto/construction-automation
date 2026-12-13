import { uuid } from "./util.js";

const KEY = "co.tokens";
export const session = {
  get() { try { return JSON.parse(sessionStorage.getItem(KEY)) || null; } catch { return null; } },
  set(t) { sessionStorage.setItem(KEY, JSON.stringify(t)); },
  clear() { sessionStorage.removeItem(KEY); },
};
let onExpired = () => {};
export const setExpiredHandler = (fn) => { onExpired = fn; };

export class ApiError extends Error {
  constructor(status, body) { super((body && (body.error || body.detail)) || `HTTP ${status}`); this.status = status; this.body = body; }
}

async function refresh() {
  const s = session.get();
  if (!s || !s.refresh_token) return false;
  const r = await fetch("/auth/refresh", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ refresh_token: s.refresh_token }) });
  if (!r.ok) return false;
  session.set(await r.json());
  return true;
}

async function raw(method, path, { body, headers = {}, form, retry = true } = {}) {
  const s = session.get();
  const h = { ...headers };
  if (s) h.Authorization = `Bearer ${s.access_token}`;
  let payload;
  if (form) payload = form;
  else if (body !== undefined) { h["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
  const resp = await fetch(path, { method, headers: h, body: payload });
  if (resp.status === 401 && retry && (await refresh())) return raw(method, path, { body, headers, form, retry: false });
  if (resp.status === 401) { session.clear(); onExpired(); }
  return resp;
}

async function json(method, path, opts) {
  const resp = await raw(method, path, opts);
  const text = await resp.text();
  let data = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = { error: text }; }
  if (!resp.ok) throw new ApiError(resp.status, data);
  return data;
}

export const api = {
  get: (path) => json("GET", path),
  post: (path, body, headers) => json("POST", path, { body, headers }),
  decide: (id, decision, note, overrides) => json("POST", `/api/approvals/${id}/decision`, { body: { decision, note: note || undefined, overrides }, headers: { "Idempotency-Key": uuid() } }),
  upload: (path, file) => { const f = new FormData(); f.append("file", file); return json("POST", path, { form: f }); },
  async download(path, filename) {
    const resp = await raw("GET", path);
    if (!resp.ok) throw new ApiError(resp.status, await resp.json().catch(() => null));
    const url = URL.createObjectURL(await resp.blob());
    const a = Object.assign(document.createElement("a"), { href: url, download: filename });
    document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(url);
  },
  async login(email, password) {
    const r = await fetch("/auth/login", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ email, password }) });
    if (!r.ok) throw new ApiError(r.status, await r.json().catch(() => null));
    session.set(await r.json());
  },
};
