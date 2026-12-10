This file is the master engineering rulebook for this repository. Before designing tables, writing code, or modifying business logic, always read and treat docs/PROJECT\_INTENT.md and docs/data\_inputs\_and\_outputs.md as the locked source-of-truth specifications.

## **Project Context & Locked Specifications**

* **System Purpose:** Build a post-site operational and financial execution engine that converts messy daily field inputs into verified Digital Measurement Books (eMBs), Running Account (RA) bill abstracts, 3-way vendor invoice matches, dynamic material reorder alerts, subcontractor payouts, Extension of Time (EoT) dossiers, and live EVM/ESM health dashboards.  
* **Operational Profile:** Engineered to support active ₹2–3 Cr sites (\~₹40L/month execution pace, across government/municipal clients and \~15% margin AND BEYOND private sustainability/unconventional builds) on Day 1 while scaling cleanly across multiple entities (entity\_or\_division\_id) and client categories (GOVT\_PSU and PRIVATE\_COMMERCIAL).  
* **Canonical Naming Rule:** Never invent or rename domain fields arbitrarily; use the exact variable names defined in docs/data\_inputs\_and\_outputs.md.

## **1\. Core Philosophy & Strict AI Boundaries**

All architecture and implementation decisions must enforce **"Human Truth \+ Automated Pre-Fill & Reconciliation"** and **"AI Drafts, Human Locks"**.

* **Physical Truth Stays Human-Driven:** Site staff physically measure dimensions, inspect deliveries, count morning crews, and read machine dashboards. Never use AI or computer vision to guess physical dimensions or volumes from site photos.  
* **Strict LLM Scope:** Restrict AI/LLMs strictly to unstructured-to-structured parsing (casual WhatsApp text messages, Delivery Challan OCR, hour-meter/odometer photos) and drafting (e.g., pre-fill drafts, clarification prompts).  
* **Zero LLM Arithmetic (Hard Rule):** NEVER allow an LLM to perform math, financial aggregation, unit conversion, tax deduction, or threshold checks. All calculations must be pure, deterministic Python/SQL functions using Decimal (never binary floating-point float) for money and quantities:  
  * **BOQ & Measurement Math:** Dimension products ($L\times B\times D$ or count), IS-1200 ADD / DEDUCT opening logic, section ceiling validation (section\_allocated\_qty\_ceiling), and cumulative eMB totals.  
  * **Unit Conversions & Inventory Ledger:** Normalization into base\_material\_unit via unit\_conversion\_factor, current\_site\_stock\_qty, theoretical vs. actual wastage\_variance\_qty / wastage\_variance\_pct, and fuel efficiency (fuel\_liters\_per\_hour / km\_per\_liter).  
  * **Statutory & Commercial Deductions:** Client RA Bill abstracts including retention\_deduction, advance\_adjustment, GST, Income Tax TDS (it\_tds\_deduction), GST TDS (gst\_tds\_deduction), and 1% BOCW Labour Cess (bocw\_cess\_deduction).  
  * **EVM & ESM Health Metrics:** Planned Value ($PV$), Earned Value ($EV$), Actual Cost ($AC$), $CV$, $SV$, $CPI$, $SPI$, $EAC$, $VAC$, Actual Time ($AT$), Earned Schedule ($ES$), $SV(t)$, $SPI(t)$, $IEAC(t)$, and projected\_delay\_days.  
  * **CPM Scheduling:** Deterministic DAG calculation of early\_start, early\_finish, late\_start, late\_finish, total\_float\_days, is\_critical\_path, and baseline\_s\_curve\_pv.  
  * **Dynamic ABC / EOQ / ROL Stock Control:** abc\_category, rolling\_avg\_daily\_consumption, actual\_vendor\_lead\_time\_days, dynamic\_safety\_stock\_qty, dynamic\_reorder\_level\_rol, dynamic\_economic\_order\_qty\_eoq, open\_po\_pending\_qty, expected\_stockout\_date, and order\_by\_date.

## **2\. Tech Stack & Scope Boundaries**

