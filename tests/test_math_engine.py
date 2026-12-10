"""Slice 2: exact-value parity for the deterministic math engine.

Every expected value is a literal worked out independently of the engine; the
arithmetic is shown next to it. Sandbox-1 is the Day-0 project, Sandbox-2 the
mid-execution cutover project. No database is needed.
"""
from datetime import date, timedelta
from decimal import Decimal as D
from types import SimpleNamespace as NS
from uuid import uuid4

import pytest

from engine_fixtures import load

from app.engine import billing, evm, fuel, inventory, measurement, schedule, stock_control, treasury
from app.engine.errors import (
    MeterRollbackError, NegativeCumulativeQtyError, ScheduleCycleError, SectionCeilingBreachError,
    UnknownUnitError,
)

AS_OF = date(2026, 12, 10)


@pytest.fixture(scope="module")
def sbx1():
    return load("sandbox_1")


@pytest.fixture(scope="module")
def sbx2():
    return load("sandbox_2")


def cumulatives(sbx):
    return measurement.build_emb_cumulatives(
        sbx["cutover_section_boq_baseline"], sbx["section_boq_allocations"], sbx["emb_entries"]
    )


def emb_row(sbx, section_id, boq_item_code, computed_qty):
    return next(
        e for e in sbx["emb_entries"]
        if (e.section_id, e.boq_item_code, e.computed_qty) == (section_id, boq_item_code, D(computed_qty))
    )


def ra_bill(sbx, as_of=AS_OF, emb=None, **kwargs):
    kwargs.setdefault("cutover_project", sbx.cutover)
    return billing.compute_ra_bill(
        kwargs.pop("ra_bill_no", "RA-01"), sbx.project, sbx["master_boq"],
        sbx["emb_entries"] if emb is None else emb, as_of, **kwargs,
    )


# ---------------------------------------------------------------------------
# Module 1: measurement, eMB, section ceilings
# ---------------------------------------------------------------------------
class TestMeasurement:
    @pytest.mark.parametrize(
        "args, expected",
        [
            # L x B x D: 24 x 12 x 1.5
            ((D("24.000"), D("12.000"), D("1.500"), None), "432.000"),
            # Nos x L x B x D: 24 x 1.8 x 1.8 x 0.1
            ((D("1.800"), D("1.800"), D("0.100"), D("24")), "7.776"),
            # raw quantity only
            ((None, None, None, D("3.850")), "3.850"),
        ],
    )
    def test_computed_qty(self, args, expected):
        assert measurement.compute_line_qty(*args) == D(expected)

    def test_deduct_is_negative(self):
        assert measurement.signed_qty(D("0.324"), "DEDUCT") == D("-0.324")
        assert measurement.signed_qty(D("0.324"), "ADD") == D("0.324")
        with pytest.raises(ValueError):
            measurement.signed_qty(D("1"), "SUBTRACT")

    def test_sandbox1_deduct_subtracts_cleanly(self, sbx1):
        # PCC M10: 7.776 + 6.912 - 0.324
        assert cumulatives(sbx1).by_key[("SEC-A-FDN", "PCC-M10-01")] == D("14.364")

    def test_sandbox2_cumulative_starts_from_opening_executed_qty(self, sbx2):
        by_key = cumulatives(sbx2).by_key
        # GF brickwork: opening 147.000 + 8.280 - 1.932
        assert by_key[("SEC-H-GF", "MAS-BRK-230")] == D("153.348")
        # FF slab: opening 78.000 + 32.400 + 16.200
        assert by_key[("SEC-H-FF", "RCC-SLB-M25")] == D("126.600")

    @pytest.mark.parametrize("name", ["sandbox_1", "sandbox_2"])
    def test_replayed_cumulatives_match_stored_emb(self, name):
        sbx = load(name)
        replayed = cumulatives(sbx).by_entry
        assert {e.emb_entry_id: e.cumulative_qty for e in sbx["emb_entries"]} == replayed

    def test_billable_qty_excludes_pending_and_opening(self, sbx1, sbx2):
        # RCC footing: 34.992 APPROVED, 34.560 still PENDING
        assert measurement.billable_qty_by_item(sbx1["emb_entries"], AS_OF)["RCC-FTG-M25"] == D("34.992")
        billable = measurement.billable_qty_by_item(sbx2["emb_entries"], AS_OF, after=sbx2.cutover.cutover_date)
        assert billable == {"RCC-SLB-M25": D("48.600"), "MAS-BRK-230": D("6.348"), "STL-FE500D": D("2.150")}

    def test_section_pct_complete_is_value_weighted(self):
        boq = [NS(boq_item_code="A", unit_rate=D("10")), NS(boq_item_code="B", unit_rate=D("40"))]
        allocations = [
            NS(section_id="S", boq_item_code="A", section_allocated_qty_ceiling=D("100")),
            NS(section_id="S", boq_item_code="B", section_allocated_qty_ceiling=D("50")),
        ]
        done = {("S", "A"): D("50"), ("S", "B"): D("25")}
        # (50x10 + 25x40) / (100x10 + 50x40) = 1500 / 3000
        assert measurement.section_pct_complete("S", done, allocations, boq) == D("50.00")
        assert measurement.section_pct_complete("NONE", done, allocations, boq) is None


