# **Project Intent Charter: Construction Operations & Back-Office Automation**

## **1\. Purpose & Strategic Vision**

This project establishes a unified operational and financial execution engine designed to eliminate manual back-office bottlenecks, reduce material and billing leakage, and prepare the company to scale beyond its current footprint. Today, the firm operates as a family partnership executing three active projects (₹2–3 Cr contract size each, \~₹40 lakhs/month execution pace, ₹3 Cr annual turnover, and a ₹5 Cr single-tender bidding ceiling) across government/municipal clients (GHMC Class 4, Andhra Endowments Department, Electricity Board) and high-margin (\~15%) sustainability and unconventional buildings. While current workflows rely on physical measurement books, WhatsApp, Excel, Word, and AutoCAD, expanding into larger tenders and new business verticals requires an automated, auditable backbone that turns daily field activity into verified financial decisions without inflating administrative headcount.

## **2\. Core Design Philosophy: "Human Truth \+ Automated Pre-Fill & Reconciliation"**

Rather than replacing human judgment on site with unreliable computer guesses, this system enforces a strict boundary between **physical field truth**, **intelligent AI drafting**, and **deterministic financial math**:

> 1. **Physical Measurements Stay Human-Driven:** Site engineers and storekeepers continue to take physical tape measurements, inspect material deliveries, count morning daily-wage crews, and read machine dashboards. The system never guesses physical dimensions from photos; instead, it acts as an automated auditor and accountant that validates, converts, and reconciles every human entry the moment it is submitted.  
> 2. **Agents Accelerate Inputs & Unstructured Translation ("AI Drafts, Human Locks"):**  
   * *At Project Kickoff:* Intelligent workflows ingest tender BOQs, drawings, and past project records to auto-draft WBS task hierarchies, material consumption norms, and rate benchmarks—cutting setup time from days to minutes while requiring explicit human sign-off before any contractual rate or ceiling is locked.  
   * *During Daily Execution:* Multimodal parsing translates casual WhatsApp text messages, Delivery Challan photos, and meter images into structured database rows so site supervisors never have to fill out rigid forms.  
> 3. **Deterministic Code & Human Gates Protect Money:** All BOQ arithmetic, unit conversions, statutory tax deductions, Earned Value/Earned Schedule (EVM/ESM) metrics, and dynamic stock reorder triggers run in deterministic Python/SQL—never in an LLM. Stateful approval gates pause workflows automatically before any Purchase Order is issued, vendor invoice is cleared, or client Running Account (RA) bill is dispatched.

## **3\. System Scope: What We Build vs. What We Keep**

To avoid reinventing established engineering and statutory software, the architecture follows a **"keep proven compliance tools, build the custom reconciliation layer"** strategy:

* **What We Build (The Action & Reconciliation Engine):**  
  * **Unified Relational Schema:** A single source of truth covering project baselines, mid-project cutover balances, 7 daily WhatsApp-and-camera capture streams, and automated executive outputs.  
  * **7-Stream Field Capture & Ingestion:** Low-friction WhatsApp text and live camera capture for (1) Work Done & Measurements, (2) Material Inward & Consumption, (3) Labour & Subcontractor Attendance, (4) Plant & Machinery Logs, (5) Site Indents, (6) Hindrances & Scope Variations, and (7) QA/QC Checks.  
  * **Automated Commercial & Project Controls:** Digital Measurement Books (eMBs), RA bill abstracts, 3-way invoice matching (PO vs. Gate Challan vs. Vendor Invoice), dynamic ABC/EOQ/ROL stock alerts, subcontractor settlements, Extension of Time (EoT) dossiers, and live EVM/ESM health tracking.  
* **What We Keep Off-the-Shelf:**  
  * **Design & Drafting:** AutoCAD and standard CAD/BIM tools remain unchanged.  
  * **Statutory Accounting & GST Filing:** Accounting ledgers stay in Excel/Tally Prime, fed by clean, structured voucher exports from our system.  
  * **Client-Mandated Schedule Formats:** A single head-office license of MS Project or Primavera P6 is used only when a government or PMC contract legally mandates .mpp or .xer file submissions.

## **4\. Built for Both Current Operations and Future Scale**

Every module is engineered to work smoothly on existing sites on Day 1 while supporting corporate restructuring and larger contract sizes:

* **Multi-Entity & Vertical Flexibility:** Projects are tagged by entity/division and client category (GOVT\_PSU vs. PRIVATE\_COMMERCIAL), allowing the billing engine to apply statutory deductions (Income Tax TDS, GST TDS, 1% BOCW Labour Cess) on government RA bills while handling mobilization advances and milestone billing on private builds.  
* **Dual-Mode Workforce Tracking:** Supports WhatsApp supervisor headcount reporting and live group photos for today's daily-wage contract crews, with optional gate biometric integration ready for larger future sites.  
* **Bidding Capacity & Working-Capital Visibility:** Tracks live locked retention, active Bank Guarantees (BGs), Earnest Money Deposits (EMDs), Cash Credit/Overdraft (CC/OD) utilization, and remaining BG headroom so management knows exact bidding capacity before pursuing new tenders.  
* **Mid-Project Cutover Onboarding:** Dedicated opening-balance baselines (cutover\_date, executed quantities, billed amounts, actual cost spent, locked retention, site stock, and subcontractor advances) allow active ongoing projects to onboard mid-execution without distorting cumulative metrics.

## **5\. Phased Implementation Roadmap**

> 1. **Phase 0 — Schema Lock & Cutover Onboarding:** Finalize the PostgreSQL relational schema and validation rules, and load master BOQs, section directories, and cutover balances for active projects.  
> 2. **Phase 1 — High-Leakage Field Capture (Shadow Mode):** Deploy **Work Done & Measurements** and **Material Inward & Consumption** via WhatsApp text and live challan OCR on active sites alongside existing manual registers until extraction and confirmation accuracy exceeds 95%.  
> 3. **Phase 2 — Full 7-Stream & Back-Office Automation:** Activate attendance, machinery/diesel logs, site indents, hindrance/EoT logs, and QA/QC billing holds (HOLD\_BILLING on failed cube tests), connecting 3-way invoice matching, RA bill drafting, and live EVM/ESM dashboards.  
> 4. **Phase 3 — Intelligent Tender & Kickoff Pre-Fill:** Leverage structured historical data from completed projects to auto-generate draft WBS schedules, material norms, and competitive rate benchmarks for new bids.

## **6\. Target Outcomes & Success Criteria**

* **Faster Billing Cycles:** Cut measurement-to-RA-bill compilation lag from weeks to days with photo- and GPS-backed eMB audit trails.  
* **Material & Fuel Leakage Control:** Catch cement pilferage, steel cutting variance, and abnormal diesel burn the same day through automated theoretical-vs-actual variance checks.  
* **Protected Margins & Cash Flow:** Prevent duplicate or over-billed vendor payouts via 3-way matching, cap subcontractor payouts strictly to client-billable quantities, and maintain real-time visibility into gross margins, overdue receivables, and available BG headroom.  
* **Airtight Contractual Protection:** Automatically compile timestamped, weather- and GPS-verified hindrance records into Extension of Time (EoT) and Variation Order (VO) dossiers to defend against Liquidated Damages and recover extra-item costs.