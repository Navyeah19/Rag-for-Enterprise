import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor } from '@testing-library/react';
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

const auth = vi.hoisted(() => ({ value: {} }));

vi.mock('../../context/AuthContext', () => ({
  useAuth: () => auth.value,
}));

const renderPage = () =>
  render(
    <MemoryRouter>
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
  risk_assessment: {
    score: 7.5,
    level: 'high',
    formula: 'deterministic formula text',
    note: 'heuristic note',
  },
  action_checklist: [
    {
      id: 'ACT-001',
      action: "Review and align 'Atlas API' with the proposed change",
      rationale: 'Confirmed impact',
      owner: 'Unassigned',
      owner_evidence: null,
      impact_ids: ['IMP-001'],
      kind: 'confirmed_impact',
      status: 'proposed',
    },
  ],
  limitations: ['This analysis is advisory only.'],
  citations: [],
  governance: { human_approval_required: true, external_actions: [], advisory_only: true },
  latency_ms: { extraction: 1, retrieval: 2, total: 3 },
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

    expect(await screen.findByText('Impact map & table')).toBeInTheDocument();
    expect(screen.getByText('Atlas API')).toBeInTheDocument();
    expect(screen.getByText('Human approval required')).toBeInTheDocument();
    expect(screen.getByText(/^• This analysis is advisory only/)).toBeInTheDocument();
  });

  it('shows the documented risk formula, checklist owners, and limitations', async () => {
    api.analyzeChangeImpact.mockResolvedValue(analysisResponse);
    const user = userEvent.setup();
    renderPage();

    await user.type(
      screen.getByPlaceholderText(/retire the legacy reporting integration/i),
      'We replace the Atlas API integration.'
    );
    await user.click(screen.getByRole('button', { name: /analyze impact/i }));

    expect(await screen.findByText('Risk assessment')).toBeInTheDocument();
    expect(screen.getByText('deterministic formula text')).toBeInTheDocument();
    expect(screen.getAllByText('high').length).toBeGreaterThan(0);
    expect(screen.getByText(/Owner:/)).toHaveTextContent('Unassigned');
    expect(screen.getByText('heuristic note')).toBeInTheDocument();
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
            status_counts: { confirmed: 2, inferred: 0, hypothetical: 0 },
            top_items: ['Policy A'],
            affected_items: ['policy a'],
            limitations_count: 2,
          },
        },
        {
          label: 'alternative_1',
          scenario: 'B',
          summary: {
            risk_score: 3.25,
            risk_level: 'moderate',
            impact_count: 1,
            status_counts: { confirmed: 1, inferred: 0, hypothetical: 0 },
            top_items: ['Policy A'],
            affected_items: ['policy a'],
            limitations_count: 2,
          },
        },
        {
          label: 'alternative_2',
          scenario: 'C',
          summary: {
            risk_score: 8,
            risk_level: 'high',
            impact_count: 3,
            status_counts: { confirmed: 2, inferred: 1, hypothetical: 0 },
            top_items: ['Policy A', 'Team B'],
            affected_items: ['policy a', 'team b'],
            limitations_count: 2,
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
        },
        {
          label: 'alternative_2',
          risk_score_delta: 2.5,
          new_impacts: ['team b'],
          resolved_impacts: [],
          confirmed_count_delta: 0,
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

    expect(await screen.findByText('Scenario ranking (lowest risk first)')).toBeInTheDocument();
    expect(screen.getAllByText('alternative_1').length).toBeGreaterThan(0);
    expect(screen.getByText(/New: team b/i)).toBeInTheDocument();
    expect(screen.getByText(/same deterministic risk heuristic/i)).toBeInTheDocument();
  });
});
