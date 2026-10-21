import { useState, useCallback, useEffect, useRef } from 'react';
import { motion } from 'framer-motion';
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
  ImageIcon,
  UploadCloud,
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
} from '../services/api';
import { formatFileSize } from '../hooks/useUploads';
import CountUp from './CountUp';

const SUPPORTED_ACCEPT = '.pdf,.docx,.txt,.csv,.xlsx,.pptx,.md,.rst,.py,.pyw,.js,.jsx,.mjs,.cjs,.ts,.tsx,.java,.kt,.kts,.scala,.c,.h,.cc,.cpp,.hpp,.cxx,.hxx,.cs,.go,.rs,.php,.rb,.swift,.dart,.lua,.r,.sh,.bash,.zsh,.ps1,.bat,.cmd,.sql,.pl,.pm,.ex,.exs,.erl,.hrl,.clj,.cljs,.groovy,.gradle,.vue,.svelte,.json,.jsonl,.yaml,.yml,.toml,.ini,.cfg,.conf,.xml,.properties,.env.example,.dockerfile,.png,.jpg,.jpeg,.webp';

const IMAGE_EXTENSIONS = ['.png', '.jpg', '.jpeg', '.webp', '.gif'];

const CATEGORY_ICON = {
  Documents: FileText,
  Data: FileText,
  Presentations: FileText,
  Code: FileText,
  Images: ImageIcon,
};

const StatusChip = ({ label, ok }) => (
  <span
    className={`inline-flex items-center gap-1 px-1.5 py-0.5 rounded-md text-[9px] uppercase tracking-wide ${
      ok ? 'bg-success/10 text-success border border-success/20' : 'bg-white/[0.05] text-muted border border-border'
    }`}
  >
    {ok ? <CheckCircle2 className="w-2.5 h-2.5" /> : <AlertCircle className="w-2.5 h-2.5" />}
    {label}
  </span>
);

const CategoryBadge = ({ category }) => (
  <span className="inline-flex items-center px-1.5 py-0.5 rounded-md text-[9px] uppercase tracking-wide text-secondary-text bg-white/[0.05] border border-border">
    {category || 'Other'}
  </span>
);

const StatCard = ({ icon: Icon, label, value, loading }) => (
  <div className="p-3 rounded-xl bg-white/[0.04] border border-border">
    <div className="flex items-center gap-2 mb-1">
      <Icon className="w-3.5 h-3.5 text-primary" />
      <span className="text-[10px] uppercase tracking-widest text-muted">{label}</span>
    </div>
    {loading ? (
      <div className="h-6 w-16 shimmer rounded-md mt-1" />
    ) : (
      <p className="text-lg font-semibold text-white"><CountUp value={value ?? '—'} /></p>
    )}
  </div>
);

