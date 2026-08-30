import { useState, useCallback, useEffect } from 'react';
import { motion } from 'framer-motion';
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
    <motion.aside
      initial={{ x: 20, opacity: 0 }}
      animate={{ x: 0, opacity: 1 }}
      transition={{ duration: 0.4 }}
      className="flex flex-col h-full w-80 min-w-[320px] glass-card border-l border-border rounded-none border-t-0 border-b-0 border-r-0 overflow-hidden"
    >
      <div className="p-5 border-b border-border">
        <div className="flex items-center justify-between">
          <div>
            <h2 className="text-sm font-semibold text-white">Long-term Memory</h2>
            <p className="text-[10px] text-muted mt-0.5">Recent conversation digests</p>
          </div>
          <button
            onClick={fetchRecent}
            className="p-1.5 rounded-lg text-muted bg-white/[0.04] border border-border hover:text-white"
            title="Refresh"
          >
            <RefreshCw className="w-3.5 h-3.5" />
          </button>
        </div>

        <form onSubmit={handleSearch} className="relative mt-4">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-muted" />
          <input
            type="text"
            placeholder="Search memories..."
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            className="w-full pl-9 pr-3 py-2 glass-input rounded-xl text-xs text-white placeholder:text-muted focus:outline-none focus:border-primary/50 transition-colors"
          />
          {searching && (
            <RefreshCw className="absolute right-3 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-primary animate-spin" />
          )}
        </form>
      </div>

      <div className="flex-1 overflow-y-auto p-4 space-y-3">
        {loading ? (
          <div className="space-y-3">
            <div className="h-16 shimmer rounded-xl" />
            <div className="h-16 shimmer rounded-xl" />
            <div className="h-16 shimmer rounded-xl" />
          </div>
        ) : entries.length === 0 ? (
          <div className="text-center py-10 space-y-2">
            <BrainCircuit className="w-8 h-8 text-muted mx-auto" />
            <p className="text-xs text-muted">
              {query.trim() ? 'No matching memories' : 'No memories yet'}
            </p>
            <p className="text-[11px] text-muted/70">
              Conversations are summarized into memory as you chat.
            </p>
          </div>
        ) : (
          entries.map((entry) => (
            <div key={entry.conversation_id} className="p-3 rounded-xl bg-white/[0.04] border border-border space-y-1.5">
              <div className="flex items-center gap-2">
                <MessageSquareText className="w-3.5 h-3.5 text-primary flex-shrink-0" />
                <p className="text-xs text-white font-medium truncate">{entry.conversation_title}</p>
              </div>
              <p className="text-[11px] text-secondary-text leading-relaxed line-clamp-4">{entry.text}</p>
              <div className="flex items-center gap-2 text-[10px] text-muted">
                <span className="flex items-center gap-1">
                  <Clock className="w-3 h-3" />
                  {entry.updated_at ? new Date(entry.updated_at).toLocaleString() : ''}
                </span>
                <span className="px-1.5 py-0.5 rounded-full bg-primary/15 text-glow capitalize">{entry.workspace}</span>
                {entry.score !== undefined && (
                  <span className="text-glow">{(entry.score * 100).toFixed(0)}%</span>
                )}
              </div>
            </div>
          ))
        )}
      </div>
    </motion.aside>
  );
};

export default MemoryPanel;
