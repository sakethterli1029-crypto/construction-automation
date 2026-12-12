"""Deterministic checks between the LLM output and the database.

- Number provenance: a number typed by a human must appear in the message text,
  so a value the model computed or invented is rejected.
- Unit suffix handling and unit aliases are resolved here, never by the model.
"""
import re
from collections import Counter
from decimal import Decimal
from typing import Iterable, Mapping, Optional, Set, Tuple

from app.engine.decimal_utils import q2, q3

NUMBER = r"(?:\d+(?:\.\d+)?|\.\d+)"
_NUMBER_RE = re.compile(NUMBER)
_VALUE_RE = re.compile(rf"^\s*({NUMBER})\s*([A-Za-z0-9\"' .]*?)\s*\.?\s*$")
_THOUSANDS_RE = re.compile(r"(?<=\d),(?=\d{2,3}(?:,|\b))")

LENGTH_FACTORS = {
    "": Decimal(1), "m": Decimal(1), "mtr": Decimal(1), "meter": Decimal(1), "metre": Decimal(1),
    "meters": Decimal(1), "metres": Decimal(1),
    "mm": Decimal("0.001"), "cm": Decimal("0.01"),
    "ft": Decimal("0.3048"), "feet": Decimal("0.3048"), "foot": Decimal("0.3048"),
    "inch": Decimal("0.0254"), "inches": Decimal("0.0254"), '"': Decimal("0.0254"),
}
WEIGHT_TO_KG = {"": Decimal(1), "kg": Decimal(1), "kgs": Decimal(1), "t": Decimal(1000), "mt": Decimal(1000),
                "ton": Decimal(1000), "tons": Decimal(1000), "tonne": Decimal(1000), "tonnes": Decimal(1000)}
UNIT_ALIASES = {
    "bag": "BAGS", "bags": "BAGS", "bori": "BAGS", "boriyan": "BAGS", "bora": "BAGS", "katta": "BAGS",
    "kg": "KG", "kgs": "KG", "kilo": "KG", "kilogram": "KG", "kilograms": "KG",
    "mt": "MT", "metric ton": "MT", "metric tonne": "MT",
    "t": "TON", "ton": "TON", "tons": "TON", "tonne": "TON", "tonnes": "TON",
    "cum": "CUM", "m3": "CUM", "cu m": "CUM", "cubic meter": "CUM", "cubic metre": "CUM",
    "l": "LITERS", "ltr": "LITERS", "ltrs": "LITERS", "liter": "LITERS", "liters": "LITERS",
    "litre": "LITERS", "litres": "LITERS", "kl": "KL", "brass": "BRASS", "cft": "CFT",
    "no": "NOS", "nos": "NOS", "pcs": "NOS", "pieces": "NOS", "blocks": "NOS",
}


class ParseRejected(ValueError):
    """The extracted values cannot be trusted; the message is shown to the sender."""


def _clean(text: str) -> str:
    return _THOUSANDS_RE.sub("", text)


def number_tokens(text: str, ignore: Iterable[str] = ()) -> Counter:
    """Numbers present in the text. `ignore` strips codes such as RCC-SLB-M25
    so the digits inside them cannot justify a measurement."""
    cleaned = _clean(text)
    for token in ignore:
        if token:
            cleaned = re.sub(re.escape(token), " ", cleaned, flags=re.IGNORECASE)
    return Counter(Decimal(m) for m in _NUMBER_RE.findall(cleaned))


def split_value(raw: str) -> Tuple[Decimal, str]:
    """'150 mm' -> (Decimal('150'), 'mm')."""
    match = _VALUE_RE.match(_clean(raw))
    if not match:
        raise ParseRejected(f"I could not read the number '{raw}'.")
    return Decimal(match.group(1)), match.group(2).strip().lower()


def check_provenance(values: Mapping[str, Optional[str]], source_text: str, ignore: Iterable[str] = ()) -> None:
    """Each value must consume its own occurrence of that number in the text."""
    available = number_tokens(source_text, ignore)
    for field, raw in values.items():
        if raw is None:
            continue
        number, _ = split_value(raw)
        if available[number] <= 0:
            raise ParseRejected(
                f"I read {field} = {number} but that number is not in your message. Please send it again."
            )
        available[number] -= 1


def _suffix_from_source(number: Decimal, source_text: str, suffixes: Mapping[str, Decimal]) -> str:
    """If the model dropped a unit the human typed ('150mm' -> '150'), restore it."""
    units = "|".join(sorted((re.escape(s) for s in suffixes if s.isalpha() and s != "m"), key=len, reverse=True))
    for m in re.finditer(rf"({NUMBER})\s*({units})\b", _clean(source_text), flags=re.IGNORECASE):
        if Decimal(m.group(1)) == number:
            return m.group(2).lower()
    return ""


def parse_length_m(raw: Optional[str], source_text: str) -> Optional[Decimal]:
    if raw is None:
        return None
    number, suffix = split_value(raw)
    suffix = suffix or _suffix_from_source(number, source_text, LENGTH_FACTORS)
    if suffix not in LENGTH_FACTORS:
        raise ParseRejected(f"Unknown length unit '{suffix}' in '{raw}'. Use m, mm, cm, ft or inch.")
    return q3(number * LENGTH_FACTORS[suffix])


def parse_weight_kg(raw: Optional[str]) -> Optional[Decimal]:
    """weighbridge_net_weight is always stored in KG."""
    if raw is None:
        return None
    number, suffix = split_value(raw)
    if suffix not in WEIGHT_TO_KG:
        raise ParseRejected(f"Unknown weight unit '{suffix}' on the weighbridge slip.")
    return q3(number * WEIGHT_TO_KG[suffix])


