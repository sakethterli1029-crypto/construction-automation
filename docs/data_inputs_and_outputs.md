## **1\. Inputs at the Start of the Project (Baseline, Master & Cutover Data).**

* **Corporate Credit & Guarantee Limits (Entity-Wide)**  
  * entity\_or\_division\_id, sanctioned\_bg\_limit, sanctioned\_cc\_od\_limit, active\_tender\_bid\_value  
* **Project & Contract Master**  
  * project\_id, entity\_or\_division\_id, project\_name, client\_name, client\_category (GOVT\_PSU / PRIVATE\_COMMERCIAL), contract\_value, start\_date, planned\_duration\_days (PD), budget\_at\_completion (BAC), client\_payment\_credit\_days, client\_advance\_recovery\_pct, defect\_liability\_period\_months, tds\_pct, gst\_tds\_pct, bocw\_cess\_pct  
* **Master BOQ & Rate Schedule**  
  * boq\_item\_code, item\_description, unit, contracted\_qty, unit\_rate, gst\_slab, retention\_pct  
* **Custom Section / Location Directory (Self-Named)**  
  * section\_id, section\_name (user-defined block, floor, grid, or stretch name), parent\_section\_id, boq\_item\_code, section\_allocated\_qty\_ceiling  
* **Baseline WBS & Schedule**  
  * wbs\_code, activity\_name, section\_id, boq\_item\_code, planned\_start\_date, planned\_end\_date, predecessor\_wbs\_code, dependency\_type (FS, SS, FF), lag\_days, planned\_value\_curve (PV)  
* **Ongoing-Site Cutover Baselines (For Active Mid-Execution Projects)**  
  * cutover\_date, opening\_executed\_qty, opening\_billed\_amount, opening\_actual\_cost\_spent, opening\_locked\_retention, opening\_client\_advance\_balance, opening\_stock\_qty, opening\_subcontractor\_advance  
* **Engineering Computation Files**  
  * **Bar Bending Schedule (BBS):** bbs\_id, section\_id, boq\_item\_code, bar\_diameter\_mm, cutting\_length\_m, bar\_count, theoretical\_steel\_weight\_kg  
  * **Survey / Earthwork Cross-Sections:** chainage\_or\_section, initial\_ground\_level, design\_level, cut\_volume\_cum, fill\_volume\_cum  
* **Material Consumption Norms & Inventory Control Parameters (For Priority Materials)**  
  * **Consumption & Wastage Norms:** boq\_item\_code, material\_code, material\_name, base\_material\_unit (BAGS / KG / TON / CUM / LITERS), unit\_conversion\_factor, theoretical\_qty\_per\_unit\_work, allowable\_wastage\_pct  
  * **ABC Classification & Priority Inputs:** total\_project\_estimated\_qty (D), unit\_purchase\_price, criticality\_priority\_flag (HIGH / MEDIUM / LOW)  
  * **EOQ Parameters:** ordering\_cost\_per\_po (S), holding\_cost\_per\_unit\_period or carrying\_cost\_pct (H), min\_order\_qty\_moq, site\_storage\_capacity\_limit  
  * **Reorder Level (ROL) Parameters:** avg\_lead\_time\_days, max\_lead\_time\_days, planned\_avg\_daily\_consumption, max\_daily\_consumption, safety\_stock\_days  
* **Commercial, Fleet, QA/QC & Workforce Masters**  
  * **Vendors & POs:** vendor\_id, vendor\_name, gstin, credit\_days, po\_number, po\_date, material\_code, po\_qty, po\_unit\_rate  
  * **Bank Guarantees & EMDs:** bg\_or\_emd\_id, instrument\_type (BG / EMD / FSD), amount, issue\_date, expiry\_date, status (ACTIVE / RELEASED)  
  * **Subcontractors:** subcontractor\_id, subcontractor\_name, boq\_item\_code, piece\_rate, advance\_recovery\_pct  
  * **Machinery / Assets:** asset\_id, asset\_name, asset\_type, ownership\_type (owned / rented), rental\_billing\_basis (HOURLY / DAILY / MONTHLY), rental\_rate, owned\_asset\_daily\_cost, meter\_unit (HOURS / KM), standard\_fuel\_liters\_per\_hour, standard\_km\_per\_liter  
  * **Trade Wage Rate Card & Workforce Registry:** trade, standard\_daily\_wage\_rate, worker\_id, worker\_name, employment\_type (DIRECT\_SALARIED / DAILY\_WAGE / SUBCONTRACTOR), daily\_wage\_or\_salary\_rate, subcontractor\_id, biometric\_template\_id (optional)  
  * **QA/QC Quality Baselines:** boq\_item\_code, mandatory\_checklist\_id, cube\_test\_required\_flag, test\_intervals\_days (7d, 28d), target\_characteristic\_strength\_mpa  
  * **User Roles & Thresholds:** user\_id, role, approval\_limit\_inr

