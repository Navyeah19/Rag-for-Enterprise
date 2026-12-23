# Second-stage RAG retrieval trace

Live trace against the configured Pinecone index and CrossEncoder. Intermediate candidate bodies show up to 1,200 characters per chunk; the final context below each test is complete. Scores and IDs are exact.

## Test 1 — Security

**Original query**

Suppose a new high-severity unauthorized-access incident occurs while another high-severity incident is still under investigation. Determine the recommended immediate response, escalation priorities, responsible team, and information that must be recorded. Use both the security policy and incident_log.csv. Cite the exact source records and distinguish documented procedures from recommendations.

**Extracted metadata filter:** `None`

**Planner steps**

```json
{
  "tools": [
    "hybrid_retrieval"
  ],
  "steps": [
    {
      "step": 1,
      "tool": "hybrid_retrieval",
      "query": "Suppose a new high-severity unauthorized-access incident occurs while another high-severity incident is still under investigation. Determine the recommended immediate response, escalation priorities, responsible team, and information that must be recorded. Use both the security policy and incident_log.csv. Cite the exact source records and distinguish documented procedures from recommendations.",
      "purpose": "Execute hybrid vector and BM25 retrieval with RRF and Cross-Encoder reranking"
    }
  ],
  "search_queries": [
    "Suppose a new high-severity unauthorized-access incident occurs while another high-severity incident is still under investigation. Determine the recommended immediate response, escalation priorities, responsible team, and information that must be recorded. Use both the security policy and incident_log.csv. Cite the exact source records and distinguish documented procedures from recommendations."
  ],
  "needs_follow_up": false,
  "reasoning": "Heuristic multi-step plan with 1 step(s) based on query requirements."
}
```

**Query expansions**

- `security_policy`: security policy
- `incident_records`: incident log severity status assigned team resolution
- `employee_responsibilities`: employee responsibilities reporting suspected security incidents; IT Service Desk incident security escalation priority handoff communication procedure

### Search pass: original

**Query:** Suppose a new high-severity unauthorized-access incident occurs while another high-severity incident is still under investigation. Determine the recommended immediate response, escalation priorities, responsible team, and information that must be recorded. Use both the security policy and incident_log.csv. Cite the exact source records and distinguish documented procedures from recommendations.

### Pinecone dense top 8 (8 returned)

1. `03_IT_Information_Security_Policy_Revised.pdf` | id `4c03a9c28695b000b4cafa1e4c4741066d8de0b3b53d0bf70e45dce712380f60` | semantic_rank=1, semantic_score=0.690710068
```text
incidents may include suspected account compromise, malware, lost or stolen devices, unauthorized access, accidental disclosure, suspicious email, exposed credentials or unusual system activity. Employees should report suspected incidents as soon as possible through the designated process. The general response sequence is detection, reporting, security assessment, containment, investigation, remediation, recovery and closure. Incident-specific records are maintained separately in Incident_Report_Log.csv and may contain incident ID, date, employee ID, category, severity, description, status, assigned security personnel, resolution and closure date. An analysis must not claim remediation is complete when the incident record says it is investigating or unresolved.
```

2. `security policy.pdf` | id `d0eba7c634f04c795706cb706bf285a429202fc4d2b214d203c0102af7725b66` | semantic_rank=2, semantic_score=0.642454088
```text
credentials • Unusual system activity Employees should report suspected incidents as soon as possible. Incident records are maintained separately in: Incident_Report_Log.csv 18. Incident Response Security incidents may follow this general process: Incident detected ↓
```

3. `security policy.pdf` | id `05599b4c751095a88f7ab748c202248f2d2e3f0ae5e5536c22e4657c973172b2` | semantic_rank=3, semantic_score=0.64213717
```text
7 Report incident ↓ Security assessment ↓ Containment ↓ Investigation ↓ Remediation ↓ Recovery ↓ Incident closure The security team may request additional information from employees involved in an incident. 19. Security Incident Records Incident records may contain: • Incident ID • Date • Employee ID • Incident category • Severity • Description • Status • Assigned security personnel • Resolution • Closure date The Incident_Report_Log.csv provides the incident-specific records. 20. Employee Responsibilities
```

4. `05_Sprint_Meeting_Minutes_Revised.md` | id `5b68d4896de51a165ca280104c8d3205b049401d703b8ea8e22cf250b2f83fe1` | semantic_rank=4, semantic_score=0.624844909
```text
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
```

5. `incident_log.csv` | id `d7e31d3b50114c51d1b965cc988738cb3311e88fd378805a43af3180bcadadd9` | semantic_rank=5, semantic_score=0.590256691
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC003
Employee ID: EMP013
Project ID: PRJ001
Incident Date: 04-Mar-26
Incident Type: Access Violation
Severity: High
Description: Unauthorized access attempt detected on an internal service
Detection Method: Security Monitoring
Assigned Team: Cyber Security
Status: Investigating
Resolution Date: —
Sheet: incident_log
```

6. `incident_log.csv` | id `705ec70d9c9aa1837fdcb27db29a2be660e9f05a06cb09b8834236290c917155` | semantic_rank=6, semantic_score=0.565541
```text
Incident Log - Incident_Log

Columns
• Incident ID
• Employee ID
• Project ID
• Incident Date
• Incident Type
• Severity
• Description
• Detection Method
• Assigned Team
• Status
• Resolution Date

Sheet: incident_log
```

7. `security policy.pdf` | id `6e6fad8a6e5b22ddd5317f2a9cf3783e8e95c2d9de851835830ec71814835b5b` | semantic_rank=7, semantic_score=0.530299067
```text
6 • Malware • Vulnerabilities • Data leakage • Compatibility problems • Unauthorized access Employees should contact IT Support when software installation requires elevated privileges. 16. Security Updates Operating systems, applications, and security software should be maintained with appropriate security updates. Employees should not intentionally disable security updates or endpoint protection without authorization. 17. Security Incidents A security incident may include: • Suspected account compromise • Malware infection • Lost or stolen device • Unauthorized access • Accidental data disclosure • Suspicious email • Exposed credentials • Unusual system activity Employees should report suspected incidents as soon as possible. Incident records are maintained separately in:
```

8. `03_IT_Information_Security_Policy_Revised.pdf` | id `31d76e3a576ce52cb47a82e83517b35db9151d9fa0af5dd87f708305d5b443f7` | semantic_rank=8, semantic_score=0.525903583
```text
the exact evidence, source version, section or row, potential consequence, required validation and accountable owner. Do not expose secrets or restricted incident details in a broadly visible report. 14. Risk rating and control validation A risk rating should explain its inputs: potential impact, likelihood evidence, exposure, control effectiveness and evidence confidence. Do not invent probabilities or treat a subjective score as measured risk. High-impact security changes should receive review by Information Security and the relevant system owner; changes affecting employment, contracts or finance may require HR, Procurement, Finance or Compliance review. Validation should cover authorization, least privilege, logging, alerting, incident reporting, rollback and recovery. Tests must
```

### BM25 sparse top 8 (8 returned)

1. `05_Sprint_Meeting_Minutes_Revised.md` | id `42ddaeebdbd394fcac50891103f168269ee088fba0fdcd656d21c996da9fa2c9` | keyword_rank=1, keyword_score=50.61027389536237
```text
A statement that high-severity alerts require Cyber Security review is a
meeting decision; it does not establish that every incident has been
assigned to Cyber Security or that every incident is closed. A
change-impact report should cite both the decision and the
incident-specific record where applicable, and explain any disagreement
between them.
```

2. `incident_log.csv` | id `d7e31d3b50114c51d1b965cc988738cb3311e88fd378805a43af3180bcadadd9` | keyword_rank=2, keyword_score=50.362835830112196
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC003
Employee ID: EMP013
Project ID: PRJ001
Incident Date: 04-Mar-26
Incident Type: Access Violation
Severity: High
Description: Unauthorized access attempt detected on an internal service
Detection Method: Security Monitoring
Assigned Team: Cyber Security
Status: Investigating
Resolution Date: —
Sheet: incident_log
```

3. `Sprint_Meeting_Minutes.md` | id `ab53d3620023f257aa59955c25a43996b2cb07840388918f232152050cde6792` | keyword_rank=3, keyword_score=48.50705249603094
```text
Discussion

The cloud engineering team reviewed infrastructure performance and resource utilization.

The DevOps team completed improvements to the deployment workflow.

The security team reviewed recent monitoring alerts and confirmed that high-severity incidents require immediate investigation.

The IT support team reported improvements in infrastructure support procedures.
```

4. `05_Sprint_Meeting_Minutes_Revised.md` | id `5b68d4896de51a165ca280104c8d3205b049401d703b8ea8e22cf250b2f83fe1` | keyword_rank=4, keyword_score=44.90854692352994
```text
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
```

5. `security policy.pdf` | id `05599b4c751095a88f7ab748c202248f2d2e3f0ae5e5536c22e4657c973172b2` | keyword_rank=5, keyword_score=42.77615054708064
```text
7 Report incident ↓ Security assessment ↓ Containment ↓ Investigation ↓ Remediation ↓ Recovery ↓ Incident closure The security team may request additional information from employees involved in an incident. 19. Security Incident Records Incident records may contain: • Incident ID • Date • Employee ID • Incident category • Severity • Description • Status • Assigned security personnel • Resolution • Closure date The Incident_Report_Log.csv provides the incident-specific records. 20. Employee Responsibilities
```

6. `incident_log.csv` | id `6965c532dbc2011930ed8f05dec9a16cee8b439f1cd0573f1e97171e02fd3254` | keyword_rank=6, keyword_score=41.00604745553643
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC001
Employee ID: EMP034
Project ID: PRJ002
Incident Date: 12-Feb-26
Incident Type: Suspicious Login
Severity: High
Description: Multiple unsuccessful authentication attempts detected
Detection Method: SIEM Alert
Assigned Team: Cyber Security
Status: Resolved
Resolution Date: 13-Feb-26
Sheet: incident_log
```

7. `03_IT_Information_Security_Policy_Revised.pdf` | id `4c03a9c28695b000b4cafa1e4c4741066d8de0b3b53d0bf70e45dce712380f60` | keyword_rank=7, keyword_score=40.401670347838134
```text
incidents may include suspected account compromise, malware, lost or stolen devices, unauthorized access, accidental disclosure, suspicious email, exposed credentials or unusual system activity. Employees should report suspected incidents as soon as possible through the designated process. The general response sequence is detection, reporting, security assessment, containment, investigation, remediation, recovery and closure. Incident-specific records are maintained separately in Incident_Report_Log.csv and may contain incident ID, date, employee ID, category, severity, description, status, assigned security personnel, resolution and closure date. An analysis must not claim remediation is complete when the incident record says it is investigating or unresolved.
```

8. `03_IT_Information_Security_Policy_Revised.pdf` | id `3c67a09c4bed16b32222b595afc600deee9bd78f4a24637ee3ba9dde2e9f4657` | keyword_rank=8, keyword_score=39.047833964055165
```text
support, incident response and service continuity. The impact report should identify the actual contract and related systems, then distinguish documented vendor obligations from actions that require Procurement, Security or system-owner confirmation. 10. Security and project delivery Project teams should consider access control, data protection, secure development, authentication, authorization, logging and vulnerability management throughout the lifecycle. Project-specific requirements may be documented in the Software Requirements Specification. Developers should avoid hardcoded credentials, exposed API keys, unvalidated input, unauthorized access mechanisms and sensitive information in logs. Security-sensitive changes should follow development and review procedures. A project change
```

### RRF top 8 (8 returned)

1. `incident_log.csv` | id `d7e31d3b50114c51d1b965cc988738cb3311e88fd378805a43af3180bcadadd9` | rrf_score=0.0315136476426799, semantic_rank=5, keyword_rank=2
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC003
Employee ID: EMP013
Project ID: PRJ001
Incident Date: 04-Mar-26
Incident Type: Access Violation
Severity: High
Description: Unauthorized access attempt detected on an internal service
Detection Method: Security Monitoring
Assigned Team: Cyber Security
Status: Investigating
Resolution Date: —
Sheet: incident_log
```

2. `03_IT_Information_Security_Policy_Revised.pdf` | id `4c03a9c28695b000b4cafa1e4c4741066d8de0b3b53d0bf70e45dce712380f60` | rrf_score=0.03131881575727918, semantic_rank=1, keyword_rank=7
```text
incidents may include suspected account compromise, malware, lost or stolen devices, unauthorized access, accidental disclosure, suspicious email, exposed credentials or unusual system activity. Employees should report suspected incidents as soon as possible through the designated process. The general response sequence is detection, reporting, security assessment, containment, investigation, remediation, recovery and closure. Incident-specific records are maintained separately in Incident_Report_Log.csv and may contain incident ID, date, employee ID, category, severity, description, status, assigned security personnel, resolution and closure date. An analysis must not claim remediation is complete when the incident record says it is investigating or unresolved.
```

3. `security policy.pdf` | id `05599b4c751095a88f7ab748c202248f2d2e3f0ae5e5536c22e4657c973172b2` | rrf_score=0.03125763125763126, semantic_rank=3, keyword_rank=5
```text
7 Report incident ↓ Security assessment ↓ Containment ↓ Investigation ↓ Remediation ↓ Recovery ↓ Incident closure The security team may request additional information from employees involved in an incident. 19. Security Incident Records Incident records may contain: • Incident ID • Date • Employee ID • Incident category • Severity • Description • Status • Assigned security personnel • Resolution • Closure date The Incident_Report_Log.csv provides the incident-specific records. 20. Employee Responsibilities
```

4. `05_Sprint_Meeting_Minutes_Revised.md` | id `5b68d4896de51a165ca280104c8d3205b049401d703b8ea8e22cf250b2f83fe1` | rrf_score=0.03125, semantic_rank=4, keyword_rank=4
```text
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
```

5. `05_Sprint_Meeting_Minutes_Revised.md` | id `42ddaeebdbd394fcac50891103f168269ee088fba0fdcd656d21c996da9fa2c9` | rrf_score=0.029906956136464335, semantic_rank=14, keyword_rank=1
```text
A statement that high-severity alerts require Cyber Security review is a
meeting decision; it does not establish that every incident has been
assigned to Cyber Security or that every incident is closed. A
change-impact report should cite both the decision and the
incident-specific record where applicable, and explain any disagreement
between them.
```

6. `incident_log.csv` | id `6965c532dbc2011930ed8f05dec9a16cee8b439f1cd0573f1e97171e02fd3254` | rrf_score=0.029236022193768675, semantic_rank=11, keyword_rank=6
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC001
Employee ID: EMP034
Project ID: PRJ002
Incident Date: 12-Feb-26
Incident Type: Suspicious Login
Severity: High
Description: Multiple unsuccessful authentication attempts detected
Detection Method: SIEM Alert
Assigned Team: Cyber Security
Status: Resolved
Resolution Date: 13-Feb-26
Sheet: incident_log
```

7. `incident_log.csv` | id `705ec70d9c9aa1837fdcb27db29a2be660e9f05a06cb09b8834236290c917155` | rrf_score=0.028309409888357256, semantic_rank=6, keyword_rank=16
```text
Incident Log - Incident_Log

Columns
• Incident ID
• Employee ID
• Project ID
• Incident Date
• Incident Type
• Severity
• Description
• Detection Method
• Assigned Team
• Status
• Resolution Date

Sheet: incident_log
```

8. `03_IT_Information_Security_Policy_Revised.pdf` | id `3c67a09c4bed16b32222b595afc600deee9bd78f4a24637ee3ba9dde2e9f4657` | rrf_score=0.027692895339954164, semantic_rank=17, keyword_rank=8
```text
support, incident response and service continuity. The impact report should identify the actual contract and related systems, then distinguish documented vendor obligations from actions that require Procurement, Security or system-owner confirmation. 10. Security and project delivery Project teams should consider access control, data protection, secure development, authentication, authorization, logging and vulnerability management throughout the lifecycle. Project-specific requirements may be documented in the Software Requirements Specification. Developers should avoid hardcoded credentials, exposed API keys, unvalidated input, unauthorized access mechanisms and sensitive information in logs. Security-sensitive changes should follow development and review procedures. A project change
```

### CrossEncoder reranked (5 returned)

1. `03_IT_Information_Security_Policy_Revised.pdf` | id `4c03a9c28695b000b4cafa1e4c4741066d8de0b3b53d0bf70e45dce712380f60` | rerank_score=-1.0490658283233643, rrf_score=0.03131881575727918
```text
incidents may include suspected account compromise, malware, lost or stolen devices, unauthorized access, accidental disclosure, suspicious email, exposed credentials or unusual system activity. Employees should report suspected incidents as soon as possible through the designated process. The general response sequence is detection, reporting, security assessment, containment, investigation, remediation, recovery and closure. Incident-specific records are maintained separately in Incident_Report_Log.csv and may contain incident ID, date, employee ID, category, severity, description, status, assigned security personnel, resolution and closure date. An analysis must not claim remediation is complete when the incident record says it is investigating or unresolved.
```

2. `incident_log.csv` | id `d7e31d3b50114c51d1b965cc988738cb3311e88fd378805a43af3180bcadadd9` | rerank_score=-1.0610065460205078, rrf_score=0.0315136476426799
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC003
Employee ID: EMP013
Project ID: PRJ001
Incident Date: 04-Mar-26
Incident Type: Access Violation
Severity: High
Description: Unauthorized access attempt detected on an internal service
Detection Method: Security Monitoring
Assigned Team: Cyber Security
Status: Investigating
Resolution Date: —
Sheet: incident_log
```

3. `05_Sprint_Meeting_Minutes_Revised.md` | id `5b68d4896de51a165ca280104c8d3205b049401d703b8ea8e22cf250b2f83fe1` | rerank_score=-1.1749029159545898, rrf_score=0.03125
```text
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
```

4. `05_Sprint_Meeting_Minutes_Revised.md` | id `42ddaeebdbd394fcac50891103f168269ee088fba0fdcd656d21c996da9fa2c9` | rerank_score=-1.3099676370620728, rrf_score=0.029906956136464335
```text
A statement that high-severity alerts require Cyber Security review is a
meeting decision; it does not establish that every incident has been
assigned to Cyber Security or that every incident is closed. A
change-impact report should cite both the decision and the
incident-specific record where applicable, and explain any disagreement
between them.
```

5. `03_IT_Information_Security_Policy_Revised.pdf` | id `0fefde6396515f549c3aa43b8152a79ae32558fd5e45310914a32983b5235042` | rerank_score=-4.417994499206543, rrf_score=0.02649122807017544
```text
data handling and incident reporting. This revision adds a documented change-impact review process so that changes to systems, roles, policies or vendors can be traced to security controls and related documents. It does not authorize a system change or grant access. 2. Core security principles Users should access only the information and systems required for their responsibilities. Accounts must be individually assigned; users must not share accounts, passwords or authenticated sessions, attempt to access another user’s account, or create unauthorized accounts. Passwords should be strong, unique and difficult to guess. Suspected credential compromise must be reported immediately. Multi-factor authentication should be enabled where supported, particularly for sensitive or administrative
```

### Search pass: security_policy

**Query:** security policy

### Pinecone dense top 8 (8 returned)