class TestSectionCeiling:
    """Adversarial 1: section BOQ ceiling breach."""

    def test_entry_up_to_ceiling_is_accepted(self):
        # opening + post-cutover = 126.600; ceiling 130.000
        check = measurement.check_measurement(D("126.600"), D("3.400"), "ADD", D("130.000"))
        assert (check.cumulative_qty, check.headroom_qty, check.breach) == (D("130.000"), D("0.000"), False)

    def test_one_thousandth_over_is_rejected(self):
        with pytest.raises(SectionCeilingBreachError) as err:
            measurement.check_measurement(D("126.600"), D("3.401"), "ADD", D("130.000"))
        assert err.value.excess_qty == D("0.001")

    def test_breach_can_be_flagged_instead_of_raised(self):
        check = measurement.check_measurement(
            D("126.600"), D("5.000"), "ADD", D("130.000"), reject_breach=False
        )
        assert (check.breach, check.headroom_qty) == (True, D("-1.600"))

    def test_opening_executed_qty_counts_against_the_cap(self, sbx2):
        # post-cutover work alone would be 48.600 + 3.401 = 52.001, far below 130;
        # with the 78.000 opening quantity it is 130.001
        extra = emb_row(sbx2, "SEC-H-FF", "RCC-SLB-M25", "16.200").model_copy(
            update={"computed_qty": D("3.401"), "emb_entry_id": uuid4()}
        )
        with pytest.raises(SectionCeilingBreachError):
            measurement.build_emb_cumulatives(
                sbx2["cutover_section_boq_baseline"], sbx2["section_boq_allocations"],
                sbx2["emb_entries"] + [extra],
            )

    def test_deduct_below_zero_is_rejected(self):
        with pytest.raises(NegativeCumulativeQtyError):
            measurement.check_measurement(D("1.000"), D("1.001"), "DEDUCT", D("10"))


# ---------------------------------------------------------------------------
# Module 2: units, stock ledger, wastage
# ---------------------------------------------------------------------------
class TestInventory:
    @pytest.mark.parametrize(
        "sandbox, material, qty, unit, weighbridge, expected",
        [
            ("sandbox_1", "M-MSAND", "6", "BRASS", None, "16.990"),    # 6 x 2.831685 = 16.99011
            ("sandbox_1", "M-OPC53", "10", "MT", None, "200.000"),     # 10 x 20 bags
            ("sandbox_2", "M-HSD", "0.6", "KL", None, "600.000"),      # 0.6 x 1000
            ("sandbox_1", "M-FE550D", None, None, "8450", "8.450"),    # weighbridge KG x 0.001
        ],
    )
    def test_normalization_into_base_unit(self, sandbox, material, qty, unit, weighbridge, expected):
        conversions = inventory.conversions_for(material, load(sandbox)["material_unit_conversions"])
        _, base = inventory.normalize_movement(
            conversions,
            qty=None if qty is None else D(qty),
            unit=unit,
            weighbridge_net_weight=None if weighbridge is None else D(weighbridge),
        )
        assert base == D(expected)

    def test_unknown_unit_is_rejected(self, sbx1):
        conversions = inventory.conversions_for("M-OPC53", sbx1["material_unit_conversions"])
        with pytest.raises(UnknownUnitError):
            inventory.normalize_movement(conversions, qty=D("1"), unit="BRASS")

    @pytest.mark.parametrize(
        "sandbox, material, expected",
        [
            ("sandbox_1", "M-OPC53", "390.000"),    # 400 + 200 - 180 - 30
            ("sandbox_1", "M-FE550D", "4.480"),     # 8.450 - 3.970
            ("sandbox_1", "M-MSAND", "7.490"),      # 16.990 - 9.500
            ("sandbox_1", "M-HSD", "480.000"),      # 1000 - 520
            ("sandbox_2", "M-OPC53", "203.000"),    # 420 + 200 + 100 - 380 - 12 - 125
            ("sandbox_2", "M-FE500D", "10.155"),    # 6.250 + 6.120 - 2.215
            ("sandbox_2", "M-MSAND", "3.827"),      # 22.500 + 11.327 - 23 - 7
            ("sandbox_2", "M-AGG20", "13.900"),     # 35 + 20 + 15 - 42.5 - 13.6
            ("sandbox_2", "M-HSD", "860.000"),      # 640 + 600 - 380
        ],
    )
    def test_current_site_stock_qty(self, sandbox, material, expected):
        sbx = load(sandbox)
        stock = inventory.current_site_stock_qty(
            material, sbx.opening_stock(material), sbx["material_receipts"], sbx["material_issues"], AS_OF
        )
        assert stock == D(expected)

    def wastage(self, sbx, material, section):
        return inventory.wastage_variance(
            material, sbx["material_consumption_norms"], sbx["emb_entries"], sbx["material_issues"], section
        )

    def test_cement_wastage(self, sbx1):
        w = self.wastage(sbx1, "M-OPC53", "SEC-A-FDN")
        assert w.theoretical_consumption_qty == D("63.202")   # 14.364 CUM PCC x 4.4 = 63.2016
        assert w.actual_consumption_qty == D("210.000")       # 180 + 30
        assert w.wastage_variance_qty == D("146.798")
        assert w.wastage_variance_pct == D("232.27")          # 146.798 / 63.202
        assert w.allowable_wastage_pct == D("2.00")
        assert w.wastage_breach_flag is True

    @pytest.mark.parametrize(
        "sandbox, material, section, theoretical, actual, variance, pct",
        [
            ("sandbox_1", "M-FE550D", "SEC-A-FDN", "3.850", "3.970", "0.120", "3.12"),
            ("sandbox_2", "M-FE500D", "SEC-H-FF", "2.150", "2.215", "0.065", "3.02"),
            # RMC: (34.992 + 34.560 measured) x 1 vs 36 + 35 issued; allowable 2%
            ("sandbox_1", "M-RMC25", "SEC-A-FDN", "69.552", "71.000", "1.448", "2.08"),
        ],
    )
    def test_steel_and_rmc_wastage(self, sandbox, material, section, theoretical, actual, variance, pct):
        w = self.wastage(load(sandbox), material, section)
        assert (w.theoretical_consumption_qty, w.actual_consumption_qty) == (D(theoretical), D(actual))
        assert (w.wastage_variance_qty, w.wastage_variance_pct) == (D(variance), D(pct))
        assert w.wastage_breach_flag is True

    def test_consumption_within_allowance_does_not_flag(self, sbx1):
        issue = next(i for i in sbx1["material_issues"] if i.material_code == "M-FE550D")
        within = issue.model_copy(update={"issued_qty_base_unit": D("3.900")})
        w = inventory.wastage_variance(
            "M-FE550D", sbx1["material_consumption_norms"], sbx1["emb_entries"], [within]
        )
        assert w.wastage_variance_pct == D("1.30")  # 0.050 / 3.850
        assert w.wastage_breach_flag is False


