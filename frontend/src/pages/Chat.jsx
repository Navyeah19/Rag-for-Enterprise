import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { useLocation, useNavigate, useParams } from 'react-router-dom';
import toast from 'react-hot-toast';
import { BrainCircuit, FileStack, MessageSquare, X } from 'lucide-react';
import { useApp, MODES } from '../context/AppContext';
import { useChat } from '../hooks/useChat';
import { useUploads } from '../hooks/useUploads';
import { kbListDocuments } from '../services/api';
import Sidebar from '../components/Sidebar';
import Header from '../components/Header';
import ChatWindow from '../components/ChatWindow';
import KnowledgePanel from '../components/KnowledgePanel';
import MemoryPanel from '../components/MemoryPanel';
import UploadPanel from '../components/UploadPanel';
import { isSupportedUploadName, MAX_CHAT_UPLOAD_FILES, UPLOAD_INPUT_ACCEPT } from '../utils/uploadTypes';

const Chat = () => {
  const { mode: routeWorkspace } = useParams();
  const navigate = useNavigate();
  const location = useLocation();
  const { workspace, selectWorkspace, resetWorkspace } = useApp();
  const [activeView, setActiveView] = useState('chat');
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);
  const [kbDocCount, setKbDocCount] = useState(0);

  const fileInputRef = useRef(null);
  const tabRefs = useRef([]);

  // Derive synchronously so opening a workspace renders the full chat interface
  // on the very first paint without waiting for an effect cycle.
  const currentWorkspace = routeWorkspace || workspace || MODES.COMPANY;
  const isUploadWorkspace = currentWorkspace === MODES.UPLOAD;

  useEffect(() => {
    if (!routeWorkspace) {
      navigate('/workspaces', { replace: true });
      return;
    }
    if (workspace !== routeWorkspace) {
      selectWorkspace(routeWorkspace);
    }
  }, [routeWorkspace, workspace, selectWorkspace, navigate]);

  // Reset back to the Chat view whenever the user switches workspaces.
  useEffect(() => {
    setActiveView('chat');
    setMobileSidebarOpen(false);
  }, [currentWorkspace]);

  const {
    conversations,
    conversationsLoading,
    conversationLoading,
    activeConversation,
    activeConversationId,
    refreshConversations,
    selectConversation,
    createConversation,
    deleteConversation,
    renameConversation,
    sendMessage,
    sendMessageStreamWithProvider,
    regenerateLastResponse,
    searchConversations,
    isGenerating,
    loadingStage,
    stopGeneration,
  } = useChat(currentWorkspace);

  const {
    files,
    storageUsed,
    uploading,
    uploadProgress,
    fetchFiles,
    uploadFiles,
    removeFile,
    reindexFile,
    clearAll,
  } = useUploads();

  useEffect(() => {
    refreshConversations();
  }, [currentWorkspace, refreshConversations]);

  useEffect(() => {
    if (isUploadWorkspace && activeConversationId) {
      fetchFiles(activeConversationId);
    } else {
      fetchFiles(null);
    }
  }, [isUploadWorkspace, activeConversationId, fetchFiles]);

  // Populate the Documents & Chunks count badge on the Knowledge Workspace tab
  // without forcing the user to open the tab first.
  useEffect(() => {
    if (isUploadWorkspace) return undefined;
    let cancelled = false;
    kbListDocuments()
      .then((docs) => {
        if (!cancelled && Array.isArray(docs)) {
          setKbDocCount(docs.length);
        }
      })
      .catch(() => {
        // Best-effort badge count; KnowledgePanel surfaces errors when opened.
      });
    return () => {
      cancelled = true;
    };
  }, [isUploadWorkspace, currentWorkspace]);

  // A Google Drive import started from Admin hands over the conversation its
  // files landed in; selecting it makes them queryable without further steps.
  useEffect(() => {
    const importedConversationId = location.state?.driveImportConversationId;
    if (!importedConversationId || !isUploadWorkspace) return;
    selectConversation(importedConversationId);
    navigate(`/chat/${MODES.UPLOAD}`, { replace: true, state: {} });
  }, [location.state, isUploadWorkspace, navigate, selectConversation]);

  const handleSelectConversation = useCallback(
    (conversationId) => {
      setActiveView('chat');
      setMobileSidebarOpen(false);
      return selectConversation(conversationId);
    },
    [selectConversation]
  );

  const handleNewChat = useCallback(async () => {
    setActiveView('chat');
    setMobileSidebarOpen(false);
    try {
      return await createConversation();
    } catch (error) {
      toast.error(`Failed to create conversation: ${error.message}`);
      return null;
    }
  }, [createConversation]);

  const handleSelectView = useCallback((view) => {
    setActiveView(view);
    setMobileSidebarOpen(false);
  }, []);

  const handleSwitchWorkspace = useCallback(
    (next) => {
      if (!next || next === currentWorkspace) return;
      selectWorkspace(next);
      setActiveView('chat');
      setMobileSidebarOpen(false);
      navigate(`/chat/${encodeURIComponent(next)}`);
    },
    [currentWorkspace, navigate, selectWorkspace]
  );

  const handleSend = useCallback(
    async (question) => {
      try {
        await sendMessage(question, activeConversationId);
      } catch (error) {
        toast.error(error.message);
      }
    },
    [activeConversationId, sendMessage]
  );

  const handleRegenerate = useCallback(async () => {
    if (!activeConversationId) return;
    try {
      await regenerateLastResponse(activeConversationId);
    } catch (error) {
      toast.error(error.message);
    }
  }, [activeConversationId, regenerateLastResponse]);

  const handleSwitchProvider = useCallback(
    async (provider) => {
      const lastUser = activeConversation?.messages
        ?.slice()
        .reverse()
        .find((m) => m.role === 'user');
      if (!lastUser) return;
      try {
        await sendMessageStreamWithProvider(lastUser.content, activeConversationId, null, provider);
      } catch (error) {
        toast.error(error.message);
      }
    },
    [activeConversation, activeConversationId, sendMessageStreamWithProvider]
  );

  const handleBack = useCallback(() => {
    resetWorkspace();
    navigate('/workspaces');
  }, [navigate, resetWorkspace]);

  const handleAttachClick = useCallback(() => {
    fileInputRef.current?.click();
  }, []);

  const handleFileSelect = useCallback(
    async (e) => {
      const selectedFiles = Array.from(e.target.files || []);
      if (selectedFiles.length > MAX_CHAT_UPLOAD_FILES) {
        toast.error(`Choose up to ${MAX_CHAT_UPLOAD_FILES} files at a time.`);
        e.target.value = '';
        return;
      }
      const filesToUpload = selectedFiles.filter((file) => isSupportedUploadName(file.name));
      if (filesToUpload.length > 0 && filesToUpload.length !== selectedFiles.length) {
        toast.error('Some selected files are not supported and were skipped.');
      }
      if (filesToUpload.length === 0) {
        toast.error('Choose supported documents, data, images, source code, or ZIP files.');
        e.target.value = '';
        return;
      }

      let convId = activeConversationId;
      if (!convId) {
        try {
          convId = await createConversation();
        } catch (error) {
          toast.error(`Failed to create conversation: ${error.message}`);
          e.target.value = '';
          return;
        }
      }
      await uploadFiles(convId, filesToUpload);
      e.target.value = '';
    },
    [activeConversationId, createConversation, uploadFiles]
  );

  const handleRename = useCallback(
    async (conversationId, title) => {
      try {
        await renameConversation(conversationId, title);
        toast.success('Conversation renamed');
      } catch (error) {
        toast.error(error.message);
      }
    },
    [renameConversation]
  );

  const documentCount = isUploadWorkspace ? files.length : kbDocCount;

  const tabs = useMemo(() => {
    const items = [
      { id: 'chat', label: 'Chat', icon: MessageSquare },
      { id: 'documents', label: 'Documents & Chunks', icon: FileStack, count: documentCount },
    ];
    if (!isUploadWorkspace) {
      items.push({ id: 'memory', label: 'Memory', icon: BrainCircuit });
    }
    return items;
  }, [documentCount, isUploadWorkspace]);

  const handleTabKeyDown = (event, index) => {
    let nextIndex = null;
    if (event.key === 'ArrowRight') nextIndex = (index + 1) % tabs.length;
    else if (event.key === 'ArrowLeft') nextIndex = (index - 1 + tabs.length) % tabs.length;
    else if (event.key === 'Home') nextIndex = 0;
    else if (event.key === 'End') nextIndex = tabs.length - 1;
    if (nextIndex === null) return;
    event.preventDefault();
    // Selection by activation: moving focus with arrows avoids firing on-demand
    // document/memory API fetches for intermediate tabs.
    tabRefs.current[nextIndex]?.focus();
  };

  useEffect(() => {
    const activeIndex = tabs.findIndex((tab) => tab.id === activeView);
    if (activeIndex >= 0) {
      tabRefs.current[activeIndex]?.scrollIntoView?.({ block: 'nearest', inline: 'nearest' });
    }
  }, [activeView, tabs]);

  const sidebarProps = {
    workspace: currentWorkspace,
    conversations,
    conversationsLoading,
    activeConversationId,
    onNewChat: handleNewChat,
    onSelectConversation: handleSelectConversation,
    onDeleteConversation: deleteConversation,
    onRenameConversation: handleRename,
    onSearch: searchConversations,
    storageUsed,
    onSwitchWorkspace: handleSwitchWorkspace,
    onBack: handleBack,
    onOpenChangeImpact: () => navigate('/change-impact'),
    activeView,
    onSelectView: handleSelectView,
    documentCount,
    showMemory: !isUploadWorkspace,
  };

  return (
    <div className="querya-chat-shell flex flex-col h-full min-h-0">
      <Header
        workspace={currentWorkspace}
        onBack={handleBack}
        onOpenMobileSidebar={() => setMobileSidebarOpen(true)}
      />

      <div className="relative flex flex-1 min-h-0 overflow-hidden">
        <div className={`hidden md:flex h-full flex-shrink-0 py-2 transition-[padding] duration-200 ${sidebarCollapsed ? 'pl-3' : 'pl-4'}`}>
          <Sidebar
            {...sidebarProps}
            collapsed={sidebarCollapsed}
            onToggleCollapse={() => setSidebarCollapsed((value) => !value)}
          />
        </div>

        {mobileSidebarOpen && (
          <div
            className="fixed inset-0 z-40 flex md:hidden bg-black/60 backdrop-blur-sm"
            onMouseDown={() => setMobileSidebarOpen(false)}
          >
            <div
              className="relative flex h-full w-[320px] max-w-[88vw] p-2"
              onMouseDown={(event) => event.stopPropagation()}
            >
              <Sidebar
                {...sidebarProps}
                collapsed={false}
                onToggleCollapse={() => setMobileSidebarOpen(false)}
              />
              <button
                type="button"
                onClick={() => setMobileSidebarOpen(false)}
                aria-label="Close conversations menu"
                className="absolute right-4 top-4 z-50 rounded-lg border border-border/40 bg-surface p-1.5 text-secondary-text hover:text-white"
              >
                <X className="h-4 w-4" />
              </button>
            </div>
          </div>
        )}

        <main className="querya-chat-stage flex-1 flex flex-col min-w-0 min-h-0">
          <div
            role="tablist"
            aria-label="Workspace views"
            className="workspace-view-tablist shrink-0"
          >
            {tabs.map((tab, index) => {
              const Icon = tab.icon;
              const isSelected = activeView === tab.id;
              return (
                <button
                  key={tab.id}
                  ref={(el) => {
                    tabRefs.current[index] = el;
                  }}
                  type="button"
                  role="tab"
                  id={`workspace-tab-${tab.id}`}
                  aria-selected={isSelected}
                  tabIndex={isSelected ? 0 : -1}
                  onClick={() => setActiveView(tab.id)}
                  onKeyDown={(event) => handleTabKeyDown(event, index)}
                  className="workspace-view-tab"
                >
                  <Icon className="w-4 h-4 shrink-0" />
                  <span>{tab.label}</span>
                  {typeof tab.count === 'number' && (
                    <span className="workspace-view-tab-count">{tab.count}</span>
                  )}
                </button>
              );
            })}
          </div>

          <div
            role="tabpanel"
            id={`workspace-panel-${activeView}`}
            aria-labelledby={`workspace-tab-${activeView}`}
            className="flex-1 flex flex-col min-w-0 min-h-0 overflow-hidden"
          >
            {activeView === 'chat' && (
              <ChatWindow
                workspace={currentWorkspace}
                conversation={activeConversation}
                conversationLoading={conversationLoading}
                onSend={handleSend}
                onRegenerate={handleRegenerate}
                onStop={stopGeneration}
                isGenerating={isGenerating}
                loadingStage={loadingStage}
                hasUploads={files.length > 0}
                onAttach={handleAttachClick}
                showAttach={isUploadWorkspace}
                onSwitchProvider={handleSwitchProvider}
              />
            )}

            {activeView === 'documents' && (
              <div className="flex-1 min-h-0 overflow-y-auto overflow-x-hidden">
                {isUploadWorkspace ? (
                  <UploadPanel
                    conversationId={activeConversationId}
                    files={files}
                    storageUsed={storageUsed}
                    uploading={uploading}
                    uploadProgress={uploadProgress}
                    onUpload={uploadFiles}
                    onRemove={removeFile}
                    onReindex={reindexFile}
                    onClearAll={clearAll}
                    onEnsureConversation={handleNewChat}
                    onRefreshFiles={fetchFiles}
                  />
                ) : (
                  <KnowledgePanel onDocumentCountChange={setKbDocCount} />
                )}
              </div>
            )}

            {activeView === 'memory' && !isUploadWorkspace && (
              <div className="flex-1 min-h-0 overflow-y-auto overflow-x-hidden">
                <MemoryPanel />
              </div>
            )}
          </div>

          <input
            ref={fileInputRef}
            type="file"
            accept={UPLOAD_INPUT_ACCEPT}
            multiple
            className="hidden"
            onChange={handleFileSelect}
          />
        </main>
      </div>
    </div>
  );
};

export default Chat;
