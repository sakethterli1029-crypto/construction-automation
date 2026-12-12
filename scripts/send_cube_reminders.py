"""Send the Day 7 / Day 28 cube-test lab-slip reminders that are due (run daily from cron / a scheduler).

Idempotent: a reminder is marked SENT before it is delivered, so running this twice never double-sends.
Usage: python scripts/send_cube_reminders.py [--today YYYY-MM-DD]
"""
import argparse
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.config import get_settings  # noqa: E402
from app.db import connect  # noqa: E402
from app.engine.decimal_utils import IST  # noqa: E402
from app.integrations.whatsapp_client import HttpWhatsAppClient  # noqa: E402
from app.services.qaqc_lock import send_due_cube_reminders  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--today", type=date.fromisoformat, default=datetime.now(IST).date())
    args = parser.parse_args(argv)
    s = get_settings()
    whatsapp = HttpWhatsAppClient(s.whatsapp_system_user_token, s.whatsapp_phone_number_id,
                                  s.whatsapp_graph_api_version)
    with connect() as conn:
        sent = send_due_cube_reminders(conn, whatsapp, args.today)
    print(f"sent {sent} cube-test reminder(s) due on or before {args.today}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
