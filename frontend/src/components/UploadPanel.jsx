import { useCallback, useEffect, useState } from 'react';
import { motion } from 'framer-motion';
import { useDropzone } from 'react-dropzone';
import toast from 'react-hot-toast';
import {
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  FileText,
  HardDrive,
  Layers,
  RefreshCw,
  Trash2,
  Upload,
  X,
  AlertCircle,
  Loader2,
} from 'lucide-react';
import { getConversationFileChunks } from '../services/api';
import { formatFileSize } from '../hooks/useUploads';
import { isSupportedUploadName, MAX_CHAT_UPLOAD_FILES } from '../utils/uploadTypes';
import ChunkDetailsList from './ChunkDetailsList';

const getFileTypeBadge = (filename) => {
  const parts = String(filename || '').split('.');
  if (parts.length > 1) {
    const ext = parts.pop().trim().toUpperCase();
    if (ext && ext.length <= 8) return ext;
  }
  return 'FILE';
};

const IngestionReport = ({ report }) => {
  if (!report) return null;
  const languages = Object.keys(report.languages || {});
  const problems = (report.entries || []).filter((entry) => entry.status !== 'indexed');
  return (
    <div className="rounded-lg bg-white/[0.03] border border-border px-3.5 py-2.5 space-y-1">
      <p className="text-[0.8125rem] text-muted">
        {report.discovered} files in archive · {report.indexed} indexed, {report.skipped} skipped,
        {report.excluded} excluded, {report.failed} failed
      </p>
      {languages.length > 0 && <p className="text-[0.8125rem] text-muted">Languages: {languages.join(', ')}</p>}
      {problems.slice(0, 3).map((entry) => (
        <p key={`${entry.path}-${entry.status}`} className="text-[0.8125rem] text-muted truncate">
          {entry.path}: {entry.reason || entry.status}
        </p>
      ))}
      {problems.length > 3 && <p className="text-[0.8125rem] text-muted">…and {problems.length - 3} more</p>}
      {report.entries_truncated && <p className="text-[0.8125rem] text-muted">Details truncated.</p>}
    </div>
  );
};

