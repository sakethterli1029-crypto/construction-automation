"""Stream #4 Plant & Machinery: assets master, PENDING staging, locked log with fuel metrics."""
from datetime import date, datetime
from typing import Optional
from uuid import UUID, uuid4

from pydantic import Field, model_validator

from app.models.common import (
    Code, EntryConfirmationStatus, Hours, MeterReading, MeterUnit, Money, OwnershipType, Qty,
    RentalBillingBasis, TableModel,
)


class MachineryAsset(TableModel):
    TABLE = "machinery_assets"
    asset_id: Code
    entity_or_division_id: Code
    asset_name: str = Field(min_length=1, max_length=120)
    asset_type: str = Field(min_length=1, max_length=60)
    ownership_type: OwnershipType
    rental_billing_basis: Optional[RentalBillingBasis] = None
    rental_rate: Optional[Money] = None
    owned_asset_daily_cost: Optional[Money] = None
    meter_unit: MeterUnit
    standard_fuel_liters_per_hour: Optional[Qty] = None
    standard_km_per_liter: Optional[Qty] = None
    vendor_id: Optional[Code] = None

    @model_validator(mode="after")
    def _consistent(self):
        if self.ownership_type == OwnershipType.rented.value:
            if self.rental_billing_basis is None or self.rental_rate is None:
                raise ValueError("rented assets need rental_billing_basis and rental_rate")
        elif self.owned_asset_daily_cost is None:
            raise ValueError("owned assets need owned_asset_daily_cost")
        if self.meter_unit == MeterUnit.HOURS.value and self.standard_fuel_liters_per_hour is None:
            raise ValueError("HOURS meter needs standard_fuel_liters_per_hour")
        if self.meter_unit == MeterUnit.KM.value and self.standard_km_per_liter is None:
            raise ValueError("KM meter needs standard_km_per_liter")
        if self.rental_billing_basis == RentalBillingBasis.HOURLY.value and self.meter_unit != MeterUnit.HOURS.value:
            raise ValueError("HOURLY rental billing needs an HOURS meter")
        return self


def _meter_order(m):
    if m.end_meter_reading < m.start_meter_reading:
        raise ValueError("end_meter_reading must be >= start_meter_reading (rolled-back meter)")
    return m


class MachineryLogStaging(TableModel):
    TABLE = "machinery_log_staging"
    staging_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    submitted_by_user_id: UUID
    log_date: date
    asset_id: Code
    section_name: str = Field(min_length=1, max_length=120)
    section_id: Optional[Code] = None
    start_meter_reading: MeterReading
    end_meter_reading: MeterReading
    meter_photo: Optional[str] = None
    idle_hours: Hours = 0
    breakdown_hours: Hours = 0
    diesel_issued_liters: Qty = 0
    timestamp: datetime
    entry_confirmation_status: EntryConfirmationStatus = EntryConfirmationStatus.PENDING

    @model_validator(mode="after")
    def _order(self):
        return _meter_order(self)


class MachineryLog(TableModel):
    TABLE = "machinery_logs"
    log_id: UUID = Field(default_factory=uuid4)
    project_id: Code
    staging_id: UUID
    log_date: date
    asset_id: Code
    section_id: Code
    start_meter_reading: MeterReading
    end_meter_reading: MeterReading
    meter_photo: Optional[str] = None
    idle_hours: Hours = 0
    breakdown_hours: Hours = 0
    diesel_issued_liters: Qty = 0
    fuel_liters_per_hour: Optional[Money] = None
    fuel_km_per_liter: Optional[Money] = None
    fuel_anomaly_flag: bool
    timestamp: datetime

    @model_validator(mode="after")
    def _order(self):
        return _meter_order(self)
