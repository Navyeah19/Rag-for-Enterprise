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
  Pencil,
  Boxes,
  ChevronDown,
  ChevronLeft,
  ChevronRight,
  GitCompareArrows,
  History,
  MoreHorizontal,
  X,
  MessageSquare,
  FileStack,
  BrainCircuit,
} from 'lucide-react';
import { useState, useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { MODES } from '../context/AppContext';
import { listWorkspaces } from '../services/api';
import { formatFileSize } from '../hooks/useUploads';

const DAY_MS = 24 * 60 * 60 * 1000;
const DATE_GROUPS = ['Today', 'Yesterday', 'Previous 7 days', 'Older'];

const startOfDay = (date) =>
  new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();

// Conversations are ordered by the backend (updated_at DESC); this only buckets
// them. A missing or unparsable timestamp is surfaced as "Undated" instead of
// being guessed into a real day.
export const groupConversationsByDate = (conversations, now = new Date()) => {
  const today = startOfDay(now);
  const buckets = new Map(DATE_GROUPS.map((label) => [label, []]));
  const undated = [];

  conversations.forEach((conv) => {
    const raw = conv.updated_at || conv.created_at;
    const date = raw ? new Date(raw) : null;
    if (!date || Number.isNaN(date.getTime())) {
      undated.push(conv);
      return;
    }
    const daysAgo = Math.round((today - startOfDay(date)) / DAY_MS);
    if (daysAgo <= 0) buckets.get('Today').push(conv);
    else if (daysAgo === 1) buckets.get('Yesterday').push(conv);
    else if (daysAgo <= 7) buckets.get('Previous 7 days').push(conv);
    else buckets.get('Older').push(conv);
  });

  const groups = DATE_GROUPS.filter((label) => buckets.get(label).length).map((label) => ({
    label,
    conversations: buckets.get(label),
  }));
  if (undated.length) groups.push({ label: 'Undated', conversations: undated });
  return groups;
};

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
  onOpenChangeImpact,
  collapsed,
  onToggleCollapse,
  activeView = 'chat',
  onSelectView,
  documentCount = 0,
  showMemory = false,
}) => {
  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState(null);
  const [renamingId, setRenamingId] = useState(null);
  const [renameValue, setRenameValue] = useState('');
  const [menuOpenId, setMenuOpenId] = useState(null);
  const [pendingDelete, setPendingDelete] = useState(null);
  const [deleting, setDeleting] = useState(false);
  const [availableWorkspaces, setAvailableWorkspaces] = useState([]);
  const [workspaceMenuOpen, setWorkspaceMenuOpen] = useState(false);
  const cancelRenameRef = useRef(false);

  useEffect(() => {
    listWorkspaces()
      .then((workspaces) => setAvailableWorkspaces(workspaces || []))
      .catch(() => setAvailableWorkspaces([]));
  }, []);

  useEffect(() => {
    if (!menuOpenId) return undefined;
    const closeMenu = () => setMenuOpenId(null);
    const onKeyDown = (event) => {
      if (event.key === 'Escape') closeMenu();
    };
    document.addEventListener('mousedown', closeMenu);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', closeMenu);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [menuOpenId]);

  const isSearching = searchQuery.trim().length > 0;
  const visible = isSearching ? searchResults || [] : conversations;
  const groups = isSearching ? [] : groupConversationsByDate(visible);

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

  const clearSearch = () => {
    setSearchQuery('');
    setSearchResults(null);
  };

  const startRename = (conv, e) => {
    e.stopPropagation();
    cancelRenameRef.current = false;
    setMenuOpenId(null);
    setRenamingId(conv.id);
    setRenameValue(conv.title);
  };

  const commitRename = async (convId, e) => {
    e.stopPropagation();
    if (cancelRenameRef.current) {
      cancelRenameRef.current = false;
      return;
    }
    const title = renameValue.trim();
    setRenamingId(null);
    if (title) await onRenameConversation(convId, title);
  };

  const cancelRename = () => {
    cancelRenameRef.current = true;
    setRenamingId(null);
    setRenameValue('');
  };

  const requestDelete = (conv, e) => {
    e.stopPropagation();
    setMenuOpenId(null);
    setPendingDelete(conv);
  };

  const confirmDelete = async () => {
    if (!pendingDelete) return;
    setDeleting(true);
    try {
      await onDeleteConversation(pendingDelete.id);
      setPendingDelete(null);
    } finally {
      setDeleting(false);
    }
  };

  const isEnterprise = workspace === MODES.COMPANY;
  const friendlyWorkspaceName = (name) =>
    name === MODES.UPLOAD ? 'Document Workspace' : name === MODES.COMPANY ? 'Knowledge Workspace' : name;
  const workspaceOptions = availableWorkspaces.length
    ? availableWorkspaces
    : [MODES.COMPANY, MODES.UPLOAD].map((name) => ({ name, display_name: friendlyWorkspaceName(name) }));
  const activeWorkspace = workspaceOptions.find((entry) => entry.name === workspace) || { name: workspace };
  const workspaceIcon = (name) => (name === MODES.UPLOAD ? Upload : name === MODES.COMPANY ? Building2 : Boxes);
  const activeWorkspaceLabel = activeWorkspace.display_name || friendlyWorkspaceName(activeWorkspace.name);

  useEffect(() => {
    if (!workspaceMenuOpen) return undefined;
    const closeMenu = () => setWorkspaceMenuOpen(false);
    const onKeyDown = (event) => {
      if (event.key === 'Escape') closeMenu();
    };
    document.addEventListener('mousedown', closeMenu);
    document.addEventListener('keydown', onKeyDown);
    return () => {
      document.removeEventListener('mousedown', closeMenu);
      document.removeEventListener('keydown', onKeyDown);
    };
  }, [workspaceMenuOpen]);

  const renderConversationRow = (conv) => {
    const isActive = activeConversationId === conv.id;
    const isRenaming = renamingId === conv.id;
    return (
      <li key={conv.id} className="relative w-full">
        <div
          className={`group relative w-full rounded-lg transition-colors ${
            isActive ? 'bg-surface-active/70 text-white' : 'text-secondary-text hover:bg-surface-hover/60'
          }`}
        >
          {isActive && (
            <span
              aria-hidden="true"
              className="absolute left-0 top-1/2 -translate-y-1/2 h-4 w-[2px] rounded-full bg-glow/70"
            />
          )}
          {isRenaming ? (
            <div className="flex items-center gap-1 px-2.5 py-1.5">
              <input
                autoFocus
                aria-label={`Rename ${conv.title}`}
                value={renameValue}
                onChange={(e) => setRenameValue(e.target.value)}
                onBlur={(e) => commitRename(conv.id, e)}
                onKeyDown={(e) => {
                  if (e.key === 'Enter') commitRename(conv.id, e);
                  if (e.key === 'Escape') cancelRename();
                }}
                onClick={(e) => e.stopPropagation()}
                className="flex-1 min-w-0 bg-transparent border-b border-primary/40 text-sm text-white outline-none"
              />
              <button
                type="button"
                onMouseDown={(e) => {
                  // Prevent the input's blur handler from saving the draft.
                  e.preventDefault();
                  cancelRename();
                }}
                className="p-1 text-muted hover:text-white transition-colors"
                aria-label="Cancel rename"
                title="Cancel rename"
              >
                <X className="w-3.5 h-3.5" />
              </button>
            </div>
          ) : (
            <button
              type="button"
              onClick={() => onSelectConversation(conv.id)}
              className="w-full min-w-0 text-left px-3 py-2 pr-9 rounded-lg cursor-pointer"
              aria-current={isActive ? 'true' : undefined}
            >
              <span className="block truncate text-sm leading-5" title={conv.title}>
                {conv.title}
              </span>
            </button>
          )}
          {!isRenaming && (
            <button
              type="button"
              onClick={(e) => {
                e.stopPropagation();
                setMenuOpenId((current) => (current === conv.id ? null : conv.id));
              }}
              className={`absolute right-1 top-1/2 -translate-y-1/2 p-1.5 rounded-md text-muted hover:text-white hover:bg-surface/80 transition-opacity ${
                menuOpenId === conv.id ? 'opacity-100' : 'opacity-0 group-hover:opacity-100 group-focus-within:opacity-100'
              }`}
              aria-label={`Conversation options for ${conv.title}`}
              aria-haspopup="menu"
              aria-expanded={menuOpenId === conv.id}
              title="Conversation options"
            >
              <MoreHorizontal className="w-4 h-4" />
            </button>
          )}
        </div>

        {menuOpenId === conv.id && (
          <div
            role="menu"
            aria-label={`Options for ${conv.title}`}
            className="mt-1 mb-1 w-full overflow-hidden rounded-xl border border-border/40 bg-surface/95 shadow-lg backdrop-blur"
            onMouseDown={(e) => e.stopPropagation()}
          >
            <button
              type="button"
              role="menuitem"
              onClick={(e) => startRename(conv, e)}
              className="flex w-full items-center gap-2 px-3 py-2.5 text-left text-sm text-secondary-text hover:bg-surface-hover/60 hover:text-white transition-colors"
            >
              <Pencil className="w-4 h-4" />
              Rename
            </button>
            <button
              type="button"
              role="menuitem"
              onClick={(e) => requestDelete(conv, e)}
              className="flex w-full items-center gap-2 px-3 py-2.5 text-left text-sm text-error hover:bg-error/10 transition-colors"
            >
              <Trash2 className="w-4 h-4" />
              Delete
            </button>
          </div>
        )}
      </li>
    );
  };

  return (
    <aside
      style={{
        width: collapsed ? 68 : 316,
        minWidth: collapsed ? 68 : 316,
        maxWidth: collapsed ? 68 : 316,
      }}
      className={`querya-sidebar relative flex flex-col flex-none h-full glass-card border-0 ${collapsed ? 'is-collapsed' : ''}`}
    >
      <button
        type="button"
        onClick={(event) => {
          event.preventDefault();
          event.stopPropagation();
          onToggleCollapse?.();
        }}
        aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
        className="querya-sidebar-toggle absolute z-20 top-4 -right-3.5 w-7 h-7 rounded-full flex items-center justify-center text-secondary-text"
      >
        {collapsed ? <ChevronRight className="w-4 h-4" /> : <ChevronLeft className="w-4 h-4" />}
      </button>

      {collapsed ? (
        <div className="querya-sidebar-rail flex flex-col items-center h-full py-5 gap-3.5" data-testid="sidebar-thin-rail">
          <button
            type="button"
            onClick={onToggleCollapse}
            className="querya-brand-gradient w-11 h-11 rounded-2xl flex items-center justify-center shadow-sm shrink-0"
            title="Querya AI — Expand sidebar"
            aria-label="Querya AI"
          >
            <Sparkles className="w-5 h-5 text-white" />
          </button>
          <button type="button" onClick={onBack} className="querya-rail-button" title="Back to workspaces" aria-label="Back to workspaces">
            <ArrowLeft className="w-5 h-5" />
          </button>
          <div className="w-7 h-px bg-white/[0.08] my-1 shrink-0" />
          <button type="button" onClick={onNewChat} className="querya-rail-button is-primary" title="New Chat" aria-label="New Chat">
            <MessageSquarePlus className="w-5 h-5" />
          </button>
          {onSelectView && (
            <>
              <button
                type="button"
                onClick={() => onSelectView('chat')}
                className={`querya-rail-button ${activeView === 'chat' ? 'is-active' : ''}`}
                title="Chat"
                aria-label="Chat"
              >
                <MessageSquare className="w-5 h-5" />
              </button>
              <button
                type="button"
                onClick={() => onSelectView('documents')}
                className={`querya-rail-button ${activeView === 'documents' ? 'is-active' : ''}`}
                title={`Documents & Chunks (${documentCount})`}
                aria-label="Documents & Chunks"
              >
                <FileStack className="w-5 h-5" />
              </button>
              {showMemory && (
                <button
                  type="button"
                  onClick={() => onSelectView('memory')}
                  className={`querya-rail-button ${activeView === 'memory' ? 'is-active' : ''}`}
                  title="Memory"
                  aria-label="Memory"
                >
                  <BrainCircuit className="w-5 h-5" />
                </button>
              )}
            </>
          )}
          <button type="button" onClick={onToggleCollapse} className="querya-rail-button" title="Search chats" aria-label="Search chats">
            <Search className="w-5 h-5" />
          </button>
          <button
            type="button"
            onClick={onOpenChangeImpact}
            className="querya-rail-button"
            title="Change Impact Analyzer"
            aria-label="Change Impact Analyzer"
          >
            <GitCompareArrows className="w-5 h-5" />
          </button>
          <div className="flex-1" />
          <button type="button" className="querya-rail-button" title="Settings" aria-label="Settings">
            <Settings className="w-5 h-5" />
          </button>
        </div>
      ) : (
      <motion.div
        initial={{ opacity: 0, x: -4 }}
        animate={{ opacity: 1, x: 0 }}
        transition={{ duration: 0.18 }}
        className="flex flex-1 flex-col min-h-0 min-w-0 overflow-hidden"
      >
      <div className="shrink-0 p-5 border-b border-border">
        <button
          onClick={onBack}
          className="flex items-center gap-1.5 text-sm text-muted hover:text-white transition-colors mb-4"
        >
          <ArrowLeft className="w-4 h-4" />
          Back to workspaces
        </button>

        <div className="flex items-center gap-2.5 mb-1">
          <div className="querya-brand-gradient w-9 h-9 rounded-xl flex items-center justify-center">
            <Sparkles className="w-4 h-4 text-white" />
          </div>
          <div>
            <h1 className="text-[1.0625rem] font-semibold text-white tracking-tight">Querya AI</h1>
            <p className="text-[0.8125rem] text-muted truncate">{activeWorkspaceLabel}</p>
          </div>
        </div>

        <p className="micro-label mt-4 mb-1.5">Workspace</p>
        <div className="relative" onMouseDown={(e) => e.stopPropagation()}>
          <button
            type="button"
            onClick={() => setWorkspaceMenuOpen((open) => !open)}
            aria-haspopup="listbox"
            aria-expanded={workspaceMenuOpen}
            aria-label="Switch workspace"
            className="w-full flex items-center gap-2.5 px-3 py-2.5 rounded-xl bg-surface/60 border border-border/10 text-sm text-white hover:bg-surface-hover/60 transition-colors"
          >
            {(() => {
              const Icon = workspaceIcon(activeWorkspace.name);
              return <Icon className="w-4 h-4 flex-shrink-0 text-glow" />;
            })()}
            <span className="flex-1 min-w-0 truncate text-left">
              {activeWorkspaceLabel}
            </span>
            <ChevronDown className={`w-4 h-4 flex-shrink-0 text-muted transition-transform ${workspaceMenuOpen ? 'rotate-180' : ''}`} />
          </button>
          {workspaceMenuOpen && (
            <div
              role="listbox"
              aria-label="Workspaces"
              className="absolute z-30 mt-1 w-full max-h-60 overflow-y-auto rounded-xl border border-border/40 bg-surface/95 shadow-lg backdrop-blur p-1"
            >
              {workspaceOptions.map((entry) => {
                const Icon = workspaceIcon(entry.name);
                const isActive = workspace === entry.name;
                return (
                  <button
                    key={entry.name}
                    type="button"
                    role="option"
                    aria-selected={isActive}
                    onClick={() => {
                      setWorkspaceMenuOpen(false);
                      onSwitchWorkspace(entry.name);
                    }}
                    className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-lg text-sm text-left transition-colors ${
                      isActive ? 'bg-surface-active text-white' : 'text-muted hover:text-white hover:bg-surface-hover/60'
                    }`}
                  >
                    <Icon className={`w-4 h-4 flex-shrink-0 ${isActive ? 'text-glow' : ''}`} />
                    <span className="truncate">{entry.display_name || entry.name}</span>
                  </button>
                );
              })}
            </div>
          )}
        </div>
      </div>

      <div className="shrink-0 p-3.5 space-y-2.5">
        <motion.button
          whileHover={{ scale: 1.02 }}
          whileTap={{ scale: 0.98 }}
          onClick={onNewChat}
          className="w-full flex items-center gap-2.5 px-4 py-2.5 gradient-btn rounded-card text-[0.9375rem] font-medium text-white"
        >
          <MessageSquarePlus className="w-4 h-4" />
          New Chat
        </motion.button>

        <div className="relative">
          <Search className="absolute left-3.5 top-1/2 -translate-y-1/2 w-4 h-4 text-muted" />
          <input
            type="text"
            placeholder="Search conversations..."
            aria-label="Search conversations"
            value={searchQuery}
            onChange={handleSearchChange}
            className="w-full pl-10 pr-9 py-2.5 glass-input rounded-xl text-sm text-secondary-text placeholder:text-muted focus:outline-none focus:border-primary/50 transition-colors"
          />
          {isSearching && (
            <button
              type="button"
              onClick={clearSearch}
              aria-label="Clear search"
              title="Clear search"
              className="absolute right-2 top-1/2 -translate-y-1/2 p-1 text-muted hover:text-white transition-colors"
            >
              <X className="w-4 h-4" />
            </button>
          )}
        </div>

        <button
          type="button"
          onClick={onOpenChangeImpact}
          className="w-full flex items-center gap-2.5 px-3.5 py-2.5 rounded-xl glass-raised text-sm text-secondary-text hover:text-white hover:border-glow/30 transition-colors"
          title="Open the Change Impact Analyzer"
        >
          <GitCompareArrows className="w-4 h-4 flex-shrink-0 text-glow" />
          <span className="truncate">Change Impact Analyzer</span>
        </button>

        {onSelectView && (
          <nav aria-label="Workspace features" className="pt-1 space-y-1">
            <button
              type="button"
              onClick={() => onSelectView('chat')}
              aria-current={activeView === 'chat' ? 'page' : undefined}
              className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-xl text-sm transition-colors ${
                activeView === 'chat'
                  ? 'bg-surface-active/80 text-white font-medium'
                  : 'text-secondary-text hover:bg-surface-hover/60 hover:text-white'
              }`}
            >
              <MessageSquare className="w-4 h-4 flex-shrink-0" />
              <span className="flex-1 text-left truncate">Chat</span>
            </button>
            <button
              type="button"
              onClick={() => onSelectView('documents')}
              aria-current={activeView === 'documents' ? 'page' : undefined}
              className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-xl text-sm transition-colors ${
                activeView === 'documents'
                  ? 'bg-surface-active/80 text-white font-medium'
                  : 'text-secondary-text hover:bg-surface-hover/60 hover:text-white'
              }`}
            >
              <FileStack className="w-4 h-4 flex-shrink-0" />
              <span className="flex-1 text-left truncate">Documents &amp; Chunks</span>
              <span className="workspace-view-tab-count">{documentCount}</span>
            </button>
            {showMemory && (
              <button
                type="button"
                onClick={() => onSelectView('memory')}
                aria-current={activeView === 'memory' ? 'page' : undefined}
                className={`w-full flex items-center gap-2.5 px-3 py-2 rounded-xl text-sm transition-colors ${
                  activeView === 'memory'
                    ? 'bg-surface-active/80 text-white font-medium'
                    : 'text-secondary-text hover:bg-surface-hover/60 hover:text-white'
                }`}
              >
                <BrainCircuit className="w-4 h-4 flex-shrink-0" />
                <span className="flex-1 text-left truncate">Memory</span>
              </button>
            )}
          </nav>
        )}
      </div>

      <div
        className="querya-conversation-history flex-1 min-h-0 overflow-y-auto px-3 pb-3"
        data-testid="conversation-history"
      >
        <p className="micro-label px-2 mb-2">
          {isSearching ? 'Search results' : 'Conversation history'}
        </p>
        {conversationsLoading ? (
          <p className="text-sm text-muted px-2 py-4 text-center">Loading conversations...</p>
        ) : visible.length === 0 ? (
          <p className="text-sm text-muted px-2 py-4 text-center">
            {isSearching ? 'No matches found' : 'No conversations yet'}
          </p>
        ) : isSearching ? (
          <ul className="flex w-full flex-col gap-1" data-testid="conversation-list">
            {visible.map(renderConversationRow)}
          </ul>
        ) : (
          <div className="flex w-full flex-col gap-3" data-testid="conversation-list">
            {groups.map((group) => (
              <section key={group.label} aria-label={group.label}>
                <p className="px-2 pb-1 text-[0.8125rem] font-medium uppercase tracking-wider text-muted">
                  {group.label}
                </p>
                <ul className="flex w-full flex-col gap-1">
                  {group.conversations.map(renderConversationRow)}
                </ul>
              </section>
            ))}
          </div>
        )}
      </div>

      <div className="shrink-0 p-3.5 border-t border-border space-y-2">
        {!isEnterprise && (
          <div className="glass-raised flex items-center justify-between px-3.5 py-2.5 rounded-xl">
            <div className="flex items-center gap-2">
              <HardDrive className="w-4 h-4 text-glow" />
              <span className="text-sm text-muted">Storage</span>
            </div>
            <span className="text-sm font-medium text-white">{formatFileSize(storageUsed)}</span>
          </div>
        )}

        <motion.button
          whileHover={{ x: 2 }}
          className="ghost-btn w-full flex items-center gap-2.5 px-3.5 py-2.5 rounded-xl text-sm font-medium"
        >
          <Settings className="w-4 h-4" />
          Settings
        </motion.button>
      </div>
      </motion.div>
      )}

      {pendingDelete &&
        createPortal(
          <div
            className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4"
            onMouseDown={() => {
              if (!deleting) setPendingDelete(null);
            }}
          >
            <div
              role="dialog"
              aria-modal="true"
              aria-labelledby="delete-conversation-heading"
              className="w-full max-w-md rounded-2xl border border-border/50 bg-surface/95 p-6 shadow-2xl backdrop-blur"
              onMouseDown={(e) => e.stopPropagation()}
              onKeyDown={(e) => {
                if (e.key === 'Escape' && !deleting) setPendingDelete(null);
              }}
            >
              <h2 id="delete-conversation-heading" className="text-[1.125rem] font-semibold text-white">
                Delete conversation?
              </h2>
              <p className="mt-2.5 text-[0.9375rem] leading-relaxed text-secondary-text">
                “{pendingDelete.title}” and its messages will be deleted. This cannot be undone.
              </p>
              <div className="mt-6 flex justify-end gap-2.5">
                <button
                  type="button"
                  onClick={() => setPendingDelete(null)}
                  disabled={deleting}
                  className="ghost-btn px-4 py-2 rounded-lg text-sm font-medium"
                >
                  Cancel
                </button>
                <button
                  type="button"
                  onClick={confirmDelete}
                  disabled={deleting}
                  className="rounded-lg bg-error/90 px-4 py-2 text-sm font-medium text-white hover:bg-error disabled:opacity-60"
                >
                  {deleting ? 'Deleting...' : 'Delete'}
                </button>
              </div>
            </div>
          </div>,
          document.body
        )}
    </aside>
  );
};

export default Sidebar;
