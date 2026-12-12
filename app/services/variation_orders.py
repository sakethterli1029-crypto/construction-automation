"""Variation order (VO) signed rate: Director only (service check + RLS + database trigger)."""
from datetime import datetime, timezone
from decimal import Decimal
from uuid import UUID

from app.db import acting_as, fetch_one
from app.engine.decimal_utils import q2, require_decimal, require_non_negative
from app.engine.errors import EngineError
from app.services.actors import load_actor


def get_variation_order(conn, project_id: str, variation_order_id: UUID, for_update: bool = False) -> dict:
    vo = fetch_one(conn, "SELECT * FROM public.variation_orders WHERE variation_order_id = %s AND project_id = %s"
                   + (" FOR UPDATE" if for_update else ""), (variation_order_id, project_id))
    if vo is None:
        raise EngineError("variation order not found on this project")
    return vo


def sign_variation_order(conn, director_user_id: UUID, project_id: str, variation_order_id: UUID,
                         signed_rate: Decimal) -> dict:
    """Record variation_order_signed_rate. Signing again with the same rate is a no-op; a different rate is refused."""
    require_non_negative("signed_rate", require_decimal("signed_rate", signed_rate))
    if signed_rate != q2(signed_rate):
        raise EngineError("signed_rate must have at most 2 decimal places")
    actor = load_actor(conn, director_user_id)
    actor.require_role(("DIRECTOR",), "signing a variation order rate")
    actor.require_member(project_id)
    with conn.transaction():
        vo = get_variation_order(conn, project_id, variation_order_id, for_update=True)
        if vo["variation_order_signed_rate"] is not None:
            if vo["variation_order_signed_rate"] == signed_rate:
                return vo
            raise EngineError(f"variation order is already signed at {vo['variation_order_signed_rate']}")
        with acting_as(conn, director_user_id):
            updated = conn.execute("""UPDATE public.variation_orders SET variation_order_signed_rate = %s,
                                      signed_by_user_id = %s, signed_at = %s WHERE variation_order_id = %s""",
                                   (signed_rate, director_user_id, datetime.now(timezone.utc),
                                    variation_order_id)).rowcount
            if updated != 1:
                raise EngineError("signing was refused by row level security")
    return get_variation_order(conn, project_id, variation_order_id)
