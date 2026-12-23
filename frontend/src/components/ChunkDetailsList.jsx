import { Loader2, RefreshCw, AlertCircle, Layers } from 'lucide-react';

const locationBadges = (chunk) => {
  const badges = [];
  if (chunk.page !== null && chunk.page !== undefined && chunk.page !== '') {
    badges.push(`Page ${chunk.page}`);
  }
  if (chunk.slide !== null && chunk.slide !== undefined && chunk.slide !== '') {
    badges.push(`Slide ${chunk.slide}`);
  }
  if (chunk.sheet) {
    badges.push(`Sheet: ${chunk.sheet}`);
  }
  if (chunk.row !== null && chunk.row !== undefined && chunk.row !== '') {
    badges.push(`Row ${chunk.row}`);
  }
  if (chunk.section) {
    badges.push(String(chunk.section));
  }
  if (chunk.original_path) {
    badges.push(String(chunk.original_path));
  }
  if (chunk.text_origin) {
    badges.push(`Origin: ${chunk.text_origin}`);
  }
  return badges;
};

const ChunkDetailsList = ({
  data,
  loading,
  error,
  onRetry,
  onRefresh,
  emptyMessage = 'No indexed chunks found for this document yet.',
}) => {
  if (loading) {
    return (
      <div className="flex items-center gap-2 py-5 text-sm text-muted" aria-live="polite">
        <Loader2 className="w-4 h-4 animate-spin text-primary shrink-0" />
        <span>Loading indexed chunks...</span>
      </div>
    );
  }

  if (error) {
    return (
      <div className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-error/30 bg-error/[0.06] px-4 py-3 text-sm text-error">
        <div className="flex items-center gap-2 min-w-0">
          <AlertCircle className="w-4 h-4 shrink-0" />
          <span className="break-words">{error}</span>
        </div>
        {onRetry && (
          <button
            type="button"
            onClick={onRetry}
            className="inline-flex items-center gap-1.5 rounded-lg border border-error/30 bg-white/[0.04] px-3 py-1.5 text-sm font-medium text-white hover:bg-white/[0.08] transition-colors"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            Retry
          </button>
        )}
      </div>
    );
  }

  const chunks = data?.chunks || [];
  if (chunks.length === 0) {
    return (
      <div className="flex items-center gap-2 rounded-xl border border-dashed border-border px-4 py-4 text-sm text-muted">
        <Layers className="w-4 h-4 shrink-0" />
        <span>{emptyMessage}</span>
      </div>
    );
  }

  return (
    <div className="space-y-3">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <p className="text-[0.8125rem] text-muted tabular-nums">
          Showing <span className="text-white font-medium">{data.returned_chunks ?? chunks.length}</span> of{' '}
          <span className="text-white font-medium">{data.total_chunks ?? chunks.length}</span> chunks
          {data.truncated ? ' (truncated to preview limit)' : ''}
        </p>
        {onRefresh && (
          <button
            type="button"
            onClick={onRefresh}
            className="inline-flex items-center gap-1.5 rounded-lg border border-border bg-white/[0.04] px-2.5 py-1 text-[0.8125rem] text-secondary-text hover:text-white hover:border-primary/40 transition-colors"
          >
            <RefreshCw className="w-3.5 h-3.5" />
            Refresh chunks
          </button>
        )}
      </div>

      <div className="max-h-[420px] overflow-y-auto pr-1 space-y-2.5">
        {chunks.map((chunk) => {
          const badges = locationBadges(chunk);
          return (
            <article
              key={chunk.id || chunk.index}
              className="rounded-xl border border-border bg-black/25 p-3.5 space-y-2"
            >
              <div className="flex flex-wrap items-center gap-2">
                <span className="inline-flex items-center rounded-md bg-white/[0.08] px-2 py-0.5 text-[0.8125rem] font-medium text-white tabular-nums">
                  Chunk #{chunk.index}
                </span>
                {badges.map((label) => (
                  <span
                    key={label}
                    className="inline-flex items-center rounded-md border border-border bg-white/[0.04] px-2 py-0.5 text-[0.8125rem] text-secondary-text"
                  >
                    {label}
                  </span>
                ))}
                <span
                  className="ml-auto max-w-[260px] truncate font-mono text-[0.8125rem] text-muted"
                  title={chunk.id}
                >
                  {chunk.id}
                </span>
              </div>
              <p className="whitespace-pre-wrap break-words text-sm leading-relaxed text-secondary-text">
                {chunk.text || '(empty chunk text)'}
              </p>
            </article>
          );
        })}
      </div>
    </div>
  );
};

export default ChunkDetailsList;
