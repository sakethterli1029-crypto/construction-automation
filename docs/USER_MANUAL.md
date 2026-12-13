# Construction Operations System: The Everyday Manual

**Who this is for:** everyone. You do not need to know software, accounting jargon or databases.
If a word is new, it is explained right where it first appears, and again in the glossary at the end (Part 12).

**How to read it:**
- Site staff (supervisors, storekeepers, machine operators): read Parts 1, 2 and 5 only.
- Office team (Billing Engineer, Admin): read Parts 1 to 9.
- Director / owner: read everything, then keep the one-page checklists (Part 9) on your desk.

---

## Part 1. What this system is (the one-minute version)

Think of it as a **very careful accountant who sits between your site and your office**.

- **People on site** do what they always did: measure the work with a tape, check the delivery at the gate,
  count the workers in the morning, read the machine meters. Then they send a **WhatsApp message or a photo**.
- **The system** reads that message, turns it into a neat entry, and shows it back with two buttons: **[Confirm]** and **[Edit]**.
  It then does all the sums (quantities, stock, wastage, taxes, bills) on its own, using fixed rules. Never guesses.
- **The office** opens the **dashboard** (a web page) each morning, sees what is waiting for approval, approves or rejects,
  and watches how the project is doing: money, stock, schedule.

### The three promises it keeps

1. **People measure. The computer never guesses a measurement.** It never estimates sizes from a photo.
2. **The computer drafts, a human locks.** Nothing becomes official (a measurement book entry, a purchase order, a bill)
   until a person with the right authority approves it.
3. **All maths is exact.** Every rupee and every quantity is calculated by fixed rules, not by AI. The same inputs always give the same answer,
   down to the paisa.

### What it does NOT do
- It does not replace AutoCAD, Revit, Tally, MS Project or Primavera. It feeds Tally with clean voucher files.
- It does not file GST returns or keep your full accounting books.
- It does not read voice notes. Use **text and live camera photos** only.

---

## Part 2. Who does what

| Role | What they do day to day | What they can approve |
|---|---|---|
| **Site Engineer / Supervisor** | Sends measurements, attendance, material issues, hindrances and cube results on WhatsApp. Taps **Confirm** on their own entries. | Their own daily entries only |
| **Storekeeper** | Sends gate deliveries (challan photo), material issued, indents (requests for material). | Their own entries only |
| **Machine Operator** | Sends hour-meter or odometer photo and diesel issued. | Their own entries only |
| **Billing Engineer** | Checks the daily batches, invoices, purchase orders; prepares RA bills. | Up to **their own rupee limit** |
| **Admin** | Same as Billing Engineer, plus can set up project masters (lists, rates, vendors). | Up to **their own rupee limit** (usually higher) |
| **Director (owner)** | Final say on big money and contract-level items. | **Everything**, and these are *only* the Director's: high-value POs above the Admin limit, Variation Order (extra work) rates, quality-failure overrides (NCR), and the **final RA bill before it goes to the client** |

**The rupee limit** is a number stored against each person ("approval limit"). If an item is worth more than your limit,
the system will not let you approve it and **automatically passes it to the Director**. You do not have to do anything.

> **Important:** a site worker's phone number must be on the system's list. A message from an unknown number is ignored, on purpose.

---

## Part 3. Setting up a NEW project (one time)

Do these steps **in this order**. Each has a "done when" so you know you can move on.
Steps marked **[Dev]** need the person who maintains the system (Part 11 tells you exactly what to hand over).

### Step 0. Get the paperwork ready
Collect: signed contract / work order, priced **BOQ** (Bill of Quantities, the list of every work item with quantity and rate),
drawings summary (which blocks / floors / areas), planned schedule, client payment terms, and the list of people who will use the system with their mobile numbers.

### Step 1. People and company details **[Dev]**
The system must know: your company or division, every person, their **role**, their **WhatsApp number**, their **approval limit**,
and which projects they belong to.
- *Done when:* each person can send a WhatsApp message and gets a reply, and each office person can sign in to the dashboard (Part 4).

### Step 2. Create the project (Director only)
Dashboard → **Data Entry & Uploads** → **Setup** → **Project (contract master)** form. Fill in:

| Field | Plain meaning |
|---|---|
| project_id | A short code you choose, e.g. `PRJ-HOSP-1`. Never change it later. |
| project_name, client_name | As on the contract |
| client_category | `GOVT_PSU` (government / municipal: taxes are deducted from bills) or `PRIVATE_COMMERCIAL` |
| contract_value | Total contract amount in rupees |
| start_date, planned_duration_days | When it starts, how many days it should take |
| budget_at_completion | Your own cost budget for the whole job |
| client_payment_credit_days | How many days the client takes to pay after certifying a bill |
| client_advance_recovery_pct | % of each bill taken back to repay a mobilisation advance |
| defect_liability_period_months | Months you stay responsible after completion |
| tds_pct, gst_tds_pct, bocw_cess_pct | Tax deducted by the client: income-tax TDS, GST TDS, and the 1% labour cess. Use 0 for a private job that does not deduct them. |

- *Done when:* the project appears in the **Project** drop-down at the top of the dashboard.

### Step 3. Upload the setup lists (Admin or Director)
Dashboard → **Data Entry & Uploads** → **Bulk upload**.
For each list: pick it in the drop-down → **Download template** → fill the template in Excel → save as CSV (or keep as .xlsx) → upload.

**The golden rule of uploads:** the system checks **every row first**. If even one row has a mistake, **nothing is imported** and you get a table
saying exactly which row and column is wrong. Fix it and upload again. You can never end up with half a list.

Upload them **in this order** (later lists refer to earlier ones):

| # | List (name in the drop-down) | What it is | Key columns in the template |
|---|---|---|---|
| 1 | **Master BOQ** | Every work item in the contract | boq_item_code, item_description, unit, contracted_qty, unit_rate, gst_slab, retention_pct |
| 2 | **Custom section directory** | Your names for parts of the building / site (BLOCK-A-FL1-SLAB, STP-AREA...). Site staff will type these names, so make them short and clear. | section_id, section_name, parent_section_id |
| 3 | **Section BOQ allocation ceilings** | How much of each BOQ item belongs to each section. This is the **ceiling**: the system blocks any measurement that would go above it. | section_id, boq_item_code, section_allocated_qty_ceiling |
| 4 | **WBS activities** | The schedule tasks (what, where, planned start and end, planned value in rupees) | wbs_code, activity_name, section_id, boq_item_code, planned_start_date, planned_end_date, planned_value_curve |
| 5 | **WBS dependencies** | Which task must finish before another starts | wbs_code, predecessor_wbs_code, dependency_type (FS), lag_days |
| 6 | **Material master** | Cement, steel, sand... with purchase price, lead time, storage limit, daily use | material_code, material_name, base_material_unit (BAGS / KG / TON / CUM / LITERS), unit_purchase_price, avg_lead_time_days, planned_avg_daily_consumption, safety_stock_days ... |
| 7 | **Material unit conversions** | How other units convert to the base unit (e.g. 1 TON = 20 BAGS of cement) | material_code, from_unit, unit_conversion_factor |
| 8 | **Material consumption norms** | How much material one unit of work should use, and the allowed waste % | boq_item_code, material_code, theoretical_qty_per_unit_work, allowable_wastage_pct |
| 9 | **Trade wage rate card** | Daily wage for each trade (mason, helper...) | trade, standard_daily_wage_rate |
| 10 | **Machinery assets** | Each machine: owned or rented, fuel norm, meter type | asset_id, asset_name, asset_type, ownership_type (owned / rented), meter_unit (HOURS / KM), standard_fuel_liters_per_hour or standard_km_per_liter ... |
| 11 | **ITP quality baselines** | Which items need cube tests, at which days (e.g. `7;28`), and the target strength | boq_item_code, mandatory_checklist_id, cube_test_required_flag, test_intervals_days, target_characteristic_strength_mpa |
| 12 | *(optional)* **Bar bending schedules**, **Survey cross-sections** | Steel cutting lists and earthwork cut/fill data | see the template |

Tip: the template's second line is a **sample row** showing the right format. Replace it with your real data.

- *Done when:* each upload says it imported N rows, with no errors.