| Layer | Mandatory Standard | Strict Boundary / Constraint |
| :---- | :---- | :---- |
| **Database** | PostgreSQL hosted on Supabase (cloud, Mumbai ap-south-1), managed via Alembic migrations and Pydantic validation models. | Never apply ad-hoc schema changes directly in production; every DDL change must be a versioned Alembic migration. |
| **Core Backend (\~70%)** | Plain FastAPI \+ Pydantic. | Use for all single-step parsing endpoints, deterministic math engines, CRUD APIs, reporting, and dashboards. |
| **Stateful Orchestration (\~30%)** | LangGraph using interrupt() \+ PostgresSaver. | Use selectively ONLY for multi-day human approval gates and WhatsApp clarification loops. Enforce PostgreSQL idempotency keys on all webhook/graph entrypoints to handle concurrent or duplicate WhatsApp deliveries safely. |
| **Field Capture** | WhatsApp Business Cloud API using **text, live camera photos, and interactive buttons/lists ONLY**. | **DO NOT** build QR code plaque workflows or voice-note audio transcription pipelines. |
| **Production AI API** | Fast, low-cost multimodal models (e.g., Gemini Flash / Argon tiers) for live site parsing and OCR. | Keep production inference decoupled via API configuration, completely separate from the local coding environment. |

### **Explicitly Out of Scope (Do Not Build)**

* **No CAD/BIM Viewers:** Do not build AutoCAD .dwg or 3D BIM/IFC viewers; engineering teams keep AutoCAD/Revit as-is.  
* **No Double-Entry Accounting Ledgers:** Do not build a custom general ledger, balance sheet, or GST filing engine; output clean, structured accounting\_voucher\_export\_payload files for Excel and Tally Prime instead.  
* **No Client-Mandated Schedule Exporters:** Do not build native .mpp (MS Project) or .xer (Primavera P6) file exporters.

## **3\. Database Architecture & Three Translation Rules**

When translating docs/data\_inputs\_and\_outputs.md into PostgreSQL DDL, Alembic migrations, and Pydantic models, enforce these three non-negotiable structural rules:

> 1. **Mandatory project\_id Propagation:**  
   * Include project\_id as a mandatory foreign key across every project-scoped master, baseline, cutover, staging, and transactional table (Master BOQ, Custom Section Directory, WBS, Cutover Baselines, POs, and all 7 daily capture streams).  
> 2. **Split Ongoing-Site Cutover Baselines into Four Sub-Tables by Granularity:**  
   * Never store all cutover fields in one flat table; split them by their natural primary keys so cumulative aggregations never double-count:  
     * **Project Level** (project\_id): cutover\_date, opening\_billed\_amount, opening\_actual\_cost\_spent, opening\_locked\_retention, opening\_client\_advance\_balance.  
     * **Section \+ BOQ Level** (project\_id, section\_id, boq\_item\_code): opening\_executed\_qty.  
     * **Material Level** (project\_id, material\_code): opening\_stock\_qty.  
     * **Subcontractor Level** (project\_id, subcontractor\_id): opening\_subcontractor\_advance.  
> 3. **Normalize Material Units Before Ledger Updates:**  
   * In the deterministic Python ingestion layer, convert every inward receipt (qty\_received or weighbridge\_net\_weight) and every daily site issue (qty\_issued\_or\_consumed) into the material's base\_material\_unit (BAGS, KG, TON, CUM, LITERS) via unit\_conversion\_factor **before** updating current\_site\_stock\_qty or computing wastage\_variance\_pct.

### **Additional Schema Integrity Rules from Spec**

* **Multi-Category Vendor Invoices:** Support invoice\_category (MATERIAL, RENTAL, SUBCONTRACTOR, SERVICE) with nullable po\_number, challan\_no, asset\_id, and subcontractor\_id so rental and subcontractor GST bills reconcile without false missing-challan flags.  
* **Dual-Mode Fleet & Workforce:** Support both HOURS and KM via meter\_unit (standard\_fuel\_liters\_per\_hour / standard\_km\_per\_liter) and rental\_billing\_basis (HOURLY / DAILY / MONTHLY); separate morning\_muster\_headcount from wbs\_allocated\_headcount (keeping gate\_biometric\_headcount optional) and maintain a trade-level standard\_daily\_wage\_rate card.

## **4\. Phased Rollout & Future-Proof Schema Hooks**

* **Phase 1 Priority (Build First):**  
  * Core master tables (Entity/Credit limits, Project & Contract Master, Master BOQ, Custom Section Directory, Baseline WBS, Material Norms, Vendors/POs, User Roles) and the four Cutover Baseline sub-tables.  
  * **Stream \#1:** Work Done & Measurements (PENDING staging $\rightarrow$ eMB).  
  * **Stream \#2:** Material Inward & Consumption (Gate Challan OCR, unit normalization, stock ledger, and wastage check).  
