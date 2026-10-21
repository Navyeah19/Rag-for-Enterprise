# Sprint Meeting Minutes

*Querya Technologies Pvt. Ltd. \| Consolidated project record and
change-impact addendum* \> Document type: Project Management Record \|
Owner: Project Management Office \| Review period: 2026 \|
Classification: Internal \## 1. Record purpose and interpretation These
minutes summarize project discussions, decisions, action items and risks
recorded for Projects Alpha, Orion, Phoenix and Atlas during February
2026. The record is evidence of what was discussed and assigned at those
meetings; it is not proof that every action was completed unless the
action table explicitly marks it completed. This revision adds a
structured change-impact register so proposed requirement, staffing,
infrastructure, security or budget changes can be traced to the relevant
meeting decisions. The source meeting dates and participant identifiers
are preserved. \## 2. Meeting MTG-001 --- Project Alpha Meeting date:
15-Feb-2026. Type: Sprint Review. Meeting lead: EMP011. Participants
listed in the source include EMP002 (AI Lead), EMP005 (NLP Engineer),
EMP009 (LLM Engineer), EMP013 (Backend Engineer), EMP014 (Frontend
Engineer) and EMP016 (QA Engineer). Sprint objectives were to improve AI
response accuracy, evaluate retrieval quality, complete backend API
integration, improve frontend response handling and perform regression
testing. The AI team reported retrieval-quality improvements; backend
reported API integration completion; frontend completed knowledge-base
interface improvements; QA identified edge cases involving multi-source
queries and document synchronization. \## 3. Project Alpha decisions and
actions Decisions: retain the existing hybrid retrieval architecture;
perform retrieval evaluation before the next release; include
multi-source queries in regression testing; automatically re-index
modified knowledge-base files; and prevent duplicate chunks during
re-indexing. Actions: run retrieval evaluation --- EMP002, due
20-Feb-2026, In Progress; complete API testing --- EMP013, due
19-Feb-2026, Completed; fix UI issues --- EMP014, due 21-Feb-2026, In
Progress; execute regression tests --- EMP016, due 22-Feb-2026, Pending.
Risks recorded were longer ingestion time for large documents, duplicate
vectors from incorrect version tracking and additional validation for
image-based knowledge sources. \## 4. Change-impact implications from
MTG-001 A proposed retrieval change should be checked against hybrid
retrieval, multi-source regression tests, automatic re-indexing,
duplicate-chunk prevention and image validation. These are confirmed
dependencies because they are explicitly recorded in the decisions or
risks. The minutes do not specify a backup QA owner or a release-signoff
substitute for EMP016; if that person becomes unavailable, the
responsible project owner must identify and approve coverage. The action
status "Pending" must not be rewritten as complete without new evidence.
Any new action should have a named owner, due date, status and
verification evidence.

Sprint Meeting Minutes --- continued \## 5. Meeting MTG-002 --- Project
Orion Meeting date: 18-Feb-2026. Type: Sprint Planning. Meeting lead:
EMP021. Participants include EMP021 (Cloud Architect), EMP022 (DevOps
Engineer), EMP023 (Site Reliability Engineer), EMP033 (Security
Manager), EMP034 (SOC Analyst) and EMP047 (IT Support Lead). Objectives
included cloud reliability, security monitoring, Kubernetes deployment
validation, incident response and infrastructure utilization. The cloud
engineering team reviewed performance and utilization; DevOps reported
deployment workflow improvements; Security reviewed monitoring alerts
and confirmed that high-severity incidents require immediate
investigation; IT Support reported improved infrastructure-support
procedures. \## 6. Project Orion decisions and actions Decisions: keep
security monitoring enabled for production infrastructure; route
high-severity security alerts to Cyber Security for review; require
infrastructure changes to follow the approved deployment process; and
perform regular backup verification. Actions: review cloud utilization
--- EMP021, due 24-Feb-2026, In Progress; validate deployment pipeline
--- EMP022, due 23-Feb-2026, Completed; review security alerts ---
EMP034, due 22-Feb-2026, In Progress; verify infrastructure backups ---
EMP047, due 25-Feb-2026, Pending. Risks include higher cloud costs as
utilization increases, unresolved alerts needing investigation and
additional testing for infrastructure changes. \## 7. Change-impact
implications from MTG-002 Changes to production infrastructure should be
reviewed against the deployment process, security monitoring,
high-severity alert routing and backup verification. Cloud-utilization
changes may affect operating costs, but the minutes do not quantify the
increase. Unresolved security alerts should remain unresolved until the
incident record supplies a verified status. The minutes do not authorize
bypassing the deployment process to meet a schedule. If a proposed
vendor or platform change affects monitoring or backup services,
Procurement, Cloud Engineering, Security and the system owner should
validate the actual dependency before the impact is marked confirmed.
\## 8. Incident and escalation traceability For incident-related
analysis, use the incident log as the record of incident ID, severity,
status, assigned team and resolution information. Meeting minutes
provide portfolio context but are not a substitute for the incident log.
A statement that high-severity alerts require Cyber Security review is a
meeting decision; it does not establish that every incident has been
assigned to Cyber Security or that every incident is closed. A
change-impact report should cite both the decision and the
incident-specific record where applicable, and explain any disagreement
between them.

