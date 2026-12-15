"""Office inbox of CONFIRMED Stream #2 staging entries (material issue / inward) waiting for one-step approval.

Read-only. A row is listed while it is CONFIRMED by the site and has no ledger row yet; approving it
(promotion.approve_material_issue / approve_material_inward) writes the ledger row and removes it from this list.
Base-unit quantities come from the deterministic normalize_movement, never from the UI.
"""
from typing import List

from app.db import fetch_all
from app.engine.inventory import normalize_movement
from app.services.stream2_material import conversions

STAGING_APPROVAL_STREAMS = ("MI", "IN")


def list_staging_approvals(conn, project_id: str) -> List[dict]:
    items = _issues(conn, project_id) + _inwards(conn, project_id)
    return sorted(items, key=lambda i: (i["submitted_at"], str(i["staging_id"])))


def _issues(conn, project_id: str) -> List[dict]:
    rows = fetch_all(conn, """
        SELECT s.staging_id, s.project_id, s.material_code, m.material_name, m.base_material_unit,
               s.section_id, c.section_name AS official_section_name, s.qty_issued_or_consumed, s.unit,
               s.timestamp, u.full_name AS submitted_by
        FROM public.material_issue_staging s
        JOIN public.materials m ON m.project_id = s.project_id AND m.material_code = s.material_code
        LEFT JOIN public.custom_sections c ON c.project_id = s.project_id AND c.section_id = s.section_id
        LEFT JOIN public.user_roles u ON u.user_id = s.submitted_by_user_id
        WHERE s.project_id = %s AND s.entry_confirmation_status = 'CONFIRMED'
          AND NOT EXISTS (SELECT 1 FROM public.material_issues i WHERE i.staging_id = s.staging_id)
        ORDER BY s.timestamp, s.staging_id""", (project_id,))
    out = []
    for r in rows:
        _, base_qty = normalize_movement(conversions(conn, project_id, r["material_code"]),
                                         r["qty_issued_or_consumed"], r["unit"])
        qty = f"{r['qty_issued_or_consumed']} {r['unit']}"
        out.append({
            "stream": "MI", "label": "Material issue", "staging_id": r["staging_id"], "project_id": project_id,
            "subject_ref": f"{r['material_code']} · {qty} → {r['official_section_name'] or r['section_id']}",
            "submitted_by": r["submitted_by"], "submitted_at": r["timestamp"],
            "details": {
                "material": f"{r['material_name']} ({r['material_code']})",
                "section": r["official_section_name"] or r["section_id"],
                "quantity_issued": qty,
                "quantity_in_base_unit": f"{base_qty} {r['base_material_unit']}",
            },
        })
    return out


def _inwards(conn, project_id: str) -> List[dict]:
    rows = fetch_all(conn, """
        SELECT s.staging_id, s.challan_no, s.po_number, s.material_code, m.material_name, m.base_material_unit,
               s.qty_received, s.unit, s.weighbridge_net_weight, s.fuel_rate_per_liter, s.delivery_timestamp,
               v.vendor_name, u.full_name AS submitted_by
        FROM public.material_inward_staging s
        JOIN public.materials m ON m.project_id = s.project_id AND m.material_code = s.material_code
        LEFT JOIN public.vendors v ON v.vendor_id = s.vendor_id
        LEFT JOIN public.user_roles u ON u.user_id = s.submitted_by_user_id
        WHERE s.project_id = %s AND s.entry_confirmation_status = 'CONFIRMED'
          AND NOT EXISTS (SELECT 1 FROM public.material_receipts i WHERE i.staging_id = s.staging_id)
        ORDER BY s.delivery_timestamp, s.staging_id""", (project_id,))
    out = []
    for r in rows:
        _, base_qty = normalize_movement(conversions(conn, project_id, r["material_code"]),
                                         r["qty_received"], r["unit"], r["weighbridge_net_weight"])
        received = (f"{r['qty_received']} {r['unit']}" if r["qty_received"] is not None
                    else f"{r['weighbridge_net_weight']} KG (weighbridge)")
        details = {
            "challan_no": r["challan_no"], "vendor": r["vendor_name"], "po_number": r["po_number"] or "not linked",
            "material": f"{r['material_name']} ({r['material_code']})", "quantity_received": received,
            "quantity_in_base_unit": f"{base_qty} {r['base_material_unit']}",
        }
        if r["weighbridge_net_weight"] is not None and r["qty_received"] is not None:
            details["weighbridge_net_weight"] = f"{r['weighbridge_net_weight']} KG"
        if r["fuel_rate_per_liter"] is not None:
            details["fuel_rate_per_liter"] = str(r["fuel_rate_per_liter"])
        out.append({
            "stream": "IN", "label": "Material inward", "staging_id": r["staging_id"], "project_id": project_id,
            "subject_ref": f"Challan {r['challan_no']} · {r['material_code']} · {received}",
            "submitted_by": r["submitted_by"], "submitted_at": r["delivery_timestamp"], "details": details,
        })
    return out
