"""Apply verified ground truth from knowledge_base/ documents only.

Does not call RAG, Pinecone, BM25, or embeddings.
"""
from __future__ import annotations

import csv
import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parents[1]
KB = ROOT / "knowledge_base"
DATASET = ROOT / "Evaluation" / "evaluation_dataset.json"

VERIFIED = "verified"
UNANSWERABLE = "not_answerable_from_kb"

SOURCE_CATEGORIES = {
    "Employee_Directory.xlsx": "Employee Directory",
    "floor_plan.png": "Floor Plan",
    "hr handbook.pdf": "HR Handbook",
    "incident_log.csv": "Incident Log",
    "leave__policy.pdf": "Leave Policy",
    "Project Portfolio.pptx": "Project Portfolio",
    "project_allocation.xlsx": "Project Allocation",
    "Software Requirements Specification.docx": "SRS",
    "Sprint_Meeting_Minutes.md": "Sprint Minutes",
    "vendor_contract.docx": "Vendor Contract",
    "security policy.pdf": "Security Policy",
}


def _date(value) -> str:
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d")
    text = str(value).strip()
    if " " in text:
        text = text.split(" ")[0]
    return text


def load_directory() -> dict[str, dict]:
    wb = openpyxl.load_workbook(KB / "Employee_Directory.xlsx", data_only=True)
    rows = list(wb.active.iter_rows(values_only=True))
    headers = [str(h).strip() for h in rows[0]]
    people: dict[str, dict] = {}
    for row in rows[1:]:
        if not row or not row[0]:
            continue
        rec = {headers[i]: row[i] for i in range(len(headers))}
        emp_id = str(rec["Employee ID"]).strip()
        people[emp_id] = {
            "id": emp_id,
            "name": str(rec["Employee Name"]).strip(),
            "email": str(rec["Official Email"]).strip(),
            "department": str(rec["Department"]).strip(),
            "designation": str(rec["Designation"]).strip(),
            "phone": str(rec["Phone"]).strip(),
            "floor": str(rec["Office Floor"]).strip(),
            "joined": _date(rec["Joining Date"]),
        }
    return people


def load_allocation() -> list[dict]:
    wb = openpyxl.load_workbook(KB / "project_allocation.xlsx", data_only=True)
    rows = list(wb.active.iter_rows(values_only=True))
    headers = [str(h).strip() for h in rows[0]]
    recs = []
    for row in rows[1:]:
        if not row or not row[0]:
            continue
        rec = {headers[i]: row[i] for i in range(len(headers))}
        recs.append(
            {
                "emp": str(rec["Employee ID"]).strip(),
                "pid": str(rec["Project ID"]).strip(),
                "pname": str(rec["Project Name"]).strip(),
                "role": str(rec["Project Role"]).strip(),
                "alloc": rec["Allocation (%)"],
                "manager": str(rec["Reporting Manager"]).strip() if rec["Reporting Manager"] not in (None, "-") else "-",
                "start": _date(rec["Start Date"]),
                "end": _date(rec["End Date"]),
                "status": str(rec["Status"]).strip(),
            }
        )
    return recs