Sprint Meeting Minutes --- continued \## 9. Meeting MTG-003 --- Project
Phoenix Meeting date: 22-Feb-2026. Type: Product Sprint Review. Meeting
lead: EMP043. Participants include EMP002 (AI Lead), EMP003 (ML
Engineer), EMP004 (Data Scientist), EMP006 (Computer Vision Engineer),
EMP044 (Senior Product Manager), EMP045 (Product Owner) and EMP046
(Business Analyst). Objectives were to improve ML model performance,
validate data-processing workflows, review computer-vision
functionality, complete product validation and review user requirements.
The ML team evaluated model performance; Data Science identified
additional data-quality checks; Computer Vision completed testing of the
current image-processing workflow; and Product reviewed requirements and
prioritized development. \## 10. Project Phoenix decisions and actions
Decisions: complete additional model validation before production
release; add data-quality checks; review product requirements before the
next sprint; and perform additional testing of computer-vision
functionality. Actions: complete model evaluation --- EMP003, due
28-Feb-2026, In Progress; review data quality --- EMP004, due
26-Feb-2026, In Progress; complete image testing --- EMP006, due
27-Feb-2026, Pending; prioritize product requirements --- EMP045, due
25-Feb-2026, Completed. Risks include an extended testing schedule,
additional preprocessing caused by data-quality issues and requirements
changing during validation. \## 11. Change-impact implications from
MTG-003 A model or image-processing change should be checked against
validation evidence, data-quality checks, image testing and requirement
review. If requirements change after validation, previously completed
tests may no longer cover the proposed behavior; the impact report
should identify the tests requiring review rather than claim all tests
must be rerun without analysis. The minutes do not define model
acceptance thresholds or the production release approver. Those details
remain open unless supported by the SRS or another approved procedure.
"In Progress" and "Pending" are not evidence of successful completion.
\## 12. Testing and data quality dependencies The recorded actions
demonstrate that model evaluation, data-quality review and image testing
are distinct activities with different owners. A proposed change to data
extraction may affect both data-quality validation and downstream model
evaluation. A change to image processing may affect image tests and data
ingestion. These are plausible dependencies that should be verified
against technical architecture and test records. The impact analyzer
should preserve the distinction between meeting-record evidence and
inferred technical relationships, and should not create a new owner or
due date without authorization.