# ---------------------------------------------------------------------------
# Module 2: ABC / EOQ / ROL
# ---------------------------------------------------------------------------
class TestStockControl:
    def test_abc_classification(self, sbx1):
        result = stock_control.abc_classification(sbx1["materials"])
        # spend = estimated qty x price; total 12,103,114.68
        expected = [
            ("M-RMC25", "4633860.00", "38.29", "A", "P1"),
            ("M-FE550D", "4248750.00", "73.39", "B", "P1"),   # crosses 70%; HIGH keeps it P1
            ("M-AAC", "1706936.60", "87.49", "B", "P2"),
            ("M-OPC53", "766074.06", "93.82", "C", "P1"),
            ("M-AGG20", "373632.00", "96.91", "C", "P2"),
            ("M-MSAND", "305301.50", "99.43", "C", "P2"),
            ("M-HSD", "60125.00", "99.93", "C", "P1"),
            ("M-ADMX", "8435.52", "100.00", "C", "P3"),
        ]
        actual = [
            (r.material_code, str(r.estimated_spend), str(r.cumulative_spend_share_pct), r.abc_category,
             r.priority_tier)
            for r in result.values()
        ]
        assert actual == expected

    def test_cement_baseline_days_based_safety_stock_wins(self, sbx1):
        b = stock_control.baseline_stock_controls(sbx1.material("M-OPC53"), 450)
        # max(7 x 4.31 = 30.17, 6.896 x 6 - 4.31 x 3 = 28.446)
        assert b.baseline_safety_stock_qty == D("30.170")
        assert b.baseline_reorder_level_rol == D("43.100")          # 4.31 x 3 + 30.17
        # sqrt(2 x (1939.428 x 365/450) x 1500 / (18% x 395))
        assert b.baseline_economic_order_qty_eoq == D("257.634")
        assert b.optimal_order_interval_days == D("59.78")          # 257.634 / 4.31

    def test_steel_baseline_max_min_safety_stock_wins(self, sbx1):
        b = stock_control.baseline_stock_controls(sbx1.material("M-FE550D"), 450)
        # max(10 x 0.151 = 1.51, 0.242 x 14 - 0.151 x 7 = 2.331)
        assert b.baseline_safety_stock_qty == D("2.331")
        assert b.baseline_reorder_level_rol == D("3.388")           # 1.057 + 2.331
        assert b.baseline_economic_order_qty_eoq == D("5.423")      # sqrt(29.4076...)
        assert b.optimal_order_interval_days == D("35.91")

    def test_zero_holding_cost_has_no_eoq(self, sbx1):
        b = stock_control.baseline_stock_controls(sbx1.material("M-RMC25"), 450)
        assert b.baseline_economic_order_qty_eoq is None
        assert b.optimal_order_interval_days is None
        assert b.baseline_safety_stock_qty == D("1.047")            # 2.792 x 1 - 1.745 x 1
        assert b.baseline_reorder_level_rol == D("2.792")

    @pytest.mark.parametrize(
        "sandbox, since, as_of, expected",
        [
            ("sandbox_1", date(2026, 11, 2), date(2026, 12, 5), "15.000"),   # 210 bags / 14 days
            ("sandbox_2", date(2026, 9, 30), date(2026, 10, 8), "42.222"),   # 380 / 9 days since cutover
            ("sandbox_1", date(2026, 11, 2), date(2026, 11, 20), "4.310"),   # no history -> planned
            ("sandbox_1", date(2026, 11, 2), date(2026, 12, 10), "0.000"),   # history, none in window
        ],
    )
    def test_rolling_avg_daily_consumption(self, sandbox, since, as_of, expected):
        sbx = load(sandbox)
        planned = sbx.material("M-OPC53").planned_avg_daily_consumption
        assert stock_control.rolling_avg_daily_consumption(
            "M-OPC53", sbx["material_issues"], as_of, since, planned
        ) == D(expected)

    @pytest.mark.parametrize(
        "material, expected",
        [("M-OPC53", "10.00"), ("M-HSD", "2.00")],  # PO 10 Nov -> 20 Nov; PO 1 Nov -> 3 Nov
    )
    def test_actual_vendor_lead_time(self, sbx1, material, expected):
        assert stock_control.actual_vendor_lead_time_days(
            material, sbx1["purchase_orders"], sbx1["purchase_order_lines"], sbx1["material_receipts"], D("3")
        ) == D(expected)

    def test_lead_time_falls_back_without_deliveries(self, sbx1):
        assert stock_control.actual_vendor_lead_time_days(
            "M-OPC53", sbx1["purchase_orders"], sbx1["purchase_order_lines"], [], D("3")
        ) == D("3")

    @pytest.mark.parametrize(
        "sandbox, material, expected",
        [
            ("sandbox_1", "M-OPC53", "600.000"),    # 1200 - 600
            ("sandbox_2", "M-OPC53", "500.000"),    # 800 - 300
            ("sandbox_2", "M-FE500D", "13.880"),    # 20 - 6.120
        ],
    )
    def test_open_po_pending_qty(self, sandbox, material, expected):
        sbx = load(sandbox)
        assert stock_control.open_po_pending_qty(
            material, sbx["purchase_order_lines"], sbx["material_receipts"], AS_OF
        ) == D(expected)

    def status(self, material, stock, open_po, avg="15.000", lead="10.00"):
        return stock_control.dynamic_stock_status(
            material, D(stock), D(open_po), D(avg), D(lead), date(2026, 12, 5)
        )

    def test_dynamic_status_end_to_end(self, sbx1):
        s = self.status(sbx1.material("M-OPC53"), "390", "600")
        assert s.dynamic_safety_stock_qty == D("105.000")           # 7 x 15 beats the negative max-min
        assert s.dynamic_reorder_level_rol == D("255.000")          # 15 x 10 + 105
        assert s.dynamic_economic_order_qty_eoq == D("480.638")     # sqrt(2 x 5475 x 1500 / 71.10)
        assert s.days_of_stock_remaining == D("26.00")              # 390 / 15
        assert s.expected_stockout_date == date(2026, 12, 31)
        assert s.order_by_date == date(2027, 1, 23)                 # +floor((990 - 255) / 15) = 49
        assert s.rol_breach_alert_flag is False
        assert s.recommended_order_qty == D("0.000")

    def test_in_transit_po_suppresses_reorder_alert(self, sbx1):
        """Adversarial 3: shelf stock 100 <= ROL 255, but 600 is already on the way."""
        s = self.status(sbx1.material("M-OPC53"), "100", "600")
        assert s.current_site_stock_qty <= s.dynamic_reorder_level_rol
        assert s.rol_breach_alert_flag is False
        assert s.recommended_order_qty == D("0.000")

    def test_alert_fires_without_the_open_po(self, sbx1):
        s = self.status(sbx1.material("M-OPC53"), "100", "0")
        assert s.rol_breach_alert_flag is True
        assert s.recommended_order_qty == D("480.638")
        assert s.order_by_date == date(2026, 12, 5)                 # already overdue: today
        assert s.expected_stockout_date == date(2026, 12, 11)       # 100 / 15 = 6.67 days

    def test_alert_fires_exactly_at_rol(self, sbx1):
        assert self.status(sbx1.material("M-OPC53"), "100", "155").rol_breach_alert_flag is True
        assert self.status(sbx1.material("M-OPC53"), "100", "155.001").rol_breach_alert_flag is False

    def test_recommended_qty_capped_by_storage(self, sbx1):
        small_store = sbx1.material("M-OPC53").model_copy(update={"site_storage_capacity_limit": D("300")})
        assert self.status(small_store, "100", "0").recommended_order_qty == D("200.000")  # 300 - 100

    def test_zero_holding_cost_orders_moq(self, sbx1):
        s = self.status(sbx1.material("M-RMC25"), "0", "0", avg="1.745", lead="1")
        assert s.dynamic_economic_order_qty_eoq is None
        assert s.recommended_order_qty == D("6.000")

    def test_zero_consumption_has_no_stockout_date(self, sbx1):
        s = self.status(sbx1.material("M-OPC53"), "390", "0", avg="0")
        assert (s.days_of_stock_remaining, s.expected_stockout_date, s.order_by_date) == (None, None, None)