1. `security policy.pdf` | id `ecb065aa390b1db5ee58403ade70f1c510eb70d2647ee85cde658a5458e706e7` | semantic_rank=1, semantic_score=0.589706421
```text
1 Querya Technologies Pvt. Ltd. IT & Information Security Policy Document ID: SEC-POL-2026-01 Version: 2.0 Effective Date: 01 January 2026 Policy Owner: Information Security Review Cycle: Annual 1. Purpose This policy establishes the security requirements for protecting Querya Technologies' information, systems, applications, devices, and networks. The policy applies to all employees, contractors, interns, and authorized users who access company systems or information. 2. Information Security Principles Querya Technologies follows these core security principles: • Confidentiality • Integrity • Availability • Least-privilege access • Secure authentication • Responsible data handling • Continuous incident reporting and response Users should only access information and systems required for
```

2. `03_IT_Information_Security_Policy_Revised.pdf` | id `80d3fe817cd4381cb6638f412ea0fa8abe655ca3a856eb82a2cc2cccef4ca9a6` | semantic_rank=2, semantic_score=0.571554899
```text
applies. Security-awareness activities may cover phishing, password security, data protection, device security, incident reporting, secure remote work and social engineering. Violations such as unauthorized access, credential sharing, unauthorized disclosure, circumventing controls, installing unauthorized software or deliberately disabling security controls may result in appropriate organizational action depending on severity and circumstances. This policy does not prescribe an automatic penalty for every event; HR and Security must follow the applicable process.
```

3. `security policy.pdf` | id `6e6fad8a6e5b22ddd5317f2a9cf3783e8e95c2d9de851835830ec71814835b5b` | semantic_rank=3, semantic_score=0.562354684
```text
6 • Malware • Vulnerabilities • Data leakage • Compatibility problems • Unauthorized access Employees should contact IT Support when software installation requires elevated privileges. 16. Security Updates Operating systems, applications, and security software should be maintained with appropriate security updates. Employees should not intentionally disable security updates or endpoint protection without authorization. 17. Security Incidents A security incident may include: • Suspected account compromise • Malware infection • Lost or stolen device • Unauthorized access • Accidental data disclosure • Suspicious email • Exposed credentials • Unusual system activity Employees should report suspected incidents as soon as possible. Incident records are maintained separately in:
```

4. `03_IT_Information_Security_Policy_Revised.pdf` | id `b6e7f0136ddc86407656bf2cb9cf775fecff6348dda67c43d465cf1346bfc588` | semantic_rank=4, semantic_score=0.554363251
```text
WORKING REVISION — owner approval required before official use Page 5 IT & Information Security Policy — continued 16. Security change examples Example A — an employee transfers teams. Confirm the new role and project assignment, review current access, remove permissions no longer needed and grant only approved permissions required by the new duties. Example B — a vendor contract ends. Identify vendor accounts and credentials from the actual access inventory, verify removal and check for continuing support dependencies. Example C — a source-code integration changes. Review repository permissions, secrets handling, logging, testing and rollback. In each case, the policy supplies control principles, while technical owners and current system records provide the implementation details. 17.
```

5. `03_IT_Information_Security_Policy_Revised.pdf` | id `d053ee82d6490995ed8c485bbb9f7bfd30dbfad993ff463a938e1fa3c2a9e63d` | semantic_rank=5, semantic_score=0.550769
```text
WORKING REVISION — owner approval required before official use Page 1 IT & Information Security Policy Change-impact-ready revision | Querya Technologies Pvt. Ltd. Document ID: SEC-POL-2026-01-R1 | Version: 2.1 (working revision) | Owner: Information Security 1. Purpose and scope This policy establishes security requirements for protecting Querya Technologies’ information, systems, applications, devices and networks. It applies to employees, contractors, interns and authorized users who access company systems or information. The policy supports confidentiality, integrity, availability, least-privilege access, secure authentication, responsible data handling and incident reporting. This revision adds a documented change-impact review process so that changes to systems, roles, policies or
```

6. `03_IT_Information_Security_Policy_Revised.pdf` | id `6d1963b0288f788fd9ed5363af9b6e3559b93c6fb7de8fd85440882c38d5ee74` | semantic_rank=6, semantic_score=0.540952802
```text
secure remote-access mechanisms where required. Software should be installed only from approved sources; unauthorized software can introduce malware, vulnerabilities, data leakage, compatibility problems or unauthorized access. Employees should contact IT Support when installation requires elevated privileges. Operating systems, applications and security software should receive appropriate updates. Security controls must not be intentionally disabled without authorization. A proposed network or software change should be evaluated for dependency, exposure, compatibility and rollback requirements. 8. Incident reporting and response Security incidents may include suspected account compromise, malware, lost or stolen devices, unauthorized access, accidental disclosure, suspicious email,
```

7. `03_IT_Information_Security_Policy_Revised.pdf` | id `80cd7a7505fd67247fab5e514fe8b69912f121be2b1c9c7aeb6253ec5adb915a` | semantic_rank=7, semantic_score=0.540097475
```text
compromise must be reported immediately. Multi-factor authentication should be enabled where supported, particularly for sensitive or administrative systems, and users must not approve authentication requests they did not initiate. Security changes should preserve these principles unless an authorized policy owner explicitly approves a documented exception. 3. Access control and administrative privileges Access should be based on job responsibilities, department requirements, project responsibilities, management authorization and security requirements. Access should be reviewed periodically. Administrative privileges should be limited to authorized personnel; administrative accounts should not be used for routine activity when a standard account is sufficient. Administrative actions may
```

8. `security policy.pdf` | id `1cb5e266d4963685de7055c012232b37c63df612cd251a5baad1ecc30bbe3fb0` | semantic_rank=8, semantic_score=0.5319978
```text
Phishing • Password security • Data protection • Device security • Incident reporting • Secure remote work • Social engineering 29. Policy Violations Violations of this policy may result in appropriate organizational action depending on the severity and circumstances. Potential violations include: • Unauthorized access
```

### BM25 sparse top 8 (8 returned)

1. `security policy.pdf` | id `ecb065aa390b1db5ee58403ade70f1c510eb70d2647ee85cde658a5458e706e7` | keyword_rank=1, keyword_score=6.3048122597569405
```text
1 Querya Technologies Pvt. Ltd. IT & Information Security Policy Document ID: SEC-POL-2026-01 Version: 2.0 Effective Date: 01 January 2026 Policy Owner: Information Security Review Cycle: Annual 1. Purpose This policy establishes the security requirements for protecting Querya Technologies' information, systems, applications, devices, and networks. The policy applies to all employees, contractors, interns, and authorized users who access company systems or information. 2. Information Security Principles Querya Technologies follows these core security principles: • Confidentiality • Integrity • Availability • Least-privilege access • Secure authentication • Responsible data handling • Continuous incident reporting and response Users should only access information and systems required for
```

2. `security policy.pdf` | id `1cb5e266d4963685de7055c012232b37c63df612cd251a5baad1ecc30bbe3fb0` | keyword_rank=2, keyword_score=6.209668626846025
```text
Phishing • Password security • Data protection • Device security • Incident reporting • Secure remote work • Social engineering 29. Policy Violations Violations of this policy may result in appropriate organizational action depending on the severity and circumstances. Potential violations include: • Unauthorized access
```

3. `19_api_integration_and_error_contract.pdf` | id `7080d1bb1bee8b1e3926b8be85f82d4c2b57a1aa5edefdc4b12a09222c193c56` | keyword_rank=3, keyword_score=5.740059564484724
```text
the HR Handbook, Global Leave Policy, IT Security Policy, office floor map, Incident Log, Project Portfolio, Project Allocation register, Employee Directory, Software Requirements Specification, Sprint Meeting Minutes, or Vendor Contract register.
```

4. `18_financial_data_reconciliation_guide.pdf` | id `c0fbb0b89d999b5f5df323c91aa9668bce7048a22326e07ffecc103c08b57fa5` | keyword_rank=4, keyword_score=5.646855341112465
```text
not replace the HR Handbook, Global Leave Policy, IT Security Policy, office floor map, Incident Log, Project Portfolio, Project Allocation register, Employee Directory, Software Requirements Specification, Sprint Meeting Minutes, or Vendor Contract register.
```

5. `15_procurement_intake_and_approval_workflow.pdf` | id `817d0d73372086f18b61b0a1e0f510770bf07bad20b058577152730ecf09b144` | keyword_rank=5, keyword_score=5.556743454887339
```text
It does not replace the HR Handbook, Global Leave Policy, IT Security Policy, office floor map, Incident Log, Project Portfolio, Project Allocation register, Employee Directory, Software Requirements Specification, Sprint Meeting Minutes, or Vendor Contract register.
```

6. `20_database_backup,_migration_and_rollback_guide.pdf` | id `b0cc367e7c07e44a454dcad4818626c7dcc068ac60e5308c7ce2d98d02f0a81b` | keyword_rank=6, keyword_score=5.556743454887339
```text
It does not replace the HR Handbook, Global Leave Policy, IT Security Policy, office floor map, Incident Log, Project Portfolio, Project Allocation register, Employee Directory, Software Requirements Specification, Sprint Meeting Minutes, or Vendor Contract register.
```

7. `08_data_quality_and_reconciliation_procedure.pdf` | id `c515ac22c133fcc9a6224d88fe9058dc83108184c43a6235238244c83d1242d3` | keyword_rank=7, keyword_score=5.512797705081508
```text
relevant. It does not replace the HR Handbook, Global Leave Policy, IT Security Policy, office floor map, Incident Log, Project Portfolio, Project Allocation register, Employee Directory, Software Requirements Specification, Sprint Meeting Minutes, or Vendor Contract register.
```

8. `14_access_review_and_offboarding_checklist.pdf` | id `549cc0bf510abab6ae94ec44f94513c72dbb23d4bd0e998df83a3eda992288e9` | keyword_rank=8, keyword_score=5.512797705081508
```text
relevant. It does not replace the HR Handbook, Global Leave Policy, IT Security Policy, office floor map, Incident Log, Project Portfolio, Project Allocation register, Employee Directory, Software Requirements Specification, Sprint Meeting Minutes, or Vendor Contract register.
```

### RRF top 8 (8 returned)

1. `security policy.pdf` | id `ecb065aa390b1db5ee58403ade70f1c510eb70d2647ee85cde658a5458e706e7` | rrf_score=0.03278688524590164, semantic_rank=1, keyword_rank=1
```text
1 Querya Technologies Pvt. Ltd. IT & Information Security Policy Document ID: SEC-POL-2026-01 Version: 2.0 Effective Date: 01 January 2026 Policy Owner: Information Security Review Cycle: Annual 1. Purpose This policy establishes the security requirements for protecting Querya Technologies' information, systems, applications, devices, and networks. The policy applies to all employees, contractors, interns, and authorized users who access company systems or information. 2. Information Security Principles Querya Technologies follows these core security principles: • Confidentiality • Integrity • Availability • Least-privilege access • Secure authentication • Responsible data handling • Continuous incident reporting and response Users should only access information and systems required for
```

2. `security policy.pdf` | id `1cb5e266d4963685de7055c012232b37c63df612cd251a5baad1ecc30bbe3fb0` | rrf_score=0.030834914611005692, semantic_rank=8, keyword_rank=2
```text
Phishing • Password security • Data protection • Device security • Incident reporting • Secure remote work • Social engineering 29. Policy Violations Violations of this policy may result in appropriate organizational action depending on the severity and circumstances. Potential violations include: • Unauthorized access
```

3. `03_IT_Information_Security_Policy_Revised.pdf` | id `80d3fe817cd4381cb6638f412ea0fa8abe655ca3a856eb82a2cc2cccef4ca9a6` | rrf_score=0.016129032258064516, semantic_rank=2
```text
applies. Security-awareness activities may cover phishing, password security, data protection, device security, incident reporting, secure remote work and social engineering. Violations such as unauthorized access, credential sharing, unauthorized disclosure, circumventing controls, installing unauthorized software or deliberately disabling security controls may result in appropriate organizational action depending on severity and circumstances. This policy does not prescribe an automatic penalty for every event; HR and Security must follow the applicable process.
```

4. `security policy.pdf` | id `6e6fad8a6e5b22ddd5317f2a9cf3783e8e95c2d9de851835830ec71814835b5b` | rrf_score=0.015873015873015872, semantic_rank=3
```text
6 • Malware • Vulnerabilities • Data leakage • Compatibility problems • Unauthorized access Employees should contact IT Support when software installation requires elevated privileges. 16. Security Updates Operating systems, applications, and security software should be maintained with appropriate security updates. Employees should not intentionally disable security updates or endpoint protection without authorization. 17. Security Incidents A security incident may include: • Suspected account compromise • Malware infection • Lost or stolen device • Unauthorized access • Accidental data disclosure • Suspicious email • Exposed credentials • Unusual system activity Employees should report suspected incidents as soon as possible. Incident records are maintained separately in:
```

5. `19_api_integration_and_error_contract.pdf` | id `7080d1bb1bee8b1e3926b8be85f82d4c2b57a1aa5edefdc4b12a09222c193c56` | rrf_score=0.015873015873015872, keyword_rank=3
```text
the HR Handbook, Global Leave Policy, IT Security Policy, office floor map, Incident Log, Project Portfolio, Project Allocation register, Employee Directory, Software Requirements Specification, Sprint Meeting Minutes, or Vendor Contract register.
```

6. `03_IT_Information_Security_Policy_Revised.pdf` | id `b6e7f0136ddc86407656bf2cb9cf775fecff6348dda67c43d465cf1346bfc588` | rrf_score=0.015625, semantic_rank=4
```text
WORKING REVISION — owner approval required before official use Page 5 IT & Information Security Policy — continued 16. Security change examples Example A — an employee transfers teams. Confirm the new role and project assignment, review current access, remove permissions no longer needed and grant only approved permissions required by the new duties. Example B — a vendor contract ends. Identify vendor accounts and credentials from the actual access inventory, verify removal and check for continuing support dependencies. Example C — a source-code integration changes. Review repository permissions, secrets handling, logging, testing and rollback. In each case, the policy supplies control principles, while technical owners and current system records provide the implementation details. 17.
```

7. `18_financial_data_reconciliation_guide.pdf` | id `c0fbb0b89d999b5f5df323c91aa9668bce7048a22326e07ffecc103c08b57fa5` | rrf_score=0.015625, keyword_rank=4
```text
not replace the HR Handbook, Global Leave Policy, IT Security Policy, office floor map, Incident Log, Project Portfolio, Project Allocation register, Employee Directory, Software Requirements Specification, Sprint Meeting Minutes, or Vendor Contract register.
```

8. `03_IT_Information_Security_Policy_Revised.pdf` | id `d053ee82d6490995ed8c485bbb9f7bfd30dbfad993ff463a938e1fa3c2a9e63d` | rrf_score=0.015384615384615385, semantic_rank=5
```text
WORKING REVISION — owner approval required before official use Page 1 IT & Information Security Policy Change-impact-ready revision | Querya Technologies Pvt. Ltd. Document ID: SEC-POL-2026-01-R1 | Version: 2.1 (working revision) | Owner: Information Security 1. Purpose and scope This policy establishes security requirements for protecting Querya Technologies’ information, systems, applications, devices and networks. It applies to employees, contractors, interns and authorized users who access company systems or information. The policy supports confidentiality, integrity, availability, least-privilege access, secure authentication, responsible data handling and incident reporting. This revision adds a documented change-impact review process so that changes to systems, roles, policies or
```

### CrossEncoder reranked (5 returned)

1. `03_IT_Information_Security_Policy_Revised.pdf` | id `80d3fe817cd4381cb6638f412ea0fa8abe655ca3a856eb82a2cc2cccef4ca9a6` | rerank_score=4.818695068359375, rrf_score=0.016129032258064516
```text
applies. Security-awareness activities may cover phishing, password security, data protection, device security, incident reporting, secure remote work and social engineering. Violations such as unauthorized access, credential sharing, unauthorized disclosure, circumventing controls, installing unauthorized software or deliberately disabling security controls may result in appropriate organizational action depending on severity and circumstances. This policy does not prescribe an automatic penalty for every event; HR and Security must follow the applicable process.
```

2. `03_IT_Information_Security_Policy_Revised.pdf` | id `d053ee82d6490995ed8c485bbb9f7bfd30dbfad993ff463a938e1fa3c2a9e63d` | rerank_score=3.1995606422424316, rrf_score=0.015384615384615385
```text
WORKING REVISION — owner approval required before official use Page 1 IT & Information Security Policy Change-impact-ready revision | Querya Technologies Pvt. Ltd. Document ID: SEC-POL-2026-01-R1 | Version: 2.1 (working revision) | Owner: Information Security 1. Purpose and scope This policy establishes security requirements for protecting Querya Technologies’ information, systems, applications, devices and networks. It applies to employees, contractors, interns and authorized users who access company systems or information. The policy supports confidentiality, integrity, availability, least-privilege access, secure authentication, responsible data handling and incident reporting. This revision adds a documented change-impact review process so that changes to systems, roles, policies or
```

3. `security policy.pdf` | id `ecb065aa390b1db5ee58403ade70f1c510eb70d2647ee85cde658a5458e706e7` | rerank_score=2.9597599506378174, rrf_score=0.03278688524590164
```text
1 Querya Technologies Pvt. Ltd. IT & Information Security Policy Document ID: SEC-POL-2026-01 Version: 2.0 Effective Date: 01 January 2026 Policy Owner: Information Security Review Cycle: Annual 1. Purpose This policy establishes the security requirements for protecting Querya Technologies' information, systems, applications, devices, and networks. The policy applies to all employees, contractors, interns, and authorized users who access company systems or information. 2. Information Security Principles Querya Technologies follows these core security principles: • Confidentiality • Integrity • Availability • Least-privilege access • Secure authentication • Responsible data handling • Continuous incident reporting and response Users should only access information and systems required for
```

4. `security policy.pdf` | id `1cb5e266d4963685de7055c012232b37c63df612cd251a5baad1ecc30bbe3fb0` | rerank_score=2.005263090133667, rrf_score=0.030834914611005692
```text
Phishing • Password security • Data protection • Device security • Incident reporting • Secure remote work • Social engineering 29. Policy Violations Violations of this policy may result in appropriate organizational action depending on the severity and circumstances. Potential violations include: • Unauthorized access
```

5. `03_IT_Information_Security_Policy_Revised.pdf` | id `b6e7f0136ddc86407656bf2cb9cf775fecff6348dda67c43d465cf1346bfc588` | rerank_score=1.590357780456543, rrf_score=0.015625
```text
WORKING REVISION — owner approval required before official use Page 5 IT & Information Security Policy — continued 16. Security change examples Example A — an employee transfers teams. Confirm the new role and project assignment, review current access, remove permissions no longer needed and grant only approved permissions required by the new duties. Example B — a vendor contract ends. Identify vendor accounts and credentials from the actual access inventory, verify removal and check for continuing support dependencies. Example C — a source-code integration changes. Review repository permissions, secrets handling, logging, testing and rollback. In each case, the policy supplies control principles, while technical owners and current system records provide the implementation details. 17.
```

### Search pass: incident_records

**Query:** incident log severity status assigned team resolution

### Pinecone dense top 8 (8 returned)

1. `incident_log.csv` | id `705ec70d9c9aa1837fdcb27db29a2be660e9f05a06cb09b8834236290c917155` | semantic_rank=1, semantic_score=0.715044737
```text
Incident Log - Incident_Log

Columns
• Incident ID
• Employee ID
• Project ID
• Incident Date
• Incident Type
• Severity
• Description
• Detection Method
• Assigned Team
• Status
• Resolution Date

Sheet: incident_log
```

