import { api } from "./api.js";
import { clear, dec, h, table } from "./util.js";

export async function renderStock(root, ctx) {
  clear(root, h("p", { class: "muted" }, "Loading..."));
  const d = await api.get(`/api/projects/${encodeURIComponent(ctx.project)}/stock?as_of=${ctx.asOf}`);
  const breaches = d.materials.filter((m) => m.rol_breach_alert_flag);
  clear(root,
    h("h2", {}, "Stock & Wastage"),
    h("div", { class: "card" }, h("h3", {}, "Reorder alerts (stock + open PO below the dynamic ROL)"),
      breaches.length ? table([
        { label: "Material", render: (r) => `${r.material_name} (${r.material_code})` },
        { label: "Stock", num: true, render: (r) => `${r.current_site_stock_qty} ${r.base_material_unit}` },
        { label: "Open PO", num: true, key: "open_po_pending_qty" },
        { label: "ROL", num: true, key: "dynamic_reorder_level_rol" },
        { label: "Order by", render: (r) => dec(r.order_by_date) },
        { label: "Stock-out", render: (r) => dec(r.expected_stockout_date) },
        { label: "Order qty", num: true, key: "recommended_order_qty" },
      ], breaches) : h("p", { class: "muted" }, "No material is below its reorder level. Stock already on approved purchase orders is counted, so there is no duplicate alert.")),
    h("div", { class: "card" }, h("h3", {}, "All materials"), table([
      { label: "Material", render: (r) => `${r.material_name} (${r.material_code})` },
      { label: "Stock", num: true, key: "current_site_stock_qty" }, { label: "Open PO", num: true, key: "open_po_pending_qty" },
      { label: "Avg/day", num: true, key: "rolling_avg_daily_consumption" }, { label: "Lead (days)", num: true, key: "actual_vendor_lead_time_days" },
      { label: "Safety", num: true, key: "dynamic_safety_stock_qty" }, { label: "ROL", num: true, key: "dynamic_reorder_level_rol" },
      { label: "EOQ", num: true, render: (r) => dec(r.dynamic_economic_order_qty_eoq) },
      { label: "Days left", num: true, render: (r) => dec(r.days_of_stock_remaining) },
      { label: "Order by", render: (r) => dec(r.order_by_date) },
      { label: "Status", render: (r) => h("span", { class: `pill ${r.rol_breach_alert_flag ? "bad" : "good"}` }, r.rol_breach_alert_flag ? "REORDER" : "OK") },
    ], d.materials)),
    h("div", { class: "card" }, h("h3", {}, "Wastage variance (issued vs theoretical consumption of measured work)"), table([
      { label: "Material", key: "material_code" }, { label: "Theoretical", num: true, key: "theoretical_consumption_qty" },
      { label: "Actual", num: true, key: "actual_consumption_qty" }, { label: "Variance", num: true, key: "wastage_variance_qty" },
      { label: "Variance %", num: true, render: (r) => dec(r.wastage_variance_pct) }, { label: "Allowed %", num: true, render: (r) => dec(r.allowable_wastage_pct) },
      { label: "", render: (r) => (r.wastage_breach_flag ? h("span", { class: "pill bad" }, "BREACH") : h("span", { class: "pill good" }, "WITHIN")) },
    ], d.wastage)),
    h("div", { class: "card" }, h("h3", {}, "Machinery fuel efficiency"), table([
      { label: "Date", key: "log_date" }, { label: "Asset", render: (r) => `${r.asset_name} (${r.asset_id})` },
      { label: "Meter", key: "meter_unit" }, { label: "Delta", num: true, key: "meter_delta" }, { label: "Diesel (L)", num: true, key: "diesel_issued_liters" },
      { label: "L/hour", num: true, render: (r) => dec(r.fuel_liters_per_hour) }, { label: "km/L", num: true, render: (r) => dec(r.fuel_km_per_liter) },
      { label: "", render: (r) => (r.fuel_anomaly_flag ? h("span", { class: "pill bad" }, "ANOMALY") : "") },
    ], d.fuel)));
}
