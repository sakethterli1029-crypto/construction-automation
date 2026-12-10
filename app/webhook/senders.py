"""Sender allow-list: only active user_roles phone numbers (Security Lock #3)."""
from typing import Optional

from app.db import fetch_all, fetch_one
from app.services.common import Sender


def lookup_sender(conn, phone_e164: str) -> Optional[Sender]:
    user = fetch_one(conn, """SELECT user_id, full_name, role, entity_or_division_id FROM public.user_roles
                              WHERE whatsapp_phone_e164 = %s AND is_active""", (phone_e164,))
    if user is None:
        return None
    # Mirrors private.is_project_member: assignments, plus every entity project for a Director.
    projects = fetch_all(conn, """
        SELECT project_id FROM public.user_project_assignments WHERE user_id = %(u)s
        UNION
        SELECT project_id FROM public.projects
        WHERE %(r)s = 'DIRECTOR' AND entity_or_division_id = %(e)s
        ORDER BY project_id""",
        {"u": user["user_id"], "r": user["role"], "e": user["entity_or_division_id"]})
    return Sender(user["user_id"], user["full_name"], user["role"], phone_e164,
                  tuple(p["project_id"] for p in projects))
