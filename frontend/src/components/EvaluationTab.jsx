import { useState, useEffect, useCallback, useMemo, useRef, memo } from 'react';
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
import {
  adminEvaluationSummary,
  adminEvaluationMetrics,
  adminEvaluationLiveResults,
  adminEvaluationLiveResult,
  adminStartBenchmark,
  adminBenchmarkStatus,
  adminBenchmarkRuns,
  sendWorkspaceMessage,
} from '../services/api';

const RUN_STATUS_META = {
  running: { label: 'Running', className: 'bg-primary/15 text-primary border-primary/30 animate-pulse' },
  completed: { label: 'Completed', className: 'bg-success/15 text-success border-success/30' },
  completed_with_failures: { label: 'Partially completed', className: 'bg-glow/15 text-glow border-glow/30' },
  failed: { label: 'Failed', className: 'bg-error/15 text-error border-error/30' },
  interrupted: { label: 'Cancelled', className: 'bg-error/15 text-error border-error/30' },
  cancelled: { label: 'Cancelled', className: 'bg-error/15 text-error border-error/30' },
};

const runStatusMeta = (status) => (
  RUN_STATUS_META[status] || {
    label: status ? status.replace(/_/g, ' ') : 'Ready',
    className: 'bg-glow/15 text-glow border-glow/30',
  }
);

const isTerminalRunStatus = (status) => (
  ['completed', 'completed_with_failures', 'failed', 'interrupted', 'cancelled'].includes(status)
);

const isAbortError = (err) => (
  err?.name === 'AbortError' || err?.name === 'CanceledError' || err?.code === 'ERR_CANCELED'
);

const formatTimestamp = (value) => {
  if (!value) return '—';
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? value : date.toLocaleString();
};

const LiveResultRow = memo(({ item, onInspect }) => {
  const itemMetrics = {};
  (item.metrics || []).forEach((metric) => {
    itemMetrics[metric.metric_name || metric.name] = metric;
  });

  const renderScore = (metricName) => {
    if (metricName === 'context_recall') {
      return <span className="text-muted text-[0.8125rem] italic">N/A</span>;
    }
    const metric = itemMetrics[metricName];
    if (!metric) return <span className="text-muted">—</span>;
    if (metric.status === 'not_applicable') {
      return <span className="text-muted text-[0.8125rem] italic">N/A</span>;
    }
    if (metric.score === null || metric.score === undefined) {
      return <span className="text-muted">—</span>;
    }
    const pct = (metric.score * 100).toFixed(0);
    const color = metric.score >= 0.8 ? 'text-success' : metric.score >= 0.5 ? 'text-glow' : 'text-secondary';
    return <span className={`font-semibold tabular-nums ${color}`}>{pct}%</span>;
  };

  const latency = item.response_latency_ms || item.latency_ms;

  return (
    <tr className="hover:bg-white/[0.02] transition-colors">
      <td className="py-3.5 px-4 text-white font-medium min-w-[220px] max-w-[340px]">
        <p className="line-clamp-2 text-[0.9375rem] leading-snug" title={item.query || item.question}>
          {item.query || item.question}
        </p>
      </td>
      <td className="py-3.5 px-4 text-secondary-text min-w-[240px] max-w-[380px]">
        <p className="line-clamp-2 text-[0.9375rem] leading-snug" title={item.answer}>
          {item.answer}
        </p>
      </td>
      <td className="py-3.5 px-4 text-center">{renderScore('faithfulness')}</td>
      <td className="py-3.5 px-4 text-center">{renderScore('answer_relevancy')}</td>
      <td className="py-3.5 px-4 text-center">{renderScore('context_precision')}</td>
      <td className="py-3.5 px-4 text-center">
        <span className="text-muted text-[0.8125rem] italic" title="Reference answer N/A (unsupervised live user queries have no predefined ground truth)">
          N/A
        </span>
      </td>
      <td className="py-3.5 px-4 text-center">{renderScore('citation_correctness')}</td>
      <td className="py-3.5 px-4 text-right font-mono text-sm text-muted whitespace-nowrap">
        {latency ? `${Math.round(latency)} ms` : '—'}
      </td>
      <td className="py-3.5 px-4 text-center">
        <span className="px-3 py-1 rounded-full text-[0.8125rem] font-medium bg-success/15 text-success capitalize">
          {item.status || 'completed'}
        </span>
      </td>
      <td className="py-3.5 px-4 text-center">
        <button
          onClick={() => onInspect(item)}
          className="p-2 rounded-lg text-muted hover:text-white hover:bg-white/[0.06] transition-colors"
          title="Inspect live record"
        >
          <Eye className="w-4 h-4" />
        </button>
      </td>
    </tr>
  );
});

