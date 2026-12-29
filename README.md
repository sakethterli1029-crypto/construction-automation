# Construction Operations Engine
### Closing the field-to-office execution lag with a neuro-symbolic, human-gated architecture

> **▶ Watch 45-Second System Walkthrough: [https://drive.google.com/file/d/1Gy64Cmga4w-FfYFiwsVCFEvq_JEqmvql/view?usp=drive_link](https://drive.google.com/file/d/1Gy64Cmga4w-FfYFiwsVCFEvq_JEqmvql/view?usp=drive_link)**

*i-Construction 2.0 / ConTech R&D reference implementation · 品質管理 (hinshitsu kanri) by construction, not by inspection*

---

## The problem

On a typical site, a measurement, a delivery or a concrete test result reaches the cost and billing system **3–7 days or more** after it happened: it travels by message, notebook and spreadsheet before anyone can verify it. By then a quantity cannot be re-measured, a failed cube has already been billed against, and a stock-out has already stopped a crew.

This system removes that lag. Site staff keep measuring, inspecting and counting with their own hands and eyes. The moment they send a message or photo, the system turns it into a typed record, validates it with deterministic rules, and puts it in front of the person with the authority to lock it.

## Design principle: **AI Drafts, Human Locks**

The architecture is neuro-symbolic, with a hard boundary between the two halves:

| | Probabilistic AI perception | Deterministic execution |
|---|---|---|
| **Does** | Reads unstructured text and photos into typed JSON with per-field confidence scores; drafts clarification prompts | All arithmetic, rule checks, schedule control, matching and interlocks |
| **Never does** | Arithmetic, unit conversion, tax, thresholds, or estimating physical dimensions from images | Interpret free text |
| **Implementation** | Gemini Flash-class multimodal model behind an API boundary | Python `decimal.Decimal` and PostgreSQL |

Why this resists hallucination by construction rather than by prompt: a number the model returns must be traceable to a number in the sender's own message (a provenance guard rejects anything else, see `app/parsing/guards.py`); physical quantities are always typed by a human; and the model's output never reaches a ledger without a human confirmation tap and an authorised approval.

## What it does

- **Multilingual unstructured field-message & photo ingestion** across 7 unified streams: measurements, material, labour, machinery, indents, hindrances, QA/QC. Site-typed section names are fuzzy-matched to the project's locked section directory (auto-map at ≥ 85 % confidence, otherwise a one-tap interactive list).
- **Configurable BOQ measurement & deduction rule engine**: dimension products, ADD / DEDUCT opening logic, per-section quantity ceilings, cumulative totals.
- **Digital BOQ / progress measurement ledger** with photo- and GPS-backed provenance, feeding progress bill abstracts without double-counting opening (cutover) quantities.
- **Concrete-cube `HOLD_BILLING` interlock**: every structural pour gets a batch id and scheduled day-7 / day-28 reminders; a failed final-age cube flips the linked ledger rows to `HOLD_BILLING`, excludes them from billing, and opens a non-conformance gate that only a Director can close.
- **3-way PO – challan – invoice matching** with category-aware routing (material, rental, subcontractor, service) so non-material invoices do not trigger false missing-delivery flags.
- **Schedule and cost control**: CPM, Earned Value and Earned Schedule (`SPI(t)`, `IEAC(t)`, projected delay), dynamic ABC / EOQ / reorder-level stock control with in-transit suppression.
- **Automated statutory tax & invoice compliance circuit breakers**: deterministic deadline and deduction rules that alert or block before a penalty is incurred (the current rule set encodes one jurisdiction's statutory windows as code constants; making them per-jurisdiction configuration is future work).
- **Role-based multi-tier financial escalation thresholds**: each user carries a configured approval limit; anything above it is refused and escalated to a Director.
- **ERP-agnostic accounting & ledger exports (CSV / JSON / PDF)** plus an Extension-of-Time evidence dossier.

## Architecture

```mermaid
flowchart TB
  subgraph ING["Ingestion layer: human truth enters here"]
    direction LR
    S1["1 Measurements"] ~~~ S2["2 Material"] ~~~ S3["3 Labour"] ~~~ S4["4 Machinery"]
    S5["5 Indents"] ~~~ S6["6 Hindrances"] ~~~ S7["7 QA/QC"]
    BIM["(Planned extension) BIM / 3D point-cloud<br/>reality-capture input adapter<br/>progress and take-off variances"]
  end

  subgraph AI["Probabilistic AI perception (no arithmetic, no physical guesses)"]
    G["Gemini Flash: typed JSON<br/>+ per-field confidence scores"]
    PG["Provenance guard + fuzzy section match<br/>below 85% confidence → 1-tap list"]
  end

  subgraph DET["Deterministic execution (decimal.Decimal, SQL)"]
    direction LR
    R1["BOQ rule checks<br/>ADD/DEDUCT, section ceilings"]
    R2["CPM / Earned Schedule<br/>SPI(t), IEAC(t)"]
    R3["3-way PO-Challan-Invoice match"]
    R4["Cube-test HOLD_BILLING interlock"]
  end

  subgraph GOV["Stateful governance and persistence"]
    LG["LangGraph interrupt() + PostgresSaver<br/>crash-resilient approval gates<br/>role-based escalation"]
    DB[("PostgreSQL audit ledger<br/>Row-Level Security on every table<br/>idempotency keys")]
  end

  OUT["ERP-agnostic exports (CSV / JSON / PDF)<br/>progress bills, EoT dossier, dashboards"]

  ING -->|"text + camera photos"| G --> PG -->|"PENDING draft"| H{{"Human confirm"}}
  H -->|"CONFIRMED"| DET
  BIM -.->|"variance feed (planned)"| DET
  DET --> LG --> DB --> OUT
  R4 -. "billing hold" .-> LG
```

**Boundary rule:** nothing to the right of the "Human confirm" diamond is produced by a model. The BIM / point-cloud adapter is a **planned extension**, not implemented: it is designed to enter at the deterministic side as a measured-variance source, never as an AI-estimated quantity.

## Repository map

| Path | Role |
|---|---|
| `app/engine/` | Pure deterministic modules: measurement, billing, inventory, EVM/ESM, CPM, stock control, QA/QC, invoice matching, approvals, vouchers |
| `app/parsing/`, `app/integrations/` | The only AI-facing code: schemas, prompts, guards, Gemini client |
| `app/matching/` | Fuzzy section matcher (≥ 85 % auto-map rule) |
| `app/services/` | Per-stream capture flows, promotion from staging to ledger, RA bill, settlement, exports |
| `app/workflows/` | LangGraph approval gates (`interrupt()` + `PostgresSaver`) |
| `app/webhook/` | Signed, sender-allow-listed, idempotent message intake |
| `app/api/`, `app/static/` | REST API and the dashboard (strict CSP, no inline script/style) |
| `db/migrations/` | Versioned Alembic migrations; RLS enabled on every table |
| `scripts/generate_fake_project.py` | Self-consistent synthetic projects (a new-build and a mid-execution cutover site) |
| `tests/` | 15 test modules, run against a live PostgreSQL |
| `showcase/` | Demo seed and the Playwright script that records the walkthrough |
| `docs/` | Charter, field-level data specification, plain-language user manual |

## Empirical validation

The suite runs against a **live PostgreSQL** database (a separate, disposable one; the test runner refuses to touch the working database): **734 automated tests passing** (full suite, run on the final commit). It covers:

- **Exact `Decimal('0.01')` parity** for every money and quantity calculation, asserted against hand-computed reference values.
- **LangGraph crash recovery**: a server restart during an active `interrupt()` resumes from `PostgresSaver` without duplicate writes.
- **Row-Level Security isolation**: field roles can insert only into pending staging tables; they cannot touch baselines, ledgers or bills; cross-project access is refused at the database.
- **End-to-end reconciliation**: ledger rows to bill lines, including held rows and work not yet in the ledger.
- **Adversarial cases**: section ceiling breach, duplicate delivery-challan replay, rolled-back machinery meter, failed-cube billing lock, in-transit alert suppression, 3-way mismatch pausing approval, non-material invoice routing, concurrent webhook replay, misspelled and mixed-language section names.

Run it yourself:

```bash
cp .env.example .env            # fill in; set TEST_DATABASE_URL to a disposable database
pip install -r requirements.txt
alembic upgrade head
pytest -v
```

## Security and privacy posture

- Row-Level Security enabled on every table, scoped by role and project; no permissive `USING (true)` policies.
- All secrets live in `.env` only (git-ignored). Webhooks require a valid HMAC-SHA256 signature and an allow-listed sender.
- Site photos live in **private** storage and are served only through short-lived signed URLs.
- Idempotency keys on every webhook and approval decision. Day-0 cutover baselines are protected from change by database triggers.

## Reproducing the walkthrough

```bash
pip install -r showcase/requirements-showcase.txt && python -m playwright install chromium
python showcase/seed_demo.py      # resets TEST_DATABASE_URL only
python showcase/record_demo.py    # writes showcase/out/demo_45s.mp4
```

The recording drives the real dashboard against the synthetic sandbox project. Authentication, outbound messaging and storage are stubbed so nothing leaves the machine.

## Scope and honest limits

- Built and tested locally against PostgreSQL with 734 passing tests (0 failed, 0 errors); pending field deployment on a live construction site.
- The BIM / point-cloud adapter is planned, not built. CAD/BIM authoring and viewing stay in their own tools.
- The decision ledger is append-oriented and keyed by idempotency keys, and the day-0 baselines are trigger-immutable; the decision tables themselves are not yet trigger-protected against privileged updates.
- Field-level confidence scores are display-only and are never used in a calculation.
- The cube-test confidence scores shown in the 45-second demo are seeded sample data, not live model confidence output.

## Documentation

[`docs/PROJECT_INTENT.md`](docs/PROJECT_INTENT.md) · [`docs/data_inputs_and_outputs.md`](docs/data_inputs_and_outputs.md) · [`docs/USER_MANUAL.md`](docs/USER_MANUAL.md)
