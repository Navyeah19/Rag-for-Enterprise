import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import EvaluationTab from '../../components/EvaluationTab';
import Admin from '../Admin';
import { MemoryRouter } from 'react-router-dom';

const { mockBenchmarkMetrics, mockLiveResults } = vi.hoisted(() => {
  const metrics = {
    benchmark: {
      metrics: [
        { metric_name: 'faithfulness', average_score: 0.959, computed_count: 278, not_applicable_count: 12 },
        { metric_name: 'answer_relevancy', average_score: 0.685, computed_count: 290, not_applicable_count: 0 },
        { metric_name: 'context_precision', average_score: 0.810, computed_count: 290, not_applicable_count: 0 },
        { metric_name: 'context_recall', average_score: 0.838, computed_count: 289, not_applicable_count: 1 },
        { metric_name: 'citation_correctness', average_score: 0.869, computed_count: 275, not_applicable_count: 15 },
        { metric_name: 'response_latency', average_score: 14802, computed_count: 290, not_applicable_count: 0 },
      ],
    },
    live: {
      metrics: [
        { metric_name: 'faithfulness', average_score: 0.95, computed_count: 5, not_applicable_count: 0 },
        { metric_name: 'answer_relevancy', average_score: 0.90, computed_count: 5, not_applicable_count: 0 },
        { metric_name: 'context_precision', average_score: 0.85, computed_count: 5, not_applicable_count: 0 },
        { metric_name: 'context_recall', average_score: null, computed_count: 0, not_applicable_count: 5 },
        { metric_name: 'citation_correctness', average_score: 1.0, computed_count: 4, not_applicable_count: 1 },
        { metric_name: 'response_latency', average_score: 1200, computed_count: 5, not_applicable_count: 0 },
      ],
    },
  };

  const live = [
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
  ];

  return { mockBenchmarkMetrics: metrics, mockLiveResults: live };
});