# ---------------------------------------------------------------------------
# Module 2: fuel and meters
# ---------------------------------------------------------------------------
class TestFuel:
    @pytest.mark.parametrize(
        "diesel, lph, anomaly",
        [("44", "5.50", False), ("48", "6.00", True)],  # 8 h; limit 5 + 10% = 5.5
    )
    def test_hours_meter(self, diesel, lph, anomaly):
        r = fuel.fuel_efficiency("HOURS", D("1200"), D("1208"), D(diesel), standard_fuel_liters_per_hour=D("5"))
        assert (r.fuel_liters_per_hour, r.fuel_km_per_liter, r.fuel_anomaly_flag) == (D(lph), None, anomaly)

    @pytest.mark.parametrize(
        "standard, anomaly",
        [("4.5", True), ("4.2", False)],  # 120 km / 30 L = 4.00; limits 4.05 and 3.78
    )
    def test_km_meter(self, standard, anomaly):
        r = fuel.fuel_efficiency("KM", D("45000"), D("45120"), D("30"), standard_km_per_liter=D(standard))
        assert (r.fuel_km_per_liter, r.fuel_liters_per_hour, r.fuel_anomaly_flag) == (D("4.00"), None, anomaly)

    @pytest.mark.parametrize("meter_unit", ["HOURS", "KM"])
    def test_rolled_back_meter_is_rejected(self, meter_unit):
        """Adversarial 4: end_meter_reading < start_meter_reading."""
        with pytest.raises(MeterRollbackError):
            fuel.fuel_efficiency(
                meter_unit, D("1208"), D("1207.9"), D("10"),
                standard_fuel_liters_per_hour=D("5"), standard_km_per_liter=D("4"),
            )

    @pytest.mark.parametrize("meter_unit", ["HOURS", "KM"])
    def test_diesel_with_no_movement_is_anomalous(self, meter_unit):
        r = fuel.fuel_efficiency(
            meter_unit, D("100"), D("100"), D("10"),
            standard_fuel_liters_per_hour=D("5"), standard_km_per_liter=D("4"),
        )
        assert r.fuel_anomaly_flag is True


