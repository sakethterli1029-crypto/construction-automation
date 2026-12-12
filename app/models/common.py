"""Shared Pydantic v2 building blocks.

Money and quantities are always Decimal. Binary floats are rejected outright
(CLAUDE.md: "never binary floating-point float"); pass Decimal, int or str.
Field precision mirrors the DDL exactly (NUMERIC(p,s)).
"""
from decimal import Decimal
from enum import Enum
from typing import Annotated, Any, ClassVar, Dict, Tuple

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, StringConstraints


def reject_float(value: Any) -> Any:
    if isinstance(value, float):
        raise ValueError("float is not allowed for money/quantity fields; use Decimal, int or str")
    return value


_NO_FLOAT = BeforeValidator(reject_float)

# NUMERIC(15,2) INR
Money = Annotated[Decimal, _NO_FLOAT, Field(max_digits=15, decimal_places=2, ge=0)]
PositiveMoney = Annotated[Decimal, _NO_FLOAT, Field(max_digits=15, decimal_places=2, gt=0)]
# NUMERIC(15,3) quantities
Qty = Annotated[Decimal, _NO_FLOAT, Field(max_digits=15, decimal_places=3, ge=0)]
PositiveQty = Annotated[Decimal, _NO_FLOAT, Field(max_digits=15, decimal_places=3, gt=0)]
# NUMERIC(12,3) metres
Dim = Annotated[Decimal, _NO_FLOAT, Field(max_digits=12, decimal_places=3, ge=0)]
# NUMERIC(6,3) percentages 0..100
Pct = Annotated[Decimal, _NO_FLOAT, Field(max_digits=6, decimal_places=3, ge=0, le=100)]
# NUMERIC(18,6) conversion factors
Factor = Annotated[Decimal, _NO_FLOAT, Field(max_digits=18, decimal_places=6, gt=0)]
# NUMERIC(15,6) per-unit-of-work norms
NormQty = Annotated[Decimal, _NO_FLOAT, Field(max_digits=15, decimal_places=6, gt=0)]
# NUMERIC(7,2) day counts that may be fractional (lead times, safety days)
Days = Annotated[Decimal, _NO_FLOAT, Field(max_digits=7, decimal_places=2, ge=0)]
# GST slab, NUMERIC(6,3)
GstSlab = Annotated[Decimal, _NO_FLOAT, Field(max_digits=6, decimal_places=3)]
# Signed variants (RA bill recovery lines / settlements may legitimately be negative)
SignedMoney = Annotated[Decimal, _NO_FLOAT, Field(max_digits=15, decimal_places=2)]
SignedQty = Annotated[Decimal, _NO_FLOAT, Field(max_digits=15, decimal_places=3)]
# Slice 4A: meters, hours, slump, strength, survey levels, bar diameter
MeterReading = Annotated[Decimal, _NO_FLOAT, Field(max_digits=12, decimal_places=2, ge=0)]
Hours = Annotated[Decimal, _NO_FLOAT, Field(max_digits=7, decimal_places=2, ge=0)]
ShiftHours = Annotated[Decimal, _NO_FLOAT, Field(max_digits=7, decimal_places=2, gt=0, le=24)]
SlumpMm = Annotated[Decimal, _NO_FLOAT, Field(max_digits=7, decimal_places=1, ge=0)]
Mpa = Annotated[Decimal, _NO_FLOAT, Field(max_digits=6, decimal_places=2, gt=0)]
SurveyLevel = Annotated[Decimal, _NO_FLOAT, Field(max_digits=10, decimal_places=3)]
BarDiameterMm = Annotated[Decimal, _NO_FLOAT, Field(max_digits=6, decimal_places=2, gt=0)]
Headcount = Annotated[int, Field(ge=0)]