2. `05_Sprint_Meeting_Minutes_Revised.md` | id `5b68d4896de51a165ca280104c8d3205b049401d703b8ea8e22cf250b2f83fe1` | semantic_rank=2, semantic_score=0.567829251
```text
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
```

3. `security policy.pdf` | id `05599b4c751095a88f7ab748c202248f2d2e3f0ae5e5536c22e4657c973172b2` | semantic_rank=3, semantic_score=0.565084338
```text
7 Report incident ↓ Security assessment ↓ Containment ↓ Investigation ↓ Remediation ↓ Recovery ↓ Incident closure The security team may request additional information from employees involved in an incident. 19. Security Incident Records Incident records may contain: • Incident ID • Date • Employee ID • Incident category • Severity • Description • Status • Assigned security personnel • Resolution • Closure date The Incident_Report_Log.csv provides the incident-specific records. 20. Employee Responsibilities
```

4. `03_IT_Information_Security_Policy_Revised.pdf` | id `4c03a9c28695b000b4cafa1e4c4741066d8de0b3b53d0bf70e45dce712380f60` | semantic_rank=4, semantic_score=0.51021719
```text
incidents may include suspected account compromise, malware, lost or stolen devices, unauthorized access, accidental disclosure, suspicious email, exposed credentials or unusual system activity. Employees should report suspected incidents as soon as possible through the designated process. The general response sequence is detection, reporting, security assessment, containment, investigation, remediation, recovery and closure. Incident-specific records are maintained separately in Incident_Report_Log.csv and may contain incident ID, date, employee ID, category, severity, description, status, assigned security personnel, resolution and closure date. An analysis must not claim remediation is complete when the incident record says it is investigating or unresolved.
```

5. `08_data_quality_and_reconciliation_procedure.pdf` | id `eff7c8a59582fd543026335c4a1f1b13aceb73c0e3b5508b299f8a92778114e5` | semantic_rank=5, semantic_score=0.492997
```text
Data Quality and Reconciliation Procedure — continued Document ID: DEMO-008 | Page 4 of 5 | Owner: Data Operations 4. Exception handling Record the source file, row or record reference, failed rule, timestamp, and resolution owner for each data-quality exception. Operational considerations Do not invent replacement values to make a report appear complete. Control area Expected evidence Ownership Named responsible team or role Traceability Source reference and timestamp Validation Recorded check and outcome Exception Reason, owner, and next action Source relationships Use this document alongside the existing authoritative Querya sources where relevant. It does not replace the HR Handbook, Global Leave Policy, IT Security Policy, office floor map, Incident Log, Project Portfolio, Project
```

6. `incident_log.csv` | id `6965c532dbc2011930ed8f05dec9a16cee8b439f1cd0573f1e97171e02fd3254` | semantic_rank=6, semantic_score=0.488985419
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC001
Employee ID: EMP034
Project ID: PRJ002
Incident Date: 12-Feb-26
Incident Type: Suspicious Login
Severity: High
Description: Multiple unsuccessful authentication attempts detected
Detection Method: SIEM Alert
Assigned Team: Cyber Security
Status: Resolved
Resolution Date: 13-Feb-26
Sheet: incident_log
```

7. `incident_log.csv` | id `46aee7eb6fa19c9a7a3df894b1c82ad37abf640fcc1a3add366d7856647342a1` | semantic_rank=7, semantic_score=0.484042674
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC002
Employee ID: EMP022
Project ID: PRJ002
Incident Date: 21-Feb-26
Incident Type: Infrastructure Alert
Severity: Medium
Description: Unusual resource utilization detected
Detection Method: Infrastructure Monitoring
Assigned Team: Cloud Engineering
Status: Resolved
Resolution Date: 21-Feb-26
Sheet: incident_log
```

8. `incident_log.csv` | id `eca312893baf030425e9dd99356684e30c6c68097de9a51f6f284f1e7d053bc1` | semantic_rank=8, semantic_score=0.472556889
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC005
Employee ID: EMP048
Project ID: PRJ002
Incident Date: 28-Mar-26
Incident Type: Network Anomaly
Severity: High
Description: Unusual network traffic detected from an internal endpoint
Detection Method: Network Monitoring
Assigned Team: IT Support
Status: Resolved
Resolution Date: 29-Mar-26
Sheet: incident_log
```

### BM25 sparse top 8 (8 returned)

1. `incident_log.csv` | id `705ec70d9c9aa1837fdcb27db29a2be660e9f05a06cb09b8834236290c917155` | keyword_rank=1, keyword_score=31.591096053293786
```text
Incident Log - Incident_Log

Columns
• Incident ID
• Employee ID
• Project ID
• Incident Date
• Incident Type
• Severity
• Description
• Detection Method
• Assigned Team
• Status
• Resolution Date

Sheet: incident_log
```

2. `incident_log.csv` | id `46aee7eb6fa19c9a7a3df894b1c82ad37abf640fcc1a3add366d7856647342a1` | keyword_rank=2, keyword_score=25.386044762786504
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC002
Employee ID: EMP022
Project ID: PRJ002
Incident Date: 21-Feb-26
Incident Type: Infrastructure Alert
Severity: Medium
Description: Unusual resource utilization detected
Detection Method: Infrastructure Monitoring
Assigned Team: Cloud Engineering
Status: Resolved
Resolution Date: 21-Feb-26
Sheet: incident_log
```

3. `incident_log.csv` | id `6965c532dbc2011930ed8f05dec9a16cee8b439f1cd0573f1e97171e02fd3254` | keyword_rank=3, keyword_score=25.19063396146404
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC001
Employee ID: EMP034
Project ID: PRJ002
Incident Date: 12-Feb-26
Incident Type: Suspicious Login
Severity: High
Description: Multiple unsuccessful authentication attempts detected
Detection Method: SIEM Alert
Assigned Team: Cyber Security
Status: Resolved
Resolution Date: 13-Feb-26
Sheet: incident_log
```

4. `incident_log.csv` | id `d7e31d3b50114c51d1b965cc988738cb3311e88fd378805a43af3180bcadadd9` | keyword_rank=4, keyword_score=25.19063396146404
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC003
Employee ID: EMP013
Project ID: PRJ001
Incident Date: 04-Mar-26
Incident Type: Access Violation
Severity: High
Description: Unauthorized access attempt detected on an internal service
Detection Method: Security Monitoring
Assigned Team: Cyber Security
Status: Investigating
Resolution Date: —
Sheet: incident_log
```

5. `incident_log.csv` | id `6342750073c399908992e66fbfbae22b58c2173a29e4f6d38348e7f6b7233519` | keyword_rank=5, keyword_score=24.809184503447987
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC004
Employee ID: EMP045
Project ID: PRJ003
Incident Date: 16-Mar-26
Incident Type: Phishing Attempt
Severity: Medium
Description: Suspicious email containing an external link reported
Detection Method: Employee Report
Assigned Team: Cyber Security
Status: Resolved
Resolution Date: 17-Mar-26
Sheet: incident_log
```

6. `incident_log.csv` | id `eca312893baf030425e9dd99356684e30c6c68097de9a51f6f284f1e7d053bc1` | keyword_rank=6, keyword_score=24.622993196936363
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC005
Employee ID: EMP048
Project ID: PRJ002
Incident Date: 28-Mar-26
Incident Type: Network Anomaly
Severity: High
Description: Unusual network traffic detected from an internal endpoint
Detection Method: Network Monitoring
Assigned Team: IT Support
Status: Resolved
Resolution Date: 29-Mar-26
Sheet: incident_log
```

7. `security policy.pdf` | id `05599b4c751095a88f7ab748c202248f2d2e3f0ae5e5536c22e4657c973172b2` | keyword_rank=7, keyword_score=21.83515769906255
```text
7 Report incident ↓ Security assessment ↓ Containment ↓ Investigation ↓ Remediation ↓ Recovery ↓ Incident closure The security team may request additional information from employees involved in an incident. 19. Security Incident Records Incident records may contain: • Incident ID • Date • Employee ID • Incident category • Severity • Description • Status • Assigned security personnel • Resolution • Closure date The Incident_Report_Log.csv provides the incident-specific records. 20. Employee Responsibilities
```

8. `05_Sprint_Meeting_Minutes_Revised.md` | id `5b68d4896de51a165ca280104c8d3205b049401d703b8ea8e22cf250b2f83fe1` | keyword_rank=8, keyword_score=21.309415874815063
```text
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
```

### RRF top 8 (8 returned)

1. `incident_log.csv` | id `705ec70d9c9aa1837fdcb27db29a2be660e9f05a06cb09b8834236290c917155` | rrf_score=0.03278688524590164, semantic_rank=1, keyword_rank=1
```text
Incident Log - Incident_Log

Columns
• Incident ID
• Employee ID
• Project ID
• Incident Date
• Incident Type
• Severity
• Description
• Detection Method
• Assigned Team
• Status
• Resolution Date

Sheet: incident_log
```

2. `incident_log.csv` | id `46aee7eb6fa19c9a7a3df894b1c82ad37abf640fcc1a3add366d7856647342a1` | rrf_score=0.031054405392392875, semantic_rank=7, keyword_rank=2
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC002
Employee ID: EMP022
Project ID: PRJ002
Incident Date: 21-Feb-26
Incident Type: Infrastructure Alert
Severity: Medium
Description: Unusual resource utilization detected
Detection Method: Infrastructure Monitoring
Assigned Team: Cloud Engineering
Status: Resolved
Resolution Date: 21-Feb-26
Sheet: incident_log
```

3. `incident_log.csv` | id `6965c532dbc2011930ed8f05dec9a16cee8b439f1cd0573f1e97171e02fd3254` | rrf_score=0.031024531024531024, semantic_rank=6, keyword_rank=3
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC001
Employee ID: EMP034
Project ID: PRJ002
Incident Date: 12-Feb-26
Incident Type: Suspicious Login
Severity: High
Description: Multiple unsuccessful authentication attempts detected
Detection Method: SIEM Alert
Assigned Team: Cyber Security
Status: Resolved
Resolution Date: 13-Feb-26
Sheet: incident_log
```

4. `05_Sprint_Meeting_Minutes_Revised.md` | id `5b68d4896de51a165ca280104c8d3205b049401d703b8ea8e22cf250b2f83fe1` | rrf_score=0.030834914611005692, semantic_rank=2, keyword_rank=8
```text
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
```

5. `security policy.pdf` | id `05599b4c751095a88f7ab748c202248f2d2e3f0ae5e5536c22e4657c973172b2` | rrf_score=0.030798389007344232, semantic_rank=3, keyword_rank=7
```text
7 Report incident ↓ Security assessment ↓ Containment ↓ Investigation ↓ Remediation ↓ Recovery ↓ Incident closure The security team may request additional information from employees involved in an incident. 19. Security Incident Records Incident records may contain: • Incident ID • Date • Employee ID • Incident category • Severity • Description • Status • Assigned security personnel • Resolution • Closure date The Incident_Report_Log.csv provides the incident-specific records. 20. Employee Responsibilities
```

6. `03_IT_Information_Security_Policy_Revised.pdf` | id `4c03a9c28695b000b4cafa1e4c4741066d8de0b3b53d0bf70e45dce712380f60` | rrf_score=0.030117753623188408, semantic_rank=4, keyword_rank=9
```text
incidents may include suspected account compromise, malware, lost or stolen devices, unauthorized access, accidental disclosure, suspicious email, exposed credentials or unusual system activity. Employees should report suspected incidents as soon as possible through the designated process. The general response sequence is detection, reporting, security assessment, containment, investigation, remediation, recovery and closure. Incident-specific records are maintained separately in Incident_Report_Log.csv and may contain incident ID, date, employee ID, category, severity, description, status, assigned security personnel, resolution and closure date. An analysis must not claim remediation is complete when the incident record says it is investigating or unresolved.
```

7. `incident_log.csv` | id `d7e31d3b50114c51d1b965cc988738cb3311e88fd378805a43af3180bcadadd9` | rrf_score=0.029910714285714284, semantic_rank=10, keyword_rank=4
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC003
Employee ID: EMP013
Project ID: PRJ001
Incident Date: 04-Mar-26
Incident Type: Access Violation
Severity: High
Description: Unauthorized access attempt detected on an internal service
Detection Method: Security Monitoring
Assigned Team: Cyber Security
Status: Investigating
Resolution Date: —
Sheet: incident_log
```

8. `incident_log.csv` | id `eca312893baf030425e9dd99356684e30c6c68097de9a51f6f284f1e7d053bc1` | rrf_score=0.029857397504456328, semantic_rank=8, keyword_rank=6
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC005
Employee ID: EMP048
Project ID: PRJ002
Incident Date: 28-Mar-26
Incident Type: Network Anomaly
Severity: High
Description: Unusual network traffic detected from an internal endpoint
Detection Method: Network Monitoring
Assigned Team: IT Support
Status: Resolved
Resolution Date: 29-Mar-26
Sheet: incident_log
```

### CrossEncoder reranked (5 returned)

1. `incident_log.csv` | id `6965c532dbc2011930ed8f05dec9a16cee8b439f1cd0573f1e97171e02fd3254` | rerank_score=6.6232805252075195, rrf_score=0.031024531024531024
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC001
Employee ID: EMP034
Project ID: PRJ002
Incident Date: 12-Feb-26
Incident Type: Suspicious Login
Severity: High
Description: Multiple unsuccessful authentication attempts detected
Detection Method: SIEM Alert
Assigned Team: Cyber Security
Status: Resolved
Resolution Date: 13-Feb-26
Sheet: incident_log
```

2. `incident_log.csv` | id `46aee7eb6fa19c9a7a3df894b1c82ad37abf640fcc1a3add366d7856647342a1` | rerank_score=6.5291032791137695, rrf_score=0.031054405392392875
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC002
Employee ID: EMP022
Project ID: PRJ002
Incident Date: 21-Feb-26
Incident Type: Infrastructure Alert
Severity: Medium
Description: Unusual resource utilization detected
Detection Method: Infrastructure Monitoring
Assigned Team: Cloud Engineering
Status: Resolved
Resolution Date: 21-Feb-26
Sheet: incident_log
```

3. `incident_log.csv` | id `eca312893baf030425e9dd99356684e30c6c68097de9a51f6f284f1e7d053bc1` | rerank_score=6.436686038970947, rrf_score=0.029857397504456328
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC005
Employee ID: EMP048
Project ID: PRJ002
Incident Date: 28-Mar-26
Incident Type: Network Anomaly
Severity: High
Description: Unusual network traffic detected from an internal endpoint
Detection Method: Network Monitoring
Assigned Team: IT Support
Status: Resolved
Resolution Date: 29-Mar-26
Sheet: incident_log
```

4. `05_Sprint_Meeting_Minutes_Revised.md` | id `5b68d4896de51a165ca280104c8d3205b049401d703b8ea8e22cf250b2f83fe1` | rerank_score=5.925867080688477, rrf_score=0.030834914611005692
```text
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
```

5. `incident_log.csv` | id `d7e31d3b50114c51d1b965cc988738cb3311e88fd378805a43af3180bcadadd9` | rerank_score=5.823712348937988, rrf_score=0.029910714285714284
```text
This record comes from the Incident Log - Incident_Log.
Incident ID: INC003
Employee ID: EMP013
Project ID: PRJ001
Incident Date: 04-Mar-26
Incident Type: Access Violation
Severity: High
Description: Unauthorized access attempt detected on an internal service
Detection Method: Security Monitoring
Assigned Team: Cyber Security
Status: Investigating
Resolution Date: —
Sheet: incident_log
```

### Search pass: employee_responsibilities

**Query:** employee responsibilities reporting suspected security incidents; IT Service Desk incident security escalation priority handoff communication procedure

### Pinecone dense top 8 (8 returned)

1. `03_it_service_desk_operations_runbook.pdf` | id `9f14bc4b959eb690faac4e651931d75d96512dd9da32ea0eac6b5281ef08e43e` | semantic_rank=1, semantic_score=0.669906735
```text
IT Service Desk Operations Runbook — continued Document ID: DEMO-003 | Page 2 of 5 | Owner: IT Operations 2. Triage and prioritization Triage should consider business impact, urgency, scope, and available workarounds. A priority label is a coordination tool and should not replace judgment or documented escalation rules. Operational considerations If a ticket indicates a potential security incident, follow the existing IT Security Policy and incident reporting process rather than treating it as a routine support request. Control area Expected evidence Ownership Named responsible team or role Traceability Source reference and timestamp Validation Recorded check and outcome Exception Reason, owner, and next action Source relationships Use this document alongside the existing authoritative
```

2. `03_IT_Information_Security_Policy_Revised.pdf` | id `4c03a9c28695b000b4cafa1e4c4741066d8de0b3b53d0bf70e45dce712380f60` | semantic_rank=2, semantic_score=0.633996785
```text
incidents may include suspected account compromise, malware, lost or stolen devices, unauthorized access, accidental disclosure, suspicious email, exposed credentials or unusual system activity. Employees should report suspected incidents as soon as possible through the designated process. The general response sequence is detection, reporting, security assessment, containment, investigation, remediation, recovery and closure. Incident-specific records are maintained separately in Incident_Report_Log.csv and may contain incident ID, date, employee ID, category, severity, description, status, assigned security personnel, resolution and closure date. An analysis must not claim remediation is complete when the incident record says it is investigating or unresolved.
```

3. `security policy.pdf` | id `d0eba7c634f04c795706cb706bf285a429202fc4d2b214d203c0102af7725b66` | semantic_rank=3, semantic_score=0.633634865
```text
credentials • Unusual system activity Employees should report suspected incidents as soon as possible. Incident records are maintained separately in: Incident_Report_Log.csv 18. Incident Response Security incidents may follow this general process: Incident detected ↓
```

4. `05_Sprint_Meeting_Minutes_Revised.md` | id `5b68d4896de51a165ca280104c8d3205b049401d703b8ea8e22cf250b2f83fe1` | semantic_rank=4, semantic_score=0.632754505
```text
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
```

5. `security policy.pdf` | id `6e6fad8a6e5b22ddd5317f2a9cf3783e8e95c2d9de851835830ec71814835b5b` | semantic_rank=5, semantic_score=0.621446609
```text
6 • Malware • Vulnerabilities • Data leakage • Compatibility problems • Unauthorized access Employees should contact IT Support when software installation requires elevated privileges. 16. Security Updates Operating systems, applications, and security software should be maintained with appropriate security updates. Employees should not intentionally disable security updates or endpoint protection without authorization. 17. Security Incidents A security incident may include: • Suspected account compromise • Malware infection • Lost or stolen device • Unauthorized access • Accidental data disclosure • Suspicious email • Exposed credentials • Unusual system activity Employees should report suspected incidents as soon as possible. Incident records are maintained separately in:
```

6. `03_it_service_desk_operations_runbook.pdf` | id `8df16fd7cc9012f823d1af1d60eeff1a28c7b194af95daa2f2884e6d67ed9368` | semantic_rank=6, semantic_score=0.614536464
```text
IT Service Desk Operations Runbook Querya Technologies Pvt. Ltd. | Document ID: DEMO-003 | Owner: IT Operations | Version: 1.0 Synthetic additional knowledge-base document 1. Service desk scope The service desk receives incidents and service requests involving end-user devices, account access, network connectivity, software installation, and collaboration tools. Operational considerations Each ticket should have an identifier, requester, category, priority, creation timestamp, current owner, status, and concise description. Avoid including passwords or unnecessary personal information. Control area Expected evidence Ownership Named responsible team or role Traceability Source reference and timestamp Validation Recorded check and outcome Exception Reason, owner, and next action Source
```

7. `03_IT_Service_Desk_Operations_Runbook_Revised.pdf` | id `28347f4097e4b69f382984dac05970f63bd0c113a20cac3874523be4b49d0bfd` | semantic_rank=7, semantic_score=0.611552238
```text
SYNTHETIC WORKING REVISION — OWNER REVIEW REQUIRED Page 2 of 5 IT Service Desk Operations Runbook — continued Document ID: DEMO-003 | Page 2 of 5 | Owner: IT Operations 2. Triage, impact and prioritization Triage — control 1 Assess business impact, urgency, affected users, service criticality, workaround availability, recurrence, and data sensitivity. Record the basis for the selected priority. Triage — control 2 Use the approved priority matrix where available. This runbook does not invent priority definitions or response-time commitments. If the matrix is unavailable, document impact and urgency and seek confirmation from the service owner. Triage — control 3 Suspicious login activity, malware, suspected data exposure, lost devices, unauthorized access, or unexpected privilege changes
```

8. `03_it_service_desk_operations_runbook.pdf` | id `47014354e187e1a3cd1407a7830588203977ea12da3ac8a09c471cfeea9762dc` | semantic_rank=8, semantic_score=0.60852617
```text
IT Service Desk Operations Runbook — continued Document ID: DEMO-003 | Page 3 of 5 | Owner: IT Operations 3. Assignment and escalation Assign tickets to the team that owns the affected service. Escalate when the ticket exceeds its service target, affects multiple teams, or requires specialist permissions. Operational considerations Record the reason for escalation, receiving team, timestamp, and next action. Do not claim an issue has been resolved until a verification step is recorded. Control area Expected evidence Ownership Named responsible team or role Traceability Source reference and timestamp Validation Recorded check and outcome Exception Reason, owner, and next action Source relationships Use this document alongside the existing authoritative Querya sources where relevant. It does
```

### BM25 sparse top 8 (8 returned)

1. `vendor_contract.docx` | id `006b144091fb041c8a7e38c8f122667a31bfdcf3fddbdd3f291a4b9b53772899` | keyword_rank=1, keyword_score=25.271198350933144
```text
Service

