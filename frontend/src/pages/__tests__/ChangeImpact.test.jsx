import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import ChangeImpact from '../ChangeImpact';
import * as api from '../../services/api';

vi.mock('../../services/api', () => ({
  analyzeChangeImpact: vi.fn(),
  compareChangeScenarios: vi.fn(),
}));

vi.mock('react-hot-toast', () => {
  const toastFn = vi.fn();
  toastFn.success = vi.fn();
  toastFn.error = vi.fn();
  return { default: toastFn };
});

vi.mock('../../components/EvidenceViewer', () => ({
  default: ({ citation, onClose }) => (
    <div data-testid="cia-evidence-viewer">
      <span>{citation?.documentName}</span>
      <button type="button" onClick={onClose}>Close evidence</button>
    </div>
  ),
}));

const auth = vi.hoisted(() => ({ value: {} }));

vi.mock('../../context/AuthContext', () => ({
  useAuth: () => auth.value,
}));

const renderPage = (initialEntries = ['/']) =>
  render(
    <MemoryRouter initialEntries={initialEntries}>
      <ChangeImpact />
    </MemoryRouter>
  );

const analysisResponse = {
  analysis_id: 'CIA-test1234',
  created_at: '2026-10-20T00:00:00Z',
  scenario: 'We replace the Atlas API integration.',
  inputs: { document_diff_provided: false, explicit_changes_from_diff: [] },
  extracted: {
    changes: ['We replace the Atlas API integration.'],
    assumptions: [],
    affected_entities: ['Atlas API'],
    constraints: [],
    source: 'heuristic',
  },
  evidence: {
    situation: 'compatible',
    queries: ['Atlas API'],
    retrieved_chunk_count: 2,
    conflicts: [],
  },
  impact_map: [],
  impact_table: [
    {
      id: 'IMP-001',
      affected_item: 'Atlas API',
      reason: 'evidence links Atlas API to the change',
      evidence: 'The Atlas API integration syncs daily with Beacon.',
      source_citation: {
        documentName: 'project_atlas.md',
        filename: 'project_atlas.md',
        path: 'project_atlas.md',
        location: null,
        pageNumber: null,
        source_type: 'document',
        chunk_id: 'd2',
      },
      impact_type: 'integration',
      status: 'confirmed',
      confidence: 'high',
      unresolved_assumptions: [],
    },
  ],
  business_impacts: [
    {
      id: 'IMP-001',
      affected_item: 'Atlas API',
      status: 'confirmed',
      evidence: 'The Atlas API integration syncs daily with Beacon.',
      citation: {
        documentName: 'project_atlas.md', filename: 'project_atlas.md', path: 'project_atlas.md',
        location: null, pageNumber: null, source_type: 'document', chunk_id: 'd2',
      },
    },
  ],
  dependency_graph: {
    nodes: [
      { id: 'change:proposed', label: 'We replace the Atlas API integration.', kind: 'proposed_change', status: 'scenario' },
      {
        id: 'IMP-001', label: 'Atlas API', kind: 'integration', status: 'confirmed',
        reason: 'Evidence links the Atlas API to the change.',
        evidence: 'The Atlas API integration syncs daily with Beacon.',
        citation: {
          documentName: 'project_atlas.md', filename: 'project_atlas.md', path: 'project_atlas.md',
          location: null, pageNumber: null, source_type: 'document', chunk_id: 'd2',
        },
      },
    ],
    edges: [{
      id: 'EDGE-IMP-001', source: 'change:proposed', target: 'IMP-001', status: 'confirmed',
      relationship: 'scenario_target', explanation: 'Evidence links the Atlas API to the change.',
      citation: { documentName: 'project_atlas.md', filename: 'project_atlas.md', path: 'project_atlas.md' },
    }],
  },
  impact_propagation_tree: {
    root: { id: 'change:proposed', label: 'We replace the Atlas API integration.' },
    direct_impacts: [{ id: 'IMP-001', affected_item: 'Atlas API', status: 'confirmed' }],
    secondary_impacts: [], potential_downstream_impacts: [],
    note: 'Each branch is drawn from the impact map; no additional relationship is inferred for display.',
  },
  risk_assessment: {
    score: 72,
    level: 'HIGH',
    formula: 'deterministic formula text',
    note: 'heuristic note',
    status_counts: { confirmed: 1, inferred: 1, potential: 2, unresolved: 0 },
    evidence_confidence: 'LOW',
    highest_contributing_factor: 'Operational risk',
    top_risk_drivers: ['Operational risk (contribution: 72.0/100): The integration is confirmed.'],
    not_assessable: true,
    unassessed_critical_factors: ['Financial risk'],
    weight_coverage: 0.8571,
    factor_counts: { verified: 1, partial: 1, unverified: 0, assessed: 2, applicable: 3 },
    risk_factors: [
      {
        factor_key: 'operational', name: 'Operational risk', applicable: true,
        assessment_status: 'assessed', evidence_support: 'verified',
        severity: 4, likelihood: 4, contribution: 72, normalized_weight: 0.3,
        explanation: 'Replacing the integration disrupts the confirmed daily sync.',
        missing_information: [],
        citations: [{ documentName: 'project_atlas.md', filename: 'project_atlas.md' }],
      },
      {
        factor_key: 'dependency_transition', name: 'Dependency and transition risk',
        applicable: true, assessment_status: 'assessed', evidence_support: 'partial',
        severity: 3, likelihood: 3, contribution: 24, normalized_weight: 0.3,
        explanation: 'The integration dependency is documented but alternatives are not.',
        missing_information: [],
        citations: [],
      },
      {
        factor_key: 'financial', name: 'Financial risk', applicable: true,
        assessment_status: 'NOT ASSESSED', evidence_support: 'unverified',
        severity: null, likelihood: null, contribution: null, normalized_weight: 0.4,
        explanation: 'No contract or cost evidence was retrieved.',
        missing_information: ['No financial exposure amount or basis was found.'],
        citations: [],
      },
    ],
    contributions: [{
      impact_id: 'operational', affected_item: 'Operational risk', contribution: 72,
      severity: 4, likelihood: 4, normalized_weight: 0.3, status: 'assessed',
      evidence_support: 'verified', evidence: 'Replacing the integration disrupts the confirmed daily sync.',
      citation: { documentName: 'project_atlas.md', filename: 'project_atlas.md', path: 'project_atlas.md' },
    }],
  },
  decision_assessment: {
    evidence_sufficiency: 'LOW',
    outcome: 'requires_verification',
    recommendation_code: 'PROCEED WITH MITIGATION',
    recommendation: 'PROCEED WITH MITIGATION. The change is sufficiently understood, and the identified risks can be controlled with the recommended mitigations.',
    verified_findings: [
      { item: 'Atlas API', reason: 'Evidence links it to the change.', citation: { documentName: 'project_atlas.md' } },
    ],
    evidence_gaps: [{ item: 'Beacon', status: 'inferred', reason: 'The relationship needs verification.' }],
    scenario_assumptions_to_validate: [],
    feasibility_established: false,
  },
  action_checklist: [
    {
      id: 'ACT-001',
      action: "Review and align 'Atlas API' with the proposed change",
      rationale: 'Confirmed impact',
      owner: 'Unassigned',
      owner_evidence: null,
      evidence_required: 'Confirmed integration owner and migration plan.',
      impact_ids: ['IMP-001'],
      kind: 'confirmed_impact',
      status: 'proposed',
    },
    {
      id: 'ACT-002',
      action: 'Confirm the Beacon dependency is documented before replacement',
      rationale: 'The downstream relationship remains inferred.',
      owner: 'Owner not identified',
      owner_evidence: null,
      evidence_required: 'An authoritative dependency record naming Beacon.',
      impact_ids: ['IMP-001'],
      kind: 'inferred_impact',
      status: 'proposed',
    },
    {
      id: 'ACT-003',
      action: 'Obtain formal human approval before executing any change',
      rationale: 'This analysis is advisory and does not authorize changes.',
      owner: 'Authorized human approver',
      owner_evidence: null,
      evidence_required: 'Recorded approval from the authorized human decision-maker.',
      impact_ids: [],
      kind: 'approval_gate',
      status: 'proposed',
    },
  ],
  limitations: ['This analysis is advisory only.'],
  citations: [],
  governance: { human_approval_required: true, external_actions: [], advisory_only: true },
  latency_ms: { extraction: 1, retrieval: 2, total: 3 },
};

const businessResponse = () => {
  const response = structuredClone(analysisResponse);
  response.impact_table[0] = {
    ...response.impact_table[0],
    display_reason: 'Retrieved evidence directly connects Atlas API to the proposed change.',
    what_is_known: 'The retrieved source project_atlas.md records the daily sync with Beacon.',
    what_this_means: 'Replacing the integration could interrupt the daily data flow into reporting.',
    business_consequence: 'Reporting may be delayed until replacement verification completes.',
    missing_information: [
      'The replacement cutover date.',
      'Confirmation that Beacon has no other consumer.',
    ],
    supporting_sources: [{
      documentName: 'project_atlas.md',
      filename: 'project_atlas.md',
      location: 'section Integration',
      excerpt: 'The Atlas API integration syncs daily with Beacon.',
      citation: { ...response.impact_table[0].source_citation },
    }],
    evidence_excerpt: 'The Atlas API integration syncs daily with Beacon.',
    evidence: '## Raw spreadsheet | column |\n| --- | --- |\n| full | document |',
  };
  response.direct_answer = {
    decision: 'PROCEED WITH MITIGATION',
    explanation: [
      'The retrieved records connect the Atlas API to the proposed change.',
      'Beacon remains a linked dependency whose cutover plan is not yet documented.',
    ],
    human_approval_required: true,
  };
  response.executive_summary = {
    overall_assessment: 'The Atlas API integration is directly connected to the proposed change, and the replacement plan can be managed with mitigation.',
    final_decision: 'PROCEED WITH MITIGATION',
    main_reason: 'The affected integration is identified, but the downstream Beacon cutover remains unverified.',
    business_consequences: ['Reporting may pause until the replacement integration is verified.'],
    risk_assessment: 'Heuristic risk score 72/100, band HIGH. Financial risk was not assessed.',
    conditions_before_approval: ['Confirm the Beacon cutover plan.', 'Assign an integration owner.'],
    management_conclusion: 'Management may proceed only after the mitigation owner and cutover plan are recorded.',
  };
  return response;
};

const vendorResponse = () => {
  const response = businessResponse();
  response.scenario = 'Terminate the Vertex Cloud Services contract. A migration project for an alternative cloud provider will start.';
  response.risk_assessment = {
    ...response.risk_assessment,
    score: 21,
    display_score: 21,
    level: 'MODERATE',
    display_level: 'MODERATE',
    unrounded_score: 20.5668,
    score_display_note: 'Factor contributions are retained unrounded in the API; their sum is 20.5668, displayed as 21/100 (rounded to the nearest integer).',
    vendor_context: {
      is_vendor_change: true,
      vendor_name: 'Vertex Cloud Services',
      service_scope: 'compute infrastructure, cloud storage, network services and backup services',
      confirmed_service_scope: 'compute infrastructure, cloud storage, network services and backup services',
      project_links: ['Project Alpha', 'Project Orion'],
      dependencies_unverified: true,
      operational_disruption: {
        status: 'potential',
        potential_consequence: 'Operational disruption is a potential consequence if dependent workflows are not transitioned before termination.',
      },
      notice_period: {
        status: 'NOT VERIFIED',
        duration: null,
        clause: null,
        source: null,
        location: null,
        evidence_excerpt: null,
        citation: null,
        note: 'No retrieved record states a notice period or termination clause; the notice period is NOT VERIFIED.',
      },
    },
  };
  response.executive_summary = {
    ...response.executive_summary,
    business_consequences: [
      'Confirmed: the contract covers compute infrastructure, cloud storage, network services and backup services.',
      'Potential, not confirmed: Operational disruption is a potential consequence if dependent workflows are not transitioned before termination.',
      'Unknown: the exact notice period; NOT VERIFIED in the retrieved contract.',
    ],
  };
  return response;
};