def load_incidents() -> dict[str, dict]:
    with (KB / "incident_log.csv").open(encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        return {row["Incident ID"].strip(): {k: (v or "").strip() for k, v in row.items()} for row in reader}


def names(people, ids) -> str:
    return ", ".join(f"{eid} ({people[eid]['name']})" if eid in people else eid for eid in ids)


def assigned(alloc, project) -> list[dict]:
    return [r for r in alloc if r["pname"] == project]


def fmt_assigned(rows) -> str:
    return "; ".join(f"{r['emp']} as {r['role']} ({r['alloc']}%)" for r in rows)


def v(text: str, sources: list[str], note: str | None = None) -> dict:
    payload = {
        "ground_truth": text,
        "ground_truth_status": VERIFIED,
        "expected_sources": sources,
    }
    if note:
        payload["ground_truth_note"] = note
    return payload


def na(why: str, sources: list[str]) -> dict:
    return {
        "ground_truth": None,
        "ground_truth_status": UNANSWERABLE,
        "expected_sources": sources,
        "ground_truth_note": why,
    }


def build_answers(people: dict, alloc: list[dict], incidents: dict) -> dict[str, dict]:
    by_dept: dict[str, list[str]] = defaultdict(list)
    by_desig: dict[str, list[str]] = defaultdict(list)
    by_floor: dict[str, list[str]] = defaultdict(list)
    for emp_id, p in people.items():
        by_dept[p["department"]].append(emp_id)
        by_desig[p["designation"]].append(emp_id)
        by_floor[p["floor"]].append(emp_id)

    alpha = assigned(alloc, "Project Alpha")
    orion = assigned(alloc, "Project Orion")
    phoenix = assigned(alloc, "Project Phoenix")
    atlas = assigned(alloc, "Project Atlas")
    apollo = assigned(alloc, "Project Apollo")
    alloc_by_emp = {r["emp"]: r for r in alloc}

    reports_to_001_alpha = [r["emp"] for r in alpha if r["manager"] == "EMP001"]
    reports_to_021 = [r["emp"] for r in alloc if r["manager"] == "EMP021"]

    ai_alpha = [
        r for r in alpha
        if r["emp"] in people and people[r["emp"]]["department"] == "AI Engineering"
    ]
    orion_cyber = [
        r for r in orion
        if r["emp"] in people and people[r["emp"]]["department"] == "Cyber Security"
    ]
    phoenix_pm = [
        r for r in phoenix
        if r["emp"] in people and people[r["emp"]]["department"] == "Product Management"
    ]
    atlas_fin = [
        r for r in atlas
        if r["emp"] in people and people[r["emp"]]["department"] == "Finance"
    ]

    dir_src = ["Employee_Directory.xlsx"]
    floor_src = ["floor_plan.png"]
    hr_src = ["hr handbook.pdf"]
    leave_src = ["leave__policy.pdf"]
    ppt_src = ["Project Portfolio.pptx"]
    alloc_src = ["project_allocation.xlsx"]
    sec_src = ["security policy.pdf"]
    srs_src = ["Software Requirements Specification.docx"]
    sprint_src = ["Sprint_Meeting_Minutes.md"]
    vendor_src = ["vendor_contract.docx"]
    inc_src = ["incident_log.csv"]

    a: dict[str, dict] = {}

    # Q001-Q020 directory
    a["Q001"] = v("EMP001 is Aarav Sharma, VP – AI & Research in AI Engineering.", dir_src)
    a["Q002"] = v("aarav.sharma@querya.ai", dir_src)
    a["Q003"] = v("AI Engineering", dir_src)
    a["Q004"] = v("VP – AI & Research", dir_src)
    a["Q005"] = v("Floor 2", dir_src)
    a["Q006"] = v("2018-01-15", dir_src)
    a["Q007"] = v("EMP002 is Ananya Reddy, Senior AI Engineer in AI Engineering.", dir_src)
    a["Q008"] = v("Senior AI Engineer", dir_src)
    a["Q009"] = v(
        "AI Engineering employees: "
        + names(people, by_dept["AI Engineering"])
        + ".",
        dir_src,
    )
    a["Q010"] = v("Arjun Verma (EMP011) is the Engineering Manager.", dir_src)
    a["Q011"] = v("Shruti Kulkarni (EMP028) is the HR Director.", dir_src)
    a["Q012"] = v("Rohit Mahajan (EMP039) is the Finance Director.", dir_src)
    a["Q013"] = v("Tanmay Kulshreshtha (EMP033) is the Security Manager.", dir_src)
    a["Q014"] = v("Harsh Vardhan (EMP021) is the Cloud Architect.", dir_src)
    a["Q015"] = v("Dhruv Kapoor (EMP043) is VP – Product.", dir_src)
    a["Q016"] = v("Cyber Security employees: " + names(people, by_dept["Cyber Security"]) + ".", dir_src)
    a["Q017"] = v("Finance employees: " + names(people, by_dept["Finance"]) + ".", dir_src)
    a["Q018"] = v("Floor 3 employees: " + names(people, by_floor["Floor 3"]) + ".", dir_src)
    a["Q019"] = v("rohan.deshmukh@querya.ai", dir_src)
    a["Q020"] = v("IT Support", dir_src)

    # Q021-Q040 floor plan
    a["Q021"] = v("Floor 1, Room 101 (HR Department).", floor_src)
    a["Q022"] = v("Floor 1, Room 102 (HR Director).", floor_src)
    a["Q023"] = v("Floor 1, Room 103 (HR Meeting Room).", floor_src)
    a["Q024"] = v("Floor 1, Room 104 (Talent Acquisition).", floor_src)
    a["Q025"] = v("Floor 1, Room 105 (Learning & Development).", floor_src)
    a["Q026"] = v("Floor 1, Room 106 (Finance Director).", floor_src)
    a["Q027"] = v("Floor 1, Room 107 (Financial Analysis).", floor_src)
    a["Q028"] = v("Floor 1, Room 108 (Budget Analysis).", floor_src)
    a["Q029"] = v("Floor 1, Room 109 (Accounts Management).", floor_src)
    a["Q030"] = v("Floor 1, Room 110 (Finance Meeting Room).", floor_src)
    a["Q031"] = v("Floor 2, Room 201 (AI Engineering).", floor_src)
    a["Q032"] = v("Floor 2, Room 207 (Software Engineering).", floor_src)
    a["Q033"] = v("Floor 2, Room 203 (Product Management).", floor_src)
    a["Q034"] = v("Floor 2, Room 204 (Project Room 1 / Alpha).", floor_src)
    a["Q035"] = v("Project Alpha (Project Room 1, Room 204).", floor_src)
    a["Q036"] = v("Project Orion (Project Room 2, Room 205).", floor_src)
    a["Q037"] = v("Floor 3, Room 301 (Cyber Security Operations Center / SOC).", floor_src)
    a["Q038"] = v("Floor 3, Room 303 (Network Operations).", floor_src)
    a["Q039"] = v("Floor 3, Room 304 (Incident Response Room).", floor_src)
    a["Q040"] = v("Floor 3, Room 310 (IT Help Desk).", floor_src)

    # Q041-Q060 HR handbook
    a["Q041"] = v(
        "Employee name, official email, department, designation, phone number, office floor, and joining date.",
        hr_src,
    )
    a["Q042"] = v(
        "Follow the assigned working schedule, be available during required team collaboration hours, inform the reporting manager about planned schedule changes, and record attendance where required.",
        hr_src,
    )
    a["Q043"] = v("Notify their reporting manager as soon as reasonably possible.", hr_src)
    a["Q044"] = v(
        "Annual leave, sick leave, casual leave, personal leave, bereavement leave, parental leave, plus carry-forward rules and leave approval procedures.",
        hr_src,
    )
    a["Q045"] = v("In the dedicated Global Leave & Time-Off Policy (not the handbook entitlement values).", hr_src)
    a["Q046"] = v(
        "Employees generally report to a designated manager or team lead; relationships may depend on department, designation, project assignment, and organizational structure.",
        hr_src,
    )
    a["Q047"] = v("In the Employee Project Allocation records.", hr_src)
    a["Q048"] = v(
        "Project ID, project name, project role, allocation percentage, reporting manager, assignment dates, and assignment status.",
        hr_src,
    )
    a["Q049"] = v(
        "Training programs, technical workshops, mentoring, internal learning sessions, project-based learning, and leadership development.",
        hr_src,
    )
    a["Q050"] = v(
        "Treat colleagues respectfully, communicate professionally, avoid harassment and discrimination, protect company information, follow organizational policies, and report serious workplace concerns through appropriate channels.",
        hr_src,
    )
    a["Q051"] = v(
        "Business plans, customer information, financial information, source code, security information, internal reports, employee information, and project information.",
        hr_src,
    )
    a["Q052"] = v(
        "Use strong passwords, never share credentials, lock the workstation when unattended, report suspicious activity, follow the IT Security Policy, and use company systems only for authorized purposes.",
        hr_src,
    )
    a["Q053"] = v(
        "Maintain availability, protect company information, use approved systems, follow security requirements, and meet project responsibilities.",
        hr_src,
    )
    a["Q054"] = v(
        "Expense details, receipts, business purpose, project or cost-center information, and manager approval.",
        hr_src,
    )
    a["Q055"] = v(
        "Department transfers, project changes, promotions, role changes, and expanded responsibilities.",
        hr_src,
    )
    a["Q056"] = v(
        "Reporting manager, Human Resources, Information Security, Finance, or appropriate organizational leadership depending on the issue.",
        hr_src,
    )
    a["Q057"] = v(
        "Resignation submission, notice period, knowledge transfer, asset return, access removal, final documentation, and an exit interview.",
        hr_src,
    )
    a["Q058"] = v(
        "Laptops, monitors, mobile devices, networking equipment, security devices, and other IT assets.",
        hr_src,
    )
    a["Q059"] = v(
        "Health insurance, accidental insurance, life insurance, paid annual/sick/casual/parental/bereavement leave, learning and development, wellness programs, flexible/hybrid work where applicable, and retirement-related benefits.",
        hr_src,
    )
    a["Q060"] = v(
        "Resignation submission, notice period, manager discussion, knowledge transfer, asset return, access removal, final documentation, and exit interview; also return equipment and confidential information and complete HR formalities.",
        hr_src,
    )

    # Q061-Q080 leave policy
    a["Q061"] = v("24 days of annual leave per calendar year.", leave_src)
    a["Q062"] = v("12 days of paid sick leave per calendar year.", leave_src)
    a["Q063"] = v("Up to 8 days of casual leave per year.", leave_src)
    a["Q064"] = v("5 days of paid personal leave per year.", leave_src)
    a["Q065"] = v("Up to 5 paid days of bereavement leave.", leave_src)
    a["Q066"] = v("No. Unused sick leave does not carry forward to the next calendar year.", leave_src)
    a["Q067"] = v("No. Casual leave does not carry forward.", leave_src)
    a["Q068"] = v("Up to 12 unused annual leave days.", leave_src)
    a["Q069"] = v(
        "Any balance exceeding the permitted carry-forward limit will expire unless otherwise approved under an applicable exception.",
        leave_src,
    )
    a["Q070"] = v("It should normally be requested in advance through the organization's leave management process.", leave_src)
    a["Q071"] = v(
        "Employee submits a leave request; the reporting manager reviews it and approves or rejects; HR/leave system then updates the leave balance.",
        leave_src,
    )
    a["Q072"] = v("The reporting manager.", leave_src)
    a["Q073"] = v("The HR / leave system updates the leave balance after approval or rejection.", leave_src)
    a["Q074"] = v(
        "Employees assigned to projects should communicate important responsibilities to their project team before taking planned leave.",
        leave_src,
    )
    a["Q075"] = v(
        "Production releases, security incidents, major client deliverables, scheduled deployments, and important project milestones.",
        leave_src,
    )
    a["Q076"] = v("Contact Human Resources; extended leave may require additional documentation and approval.", leave_src)
    a["Q077"] = v("Notify their reporting manager as soon as reasonably possible.", leave_src)
    a["Q078"] = v(
        "Employees on probation may have different leave eligibility depending on employment terms and company policy; they should contact Human Resources for clarification.",
        leave_src,
    )
    a["Q079"] = v("Through the organization's designated HR system.", leave_src)
    a["Q080"] = v("Human Resources maintains the policy, communicates changes, maintains leave records, and reviews exceptions.", leave_src)

    # Q081-Q100 portfolio
    a["Q081"] = v("Project Alpha, Project Orion, Project Phoenix, and Project Atlas.", ppt_src)
    a["Q082"] = v("Four active projects.", ppt_src)
    a["Q083"] = v("₹20.70 million.", ppt_src)
    a["Q084"] = v("₹14.575 million.", ppt_src)
    a["Q085"] = v("70.41%.", ppt_src)
    a["Q086"] = v("50 employee assignments.", ppt_src)
    a["Q087"] = v("₹5.10 million.", ppt_src)
    a["Q088"] = v("₹3.42 million.", ppt_src)
    a["Q089"] = v("67.06%.", ppt_src)
    a["Q090"] = v("EMP001.", ppt_src)
    a["Q091"] = v("EMP011.", ppt_src)
    a["Q092"] = v("Python, Machine Learning, and NLP.", ppt_src)
    a["Q093"] = v("Developing a secure and scalable cloud infrastructure, enhancing IT operations and security.", ppt_src)
    a["Q094"] = v("Kubernetes and cloud security tools (with DevOps practices).", ppt_src)
    a["Q095"] = v("EMP021, with executive sponsorship from EMP001.", ppt_src)
    a["Q096"] = v("Developing enterprise applications and improving business systems for finance and HR functions.", ppt_src)
    a["Q097"] = v("React and REST APIs.", ppt_src)
    a["Q098"] = v("77.01%.", ppt_src)
    a["Q099"] = v("Projects Alpha and Phoenix.", ppt_src)
    a["Q100"] = v(
        "AI Engineering, Software Engineering, Cloud Engineering, Cyber Security, Finance, Human Resources, and IT Support.",
        ppt_src,
    )

    # Q101-Q120 allocation
    a["Q101"] = v(fmt_assigned(alpha), alloc_src)
    a["Q102"] = v(fmt_assigned(orion), alloc_src)
    a["Q103"] = v(fmt_assigned(phoenix), alloc_src)
    a["Q104"] = v(fmt_assigned(atlas), alloc_src)
    a["Q105"] = v("Project Alpha (PRJ001).", alloc_src)
    a["Q106"] = v("Executive Sponsor.", alloc_src)
    a["Q107"] = v("AI Lead.", alloc_src)
    a["Q108"] = v("100%.", alloc_src)
    a["Q109"] = v(
        names(people, reports_to_001_alpha) + " report to EMP001 on Project Alpha.",
        alloc_src,
    )
    a["Q110"] = v("EMP001.", alloc_src)
    a["Q111"] = v("Project Orion (PRJ002).", alloc_src)
    a["Q112"] = v("Cloud Architect.", alloc_src)
    a["Q113"] = v(names(people, reports_to_021) + ".", alloc_src)
    a["Q114"] = v("Project Atlas (PRJ004).", alloc_src)
    a["Q115"] = v("Finance Director.", alloc_src)
    a["Q116"] = v("25%.", alloc_src)
    a["Q117"] = v("Project Phoenix (PRJ003).", alloc_src)
    a["Q118"] = v("EMP043.", alloc_src)
    a["Q119"] = v("20%.", alloc_src)
    a["Q120"] = na(
        "Project Apollo does not appear in project_allocation.xlsx or the project portfolio. Active projects are Alpha, Orion, Phoenix, and Atlas.",
        alloc_src,
    )
    assert not apollo

    # Q121-Q140 security policy
    a["Q121"] = v(
        "Confidentiality, integrity, availability, least-privilege access, secure authentication, responsible data handling, and continuous incident reporting and response.",
        sec_src,
    )
    a["Q122"] = v(
        "Share accounts, share passwords, allow another person to use their authenticated session, attempt to access another user's account, or create unauthorized accounts.",
        sec_src,
    )
    a["Q123"] = v(
        "Passwords should be strong and unique, difficult to guess, not contain easily identifiable personal information, not be reused across systems, and never shared.",
        sec_src,
    )
    a["Q124"] = v("Immediately report suspected credential compromise.", sec_src)
    a["Q125"] = v(
        "Multi-factor authentication should be enabled for systems that support it, particularly systems containing sensitive or administrative information.",
        sec_src,
    )
    a["Q126"] = v("Password, authenticator application, security key, and one-time verification code.", sec_src)
    a["Q127"] = v("Users should only access information and systems required for their responsibilities; access follows least privilege.", sec_src)
    a["Q128"] = v(
        "Job responsibilities, department requirements, project responsibilities, management authorization, and security requirements.",
        sec_src,
    )
    a["Q129"] = v("Only authorized personnel; administrative accounts should not be used for routine activities when a standard account is sufficient.", sec_src)
    a["Q130"] = v("Lock devices when unattended.", sec_src)
    a["Q131"] = v("Report lost or stolen devices immediately.", sec_src)
    a["Q132"] = v("Public, Internal, Confidential, and Restricted.", sec_src)
    a["Q133"] = v(
        "Employee information, financial information, project information, internal reports, and vendor information.",
        sec_src,
    )
    a["Q134"] = v(
        "Credentials, security configurations, sensitive personal information, security incident information, and certain source-code or infrastructure information.",
        sec_src,
    )
    a["Q135"] = v(
        "Accessed only when required, stored in approved systems, shared only with authorized users, and transmitted through approved channels; employees should verify recipients before sending sensitive information.",
        sec_src,
    )
    a["Q136"] = v(
        "Use authorized repositories, follow repository access controls, do not share source code externally without authorization, avoid committing credentials or secrets, and report accidentally exposed credentials immediately.",
        sec_src,
    )
    a["Q137"] = v(
        "Unusual sender addresses, unexpected attachments, urgent requests, requests for passwords, requests for financial information, and links leading to unfamiliar domains.",
        sec_src,
    )
    a["Q138"] = v("Report suspected incidents as soon as possible.", sec_src)
    a["Q139"] = v(
        "Incident detected → report incident → security assessment → containment → investigation → remediation → recovery → incident closure.",
        sec_src,
    )
    a["Q140"] = v(
        "Access should be revoked, including account deactivation, credential revocation, device recovery, repository/application access removal, and data access review.",
        sec_src,
    )

    # Q141-Q160 SRS
    a["Q141"] = v(
        "A centralized platform for real-time budget tracking, variance forecasting, invoice reconciliation, and financial scenario simulation across enterprise projects.",
        srs_src,
    )
    a["Q142"] = v("Project Alpha, Orion, Phoenix, and Atlas.", srs_src)
    a["Q143"] = v(
        "Real-time ledger tracking: ingest and display real-time budget utilization, YTD spend, and remaining balance for all active projects.",
        srs_src,
    )
    a["Q144"] = v(
        "Automatically flag projects exceeding 85% budget utilization or experiencing a burn-rate velocity more than 15% higher than baseline projection.",
        srs_src,
    )
    a["Q145"] = v("85% budget utilization.", srs_src)
    a["Q146"] = v("Burn-rate velocity more than 15% higher than baseline projection.", srs_src)
    a["Q147"] = v("$1,200,000 (client NexaCorp Industries).", srs_src)
    a["Q148"] = v("$850,000 (client Vanguard Tech Solutions).", srs_src)
    a["Q149"] = v("$2,100,000 (client Aegis Health Group).", srs_src)
    a["Q150"] = v("$500,000 (client GlobalLogistics Inc).", srs_src)
    a["Q151"] = v("Asynchronously ingest scanned PDF/PNG invoices via an OCR extraction pipeline.", srs_src)
    a["Q152"] = v("Vendor name, invoice ID, date, associated project, line items, and total amount.", srs_src)
    a["Q153"] = v(
        "Cross-reference extracted invoice items against internal policy rules (example given: travel expense caps against the $85/day Tier 1 meal allowance in the HR Policy).",
        srs_src,
    )
    a["Q154"] = v(
        "Provide an interactive client-side widget allowing users to manipulate monthly burn-rate multipliers and contingency reserves.",
        srs_src,
    )
    a["Q155"] = v("Projected completion cost vs. approved cap over remaining project timelines.", srs_src)
    a["Q156"] = v("Less than 800 ms (95th percentile).", srs_src)
    a["Q157"] = v("Less than 3.5 seconds per single-page invoice image.", srs_src)
    a["Q158"] = v("99.9% availability during business hours (08:00-20:00).", srs_src)
    a["Q159"] = v("AES-256 encryption at rest and TLS 1.3 in transit; RBAC with enterprise SSO (SAML 2.0 / OpenID Connect).", srs_src)
    a["Q160"] = v(
        "All manual adjustments, policy overrides, and budget line updates with timestamp and user ID, in an immutable append-only ledger.",
        srs_src,
    )

    # Q161-Q180 sprint minutes
    a["Q161"] = v("15-Feb-2026.", sprint_src)
    a["Q162"] = v("EMP011.", sprint_src)
    a["Q163"] = v("EMP002, EMP005, EMP009, EMP013, EMP014, and EMP016.", sprint_src)
    a["Q164"] = v(
        "Improve AI response accuracy; evaluate retrieval quality; complete backend API integration; improve frontend response handling; perform regression testing.",
        sprint_src,
    )
    a["Q165"] = v("The existing hybrid retrieval architecture will be retained.", sprint_src)
    a["Q166"] = v("Due 20-Feb-2026 (action item: run retrieval evaluation).", sprint_src)
    a["Q167"] = v("EMP002.", sprint_src)
    a["Q168"] = v(
        "Large documents may increase ingestion time; incorrect file version tracking may create duplicate vectors; additional validation is required for image-based knowledge sources.",
        sprint_src,
    )
    a["Q169"] = v("18-Feb-2026.", sprint_src)
    a["Q170"] = v("EMP021.", sprint_src)
    a["Q171"] = v("EMP021, EMP022, EMP023, EMP033, EMP034, and EMP047.", sprint_src)
    a["Q172"] = v(
        "Improve cloud infrastructure reliability; review security monitoring; validate Kubernetes deployment; improve incident response procedures; review infrastructure resource utilization.",
        sprint_src,
    )
    a["Q173"] = v(
        "Security monitoring will remain enabled for all production infrastructure, and high-severity security alerts must be reviewed by the Cyber Security team.",
        sprint_src,
    )
    a["Q174"] = v("EMP034 (review security alerts, due 22-Feb-2026).", sprint_src)
    a["Q175"] = v("22-Feb-2026.", sprint_src)
    a["Q176"] = v("EMP043.", sprint_src)
    a["Q177"] = v(
        "Improve machine-learning model performance; validate data-processing workflows; review computer-vision functionality; complete product validation; review user requirements.",
        sprint_src,
    )
    a["Q178"] = v("25-Feb-2026.", sprint_src)
    a["Q179"] = v("EMP039.", sprint_src)
    a["Q180"] = v(
        "Knowledge-base synchronization, security monitoring, cloud resource management, application testing, data quality, budget monitoring, and cross-functional resource allocation.",
        sprint_src,
    )

    # Q181-Q200 vendor
    a["Q181"] = v("₹7,650,000 (₹7.65 million).", vendor_src)
    a["Q182"] = v("Vertex Cloud Services.", vendor_src)
    a["Q183"] = v(
        "Cloud infrastructure and platform services: compute, cloud storage, network services, backup, infrastructure support, resource management, and technical support.",
        vendor_src,
    )
    a["Q184"] = v("₹2,400,000.", vendor_src)
    a["Q185"] = v("PRJ001 Project Alpha and PRJ002 Project Orion.", vendor_src)
    a["Q186"] = v("01-Jan-2025 to 31-Dec-2026.", vendor_src)
    a["Q187"] = v("SecureNet Solutions.", vendor_src)
    a["Q188"] = v(
        "Cyber security and security assessment services: vulnerability assessment, penetration testing, security reviews, consulting, incident-response assistance, and assessment reporting.",
        vendor_src,
    )
    a["Q189"] = v("PRJ002 Project Orion.", vendor_src)
    a["Q190"] = v("₹1,350,000.", vendor_src)
    a["Q191"] = v("DataCore Systems.", vendor_src)
    a["Q192"] = v(
        "Data platform and data processing services: data processing, storage, integration, pipeline support, technical consulting, and platform maintenance.",
        vendor_src,
    )
    a["Q193"] = v("PRJ001 Project Alpha and PRJ003 Project Phoenix.", vendor_src)
    a["Q194"] = v("₹1,800,000.", vendor_src)
    a["Q195"] = v("TechEquip Solutions.", vendor_src)
    a["Q196"] = v(
        "Hardware and IT equipment: laptop and monitor procurement, networking equipment, docking stations, replacement equipment, hardware maintenance, and warranty coordination.",
        vendor_src,
    )
    a["Q197"] = v("IT Operations.", vendor_src)
    a["Q198"] = v(
        "Vendor personnel must protect confidential business, technical, financial, and employee information accessed while providing services.",
        vendor_src,
    )
    a["Q199"] = v(
        "Valid invoice, contract reference, service confirmation, purchase documentation, and finance approval.",
        vendor_src,
    )
    a["Q200"] = v(
        "Service performance, contract utilization, cost, security compliance, business requirements, vendor performance, and renewal requirements.",
        vendor_src,
    )

    # Q201-Q220 incidents
    inc1, inc2, inc3, inc4, inc5 = (incidents[k] for k in ("INC001", "INC002", "INC003", "INC004", "INC005"))
    a["Q201"] = v(f"{inc1['Incident Type']}: {inc1['Description']}.", inc_src)
    a["Q202"] = v(inc1["Employee ID"], inc_src)
    a["Q203"] = v(inc1["Project ID"], inc_src)
    a["Q204"] = v(inc1["Severity"], inc_src)
    a["Q205"] = v(inc1["Detection Method"], inc_src)
    a["Q206"] = v(inc1["Assigned Team"], inc_src)
    a["Q207"] = v(inc1["Status"], inc_src)
    a["Q208"] = v(inc1["Resolution Date"], inc_src)
    a["Q209"] = v(f"{inc2['Incident Type']}: {inc2['Description']}.", inc_src)
    a["Q210"] = v(inc2["Employee ID"], inc_src)
    a["Q211"] = v(inc2["Project ID"], inc_src)
    a["Q212"] = v(inc2["Severity"], inc_src)
    a["Q213"] = v(inc2["Assigned Team"], inc_src)
    a["Q214"] = v(f"{inc3['Incident Type']}: {inc3['Description']}.", inc_src)
    a["Q215"] = v(inc3["Status"], inc_src)
    a["Q216"] = v(inc4["Employee ID"], inc_src)
    a["Q217"] = v(inc4["Incident Type"], inc_src)
    a["Q218"] = v(inc4["Project ID"], inc_src)
    a["Q219"] = v(f"{inc5['Incident Type']}: {inc5['Description']}.", inc_src)
    a["Q220"] = v(inc5["Assigned Team"], inc_src)

    # Cross-document Q221-Q290 — expected_sources are the actual KB files used
    a["Q221"] = v(
        f"EMP002 is {people['EMP002']['name']}, designation {people['EMP002']['designation']}; Project Alpha role is {alloc_by_emp['EMP002']['role']}.",
        dir_src + alloc_src,
    )
    a["Q222"] = v(
        f"EMP001 is {people['EMP001']['name']}, {people['EMP001']['designation']}; Project Alpha role is {alloc_by_emp['EMP001']['role']}.",
        dir_src + alloc_src,
    )
    a["Q223"] = v(
        f"EMP021 is in {people['EMP021']['department']}; Project Orion role is {alloc_by_emp['EMP021']['role']}.",
        dir_src + alloc_src,
    )
    a["Q224"] = v(
        f"EMP034's reporting manager is {alloc_by_emp['EMP034']['manager']} ({people[alloc_by_emp['EMP034']['manager']]['name']}, {people[alloc_by_emp['EMP034']['manager']]['designation']}).",
        alloc_src + dir_src,
        note="Source question text is truncated after \"manager's\". Answer uses the reporting-manager fields present in the KB.",
    )
    a["Q225"] = v(
        "; ".join(f"{r['emp']} ({people[r['emp']]['name']}) — {r['role']}" for r in ai_alpha) + ".",
        dir_src + alloc_src,
    )
    a["Q226"] = v(
        "; ".join(f"{r['emp']} ({people[r['emp']]['name']}) — {r['role']}" for r in orion_cyber) + ".",
        dir_src + alloc_src,
    )
    a["Q227"] = v(
        "; ".join(f"{r['emp']} ({people[r['emp']]['name']}) — {r['role']}" for r in phoenix_pm) + ".",
        dir_src + alloc_src,
    )
    a["Q228"] = v(
        "; ".join(f"{r['emp']} ({people[r['emp']]['name']}) — {r['role']}" for r in atlas_fin) + ".",
        dir_src + alloc_src,
    )
    a["Q229"] = v(
        "Project Alpha revised budget ₹5.10M (spent ₹3.42M, remaining ₹1.68M, utilization 67.06%). Executive sponsor is EMP001.",
        ppt_src,
    )
    a["Q230"] = v(
        "Project Orion revised budget ₹6.80M (spent ₹4.76M, remaining ₹2.04M, utilization 70.00%). Led by EMP021 with executive sponsorship from EMP001.",
        ppt_src,
    )
    a["Q231"] = v(
        "Project Alpha uses Python, Machine Learning, and NLP. Assigned employees: " + fmt_assigned(alpha) + ".",
        ppt_src + alloc_src,
        note="Question text is truncated after \"which employees\". Answer lists Alpha technologies and all Alpha assignees from the allocation register.",
    )
    a["Q232"] = v(
        "Project Orion uses Kubernetes and cloud security tools. Assigned employees: " + fmt_assigned(orion) + ".",
        ppt_src + alloc_src,
        note="Question text is truncated after \"which employees are\". Answer lists Orion technologies and all Orion assignees.",
    )
    a["Q233"] = v(
        "The portfolio states AI technologies are integral to Projects Alpha and Phoenix. Alpha AI-engineering project roles: "
        + "; ".join(f"{r['emp']} {r['role']}" for r in ai_alpha)
        + ". Phoenix AI-engineering project roles: "
        + "; ".join(
            f"{r['emp']} {r['role']}"
            for r in phoenix
            if r["emp"] in people and people[r["emp"]]["department"] == "AI Engineering"
        )
        + ".",
        ppt_src + alloc_src + dir_src,
    )
    a["Q234"] = v(
        "Project Atlas has the highest utilization (77.01%). Financial oversight is by EMP039.",
        ppt_src,
        note="Question text is truncated after \"financial oversight\". Portfolio names EMP039 for Atlas finance oversight.",
    )
    a["Q235"] = v(
        "Aarav Sharma is in AI Engineering, which the floor map places on Floor 2, Room 201.",
        dir_src + floor_src,
    )
    a["Q236"] = v(
        "Cyber Security is on Floor 3 (SOC Room 301). Employees: " + names(people, by_dept["Cyber Security"]) + ".",
        floor_src + dir_src,
        note="Question text is truncated after \"which employees belong\". Answer lists all Cyber Security employees from the directory.",
    )
    a["Q237"] = v(
        "Finance is on Floor 1 (Finance Director Room 106). Finance Director is Rohit Mahajan (EMP039).",
        floor_src + dir_src,
    )
    a["Q238"] = v(
        "AI Engineering is Floor 2, Room 201. VP – AI & Research is Aarav Sharma (EMP001).",
        floor_src + dir_src,
    )
    a["Q239"] = v(
        "The HR Handbook says the Employee Directory is authoritative for employee name, official email, department, designation, phone number, office floor, and joining date.",
        hr_src,
        note="Question text is truncated after \"provides,\". Answer uses the handbook Employee Directory list.",
    )
    a["Q240"] = v(
        "EMP028 is Human Resources, designation HR Director. The handbook identifies Human Resources as owner of the handbook and related HR processes.",
        dir_src + hr_src,
        note="Question text is truncated after \"what does the\". Answer uses EMP028 directory fields plus handbook HR ownership.",
    )
    a["Q241"] = v(
        "Annual leave entitlement is 24 days per calendar year. The HR Handbook says specific leave entitlement values are in the dedicated leave policy.",
        leave_src + hr_src,
        note="Question text is truncated after \"where does the HR Handbook say\".",
    )
    a["Q242"] = v(
        "Up to 12 unused annual leave days may be carried forward. The handbook says leave is governed by the Global Leave & Time-Off Policy and that employees should refer to that policy for entitlement values.",
        leave_src + hr_src,
        note="Question text is truncated after \"about leave\".",
    )
    a["Q243"] = v(
        "Employees assigned to projects should communicate important responsibilities to their project team before taking planned leave, and may need to coordinate coverage with their reporting manager for critical activities.",
        leave_src,
        note="Question text is truncated after \"when they have\".",
    )
    a["Q244"] = v(
        "The leave policy identifies employees by Employee ID in the Employee Directory and states project assignments (project, allocation, reporting manager) are in Employee_Project_Allocation.xlsx; it is also connected to the HR Handbook and organization chart.",
        leave_src,
    )
    a["Q245"] = v(
        "The handbook and security policy apply to all employees including EMP001: protect accounts and systems, use strong passwords, never share credentials, lock unattended workstations, report suspicious activity, follow the IT Security Policy, and use systems only for authorized purposes.",
        hr_src + sec_src,
        note="Question text is truncated after \"according to the employee\". No EMP001-specific extra security duties are listed beyond general employee obligations.",
    )
    a["Q246"] = v("Immediately report suspected credential compromise.", sec_src)
    a["Q247"] = v(
        "Access should be revoked: account deactivation, credential revocation, device recovery, repository and application access removal, and data access review.",
        sec_src,
    )
    a["Q248"] = v(
        "The security policy states the Employee Directory and project allocation records provide employee and project information used to support appropriate access decisions.",
        sec_src,
    )
    a["Q249"] = v(
        "Follow the security incident process: detect, report, assess, contain, investigate, remediate, recover, and close. INC001 is a High-severity Suspicious Login already recorded as Resolved on 13-Feb-26.",
        sec_src + inc_src,
    )
    a["Q250"] = v(
        f"{inc1['Employee ID']} ({people[inc1['Employee ID']]['name']}); {inc1['Incident Type']}: {inc1['Description']}.",
        inc_src + dir_src,
    )
    high = [i for i in incidents.values() if i["Severity"].lower() == "high"]
    a["Q251"] = v(
        "High-severity incidents: "
        + "; ".join(f"{i['Incident ID']} on {i['Project ID']}" for i in high)
        + " (PRJ001 Project Alpha and PRJ002 Project Orion).",
        inc_src,
    )
    cyber_inc = [i["Incident ID"] for i in incidents.values() if i["Assigned Team"] == "Cyber Security"]
    a["Q252"] = v(", ".join(cyber_inc) + ".", inc_src)
    investigating = [i["Incident ID"] for i in incidents.values() if i["Status"].lower() == "investigating"]
    a["Q253"] = v(", ".join(investigating) + ".", inc_src)
    a["Q254"] = v(
        ", ".join(sorted({i["Detection Method"] for i in incidents.values()})) + ".",
        inc_src,
    )
    a["Q255"] = v(
        "Alpha sprint review covered retrieval quality, backend API integration, frontend knowledge-base interaction, and QA of multi-source queries. Project Alpha is the AI software development project (Python, ML, NLP) with revised budget ₹5.10M.",
        sprint_src + ppt_src,
        note="Question text is truncated after \"what is Project\".",
    )
    a["Q256"] = v(
        "Orion uses Kubernetes and cloud security tools. Sprint objectives: improve cloud reliability, review security monitoring, validate Kubernetes deployment, improve incident response, and review infrastructure utilization.",
        ppt_src + sprint_src,
        note="Question text is truncated after \"Orion sprint\".",
    )
    a["Q257"] = v(
        "Atlas risks: shorter timeline requiring careful resource planning; additional application changes could affect completion; additional expenditure requires budget monitoring. Budget utilization is 77.01%.",
        sprint_src + ppt_src,
    )
    a["Q258"] = v(
        "Sprint minutes cover Projects Alpha, Orion, Phoenix, and Atlas, which are the same four active projects in the portfolio.",
        sprint_src + ppt_src,
        note="Question text is truncated after \"included in\".",
    )
    a["Q259"] = v("Vertex Cloud Services (CNT001) and DataCore Systems (CNT003).", vendor_src)
    a["Q260"] = v("Vertex Cloud Services (CNT001) and SecureNet Solutions (CNT002).", vendor_src)
    a["Q261"] = v("PRJ001 Project Alpha and PRJ003 Project Phoenix.", vendor_src)
    a["Q262"] = v("₹4,200,000 (CNT001 ₹2,400,000 + CNT003 ₹1,800,000).", vendor_src)
    a["Q263"] = v("SecureNet Solutions (CNT002).", vendor_src)
    a["Q264"] = v("Vertex Cloud Services (CNT001).", vendor_src)
    a["Q265"] = v(
        "Vendor personnel must follow applicable organizational security requirements, restrict access to authorized personnel, not share credentials, protect confidential information, and report security incidents through the approved process.",
        vendor_src + sec_src,
    )
    a["Q266"] = v(
        "Security policy: third-party users should only receive access necessary for approved responsibilities; vendor access must be authorized, limited in scope, reviewed periodically, and removed when no longer required. Vendor contracts require the same access, confidentiality, and incident-reporting controls.",
        sec_src + vendor_src,
        note="Question text is truncated after \"what does the\".",
    )
    a["Q267"] = v(
        "Vendor access should be removed when no longer required; termination activities include revoking vendor access and removing vendor accounts.",
        sec_src + vendor_src,
    )
    a["Q268"] = v(
        "Vendor personnel must protect confidential business, technical, financial, and employee information accessed while providing services.",
        vendor_src,
    )
    a["Q269"] = v(
        "FR-02.3 Policy Compliance Audit: cross-reference extracted invoice items against internal policy rules (example: travel expense caps vs $85/day Tier 1 meal allowance in the HR Policy).",
        srs_src,
        note="Question text is truncated after \"checking invoice\". The $85/day figure is stated in the SRS; it is not present in the current HR handbook.",
    )
    a["Q270"] = v(
        "The SRS references a $85/day Tier 1 meal allowance travel-expense cap and names the HR Policy as the policy source. The current HR handbook lists expense documentation requirements but does not state the $85/day figure.",
        srs_src + hr_src,
        note="Question text is truncated after \"which policy source\".",
    )
    a["Q271"] = v(
        "SRS covers Alpha, Orion, Phoenix, and Atlas with baseline budgets $1,200,000 / $850,000 / $2,100,000 / $500,000. The portfolio uses different revised INR budgets ₹5.10M / ₹6.80M / ₹5.45M / ₹3.35M. Both sets are recorded in the KB and are not the same figures.",
        srs_src + ppt_src,
        note="Question text is truncated after \"baseline budgets\".",
    )
    a["Q272"] = v("Project Atlas at 77.01%.", ppt_src)
    a["Q273"] = v(
        "FR-01.1 real-time budget utilization, YTD spend, and remaining balance; FR-01.2 alerts above 85% utilization or burn-rate >15% over baseline.",
        srs_src,
    )
    a["Q274"] = v("Project Alpha, Orion, Phoenix, and Atlas.", srs_src + ppt_src)
    a["Q275"] = v(
        "Participants EMP002 Ananya Reddy (Senior AI Engineer / AI Lead), EMP005 Aditya Rao (NLP Engineer), EMP009 Rohan Deshmukh (LLM Engineer), EMP013 Siddharth Kapoor (Backend Engineer), EMP014 Priya Shetty (Frontend Engineer), EMP016 Sneha Choudhary (QA Engineer). Meeting lead EMP011 Arjun Verma (Engineering Manager).",
        sprint_src + dir_src + alloc_src,
        note="Question text is truncated after \"employee\".",
    )
    a["Q276"] = v(
        "Participants EMP021 Harsh Vardhan (Cloud Architect), EMP022 Pooja Naik (DevOps Engineer), EMP023 Vivek Sinha (Site Reliability Engineer), EMP033 Tanmay Kulshreshtha (Security Manager), EMP034 Ritu Agarwal (SOC Analyst), EMP047 Pranav Shekhar (IT Support Lead).",
        sprint_src + dir_src,
        note="Question text is truncated after \"and what\".",
    )
    a["Q277"] = v("EMP043 Dhruv Kapoor, VP – Product.", sprint_src + dir_src)
    a["Q278"] = v("EMP039 Rohit Mahajan, Finance Director.", sprint_src + dir_src)
    a["Q279"] = v(
        "Executive sponsor EMP001 Aarav Sharma, designation VP – AI & Research, allocated 20% as Executive Sponsor on Project Alpha.",
        ppt_src + dir_src + alloc_src,
        note="Question text is truncated after \"and\".",
    )
    a["Q280"] = v(
        "Orion assignees: "
        + "; ".join(
            f"{r['emp']} ({people[r['emp']]['name'] if r['emp'] in people else 'not in Employee_Directory.xlsx'}, "
            f"{people[r['emp']]['department'] if r['emp'] in people else 'department unknown'}) — {r['role']}"
            for r in orion
        )
        + ".",
        alloc_src + dir_src,
        note="Question text is truncated after \"and what\". EMP050 is on Orion in allocation but is not in Employee_Directory.xlsx.",
    )
    a["Q281"] = v(
        "; ".join(
            f"{r['emp']} ({people[r['emp']]['name']}) — {r['role']}"
            for r in orion_cyber
        )
        + ".",
        dir_src + alloc_src,
        note="Question text is truncated after \"and what\".",
    )
    a["Q282"] = v(
        "Atlas finance assignees EMP039–EMP042; team lead is EMP039 Rohit Mahajan (Finance Director, 25% allocation). Atlas utilization is 77.01%.",
        alloc_src + dir_src + ppt_src,
        note="Question text is truncated after \"what is\".",
    )
    a["Q283"] = v(
        "Vertex Cloud Services (CNT001) supports Project Alpha cloud infrastructure. Security requirements: restrict access to authorized personnel, do not share credentials, report incidents through the approved process, and follow applicable security requirements.",
        vendor_src,
        note="Question text is truncated after \"what security\".",
    )
    a["Q284"] = v(
        f"{inc1['Employee ID']} {people[inc1['Employee ID']]['name']}, {people[inc1['Employee ID']]['designation']} / {alloc_by_emp[inc1['Employee ID']]['role']}; project {inc1['Project ID']} Project Orion.",
        inc_src + dir_src + alloc_src,
    )
    a["Q285"] = v(
        "Alpha revised budget ₹5.10M; executive sponsor EMP001; Engineering Manager EMP011.",
        ppt_src,
        note="Question text is truncated after \"Engineering Manager,\".",
    )
    a["Q286"] = v(
        "Orion is the secure cloud infrastructure project; security monitoring must remain enabled and high-severity alerts reviewed by Cyber Security. SecureNet Solutions (CNT002) provides cyber security services; Vertex Cloud Services (CNT001) provides cloud infrastructure.",
        ppt_src + sprint_src + vendor_src,
        note="Question text is truncated after \"which vendor provides\".",
    )
    a["Q287"] = v(
        "Phoenix assignees: "
        + "; ".join(
            f"{r['emp']} ({people[r['emp']]['name']}, {people[r['emp']]['department']}) — {r['role']}"
            for r in phoenix
        )
        + ".",
        alloc_src + dir_src,
        note="Question text is truncated after \"what departments are\".",
    )
    a["Q288"] = v(
        "Sprint risks include ingestion/duplicate-vector issues (Alpha), cloud cost and unresolved security alerts (Orion), model-validation/data-quality delays (Phoenix), and Atlas schedule/budget pressure. Portfolio governance emphasizes risk management and budget control; security incidents must follow security procedures.",
        sprint_src + ppt_src,
        note="Question text is truncated after \"how do they relate to\".",
    )
    a["Q289"] = v(
        "Employee identity: Employee_Directory.xlsx. Project assignment/role: project_allocation.xlsx. Location: floor_plan.png plus directory floor. HR/leave/security rules: hr handbook.pdf, leave__policy.pdf, security policy.pdf. Incidents: incident_log.csv. Project finance: Project Portfolio.pptx and Software Requirements Specification.docx. Vendors: vendor_contract.docx. Sprint status: Sprint_Meeting_Minutes.md.",
        [
            "Employee_Directory.xlsx",
            "project_allocation.xlsx",
            "floor_plan.png",
            "hr handbook.pdf",
            "leave__policy.pdf",
            "security policy.pdf",
            "incident_log.csv",
            "Project Portfolio.pptx",
            "Software Requirements Specification.docx",
            "vendor_contract.docx",
            "Sprint_Meeting_Minutes.md",
        ],
        note="Question text is truncated after \"identity,\". Answer lists the KB sources that actually exist for those topics.",
    )
    a["Q290"] = v(
        "Use project_allocation.xlsx for project, role, allocation, and reporting manager; Employee_Directory.xlsx for name/department/designation; Project Portfolio.pptx for budget/tech; Sprint_Meeting_Minutes.md for sprint status; vendor_contract.docx for vendors; incident_log.csv for incidents.",
        alloc_src + dir_src + ppt_src + sprint_src + vendor_src + inc_src,
        note="Question text is truncated after \"employee's project,\".",
    )
    return a


def main() -> None:
    dataset = json.loads(DATASET.read_text(encoding="utf-8"))
    people = load_directory()
    alloc = load_allocation()
    incidents = load_incidents()
    answers = build_answers(people, alloc, incidents)
    missing = [q["id"] for q in dataset["questions"] if q["id"] not in answers]
    extra = sorted(set(answers) - {q["id"] for q in dataset["questions"]})
    if missing or extra:
        raise SystemExit(f"ID mismatch missing={missing} extra={extra}")

    verified = unans = 0
    for q in dataset["questions"]:
        upd = answers[q["id"]]
        q["ground_truth"] = upd["ground_truth"]
        q["ground_truth_status"] = upd["ground_truth_status"]
        q["expected_sources"] = upd["expected_sources"]
        q["is_unanswerable"] = upd["ground_truth_status"] != VERIFIED
        if upd.get("ground_truth_note"):
            q["ground_truth_note"] = upd["ground_truth_note"]
        else:
            q.pop("ground_truth_note", None)
        q["category"] = (
            "Cross-Document"
            if q.get("cross_document")
            else SOURCE_CATEGORIES[upd["expected_sources"][0]]
        )
        if upd["ground_truth_status"] == VERIFIED:
            verified += 1
        else:
            unans += 1

    dataset["metadata"]["ground_truth_verified"] = datetime.utcnow().strftime("%Y-%m-%d")
    dataset["metadata"]["verified_count"] = verified
    dataset["metadata"]["not_answerable_count"] = unans
    dataset["metadata"]["note"] = (
        "This dataset is for evaluation only and must NOT be indexed into Pinecone or BM25. "
        "Ground truth is derived only from knowledge_base/ documents and must never be sent to RAG."
    )
    DATASET.write_text(json.dumps(dataset, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    leftover = sum(1 for q in dataset["questions"] if str(q.get("ground_truth") or "").strip().upper() == "TO_BE_VERIFIED")
    print(f"questions={len(dataset['questions'])} verified={verified} unanswerable={unans} leftover_TO_BE_VERIFIED={leftover}")


if __name__ == "__main__":
    main()
