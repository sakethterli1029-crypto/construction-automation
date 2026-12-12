"""Generate the two self-consistent synthetic fixtures for Slice 1.

* Project Sandbox-1 (PRJ-SBX-1): brand-new Rs 3.5 Cr G+3 net-zero office block
  (PRIVATE_COMMERCIAL), 42 BOQ items, 9 self-named sections, ~28 WBS
  activities, 8 priority materials, 5 vendors/POs, 4 subcontractors and a few
  weeks of Stream #1 / #2 activity.
* Project Sandbox-2 (PRJ-SBX-2): ongoing Rs 2.5 Cr GOVT_PSU community hall,
  onboarded mid-execution through all four cutover baseline sub-tables, plus
  post-cutover activity.

Every row is built as a Pydantic model (so it is validated), all arithmetic
is Decimal, and the output is deterministic (uuid5 ids, seeded RNG).

Usage:
    python scripts/generate_fake_project.py --write-json fixtures
    python scripts/generate_fake_project.py --load-db       # uses DATABASE_URL
"""
import argparse
import json
import random
import sys
import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import ROUND_DOWN, ROUND_HALF_UP, Decimal
from pathlib import Path
from typing import Dict, Iterable, List, Optional, Tuple

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.engine.eot import downtime_hours  # noqa: E402
from app.engine.engineering import theoretical_steel_weight_kg  # noqa: E402
from app.engine.fuel import fuel_efficiency  # noqa: E402
from app.engine.invoice_match import (  # noqa: E402
    gst_180_day_itc_due_date, match_material_invoice, match_rental_invoice, rental_billable_units,
)
from app.engine.measurement import compute_line_qty  # noqa: E402
from app.engine.qaqc import cube_result_status  # noqa: E402
from app.engine.units import normalize_to_base_unit  # noqa: E402
from app.models import (  # noqa: E402
    TABLE_ORDER, CustomSection, CutoverMaterialBaseline, CutoverProjectBaseline,
    CutoverSectionBoqBaseline, CutoverSubcontractorBaseline, EmbEntry, EntityCreditLimit,
    MasterBoqItem, Material, MaterialConsumptionNorm, MaterialInwardStaging, MaterialIssue,
    MaterialIssueStaging, MaterialReceipt, MaterialUnitConversion, PourBatch, Project, ProjectSubcontractor,
    PurchaseOrder, PurchaseOrderLine, SectionBoqAllocation, Subcontractor, SubcontractorWorkRate,
    UserProjectAssignment, UserRole, Vendor, WbsActivity, WbsDependency, WorkDoneStaging,
    AttendanceRegister, AttendanceStaging, BankInstrument, BarBendingSchedule, CubeTestReminder, HindranceLog,
    HindranceStaging, ItpQualityBaseline, MachineryAsset, MachineryLog, MachineryLogStaging, QaQcCheck, QaQcStaging,
    SitePettyCashExpense, SiteIndent, SiteIndentStaging, SubcontractorAdvance, SurveyCrossSection, TradeWageRate,
    TreasuryTransaction, VariationOrder, VendorInvoice,
)
from app.models.common import TableModel  # noqa: E402

D = Decimal
IST = timezone(timedelta(hours=5, minutes=30))
NAMESPACE = uuid.UUID("5d0b7c1e-2f4a-4c6b-9e1d-3a7f0c2b8e41")
RNG_SEED = 20261210

ENTITY_ID = "ENT-SBX-01"
SBX1 = "PRJ-SBX-1"
SBX2 = "PRJ-SBX-2"
SANDBOX_PROJECT_IDS = (SBX1, SBX2)
INTEGER_UNITS = frozenset({"NOS", "LS", "POINT"})


def uid(key: str) -> uuid.UUID:
    return uuid.uuid5(NAMESPACE, key)


def q2(x: Decimal) -> Decimal:
    return x.quantize(D("0.01"), rounding=ROUND_HALF_UP)


def q3(x: Decimal) -> Decimal:
    return x.quantize(D("0.001"), rounding=ROUND_HALF_UP)


def unit_quantum(unit: str) -> Decimal:
    return D("1") if unit in INTEGER_UNITS else D("0.001")


def ist(y: int, m: int, d: int, hh: int = 10, mm: int = 0) -> datetime:
    return datetime(y, m, d, hh, mm, tzinfo=IST)


# ---------------------------------------------------------------------------
# Users, vendors, subcontractors (entity level)
# ---------------------------------------------------------------------------
# key, full_name, role, approval_limit_inr, phone, assigned projects
USERS = [
    ("DIR-01", "Sandbox Director", "DIRECTOR", "100000000.00", "+919000010001", (SBX1, SBX2)),
    ("ADM-01", "Sandbox Admin", "ADMIN", "500000.00", "+919000010002", (SBX1, SBX2)),
    ("BE-01", "Sandbox Billing Engineer", "BILLING_ENGINEER", "200000.00", "+919000010003", (SBX1, SBX2)),
    ("SE-01", "Sandbox Site Engineer 1", "SITE_ENGINEER", "0", "+919000010004", (SBX1,)),
    ("SE-02", "Sandbox Site Engineer 2", "SITE_ENGINEER", "0", "+919000010005", (SBX2,)),
    ("SK-01", "Sandbox Storekeeper 1", "STOREKEEPER", "0", "+919000010006", (SBX1,)),
    ("SK-02", "Sandbox Storekeeper 2", "STOREKEEPER", "0", "+919000010007", (SBX2,)),
    ("SUP-01", "Sandbox Supervisor 1", "SUPERVISOR", "0", "+919000010008", (SBX1,)),
    ("OP-01", "Sandbox Operator 1", "OPERATOR", "0", "+919000010009", (SBX1,)),
]
USER_IDS: Dict[str, uuid.UUID] = {u[0]: uid(f"user:{u[0]}") for u in USERS}

VENDORS = [
    ("V-001", "Sandbox Cement Traders", "36AABCS1001A1Z5", 30),
    ("V-002", "Sandbox Steel Stockists", "36AABCS1002B1Z3", 45),
    ("V-003", "Sandbox Aggregates & M-Sand", "36AABCS1003C1Z1", 15),
    ("V-004", "Sandbox AAC Blocks & Chemicals", "36AABCS1004D1Z9", 30),
    ("V-005", "Sandbox RMC & Fuels", "36AABCS1005E1Z7", 21),
]

SUBCONTRACTORS = [
    ("SC-01", "Sandbox Shuttering Works"),
    ("SC-02", "Sandbox Bar Benders"),
    ("SC-03", "Sandbox Masonry Gang"),
    ("SC-04", "Sandbox Plaster & Finishes"),
]

ASSETS = [
    dict(asset_id="AST-EXC-01", asset_name="Hydraulic excavator 20T (owned)", asset_type="EXCAVATOR",
         ownership_type="owned", owned_asset_daily_cost=D("18000.00"), meter_unit="HOURS",
         standard_fuel_liters_per_hour=D("12.000")),
    dict(asset_id="AST-TIP-01", asset_name="Tipper truck 10 cum (rented)", asset_type="TIPPER",
         ownership_type="rented", rental_billing_basis="DAILY", rental_rate=D("6500.00"), meter_unit="KM",
         standard_km_per_liter=D("3.500"), vendor_id="V-005"),
    dict(asset_id="AST-JCB-01", asset_name="JCB backhoe loader (rented)", asset_type="BACKHOE",
         ownership_type="rented", rental_billing_basis="HOURLY", rental_rate=D("1100.00"), meter_unit="HOURS",
         standard_fuel_liters_per_hour=D("6.500"), vendor_id="V-005"),
]

# ---------------------------------------------------------------------------
# Work packages (WBS granularity = section x package)
# ---------------------------------------------------------------------------
PACKAGE_BY_PREFIX = {
    "EW": "EWK", "PCC": "EWK",
    "RCC": "STR", "SHT": "STR", "STL": "STR",
    "MAS": "MAS",
    "DRW": "MEP", "PLB": "MEP", "ELE": "MEP",
    "PLS": "FIN", "FLR": "FIN", "PNT": "FIN", "WPF": "FIN",
    "SUS": "SUS", "PS": "SUS",
}
PACKAGE_ORDER = ("EWK", "STR", "MAS", "MEP", "FIN", "SUS")
PACKAGE_NAMES = {
    "EWK": "Earthwork, anti-termite & PCC",
    "STR": "RCC structure (concrete, formwork, reinforcement)",
    "MAS": "Masonry",
    "MEP": "Doors, windows, plumbing & electrical",
    "FIN": "Plaster, flooring, waterproofing & painting",
    "SUS": "Sustainability & provisional works",
}
PACKAGE_DAYS = {"EWK": 30, "STR": 35, "MAS": 30, "MEP": 40, "FIN": 45, "SUS": 30}
FOUNDATION_STR_DAYS = 45


def package_of(boq_item_code: str) -> str:
    return PACKAGE_BY_PREFIX[boq_item_code.split("-")[0]]


# ---------------------------------------------------------------------------
# Fixture container
# ---------------------------------------------------------------------------
@dataclass
class Fixture:
    name: str
    rows: Dict[str, List[TableModel]] = field(default_factory=lambda: defaultdict(list))

    def add(self, *models: TableModel) -> None:
        for m in models:
            self.rows[m.TABLE].append(m)

    def ordered_tables(self) -> Iterable[Tuple[str, List[TableModel]]]:
        for table in TABLE_ORDER:
            if self.rows.get(table):
                yield table, self.rows[table]

    def to_json(self) -> dict:
        return {
            "fixture": self.name,
            "tables": {t: [m.model_dump(mode="json") for m in rows] for t, rows in self.ordered_tables()},
        }


def build_shared() -> Fixture:
    fx = Fixture("entity_shared")
    fx.add(EntityCreditLimit(
        entity_or_division_id=ENTITY_ID,
        sanctioned_bg_limit=D("20000000.00"),
        sanctioned_cc_od_limit=D("15000000.00"),
        active_tender_bid_value=D("45000000.00"),
    ))
    for key, name, role, limit, phone, _ in USERS:
        fx.add(UserRole(user_id=USER_IDS[key], entity_or_division_id=ENTITY_ID, full_name=name,
                        role=role, approval_limit_inr=D(limit), whatsapp_phone_e164=phone))
    for vid, name, gstin, credit in VENDORS:
        fx.add(Vendor(vendor_id=vid, entity_or_division_id=ENTITY_ID, vendor_name=name,
                      gstin=gstin, credit_days=credit))
    for sid, name in SUBCONTRACTORS:
        fx.add(Subcontractor(subcontractor_id=sid, entity_or_division_id=ENTITY_ID, subcontractor_name=name))
    for asset in ASSETS:
        fx.add(MachineryAsset(entity_or_division_id=ENTITY_ID, **asset))
    return fx


# ---------------------------------------------------------------------------
# Generic project builder
# ---------------------------------------------------------------------------
def split_qty(qty: Decimal, unit: str, weights: List[Tuple[str, int]]) -> List[Tuple[str, Decimal]]:
    """Split a contracted qty across sections; shares sum exactly to qty."""
    quantum = unit_quantum(unit)
    total_w = D(sum(w for _, w in weights))
    shares = [(sid, (qty * D(w) / total_w).quantize(quantum, rounding=ROUND_DOWN)) for sid, w in weights[:-1]]
    shares.append((weights[-1][0], qty - sum((s for _, s in shares), D(0))))
    assert all(s > 0 for _, s in shares), f"non-positive ceiling share for qty {qty} {unit}"
    return shares


