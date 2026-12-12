"""SQL builders for Row Level Security policies and table privileges.

CLAUDE.md Security Lock #1: RLS on every table; policies are scoped explicitly
by authenticated role and project_id (or entity); never USING (true) /
WITH CHECK (true); nothing is ever granted to `anon` or PUBLIC.
CLAUDE.md Security Lock #5: field roles may only INSERT PENDING staging rows.

APPEND-ONLY CONTRACT: published migrations call these builders, so never change
what an existing builder emits. Add a new builder instead.

Note: avoid '%' and ':word' sequences in SQL emitted here (SQLAlchemy text()
would treat them as format / bind markers).
"""
from typing import Iterable, List, Optional, Sequence

FIELD_ROLES = ("SITE_ENGINEER", "STOREKEEPER", "SUPERVISOR", "OPERATOR")
OFFICE_ROLES = ("BILLING_ENGINEER", "ADMIN", "DIRECTOR")
MASTER_EDITOR_ROLES = ("ADMIN", "DIRECTOR")
LEDGER_WRITER_ROLES = ("BILLING_ENGINEER", "ADMIN", "DIRECTOR")

CURRENT_UID = "(SELECT auth.uid())"
MEMBER = "private.is_project_member(project_id)"
SAME_ENTITY = "entity_or_division_id = (SELECT private.user_entity_id())"


def has_role(roles: Sequence[str]) -> str:
    arr = ", ".join(f"'{r}'" for r in roles)
    return f"(SELECT private.has_role(ARRAY[{arr}]::text[]))"


def _assert_not_permissive(expr: Optional[str]) -> None:
    if expr is not None and expr.replace("(", "").replace(")", "").strip().lower() == "true":
        raise ValueError("Permissive TRUE policies are forbidden (CLAUDE.md Security Lock #1)")


def lock_down(table: str, verbs: Iterable[str]) -> List[str]:
    """Enable RLS, revoke everything from PUBLIC/anon/authenticated, then grant
    only the listed verbs to `authenticated` (policies narrow them further).
    The backend's service_role (BYPASSRLS on Supabase) gets full DML."""
    verbs = tuple(verbs)
    stmts = [
        f"ALTER TABLE public.{table} ENABLE ROW LEVEL SECURITY",
        f"REVOKE ALL ON public.{table} FROM PUBLIC, anon, authenticated",
    ]
    if verbs:
        stmts.append(f"GRANT {', '.join(verbs)} ON public.{table} TO authenticated")
    stmts.append(f"GRANT SELECT, INSERT, UPDATE, DELETE ON public.{table} TO service_role")
    return stmts


def policy(table: str, action: str, cmd: str, using: Optional[str] = None,
           check: Optional[str] = None) -> str:
    _assert_not_permissive(using)
    _assert_not_permissive(check)
    if using is None and check is None:
        raise ValueError("A policy needs USING and/or WITH CHECK")
    sql = f"CREATE POLICY {table}_{action} ON public.{table} AS PERMISSIVE FOR {cmd} TO authenticated"
    if using is not None:
        sql += f" USING ({using})"
    if check is not None:
        sql += f" WITH CHECK ({check})"
    return sql


def project_master_rls(table: str) -> List[str]:
    """Locked project masters: members read; only ADMIN/DIRECTOR members write."""
    editor = f"{has_role(MASTER_EDITOR_ROLES)} AND {MEMBER}"
    return lock_down(table, ("SELECT", "INSERT", "UPDATE")) + [
        policy(table, "select_member", "SELECT", using=MEMBER),
        policy(table, "insert_master_editor", "INSERT", check=editor),
        policy(table, "update_master_editor", "UPDATE", using=editor, check=editor),
    ]


def procurement_rls(table: str) -> List[str]:
    """POs: members read; office roles (Billing Engineer/Admin/Director) write.
    Rupee approval-limit gating is enforced by the Slice 4 approval workflow."""
    office = f"{has_role(OFFICE_ROLES)} AND {MEMBER}"
    return lock_down(table, ("SELECT", "INSERT", "UPDATE")) + [
        policy(table, "select_member", "SELECT", using=MEMBER),
        policy(table, "insert_office", "INSERT", check=office),
        policy(table, "update_office", "UPDATE", using=office, check=office),
    ]