const LEAVE_SCENARIO = 'Increase annual leave entitlement from 24 to 26 days for all employees.';
const LEAVE_POLICY_CITATION = {
  documentName: 'HR_leave_policy.pdf',
  filename: 'HR_leave_policy.pdf',
  path: 'HR_leave_policy.pdf',
  location: 'Section 4, Leave requests',
  pageNumber: 4,
  section: 'Leave requests',
  source_type: 'document',
  chunk_id: 'leave-policy-4',
};

const leaveResponse = () => {
  const response = structuredClone(analysisResponse);
  response.analysis_id = 'CIA-leave24to26';
  response.scenario = LEAVE_SCENARIO;
  response.extracted = {
    changes: ['Annual leave entitlement increases from 24 to 26 days.'],
    assumptions: [],
    affected_entities: ['Annual leave entitlement policy', 'Leave request and approval workflow'],
    constraints: [],
    source: 'llm',
  };
  response.evidence = {
    situation: 'compatible',
    queries: ['annual leave entitlement', 'leave request workflow'],
    retrieved_chunk_count: 2,
    conflicts: [],
  };
  response.impact_table = [
    {
      id: 'IMP-LEAVE-POLICY',
      affected_item: 'Annual leave entitlement policy',
      impact_type: 'policy',
      item_kind: 'business_entity',
      status: 'confirmed',
      confidence: 'high',
      relationship_supported: true,
      reason: 'The retrieved HR policy states the current 24-day entitlement that the proposed change updates.',
      evidence: 'Employees receive 24 days of annual leave per holiday year; the entitlement is recorded in the HR system.',
      source_citation: LEAVE_POLICY_CITATION,
      missing_information: ['The effective date of the entitlement change.'],
      unresolved_assumptions: [],
    },
    {
      id: 'IMP-LEAVE-WORKFLOW',
      affected_item: 'Leave request and approval workflow',
      impact_type: 'procedure',
      item_kind: 'business_entity',
      status: 'inferred',
      confidence: 'medium',
      relationship_supported: true,
      related_to: 'Annual leave entitlement policy',
      link_basis: 'documented_workflow',
      reason: 'The policy documents a leave request workflow that records approvals and updates the leave balance.',
      evidence: 'Employees submit leave requests through the HR workflow, and approved leave updates the leave balance.',
      source_citation: LEAVE_POLICY_CITATION,
      missing_information: ['Confirmation that the workflow calculates entitlement using 26 days after the change.'],
      unresolved_assumptions: [],
    },
    {
      id: 'IMP-LEAVE-SYSTEM',
      affected_item: 'Leave balance calculator',
      impact_type: 'system',
      item_kind: 'business_entity',
      status: 'inferred',
      confidence: 'medium',
      relationship_supported: true,
      related_to: 'Leave request and approval workflow',
      reason: 'The documented workflow updates leave balances, so the balance calculator must accept the new entitlement.',
      evidence: 'Approved leave updates the leave balance in the HR system.',
      source_citation: {
        documentName: 'HR_system_guide.docx',
        filename: 'HR_system_guide.docx',
        location: 'Section 2, Leave balances',
        section: 'Leave balances',
        source_type: 'document',
      },
      missing_information: ['A test record showing the calculator accepts a 26-day entitlement.'],
      unresolved_assumptions: [],
    },
    {
      id: 'IMP-LEAVE-COMMS',
      affected_item: 'Employee leave communications',
      impact_type: 'document',
      item_kind: 'business_entity',
      status: 'potential',
      confidence: 'low',
      relationship_supported: true,
      related_to: 'Leave request and approval workflow',
      reason: 'The workflow documentation may require updated employee guidance, but no communication record was retrieved.',
      evidence: 'The policy describes how employees request leave through the HR workflow.',
      source_citation: LEAVE_POLICY_CITATION,
      missing_information: ['A current employee leave guide to compare against the new entitlement.'],
      unresolved_assumptions: [],
    },
    {
      id: 'IMP-LEAVE-UNRESOLVED',
      affected_item: 'Payroll leave accrual export',
      impact_type: 'system',
      item_kind: 'business_entity',
      status: 'unresolved',
      confidence: 'low',
      relationship_supported: false,
      reason: 'No retrieved evidence connects the payroll accrual export to the proposed entitlement change.',
      evidence: null,
      source_citation: null,
      missing_information: ['An authoritative interface specification for the payroll accrual export.'],
      unresolved_assumptions: [],
    },
  ];
  response.business_impacts = response.impact_table.map((row) => ({
    id: row.id,
    affected_item: row.affected_item,
    impact_type: row.impact_type,
    status: row.status,
    confidence: row.confidence,
    reason: row.reason,
    evidence: row.evidence,
    citation: row.source_citation,
  }));
  response.impact_map = response.impact_table;
  response.dependency_graph = {
    nodes: [
      { id: 'change:proposed', label: LEAVE_SCENARIO, kind: 'proposed_change', status: 'scenario', classification: 'scenario' },
      {
        id: 'IMP-LEAVE-POLICY', label: 'Annual leave entitlement policy', kind: 'policy', status: 'confirmed',
        classification: 'confirmed', relationship_supported: true, related_to: null,
        reason: response.impact_table[0].reason, evidence: response.impact_table[0].evidence, citation: LEAVE_POLICY_CITATION,
      },
      {
        id: 'IMP-LEAVE-WORKFLOW', label: 'Leave request and approval workflow', kind: 'procedure', status: 'inferred',
        classification: 'inferred', relationship_supported: true, related_to: 'Annual leave entitlement policy',
        reason: response.impact_table[1].reason, evidence: response.impact_table[1].evidence, citation: LEAVE_POLICY_CITATION,
      },
      {
        id: 'IMP-LEAVE-SYSTEM', label: 'Leave balance calculator', kind: 'system', status: 'inferred',
        classification: 'inferred', relationship_supported: true, related_to: 'Leave request and approval workflow',
        reason: response.impact_table[2].reason, evidence: response.impact_table[2].evidence, citation: response.impact_table[2].source_citation,
      },
      {
        id: 'IMP-LEAVE-COMMS', label: 'Employee leave communications', kind: 'document', status: 'potential',
        classification: 'potential', relationship_supported: true, related_to: 'Leave request and approval workflow',
        reason: response.impact_table[3].reason, evidence: response.impact_table[3].evidence, citation: LEAVE_POLICY_CITATION,
      },
      {
        id: 'IMP-LEAVE-UNRESOLVED', label: 'Payroll leave accrual export', kind: 'system', status: 'unresolved',
        classification: 'unresolved', relationship_supported: false, related_to: null,
        reason: response.impact_table[4].reason, evidence: null, citation: null,
      },
      {
        id: 'evidence:leave-policy', label: 'HR_leave_policy.pdf', kind: 'evidence', status: 'evidence',
        classification: 'verified', relationship_supported: true,
        reason: 'Retrieved source cited by this impact.', evidence: response.impact_table[0].evidence, citation: LEAVE_POLICY_CITATION,
      },
    ],
    edges: [
      {
        id: 'EDGE-IMP-LEAVE-POLICY', source: 'change:proposed', target: 'IMP-LEAVE-POLICY', status: 'confirmed',
        relationship: 'affects', relationship_type: 'affects', line_style: 'solid',
        citation: LEAVE_POLICY_CITATION, explanation: response.impact_table[0].reason,
        evidence: response.impact_table[0].evidence, confidence: 'high',
      },
      {
        id: 'EDGE-IMP-LEAVE-WORKFLOW', source: 'IMP-LEAVE-POLICY', target: 'IMP-LEAVE-WORKFLOW', status: 'inferred',
        relationship: 'documents_workflow', relationship_type: 'documents_workflow', line_style: 'dashed',
        citation: LEAVE_POLICY_CITATION, explanation: response.impact_table[1].reason,
        evidence: response.impact_table[1].evidence, confidence: 'medium',
      },
      {
        id: 'EDGE-IMP-LEAVE-SYSTEM', source: 'IMP-LEAVE-WORKFLOW', target: 'IMP-LEAVE-SYSTEM', status: 'inferred',
        relationship: 'updates_balance_through', relationship_type: 'updates_balance_through', line_style: 'dashed',
        citation: response.impact_table[2].source_citation, explanation: response.impact_table[2].reason,
        evidence: response.impact_table[2].evidence, confidence: 'medium',
      },
      {
        id: 'EDGE-IMP-LEAVE-COMMS', source: 'IMP-LEAVE-WORKFLOW', target: 'IMP-LEAVE-COMMS', status: 'potential',
        relationship: 'may_require', relationship_type: 'may_require', line_style: 'dotted',
        citation: LEAVE_POLICY_CITATION, explanation: response.impact_table[3].reason,
        evidence: response.impact_table[3].evidence, confidence: 'low',
      },
      {
        id: 'EDGE-IMP-LEAVE-POLICY-SUPPORT', source: 'IMP-LEAVE-POLICY', target: 'evidence:leave-policy', status: 'confirmed',
        relationship: 'supported_by', relationship_type: 'supported_by', line_style: 'solid',
        citation: LEAVE_POLICY_CITATION, explanation: response.impact_table[0].reason,
        evidence: response.impact_table[0].evidence, confidence: 'high',
      },
    ],
    verified_edge_count: 1,
    empty_message: null,
  };
  response.impact_propagation_tree = {
    root: { id: 'change:proposed', label: LEAVE_SCENARIO },
    direct_impacts: [{ id: 'IMP-LEAVE-POLICY', affected_item: 'Annual leave entitlement policy', status: 'confirmed' }],
    secondary_impacts: [{ id: 'IMP-LEAVE-WORKFLOW', affected_item: 'Leave request and approval workflow', status: 'inferred' }],
    potential_downstream_impacts: [{ id: 'IMP-LEAVE-UNRESOLVED', affected_item: 'Payroll leave accrual export', status: 'unresolved' }],
    note: 'Each branch is drawn from the impact map; no additional relationship is inferred for display.',
  };
  response.risk_assessment = {
    ...response.risk_assessment,
    score: 42,
    display_score: 42,
    level: 'MODERATE',
    display_level: 'MODERATE',
    evidence_confidence: 'MEDIUM',
    highest_contributing_factor: 'Operational risk',
    factor_counts: { verified: 0, partial: 1, unverified: 0, assessed: 1, applicable: 3 },
    risk_factors: [
      {
        factor_key: 'operational', name: 'Operational risk', applicable: true,
        assessment_status: 'assessed', evidence_support: 'partial',
        severity: 3, likelihood: 4, contribution: 42, normalized_weight: 0.3,
        explanation: 'The documented leave request workflow and balance update are affected.',
        missing_information: [],
        citations: [LEAVE_POLICY_CITATION],
      },
      {
        factor_key: 'financial', name: 'Financial risk', applicable: true,
        assessment_status: 'NOT ASSESSED', evidence_support: 'unverified',
        severity: null, likelihood: null, contribution: null, normalized_weight: 0.4,
        explanation: 'No compensation or cost evidence is tied to this entitlement change.',
        missing_information: ['No compensation adjustment or cost estimate is connected to the proposed change.'],
        citations: [],
      },
      {
        factor_key: 'project_delivery', name: 'Project delivery impact', applicable: true,
        assessment_status: 'NOT ASSESSED', evidence_support: 'unverified',
        severity: null, likelihood: null, contribution: null, normalized_weight: 0.3,
        explanation: 'No project plan or deadline is connected to the proposed change.',
        missing_information: ['No project deadline or delivery plan is linked to this entitlement change.'],
        citations: [],
      },
    ],
    contributions: [],
  };
  response.key_risks = [];
  return response;
};