class ProjectBuilder:
    def __init__(self, spec: dict):
        self.spec = spec
        self.pid = spec["project_id"]
        self.fx = Fixture(spec["fixture_name"])
        self.rng = random.Random(f"{RNG_SEED}:{self.pid}")
        self.boq: Dict[str, MasterBoqItem] = {}
        self.allocations: Dict[Tuple[str, str], Decimal] = {}     # (section, item) -> ceiling
        self.wbs_by_section_pkg: Dict[Tuple[str, str], str] = {}
        self.conversions: Dict[str, Dict[str, Decimal]] = {}
        self.opening_exec: Dict[Tuple[str, str], Decimal] = {}
        self.pours: Dict[str, uuid.UUID] = {}                     # work-done key -> pour_batch_id

    # -- helpers ------------------------------------------------------------
    def gps(self) -> str:
        lat, lng = self.spec["site_gps"]
        jitter = lambda: D(self.rng.randint(-900, 900)) / D(1000000)  # noqa: E731
        return f"{D(lat) + jitter():.6f},{D(lng) + jitter():.6f}"

    # -- masters ------------------------------------------------------------
    def build_project(self) -> None:
        s = self.spec
        self.fx.add(Project(
            project_id=self.pid, entity_or_division_id=ENTITY_ID, project_name=s["project_name"],
            client_name=s["client_name"], client_category=s["client_category"],
            contract_value=s["contract_value"], start_date=s["start_date"],
            planned_duration_days=s["planned_duration_days"],
            budget_at_completion=q2(s["contract_value"] * s["bac_ratio"]),
            client_payment_credit_days=s["client_payment_credit_days"],
            client_advance_recovery_pct=s["client_advance_recovery_pct"],
            defect_liability_period_months=s["defect_liability_period_months"],
            tds_pct=s["tds_pct"], gst_tds_pct=s["gst_tds_pct"], bocw_cess_pct=s["bocw_cess_pct"],
        ))
        for key, _, _, _, _, projects in USERS:
            if self.pid in projects:
                self.fx.add(UserProjectAssignment(user_id=USER_IDS[key], project_id=self.pid))

    def build_boq_and_sections(self) -> None:
        s = self.spec
        for sid, name, parent in s["sections"]:
            self.fx.add(CustomSection(project_id=self.pid, section_id=sid, section_name=name,
                                      parent_section_id=parent))
        running = D(0)
        balancing = None
        for code, desc, unit, qty, rate, _ in s["boq"]:
            if rate is None:
                balancing = (code, desc, unit, qty)
                continue
            running += q2(D(qty) * D(rate))
        items = []
        for code, desc, unit, qty, rate, alloc_key in s["boq"]:
            if rate is None:
                rate = s["contract_value"] - running        # LS x 1 balances to contract value
                assert D(qty) == 1 and rate > 0, "balancing provisional sum must be 1 LS and positive"
            item = MasterBoqItem(project_id=self.pid, boq_item_code=code, item_description=desc, unit=unit,
                                 contracted_qty=D(qty), unit_rate=D(rate), gst_slab=D("18"),
                                 retention_pct=s["retention_pct"])
            items.append((item, alloc_key))
            self.boq[code] = item
        assert balancing is not None
        total = sum((q2(i.contracted_qty * i.unit_rate) for i, _ in items), D(0))
        assert total == s["contract_value"], (total, s["contract_value"])
        for item, alloc_key in items:
            self.fx.add(item)
            for sid, share in split_qty(item.contracted_qty, item.unit, s["alloc"][alloc_key]):
                self.allocations[(sid, item.boq_item_code)] = share
                self.fx.add(SectionBoqAllocation(project_id=self.pid, section_id=sid,
                                                 boq_item_code=item.boq_item_code,
                                                 section_allocated_qty_ceiling=share))

    def build_wbs(self) -> None:
        s = self.spec
        chain: List[str] = s["chain"]
        leaf_order = [sid for sid, _, _ in s["sections"] if any(k[0] == sid for k in self.allocations)]
        # value of every (section, package)
        value: Dict[Tuple[str, str], Decimal] = defaultdict(lambda: D(0))
        main_item: Dict[Tuple[str, str], Tuple[Decimal, str]] = {}
        for (sid, code), ceiling in self.allocations.items():
            item = self.boq[code]
            v = q2(ceiling * item.unit_rate)
            key = (sid, package_of(code))
            value[key] += v
            if key not in main_item or v > main_item[key][0]:
                main_item[key] = (v, code)
        activities = [(sid, pkg) for sid in leaf_order for pkg in PACKAGE_ORDER if (sid, pkg) in value]

        def code_of(sid: str, pkg: str) -> str:
            return f"WBS-{sid[4:]}-{pkg}"

        def nearest_prev_str(sid: str) -> Optional[Tuple[str, str]]:
            if sid in chain:
                for prev in reversed(chain[:chain.index(sid)]):
                    if (prev, "STR") in value:
                        return (prev, "STR")
                return None
            for prev in reversed(chain):
                if (prev, "STR") in value:
                    return (prev, "STR")
            return None

        preds: Dict[Tuple[str, str], List[Tuple[Tuple[str, str], str, int]]] = defaultdict(list)
        for sid, pkg in activities:
            here = lambda p: (sid, p) in value  # noqa: E731
            a = (sid, pkg)
            if pkg == "EWK":
                prev = nearest_prev_str(sid) if sid in chain else None
                if prev:
                    preds[a].append((prev, "FS", 0))
            elif pkg == "STR":
                if here("EWK"):
                    preds[a].append(((sid, "EWK"), "FS", 0))
                prev = nearest_prev_str(sid) if sid in chain else None
                if prev:
                    preds[a].append((prev, "FS", 7))
                if sid not in chain:
                    preds[a].append(((chain[0], "EWK"), "FS", 0))
            elif pkg == "MAS":
                preds[a].append(((sid, "STR"), "FS", 14) if here("STR") else (nearest_prev_str(sid), "FS", 0))
            elif pkg == "MEP":
                preds[a].append(((sid, "MAS"), "SS", 10) if here("MAS") else ((sid, "STR"), "FS", 0))
            elif pkg == "FIN":
                if here("MAS"):
                    preds[a].append(((sid, "MAS"), "FS", 0))
                elif here("STR"):
                    preds[a].append(((sid, "STR"), "FS", 0))
                else:
                    preds[a].append((nearest_prev_str(sid), "FS", 0))
                if here("MEP"):
                    preds[a].append(((sid, "MEP"), "FF", 5))
            elif pkg == "SUS":
                for p in ("FIN", "STR", "EWK"):
                    if here(p):
                        preds[a].append(((sid, p), "FS", 0))
                        break
                else:
                    preds[a].append((nearest_prev_str(sid), "FS", 0))

        # deterministic forward pass for planned dates (activities are already topologically ordered)
        es: Dict[Tuple[str, str], int] = {}
        ef: Dict[Tuple[str, str], int] = {}
        for a in activities:
            dur = FOUNDATION_STR_DAYS if (a[1] == "STR" and a[0] == chain[0]) else PACKAGE_DAYS[a[1]]
            start = 0
            for p, dtype, lag in preds[a]:
                assert p in ef, f"predecessor {p} of {a} not scheduled yet"
                if dtype == "FS":
                    start = max(start, ef[p] + 1 + lag)
                elif dtype == "SS":
                    start = max(start, es[p] + lag)
                else:  # FF
                    start = max(start, ef[p] + lag - dur + 1)
            es[a], ef[a] = start, start + dur - 1
        assert max(ef.values()) < s["planned_duration_days"], "baseline overruns planned_duration_days"

        # planned value: cost-basis share of BAC; the last activity absorbs rounding
        bac = q2(s["contract_value"] * s["bac_ratio"])
        total_value = sum(value.values(), D(0))
        pv: Dict[Tuple[str, str], Decimal] = {a: q2(value[a] * bac / total_value) for a in activities}
        pv[activities[-1]] += bac - sum(pv.values(), D(0))
        assert sum(pv.values(), D(0)) == bac

        for a in activities:
            sid, pkg = a
            code = code_of(sid, pkg)
            self.wbs_by_section_pkg[a] = code
            section_name = next(n for i, n, _ in s["sections"] if i == sid)
            self.fx.add(WbsActivity(
                project_id=self.pid, wbs_code=code, activity_name=f"{section_name}: {PACKAGE_NAMES[pkg]}",
                section_id=sid, boq_item_code=main_item[a][1],
                planned_start_date=s["start_date"] + timedelta(days=es[a]),
                planned_end_date=s["start_date"] + timedelta(days=ef[a]),
                planned_value_curve=pv[a],
            ))
        for a in activities:
            for p, dtype, lag in preds[a]:
                self.fx.add(WbsDependency(project_id=self.pid, wbs_code=code_of(*a),
                                          predecessor_wbs_code=code_of(*p), dependency_type=dtype, lag_days=lag))

    def build_materials(self) -> None:
        s = self.spec
        duration = D(s["planned_duration_days"])
        norms_by_material: Dict[str, List[Tuple[str, Decimal]]] = defaultdict(list)
        for boq_code, mat_code, norm in s["norms"]:
            norms_by_material[mat_code].append((boq_code, D(norm)))
        for m in s["materials"]:
            wastage = D(m["wastage"])
            estimated = sum(
                (q3(norm * self.boq[boq_code].contracted_qty * (1 + wastage / 100))
                 for boq_code, norm in norms_by_material[m["code"]]),
                D(0),
            )
            avg_daily = q3(estimated / duration)
            self.fx.add(Material(
                project_id=self.pid, material_code=m["code"], material_name=m["name"],
                base_material_unit=m["base"], total_project_estimated_qty=estimated,
                unit_purchase_price=D(m["price"]), criticality_priority_flag=m["criticality"],
                ordering_cost_per_po=D(m["ordering_cost"]),
                holding_cost_per_unit_period=D(m["holding"]) if m.get("holding") else None,
                carrying_cost_pct=D(m["carrying_pct"]) if m.get("carrying_pct") is not None else None,
                min_order_qty_moq=D(m["moq"]),
                site_storage_capacity_limit=D(m["storage"]) if m.get("storage") else None,
                avg_lead_time_days=D(m["lead"][0]), max_lead_time_days=D(m["lead"][1]),
                planned_avg_daily_consumption=avg_daily, max_daily_consumption=q3(avg_daily * D("1.6")),
                safety_stock_days=D(m["safety_days"]),
            ))
            self.conversions[m["code"]] = {u: D(f) for u, f in m["conversions"].items()}
            assert self.conversions[m["code"]].get(m["base"]) == D(1), "base unit needs an identity factor"
            for from_unit, factor in m["conversions"].items():
                self.fx.add(MaterialUnitConversion(project_id=self.pid, material_code=m["code"],
                                                   from_unit=from_unit, unit_conversion_factor=D(factor)))
        wastage_of = {m["code"]: D(m["wastage"]) for m in s["materials"]}
        for boq_code, mat_code, norm in s["norms"]:
            self.fx.add(MaterialConsumptionNorm(project_id=self.pid, boq_item_code=boq_code, material_code=mat_code,
                                                theoretical_qty_per_unit_work=D(norm),
                                                allowable_wastage_pct=wastage_of[mat_code]))

    def build_procurement_and_subs(self) -> None:
        s = self.spec
        for po_number, po_date, vendor_id, lines in s["pos"]:
            # Seeded POs are already approved by the Director (deterministic timestamp: noon IST on the PO date).
            self.fx.add(PurchaseOrder(
                project_id=self.pid, po_number=po_number, po_date=po_date, vendor_id=vendor_id,
                po_approval_status="APPROVED", approved_by_user_id=USER_IDS["DIR-01"], created_by_user_id=USER_IDS["BE-01"],
                approved_at=datetime(po_date.year, po_date.month, po_date.day, 12, 0, tzinfo=IST)))
            for mat, qty, rate in lines:
                self.fx.add(PurchaseOrderLine(project_id=self.pid, po_number=po_number, material_code=mat,
                                              po_qty=D(qty), po_unit_rate=D(rate)))
        for sub_id, recovery, rates in s["subs"]:
            self.fx.add(ProjectSubcontractor(project_id=self.pid, subcontractor_id=sub_id,
                                             advance_recovery_pct=D(recovery)))
            for boq_code, piece_rate in rates:
                assert D(piece_rate) < self.boq[boq_code].unit_rate, "piece rate must stay below client rate"
                self.fx.add(SubcontractorWorkRate(project_id=self.pid, subcontractor_id=sub_id,
                                                  boq_item_code=boq_code, piece_rate=D(piece_rate)))

    # -- cutover ------------------------------------------------------------
    def build_cutover(self) -> None:
        c = self.spec.get("cutover")
        if not c:
            return
        s = self.spec
        retention_pcts = {i.retention_pct for i in self.boq.values()}
        assert len(retention_pcts) == 1, "fixture assumes a uniform retention_pct"
        retention_pct = retention_pcts.pop()
        executed_value = D(0)
        billed_amount = D(0)
        rows = []
        for (sid, code), ceiling in self.allocations.items():
            pkg = package_of(code)
            frac = c["executed_fraction"].get((sid, pkg), D(0))
            if frac <= 0:
                continue
            item = self.boq[code]
            executed = (ceiling * frac).quantize(unit_quantum(item.unit), rounding=ROUND_DOWN)
            if executed <= 0:
                continue
            billed_qty = (executed * c["billed_fraction"][(sid, pkg)]).quantize(
                unit_quantum(item.unit), rounding=ROUND_DOWN)
            executed_value += q2(executed * item.unit_rate)
            billed_amount += q2(billed_qty * item.unit_rate)
            self.opening_exec[(sid, code)] = executed
            rows.append(CutoverSectionBoqBaseline(project_id=self.pid, section_id=sid, boq_item_code=code,
                                                  opening_executed_qty=executed))
        advance_received = q2(s["contract_value"] * c["mobilisation_advance_pct"] / 100)
        advance_recovered = q2(billed_amount * s["client_advance_recovery_pct"] / 100)
        assert advance_recovered <= advance_received
        self.fx.add(CutoverProjectBaseline(
            project_id=self.pid, cutover_date=c["date"],
            opening_billed_amount=billed_amount,
            opening_actual_cost_spent=q2(executed_value * c["cost_ratio"]),
            opening_locked_retention=q2(billed_amount * retention_pct / 100),
            opening_client_advance_balance=advance_received - advance_recovered,
        ))
        self.fx.add(*rows)
        for mat, qty in c["stock"].items():
            self.fx.add(CutoverMaterialBaseline(project_id=self.pid, material_code=mat, opening_stock_qty=D(qty)))
        for sub, amount in c["sub_advance"].items():
            self.fx.add(CutoverSubcontractorBaseline(project_id=self.pid, subcontractor_id=sub,
                                                     opening_subcontractor_advance=D(amount)))

    # -- Stream #1 ----------------------------------------------------------
    def build_work_done(self) -> None:
        cumulative: Dict[Tuple[str, str], Decimal] = dict(self.opening_exec)
        for e in sorted(self.spec["work_done"], key=lambda x: x["ts"]):
            staging_id = uid(f"wds:{self.pid}:{e['key']}")
            code = e["boq"]
            item = self.boq[code]
            sid = e["section"]
            gps = self.gps()
            dims = {k: (D(e[k]) if e.get(k) is not None else None) for k in ("l", "b", "d", "n")}
            wbs = self.wbs_by_section_pkg.get((sid, package_of(code))) if sid else None
            pour = uid(f"pour:{self.pid}:{e['key']}") if code.startswith("RCC-") else None
            photo = f"site-proof/{self.pid}/{staging_id}.jpg"
            state = e["state"]
            self.fx.add(WorkDoneStaging(
                staging_id=staging_id, project_id=self.pid, submitted_by_user_id=USER_IDS[e["by"]],
                section_name=e["typed"], section_id=sid, wbs_code=wbs, boq_item_code=code,
                entry_type=e.get("type", "ADD"), subcontractor_id=e.get("sub"), pour_batch_id=pour,
                length_m=dims["l"], breadth_m=dims["b"], depth_or_height_m=dims["d"],
                count_or_raw_qty=dims["n"], unit=item.unit, live_photo_proof=photo, gps_coords=gps,
                timestamp=e["ts"],
                entry_confirmation_status="PENDING" if state == "STAGING_PENDING" else "CONFIRMED",
            ))
            if state == "STAGING_PENDING":
                continue
            if pour is not None:
                self.pours[e["key"]] = pour
                self.fx.add(PourBatch(
                    pour_batch_id=pour, project_id=self.pid, staging_id=staging_id, section_id=sid,
                    boq_item_code=code, pour_date=e["ts"].astimezone(IST).date(),
                    submitted_by_user_id=USER_IDS[e["by"]]))
            qty = compute_line_qty(dims["l"], dims["b"], dims["d"], dims["n"])
            signed = qty if e.get("type", "ADD") == "ADD" else -qty
            key = (sid, code)
            cumulative[key] = cumulative.get(key, D(0)) + signed
            assert 0 <= cumulative[key] <= self.allocations[key], f"ceiling breach in fixture {key}"
            approved = state == "APPROVED"
            approved_at = datetime.combine(e["ts"].date() + timedelta(days=1), time(17, 30), IST)
            self.fx.add(EmbEntry(
                emb_entry_id=uid(f"emb:{self.pid}:{e['key']}"), project_id=self.pid, staging_id=staging_id,
                section_id=sid, wbs_code=wbs, boq_item_code=code, entry_type=e.get("type", "ADD"),
                subcontractor_id=e.get("sub"), pour_batch_id=pour,
                length_m=dims["l"], breadth_m=dims["b"], depth_or_height_m=dims["d"], count_or_raw_qty=dims["n"],
                unit=item.unit, computed_qty=qty, cumulative_qty=cumulative[key],
                photo_and_gps_audit_link=f"storage://private/{photo}?gps={gps}", timestamp=e["ts"],
                billing_engineer_emb_approval="APPROVED" if approved else "PENDING",
                approved_by_user_id=USER_IDS["BE-01"] if approved else None,
                approved_at=approved_at if approved else None,
            ))

    # -- Stream #2 ----------------------------------------------------------
    def build_material_flows(self) -> None:
        for r in self.spec["receipts"]:
            staging_id = uid(f"mis:{self.pid}:{r['key']}")
            qty = D(r["qty"]) if r.get("qty") else None
            wb = D(r["wb_kg"]) if r.get("wb_kg") else None
            fuel = D(r["fuel_rate"]) if r.get("fuel_rate") else None
            photo = f"challans/{self.pid}/{staging_id}.jpg"
            confirmed = r.get("state", "CONFIRMED") == "CONFIRMED"
            common = dict(project_id=self.pid, challan_no=r["challan"], vendor_id=r["vendor"], po_number=r["po"],
                          material_code=r["material"], qty_received=qty, unit=r.get("unit"),
                          weighbridge_net_weight=wb, fuel_rate_per_liter=fuel,
                          delivery_timestamp=r["ts"], challan_photo=photo)
            self.fx.add(MaterialInwardStaging(staging_id=staging_id, submitted_by_user_id=USER_IDS[r["by"]],
                                              entry_confirmation_status="CONFIRMED" if confirmed else "PENDING",
                                              **common))
            if not confirmed:
                continue
            factor = self.conversions[r["material"]][r["unit"] if qty is not None else "KG"]
            base_qty = normalize_to_base_unit(qty if qty is not None else wb, factor)
            self.fx.add(MaterialReceipt(receipt_id=uid(f"rcpt:{self.pid}:{r['key']}"), staging_id=staging_id,
                                        unit_conversion_factor=factor, received_qty_base_unit=base_qty, **common))
        for i in self.spec["issues"]:
            staging_id = uid(f"iss:{self.pid}:{i['key']}")
            sid = i.get("section")
            wbs = self.wbs_by_section_pkg.get((sid, i["pkg"])) if sid else None
            confirmed = i.get("state", "CONFIRMED") == "CONFIRMED"
            self.fx.add(MaterialIssueStaging(
                staging_id=staging_id, project_id=self.pid, submitted_by_user_id=USER_IDS[i["by"]],
                material_code=i["material"], section_name=i["typed"], section_id=sid, wbs_code=wbs,
                qty_issued_or_consumed=D(i["qty"]), unit=i["unit"], timestamp=i["ts"],
                entry_confirmation_status="CONFIRMED" if confirmed else "PENDING",
            ))
            if not confirmed:
                continue
            factor = self.conversions[i["material"]][i["unit"]]
            self.fx.add(MaterialIssue(
                issue_id=uid(f"issue:{self.pid}:{i['key']}"), project_id=self.pid, staging_id=staging_id,
                material_code=i["material"], section_id=sid, wbs_code=wbs, qty_issued_or_consumed=D(i["qty"]),
                unit=i["unit"], unit_conversion_factor=factor,
                issued_qty_base_unit=normalize_to_base_unit(D(i["qty"]), factor), timestamp=i["ts"],
            ))

    # -- Streams #3-#7, QA/QC lock, commercial & treasury, engineering imports (Slice 4A) -------------------
    def _wbs(self, sid, pkg):
        return self.wbs_by_section_pkg.get((sid, pkg)) if sid and pkg else None

    def build_ops(self) -> None:
        ops = self.spec.get("ops")
        if not ops:
            return
        self._wage_cards(ops)
        self._attendance(ops)
        self._machinery(ops)
        self._indents(ops)
        self._hindrances(ops)
        self._quality(ops)
        self._commercial(ops)
        self._engineering(ops)

    def _wage_cards(self, ops) -> None:
        for trade, rate in ops["wage_cards"]:
            self.fx.add(TradeWageRate(project_id=self.pid, trade=trade, standard_daily_wage_rate=D(rate)))

    def _attendance(self, ops) -> None:
        for a in ops["attendance"]:
            staging_id = uid(f"att:{self.pid}:{a['key']}")
            confirmed = a.get("state", "CONFIRMED") == "CONFIRMED"
            common = dict(
                project_id=self.pid, attendance_date=a["date"], employment_type=a["emp"],
                subcontractor_id=a.get("sub"), trade=a["trade"], morning_muster_headcount=a["muster"],
                gate_biometric_headcount=a.get("bio"), wbs_allocated_headcount=a["alloc"],
                headcount_photo_proof=f"headcount/{self.pid}/{staging_id}.jpg", shift_hours=D(a.get("shift", "8")),
                wbs_code=self._wbs(a["section"], a.get("pkg")), timestamp=a["ts"])
            self.fx.add(AttendanceStaging(
                staging_id=staging_id, submitted_by_user_id=USER_IDS[a["by"]], section_name=a["typed"],
                section_id=a["section"], entry_confirmation_status="CONFIRMED" if confirmed else "PENDING", **common))
            if confirmed:
                self.fx.add(AttendanceRegister(attendance_id=uid(f"attreg:{self.pid}:{a['key']}"),
                                               staging_id=staging_id, section_id=a["section"], **common))

    def _machinery(self, ops) -> None:
        assets = {a["asset_id"]: a for a in ASSETS}
        for m in ops["machinery"]:
            staging_id = uid(f"mlog:{self.pid}:{m['key']}")
            asset = assets[m["asset"]]
            confirmed = m.get("state", "CONFIRMED") == "CONFIRMED"
            start, end, diesel = D(m["start"]), D(m["end"]), D(m["diesel"])
            common = dict(project_id=self.pid, log_date=m["date"], asset_id=m["asset"], start_meter_reading=start,
                          end_meter_reading=end, meter_photo=f"meter/{self.pid}/{staging_id}.jpg",
                          idle_hours=D(m.get("idle", "0")), breakdown_hours=D(m.get("breakdown", "0")),
                          diesel_issued_liters=diesel, timestamp=m["ts"])
            self.fx.add(MachineryLogStaging(
                staging_id=staging_id, submitted_by_user_id=USER_IDS[m["by"]], section_name=m["typed"],
                section_id=m["section"], entry_confirmation_status="CONFIRMED" if confirmed else "PENDING", **common))
            if confirmed:
                eff = fuel_efficiency(asset["meter_unit"], start, end, diesel,
                                      asset.get("standard_fuel_liters_per_hour"), asset.get("standard_km_per_liter"))
                self.fx.add(MachineryLog(
                    log_id=uid(f"mlogl:{self.pid}:{m['key']}"), staging_id=staging_id, section_id=m["section"],
                    fuel_liters_per_hour=eff.fuel_liters_per_hour, fuel_km_per_liter=eff.fuel_km_per_liter,
                    fuel_anomaly_flag=eff.fuel_anomaly_flag, **common))
                assert eff.fuel_anomaly_flag == m.get("anomaly", False), f"fuel anomaly flag mismatch {m['key']}"

    def _indents(self, ops) -> None:
        for i in ops["indents"]:
            staging_id = uid(f"ind:{self.pid}:{i['key']}")
            confirmed = i.get("state", "CONFIRMED") == "CONFIRMED"
            common = dict(project_id=self.pid, material_code=i["material"], qty_needed=D(i["qty"]), unit=i["unit"],
                          required_by_date=i["needed_by"], wbs_code=self._wbs(i["section"], i.get("pkg")),
                          urgency_level=i.get("urgency", "NORMAL"), timestamp=i["ts"])
            self.fx.add(SiteIndentStaging(
                staging_id=staging_id, submitted_by_user_id=USER_IDS[i["by"]], section_name=i["typed"],
                section_id=i["section"], entry_confirmation_status="CONFIRMED" if confirmed else "PENDING", **common))
            if confirmed:
                factor = self.conversions[i["material"]][i["unit"]]
                indent_id = uid(f"indent:{self.pid}:{i['key']}")
                self.fx.add(SiteIndent(
                    indent_id=indent_id, staging_id=staging_id, section_id=i["section"], unit_conversion_factor=factor,
                    qty_needed_base_unit=normalize_to_base_unit(D(i["qty"]), factor),
                    draft_rfq_id=f"RFQ-{indent_id.hex[:10].upper()}", draft_po_id=f"PO-DRAFT-{indent_id.hex[:10].upper()}",
                    **common))

    def _hindrances(self, ops) -> None:
        for h in ops["hindrances"]:
            staging_id = uid(f"hind:{self.pid}:{h['key']}")
            confirmed = h.get("state", "CONFIRMED") == "CONFIRMED"
            hours = downtime_hours(h["start"], h["end"])
            vqty = D(h["vqty"]) if h.get("vqty") else None
            common = dict(project_id=self.pid, hindrance_or_variation_type=h["type"],
                          responsibility_party=h["party"], start_time=h["start"], end_time=h["end"],
                          downtime_hours=hours, variation_executed_qty=vqty, unit=h.get("vunit"),
                          supporting_instruction_ref=h.get("vref"), description_text=h["desc"],
                          photo_proof=f"hindrance/{self.pid}/{staging_id}.jpg", weather_log=h.get("weather"),
                          wbs_code=self._wbs(h["section"], h.get("pkg")), timestamp=h["end"])
            self.fx.add(HindranceStaging(
                staging_id=staging_id, submitted_by_user_id=USER_IDS[h["by"]], section_name=h["typed"],
                section_id=h["section"], entry_confirmation_status="CONFIRMED" if confirmed else "PENDING", **common))
            if confirmed:
                hid = uid(f"hindrance:{self.pid}:{h['key']}")
                self.fx.add(HindranceLog(hindrance_id=hid, staging_id=staging_id, section_id=h["section"], **common))
                if h["type"] == "client_extra" and vqty is not None:
                    self.fx.add(VariationOrder(
                        variation_order_id=uid(f"vo:{self.pid}:{h['key']}"), project_id=self.pid, hindrance_id=hid,
                        section_id=h["section"], unbilled_extra_item_description=h["desc"], executed_qty=vqty,
                        unit=h["vunit"], supporting_instruction_ref=h.get("vref")))

    def _quality(self, ops) -> None:
        itp = {}
        for code, item in self.boq.items():
            if code.startswith("RCC-"):
                grade = int(code.rsplit("-M", 1)[1])
                itp[code] = ItpQualityBaseline(project_id=self.pid, boq_item_code=code,
                                               mandatory_checklist_id="ITP-RCC-01", cube_test_required_flag=True,
                                               test_intervals_days=[7, 28],
                                               target_characteristic_strength_mpa=D(grade))
            elif code.startswith("PCC-"):
                itp[code] = ItpQualityBaseline(project_id=self.pid, boq_item_code=code,
                                               mandatory_checklist_id="ITP-PCC-01", cube_test_required_flag=False)
        self.fx.add(*itp.values())
        recorded = {}
        for q in ops["quality"]:
            staging_id = uid(f"qaqc:{self.pid}:{q['key']}")
            confirmed = q.get("state", "CONFIRMED") == "CONFIRMED"
            pour = self.pours[q["pour"]] if q.get("pour") else None
            strength = D(q["strength"]) if q.get("strength") else None
            common = dict(project_id=self.pid, boq_item_code=q["boq"], pour_batch_id=pour,
                          itp_checklist_responses=q.get("checklist"),
                          slump_mm=D(q["slump"]) if q.get("slump") else None, cube_test_age_days=q.get("age"),
                          compressive_strength_mpa=strength, lab_slip_photo=f"lab-slips/{self.pid}/{staging_id}.jpg",
                          timestamp=q["ts"])
            self.fx.add(QaQcStaging(
                staging_id=staging_id, submitted_by_user_id=USER_IDS[q["by"]], section_name=q["typed"],
                section_id=q["section"], entry_confirmation_status="CONFIRMED" if confirmed else "PENDING", **common))
            if not confirmed:
                continue
            target, status, early_low = None, "PASS", False
            if strength is not None:
                target = itp[q["boq"]].target_characteristic_strength_mpa
                result = cube_result_status(strength, target, q["age"], itp[q["boq"]].test_intervals_days)
                status, early_low = result.pass_fail_status, result.early_age_low_flag
                recorded[(pour, q["age"])] = q["ts"]
            assert status == q.get("expect", "PASS"), f"unexpected cube verdict for {q['key']}"
            self.fx.add(QaQcCheck(
                qa_qc_check_id=uid(f"qacheck:{self.pid}:{q['key']}"), staging_id=staging_id, section_id=q["section"],
                target_characteristic_strength_mpa=target, early_age_low_flag=early_low, pass_fail_status=status,
                ncr_id=f"NCR-{staging_id.hex[:10].upper()}" if status == "FAIL" else None, **common))
        # Day 7 / Day 28 reminders for every pour: recorded, already sent (overdue) or still scheduled
        today = ops["as_of_date"]
        for pour_row in list(self.fx.rows["pour_batches"]):
            for age in (7, 28):
                due = pour_row.pour_date + timedelta(days=age)
                reminder = dict(reminder_id=uid(f"cube-reminder:{pour_row.pour_batch_id}:{age}"),
                                project_id=self.pid, pour_batch_id=pour_row.pour_batch_id, test_age_days=age,
                                due_date=due)
                if (pour_row.pour_batch_id, age) in recorded:
                    self.fx.add(CubeTestReminder(reminder_status="RESULT_RECORDED",
                                                 sent_at=datetime.combine(due, time(8, 0), IST), **reminder))
                elif due < today:
                    self.fx.add(CubeTestReminder(reminder_status="SENT",
                                                 sent_at=datetime.combine(due, time(8, 0), IST), **reminder))
                else:
                    self.fx.add(CubeTestReminder(**reminder))

    def _commercial(self, ops) -> None:
        receipts = {(r.vendor_id, r.challan_no, r.material_code): r for r in self.fx.rows["material_receipts"]}
        logs = defaultdict(list)
        for lg in self.fx.rows["machinery_logs"]:
            logs[lg.asset_id].append(lg)
        assets = {a["asset_id"]: a for a in ASSETS}
        po_lines = {(ln.po_number, ln.material_code): ln for ln in self.fx.rows["purchase_order_lines"]}
        for v in ops["invoices"]:
            cat, qty, rate = v["cat"], D(v["qty"]) if v.get("qty") else None, D(v["rate"]) if v.get("rate") else None
            amount = q2(qty * rate) if qty is not None and rate is not None else D(v["amount"])
            gst = q2(amount * D(v.get("gst_pct", "18")) / 100)
            result = None
            if cat == "MATERIAL":
                rcpt = receipts.get((v["vendor"], v["challan"], v["material"]))
                line = po_lines[(v["po"], v["material"])]
                result = match_material_invoice(qty, rate, amount, rcpt.received_qty_base_unit if rcpt else D(0),
                                                line.po_unit_rate, line.po_qty)
            elif cat == "RENTAL":
                a = assets[v["asset"]]
                units = rental_billable_units(a["rental_billing_basis"], a["meter_unit"],
                                              [(lg.log_date, lg.start_meter_reading, lg.end_meter_reading)
                                               for lg in logs[v["asset"]]])
                result = match_rental_invoice(qty, rate, amount, a["rental_rate"], units)
            status = result.three_way_match_status if result else None
            assert status == v.get("expect"), f"invoice {v['no']} matched as {status}"
            approved = v.get("approved", False)
            self.fx.add(VendorInvoice(
                vendor_invoice_id=uid(f"vinv:{self.pid}:{v['no']}"), project_id=self.pid, vendor_id=v["vendor"],
                vendor_invoice_no=v["no"], invoice_category=cat, po_number=v.get("po"), challan_no=v.get("challan"),
                asset_id=v.get("asset"), subcontractor_id=v.get("sub"), material_code=v.get("material"),
                invoice_date=v["date"], invoice_qty=qty, invoice_amount=amount, gst_amount=gst,
                vendor_quote_rates=rate, gst_180_day_itc_due_date=gst_180_day_itc_due_date(v["date"]),
                three_way_match_status=status,
                match_detail=None if result is None else {
                    "qty_delta": str(result.qty_delta), "rate_delta": str(result.rate_delta),
                    "amount_delta": str(result.amount_delta), "reasons": list(result.reasons)},
                invoice_approval_status="APPROVED" if approved else "PENDING",
                approved_by_user_id=USER_IDS["BE-01"] if approved else None,
                approved_at=datetime.combine(v["date"] + timedelta(days=2), time(16, 0), IST) if approved else None,
                recorded_by_user_id=USER_IDS["BE-01"]))
        for b in ops["bank_instruments"]:
            self.fx.add(BankInstrument(entity_or_division_id=ENTITY_ID, project_id=self.pid, **b))
        for n, a in enumerate(ops["sub_advances"], 1):
            self.fx.add(SubcontractorAdvance(advance_id=uid(f"sadv:{self.pid}:{n}"), project_id=self.pid, **a))
        for n, p in enumerate(ops["petty_cash"], 1):
            self.fx.add(SitePettyCashExpense(expense_id=uid(f"petty:{self.pid}:{n}"), project_id=self.pid, **p))
        for n, t in enumerate(ops["treasury"], 1):
            self.fx.add(TreasuryTransaction(transaction_id=uid(f"treas:{self.pid}:{n}"), project_id=self.pid, **t))

    def _engineering(self, ops) -> None:
        for b in ops["bbs"]:
            dia, length, count = D(b["dia"]), D(b["length"]), b["count"]
            self.fx.add(BarBendingSchedule(
                project_id=self.pid, bbs_id=b["id"], section_id=b["section"], boq_item_code=b["boq"],
                bar_diameter_mm=dia, cutting_length_m=length, bar_count=count,
                theoretical_steel_weight_kg=theoretical_steel_weight_kg(dia, length, count)))
        for s in ops["survey"]:
            self.fx.add(SurveyCrossSection(project_id=self.pid, **s))

    def build(self) -> Fixture:
        self.build_project()
        self.build_boq_and_sections()
        self.build_wbs()
        self.build_materials()
        self.build_procurement_and_subs()
        self.build_cutover()
        self.build_work_done()
        self.build_material_flows()
        self.build_ops()
        return self.fx


