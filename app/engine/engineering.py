"""Engineering-file maths: Bar Bending Schedule steel weight (IS 1786 unit weight d^2 / 162 kg per metre)."""
from decimal import Decimal

from app.engine.decimal_utils import q3, require_decimal
from app.engine.errors import BbsWeightMismatchError, EngineError

UNIT_WEIGHT_DIVISOR = Decimal(162)


def theoretical_steel_weight_kg(bar_diameter_mm: Decimal, cutting_length_m: Decimal, bar_count: int) -> Decimal:
    require_decimal("bar_diameter_mm", bar_diameter_mm)
    require_decimal("cutting_length_m", cutting_length_m)
    if bar_diameter_mm <= 0 or cutting_length_m <= 0:
        raise EngineError("bar_diameter_mm and cutting_length_m must be > 0")
    if not isinstance(bar_count, int) or isinstance(bar_count, bool) or bar_count <= 0:
        raise EngineError("bar_count must be a positive whole number")
    return q3(bar_diameter_mm * bar_diameter_mm / UNIT_WEIGHT_DIVISOR * cutting_length_m * bar_count)


def validate_bbs_weight(bar_diameter_mm: Decimal, cutting_length_m: Decimal, bar_count: int,
                        stated_weight_kg: Decimal) -> Decimal:
    """Return the engine weight; raise if the imported theoretical_steel_weight_kg disagrees."""
    expected = theoretical_steel_weight_kg(bar_diameter_mm, cutting_length_m, bar_count)
    if q3(require_decimal("theoretical_steel_weight_kg", stated_weight_kg)) != expected:
        raise BbsWeightMismatchError(f"stated {stated_weight_kg} kg, computed {expected} kg")
    return expected