# ---------------------------------------------------------------------------
# Module 3: RA bill, deductions, cutover anchor
# ---------------------------------------------------------------------------
class TestRaBill:
    def test_sandbox1_private_commercial_abstract(self, sbx1):
        bill = ra_bill(sbx1, client_advance_received=D("3500000.00"))
        # 747x285 + 432x75 + 14.364x5600 + 77.76x420 + 3.85x78500 + 34.992x7400
        # = 212895.00 + 32400.00 + 80438.40 + 32659.20 + 302225.00 + 258940.80
        assert bill.client_category == "PRIVATE_COMMERCIAL"
        assert bill.current_bill_gross_amount == D("919558.40")
        assert bill.cumulative_billed_amount == D("919558.40")
        assert bill.gst_payable == D("165520.51")             # 18%
        assert bill.retention_deduction == D("45977.92")      # 5%
        assert bill.advance_adjustment == D("91955.84")       # 10%
        assert bill.it_tds_deduction == D("18391.17")         # 2%
        assert bill.gst_tds_deduction == D("0.00")
        assert bill.bocw_cess_deduction == D("0.00")
        assert bill.net_receivable_amount == D("928753.98")
        assert bill.advance_balance_after == D("3408044.16")

    def test_no_advance_received_means_no_recovery(self, sbx1):
        bill = ra_bill(sbx1)
        assert bill.advance_adjustment == D("0.00")
        assert bill.net_receivable_amount == D("1020709.82")  # 928753.98 + 91955.84

    def test_sandbox2_govt_psu_abstract(self, sbx2):
        bill = ra_bill(sbx2)
        assert bill.client_category == "GOVT_PSU"
        # 48.6x7900 + 6.348x6300 + 2.15x76000 = 383940.00 + 39992.40 + 163400.00
        assert bill.current_bill_gross_amount == D("587332.40")
        assert bill.gst_payable == D("105719.83")
        assert bill.retention_deduction == D("29366.62")
        assert bill.advance_adjustment == D("58733.24")
        assert bill.it_tds_deduction == D("11746.65")
        assert bill.gst_tds_deduction == D("11746.65")
        assert bill.bocw_cess_deduction == D("5873.32")
        assert bill.net_receivable_amount == D("575585.75")
        assert bill.advance_balance_after == D("1416388.56")   # 1475121.80 - 58733.24

    def test_advance_recovery_capped_at_outstanding_balance(self, sbx2):
        nearly_recovered = sbx2.cutover.model_copy(update={"opening_client_advance_balance": D("20000.00")})
        bill = ra_bill(sbx2, cutover_project=nearly_recovered)
        assert bill.advance_adjustment == D("20000.00")
        assert bill.advance_balance_after == D("0.00")
        assert bill.net_receivable_amount == D("614318.99")    # 575585.75 + 58733.24 - 20000

    def test_hold_billing_row_is_excluded(self, sbx2):
        """Adversarial 2: HOLD_BILLING drops exactly that row's 2.150 x 76000 = 163400."""
        held = emb_row(sbx2, "SEC-H-FF", "STL-FE500D", "2.150")
        emb = [
            e.model_copy(update={"billing_hold_status": "HOLD_BILLING"}) if e == held else e
            for e in sbx2["emb_entries"]
        ]
        bill = ra_bill(sbx2, emb=emb)
        assert bill.current_bill_gross_amount == D("423932.40")   # 587332.40 - 163400.00
        assert "STL-FE500D" not in {line.boq_item_code for line in bill.lines}

    def test_cutover_opening_quantities_never_double_counted(self, sbx2):
        """Adversarial 5: current bill = post-cutover work only."""
        bill = ra_bill(sbx2)
        assert {l.boq_item_code: l.qty for l in bill.lines} == {
            "RCC-SLB-M25": D("48.600"),   # not 126.600
            "MAS-BRK-230": D("6.348"),    # not 153.348
            "STL-FE500D": D("2.150"),     # not 14.550
        }
        assert bill.current_bill_gross_amount == D("587332.40")
        # opening 10248782.00 + current 587332.40, counted once
        assert bill.cumulative_billed_amount == D("10836114.40")

    def test_second_bill_only_bills_the_increment(self, sbx2):
        first = ra_bill(sbx2, as_of=date(2026, 10, 14))
        assert first.current_bill_gross_amount == D("308124.00")      # 32.4x7900 + 8.28x6300
        second = ra_bill(sbx2, ra_bill_no="RA-02", previous_bills=[first])
        # 16.2x7900 - 1.932x6300 + 2.15x76000 = 127980.00 - 12171.60 + 163400.00
        assert second.current_bill_gross_amount == D("279208.40")
        assert second.cumulative_billed_amount == D("10836114.40")
        third = ra_bill(sbx2, ra_bill_no="RA-03", previous_bills=[first, second])
        assert third.current_bill_gross_amount == D("0.00")
        assert third.net_receivable_amount == D("0.00")

    def test_row_held_after_billing_is_recovered(self, sbx2):
        first = ra_bill(sbx2)
        held = emb_row(sbx2, "SEC-H-FF", "STL-FE500D", "2.150")
        emb = [
            e.model_copy(update={"billing_hold_status": "HOLD_BILLING"}) if e == held else e
            for e in sbx2["emb_entries"]
        ]
        second = ra_bill(sbx2, ra_bill_no="RA-02", emb=emb, previous_bills=[first])
        assert second.current_bill_gross_amount == D("-163400.00")
        assert second.advance_adjustment == D("0.00")

    def test_unbilled_work_value_reports_pre_cutover_backlog(self, sbx2):
        bill = ra_bill(sbx2)
        # opening executed 12027082.00 (= opening AC 10343290.52 / 0.86)
        # + post-cutover 587332.40 approved + 216 x 480 pending = 12718094.40
        # - cumulative billed 10836114.40
        assert billing.unbilled_work_value(
            sbx2["master_boq"], cumulatives(sbx2).by_key, bill.cumulative_billed_amount
        ) == D("1881980.00")