# ---------------------------------------------------------------------------
# Material catalogue helpers
# ---------------------------------------------------------------------------
def _cement(price):
    return dict(code="M-OPC53", name="OPC 53 grade cement (50 kg bags)", base="BAGS", price=price,
                criticality="HIGH", ordering_cost="1500.00", carrying_pct="18", moq="100", storage="1500",
                lead=("3", "6"), safety_days="7", conversions={"BAGS": "1", "MT": "20", "KG": "0.02"}, wastage="2")


def _msand(price, holding=None):
    m = dict(code="M-MSAND", name="Manufactured sand (M-sand)", base="CUM", price=price, criticality="MEDIUM",
             ordering_cost="800.00", moq="6", storage="80", lead=("2", "5"), safety_days="5",
             conversions={"CUM": "1", "BRASS": "2.831685"}, wastage="5")
    if holding:
        m["holding"] = holding
    else:
        m["carrying_pct"] = "18"
    return m


def _agg(price):
    return dict(code="M-AGG20", name="20 mm crushed stone aggregate", base="CUM", price=price,
                criticality="MEDIUM", ordering_cost="800.00", carrying_pct="18", moq="6", storage="80",
                lead=("2", "4"), safety_days="5", conversions={"CUM": "1", "BRASS": "2.831685"}, wastage="5")


