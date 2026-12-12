"""Extension-of-Time dossier maths: excusable downtime from hindrance logs.

Only responsibility_party CLIENT and WEATHER are excusable (CONTRACTOR / VENDOR delays are the
contractor's risk and are excluded). Overlapping excusable intervals are counted once (union),
split at IST midnight, and each calendar day is capped at the working hours per day, so two
simultaneous hindrances or a 40-hour calendar span cannot inflate the claim.
total_excused_delay_days = total capped excusable hours / working hours per day.
"""
from dataclasses import dataclass
from datetime import datetime, time, timedelta
from decimal import Decimal
from typing import Dict, Iterable, List, Tuple

from app.engine.decimal_utils import IST, q2, require_decimal
from app.engine.errors import EngineError

EXCUSABLE_PARTIES = frozenset({"CLIENT", "WEATHER"})
DEFAULT_WORKING_HOURS_PER_DAY = Decimal(8)
SECONDS_PER_HOUR = Decimal(3600)

Interval = Tuple[datetime, datetime]


@dataclass(frozen=True)
class EotEntry:
    hindrance_id: object
    section_id: str
    wbs_code: str
    responsibility_party: str
    excused_hours: Decimal


@dataclass(frozen=True)
class EotResult:
    entries: Tuple[EotEntry, ...]
    excluded_hindrance_ids: Tuple[object, ...]       # CONTRACTOR / VENDOR responsibility
    total_excused_hours: Decimal
    total_excused_delay_days: Decimal
    affected_wbs: Tuple[str, ...]


def _ist(ts: datetime) -> datetime:
    return ts.replace(tzinfo=IST) if ts.tzinfo is None else ts.astimezone(IST)


def downtime_hours(start_time: datetime, end_time: datetime) -> Decimal:
    """Elapsed hours between two timestamps, to 0.01 (computed here, never by the LLM)."""
    seconds = (_ist(end_time) - _ist(start_time)).total_seconds()
    if seconds < 0:
        raise EngineError("end_time must be >= start_time")
    return q2(Decimal(int(seconds)) / SECONDS_PER_HOUR)


def _subtract(piece: Interval, covered: Interval) -> List[Interval]:
    (s, e), (cs, ce) = piece, covered
    if ce <= s or cs >= e:
        return [piece]
    out = []
    if cs > s:
        out.append((s, cs))
    if ce < e:
        out.append((ce, e))
    return out


def _split_by_day(interval: Interval) -> List[Tuple[object, int]]:
    """[(IST date, seconds in that date)] for an interval."""
    s, e = interval
    out = []
    while s < e:
        midnight = datetime.combine(s.date() + timedelta(days=1), time(0), tzinfo=IST)
        stop = min(e, midnight)
        out.append((s.date(), int((stop - s).total_seconds())))
        s = stop
    return out


def excused_delay(hindrances: Iterable, working_hours_per_day: Decimal = DEFAULT_WORKING_HOURS_PER_DAY) -> EotResult:
    """hindrances: rows with hindrance_id, section_id, wbs_code, responsibility_party, start_time, end_time."""
    require_decimal("working_hours_per_day", working_hours_per_day)
    if working_hours_per_day <= 0 or working_hours_per_day > 24:
        raise EngineError("working_hours_per_day must be in (0, 24]")
    cap_seconds = int(working_hours_per_day * SECONDS_PER_HOUR)

    rows = sorted(hindrances, key=lambda h: (_ist(h.start_time), _ist(h.end_time), str(h.hindrance_id)))
    excluded = tuple(h.hindrance_id for h in rows if h.responsibility_party not in EXCUSABLE_PARTIES)
    union: List[Interval] = []
    day_used: Dict[object, int] = {}
    entries = []
    total_seconds = 0
    for h in rows:
        if h.responsibility_party not in EXCUSABLE_PARTIES:
            continue
        pieces: List[Interval] = [(_ist(h.start_time), _ist(h.end_time))]
        for covered in union:
            pieces = [p for piece in pieces for p in _subtract(piece, covered)]
        union.extend(pieces)
        seconds = 0
        for piece in pieces:
            for day, secs in _split_by_day(piece):
                take = min(secs, cap_seconds - day_used.get(day, 0))
                day_used[day] = day_used.get(day, 0) + take
                seconds += take
        total_seconds += seconds
        entries.append(EotEntry(h.hindrance_id, h.section_id, h.wbs_code, h.responsibility_party,
                                q2(Decimal(seconds) / SECONDS_PER_HOUR)))
    total_hours = Decimal(total_seconds) / SECONDS_PER_HOUR
    return EotResult(
        entries=tuple(entries),
        excluded_hindrance_ids=excluded,
        total_excused_hours=q2(total_hours),
        total_excused_delay_days=q2(total_hours / working_hours_per_day),
        affected_wbs=tuple(sorted({h.wbs_code for h in rows
                                   if h.responsibility_party in EXCUSABLE_PARTIES and h.wbs_code})),
    )