class TestTreasury:
    def test_locked_retention_balance(self, sbx2):
        opening = sbx2.cutover.opening_locked_retention          # 512439.10
        assert treasury.locked_retention_balance(opening, [D("29366.62")]) == D("541805.72")
        assert treasury.locked_retention_balance(opening, [D("29366.62")], [D("100000.00")]) == D("441805.72")

    def test_over_release_is_rejected(self):
        with pytest.raises(ValueError):
            treasury.locked_retention_balance(D("10.00"), [], [D("10.01")])

    def test_bg_exposure_headroom_and_cc_od(self):
        def bg(i, kind, amount, expiry, status="ACTIVE"):
            return treasury.BankInstrument(i, kind, D(amount), date(2026, 1, 1), expiry, status)

        instruments = [
            bg("BG-1", "BG", "5000000.00", date(2027, 6, 30)),
            bg("EMD-1", "EMD", "500000.00", date(2027, 1, 31)),
            bg("FSD-1", "FSD", "750000.00", date(2027, 6, 30), "RELEASED"),
            bg("BG-0", "BG", "1000000.00", date(2026, 11, 30)),   # expired
        ]
        exposure = treasury.active_bg_exposure(instruments, AS_OF)
        assert exposure == D("5500000.00")
        assert treasury.available_bg_headroom(D("20000000.00"), exposure) == D("14500000.00")
        assert treasury.cc_od_utilization_pct(D("6250000.00"), D("15000000.00")) == D("41.67")
        assert treasury.cc_od_utilization_pct(D("1.00"), D("0")) is None