def _steel(code, name, price):
    return dict(code=code, name=name, base="TON", price=price, criticality="HIGH", ordering_cost="2500.00",
                carrying_pct="15", moq="5", storage="40", lead=("7", "14"), safety_days="10",
                conversions={"TON": "1", "KG": "0.001", "MT": "1"}, wastage="3")


def _diesel(price):
    return dict(code="M-HSD", name="High-speed diesel (HSD)", base="LITERS", price=price, criticality="HIGH",
                ordering_cost="300.00", carrying_pct="12", moq="500", storage="2000", lead=("1", "2"),
                safety_days="3", conversions={"LITERS": "1", "KL": "1000"}, wastage="0")


# ---------------------------------------------------------------------------
# Sandbox-1: new Rs 3.5 Cr net-zero office block (PRIVATE_COMMERCIAL)
# ---------------------------------------------------------------------------
def sandbox_1_spec() -> dict:
    FDN, GF, FL1, FL2, FL3, TER, RWH = ("SEC-A-FDN", "SEC-A-GF", "SEC-A-FL1", "SEC-A-FL2",
                                        "SEC-A-FL3", "SEC-A-TER", "SEC-EXT-RWH")
    floors = [(GF, 1), (FL1, 1), (FL2, 1), (FL3, 1)]
    rmc_items = ("RCC-FTG-M25", "RCC-PLB-M25", "RCC-COL-M25", "RCC-BEM-M25", "RCC-SLB-M25", "RCC-STR-M25")
    norms = [(c, "M-RMC25", "1") for c in rmc_items] + [
        ("RCC-LTL-M20", "M-OPC53", "8.06"), ("RCC-LTL-M20", "M-MSAND", "0.42"), ("RCC-LTL-M20", "M-AGG20", "0.84"),
        ("RCC-RWT-M30", "M-OPC53", "8.5"), ("RCC-RWT-M30", "M-MSAND", "0.4"), ("RCC-RWT-M30", "M-AGG20", "0.8"),
        ("RCC-RWT-M30", "M-ADMX", "1.8"),
        ("PCC-M10-01", "M-OPC53", "4.4"), ("PCC-M10-01", "M-MSAND", "0.47"), ("PCC-M10-01", "M-AGG20", "0.94"),
        ("PCC-M15-01", "M-OPC53", "6.34"), ("PCC-M15-01", "M-MSAND", "0.44"), ("PCC-M15-01", "M-AGG20", "0.88"),
        ("STL-FE550D", "M-FE550D", "1"),
        ("MAS-AAC-200", "M-AAC", "0.94"), ("MAS-AAC-200", "M-OPC53", "0.5"), ("MAS-AAC-200", "M-MSAND", "0.06"),
        ("MAS-AAC-100", "M-AAC", "0.094"), ("MAS-AAC-100", "M-OPC53", "0.05"), ("MAS-AAC-100", "M-MSAND", "0.006"),
        ("MAS-FAB-230", "M-OPC53", "1.25"), ("MAS-FAB-230", "M-MSAND", "0.28"),
        ("MAS-RTB-01", "M-OPC53", "1.1"), ("MAS-RTB-01", "M-MSAND", "0.25"),
        ("FLR-IPS-01", "M-OPC53", "0.254"), ("FLR-IPS-01", "M-MSAND", "0.018"), ("FLR-IPS-01", "M-AGG20", "0.035"),
        ("EW-EXC-01", "M-HSD", "0.65"),
    ]
    return dict(
        fixture_name="sandbox_1", project_id=SBX1,
        project_name="Sandbox-1 Net-Zero Office Block (G+3)", client_name="Sandbox Green Realty Pvt Ltd",
        client_category="PRIVATE_COMMERCIAL", contract_value=D("35000000.00"), bac_ratio=D("0.85"),
        start_date=date(2026, 11, 2), planned_duration_days=450, client_payment_credit_days=30,
        client_advance_recovery_pct=D("10"), defect_liability_period_months=12,
        tds_pct=D("2"), gst_tds_pct=D("0"), bocw_cess_pct=D("0"), retention_pct=D("5"),
        site_gps=("17.440100", "78.348900"),
        sections=[
            ("SEC-A", "BLOCK-A", None),
            (FDN, "BLOCK-A-FDN", "SEC-A"),
            (GF, "BLOCK-A-GF", "SEC-A"),
            (FL1, "BLOCK-A-FL1-SLAB", "SEC-A"),
            (FL2, "BLOCK-A-FL2-SLAB", "SEC-A"),
            (FL3, "BLOCK-A-FL3-SLAB", "SEC-A"),
            (TER, "BLOCK-A-TERRACE", "SEC-A"),
            ("SEC-EXT", "SITE-EXTERNAL", None),
            (RWH, "SITE-EXT-RWH-SUMP", "SEC-EXT"),
        ],
        chain=[FDN, GF, FL1, FL2, FL3, TER],
        alloc={
            "FDN": [(FDN, 1)], "GF": [(GF, 1)], "FLOORS": floors, "TER": [(TER, 1)], "RWH": [(RWH, 1)],
            "STEEL": [(FDN, 3), (GF, 2), (FL1, 2), (FL2, 2), (FL3, 2), (RWH, 1)],
        },
        # code, description, unit, qty, rate (None = balancing provisional sum), allocation
        boq=[
            ("EW-EXC-01", "Earthwork excavation in foundations, all soils, lead 50 m, lift 1.5 m", "CUM", "1000", "285.00", "FDN"),
            ("EW-BKF-01", "Backfilling with excavated earth in 20 cm layers, compacted", "CUM", "550", "160.00", "FDN"),
            ("EW-ATT-01", "Pre-construction anti-termite treatment", "SQM", "900", "75.00", "FDN"),
            ("PCC-M10-01", "PCC M10 (1:3:6) below foundations, 40 mm aggregate", "CUM", "75", "5600.00", "FDN"),
            ("PCC-M15-01", "PCC M15 (1:2:4) floor base and plinth protection", "CUM", "60", "6100.00", "GF"),
            ("RCC-FTG-M25", "RCC M25 (RMC, GGBS blend) in footings, excl. steel", "CUM", "180", "7400.00", "FDN"),
            ("RCC-PLB-M25", "RCC M25 in plinth beams, excl. steel", "CUM", "55", "7900.00", "FDN"),
            ("RCC-COL-M25", "RCC M25 in columns, excl. steel", "CUM", "100", "8600.00", "FLOORS"),
            ("RCC-BEM-M25", "RCC M25 in beams, excl. steel", "CUM", "125", "8300.00", "FLOORS"),
            ("RCC-SLB-M25", "RCC M25 in slabs, excl. steel", "CUM", "280", "8100.00", "FLOORS"),
            ("RCC-STR-M25", "RCC M25 in staircase waist slab and steps", "CUM", "30", "8900.00", "FLOORS"),
            ("RCC-LTL-M20", "RCC M20 site-mixed in lintels and chajjas", "CUM", "25", "7600.00", "FLOORS"),
            ("RCC-RWT-M30", "RCC M30 water-tight underground sump / RWH tank", "CUM", "32", "9200.00", "RWH"),
            ("SHT-FTG-01", "Centering and shuttering for footings", "SQM", "520", "420.00", "FDN"),
            ("SHT-COL-01", "Centering and shuttering for columns", "SQM", "950", "560.00", "FLOORS"),
            ("SHT-BEM-01", "Centering and shuttering for beams and slabs", "SQM", "2700", "520.00", "FLOORS"),
            ("STL-FE550D", "Fe550D TMT reinforcement: cutting, bending, placing incl. binding wire", "TON", "66", "78500.00", "STEEL"),
            ("MAS-AAC-200", "AAC block masonry 200 mm in CM 1:6 / thin-bed adhesive", "CUM", "340", "6200.00", "FLOORS"),
            ("MAS-AAC-100", "AAC block partition 100 mm", "SQM", "700", "780.00", "FLOORS"),
            ("MAS-FAB-230", "Fly-ash brick masonry 230 mm in plinth, CM 1:6", "CUM", "70", "6500.00", "FDN"),
            ("MAS-RTB-01", "Rat-trap bond exposed brick masonry (feature walls)", "CUM", "40", "6900.00", "GF"),
            ("PLS-EXT-LIME", "Lime-based external plaster 20 mm, two coats", "SQM", "2100", "420.00", "FLOORS"),
            ("PLS-INT-GYP", "Gypsum internal plaster 12 mm", "SQM", "5400", "265.00", "FLOORS"),
            ("PLS-CLG-GYP", "Gypsum punning to ceilings", "SQM", "1700", "210.00", "FLOORS"),
            ("FLR-KOTA-01", "Kota stone flooring 25 mm", "SQM", "1200", "1350.00", "FLOORS"),
            ("FLR-VIT-01", "Vitrified tiles 600x600 in toilets and pantry", "SQM", "300", "1450.00", "FLOORS"),
            ("FLR-SKT-01", "Kota stone skirting 100 mm", "RMT", "1300", "260.00", "FLOORS"),
            ("FLR-IPS-01", "IPS 40 mm flooring base", "SQM", "1500", "520.00", "FLOORS"),
            ("WPF-TRC-01", "Terrace waterproofing: APP membrane over brickbat coba", "SQM", "450", "1250.00", "TER"),
            ("WPF-TLT-01", "Crystalline waterproofing in toilets", "SQM", "220", "690.00", "FLOORS"),
            ("PNT-INT-LVOC", "Low-VOC acrylic emulsion, two coats over putty", "SQM", "7200", "165.00", "FLOORS"),
            ("PNT-EXT-ELA", "Elastomeric exterior paint, two coats", "SQM", "2100", "210.00", "FLOORS"),
            ("SUS-RWH-01", "Rainwater harvesting recharge pit with graded filter media", "NOS", "4", "68000.00", "RWH"),
            ("SUS-GRF-01", "Green roof system: root barrier, drainage board, growing medium", "SQM", "180", "3200.00", "TER"),
            ("SUS-JAL-01", "Terracotta jaali screen facade", "SQM", "120", "4200.00", "FLOORS"),
            ("SUS-SHD-01", "Aluminium louvre shading fins", "RMT", "220", "2450.00", "FLOORS"),
            ("SUS-STP-01", "Decentralised wastewater treatment (DEWATS) package", "LS", "1", "550000.00", "RWH"),
            ("DRW-UPVC-01", "uPVC double-glazed windows", "SQM", "240", "6800.00", "FLOORS"),
            ("DRW-DOOR-01", "Engineered wood flush doors with frames", "NOS", "52", "18500.00", "FLOORS"),
            ("PLB-INT-01", "Internal plumbing and sanitary fittings per toilet block", "NOS", "10", "85000.00", "FLOORS"),
            ("ELE-INT-01", "Internal electrification points incl. wiring", "POINT", "1000", "1350.00", "FLOORS"),
            ("PS-SOLAR-PV", "Provisional sum: rooftop solar PV system", "LS", "1", None, "TER"),
        ],
        materials=[
            _cement("395.00"),
            _steel("M-FE550D", "Fe550D TMT reinforcement bars", "62500.00"),
            _msand("1750.00", holding="35.00"),
            _agg("1600.00"),
            dict(code="M-AAC", name="AAC blocks 600x200x200 mm", base="CUM", price="4300.00", criticality="MEDIUM",
                 ordering_cost="1200.00", carrying_pct="18", moq="10", storage="120", lead=("5", "10"),
                 safety_days="7", conversions={"CUM": "1", "NOS": "0.024"}, wastage="3"),
            dict(code="M-RMC25", name="Ready-mix concrete M25 (GGBS blend)", base="CUM", price="5900.00",
                 criticality="HIGH", ordering_cost="500.00", carrying_pct="0", moq="6", storage=None,
                 lead=("1", "1"), safety_days="0", conversions={"CUM": "1"}, wastage="2"),
            _diesel("92.50"),
            dict(code="M-ADMX", name="PCE superplasticiser admixture", base="LITERS", price="145.00",
                 criticality="LOW", ordering_cost="500.00", carrying_pct="18", moq="50", storage="400",
                 lead=("7", "12"), safety_days="10", conversions={"LITERS": "1", "KG": "0.909091"}, wastage="1"),
        ],
        norms=norms,
        pos=[
            ("PO-SBX1-001", date(2026, 11, 10), "V-001", [("M-OPC53", "1200", "395.00")]),
            ("PO-SBX1-002", date(2026, 11, 18), "V-002", [("M-FE550D", "25", "62500.00")]),
            ("PO-SBX1-003", date(2026, 11, 15), "V-003", [("M-MSAND", "60", "1750.00"), ("M-AGG20", "90", "1600.00")]),
            ("PO-SBX1-004", date(2026, 11, 25), "V-004", [("M-AAC", "100", "4300.00"), ("M-ADMX", "200", "145.00")]),
            ("PO-SBX1-005", date(2026, 11, 1), "V-005", [("M-RMC25", "120", "5900.00"), ("M-HSD", "2000", "92.50")]),
        ],
        subs=[
            ("SC-01", "10", [("SHT-FTG-01", "260.00"), ("SHT-COL-01", "330.00"), ("SHT-BEM-01", "300.00")]),
            ("SC-02", "10", [("STL-FE550D", "9500.00")]),
            ("SC-03", "10", [("MAS-AAC-200", "1450.00"), ("MAS-AAC-100", "210.00"), ("MAS-FAB-230", "1600.00")]),
            ("SC-04", "5", [("PLS-EXT-LIME", "140.00"), ("PLS-INT-GYP", "95.00"), ("PLS-CLG-GYP", "80.00")]),
        ],
        work_done=[
            dict(key="wd01", section=FDN, typed="BLOCK-A-FDN", boq="EW-EXC-01", l="24.000", b="12.000", d="1.500",
                 ts=ist(2026, 11, 6, 17, 10), by="SE-01", state="APPROVED"),
            dict(key="wd02", section=FDN, typed="blk a fdn", boq="EW-EXC-01", l="20.000", b="10.500", d="1.500",
                 ts=ist(2026, 11, 14, 17, 5), by="SE-01", state="APPROVED"),
            dict(key="wd03", section=FDN, typed="block-A foundation", boq="EW-ATT-01", l="24.000", b="18.000",
                 ts=ist(2026, 11, 21, 16, 40), by="SE-01", state="APPROVED"),
            dict(key="wd04", section=FDN, typed="BLOCK-A-FDN", boq="PCC-M10-01", n="24", l="1.800", b="1.800",
                 d="0.100", ts=ist(2026, 11, 24, 18, 0), by="SE-01", state="APPROVED"),
            dict(key="wd05", section=FDN, typed="BLOCK-A-FDN", boq="PCC-M10-01", n="12", l="2.400", b="2.400",
                 d="0.100", ts=ist(2026, 11, 25, 17, 45), by="SE-01", state="APPROVED"),
            dict(key="wd06", section=FDN, typed="BLOCK-A-FDN", boq="PCC-M10-01", type="DEDUCT", n="1", l="1.800",
                 b="1.800", d="0.100", ts=ist(2026, 11, 27, 11, 20), by="SE-01", state="APPROVED"),
            dict(key="wd07", section=FDN, typed="BLOCK-A-FDN", boq="SHT-FTG-01", n="24", l="7.200", d="0.450",
                 sub="SC-01", ts=ist(2026, 12, 3, 17, 30), by="SE-01", state="APPROVED"),
            dict(key="wd08", section=FDN, typed="blk-A fdn", boq="STL-FE550D", n="3.850", sub="SC-02",
                 ts=ist(2026, 12, 4, 18, 10), by="SE-01", state="APPROVED"),
            dict(key="wd09", section=FDN, typed="BLOCK-A-FDN", boq="RCC-FTG-M25", n="24", l="1.800", b="1.800",
                 d="0.450", ts=ist(2026, 12, 5, 19, 0), by="SE-01", state="APPROVED"),
            dict(key="wd10", section=FDN, typed="BLOCK-A-FDN", boq="RCC-FTG-M25", n="12", l="2.400", b="2.400",
                 d="0.500", ts=ist(2026, 12, 8, 18, 30), by="SE-01", state="EMB_PENDING"),
            dict(key="wd11", section=None, typed="blk A plinth bem", boq="RCC-PLB-M25", n="1", l="18.000",
                 b="0.230", d="0.450", ts=ist(2026, 12, 9, 17, 50), by="SE-01", state="STAGING_PENDING"),
            dict(key="wd12", section=FDN, typed="BLOCK-A-FDN", boq="EW-BKF-01", l="24.000", b="12.000", d="0.600",
                 ts=ist(2026, 12, 10, 12, 15), by="SUP-01", state="STAGING_PENDING"),
        ],
        receipts=[
            dict(key="r07", challan="FUEL/1103/118", vendor="V-005", po="PO-SBX1-005", material="M-HSD",
                 qty="1000", unit="LITERS", fuel_rate="92.50", ts=ist(2026, 11, 3, 9, 0), by="SK-01"),
            dict(key="r01", challan="SCT/2611/0412", vendor="V-001", po="PO-SBX1-001", material="M-OPC53",
                 qty="400", unit="BAGS", ts=ist(2026, 11, 20, 9, 30), by="SK-01"),
            dict(key="r04", challan="SAM/1122/031", vendor="V-003", po="PO-SBX1-003", material="M-MSAND",
                 qty="6", unit="BRASS", ts=ist(2026, 11, 22, 8, 45), by="SK-01"),
            dict(key="r05", challan="SAM/1122/032", vendor="V-003", po="PO-SBX1-003", material="M-AGG20",
                 qty="30", unit="CUM", ts=ist(2026, 11, 22, 9, 15), by="SK-01"),
            dict(key="r02", challan="SCT/2611/0448", vendor="V-001", po="PO-SBX1-001", material="M-OPC53",
                 qty="10", unit="MT", ts=ist(2026, 11, 28, 10, 0), by="SK-01"),
            dict(key="r03", challan="SSS/WB/77120", vendor="V-002", po="PO-SBX1-002", material="M-FE550D",
                 wb_kg="8450", ts=ist(2026, 11, 29, 11, 0), by="SK-01"),
            dict(key="r08", challan="AAC/CH/2291", vendor="V-004", po="PO-SBX1-004", material="M-ADMX",
                 qty="110", unit="KG", ts=ist(2026, 12, 1, 10, 30), by="SK-01"),
            dict(key="r06", challan="RMC/DC/50211", vendor="V-005", po="PO-SBX1-005", material="M-RMC25",
                 qty="40", unit="CUM", ts=ist(2026, 12, 5, 8, 0), by="SK-01"),
            dict(key="r09", challan="AAC/CH/2305", vendor="V-004", po="PO-SBX1-004", material="M-AAC",
                 qty="2000", unit="NOS", ts=ist(2026, 12, 6, 9, 0), by="SK-01"),
            dict(key="r11", challan="RMC/DC/50260", vendor="V-005", po="PO-SBX1-005", material="M-RMC25",
                 qty="36", unit="CUM", ts=ist(2026, 12, 8, 9, 0), by="SK-01"),
            dict(key="r10", challan="SCT/2612/0501", vendor="V-001", po="PO-SBX1-001", material="M-OPC53",
                 qty="300", unit="BAGS", ts=ist(2026, 12, 10, 9, 40), by="SK-01", state="PENDING"),
        ],
        issues=[
            dict(key="i07", material="M-HSD", section=FDN, typed="BLOCK-A-FDN", pkg="EWK", qty="520",
                 unit="LITERS", ts=ist(2026, 11, 25, 18, 0), by="OP-01"),
            dict(key="i01", material="M-OPC53", section=FDN, typed="BLOCK-A-FDN", pkg="EWK", qty="180",
                 unit="BAGS", ts=ist(2026, 11, 24, 14, 0), by="SK-01"),
            dict(key="i03", material="M-MSAND", section=FDN, typed="BLOCK-A-FDN", pkg="EWK", qty="9.500",
                 unit="CUM", ts=ist(2026, 11, 24, 14, 10), by="SK-01"),
            dict(key="i04", material="M-AGG20", section=FDN, typed="BLOCK-A-FDN", pkg="EWK", qty="19.000",
                 unit="CUM", ts=ist(2026, 11, 24, 14, 20), by="SK-01"),
            dict(key="i02", material="M-OPC53", section=FDN, typed="blk a fdn", pkg="EWK", qty="1.5",
                 unit="MT", ts=ist(2026, 11, 25, 14, 0), by="SK-01"),
            dict(key="i05", material="M-FE550D", section=FDN, typed="BLOCK-A-FDN", pkg="STR", qty="3.970",
                 unit="TON", ts=ist(2026, 12, 4, 14, 0), by="SK-01"),
            dict(key="i06", material="M-RMC25", section=FDN, typed="BLOCK-A-FDN", pkg="STR", qty="36.000",
                 unit="CUM", ts=ist(2026, 12, 5, 14, 0), by="SK-01"),
            dict(key="i08", material="M-RMC25", section=FDN, typed="BLOCK-A-FDN", pkg="STR", qty="35.000",
                 unit="CUM", ts=ist(2026, 12, 8, 14, 0), by="SK-01"),
            dict(key="i09", material="M-OPC53", section=None, typed="blk-a fdn", pkg="EWK", qty="20",
                 unit="BAGS", ts=ist(2026, 12, 10, 14, 0), by="SK-01", state="PENDING"),
        ],
    )


