import { useCallback, useEffect, useRef, useState } from 'react';
import { motion } from 'framer-motion';
import { useNavigate, useParams } from 'react-router-dom';
import toast from 'react-hot-toast';
import { Database, BrainCircuit, ChevronLeft, ChevronRight, Upload as UploadIcon } from 'lucide-react';
import { useApp, MODES } from '../context/AppContext';
import { useChat } from '../hooks/useChat';
import { useUploads } from '../hooks/useUploads';
import Sidebar from '../components/Sidebar';
import Header from '../components/Header';
import ChatWindow from '../components/ChatWindow';
import KnowledgePanel from '../components/KnowledgePanel';
import MemoryPanel from '../components/MemoryPanel';
import UploadPanel from '../components/UploadPanel';

const SUPPORTED_EXTENSIONS = ['.pdf', '.docx', '.txt', '.csv', '.xlsx', '.zip'];

const Chat = () => {
  const { mode: routeWorkspace } = useParams();
  const navigate = useNavigate();
  const { workspace, selectWorkspace, resetWorkspace } = useApp();
  const [rightTab, setRightTab] = useState('knowledge');
  const [sidebarCollapsed, setSidebarCollapsed] = useState(true);
  const [rightPanelCollapsed, setRightPanelCollapsed] = useState(true);

  const fileInputRef = useRef(null);

  useEffect(() => {
    if (routeWorkspace === MODES.COMPANY || routeWorkspace === MODES.UPLOAD) {
      selectWorkspace(routeWorkspace);
    } else {
      navigate('/');
    }
  }, [routeWorkspace, selectWorkspace, navigate]);

  const currentWorkspace = routeWorkspace || workspace;

  const {
    conversations,
    conversationsLoading,
    activeConversation,
    activeConversationId,
    refreshConversations,
    selectConversation,
    createConversation,
    deleteConversation,
    renameConversation,
    sendMessage,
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
    if (currentWorkspace) {
      refreshConversations();
    }
  }, [currentWorkspace, refreshConversations]);

  useEffect(() => {
    if (currentWorkspace === MODES.UPLOAD && activeConversationId) {
      fetchFiles(activeConversationId);
    } else {
      fetchFiles(null);
    }
  }, [currentWorkspace, activeConversationId, fetchFiles]);

  const handleNewChat = useCallback(async () => {
    try {
      await createConversation();
    } catch (error) {
      toast.error(`Failed to create conversation: ${error.message}`);
    }
  }, [createConversation]);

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

  const handleBack = useCallback(() => {
    resetWorkspace();
    navigate('/workspaces');
  }, [navigate, resetWorkspace]);

  const handleAttachClick = useCallback(() => {
    fileInputRef.current?.click();
  }, []);

  const handleFileSelect = useCallback(
    async (e) => {
      const filesToUpload = Array.from(e.target.files || []).filter((file) =>
        SUPPORTED_EXTENSIONS.some((extension) => file.name.toLowerCase().endsWith(extension))
      );
      if (filesToUpload.length === 0) {
        toast.error('Please select a PDF, DOCX, TXT, CSV, or Excel file.');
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

  if (!currentWorkspace) return null;

  return (
    <div className="querya-chat-shell flex flex-col h-full">
      <Header workspace={currentWorkspace} onBack={handleBack} />

      <div className="relative flex flex-1 min-h-0 overflow-hidden">
        <div className="hidden md:flex h-full flex-shrink-0 py-2 pl-4">
          <Sidebar
            workspace={currentWorkspace}
            conversations={conversations}
            conversationsLoading={conversationsLoading}
            activeConversationId={activeConversationId}
            onNewChat={handleNewChat}
            onSelectConversation={selectConversation}
            onDeleteConversation={deleteConversation}
            onRenameConversation={handleRename}
            onSearch={searchConversations}
            storageUsed={storageUsed}
            onSwitchWorkspace={(next) => navigate(`/chat/${next}`)}
            onBack={handleBack}
            collapsed={sidebarCollapsed}
            onToggleCollapse={() => setSidebarCollapsed((value) => !value)}
          />
        </div>

        <main className={`querya-chat-stage flex-1 flex flex-col min-w-0 transition-[margin] duration-300 ${rightPanelCollapsed ? 'lg:mr-[84px]' : 'lg:mr-[400px]'}`}>
          <ChatWindow
            workspace={currentWorkspace}
            conversation={activeConversation}
            onSend={handleSend}
            onRegenerate={handleRegenerate}
            onStop={stopGeneration}
            isGenerating={isGenerating}
            loadingStage={loadingStage}
            hasUploads={files.length > 0}
            onAttach={handleAttachClick}
            showAttach={currentWorkspace === MODES.UPLOAD}
          />

          <input
            ref={fileInputRef}
            type="file"
            accept=".pdf,.docx,.txt,.csv,.xlsx,.zip,.py,.js,.jsx,.mjs,.cjs,.ts,.tsx,.java,.c,.cc,.cpp,.cxx,.h,.hpp,.cs,.go,.rs,.php,.rb,.kt,.swift,.dart,.sql,.sh,.bash,.ps1,.html,.htm,.css,.scss,.less,.json,.yaml,.yml,.xml,.md,.toml"
            multiple
            className="hidden"
            onChange={handleFileSelect}
          />
        </main>

        <motion.aside
          initial={false}
          animate={{ width: rightPanelCollapsed ? 66 : 380, flexBasis: rightPanelCollapsed ? 66 : 380, minWidth: rightPanelCollapsed ? 66 : 360 }}
          transition={{ width: { duration: 0.28, ease: 'easeInOut' }, flexBasis: { duration: 0.28, ease: 'easeInOut' }, minWidth: { duration: 0.28, ease: 'easeInOut' } }}
          className={`hidden lg:flex flex-none min-w-0 flex-col absolute right-3 top-2 bottom-2 z-20 querya-right-rail ${rightPanelCollapsed ? 'is-collapsed' : ''}`}
        >
          <button
            type="button"
            onClick={() => setRightPanelCollapsed((value) => !value)}
            aria-label={rightPanelCollapsed ? 'Expand right panel' : 'Collapse right panel'}
            title={rightPanelCollapsed ? 'Expand right panel' : 'Collapse right panel'}
            className="querya-sidebar-toggle absolute z-20 top-4 -left-3 w-7 h-7 rounded-full flex items-center justify-center text-secondary-text"
          >
            {rightPanelCollapsed ? <ChevronLeft className="w-3.5 h-3.5" /> : <ChevronRight className="w-3.5 h-3.5" />}
          </button>

          {rightPanelCollapsed ? (
            <div className="querya-sidebar-rail flex flex-col items-center h-full py-4 gap-3">
              {currentWorkspace === MODES.COMPANY ? (
                <>
                  <button
                    onClick={() => { setRightTab('knowledge'); setRightPanelCollapsed(false); }}
                    className={`querya-rail-button ${rightTab === 'knowledge' ? 'is-active' : ''}`}
                    title="Knowledge"
                    aria-label="Knowledge"
                  ><Database className="w-4 h-4" /></button>
                  <button
                    onClick={() => { setRightTab('memory'); setRightPanelCollapsed(false); }}
                    className={`querya-rail-button ${rightTab === 'memory' ? 'is-active' : ''}`}
                    title="Memory"
                    aria-label="Memory"
                  ><BrainCircuit className="w-4 h-4" /></button>
                </>
              ) : (
                <button onClick={() => setRightPanelCollapsed(false)} className="querya-rail-button is-active" title="Uploads" aria-label="Uploads">
                  <UploadIcon className="w-4 h-4" />
                </button>
              )}
            </div>
          ) : (
            currentWorkspace === MODES.COMPANY ? (
              <div className="querya-right-content flex w-full min-w-0 flex-col h-full min-h-0 overflow-hidden">
                <div className="flex items-center gap-1 p-2 querya-right-tabs">
                  <button
                    onClick={() => setRightTab('knowledge')}
                    className={`flex-1 flex items-center justify-center gap-1.5 px-2 py-1.5 rounded-lg text-[11px] transition-all ${
                      rightTab === 'knowledge'
                        ? 'bg-primary/20 text-white border border-primary/30'
                        : 'text-muted border border-transparent'
                    }`}
                  >
                    <Database className="w-3 h-3" />
                    Knowledge
                  </button>
                  <button
                    onClick={() => setRightTab('memory')}
                    className={`flex-1 flex items-center justify-center gap-1.5 px-2 py-1.5 rounded-lg text-[11px] transition-all ${
                      rightTab === 'memory'
                        ? 'bg-primary/20 text-white border border-primary/30'
                        : 'text-muted border border-transparent'
                    }`}
                  >
                    <BrainCircuit className="w-3 h-3" />
                    Memory
                  </button>
                </div>
                <div className="flex-1 w-full min-w-0 min-h-0 overflow-y-auto overflow-x-hidden">
                  {rightTab === 'knowledge' ? <KnowledgePanel /> : <MemoryPanel />}
                </div>
              </div>
            ) : (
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
              />
            )
          )}
        </motion.aside>
      </div>
    </div>
  );
};

export default Chat;