Sprint Meeting Minutes --- continued \## 13. Meeting MTG-004 --- Project
Atlas Meeting date: 25-Feb-2026. Type: Project Review. Meeting lead:
EMP039. Participants include EMP019 (Software Engineer), EMP020 (UI
Engineer), EMP039 (Finance Director), EMP040 (Financial Analyst), EMP041
(Budget Analyst) and EMP042 (Accounts Manager). Objectives were to
review application development, validate UI improvements, review
expenditure, monitor remaining budget and prepare final testing. The
software team reviewed development progress, the UI team presented
interface improvements and Finance reviewed expenditure against the
approved budget. The minutes state that Atlas had higher budget
utilization than other active projects because it had an earlier planned
completion date. \## 14. Project Atlas decisions and actions Decisions:
complete application testing before final release; continue reviewing
expenses against the revised budget; require appropriate approval for
additional expenditure; and prioritize final activities according to the
June 2026 completion target. Actions: complete application testing ---
EMP019, due 05-Mar-2026, In Progress; finalize UI improvements ---
EMP020, due 03-Mar-2026, In Progress; review project expenditure ---
EMP040, due 01-Mar-2026, Completed; review remaining budget --- EMP041,
due 02-Mar-2026, Completed. Risks include careful resource planning due
to the shorter timeline, schedule impact from additional application
changes and the need to monitor additional expenditure. \## 15.
Portfolio-level observations Cross-project coordination areas recorded
in the source include knowledge-base synchronization, security
monitoring, cloud resource management, application testing, data
quality, budget monitoring and cross-functional resource allocation.
Portfolio decisions retain the existing project reporting structure,
require project-level risk review during sprint meetings, continue
resource tracking through the project allocation register, monitor
expenditure against approved and revised budgets, and route security
incidents through established procedures. These decisions provide
cross-project context but do not replace project-specific approvals or
source records. \## 17. Scenario handling and escalation When a key
employee is unavailable, the analyst should identify that person's
recorded actions and responsibilities, then state whether a backup is
documented. These minutes list EMP016 as owner of a pending
regression-test action but do not identify a substitute. The system must
not infer release approval authority from the title "QA Engineer." When
a milestone slips, compare the affected action, due date, dependent
activities and approved project schedule; the minutes alone may not
establish the full dependency chain. When expenditure increases, check
the approved budget and approval process before recommending a
commitment. In every case, distinguish documented facts from a proposed
response. \## 18. Record quality, evidence and closure Action status
should be updated only from an authoritative project record or verified
owner confirmation. A completed action should have evidence such as a
test report, deployment record, approved budget review or signed
decision where the organization requires it. Meeting minutes may be
corrected through a controlled revision, with the correction recorded
rather than silently overwriting historical facts. A change-impact
report should cite meeting ID, date, section and action row when
available. It should not invent attendance, decisions, completion dates
or risk probabilities.

Sprint Meeting Minutes --- continued \## 16. Cross-project change-impact
register For each proposed change, capture: change ID; project(s)
affected; source meeting or requirement; current state; proposed state;
direct evidence; inferred impacts; risk rationale; action owner; due
date; status; and validation result. Link retrieval changes to Alpha's
indexing and regression decisions; infrastructure changes to Orion's
deployment, monitoring and backup decisions; model/data/image changes to
Phoenix's validation actions; and schedule/budget changes to Atlas's
testing and expenditure controls. Cross-project effects should be
reported only where evidence supports them. If a dependency is
uncertain, mark it for owner confirmation rather than presenting it as
fact. \## 19. Acceptance checklist for future meeting records Each new
set of minutes should include meeting ID, project ID, date, meeting
type, lead, participants, objectives, discussion, decisions, actions
with owner/due date/status, risks, related documents and next review.
Change decisions should include the previous and proposed state, reason,
approval owner, effective date, impacted deliverables, tests and
rollback/contingency plan where applicable. Open items must remain
visible until resolved. This revised record consolidates the original
meeting content and adds change-impact traceability guidance; it does
not imply that previously pending actions have changed status. \## 20.
Follow-up ownership and evidence standards At each review, owners should
report the latest status, blockers, evidence of completion and any
change to the expected delivery date. A change to an action owner must
be approved by the project lead and reflected in the action history.
Where an action depends on another team, record the dependency and
confirm acceptance with that team. Evidence may include test results,
deployment records, approved budget reviews, incident updates or a
signed decision. If evidence is unavailable, the action remains
unverified rather than being marked complete based on a verbal
assumption. These controls help the impact analyzer identify schedule
risk without inventing dependencies. \## 20. Change decision and
follow-up record A decision record should link back to the original
meeting ID and state what changed, why, who approved it, which project
or deliverable is affected, what actions were created and how closure
will be verified. If a due date or owner changes, preserve the previous
value in the history. If a risk is accepted, record the decision-maker
and rationale; do not remove the risk from the record merely because it
was discussed. The project manager should confirm closure from evidence,
not from an inferred model answer. \## 21. Next review and status
discipline The next portfolio review should evaluate project progress,
budget utilization, resource allocation, security incidents, technical
risks, outstanding action items and upcoming milestones, as recorded in
the original minutes. New review notes should clearly separate current
status from historical status. The status values in these minutes are
preserved from the source record and should not be updated without fresh
evidence. This working revision adds traceability guidance and does not
replace the project-management system or approve changes to the recorded
actions.