# ---------------------------------------------------------------------------
# Sandbox-2: ongoing Rs 2.5 Cr GOVT_PSU community hall, onboarded via cutover
# ---------------------------------------------------------------------------
def sandbox_2_spec() -> dict:
    FDN, GF, FF, TER, EXT = "SEC-H-FDN", "SEC-H-GF", "SEC-H-FF", "SEC-H-TER", "SEC-EXT"
    floors = [(GF, 1), (FF, 1)]
    rcc = ("RCC-FTG-M25", "RCC-PLB-M25", "RCC-COL-M25", "RCC-BEM-M25", "RCC-SLB-M25", "RCC-STR-M25")
    norms = []
    for c in rcc:
        norms += [(c, "M-OPC53", "7.6"), (c, "M-MSAND", "0.42"), (c, "M-AGG20", "0.84")]
    norms += [
        ("PCC-M10-01", "M-OPC53", "4.4"), ("PCC-M10-01", "M-MSAND", "0.47"), ("PCC-M10-01", "M-AGG20", "0.94"),
        ("STL-FE500D", "M-FE500D", "1"),
        ("MAS-BRK-230", "M-OPC53", "1.25"), ("MAS-BRK-230", "M-MSAND", "0.28"),
        ("MAS-BRK-115", "M-OPC53", "0.15"), ("MAS-BRK-115", "M-MSAND", "0.032"),
        ("PLS-EXT-CM", "M-OPC53", "0.13"), ("PLS-EXT-CM", "M-MSAND", "0.022"),
        ("PLS-INT-CM", "M-OPC53", "0.06"), ("PLS-INT-CM", "M-MSAND", "0.014"),
        ("FLR-IPS-01", "M-OPC53", "0.254"), ("FLR-IPS-01", "M-MSAND", "0.018"), ("FLR-IPS-01", "M-AGG20", "0.035"),
        ("EW-EXC-01", "M-HSD", "0.6"),
    ]
    one, half = D("1"), D("0.5")
    return dict(
        fixture_name="sandbox_2", project_id=SBX2,
        project_name="Sandbox-2 Community Hall & Library (G+1)", client_name="Sandbox Municipal Corporation",
        client_category="GOVT_PSU", contract_value=D("25000000.00"), bac_ratio=D("0.88"),
        start_date=date(2026, 3, 2), planned_duration_days=420, client_payment_credit_days=60,
        client_advance_recovery_pct=D("10"), defect_liability_period_months=24,
        tds_pct=D("2"), gst_tds_pct=D("2"), bocw_cess_pct=D("1"), retention_pct=D("5"),
        site_gps=("16.506200", "80.648000"),
        sections=[
            ("SEC-H", "COMM-HALL", None),
            (FDN, "COMM-HALL-FOUNDATION", "SEC-H"),
            (GF, "COMM-HALL-GF", "SEC-H"),
            (FF, "COMM-HALL-FF", "SEC-H"),
            (TER, "COMM-HALL-TERRACE", "SEC-H"),
            (EXT, "EXT-WORKS", None),
        ],
        chain=[FDN, GF, FF, TER],
        alloc={"FDN": [(FDN, 1)], "FLOORS": floors, "STRUCT_ALL": [(FDN, 2), (GF, 2), (FF, 2)],
               "TER": [(TER, 1)], "EXT": [(EXT, 1)]},
        boq=[
            ("EW-EXC-01", "Earthwork excavation in foundations, all soils", "CUM", "850", "265.00", "FDN"),
            ("EW-BKF-01", "Backfilling with excavated earth, compacted", "CUM", "420", "150.00", "FDN"),
            ("PCC-M10-01", "PCC M10 below foundations", "CUM", "70", "5400.00", "FDN"),
            ("RCC-FTG-M25", "RCC M25 in footings, excl. steel", "CUM", "160", "7200.00", "FDN"),
            ("RCC-PLB-M25", "RCC M25 in plinth beams, excl. steel", "CUM", "45", "7700.00", "FDN"),
            ("RCC-COL-M25", "RCC M25 in columns, excl. steel", "CUM", "85", "8400.00", "FLOORS"),
            ("RCC-BEM-M25", "RCC M25 in beams, excl. steel", "CUM", "110", "8100.00", "FLOORS"),
            ("RCC-SLB-M25", "RCC M25 in slabs, excl. steel", "CUM", "260", "7900.00", "FLOORS"),
            ("RCC-STR-M25", "RCC M25 in staircase", "CUM", "20", "8700.00", "FLOORS"),
            ("SHT-ALL-01", "Centering and shuttering for all RCC members", "SQM", "3900", "480.00", "STRUCT_ALL"),
            ("STL-FE500D", "Fe500D TMT reinforcement incl. binding wire", "TON", "62", "76000.00", "STRUCT_ALL"),
            ("MAS-BRK-230", "Burnt clay brick masonry 230 mm in CM 1:6", "CUM", "420", "6300.00", "FLOORS"),
            ("MAS-BRK-115", "Half-brick partitions 115 mm in CM 1:4", "SQM", "650", "720.00", "FLOORS"),
            ("PLS-EXT-CM", "Cement plaster 20 mm external, CM 1:4", "SQM", "2200", "340.00", "FLOORS"),
            ("PLS-INT-CM", "Cement plaster 12 mm internal, CM 1:6", "SQM", "5600", "245.00", "FLOORS"),
            ("FLR-VIT-01", "Vitrified tile flooring 600x600", "SQM", "1350", "1380.00", "FLOORS"),
            ("FLR-IPS-01", "IPS 40 mm flooring base", "SQM", "1350", "500.00", "FLOORS"),
            ("WPF-TRC-01", "Terrace waterproofing with brickbat coba", "SQM", "640", "1150.00", "TER"),
            ("PNT-INT-01", "Interior acrylic emulsion, two coats", "SQM", "6800", "150.00", "FLOORS"),
            ("PNT-EXT-01", "Exterior weatherproof paint, two coats", "SQM", "2200", "190.00", "FLOORS"),
            ("DRW-STL-01", "Steel windows with glazing", "SQM", "260", "4800.00", "FLOORS"),
            ("PLB-INT-01", "Internal plumbing and sanitary per toilet block", "NOS", "6", "82000.00", "FLOORS"),
            ("PS-ELEC-EXT", "Provisional sum: external electrification and DG set", "LS", "1", None, "EXT"),
        ],
        materials=[
            _cement("390.00"),
            _steel("M-FE500D", "Fe500D TMT reinforcement bars", "61800.00"),
            _msand("1700.00"),
            _agg("1550.00"),
            _diesel("91.80"),
        ],
        norms=norms,
        pos=[
            ("PO-SBX2-007", date(2026, 10, 5), "V-001", [("M-OPC53", "800", "390.00")]),
            ("PO-SBX2-008", date(2026, 10, 8), "V-002", [("M-FE500D", "20", "61800.00")]),
            ("PO-SBX2-009", date(2026, 10, 6), "V-003", [("M-MSAND", "40", "1700.00"), ("M-AGG20", "60", "1550.00")]),
            ("PO-SBX2-010", date(2026, 10, 1), "V-005", [("M-HSD", "1500", "91.80")]),
        ],
        subs=[
            ("SC-01", "10", [("SHT-ALL-01", "300.00")]),
            ("SC-02", "10", [("STL-FE500D", "9000.00")]),
            ("SC-03", "10", [("MAS-BRK-230", "1500.00"), ("MAS-BRK-115", "200.00")]),
        ],
        cutover=dict(
            date=date(2026, 9, 30),
            executed_fraction={(FDN, "EWK"): one, (FDN, "STR"): one, (GF, "STR"): one,
                               (GF, "MAS"): D("0.7"), (FF, "STR"): D("0.6")},
            billed_fraction={(FDN, "EWK"): one, (FDN, "STR"): one, (GF, "STR"): one,
                             (GF, "MAS"): half, (FF, "STR"): half},
            mobilisation_advance_pct=D("10"), cost_ratio=D("0.86"),
            stock={"M-OPC53": "420", "M-FE500D": "6.250", "M-MSAND": "22.500", "M-AGG20": "35.000",
                   "M-HSD": "640"},
            sub_advance={"SC-01": "75000.00", "SC-02": "50000.00", "SC-03": "40000.00"},
        ),
        work_done=[
            dict(key="w01", section=FF, typed="comm hall FF slab", boq="RCC-SLB-M25", n="1", l="18.000",
                 b="12.000", d="0.150", ts=ist(2026, 10, 7, 19, 0), by="SE-02", state="APPROVED"),
            dict(key="w03", section=GF, typed="hall gf brick wall", boq="MAS-BRK-230", n="1", l="12.000",
                 b="0.230", d="3.000", sub="SC-03", ts=ist(2026, 10, 14, 17, 0), by="SE-02", state="APPROVED"),
            dict(key="w04", section=GF, typed="COMM-HALL-GF", boq="MAS-BRK-230", type="DEDUCT", n="4", l="1.000",
                 b="0.230", d="2.100", sub="SC-03", ts=ist(2026, 10, 15, 16, 30), by="SE-02", state="APPROVED"),
            dict(key="w05", section=FF, typed="COMM-HALL-FF", boq="STL-FE500D", n="2.150", sub="SC-02",
                 ts=ist(2026, 10, 20, 18, 0), by="SE-02", state="APPROVED"),
            dict(key="w02", section=FF, typed="COMM-HALL-FF", boq="RCC-SLB-M25", n="1", l="9.000", b="12.000",
                 d="0.150", ts=ist(2026, 10, 21, 19, 30), by="SE-02", state="APPROVED"),
            dict(key="w06", section=FF, typed="comm-hall ff", boq="SHT-ALL-01", l="18.000", b="12.000",
                 sub="SC-01", ts=ist(2026, 11, 18, 17, 0), by="SE-02", state="EMB_PENDING"),
            dict(key="w07", section=None, typed="pehli manzil column", boq="RCC-COL-M25", n="6", l="0.300",
                 b="0.450", d="3.300", ts=ist(2026, 12, 9, 18, 0), by="SE-02", state="STAGING_PENDING"),
        ],
        receipts=[
            dict(key="r06", challan="FUEL/1002/044", vendor="V-005", po="PO-SBX2-010", material="M-HSD",
                 qty="0.6", unit="KL", fuel_rate="91.80", ts=ist(2026, 10, 2, 9, 0), by="SK-02"),
            dict(key="r01", challan="SCT/2610/0217", vendor="V-001", po="PO-SBX2-007", material="M-OPC53",
                 qty="200", unit="BAGS", ts=ist(2026, 10, 6, 9, 0), by="SK-02"),
            dict(key="r04", challan="SAM/1007/011", vendor="V-003", po="PO-SBX2-009", material="M-MSAND",
                 qty="4", unit="BRASS", ts=ist(2026, 10, 7, 8, 0), by="SK-02"),
            dict(key="r05", challan="SAM/1007/012", vendor="V-003", po="PO-SBX2-009", material="M-AGG20",
                 qty="20", unit="CUM", ts=ist(2026, 10, 7, 8, 30), by="SK-02"),
            dict(key="r02", challan="SCT/2610/0263", vendor="V-001", po="PO-SBX2-007", material="M-OPC53",
                 qty="5", unit="MT", ts=ist(2026, 10, 12, 9, 0), by="SK-02"),
            dict(key="r03", challan="SSS/WB/76044", vendor="V-002", po="PO-SBX2-008", material="M-FE500D",
                 wb_kg="6120", ts=ist(2026, 10, 15, 11, 0), by="SK-02"),
            dict(key="r08", challan="SAM/1019/029", vendor="V-003", po="PO-SBX2-009", material="M-AGG20",
                 qty="15", unit="CUM", ts=ist(2026, 10, 19, 9, 0), by="SK-02"),
            dict(key="r07", challan="SAM/1209/057", vendor="V-003", po="PO-SBX2-009", material="M-AGG20",
                 qty="3", unit="BRASS", ts=ist(2026, 12, 9, 9, 0), by="SK-02", state="PENDING"),
        ],
        issues=[
            dict(key="i01", material="M-OPC53", section=FF, typed="COMM-HALL-FF", pkg="STR", qty="380",
                 unit="BAGS", ts=ist(2026, 10, 7, 14, 0), by="SK-02"),
            dict(key="i03", material="M-MSAND", section=FF, typed="COMM-HALL-FF", pkg="STR", qty="23.000",
                 unit="CUM", ts=ist(2026, 10, 7, 14, 10), by="SK-02"),
            dict(key="i04", material="M-AGG20", section=FF, typed="COMM-HALL-FF", pkg="STR", qty="42.500",
                 unit="CUM", ts=ist(2026, 10, 7, 14, 20), by="SK-02"),
            dict(key="i06", material="M-HSD", section=FF, typed="COMM-HALL-FF", pkg="STR", qty="380",
                 unit="LITERS", ts=ist(2026, 10, 8, 14, 0), by="SK-02"),
            dict(key="i02", material="M-OPC53", section=GF, typed="hall gf", pkg="MAS", qty="12",
                 unit="BAGS", ts=ist(2026, 10, 14, 14, 0), by="SK-02"),
            dict(key="i05", material="M-FE500D", section=FF, typed="COMM-HALL-FF", pkg="STR", qty="2.215",
                 unit="TON", ts=ist(2026, 10, 20, 14, 0), by="SK-02"),
            dict(key="i08", material="M-OPC53", section=FF, typed="COMM-HALL-FF", pkg="STR", qty="125",
                 unit="BAGS", ts=ist(2026, 10, 21, 14, 0), by="SK-02"),
            dict(key="i09", material="M-MSAND", section=FF, typed="COMM-HALL-FF", pkg="STR", qty="7.000",
                 unit="CUM", ts=ist(2026, 10, 21, 14, 10), by="SK-02"),
            dict(key="i10", material="M-AGG20", section=FF, typed="COMM-HALL-FF", pkg="STR", qty="13.600",
                 unit="CUM", ts=ist(2026, 10, 21, 14, 20), by="SK-02"),
            dict(key="i07", material="M-OPC53", section=None, typed="hall pehli manzil", pkg="STR", qty="25",
                 unit="BAGS", ts=ist(2026, 12, 10, 14, 0), by="SK-02", state="PENDING"),
        ],
    )


