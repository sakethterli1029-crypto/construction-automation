"""Deterministic calculation modules. Pure Python, Decimal only, no I/O, no LLM.

decimal_utils  rounding conventions and float rejection
errors         domain errors
measurement    eMB line quantities, ADD / DEDUCT, section ceilings, billable qty
units          base_material_unit normalization
inventory      stock ledger and wastage variance
stock_control  ABC / EOQ / ROL, baseline and dynamic
fuel           fuel efficiency and meter checks
billing        RA bill abstract, statutory deductions, cutover anchor
treasury       retention, BG headroom, CC/OD utilization
schedule       CPM and the planned value S-curve
evm            Earned Value and Earned Schedule
"""