const DocumentRow = ({ document, onRemove, onReplace, onReindex, busy }) => {
  const fileInputRef = useRef(null);
  const isIndexed = document.status === 'indexed';
  const isPending = document.status === 'pending';
  const isImage = IMAGE_EXTENSIONS.some((ext) =>
    (document.filename || '').toLowerCase().endsWith(ext)
  );
  const visionOk = document.vision_status === 'ok';
  const ocrOk = document.ocr_status === 'ok';

  return (
    <motion.div
      initial={{ opacity: 0, y: 6 }}
      animate={{ opacity: 1, y: 0 }}
      className="p-3 rounded-xl bg-white/[0.04] border border-border space-y-2"
    >
      <div className="flex items-center gap-2.5">
        {isImage ? (
          <img
            src={kbFileUrl(document.filename)}
            alt={document.filename}
            className="w-10 h-10 rounded-lg object-cover flex-shrink-0 cursor-pointer border border-border"
            onClick={() => window.open(kbFileUrl(document.filename), '_blank')}
            onError={(e) => {
              e.currentTarget.style.display = 'none';
            }}
          />
        ) : (
          <FileText className="w-4 h-4 text-primary flex-shrink-0" />
        )}
        <div className="flex-1 min-w-0">
          <p className="text-xs text-white truncate">{document.filename}</p>
          <p className="text-[10px] text-muted flex items-center gap-1.5">
            {formatFileSize(document.size)}
            {isIndexed && ` · ${document.chunk_count} chunks`}
            {document.source_type && (
              <span className="text-secondary-text">· {document.source_type}</span>
            )}
          </p>
          <div className="flex items-center gap-1.5 mt-1 flex-wrap">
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
              className={`text-[10px] leading-snug mt-1 break-all ${
                document.status === 'failed' ? 'text-error' : 'text-muted'
              }`}
            >
              {document.failed_stage ? `Stage ${document.failed_stage}: ` : ''}
              {document.error}
            </p>
          )}
        </div>
        {isIndexed ? (
          <span className="flex items-center gap-1 text-[10px] text-success">
            <CheckCircle2 className="w-3 h-3" /> Indexed
          </span>
        ) : (
          <span
            className={`flex items-center gap-1 text-[10px] ${
              document.status === 'failed' ? 'text-error' : 'text-glow'
            }`}
          >
            <AlertCircle className="w-3 h-3" /> {isPending ? 'Pending' : document.status}
          </span>
        )}
      </div>

      <div className="flex items-center gap-1.5">
        <motion.button
          whileTap={{ scale: 0.96 }}
          onClick={() => onReindex(document.filename)}
          disabled={busy}
          className="flex-1 flex items-center justify-center gap-1 px-2 py-1.5 rounded-lg text-[10px] text-secondary-text bg-white/[0.04] border border-border hover:border-primary/40 transition-colors disabled:opacity-50"
        >
          <RefreshCw className="w-3 h-3" /> Re-index
        </motion.button>
        <motion.button
          whileTap={{ scale: 0.96 }}
          onClick={() => fileInputRef.current?.click()}
          disabled={busy}
          className="flex-1 flex items-center justify-center gap-1 px-2 py-1.5 rounded-lg text-[10px] text-secondary-text bg-white/[0.04] border border-border hover:border-primary/40 transition-colors disabled:opacity-50"
        >
          <UploadCloud className="w-3 h-3" /> Replace
        </motion.button>
        <motion.button
          whileTap={{ scale: 0.96 }}
          onClick={() => onRemove(document.filename)}
          disabled={busy}
          className="flex items-center justify-center p-1.5 rounded-lg text-[10px] text-muted bg-white/[0.04] border border-border hover:text-error hover:border-error/40 transition-colors disabled:opacity-50"
          title="Remove document"
        >
          <Trash2 className="w-3 h-3" />
        </motion.button>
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
    </motion.div>
  );
};