# ---------------------------------------------------------------------------
# Slice 4A operational data (Streams #3-#7, QA/QC, commercial, engineering)
# ---------------------------------------------------------------------------
WAGE_CARDS = [("MASON", "900.00"), ("HELPER", "600.00"), ("BAR_BENDER", "850.00"), ("CARPENTER", "880.00")]


def sandbox_1_ops() -> dict:
    FDN = "SEC-A-FDN"
    return dict(
        as_of_date=date(2026, 12, 12), wage_cards=WAGE_CARDS,
        attendance=[
            dict(key="a01", date=date(2026, 12, 3), emp="SUBCONTRACTOR", sub="SC-01", trade="CARPENTER", muster=12,
                 alloc=10, bio=11, section=FDN, typed="BLOCK-A-FDN", pkg="STR", ts=ist(2026, 12, 3, 8, 30), by="SUP-01"),
            dict(key="a02", date=date(2026, 12, 4), emp="SUBCONTRACTOR", sub="SC-02", trade="BAR_BENDER", muster=6,
                 alloc=6, section=FDN, typed="blk-A fdn", pkg="STR", ts=ist(2026, 12, 4, 8, 30), by="SUP-01"),
            dict(key="a03", date=date(2026, 12, 4), emp="IN_HOUSE_DAILY_WAGE", trade="HELPER", muster=15, alloc=15,
                 section=FDN, typed="BLOCK-A-FDN", pkg="STR", ts=ist(2026, 12, 4, 8, 35), by="SUP-01"),
            dict(key="a04", date=date(2026, 12, 11), emp="IN_HOUSE_DAILY_WAGE", trade="MASON", muster=8, alloc=8,
                 section=FDN, typed="BLOCK-A-FDN", pkg="EWK", ts=ist(2026, 12, 11, 8, 40), by="SUP-01", state="PENDING"),
        ],
        machinery=[
            dict(key="m01", asset="AST-EXC-01", date=date(2026, 11, 6), start="1000.00", end="1006.50", diesel="78.000",
                 section=FDN, typed="BLOCK-A-FDN", ts=ist(2026, 11, 6, 17, 15), by="OP-01"),
            dict(key="m02", asset="AST-EXC-01", date=date(2026, 11, 14), start="1006.50", end="1012.50",
                 diesel="74.000", section=FDN, typed="BLOCK-A-FDN", ts=ist(2026, 11, 14, 17, 10), by="OP-01"),
            dict(key="m03", asset="AST-EXC-01", date=date(2026, 11, 15), start="1012.50", end="1016.50",
                 diesel="72.000", section=FDN, typed="BLOCK-A-FDN", ts=ist(2026, 11, 15, 17, 10), by="OP-01",
                 anomaly=True),
            dict(key="t01", asset="AST-TIP-01", date=date(2026, 11, 24), start="5000.00", end="5120.00",
                 diesel="34.000", section=FDN, typed="BLOCK-A-FDN", ts=ist(2026, 11, 24, 18, 0), by="OP-01"),
            dict(key="t02", asset="AST-TIP-01", date=date(2026, 11, 25), start="5120.00", end="5236.00",
                 diesel="33.500", section=FDN, typed="BLOCK-A-FDN", ts=ist(2026, 11, 25, 18, 0), by="OP-01"),
            dict(key="t03", asset="AST-TIP-01", date=date(2026, 11, 27), start="5236.00", end="5340.00",
                 diesel="30.000", section=FDN, typed="BLOCK-A-FDN", ts=ist(2026, 11, 27, 18, 0), by="OP-01"),
            dict(key="m04", asset="AST-EXC-01", date=date(2026, 12, 10), start="1016.50", end="1021.00",
                 diesel="55.000", section=FDN, typed="BLOCK-A-FDN", ts=ist(2026, 12, 10, 17, 30), by="OP-01",
                 state="PENDING"),
        ],
        indents=[
            dict(key="n01", material="M-OPC53", qty="500", unit="BAGS", needed_by=date(2026, 12, 15), section=FDN,
                 typed="BLOCK-A-FDN", pkg="STR", urgency="URGENT", ts=ist(2026, 12, 10, 16, 0), by="SE-01"),
            dict(key="n02", material="M-FE550D", qty="8", unit="TON", needed_by=date(2026, 12, 20), section=FDN,
                 typed="BLOCK-A-FDN", pkg="STR", ts=ist(2026, 12, 10, 16, 10), by="SE-01"),
            dict(key="n03", material="M-MSAND", qty="12", unit="BRASS", needed_by=date(2026, 12, 14), section=FDN,
                 typed="blk a fdn", pkg="STR", urgency="CRITICAL", ts=ist(2026, 12, 11, 9, 0), by="SE-01",
                 state="PENDING"),
        ],
        hindrances=[
            dict(key="h01", section=FDN, typed="BLOCK-A-FDN", type="rain", party="WEATHER", pkg="EWK",
                 start=ist(2026, 11, 26, 10, 0), end=ist(2026, 11, 26, 13, 30), desc="Heavy rain, excavation stopped",
                 weather="Heavy rain 38 mm", by="SE-01"),
            dict(key="h02", section=FDN, typed="BLOCK-A-FDN", type="drawing_delay", party="CLIENT", pkg="STR",
                 start=ist(2026, 12, 1, 9, 0), end=ist(2026, 12, 1, 17, 0),
                 desc="Awaiting revised footing drawing FTG-R2 from architect", by="SE-01"),
            dict(key="h03", section=FDN, typed="BLOCK-A-FDN", type="material_shortage", party="CONTRACTOR", pkg="STR",
                 start=ist(2026, 12, 2, 11, 0), end=ist(2026, 12, 2, 14, 0), desc="Shuttering plywood not on site",
                 by="SE-01"),
            dict(key="h04", section=FDN, typed="BLOCK-A-FDN", type="client_extra", party="CLIENT", pkg="STR",
                 start=ist(2026, 12, 7, 10, 0), end=ist(2026, 12, 7, 16, 0),
                 desc="Client instructed extra 600 mm rubble soling under footings", vqty="12.500", vunit="CUM",
                 vref="SI/ARCH/2026/041", by="SE-01"),
            dict(key="h05", section=FDN, typed="BLOCK-A-FDN", type="rain", party="WEATHER", pkg="EWK",
                 start=ist(2026, 12, 10, 15, 0), end=ist(2026, 12, 10, 16, 30), desc="Drizzle, work paused",
                 by="SE-01", state="PENDING"),
        ],
        quality=[
            dict(key="q01", pour="wd09", boq="RCC-FTG-M25", section=FDN, typed="BLOCK-A-FDN", slump="100",
                 checklist={"Formwork checked": "OK", "Cover blocks": "OK", "Reinforcement tied": "OK"},
                 ts=ist(2026, 12, 5, 11, 0), by="SE-01"),
            dict(key="q02", pour="wd09", boq="RCC-FTG-M25", section=FDN, typed="BLOCK-A-FDN", age=7, strength="17.80",
                 ts=ist(2026, 12, 12, 9, 0), by="SE-01", state="PENDING"),
        ],
        invoices=[
            dict(no="INV-SCT-1101", cat="MATERIAL", vendor="V-001", po="PO-SBX1-001", challan="SCT/2611/0412",
                 material="M-OPC53", qty="400", rate="395.00", date=date(2026, 11, 24), expect="MATCHED", approved=True),
            dict(no="INV-SCT-1108", cat="MATERIAL", vendor="V-001", po="PO-SBX1-001", challan="SCT/2611/0448",
                 material="M-OPC53", qty="220", rate="395.00", date=date(2026, 12, 1), expect="QTY_MISMATCH"),
            dict(no="INV-SAM-0311", cat="MATERIAL", vendor="V-003", po="PO-SBX1-003", challan="SAM/1122/032",
                 material="M-AGG20", qty="30", rate="1650.00", date=date(2026, 11, 25), expect="RATE_MISMATCH"),
            dict(no="INV-RENT-TIP-11", cat="RENTAL", vendor="V-005", asset="AST-TIP-01", qty="3", rate="6500.00",
                 date=date(2026, 11, 30), expect="MATCHED"),
            dict(no="INV-SSS-BB-01", cat="SUBCONTRACTOR", vendor="V-002", sub="SC-02", amount="95000.00",
                 date=date(2026, 12, 5)),
        ],
        bank_instruments=[
            dict(bg_or_emd_id="BG-SBX1-001", instrument_type="BG", amount=D("1750000.00"),
                 issue_date=date(2026, 11, 1), expiry_date=date(2027, 10, 31)),
            dict(bg_or_emd_id="EMD-SBX1-001", instrument_type="EMD", amount=D("175000.00"),
                 issue_date=date(2026, 9, 15), expiry_date=date(2026, 12, 31)),
        ],
        sub_advances=[dict(subcontractor_id="SC-01", transaction_date=date(2026, 11, 30),
                           subcontractor_advance_paid=D("50000.00"), reference_doc_no="ADV-SBX1-001")],
        petty_cash=[
            dict(transaction_date=date(2026, 11, 12), site_petty_cash_expense=D("2400.00"),
                 description="Site tea and drinking water", reference_doc_no="PC-SBX1-001"),
            dict(transaction_date=date(2026, 12, 2), site_petty_cash_expense=D("6800.00"), section_id=FDN,
                 description="Barricading tape and safety signage", reference_doc_no="PC-SBX1-002"),
        ],
        treasury=[
            dict(transaction_date=date(2026, 11, 5), reference_doc_no="BANK-REC-SBX1-001",
                 bank_receipt_amount=D("3500000.00"), client_advance_received=D("3500000.00")),
            dict(transaction_date=date(2026, 11, 26), reference_doc_no="CC-SBX1-001", cc_od_drawn_amount=D("500000.00")),
            dict(transaction_date=date(2026, 12, 2), reference_doc_no="BANK-PAY-SBX1-001",
                 bank_payment_amount=D("300000.00")),
        ],
        bbs=[dict(id="BBS-FDN-001", section=FDN, boq="STL-FE550D", dia="16", length="6.250", count=120),
             dict(id="BBS-FDN-002", section=FDN, boq="STL-FE550D", dia="12", length="3.800", count=300)],
        survey=[
            dict(chainage_or_section="CH-0+000", initial_ground_level=D("100.250"), design_level=D("98.750"),
                 cut_volume_cum=D("36.000"), fill_volume_cum=D("0.000")),
            dict(chainage_or_section="CH-0+020", initial_ground_level=D("100.100"), design_level=D("98.750"),
                 cut_volume_cum=D("32.400"), fill_volume_cum=D("0.000")),
            dict(chainage_or_section="CH-0+040", initial_ground_level=D("98.200"), design_level=D("98.750"),
                 cut_volume_cum=D("0.000"), fill_volume_cum=D("13.200")),
        ],
    )