def cutover_rls(table: str) -> List[str]:
    """Immutable Day-0 anchors: members read; ADMIN/DIRECTOR insert once;
    no UPDATE/DELETE privilege at all (triggers block the owner too)."""
    editor = f"{has_role(MASTER_EDITOR_ROLES)} AND {MEMBER}"
    return lock_down(table, ("SELECT", "INSERT")) + [
        policy(table, "select_member", "SELECT", using=MEMBER),
        policy(table, "insert_master_editor", "INSERT", check=editor),
    ]


def staging_rls(table: str) -> List[str]:
    """PENDING staging: any active project member may INSERT their own PENDING
    row; only office roles may UPDATE (confirm/reject/resolve)."""
    insert_check = (
        f"{MEMBER} AND submitted_by_user_id = {CURRENT_UID} "
        f"AND entry_confirmation_status = 'PENDING'"
    )
    office = f"{has_role(OFFICE_ROLES)} AND {MEMBER}"
    return lock_down(table, ("SELECT", "INSERT", "UPDATE")) + [
        policy(table, "select_member", "SELECT", using=MEMBER),
        policy(table, "insert_own_pending", "INSERT", check=insert_check),
        policy(table, "update_office", "UPDATE", using=office, check=office),
    ]


def ledger_rls(table: str) -> List[str]:
    """Locked ledgers (eMB, receipts, issues): members read; only Billing
    Engineer/Admin/Director write. Field roles can never write here."""
    writer = f"{has_role(LEDGER_WRITER_ROLES)} AND {MEMBER}"
    return lock_down(table, ("SELECT", "INSERT", "UPDATE")) + [
        policy(table, "select_member", "SELECT", using=MEMBER),
        policy(table, "insert_ledger_writer", "INSERT", check=writer),
        policy(table, "update_ledger_writer", "UPDATE", using=writer, check=writer),
    ]


def entity_rls(table: str, writer_roles: Sequence[str]) -> List[str]:
    """Entity-scoped masters (no project_id): same-entity users read; listed
    roles of the same entity write."""
    writer = f"{has_role(writer_roles)} AND {SAME_ENTITY}"
    return lock_down(table, ("SELECT", "INSERT", "UPDATE")) + [
        policy(table, "select_same_entity", "SELECT", using=SAME_ENTITY),
        policy(table, "insert_entity_writer", "INSERT", check=writer),
        policy(table, "update_entity_writer", "UPDATE", using=writer, check=writer),
    ]


def run(op, statements: Iterable[str]) -> None:
    for stmt in statements:
        op.execute(stmt)


def system_log_rls(table: str) -> List[str]:
    """Backend-written system logs (webhook events): authenticated users may only
    read their own rows, or (office roles) rows of their projects. No INSERT /
    UPDATE / DELETE grant at all: only the service_role writes."""
    office = f"{has_role(OFFICE_ROLES)} AND project_id IS NOT NULL AND {MEMBER}"
    return lock_down(table, ("SELECT",)) + [
        policy(table, "select_sender_or_office", "SELECT",
               using=f"sender_user_id = {CURRENT_UID} OR ({office})"),
    ]


def director_gated_ledger_rls(table: str, insert_guard: str) -> List[str]:
    """Ledgers whose sign-off column is Director-only (VO signed rate, NCR closure).

    Members read; Billing Engineer/Admin/Director INSERT rows that satisfy
    `insert_guard` (i.e. rows that are NOT yet signed off); only a DIRECTOR
    member may UPDATE, which is the only way a sign-off can be recorded."""
    writer = f"{has_role(LEDGER_WRITER_ROLES)} AND {MEMBER} AND {insert_guard}"
    director = f"{has_role(('DIRECTOR',))} AND {MEMBER}"
    return lock_down(table, ("SELECT", "INSERT", "UPDATE")) + [
        policy(table, "select_member", "SELECT", using=MEMBER),
        policy(table, "insert_unsigned_writer", "INSERT", check=writer),
        policy(table, "update_director", "UPDATE", using=director, check=director),
    ]



def approval_queue_rls(table: str) -> List[str]:
    """Approval inbox / decision log (Slice 4B). Office-role project members may READ; there is no
    INSERT/UPDATE/DELETE grant at all, so only the backend's service connection writes. Every decision is
    authorised in Python (app.engine.approvals) and again by the domain triggers on the target table."""
    office = f"{has_role(OFFICE_ROLES)} AND {MEMBER}"
    return lock_down(table, ("SELECT",)) + [
        policy(table, "select_office_member", "SELECT", using=office),
    ]