Cyber Security and Security Assessment Services

Contract Period

15-Feb-2025 to 14-Feb-2027

Contract Value

₹1,350,000

Business Purpose

SecureNet Solutions provides specialized security services to support security assessment, vulnerability identification, and incident-response activities.

Services Included

Vulnerability assessment 

Penetration testing 

Security reviews 

Security consulting 

Incident-response assistance 

Security assessment reporting 

Applicable Project

PRJ002 — Project Orion

Security Responsibilities

The vendor must:

Protect confidential information. 

Restrict access to authorized personnel. 

Follow approved security procedures. 

Report suspected security incidents. 

Maintain confidentiality of assessment results. 

Deliverables
```

2. `03_IT_Information_Security_Policy_Revised.pdf` | id `4c03a9c28695b000b4cafa1e4c4741066d8de0b3b53d0bf70e45dce712380f60` | keyword_rank=2, keyword_score=22.6839297993246
```text
incidents may include suspected account compromise, malware, lost or stolen devices, unauthorized access, accidental disclosure, suspicious email, exposed credentials or unusual system activity. Employees should report suspected incidents as soon as possible through the designated process. The general response sequence is detection, reporting, security assessment, containment, investigation, remediation, recovery and closure. Incident-specific records are maintained separately in Incident_Report_Log.csv and may contain incident ID, date, employee ID, category, severity, description, status, assigned security personnel, resolution and closure date. An analysis must not claim remediation is complete when the incident record says it is investigating or unresolved.
```

3. `03_IT_Service_Desk_Operations_Runbook_Revised.pdf` | id `105d080583e746c2e18105a9f6906e09102957156f36b94c247b61a716ad989f` | keyword_rank=3, keyword_score=22.171504621067204
```text
SYNTHETIC WORKING REVISION — OWNER REVIEW REQUIRED Page 3 of 5 IT Service Desk Operations Runbook — continued Document ID: DEMO-003 | Page 3 of 5 | Owner: IT Operations 3. Assignment, escalation and communication Assignment — control 1 Assign tickets to the team that owns the affected service or has the required expertise and permissions. Use the service catalog or ownership record rather than guessing. Assignment — control 2 Escalate when a ticket exceeds an applicable service target, affects multiple teams, requires specialist access, causes significant interruption, or suggests security or compliance concerns. Assignment — control 3 A handoff should include ticket ID, confirmed symptoms, attempted steps, timestamps, evidence location, impact, workaround, outstanding questions, and
```

4. `03_IT_Service_Desk_Operations_Runbook_Revised.pdf` | id `e0b0dda4db1d00b73ade069c57cd2cf36982464ecd3e726c676dd7bbda313860` | keyword_rank=4, keyword_score=22.137033149238043
```text
Triage — control 3 Suspicious login activity, malware, suspected data exposure, lost devices, unauthorized access, or unexpected privilege changes may require the existing IT Security Policy and incident-reporting process. Triage — control 4 Search for related tickets and link them when appropriate. Do not merge similar reports if their causes or security implications may differ. Triage — control 5 Record category, priority, observed impact, workaround status, related ticket references, and reason for escalation. Mark an assessment provisional when key facts remain unconfirmed.
```

5. `06_Vendor_Contract_Service_Register_Revised.docx` | id `c096010e123862dd90f9717df5cfc0824b9095cfe26ed9214bf056fb5ff42497` | keyword_rank=5, keyword_score=22.113013162655104
```text
4. Contract CNT002 — SecureNet Solutions

SecureNet provides cyber security and security assessment services for Project Orion. Services include vulnerability assessment, penetration testing, security reviews, consulting, incident-response assistance and assessment reporting. Responsibilities include protecting confidential information, restricting access to authorized personnel, following approved procedures, reporting suspected incidents and maintaining confidentiality of assessment results. Deliverables include security assessment reports, vulnerability findings, risk observations, recommended remediation actions and review documentation. The register does not state that the vendor independently approves internal risk acceptance or replaces the organization’s security team.
```

6. `03_it_service_desk_operations_runbook.pdf` | id `9f14bc4b959eb690faac4e651931d75d96512dd9da32ea0eac6b5281ef08e43e` | keyword_rank=6, keyword_score=22.026788216547093
```text
IT Service Desk Operations Runbook — continued Document ID: DEMO-003 | Page 2 of 5 | Owner: IT Operations 2. Triage and prioritization Triage should consider business impact, urgency, scope, and available workarounds. A priority label is a coordination tool and should not replace judgment or documented escalation rules. Operational considerations If a ticket indicates a potential security incident, follow the existing IT Security Policy and incident reporting process rather than treating it as a routine support request. Control area Expected evidence Ownership Named responsible team or role Traceability Source reference and timestamp Validation Recorded check and outcome Exception Reason, owner, and next action Source relationships Use this document alongside the existing authoritative
```

7. `security policy.pdf` | id `d0eba7c634f04c795706cb706bf285a429202fc4d2b214d203c0102af7725b66` | keyword_rank=7, keyword_score=22.0058317920582
```text
credentials • Unusual system activity Employees should report suspected incidents as soon as possible. Incident records are maintained separately in: Incident_Report_Log.csv 18. Incident Response Security incidents may follow this general process: Incident detected ↓
```

8. `security policy.pdf` | id `6e6fad8a6e5b22ddd5317f2a9cf3783e8e95c2d9de851835830ec71814835b5b` | keyword_rank=8, keyword_score=21.481574065157005
```text
6 • Malware • Vulnerabilities • Data leakage • Compatibility problems • Unauthorized access Employees should contact IT Support when software installation requires elevated privileges. 16. Security Updates Operating systems, applications, and security software should be maintained with appropriate security updates. Employees should not intentionally disable security updates or endpoint protection without authorization. 17. Security Incidents A security incident may include: • Suspected account compromise • Malware infection • Lost or stolen device • Unauthorized access • Accidental data disclosure • Suspicious email • Exposed credentials • Unusual system activity Employees should report suspected incidents as soon as possible. Incident records are maintained separately in:
```

### RRF top 8 (8 returned)

1. `03_IT_Information_Security_Policy_Revised.pdf` | id `4c03a9c28695b000b4cafa1e4c4741066d8de0b3b53d0bf70e45dce712380f60` | rrf_score=0.03225806451612903, semantic_rank=2, keyword_rank=2
```text
incidents may include suspected account compromise, malware, lost or stolen devices, unauthorized access, accidental disclosure, suspicious email, exposed credentials or unusual system activity. Employees should report suspected incidents as soon as possible through the designated process. The general response sequence is detection, reporting, security assessment, containment, investigation, remediation, recovery and closure. Incident-specific records are maintained separately in Incident_Report_Log.csv and may contain incident ID, date, employee ID, category, severity, description, status, assigned security personnel, resolution and closure date. An analysis must not claim remediation is complete when the incident record says it is investigating or unresolved.
```

2. `03_it_service_desk_operations_runbook.pdf` | id `9f14bc4b959eb690faac4e651931d75d96512dd9da32ea0eac6b5281ef08e43e` | rrf_score=0.031544957774465976, semantic_rank=1, keyword_rank=6
```text
IT Service Desk Operations Runbook — continued Document ID: DEMO-003 | Page 2 of 5 | Owner: IT Operations 2. Triage and prioritization Triage should consider business impact, urgency, scope, and available workarounds. A priority label is a coordination tool and should not replace judgment or documented escalation rules. Operational considerations If a ticket indicates a potential security incident, follow the existing IT Security Policy and incident reporting process rather than treating it as a routine support request. Control area Expected evidence Ownership Named responsible team or role Traceability Source reference and timestamp Validation Recorded check and outcome Exception Reason, owner, and next action Source relationships Use this document alongside the existing authoritative
```

3. `security policy.pdf` | id `d0eba7c634f04c795706cb706bf285a429202fc4d2b214d203c0102af7725b66` | rrf_score=0.030798389007344232, semantic_rank=3, keyword_rank=7
```text
credentials • Unusual system activity Employees should report suspected incidents as soon as possible. Incident records are maintained separately in: Incident_Report_Log.csv 18. Incident Response Security incidents may follow this general process: Incident detected ↓
```

4. `03_IT_Service_Desk_Operations_Runbook_Revised.pdf` | id `105d080583e746c2e18105a9f6906e09102957156f36b94c247b61a716ad989f` | rrf_score=0.030158730158730156, semantic_rank=10, keyword_rank=3
```text
SYNTHETIC WORKING REVISION — OWNER REVIEW REQUIRED Page 3 of 5 IT Service Desk Operations Runbook — continued Document ID: DEMO-003 | Page 3 of 5 | Owner: IT Operations 3. Assignment, escalation and communication Assignment — control 1 Assign tickets to the team that owns the affected service or has the required expertise and permissions. Use the service catalog or ownership record rather than guessing. Assignment — control 2 Escalate when a ticket exceeds an applicable service target, affects multiple teams, requires specialist access, causes significant interruption, or suggests security or compliance concerns. Assignment — control 3 A handoff should include ticket ID, confirmed symptoms, attempted steps, timestamps, evidence location, impact, workaround, outstanding questions, and
```

5. `security policy.pdf` | id `6e6fad8a6e5b22ddd5317f2a9cf3783e8e95c2d9de851835830ec71814835b5b` | rrf_score=0.030090497737556562, semantic_rank=5, keyword_rank=8
```text
6 • Malware • Vulnerabilities • Data leakage • Compatibility problems • Unauthorized access Employees should contact IT Support when software installation requires elevated privileges. 16. Security Updates Operating systems, applications, and security software should be maintained with appropriate security updates. Employees should not intentionally disable security updates or endpoint protection without authorization. 17. Security Incidents A security incident may include: • Suspected account compromise • Malware infection • Lost or stolen device • Unauthorized access • Accidental data disclosure • Suspicious email • Exposed credentials • Unusual system activity Employees should report suspected incidents as soon as possible. Incident records are maintained separately in:
```

6. `security policy.pdf` | id `05599b4c751095a88f7ab748c202248f2d2e3f0ae5e5536c22e4657c973172b2` | rrf_score=0.025645240835114255, semantic_rank=17, keyword_rank=19
```text
7 Report incident ↓ Security assessment ↓ Containment ↓ Investigation ↓ Remediation ↓ Recovery ↓ Incident closure The security team may request additional information from employees involved in an incident. 19. Security Incident Records Incident records may contain: • Incident ID • Date • Employee ID • Incident category • Severity • Description • Status • Assigned security personnel • Resolution • Closure date The Incident_Report_Log.csv provides the incident-specific records. 20. Employee Responsibilities
```

7. `vendor_contract.docx` | id `006b144091fb041c8a7e38c8f122667a31bfdcf3fddbdd3f291a4b9b53772899` | rrf_score=0.01639344262295082, keyword_rank=1
```text
Service

Cyber Security and Security Assessment Services

Contract Period

15-Feb-2025 to 14-Feb-2027

Contract Value

₹1,350,000

Business Purpose

SecureNet Solutions provides specialized security services to support security assessment, vulnerability identification, and incident-response activities.

Services Included

Vulnerability assessment 

Penetration testing 

Security reviews 

Security consulting 

Incident-response assistance 

Security assessment reporting 

Applicable Project

PRJ002 — Project Orion

Security Responsibilities

The vendor must:

Protect confidential information. 

Restrict access to authorized personnel. 

Follow approved security procedures. 

Report suspected security incidents. 

Maintain confidentiality of assessment results. 

Deliverables
```

8. `05_Sprint_Meeting_Minutes_Revised.md` | id `5b68d4896de51a165ca280104c8d3205b049401d703b8ea8e22cf250b2f83fe1` | rrf_score=0.015625, semantic_rank=4
```text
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
```

### CrossEncoder reranked (5 returned)

1. `03_IT_Information_Security_Policy_Revised.pdf` | id `4c03a9c28695b000b4cafa1e4c4741066d8de0b3b53d0bf70e45dce712380f60` | rerank_score=2.9077398777008057, rrf_score=0.03225806451612903
```text
incidents may include suspected account compromise, malware, lost or stolen devices, unauthorized access, accidental disclosure, suspicious email, exposed credentials or unusual system activity. Employees should report suspected incidents as soon as possible through the designated process. The general response sequence is detection, reporting, security assessment, containment, investigation, remediation, recovery and closure. Incident-specific records are maintained separately in Incident_Report_Log.csv and may contain incident ID, date, employee ID, category, severity, description, status, assigned security personnel, resolution and closure date. An analysis must not claim remediation is complete when the incident record says it is investigating or unresolved.
```

2. `03_it_service_desk_operations_runbook.pdf` | id `9f14bc4b959eb690faac4e651931d75d96512dd9da32ea0eac6b5281ef08e43e` | rerank_score=2.5230472087860107, rrf_score=0.031544957774465976
```text
IT Service Desk Operations Runbook — continued Document ID: DEMO-003 | Page 2 of 5 | Owner: IT Operations 2. Triage and prioritization Triage should consider business impact, urgency, scope, and available workarounds. A priority label is a coordination tool and should not replace judgment or documented escalation rules. Operational considerations If a ticket indicates a potential security incident, follow the existing IT Security Policy and incident reporting process rather than treating it as a routine support request. Control area Expected evidence Ownership Named responsible team or role Traceability Source reference and timestamp Validation Recorded check and outcome Exception Reason, owner, and next action Source relationships Use this document alongside the existing authoritative
```

3. `security policy.pdf` | id `05599b4c751095a88f7ab748c202248f2d2e3f0ae5e5536c22e4657c973172b2` | rerank_score=1.6713294982910156, rrf_score=0.025645240835114255
```text
7 Report incident ↓ Security assessment ↓ Containment ↓ Investigation ↓ Remediation ↓ Recovery ↓ Incident closure The security team may request additional information from employees involved in an incident. 19. Security Incident Records Incident records may contain: • Incident ID • Date • Employee ID • Incident category • Severity • Description • Status • Assigned security personnel • Resolution • Closure date The Incident_Report_Log.csv provides the incident-specific records. 20. Employee Responsibilities
```

4. `security policy.pdf` | id `d0eba7c634f04c795706cb706bf285a429202fc4d2b214d203c0102af7725b66` | rerank_score=1.5508602857589722, rrf_score=0.030798389007344232
```text
credentials • Unusual system activity Employees should report suspected incidents as soon as possible. Incident records are maintained separately in: Incident_Report_Log.csv 18. Incident Response Security incidents may follow this general process: Incident detected ↓
```

5. `03_IT_Service_Desk_Operations_Runbook_Revised.pdf` | id `105d080583e746c2e18105a9f6906e09102957156f36b94c247b61a716ad989f` | rerank_score=1.159583568572998, rrf_score=0.030158730158730156
```text
SYNTHETIC WORKING REVISION — OWNER REVIEW REQUIRED Page 3 of 5 IT Service Desk Operations Runbook — continued Document ID: DEMO-003 | Page 3 of 5 | Owner: IT Operations 3. Assignment, escalation and communication Assignment — control 1 Assign tickets to the team that owns the affected service or has the required expertise and permissions. Use the service catalog or ownership record rather than guessing. Assignment — control 2 Escalate when a ticket exceeds an applicable service target, affects multiple teams, requires specialist access, causes significant interruption, or suggests security or compliance concerns. Assignment — control 3 A handoff should include ticket ID, confirmed symptoms, attempted steps, timestamps, evidence location, impact, workaround, outstanding questions, and
```

**Final context sent to the LLM**

```text
SOURCE: incident_log.csv
  source_file: incident_log.csv
  EVIDENCE 1
    requirement: structured
    location: Rows 2, 4, 6
    evidence:
      ## High-severity incident records
      
      | Incident ID | Employee ID | Project ID | Incident Date | Incident Type | Severity | Description | Detection Method | Assigned Team | Status | Resolution Date | Source row |
      |---|---|---|---|---|---|---|---|---|---|---|---|
      | INC001 | EMP034 | PRJ002 | 12-Feb-26 | Suspicious Login | High | Multiple unsuccessful authentication attempts detected | SIEM Alert | Cyber Security | Resolved | 13-Feb-26 | 2 |
      | INC003 | EMP013 | PRJ001 | 04-Mar-26 | Access Violation | High | Unauthorized access attempt detected on an internal service | Security Monitoring | Cyber Security | Investigating | — | 4 |
      | INC005 | EMP048 | PRJ002 | 28-Mar-26 | Network Anomaly | High | Unusual network traffic detected from an internal endpoint | Network Monitoring | IT Support | Resolved | 29-Mar-26 | 6 |