def sandbox_2_ops() -> dict:
    FF, GF = "SEC-H-FF", "SEC-H-GF"
    return dict(
        as_of_date=date(2026, 12, 12), wage_cards=WAGE_CARDS,
        attendance=[
            dict(key="a01", date=date(2026, 10, 14), emp="SUBCONTRACTOR", sub="SC-03", trade="MASON", muster=8,
                 alloc=8, section=GF, typed="hall gf brick wall", pkg="MAS", ts=ist(2026, 10, 14, 8, 30), by="SE-02"),
            dict(key="a02", date=date(2026, 10, 21), emp="IN_HOUSE_DAILY_WAGE", trade="HELPER", muster=10, alloc=10,
                 section=FF, typed="COMM-HALL-FF", pkg="STR", ts=ist(2026, 10, 21, 8, 30), by="SE-02"),
            dict(key="a03", date=date(2026, 11, 18), emp="SUBCONTRACTOR", sub="SC-01", trade="CARPENTER", muster=14,
                 alloc=12, section=FF, typed="comm-hall ff", pkg="STR", ts=ist(2026, 11, 18, 8, 30), by="SE-02"),
        ],
        machinery=[
            dict(key="j01", asset="AST-JCB-01", date=date(2026, 10, 12), start="3200.00", end="3206.00",
                 diesel="38.000", section=FF, typed="COMM-HALL-FF", ts=ist(2026, 10, 12, 17, 0), by="SE-02"),
            dict(key="j02", asset="AST-JCB-01", date=date(2026, 10, 13), start="3206.00", end="3213.50",
                 diesel="47.000", section=FF, typed="COMM-HALL-FF", ts=ist(2026, 10, 13, 17, 0), by="SE-02"),
            dict(key="j03", asset="AST-JCB-01", date=date(2026, 10, 14), start="3213.50", end="3218.00",
                 diesel="80.000", section=FF, typed="COMM-HALL-FF", ts=ist(2026, 10, 14, 17, 0), by="SE-02",
                 anomaly=True),
        ],
        indents=[
            dict(key="n01", material="M-FE500D", qty="6", unit="TON", needed_by=date(2026, 12, 18), section=FF,
                 typed="COMM-HALL-FF", pkg="STR", urgency="URGENT", ts=ist(2026, 12, 9, 16, 0), by="SE-02"),
            dict(key="n02", material="M-OPC53", qty="400", unit="BAGS", needed_by=date(2026, 12, 16), section=FF,
                 typed="comm hall ff", pkg="STR", ts=ist(2026, 12, 11, 10, 0), by="SE-02", state="PENDING"),
        ],
        hindrances=[
            dict(key="hA", section=FF, typed="COMM-HALL-FF", type="drawing_delay", party="CLIENT", pkg="STR",
                 start=ist(2026, 11, 10, 9, 0), end=ist(2026, 11, 10, 17, 0),
                 desc="Awaiting corrected beam schedule from client consultant", by="SE-02"),
            dict(key="hB", section=FF, typed="COMM-HALL-FF", type="rain", party="WEATHER", pkg="STR",
                 start=ist(2026, 11, 10, 12, 0), end=ist(2026, 11, 10, 15, 0),
                 desc="Rain during the drawing hold (overlaps entry hA)", weather="Moderate rain 14 mm", by="SE-02"),
            dict(key="hC", section=FF, typed="COMM-HALL-FF", type="material_shortage", party="VENDOR", pkg="STR",
                 start=ist(2026, 11, 12, 10, 0), end=ist(2026, 11, 12, 14, 0),
                 desc="Vendor delayed cement delivery", by="SE-02"),
            dict(key="hD", section=FF, typed="COMM-HALL-FF", type="rain", party="WEATHER", pkg="STR",
                 start=ist(2026, 11, 14, 14, 0), end=ist(2026, 11, 14, 16, 30), desc="Rain stopped plastering",
                 weather="Heavy rain 31 mm", by="SE-02"),
            dict(key="hE", section=FF, typed="COMM-HALL-FF", type="client_extra", party="CLIENT", pkg="STR",
                 start=ist(2026, 11, 20, 10, 0), end=ist(2026, 11, 20, 15, 0),
                 desc="Extra waterproofing in toilet slabs instructed by client", vqty="6.000", vunit="SQM",
                 vref="SI/MUN/2026/017", by="SE-02"),
        ],
        quality=[
            dict(key="q01", pour="w01", boq="RCC-SLB-M25", section=FF, typed="COMM-HALL-FF", age=7, strength="17.60",
                 ts=ist(2026, 10, 14, 11, 0), by="SE-02"),
            dict(key="q02", pour="w01", boq="RCC-SLB-M25", section=FF, typed="COMM-HALL-FF", age=28, strength="31.20",
                 ts=ist(2026, 11, 4, 11, 0), by="SE-02"),
            dict(key="q03", pour="w02", boq="RCC-SLB-M25", section=FF, typed="COMM-HALL-FF", age=7, strength="16.90",
                 ts=ist(2026, 10, 28, 11, 0), by="SE-02"),
        ],
        invoices=[
            dict(no="INV-SCT-1004", cat="MATERIAL", vendor="V-001", po="PO-SBX2-007", challan="SCT/2610/0217",
                 material="M-OPC53", qty="200", rate="390.00", date=date(2026, 10, 8), expect="MATCHED"),
            dict(no="INV-RENT-JCB-10", cat="RENTAL", vendor="V-005", asset="AST-JCB-01", qty="20", rate="1100.00",
                 date=date(2026, 10, 20), expect="QTY_MISMATCH"),
            dict(no="INV-LAB-2611", cat="SERVICE", vendor="V-005", amount="12000.00", date=date(2026, 11, 5)),
        ],
        bank_instruments=[
            dict(bg_or_emd_id="BG-SBX2-001", instrument_type="BG", amount=D("1250000.00"),
                 issue_date=date(2026, 3, 5), expiry_date=date(2027, 9, 4)),
            dict(bg_or_emd_id="FSD-SBX2-001", instrument_type="FSD", amount=D("125000.00"),
                 issue_date=date(2026, 3, 5), expiry_date=date(2028, 3, 4)),
            dict(bg_or_emd_id="EMD-SBX2-001", instrument_type="EMD", amount=D("125000.00"),
                 issue_date=date(2026, 1, 10), expiry_date=date(2026, 3, 10), status="RELEASED",
                 bg_release_date=date(2026, 3, 20)),
        ],
        sub_advances=[dict(subcontractor_id="SC-02", transaction_date=date(2026, 10, 10),
                           subcontractor_advance_paid=D("25000.00"), reference_doc_no="ADV-SBX2-001")],
        petty_cash=[dict(transaction_date=date(2026, 10, 9), site_petty_cash_expense=D("3150.00"),
                         description="Cube moulds cleaning and curing hose", reference_doc_no="PC-SBX2-001")],
        treasury=[
            dict(transaction_date=date(2026, 11, 12), reference_doc_no="BANK-REC-SBX2-001",
                 bank_receipt_amount=D("1200000.00")),
            dict(transaction_date=date(2026, 11, 30), reference_doc_no="BANK-REC-SBX2-002",
                 bank_receipt_amount=D("50000.00"), retention_released_amount=D("50000.00"),
                 retention_release_date=date(2026, 11, 30)),
        ],
        bbs=[dict(id="BBS-FF-001", section=FF, boq="STL-FE500D", dia="20", length="7.500", count=80)],
        survey=[
            dict(chainage_or_section="CH-0+000", initial_ground_level=D("55.400"), design_level=D("54.900"),
                 cut_volume_cum=D("18.500"), fill_volume_cum=D("0.000")),
            dict(chainage_or_section="CH-0+025", initial_ground_level=D("54.300"), design_level=D("54.900"),
                 cut_volume_cum=D("0.000"), fill_volume_cum=D("22.750")),
        ],
    )


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------
def build_all() -> List[Fixture]:
    return [build_shared(), ProjectBuilder({**sandbox_1_spec(), "ops": sandbox_1_ops()}).build(),
            ProjectBuilder({**sandbox_2_spec(), "ops": sandbox_2_ops()}).build()]