Code = Annotated[str, StringConstraints(min_length=1, max_length=40, strip_whitespace=True)]
UnitStr = Annotated[str, StringConstraints(min_length=1, max_length=20, strip_whitespace=True)]
FromUnit = Annotated[str, StringConstraints(pattern=r"^[A-Z][A-Z0-9_]*$", max_length=20)]
PhoneE164 = Annotated[str, StringConstraints(pattern=r"^\+[1-9][0-9]{7,14}$")]
Gstin = Annotated[str, StringConstraints(pattern=r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][1-9A-Z]Z[0-9A-Z]$")]
GpsCoords = Annotated[
    str, StringConstraints(pattern=r"^-?[0-9]{1,2}([.][0-9]+)?,[ ]?-?[0-9]{1,3}([.][0-9]+)?$", max_length=40)
]


class ClientCategory(str, Enum):
    GOVT_PSU = "GOVT_PSU"
    PRIVATE_COMMERCIAL = "PRIVATE_COMMERCIAL"


class AppRole(str, Enum):
    DIRECTOR = "DIRECTOR"
    ADMIN = "ADMIN"
    BILLING_ENGINEER = "BILLING_ENGINEER"
    SITE_ENGINEER = "SITE_ENGINEER"
    STOREKEEPER = "STOREKEEPER"
    SUPERVISOR = "SUPERVISOR"
    OPERATOR = "OPERATOR"


FIELD_ROLES = frozenset({AppRole.SITE_ENGINEER, AppRole.STOREKEEPER, AppRole.SUPERVISOR, AppRole.OPERATOR})


class BaseMaterialUnit(str, Enum):
    BAGS = "BAGS"
    KG = "KG"
    TON = "TON"
    CUM = "CUM"
    LITERS = "LITERS"


class CriticalityPriorityFlag(str, Enum):
    HIGH = "HIGH"
    MEDIUM = "MEDIUM"
    LOW = "LOW"


class DependencyType(str, Enum):
    FS = "FS"
    SS = "SS"
    FF = "FF"


class EntryType(str, Enum):
    ADD = "ADD"
    DEDUCT = "DEDUCT"


class EntryConfirmationStatus(str, Enum):
    PENDING = "PENDING"
    CONFIRMED = "CONFIRMED"
    REJECTED = "REJECTED"


class BillingHoldStatus(str, Enum):
    READY = "READY"
    HOLD_BILLING = "HOLD_BILLING"


class EmbApprovalStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class EmploymentType(str, Enum):
    IN_HOUSE_DAILY_WAGE = "IN_HOUSE_DAILY_WAGE"
    SUBCONTRACTOR = "SUBCONTRACTOR"


class OwnershipType(str, Enum):
    owned = "owned"
    rented = "rented"


class RentalBillingBasis(str, Enum):
    HOURLY = "HOURLY"
    DAILY = "DAILY"
    MONTHLY = "MONTHLY"


class MeterUnit(str, Enum):
    HOURS = "HOURS"
    KM = "KM"


class UrgencyLevel(str, Enum):
    NORMAL = "NORMAL"
    URGENT = "URGENT"
    CRITICAL = "CRITICAL"


class HindranceType(str, Enum):
    rain = "rain"
    drawing_delay = "drawing_delay"
    client_extra = "client_extra"
    material_shortage = "material_shortage"


class ResponsibilityParty(str, Enum):
    CLIENT = "CLIENT"
    WEATHER = "WEATHER"
    CONTRACTOR = "CONTRACTOR"
    VENDOR = "VENDOR"


class PassFailStatus(str, Enum):
    PASS = "PASS"
    FAIL = "FAIL"


class ReminderStatus(str, Enum):
    SCHEDULED = "SCHEDULED"
    SENT = "SENT"
    RESULT_RECORDED = "RESULT_RECORDED"


class InvoiceCategory(str, Enum):
    MATERIAL = "MATERIAL"
    RENTAL = "RENTAL"
    SUBCONTRACTOR = "SUBCONTRACTOR"
    SERVICE = "SERVICE"


class ThreeWayMatchStatus(str, Enum):
    MATCHED = "MATCHED"
    QTY_MISMATCH = "QTY_MISMATCH"
    RATE_MISMATCH = "RATE_MISMATCH"


class PoApprovalStatus(str, Enum):
    PENDING_APPROVAL = "PENDING_APPROVAL"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class InvoiceApprovalStatus(str, Enum):
    PENDING = "PENDING"
    APPROVED = "APPROVED"
    REJECTED = "REJECTED"


class InstrumentType(str, Enum):
    BG = "BG"
    EMD = "EMD"
    FSD = "FSD"


class InstrumentStatus(str, Enum):
    ACTIVE = "ACTIVE"
    RELEASED = "RELEASED"


class RaBillApprovalStatus(str, Enum):
    DRAFT = "DRAFT"
    DIRECTOR_APPROVED = "DIRECTOR_APPROVED"
    SUBMITTED = "SUBMITTED"
    CERTIFIED = "CERTIFIED"


ALLOWED_GST_SLABS = frozenset(Decimal(x) for x in ("0", "5", "12", "18", "28", "40"))


class TableModel(BaseModel):
    """Base for every row model. TABLE names the public.* table it mirrors."""

    model_config = ConfigDict(extra="forbid", use_enum_values=True, validate_default=True)
    TABLE: ClassVar[str]
    # Column names stored as JSONB: wrapped in psycopg's Jsonb adapter on insert.
    JSONB_FIELDS: ClassVar[Tuple[str, ...]] = ()

    def db_row(self) -> Dict[str, Any]:
        row = self.model_dump(mode="python")
        for name in self.JSONB_FIELDS:
            if row.get(name) is not None:
                from psycopg.types.json import Jsonb

                row[name] = Jsonb(row[name])
        return row