## **2\. Outputs at the Start of the Project (Initialization Baselines)**

* **Baseline Schedule & Critical Path Dataset**  
  * wbs\_code, early\_start, early\_finish, late\_start, late\_finish, total\_float\_days, is\_critical\_path, baseline\_s\_curve\_pv  
* **Section-Wise Quantity & Material Budget Caps**  
  * section\_id, section\_name, boq\_item\_code, max\_billable\_qty, theoretical\_material\_budget  
* **Priority Material ABC, EOQ & Reorder Level (ROL) Baselines**  
  * material\_code, material\_name, abc\_category (A / B / C), cumulative\_spend\_share\_pct, priority\_tier, baseline\_safety\_stock\_qty, baseline\_reorder\_level\_rol, baseline\_economic\_order\_qty\_eoq, optimal\_order\_interval\_days  
* **Inspection & Test Plan (ITP) Trigger Matrix**  
  * boq\_item\_code, mandatory\_checklist\_id, cube\_test\_required\_flag, test\_intervals\_days (7d, 28d), target\_characteristic\_strength\_mpa

## **3\. Inputs While Ongoing (Daily Site & Back-Office Data)**

### **A. The 7 On-Site Input Categories (Entered via WhatsApp Text \+ Media / Gate Logs)**

| \# | Data Category | Required Input Variables |
| :---- | :---- | :---- |
| **1** | **Work Done & Measurements** | section\_name (entered in WhatsApp text), wbs\_code, boq\_item\_code, entry\_type (ADD / DEDUCT), subcontractor\_id (optional), pour\_batch\_id (optional), length\_m, breadth\_m, depth\_or\_height\_m, count\_or\_raw\_qty, unit, live\_photo\_proof, gps\_coords, timestamp |
| **2** | **Material Inward & Consumption** | challan\_no, vendor\_id, po\_number, material\_code, qty\_received, weighbridge\_net\_weight, fuel\_rate\_per\_liter (for diesel), delivery\_timestamp, challan\_photo, section\_name, wbs\_code, qty\_issued\_or\_consumed |
| **3** | **Labour & Subcontractor Attendance** | attendance\_date, employment\_type (IN\_HOUSE\_DAILY\_WAGE / SUBCONTRACTOR), subcontractor\_id (optional), trade, morning\_muster\_headcount, gate\_biometric\_headcount (optional), wbs\_allocated\_headcount, headcount\_photo\_proof, shift\_hours, section\_name, wbs\_code |
| **4** | **Plant & Machinery Logs** | log\_date, asset\_id / asset\_name, section\_name, start\_meter\_reading, end\_meter\_reading, meter\_photo, idle\_hours, breakdown\_hours, diesel\_issued\_liters |
| **5** | **Site Indents & Requisitions** | material\_code, qty\_needed, unit, required\_by\_date, section\_name, wbs\_code, urgency\_level |
| **6** | **Hindrances & Scope Variations** | hindrance\_id, section\_name, wbs\_code, hindrance\_or\_variation\_type (rain, drawing\_delay, client\_extra, material\_shortage), responsibility\_party (CLIENT / WEATHER / CONTRACTOR / VENDOR), start\_time, end\_time, downtime\_hours, variation\_executed\_qty (optional), unit (optional), supporting\_instruction\_ref (optional), description\_text, photo\_proof, gps\_coords, weather\_log |
| **7** | **Quality & Safety (QA/QC)** | section\_name, boq\_item\_code, pour\_batch\_id, itp\_checklist\_responses, slump\_mm, cube\_test\_age\_days, compressive\_strength\_mpa, lab\_slip\_photo, pass\_fail\_status, ncr\_id |

### **B. Ongoing Verification & Commercial Inputs**