def insert_fixture(conn, fx: Fixture) -> int:
    from psycopg import sql

    count = 0
    with conn.cursor() as cur:
        for table, models in fx.ordered_tables():
            cols = list(models[0].db_row().keys())
            stmt = sql.SQL("INSERT INTO public.{} ({}) VALUES ({})").format(
                sql.Identifier(table),
                sql.SQL(", ").join(map(sql.Identifier, cols)),
                sql.SQL(", ").join(sql.Placeholder() * len(cols)),
            )
            rows = []
            for m in models:
                row = m.db_row()
                rows.append(tuple(row[c] for c in cols))
            cur.executemany(stmt, rows)
            count += len(rows)
    return count


def seed_database(conn) -> int:
    """Insert all fixtures inside the caller's transaction (caller commits)."""
    with conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM public.projects WHERE project_id = ANY(%s)", (list(SANDBOX_PROJECT_IDS),))
        if cur.fetchone()[0]:
            raise RuntimeError("Sandbox projects already exist; reset the dev database first "
                               "(alembic downgrade base && alembic upgrade head).")
    return sum(insert_fixture(conn, fx) for fx in build_all())


def write_json(out_dir: Path) -> List[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    paths = []
    for fx in build_all():
        p = out_dir / f"{fx.name}.json"
        p.write_text(json.dumps(fx.to_json(), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        paths.append(p)
    return paths


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--write-json", metavar="DIR", help="write fixture JSON files into DIR")
    parser.add_argument("--load-db", action="store_true", help="insert fixtures into DATABASE_URL")
    args = parser.parse_args(argv)
    if not args.write_json and not args.load_db:
        parser.error("choose --write-json DIR and/or --load-db")
    if args.write_json:
        for p in write_json(Path(args.write_json)):
            print(f"wrote {p}")
    if args.load_db:
        import psycopg

        from app.config import get_database_url

        with psycopg.connect(get_database_url(), prepare_threshold=None) as conn:
            n = seed_database(conn)
            conn.commit()
        print(f"inserted {n} rows")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
