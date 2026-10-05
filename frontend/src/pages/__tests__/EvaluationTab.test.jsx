import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter } from 'react-router-dom';
import Admin from '../Admin';
import * as api from '../../services/api';

vi.mock('../../context/AuthContext', () => ({
  useAuth: () => ({
    user: { email: 'admin@querya.local', role: 'admin', name: 'Admin' },
  }),
}));

vi.mock('../../services/api', () => ({
  adminStats: vi.fn().mockResolvedValue({ users: 5, conversations: 10, messages: 50, workspaces: 2 }),
  adminAudit: vi.fn().mockResolvedValue([]),
  adminAgentEvents: vi.fn().mockResolvedValue([]),
  adminEmailLog: vi.fn().mockResolvedValue([]),
  purgeExpiredSessions: vi.fn().mockResolvedValue({ deleted: 0 }),
  adminEvaluationSummary: vi.fn().mockResolvedValue({
    total_questions: 290,
    verified: 289,
    not_answerable: 1,
    evaluated: 25,
    pending: 264,
    categories: { 'Employee Directory': { total: 10, verified: 10, evaluated: 3 } },
  }),
  adminEvaluationMetrics: vi.fn().mockResolvedValue({
    benchmark: {
      metrics: [
        { metric_name: 'faithfulness', average_score: 0.92, computed_count: 22, not_applicable_count: 3 },
        { metric_name: 'answer_relevancy', average_score: 0.36, computed_count: 25, not_applicable_count: 0 },
        { metric_name: 'context_precision', average_score: 0.81, computed_count: 25, not_applicable_count: 0 },
        { metric_name: 'context_recall', average_score: 0.75, computed_count: 25, not_applicable_count: 0 },
        { metric_name: 'citation_correctness', average_score: 0.70, computed_count: 20, not_applicable_count: 5 },
        { metric_name: 'response_latency', average_score: 37580, computed_count: 25, not_applicable_count: 0 },
      ],
    },
    live: null,
    category_metrics: {
      'Employee Directory': {
        total: 3,
        evaluated: 3,
        metrics: {
          faithfulness: { scores: [0.9], count: 1, average: 0.9 },
          answer_relevancy: { scores: [0.8], count: 1, average: 0.8 },
          context_precision: { scores: [1.0], count: 1, average: 1.0 },
          context_recall: { scores: [1.0], count: 1, average: 1.0 },
          citation_correctness: { scores: [1.0], count: 1, average: 1.0 },
          response_latency: { scores: [1200], count: 1, average: 1200 },
        },
      },
    },
  }),
  adminBenchmarkRuns: vi.fn().mockResolvedValue({
    runs: [
      {
        run_id: 'smoke10_concurrency2_20261004',
        status: 'interrupted',
        total: 10,
        completed: 7,
        failed: 0,
        timeout: 0,
      },
      {
        run_id: 'smoke25_corrected_20261004',
        status: 'completed',
        total: 25,
        completed: 25,
        failed: 0,
        timeout: 0,
      },
    ],
  }),
  adminBenchmarkStatus: vi.fn().mockResolvedValue({
    run_id: 'smoke25_corrected_20261004',
    status: 'completed',
    total: 25,
    completed: 25,
    failed: 0,
    timeout: 0,
    wall_time_seconds: 420.2,
    performance: { questions_per_minute: 3.57 },
    effective_concurrency: 4,
    questions: {
      Q001: {
        status: 'completed',
        record_id: 'bench_001',
      },
    },
  }),
  adminBenchmarkResult: vi.fn().mockResolvedValue({
    record_id: 'bench_001',
    benchmark_run_id: 'smoke25_corrected_20261004',
    question_id: 'Q001',
    category: 'Employee Directory',
    question: 'Who is employee EMP001?',
    answer: 'EMP001 is Aarav Sharma.',
    ground_truth: 'EMP001 is Aarav Sharma, VP – AI & Research.',
    expected_sources: ['Employee_Directory.xlsx'],
    citations: ['Employee_Directory.xlsx'],
    contexts: ['Context snippet for Aarav Sharma'],
    latency_ms: 7478,
    status: 'completed',
    cache_status: 'bypassed',
    metrics: [
      { metric_name: 'faithfulness', score: 0.92, status: 'computed' },
      { metric_name: 'answer_relevancy', score: 0.85, status: 'computed' },
      { metric_name: 'context_precision', score: 1.0, status: 'computed' },
      { metric_name: 'context_recall', score: 0.75, status: 'computed' },
      { metric_name: 'citation_correctness', score: 0.70, status: 'computed' },
      { metric_name: 'response_latency', score: 7478, status: 'computed' },
    ],
  }),
  adminEvaluationResults: vi.fn().mockResolvedValue({
    benchmark_results: [],
    benchmark_total: 0,
    live_results: [
      {
        record_id: 'live_001',
        query: 'What is the leave policy?',
        answer: 'Employees get 20 days annual leave.',
        status: 'completed',
        latency_ms: 1200,
        response_latency_ms: 1200,
        cache_status: 'miss',
        metrics: [
          { metric_name: 'faithfulness', score: 0.95, status: 'computed' },
          { metric_name: 'answer_relevancy', score: 0.90, status: 'computed' },
          { metric_name: 'citation_correctness', score: 1.0, status: 'computed' },
          { metric_name: 'context_precision', score: 0.85, status: 'computed' },
          { metric_name: 'context_recall', score: null, status: 'not_applicable', explanation: 'No ground truth' },
          { metric_name: 'response_latency', score: 1200, status: 'computed' },
        ],
      },
    ],
    live_total: 1,
  }),
  adminStartBenchmark: vi.fn().mockResolvedValue({ run_id: 'benchmark_new_123', status: 'started' }),
  getEvaluationDataset: vi.fn().mockResolvedValue({
    metadata: { total_questions: 290 },
    questions: [
      {
        id: 'Q001',
        category: 'Employee Directory',
        question: 'Who is employee EMP001?',
        ground_truth: 'EMP001 is Aarav Sharma, VP – AI & Research in AI Engineering.',
        expected_sources: ['Employee_Directory.xlsx'],
        difficulty: 'easy',
        is_unanswerable: false,
        ground_truth_status: 'verified',
      },
      {
        id: 'Q002',
        category: 'Employee Directory',
        question: 'What is the official email of EMP001?',
        ground_truth: 'aarav.sharma@querya.ai',
        expected_sources: ['Employee_Directory.xlsx'],
        difficulty: 'easy',
        is_unanswerable: false,
        ground_truth_status: 'verified',
      },
    ],
  }),
  listUsers: vi.fn().mockResolvedValue([]),
  createUser: vi.fn(),
  updateUser: vi.fn(),
  deleteUser: vi.fn(),
  resetUserPassword: vi.fn(),
  listWorkspaces: vi.fn().mockResolvedValue([]),
  createWorkspace: vi.fn(),
  updateWorkspace: vi.fn(),
  deleteWorkspace: vi.fn(),
  listWorkspaceMembers: vi.fn().mockResolvedValue([]),
  addWorkspaceMember: vi.fn(),
  removeWorkspaceMember: vi.fn(),
  listConnectors: vi.fn().mockResolvedValue([]),
  createConnector: vi.fn(),
  deleteConnector: vi.fn(),
  runConnector: vi.fn(),
}));