* **QA/QC Deferral Hook (Include Now, Build Tables in Phase 2):**  
  * Defer the full QA/QC quality testing tables (Stream \#7 & ITP Quality Baselines) to Phase 2\.  
  * **Mandatory Phase 1 Columns:** Include two placeholder columns on the Phase 1 Work Done / eMB table right now so zero schema redesign is required later:  
    * pour\_batch\_id (nullable VARCHAR / UUID)  
    * billing\_hold\_status (VARCHAR, NOT NULL, default 'READY', constrained to 'READY' \| 'HOLD\_BILLING')  
* **Rate Analysis Future Hook (Include Now):**  
  * Include an optional nullable rate\_analysis\_recipe\_id foreign-key column on both master\_boq and material\_norms in Phase 1 so the future Rate Analysis $\rightarrow$ Priced BOQ module plugs in cleanly with zero database redesign.

## **5\. Four Locked Workflow Rules**

> 1. **Fuzzy Section-Name Matching (section\_name):**  
   * Because site staff type self-named sections in WhatsApp text (e.g., BLOCK-A-FL1-SLAB), match parsed text against the project's locked Custom Section Directory.  
   * **Confidence \$\\ge 85\\%\$:** Auto-map to the official section\_name and display it clearly on the 1-tap \[Confirm\] / \[Edit\] WhatsApp summary card.  
   * **Confidence \$\< 85\\%\$ or Ambiguous:** Do not guess; send a **WhatsApp Interactive List** containing valid project sections so the supervisor selects the exact section in one tap.  
> 2. **Cutover Anchor Rule (cutover\_date):**  
   * Treat all four cutover baseline sub-tables as immutable, read-only Day-0 anchors.  
   * Cumulative outputs (cumulative\_qty, cumulative\_billed\_amount, $EV$, $AC$, locked\_retention\_balance, current\_site\_stock\_qty) must add post-cutover activity on top of these opening anchors, while **current-period RA bill abstracts must never double-count opening quantities**.  
> 3. **Approval Threshold Matrix (approval\_limit\_inr):**  
   * Enforce strict tiered authority via user\_roles.approval\_limit\_inr:  
     * **Site Engineer:** 1-tap confirms their own daily field entries (Work Done, Material Issue, Meter logs).  
     * **Billing Engineer / Admin:** Approves daily eMB batches, resolves 3-way invoice mismatches (QTY\_MISMATCH / RATE\_MISMATCH), and approves routine Purchase Orders up to their configured ₹ cap.  
     * **Director:** Approves high-value Purchase Orders exceeding the admin ₹ cap, Variation Order (VO) rates, NCR billing-hold overrides, and final RA Bill abstracts before client submission.  
> 4. **Phase 2 Pour & Cube-Test Lock:**  
   * When implementing Phase 2 QA/QC, every confirmed structural concrete entry (RCC-\*) must auto-generate a pour\_batch\_id and schedule automated **Day 7 and Day 28 WhatsApp reminders** for lab slip photo uploads.  
   * If compressive\_strength\_mpa \< target\_characteristic\_strength\_mpa, deterministically flip billing\_hold\_status \= 'HOLD\_BILLING' on the linked eMB rows and exclude them from RA bill abstracts until an authorized Director logs an NCR closure sign-off.

## **6\. Five Non-Negotiable Security Locks**

Every PR, migration, and endpoint must enforce all five locks without exception:

> 1. **Supabase Row Level Security (RLS) Everywhere:** Enable RLS on every single database table in every migration. **NEVER** write permissive USING (true) or WITH CHECK (true) policies. Scope all policies explicitly by authenticated role and assigned project\_id.  
> 2. **Strict Secrets Hygiene:** Store all credentials (DATABASE\_URL, Supabase secret/service-role key, Meta App Secret, WhatsApp System User token, Gemini API key) exclusively in .env. Verify .gitignore excludes .env, .env.\*, local test media/photos, \_\_pycache\_\_/, .pytest\_cache/, and build caches before committing anything.  
> 3. **Webhook Authenticity & Sender Allow-Listing:** Verify Meta's X-Hub-Signature-256 HMAC-SHA256 header against the raw request body on every incoming WhatsApp webhook request (reject invalid/missing signatures with 401/403), and allow-list only active phone numbers registered in the User Roles table.  
> 4. **Private Media Storage:** Store all site proof photos, Delivery Challan images, hour-meter photos, and lab test slips in **private** Supabase Storage buckets. Never create public buckets; serve images strictly through short-lived signed URLs.  
> 5. **Staging-Only Field Permissions:** Restrict field staff (Site Engineers, Storekeepers, Operators, Supervisors) to INSERT into PENDING staging tables only. Field roles must never directly INSERT, UPDATE, or DELETE locked master baselines, eMB ledgers, stock ledgers, POs, or RA bill tables.

## **7\. Build Sequence, Git Discipline & Testing Standards**

### **Git Checkpoint Discipline**

* Initialize Git immediately at project setup and commit a clean, descriptive checkpoint after every working feature or vertical slice. Never batch unrelated schema, math, and webhook changes into a single unverified commit.

### **Vertical Slice Build Order (Build Strictly One Slice at a Time)**

> 1. **Slice 1 — Schema \+ Synthetic Seed ("Project Sandbox-1"):** Create Alembic migrations for Phase 1 core masters, 4 cutover sub-tables, Stream \#1 & \#2 staging/ledger tables (with RLS, pour\_batch\_id, billing\_hold\_status, and rate\_analysis\_recipe\_id hooks), Pydantic schemas, and generate\_fake\_project.py (a self-consistent ₹3.5 Cr sustainable commercial building fixture \+ an ongoing cutover fixture).  
> 2. **Slice 2 — Deterministic Math Engine \+ pytest Parity:** Implement pure Python calculation modules (BOQ ADD/DEDUCT, unit conversion, wastage variance, RA bill tax/retention deductions, EVM/ESM, CPM, dynamic ABC/EOQ/ROL) and verify 100% pass rate against exact Excel reference values.  
> 3. **Slice 3 — WhatsApp Webhook for Streams \#1 & \#2:** Build the signed, allow-listed, idempotent FastAPI webhook, multimodal Gemini parsing layer, fuzzy section matcher (\>= 85% vs Interactive List), private Storage upload, and 1-tap \[Confirm\] / \[Edit\] flow.  
> 4. **Slice 4 — Streams \#3–\#7, LangGraph Gates & Dashboard:** Expand to Attendance, Machinery/Diesel, Indents, Hindrances/VOs, and Phase 2 QA/QC cube locks; wire LangGraph interrupt() \+ PostgresSaver approval workflows, accounting\_voucher\_export\_payload exports, EoT dossiers, and the executive dashboard.

### **Mandatory Verification & Adversarial Test Gate**

* **100% pytest Parity Rule:** Never mark any calculation, rule, or feature complete until pytest unit tests asserting **exact rupee (Decimal('0.01')) and quantity decimal parity** pass 100%.  
* **Required Adversarial Edge-Case Tests:** Every relevant slice must include automated tests proving the system blocks or handles:  
  1. Section BOQ ceiling breach (section\_allocated\_qty\_ceiling).  
  2. Duplicate gate challan replay (challan\_no uniqueness).  
  3. Rolled-back machinery meter reading (end\_meter\_reading \< start\_meter\_reading).  
  4. Failed cube test billing lock (billing\_hold\_status \= 'HOLD\_BILLING' excluded from RA bill).  
  5. In-transit stock alert suppression (current\_site\_stock\_qty \+ open\_po\_pending\_qty preventing duplicate ROL spam).  
  6. 3-way invoice mismatch (QTY\_MISMATCH / RATE\_MISMATCH) pausing approval.  
  7. Non-material vendor invoice (invoice\_category \= 'RENTAL' / 'SUBCONTRACTOR') routing without false missing-challan failure.  
  8. Double-tap concurrent WhatsApp webhook replay blocked by PostgreSQL idempotency keys.  
  9. Mixed Hinglish and misspelled section names routing accurately through fuzzy matching and 1-tap confirmation.  
  10. Server crash and restart during an active LangGraph interrupt() resuming cleanly via PostgresSaver without duplicate writes.

## **8\. Session Operating Protocol for Claude Code**

* **Spec-First Check:** Before modifying any database table, Pydantic schema, or formula, cross-check exact field names and relationships in docs/data\_inputs\_and\_outputs.md and architectural constraints in docs/PROJECT\_INTENT.md.  
* **No Silent Deviations:** If an edge case appears to require a new column, changed enum, or relaxed constraint, stop and propose the change explicitly before altering the schema.  
* **Verify Before Claiming Done:** Run alembic upgrade head (when schema changes) and pytest \-v after every implementation step, and report exact test counts and pass/fail status before committing a checkpoint.