const UploadedFileRow = ({ file, conversationId, onReindex, onRemove }) => {
  const [expanded, setExpanded] = useState(false);
  const [chunkData, setChunkData] = useState(null);
  const [chunksLoading, setChunksLoading] = useState(false);
  const [chunksError, setChunksError] = useState('');

  const fileName = file.filename || file.name;
  const fileType = getFileTypeBadge(fileName);
  const rawChunkCount = file.chunk_count ?? file.metadata?.chunk_count ?? null;
  const chunkCount = rawChunkCount === null ? null : Number(rawChunkCount);
  const status = file.status || 'indexed';
  const isProcessing = ['queued', 'processing', 'uploading'].includes(status);
  const isFailed = status === 'failed' || status === 'error';

  const loadChunks = useCallback(async () => {
    if (!conversationId || !fileName) return;
    setChunksLoading(true);
    setChunksError('');
    try {
      const data = await getConversationFileChunks(conversationId, fileName);
      setChunkData(data);
    } catch (error) {
      setChunksError(error.message || 'Failed to load chunks.');
    } finally {
      setChunksLoading(false);
    }
  }, [conversationId, fileName]);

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
          <div className="w-11 h-11 rounded-lg bg-white/[0.05] border border-border flex items-center justify-center flex-shrink-0">
            <FileText className="w-5 h-5 text-primary" />
          </div>

          <div className="flex-1 min-w-0 space-y-1.5">
            <div className="flex flex-wrap items-center gap-2">
              <p className="text-[0.9375rem] font-medium text-white break-words">{fileName}</p>
              <span className="inline-flex items-center px-2 py-0.5 rounded-md text-[0.8125rem] font-medium text-white/90 bg-white/[0.08] border border-border">
                {fileType}
              </span>
              {chunkCount !== null && (
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[0.8125rem] font-medium text-glow bg-white/[0.05] border border-border tabular-nums">
                  <Layers className="w-3.5 h-3.5" />
                  {chunkCount} {chunkCount === 1 ? 'chunk' : 'chunks'}
                </span>
              )}
              {isProcessing ? (
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[0.8125rem] font-medium bg-white/[0.05] text-glow border border-border">
                  <Loader2 className="w-3.5 h-3.5 animate-spin" />
                  {status === 'processing' ? 'Indexing...' : status}
                </span>
              ) : isFailed ? (
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[0.8125rem] font-medium bg-error/10 text-error border border-error/25">
                  <AlertCircle className="w-3.5 h-3.5" />
                  {status}
                </span>
              ) : (
                <span className="inline-flex items-center gap-1 px-2 py-0.5 rounded-md text-[0.8125rem] font-medium bg-success/10 text-success border border-success/20">
                  <CheckCircle2 className="w-3.5 h-3.5" />
                  Indexed
                </span>
              )}
            </div>

            <p className="text-[0.8125rem] text-muted">
              {formatFileSize(file.size)}
              {status === 'processing'
                ? ' · indexing in background'
                : status && status !== 'indexed'
                  ? ` · ${status}`
                  : ''}
            </p>
          </div>
        </div>

        <div className="flex flex-wrap items-center gap-2 shrink-0">
          {conversationId && (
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
          )}
          {conversationId && (
            <button
              type="button"
              onClick={() => onReindex(conversationId, fileName)}
              className="inline-flex items-center gap-1.5 px-3 py-2 rounded-lg text-[0.8125rem] font-medium text-secondary-text bg-white/[0.04] border border-border hover:text-white hover:border-primary/40 transition-colors"
              title="Re-index file"
              aria-label="Re-index file"
            >
              <RefreshCw className="w-3.5 h-3.5" />
              <span className="hidden sm:inline">Re-index</span>
            </button>
          )}
          <button
            type="button"
            onClick={() => onRemove(conversationId, fileName)}
            className="inline-flex items-center justify-center p-2 rounded-lg text-muted bg-white/[0.04] border border-border hover:text-error hover:border-error/40 transition-colors"
            title="Remove file"
            aria-label="Remove file"
          >
            <X className="w-4 h-4" />
          </button>
        </div>
      </div>

      {file.metadata?.ingestion_error && (
        <p className="px-4 pb-3 text-[0.8125rem] text-error">{file.metadata.ingestion_error}</p>
      )}
      {file.metadata?.ingestion_report && (
        <div className="px-4 pb-3">
          <IngestionReport report={file.metadata.ingestion_report} />
        </div>
      )}

      {expanded && (
        <div className="border-t border-border bg-black/15 px-4 py-4 space-y-4">
          <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 text-[0.8125rem]">
            <div className="rounded-lg bg-white/[0.03] border border-border px-3 py-2">
              <p className="text-muted">Upload status</p>
              <p className="text-secondary-text mt-0.5 capitalize">{status}</p>
            </div>
            <div className="rounded-lg bg-white/[0.03] border border-border px-3 py-2">
              <p className="text-muted">File size</p>
              <p className="text-secondary-text mt-0.5">{formatFileSize(file.size)}</p>
            </div>
            <div className="rounded-lg bg-white/[0.03] border border-border px-3 py-2">
              <p className="text-muted">Content hash</p>
              <p className="font-mono text-secondary-text mt-0.5">
                {file.content_hash ? `${String(file.content_hash).slice(0, 16)}…` : '—'}
              </p>
            </div>
          </div>

          <ChunkDetailsList
            data={chunkData}
            loading={chunksLoading}
            error={chunksError}
            onRetry={loadChunks}
            onRefresh={loadChunks}
            emptyMessage="No indexed chunks are available for this file yet."
          />
        </div>
      )}
    </div>
  );
};

