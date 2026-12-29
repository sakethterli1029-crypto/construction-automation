"""Standalone seed for the showcase recording. Targets TEST_DATABASE_URL only.

WARNING: this RESETS the test database (alembic downgrade base -> upgrade head -> sandbox seed), exactly like the
pytest session fixture does, then adds one WhatsApp cube-test message that failed its 28-day cube.

    python showcase/seed_demo.py
"""
import _testdb  # noqa: F401  (must be first: redirects DATABASE_URL to TEST_DATABASE_URL)

import json
from datetime import datetime
from decimal import Decimal
from uuid import uuid5, NAMESPACE_URL

import psycopg
from alembic import command
from alembic.config import Config
from psycopg.types.json import Jsonb

from _testdb import ROOT, TEST_DATABASE_URL
from app.db import insert_model
from app.engine.decimal_utils import IST
from app.models.stream7_qaqc import QaQcStaging
from app.parsing.schemas import ParsedMessage
from scripts.generate_fake_project import SBX2, USER_IDS, seed_database, uid

PROJECT = SBX2
SENDER = "SE-02"
SECTION_ID = "SEC-H-FF"
BOQ = "RCC-SLB-M25"
POUR_KEY = "w02"                       # the seeded 16.200 cum slab pour (RCC-SLB-M25, target 25 MPa)
MESSAGE_ID = "wamid.SHOWCASE.cube28.0001"
TEXT = "cube 28 day 18.0 comm hall ff slab rcc-slb-m25 lab slip attached"
STRENGTH, AGE = Decimal("18.0"), 28


def parsed_message() -> dict:
    """The typed JSON the parsing layer hands back for this message (validated against the real schema)."""
    return ParsedMessage.model_validate({
        "intent": "QA_QC",
        "qa_qc": {
            "section_name": "comm hall ff slab", "boq_item_code": BOQ,
            "cube_test_age_days": "28", "compressive_strength_mpa": "18.0",
            "field_confidences": [
                {"field": "section_name", "confidence": 0.93}, {"field": "boq_item_code", "confidence": 0.98},
                {"field": "cube_test_age_days", "confidence": 0.99}, {"field": "compressive_strength_mpa", "confidence": 0.97},
            ]}}).model_dump(mode="json")


def main() -> None:
    cfg = Config(str(ROOT / "alembic.ini"))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")
    now = datetime.now(IST)
    with psycopg.connect(TEST_DATABASE_URL, prepare_threshold=None) as conn:
        seed_database(conn)
        staging = QaQcStaging(
            staging_id=uuid5(NAMESPACE_URL, f"showcase:{MESSAGE_ID}"), project_id=PROJECT,
            submitted_by_user_id=USER_IDS[SENDER], section_name="comm hall ff slab", section_id=SECTION_ID,
            boq_item_code=BOQ, pour_batch_id=uid(f"pour:{PROJECT}:{POUR_KEY}"), cube_test_age_days=AGE,
            compressive_strength_mpa=STRENGTH, timestamp=now, entry_confirmation_status="CONFIRMED")
        insert_model(conn, staging)
        phone = conn.execute("SELECT whatsapp_phone_e164 FROM public.user_roles WHERE user_id = %s",
                             (USER_IDS[SENDER],)).fetchone()[0]
        conn.execute("""INSERT INTO public.whatsapp_webhook_events
            (message_id, sender_phone_e164, sender_user_id, project_id, message_type, raw_message, parsed_draft,
             processing_status, staging_table, staging_id, processed_at)
            VALUES (%s, %s, %s, %s, 'text', %s, %s, 'PROCESSED', 'qa_qc_staging', %s, now())""",
                     (MESSAGE_ID, phone, USER_IDS[SENDER], PROJECT, Jsonb({"type": "text", "text": {"body": TEXT}}),
                      Jsonb({"parsed": parsed_message(), "text": TEXT, "photo": None, "timestamp": now.isoformat()}),
                      staging.staging_id))
        conn.commit()
    print(f"seeded {PROJECT}: {SENDER} cube result {STRENGTH} MPa @ {AGE}d is CONFIRMED and awaiting office approval")


if __name__ == "__main__":
    main()
