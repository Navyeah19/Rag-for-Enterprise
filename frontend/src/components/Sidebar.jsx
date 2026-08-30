import { motion } from 'framer-motion';
import {
  Sparkles,
  Settings,
  Search,
  MessageSquarePlus,
  Trash2,
  ArrowLeft,
  HardDrive,
  Building2,
  Upload,
  Check,
  Pencil,
  Boxes,
} from 'lucide-react';
import { useState, useEffect } from 'react';
import { MODES } from '../context/AppContext';
import { listWorkspaces } from '../services/api';
import { formatFileSize } from '../hooks/useUploads';

const Sidebar = ({
  workspace,
  conversations,
  conversationsLoading,
  activeConversationId,
  onNewChat,
  onSelectConversation,
  onDeleteConversation,
  onRenameConversation,
  onSearch,
  storageUsed,
  onSwitchWorkspace,
  onBack,
}) => {
  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState(null);
  const [renamingId, setRenamingId] = useState(null);
  const [renameValue, setRenameValue] = useState('');
  const [availableWorkspaces, setAvailableWorkspaces] = useState([]);

  useEffect(() => {
    listWorkspaces()
      .then((workspaces) => setAvailableWorkspaces(workspaces || []))
      .catch(() => setAvailableWorkspaces([]));
  }, []);

  const isSearching = searchQuery.trim().length > 0;
  const visible = isSearching ? searchResults || [] : conversations;

  const handleSearchChange = async (e) => {
    const value = e.target.value;
    setSearchQuery(value);
    if (value.trim()) {
      const results = await onSearch(value);
      setSearchResults(results);
    } else {
      setSearchResults(null);
    }
  };

  const startRename = (conv, e) => {
    e.stopPropagation();
    setRenamingId(conv.id);
    setRenameValue(conv.title);
  };

  const commitRename = async (convId, e) => {
    e.stopPropagation();
    const title = renameValue.trim();
    setRenamingId(null);
    if (title) await onRenameConversation(convId, title);
  };

  const isEnterprise = workspace === MODES.COMPANY;

  return (
    <motion.aside
      initial={{ x: -20, opacity: 0 }}
      animate={{ x: 0, opacity: 1 }}
      transition={{ duration: 0.4 }}
      className="flex flex-col h-full w-64 min-w-[256px] glass-card border-r border-border rounded-none border-t-0 border-b-0 border-l-0"
    >
      <div className="p-5 border-b border-border">
        <button
          onClick={onBack}
          className="flex items-center gap-1.5 text-xs text-muted hover:text-white transition-colors mb-4"
        >
          <ArrowLeft className="w-3.5 h-3.5" />
          Back to workspaces
        </button>

        <div className="flex items-center gap-2.5 mb-1">
          <div className="w-8 h-8 rounded-xl bg-gradient-to-br from-primary to-secondary flex items-center justify-center">
            <Sparkles className="w-4 h-4 text-white" />
          </div>
          <div>
            <h1 className="text-sm font-semibold text-white tracking-wide">Querya AI</h1>
            <p className="text-[10px] text-muted uppercase tracking-widest">Enterprise Assistant</p>
          </div>
        </div>

        <div className="mt-3 flex flex-wrap gap-1.5 p-1 rounded-xl bg-white/[0.04] border border-border">
          {(availableWorkspaces.length ? availableWorkspaces : [MODES.COMPANY, MODES.UPLOAD].map((name) => ({ name }))).map((entry) => {
            const isActive = workspace === entry.name;
            const Icon = entry.name === MODES.UPLOAD ? Upload : entry.name === MODES.COMPANY ? Building2 : Boxes;
            return (
              <button
                key={entry.name}
                onClick={() => onSwitchWorkspace(entry.name)}
                className={`flex items-center justify-center gap-1.5 px-2 py-1.5 rounded-lg text-[11px] transition-all ${
                  isActive ? 'bg-primary/20 text-white border border-primary/30' : 'text-muted hover:text-secondary-text'
                }`}
                title={entry.display_name || entry.name}
              >
                <Icon className="w-3 h-3" />
                <span className="truncate max-w-[80px]">{entry.display_name || entry.name}</span>
              </button>
            );
          })}
        </div>
      </div>

      <div className="p-3 space-y-2">
        <motion.button
          whileHover={{ scale: 1.02 }}
          whileTap={{ scale: 0.98 }}
          onClick={onNewChat}
          className="w-full flex items-center gap-2.5 px-4 py-2.5 gradient-btn rounded-card text-sm font-medium text-white"
        >
          <MessageSquarePlus className="w-4 h-4" />
          New Chat
        </motion.button>

        <div className="relative">
          <Search className="absolute left-3 top-1/2 -translate-y-1/2 w-3.5 h-3.5 text-muted" />
          <input
            type="text"
            placeholder="Search chats..."
            value={searchQuery}
            onChange={handleSearchChange}
            className="w-full pl-9 pr-3 py-2 glass-input rounded-xl text-xs text-secondary-text placeholder:text-muted focus:outline-none focus:border-primary/50 transition-colors"
          />
        </div>
      </div>

      <div className="flex-1 overflow-y-auto px-3 pb-3">
        <p className="text-[10px] uppercase tracking-widest text-muted px-2 mb-2">
          {isSearching ? 'Search Results' : 'Chat History'}
        </p>
        <div className="space-y-1">
          {conversationsLoading ? (
            <p className="text-xs text-muted px-2 py-4 text-center">Loading conversations...</p>
          ) : visible.length === 0 ? (
            <p className="text-xs text-muted px-2 py-4 text-center">
              {isSearching ? 'No matches found' : 'No conversations yet'}
            </p>
          ) : (
            visible.map((conv) => (
              <motion.div
                key={conv.id}
                whileHover={{ x: 2 }}
                className={`group flex items-center gap-2 px-3 py-2.5 rounded-xl cursor-pointer transition-all text-sm ${
                  activeConversationId === conv.id
                    ? 'bg-primary/20 border border-primary/30 text-white'
                    : 'text-secondary-text hover:bg-white/5 border border-transparent'
                }`}
                onClick={() => onSelectConversation(conv.id)}
              >
                <MessageSquarePlus className="w-3.5 h-3.5 flex-shrink-0 opacity-60" />
                {renamingId === conv.id ? (
                  <input
                    autoFocus
                    value={renameValue}
                    onChange={(e) => setRenameValue(e.target.value)}
                    onBlur={(e) => commitRename(conv.id, e)}
                    onKeyDown={(e) => {
                      if (e.key === 'Enter') commitRename(conv.id, e);
                      if (e.key === 'Escape') setRenamingId(null);
                    }}
                    onClick={(e) => e.stopPropagation()}
                    className="flex-1 min-w-0 bg-transparent border-b border-primary/40 text-xs text-white outline-none"
                  />
                ) : (
                  <span className="flex-1 truncate text-xs">{conv.title}</span>
                )}
                {renamingId !== conv.id && (
                  <div className="flex items-center gap-0.5 opacity-0 group-hover:opacity-100 transition-all">
                    <button
                      onClick={(e) => startRename(conv, e)}
                      className="p-1 text-muted hover:text-white transition-colors"
                      title="Rename"
                    >
                      <Pencil className="w-3 h-3" />
                    </button>
                    <button
                      onClick={(e) => {
                        e.stopPropagation();
                        onDeleteConversation(conv.id);
                      }}
                      className="p-1 text-muted hover:text-error transition-colors"
                      title="Delete"
                    >
                      <Trash2 className="w-3 h-3" />
                    </button>
                  </div>
                )}
                {renamingId === conv.id && (
                  <button
                    onClick={(e) => commitRename(conv.id, e)}
                    className="p-1 text-success"
                    title="Save"
                  >
                    <Check className="w-3 h-3" />
                  </button>
                )}
              </motion.div>
            ))
          )}
        </div>
      </div>

      <div className="p-3 border-t border-border space-y-2">
        {!isEnterprise && (
          <div className="flex items-center justify-between px-3 py-2 rounded-xl bg-white/[0.04] border border-border">
            <div className="flex items-center gap-2">
              <HardDrive className="w-3.5 h-3.5 text-primary" />
              <span className="text-xs text-muted">Storage</span>
            </div>
            <span className="text-xs font-medium text-white">{formatFileSize(storageUsed)}</span>
          </div>
        )}

        <motion.button
          whileHover={{ x: 2 }}
          className="w-full flex items-center gap-2.5 px-3 py-2.5 rounded-xl text-xs text-muted hover:text-secondary-text hover:bg-white/5 transition-all"
        >
          <Settings className="w-4 h-4" />
          Settings
        </motion.button>
      </div>
    </motion.aside>
  );
};

export default Sidebar;
