import { describe, it, expect, vi, beforeEach } from 'vitest';
import { render, screen, waitFor, fireEvent, within } from '@testing-library/react';
import EvaluationTab from '../../components/EvaluationTab';
import Admin from '../Admin';
import {
  adminBenchmarkStatus,
  adminEvaluationMetrics,
  adminEvaluationResults,
  adminEvaluationSummary,
  adminEvaluationLiveResults,
  adminEvaluationLiveResult,
  adminBenchmarkRuns,
} from '../../services/api';
import { MemoryRouter } from 'react-router-dom';

const { mockBenchmarkMetrics, mockLiveResults, mockQuestionRun, mockEvaluationQuestions, mockStartBenchmark, mockSummary, mockRuns } = vi.hoisted(() => {
  const metrics = {
    benchmark: {
      metrics: [
        { metric_name: 'faithfulness', average_score: 0.915711, computed_count: 283, not_applicable_count: 17, not_computed_count: 0 },
        { metric_name: 'answer_relevancy', average_score: 0.634209, computed_count: 300, not_applicable_count: 0, not_computed_count: 0 },
        { metric_name: 'context_precision', average_score: 0.792502, computed_count: 300, not_applicable_count: 0, not_computed_count: 0 },
        { metric_name: 'context_recall', average_score: null, computed_count: 0, not_applicable_count: 300, not_computed_count: 0 },
        { metric_name: 'citation_correctness', average_score: 0.770424, computed_count: 275, not_applicable_count: 25, not_computed_count: 0 },
        { metric_name: 'response_latency', average_score: 3969.598, computed_count: 300, not_applicable_count: 0, not_computed_count: 0 },
      ],
    },
    selected_run_id: 'benchmark_current',
    benchmark_history: [
      { run_id: 'benchmark_current', metrics: [] },
      { run_id: 'benchmark_previous', metrics: [
        { metric_name: 'faithfulness', average_score: 0.9 },
        { metric_name: 'response_latency', average_score: 4300 },
      ] },
    ],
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
    category_metrics: {
      'HR Handbook and Employee Records': {
        total: 20,
        evaluated: 20,
        metrics: {
          faithfulness: { average: 0.8, count: 16, not_applicable: 4 },
          answer_relevancy: { average: 0.7, count: 20, not_applicable: 0 },
          context_precision: { average: 0.9, count: 20, not_applicable: 0 },
        },
      },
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
  const startBenchmark = vi.fn().mockResolvedValue({ run_id: 'benchmark_new_123', status: 'started' });

  const summary = {
    total_questions: 300,
    with_reference: 300,
    human_approved: 0,
    not_answerable: 1,
    evaluated: 300,
    pending: 0,
    completed: 300,
    failed: 0,
    latest_run: {
      run_id: 'benchmark_e80bc1131e81',
      status: 'completed',
      total: 300,
      completed: 300,
      failed: 0,
      started_at: '2026-11-02T12:00:00+00:00',
      completed_at: '2026-11-02T12:10:00+00:00',
    },
    latest_completed_run: {
      run_id: 'benchmark_e80bc1131e81',
      status: 'completed',
      total: 300,
      completed: 300,
      failed: 0,
    },
  };

  const runs = [
    {
      run_id: 'benchmark_e80bc1131e81',
      status: 'completed',
      total: 300,
      completed: 300,
      failed: 0,
      started_at: '2026-11-02T12:00:00+00:00',
      completed_at: '2026-11-02T12:10:00+00:00',
    },
    {
      run_id: 'benchmark_interrupted',
      status: 'interrupted',
      total: 300,
      completed: 180,
      failed: 2,
      started_at: '2026-11-01T09:00:00+00:00',
      completed_at: '2026-11-01T09:30:00+00:00',
    },
  ];

  return {
    mockBenchmarkMetrics: metrics,
    mockLiveResults: live,
    mockQuestionRun: vi.fn(),
    mockEvaluationQuestions: vi.fn().mockResolvedValue({ questions: [{ id: 'Q001', category: 'HR Handbook and Employee Records', question: 'What is the purpose and scope of the revised HR Employee Handbook?' }], categories: Array.from({ length: 15 }, (_, i) => ({ name: `Category ${i + 1}`, count: 20 })), total: 300, dataset_total: 300, page: 1, total_pages: 15 }),
    mockStartBenchmark: startBenchmark,
    mockSummary: summary,
    mockRuns: runs,
  };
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
  adminEvaluationSummary: vi.fn().mockResolvedValue(mockSummary),
  adminEvaluationMetrics: vi.fn().mockResolvedValue(mockBenchmarkMetrics),
  adminEvaluationQuestions: mockEvaluationQuestions,
  adminRunBenchmarkQuestion: mockQuestionRun,
  adminBenchmarkRuns: vi.fn().mockResolvedValue({ runs: mockRuns }),
  adminBenchmarkStatus: vi.fn().mockResolvedValue({
    run_id: 'benchmark_e80bc1131e81',
    status: 'completed',
    total: 300,
    completed: 300,
    failed: 0,
  }),
  adminEvaluationResults: vi.fn().mockResolvedValue({
    benchmark_results: [],
    benchmark_total: 0,
    selected_run_id: 'benchmark_e80bc1131e81',
    live_results: mockLiveResults,
    live_total: mockLiveResults.length,
  }),
  adminEvaluationLiveResults: vi.fn().mockResolvedValue({
    live_results: mockLiveResults,
    live_total: mockLiveResults.length,
  }),
  adminEvaluationLiveResult: vi.fn().mockImplementation(async (recordId) => (
    mockLiveResults.find((record) => record.record_id === recordId) || {}
  )),
  adminStartBenchmark: mockStartBenchmark,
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
    adminEvaluationSummary.mockResolvedValue(mockSummary);
    adminEvaluationMetrics.mockResolvedValue(mockBenchmarkMetrics);
    adminBenchmarkRuns.mockResolvedValue({ runs: mockRuns, total: mockRuns.length });
    adminBenchmarkStatus.mockResolvedValue({
      run_id: 'benchmark_e80bc1131e81',
      status: 'completed',
      total: 300,
      completed: 300,
      queued: 0,
      running: 0,
      failed: 0,
    });
    mockEvaluationQuestions.mockReset().mockResolvedValue({
      questions: [{ id: 'Q001', category: 'HR Handbook and Employee Records', question: 'What is the purpose and scope of the revised HR Employee Handbook?' }],
      categories: Array.from({ length: 15 }, (_, i) => ({ name: `Category ${i + 1}`, count: 20 })),
      total: 300,
      dataset_total: 300,
      page: 1,
      total_pages: 15,
    });
  });

  it('renders the benchmark, PDF-backed question bank, and live evaluation sections', async () => {
    render(<EvaluationTab />);

    // Page shell header renders immediately without full-page spinner
    expect(screen.getByRole('heading', { name: /evaluation dashboard/i })).toBeInTheDocument();

    // SECTION 1: BENCHMARK EVALUATION
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /^evaluation overview$/i })).toBeInTheDocument();
    });
    expect(screen.getAllByText('300').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByRole('heading', { name: /pdf evaluation question bank/i })).toBeInTheDocument();

    // SECTION 2: LIVE EVALUATION
    expect(screen.getByRole('heading', { name: /^live evaluation$/i })).toBeInTheDocument();

    // Ensure removed legacy and question table sections do NOT exist
    expect(screen.queryByRole('heading', { name: /Benchmark Question Records/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: /Evaluation Overview/i })).not.toBeInTheDocument();
    expect(screen.queryByRole('heading', { name: /Test Questions/i })).not.toBeInTheDocument();
    expect(screen.queryByText(/Benchmark Score Comparison/i)).not.toBeInTheDocument();
    expect(screen.queryByText(/Target ≥ 90%|Target ≤ 4\.00 s/i)).not.toBeInTheDocument();
  });

  it('renders exactly six aggregate metric cards with only backend metric names and values', async () => {
    const { container } = render(<EvaluationTab />);

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /^evaluation overview$/i })).toBeInTheDocument();
    });

    // Verify 6 distinct cards exist
    expect(screen.getAllByText('Faithfulness').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Answer Relevancy').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Context Precision').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Context Recall').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Citation Correctness').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('Response Latency').length).toBeGreaterThanOrEqual(1);

    const cards = [...container.querySelectorAll('.benchmark-metric-card')];
    expect(cards).toHaveLength(6);
    for (const card of cards) {
      expect(card.children).toHaveLength(2);
    }

    // Values are supplied by the backend aggregate metrics.
    expect(screen.getByText('91.6%')).toBeInTheDocument();
    expect(screen.getByText('63.4%')).toBeInTheDocument();
    expect(screen.getByText('79.3%')).toBeInTheDocument();
    expect(screen.getAllByText('N/A').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText('77.0%')).toBeInTheDocument();
    expect(screen.getByText('3.97 s')).toBeInTheDocument();
    for (const card of cards) {
      expect(card.textContent).not.toMatch(/Target|scored|unavailable|achieved|Below target|vs previous|Measures|Score|Duration/);
    }
  });

  it('does not attach stale draft-reference copy to the Context Recall card', async () => {
    adminEvaluationMetrics.mockResolvedValueOnce({
      ...mockBenchmarkMetrics,
      benchmark: {
        ...mockBenchmarkMetrics.benchmark,
        metrics: mockBenchmarkMetrics.benchmark.metrics.map((metric) => (
          metric.metric_name === 'context_recall'
            ? { ...metric, average_score: 0.736846, computed_count: 300, not_applicable_count: 0 }
            : metric
        )),
      },
    });
    render(<EvaluationTab />);

    const value = await screen.findByText('73.7%');
    const card = value.closest('.benchmark-metric-card');
    expect(card).not.toBeNull();
    expect(card.textContent).toContain('Context Recall');
    expect(card.textContent).not.toContain('unreviewed draft reference');
    expect(card.textContent).toContain('73.7%');
  });

  it('does not render the removed category performance section', async () => {
    render(<EvaluationTab />);
    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /^evaluation overview$/i })).toBeInTheDocument();
    });
    expect(screen.queryByRole('heading', { name: /Performance by category/i })).not.toBeInTheDocument();
  });

  it('does NOT render a benchmark run dropdown or question records table', async () => {
    render(<EvaluationTab />);

    await waitFor(() => {
      expect(screen.getByRole('heading', { name: /^evaluation overview$/i })).toBeInTheDocument();
    });

    // No run dropdown
    expect(screen.queryByText(/Benchmark Run:/i)).not.toBeInTheDocument();

    // The canonical question bank provides server-backed search and category filtering.
    expect(screen.getByPlaceholderText(/Search question text or ID/i)).toBeInTheDocument();
    expect(screen.getByRole('combobox')).toBeInTheDocument();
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

  it('sends the exact selected PDF question text to the backend run endpoint', async () => {
    mockQuestionRun.mockResolvedValue({ status: 'completed', run_id: 'sample_1', record_id: 'bench_1', question: 'What is the purpose and scope of the revised HR Employee Handbook?', answer: 'Sample answer', citations: [], metrics: [{ metric_name: 'faithfulness', score: 0.86, status: 'computed' }, { metric_name: 'context_recall', score: null, status: 'not_applicable', explanation: 'No ground-truth reference is available.' }] });
    render(<EvaluationTab />);
    const exactQuestion = 'What is the purpose and scope of the revised HR Employee Handbook?';
    await waitFor(() => expect(screen.getByText(exactQuestion)).toBeInTheDocument());
    fireEvent.click(screen.getByText(exactQuestion));
    fireEvent.click(screen.getByRole('button', { name: /run selected question/i }));
    await waitFor(() => expect(mockQuestionRun).toHaveBeenCalledWith('Q001', exactQuestion));
    expect(await screen.findByLabelText('Per-question metrics')).toBeInTheDocument();
    expect(screen.getByText('86.0%')).toBeInTheDocument();
    expect(screen.getByText('No ground-truth reference is available.')).toBeInTheDocument();
  });

  it('refreshes saved dashboard data without starting a benchmark', async () => {
    render(<EvaluationTab />);
    fireEvent.click(screen.getByTitle('Refresh all metrics'));
    await waitFor(() => expect(screen.getByText('91.6%')).toBeInTheDocument());
    expect(mockStartBenchmark).not.toHaveBeenCalled();
  });

  it('starts exactly one benchmark only when Run Benchmark is explicitly clicked', async () => {
    render(<EvaluationTab />);
    fireEvent.click(screen.getByRole('button', { name: 'Run Benchmark', exact: true }));
    await waitFor(() => expect(mockStartBenchmark).toHaveBeenCalledTimes(1));
  });

  it('ignores stale question-bank search responses that arrive after newer results', async () => {
    let resolveFirst;
    let resolveSecond;
    mockEvaluationQuestions.mockImplementation(({ search }) => {
      if (search === 'first') return new Promise((resolve) => { resolveFirst = resolve; });
      if (search === 'second') return new Promise((resolve) => { resolveSecond = resolve; });
      return Promise.resolve({ questions: [], categories: [], total: 300, dataset_total: 300, page: 1, total_pages: 15 });
    });
    const bankResult = (id, question) => ({ questions: [{ id, question, category: 'Category' }], categories: [], total: 1, dataset_total: 300, page: 1, total_pages: 1 });
    render(<EvaluationTab />);
    const search = screen.getByPlaceholderText(/Search question text or ID/i);
    fireEvent.change(search, { target: { value: 'first' } });
    await waitFor(() => expect(resolveFirst).toBeDefined());
    fireEvent.change(search, { target: { value: 'second' } });
    await waitFor(() => expect(resolveSecond).toBeDefined());
    resolveSecond(bankResult('Q002', 'Second search result'));
    expect(await screen.findByText('Second search result')).toBeInTheDocument();
    resolveFirst(bankResult('Q001', 'Stale first result'));
    await waitFor(() => expect(screen.queryByText('Stale first result')).not.toBeInTheDocument());
    expect(screen.getByText('Second search result')).toBeInTheDocument();
  });

  it('reports reference coverage separately from human approval', async () => {
    render(<EvaluationTab />);

    const withReference = (await screen.findByText('With Reference')).closest('.benchmark-summary-card');
    await waitFor(() => expect(withReference.textContent).toContain('300'));

    const humanApproved = screen.getByText('Human-approved').closest('.benchmark-summary-card');
    expect(humanApproved.textContent).toContain('0');
  });

  it('uses a reference-focused tooltip for questions without ground truth', async () => {
    render(<EvaluationTab />);
    const count = await screen.findByTitle(/Questions without a ground-truth reference/i);
    expect(count).toBeInTheDocument();
    expect(count.getAttribute('title')).not.toMatch(/unanswerable/i);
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
      expect(screen.getByRole('heading', { name: /^evaluation overview$/i })).toBeInTheDocument();
    });
    expect(screen.getByRole('heading', { name: /^live evaluation$/i })).toBeInTheDocument();
  });

  it('renders the persisted benchmark run history and latest run timestamp', async () => {
    render(<EvaluationTab />);

    expect(await screen.findByRole('heading', { name: /saved benchmark runs/i })).toBeInTheDocument();
    expect(screen.getAllByText('benchmark_e80bc1131e81').length).toBeGreaterThanOrEqual(1);
    expect(screen.getAllByText('benchmark_interrupted').length).toBeGreaterThanOrEqual(1);
    expect(screen.getByText(/Started .*2026/)).toBeInTheDocument();
    expect(screen.getByText('180/300')).toBeInTheDocument();
  });

  it('shows an empty state instead of inventing metrics when no run has been saved', async () => {
    adminBenchmarkRuns.mockResolvedValue({ runs: [] });

    render(<EvaluationTab />);

    expect(await screen.findByText(/No benchmark results have been saved yet/i)).toBeInTheDocument();
    expect(screen.getByText(/No benchmark runs have been saved yet/i)).toBeInTheDocument();
  });

  it('reloads persisted metrics after navigating away and back (remount)', async () => {
    const { unmount } = render(<EvaluationTab />);
    expect(await screen.findByText('91.6%')).toBeInTheDocument();

    unmount();
    render(<EvaluationTab />);

    expect(await screen.findByText('91.6%')).toBeInTheDocument();
    expect(adminEvaluationSummary).toHaveBeenCalledTimes(2);
    expect(adminEvaluationMetrics).toHaveBeenCalledTimes(2);
  });

  it('loads a saved historical run from backend storage when View is clicked', async () => {
    render(<EvaluationTab />);

    const viewButtons = await screen.findAllByRole('button', { name: /^view$/i });
    fireEvent.click(viewButtons[1]);

    await waitFor(() => {
      expect(adminEvaluationMetrics).toHaveBeenLastCalledWith('benchmark_interrupted', expect.any(Object));
      expect(adminEvaluationSummary).toHaveBeenLastCalledWith('benchmark_interrupted', expect.any(Object));
    });
    expect(await screen.findByText(/Viewing persisted run/i)).toBeInTheDocument();
    expect(screen.getByText('91.6%')).toBeInTheDocument();

    fireEvent.click(screen.getByRole('button', { name: /back to latest run/i }));
    await waitFor(() => {
      expect(adminEvaluationMetrics).toHaveBeenLastCalledWith(null, expect.any(Object));
    });
  });

  it('disables the Run Benchmark button while a persisted run is active', async () => {
    adminBenchmarkRuns.mockResolvedValue({
      runs: [{ ...mockRuns[0], status: 'running', completed: 120 }],
    });
    adminBenchmarkStatus.mockResolvedValue({
      run_id: 'benchmark_e80bc1131e81',
      status: 'running',
      total: 300,
      completed: 120,
      queued: 180,
      running: 0,
      failed: 0,
    });

    render(<EvaluationTab />);

    const button = await screen.findByRole('button', { name: /benchmark running/i });
    expect(button).toBeDisabled();
  });

  it('shows real queued/running/failed progress and distinguishes run statuses', async () => {
    adminBenchmarkRuns.mockResolvedValue({
      runs: [
        {
          run_id: 'run-partial',
          status: 'completed_with_failures',
          total: 300,
          completed: 280,
          queued: 0,
          running: 0,
          failed: 20,
          started_at: '2026-11-04T10:00:00+00:00',
          completed_at: '2026-11-04T10:20:00+00:00',
        },
        {
          run_id: 'run-cancelled',
          status: 'interrupted',
          total: 300,
          completed: 180,
          queued: 118,
          running: 0,
          failed: 2,
          started_at: '2026-11-03T10:00:00+00:00',
          completed_at: '2026-11-03T10:10:00+00:00',
        },
      ],
      total: 48,
    });
    adminEvaluationSummary.mockResolvedValue({
      ...mockSummary,
      latest_run: null,
      latest_completed_run: null,
    });

    render(<EvaluationTab />);

    expect(await screen.findByText('Partially completed')).toBeInTheDocument();
    expect(screen.getByText('Cancelled')).toBeInTheDocument();

    const partialRow = screen.getByText('280/300').closest('tr');
    expect(within(partialRow).getByText('20')).toBeInTheDocument();

    const cancelledRow = screen.getByText('180/300').closest('tr');
    expect(within(cancelledRow).getByText('118')).toBeInTheDocument();
    expect(within(cancelledRow).getByText('2')).toBeInTheDocument();

    expect(screen.getByText(/Showing the 2 most recent of 48 saved runs/)).toBeInTheDocument();
  });

  it('requests a larger history page when Load more is clicked', async () => {
    adminBenchmarkRuns.mockResolvedValue({ runs: mockRuns, total: 48 });

    render(<EvaluationTab />);

    fireEvent.click(await screen.findByRole('button', { name: /load more/i }));

    await waitFor(() => {
      expect(adminBenchmarkRuns).toHaveBeenLastCalledWith(
        expect.objectContaining({ limit: 20 }),
      );
    });
  });

  it('uses the lightweight live-results endpoints instead of the full results payload', async () => {
    render(<EvaluationTab />);

    await waitFor(() => expect(adminEvaluationLiveResults).toHaveBeenCalled());
    expect(adminEvaluationResults).not.toHaveBeenCalled();

    fireEvent.click((await screen.findAllByTitle('Inspect live record'))[0]);

    await waitFor(() => expect(adminEvaluationLiveResult).toHaveBeenCalledWith('live_001'));
  });
});