const MACHINE_CONFLICT_TOPIC = 'balance hr leave manager reporting request system';

const conflictedLeaveResponse = () => {
  const response = leaveResponse();
  response.evidence = {
    ...response.evidence,
    conflicts: [{
      conflict_id: 'conflict-annual-leave',
      topic: MACHINE_CONFLICT_TOPIC,
      label: 'Annual leave entitlement',
      description: 'This document states different values in separate sections for annual leave entitlement: 20 days (HR_leave_policy.pdf, Page 7, section Leave Entitlement); 24 days (HR_leave_policy.pdf, Page 4, section Leave requests); 30 days (HR_leave_policy.pdf, Page 7, section Leave Entitlement).',
      value_summary: '20, 24 and 30 days',
      sources: ['HR_leave_policy.pdf'],
      resolution_status: 'unresolved',
      statements: [
        {
          source_file: 'HR_leave_policy.pdf',
          page_number: 4,
          section: 'Leave requests',
          conflict_sentence: 'Employees receive 24 days of annual leave per holiday year.',
        },
        {
          source_file: 'HR_leave_policy.pdf',
          page_number: 7,
          section: 'Leave Entitlement',
          conflict_sentence: 'Tier 1: 0 - 3 Years | 20 Days (160 Hours)',
        },
        {
          source_file: 'HR_leave_policy.pdf',
          page_number: 7,
          section: 'Leave Entitlement',
          conflict_sentence: 'Tier 3: 7+ Years | 30 Days (240 Hours)',
        },
      ],
      conflicting_values: [
        { value: 20, unit_label: 'days' },
        { value: 24, unit_label: 'days' },
        { value: 30, unit_label: 'days' },
      ],
    }],
  };
  response.missing_information = ['The effective date is not documented.'];
  response.extracted.assumptions = ['The change applies to all employees.'];
  response.decision_assessment.scenario_assumptions_to_validate = ['The current entitlement is 24 days.'];
  response.risk_assessment.risk_factors = response.risk_assessment.risk_factors
    .filter((factor) => factor.assessment_status === 'assessed');
  delete response.risk_assessment.unassessed_critical_factors;
  return response;
};

