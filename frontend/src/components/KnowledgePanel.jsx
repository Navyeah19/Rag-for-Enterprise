import { useState, useCallback, useEffect, useRef, useMemo } from 'react';
import {
  Database,
  Layers,
  Clock,
  CheckCircle2,
  AlertCircle,
  Loader2,
  Plus,
  RefreshCw,
  Trash2,
  FileText,
  UploadCloud,
  ChevronDown,
  ChevronUp,
  Search,
  X,
} from 'lucide-react';
import toast from 'react-hot-toast';
import {
  kbListDocuments,
  kbGetStats,
  kbStartIndexJob,
  kbGetIndexJob,
  kbAddDocument,
  kbReplaceDocument,
  kbRemoveDocument,
  kbReindexDocument,
  kbGetHealth,
  kbGetVersions,
  kbGetSyncStatus,
  kbRunSync,
  kbFileUrl,
  kbGetDocumentChunks,
} from '../services/api';
import { formatFileSize } from '../hooks/useUploads';
import CountUp from './CountUp';
import ChunkDetailsList from './ChunkDetailsList';

const SUPPORTED_ACCEPT = '.pdf,.docx,.txt,.csv,.xlsx,.pptx,.md,.rst,.py,.pyw,.js,.jsx,.mjs,.cjs,.ts,.tsx,.java,.kt,.kts,.scala,.c,.h,.cc,.cpp,.hpp,.cxx,.hxx,.cs,.go,.rs,.php,.rb,.swift,.dart,.lua,.r,.sh,.bash,.zsh,.ps1,.bat,.cmd,.sql,.pl,.pm,.ex,.exs,.erl,.hrl,.clj,.cljs,.groovy,.gradle,.vue,.svelte,.json,.jsonl,.yaml,.yml,.toml,.ini,.cfg,.conf,.xml,.properties,.env.example,.dockerfile,.png,.jpg,.jpeg,.webp';

const IMAGE_EXTENSIONS = ['.png', '.jpg', '.jpeg', '.webp', '.gif'];

const getFileTypeBadge = (filename, sourceType) => {
  const parts = String(filename || '').split('.');
  if (parts.length > 1) {
    const ext = parts.pop().trim().toUpperCase();
    if (ext && ext.length <= 8) return ext;
  }
  return sourceType ? String(sourceType).toUpperCase() : 'FILE';
};

