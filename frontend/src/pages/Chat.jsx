import { useCallback, useEffect, useRef, useState } from 'react';
import { useNavigate, useParams } from 'react-router-dom';
import toast from 'react-hot-toast';
import { Database, BrainCircuit } from 'lucide-react';
import { useApp, MODES } from '../context/AppContext';
import { useChat } from '../hooks/useChat';
import { useUploads } from '../hooks/useUploads';
import Sidebar from '../components/Sidebar';
import Header from '../components/Header';
import ChatWindow from '../components/ChatWindow';
import KnowledgePanel from '../components/KnowledgePanel';
import MemoryPanel from '../components/MemoryPanel';
import UploadPanel from '../components/UploadPanel';

const SUPPORTED_EXTENSIONS = ['.pdf', '.docx', '.txt', '.csv', '.xlsx'];

const Chat = () => {
  const { mode: routeWorkspace } = useParams();
  const navigate = useNavigate();
  const { workspace, selectWorkspace, resetWorkspace } = useApp();
  const [rightTab, setRightTab] = useState('knowledge');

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
    navigate('/');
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

      <div className="flex flex-1 min-h-0 overflow-hidden">
        <div className="hidden md:flex">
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
          />
        </div>

        <main className="querya-chat-stage flex-1 flex flex-col min-w-0 border-x border-border">
          <ChatWindow
            workspace={currentWorkspace}
            conversation={activeConversation}
            onSend={handleSend}
            onRegenerate={handleRegenerate}
            isGenerating={isGenerating}
            loadingStage={loadingStage}
            hasUploads={files.length > 0}
            onAttach={handleAttachClick}
            showAttach={currentWorkspace === MODES.UPLOAD}
          />

          <input
            ref={fileInputRef}
            type="file"
            accept=".pdf,.docx,.txt,.csv,.xlsx"
            multiple
            className="hidden"
            onChange={handleFileSelect}
          />
        </main>

        {currentWorkspace === MODES.COMPANY ? (
          <div className="hidden lg:flex flex-col h-full">
            <div className="flex items-center gap-1 p-2 border-b border-border bg-white/[0.03]">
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
            <div className="flex-1 min-h-0">
              {rightTab === 'knowledge' ? (
                <KnowledgePanel />
              ) : (
                <MemoryPanel />
              )}
            </div>
          </div>
        ) : (
          <div className="hidden lg:flex">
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
          </div>
        )}
      </div>
    </div>
  );
};

export default Chat;