* **Field & Office Verification Flags:** entry\_confirmation\_status (WhatsApp text/button confirmation), billing\_engineer\_emb\_approval, ncr\_closure\_signoff  
* **Approved Ongoing Purchase Orders:** po\_number, po\_date, vendor\_id, material\_code, po\_qty, po\_unit\_rate  
* **Vendor Commercial Documents:** vendor\_invoice\_no, invoice\_category (MATERIAL / RENTAL / SUBCONTRACTOR / SERVICE), po\_number (optional), challan\_no (optional), asset\_id (optional), subcontractor\_id (optional), invoice\_date, invoice\_qty, invoice\_amount, gst\_amount, vendor\_quote\_rates  
* **Subcontractor & Site Expense Actuals:** subcontractor\_advance\_paid, site\_petty\_cash\_expense  
* **Client, Banking & Treasury Actuals:** client\_advance\_received, ra\_bill\_submission\_date, client\_certification\_date, client\_certified\_qty, ra\_bill\_approval\_status, transaction\_date, reference\_doc\_no (ra\_bill\_no / vendor\_invoice\_no / bg\_or\_emd\_id), bank\_receipt\_amount, bank\_payment\_amount, cc\_od\_drawn\_amount, retention\_released\_amount, retention\_release\_date, variation\_order\_signed\_rate, bg\_release\_date

## **4\. Outputs While Ongoing (Project, Commercial & Executive Variables)**

### **A. Project Health, Schedule & EVM / ESM Variables (Per Project & Section)**

* **Earned Value Management (EVM):** planned\_value (PV), earned\_value (EV), actual\_cost (AC), cost\_variance (CV \= EV \- AC), schedule\_variance\_cost (SV \= EV \- PV), cost\_performance\_index (CPI \= EV / AC), schedule\_performance\_index\_cost (SPI \= EV / PV), estimate\_at\_completion (EAC), variance\_at\_completion (VAC)  
* **Earned Schedule Management (ESM):** actual\_time\_days (AT), earned\_schedule\_days (ES), schedule\_variance\_days (SV(t) \= ES \- AT), time\_performance\_index (SPI(t) \= ES / AT), independent\_estimate\_at\_completion\_days (IEAC(t)), projected\_delay\_days  
* **Live Schedule & Progress:** section\_pct\_complete, wbs\_pct\_complete, updated\_critical\_path\_tasks, slippage\_alert\_flag

### **B. Client Billing & Revenue Outputs**

* **Digital Measurement Book (eMB):** emb\_entry\_id, section\_name, boq\_item\_code, computed\_qty, cumulative\_qty, photo\_and\_gps\_audit\_link, billing\_hold\_status (READY / HOLD\_BILLING)  
* **Running Account (RA) Bill Abstract:** ra\_bill\_no, current\_bill\_gross\_amount, cumulative\_billed\_amount, retention\_deduction, advance\_adjustment, it\_tds\_deduction, gst\_tds\_deduction, bocw\_cess\_deduction, gst\_payable, net\_receivable\_amount  
* **Variation Order (VO) Register:** unbilled\_extra\_item\_description, section\_name, executed\_qty, unit, supporting\_instruction\_ref

### **C. Procurement, Inventory & Wastage Outputs**

* **Procurement & 3-Way Match:** draft\_rfq\_id, draft\_po\_id, three\_way\_match\_status (MATCHED / QTY\_MISMATCH / RATE\_MISMATCH), accounting\_voucher\_export\_payload (Excel / Tally), gst\_180\_day\_itc\_due\_date  
* **Priority Material Stock Control (ABC, EOQ & ROL):** material\_code, abc\_category (A / B / C), priority\_tier, current\_site\_stock\_qty, open\_po\_pending\_qty, rolling\_avg\_daily\_consumption, actual\_vendor\_lead\_time\_days, dynamic\_safety\_stock\_qty, dynamic\_reorder\_level\_rol, days\_of\_stock\_remaining, expected\_stockout\_date, order\_by\_date, rol\_breach\_alert\_flag, dynamic\_economic\_order\_qty\_eoq, recommended\_order\_qty  
* **Material & Fuel Variance:** theoretical\_consumption\_qty, actual\_consumption\_qty, wastage\_variance\_qty, wastage\_variance\_pct, fuel\_liters\_per\_hour, fuel\_km\_per\_liter, fuel\_anomaly\_flag

### **D. Subcontractor, Claims & Executive Cash-Flow Outputs**

* **Subcontractor Settlement:** subcontractor\_id, verified\_work\_qty, gross\_payable, advance\_deducted, net\_payable, muster\_vs\_allocated\_headcount\_variance  
* **Claims Dossier (EoT):** hindrance\_id, section\_name, affected\_wbs, total\_excused\_delay\_days, timestamped\_evidence\_bundle  
* **Executive Financial MIS:** project\_gross\_margin\_pct, unbilled\_work\_value, overdue\_receivables\_aging, locked\_retention\_balance, active\_bg\_exposure, available\_bg\_headroom, cc\_od\_utilization\_pct