describe('ChangeImpact page', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    auth.value = {
      isAuthenticated: true,
      authLoading: false,
      user: { name: 'Tester', role: 'user' },
      theme: 'dark',
      toggleTheme: vi.fn(),
      logout: vi.fn(),
    };
    window.HTMLElement.prototype.scrollIntoView = vi.fn();
  });

  it('renders the single-analysis form and sends the scenario to the backend', async () => {
    api.analyzeChangeImpact.mockResolvedValue(analysisResponse);
    const user = userEvent.setup();
    renderPage();

    await user.type(
      screen.getByPlaceholderText(/retire the legacy reporting integration/i),
      'We replace the Atlas API integration.'
    );
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    await waitFor(() => expect(api.analyzeChangeImpact).toHaveBeenCalledWith({
      scenario: 'We replace the Atlas API integration.',
    }));

    expect(await screen.findByRole('heading', { name: 'Risk Summary' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Dependency Graph Summary' })).toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Recommended Actions' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Direct Answer' })).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Impact Analysis' })).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Risk Factors' })).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Visual Evidence' })).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Key Risks and Missing Information' })).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Final Executive Summary' })).not.toBeInTheDocument();
    expect(screen.queryByText('Audit Details')).not.toBeInTheDocument();
    expect(screen.getByText((_, element) => element?.tagName === 'SPAN' && element.textContent === 'Decision: PROCEED WITH MITIGATION')).toBeInTheDocument();
    expect(screen.getAllByText('Atlas API').length).toBeGreaterThan(0);
    expect(screen.getByText('Human approval is required. This analysis does not establish feasibility or authorize changes.')).toBeInTheDocument();
    expect(screen.getAllByText(/project_atlas\.md/).length).toBeGreaterThan(0);
    expect(screen.queryByText('Impact map & table')).not.toBeInTheDocument();
    expect(screen.queryByText('Impact propagation tree')).not.toBeInTheDocument();
  });

  it('enables document scrolling for the full CIA report and restores the app shell on unmount', () => {
    const { container, unmount } = renderPage();

    expect(container.querySelector('.cia-page')).toBeInTheDocument();
    expect(container.querySelector('.cia-page-content')).toBeInTheDocument();
    expect(document.documentElement).toHaveClass('document-scroll');
    expect(document.body).toHaveClass('document-scroll');
    const appRoot = document.getElementById('root');
    if (appRoot) expect(appRoot).toHaveClass('document-scroll');

    unmount();
    expect(document.documentElement).not.toHaveClass('document-scroll');
    expect(document.body).not.toHaveClass('document-scroll');
    if (appRoot) expect(appRoot).not.toHaveClass('document-scroll');
  });

  it('keeps the report decision-oriented and separates operational risk from evidence confidence', async () => {
    api.analyzeChangeImpact.mockResolvedValue(analysisResponse);
    const user = userEvent.setup();
    renderPage();

    await user.type(
      screen.getByPlaceholderText(/retire the legacy reporting integration/i),
      'We replace the Atlas API integration.'
    );
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    expect(await screen.findByRole('heading', { name: 'Risk Summary' })).toBeInTheDocument();
    expect(screen.getAllByText('HIGH').length).toBeGreaterThan(0);
    expect(screen.getAllByText('LOW').length).toBeGreaterThan(0);
    expect(screen.getByText((_, element) => element?.tagName === 'DD' && element.textContent.trim().startsWith('72'))).toBeInTheDocument();
    expect(screen.getByText(/Financial risk is NOT ASSESSED/)).toBeInTheDocument();
    expect(screen.getAllByText(/not zero risk/).length).toBeGreaterThan(0);
    expect(screen.queryByText(/Operational risk: HIGH/)).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Evidence status breakdown')).not.toBeInTheDocument();
  });

  it('opens the in-app evidence viewer from a risk-factor citation', async () => {
    api.analyzeChangeImpact.mockResolvedValue(analysisResponse);
    const user = userEvent.setup();
    renderPage();
    await user.type(screen.getByPlaceholderText(/retire the legacy reporting integration/i), 'We replace the Atlas API integration.');
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));
    await screen.findByRole('heading', { name: 'Risk Summary' });
    await user.click(screen.getAllByRole('button', { name: /open source project_atlas\.md/i })[0]);
    expect(await screen.findByTestId('cia-evidence-viewer')).toHaveTextContent('project_atlas.md');
  });

  it('states unmatched allocation evidence as a validation gap without inventing an employee', async () => {
    const response = structuredClone(analysisResponse);
    response.decision_assessment.recommendation_code = 'DEFER PENDING VALIDATION';
    response.decision_assessment.recommendation = 'Identify the employee and verify skills, availability, and project deadlines before reassignment.';
    response.risk_assessment.evidence_confidence = 'LOW';
    response.resource_conflicts = {
      status: 'UNABLE TO DETERMINE',
      explanation: 'No employee is selected without a matching identity.',
      records: [],
      potentially_relevant_records: [{
        employee_id: 'EMP003', role: 'ML Engineer', project: 'Project Phoenix',
        allocation_percent: 100, record_status: 'Active', allocation_end: '2026-11-30',
        evidence: 'EMP003 is allocated 100% to Project Phoenix.',
        citation: { documentName: 'project_allocation.xlsx', filename: 'project_allocation.xlsx', location: 'Sheet1, Row 4' },
      }],
      missing_information: ['Target employee identity is missing.'],
    };

    api.analyzeChangeImpact.mockResolvedValue(response);
    const user = userEvent.setup();
    renderPage();
    await user.type(screen.getByPlaceholderText(/retire the legacy reporting integration/i), 'Reassign an employee from Project Phoenix to Project Orion.');
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    expect((await screen.findAllByText(/Target employee identity is missing\./)).length).toBeGreaterThanOrEqual(1);
    expect(screen.queryByText(/EMP003/)).not.toBeInTheDocument();
    expect(screen.getByText('DEFER PENDING VALIDATION')).toBeInTheDocument();
    expect(screen.getAllByText('LOW').length).toBeGreaterThan(0);
    expect(screen.queryByText(/ML Engineer/)).not.toBeInTheDocument();
  });

  it('keeps verified and inferred relationships distinct in the dependency summary', async () => {
    api.analyzeChangeImpact.mockResolvedValue(leaveResponse());
    const user = userEvent.setup();
    renderPage();

    await user.type(screen.getByPlaceholderText(/retire the legacy reporting integration/i), LEAVE_SCENARIO);
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    const section = await screen.findByRole('region', { name: 'Dependency Graph Summary' });
    const valueFor = (label) => within(section).getByText(label).parentElement.querySelector('dd').textContent;
    expect(valueFor('Total nodes')).toBe('7');
    expect(valueFor('Total edges')).toBe('5');
    expect(valueFor('Verified relationships')).toBe('1');
    expect(valueFor('Inferred relationships')).toBe('2');
    expect(within(section).getByTestId('cia-graph-status-breakdown')).toHaveTextContent(
      '1 possible relationship needs validation.'
    );
    expect(within(section).getByText('Annual leave entitlement policy')).toBeInTheDocument();
    expect(within(section).getByText('Leave request and approval workflow')).toBeInTheDocument();
    expect(within(section).getByText('Payroll leave accrual export')).toBeInTheDocument();
    expect(within(section).getAllByText('Verified').length).toBeGreaterThanOrEqual(1);
    expect(within(section).getAllByText('Inferred').length).toBeGreaterThanOrEqual(2);
    expect(within(section).getByText('Unresolved')).toBeInTheDocument();
    expect(within(section).getByText(/Verified relationships are confirmed by retrieved evidence/)).toBeInTheDocument();
    expect(screen.queryByRole('img', { name: /dependency graph/i })).not.toBeInTheDocument();
  });

  it('explains the result and the graph structure in plain language', async () => {
    api.analyzeChangeImpact.mockResolvedValue(leaveResponse());
    const user = userEvent.setup();
    renderPage();

    await user.type(screen.getByPlaceholderText(/retire the legacy reporting integration/i), LEAVE_SCENARIO);
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    const summary = await screen.findByTestId('cia-plain-summary');
    expect(summary).toHaveTextContent('The retrieved evidence confirms that the change reaches Annual leave entitlement policy.');
    expect(summary).toHaveTextContent('4 further areas are linked but not yet verified, so they need validation before the impact can be relied on.');
    expect(summary).toHaveTextContent(/Risk is assessed as MODERATE at 42\/100/);
    expect(summary).toHaveTextContent('covers 86% of the applicable factor weight');
    expect(summary).toHaveTextContent('Factors without retrieved evidence, such as financial risk, are excluded rather than treated as low risk.');
    expect(summary).toHaveTextContent('The overall recommendation is PROCEED WITH MITIGATION.');

    const graphSummary = screen.getByTestId('cia-graph-plain-summary');
    expect(graphSummary).toHaveTextContent('The graph starts at the proposed change and maps 5 business entities across 4 documented relationships.');
    expect(graphSummary).toHaveTextContent('It connects directly to Annual leave entitlement policy (verified by retrieved evidence).');
    expect(graphSummary).toHaveTextContent('Leave request and approval workflow → Leave balance calculator (inferred from the evidence)');
    expect(graphSummary).toHaveTextContent('Payroll leave accrual export is listed without a documented relationship, so it stays unresolved.');
    expect(graphSummary).toHaveTextContent('1 of 4 impact relationships is verified by retrieved evidence; 3 still need validation.');
  });

  it('opens supporting evidence from a linked action citation', async () => {
    api.analyzeChangeImpact.mockResolvedValue(analysisResponse);
    const user = userEvent.setup();
    renderPage();
    await user.type(screen.getByPlaceholderText(/retire the legacy reporting integration/i), 'We replace the Atlas API integration.');
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));
    await screen.findByRole('heading', { name: 'Recommended Actions' });
    const sourceLinks = screen.getAllByRole('button', { name: /open source project_atlas\.md/i });
    await user.click(sourceLinks.at(-1));
    expect(await screen.findByTestId('cia-evidence-viewer')).toHaveTextContent('project_atlas.md');
  });

  it('switches to comparison mode and requires two alternatives client-side', async () => {
    const user = userEvent.setup();
    renderPage();

    await user.click(screen.getByRole('button', { name: /scenario comparison/i }));
    await user.type(screen.getByLabelText(/current scenario/i), 'Current state');
    await user.click(screen.getByRole('button', { name: /compare scenarios/i }));

    expect(api.compareChangeScenarios).not.toHaveBeenCalled();
  });

  it('renders comparison ranking and deltas from the backend response', async () => {
    api.compareChangeScenarios.mockResolvedValue({
      comparison_id: 'CIC-test1234',
      scenarios: [
        {
          label: 'current',
          scenario: 'A',
          summary: {
            risk_score: 5.5,
            risk_level: 'high',
            impact_count: 2,
            status_counts: { confirmed: 2, inferred: 0, potential: 0, unresolved: 0 },
            top_items: ['Policy A'],
            affected_items: ['policy a'],
            limitations_count: 2,
            evidence_confidence: 'MEDIUM',
            recommendation_code: 'PROCEED WITH MITIGATION',
          },
        },
        {
          label: 'alternative_1',
          scenario: 'B',
          summary: {
            risk_score: 3.25,
            risk_level: 'moderate',
            impact_count: 1,
            status_counts: { confirmed: 1, inferred: 0, potential: 0, unresolved: 0 },
            top_items: ['Policy A'],
            affected_items: ['policy a'],
            limitations_count: 2,
            evidence_confidence: 'HIGH',
            recommendation_code: 'PROCEED',
          },
        },
        {
          label: 'alternative_2',
          scenario: 'C',
          summary: {
            risk_score: 8,
            risk_level: 'high',
            impact_count: 3,
            status_counts: { confirmed: 2, inferred: 1, potential: 0, unresolved: 0 },
            top_items: ['Policy A', 'Team B'],
            affected_items: ['policy a', 'team b'],
            limitations_count: 2,
            evidence_confidence: 'LOW',
            recommendation_code: 'DEFER PENDING VALIDATION',
          },
        },
      ],
      ranking: ['alternative_1', 'current', 'alternative_2'],
      ranking_note: 'ascending',
      deltas: [
        {
          label: 'alternative_1',
          risk_score_delta: -2.25,
          new_impacts: [],
          resolved_impacts: [],
          confirmed_count_delta: -1,
          evidence_confidence_change: { current: 'MEDIUM', alternative: 'HIGH' },
          recommendation_change: {
            current: 'PROCEED WITH MITIGATION',
            alternative: 'PROCEED',
            reason: 'Recommendation changes from PROCEED WITH MITIGATION to PROCEED because evidence confidence changes from MEDIUM to HIGH.',
          },
          factor_deltas: [{
            factor_key: 'operational', factor: 'Operational risk', change: 'decreased',
            current_contribution: 5.5, alternative_contribution: 3.25, delta: -2.25,
          }],
          content_changes: [],
        },
        {
          label: 'alternative_2',
          risk_score_delta: 2.5,
          new_impacts: ['team b'],
          resolved_impacts: [],
          confirmed_count_delta: 0,
          evidence_confidence_change: { current: 'MEDIUM', alternative: 'LOW' },
          recommendation_change: {
            current: 'PROCEED WITH MITIGATION',
            alternative: 'DEFER PENDING VALIDATION',
            reason: 'Recommendation changes because the alternative introduces impacts on team b.',
          },
          factor_deltas: [{
            factor_key: 'financial', factor: 'Financial risk', change: 'not_assessable',
            current_contribution: null, alternative_contribution: null, delta: null,
          }],
          content_changes: ['Expand the rollout to Team B'],
        },
      ],
      analyses: {},
      limitations: ['Comparison uses the same deterministic risk heuristic.'],
      governance: { human_approval_required: true },
      latency_ms: { total: 5 },
    });

    const user = userEvent.setup();
    renderPage();
    await user.click(screen.getByRole('button', { name: /scenario comparison/i }));
    await user.type(screen.getByLabelText(/current scenario/i), 'Current state');
    const alternativeFields = screen.getAllByLabelText(/alternative \d/i);
    await user.type(alternativeFields[0], 'Alternative one');
    await user.type(alternativeFields[1], 'Alternative two');
    await user.click(screen.getByRole('button', { name: /compare scenarios/i }));

    expect(await screen.findByText('Scenario ranking (lowest assessed risk first)')).toBeInTheDocument();
    expect(screen.getByText('ascending')).toBeInTheDocument();
    expect(screen.getAllByText('alternative_1').length).toBeGreaterThan(0);
    expect(screen.getByText(/New downstream impacts: team b/i)).toBeInTheDocument();
    expect(screen.getByText(/Content changes: Expand the rollout to Team B/i)).toBeInTheDocument();
    expect(screen.getByText(/Recommendation changes from PROCEED WITH MITIGATION to PROCEED/i)).toBeInTheDocument();
    expect(screen.getByText(/not assessable/i)).toBeInTheDocument();
    expect(screen.getByText(/same deterministic risk heuristic/i)).toBeInTheDocument();
  });

  it('shows an unassessed comparison scenario as NOT ASSESSED without a numeric delta', async () => {
    api.compareChangeScenarios.mockResolvedValue({
      comparison_id: 'CIC-unassessed',
      scenarios: [
        {
          label: 'current',
          scenario: 'A',
          summary: {
            risk_score: 0,
            risk_score_display: null,
            risk_score_assessable: false,
            risk_level: 'NOT ASSESSED',
            risk_level_display: 'NOT ASSESSED',
            impact_count: 0,
            status_counts: { confirmed: 0, inferred: 0, potential: 0, unresolved: 0 },
            top_items: [],
            affected_items: [],
            limitations_count: 1,
            evidence_confidence: 'LOW',
            recommendation_code: 'DEFER PENDING VALIDATION',
          },
        },
        {
          label: 'alternative_1',
          scenario: 'B',
          summary: {
            risk_score: 12,
            risk_level: 'low',
            impact_count: 1,
            status_counts: { confirmed: 1, inferred: 0, potential: 0, unresolved: 0 },
            top_items: ['Policy A'],
            affected_items: ['policy a'],
            limitations_count: 1,
            evidence_confidence: 'MEDIUM',
            recommendation_code: 'PROCEED WITH MITIGATION',
          },
        },
      ],
      ranking: ['alternative_1', 'current'],
      ranking_note: 'Ordered by risk score ascending. current could not be assessed and is listed last, not as lower risk.',
      deltas: [{
        label: 'alternative_1',
        risk_score_delta: null,
        risk_score_delta_assessable: false,
        new_impacts: [],
        resolved_impacts: [],
        confirmed_count_delta: 1,
        evidence_confidence_change: { current: 'LOW', alternative: 'MEDIUM' },
        recommendation_change: null,
        factor_deltas: [],
        content_changes: [],
      }],
      analyses: {},
      limitations: [],
      governance: { human_approval_required: true },
      latency_ms: { total: 3 },
    });

    const user = userEvent.setup();
    renderPage();
    await user.click(screen.getByRole('button', { name: /scenario comparison/i }));
    await user.type(screen.getByLabelText(/current scenario/i), 'Current state');
    const alternativeFields = screen.getAllByLabelText(/alternative \d/i);
    await user.type(alternativeFields[0], 'Alternative one');
    await user.type(alternativeFields[1], 'Alternative two');
    await user.click(screen.getByRole('button', { name: /compare scenarios/i }));

    expect(await screen.findByText(/listed last, not as lower risk/i)).toBeInTheDocument();
    expect(screen.getAllByText('NOT ASSESSED').length).toBeGreaterThan(0);
    expect(screen.getByText(/Risk delta: NOT ASSESSED/)).toBeInTheDocument();
    expect(screen.queryByText(/Risk delta: 0/)).not.toBeInTheDocument();
  });

  it('sends baseline and per-scenario document versions with the comparison payload', async () => {
    api.compareChangeScenarios.mockResolvedValue({
      comparison_id: 'CIC-docs',
      scenarios: [],
      ranking: [],
      ranking_note: '',
      deltas: [],
      analyses: {},
      limitations: [],
      governance: { human_approval_required: true },
      latency_ms: { total: 1 },
    });
    const user = userEvent.setup();
    renderPage();
    await user.click(screen.getByRole('button', { name: /scenario comparison/i }));
    await user.type(screen.getByLabelText(/current scenario/i), 'Current state');
    const alternativeFields = screen.getAllByLabelText(/alternative \d/i);
    await user.type(alternativeFields[0], 'Alternative one');
    await user.type(alternativeFields[1], 'Alternative two');
    await user.type(screen.getByLabelText('Baseline document version for comparison'), 'Baseline document');
    await user.type(screen.getByLabelText('Proposed document version for scenario 1'), 'Opening state v2');
    await user.type(screen.getByLabelText('Proposed document version for scenario 2'), 'Alternative one v2');
    await user.type(screen.getByLabelText('Proposed document version for scenario 3'), 'Alternative two v2');
    await user.click(screen.getByRole('button', { name: /compare scenarios/i }));

    expect(await screen.findByText(/lowest assessed risk first/i)).toBeInTheDocument();
    expect(api.compareChangeScenarios).toHaveBeenCalledWith({
      current_scenario: 'Current state',
      alternatives: ['Alternative one', 'Alternative two'],
      current_document: 'Baseline document',
      proposed_documents: ['Opening state v2', 'Alternative one v2', 'Alternative two v2'],
    });
  });

  it('keeps a pure scenario comparison free of document fields', async () => {
    api.compareChangeScenarios.mockResolvedValue({
      comparison_id: 'CIC-pure',
      scenarios: [],
      ranking: [],
      ranking_note: '',
      deltas: [],
      analyses: {},
      limitations: [],
      governance: { human_approval_required: true },
      latency_ms: { total: 1 },
    });
    const user = userEvent.setup();
    renderPage();
    await user.click(screen.getByRole('button', { name: /scenario comparison/i }));
    await user.type(screen.getByLabelText(/current scenario/i), 'Current state');
    const alternativeFields = screen.getAllByLabelText(/alternative \d/i);
    await user.type(alternativeFields[0], 'Alternative one');
    await user.type(alternativeFields[1], 'Alternative two');
    await user.click(screen.getByRole('button', { name: /compare scenarios/i }));

    await screen.findByText(/lowest assessed risk first/i);
    expect(api.compareChangeScenarios).toHaveBeenCalledWith({
      current_scenario: 'Current state',
      alternatives: ['Alternative one', 'Alternative two'],
    });
  });

  it('shows only the top three prioritized actions and discloses the remainder', async () => {
    const manyActions = structuredClone(analysisResponse);
    manyActions.action_checklist = [
      ...manyActions.action_checklist,
      ...Array.from({ length: 4 }, (_, index) => ({
        id: `ACT-00${index + 4}`,
        action: `Confirm mitigation owner for workstream ${index + 1}`,
        rationale: 'Confirmed impact',
        owner: 'Owner not identified',
        owner_evidence: null,
        evidence_required: 'A named owner and mitigation plan.',
        impact_ids: ['IMP-001'],
        kind: 'confirmed_impact',
        status: 'proposed',
      })),
    ];
    api.analyzeChangeImpact.mockResolvedValue(manyActions);
    const user = userEvent.setup();
    renderPage();
    await user.type(screen.getByPlaceholderText(/retire the legacy reporting integration/i), 'We replace the Atlas API integration.');
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    expect(await screen.findByRole('heading', { name: 'Recommended Actions' })).toBeInTheDocument();
    manyActions.action_checklist.slice(0, 3).forEach((action) => {
      expect(screen.getByText(action.action)).toBeInTheDocument();
    });
    expect(screen.queryByText('Confirm mitigation owner for workstream 1')).not.toBeInTheDocument();
    expect(screen.getByText(/Showing the first 3 of 7 prioritized actions/)).toBeInTheDocument();
  });

  it('renders export actions on the analysis result', async () => {
    api.analyzeChangeImpact.mockResolvedValue(analysisResponse);
    const user = userEvent.setup();
    renderPage();

    await user.type(
      screen.getByPlaceholderText(/retire the legacy reporting integration/i),
      'We replace the Atlas API integration.'
    );
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    expect(await screen.findByRole('heading', { name: 'Risk Summary' })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /export json/i })).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /export markdown/i })).toBeInTheDocument();
  });

  it('exports a concise Markdown summary and the complete JSON', async () => {
    api.analyzeChangeImpact.mockResolvedValue(analysisResponse);
    const user = userEvent.setup();
    const blobs = [];
    const hrefs = [];
    const originalCreate = URL.createObjectURL;
    const originalRevoke = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn((blob) => {
      blobs.push(blob);
      return 'blob:mock';
    });
    URL.revokeObjectURL = vi.fn();
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function capture() {
      hrefs.push(this.href);
    });

    try {
      renderPage();
      await user.type(
        screen.getByPlaceholderText(/retire the legacy reporting integration/i),
        'We replace the Atlas API integration.'
      );
      await user.click(screen.getByRole('button', { name: /analyze impact/i }));
      await screen.findByRole('heading', { name: 'Risk Summary' });

      await user.click(screen.getByRole('button', { name: /export markdown/i }));
      expect(blobs).toHaveLength(1);
      const markdown = await blobs[0].text();
      expect(markdown).toContain('# Change Impact & Risk Analysis');
      expect(markdown).toContain('**Decision:** PROCEED WITH MITIGATION');
      expect(markdown).toContain('## Summary');
      expect(markdown).not.toContain('## Summary in Plain Language');
      expect(markdown).toContain('The retrieved evidence confirms that the change reaches Atlas API.');
      expect(markdown).toContain('## Risk Summary');
      expect(markdown).toContain('- **Overall risk score:** 72 / 100');
      expect(markdown).toContain('- **Risk level:** HIGH');
      expect(markdown).toContain('- **Evidence confidence:** LOW');
      expect(markdown).toContain('### Top contributing risk factors');
      expect(markdown).toContain('1. **Operational risk** — contribution 72 / 100');
      expect(markdown).toContain('### Validate before approval');
      expect(markdown).toContain('Financial risk is NOT ASSESSED');
      expect(markdown).toContain('Beacon must be validated before approval.');
      expect(markdown).toContain('## Dependency Graph Summary');
      expect(markdown).toContain('- **Total nodes:** 2');
      expect(markdown).toContain('- **Total edges:** 1');
      expect(markdown).toContain('- **Verified relationships:** 1');
      expect(markdown).toContain('- **Inferred relationships:** 0');
      expect(markdown).toContain('### How the graph is structured');
      expect(markdown).toContain('The graph starts at the proposed change and maps 1 business entity across 1 documented relationship.');
      expect(markdown).toContain('### Key affected entities');
      expect(markdown).toContain('- Atlas API — Integration — Verified (high confidence)');
      expect(markdown).toContain('## Recommended Actions');
      expect(markdown).toContain('Owner: Not established by evidence — validate before approval.');
      expect(markdown).not.toContain('## Audit Details');
      expect(markdown).not.toContain('## Impact Analysis');
      expect(markdown).not.toContain('## Final Executive Summary');
      expect(markdown).not.toContain('## Key Risks and Missing Information');

      await user.click(screen.getByRole('button', { name: /export json/i }));
      const jsonHref = hrefs.find((href) => href.startsWith('data:text/json'));
      expect(jsonHref).toBeTruthy();
      const exported = JSON.parse(decodeURIComponent(jsonHref.split(',')[1]));
      expect(exported.decision_assessment.recommendation_code).toBe('PROCEED WITH MITIGATION');
      expect(exported.risk_assessment.evidence_confidence).toBe('LOW');
      expect(exported.impact_table).toHaveLength(1);
      const financial = exported.risk_assessment.risk_factors.find((factor) => factor.name === 'Financial risk');
      expect(financial.contribution).toBeNull();
      expect(financial.assessment_status).toBe('NOT ASSESSED');
    } finally {
      clickSpy.mockRestore();
      URL.createObjectURL = originalCreate;
      URL.revokeObjectURL = originalRevoke;
    }
  });

  it('does not render lengthy impact descriptions or the executive summary', async () => {
    const response = businessResponse();
    api.analyzeChangeImpact.mockResolvedValue(response);
    const user = userEvent.setup();
    renderPage();
    await user.type(
      screen.getByPlaceholderText(/retire the legacy reporting integration/i),
      response.scenario
    );
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    expect(await screen.findByRole('heading', { name: 'Risk Summary' })).toBeInTheDocument();
    expect(screen.queryByText('What is known')).not.toBeInTheDocument();
    expect(screen.queryByText('What this means')).not.toBeInTheDocument();
    expect(screen.queryByText('Business consequence')).not.toBeInTheDocument();
    expect(screen.queryByText('What is missing')).not.toBeInTheDocument();
    expect(screen.queryByText(response.impact_table[0].what_is_known)).not.toBeInTheDocument();
    expect(screen.queryByText(response.impact_table[0].what_this_means)).not.toBeInTheDocument();
    expect(screen.queryByText(response.impact_table[0].business_consequence)).not.toBeInTheDocument();
    expect(screen.queryByText(response.direct_answer.explanation[0])).not.toBeInTheDocument();
    expect(screen.queryByText(response.direct_answer.explanation[1])).not.toBeInTheDocument();
    expect(screen.queryByText('Final Executive Summary')).not.toBeInTheDocument();
    expect(screen.queryByText(response.executive_summary.overall_assessment)).not.toBeInTheDocument();
    expect(screen.queryByText(response.executive_summary.main_reason)).not.toBeInTheDocument();
    expect(screen.queryByText(response.executive_summary.management_conclusion)).not.toBeInTheDocument();
    expect(screen.getAllByText(/project_atlas\.md/).length).toBeGreaterThan(0);
  });

  it('surfaces vendor notice and dependency gaps as validation requirements', async () => {
    const response = vendorResponse();
    api.analyzeChangeImpact.mockResolvedValue(response);
    const user = userEvent.setup();
    const blobs = [];
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});
    const originalCreate = URL.createObjectURL;
    const originalRevoke = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn((blob) => {
      blobs.push(blob);
      return 'blob:mock';
    });
    URL.revokeObjectURL = vi.fn();

    try {
      renderPage();
      await user.type(
        screen.getByPlaceholderText(/retire the legacy reporting integration/i),
        response.scenario
      );
      await user.click(screen.getByRole('button', { name: /analyze impact/i }));
      await screen.findByRole('heading', { name: 'Risk Summary' });

      expect(screen.getByText(/The contractual notice period is NOT VERIFIED in the retrieved evidence\./)).toBeInTheDocument();
      expect(screen.getByText(/Project dependencies are documented, but active consumption is not proven\./)).toBeInTheDocument();
      expect(screen.queryByText('Vendor termination context')).not.toBeInTheDocument();
      expect(screen.queryByText(response.risk_assessment.vendor_context.confirmed_service_scope)).not.toBeInTheDocument();
      expect(screen.queryByText(response.risk_assessment.score_display_note)).not.toBeInTheDocument();

      await user.click(screen.getByRole('button', { name: /export markdown/i }));
      const markdown = await blobs[0].text();
      expect(markdown).toContain('- **Overall risk score:** 21 / 100');
      expect(markdown).toContain('- **Risk level:** MODERATE');
      expect(markdown).toContain('- The contractual notice period is NOT VERIFIED in the retrieved evidence.');
      expect(markdown).toContain('- Project dependencies are documented, but active consumption is not proven.');
      expect(markdown).not.toContain('## Vendor Termination Context');
    } finally {
      clickSpy.mockRestore();
      URL.createObjectURL = originalCreate;
      URL.revokeObjectURL = originalRevoke;
    }
  });

  it('shows NOT ASSESSED instead of a numeric score when no factor was assessed', async () => {
    const response = structuredClone(analysisResponse);
    response.risk_assessment = {
      ...response.risk_assessment,
      score: 0,
      level: 'LOW',
      display_score: null,
      display_level: 'NOT ASSESSED',
      score_assessable: false,
      not_assessable: true,
      unassessed_critical_factors: ['Financial risk'],
      risk_factors: [{
        factor_key: 'financial', name: 'Financial risk', applicable: true,
        assessment_status: 'NOT ASSESSED', evidence_support: 'unverified',
        severity: null, likelihood: null, contribution: null, normalized_weight: 0.4,
        explanation: 'No contract or cost evidence was retrieved.',
        missing_information: ['No financial exposure amount or basis was found.'],
        citations: [],
      }],
    };
    api.analyzeChangeImpact.mockResolvedValue(response);
    const user = userEvent.setup();
    renderPage();
    await user.type(
      screen.getByPlaceholderText(/retire the legacy reporting integration/i),
      response.scenario
    );
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    expect(await screen.findByText(/No applicable risk factor could be assessed/i)).toBeInTheDocument();
    expect(screen.getAllByText('NOT ASSESSED').length).toBeGreaterThan(0);
    expect(screen.queryByText((_, element) => element?.tagName === 'DD' && element.textContent.trim().startsWith('72'))).not.toBeInTheDocument();
    expect(screen.queryByText('HIGH')).not.toBeInTheDocument();
  });

  it('displays a consistent MODERATE band and score of 21', async () => {
    const response = structuredClone(analysisResponse);
    response.risk_assessment = {
      ...response.risk_assessment,
      score: 21,
      level: 'MODERATE',
      display_score: 21,
      display_level: 'MODERATE',
      score_assessable: true,
      not_assessable: false,
      unassessed_critical_factors: [],
    };
    api.analyzeChangeImpact.mockResolvedValue(response);
    const user = userEvent.setup();
    renderPage();
    await user.type(
      screen.getByPlaceholderText(/retire the legacy reporting integration/i),
      response.scenario
    );
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    expect(await screen.findByRole('heading', { name: 'Risk Summary' })).toBeInTheDocument();
    expect(screen.getAllByText('MODERATE').length).toBeGreaterThanOrEqual(2);
    expect(screen.getByText((_, element) => (
      element?.tagName === 'DD' && element.textContent.trim().startsWith('21')
    ))).toBeInTheDocument();
    expect(screen.queryByText('HIGH')).not.toBeInTheDocument();
  });

  it('labels a partial assessment and lists validation requirements', async () => {
    const response = structuredClone(analysisResponse);
    response.risk_assessment = {
      ...response.risk_assessment,
      score: 9,
      level: 'LOW',
      display_score: 9,
      display_level: 'LOW',
      score_assessable: true,
      not_assessable: false,
      assessment_completeness: 'partial',
      partial_assessment: true,
      score_label: 'Heuristic Risk Score (partial assessment)',
      weight_coverage: 0.4,
      unassessed_critical_factors: ['Project delivery impact'],
    };
    response.key_risks = [
      {
        category: 'missing',
        item: "The target employee's identity is unknown",
        reason: 'No retrieved record matches the scenario to a named employee or employee ID.',
        status: 'unresolved',
        citation: null,
        evidence_required: 'An approved reassignment request naming the person.',
      },
    ];
    response.diagnostics = {
      service: 'backend.services.change_impact_service',
      contract_version: 'cia-business-report-v3',
      risk_engine: 'score_risk.evaluate_risk_factors',
      risk_model_version: 'cia-risk-factors-v2',
      risk_assessment_status: 'assessed',
      risk_assessment_completeness: 'partial',
      assessed_factor_count: 2,
      applicable_factor_count: 5,
      business_impact_count: 1,
      evidence_source_count: 2,
      entity_extraction_source: 'heuristic',
      executive_summary_present: true,
    };
    api.analyzeChangeImpact.mockResolvedValue(response);
    const user = userEvent.setup();
    renderPage();
    await user.type(
      screen.getByPlaceholderText(/retire the legacy reporting integration/i),
      response.scenario
    );
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    expect(await screen.findByRole('heading', { name: /Risk Summary/ })).toBeInTheDocument();
    expect(screen.getAllByText('PARTIAL').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/PARTIAL assessment: the score reflects 40%/)).toBeInTheDocument();
    const riskSummary = screen.getByTestId('cia-risk-summary');
    expect(within(riskSummary).getByText('Applicable weight assessed')).toBeInTheDocument();
    expect(within(riskSummary).getByText('40%')).toBeInTheDocument();
    expect(within(riskSummary).getByTestId('cia-missing-critical-factors')).toHaveTextContent('Project delivery impact');
    const finalSummary = screen.getByTestId('cia-final-summary');
    expect(finalSummary).toHaveTextContent('covers 40% of applicable weight');
    expect(finalSummary).toHaveTextContent('not a probability of failure');
    expect(screen.getByText(/Project delivery impact is NOT ASSESSED/)).toBeInTheDocument();
    expect(screen.getByText(/The target employee's identity is unknown must be validated before approval/)).toBeInTheDocument();
    expect(screen.getByText(/An approved reassignment request naming the person/)).toBeInTheDocument();
    expect(screen.queryByText('score_risk.evaluate_risk_factors')).not.toBeInTheDocument();
    expect(screen.queryByText('cia-business-report-v3')).not.toBeInTheDocument();
  });

  it('never renders evidence sources or filenames as affected entities', async () => {
    const response = structuredClone(analysisResponse);
    response.impact_table = [
      { ...response.impact_table[0], item_kind: 'business_entity' },
      {
        id: 'IMP-002',
        affected_item: 'Project Portfolio.pptx',
        item_kind: 'evidence_source',
        source_type: 'project',
        reason: 'supporting evidence retrieved for this change',
        evidence: 'Four active projects.',
        source_citation: null,
        impact_type: 'project',
        status: 'confirmed',
        confidence: 'high',
        unresolved_assumptions: [],
      },
      {
        id: 'IMP-003',
        affected_item: 'Sprint_Meeting_Minutes.md',
        reason: 'legacy filename row without item_kind',
        evidence: 'Minutes.',
        source_citation: null,
        impact_type: 'document',
        status: 'unresolved',
        confidence: 'low',
        unresolved_assumptions: [],
      },
    ];
    api.analyzeChangeImpact.mockResolvedValue(response);
    const user = userEvent.setup();
    renderPage();
    await user.type(
      screen.getByPlaceholderText(/retire the legacy reporting integration/i),
      response.scenario
    );
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    const section = await screen.findByRole('region', { name: 'Dependency Graph Summary' });
    expect(within(section).getByText('Atlas API')).toBeInTheDocument();
    expect(within(section).queryByText(/Project Portfolio\.pptx/)).not.toBeInTheDocument();
    expect(within(section).queryByText(/Sprint_Meeting_Minutes\.md/)).not.toBeInTheDocument();
    expect(screen.queryByRole('region', { name: 'Impact Analysis' })).not.toBeInTheDocument();
  });

  it('exports partial labelling and validation requirements in Markdown', async () => {
    const response = structuredClone(analysisResponse);
    response.risk_assessment = {
      ...response.risk_assessment,
      display_score: 22,
      display_level: 'MODERATE',
      score_assessable: true,
      assessment_completeness: 'partial',
      partial_assessment: true,
      score_label: 'Heuristic Risk Score (partial assessment)',
      weight_coverage: 0.4,
      unassessed_critical_factors: ['Project delivery impact'],
    };
    response.key_risks = [{
      category: 'missing',
      item: 'The target employee\'s identity is unknown',
      reason: 'No retrieved record matches the scenario to a named employee.',
      status: 'unresolved',
      citation: null,
      evidence_required: 'An approved reassignment request.',
    }];
    response.diagnostics = {
      service: 'backend.services.change_impact_service',
      contract_version: 'cia-business-report-v3',
      risk_engine: 'score_risk.evaluate_risk_factors',
      risk_model_version: 'cia-risk-factors-v2',
    };
    response.evidence_sources = [{
      affected_item: 'project_atlas.md',
      item_kind: 'evidence_source',
      reason: 'supporting evidence retrieved for this change',
      citation: { documentName: 'project_atlas.md' },
    }];
    api.analyzeChangeImpact.mockResolvedValue(response);
    const user = userEvent.setup();
    const blobs = [];
    const originalCreate = URL.createObjectURL;
    const originalRevoke = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn((blob) => {
      blobs.push(blob);
      return 'blob:mock';
    });
    URL.revokeObjectURL = vi.fn();
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {});

    try {
      renderPage();
      await user.type(
        screen.getByPlaceholderText(/retire the legacy reporting integration/i),
        response.scenario
      );
      await user.click(screen.getByRole('button', { name: /analyze impact/i }));
      await screen.findByRole('heading', { name: /Risk Summary/ });

      await user.click(screen.getByRole('button', { name: /export markdown/i }));
      const markdown = await blobs[0].text();
      expect(markdown).toContain('- **Overall risk score:** 22 / 100 (PARTIAL assessment)');
      expect(markdown).toContain('- **Weight coverage:** 40%');
      expect(markdown).toContain('### Validate before approval');
      expect(markdown).toContain("The target employee's identity is unknown must be validated before approval.");
      expect(markdown).toContain('Obtain: An approved reassignment request.');
      expect(markdown).not.toContain('### Execution diagnostics');
      expect(markdown).not.toContain('### Supporting evidence sources');
    } finally {
      clickSpy.mockRestore();
      URL.createObjectURL = originalCreate;
      URL.revokeObjectURL = originalRevoke;
    }
  });

  it('renders the annual leave dependency summary without the interactive graph', async () => {
    api.analyzeChangeImpact.mockResolvedValue(leaveResponse());
    const user = userEvent.setup();
    renderPage();

    await user.type(screen.getByPlaceholderText(/retire the legacy reporting integration/i), LEAVE_SCENARIO);
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    const section = await screen.findByRole('region', { name: 'Dependency Graph Summary' });
    const valueFor = (label) => within(section).getByText(label).parentElement.querySelector('dd').textContent;
    expect(valueFor('Total nodes')).toBe('7');
    expect(valueFor('Total edges')).toBe('5');
    expect(valueFor('Verified relationships')).toBe('1');
    expect(valueFor('Inferred relationships')).toBe('2');
    expect(within(section).getByTestId('cia-graph-status-breakdown')).toHaveTextContent(
      '1 possible relationship needs validation.'
    );
    expect(within(section).getByText('Leave balance calculator')).toBeInTheDocument();
    expect(within(section).getByText('Employee leave communications')).toBeInTheDocument();
    expect(screen.queryByRole('button', { name: 'Collapse Policies & documents' })).not.toBeInTheDocument();
    expect(screen.queryByLabelText('Search graph nodes')).not.toBeInTheDocument();
    expect(screen.queryByTestId('cia-evidence-inspector')).not.toBeInTheDocument();
  });

  it('selects the top three risk factors by contribution', async () => {
    const response = structuredClone(analysisResponse);
    response.risk_assessment = {
      ...response.risk_assessment,
      risk_factors: [
        { name: 'Factor ten', contribution: 10 },
        { name: 'Factor fifty', contribution: 50 },
        { name: 'Factor thirty', contribution: 30 },
        { name: 'Factor five', contribution: 5 },
        { name: 'Factor twenty', contribution: 20 },
      ].map((factor, index) => ({
        factor_key: `factor-${index}`,
        applicable: true,
        assessment_status: 'assessed',
        evidence_support: 'verified',
        severity: 3,
        likelihood: 3,
        normalized_weight: 0.2,
        explanation: `${factor.name} explanation`,
        missing_information: [],
        citations: [],
        ...factor,
      })),
    };
    api.analyzeChangeImpact.mockResolvedValue(response);
    const user = userEvent.setup();
    renderPage();
    await user.type(
      screen.getByPlaceholderText(/retire the legacy reporting integration/i),
      response.scenario
    );
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    const summary = await screen.findByTestId('cia-risk-summary');
    const factorItems = within(summary).getAllByRole('list')[0].querySelectorAll('li');
    expect(factorItems).toHaveLength(3);
    expect(factorItems[0]).toHaveTextContent('Factor fifty');
    expect(factorItems[1]).toHaveTextContent('Factor thirty');
    expect(factorItems[2]).toHaveTextContent('Factor twenty');
    expect(within(summary).queryByText('Factor ten')).not.toBeInTheDocument();
    expect(within(summary).queryByText('Factor five')).not.toBeInTheDocument();
  });

  it('keeps NOT ASSESSED risk factors out of the score and states they are not zero risk', async () => {
    api.analyzeChangeImpact.mockResolvedValue(leaveResponse());
    const user = userEvent.setup();
    renderPage();

    await user.type(screen.getByPlaceholderText(/retire the legacy reporting integration/i), LEAVE_SCENARIO);
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    const summary = await screen.findByTestId('cia-risk-summary');
    expect(within(summary).getByText(/Financial risk is NOT ASSESSED/)).toBeInTheDocument();
    expect(within(summary).getByText(/Project delivery impact is NOT ASSESSED/)).toBeInTheDocument();
    expect(within(summary).getAllByText(/not zero risk/)).toHaveLength(2);
    expect(within(summary).getAllByText(/is excluded from the score and is not zero risk/)).toHaveLength(2);
    expect(within(summary).getByText((_, element) => (
      element?.tagName === 'DD' && element.textContent.trim().startsWith('42')
    ))).toBeInTheDocument();
    expect(within(summary).getByText('Operational risk')).toBeInTheDocument();
  });

  it('shows an action owner only when evidence names one', async () => {
    const response = structuredClone(analysisResponse);
    response.action_checklist[0] = {
      ...response.action_checklist[0],
      owner: 'Human Resources',
      owner_evidence: 'Document owner field in leave__policy.pdf (Page 1)',
    };
    api.analyzeChangeImpact.mockResolvedValue(response);
    const user = userEvent.setup();
    renderPage();
    await user.type(screen.getByPlaceholderText(/retire the legacy reporting integration/i), response.scenario);
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    expect(await screen.findByRole('heading', { name: 'Recommended Actions' })).toBeInTheDocument();
    expect(screen.getByText(/Human Resources/)).toBeInTheDocument();
    expect(screen.getByText(/evidence: Document owner field in leave__policy\.pdf \(Page 1\)/)).toBeInTheDocument();
    expect(screen.getAllByText(/Not established by evidence — validate before approval\./)).toHaveLength(2);
  });

  it('pre-fills scenario input from URL search params', () => {
    renderPage(['/impact?scenario=Transfer%20employee%20to%20Platform%20Engineering']);
    expect(
      screen.getByPlaceholderText(/retire the legacy reporting integration/i)
    ).toHaveValue('Transfer employee to Platform Engineering');
  });

  it('renders document version upload inputs', () => {
    renderPage();
    expect(screen.getByLabelText(/upload current version file/i)).toBeInTheDocument();
    expect(screen.getByLabelText(/upload proposed version file/i)).toBeInTheDocument();
  });

  it('renders a dynamic final impact summary after the recommended actions', async () => {
    api.analyzeChangeImpact.mockResolvedValue(analysisResponse);
    const user = userEvent.setup();
    renderPage();
    await user.type(
      screen.getByPlaceholderText(/retire the legacy reporting integration/i),
      analysisResponse.scenario
    );
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    const summary = await screen.findByTestId('cia-final-summary');
    expect(within(summary).getByRole('heading', { name: 'Final Impact Summary' })).toBeInTheDocument();
    expect(within(summary).getByText(analysisResponse.scenario)).toBeInTheDocument();
    expect(within(summary).getByText('Atlas API')).toBeInTheDocument();
    expect(within(summary).getByText('72/100')).toBeInTheDocument();
    expect(within(summary).getByText(/Financial risk has not been assessed/)).toBeInTheDocument();
    expect(within(summary).getByText(/Review and align 'Atlas API' with the proposed change/)).toBeInTheDocument();

    const decision = within(summary).getByTestId('cia-final-decision');
    expect(decision).toHaveTextContent('PROCEED WITH MITIGATION');
    expect(decision).toHaveTextContent('Proceed with mitigation');
    expect(decision).toHaveTextContent(/The change is sufficiently understood/);

    const workflow = within(summary).getByTestId('cia-impact-workflow');
    const steps = within(workflow).getAllByRole('listitem');
    expect(steps).toHaveLength(6);
    expect(steps[0]).toHaveTextContent('Proposed Change');
    expect(steps[1]).toHaveTextContent('Enterprise Evidence Retrieval');
    expect(steps[2]).toHaveTextContent('Impact & Dependency Analysis');
    expect(steps[3]).toHaveTextContent('Risk Assessment + Evidence Validation');
    expect(steps[4]).toHaveTextContent('Prioritized Recommendations');
    expect(steps[5]).toHaveTextContent('Human Decision & Approval');
    expect(steps[5]).toHaveTextContent('PROCEED WITH MITIGATION');

    const actionsSection = screen.getByRole('heading', { name: 'Recommended Actions' }).closest('section');
    expect(actionsSection.compareDocumentPosition(summary) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
  });

  it('renders each priority action with its priority label on a separate line', async () => {
    api.analyzeChangeImpact.mockResolvedValue(analysisResponse);
    const user = userEvent.setup();
    renderPage();
    await user.type(
      screen.getByPlaceholderText(/retire the legacy reporting integration/i),
      analysisResponse.scenario
    );
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    const summary = await screen.findByTestId('cia-final-summary');
    const block = within(summary).getByText('6. Priority Actions').closest('div');
    const items = within(block).getAllByRole('listitem');

    expect(items.length).toBeGreaterThan(0);
    items.forEach((item) => {
      const spans = item.querySelectorAll('span');
      expect(spans).toHaveLength(2);
      // The action text and the priority label are separate block lines, so
      // "Priority 1" can never run into the action description.
      expect(spans[0]).toHaveClass('block');
      expect(spans[1]).toHaveClass('block');
      expect(spans[0].textContent).not.toContain('Priority');
      expect(spans[1].textContent).toMatch(/^Priority \d+|^Priority not stated in result$/);
    });
  });

  it('never renders an unsupported owner as a selected owner', async () => {
    api.analyzeChangeImpact.mockResolvedValue(analysisResponse);
    const user = userEvent.setup();
    renderPage();
    await user.type(
      screen.getByPlaceholderText(/retire the legacy reporting integration/i),
      analysisResponse.scenario
    );
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    const section = (await screen.findByRole('heading', { name: 'Recommended Actions' })).closest('section');
    expect(within(section).queryByText(/Unassigned/)).not.toBeInTheDocument();
    expect(within(section).queryByText(/Owner not identified/)).not.toBeInTheDocument();
    expect(
      within(section).getAllByText(/Not established by evidence — validate before approval\./)
    ).toHaveLength(3);
  });

  it('summarizes partial evidence, unresolved dependencies, conflicts, and gaps from the result', async () => {
    const response = structuredClone(analysisResponse);
    response.scenario = 'We retire the Orion billing service.';
    response.impact_table[0] = { ...response.impact_table[0], status: 'inferred' };
    response.business_impacts[0] = { ...response.business_impacts[0], status: 'inferred' };
    response.evidence = {
      ...response.evidence,
      conflicts: [{ topic: 'Notice period', sources: ['contract.pdf', 'email.md'] }],
    };
    response.missing_information = ['The final cutover date is not documented.'];
    response.risk_assessment = {
      ...response.risk_assessment,
      display_score: 44,
      display_level: 'HIGH',
      assessment_completeness: 'partial',
      partial_assessment: true,
      weight_coverage: 0.5,
      unassessed_critical_factors: ['Vendor contract risk'],
    };
    api.analyzeChangeImpact.mockResolvedValue(response);
    const user = userEvent.setup();
    renderPage();
    await user.type(
      screen.getByPlaceholderText(/retire the legacy reporting integration/i),
      response.scenario
    );
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    const summary = await screen.findByTestId('cia-final-summary');
    expect(within(summary).getByText('We retire the Orion billing service.')).toBeInTheDocument();
    expect(within(summary).queryByText(/annual leave entitlement/i)).not.toBeInTheDocument();
    expect(within(summary).getAllByText('PARTIAL').length).toBeGreaterThanOrEqual(1);
    expect(within(summary).getByText('Likely')).toBeInTheDocument();
    expect(within(summary).getByText('1 of 1 still need validation.')).toBeInTheDocument();
    expect(within(summary).getByText(/covers 50% of applicable weight/)).toBeInTheDocument();
    expect(within(summary).getByText(/Vendor contract risk has not been assessed/)).toBeInTheDocument();
    expect(within(summary).getByText(/Notice period — contract\.pdf vs email\.md/)).toBeInTheDocument();
    expect(within(summary).getByText(/The final cutover date is not documented\./)).toBeInTheDocument();
    expect(within(summary).getAllByText(/excluded from the score, not treated as low risk/)).toHaveLength(2);
  });

  it('shows an insufficient-evidence decision without inventing a numeric score', async () => {
    const response = structuredClone(analysisResponse);
    response.scenario = 'Move the Orion data platform to on-premise hosting.';
    response.risk_assessment = {
      ...response.risk_assessment,
      score: null,
      display_score: null,
      level: 'NOT ASSESSED',
      display_level: 'NOT ASSESSED',
      score_assessable: false,
      not_assessable: true,
      risk_factors: [],
    };
    response.decision_assessment = {
      ...response.decision_assessment,
      recommendation_code: 'INSUFFICIENT EVIDENCE',
      recommendation: 'INSUFFICIENT EVIDENCE. No retrieved evidence establishes the impact.',
    };
    api.analyzeChangeImpact.mockResolvedValue(response);
    const user = userEvent.setup();
    renderPage();
    await user.type(
      screen.getByPlaceholderText(/retire the legacy reporting integration/i),
      response.scenario
    );
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    const summary = await screen.findByTestId('cia-final-summary');
    expect(within(summary).getByText('No evidence-supported score could be calculated.')).toBeInTheDocument();
    expect(within(summary).getByText('No risk factor could be assessed.')).toBeInTheDocument();
    expect(within(summary).queryByText(/\/100/)).not.toBeInTheDocument();
    const decision = within(summary).getByTestId('cia-final-decision');
    expect(decision).toHaveTextContent('INSUFFICIENT EVIDENCE');
    expect(decision).toHaveTextContent('No retrieved evidence establishes the impact.');
  });

  it('renders readable conflict evidence and disjoint evidence counts from the result', async () => {
    const response = conflictedLeaveResponse();
    api.analyzeChangeImpact.mockResolvedValue(response);
    const user = userEvent.setup();
    renderPage();
    await user.type(screen.getByPlaceholderText(/retire the legacy reporting integration/i), LEAVE_SCENARIO);
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    const proposed = await screen.findByTestId('cia-proposed-change');
    expect(within(proposed).getByTestId('cia-proposed-change-text')).toHaveTextContent(LEAVE_SCENARIO);

    const conflictCard = within(proposed).getByTestId('cia-conflicting-evidence');
    expect(conflictCard).toHaveTextContent('This document states different values in separate sections');
    expect(conflictCard).toHaveTextContent('24 days (HR_leave_policy.pdf, Page 4, section Leave requests)');
    expect(conflictCard).toHaveTextContent('30 days (HR_leave_policy.pdf, Page 7, section Leave Entitlement)');

    const baseline = within(proposed).getByTestId('cia-baseline-status');
    expect(baseline).toHaveTextContent('Assumption-based — unverified');
    expect(baseline).toHaveTextContent('The change applies to all employees.');
    expect(baseline).toHaveTextContent('The current entitlement is 24 days.');

    const gaps = screen.getByTestId('cia-evidence-gaps');
    expect(within(gaps).getByTestId('cia-count-missing')).toHaveTextContent('1');
    expect(within(gaps).getByTestId('cia-count-conflicting')).toHaveTextContent('1');
    expect(within(gaps).getByTestId('cia-count-assumptions')).toHaveTextContent('2');
    expect(within(gaps).getByTestId('cia-count-inferred')).toHaveTextContent('2');
    expect(within(gaps).getByTestId('cia-count-unresolved')).toHaveTextContent('2');
    expect(within(gaps).getByText(/The effective date is not documented\./)).toBeInTheDocument();
    expect(within(gaps).getByText(/The current entitlement is 24 days\./)).toBeInTheDocument();

    // The detector's machine keyword topic belongs only in the JSON export.
    expect(screen.queryByText(new RegExp(MACHINE_CONFLICT_TOPIC, 'i'))).not.toBeInTheDocument();
  });

  it('separates verified, inferred and unresolved business areas in the final summary', async () => {
    api.analyzeChangeImpact.mockResolvedValue(leaveResponse());
    const user = userEvent.setup();
    renderPage();
    await user.type(screen.getByPlaceholderText(/retire the legacy reporting integration/i), LEAVE_SCENARIO);
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    const summary = await screen.findByTestId('cia-final-summary');
    expect(within(summary).getByText('Annual leave entitlement policy')).toBeInTheDocument();
    expect(within(summary).getAllByText('Likely')).toHaveLength(2);
    expect(within(summary).getAllByText('Possible')).toHaveLength(1);
    expect(within(summary).getAllByText('Needs validation')).toHaveLength(1);
    expect(within(summary).getByText('4 of 5 still need validation.')).toBeInTheDocument();
    expect(within(summary).getByText('2 inferred, 2 unresolved.')).toBeInTheDocument();
  });

  it('shows zero evidence counts and explicit empty messages when nothing is reported', async () => {
    const response = structuredClone(analysisResponse);
    response.evidence = { ...response.evidence, conflicts: [] };
    response.risk_assessment.risk_factors = response.risk_assessment.risk_factors
      .filter((factor) => factor.assessment_status === 'assessed');
    delete response.risk_assessment.unassessed_critical_factors;
    api.analyzeChangeImpact.mockResolvedValue(response);
    const user = userEvent.setup();
    renderPage();
    await user.type(screen.getByPlaceholderText(/retire the legacy reporting integration/i), response.scenario);
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    const gaps = await screen.findByTestId('cia-evidence-gaps');
    ['missing', 'conflicting', 'assumptions', 'inferred', 'unresolved'].forEach((key) => {
      expect(within(gaps).getByTestId(`cia-count-${key}`)).toHaveTextContent('0');
    });
    expect(within(gaps).getAllByText('None reported.')).toHaveLength(5);

    const summary = screen.getByTestId('cia-final-summary');
    expect(within(summary).getByText('Atlas API')).toBeInTheDocument();
    expect(within(summary).getByText('0 of 1 still need validation.')).toBeInTheDocument();
  });

  it('exports readable conflicts and categories while preserving raw JSON records', async () => {
    const response = conflictedLeaveResponse();
    api.analyzeChangeImpact.mockResolvedValue(response);
    const user = userEvent.setup();
    const blobs = [];
    const hrefs = [];
    const originalCreate = URL.createObjectURL;
    const originalRevoke = URL.revokeObjectURL;
    URL.createObjectURL = vi.fn((blob) => {
      blobs.push(blob);
      return 'blob:mock';
    });
    URL.revokeObjectURL = vi.fn();
    const clickSpy = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(function capture() {
      hrefs.push(this.href);
    });

    try {
      renderPage();
      await user.type(screen.getByPlaceholderText(/retire the legacy reporting integration/i), LEAVE_SCENARIO);
      await user.click(screen.getByRole('button', { name: /analyze impact/i }));
      await screen.findByTestId('cia-final-summary');

      await user.click(screen.getByRole('button', { name: /export markdown/i }));
      const markdown = await blobs[0].text();
      expect(markdown).toContain('## Proposed Change');
      expect(markdown).toContain(LEAVE_SCENARIO);
      expect(markdown).toContain('## Verified Business Impacts');
      expect(markdown).toContain('- Annual leave entitlement policy — Verified');
      expect(markdown).toContain('## Potential Impacts Requiring Validation');
      expect(markdown).toContain('- Leave request and approval workflow — Likely');
      expect(markdown).toContain('## Evidence Gaps and Conflicts');
      expect(markdown).toContain('- **Missing evidence:** 1');
      expect(markdown).toContain('- **Conflicting evidence:** 1');
      expect(markdown).toContain('- **Assumptions requiring validation:** 2');
      expect(markdown).toContain('- **Inferred relationships:** 2');
      expect(markdown).toContain('- **Unresolved relationships:** 2');
      expect(markdown).toContain('This document states different values in separate sections');
      expect(markdown).toContain('## Final Decision');
      expect(markdown).toContain('- **Decision:** PROCEED WITH MITIGATION — Proceed with mitigation');
      expect(markdown).not.toContain(MACHINE_CONFLICT_TOPIC);

      await user.click(screen.getByRole('button', { name: /export json/i }));
      const jsonHref = hrefs.find((href) => href.startsWith('data:text/json'));
      const exported = JSON.parse(decodeURIComponent(jsonHref.split(',')[1]));
      expect(exported.evidence.conflicts[0].topic).toBe(MACHINE_CONFLICT_TOPIC);
      expect(exported.evidence.conflicts[0].description).toContain('different values in separate sections');
      expect(exported.evidence.conflicts[0].statements).toHaveLength(3);
      expect(exported.evidence.conflicts[0].conflicting_values).toHaveLength(3);
      expect(exported.extracted.assumptions).toEqual(['The change applies to all employees.']);
      expect(exported.missing_information).toEqual(['The effective date is not documented.']);
    } finally {
      clickSpy.mockRestore();
      URL.createObjectURL = originalCreate;
      URL.revokeObjectURL = originalRevoke;
    }
  });

  it('uses only the shortened Summary heading and leaves the Final Impact Summary unchanged', async () => {
    api.analyzeChangeImpact.mockResolvedValue(analysisResponse);
    const user = userEvent.setup();
    renderPage();
    await user.type(
      screen.getByPlaceholderText(/retire the legacy reporting integration/i),
      'We replace the Atlas API integration.',
    );
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    expect(await screen.findByRole('heading', { name: 'Summary' })).toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: 'Summary in plain language' })).not.toBeInTheDocument();
    expect(screen.getByRole('heading', { name: 'Final Impact Summary' })).toBeInTheDocument();
  });

  it('renders one canonical conflict record with expandable document evidence', async () => {
    const response = conflictedLeaveResponse();
    const conflict = response.evidence.conflicts[0];
    response.evidence.conflicts = [
      { ...conflict, conflict_id: 'conflict-a', canonical_conflict_id: 'canonical-1', conflict_class: 'genuine' },
      { ...conflict, conflict_id: 'conflict-b', canonical_conflict_id: 'canonical-1', conflict_class: 'genuine' },
      {
        ...conflict,
        conflict_id: 'conflict-complementary',
        canonical_conflict_id: 'canonical-2',
        conflict_class: 'complementary',
        label: 'Workflow stages',
        description: 'The statements describe complementary workflow stages.',
      },
    ];
    api.analyzeChangeImpact.mockResolvedValue(response);
    const user = userEvent.setup();
    renderPage();
    await user.type(screen.getByPlaceholderText(/retire the legacy reporting integration/i), LEAVE_SCENARIO);
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    const gaps = await screen.findByTestId('cia-evidence-gaps');
    expect(within(gaps).getByTestId('cia-count-conflicting')).toHaveTextContent('1');

    const records = within(gaps).getByTestId('cia-conflict-records');
    expect(records.querySelectorAll('details')).toHaveLength(1);
    expect(within(records).queryByText(/Workflow stages/)).not.toBeInTheDocument();
    expect(within(records).getByText(/Annual leave entitlement/)).toBeInTheDocument();
    expect(records).toHaveTextContent('HR_leave_policy.pdf, Page 4, section Leave requests');
    expect(records).toHaveTextContent('Employees receive 24 days of annual leave per holiday year.');

    const summary = screen.getByTestId('cia-final-summary');
    expect(within(summary).getByText('Conflict · Annual leave entitlement')).toBeInTheDocument();
    const decisionEvidence = within(summary).getByTestId('cia-decision-evidence');
    expect(decisionEvidence).toHaveTextContent('Source evidence (1)');
    expect(decisionEvidence).toHaveTextContent('HR_leave_policy.pdf, Page 4, section Leave requests');
  });

  it('keeps displayed graph totals equal to the actual graph arrays', async () => {
    const response = leaveResponse();
    api.analyzeChangeImpact.mockResolvedValue(response);
    const user = userEvent.setup();
    renderPage();
    await user.type(screen.getByPlaceholderText(/retire the legacy reporting integration/i), LEAVE_SCENARIO);
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    const section = await screen.findByRole('region', { name: 'Dependency Graph Summary' });
    const valueFor = (label) => within(section).getByText(label).parentElement.querySelector('dd').textContent;
    const nodes = response.dependency_graph.nodes || [];
    const edges = response.dependency_graph.edges || [];
    const impactEdges = edges.filter((edge) => (edge.relationship || edge.relationship_type) !== 'supported_by');
    expect(valueFor('Total nodes')).toBe(String(nodes.length));
    expect(valueFor('Total edges')).toBe(String(edges.length));
    expect(valueFor('Verified relationships')).toBe(String(
      impactEdges.filter((edge) => edge.status === 'confirmed').length,
    ));

    const note = within(section).getByTestId('cia-graph-count-note');
    expect(note).toHaveTextContent('Counts are derived from the nodes and edges below.');
    const nodeKinds = nodes.reduce((counts, node) => {
      counts[node.kind] = (counts[node.kind] || 0) + 1;
      return counts;
    }, {});
    Object.entries(nodeKinds).forEach(([kind, count]) => {
      expect(note).toHaveTextContent(`${count} ${kind.replace(/_/g, ' ')}`);
    });
    const relationships = edges.reduce((counts, edge) => {
      const relationship = edge.relationship || edge.relationship_type;
      counts[relationship] = (counts[relationship] || 0) + 1;
      return counts;
    }, {});
    Object.entries(relationships).forEach(([relationship, count]) => {
      expect(note).toHaveTextContent(`${count} ${relationship.replace(/_/g, ' ')}`);
    });
  });
});