# ---------------------------------------------------------------------------
# Module 4: CPM and S-curve
# ---------------------------------------------------------------------------
def activity(code, duration):
    start = date(2026, 1, 1)
    return NS(wbs_code=code, planned_start_date=start, planned_end_date=start + timedelta(days=duration - 1))


def dependency(code, predecessor, kind, lag=0):
    return NS(wbs_code=code, predecessor_wbs_code=predecessor, dependency_type=kind, lag_days=lag)


class TestSchedule:
    def test_cpm_with_fs_ss_ff_and_lags(self):
        activities = [activity("A", 5), activity("B", 3), activity("C", 4), activity("D", 2), activity("E", 1)]
        deps = [
            dependency("B", "A", "FS", 2),
            dependency("C", "A", "SS", 1),
            dependency("D", "C", "FF", 1),
            dependency("E", "B", "FS"),
            dependency("E", "D", "FS"),
        ]
        result = schedule.critical_path(activities, deps, date(2026, 1, 1))
        jan = lambda d: date(2026, 1, d)  # noqa: E731
        # code: (ES, EF, LS, LF, float), as January dates
        expected = {
            "A": (1, 5, 1, 5, 0),
            "B": (8, 10, 8, 10, 0),
            "C": (2, 5, 6, 9, 4),
            "D": (5, 6, 9, 10, 4),
            "E": (11, 11, 11, 11, 0),
        }
        for code, (es, ef, ls, lf, slack) in expected.items():
            r = result[code]
            assert (r.early_start, r.early_finish, r.late_start, r.late_finish) == (jan(es), jan(ef), jan(ls), jan(lf)), code
            assert (r.total_float_days, r.is_critical_path) == (slack, slack == 0), code

    def test_cycle_is_rejected(self):
        with pytest.raises(ScheduleCycleError):
            schedule.critical_path(
                [activity("A", 1), activity("B", 1)],
                [dependency("B", "A", "FS"), dependency("A", "B", "FS")],
                date(2026, 1, 1),
            )

    @pytest.mark.parametrize("name", ["sandbox_1", "sandbox_2"])
    def test_cpm_early_dates_match_baseline_plan(self, name):
        sbx = load(name)
        result = schedule.critical_path(sbx["wbs_activities"], sbx["wbs_dependencies"], sbx.project.start_date)
        for a in sbx["wbs_activities"]:
            r = result[a.wbs_code]
            assert (r.early_start, r.early_finish) == (a.planned_start_date, a.planned_end_date), a.wbs_code
            assert r.total_float_days >= 0
        assert any(r.is_critical_path for r in result.values())

    @pytest.mark.parametrize("name, bac", [("sandbox_1", "29750000.00"), ("sandbox_2", "22000000.00")])
    def test_s_curve_is_monotonic_and_ends_at_bac(self, name, bac):
        curve = schedule.baseline_s_curve_pv(load(name)["wbs_activities"])
        values = [v for _, v in curve]
        assert values == sorted(values)
        assert values[-1] == D(bac)

    def test_s_curve_daily_spread(self, sbx1):
        curve = dict(schedule.baseline_s_curve_pv(sbx1["wbs_activities"]))
        # 1 Dec: first activity complete
        assert curve[date(2026, 12, 1)] == D("731425.00")
        # 10 Dec: + 2788127.50 x 9/45 (557625.50) + 617227.50 x 9/35 (158715.64)
        assert curve[date(2026, 12, 10)] == D("1447766.14")