SOURCE: 03_IT_Information_Security_Policy_Revised.pdf
  source_file: 03_IT_Information_Security_Policy_Revised.pdf
  source_type: document
  EVIDENCE 1
    location: Page 2
    page_number: 2
    chunk_id: 4
    evidence:
      8. Incident reporting and response
      incidents may include suspected account compromise, malware, lost or stolen devices, unauthorized access, accidental disclosure, suspicious email, exposed credentials or unusual system activity. Employees should report suspected incidents as soon as possible through the designated process. The general response sequence is detection, reporting, security assessment, containment, investigation, remediation, recovery and closure. Incident-specific records are maintained separately in Incident_Report_Log.csv and may contain incident ID, date, employee ID, category, severity, description, status, assigned security personnel, resolution and closure date. An analysis must not claim remediation is complete when the incident record says it is investigating or unresolved.

SOURCE: 03_IT_Service_Desk_Operations_Runbook_Revised.pdf
  source_file: 03_IT_Service_Desk_Operations_Runbook_Revised.pdf
  source_type: document
  EVIDENCE 1
    location: Page 3
    page_number: 3
    evidence:
      3. Assignment, escalation and communication Assignment — control 1 Assign tickets to the team that owns the affected service or has the required expertise and permissions. Use the service catalog or ownership record rather than guessing. Assignment — control 2 Escalate when a ticket exceeds an applicable service target, affects multiple teams, requires specialist access, causes significant interruption, or suggests security or compliance concerns. Assignment — control 3 A handoff should include ticket ID, confirmed symptoms, attempted steps, timestamps, evidence location, impact, workaround, outstanding questions, and

SOURCE: 05_Sprint_Meeting_Minutes_Revised.md
  source_file: 05_Sprint_Meeting_Minutes_Revised.md
  source_type: markdown
  EVIDENCE 1
    chunk_id: 7
    evidence:
      and confirmed that high-severity incidents require immediate
      investigation route
      high-severity security alerts to Cyber Security for review
```

**Final retrieved documents:** incident_log.csv, 03_IT_Information_Security_Policy_Revised.pdf, 03_IT_Service_Desk_Operations_Runbook_Revised.pdf, 05_Sprint_Meeting_Minutes_Revised.md

## Test 2 — Orion

**Original query**

An employee working full-time on Project Orion becomes unavailable for two weeks. Analyze the potential impact on project milestones, identify possible backup employees from the available records, and recommend a mitigation plan. Clearly distinguish verified facts, assumptions, and missing information. Cite the project allocation records and relevant sprint meeting minutes.

**Extracted metadata filter:** `None`

**Planner steps**

```json
{
  "tools": [
    "hybrid_retrieval"
  ],
  "steps": [
    {
      "step": 1,
      "tool": "hybrid_retrieval",
      "query": "An employee working full-time on Project Orion becomes unavailable for two weeks. Analyze the potential impact on project milestones, identify possible backup employees from the available records, and recommend a mitigation plan. Clearly distinguish verified facts, assumptions, and missing information. Cite the project allocation records and relevant sprint meeting minutes.",
      "purpose": "Execute hybrid vector and BM25 retrieval with RRF and Cross-Encoder reranking"
    }
  ],
  "search_queries": [
    "An employee working full-time on Project Orion becomes unavailable for two weeks. Analyze the potential impact on project milestones, identify possible backup employees from the available records, and recommend a mitigation plan. Clearly distinguish verified facts, assumptions, and missing information. Cite the project allocation records and relevant sprint meeting minutes."
  ],
  "needs_follow_up": false,
  "reasoning": "Heuristic multi-step plan with 1 step(s) based on query requirements."
}
```

**Query expansions**

- `allocations`: project allocation
- `projects`: projects
- `staffing_scenario_evidence`: employee engineering skills qualifications availability workload project sprint meeting minutes action owner milestone due date status

### Search pass: original

**Query:** An employee working full-time on Project Orion becomes unavailable for two weeks. Analyze the potential impact on project milestones, identify possible backup employees from the available records, and recommend a mitigation plan. Clearly distinguish verified facts, assumptions, and missing information. Cite the project allocation records and relevant sprint meeting minutes.

### Pinecone dense top 8 (8 returned)

1. `05_Sprint_Meeting_Minutes_Revised.md` | id `16199dee9072a8b105a3b4e3e52f8fb40c755b92871d33ea654211c75fc1ba33` | semantic_rank=1, semantic_score=0.5911116
```text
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
```

2. `02_Global_Leave_Time_Off_Policy_Revised.pdf` | id `3b39c1dce2b5c003d1a8a573f955e0f3c0168e37fb876e9a3f0ee1bcb54fdd92` | semantic_rank=2, semantic_score=0.556032658
```text
a proposed change introduces a new approver, escalation route or system field, the change owner must update process instructions, permissions, forms, notifications and tests. 10. Project assignment and operational coverage Leave approval should consider active project responsibilities. Employees assigned to projects should communicate important responsibilities before planned leave. Critical activities include production releases, security incidents, major client deliverables, scheduled deployments and milestones; employees may be asked to coordinate coverage with their manager. Project assignments are maintained separately in Employee_Project_Allocation.xlsx. The allocation record can identify project role and reporting context, but it does not by itself prove that a specific backup
```

3. `05_Sprint_Meeting_Minutes_Revised.md` | id `ecea2f8997a29f9f3f85c6f7aed1f6339055f3e74ea1888ab380a53b36deaa09` | semantic_rank=3, semantic_score=0.555952489
```text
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
```

4. `Sprint_Meeting_Minutes.md` | id `ee6143eceb001424f8bd5d086f4a57dd2450bafa0d7ed015291c7bf56b0bab11` | semantic_rank=4, semantic_score=0.554012835
```text
Meeting 2 — Project Orion
```

5. `01_HR_Employee_Handbook_Revised.pdf` | id `131fd5ea1c2068b87803aa521cc155466f38ba98acbac829c1c5e570a4ad99e4` | semantic_rank=5, semantic_score=0.533571064
```text
should use the applicable HR process and wait for approval before making non-emergency commitments based on planned leave. For employees assigned to critical project activities—such as production releases, security incidents, major client deliverables, deployments or milestones—coverage should be coordinated with the reporting manager and project team. The handbook should refer to the leave policy rather than independently duplicating entitlement numbers. 7. Reporting, project assignments and development Employees generally report to a designated manager or team lead. Reporting relationships may depend on department, designation, project assignment and organizational structure. Project allocation records are the source for project-specific role, allocation and assignment dates.
```

6. `05_Sprint_Meeting_Minutes_Revised.md` | id `048d097a9d124885d6075b0d7d0c9b2eba96cc3cb63aa87ea6c541e827eb375d` | semantic_rank=6, semantic_score=0.533344865
```text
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
```

7. `Sprint_Meeting_Minutes.md` | id `bd0515687562a56d6d5b80877d45088603d2c4231ed2af654706b56afaabf46b` | semantic_rank=7, semantic_score=0.530712306
```text
Key Portfolio Decisions

1. Project teams will continue using the existing project reporting structure.
2. Project-level risks will be reviewed during sprint meetings.
3. Resource allocation will continue to be tracked through the project allocation register.
4. Project expenses will be monitored against the approved and revised budgets.
5. Security-related incidents must follow the organization's security procedures.
```

8. `Sprint_Meeting_Minutes.md` | id `e6fecfacfca36f61ceb8281edc37ad80aab1c1af1c3b108a57414b7241a3ff43` | semantic_rank=8, semantic_score=0.527490258
```text
Risks

- The shorter project timeline may require careful resource planning.
- Additional application changes could affect the completion schedule.
- Additional expenditure requires budget monitoring.

---
```

### BM25 sparse top 8 (8 returned)

1. `17_Project_Risk_Dependency_Register_Guide_Revised.pdf` | id `f28b38cfff494982e39d7db2271ca589299ae3f8bd4811ded20edf43ecfa9c3e` | keyword_rank=1, keyword_score=39.24469807302702
```text
register quality — control 2 Record unique risk ID, project/workstream ID, description, cause, impact, likelihood, impact rating, owner, mitigation, contingency where needed, review date, status, evidence, and decision history. Risk identification and register quality — control 3 Link risks to project records, meeting decisions, requirements, supplier commitments, or dependency entries. Separate confirmed facts from assumptions and note uncertainty. Risk identification and register quality — control 4 Risk owners should review exposure and actions regularly. A risk without a clear owner or next review date is difficult to manage and should be corrected. Risk identification and register quality — control 5 This guide supplements existing sprint meeting minutes and project portfolio
```

2. `17_Project_Risk_Dependency_Register_Guide_Revised.pdf` | id `b20eca0dbabdf028379cd051d275fb84b3b44956ac4d927b291e5858da1ba648` | keyword_rank=2, keyword_score=37.43944637877693
```text
be corrected. Risk identification and register quality — control 5 This guide supplements existing sprint meeting minutes and project portfolio records; it does not create new project facts or dates.
```

3. `01_HR_Employee_Handbook_Revised.pdf` | id `dfb019900bd7679e2386b4b65f1cfcd85c9e07aebd101bf5005c7627e8756e2a` | keyword_rank=3, keyword_score=37.108083905342454
```text
Register records assigned equipment; and the project allocation register records project-specific assignments. The organization chart represents organizational reporting, while project records may show a different project reporting relationship. When two sources appear inconsistent, retain both source references, identify the conflict, and request confirmation from the document owner rather than silently choosing a value. 4. Change-impact principle A proposed change should be recorded with its current wording or value, proposed wording or value, reason, effective date, owner, approval status and affected sources. The change analyst should distinguish (a) directly documented dependencies, (b) likely operational impacts inferred from those dependencies, and (c) unanswered questions. The
```

4. `05_Sprint_Meeting_Minutes_Revised.md` | id `dd543e1a94939ef78080fb7d0ff9588aaa8b969dd7ecff7921dd456304e3cedd` | keyword_rank=4, keyword_score=36.4204969557599
```text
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
```

5. `01_HR_Employee_Handbook_Revised.pdf` | id `131fd5ea1c2068b87803aa521cc155466f38ba98acbac829c1c5e570a4ad99e4` | keyword_rank=5, keyword_score=36.18423844358211
```text
should use the applicable HR process and wait for approval before making non-emergency commitments based on planned leave. For employees assigned to critical project activities—such as production releases, security incidents, major client deliverables, deployments or milestones—coverage should be coordinated with the reporting manager and project team. The handbook should refer to the leave policy rather than independently duplicating entitlement numbers. 7. Reporting, project assignments and development Employees generally report to a designated manager or team lead. Reporting relationships may depend on department, designation, project assignment and organizational structure. Project allocation records are the source for project-specific role, allocation and assignment dates.
```

6. `security policy.pdf` | id `b2c71f59066ad18b09bfa76d67d651d84a7eb84b64b05592f942c94e8dabb4bb` | keyword_rank=6, keyword_score=36.081572737801814
```text
• Changes designation • Changes project • Takes on additional responsibilities • Leaves the organization The Employee Directory and project allocation records provide employee and project information used to support appropriate access decisions. 23. Employee Offboarding When an employee leaves the organization, appropriate access should be revoked. The offboarding process may include: 1. Account deactivation
```

7. `17_Project_Risk_Dependency_Register_Guide_Revised.pdf` | id `69a8db187b4bc10a367eb4d2e0e0ca8fd8cbd409c78d073300db0aa22a0dc82e` | keyword_rank=7, keyword_score=34.4231510458675
```text
Portfolio reporting and review — control 3 Use sprint minutes and portfolio records as evidence for decisions and milestones. Link each action to an owner, due date, and status rather than replacing authoritative records with an informal summary. Portfolio reporting and review — control 4 Review whether every material risk has a clear statement, owner, score rationale, mitigation, contingency where needed, next review, and linked evidence. Check both provider and receiver for dependencies. Portfolio reporting and review — control 5 Use recurring causes—unclear ownership, late approvals, supplier uncertainty, unavailable specialists, incomplete requirements, or untested releases—to improve planning. This guide does not create project dates, budgets, or risk ratings.
```

8. `01_HR_Employee_Handbook_Revised.pdf` | id `75bf9b51d3e695191a6b3bafb9eba94b9f24b2668e96dcf8538fb8766d0a4999` | keyword_rank=8, keyword_score=34.24825063721729
```text
WORKING REVISION — owner approval required before official use Page 5 HR Employee Handbook — continued 17. Employee change scenarios and impact evidence When a proposed change affects an employee’s role, reporting line, location, benefits or project allocation, use the exact Employee ID to connect records. Confirm the current directory entry, project allocation, equipment assignment and applicable policy. A role change may require an access review under the Information Security Policy, while a project change may affect leave coordination and project ownership. These are cross-document dependencies; they do not establish a specific permission change or new reporting manager without authoritative records. The report should list evidence, uncertainty and the owner who must confirm the change.
```

### RRF top 8 (8 returned)

1. `01_HR_Employee_Handbook_Revised.pdf` | id `131fd5ea1c2068b87803aa521cc155466f38ba98acbac829c1c5e570a4ad99e4` | rrf_score=0.03076923076923077, semantic_rank=5, keyword_rank=5
```text
should use the applicable HR process and wait for approval before making non-emergency commitments based on planned leave. For employees assigned to critical project activities—such as production releases, security incidents, major client deliverables, deployments or milestones—coverage should be coordinated with the reporting manager and project team. The handbook should refer to the leave policy rather than independently duplicating entitlement numbers. 7. Reporting, project assignments and development Employees generally report to a designated manager or team lead. Reporting relationships may depend on department, designation, project assignment and organizational structure. Project allocation records are the source for project-specific role, allocation and assignment dates.
```

2. `05_Sprint_Meeting_Minutes_Revised.md` | id `dd543e1a94939ef78080fb7d0ff9588aaa8b969dd7ecff7921dd456304e3cedd` | rrf_score=0.029709507042253523, semantic_rank=11, keyword_rank=4
```text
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
```

3. `security policy.pdf` | id `b2c71f59066ad18b09bfa76d67d651d84a7eb84b64b05592f942c94e8dabb4bb` | rrf_score=0.027809742999616416, semantic_rank=19, keyword_rank=6
```text
• Changes designation • Changes project • Takes on additional responsibilities • Leaves the organization The Employee Directory and project allocation records provide employee and project information used to support appropriate access decisions. 23. Employee Offboarding When an employee leaves the organization, appropriate access should be revoked. The offboarding process may include: 1. Account deactivation
```

4. `05_Sprint_Meeting_Minutes_Revised.md` | id `16199dee9072a8b105a3b4e3e52f8fb40c755b92871d33ea654211c75fc1ba33` | rrf_score=0.01639344262295082, semantic_rank=1
```text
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
```

5. `17_Project_Risk_Dependency_Register_Guide_Revised.pdf` | id `f28b38cfff494982e39d7db2271ca589299ae3f8bd4811ded20edf43ecfa9c3e` | rrf_score=0.01639344262295082, keyword_rank=1
```text
register quality — control 2 Record unique risk ID, project/workstream ID, description, cause, impact, likelihood, impact rating, owner, mitigation, contingency where needed, review date, status, evidence, and decision history. Risk identification and register quality — control 3 Link risks to project records, meeting decisions, requirements, supplier commitments, or dependency entries. Separate confirmed facts from assumptions and note uncertainty. Risk identification and register quality — control 4 Risk owners should review exposure and actions regularly. A risk without a clear owner or next review date is difficult to manage and should be corrected. Risk identification and register quality — control 5 This guide supplements existing sprint meeting minutes and project portfolio
```

6. `02_Global_Leave_Time_Off_Policy_Revised.pdf` | id `3b39c1dce2b5c003d1a8a573f955e0f3c0168e37fb876e9a3f0ee1bcb54fdd92` | rrf_score=0.016129032258064516, semantic_rank=2
```text
a proposed change introduces a new approver, escalation route or system field, the change owner must update process instructions, permissions, forms, notifications and tests. 10. Project assignment and operational coverage Leave approval should consider active project responsibilities. Employees assigned to projects should communicate important responsibilities before planned leave. Critical activities include production releases, security incidents, major client deliverables, scheduled deployments and milestones; employees may be asked to coordinate coverage with their manager. Project assignments are maintained separately in Employee_Project_Allocation.xlsx. The allocation record can identify project role and reporting context, but it does not by itself prove that a specific backup
```

7. `17_Project_Risk_Dependency_Register_Guide_Revised.pdf` | id `b20eca0dbabdf028379cd051d275fb84b3b44956ac4d927b291e5858da1ba648` | rrf_score=0.016129032258064516, keyword_rank=2
```text
be corrected. Risk identification and register quality — control 5 This guide supplements existing sprint meeting minutes and project portfolio records; it does not create new project facts or dates.
```

8. `05_Sprint_Meeting_Minutes_Revised.md` | id `ecea2f8997a29f9f3f85c6f7aed1f6339055f3e74ea1888ab380a53b36deaa09` | rrf_score=0.015873015873015872, semantic_rank=3
```text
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
```

### CrossEncoder reranked (5 returned)

1. `05_Sprint_Meeting_Minutes_Revised.md` | id `dd543e1a94939ef78080fb7d0ff9588aaa8b969dd7ecff7921dd456304e3cedd` | rerank_score=-1.6375818252563477, rrf_score=0.029709507042253523
```text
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
```

2. `05_Sprint_Meeting_Minutes_Revised.md` | id `16199dee9072a8b105a3b4e3e52f8fb40c755b92871d33ea654211c75fc1ba33` | rerank_score=-2.1008896827697754, rrf_score=0.01639344262295082
```text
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
```

3. `05_Sprint_Meeting_Minutes_Revised.md` | id `ecea2f8997a29f9f3f85c6f7aed1f6339055f3e74ea1888ab380a53b36deaa09` | rerank_score=-2.4135260581970215, rrf_score=0.015873015873015872
```text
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
```

4. `Sprint_Meeting_Minutes.md` | id `ee6143eceb001424f8bd5d086f4a57dd2450bafa0d7ed015291c7bf56b0bab11` | rerank_score=-2.8731255531311035, rrf_score=0.015625
```text
Meeting 2 — Project Orion
```

5. `02_Global_Leave_Time_Off_Policy_Revised.pdf` | id `3b39c1dce2b5c003d1a8a573f955e0f3c0168e37fb876e9a3f0ee1bcb54fdd92` | rerank_score=-3.261615037918091, rrf_score=0.016129032258064516
```text
a proposed change introduces a new approver, escalation route or system field, the change owner must update process instructions, permissions, forms, notifications and tests. 10. Project assignment and operational coverage Leave approval should consider active project responsibilities. Employees assigned to projects should communicate important responsibilities before planned leave. Critical activities include production releases, security incidents, major client deliverables, scheduled deployments and milestones; employees may be asked to coordinate coverage with their manager. Project assignments are maintained separately in Employee_Project_Allocation.xlsx. The allocation record can identify project role and reporting context, but it does not by itself prove that a specific backup
```

### Search pass: allocations

**Query:** project allocation

### Pinecone dense top 8 (8 returned)

1. `01_HR_Employee_Handbook_Revised.pdf` | id `9b55a37617541bda20d010560a5f7e282ffa47759702be17d87fe029f192ccf1` | semantic_rank=1, semantic_score=0.596521497
```text
assignment and organizational structure. Project allocation records are the source for project-specific role, allocation and assignment dates. Development may include training, technical workshops, mentoring, internal learning, project-based learning and leadership development. Managers should discuss development objectives periodically. A proposed reporting or allocation change should trigger a check of project ownership, workload, approvals, access permissions and any outstanding action items; these checks are candidate impacts and must be confirmed against the relevant records. 8. Workplace conduct and equal opportunity Employees must treat colleagues respectfully, communicate professionally, avoid harassment and discrimination, protect company information, follow applicable policies
```

2. `Sprint_Meeting_Minutes.md` | id `bd0515687562a56d6d5b80877d45088603d2c4231ed2af654706b56afaabf46b` | semantic_rank=2, semantic_score=0.582106233
```text
Key Portfolio Decisions

