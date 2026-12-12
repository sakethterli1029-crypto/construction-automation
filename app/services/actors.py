"""Who is acting: role, approval_limit_inr and project membership, read from user_roles.

The membership rule mirrors private.is_project_member and app.webhook.senders.lookup_sender: explicit
assignments, plus every project of the entity for a DIRECTOR.
"""
from dataclasses import dataclass
from decimal import Decimal
from typing import Tuple
from uuid import UUID

from app.db import fetch_all, fetch_one
from app.engine.errors import ApprovalNotAuthorizedError

OFFICE_ROLES = ("BILLING_ENGINEER", "ADMIN", "DIRECTOR")
MASTER_EDITOR_ROLES = ("ADMIN", "DIRECTOR")


@dataclass(frozen=True)
class Actor:
    user_id: UUID
    full_name: str
    role: str
    approval_limit_inr: Decimal
    phone: str
    entity_or_division_id: str
    project_ids: Tuple[str, ...]

    def is_member(self, project_id: str) -> bool:
        return project_id in self.project_ids

    def require_member(self, project_id: str) -> None:
        if not self.is_member(project_id):
            raise ApprovalNotAuthorizedError(f"you are not assigned to project {project_id}")

    def require_role(self, roles, what: str = "this action") -> None:
        if self.role not in roles:
            raise ApprovalNotAuthorizedError(f"role {self.role} may not perform {what}")


def load_actor(conn, user_id: UUID) -> Actor:
    """An active user, or ApprovalNotAuthorizedError (an unknown or deactivated user has no authority)."""
    user = fetch_one(conn, """SELECT user_id, full_name, role, approval_limit_inr, whatsapp_phone_e164,
                              entity_or_division_id FROM public.user_roles WHERE user_id = %s AND is_active""",
                     (user_id,))
    if user is None:
        raise ApprovalNotAuthorizedError("unknown or inactive user")
    projects = fetch_all(conn, """
        SELECT project_id FROM public.user_project_assignments WHERE user_id = %(u)s
        UNION
        SELECT project_id FROM public.projects
        WHERE %(r)s = 'DIRECTOR' AND entity_or_division_id = %(e)s
        ORDER BY project_id""", {"u": user_id, "r": user["role"], "e": user["entity_or_division_id"]})
    return Actor(user["user_id"], user["full_name"], user["role"], user["approval_limit_inr"],
                 user["whatsapp_phone_e164"], user["entity_or_division_id"],
                 tuple(p["project_id"] for p in projects))
