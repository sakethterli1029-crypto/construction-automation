"""Create the Supabase Auth login for an existing office user so they can sign in to the dashboard.

The Auth user is created with the SAME id as user_roles.user_id (the API trusts the JWT `sub` as that id), through
the Supabase Admin API with the service-role key from .env. The password is typed at a hidden prompt; it is never
echoed, logged or stored by this script.

  python scripts/provision_dashboard_login.py --list
  python scripts/provision_dashboard_login.py --user-id <uuid> --email person@company.com
"""
import argparse
import getpass
import sys
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import get_settings  # noqa: E402
from app.db import connect, fetch_all, fetch_one  # noqa: E402

OFFICE = ("BILLING_ENGINEER", "ADMIN", "DIRECTOR")


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--list", action="store_true", help="show the office users that can be given a login")
    ap.add_argument("--user-id")
    ap.add_argument("--email")
    args = ap.parse_args()
    with connect() as conn:
        if args.list or not (args.user_id and args.email):
            for u in fetch_all(conn, "SELECT user_id, full_name, role FROM public.user_roles WHERE is_active AND role = ANY(%s) "
                                     "ORDER BY role, full_name", (list(OFFICE),)):
                print(f"{u['user_id']}  {u['role']:<17} {u['full_name']}")
            return 0
        user = fetch_one(conn, "SELECT full_name, role FROM public.user_roles WHERE user_id = %s AND is_active AND role = ANY(%s)",
                         (args.user_id, list(OFFICE)))
    if user is None:
        print("No active office user has that id.", file=sys.stderr)
        return 1
    s = get_settings()
    if not (s.supabase_url and s.supabase_service_role_key):
        print("SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY must be set in .env", file=sys.stderr)
        return 1
    password = getpass.getpass(f"Choose a password for {user['full_name']} (min 12 characters): ")
    if len(password) < 12 or password != getpass.getpass("Repeat the password: "):
        print("Password too short or the two entries differ.", file=sys.stderr)
        return 1
    resp = httpx.post(f"{s.supabase_url}/auth/v1/admin/users", timeout=30,
                      headers={"Authorization": f"Bearer {s.supabase_service_role_key}", "apikey": s.supabase_service_role_key},
                      json={"id": args.user_id, "email": args.email, "password": password, "email_confirm": True})
    if resp.status_code >= 400:
        print(f"Supabase refused the request (HTTP {resp.status_code}): {resp.json().get('msg') or resp.json().get('message')}", file=sys.stderr)
        return 1
    returned = resp.json().get("id")
    if returned != args.user_id:
        print("WARNING: Supabase ignored the requested id, so this login is NOT linked to user_roles. "
              "Delete that Auth user; linking would need an auth_user_id mapping column, which is a schema change to approve first.",
              file=sys.stderr)
        return 2
    print(f"Login created for {user['full_name']} ({user['role']}). They can now sign in at the dashboard.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
