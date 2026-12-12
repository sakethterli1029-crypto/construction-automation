"""Domain errors raised by the deterministic engine."""


class EngineError(ValueError):
    """Base class: an input that the engine refuses to compute."""


class SectionCeilingBreachError(EngineError):
    """cumulative_qty would exceed section_allocated_qty_ceiling."""

    def __init__(self, cumulative_qty, ceiling, context: str = ""):
        self.cumulative_qty = cumulative_qty
        self.section_allocated_qty_ceiling = ceiling
        self.excess_qty = cumulative_qty - ceiling
        where = f" for {context}" if context else ""
        super().__init__(
            f"section ceiling breach{where}: cumulative_qty {cumulative_qty} exceeds "
            f"section_allocated_qty_ceiling {ceiling} by {self.excess_qty}"
        )


class NegativeCumulativeQtyError(EngineError):
    """A DEDUCT would take cumulative_qty below zero."""


class MeterRollbackError(EngineError):
    """end_meter_reading < start_meter_reading."""


class ScheduleCycleError(EngineError):
    """The WBS dependency graph is not a DAG."""


class UnknownUnitError(EngineError):
    """No unit_conversion_factor registered for the unit."""


class ApprovalLimitExceededError(EngineError):
    """The amount exceeds the approver's approval_limit_inr."""


class MismatchUnresolvedError(EngineError):
    """A 3-way mismatch (QTY_MISMATCH / RATE_MISMATCH) cannot be approved without a resolution."""


class UnbalancedVoucherError(EngineError):
    """Total debits differ from total credits in an accounting voucher."""


class BbsWeightMismatchError(EngineError):
    """theoretical_steel_weight_kg disagrees with bar_diameter_mm, cutting_length_m and bar_count."""


class ApprovalNotAuthorizedError(EngineError):
    """The approver's role may not perform this approval."""
