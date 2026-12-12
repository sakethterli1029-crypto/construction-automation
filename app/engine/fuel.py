"""Fuel efficiency for HOURS and KM meters, with rolled-back meter rejection."""
from dataclasses import dataclass
from decimal import Decimal
from typing import Optional

from app.engine.decimal_utils import HUNDRED, ZERO, pct_of, q2, require_non_negative
from app.engine.errors import MeterRollbackError

DEFAULT_TOLERANCE_PCT = Decimal(10)


@dataclass(frozen=True)
class FuelEfficiency:
    meter_unit: str
    meter_delta: Decimal
    fuel_liters_per_hour: Optional[Decimal]
    fuel_km_per_liter: Optional[Decimal]
    fuel_anomaly_flag: bool


def fuel_efficiency(
    meter_unit: str,
    start_meter_reading: Decimal,
    end_meter_reading: Decimal,
    diesel_issued_liters: Decimal,
    standard_fuel_liters_per_hour: Optional[Decimal] = None,
    standard_km_per_liter: Optional[Decimal] = None,
    tolerance_pct: Decimal = DEFAULT_TOLERANCE_PCT,
) -> FuelEfficiency:
    """Anomaly: burning more than standard + tolerance (HOURS), covering fewer km
    per litre than standard - tolerance (KM), or diesel issued with no movement.
    """
    require_non_negative("start_meter_reading", start_meter_reading)
    require_non_negative("end_meter_reading", end_meter_reading)
    require_non_negative("diesel_issued_liters", diesel_issued_liters)
    require_non_negative("tolerance_pct", tolerance_pct)
    if meter_unit == "HOURS":
        standard, name = standard_fuel_liters_per_hour, "standard_fuel_liters_per_hour"
    elif meter_unit == "KM":
        standard, name = standard_km_per_liter, "standard_km_per_liter"
    else:
        raise ValueError(f"meter_unit must be HOURS or KM, got {meter_unit!r}")
    if standard is None:
        raise ValueError(f"{name} is required for meter_unit {meter_unit}")
    require_non_negative(name, standard)
    if end_meter_reading < start_meter_reading:
        raise MeterRollbackError(
            f"end_meter_reading {end_meter_reading} < start_meter_reading {start_meter_reading}"
        )

    delta = end_meter_reading - start_meter_reading
    lph = kmpl = None
    anomaly = delta == 0 and diesel_issued_liters > ZERO
    if meter_unit == "HOURS" and delta > 0:
        raw = diesel_issued_liters / delta
        anomaly = raw > standard + pct_of(standard, tolerance_pct)
        lph = q2(raw)
    elif meter_unit == "KM" and diesel_issued_liters > 0:
        raw = delta / diesel_issued_liters
        anomaly = anomaly or raw < standard - pct_of(standard, tolerance_pct)
        kmpl = q2(raw)
    return FuelEfficiency(meter_unit, delta, lph, kmpl, anomaly)


def meter_continuity(previous_end_meter_reading: Optional[Decimal], start_meter_reading: Decimal) -> Decimal:
    """A new log may not start below the asset's last confirmed end reading (a rolled-back
    or mistyped meter). Returns the un-logged gap (>= 0) between the two readings."""
    require_non_negative("start_meter_reading", start_meter_reading)
    if previous_end_meter_reading is None:
        return ZERO
    require_non_negative("previous_end_meter_reading", previous_end_meter_reading)
    if start_meter_reading < previous_end_meter_reading:
        raise MeterRollbackError(
            f"start_meter_reading {start_meter_reading} < previous end_meter_reading {previous_end_meter_reading}"
        )
    return start_meter_reading - previous_end_meter_reading