describe('Admin EvaluationTab Full Verification', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('navigates to Evaluation tab and renders all sections without infinite spinner', async () => {
    const user = userEvent.setup();

    render(
      <MemoryRouter>
        <Admin />
      </MemoryRouter>
    );

    // Click on Evaluation tab
    const evalTabButton = screen.getByRole('button', { name: /evaluation/i });
    await user.click(evalTabButton);

    // 1. Verify SECTION A — Overview is visible with real counts
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /Evaluation Overview/i })).toBeInTheDocument();
    });
    expect(screen.getByText('Total Questions')).toBeInTheDocument();
    expect(screen.getByText('With Ground Truth')).toBeInTheDocument();
    expect(screen.getAllByText('Not Answerable').length).toBeGreaterThan(0);

    // 2. Verify SECTION B — Test Questions section is visible
    expect(screen.getByRole('heading', { name: /Test Questions/i })).toBeInTheDocument();
    expect(screen.getByPlaceholderText(/Search questions or ID/i)).toBeInTheDocument();
    expect(screen.getAllByText('Who is employee EMP001?').length).toBeGreaterThanOrEqual(1);

    // 3. Verify SECTION C — Benchmark Evaluation section is visible and selects completed run
    expect(screen.getByRole('heading', { name: /Benchmark Evaluation/i })).toBeInTheDocument();
    // Verify completed run was selected over interrupted run
    expect(screen.getAllByText(/smoke25_corrected_20261004/i).length).toBeGreaterThan(0);

    // 4. Verify SECTION D — Benchmark Score Comparison is visible
    expect(screen.getByText(/Benchmark Score Comparison/i)).toBeInTheDocument();

    // 5. Verify SECTION E — Benchmark Question Results is visible
    expect(screen.getByText(/Benchmark Question Results/i)).toBeInTheDocument();

    // 6. Verify SECTION F — Category Performance is visible
    expect(screen.getByText(/Category Performance/i)).toBeInTheDocument();

    // 7. Verify SECTION G & H — Live Query Evaluation is visible
    expect(screen.getByRole('heading', { name: /Live Query Evaluation/i })).toBeInTheDocument();
    expect(screen.getAllByText(/What is the leave policy\?/i).length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/Employees get 20 days annual leave\./i)).toBeInTheDocument();

    // 8. Verify SECTION I — N/A is displayed for context recall without ground truth
    expect(screen.getByText(/Reference answer N\/A/i)).toBeInTheDocument();
  });
});