1. Project teams will continue using the existing project reporting structure.
2. Project-level risks will be reviewed during sprint meetings.
3. Resource allocation will continue to be tracked through the project allocation register.
4. Project expenses will be monitored against the approved and revised budgets.
5. Security-related incidents must follow the organization's security procedures.
```

3. `Project Portfolio.pptx` | id `39bd64497b3d31751cf2b6f8b453a710cf15122e439c473408c26e87bf60320c` | semantic_rank=3, semantic_score=0.572303295
```text
Project Portfolio & Financial Overview

ACTIVE PROJECTS OVERVIEW

Querya Technologies is managing four active projects, including Alpha, Orion, Phoenix, and Atlas, with a total revised budget of ₹20.70 million.

FINANCIAL UTILIZATION METRICS

As of now, total expenditure stands at ₹14.575 million, resulting in an overall budget utilization rate of 70.41% across all projects.

CROSS-FUNCTIONAL COLLABORATION

The portfolio involves 50 employee assignments across various departments, ensuring effective collaboration in technology and business functions.

Made with SlideMaker.app
```

4. `Sprint_Meeting_Minutes.md` | id `e6fecfacfca36f61ceb8281edc37ad80aab1c1af1c3b108a57414b7241a3ff43` | semantic_rank=4, semantic_score=0.565008044
```text
Risks

- The shorter project timeline may require careful resource planning.
- Additional application changes could affect the completion schedule.
- Additional expenditure requires budget monitoring.

---
```

5. `Project Portfolio.pptx` | id `83dc8e0e09e4d2387abf2ad82b1e6a9af415bcfd9c475a4533ca3c2aab7e6c56` | semantic_rank=5, semantic_score=0.555583119
```text
Key Takeaways

The 2025-2026 project portfolio showcases four active initiatives: Alpha, Orion, Phoenix, and Atlas, with a total revised budget of ₹20.70 million. Key insights include a 70.41% overall budget utilization and significant cross-functional collaboration. Moving forward, prioritizing resource allocation and risk management will be essential for project success and timely delivery. Emphasizing innovation and efficiency will drive Querya Technologies towards achieving its strategic objectives.

Made with SlideMaker.app
```

6. `Project Portfolio.pptx` | id `ea2c5fd6c772b34f0edd2f96556783044c91a87d32986b2ac05a787eed839e9b` | semantic_rank=6, semantic_score=0.551628828
```text
Portfolio Overview

1

Active Projects Summary

The portfolio includes four active projects: Alpha, Orion, Phoenix, and Atlas, focusing on AI, cloud infrastructure, and enterprise applications.

2

Total Budget Overview

The total revised budget for the portfolio stands at ₹20.70 million, reflecting strategic investments in technology and innovation across projects.

3

Current Expenditure Status

As of now, the total expenditure is ₹14.575 million, indicating a strong utilization rate of 70.41% across all active projects.

4

Employee Allocation

A total of 50 employees are currently allocated across these projects, ensuring effective resource management and cross-functional collaboration.

Made with SlideMaker.app
```

7. `Sprint_Meeting_Minutes.md` | id `500aaab6e26c9e13cf08bc8aa629261612d0cc8b7648d46a9cecc5f59615534f` | semantic_rank=7, semantic_score=0.513145268
```text
Cross-Project Observations

The project teams identified several common areas requiring coordination:

- Knowledge-base synchronization
- Security monitoring
- Cloud resource management
- Application testing
- Data quality
- Budget monitoring
- Cross-functional resource allocation
```

8. `04_Software_Requirements_Specification_Revised.pdf` | id `21ecd55e0fecd0c43bdac4365a82476f61c484212dc5c5b262f32b4735cf7ed8` | semantic_rank=8, semantic_score=0.51081109
```text
and Project Atlas (PRJ004), client GlobalLogistics Inc, baseline budget $500,000. These are source-provided values for the specified project baseline. The system should maintain deterministic links between a project record and its metadata, record the source/version of any update, and avoid mixing currencies or treating sample values as live ledger balances without validation. 4. Functional requirement management Each requirement should have a stable identifier, description, priority, owner, status, acceptance criteria, dependencies, source reference and version history. When a requirement changes, the system should compare the previous and proposed text and identify affected user workflows, data integrations, security controls, interfaces, tests and documentation. A relationship should
```

### BM25 sparse top 8 (8 returned)

1. `project_allocation.xlsx` | id `f9877af0095a00bb875541e34c992e7e88a13a9b6c287ece00ab610463a8e337` | keyword_rank=1, keyword_score=7.72080070275492
```text
Project Allocation - Sheet1

Columns
• Employee ID
• Project ID
• Project Name
• Project Role
• Allocation (%)
• Reporting Manager
• Start Date
• End Date
• Status

Sheet: Sheet1
```

2. `project_allocation.xlsx` | id `bf60af8125d9829e9409838b4b21155d0f56f8a1d4c063b1bb67fb1bf40401e1` | keyword_rank=2, keyword_score=6.926591755229779
```text
This record comes from the Project Allocation - Sheet1.
Employee ID: EMP001
Project ID: PRJ001
Project Name: Project Alpha
Project Role: Executive Sponsor
Allocation (%): 20
Reporting Manager: -
Start Date: 2025-01-01 00:00:00
End Date: 2026-12-31 00:00:00
Status: Active
Sheet: Sheet1
```

3. `project_allocation.xlsx` | id `ffe0c4329fe19db3ec64ae7af3c3bc8d78337792953adb5471307222d5225bfb` | keyword_rank=3, keyword_score=6.893351632225059
```text
This record comes from the Project Allocation - Sheet1.
Employee ID: EMP002
Project ID: PRJ001
Project Name: Project Alpha
Project Role: AI Lead
Allocation (%): 100
Reporting Manager: EMP001
Start Date: 2025-01-10 00:00:00
End Date: 2026-12-31 00:00:00
Status: Active
Sheet: Sheet1
```

4. `project_allocation.xlsx` | id `bbf456ac12c594342bbc8933903785d63f793ec319b2bca9b42dd2066c64802e` | keyword_rank=4, keyword_score=6.893351632225059
```text
This record comes from the Project Allocation - Sheet1.
Employee ID: EMP003
Project ID: PRJ003
Project Name: Project Phoenix
Project Role: ML Engineer
Allocation (%): 100
Reporting Manager: EMP002
Start Date: 2025-02-15 00:00:00
End Date: 2026-11-30 00:00:00
Status: Active
Sheet: Sheet1
```

5. `project_allocation.xlsx` | id `7c84d0a445a59c49da21f14a32f465542bf12d6cf8dd7ad898685a2ebc1814dd` | keyword_rank=5, keyword_score=6.893351632225059
```text
This record comes from the Project Allocation - Sheet1.
Employee ID: EMP004
Project ID: PRJ003
Project Name: Project Phoenix
Project Role: Data Scientist
Allocation (%): 100
Reporting Manager: EMP002
Start Date: 2025-02-18 00:00:00
End Date: 2026-11-30 00:00:00
Status: Active
Sheet: Sheet1
```

6. `project_allocation.xlsx` | id `59313b049b4d9d5710cd2c2bf9043028cfa7123fca22a9ca8ec6a7e93db1989a` | keyword_rank=6, keyword_score=6.893351632225059
```text
This record comes from the Project Allocation - Sheet1.
Employee ID: EMP005
Project ID: PRJ001
Project Name: Project Alpha
Project Role: NLP Engineer
Allocation (%): 100
Reporting Manager: EMP002
Start Date: 2025-03-01 00:00:00
End Date: 2026-12-31 00:00:00
Status: Active
Sheet: Sheet1
```

7. `project_allocation.xlsx` | id `dd3fa52a304b51a128c132b4c138e7a39aceec656284a86f7bc27858bf720b85` | keyword_rank=7, keyword_score=6.893351632225059
```text
This record comes from the Project Allocation - Sheet1.
Employee ID: EMP008
Project ID: PRJ001
Project Name: Project Alpha
Project Role: Prompt Engineer
Allocation (%): 100
Reporting Manager: EMP002
Start Date: 2025-05-15 00:00:00
End Date: 2026-12-31 00:00:00
Status: Active
Sheet: Sheet1
```

8. `project_allocation.xlsx` | id `c7fe74772de7adbc9236cff5eff8ad24f21041c2358a96dbf10970909dafeafb` | keyword_rank=8, keyword_score=6.893351632225059
```text
This record comes from the Project Allocation - Sheet1.
Employee ID: EMP009
Project ID: PRJ001
Project Name: Project Alpha
Project Role: LLM Engineer
Allocation (%): 100
Reporting Manager: EMP002
Start Date: 2025-06-01 00:00:00
End Date: 2026-12-31 00:00:00
Status: Active
Sheet: Sheet1
```

### RRF top 8 (8 returned)

1. `project_allocation.xlsx` | id `f9877af0095a00bb875541e34c992e7e88a13a9b6c287ece00ab610463a8e337` | rrf_score=0.02938045560996381, semantic_rank=17, keyword_rank=1
```text
Project Allocation - Sheet1

Columns
• Employee ID
• Project ID
• Project Name
• Project Role
• Allocation (%)
• Reporting Manager
• Start Date
• End Date
• Status

Sheet: Sheet1
```

2. `01_HR_Employee_Handbook_Revised.pdf` | id `9b55a37617541bda20d010560a5f7e282ffa47759702be17d87fe029f192ccf1` | rrf_score=0.01639344262295082, semantic_rank=1
```text
assignment and organizational structure. Project allocation records are the source for project-specific role, allocation and assignment dates. Development may include training, technical workshops, mentoring, internal learning, project-based learning and leadership development. Managers should discuss development objectives periodically. A proposed reporting or allocation change should trigger a check of project ownership, workload, approvals, access permissions and any outstanding action items; these checks are candidate impacts and must be confirmed against the relevant records. 8. Workplace conduct and equal opportunity Employees must treat colleagues respectfully, communicate professionally, avoid harassment and discrimination, protect company information, follow applicable policies
```

3. `Sprint_Meeting_Minutes.md` | id `bd0515687562a56d6d5b80877d45088603d2c4231ed2af654706b56afaabf46b` | rrf_score=0.016129032258064516, semantic_rank=2
```text
Key Portfolio Decisions

1. Project teams will continue using the existing project reporting structure.
2. Project-level risks will be reviewed during sprint meetings.
3. Resource allocation will continue to be tracked through the project allocation register.
4. Project expenses will be monitored against the approved and revised budgets.
5. Security-related incidents must follow the organization's security procedures.
```

4. `project_allocation.xlsx` | id `bf60af8125d9829e9409838b4b21155d0f56f8a1d4c063b1bb67fb1bf40401e1` | rrf_score=0.016129032258064516, keyword_rank=2
```text
This record comes from the Project Allocation - Sheet1.
Employee ID: EMP001
Project ID: PRJ001
Project Name: Project Alpha
Project Role: Executive Sponsor
Allocation (%): 20
Reporting Manager: -
Start Date: 2025-01-01 00:00:00
End Date: 2026-12-31 00:00:00
Status: Active
Sheet: Sheet1
```

5. `Project Portfolio.pptx` | id `39bd64497b3d31751cf2b6f8b453a710cf15122e439c473408c26e87bf60320c` | rrf_score=0.015873015873015872, semantic_rank=3
```text
Project Portfolio & Financial Overview

ACTIVE PROJECTS OVERVIEW

Querya Technologies is managing four active projects, including Alpha, Orion, Phoenix, and Atlas, with a total revised budget of ₹20.70 million.

FINANCIAL UTILIZATION METRICS

As of now, total expenditure stands at ₹14.575 million, resulting in an overall budget utilization rate of 70.41% across all projects.

CROSS-FUNCTIONAL COLLABORATION

The portfolio involves 50 employee assignments across various departments, ensuring effective collaboration in technology and business functions.

Made with SlideMaker.app
```

6. `project_allocation.xlsx` | id `ffe0c4329fe19db3ec64ae7af3c3bc8d78337792953adb5471307222d5225bfb` | rrf_score=0.015873015873015872, keyword_rank=3
```text
This record comes from the Project Allocation - Sheet1.
Employee ID: EMP002
Project ID: PRJ001
Project Name: Project Alpha
Project Role: AI Lead
Allocation (%): 100
Reporting Manager: EMP001
Start Date: 2025-01-10 00:00:00
End Date: 2026-12-31 00:00:00
Status: Active
Sheet: Sheet1
```

7. `Sprint_Meeting_Minutes.md` | id `e6fecfacfca36f61ceb8281edc37ad80aab1c1af1c3b108a57414b7241a3ff43` | rrf_score=0.015625, semantic_rank=4
```text
Risks

- The shorter project timeline may require careful resource planning.
- Additional application changes could affect the completion schedule.
- Additional expenditure requires budget monitoring.

---
```

8. `project_allocation.xlsx` | id `bbf456ac12c594342bbc8933903785d63f793ec319b2bca9b42dd2066c64802e` | rrf_score=0.015625, keyword_rank=4
```text
This record comes from the Project Allocation - Sheet1.
Employee ID: EMP003
Project ID: PRJ003
Project Name: Project Phoenix
Project Role: ML Engineer
Allocation (%): 100
Reporting Manager: EMP002
Start Date: 2025-02-15 00:00:00
End Date: 2026-11-30 00:00:00
Status: Active
Sheet: Sheet1
```

### CrossEncoder reranked (5 returned)

1. `01_HR_Employee_Handbook_Revised.pdf` | id `9b55a37617541bda20d010560a5f7e282ffa47759702be17d87fe029f192ccf1` | rerank_score=7.456681728363037, rrf_score=0.01639344262295082
```text
assignment and organizational structure. Project allocation records are the source for project-specific role, allocation and assignment dates. Development may include training, technical workshops, mentoring, internal learning, project-based learning and leadership development. Managers should discuss development objectives periodically. A proposed reporting or allocation change should trigger a check of project ownership, workload, approvals, access permissions and any outstanding action items; these checks are candidate impacts and must be confirmed against the relevant records. 8. Workplace conduct and equal opportunity Employees must treat colleagues respectfully, communicate professionally, avoid harassment and discrimination, protect company information, follow applicable policies
```

2. `project_allocation.xlsx` | id `f9877af0095a00bb875541e34c992e7e88a13a9b6c287ece00ab610463a8e337` | rerank_score=6.489232540130615, rrf_score=0.02938045560996381
```text
Project Allocation - Sheet1

Columns
• Employee ID
• Project ID
• Project Name
• Project Role
• Allocation (%)
• Reporting Manager
• Start Date
• End Date
• Status

Sheet: Sheet1
```

3. `project_allocation.xlsx` | id `bf60af8125d9829e9409838b4b21155d0f56f8a1d4c063b1bb67fb1bf40401e1` | rerank_score=5.573421478271484, rrf_score=0.016129032258064516
```text
This record comes from the Project Allocation - Sheet1.
Employee ID: EMP001
Project ID: PRJ001
Project Name: Project Alpha
Project Role: Executive Sponsor
Allocation (%): 20
Reporting Manager: -
Start Date: 2025-01-01 00:00:00
End Date: 2026-12-31 00:00:00
Status: Active
Sheet: Sheet1
```

4. `project_allocation.xlsx` | id `ffe0c4329fe19db3ec64ae7af3c3bc8d78337792953adb5471307222d5225bfb` | rerank_score=5.5255022048950195, rrf_score=0.015873015873015872
```text
This record comes from the Project Allocation - Sheet1.
Employee ID: EMP002
Project ID: PRJ001
Project Name: Project Alpha
Project Role: AI Lead
Allocation (%): 100
Reporting Manager: EMP001
Start Date: 2025-01-10 00:00:00
End Date: 2026-12-31 00:00:00
Status: Active
Sheet: Sheet1
```

5. `project_allocation.xlsx` | id `7c84d0a445a59c49da21f14a32f465542bf12d6cf8dd7ad898685a2ebc1814dd` | rerank_score=4.819455623626709, rrf_score=0.015384615384615385
```text
This record comes from the Project Allocation - Sheet1.
Employee ID: EMP004
Project ID: PRJ003
Project Name: Project Phoenix
Project Role: Data Scientist
Allocation (%): 100
Reporting Manager: EMP002
Start Date: 2025-02-18 00:00:00
End Date: 2026-11-30 00:00:00
Status: Active
Sheet: Sheet1
```

### Search pass: projects

**Query:** projects

### Pinecone dense top 8 (8 returned)

1. `Project Portfolio.pptx` | id `9f51141738a123a830bcdc7484e983b272b9b4040c7e4c743246d607c1817967` | semantic_rank=1, semantic_score=0.529112756
```text
[Visual Evidence]
The image contains the word "PROJECTS" prominently displayed in bold, uppercase letters. The background features a gradient of colors, transitioning from purple on the left to orange on the right. The text is centrally aligned and appears to be three-dimensional, casting a slight shadow on the textured surface behind it. The overall design suggests a modern and dynamic theme, possibly related to technology or innovation.
```

2. `Project Portfolio.pptx` | id `28789850477423276af5ca3be97b03911475612ca7697a8700892dd90d7f3bf3` | semantic_rank=2, semantic_score=0.529112756
```text
[Visual Evidence]
The image contains the word "PROJECTS" prominently displayed in bold, uppercase letters. The background features a gradient of colors, transitioning from purple on the left to orange on the right. The text is centrally aligned and appears to be three-dimensional, casting a slight shadow on the textured surface behind it. The overall design suggests a modern and dynamic theme, possibly related to technology or innovation.
```

3. `Project Portfolio.pptx` | id `7ed842b472ae9ddd3f8d14e7236c3dc7727fa9cb0062114238d3f9ecde67eee0` | semantic_rank=3, semantic_score=0.4712421
```text
Project Portfolio & Financial Overview

This presentation provides a comprehensive overview of Querya Technologies' active projects for 2025-2026, including Project Alpha, Orion, Phoenix, and Atlas. We will explore the financial metrics, project statuses, and technology areas that drive our enterprise initiatives. With a total revised budget of ₹20.70 million and current expenditures of ₹14.575 million, this overview highlights our strategic focus on AI, cloud infrastructure, and enterprise applications, ensuring alignment with business objectives.

Made with SlideMaker.app
```

4. `Sprint_Meeting_Minutes.md` | id `6856030459f60c06ee1347cf8278d8c8fb687920b00b25342e666bbc86e396be` | semantic_rank=4, semantic_score=0.466020674
```text
Meeting 1 — Project Alpha
```

5. `Sprint_Meeting_Minutes.md` | id `c33221c77548d2b516c2e081c45cca8fe0679f8ac531239452964d34c986e965` | semantic_rank=5, semantic_score=0.461415887
```text
Meeting 4 — Project Atlas
```

6. `Project Portfolio.pptx` | id `83dc8e0e09e4d2387abf2ad82b1e6a9af415bcfd9c475a4533ca3c2aab7e6c56` | semantic_rank=6, semantic_score=0.452335954
```text
Key Takeaways

