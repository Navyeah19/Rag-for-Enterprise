import { useState, useEffect, useCallback, useMemo, useRef } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import toast from 'react-hot-toast';
import {
  BarChart3,
  CheckCircle,
  XCircle,
  AlertCircle,
  Clock,
  RefreshCw,
  Play,
  Activity,
  Sparkles,
  Send,
  Database,
  Eye,
  Info,
} from 'lucide-react';
import CountUp from './CountUp';
import {
  adminEvaluationSummary,
  adminEvaluationMetrics,
  adminEvaluationResults,
  adminStartBenchmark,
  adminBenchmarkStatus,
  adminBenchmarkRuns,
  sendWorkspaceMessage,
} from '../services/api';

// Metric explanations according to deterministic evaluation methodology
const METRIC_DESCRIPTIONS = {
  faithfulness: 'Measures factual consistency of the answer against retrieved context.',
  answer_relevancy: 'Measures how pertinent the generated answer is to the given question.',
  context_precision: 'Measures the proportion of relevant chunks in retrieved context.',
  context_recall: 'Measures coverage of verified ground truth in retrieved context.',
  citation_correctness: 'Measures factual alignment of citations in retrieved evidence.',
  response_latency: 'Measures end-to-end RAG response execution duration.',
};

const METRIC_LABELS = {
  faithfulness: 'Faithfulness',
  answer_relevancy: 'Answer Relevancy',
  context_precision: 'Context Precision',
  context_recall: 'Context Recall',
  citation_correctness: 'Citation Correctness',
  response_latency: 'Response Latency',
};

// Metric Card Component for separate 6 cards with evaluated counts and independent loading state
const BenchmarkMetricCard = ({ metricName, metricData, isLoading = false, isLatency = false, totalQuestions = 290 }) => {
  const label = METRIC_LABELS[metricName] || metricName;
  const description = METRIC_DESCRIPTIONS[metricName] || '';
  const avg = metricData?.average_score;
  const computedCount = metricData?.computed_count ?? 0;
  const naCount = metricData?.not_applicable_count ?? 0;

  let displayValue = '—';
  if (avg !== null && avg !== undefined) {
    if (isLatency) {
      displayValue = avg >= 1000 ? `${(avg / 1000).toFixed(2)} s` : `${Math.round(avg)} ms`;
    } else {
      displayValue = `${(avg * 100).toFixed(1)}%`;
    }
  }

  return (
    <div className="benchmark-metric-card p-5 rounded-2xl border flex flex-col justify-between hover:border-primary/30 transition-all">
      <div>
        <div className="flex items-center justify-between mb-1.5">
          <span className="text-xs font-semibold uppercase tracking-wider text-muted">
            {label}
          </span>
          <span className="text-[10px] px-2 py-0.5 rounded-full bg-white/[0.04] border border-border text-secondary-text">
            {isLatency ? 'Duration' : 'Score'}
          </span>
        </div>
        {isLoading ? (
          <div className="h-8 w-24 bg-white/[0.06] rounded-lg animate-pulse my-1" />
        ) : (
          <p className="text-2xl font-bold text-white mb-2 tracking-tight">
            {displayValue}
          </p>
        )}
      </div>

      <div className="pt-2 border-t border-border/50">
        <p className="text-[11px] text-muted leading-relaxed line-clamp-2 mb-2">
          {description}
        </p>
        <div className="flex items-center justify-between text-[10px] text-secondary-text">
          <span>{isLoading ? 'Loading…' : `${computedCount} / ${totalQuestions} evaluated`}</span>
          {naCount > 0 && <span className="text-glow">N/A: {naCount}</span>}
        </div>
      </div>
    </div>
  );
};