# ---------------------------------------------------------------------------
# Module 4: EVM / ESM
# ---------------------------------------------------------------------------
class TestEvm:
    def health(self, sbx, post_cutover_actual_cost):
        p = sbx.project
        curve = schedule.baseline_s_curve_pv(sbx["wbs_activities"])
        ev = evm.earned_value(p, sbx["master_boq"], sbx["cutover_section_boq_baseline"], sbx["emb_entries"], AS_OF)
        opening_ac = sbx.cutover.opening_actual_cost_spent if sbx.cutover else D("0")
        ac = evm.actual_cost(opening_ac, D(post_cutover_actual_cost))
        metrics = evm.compute_evm(evm.planned_value(curve, AS_OF), ev, ac, p.budget_at_completion)
        timing = evm.compute_earned_schedule(curve, ev, p.start_date, AS_OF, p.planned_duration_days)
        return metrics, timing

    def test_sandbox1_evm_and_esm(self, sbx1):
        m, t = self.health(sbx1, "950000.00")
        # executed 1175302.40 (919558.40 approved + 255744.00 pending) x 0.85
        assert m.earned_value == D("999007.04")
        assert m.planned_value == D("1447766.14")
        assert m.actual_cost == D("950000.00")
        assert m.cost_variance == D("49007.04")
        assert m.schedule_variance_cost == D("-448759.10")
        assert m.cost_performance_index == D("1.0516")
        assert m.schedule_performance_index_cost == D("0.6900")
        assert m.estimate_at_completion == D("28290591.43")
        assert m.variance_at_completion == D("1459408.57")
        assert t.actual_time_days == 39
        # 33 + (999007.04 - 970205.38) / (1049798.85 - 970205.38)
        assert t.earned_schedule_days == D("33.36")
        assert t.schedule_variance_days == D("-5.64")
        assert t.time_performance_index == D("0.8554")
        assert t.independent_estimate_at_completion_days == D("526.05")
        assert t.projected_delay_days == D("76.05")

    def test_sandbox2_evm_and_esm_anchored_on_cutover(self, sbx2):
        m, t = self.health(sbx2, "600000.00")
        # (12027082.00 opening + 691012.40 post-cutover) x 0.88
        assert m.earned_value == D("11191923.07")
        assert m.planned_value == D("22000000.00")          # past the baseline finish
        assert m.actual_cost == D("10943290.52")            # 10343290.52 + 600000.00
        assert m.cost_variance == D("248632.55")
        assert m.schedule_variance_cost == D("-10808076.93")
        assert m.cost_performance_index == D("1.0227")
        assert m.schedule_performance_index_cost == D("0.5087")
        assert m.estimate_at_completion == D("21511262.18")
        assert m.variance_at_completion == D("488737.82")
        assert t.actual_time_days == 284
        assert t.earned_schedule_days == D("150.06")
        assert t.schedule_variance_days == D("-133.94")
        assert t.time_performance_index == D("0.5284")
        assert t.independent_estimate_at_completion_days == D("794.88")
        assert t.projected_delay_days == D("374.88")

    def test_earned_schedule_interpolation(self):
        curve = [(date(2026, 1, d), D(100 * d)) for d in range(1, 5)]
        t = evm.compute_earned_schedule(curve, D("250"), date(2026, 1, 1), date(2026, 1, 4), 4)
        assert t.earned_schedule_days == D("2.50")          # 2 + 50/100
        assert t.schedule_variance_days == D("-1.50")
        assert t.time_performance_index == D("0.6250")
        assert t.independent_estimate_at_completion_days == D("6.40")
        assert t.projected_delay_days == D("2.40")

    def test_zero_denominators_return_none(self):
        m = evm.compute_evm(D("0"), D("0"), D("0"), D("100"))
        assert m.cost_performance_index is None
        assert m.schedule_performance_index_cost is None
        assert m.estimate_at_completion is None
        assert m.variance_at_completion is None

    def test_wbs_pct_complete(self, sbx1):
        wbs = next(a for a in sbx1["wbs_activities"] if a.wbs_code == "WBS-A-FDN-EWK")
        pct = evm.wbs_pct_complete(wbs, sbx1.project, sbx1["master_boq"], [], sbx1["emb_entries"], AS_OF)
        # (212895.00 + 32400.00 + 80438.40) x 0.85 = 276873.39, / 731425.00
        assert pct == D("37.85")


# ---------------------------------------------------------------------------
# Hard rule: no binary floats
# ---------------------------------------------------------------------------
@pytest.mark.parametrize(
    "call",
    [
        lambda: measurement.check_measurement(1.0, D("1"), "ADD", D("10")),
        lambda: measurement.signed_qty(1.5, "ADD"),
        lambda: inventory.current_site_stock_qty("M", 1.0, [], []),
        lambda: stock_control.safety_stock_qty(1.0, D("1"), D("1"), D("1"), D("1")),
        lambda: stock_control.economic_order_qty(D("1"), D("1"), 0.5),
        lambda: fuel.fuel_efficiency("HOURS", 1.0, D("2"), D("1"), standard_fuel_liters_per_hour=D("1")),
        lambda: treasury.cc_od_utilization_pct(1.0, D("2")),
        lambda: treasury.locked_retention_balance(D("1"), [0.1]),
        lambda: evm.compute_evm(1.0, D("1"), D("1"), D("1")),
        lambda: evm.actual_cost(D("1"), 0.1),
    ],
)
def test_float_inputs_are_rejected(call):
    with pytest.raises(TypeError):
        call()