def parse_qty(raw: Optional[str]) -> Tuple[Optional[Decimal], str]:
    if raw is None:
        return None, ""
    number, suffix = split_value(raw)
    return q3(number), suffix


def parse_money(raw: Optional[str]) -> Optional[Decimal]:
    if raw is None:
        return None
    return q2(split_value(re.sub(r"(?i)^\s*(rs\.?|inr|₹)\s*|\s*(/-|per\s+(l|ltr|liter|litre)|/\s*(l|ltr)).*$", "", raw))[0])


def resolve_unit(unit_text: Optional[str], available: Set[str]) -> str:
    """Map what was typed to a unit that has a unit_conversion_factor."""
    if not unit_text or not unit_text.strip():
        raise ParseRejected(f"Please mention the unit ({', '.join(sorted(available))}).")
    typed = unit_text.strip().lower().rstrip(".")
    unit = UNIT_ALIASES.get(typed, typed.upper())
    if unit in available:
        return unit
    # MT and TON are the same tonne
    twin = {"MT": "TON", "TON": "MT"}.get(unit)
    if twin in available:
        return twin
    raise ParseRejected(f"Unit '{unit_text}' is not set up for this material. Use: {', '.join(sorted(available))}.")


# ---------------------------------------------------------------------------
# Slice 4A: headcounts, meter readings, dates and clock times (all deterministic)
# ---------------------------------------------------------------------------
_MONTHS = {m: i for i, m in enumerate(
    ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"), start=1)}
_TODAY_WORDS = {"today", "aaj"}
_KAL_WORDS = {"kal", "tomorrow", "yesterday"}


def parse_headcount(raw: Optional[str]) -> Optional[int]:
    """A whole, non-negative number of people."""
    if raw is None:
        return None
    number, _ = split_value(raw)
    if number != number.to_integral_value() or number < 0:
        raise ParseRejected(f"A headcount must be a whole number, got '{raw}'.")
    return int(number)


def parse_meter(raw: Optional[str]) -> Optional[Decimal]:
    """Hour-meter / odometer reading with at most 2 decimals (NUMERIC(12,2))."""
    if raw is None:
        return None
    number, _ = split_value(raw)
    if number.as_tuple().exponent < -2:
        raise ParseRejected(f"A meter reading has at most 2 decimals, got '{raw}'.")
    return number.quantize(Decimal("0.01"))


def parse_site_date(raw: Optional[str], reference, future: bool = True):
    """Calendar date from what was typed, resolved against the message date (IST).
    Accepts ISO, dd/mm[/yy[yy]], 'dd Mon [yyyy]', 'Mon dd', today/aaj and kal/tomorrow/yesterday.
    'kal' means tomorrow for future-looking fields (required_by_date) and yesterday otherwise."""
    from datetime import date, timedelta

    if raw is None or not raw.strip():
        return None
    text = raw.strip().lower().rstrip(".")
    if text in _TODAY_WORDS:
        return reference
    if text in _KAL_WORDS:
        if text == "yesterday" or (text == "kal" and not future):
            return reference - timedelta(days=1)
        return reference + timedelta(days=1)

    def build(y: int, m: int, d: int):
        if y < 100:
            y += 2000
        try:
            return date(y, m, d)
        except ValueError:
            raise ParseRejected(f"'{raw}' is not a real calendar date.")

    m = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if m:
        return build(int(m.group(1)), int(m.group(2)), int(m.group(3)))
    m = re.fullmatch(r"(\d{1,2})[/\-.](\d{1,2})(?:[/\-.](\d{2,4}))?", text)
    if m:
        return build(int(m.group(3) or reference.year), int(m.group(2)), int(m.group(1)))
    m = re.fullmatch(r"(\d{1,2})(?:st|nd|rd|th)?\s+([a-z]{3,9})\.?(?:,?\s+(\d{4}))?", text)
    if m and m.group(2)[:3] in _MONTHS:
        return build(int(m.group(3) or reference.year), _MONTHS[m.group(2)[:3]], int(m.group(1)))
    m = re.fullmatch(r"([a-z]{3,9})\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?", text)
    if m and m.group(1)[:3] in _MONTHS:
        return build(int(m.group(3) or reference.year), _MONTHS[m.group(1)[:3]], int(m.group(2)))
    raise ParseRejected(f"I could not read the date '{raw}'. Please write it like 15-Dec or 15/12/2026.")


def parse_clock_time(raw: Optional[str]):
    """'10', '10am', '2:30 pm', '14:00' -> datetime.time."""
    from datetime import time

    if raw is None or not raw.strip():
        return None
    m = re.fullmatch(r"(\d{1,2})(?:[:.h](\d{2}))?\s*(am|pm|a\.m\.|p\.m\.)?", raw.strip().lower())
    if not m:
        raise ParseRejected(f"I could not read the time '{raw}'. Please write it like 10am or 14:30.")
    hour, minute, meridiem = int(m.group(1)), int(m.group(2) or 0), (m.group(3) or "").replace(".", "")
    if meridiem:
        if not 1 <= hour <= 12:
            raise ParseRejected(f"'{raw}' is not a valid time.")
        hour = hour % 12 + (12 if meridiem == "pm" else 0)
    if hour > 23 or minute > 59:
        raise ParseRejected(f"'{raw}' is not a valid time.")
    return time(hour, minute)