const EvaluationTab = () => {
  // ── Independent Component Loading States ──
  const [summary, setSummary] = useState(null);
  const [summaryLoading, setSummaryLoading] = useState(true);
  const [metrics, setMetrics] = useState(null);
  const [metricsLoading, setMetricsLoading] = useState(true);
  const [isStartingBenchmark, setIsStartingBenchmark] = useState(false);

  // ── Live Evaluation State ──
  const [liveResults, setLiveResults] = useState([]);
  const [liveTotal, setLiveTotal] = useState(0);
  const [liveLoading, setLiveLoading] = useState(true);
  const [liveQuery, setLiveQuery] = useState('');
  const [isTestingLive, setIsTestingLive] = useState(false);
  const [liveTestResult, setLiveTestResult] = useState(null);

  // ── Live Record Detail Modal ──
  const [selectedLiveRecord, setSelectedLiveRecord] = useState(null);
  const [showLiveDetailModal, setShowLiveDetailModal] = useState(false);

  // ── Fetch Overview Summary (Asynchronous) ──
  const fetchSummary = useCallback(async () => {
    setSummaryLoading(true);
    try {
      const data = await adminEvaluationSummary();
      setSummary(data);
    } catch (err) {
      console.error('Failed to load evaluation summary:', err);
    } finally {
      setSummaryLoading(false);
    }
  }, []);

  // ── Fetch Aggregate Metrics (Asynchronous) ──
  const fetchMetrics = useCallback(async () => {
    setMetricsLoading(true);
    try {
      const data = await adminEvaluationMetrics();
      setMetrics(data);
    } catch (err) {
      console.error('Failed to load evaluation metrics:', err);
    } finally {
      setMetricsLoading(false);
    }
  }, []);

  // ── Fetch Live Results (Asynchronous) ──
  const fetchLiveResults = useCallback(async () => {
    setLiveLoading(true);
    try {
      const data = await adminEvaluationResults(50);
      setLiveResults(data?.live_results || []);
      setLiveTotal(data?.live_total || data?.live_results?.length || 0);
    } catch (err) {
      console.error('Failed to load live results:', err);
    } finally {
      setLiveLoading(false);
    }
  }, []);

  // ── Initial Non-Blocking Asynchronous Load ──
  useEffect(() => {
    let isMounted = true;
    const loadData = async () => {
      try {
        if (!isMounted) return;
        // Fetch independent sections in parallel without blocking the page shell
        fetchSummary();
        fetchMetrics();
        fetchLiveResults();
      } catch (err) {
        console.error('Error during evaluation data initialization:', err);
      }
    };
    loadData();
    return () => {
      isMounted = false;
    };
  }, [fetchSummary, fetchMetrics, fetchLiveResults]);

  // ── Start / Resume Benchmark ──
  const handleStartBenchmark = async () => {
    setIsStartingBenchmark(true);
    try {
      const res = await adminStartBenchmark();
      if (res.error) {
        toast.error(res.error);
      } else {
        toast.success(res.resumed ? 'Benchmark resumed' : 'Benchmark started');
        fetchSummary();
        fetchMetrics();
      }
    } catch (err) {
      console.error('Failed to start benchmark:', err);
      toast.error(err.message || 'Failed to trigger benchmark');
    } finally {
      setIsStartingBenchmark(false);
    }
  };

  // ── Run Live Test Query ──
  const handleRunLiveTest = async (e) => {
    e?.preventDefault();
    if (!liveQuery.trim() || isTestingLive) return;
    setIsTestingLive(true);
    setLiveTestResult(null);
    try {
      const activeWorkspaceId = localStorage.getItem('active_workspace_id') || 'enterprise';
      const res = await sendWorkspaceMessage(activeWorkspaceId, {
        content: liveQuery.trim(),
      });
      setLiveTestResult({
        query: liveQuery,
        answer: res.content,
        citations: res.citations || [],
        sources: res.sources || [],
      });
      toast.success('Live query evaluated successfully');
      setLiveQuery('');
      await fetchLiveResults();
      await fetchMetrics();
    } catch (err) {
      console.error('Live test query failed:', err);
      toast.error(err.message || 'Live evaluation query failed');
    } finally {
      setIsTestingLive(false);
    }
  };

  // ── Map Benchmark Metrics ──
  const benchmarkMetricMap = useMemo(() => {
    const map = {};
    (metrics?.benchmark?.metrics || []).forEach((m) => {
      map[m.metric_name] = m;
    });
    return map;
  }, [metrics]);

  // ── Map Live Metrics ──
  const liveMetricMap = useMemo(() => {
    const map = {};
    (metrics?.live?.metrics || []).forEach((m) => {
      map[m.metric_name] = m;
    });
    return map;
  }, [metrics]);

  const latestRun = summary?.latest_run;
  const isRunComplete = latestRun?.status === 'completed' || (latestRun?.completed && latestRun?.completed >= 290);
  const totalQuestions = summary?.total_questions ?? 290;

  return (
    <div className="space-y-10 pb-16">
      {/* ── TOP HEADER / CONTROLS ── */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-4 p-5 rounded-2xl bg-white/[0.03] border border-border">
        <div>
          <h1 className="text-lg font-bold text-white tracking-wide flex items-center gap-2.5">
            <BarChart3 className="w-5 h-5 text-primary" /> Evaluation Dashboard
          </h1>
          <p className="text-xs text-muted mt-0.5">
            Deterministic RAG evaluation across benchmark dataset and live production queries.
          </p>
        </div>

        <div className="flex items-center gap-2.5">
          <button
            onClick={handleStartBenchmark}
            disabled={isStartingBenchmark}
            className="flex items-center gap-1.5 px-3.5 py-1.5 rounded-xl text-xs font-medium text-white gradient-btn shadow-sm hover:opacity-90 disabled:opacity-50 transition-all"
          >
            <Play className="w-3.5 h-3.5" />
            {isStartingBenchmark ? 'Starting...' : 'Run Benchmark'}
          </button>

          <button
            onClick={() => {
              fetchSummary();
              fetchMetrics();
              fetchLiveResults();
            }}
            className="flex items-center gap-1.5 px-3 py-1.5 rounded-xl text-xs text-secondary-text bg-white/[0.04] border border-border hover:text-white hover:border-primary/30 transition-all"
            title="Refresh all metrics"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${summaryLoading || metricsLoading || liveLoading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
        </div>
      </div>

      {/* =========================================================================
          SECTION 1: BENCHMARK EVALUATION
          ========================================================================= */}
      <section className="space-y-6">
        {/* Section Header */}
        <div className="border-b border-border pb-3">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
            <div>
              <h2 className="text-base font-bold text-white tracking-wide uppercase flex items-center gap-2">
                <Database className="w-4 h-4 text-primary" /> Benchmark Evaluation
              </h2>
              <p className="text-xs text-muted">
                Complete benchmark dataset containing exactly 290 test questions evaluated through the real RAG pipeline.
              </p>
            </div>
            <div className="flex items-center gap-2">
              <span
                className={`text-xs px-2.5 py-1 rounded-full font-medium ${
                  isRunComplete
                    ? 'bg-success/15 text-success border border-success/30'
                    : latestRun?.status === 'running'
                    ? 'bg-primary/15 text-primary border border-primary/30 animate-pulse'
                    : 'bg-glow/15 text-glow border border-glow/30'
                }`}
              >
                Status: {latestRun?.status || (isRunComplete ? 'Completed' : 'Ready')}
              </span>
            </div>
          </div>
        </div>

        {/* Benchmark Run Summary Stats Banner */}
          <div className="grid grid-cols-2 sm:grid-cols-4 gap-4">
          <div className="benchmark-summary-card p-4 rounded-2xl border">
            <span className="text-[10px] uppercase tracking-wider text-muted block mb-1">Total Questions</span>
            <p className="text-xl font-bold text-white">
              {summaryLoading ? (
                <span className="inline-block w-8 h-6 bg-white/[0.06] rounded animate-pulse" />
              ) : (
                <CountUp value={totalQuestions} />
              )}
            </p>
          </div>

          <div className="benchmark-summary-card p-4 rounded-2xl border">
            <span className="text-[10px] uppercase tracking-wider text-muted block mb-1">Completed</span>
            <p className="text-xl font-bold text-success">
              {summaryLoading ? (
                <span className="inline-block w-8 h-6 bg-white/[0.06] rounded animate-pulse" />
              ) : (
                <CountUp value={latestRun?.completed ?? summary?.completed ?? summary?.evaluated ?? 290} />
              )}
            </p>
          </div>

          <div className="benchmark-summary-card p-4 rounded-2xl border">
            <span className="text-[10px] uppercase tracking-wider text-muted block mb-1">With Reference</span>
            <p className="text-xl font-bold text-white" title="Questions that have a reference answer, including unreviewed ones.">
              {summaryLoading ? (
                <span className="inline-block w-8 h-6 bg-white/[0.06] rounded animate-pulse" />
              ) : (
                <CountUp value={summary?.with_reference ?? 0} />
              )}
            </p>
          </div>

          <div className="benchmark-summary-card p-4 rounded-2xl border">
            <span className="text-[10px] uppercase tracking-wider text-muted block mb-1">Human-approved</span>
            <p className="text-xl font-bold text-white" title="Reference answers a person has approved. Machine-generated references do not count.">
              {summaryLoading ? (
                <span className="inline-block w-8 h-6 bg-white/[0.06] rounded animate-pulse" />
              ) : (
                <CountUp value={summary?.human_approved ?? 0} />
              )}
            </p>
          </div>

          <div className="benchmark-summary-card p-4 rounded-2xl border">
            <span className="text-[10px] uppercase tracking-wider text-muted block mb-1">Failed</span>
            <p className="text-xl font-bold text-error">
              {summaryLoading ? (
                <span className="inline-block w-8 h-6 bg-white/[0.06] rounded animate-pulse" />
              ) : (
                <CountUp value={latestRun?.failed ?? summary?.failed ?? 0} />
              )}
            </p>
          </div>

          <div className="benchmark-summary-card p-4 rounded-2xl border">
            <span className="text-[10px] uppercase tracking-wider text-muted block mb-1">Not Answerable (N/A)</span>
            <p className="text-xl font-bold text-glow" title="Genuinely unanswerable from corpus (e.g. Q120)">
              {summaryLoading ? (
                <span className="inline-block w-8 h-6 bg-white/[0.06] rounded animate-pulse" />
              ) : (
                <CountUp value={summary?.not_answerable ?? 1} />
              )}
            </p>
          </div>
        </div>

        {/* Aggregate Benchmark Metrics Section (Exactly 6 Cards) */}
        <div>
          <div className="flex items-center justify-between mb-3">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-muted flex items-center gap-1.5">
              <Activity className="w-3.5 h-3.5 text-primary" /> Benchmark Aggregate Metrics
            </h3>
            <span className="text-[11px] text-muted">
              Aggregate evaluation across all 290 benchmark test questions
            </span>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-5">
            <BenchmarkMetricCard
              metricName="faithfulness"
              metricData={benchmarkMetricMap.faithfulness}
              isLoading={metricsLoading}
              totalQuestions={totalQuestions}
            />
            <BenchmarkMetricCard
              metricName="answer_relevancy"
              metricData={benchmarkMetricMap.answer_relevancy}
              isLoading={metricsLoading}
              totalQuestions={totalQuestions}
            />
            <BenchmarkMetricCard
              metricName="context_precision"
              metricData={benchmarkMetricMap.context_precision}
              isLoading={metricsLoading}
              totalQuestions={totalQuestions}
            />
            <BenchmarkMetricCard
              metricName="context_recall"
              metricData={benchmarkMetricMap.context_recall}
              isLoading={metricsLoading}
              totalQuestions={totalQuestions}
            />
            <BenchmarkMetricCard
              metricName="citation_correctness"
              metricData={benchmarkMetricMap.citation_correctness}
              isLoading={metricsLoading}
              totalQuestions={totalQuestions}
            />
            <BenchmarkMetricCard
              metricName="response_latency"
              metricData={benchmarkMetricMap.response_latency}
              isLoading={metricsLoading}
              isLatency={true}
              totalQuestions={totalQuestions}
            />
          </div>
        </div>
      </section>

      {/* =========================================================================
          SECTION 2: LIVE EVALUATION
          ========================================================================= */}
      <section className="space-y-6 pt-4 border-t border-border">
        {/* Section Header */}
        <div className="border-b border-border pb-3">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2">
            <div>
              <h2 className="text-base font-bold text-white tracking-wide uppercase flex items-center gap-2">
                <Sparkles className="w-4 h-4 text-glow" /> Live Evaluation
              </h2>
              <p className="text-xs text-muted">
                Evaluates real user queries submitted through the application with reference-free scoring.
              </p>
            </div>
            <div>
              <span className="text-xs px-2.5 py-1 rounded-full font-medium bg-glow/15 text-glow border border-glow/30">
                Live Records: {liveTotal}
              </span>
            </div>
          </div>
        </div>

        {/* Live Evaluation Interactive Test Box */}
        <div className="p-5 rounded-2xl bg-white/[0.03] border border-border space-y-4">
          <h3 className="text-xs font-semibold uppercase tracking-wider text-muted flex items-center gap-1.5">
            <Send className="w-3.5 h-3.5 text-primary" /> Test Live Query Evaluation
          </h3>
          <form onSubmit={handleRunLiveTest} className="flex gap-2">
            <input
              type="text"
              value={liveQuery}
              onChange={(e) => setLiveQuery(e.target.value)}
              placeholder="Enter a query to run through RAG and evaluate live (e.g. 'What is the leave policy?')..."
              className="flex-1 glass-input rounded-xl px-3.5 py-2 text-xs text-white placeholder-muted focus:outline-none focus:border-primary/40"
            />
            <button
              type="submit"
              disabled={isTestingLive || !liveQuery.trim()}
              className="flex items-center gap-1.5 px-4 py-2 rounded-xl text-xs font-medium text-white gradient-btn shadow-sm hover:opacity-90 disabled:opacity-50 transition-all whitespace-nowrap"
            >
              {isTestingLive ? <RefreshCw className="w-3.5 h-3.5 animate-spin" /> : <Play className="w-3.5 h-3.5" />}
              {isTestingLive ? 'Evaluating...' : 'Evaluate Query'}
            </button>
          </form>

          {/* Live Test Immediate Output */}
          {liveTestResult && (
            <div className="p-4 rounded-xl bg-white/[0.04] border border-primary/30 space-y-2 mt-3">
              <div className="flex items-center justify-between">
                <span className="text-xs font-semibold text-primary">Live Response Generated</span>
                <button
                  onClick={() => setLiveTestResult(null)}
                  className="text-xs text-muted hover:text-white"
                >
                  Clear
                </button>
              </div>
              <p className="text-xs text-white whitespace-pre-wrap">{liveTestResult.answer}</p>
              {liveTestResult.citations?.length > 0 && (
                <div className="flex flex-wrap gap-1 pt-1 border-t border-border/40">
                  <span className="text-[10px] text-muted">Citations:</span>
                  {liveTestResult.citations.map((c, i) => (
                    <span key={i} className="text-[10px] px-2 py-0.5 rounded bg-white/[0.06] text-secondary-text">
                      {typeof c === 'string' ? c : c.documentName || c.filename || 'source'}
                    </span>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>

        {/* Latest Live Evaluation Metrics */}
        <div>
          <h3 className="text-xs font-semibold uppercase tracking-wider text-muted mb-3 flex items-center gap-1.5">
            <Activity className="w-3.5 h-3.5 text-glow" /> Latest Live Evaluation Metrics
          </h3>
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-3 gap-4">
            {/* Faithfulness */}
            <div className="p-4 rounded-2xl bg-white/[0.04] border border-border">
              <span className="text-xs font-semibold uppercase tracking-wider text-muted block mb-1">
                Faithfulness
              </span>
              <p className="text-2xl font-bold text-white mb-1">
                {liveMetricMap.faithfulness?.average_score !== undefined && liveMetricMap.faithfulness?.average_score !== null
                  ? `${(liveMetricMap.faithfulness.average_score * 100).toFixed(1)}%`
                  : '—'}
              </p>
              <p className="text-[11px] text-muted">Measures factual consistency of live answers against retrieved contexts.</p>
            </div>

            {/* Answer Relevancy */}
            <div className="p-4 rounded-2xl bg-white/[0.04] border border-border">
              <span className="text-xs font-semibold uppercase tracking-wider text-muted block mb-1">
                Answer Relevancy
              </span>
              <p className="text-2xl font-bold text-white mb-1">
                {liveMetricMap.answer_relevancy?.average_score !== undefined && liveMetricMap.answer_relevancy?.average_score !== null
                  ? `${(liveMetricMap.answer_relevancy.average_score * 100).toFixed(1)}%`
                  : '—'}
              </p>
              <p className="text-[11px] text-muted">Measures how well the live answer addresses the user query scope.</p>
            </div>

            {/* Context Precision */}
            <div className="p-4 rounded-2xl bg-white/[0.04] border border-border">
              <span className="text-xs font-semibold uppercase tracking-wider text-muted block mb-1">
                Context Precision
              </span>
              <p className="text-2xl font-bold text-white mb-1">
                {liveMetricMap.context_precision?.average_score !== undefined && liveMetricMap.context_precision?.average_score !== null
                  ? `${(liveMetricMap.context_precision.average_score * 100).toFixed(1)}%`
                  : '—'}
              </p>
              <p className="text-[11px] text-muted">Measures relevance of retrieved chunks for live user queries.</p>
            </div>

            {/* Context Recall (N/A for live queries without reference ground truth) */}
            <div className="p-4 rounded-2xl bg-white/[0.04] border border-border">
              <div className="flex items-center justify-between mb-1">
                <span className="text-xs font-semibold uppercase tracking-wider text-muted">
                  Context Recall
                </span>
                <span className="text-[10px] px-1.5 py-0.5 rounded bg-glow/10 text-glow" title="Context Recall requires a predefined ground-truth reference and is not applicable to live queries.">
                  Reference N/A
                </span>
              </div>
              <p className="text-2xl font-bold text-muted mb-1">N/A</p>
              <p className="text-[11px] text-muted" title="Context Recall requires a predefined ground-truth reference and is not applicable to live queries.">
                Reference answer N/A (unsupervised live user queries have no predefined ground truth).
              </p>
            </div>

            {/* Citation Correctness */}
            <div className="p-4 rounded-2xl bg-white/[0.04] border border-border">
              <span className="text-xs font-semibold uppercase tracking-wider text-muted block mb-1">
                Citation Correctness
              </span>
              <p className="text-2xl font-bold text-white mb-1">
                {liveMetricMap.citation_correctness?.average_score !== undefined && liveMetricMap.citation_correctness?.average_score !== null
                  ? `${(liveMetricMap.citation_correctness.average_score * 100).toFixed(1)}%`
                  : '—'}
              </p>
              <p className="text-[11px] text-muted">Measures correctness of sources cited in live answers.</p>
            </div>

            {/* Response Latency */}
            <div className="p-4 rounded-2xl bg-white/[0.04] border border-border">
              <span className="text-xs font-semibold uppercase tracking-wider text-muted block mb-1">
                Response Latency
              </span>
              <p className="text-2xl font-bold text-white mb-1">
                {liveMetricMap.response_latency?.average_score !== undefined && liveMetricMap.response_latency?.average_score !== null
                  ? `${Math.round(liveMetricMap.response_latency.average_score)} ms`
                  : '—'}
              </p>
              <p className="text-[11px] text-muted">Measures latency of live RAG queries.</p>
            </div>
          </div>
        </div>

        {/* Recent Live Evaluation Queries Table */}
        <div className="p-5 rounded-2xl bg-white/[0.03] border border-border space-y-4">
          <div className="flex items-center justify-between border-b border-border pb-3">
            <div>
              <h3 className="text-sm font-semibold text-white uppercase tracking-wider flex items-center gap-2">
                <Clock className="w-4 h-4 text-glow" /> Recent Live Evaluation Records
              </h3>
              <p className="text-xs text-muted">
                Recent user questions evaluated live in production.
              </p>
            </div>
            <span className="text-xs text-secondary-text">
              {liveResults.length} records
            </span>
          </div>

          <div className="overflow-x-auto rounded-xl border border-border">
            <table className="w-full text-left border-collapse text-xs">
              <thead>
                <tr className="border-b border-border bg-white/[0.02] text-muted uppercase text-[10px] tracking-wider">
                  <th className="py-3 px-3 min-w-[220px]">Query</th>
                  <th className="py-3 px-3 min-w-[200px]">Answer</th>
                  <th className="py-3 px-3 w-24 text-center">Faithfulness</th>
                  <th className="py-3 px-3 w-24 text-center">Relevancy</th>
                  <th className="py-3 px-3 w-24 text-center">Precision</th>
                  <th className="py-3 px-3 w-24 text-center">Recall</th>
                  <th className="py-3 px-3 w-24 text-center">Citation</th>
                  <th className="py-3 px-3 w-20 text-right">Latency</th>
                  <th className="py-3 px-3 w-20 text-center">Status</th>
                  <th className="py-3 px-3 w-16 text-center">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/60">
                {liveLoading ? (
                  <tr>
                    <td colSpan={10} className="py-8 text-center text-muted">
                      <div className="flex flex-col items-center justify-center space-y-2">
                        <RefreshCw className="w-5 h-5 text-primary animate-spin" />
                        <span className="text-xs">Loading live records…</span>
                      </div>
                    </td>
                  </tr>
                ) : liveResults.length === 0 ? (
                  <tr>
                    <td colSpan={10} className="py-8 text-center text-muted">
                      No live evaluation records logged yet. Enter a query above to evaluate.
                    </td>
                  </tr>
                ) : (
                  liveResults.map((item) => {
                    const itemMetrics = {};
                    (item.metrics || []).forEach((m) => {
                      itemMetrics[m.metric_name || m.name] = m;
                    });

                    const renderLiveScore = (mName) => {
                      if (mName === 'context_recall') {
                        return <span className="text-muted text-[10px] italic">N/A</span>;
                      }
                      const m = itemMetrics[mName];
                      if (!m) return <span className="text-muted">—</span>;
                      if (m.status === 'not_applicable') {
                        return <span className="text-muted text-[10px] italic">N/A</span>;
                      }
                      if (m.score === null || m.score === undefined) {
                        return <span className="text-muted">—</span>;
                      }
                      const pct = (m.score * 100).toFixed(0);
                      const color = m.score >= 0.8 ? 'text-success' : m.score >= 0.5 ? 'text-glow' : 'text-secondary';
                      return <span className={`font-semibold ${color}`}>{pct}%</span>;
                    };

                    return (
                      <tr key={item.record_id || item.id} className="hover:bg-white/[0.02] transition-colors">
                        <td className="py-2.5 px-3 text-white font-medium max-w-[240px]">
                          <p className="line-clamp-2" title={item.query || item.question}>
                            {item.query || item.question}
                          </p>
                        </td>
                        <td className="py-2.5 px-3 text-secondary-text max-w-[240px]">
                          <p className="line-clamp-2" title={item.answer}>
                            {item.answer}
                          </p>
                        </td>
                        <td className="py-2.5 px-3 text-center">{renderLiveScore('faithfulness')}</td>
                        <td className="py-2.5 px-3 text-center">{renderLiveScore('answer_relevancy')}</td>
                        <td className="py-2.5 px-3 text-center">{renderLiveScore('context_precision')}</td>
                        <td className="py-2.5 px-3 text-center">
                          <span className="text-muted text-[10px] italic" title="Reference answer N/A (unsupervised live user queries have no predefined ground truth)">
                            N/A
                          </span>
                        </td>
                        <td className="py-2.5 px-3 text-center">{renderLiveScore('citation_correctness')}</td>
                        <td className="py-2.5 px-3 text-right font-mono text-muted">
                          {item.response_latency_ms || item.latency_ms ? `${Math.round(item.response_latency_ms || item.latency_ms)} ms` : '—'}
                        </td>
                        <td className="py-2.5 px-3 text-center">
                          <span className="px-2 py-0.5 rounded-full text-[10px] font-medium bg-success/15 text-success capitalize">
                            {item.status || 'completed'}
                          </span>
                        </td>
                        <td className="py-2.5 px-3 text-center">
                          <button
                            onClick={() => {
                              setSelectedLiveRecord(item);
                              setShowLiveDetailModal(true);
                            }}
                            className="p-1 rounded-lg text-muted hover:text-white hover:bg-white/[0.06] transition-colors"
                            title="Inspect live record"
                          >
                            <Eye className="w-3.5 h-3.5" />
                          </button>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          </div>
        </div>
      </section>

      {/* ── LIVE RECORD DETAIL MODAL ── */}
      <AnimatePresence>
        {showLiveDetailModal && selectedLiveRecord && (
          <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-black/80 backdrop-blur-sm">
            <motion.div
              initial={{ opacity: 0, scale: 0.95 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={{ opacity: 0, scale: 0.95 }}
              className="w-full max-w-3xl max-h-[85vh] overflow-y-auto glass-card rounded-2xl border border-border p-6 space-y-5 bg-surface text-white"
            >
              <div className="flex items-center justify-between border-b border-border pb-3">
                <div className="flex items-center gap-2">
                  <span className="font-mono text-primary font-bold">
                    {selectedLiveRecord.record_id || selectedLiveRecord.id}
                  </span>
                  <span className="text-xs px-2.5 py-0.5 rounded-full bg-primary/10 text-primary capitalize">
                    Live Evaluation
                  </span>
                </div>
                <button
                  onClick={() => {
                    setShowLiveDetailModal(false);
                    setSelectedLiveRecord(null);
                  }}
                  className="p-1.5 rounded-lg text-muted hover:text-white hover:bg-white/10"
                >
                  <XCircle className="w-5 h-5" />
                </button>
              </div>

              {/* Query */}
              <div>
                <h4 className="text-[10px] uppercase font-bold tracking-wider text-muted mb-1">
                  User Query
                </h4>
                <p className="text-sm font-medium text-white bg-white/[0.02] p-3 rounded-xl border border-border">
                  {selectedLiveRecord.query || selectedLiveRecord.question}
                </p>
              </div>

              {/* Generated Answer */}
              <div>
                <h4 className="text-[10px] uppercase font-bold tracking-wider text-muted mb-1">
                  Generated RAG Answer
                </h4>
                <div className="text-xs text-secondary-text bg-white/[0.02] p-3 rounded-xl border border-border min-h-[90px] whitespace-pre-wrap">
                  {selectedLiveRecord.answer || selectedLiveRecord.generated_answer || (
                    <span className="text-muted italic">No generated answer recorded</span>
                  )}
                </div>
              </div>

              {/* Metrics Breakdown */}
              <div>
                <h4 className="text-[10px] uppercase font-bold tracking-wider text-muted mb-2">
                  Evaluation Metric Scores
                </h4>
                <div className="grid grid-cols-2 sm:grid-cols-3 gap-2">
                  {(selectedLiveRecord.metrics || selectedLiveRecord.metric_results || []).map((m, i) => {
                    const isLat = (m.metric_name || m.name) === 'response_latency';
                    let scoreText = '—';
                    if (m.status === 'not_applicable') scoreText = 'N/A';
                    else if (m.score !== null && m.score !== undefined) {
                      scoreText = isLat ? `${Math.round(m.score)} ms` : `${(m.score * 100).toFixed(1)}%`;
                    }
                    return (
                      <div key={i} className="p-2.5 rounded-xl bg-white/[0.02] border border-border">
                        <span className="text-[10px] text-muted block capitalize">
                          {(m.metric_name || m.name || '').replace(/_/g, ' ')}
                        </span>
                        <span className="text-sm font-bold text-white block mt-0.5">{scoreText}</span>
                        {m.explanation && (
                          <span className="text-[9px] text-muted block mt-1 line-clamp-2" title={m.explanation}>
                            {m.explanation}
                          </span>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Sources & Citations */}
              <div className="space-y-2">
                <h4 className="text-[10px] uppercase font-bold tracking-wider text-muted">
                  Retrieved Contexts & Citations
                </h4>
                {selectedLiveRecord.citations?.length > 0 && (
                  <div className="flex flex-wrap gap-1.5 mb-2">
                    {selectedLiveRecord.citations.map((c, idx) => (
                      <span
                        key={idx}
                        className="text-[10px] px-2 py-0.5 rounded bg-primary/15 text-primary border border-primary/20"
                      >
                        {typeof c === 'string' ? c : c.documentName || c.filename || 'source'}
                      </span>
                    ))}
                  </div>
                )}
                {selectedLiveRecord.contexts?.length > 0 ? (
                  <div className="max-h-40 overflow-y-auto space-y-1.5 p-2 rounded-xl bg-black/40 border border-border">
                    {selectedLiveRecord.contexts.map((ctx, idx) => (
                      <div key={idx} className="text-[11px] text-secondary-text bg-white/[0.02] p-2 rounded border border-border/40 whitespace-pre-wrap">
                        {ctx}
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-xs text-muted italic">No retrieved contexts captured.</p>
                )}
              </div>
            </motion.div>
          </div>
        )}
      </AnimatePresence>
    </div>
  );
};

export default EvaluationTab;