The 2025-2026 project portfolio showcases four active initiatives: Alpha, Orion, Phoenix, and Atlas, with a total revised budget of ₹20.70 million. Key insights include a 70.41% overall budget utilization and significant cross-functional collaboration. Moving forward, prioritizing resource allocation and risk management will be essential for project success and timely delivery. Emphasizing innovation and efficiency will drive Querya Technologies towards achieving its strategic objectives.

Made with SlideMaker.app
```

7. `Sprint_Meeting_Minutes.md` | id `e3c214b80b41962fa35b6e8a23c415522efb4c3e18fdf87bc5937b77a39674a5` | semantic_rank=7, semantic_score=0.446003169
```text
Discussion

The software engineering team reviewed application development progress.

The UI team presented the latest interface improvements.

The finance team reviewed project expenditure against the approved budget.

The project currently has a higher budget utilization compared with the other active projects because Project Atlas has an earlier planned completion date.
```

8. `Project Portfolio.pptx` | id `39bd64497b3d31751cf2b6f8b453a710cf15122e439c473408c26e87bf60320c` | semantic_rank=8, semantic_score=0.445593536
```text
Project Portfolio & Financial Overview

ACTIVE PROJECTS OVERVIEW

Querya Technologies is managing four active projects, including Alpha, Orion, Phoenix, and Atlas, with a total revised budget of ₹20.70 million.

FINANCIAL UTILIZATION METRICS

As of now, total expenditure stands at ₹14.575 million, resulting in an overall budget utilization rate of 70.41% across all projects.

CROSS-FUNCTIONAL COLLABORATION

The portfolio involves 50 employee assignments across various departments, ensuring effective collaboration in technology and business functions.

Made with SlideMaker.app
```

### BM25 sparse top 8 (8 returned)

1. `Project Portfolio.pptx` | id `ea2c5fd6c772b34f0edd2f96556783044c91a87d32986b2ac05a787eed839e9b` | keyword_rank=1, keyword_score=6.972299560823064
```text
Portfolio Overview

1

Active Projects Summary

The portfolio includes four active projects: Alpha, Orion, Phoenix, and Atlas, focusing on AI, cloud infrastructure, and enterprise applications.

2

Total Budget Overview

The total revised budget for the portfolio stands at ₹20.70 million, reflecting strategic investments in technology and innovation across projects.

3

Current Expenditure Status

As of now, the total expenditure is ₹14.575 million, indicating a strong utilization rate of 70.41% across all active projects.

4

Employee Allocation

A total of 50 employees are currently allocated across these projects, ensuring effective resource management and cross-functional collaboration.

Made with SlideMaker.app
```

2. `Project Portfolio.pptx` | id `39bd64497b3d31751cf2b6f8b453a710cf15122e439c473408c26e87bf60320c` | keyword_rank=2, keyword_score=6.248652885691298
```text
Project Portfolio & Financial Overview

ACTIVE PROJECTS OVERVIEW

Querya Technologies is managing four active projects, including Alpha, Orion, Phoenix, and Atlas, with a total revised budget of ₹20.70 million.

FINANCIAL UTILIZATION METRICS

As of now, total expenditure stands at ₹14.575 million, resulting in an overall budget utilization rate of 70.41% across all projects.

CROSS-FUNCTIONAL COLLABORATION

The portfolio involves 50 employee assignments across various departments, ensuring effective collaboration in technology and business functions.

Made with SlideMaker.app
```

3. `Project Portfolio.pptx` | id `a68a41984231606f8b6543be6f04969e36c6f602fa461ba43ce27670459d91b7` | keyword_rank=3, keyword_score=6.248652885691298
```text
Portfolio Governance & Financial Control

✓

Project Sponsorship Importance

Effective project sponsorship ensures alignment with strategic goals, facilitating resource allocation and prioritization across the four active projects in the portfolio.

✓

Budget Approval Process

A structured budget approval process is critical, with revised budgets totaling ₹20.70 million, ensuring financial control and accountability for all projects.

✓

Risk Management Focus

Risk management is prioritized across projects, with regular assessments to identify potential issues, ensuring timely interventions and maintaining project momentum.

✓

Regular Status Reporting
```

4. `Project Portfolio.pptx` | id `9799f52ee5eb715356ce1b27833e2b8285884d76ef426eb14268f825412c7332` | keyword_rank=4, keyword_score=5.147847639604488
```text
Technology Landscape Overview

Artificial Intelligence Focus

AI technologies are integral to Projects Alpha and Phoenix, utilizing machine learning and natural language processing to enhance product capabilities and user interaction.

Cloud Computing Integration

Project Orion emphasizes cloud infrastructure, employing Kubernetes and DevOps practices to ensure scalable and secure enterprise operations across the organization.

Enterprise Applications Development

Projects Atlas and Alpha focus on developing enterprise applications, leveraging React and Python for robust user interfaces and seamless business process integration.

Made with SlideMaker.app
```

5. `Software Requirements Specification.docx` | id `042cfc74c1128056c5eb6656a6a5b0e9e39ae0f82ee7a529fb59cc60d1982009` | keyword_rank=5, keyword_score=4.604338717956087
```text
2. System Functional Requirements

2.1 Portfolio & Budget Management (FR-01)

FR-01.1 Real-Time Ledger Tracking: Ingest and display real-time budget utilization, YTD spend, and remaining balance for all active projects.

FR-01.2 Variance & Alerting Engine: Automatically flag projects exceeding 85% budget utilization or experiencing a burn-rate velocity >15% higher than baseline projection.

FR-01.3 Baseline Metadata Mapping: Maintain deterministic links between project records and primary metadata:

Project Alpha: Client = NexaCorp Industries | Baseline Budget = $1,200,000

Project Orion: Client = Vanguard Tech Solutions | Baseline Budget = $850,000

Project Phoenix: Client = Aegis Health Group | Baseline Budget = $2,100,000
```

6. `Software Requirements Specification.docx` | id `0da118671427a2848a13e88c2c0251e9b4058aa5b018d70c303bde80a99ad175` | keyword_rank=6, keyword_score=4.521319554870963
```text
Finance Executives: Full read/write/export access across all projects.

Project Leads: Restricted view access strictly to assigned project accounts.

Data Protection: All financial data encrypted at rest using AES-256 and in transit using TLS 1.3.

3.2 Auditability & Lineage (NFR-02)

Maintain an immutable, append-only audit ledger tracking all manual adjustments, policy overrides, and budget line updates with timestamp and user ID.

4. User Persona & Permission Matrix

User Persona

Primary Actions

Scope of Visibility

VP of Finance

Portfolio evaluation, executive PPT exports, budget reallocation approvals.

Global (All Projects & Financial Tiers)

Project Manager

Invoice upload, expense logging, interactive scenario simulation.

Scoped (Assigned Project Accounts only)
```

7. `04_Software_Requirements_Specification_Revised.pdf` | id `5961baf441c90d04a0af0714642acad8201b132f26700619a7e6b106b5f2dbd4` | keyword_rank=7, keyword_score=4.363949954097809
```text
WORKING REVISION — owner approval required before official use Page 2 Software Requirements Specification — continued 5. FR-01 — Portfolio and budget management FR-01.1: Ingest and display budget utilization, year-to-date spend and remaining balance for active projects. FR-01.2: Flag projects exceeding 85% budget utilization or experiencing a burn-rate velocity more than 15% above baseline projection. FR-01.3: Maintain deterministic links between project records and baseline metadata. The system must display the source timestamp and freshness state of financial data. If an alert threshold changes, the impact analyzer should identify alert logic, dashboards, notifications, tests, user guidance and related reports. Threshold changes require owner approval and must be auditable; a simulated
```

8. `Sprint_Meeting_Minutes.md` | id `e3c214b80b41962fa35b6e8a23c415522efb4c3e18fdf87bc5937b77a39674a5` | keyword_rank=8, keyword_score=4.326762332823736
```text
Discussion

The software engineering team reviewed application development progress.

The UI team presented the latest interface improvements.

The finance team reviewed project expenditure against the approved budget.

The project currently has a higher budget utilization compared with the other active projects because Project Atlas has an earlier planned completion date.
```

### RRF top 8 (8 returned)

1. `Project Portfolio.pptx` | id `ea2c5fd6c772b34f0edd2f96556783044c91a87d32986b2ac05a787eed839e9b` | rrf_score=0.030886196246139225, semantic_rank=9, keyword_rank=1
```text
Portfolio Overview

1

Active Projects Summary

The portfolio includes four active projects: Alpha, Orion, Phoenix, and Atlas, focusing on AI, cloud infrastructure, and enterprise applications.

2

Total Budget Overview

The total revised budget for the portfolio stands at ₹20.70 million, reflecting strategic investments in technology and innovation across projects.

3

Current Expenditure Status

As of now, the total expenditure is ₹14.575 million, indicating a strong utilization rate of 70.41% across all active projects.

4

Employee Allocation

A total of 50 employees are currently allocated across these projects, ensuring effective resource management and cross-functional collaboration.

Made with SlideMaker.app
```

2. `Project Portfolio.pptx` | id `39bd64497b3d31751cf2b6f8b453a710cf15122e439c473408c26e87bf60320c` | rrf_score=0.030834914611005692, semantic_rank=8, keyword_rank=2
```text
Project Portfolio & Financial Overview

ACTIVE PROJECTS OVERVIEW

Querya Technologies is managing four active projects, including Alpha, Orion, Phoenix, and Atlas, with a total revised budget of ₹20.70 million.

FINANCIAL UTILIZATION METRICS

As of now, total expenditure stands at ₹14.575 million, resulting in an overall budget utilization rate of 70.41% across all projects.

CROSS-FUNCTIONAL COLLABORATION

The portfolio involves 50 employee assignments across various departments, ensuring effective collaboration in technology and business functions.

Made with SlideMaker.app
```

3. `Project Portfolio.pptx` | id `9f51141738a123a830bcdc7484e983b272b9b4040c7e4c743246d607c1817967` | rrf_score=0.030679156908665108, semantic_rank=1, keyword_rank=10
```text
[Visual Evidence]
The image contains the word "PROJECTS" prominently displayed in bold, uppercase letters. The background features a gradient of colors, transitioning from purple on the left to orange on the right. The text is centrally aligned and appears to be three-dimensional, casting a slight shadow on the textured surface behind it. The overall design suggests a modern and dynamic theme, possibly related to technology or innovation.
```

4. `Project Portfolio.pptx` | id `28789850477423276af5ca3be97b03911475612ca7697a8700892dd90d7f3bf3` | rrf_score=0.03021353930031804, semantic_rank=2, keyword_rank=11
```text
[Visual Evidence]
The image contains the word "PROJECTS" prominently displayed in bold, uppercase letters. The background features a gradient of colors, transitioning from purple on the left to orange on the right. The text is centrally aligned and appears to be three-dimensional, casting a slight shadow on the textured surface behind it. The overall design suggests a modern and dynamic theme, possibly related to technology or innovation.
```

5. `Sprint_Meeting_Minutes.md` | id `e3c214b80b41962fa35b6e8a23c415522efb4c3e18fdf87bc5937b77a39674a5` | rrf_score=0.029631255487269532, semantic_rank=7, keyword_rank=8
```text
Discussion

The software engineering team reviewed application development progress.

The UI team presented the latest interface improvements.

The finance team reviewed project expenditure against the approved budget.

The project currently has a higher budget utilization compared with the other active projects because Project Atlas has an earlier planned completion date.
```

6. `Project Portfolio.pptx` | id `7ed842b472ae9ddd3f8d14e7236c3dc7727fa9cb0062114238d3f9ecde67eee0` | rrf_score=0.029206349206349208, semantic_rank=3, keyword_rank=15
```text
Project Portfolio & Financial Overview

This presentation provides a comprehensive overview of Querya Technologies' active projects for 2025-2026, including Project Alpha, Orion, Phoenix, and Atlas. We will explore the financial metrics, project statuses, and technology areas that drive our enterprise initiatives. With a total revised budget of ₹20.70 million and current expenditures of ₹14.575 million, this overview highlights our strategic focus on AI, cloud infrastructure, and enterprise applications, ensuring alignment with business objectives.

Made with SlideMaker.app
```

7. `Project Portfolio.pptx` | id `a68a41984231606f8b6543be6f04969e36c6f602fa461ba43ce27670459d91b7` | rrf_score=0.015873015873015872, keyword_rank=3
```text
Portfolio Governance & Financial Control

✓

Project Sponsorship Importance

Effective project sponsorship ensures alignment with strategic goals, facilitating resource allocation and prioritization across the four active projects in the portfolio.

✓

Budget Approval Process

A structured budget approval process is critical, with revised budgets totaling ₹20.70 million, ensuring financial control and accountability for all projects.

✓

Risk Management Focus

Risk management is prioritized across projects, with regular assessments to identify potential issues, ensuring timely interventions and maintaining project momentum.

✓

Regular Status Reporting
```

8. `Sprint_Meeting_Minutes.md` | id `6856030459f60c06ee1347cf8278d8c8fb687920b00b25342e666bbc86e396be` | rrf_score=0.015625, semantic_rank=4
```text
Meeting 1 — Project Alpha
```

### CrossEncoder reranked (5 returned)

1. `Project Portfolio.pptx` | id `9f51141738a123a830bcdc7484e983b272b9b4040c7e4c743246d607c1817967` | rerank_score=5.950406074523926, rrf_score=0.030679156908665108
```text
[Visual Evidence]
The image contains the word "PROJECTS" prominently displayed in bold, uppercase letters. The background features a gradient of colors, transitioning from purple on the left to orange on the right. The text is centrally aligned and appears to be three-dimensional, casting a slight shadow on the textured surface behind it. The overall design suggests a modern and dynamic theme, possibly related to technology or innovation.
```

2. `Project Portfolio.pptx` | id `28789850477423276af5ca3be97b03911475612ca7697a8700892dd90d7f3bf3` | rerank_score=5.950406074523926, rrf_score=0.03021353930031804
```text
[Visual Evidence]
The image contains the word "PROJECTS" prominently displayed in bold, uppercase letters. The background features a gradient of colors, transitioning from purple on the left to orange on the right. The text is centrally aligned and appears to be three-dimensional, casting a slight shadow on the textured surface behind it. The overall design suggests a modern and dynamic theme, possibly related to technology or innovation.
```

3. `Project Portfolio.pptx` | id `ea2c5fd6c772b34f0edd2f96556783044c91a87d32986b2ac05a787eed839e9b` | rerank_score=3.1993165016174316, rrf_score=0.030886196246139225
```text
Portfolio Overview

1

Active Projects Summary

The portfolio includes four active projects: Alpha, Orion, Phoenix, and Atlas, focusing on AI, cloud infrastructure, and enterprise applications.

2

Total Budget Overview

The total revised budget for the portfolio stands at ₹20.70 million, reflecting strategic investments in technology and innovation across projects.

3

Current Expenditure Status

As of now, the total expenditure is ₹14.575 million, indicating a strong utilization rate of 70.41% across all active projects.

4

Employee Allocation

A total of 50 employees are currently allocated across these projects, ensuring effective resource management and cross-functional collaboration.

Made with SlideMaker.app
```

4. `Project Portfolio.pptx` | id `7ed842b472ae9ddd3f8d14e7236c3dc7727fa9cb0062114238d3f9ecde67eee0` | rerank_score=3.0496320724487305, rrf_score=0.029206349206349208
```text
Project Portfolio & Financial Overview

This presentation provides a comprehensive overview of Querya Technologies' active projects for 2025-2026, including Project Alpha, Orion, Phoenix, and Atlas. We will explore the financial metrics, project statuses, and technology areas that drive our enterprise initiatives. With a total revised budget of ₹20.70 million and current expenditures of ₹14.575 million, this overview highlights our strategic focus on AI, cloud infrastructure, and enterprise applications, ensuring alignment with business objectives.

Made with SlideMaker.app
```

5. `Project Portfolio.pptx` | id `39bd64497b3d31751cf2b6f8b453a710cf15122e439c473408c26e87bf60320c` | rerank_score=2.669311285018921, rrf_score=0.030834914611005692
```text
Project Portfolio & Financial Overview

ACTIVE PROJECTS OVERVIEW

Querya Technologies is managing four active projects, including Alpha, Orion, Phoenix, and Atlas, with a total revised budget of ₹20.70 million.

FINANCIAL UTILIZATION METRICS

As of now, total expenditure stands at ₹14.575 million, resulting in an overall budget utilization rate of 70.41% across all projects.

CROSS-FUNCTIONAL COLLABORATION

The portfolio involves 50 employee assignments across various departments, ensuring effective collaboration in technology and business functions.

Made with SlideMaker.app
```

### Search pass: staffing_scenario_evidence

**Query:** employee engineering skills qualifications availability workload project sprint meeting minutes action owner milestone due date status

### Pinecone dense top 8 (8 returned)

1. `05_Sprint_Meeting_Minutes_Revised.md` | id `dd543e1a94939ef78080fb7d0ff9588aaa8b969dd7ecff7921dd456304e3cedd` | semantic_rank=1, semantic_score=0.543247342
```text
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
```

2. `Sprint_Meeting_Minutes.md` | id `b9397139bebc9fd28dbb39c8f30e8fca9c89cfe6f2965828cd5ee3b9c7755d2c` | semantic_rank=2, semantic_score=0.540483952
```text
Sprint Meeting Minutes

Document Type: Project Management Record
Document Owner: Project Management Office
Review Period: 2026
Classification: Internal