### Step 4. Vendors, subcontractors, bank guarantees
Dashboard → **Data Entry & Uploads** → **Setup**. Use the forms:
- **Vendor**: vendor_id, name, **GSTIN**, credit days.
- **Subcontractor**: subcontractor_id, name.
- **Bank guarantee / EMD / FSD**: amount, issue date, expiry date. The dashboard uses these to show your remaining **BG headroom** (how much more guarantee your bank limit allows).
- Vendors, subcontractors and machines belong to your **company**, so they are entered **once** and reused by every project.

### Step 5. If the project is already running: the four "opening balance" forms (see Part 4)

### Step 6. Test with one fake day before real use
Ask one supervisor to send a sample measurement. Confirm it, run the evening batch (Part 6), approve it in the dashboard.
If that works end to end, you are ready.

---

## Part 4. Starting a project that is ALREADY RUNNING ("cutover")

When a project is half done, the system must know where you were **on the day you switch it on** (the **cutover date**),
so it never counts old work twice. You enter four small sets of **opening balances**. Once saved, they are **locked and cannot be changed**
(this protects you from accidental double counting), so check twice.

| Form (Setup tab) | What to enter | Where to find the number |
|---|---|---|
| **Cutover: project baseline (once)** | cutover_date, opening_billed_amount (total billed to client so far), opening_actual_cost_spent (total spent so far), opening_locked_retention (money the client is holding back), opening_client_advance_balance (advance not yet recovered) | Last RA bill, your books |
| **Cutover: opening qty per section + BOQ item** | For each section and item: how much work is already done and measured | Last measurement book / RA bill |
| **Cutover: opening stock per material** | Stock physically in the store on the cutover date (in the material's base unit) | A stock count on that day |
| **Cutover: opening subcontractor advance** | Advance already paid to each subcontractor and not yet adjusted | Subcontractor ledger |

**Why this matters:** from the cutover date onward, the system adds new work *on top of* these opening numbers. Your next RA bill will show only the
work done **since** the cutover, so nothing is billed twice.

---

## Part 5. A normal day on site (WhatsApp)

Everyone sends messages to the **one company WhatsApp number**. Write the way you normally talk: English, Hindi, Hinglish, short forms are fine.
Do **not** send voice notes. Use text and photos taken **live with the camera** (no old gallery photos).

### How every message works (the same 3 steps for all 7 topics)

1. **You send** a message or photo.
2. **The system replies** with a short summary card: *"I understood this: ... "* with **[Confirm]** and **[Edit]** buttons.
3. **You tap Confirm** if it is right, or Edit to correct it.
   - If your location words are unclear (you typed "first floor slab" and it can't be sure), it shows a **list of the project's real section names**.
     Tap the right one. It never guesses when it is not sure.
   - Tapping a button twice by mistake is safe. It will not be recorded twice.
   - If you work on more than one project, it asks **which project** first.

Until you tap Confirm, **nothing is final**. Your confirmation sends the entry to the office queue; it still needs office approval before it is official.

### The seven things site staff report

| # | What | What you send (examples) | What to remember |
|---|---|---|---|
| 1 | **Work done** (measurements) | `BLOCK-A-FL1-SLAB RCC M25 slab 12m x 8m x 0.15m` or `Block A GF brick wall 10 x 3, 1 nos` | Type the **real measured sizes**. The system multiplies them. It never reads sizes off a photo. To deduct (openings), say "deduct". It blocks you if the section's allowed total would be exceeded. |
| 2a | **Material delivered** (gate) | Photo of the **delivery challan** (and weighbridge slip if any) | One challan = one entry. Sending the same challan twice is rejected. |
| 2b | **Material used / issued** | `cement 40 bags issued to Block A FL1 slab` | Used for the stock and wastage checks. |
| 3 | **Attendance** | `Morning: mason 8, helper 12, bar-bender 4 (contractor Ramesh)` | Headcount is what **you counted**. A group photo is kept as proof, not counted by the computer. |
| 4 | **Machines and diesel** | Meter **photo** + `JCB start 1250 end 1262 diesel 60L` | End reading must be **higher** than the start reading. A smaller number is rejected (it would mean a rolled-back meter). |
| 5 | **Site indent** (material request) | `need 200 bags cement kal tak` | The office then raises a purchase order. |
| 6 | **Hindrances / extra work** | `rain 10am to 2pm, no work Block A` or `client asked extra wall, ref letter 12` | These build your Extension-of-Time and Variation-Order files, with weather and GPS proof. |
| 7 | **Quality checks** | `cube test 28 day 31.5 MPa pour W02` + lab slip photo | See Part 8: a failed cube **blocks billing** for that pour. |

### Concrete pours and cube tests (automatic reminders)
When a concrete (RCC) entry is confirmed, the system creates a **pour batch** and sends a WhatsApp reminder on **Day 7** and **Day 28**
asking for the lab slip photo. Reminders go out around **9 am** daily.

### The evening step (automatic)
At about **8 pm**, the system bundles that day's confirmed work entries into **one approval batch per project** and puts it in the office inbox. Nothing for you to do.

---

## Part 6. A normal day in the office (dashboard)

### 6.1 How to open the dashboard
- Open the web address your system administrator gave you (for example `http://your-server:8000`).
- Sign in with your **email and password**. You will see your name and role at the top right.
- At the top: choose the **Project**, and an **"As of"** date (today by default; change it to look back in time).

The five tabs:

1. **Approval Inbox**: things waiting for **you**.
2. **Project Health & S-Curves**: is the project on time and on budget?
3. **Stock & Wastage**: what to reorder, where material or diesel is leaking.
4. **Treasury & Commercial**: money in, money out, bills, taxes, exports.
5. **Data Entry & Uploads**: forms and bulk uploads.

### 6.2 Morning routine (10 minutes)

1. **Approval Inbox.** Each card shows what it is, the amount, and who requested it. Click it to see details, including photos (the photo links are
   private and expire in a few minutes, so reload if one stops working).
   - **Approve** or **Reject** (add a short note when asked).
   - A card marked **DIRECTOR only** or **Escalated** can only be decided by the Director. If a card is greyed out for you, it says why
     (for example: *"exceeds your limit"*).
   - Pressing a button twice is safe.
2. **Stock & Wastage.** Look at **Reorder alerts**: items where stock plus already-ordered material is below the safe level. The **Order by** date tells you the last day to order.
3. **Project Health.** Glance at the numbers (Part 7).
4. **Treasury & Commercial.** Check **Overdue receivables** and any **180-day GST warnings**.

### 6.3 Approval Inbox: the six kinds of cards

| Card | What it means | Who approves |
|---|---|---|
| **eMB batch** | A day's confirmed work entries, turned into official **Digital Measurement Book** lines once approved | Billing Engineer / Admin (up to limit), else Director |
| **Purchase Order** | A request to buy from a vendor | Billing Engineer / Admin up to limit, else Director |
| **Vendor invoice** | A bill from a vendor that has been matched against the PO and the gate challan | Billing Engineer / Admin up to limit, else Director. A mismatch needs a **written note** |
| **Variation Order** | A rate for extra work the client asked for | **Director only** |
| **NCR closure** | Sign-off that a quality failure has been fixed | **Director only** |
| **RA bill** | The running-account bill, final check before it goes to the client | **Director only** |

---

## Part 7. Reading the Health, Stock and Money screens

### Project Health & S-Curves
Think of the project as a journey with a **plan** (where you should be) and **actuals** (where you are).

| Tile | Plain meaning | Good sign |
|---|---|---|
| **PV** (Planned Value) | Value of work that *should* be done by now | n/a (the plan) |
| **EV** (Earned Value) | Value of work *actually* done (measured and approved) | Close to or above PV |
| **AC** (Actual Cost) | What you have actually spent (materials, labour, machines, subcontractors, petty cash...) | Below EV |
| **CPI** (cost) | Work value earned for every rupee spent. 1.00 means on budget. | **1.0 or more** |
| **SPI(t)** (time) | Speed against the plan. 1.00 is on time. | **1.0 or more** |
| **CV** (EV minus AC) | Money ahead (+) or behind (-) | Positive |
| **SV** (EV minus PV) | Work ahead (+) or behind (-), in rupees | Positive |
| **EAC** | Where the final cost is heading if things continue like this | Not above your budget |
| **VAC** | Budget minus EAC: the expected saving or overrun | Positive |
| **SV(t) days, IEAC(t) days, Projected delay (days)** | How many days ahead or behind, and the likely finish | Delay of 0 |
| **Gross margin** | Profit % on work done so far | Your target (e.g. 15%) |

The **S-curve chart** has the planned line (PV) and dots for actuals (EV and AC). If the dots fall under the line, you are behind.
There is a **table view** under the chart for the exact numbers.

The **Critical path & schedule** table lists tasks that cannot slip without delaying the whole project (**Critical = yes, Float = 0 days**). Watch these first.

### Stock & Wastage
- **Reorder alerts:** the system works out a safe stock level (**ROL**, reorder level) using real daily use and real vendor delivery time.
  Material already ordered and on its way is counted, so you do not get false alarms for deliveries that are in transit.
- **Order qty (EOQ):** the most economical quantity to order.
- **Wastage variance:** compares what was **issued** with what the **measured work should have used**. A big gap on cement or steel is a warning of waste or theft.
- **Machinery fuel efficiency:** litres per hour (or km per litre) against the machine's norm. A flagged machine burned unusually much diesel.

### Treasury & Commercial
- **Unbilled work value:** work done and approved but not yet billed. Prepare an RA bill.
- **Locked retention:** money the client is holding back until the end.
- **Total outstanding / Overdue receivables / Receivables aging:** money the client owes you, and how late it is (0-30, 31-60, 61-90, over 90 days).
- **180-day GST input-credit warnings:** a vendor bill you have not paid in time can lose its tax credit. This list warns you 30 days ahead.
- **RA bills:** every running-account bill with gross, retention, taxes and net receivable.
- **Exports:** Tally / CSV / JSON voucher files for your accountant, and the **EoT dossier** (Extension of Time file).

---

## Part 8. Weekly and monthly jobs, step by step

### 8.1 Buying material: indent → purchase order
1. Site sends an **indent** on WhatsApp.
2. Office opens **Data Entry & Uploads** → **Procurement** → **Purchase order** form (PO number, date, vendor, material, quantity, rate).
   The system can pre-fill vendor and last rate from past orders; **you always have the final say**.
3. The PO appears as a card in the **Approval Inbox**. A PO awaiting approval **does not** count as "material on order".
4. Once approved, it counts.

### 8.2 Paying a vendor invoice (the 3-way match)
Before you pay, the system compares **three things**: what you **ordered** (PO), what was **delivered** (gate challan), and what the vendor **billed** (invoice).
1. **Procurement** → **Vendor invoice** form. Pick the **category**: MATERIAL, RENTAL, SUBCONTRACTOR or SERVICE.
   Rental and subcontractor bills don't need a gate challan, so they are not wrongly flagged.
2. If everything matches, it goes to the Inbox for a normal approval.
3. If the quantity or rate **does not match**, the card says **QTY MISMATCH** or **RATE MISMATCH** and the approver **must write a note** to explain before approving.
4. Only **approved** invoices go into the Tally export.

### 8.3 Billing the client: the RA bill (Running Account bill)
1. **Treasury & Billing** → **RA bill**: create a draft. The system lists approved measurements since the last bill, applies rates, then deducts
   retention, advance recovery and (for government clients) income-tax TDS, GST TDS and labour cess, and adds GST.
   Work from a pour with a **failed cube test is left out** until the quality hold is cleared.
2. **Submit** the bill to the client (marks it SUBMITTED).
3. When the client certifies quantities, enter them with **Certify**.
4. The **Director** approves the final abstract in the Inbox.

The bill never counts opening (pre-cutover) quantities again.

### 8.4 Paying subcontractors
Use **Treasury & Billing** → **Subcontractor settlement**. The payable amount is capped to what the client will actually pay for that subcontractor's work.
Record advances with **Subcontractor advance paid**.

### 8.5 Money in and out
Record bank receipts, payments, CC/OD draws, client advances and retention releases in **Treasury transaction**.
Record small site expenses in **Site petty cash expense**. These feed Actual Cost and the receivables aging.

### 8.6 Extra work (Variation Orders) and delay claims (EoT)
- Site reports hindrances and client-ordered extra work on WhatsApp.
- For extra work, send a **Variation Order sign-off request**; the **Director** signs the rate.
- At claim time, download the **EoT dossier** from **Treasury & Commercial → Exports**.

### 8.7 A failed cube test
If a cube result is **below the target strength**, the system automatically puts **HOLD BILLING** on the work from that pour. It disappears from RA bills.
Only the **Director** can release it, after the problem is fixed and an **NCR closure** request is approved.

### 8.8 Month-end
Download the **Tally voucher export** for the period, hand it to your accountant, and check **Receivables aging**.

---

## Part 9. One-page checklists

### Every day (site)
- [ ] Morning headcount sent (attendance).
- [ ] Every measurement sent the same day, then **Confirm** tapped.
- [ ] Every delivery: challan photo sent.
- [ ] Material issued, machine meters and diesel sent.
- [ ] Rain / delays / extra work sent as hindrances.
- [ ] Any pending **Confirm** / **Edit** cards cleared before leaving.

### Every day (office)
- [ ] Open **Approval Inbox** and clear it.
- [ ] Check **Reorder alerts** and raise POs for anything urgent.
- [ ] Check **Overdue receivables**.
- [ ] Reply to any site question the system could not understand.

### Every week
- [ ] Vendor invoices entered and matched.
- [ ] Subcontractor attendance and advances up to date.
- [ ] Check **Project Health**: CPI and SPI(t) both near or above 1.0?
- [ ] Look at **Critical path** tasks and **Wastage variance**.

### Every month
- [ ] RA bill drafted, submitted, certified and Director-approved.
- [ ] Subcontractor settlements run.
- [ ] Treasury entries (receipts, payments, retention) complete.
- [ ] Tally export sent to the accountant.
- [ ] Bank-guarantee expiry dates checked.

### When a new site engineer or office person joins or leaves
Hand their name, role, phone number, approval limit and projects to the system maintainer (Part 11). Leavers must be **deactivated the same day**.

---

## Part 10. When something looks wrong

| What you see | What it usually means | What to do |
|---|---|---|
| **Inbox says "Nothing is waiting for you"** | Either everything is decided, or the evening batch has not run yet, or that item is for another role | Check the right **Project** at the top. A Director sees everything; others see only their level. The batch is created at ~8 pm daily. |
| **You were logged out / "invalid or expired token"** | Login lasts a limited time | Sign in again. If it happens right after signing in, tell the maintainer to check that the server clock is correct. |
| **Upload rejected with a table of errors** | A row has a wrong value | Fix the rows listed (row number and column are given) and upload the **whole file** again. Nothing was imported. |
| **"Exceeds your limit"** | The amount is above your approval limit | Do nothing. It is passed to the Director automatically. |
| **Site messages get no reply** | Number not registered, or the WhatsApp connection key (token) has expired | Maintainer checks the number list and renews the WhatsApp token. The dashboard still works meanwhile. |
| **Section name not recognised** | The text did not match a known section | Tap a section from the list the system sends. Ask the office to add missing sections via the **Custom section directory** upload. |
| **Measurement rejected: "ceiling"** | That section already has its full allowed quantity | Office checks the allocation list. Fix the list if it was wrong; do not force the entry. |
| **Challan rejected as duplicate** | That challan number was already recorded | Normal. It protects against double entry. |
| **Meter reading rejected** | End reading lower than start | Re-check the photo; send the correct reading. |
| **A photo link will not open** | Photo links expire in minutes on purpose | Reload the card. |
| **Pressed a button twice** | Nothing bad happens | Each action counts once. |

### Never do these
- Never ask anyone to "just change it in the database". Locked baselines, measurement ledgers, stock ledgers and bills are locked on purpose.
- Never share passwords or the system key file (`.env`).
- Never run the automatic test suite against your real database. It is designed to **wipe and rebuild** whatever database it is pointed at.
  Tests must only use a separate, disposable test database.

---

## Part 11. For whoever maintains the system (hand-over list)

**Today these are done by the person who maintains the system, not on screen:**

1. **Add a company/division, users, phone numbers, approval limits and project assignments.** Give them, for each person:
   full name, role (SITE_ENGINEER, STOREKEEPER, OPERATOR, SUPERVISOR, BILLING_ENGINEER, ADMIN, DIRECTOR), WhatsApp number with country code,
   approval limit in rupees (office roles), and the project codes they work on.
2. **Create dashboard logins** for office people: `python scripts/provision_dashboard_login.py --list` shows people;
   `python scripts/provision_dashboard_login.py --user-id <id> --email <email>` creates the login (it asks for a password privately).
3. **Start the server:** `uvicorn app.main:create_app --factory --host 0.0.0.0 --port 8000`. Keep `ENABLE_SCHEDULER=1` so the 9 am cube
   reminders and 8 pm batches run on their own.
4. **Run a job by hand if needed:** send `POST /internal/jobs/emb_batches` (or `cube_reminders`) with the header `X-Job-Token: <JOB_RUNNER_TOKEN>`.
   Allow up to 2 minutes for the answer.
5. **Renew the WhatsApp token** in `.env` when Meta says it has expired (the symptom is "Authentication Error" in the logs).
6. **Backups and safety:** keep `.env` private, never commit it, and keep tests on a **separate** database (`TEST_DATABASE_URL`).

> A future improvement worth building: an **Admin screen** for adding people, numbers and projects, so step 1 no longer needs a developer.

---

## Part 12. Starting the second, third, tenth project

**Re-used automatically (enter once for the company):** vendors, subcontractors, machines, bank guarantees, people.

**New for every project:** the project form, BOQ, sections, allocations, schedule, material list and norms, wage card, quality baselines,
and (if it is already running) the four opening-balance forms. Just repeat **Part 3** with a new `project_id`.
Because every list is tagged with its project, projects never mix. A person only sees the projects they are assigned to; the Director sees all.

**Tip:** keep one **BOQ + norms + wage card** spreadsheet from your best past project as your starting copy. Change quantities and rates and re-upload.

**Suggested rollout for a brand-new site:**
1. **Weeks 1-4, shadow mode:** site keeps its paper registers **and** uses WhatsApp. Compare daily. Aim for **95% matching** before trusting it.
2. **Then** switch on all seven streams, 3-way invoice matching, RA bills and the health dashboard.

---

## Glossary (plain words)

| Word | Plain meaning |
|---|---|
| **BOQ** (Bill of Quantities) | The priced list of all work items in the contract |
| **eMB** (Digital Measurement Book) | The official record of measured work, replacing the paper book |
| **RA bill** (Running Account bill) | The periodic bill you send the client for work done so far |
| **WBS** | The task list of the schedule (what happens where, and when) |
| **Section** | A named part of the job (BLOCK-A-FL1-SLAB). Site staff type these names |
| **Ceiling** | The maximum quantity allowed for an item in a section |
| **Cutover** | The day you start using the system on a project that is already running |
| **Retention** | A % of each bill the client holds back until the job is complete |
| **Advance recovery** | Taking back a mobilisation advance, bit by bit, from each bill |
| **TDS** | Tax deducted at source by the client from your bill |
| **BOCW cess** | The 1% labour welfare charge deducted on government bills |
| **GST input credit (ITC)** | Tax you can claim back on purchases, lost if the vendor is paid too late (180 days) |
| **PO** | Purchase Order: your written order to a vendor |
| **Challan** | The delivery slip that comes with material at the gate |
| **3-way match** | Checking order, delivery and invoice agree before paying |
| **Indent** | A site request for material |
| **ROL / EOQ** | The stock level at which to reorder / the best quantity to order |
| **Wastage variance** | Material issued minus what the work should have used |
| **PV / EV / AC** | Value planned / value earned / money actually spent |
| **CPI / SPI** | Cost efficiency / schedule efficiency (1.0 is on target) |
| **EAC / VAC** | Expected final cost / budget minus that |
| **S-curve** | A chart of cumulative planned and actual progress over time |
| **Critical path** | The chain of tasks that sets the finish date |
| **VO** (Variation Order) | A client-ordered change with its own rate |
| **EoT** | Extension of Time: a formal claim for delay not caused by you |
| **NCR** | Non-Conformance Report: a recorded quality failure that must be closed |
| **Cube test** | Concrete strength test at 7 and 28 days |
| **BG / EMD / FSD** | Bank guarantee / earnest-money deposit / final security deposit |
| **CC/OD** | Your bank cash-credit or overdraft limit |
| **Interactive list / buttons** | The tap-to-choose options WhatsApp shows inside the chat |