const StatusChip = ({ label, ok }) => (
  <span
    className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[0.8125rem] font-medium ${
      ok ? 'bg-success/10 text-success border border-success/20' : 'bg-white/[0.05] text-muted border border-border'
    }`}
  >
    {ok ? <CheckCircle2 className="w-3 h-3" /> : <AlertCircle className="w-3 h-3" />}
    {label}
  </span>
);

const CategoryBadge = ({ category }) => (
  <span className="inline-flex items-center px-2 py-0.5 rounded-md text-[0.8125rem] text-secondary-text bg-white/[0.05] border border-border">
    {category || 'Other'}
  </span>
);

const StatCard = ({ icon: Icon, label, value, loading }) => (
  <div className="p-4 rounded-xl bg-white/[0.04] border border-border">
    <div className="flex items-center gap-2 mb-1.5">
      <Icon className="w-4 h-4 text-primary shrink-0" />
      <span className="text-[0.8125rem] font-medium text-muted truncate">{label}</span>
    </div>
    {loading ? (
      <div className="h-7 w-16 shimmer rounded-md mt-1" />
    ) : (
      <p className="text-2xl font-semibold text-white tabular-nums">
        <CountUp value={value ?? '—'} />
      </p>
    )}
  </div>
);

const DocumentRow = ({
  document,
  onRemove,
  onReplace,
  onReindex,
  busy,
}) => {
  const fileInputRef = useRef(null);
  const [expanded, setExpanded] = useState(false);
  const [chunkData, setChunkData] = useState(null);
  const [chunksLoading, setChunksLoading] = useState(false);
  const [chunksError, setChunksError] = useState('');

  const isIndexed = document.status === 'indexed';
  const isPending = document.status === 'pending';
  const isImage = IMAGE_EXTENSIONS.some((ext) =>
    (document.filename || '').toLowerCase().endsWith(ext)
  );
  const visionOk = document.vision_status === 'ok';
  const ocrOk = document.ocr_status === 'ok';
  const fileType = getFileTypeBadge(document.filename, document.source_type);
  const chunkCount = Number(document.chunk_count ?? 0);

  const loadChunks = useCallback(async () => {
    setChunksLoading(true);
    setChunksError('');
    try {
      const data = await kbGetDocumentChunks(document.filename);
      setChunkData(data);
    } catch (error) {
      setChunksError(error.message || 'Failed to load chunks.');
    } finally {
      setChunksLoading(false);
    }
  }, [document.filename]);

  const handleToggleExpand = () => {
    const next = !expanded;
    setExpanded(next);
    if (next && !chunkData && !chunksLoading) {
      loadChunks();
    }
  };

  return (
    <div className="rounded-xl bg-white/[0.04] border border-border overflow-hidden">
      <div className="p-4 flex flex-col gap-3 lg:flex-row lg:items-center lg:justify-between">
        <div className="flex items-start gap-3 min-w-0 flex-1">
          {isImage ? (
            <img
              src={kbFileUrl(document.filename)}
              alt={document.filename}
              className="w-11 h-11 rounded-lg object-cover flex-shrink-0 cursor-pointer border border-border"
              onClick={() => window.open(kbFileUrl(document.filename), '_blank')}
              onError={(e) => {
                e.currentTarget.style.display = 'none';
              }}
            />
          ) : (
            <div className="w-11 h-11 rounded-lg bg-white/[0.05] border border-border flex items-center justify-center flex-shrink-0">
              <FileText className="w-5 h-5 text-primary" />
            </div>
          )}

          <div className="flex-1 min-w-0 space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-[0.9375rem] font-medium text-white break-words">{document.filename}</p>
              <span className="inline-flex items-center px-2 py-0.5 rounded-md text-[0.8125rem] font-medium text-white/90 bg-white/[0.08] border border-border">
                {fileType}
              </span>
              <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[0.8125rem] font-medium text-glow bg-white/[0.05] border border-border tabular-nums">
                <Layers className="w-3.5 h-3.5" />
                {chunkCount} {chunkCount === 1 ? 'chunk' : 'chunks'}
              </span>
              {isIndexed ? (
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[0.8125rem] font-medium bg-success/10 text-success border border-success/20">
                  <CheckCircle2 className="w-3.5 h-3.5" /> Indexed
                </span>
              ) : (
                <span
                  className={`inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[0.8125rem] font-medium border ${
                    document.status === 'failed'
                      ? 'bg-error/10 text-error border-error/25'
                      : 'bg-white/[0.05] text-glow border-border'
                  }`}
                >
                  <AlertCircle className="w-3.5 h-3.5" />
                  {isPending ? 'Pending' : document.status}
                </span>
              )}
            </div>

            <div className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-[0.8125rem] text-muted">
              <span>{formatFileSize(document.size)}</span>
              {document.source_type && <span>· {document.source_type}</span>}
              {document.indexed_at && (
                <span>· Indexed {new Date(document.indexed_at).toLocaleString()}</span>
              )}
            </div>

            <div className="flex items-center gap-1.5 flex-wrap">
              <CategoryBadge category={document.category} />
              {isImage && (
                <>
                  <StatusChip label={ocrOk ? 'OCR' : 'OCR N/A'} ok={ocrOk} />
                  <StatusChip label={visionOk ? 'Vision' : 'Vision N/A'} ok={visionOk} />
                </>
              )}
            </div>

            {(document.status === 'failed' || document.status === 'skipped') && document.error && (
              <p
                className={`text-[0.8125rem] leading-snug break-all ${
                  document.status === 'failed' ? 'text-error' : 'text-muted'
                }`}
              >
                {document.failed_stage ? `Stage ${document.failed_stage}: ` : ''}
                {document.error}
              </p>
            )}
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          <button
            type="button"
            onClick={handleToggleExpand}
            aria-expanded={expanded}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg text-[0.8125rem] font-medium text-white bg-white/[0.06] border border-border hover:border-primary/50 transition-colors"
          >
            <Layers className="w-3.5 h-3.5 text-glow" />
            <span>{expanded ? 'Hide chunks' : 'Details & chunks'}</span>
            {expanded ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
          </button>
          <button
            type="button"
            onClick={() => onReindex(document.filename)}
            disabled={busy}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg text-[0.8125rem] font-medium text-secondary-text bg-white/[0.04] border border-border hover:text-white hover:border-primary/40 transition-colors disabled:opacity-50"
          >
            <RefreshCw className="w-3.5 h-3.5" /> Re-index
          </button>
          <button
            type="button"
            onClick={() => fileInputRef.current?.click()}
            disabled={busy}
            className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg text-[0.8125rem] font-medium text-secondary-text bg-white/[0.04] border border-border hover:text-white hover:border-primary/40 transition-colors disabled:opacity-50"
          >
            <UploadCloud className="w-3.5 h-3.5" /> Replace
          </button>
          <button
            type="button"
            onClick={() => onRemove(document.filename)}
            disabled={busy}
            className="inline-flex items-center justify-center p-2 rounded-lg text-muted bg-white/[0.04] border border-border hover:text-error hover:border-error/40 transition-colors disabled:opacity-50"
            title="Remove document"
            aria-label={`Remove ${document.filename}`}
          >
            <Trash2 className="w-4 h-4" />
          </button>
          <input
            ref={fileInputRef}
            type="file"
            accept={SUPPORTED_ACCEPT}
            className="hidden"
            onChange={(e) => {
              const file = e.target.files?.[0];
              if (file) onReplace(document.filename, file);
              e.target.value = '';
            }}
          />
        </div>
      </div>

      {expanded && (
        <div className="border-t border-border bg-black/15 px-4 py-4 space-y-4">
          <div className="grid grid-cols-1 sm:grid-cols-2 lg:grid-cols-4 gap-3 text-[0.8125rem]">
            <div className="rounded-lg bg-white/[0.03] border border-border px-3 py-2">
              <p className="text-muted">File path</p>
              <p className="text-secondary-text break-all mt-0.5">{document.path || document.filename}</p>
            </div>
            <div className="rounded-lg bg-white/[0.03] border border-border px-3 py-2">
              <p className="text-muted">Content hash</p>
              <p className="font-mono text-secondary-text mt-0.5">
                {document.content_hash ? `${String(document.content_hash).slice(0, 16)}…` : '—'}
              </p>
            </div>
            <div className="rounded-lg bg-white/[0.03] border border-border px-3 py-2">
              <p className="text-muted">Last synced</p>
              <p className="text-secondary-text mt-0.5">
                {document.last_synced_at ? new Date(document.last_synced_at).toLocaleString() : '—'}
              </p>
            </div>
            <div className="rounded-lg bg-white/[0.03] border border-border px-3 py-2">
              <p className="text-muted">Status details</p>
              <p className="text-secondary-text mt-0.5 capitalize">
                {document.status || 'unknown'}
                {document.vision_model ? ` · ${document.vision_model}` : ''}
              </p>
            </div>
          </div>

          <ChunkDetailsList
            data={chunkData}
            loading={chunksLoading}
            error={chunksError}
            onRetry={loadChunks}
            onRefresh={loadChunks}
            emptyMessage="No indexed chunks are stored for this document yet. Run Re-index to generate chunks."
          />
        </div>
      )}
    </div>
  );
};

const KnowledgePanel = ({ onDocumentCountChange }) => {
  const [stats, setStats] = useState(null);
  const [statsLoading, setStatsLoading] = useState(true);
  const [documents, setDocuments] = useState([]);
  const [docsLoading, setDocsLoading] = useState(false);
  const [searchQuery, setSearchQuery] = useState('');
  const [indexStatus, setIndexStatus] = useState('idle');
  const [indexJob, setIndexJob] = useState(null);
  const [busyDocument, setBusyDocument] = useState(null);
  const [health, setHealth] = useState(null);
  const [versions, setVersions] = useState([]);
  const [showHistory, setShowHistory] = useState(false);
  const [showHealth, setShowHealth] = useState(false);
  const [syncStatus, setSyncStatus] = useState(null);
  const [syncing, setSyncing] = useState(false);
  const addFileInputRef = useRef(null);
  const pollRef = useRef(null);
  const statusMissesRef = useRef(0);

  const fetchStats = useCallback(async () => {
    setStatsLoading(true);
    try {
      const data = await kbGetStats();
      setStats(data);
    } catch (error) {
      toast.error(`Failed to load stats: ${error.message}`);
    } finally {
      setStatsLoading(false);
    }
  }, []);

  const fetchDocuments = useCallback(async () => {
    setDocsLoading(true);
    try {
      const data = await kbListDocuments();
      const list = data || [];
      setDocuments(list);
      onDocumentCountChange?.(list.length);
    } catch (error) {
      toast.error(`Failed to load documents: ${error.message}`);
    } finally {
      setDocsLoading(false);
    }
  }, [onDocumentCountChange]);

  const fetchSyncStatus = useCallback(async () => {
    try {
      const data = await kbGetSyncStatus();
      setSyncStatus(data);
    } catch {
      setSyncStatus(null);
    }
  }, []);

  const refreshAfterIndex = useCallback(async () => {
    await Promise.all([fetchStats(), fetchDocuments(), fetchSyncStatus()]);
  }, [fetchStats, fetchDocuments, fetchSyncStatus]);

  useEffect(() => {
    fetchStats();
    fetchDocuments();
    fetchSyncStatus();
    kbGetHealth()
      .then(setHealth)
      .catch(() => setHealth(null));
    kbGetVersions()
      .then((data) => setVersions(data || []))
      .catch(() => setVersions([]));
    kbGetIndexJob()
      .then((job) => {
        setIndexJob(job || null);
        if (job?.status && job.status !== 'idle') setIndexStatus(jobStatusToPanel(job.status));
      })
      .catch(() => setIndexJob(null));
  }, [fetchStats, fetchDocuments, fetchSyncStatus]);

  const jobStatusToPanel = (status) => {
    if (status === 'success') return 'success';
    if (status === 'partial') return 'partial';
    if (status === 'running') return 'indexing';
    if (status === 'failed') return 'error';
    return 'idle';
  };

  useEffect(() => {
    if (indexStatus !== 'indexing') return undefined;
    let cancelled = false;
    const tick = async () => {
      try {
        const job = await kbGetIndexJob();
        if (cancelled) return;
        statusMissesRef.current = 0;
        setIndexJob(job || null);
        if (job?.status !== 'running') {
          setIndexStatus(jobStatusToPanel(job?.status));
          await refreshAfterIndex();
          if (job?.status === 'success') toast.success(job.message || 'Knowledge base indexed');
          if (job?.status === 'partial') toast.error(`${job.message} See the failed documents below.`);
          if (job?.status === 'failed') toast.error(job.message || 'Indexing failed');
        }
      } catch (error) {
        if (cancelled) return;
        statusMissesRef.current += 1;
        if (statusMissesRef.current === 3) {
          setIndexStatus('unavailable');
          toast.error(`Still indexing, but progress cannot be read: ${error.message}`);
        }
      }
    };
    tick();
    pollRef.current = setInterval(tick, 2000);
    return () => {
      cancelled = true;
      if (pollRef.current) clearInterval(pollRef.current);
      pollRef.current = null;
    };
  }, [indexStatus, refreshAfterIndex]);

  const handleIndexAll = async () => {
    if (indexStatus === 'indexing') return;
    statusMissesRef.current = 0;
    setIndexStatus('indexing');
    try {
      const data = await kbStartIndexJob();
      if (!data?.accepted) {
        setIndexJob(data?.job || null);
        toast(data?.message || 'An indexing job is already running');
        return;
      }
      setIndexJob(data.job || null);
    } catch (error) {
      setIndexStatus('startFailed');
      toast.error(`Indexing failed to start: ${error.message}`);
    }
  };

  const handleAdd = async (files) => {
    const selected = Array.from(files || []);
    if (!selected.length) return;
    for (const file of selected) {
      try {
        const result = await kbAddDocument(file);
        toast.success(result.message || `${file.name} added`);
      } catch (error) {
        toast.error(`Failed to add ${file.name}: ${error.message}`);
      }
    }
    await fetchStats();
    await fetchDocuments();
  };

  const handleReplace = async (filename, file) => {
    setBusyDocument(filename);
    try {
      const result = await kbReplaceDocument(file);
      toast.success(result.message || `${filename} replaced`);
    } catch (error) {
      toast.error(`Failed to replace ${filename}: ${error.message}`);
    } finally {
      setBusyDocument(null);
    }
    await fetchStats();
    await fetchDocuments();
  };

  const handleRemove = async (filename) => {
    if (!window.confirm(`Remove "${filename}" from the knowledge base?`)) return;
    setBusyDocument(filename);
    try {
      const result = await kbRemoveDocument(filename);
      toast.success(result.message || `${filename} removed`);
    } catch (error) {
      toast.error(`Failed to remove ${filename}: ${error.message}`);
    } finally {
      setBusyDocument(null);
    }
    await fetchStats();
    await fetchDocuments();
  };

  const handleReindex = async (filename) => {
    setBusyDocument(filename);
    try {
      const result = await kbReindexDocument(filename);
      toast.success(result.message || `${filename} re-indexed`);
    } catch (error) {
      toast.error(`Failed to re-index ${filename}: ${error.message}`);
    } finally {
      setBusyDocument(null);
    }
    await fetchStats();
    await fetchDocuments();
  };

  const handleSync = async () => {
    setSyncing(true);
    try {
      const result = await kbRunSync();
      const { summary } = result;
      toast.success(
        `Sync complete: ${summary?.added ?? 0} added, ${summary?.updated ?? 0} updated, ${summary?.removed ?? 0} removed, ${summary?.skipped ?? 0} unchanged`
      );
    } catch (error) {
      toast.error(`Synchronization failed: ${error.message}`);
    } finally {
      setSyncing(false);
    }
    await fetchStats();
    await fetchDocuments();
    await fetchSyncStatus();
  };

  const statusConfig = {
    idle: { label: 'Ready', color: 'text-muted', icon: AlertCircle },
    indexing: { label: 'Indexing...', color: 'text-glow', icon: Loader2 },
    success: { label: 'Indexed', color: 'text-success', icon: CheckCircle2 },
    partial: { label: 'Partly Indexed', color: 'text-glow', icon: AlertCircle },
    error: { label: 'Index Failed', color: 'text-error', icon: AlertCircle },
    startFailed: { label: 'Could Not Start', color: 'text-error', icon: AlertCircle },
    unavailable: { label: 'Progress Unreadable', color: 'text-glow', icon: AlertCircle },
  };

  const status = statusConfig[indexStatus] || statusConfig.idle;
  const StatusIcon = status.icon;
  const failedDocuments = documents.filter((doc) => doc.status === 'failed');
  const skippedDocuments = documents.filter((doc) => doc.status === 'skipped');
  const jobRunning = indexStatus === 'indexing' && indexJob?.status === 'running';

  const filteredDocuments = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    if (!q) return documents;
    return documents.filter((doc) =>
      [doc.filename, doc.category, doc.source_type, doc.status]
        .filter(Boolean)
        .some((value) => String(value).toLowerCase().includes(q))
    );
  }, [documents, searchQuery]);

  return (
    <section className="w-full max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 py-6 space-y-6">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between border-b border-border pb-5">
        <div>
          <h2 className="text-[1.5rem] sm:text-[1.75rem] font-semibold text-white tracking-tight">
            Knowledge Base &amp; Chunks
          </h2>
          <p className="text-[0.9375rem] text-secondary-text mt-1">
            Inspect enterprise documents, indexing status, chunk counts, and extracted chunk text.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2.5 shrink-0">
          <button
            type="button"
            onClick={() => addFileInputRef.current?.click()}
            className="inline-flex items-center gap-2 px-4 py-2.5 text-sm font-medium gradient-btn rounded-xl text-white"
          >
            <Plus className="w-4 h-4" />
            Add Documents
          </button>
          <button
            type="button"
            onClick={handleSync}
            disabled={syncing}
            className="inline-flex items-center gap-2 px-4 py-2.5 text-sm font-medium rounded-xl bg-white/[0.05] border border-border text-white hover:border-primary/40 transition-colors disabled:opacity-50"
          >
            <RefreshCw className={`w-4 h-4 ${syncing ? 'animate-spin' : ''}`} />
            {syncing ? 'Syncing...' : 'Sync Now'}
          </button>
          <button
            type="button"
            onClick={handleIndexAll}
            disabled={indexStatus === 'indexing'}
            className="inline-flex items-center gap-2 px-4 py-2.5 text-sm font-medium rounded-xl bg-white/[0.05] border border-border text-white hover:border-primary/40 transition-colors disabled:opacity-50"
          >
            <Layers className={`w-4 h-4 ${indexStatus === 'indexing' ? 'animate-spin' : ''}`} />
            {indexStatus === 'indexing' ? 'Indexing...' : 'Re-index All Documents'}
          </button>
          <input
            ref={addFileInputRef}
            type="file"
            accept={SUPPORTED_ACCEPT}
            multiple
            className="hidden"
            onChange={(e) => {
              handleAdd(e.target.files);
              e.target.value = '';
            }}
          />
        </div>
      </div>

      <div className="grid grid-cols-2 sm:grid-cols-3 lg:grid-cols-6 gap-3">
        <StatCard icon={Database} label="Documents" value={stats?.total_documents} loading={statsLoading} />
        <StatCard icon={Layers} label="Chunks" value={stats?.total_chunks} loading={statsLoading} />
        <StatCard icon={CheckCircle2} label="Indexed" value={stats?.indexed_documents} loading={statsLoading} />
        <StatCard icon={AlertCircle} label="Pending" value={stats?.pending_documents} loading={statsLoading} />
        <StatCard icon={AlertCircle} label="Failed" value={stats?.failed_documents} loading={statsLoading} />
        <StatCard icon={AlertCircle} label="Skipped" value={stats?.skipped_documents} loading={statsLoading} />
      </div>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-4">
        <div className="p-5 rounded-xl bg-white/[0.04] border border-border space-y-3">
          <div className="flex items-center justify-between gap-2">
            <p className="text-[0.8125rem] font-semibold uppercase tracking-[0.08em] text-muted">Index Status</p>
            {stats?.last_updated && (
              <span className="flex items-center gap-1.5 text-[0.8125rem] text-muted">
                <Clock className="w-3.5 h-3.5 shrink-0" />
                {new Date(stats.last_updated).toLocaleString()}
              </span>
            )}
          </div>
          <div className="flex items-center gap-2 flex-wrap">
            <StatusIcon
              className={`w-4 h-4 ${status.color} ${indexStatus === 'indexing' ? 'animate-spin' : ''}`}
            />
            <span
              className={`text-[0.9375rem] font-medium ${status.color}`}
              data-testid="index-status"
              aria-live="polite"
            >
              {status.label}
            </span>
            {indexJob?.total > 0 && (
              <span className="text-[0.8125rem] text-muted ml-auto" aria-live="polite">
                {indexJob.processed} of {indexJob.total}
                {indexJob.current_document ? ` · ${indexJob.current_document}` : ''}
              </span>
            )}
          </div>
          {indexJob?.message && (
            <p className="text-sm text-secondary-text">{indexJob.message}</p>
          )}
          {jobRunning && indexJob?.total > 0 && (
            <div
              className="h-1.5 rounded-full bg-white/[0.06] overflow-hidden"
              role="progressbar"
              aria-valuemin={0}
              aria-valuemax={indexJob.total}
              aria-valuenow={indexJob.processed}
            >
              <div
                className="h-full bg-primary transition-all"
                style={{ width: `${Math.round((indexJob.processed / indexJob.total) * 100)}%` }}
              />
            </div>
          )}
          {!jobRunning && failedDocuments.length > 0 && (
            <div className="rounded-lg border border-error/30 bg-error/[0.06] p-3 space-y-1.5">
              <p className="text-[0.8125rem] font-semibold uppercase tracking-[0.08em] text-error">
                {failedDocuments.length} failed
              </p>
              <ul className="space-y-1.5 max-h-36 overflow-y-auto">
                {failedDocuments.map((doc) => (
                  <li key={doc.filename} className="text-[0.8125rem] leading-snug">
                    <span className="text-white break-all">{doc.filename}</span>
                    {doc.failed_stage && (
                      <span className="text-muted"> · stage: {doc.failed_stage}</span>
                    )}
                    {doc.error && (
                      <p className="text-secondary-text break-all">{doc.error}</p>
                    )}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {!jobRunning && skippedDocuments.length > 0 && (
            <p className="text-[0.8125rem] text-muted leading-snug">
              {skippedDocuments.length} skipped: no indexable content (empty files or nothing
              extractable).
            </p>
          )}
        </div>

        <div className="p-5 rounded-xl bg-white/[0.04] border border-border space-y-3">
          <div className="flex items-center justify-between gap-2">
            <p className="text-[0.8125rem] font-semibold uppercase tracking-[0.08em] text-muted">Auto Sync</p>
            {syncStatus?.last_check_at && (
              <span className="text-[0.8125rem] text-muted">
                Checked {new Date(syncStatus.last_check_at).toLocaleString()}
              </span>
            )}
          </div>
          {syncStatus ? (
            <div className="grid grid-cols-2 sm:grid-cols-3 gap-2.5 text-sm text-secondary-text">
              <span>On disk: <b className="text-white tabular-nums">{syncStatus.on_disk ?? 0}</b></span>
              <span>Registered: <b className="text-white tabular-nums">{syncStatus.registered ?? 0}</b></span>
              <span className={syncStatus.added?.length ? 'text-glow' : ''}>New: {syncStatus.added?.length ?? 0}</span>
              <span className={syncStatus.modified?.length ? 'text-glow' : ''}>Modified: {syncStatus.modified?.length ?? 0}</span>
              <span className={syncStatus.deleted?.length ? 'text-error' : ''}>Deleted: {syncStatus.deleted?.length ?? 0}</span>
              <span className="text-muted">Changes: {syncStatus.needs_sync ? 'Yes' : 'None'}</span>
            </div>
          ) : (
            <p className="text-sm text-muted">Sync status unavailable.</p>
          )}
          <div className="flex flex-wrap gap-2 pt-1">
            {health && (
              <button
                type="button"
                onClick={() => setShowHealth((v) => !v)}
                className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-[0.8125rem] font-medium text-secondary-text bg-white/[0.04] border border-border hover:text-white transition-colors"
              >
                System Health {showHealth ? '−' : '+'}
              </button>
            )}
            <button
              type="button"
              onClick={() => setShowHistory((v) => !v)}
              className="inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg text-[0.8125rem] font-medium text-secondary-text bg-white/[0.04] border border-border hover:text-white transition-colors"
            >
              Version History ({versions.length}) {showHistory ? '−' : '+'}
            </button>
          </div>
          {showHealth && health && (
            <div className="pt-2 border-t border-border space-y-2">
              <div className="flex flex-wrap gap-1.5">
                {Object.entries(health)
                  .filter(([key]) => key === 'pinecone' || key === 'bm25' || key === 'storage')
                  .map(([key, value]) => (
                    <span
                      key={key}
                      className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[0.8125rem] font-medium capitalize ${
                        value === 'ok'
                          ? 'bg-success/15 text-success'
                          : 'bg-error/15 text-error'
                      }`}
                    >
                      <CheckCircle2 className="w-3.5 h-3.5" />
                      {key}
                    </span>
                  ))}
              </div>
              <div className="flex flex-wrap gap-x-4 gap-y-1 text-[0.8125rem] text-muted">
                {health.pinecone_vectors !== undefined && <span>Pinecone vectors: {health.pinecone_vectors}</span>}
                {health.bm25_entries !== undefined && <span>BM25 entries: {health.bm25_entries}</span>}
                {health.documents !== undefined && <span>Documents on disk: {health.documents}</span>}
              </div>
            </div>
          )}
          {showHistory && (
            <div className="pt-2 border-t border-border space-y-2 max-h-52 overflow-y-auto">
              {versions.length === 0 ? (
                <p className="text-sm text-muted text-center py-3">No version history yet</p>
              ) : (
                versions.map((version) => (
                  <div key={version.id} className="p-2.5 rounded-lg bg-white/[0.04] border border-border">
                    <div className="flex items-center justify-between gap-2">
                      <p className="text-sm text-white font-medium truncate">{version.filename}</p>
                      <span className="text-[0.8125rem] px-2 py-0.5 rounded-full bg-primary/15 text-glow capitalize shrink-0">
                        {version.action}
                      </span>
                    </div>
                    <p className="text-[0.8125rem] text-muted mt-0.5">
                      {version.created_at ? new Date(version.created_at).toLocaleString() : ''}
                      {version.chunk_count !== undefined ? ` · ${version.chunk_count} chunks` : ''}
                    </p>
                  </div>
                ))
              )}
            </div>
          )}
        </div>
      </div>

      <div className="space-y-4">
        <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
          <p className="text-[0.875rem] font-semibold uppercase tracking-[0.08em] text-muted">
            Documents ({filteredDocuments.length}
            {searchQuery.trim() ? ` of ${documents.length}` : ''})
          </p>
          <div className="relative w-full sm:w-80">
            <Search className="absolute left-3.5 top-1/2 -translate-y-1/2 w-4 h-4 text-muted" />
            <input
              type="text"
              placeholder="Filter documents by name, type, status..."
              aria-label="Filter documents"
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              className="w-full pl-10 pr-9 py-2 glass-input rounded-xl text-sm text-white placeholder:text-muted focus:outline-none focus:border-primary/50"
            />
            {searchQuery && (
              <button
                type="button"
                onClick={() => setSearchQuery('')}
                aria-label="Clear filter"
                className="absolute right-2.5 top-1/2 -translate-y-1/2 text-muted hover:text-white"
              >
                <X className="w-4 h-4" />
              </button>
            )}
          </div>
        </div>

        {docsLoading ? (
          <p className="text-sm text-muted text-center py-8">Loading documents...</p>
        ) : filteredDocuments.length === 0 ? (
          <div className="rounded-xl border border-dashed border-border p-10 text-center text-sm text-muted">
            {searchQuery.trim()
              ? 'No documents match your filter.'
              : 'No documents in the knowledge base yet. Use Add Documents to upload files.'}
          </div>
        ) : (
          <div className="space-y-3">
            {filteredDocuments.map((document) => (
              <DocumentRow
                key={document.filename}
                document={document}
                busy={busyDocument === document.filename}
                onRemove={handleRemove}
                onReplace={handleReplace}
                onReindex={handleReindex}
              />
            ))}
          </div>
        )}
      </div>
    </section>
  );
};

export default KnowledgePanel;