---
```

3. `03_it_service_desk_operations_runbook.pdf` | id `32423424e0789dfc8421d33f8f1b7251f62b1ab8f8c5ad4f4944948e5aafc216` | semantic_rank=3, semantic_score=0.50736618
```text
team or role Traceability Source reference and timestamp Validation Recorded check and outcome Exception Reason, owner, and next action Source relationships Use this document alongside the existing authoritative Querya sources where relevant. It does not replace the HR Handbook, Global Leave Policy, IT Security Policy, office floor map, Incident Log, Project Portfolio, Project Allocation register, Employee Directory, Software Requirements Specification, Sprint Meeting Minutes, or Vendor Contract register.
```

4. `01_it_asset_lifecycle_standard.pdf` | id `04b7448163ebb776c5c29385f341d5fd9aacb19a66d0cb8724ba536d5008c70a` | semantic_rank=4, semantic_score=0.50736618
```text
team or role Traceability Source reference and timestamp Validation Recorded check and outcome Exception Reason, owner, and next action Source relationships Use this document alongside the existing authoritative Querya sources where relevant. It does not replace the HR Handbook, Global Leave Policy, IT Security Policy, office floor map, Incident Log, Project Portfolio, Project Allocation register, Employee Directory, Software Requirements Specification, Sprint Meeting Minutes, or Vendor Contract register.
```

5. `05_Sprint_Meeting_Minutes_Revised.md` | id `19e3c2a902986b151eb58d867384704a13502243e3e57a24b601afca997e0a50` | semantic_rank=5, semantic_score=0.500475526
```text
Sprint Meeting Minutes
```

6. `hr handbook.pdf` | id `9e743f33851158fde720a4b47b7aee2977f4ee18b19c7bfb96a2ccf7a6408485` | semantic_rank=6, semantic_score=0.492135882
```text
1 Querya Technologies Pvt. Ltd. HR Employee Handbook Document ID: HR-HB-2026 Version: 2.0 Effective Date: 01 January 2026 Owner: Human Resources Review Cycle: Annual 1. Welcome to Querya Technologies The HR Employee Handbook provides general information about employment practices, workplace expectations, employee benefits, communication procedures, and HR processes. It should be read together with the organization's individual policies, including the Global Leave & Time-Off Policy (HR-POL-2026-LV). 2. Employee Information Every employee is assigned a unique Employee ID. The Employee Directory is the authoritative source for: • Employee name • Official email • Department • Designation • Phone number • Office floor • Joining date Employee information should be kept accurate and updated
```

7. `02_organization_and_reporting_directory_guide.pdf` | id `95c626d1107442d0d36066297e0a95997d26e7fb75c688b3de581bfa91918cd0` | semantic_rank=7, semantic_score=0.489976943
```text
Organization and Reporting Directory Guide — continued Document ID: DEMO-002 | Page 5 of 5 | Owner: People Operations 5. Example retrieval scenarios Example: 'What is EMP021's role in Project Orion?' requires project allocation data. 'What is EMP021's designation?' requires the Employee Directory. 'Who manages the Orion workstream?' requires the relevant project allocation record. Operational considerations Related sources: Employee Directory, project allocation register, HR Employee Handbook. This guide is synthetic process documentation and contains no new employee facts. Control area Expected evidence Ownership Named responsible team or role Traceability Source reference and timestamp Validation Recorded check and outcome Exception Reason, owner, and next action Source relationships Use
```

8. `05_Sprint_Meeting_Minutes_Revised.md` | id `e6dae4f03355d61b5ead8ab70942121030a05838efa09fbfd67558a3fac49cd8` | semantic_rank=8, semantic_score=0.486086667
```text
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
```

### BM25 sparse top 8 (8 returned)

1. `05_Sprint_Meeting_Minutes_Revised.md` | id `16199dee9072a8b105a3b4e3e52f8fb40c755b92871d33ea654211c75fc1ba33` | keyword_rank=1, keyword_score=19.10792772303908
```text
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
```

2. `Sprint_Meeting_Minutes.md` | id `b9397139bebc9fd28dbb39c8f30e8fca9c89cfe6f2965828cd5ee3b9c7755d2c` | keyword_rank=2, keyword_score=18.45867474010183
```text
Sprint Meeting Minutes

Document Type: Project Management Record
Document Owner: Project Management Office
Review Period: 2026
Classification: Internal

---
```

3. `05_Sprint_Meeting_Minutes_Revised.md` | id `105fec417e37cf99972d6c3045ccf3180a950778dad7e6c013d2bb1632303f8d` | keyword_rank=3, keyword_score=18.293227628370655
```text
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
```

4. `05_Sprint_Meeting_Minutes_Revised.md` | id `a39d5c33d5d724dd7b393bb7ffb4cad6baa60900fc0cce06b8c28654ee7c6595` | keyword_rank=4, keyword_score=17.767235800092713
```text
duplicate-chunk prevention and image validation. These are confirmed
dependencies because they are explicitly recorded in the decisions or
risks. The minutes do not specify a backup QA owner or a release-signoff
substitute for EMP016; if that person becomes unavailable, the
responsible project owner must identify and approve coverage. The action
status "Pending" must not be rewritten as complete without new evidence.
Any new action should have a named owner, due date, status and
verification evidence.
```

5. `05_Sprint_Meeting_Minutes_Revised.md` | id `77883c6e8998699a79d8aaa3ae9aad64b9495cd68af4937706d71b20759b099f` | keyword_rank=5, keyword_score=17.757382443757155
```text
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
```

6. `05_network_operations_and_change_guide.pdf` | id `ca9c4f2974747cc8e686ea430110f8756c8ce3fc8b0669575c3790279be14877` | keyword_rank=6, keyword_score=17.436707164021325
```text
Reason, owner, and next action Source relationships Use this document alongside the existing authoritative Querya sources where relevant. It does not replace the HR Handbook, Global Leave Policy, IT Security Policy, office floor map, Incident Log, Project Portfolio, Project Allocation register, Employee Directory, Software Requirements Specification, Sprint Meeting Minutes, or Vendor Contract register.
```

7. `07_application_observability_standard.pdf` | id `a2b33e21b41e5dc3bde1e7cf502e434c53be7f0a94e83e183be80d673f42519d` | keyword_rank=7, keyword_score=17.436707164021325
```text
Reason, owner, and next action Source relationships Use this document alongside the existing authoritative Querya sources where relevant. It does not replace the HR Handbook, Global Leave Policy, IT Security Policy, office floor map, Incident Log, Project Portfolio, Project Allocation register, Employee Directory, Software Requirements Specification, Sprint Meeting Minutes, or Vendor Contract register.
```

8. `08_data_quality_and_reconciliation_procedure.pdf` | id `c92d9ce31df1a87088be01a9a11174d62e58306c2d535ff161da9fb4edf67630` | keyword_rank=8, keyword_score=17.436707164021325
```text
Reason, owner, and next action Source relationships Use this document alongside the existing authoritative Querya sources where relevant. It does not replace the HR Handbook, Global Leave Policy, IT Security Policy, office floor map, Incident Log, Project Portfolio, Project Allocation register, Employee Directory, Software Requirements Specification, Sprint Meeting Minutes, or Vendor Contract register.
```

### RRF top 8 (8 returned)

1. `Sprint_Meeting_Minutes.md` | id `b9397139bebc9fd28dbb39c8f30e8fca9c89cfe6f2965828cd5ee3b9c7755d2c` | rrf_score=0.03225806451612903, semantic_rank=2, keyword_rank=2
```text
Sprint Meeting Minutes

Document Type: Project Management Record
Document Owner: Project Management Office
Review Period: 2026
Classification: Internal

---
```

2. `05_Sprint_Meeting_Minutes_Revised.md` | id `dd543e1a94939ef78080fb7d0ff9588aaa8b969dd7ecff7921dd456304e3cedd` | rrf_score=0.01639344262295082, semantic_rank=1
```text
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
```

3. `05_Sprint_Meeting_Minutes_Revised.md` | id `16199dee9072a8b105a3b4e3e52f8fb40c755b92871d33ea654211c75fc1ba33` | rrf_score=0.01639344262295082, keyword_rank=1
```text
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
```

4. `03_it_service_desk_operations_runbook.pdf` | id `32423424e0789dfc8421d33f8f1b7251f62b1ab8f8c5ad4f4944948e5aafc216` | rrf_score=0.015873015873015872, semantic_rank=3
```text
team or role Traceability Source reference and timestamp Validation Recorded check and outcome Exception Reason, owner, and next action Source relationships Use this document alongside the existing authoritative Querya sources where relevant. It does not replace the HR Handbook, Global Leave Policy, IT Security Policy, office floor map, Incident Log, Project Portfolio, Project Allocation register, Employee Directory, Software Requirements Specification, Sprint Meeting Minutes, or Vendor Contract register.
```

5. `05_Sprint_Meeting_Minutes_Revised.md` | id `105fec417e37cf99972d6c3045ccf3180a950778dad7e6c013d2bb1632303f8d` | rrf_score=0.015873015873015872, keyword_rank=3
```text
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
```

6. `01_it_asset_lifecycle_standard.pdf` | id `04b7448163ebb776c5c29385f341d5fd9aacb19a66d0cb8724ba536d5008c70a` | rrf_score=0.015625, semantic_rank=4
```text
team or role Traceability Source reference and timestamp Validation Recorded check and outcome Exception Reason, owner, and next action Source relationships Use this document alongside the existing authoritative Querya sources where relevant. It does not replace the HR Handbook, Global Leave Policy, IT Security Policy, office floor map, Incident Log, Project Portfolio, Project Allocation register, Employee Directory, Software Requirements Specification, Sprint Meeting Minutes, or Vendor Contract register.
```

7. `05_Sprint_Meeting_Minutes_Revised.md` | id `a39d5c33d5d724dd7b393bb7ffb4cad6baa60900fc0cce06b8c28654ee7c6595` | rrf_score=0.015625, keyword_rank=4
```text
duplicate-chunk prevention and image validation. These are confirmed
dependencies because they are explicitly recorded in the decisions or
risks. The minutes do not specify a backup QA owner or a release-signoff
substitute for EMP016; if that person becomes unavailable, the
responsible project owner must identify and approve coverage. The action
status "Pending" must not be rewritten as complete without new evidence.
Any new action should have a named owner, due date, status and
verification evidence.
```

8. `05_Sprint_Meeting_Minutes_Revised.md` | id `19e3c2a902986b151eb58d867384704a13502243e3e57a24b601afca997e0a50` | rrf_score=0.015384615384615385, semantic_rank=5
```text
Sprint Meeting Minutes
```

### CrossEncoder reranked (5 returned)

1. `05_Sprint_Meeting_Minutes_Revised.md` | id `16199dee9072a8b105a3b4e3e52f8fb40c755b92871d33ea654211c75fc1ba33` | rerank_score=0.48176270723342896, rrf_score=0.01639344262295082
```text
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
```

2. `05_Sprint_Meeting_Minutes_Revised.md` | id `dd543e1a94939ef78080fb7d0ff9588aaa8b969dd7ecff7921dd456304e3cedd` | rerank_score=-0.2447148561477661, rrf_score=0.01639344262295082
```text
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
```

3. `05_Sprint_Meeting_Minutes_Revised.md` | id `105fec417e37cf99972d6c3045ccf3180a950778dad7e6c013d2bb1632303f8d` | rerank_score=-1.1616766452789307, rrf_score=0.015873015873015872
```text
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
```

4. `Sprint_Meeting_Minutes.md` | id `b9397139bebc9fd28dbb39c8f30e8fca9c89cfe6f2965828cd5ee3b9c7755d2c` | rerank_score=-1.4904758930206299, rrf_score=0.03225806451612903
```text
Sprint Meeting Minutes

Document Type: Project Management Record
Document Owner: Project Management Office
Review Period: 2026
Classification: Internal

---
```

5. `03_it_service_desk_operations_runbook.pdf` | id `32423424e0789dfc8421d33f8f1b7251f62b1ab8f8c5ad4f4944948e5aafc216` | rerank_score=-2.0603690147399902, rrf_score=0.015873015873015872
```text
team or role Traceability Source reference and timestamp Validation Recorded check and outcome Exception Reason, owner, and next action Source relationships Use this document alongside the existing authoritative Querya sources where relevant. It does not replace the HR Handbook, Global Leave Policy, IT Security Policy, office floor map, Incident Log, Project Portfolio, Project Allocation register, Employee Directory, Software Requirements Specification, Sprint Meeting Minutes, or Vendor Contract register.
```

**Final context sent to the LLM**

```text
SOURCE: project_allocation.xlsx
  source_file: project_allocation.xlsx
  EVIDENCE 1
    requirement: structured
    location: Rows 22, 23, 24, 25, 26, 27, 28, 34, 35, 36, 37, 38
    evidence:
      ## Verified project allocation records
      
      ### Project Orion
      
      | Employee ID | Project role | Allocation | Reporting manager ID | Assignment status | Source row |
      |---|---|---:|---|---|---:|
      | EMP021 | Cloud Architect | 40% | EMP001 | Active | 22 |
      | EMP022 | DevOps Engineer | 100% | EMP021 | Active | 23 |
      | EMP023 | Site Reliability Engineer | 100% | EMP021 | Active | 24 |
      | EMP024 | Kubernetes Engineer | 100% | EMP021 | Active | 25 |
      | EMP025 | Infrastructure Engineer | 100% | EMP021 | Active | 26 |
      | EMP026 | Platform Engineer | 100% | EMP021 | Active | 27 |
      | EMP027 | Cloud Security Engineer | 100% | EMP021 | Active | 28 |
      | EMP033 | Security Manager | 40% | EMP021 | Active | 34 |
      | EMP034 | SOC Analyst | 100% | EMP033 | Active | 35 |
      | EMP035 | Security Engineer | 100% | EMP033 | Active | 36 |
      | EMP036 | Penetration Tester | 100% | EMP033 | Active | 37 |
      | EMP037 | GRC Analyst | 100% | EMP033 | Active | 38 |
      | EMP038 | Incident Response Engineer | 100% | EMP033 | Active | 39 |
      | EMP047 | IT Support Lead | 50% | EMP021 | Active | 48 |
      | EMP048 | System Administrator | 100% | EMP047 | Active | 49 |
      | EMP049 | Network Administrator | 100% | EMP047 | Active | 50 |
      | EMP050 | Technical Support Engineer | 100% | EMP047 | Active | 51 |

SOURCE: Employee_Directory.xlsx
  source_file: Employee_Directory.xlsx
  source_type: data
  EVIDENCE 1
    location: Sheet Sheet
    sheet_name: Sheet
    evidence:
      Employee Directory - Sheet
      
      Columns
      • Employee ID
      • Employee Name
      • Official Email
      • Department
      • Designation
      • Phone
      • Office Floor
      • Joining Date
      
      Sheet: Sheet

SOURCE: 05_Sprint_Meeting_Minutes_Revised.md
  source_file: 05_Sprint_Meeting_Minutes_Revised.md
  source_type: markdown
  EVIDENCE 1
    chunk_id: 7
    evidence:
      Project Orion recorded actions and due dates: review cloud utilization
      --- EMP021, due 24-Feb-2026, In Progress; validate deployment pipeline
      --- EMP022, due 23-Feb-2026, Completed; review security alerts ---
      EMP034, due 22-Feb-2026, In Progress; verify infrastructure backups ---
      EMP047, due 25-Feb-2026, Pending.
  EVIDENCE 2
    chunk_id: 19
    evidence:
      Scenario handling and escalation When a key
      employee is unavailable, the analyst should identify that person's
      recorded actions and responsibilities, then state whether a backup is
      documented.
  EVIDENCE 3
    chunk_id: 20
    evidence:
      When
      a milestone slips, compare the affected action, due date, dependent
      activities and approved project schedule; the minutes alone may not
      establish the full dependency chain.
```

**Final retrieved documents:** project_allocation.xlsx, Employee_Directory.xlsx, 05_Sprint_Meeting_Minutes_Revised.md

## Test 3 — Multi-project allocation

**Original query**

List all employees assigned to Project Alpha and Project Orion. Include employee ID, role, allocation percentage, reporting manager and project status. Group by project and include exact source row references. Do not omit records from either project.

**Extracted metadata filter:** `None`

**Planner steps**

```json
{
  "tools": [
    "structured_table_retrieval",
    "structured_join",
    "entity_grounding"
  ],
  "steps": [
    {
      "step": 1,
      "tool": "structured_table_retrieval",
      "query": "List all employees assigned to Project Alpha and Project Orion. Include employee ID, role, allocation percentage, reporting manager and project status. Group by project and include exact source row references. Do not omit records from either project.",
      "purpose": "Retrieve complete matching structured table rows without truncation"
    },
    {
      "step": 2,
      "tool": "entity_grounding",
      "query": "List all employees assigned to Project Alpha and Project Orion. Include employee ID, role, allocation percentage, reporting manager and project status. Group by project and include exact source row references. Do not omit records from either project.",
      "purpose": "Exact-join related entities (directory, roles, departments) using stable keys"
    }
  ],
  "search_queries": [
    "List all employees assigned to Project Alpha and Project Orion. Include employee ID, role, allocation percentage, reporting manager and project status. Group by project and include exact source row references. Do not omit records from either project."
  ],
  "needs_follow_up": true,
  "reasoning": "Heuristic multi-step plan with 2 step(s) based on query requirements."
}
```

**Query expansions**

- `employees`: employee directory
- `allocations`: project allocation
- `projects`: projects

**Retrieval stages**

Dense Pinecone, BM25, RRF and CrossEncoder are not invoked: the planner routes this request to exact structured table retrieval and entity grounding.

**Final context sent to the LLM**

```text
SOURCE: project_allocation.xlsx
  source_file: project_allocation.xlsx
  EVIDENCE 1
    requirement: structured
    location: Rows 2, 3, 6, 8, 9, 10, 11, 12, 13, 14, 15, 17
    evidence:
      ## Complete project allocations
      
      ### Project Alpha
      
      | Employee ID | Role | Allocation | Reporting manager | Project status | Source row |
      |---|---|---:|---|---|---:|
      | EMP001 | Executive Sponsor | 20% | - | Active | 2 |
      | EMP002 | AI Lead | 100% | EMP001 | Active | 3 |
      | EMP005 | NLP Engineer | 100% | EMP002 | Active | 6 |
      | EMP007 | AI Research Engineer | 100% | EMP002 | Active | 8 |
      | EMP008 | Prompt Engineer | 100% | EMP002 | Active | 9 |
      | EMP009 | LLM Engineer | 100% | EMP002 | Active | 10 |
      | EMP010 | MLOps Engineer | 100% | EMP002 | Active | 11 |
      | EMP011 | Engineering Manager | 40% | EMP001 | Active | 12 |
      | EMP012 | Senior Software Engineer | 100% | EMP011 | Active | 13 |
      | EMP013 | Backend Engineer | 100% | EMP011 | Active | 14 |
      | EMP014 | Frontend Engineer | 100% | EMP011 | Active | 15 |
      | EMP016 | QA Engineer | 100% | EMP011 | Active | 17 |
      | EMP017 | API Developer | 100% | EMP011 | Active | 18 |
      | EMP028 | HR Director | 20% | EMP001 | Active | 29 |
      | EMP029 | HR Business Partner | 30% | EMP028 | Active | 30 |
      | EMP032 | Learning & Development Manager | 20% | EMP028 | Active | 33 |
      
      ### Project Orion
      
      | Employee ID | Role | Allocation | Reporting manager | Project status | Source row |
      |---|---|---:|---|---|---:|
      | EMP021 | Cloud Architect | 40% | EMP001 | Active | 22 |
      | EMP022 | DevOps Engineer | 100% | EMP021 | Active | 23 |
      | EMP023 | Site Reliability Engineer | 100% | EMP021 | Active | 24 |
      | EMP024 | Kubernetes Engineer | 100% | EMP021 | Active | 25 |
      | EMP025 | Infrastructure Engineer | 100% | EMP021 | Active | 26 |
      | EMP026 | Platform Engineer | 100% | EMP021 | Active | 27 |
      | EMP027 | Cloud Security Engineer | 100% | EMP021 | Active | 28 |
      | EMP033 | Security Manager | 40% | EMP021 | Active | 34 |
      | EMP034 | SOC Analyst | 100% | EMP033 | Active | 35 |
      | EMP035 | Security Engineer | 100% | EMP033 | Active | 36 |
      | EMP036 | Penetration Tester | 100% | EMP033 | Active | 37 |
      | EMP037 | GRC Analyst | 100% | EMP033 | Active | 38 |
      | EMP038 | Incident Response Engineer | 100% | EMP033 | Active | 39 |
      | EMP047 | IT Support Lead | 50% | EMP021 | Active | 48 |
      | EMP048 | System Administrator | 100% | EMP047 | Active | 49 |
      | EMP049 | Network Administrator | 100% | EMP047 | Active | 50 |
      | EMP050 | Technical Support Engineer | 100% | EMP047 | Active | 51 |
```

**Final retrieved documents:** project_allocation.xlsx
