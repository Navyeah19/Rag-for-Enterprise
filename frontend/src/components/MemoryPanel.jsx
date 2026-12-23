import { useState, useCallback, useEffect } from 'react';
import { BrainCircuit, Search, Clock, MessageSquareText, RefreshCw } from 'lucide-react';
import toast from 'react-hot-toast';
import { getRecentMemory, searchMemory } from '../services/api';

const MemoryPanel = () => {
  const [entries, setEntries] = useState([]);
  const [loading, setLoading] = useState(true);
  const [query, setQuery] = useState('');
  const [searching, setSearching] = useState(false);

  const fetchRecent = useCallback(async () => {
    setLoading(true);
    try {
      const data = await getRecentMemory();
      setEntries(data || []);
    } catch (error) {
      toast.error(`Failed to load memory: ${error.message}`);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchRecent();
  }, [fetchRecent]);

  const handleSearch = async (e) => {
    e.preventDefault();
    const q = query.trim();
    if (!q) {
      await fetchRecent();
      return;
    }
    setSearching(true);
    try {
      const data = await searchMemory(q);
      setEntries(data || []);
    } catch (error) {
      toast.error(`Search failed: ${error.message}`);
    } finally {
      setSearching(false);
    }
  };

  return (
    <section className="w-full max-w-6xl mx-auto px-4 sm:px-6 lg:px-8 py-6 space-y-6">
      <div className="flex flex-col gap-4 sm:flex-row sm:items-end sm:justify-between border-b border-border pb-5">
        <div>
          <h2 className="text-[1.5rem] sm:text-[1.75rem] font-semibold text-white tracking-tight">
            Long-term Memory
          </h2>
          <p className="text-[0.9375rem] text-secondary-text mt-1">
            Recent conversation digests retained across sessions.
          </p>
        </div>

        <button
          type="button"
          onClick={fetchRecent}
          className="inline-flex items-center gap-2 px-4 py-2.5 rounded-xl text-sm font-medium text-secondary-text bg-white/[0.04] border border-border hover:text-white hover:border-primary/40 transition-colors shrink-0"
          title="Refresh"
        >
          <RefreshCw className={`w-4 h-4 ${loading ? 'animate-spin' : ''}`} />
          Refresh
        </button>
      </div>

      <form onSubmit={handleSearch} className="relative max-w-xl">
        <Search className="absolute left-3.5 top-1/2 -translate-y-1/2 w-4 h-4 text-muted" />
        <input
          type="text"
          placeholder="Search memories..."
          aria-label="Search memories"
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          className="w-full pl-10 pr-10 py-2.5 glass-input rounded-xl text-sm text-white placeholder:text-muted focus:outline-none focus:border-primary/50 transition-colors"
        />
        {searching && (
          <RefreshCw className="absolute right-3.5 top-1/2 -translate-y-1/2 w-4 h-4 text-primary animate-spin" />
        )}
      </form>

      {loading ? (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          <div className="h-28 shimmer rounded-xl" />
          <div className="h-28 shimmer rounded-xl" />
          <div className="h-28 shimmer rounded-xl" />
          <div className="h-28 shimmer rounded-xl" />
        </div>
      ) : entries.length === 0 ? (
        <div className="rounded-xl border border-dashed border-border text-center py-14 px-6 space-y-2">
          <BrainCircuit className="w-9 h-9 text-muted mx-auto" />
          <p className="text-[0.9375rem] text-muted">
            {query.trim() ? 'No matching memories' : 'No memories yet'}
          </p>
          <p className="text-sm text-muted/80">
            Conversations are summarized into memory as you chat.
          </p>
        </div>
      ) : (
        <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
          {entries.map((entry) => (
            <article
              key={entry.conversation_id}
              className="p-4 rounded-xl bg-white/[0.04] border border-border space-y-2.5"
            >
              <div className="flex items-center gap-2">
                <MessageSquareText className="w-4 h-4 text-primary flex-shrink-0" />
                <p className="text-[0.9375rem] text-white font-medium truncate">
                  {entry.conversation_title}
                </p>
              </div>
              <p className="text-sm text-secondary-text leading-relaxed line-clamp-4">
                {entry.text}
              </p>
              <div className="flex flex-wrap items-center gap-2 text-[0.8125rem] text-muted">
                <span className="flex items-center gap-1">
                  <Clock className="w-3.5 h-3.5" />
                  {entry.updated_at ? new Date(entry.updated_at).toLocaleString() : ''}
                </span>
                <span className="px-2 py-0.5 rounded-full bg-primary/15 text-glow capitalize">
                  {entry.workspace}
                </span>
                {entry.score !== undefined && (
                  <span className="text-glow tabular-nums">{(entry.score * 100).toFixed(0)}%</span>
                )}
              </div>
            </article>
          ))}
        </div>
      )}
    </section>
  );
};

export default MemoryPanel;
