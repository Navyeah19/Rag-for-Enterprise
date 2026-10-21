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
  ChevronLeft,
  ChevronRight,
  History,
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
  collapsed,
  onToggleCollapse,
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
      animate={{ x: 0, opacity: 1, width: collapsed ? 66 : 260, minWidth: collapsed ? 66 : 260 }}
      transition={{ x: { duration: 0.4 }, opacity: { duration: 0.4 }, width: { duration: 0.28, ease: 'easeInOut' }, minWidth: { duration: 0.28, ease: 'easeInOut' } }}
      className={`querya-sidebar relative flex flex-col h-full glass-card border-0 ${collapsed ? 'is-collapsed' : ''}`}
    >
      <motion.button
        type="button"
        onClick={onToggleCollapse}
        aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        whileHover={{ scale: 1.06 }}
        whileTap={{ scale: 0.94 }}
        className="querya-sidebar-toggle absolute z-20 top-4 -right-3 w-7 h-7 rounded-full flex items-center justify-center text-secondary-text"
      >
        {collapsed ? <ChevronRight className="w-3.5 h-3.5" /> : <ChevronLeft className="w-3.5 h-3.5" />}
      </motion.button>

      {collapsed ? (
        <div className="querya-sidebar-rail flex flex-col items-center h-full py-4 gap-3">
          <button onClick={onBack} className="querya-rail-button" title="Back to workspaces" aria-label="Back to workspaces">
            <ArrowLeft className="w-4 h-4" />
          </button>
          <div className="querya-brand-gradient w-9 h-9 rounded-2xl flex items-center justify-center shadow-sm" title="Querya AI">
            <Sparkles className="w-4 h-4 text-white" />
          </div>
          <div className="w-9 h-px bg-white/[0.07] my-1" />
          {(availableWorkspaces.length ? availableWorkspaces : [MODES.COMPANY, MODES.UPLOAD].map((name) => ({ name }))).map((entry) => {
            const Icon = entry.name === MODES.UPLOAD ? Upload : entry.name === MODES.COMPANY ? Building2 : Boxes;
            const label = entry.display_name || entry.name;
            const isActive = workspace === entry.name;
            return (
              <button
                key={entry.name}
                onClick={() => onSwitchWorkspace(entry.name)}
                className={`querya-rail-button ${isActive ? 'is-active' : ''}`}
                title={label}
                aria-label={label}
              >
                <Icon className="w-4 h-4" />
              </button>
            );
          })}
          <div className="w-9 h-px bg-white/[0.07] my-1" />
          <button onClick={onNewChat} className="querya-rail-button is-primary" title="New Chat" aria-label="New Chat">
            <MessageSquarePlus className="w-4 h-4" />
          </button>
          <button onClick={onToggleCollapse} className="querya-rail-button" title="Search chats" aria-label="Search chats">
            <Search className="w-4 h-4" />
          </button>
          <button onClick={onToggleCollapse} className="querya-rail-button" title="Chat history" aria-label="Chat history">
            <History className="w-4 h-4" />
          </button>
          {!isEnterprise && (
            <button onClick={onToggleCollapse} className="querya-rail-button" title={`Storage ${formatFileSize(storageUsed)}`} aria-label={`Storage ${formatFileSize(storageUsed)}`}>
              <HardDrive className="w-4 h-4" />
            </button>
          )}
          <div className="flex-1" />
          <button className="querya-rail-button" title="Settings" aria-label="Settings">
            <Settings className="w-4 h-4" />
          </button>
        </div>
      ) : (
      <motion.div
        initial={{ opacity: 0, x: -4 }}
        animate={{ opacity: 1, x: 0 }}
        transition={{ duration: 0.18 }}
        className="flex flex-col h-full min-w-0 overflow-hidden"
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
          <div className="querya-brand-gradient w-8 h-8 rounded-xl flex items-center justify-center">
            <Sparkles className="w-4 h-4 text-white" />
          </div>
          <div>
            <h1 className="text-sm font-semibold text-white tracking-wide">Querya AI</h1>
            <p className="text-[10px] text-muted uppercase tracking-widest">Enterprise Assistant</p>
          </div>
        </div>

        <div className="mt-3 flex flex-wrap gap-1 p-1 rounded-xl bg-surface/60 border border-border/10">
          {(availableWorkspaces.length ? availableWorkspaces : [MODES.COMPANY, MODES.UPLOAD].map((name) => ({ name }))).map((entry) => {
            const isActive = workspace === entry.name;
            const Icon = entry.name === MODES.UPLOAD ? Upload : entry.name === MODES.COMPANY ? Building2 : Boxes;
            return (
              <button
                key={entry.name}
                onClick={() => onSwitchWorkspace(entry.name)}
                className={`flex items-center justify-center gap-1.5 px-2 py-1.5 rounded-lg text-[11px] transition-colors ${
                  isActive
                    ? 'bg-surface-active text-white'
                    : 'text-muted hover:text-secondary-text hover:bg-surface-hover/60'
                }`}
                title={entry.display_name || entry.name}
              >
                <Icon className={`w-3 h-3 ${isActive ? 'text-glow' : ''}`} />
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
        <p className="micro-label px-2 mb-2">
          {isSearching ? 'Search Results' : 'Chat History'}
        </p>
        <div className="space-y-2">
          {conversationsLoading ? (
            <p className="text-xs text-muted px-2 py-4 text-center">Loading conversations...</p>
          ) : visible.length === 0 ? (
            <p className="text-xs text-muted px-2 py-4 text-center">
              {isSearching ? 'No matches found' : 'No conversations yet'}
            </p>
          ) : (
            visible.map((conv) => (
              <div key={conv.id} className="p-1 rounded-xl border border-white/10 bg-transparent backdrop-blur-none">
                <motion.div
                  className={`group relative flex items-center gap-2.5 px-2.5 py-2 rounded-lg cursor-pointer transition-colors text-sm ${
                    activeConversationId === conv.id
                      ? 'bg-surface-active/70 text-white'
                      : 'text-secondary-text hover:bg-surface-hover/60'
                  }`}
                  onClick={() => onSelectConversation(conv.id)}
                >
                {activeConversationId === conv.id && (
                  <span
                    aria-hidden="true"
                    className="absolute left-0 top-1/2 -translate-y-1/2 h-4 w-[2px] rounded-full bg-glow/70"
                  />
                )}
                <MessageSquarePlus
                  className={`w-3.5 h-3.5 flex-shrink-0 ${
                    activeConversationId === conv.id ? 'text-glow opacity-90' : 'opacity-45'
                  }`}
                />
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
              </div>
            ))
          )}
        </div>
      </div>

      <div className="p-3 border-t border-border space-y-2">
        {!isEnterprise && (
          <div className="glass-raised flex items-center justify-between px-3 py-2 rounded-xl">
            <div className="flex items-center gap-2">
              <HardDrive className="w-3.5 h-3.5 text-glow" />
              <span className="text-xs text-muted">Storage</span>
            </div>
            <span className="text-xs font-medium text-white">{formatFileSize(storageUsed)}</span>
          </div>
        )}

        <motion.button
          whileHover={{ x: 2 }}
          className="ghost-btn w-full flex items-center gap-2.5 px-3 py-2.5 rounded-xl text-xs"
        >
          <Settings className="w-4 h-4" />
          Settings
        </motion.button>
      </div>
      </motion.div>
      )}
    </motion.aside>
  );
};

export default Sidebar;