const KnowledgePanel = () => {
  const [stats, setStats] = useState(null);
  const [statsLoading, setStatsLoading] = useState(true);
  const [documents, setDocuments] = useState([]);
  const [docsLoading, setDocsLoading] = useState(false);
  const [indexStatus, setIndexStatus] = useState('idle');
  const [indexJob, setIndexJob] = useState(null);
  const [busyDocument, setBusyDocument] = useState(null);
  const [health, setHealth] = useState(null);
  const [versions, setVersions] = useState([]);
  const [showHistory, setShowHistory] = useState(false);
  const [syncStatus, setSyncStatus] = useState(null);
  const [syncing, setSyncing] = useState(false);
  const addFileInputRef = useRef(null);
  const pollRef = useRef(null);
  // A status read that fails once says more about the transport than about the
  // job, so it is counted and only surfaced after it keeps happening.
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
      setDocuments(data || []);
    } catch (error) {
      toast.error(`Failed to load documents: ${error.message}`);
    } finally {
      setDocsLoading(false);
    }
  }, []);

  const fetchSyncStatus = useCallback(async () => {
    try {
      const data = await kbGetSyncStatus();
      setSyncStatus(data);
    } catch (error) {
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
    // A job keeps running server-side when this panel mounts, and the last job's
    // outcome outlives a remount too: adopt both so the badge reports what the
    // server actually did rather than what this component happened to click.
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
        // A failed read is not a failed index. Keep the job open and keep asking;
        // only say something once the reads keep failing.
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
        // Another job owns the run; follow it instead of starting a second one.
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
    // Only a job the server actually reports as failed may claim indexing failed.
    error: { label: 'Index Failed', color: 'text-error', icon: AlertCircle },
    startFailed: { label: 'Could Not Start', color: 'text-error', icon: AlertCircle },
    unavailable: { label: 'Progress Unreadable', color: 'text-glow', icon: AlertCircle },
  };

  const status = statusConfig[indexStatus] || statusConfig.idle;
  const StatusIcon = status.icon;
  const failedDocuments = documents.filter((doc) => doc.status === 'failed');
  const skippedDocuments = documents.filter((doc) => doc.status === 'skipped');
  const jobRunning = indexStatus === 'indexing' && indexJob?.status === 'running';

  return (
    <motion.aside
      initial={{ x: 20, opacity: 0 }}
      animate={{ x: 0, opacity: 1 }}
      transition={{ duration: 0.4 }}
      className="querya-right-panel flex flex-col h-full w-full min-w-0 overflow-hidden"
    >
      <div className="p-5 border-b border-border">
        <h2 className="text-sm font-semibold text-white">Knowledge Base</h2>
        <p className="text-[10px] text-muted mt-0.5">Manage enterprise documents</p>
      </div>

      <div className="flex-1 overflow-y-auto p-4 space-y-5">
        <div className="grid grid-cols-2 gap-2">
          <StatCard icon={Database} label="Documents" value={stats?.total_documents} loading={statsLoading} />
          <StatCard icon={Layers} label="Chunks" value={stats?.total_chunks} loading={statsLoading} />
          <StatCard icon={CheckCircle2} label="Indexed" value={stats?.indexed_documents} loading={statsLoading} />
          <StatCard icon={AlertCircle} label="Pending" value={stats?.pending_documents} loading={statsLoading} />
          <StatCard icon={AlertCircle} label="Failed" value={stats?.failed_documents} loading={statsLoading} />
          <StatCard icon={AlertCircle} label="Skipped" value={stats?.skipped_documents} loading={statsLoading} />
        </div>

        <div className="p-4 rounded-xl bg-white/[0.04] border border-border space-y-3">
          <p className="text-[10px] uppercase tracking-widest text-muted">Index Status</p>
          <div className="flex items-center gap-2">
            <StatusIcon
              className={`w-4 h-4 ${status.color} ${indexStatus === 'indexing' ? 'animate-spin' : ''}`}
            />
            <span
              className={`text-sm font-medium ${status.color}`}
              data-testid="index-status"
              aria-live="polite"
            >
              {status.label}
            </span>
            {indexJob?.total > 0 && (
              <span className="text-[10px] text-muted ml-auto" aria-live="polite">
                {indexJob.processed} of {indexJob.total}
                {indexJob.current_document ? ` · ${indexJob.current_document}` : ''}
              </span>
            )}
          </div>
          {indexJob?.message && (
            <p className="text-[10px] text-secondary-text">{indexJob.message}</p>
          )}
          {jobRunning && indexJob?.total > 0 && (
            <div
              className="h-1 rounded-full bg-white/[0.06] overflow-hidden"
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
            <div className="rounded-lg border border-error/30 bg-error/[0.06] p-2.5 space-y-1.5">
              <p className="text-[10px] uppercase tracking-widest text-error">
                {failedDocuments.length} failed
              </p>
              <ul className="space-y-1.5 max-h-32 overflow-y-auto">
                {failedDocuments.map((doc) => (
                  <li key={doc.filename} className="text-[10px] leading-snug">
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
            <p className="text-[10px] text-muted">
              {skippedDocuments.length} skipped: no indexable content (empty files or nothing
              extractable).
            </p>
          )}
          {stats?.last_updated && (
            <div className="flex items-center gap-1.5 text-xs text-muted">
              <Clock className="w-3 h-3" />
              Last updated: {new Date(stats.last_updated).toLocaleString()}
            </div>
          )}
          <motion.button
            whileHover={{ scale: 1.02 }}
            whileTap={{ scale: 0.98 }}
            onClick={handleIndexAll}
            disabled={indexStatus === 'indexing'}
            className="w-full px-3 py-2 text-xs font-medium gradient-btn rounded-xl text-white disabled:opacity-50"
          >
            {indexStatus === 'indexing' ? 'Indexing...' : 'Re-index All Documents'}
          </motion.button>
        </div>

        <div className="p-4 rounded-xl bg-white/[0.04] border border-border space-y-3">
          <p className="text-[10px] uppercase tracking-widest text-muted">Auto Sync</p>
          {syncStatus ? (
            <>
              <div className="grid grid-cols-2 gap-1.5 text-[10px] text-secondary-text">
                <span>On disk: <b className="text-white">{syncStatus.on_disk ?? 0}</b></span>
                <span>Registered: <b className="text-white">{syncStatus.registered ?? 0}</b></span>
                <span className={syncStatus.added?.length ? 'text-glow' : ''}>New: {syncStatus.added?.length ?? 0}</span>
                <span className={syncStatus.modified?.length ? 'text-glow' : ''}>Modified: {syncStatus.modified?.length ?? 0}</span>
                <span className={syncStatus.deleted?.length ? 'text-error' : ''}>Deleted: {syncStatus.deleted?.length ?? 0}</span>
                <span className="text-muted">Changes: {syncStatus.needs_sync ? 'Yes' : 'None'}</span>
              </div>
              {syncStatus.last_check_at && (
                <p className="text-[10px] text-muted">
                  Checked {new Date(syncStatus.last_check_at).toLocaleString()}
                </p>
              )}
            </>
          ) : (
            <p className="text-[11px] text-muted">Sync status unavailable.</p>
          )}
          <motion.button
            whileHover={{ scale: 1.02 }}
            whileTap={{ scale: 0.98 }}
            onClick={handleSync}
            disabled={syncing}
            className="w-full flex items-center justify-center gap-2 px-3 py-2 text-xs font-medium gradient-btn rounded-xl text-white disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${syncing ? 'animate-spin' : ''}`} />
            {syncing ? 'Syncing...' : 'Sync Now'}
          </motion.button>
        </div>

        {health && (
          <div className="p-4 rounded-xl bg-white/[0.04] border border-border space-y-2">
            <p className="text-[10px] uppercase tracking-widest text-muted">System Health</p>
            <div className="flex flex-wrap gap-1.5">
              {Object.entries(health)
                .filter(([key]) => key === 'pinecone' || key === 'bm25' || key === 'storage')
                .map(([key, value]) => (
                  <span
                    key={key}
                    className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg text-[10px] capitalize ${
                      value === 'ok'
                        ? 'bg-success/15 text-success'
                        : 'bg-error/15 text-error'
                    }`}
                  >
                    <CheckCircle2 className="w-3 h-3" />
                    {key}
                  </span>
                ))}
            </div>
            <div className="text-[11px] text-muted space-y-0.5">
              {health.pinecone_vectors !== undefined && (
                <p>Pinecone vectors: {health.pinecone_vectors}</p>
              )}
              {health.bm25_entries !== undefined && <p>BM25 entries: {health.bm25_entries}</p>}
              {health.documents !== undefined && <p>Documents on disk: {health.documents}</p>}
            </div>
          </div>
        )}

        <div className="p-4 rounded-xl bg-white/[0.04] border border-border space-y-3">
          <button
            onClick={() => setShowHistory((current) => !current)}
            className="w-full flex items-center justify-between"
          >
            <span className="text-[10px] uppercase tracking-widest text-muted">
              Version History ({versions.length})
            </span>
            <span className="text-muted text-xs">{showHistory ? '−' : '+'}</span>
          </button>
          {showHistory && (
            <div className="space-y-2 max-h-48 overflow-y-auto">
              {versions.length === 0 ? (
                <p className="text-xs text-muted text-center py-3">No version history yet</p>
              ) : (
                versions.map((version) => (
                  <div key={version.id} className="p-2 rounded-lg bg-white/[0.04] border border-border">
                    <div className="flex items-center justify-between">
                      <p className="text-[11px] text-white font-medium truncate">{version.filename}</p>
                      <span className="text-[10px] px-1.5 py-0.5 rounded-full bg-primary/15 text-glow capitalize">
                        {version.action}
                      </span>
                    </div>
                    <p className="text-[10px] text-muted mt-0.5">
                      {version.created_at ? new Date(version.created_at).toLocaleString() : ''}
                      {version.chunk_count !== undefined ? ` · ${version.chunk_count} chunks` : ''}
                    </p>
                  </div>
                ))
              )}
            </div>
          )}
        </div>

        <div className="p-4 rounded-xl bg-white/[0.04] border border-border space-y-3">
          <p className="text-[10px] uppercase tracking-widest text-muted">Add Documents</p>
          <p className="text-[11px] text-secondary-text leading-relaxed">
            Upload documents, spreadsheets, presentations, code, or images. Each file is
            chunked, embedded, and indexed into the enterprise workspace automatically.
          </p>
          <motion.button
            whileHover={{ scale: 1.02 }}
            whileTap={{ scale: 0.98 }}
            onClick={() => addFileInputRef.current?.click()}
            className="w-full flex items-center justify-center gap-2 px-3 py-2 text-xs font-medium gradient-btn rounded-xl text-white"
          >
            <Plus className="w-3.5 h-3.5" />
            Add Documents
          </motion.button>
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

        <div>
          <p className="text-[10px] uppercase tracking-widest text-muted mb-3">
            Documents ({documents.length})
          </p>
          {docsLoading ? (
            <p className="text-xs text-muted text-center py-4">Loading documents...</p>
          ) : documents.length === 0 ? (
            <p className="text-xs text-muted text-center py-4">No documents in the knowledge base</p>
          ) : (
            <div className="space-y-2">
              {documents.map((document) => (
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
      </div>
    </motion.aside>
  );
};

export default KnowledgePanel;