const UploadPanel = ({
  conversationId,
  files,
  storageUsed,
  uploading,
  uploadProgress,
  onUpload,
  onRemove,
  onReindex,
  onClearAll,
  onEnsureConversation,
  onRefreshFiles,
}) => {
  const hasProcessingFiles = files.some((file) => ['queued', 'processing', 'uploading'].includes(file.status));

  useEffect(() => {
    if (!hasProcessingFiles || !conversationId || !onRefreshFiles) return undefined;
    const interval = window.setInterval(() => onRefreshFiles(conversationId), 1200);
    return () => window.clearInterval(interval);
  }, [conversationId, hasProcessingFiles, onRefreshFiles]);

  const onDrop = useCallback(
    async (acceptedFiles, fileRejections) => {
      if (fileRejections.some((rejection) => rejection.errors.some((error) => error.code === 'too-many-files'))) {
        toast.error(`Choose up to ${MAX_CHAT_UPLOAD_FILES} files at a time.`);
      }
      const supportedFiles = acceptedFiles.filter((file) => isSupportedUploadName(file.name));
      if (supportedFiles.length > 0 && supportedFiles.length !== acceptedFiles.length) {
        toast.error('Some selected files are not supported and were skipped.');
      }
      if (supportedFiles.length === 0 && fileRejections.length === 0) {
        toast.error('Choose supported documents, data, images, source code, or ZIP files.');
      }
      if (supportedFiles.length === 0) return;
      let targetConversationId = conversationId;
      if (!targetConversationId && onEnsureConversation) {
        targetConversationId = await onEnsureConversation();
      }
      if (targetConversationId) onUpload(targetConversationId, supportedFiles);
    },
    [conversationId, onEnsureConversation, onUpload]
  );

  const { getRootProps, getInputProps, isDragActive } = useDropzone({
    onDrop,
    maxFiles: MAX_CHAT_UPLOAD_FILES,
    disabled: uploading || (!conversationId && !onEnsureConversation),
  });

  const totalChunks = files.reduce((sum, file) => sum + Number(file.chunk_count ?? file.metadata?.chunk_count ?? 0), 0);

  return (
    <section className="w-full max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 py-6 space-y-6">
      <div className="flex flex-col gap-3 sm:flex-row sm:items-end sm:justify-between border-b border-border pb-5">
        <div>
          <h2 className="text-[1.5rem] sm:text-[1.75rem] font-semibold text-white tracking-tight">
            Upload documents
          </h2>
          <p className="text-[0.9375rem] text-secondary-text mt-1">
            {conversationId ? 'Private to this conversation' : 'Start a chat to enable uploads'}
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div className="flex items-center gap-2 px-4 py-2.5 rounded-xl bg-white/[0.04] border border-border">
            <HardDrive className="w-4 h-4 text-primary" />
            <span className="text-sm text-muted">Storage Used</span>
            <span className="text-[0.9375rem] font-medium text-white tabular-nums">
              {formatFileSize(storageUsed)}
            </span>
          </div>
          {totalChunks > 0 && (
            <div className="flex items-center gap-2 px-4 py-2.5 rounded-xl bg-white/[0.04] border border-border">
              <Layers className="w-4 h-4 text-glow" />
              <span className="text-sm text-muted">Chunks</span>
              <span className="text-[0.9375rem] font-medium text-white tabular-nums">{totalChunks}</span>
            </div>
          )}
        </div>
      </div>

      <div
        {...getRootProps()}
        className={`relative p-8 rounded-card border-2 border-dashed transition-all cursor-pointer ${
          isDragActive
            ? 'border-primary bg-primary/10'
            : 'border-border hover:border-primary/40 hover:bg-white/[0.03]'
        } ${uploading || (!conversationId && !onEnsureConversation) ? 'pointer-events-none opacity-60' : ''}`}
      >
        <input {...getInputProps()} />
        <div className="flex flex-col items-center gap-2.5 text-center">
          <div className="w-12 h-12 rounded-xl bg-primary/20 flex items-center justify-center">
            <Upload className="w-5 h-5 text-primary" />
          </div>
          <p className="text-[0.9375rem] text-secondary-text leading-relaxed">
            {isDragActive ? 'Drop files here...' : 'Drop documents, spreadsheets, images, ZIP archives, or source code'}
          </p>
          <p className="text-[0.8125rem] text-muted">
            or click to browse · up to {MAX_CHAT_UPLOAD_FILES} files at once
          </p>
        </div>

        {uploading && (
          <div className="absolute inset-x-6 bottom-3">
            <div className="h-1.5 bg-white/10 rounded-full overflow-hidden">
              <motion.div
                className="h-full bg-gradient-to-r from-primary to-secondary"
                initial={{ width: 0 }}
                animate={{ width: `${uploadProgress}%` }}
              />
            </div>
            <p className="text-[0.8125rem] text-muted text-center mt-1">{uploadProgress}%</p>
          </div>
        )}
      </div>

      {files.length > 0 && (
        <div className="flex items-center gap-2 px-4 py-3 rounded-xl bg-success/10 border border-success/20">
          <CheckCircle2 className="w-4 h-4 text-success shrink-0" />
          <span className="text-sm text-success">Documents indexed &amp; ready</span>
        </div>
      )}

      <div className="space-y-4">
        <div className="flex items-center justify-between gap-3">
          <p className="text-[0.875rem] font-semibold uppercase tracking-[0.08em] text-muted">
            Uploaded Files ({files.length})
          </p>
          {files.length > 0 && conversationId && (
            <button
              type="button"
              onClick={() => onClearAll(conversationId)}
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl text-sm font-medium text-error bg-error/10 border border-error/20 hover:bg-error/20 transition-colors"
            >
              <Trash2 className="w-4 h-4" />
              Clear Uploads
            </button>
          )}
        </div>

        {files.length === 0 ? (
          <div className="rounded-xl border border-dashed border-border p-10 text-center text-sm text-muted">
            No files uploaded yet
          </div>
        ) : (
          <div className="space-y-3">
            {files.map((file) => (
              <UploadedFileRow
                key={file.id || file.filename}
                file={file}
                conversationId={conversationId}
                onReindex={onReindex}
                onRemove={onRemove}
              />
            ))}
          </div>
        )}
      </div>
    </section>
  );
};

export default UploadPanel;
