"""Import a Bar Bending Schedule or Survey cross-section CSV (all rows or none).

Usage: python scripts/import_engineering.py {bbs|survey} PROJECT_ID FILE.csv --user-id UUID
The user must be an office role allowed to write the project masters (Billing Engineer / Admin / Director).
"""
import argparse
import sys
from pathlib import Path
from uuid import UUID

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from app.db import connect  # noqa: E402
from app.services.engineering_import import import_bbs, import_survey  # noqa: E402


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("kind", choices=("bbs", "survey"))
    parser.add_argument("project_id")
    parser.add_argument("csv_file", type=Path)
    parser.add_argument("--user-id", type=UUID, required=True)
    args = parser.parse_args(argv)
    text = args.csv_file.read_text(encoding="utf-8-sig")
    with connect() as conn:
        imported = (import_bbs if args.kind == "bbs" else import_survey)(conn, args.user_id, args.project_id, text)
    print(f"imported {len(imported)} {args.kind} row(s) into {args.project_id}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