const EvaluationTab = () => {
  // ── Independent Component Loading States ──
  const [summary, setSummary] = useState(null);
  const [summaryLoading, setSummaryLoading] = useState(true);
  const [metrics, setMetrics] = useState(null);
  const [metricsLoading, setMetricsLoading] = useState(true);
  const [isStartingBenchmark, setIsStartingBenchmark] = useState(false);
  const [runs, setRuns] = useState([]);
  const [runsLoading, setRunsLoading] = useState(true);
  const [runsTotal, setRunsTotal] = useState(0);
  const [historyLimit, setHistoryLimit] = useState(10);
  const [viewRunId, setViewRunId] = useState(null);
  const [liveProgress, setLiveProgress] = useState(null);
  const [liveDetailLoading, setLiveDetailLoading] = useState(false);

  // ── Live Evaluation State ──
  const [liveResults, setLiveResults] = useState([]);
  const [showAllLiveResults, setShowAllLiveResults] = useState(false);
  const [liveTotal, setLiveTotal] = useState(0);
  const [liveLoading, setLiveLoading] = useState(true);
  const [liveQuery, setLiveQuery] = useState('');
  const [isTestingLive, setIsTestingLive] = useState(false);
  const [liveTestResult, setLiveTestResult] = useState(null);
  const summaryRequest = useRef({ seq: 0, controller: null });
  const metricsRequest = useRef({ seq: 0, controller: null });
  const runsRequest = useRef({ seq: 0, controller: null });
  const liveRequest = useRef({ seq: 0, controller: null });
  const progressRequest = useRef({ seq: 0, controller: null });
  const historyLimitRef = useRef(10);
  const lastTerminalRunRef = useRef(null);

  // ── Live Record Detail Modal ──
  const [selectedLiveRecord, setSelectedLiveRecord] = useState(null);
  const [showLiveDetailModal, setShowLiveDetailModal] = useState(false);

  // ── Fetch Overview Summary (Asynchronous) ──
  const fetchSummary = useCallback(async (runId = null, { silent = false } = {}) => {
    const request = summaryRequest.current;
    const seq = ++request.seq;
    request.controller?.abort();
    const controller = new AbortController();
    request.controller = controller;
    if (!silent) setSummaryLoading(true);
    try {
      const data = await adminEvaluationSummary(runId, { signal: controller.signal });
      if (seq === summaryRequest.current.seq) setSummary(data);
    } catch (err) {
      if (seq === summaryRequest.current.seq && !isAbortError(err)) {
        console.error('Failed to load evaluation summary:', err);
      }
    } finally {
      if (seq === summaryRequest.current.seq && !silent) setSummaryLoading(false);
    }
  }, []);

  // ── Fetch Aggregate Metrics (Asynchronous) ──
  const fetchMetrics = useCallback(async (runId = null, { silent = false } = {}) => {
    const request = metricsRequest.current;
    const seq = ++request.seq;
    request.controller?.abort();
    const controller = new AbortController();
    request.controller = controller;
    if (!silent) setMetricsLoading(true);
    try {
      const data = await adminEvaluationMetrics(runId, { signal: controller.signal });
      if (seq === metricsRequest.current.seq) setMetrics(data);
    } catch (err) {
      if (seq === metricsRequest.current.seq && !isAbortError(err)) {
        console.error('Failed to load evaluation metrics:', err);
      }
    } finally {
      if (seq === metricsRequest.current.seq && !silent) setMetricsLoading(false);
    }
  }, []);

  // ── Fetch Persisted Benchmark Runs (Asynchronous) ──
  const fetchRuns = useCallback(async ({ silent = false, limit = historyLimitRef.current } = {}) => {
    const request = runsRequest.current;
    const seq = ++request.seq;
    request.controller?.abort();
    const controller = new AbortController();
    request.controller = controller;
    if (!silent) setRunsLoading(true);
    try {
      const data = await adminBenchmarkRuns({ limit, signal: controller.signal });
      if (seq === runsRequest.current.seq) {
        const list = Array.isArray(data?.runs) ? data.runs : [];
        setRuns(list);
        setRunsTotal(Number.isFinite(data?.total) ? data.total : list.length);
      }
    } catch (err) {
      if (seq === runsRequest.current.seq && !isAbortError(err)) {
        console.error('Failed to load benchmark runs:', err);
      }
    } finally {
      if (seq === runsRequest.current.seq && !silent) setRunsLoading(false);
    }
  }, []);

  // ── Fetch Live Results (Asynchronous) ──
  const fetchLiveResults = useCallback(async () => {
    const request = liveRequest.current;
    const seq = ++request.seq;
    request.controller?.abort();
    const controller = new AbortController();
    request.controller = controller;
    setLiveLoading(true);
    try {
      const data = await adminEvaluationLiveResults(50, { signal: controller.signal });
      if (seq === liveRequest.current.seq) {
        setLiveResults(data?.live_results || []);
        setLiveTotal(data?.live_total || data?.live_results?.length || 0);
      }
    } catch (err) {
      if (seq === liveRequest.current.seq && !isAbortError(err)) {
        console.error('Failed to load live results:', err);
      }
    } finally {
      if (seq === liveRequest.current.seq) setLiveLoading(false);
    }
  }, []);

  // ── Abort In-Flight Reads When the Tab Unmounts ──
  const cancelPendingRequests = useCallback(() => {
    [summaryRequest, metricsRequest, runsRequest, liveRequest, progressRequest].forEach((request) => {
      request.current.seq += 1;
      request.current.controller?.abort();
      request.current.controller = null;
    });
  }, []);

  // ── Initial Non-Blocking Asynchronous Load ──
  useEffect(() => {
    // Fetch independent sections in parallel without blocking the page shell.
    fetchSummary();
    fetchMetrics();
    fetchRuns();
    fetchLiveResults();
    return cancelPendingRequests;
  }, [fetchSummary, fetchMetrics, fetchRuns, fetchLiveResults, cancelPendingRequests]);

  const handleLoadMoreRuns = useCallback(() => {
    const nextLimit = historyLimit + 10;
    historyLimitRef.current = nextLimit;
    setHistoryLimit(nextLimit);
    fetchRuns({ limit: nextLimit });
  }, [historyLimit, fetchRuns]);

  // ── Follow a Running Benchmark With Its Lightweight Progress Endpoint ──
  const activeRunId = runs.find((run) => run.status === 'running')?.run_id
    || (summary?.latest_run?.status === 'running' ? summary.latest_run.run_id : null);
  useEffect(() => {
    if (!activeRunId) return undefined;
    let cancelled = false;

    const pollProgress = async () => {
      const request = progressRequest.current;
      const seq = ++request.seq;
      request.controller?.abort();
      const controller = new AbortController();
      request.controller = controller;
      try {
        const data = await adminBenchmarkStatus(activeRunId, { includeSummary: false, signal: controller.signal });
        if (cancelled || seq !== progressRequest.current.seq || !data || data.error) return;
        setLiveProgress(data);
        setRuns((previous) => previous.map((run) => (
          run.run_id === activeRunId ? { ...run, ...data } : run
        )));
        if (isTerminalRunStatus(data.status) && lastTerminalRunRef.current !== activeRunId) {
          lastTerminalRunRef.current = activeRunId;
          fetchSummary(viewRunId);
          fetchMetrics(viewRunId);
          fetchRuns();
        }
      } catch (err) {
        if (!isAbortError(err)) console.error('Failed to load benchmark progress:', err);
      }
    };

    pollProgress();
    const timer = setInterval(pollProgress, 5000);
    return () => {
      cancelled = true;
      clearInterval(timer);
      progressRequest.current.controller?.abort();
    };
  }, [activeRunId, viewRunId, fetchSummary, fetchMetrics, fetchRuns]);

  // ── View a Persisted Historical Run ──
  const handleSelectRun = useCallback((runId) => {
    setViewRunId(runId);
    fetchSummary(runId);
    fetchMetrics(runId);
  }, [fetchSummary, fetchMetrics]);

  const handleShowLatest = useCallback(() => {
    setViewRunId(null);
    fetchSummary();
    fetchMetrics();
  }, [fetchSummary, fetchMetrics]);

  // ── Start / Resume Benchmark ──
  const handleStartBenchmark = async () => {
    setIsStartingBenchmark(true);
    try {
      const res = await adminStartBenchmark();
      if (res.error) {
        toast.error(res.error);
      } else {
        toast.success(res.resumed ? 'Benchmark resumed' : 'Benchmark started');
        setViewRunId(null);
        setLiveProgress(null);
        lastTerminalRunRef.current = null;
        fetchSummary();
        fetchMetrics();
        fetchRuns();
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
      await fetchMetrics(viewRunId);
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

  const handleInspectLiveRecord = useCallback(async (item) => {
    setSelectedLiveRecord(item);
    setShowLiveDetailModal(true);
    if (!item?.contexts?.length && !item?.retrieved_contexts?.length) {
      const recordId = item?.record_id || item?.id;
      if (!recordId) return;
      setLiveDetailLoading(true);
      try {
        const detail = await adminEvaluationLiveResult(recordId);
        setSelectedLiveRecord((previous) => {
          const previousId = previous?.record_id || previous?.id;
          return previousId === recordId ? detail : previous;
        });
      } catch (err) {
        if (!isAbortError(err)) toast.error('Could not load live record details');
      } finally {
        setLiveDetailLoading(false);
      }
    }
  }, []);

  const totalQuestions = summary?.total_questions ?? 300;
  const latestRun = useMemo(() => {
    const base = summary?.latest_run || null;
    if (liveProgress && (!base || liveProgress.run_id === base.run_id)) {
      return { ...(base || {}), ...liveProgress };
    }
    return base;
  }, [summary, liveProgress]);
  const latestCompletedRun = summary?.latest_completed_run;
  const savedRunCount = runsTotal || runs.length;
  const isRunning = runs.some((run) => run.status === 'running') || latestRun?.status === 'running';
  const isViewingSavedRun = Boolean(viewRunId);
  const isRunComplete = ['completed', 'completed_with_failures'].includes(latestRun?.status)
    || Boolean(latestRun?.completed && latestRun?.completed >= totalQuestions);
  const progressTotal = latestRun?.total ?? totalQuestions;
  const progressDone = latestRun?.progress ?? latestRun?.completed ?? 0;
  const progressPercent = progressTotal ? Math.min(100, Math.round((progressDone / progressTotal) * 100)) : 0;
  const queuedCount = latestRun?.queued ?? latestRun?.pending
    ?? Math.max(0, progressTotal - (latestRun?.completed ?? 0) - (latestRun?.failed ?? 0) - (latestRun?.running ?? 0));
  const runningCount = latestRun?.running ?? 0;
  const failedCount = latestRun?.failed ?? 0;
  const latestStatusMeta = runStatusMeta(latestRun?.status);
  const visibleLiveResults = showAllLiveResults ? liveResults : liveResults.slice(0, 5);
  const benchmarkMetricRows = [
    ['Faithfulness', 'faithfulness'], ['Answer relevancy', 'answer_relevancy'],
    ['Context precision', 'context_precision'], ['Context recall', 'context_recall'],
    ['Citation correctness', 'citation_correctness'], ['Response latency', 'response_latency'],
  ].map(([label, key]) => {
    const metric = benchmarkMetricMap[key];
    const score = metric?.average_score;
    return {
      label,
      value: score == null ? (!metric?.computed_count && metric?.not_applicable_count ? 'N/A' : '—')
        : key === 'response_latency' ? `${(score / 1000).toFixed(2)} s` : `${(score * 100).toFixed(1)}%`,
      percent: score == null || key === 'response_latency' ? null : Math.max(0, Math.min(100, score * 100)),
    };
  });
  const liveMetricRows = [
    { label: 'Faithfulness', key: 'faithfulness', note: 'Answer grounded in retrieved context' },
    { label: 'Answer relevancy', key: 'answer_relevancy', note: 'Response addresses the question' },
    { label: 'Context precision', key: 'context_precision', note: 'Retrieved passages are relevant' },
    { label: 'Context recall', key: 'context_recall', note: 'Reference scoring unavailable for live queries', na: true },
    { label: 'Citation correctness', key: 'citation_correctness', note: 'Sources support the answer' },
    { label: 'Response latency', key: 'response_latency', note: 'End-to-end response time', latency: true },
  ].map((row) => {
    const score = liveMetricMap[row.key]?.average_score;
    return {
      ...row,
      value: row.na ? 'N/A' : score == null ? '—' : row.latency ? `${Math.round(score)} ms` : `${(score * 100).toFixed(1)}%`,
      percent: score == null || row.na || row.latency ? null : Math.max(0, Math.min(100, score * 100)),
    };
  });

  return (
    <div className="evaluation-dashboard space-y-8 pb-12">
      {/* ── TOP HEADER / CONTROLS ── */}
      <div className="evaluation-page-header flex flex-col md:flex-row md:items-center justify-between gap-4">
        <div>
          <h1 className="text-[1.75rem] sm:text-[2rem] font-semibold text-white tracking-tight flex items-center gap-3">
            <BarChart3 className="w-6 h-6 text-primary shrink-0" /> Evaluation Dashboard
          </h1>
          <p className="text-[0.9375rem] sm:text-base text-muted mt-1.5 leading-relaxed">
            Deterministic RAG evaluation across benchmark dataset and live production queries.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <button
            onClick={handleStartBenchmark}
            disabled={isStartingBenchmark || isRunning}
            title={isRunning ? 'A benchmark run is already in progress' : 'Start or resume the benchmark'}
            className="flex items-center gap-2 px-5 py-2.5 rounded-xl text-[0.9375rem] font-medium text-white gradient-btn shadow-sm hover:opacity-90 disabled:opacity-50 transition-all"
          >
            <Play className="w-4 h-4" />
            {isStartingBenchmark ? 'Starting...' : isRunning ? 'Benchmark Running' : 'Run Benchmark'}
          </button>

          <button
            onClick={() => {
              fetchSummary(viewRunId);
              fetchMetrics(viewRunId);
              fetchRuns();
              fetchLiveResults();
            }}
            className="flex items-center gap-2 px-4 py-2.5 rounded-xl text-[0.9375rem] font-medium text-secondary-text bg-white/[0.04] border border-border hover:text-white hover:border-primary/30 transition-all"
            title="Refresh all metrics"
          >
            <RefreshCw className={`w-4 h-4 ${summaryLoading || metricsLoading || liveLoading ? 'animate-spin' : ''}`} />
            Refresh
          </button>
        </div>
      </div>

      {/* =========================================================================
          SECTION 1: BENCHMARK EVALUATION
          ========================================================================= */}
      <section className="evaluation-section evaluation-benchmark-section space-y-6">
        <div className="evaluation-benchmark-heading flex flex-wrap items-end justify-between gap-4">
          <div>
            <p className="micro-label mb-1.5">Quality control · Benchmark</p>
            <h2 className="text-[1.375rem] sm:text-2xl font-semibold tracking-tight text-white flex items-center gap-2.5">
              <Database className="w-5 h-5 text-primary shrink-0" /> Evaluation overview
            </h2>
            <p className="text-[0.9375rem] text-muted mt-1">A live view of benchmark coverage and run health across {totalQuestions} questions.</p>
          </div>
          <span className={`text-sm px-3.5 py-1.5 rounded-full font-medium border ${latestStatusMeta.className}`}>
            <span className="inline-block w-2 h-2 rounded-full bg-current mr-2 align-middle" />
            {latestRun?.status ? latestStatusMeta.label : (isRunComplete ? 'Completed' : 'Ready')}
          </span>
        </div>

        <div className="benchmark-overview-layout">
          <div className="benchmark-progress-panel">
            <div className="flex items-start justify-between gap-4">
              <div>
                <p className="micro-label">Run progress</p>
                <div className="flex items-baseline gap-2.5 mt-3">
                  <span className="text-4xl sm:text-[2.75rem] font-semibold tracking-[-0.04em] text-white tabular-nums leading-none">{latestRun?.completed ?? latestCompletedRun?.completed ?? summary?.completed ?? summary?.evaluated ?? 0}</span>
                  <span className="text-base text-muted">/ {progressTotal} complete</span>
                </div>
              </div>
              <Activity className="w-5 h-5 text-glow opacity-80" />
            </div>
            <div className="benchmark-progress-track mt-5">
              <div className="benchmark-progress-fill" style={{ width: `${progressPercent}%` }} />
            </div>
            <div className="flex flex-wrap justify-between gap-x-6 gap-y-1.5 mt-3 text-sm text-muted">
              <span>{progressPercent}% complete</span>
              <span><b className="text-secondary-text">{queuedCount}</b> queued <span className="mx-1.5 opacity-40">/</span> <b className="text-primary">{runningCount}</b> running <span className="mx-1.5 opacity-40">/</span> <b className="text-error">{failedCount}</b> failed</span>
            </div>
            {latestRun && <p className="mt-5 text-[0.8125rem] text-muted truncate" title={latestRun.run_id}>{latestRun.run_id} <span className="mx-1.5 opacity-40">·</span> Started {formatTimestamp(latestRun.started_at)}</p>}
            {isViewingSavedRun && (
              <div className="mt-4 flex flex-wrap items-center justify-between gap-3 rounded-xl border border-border/20 bg-white/[0.025] px-4 py-3">
                <span className="text-sm text-secondary-text">Viewing saved run <span className="font-mono text-white">{viewRunId}</span></span>
                <button onClick={handleShowLatest} className="text-sm font-medium text-secondary-text hover:text-white">Back to latest</button>
              </div>
            )}
          </div>

          <div className="benchmark-coverage-panel">
            <p className="micro-label mb-3.5">Dataset coverage</p>
            <div className="benchmark-coverage-grid">
              <div><span>With reference</span><strong>{summaryLoading ? '—' : (summary?.with_reference ?? 0)}</strong></div>
              <div><span>Human approved</span><strong>{summaryLoading ? '—' : (summary?.human_approved ?? 0)}</strong></div>
              <div><span>No reference</span><strong>{summaryLoading ? '—' : (summary?.without_ground_truth ?? 0)}</strong></div>
              <div><span>Failed</span><strong className="text-error">{latestRun?.failed ?? summary?.failed ?? 0}</strong></div>
            </div>
          </div>
        </div>

        <div className="pt-2">
          <div className="flex flex-wrap items-center justify-between gap-3 mb-4">
            <h3 className="text-[1.0625rem] sm:text-[1.125rem] font-semibold tracking-tight text-white flex items-center gap-2">
              <Activity className="w-4 h-4 text-primary" /> Benchmark Aggregate Metrics
            </h3>
            <span className="text-[0.8125rem] text-muted">
              {metrics?.selected_run_id
                ? <>Saved results from run <span className="font-mono text-secondary-text">{metrics.selected_run_id}</span></>
                : 'Aggregate evaluation across the benchmark dataset'}
            </span>
          </div>

          {!runsLoading && savedRunCount === 0 && (
            <div className="mb-4 p-4 rounded-xl border border-border bg-white/[0.02] text-[0.9375rem] text-muted">
              No benchmark results have been saved yet. Run the benchmark to create the first durable run.
            </div>
          )}

          <div className="evaluation-metric-board benchmark-metric-board">
            {benchmarkMetricRows.map((metric) => (
              <div className="evaluation-metric-row" key={metric.label}>
                <span className="evaluation-metric-name">{metric.label}</span>
                <div className="evaluation-metric-track">{metric.percent !== null && <span style={{ width: `${metric.percent}%` }} />}</div>
                <strong>{metricsLoading ? '—' : metric.value}</strong>
              </div>
            ))}
          </div>
        </div>
      </section>

      {/* =========================================================================
          SECTION 2: LIVE EVALUATION
          ========================================================================= */}
      <section className="evaluation-section evaluation-live-section space-y-6">
        {/* Section Header */}
        <div className="border-b border-border pb-4">
          <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-3">
            <div>
              <h2 className="text-[1.375rem] sm:text-2xl font-semibold text-white tracking-tight flex items-center gap-2.5">
                <Sparkles className="w-5 h-5 text-glow shrink-0" /> Live Evaluation
              </h2>
              <p className="text-[0.9375rem] text-muted mt-1 leading-relaxed">
                Evaluates real user queries submitted through the application with reference-free scoring.
              </p>
            </div>
            <div>
              <span className="inline-flex text-sm px-3.5 py-1.5 rounded-full font-medium bg-glow/15 text-glow border border-glow/30">
                Live Records: {liveTotal}
              </span>
            </div>
          </div>
        </div>

        {/* Live Evaluation Interactive Test Box */}
        <div className="evaluation-query-card py-5 space-y-4">
          <h3 className="text-[1.0625rem] sm:text-[1.125rem] font-semibold tracking-tight text-white flex items-center gap-2">
            <Send className="w-4 h-4 text-primary" /> Test Live Query Evaluation
          </h3>
          <form onSubmit={handleRunLiveTest} className="flex flex-col sm:flex-row gap-3">
            <input
              type="text"
              value={liveQuery}
              onChange={(e) => setLiveQuery(e.target.value)}
              placeholder="Enter a query to run through RAG and evaluate live (e.g. 'What is the leave policy?')..."
              className="flex-1 glass-input rounded-xl px-4 py-3.5 text-[0.9375rem] text-white placeholder-muted focus:outline-none focus:border-primary/40"
            />
            <button
              type="submit"
              disabled={isTestingLive || !liveQuery.trim()}
              className="flex items-center justify-center gap-2 px-5 py-3.5 rounded-xl text-[0.9375rem] font-medium text-white gradient-btn shadow-sm hover:opacity-90 disabled:opacity-50 transition-all whitespace-nowrap"
            >
              {isTestingLive ? <RefreshCw className="w-4 h-4 animate-spin" /> : <Play className="w-4 h-4" />}
              {isTestingLive ? 'Evaluating...' : 'Evaluate Query'}
            </button>
          </form>

          {/* Live Test Immediate Output */}
          {liveTestResult && (
            <div className="p-5 rounded-xl bg-white/[0.04] border border-primary/30 space-y-3 mt-4">
              <div className="flex items-center justify-between gap-3">
                <span className="text-sm font-semibold text-primary">Live Response Generated</span>
                <button
                  onClick={() => setLiveTestResult(null)}
                  className="text-sm text-muted hover:text-white"
                >
                  Clear
                </button>
              </div>
              <p className="text-[0.9375rem] leading-relaxed text-white whitespace-pre-wrap">{liveTestResult.answer}</p>
              {liveTestResult.citations?.length > 0 && (
                <div className="flex flex-wrap items-center gap-2 pt-3 border-t border-border/40">
                  <span className="text-[0.8125rem] text-muted">Citations:</span>
                  {liveTestResult.citations.map((c, i) => (
                    <span key={i} className="text-[0.8125rem] px-2.5 py-1 rounded-md bg-white/[0.06] text-secondary-text">
                      {typeof c === 'string' ? c : c.documentName || c.filename || 'source'}
                    </span>
                  ))}
                </div>
              )}
            </div>
          )}
        </div>

        {/* Latest Live Evaluation Metrics */}
        <div className="evaluation-live-metrics">
          <div className="flex flex-wrap items-center justify-between gap-4 mb-4">
          <h3 className="text-[1.0625rem] sm:text-[1.125rem] font-semibold tracking-tight text-white flex items-center gap-2">
            <Activity className="w-4 h-4 text-glow" /> Latest Live Evaluation Metrics
          </h3>
          <span className="text-[0.8125rem] text-muted">Rolling averages across recent live runs</span>
          </div>
          <div className="evaluation-metric-board live-metric-board">
            {liveMetricRows.map((metric) => (
              <div className="evaluation-live-metric-row" key={metric.key} title={metric.note}>
                <div className="evaluation-live-metric-copy"><span>{metric.label}</span><small>{metric.note}</small></div>
                <div className="evaluation-metric-track">{metric.percent !== null && <span style={{ width: `${metric.percent}%` }} />}</div>
                <strong>{metricsLoading ? '—' : metric.value}</strong>
              </div>
            ))}
          </div>
        </div>

        {/* Recent Live Evaluation Queries Table */}
        <div className="evaluation-records space-y-5">
          <div className="flex flex-wrap items-center justify-between gap-3 border-b border-border pb-4">
            <div>
              <h3 className="text-[1.125rem] font-semibold text-white tracking-tight flex items-center gap-2">
                <Clock className="w-5 h-5 text-glow" /> Recent Live Evaluation Records
              </h3>
              <p className="text-[0.875rem] text-muted mt-1">
                Recent user questions evaluated live in production.
              </p>
            </div>
            <div className="flex items-center gap-3.5">
              <span className="text-sm text-secondary-text">{Math.min(visibleLiveResults.length, liveResults.length)} of {liveResults.length} records</span>
              {liveResults.length > 5 && <button type="button" onClick={() => setShowAllLiveResults((show) => !show)} className="ghost-btn rounded-xl px-4 py-2 text-sm font-medium">{showAllLiveResults ? 'See less' : 'See more'}</button>}
            </div>
          </div>

          <div
            tabIndex={0}
            role="region"
            aria-label="Recent live evaluation records"
            className="evaluation-records-table overflow-x-auto"
          >
            <table className="w-full text-left border-collapse text-[0.9375rem]">
              <thead>
                <tr className="border-b border-border bg-white/[0.02] text-muted uppercase text-[0.8125rem] tracking-wider">
                  <th className="py-3.5 px-4 min-w-[220px]">Query</th>
                  <th className="py-3.5 px-4 min-w-[240px]">Answer</th>
                  <th className="py-3.5 px-4 text-center whitespace-nowrap">Faithfulness</th>
                  <th className="py-3.5 px-4 text-center whitespace-nowrap">Relevancy</th>
                  <th className="py-3.5 px-4 text-center whitespace-nowrap">Precision</th>
                  <th className="py-3.5 px-4 text-center whitespace-nowrap">Recall</th>
                  <th className="py-3.5 px-4 text-center whitespace-nowrap">Citation</th>
                  <th className="py-3.5 px-4 text-right whitespace-nowrap">Latency</th>
                  <th className="py-3.5 px-4 text-center whitespace-nowrap">Status</th>
                  <th className="py-3.5 px-4 text-center whitespace-nowrap">Action</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-border/60">
                {liveLoading ? (
                  <tr>
                    <td colSpan={10} className="py-10 text-center text-muted">
                      <div className="flex flex-col items-center justify-center space-y-2.5">
                        <RefreshCw className="w-5 h-5 text-primary animate-spin" />
                        <span className="text-[0.9375rem]">Loading live records…</span>
                      </div>
                    </td>
                  </tr>
                ) : liveResults.length === 0 ? (
                  <tr>
                    <td colSpan={10} className="py-10 text-center text-muted text-[0.9375rem]">
                      No live evaluation records logged yet. Enter a query above to evaluate.
                    </td>
                  </tr>
                ) : (
                  visibleLiveResults.map((item) => (
                    <LiveResultRow
                      key={item.record_id || item.id}
                      item={item}
                      onInspect={handleInspectLiveRecord}
                    />
                  ))
                )}
              </tbody>
            </table>
          </div>
        </div>
      </section>

      {/* ── LIVE RECORD DETAIL MODAL ── */}
      <AnimatePresence>
        {showLiveDetailModal && selectedLiveRecord && (
          <div className="fixed inset-0 z-50 flex items-center justify-center p-4 sm:p-6 bg-black/80 backdrop-blur-sm">
            <motion.div
              initial={{ opacity: 0, scale: 0.95 }}
              animate={{ opacity: 1, scale: 1 }}
              exit={{ opacity: 0, scale: 0.95 }}
              className="w-full max-w-4xl max-h-[88vh] overflow-y-auto glass-card rounded-2xl border border-border p-6 sm:p-8 space-y-6 bg-surface text-white"
            >
              <div className="flex items-center justify-between gap-3 border-b border-border pb-4">
                <div className="flex flex-wrap items-center gap-3">
                  <span className="font-mono text-[1.0625rem] text-primary font-semibold">
                    {selectedLiveRecord.record_id || selectedLiveRecord.id}
                  </span>
                  <span className="text-[0.8125rem] font-medium px-3 py-1 rounded-full bg-primary/10 text-primary capitalize">
                    Live Evaluation
                  </span>
                </div>
                <button
                  onClick={() => {
                    setShowLiveDetailModal(false);
                    setSelectedLiveRecord(null);
                  }}
                  className="p-2 rounded-lg text-muted hover:text-white hover:bg-white/10"
                >
                  <XCircle className="w-5 h-5" />
                </button>
              </div>

              {/* Query */}
              <div>
                <h4 className="text-sm font-semibold text-secondary-text mb-2">
                  User Query
                </h4>
                <p className="text-base font-medium text-white bg-white/[0.02] p-4 rounded-xl border border-border leading-relaxed">
                  {selectedLiveRecord.query || selectedLiveRecord.question}
                </p>
              </div>

              {/* Generated Answer */}
              <div>
                <h4 className="text-sm font-semibold text-secondary-text mb-2">
                  Generated RAG Answer
                </h4>
                <div className="text-[0.9375rem] leading-relaxed text-secondary-text bg-white/[0.02] p-4 rounded-xl border border-border min-h-[110px] whitespace-pre-wrap">
                  {selectedLiveRecord.answer || selectedLiveRecord.generated_answer || (
                    <span className="text-muted italic">No generated answer recorded</span>
                  )}
                </div>
              </div>

              {/* Metrics Breakdown */}
              <div>
                <h4 className="text-sm font-semibold text-secondary-text mb-3">
                  Evaluation Metric Scores
                </h4>
                <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-3">
                  {(selectedLiveRecord.metrics || selectedLiveRecord.metric_results || []).map((m, i) => {
                    const isLat = (m.metric_name || m.name) === 'response_latency';
                    let scoreText = '—';
                    if (m.status === 'not_applicable') scoreText = 'N/A';
                    else if (m.score !== null && m.score !== undefined) {
                      scoreText = isLat ? `${Math.round(m.score)} ms` : `${(m.score * 100).toFixed(1)}%`;
                    }
                    return (
                      <div key={i} className="p-4 rounded-xl bg-white/[0.02] border border-border">
                        <span className="text-[0.8125rem] font-medium text-muted block capitalize">
                          {(m.metric_name || m.name || '').replace(/_/g, ' ')}
                        </span>
                        <span className="text-xl font-semibold text-white block mt-1 tabular-nums">{scoreText}</span>
                        {m.explanation && (
                          <span className="text-[0.8125rem] text-muted block mt-1.5 leading-snug line-clamp-3" title={m.explanation}>
                            {m.explanation}
                          </span>
                        )}
                      </div>
                    );
                  })}
                </div>
              </div>

              {/* Sources & Citations */}
              <div className="space-y-2.5">
                <h4 className="text-sm font-semibold text-secondary-text">
                  Retrieved Contexts & Citations
                </h4>
                {selectedLiveRecord.citations?.length > 0 && (
                  <div className="flex flex-wrap gap-2 mb-2">
                    {selectedLiveRecord.citations.map((c, idx) => (
                      <span
                        key={idx}
                        className="text-[0.8125rem] px-2.5 py-1 rounded-md bg-primary/15 text-primary border border-primary/20"
                      >
                        {typeof c === 'string' ? c : c.documentName || c.filename || 'source'}
                      </span>
                    ))}
                  </div>
                )}
                {liveDetailLoading ? (
                  <div className="flex items-center gap-2 text-sm text-muted">
                    <RefreshCw className="w-4 h-4 animate-spin" />
                    Loading retrieved contexts…
                  </div>
                ) : selectedLiveRecord.contexts?.length > 0 ? (
                  <div className="max-h-64 overflow-y-auto space-y-2 p-3 rounded-xl bg-black/40 border border-border">
                    {selectedLiveRecord.contexts.map((ctx, idx) => (
                      <div key={idx} className="text-sm leading-relaxed text-secondary-text bg-white/[0.02] p-3.5 rounded-lg border border-border/40 whitespace-pre-wrap">
                        {ctx}
                      </div>
                    ))}
                  </div>
                ) : (
                  <p className="text-sm text-muted italic">No retrieved contexts captured.</p>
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