vi.mock('framer-motion', () => ({
  motion: {
    div: ({ children, className, ...props }) => <div className={className} {...props}>{children}</div>,
    button: ({ children, className, ...props }) => <button className={className} {...props}>{children}</button>,
    span: ({ children, className, ...props }) => <span className={className} {...props}>{children}</span>,
  },
  AnimatePresence: ({ children }) => <>{children}</>,
  useReducedMotion: () => false,
  useMotionValue: () => ({ get: () => 0, set: () => {} }),
  useTransform: () => ({ get: () => 0 }),
  animate: () => ({ stop: () => {} }),
}));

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
    with_reference: 300,
    human_approved: 0,
    not_answerable: 1,
    evaluated: 290,
    pending: 0,
    completed: 290,
    failed: 0,
    latest_run: {
      run_id: 'benchmark_e80bc1131e81',
      status: 'completed',
      total: 290,
      completed: 290,
      failed: 0,
    },
  }),
  adminEvaluationMetrics: vi.fn().mockResolvedValue(mockBenchmarkMetrics),
  adminBenchmarkRuns: vi.fn().mockResolvedValue({
    runs: [
      {
        run_id: 'benchmark_e80bc1131e81',
        status: 'completed',
        total: 290,
        completed: 290,
        failed: 0,
      },
    ],
  }),
  adminBenchmarkStatus: vi.fn().mockResolvedValue({
    run_id: 'benchmark_e80bc1131e81',
    status: 'completed',
    total: 290,
    completed: 290,
    failed: 0,
  }),
  adminEvaluationResults: vi.fn().mockResolvedValue({
    benchmark_results: [],
    benchmark_total: 0,
    selected_run_id: 'benchmark_e80bc1131e81',
    live_results: mockLiveResults,
    live_total: mockLiveResults.length,
  }),
  adminStartBenchmark: vi.fn().mockResolvedValue({ run_id: 'benchmark_new_123', status: 'started' }),
  sendWorkspaceMessage: vi.fn().mockResolvedValue({
    message_id: 'msg_1',
    content: 'Employees get 20 days annual leave.',
    citations: ['Leave_Policy.pdf'],
    sources: ['Leave_Policy.pdf'],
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

describe('Evaluation Tab — Simplified Two-Section Architecture', () => {
  beforeEach(() => {
    vi.clearAllMocks();
  });

  it('renders page shell immediately and displays exactly TWO main sections: Benchmark Evaluation and Live Evaluation', async () => {
    render(<EvaluationTab />);

    // Page shell header renders immediately without full-page spinner
    expect(screen.getByRole('heading', { name: /evaluation dashboard/i })).toBeInTheDocument();

    // SECTION 1: BENCHMARK EVALUATION
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /^benchmark evaluation$/i })).toBeInTheDocument();
    });
    expect(screen.getAllByText('290').length).toBeGreaterThanOrEqual(1);

    // SECTION 2: LIVE EVALUATION
    expect(screen.getByRole('heading', { name: /^live evaluation$/i })).toBeInTheDocument();

    // Ensure removed legacy and question table sections do NOT exist
    expect(screen.queryByRole('heading', { name: /Benchmark Question Records/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: /Evaluation Overview/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: /Test Questions/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/Benchmark Score Comparison/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Category Performance/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Target Met/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Above Target/i)).not.toBeInTheDocument();
  });

  it('renders all six separate aggregate benchmark metric cards with evaluated counts and real scores', async () => {
    render(<EvaluationTab />);

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /^benchmark evaluation$/i })).toBeInTheDocument();
    });

    // Verify 6 distinct cards exist
    expect(screen.getAllByText('Faithfulness').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Answer Relevancy').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Context Precision').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Context Recall').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Citation Correctness').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Response Latency').length).toBeGreaterThanOrEqual(1);

    // Verify metric descriptions
    expect(screen.getByText(/Measures factual consistency of the answer/i)).toBeInTheDocument();
    expect(screen.getByText(/Measures how pertinent the generated answer is/i)).toBeInTheDocument();
    expect(screen.getByText(/Measures the proportion of relevant chunks/i)).toBeInTheDocument();
    expect(screen.getByText(/Measures coverage of verified ground truth/i)).toBeInTheDocument();
    expect(screen.getByText(/Measures factual alignment of citations/i)).toBeInTheDocument();
    expect(screen.getByText(/Measures end-to-end RAG response execution duration/i)).toBeInTheDocument();

    // Verify real benchmark calculated scores & evaluated counts
    expect(screen.getByText('95.9%')).toBeInTheDocument();
    expect(screen.getByText('278 / 290 evaluated')).toBeInTheDocument();
    expect(screen.getByText('68.5%')).toBeInTheDocument();
    expect(screen.getByText('81.0%')).toBeInTheDocument();
    expect(screen.getByText('83.8%')).toBeInTheDocument();
    expect(screen.getByText('289 / 290 evaluated')).toBeInTheDocument();
    expect(screen.getByText('86.9%')).toBeInTheDocument();
    expect(screen.getByText('275 / 290 evaluated')).toBeInTheDocument();
    expect(screen.getByText('14.80 s')).toBeInTheDocument();
  });

  it('does NOT render a benchmark run dropdown or question records table', async () => {
    render(<EvaluationTab />);

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /^benchmark evaluation$/i })).toBeInTheDocument();
    });

    // No run dropdown
    expect(screen.queryByText(/Benchmark Run:/i)).not.toBeInTheDocument();
    expect(screen.queryByRole('combobox')).not.toBeInTheDocument();

    // No search or filters for questions
    expect(screen.queryByPlaceholderText(/Search questions or ID/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/All Categories/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/All Difficulties/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/All Evaluation Statuses/i)).not.toBeInTheDocument();
  });

  it('renders live evaluation section with test box and N/A for context recall without ground truth', async () => {
    render(<EvaluationTab />);

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /^live evaluation$/i })).toBeInTheDocument();
    });

    // Verify input box for live query testing
    expect(screen.getByPlaceholderText(/Enter a query to run through RAG and evaluate live/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /evaluate query/i })).toBeInTheDocument();

    // Verify live record list
    expect(screen.getByText(/What is the leave policy\?/i)).toBeInTheDocument();
    expect(screen.getByText(/Employees get 20 days annual leave\./i)).toBeInTheDocument();

    // In live evaluation, Context Recall has Reference N/A (without ground truth)
    expect(screen.getByText('Reference N/A')).toBeInTheDocument();
    expect(screen.getByText(/Reference answer N\/A \(unsupervised live user queries have no predefined ground truth\)\./i)).toBeInTheDocument();
  });

  it('switches to Evaluation tab inside Admin page seamlessly', async () => {
    render(
      <MemoryRouter>
        <Admin />
      </MemoryRouter>
    );

    const evalTabButton = screen.getByRole('button', { name: /evaluation/i });
    fireEvent.click(evalTabButton);

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /^benchmark evaluation$/i })).toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: /^live evaluation$/i })).toBeInTheDocument();
  });

  it('reports reference coverage separately from human approval', async () => {
    render(<EvaluationTab />);
    const withReference = (await screen.findByText('With Reference')).closest('.benchmark-summary-card');
    await waitFor(() => expect(withReference.textContent).toContain('300'));
    const humanApproved = screen.getByText('Human-approved').closest('.benchmark-summary-card');
    expect(humanApproved.textContent).toContain('0');
  });
});
