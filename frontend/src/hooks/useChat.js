import { useState, useCallback, useRef } from 'react';
import {
  createConversation,
  deleteConversation as deleteConversationApi,
  getConversation,
  getConversations,
  renameConversation as renameConversationApi,
  searchConversations as searchConversationsApi,
  sendWorkspaceMessage,
} from '../services/api';

const generateTempId = () => `local-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;

const normalizeMessage = (msg) => ({
  ...msg,
  isLoading: false,
  isError: Boolean(msg.is_error),
});

const normalizeConversation = (conversation) => ({
  ...conversation,
  messages: (conversation.messages || []).map(normalizeMessage),
  files: conversation.files || [],
});

const formatCitations = (citationDetails = [], citations = []) => {
  if (citationDetails?.length) return citationDetails;
  return (citations || []).map((citation) => {
    if (typeof citation === 'object') return citation;
    return {
      documentName: citation.split(/[/\\]/).pop() || citation,
      pageNumber: null,
      location: null,
    };
  });
};

export const useChat = (workspace) => {
  const [conversations, setConversations] = useState([]);
  const [activeConversationId, setActiveConversationId] = useState(null);
  const [activeConversation, setActiveConversation] = useState(null);
  const [isGenerating, setIsGenerating] = useState(false);
  const [loadingStage, setLoadingStage] = useState('');
  const [conversationsLoading, setConversationsLoading] = useState(false);
  const abortRef = useRef(false);

  const refreshConversations = useCallback(async () => {
    setConversationsLoading(true);
    try {
      const list = await getConversations(workspace);
      setConversations(list || []);
    } catch {
      setConversations([]);
    } finally {
      setConversationsLoading(false);
    }
  }, [workspace]);

  const loadConversation = useCallback(async (conversationId) => {
    const conversation = await getConversation(conversationId);
    const normalized = normalizeConversation(conversation);
    setActiveConversation(normalized);
    return normalized;
  }, []);

  const selectConversation = useCallback(
    async (conversationId) => {
      setActiveConversationId(conversationId);
      setActiveConversation(null);
      try {
        await loadConversation(conversationId);
      } catch (error) {
        setActiveConversation({
          id: conversationId,
          title: 'Conversation',
          messages: [],
          files: [],
        });
      }
    },
    [loadConversation]
  );

  const handleNewChat = useCallback(async () => {
    const conversation = await createConversation(workspace);
    setConversations((prev) => [conversation, ...prev]);
    setActiveConversationId(conversation.id);
    setActiveConversation({ ...conversation, messages: [], files: [] });
    return conversation.id;
  }, [workspace]);

  const handleDelete = useCallback(
    async (conversationId) => {
      try {
        await deleteConversationApi(conversationId);
      } catch {
        // Remove from the UI regardless; the backend enforces cleanup.
      }
      setConversations((prev) => prev.filter((c) => c.id !== conversationId));
      if (activeConversationId === conversationId) {
        setActiveConversationId(null);
        setActiveConversation(null);
      }
    },
    [activeConversationId]
  );

  const handleRename = useCallback(async (conversationId, title) => {
    const updated = await renameConversationApi(conversationId, title);
    setConversations((prev) => prev.map((c) => (c.id === conversationId ? updated : c)));
    setActiveConversation((prev) => (prev && prev.id === conversationId ? { ...prev, title: updated.title } : prev));
    return updated;
  }, []);

  const handleSend = useCallback(
    async (question, conversationId) => {
      if (!question.trim() || isGenerating) return;

      let convId = conversationId;
      if (!convId) {
        convId = await handleNewChat();
      }

      abortRef.current = false;
      setIsGenerating(true);
      setLoadingStage('Searching the workspace...');

      // Optimistic user bubble for immediate feedback.
      setActiveConversation((prev) =>
        prev && prev.id === convId
          ? { ...prev, messages: [...(prev.messages || []), { id: generateTempId(), role: 'user', content: question, timestamp: new Date().toISOString() }] }
          : prev
      );

      try {
        setLoadingStage('Retrieving sources and generating answer...');
        const response = await sendWorkspaceMessage(convId, question, workspace);
        if (abortRef.current) return;

        // Authoritative persisted state after the round trip.
        const persisted = await getConversation(convId);
        const normalized = normalizeConversation(persisted);
        setActiveConversation((prev) =>
          prev && prev.id === convId ? normalized : normalized
        );
        setConversations((prev) =>
          prev.map((c) =>
            c.id === convId ? { ...c, title: persisted.title } : c
          )
        );
        return response;
      } catch (error) {
        if (abortRef.current) return;
        // The backend persists the user message and an error assistant reply.
        try {
          const persisted = await getConversation(convId);
          const normalized = normalizeConversation(persisted);
          setActiveConversation((prev) =>
            prev && prev.id === convId ? normalized : normalized
          );
        } catch {
          setActiveConversation((prev) =>
            prev && prev.id === convId
              ? {
                  ...prev,
                  messages: [
                    ...(prev.messages || []),
                    { id: generateTempId(), role: 'assistant', content: `Sorry, something went wrong: ${error.message}`, timestamp: new Date().toISOString(), isError: true },
                  ],
                }
              : prev
          );
        }
        throw error;
      } finally {
        setIsGenerating(false);
        setLoadingStage('');
      }
    },
    [isGenerating, workspace, handleNewChat]
  );

  const handleRegenerate = useCallback(
    async (conversationId) => {
      const conversation = activeConversationId === conversationId ? activeConversation : null;
      const messages = conversation?.messages || [];
      const lastUser = [...messages].reverse().find((m) => m.role === 'user');
      if (!lastUser) return;
      // Drop the trailing assistant reply (if the optimistic bubble is absent this is a no-op).
      const trimmed = messages.filter((m, index, arr) => !(m.role === 'assistant' && index === arr.length - 1));
      setActiveConversation((prev) => (prev && prev.id === conversationId ? { ...prev, messages: trimmed } : prev));
      await handleSend(lastUser.content, conversationId);
    },
    [activeConversationId, activeConversation, handleSend]
  );

  const handleSearch = useCallback(
    async (query) => {
      if (!query.trim()) return conversations;
      try {
        return await searchConversationsApi(query, workspace);
      } catch {
        return [];
      }
    },
    [conversations, workspace]
  );

  return {
    conversations,
    conversationsLoading,
    activeConversation,
    activeConversationId,
    setActiveConversationId,
    refreshConversations,
    selectConversation,
    createConversation: handleNewChat,
    deleteConversation: handleDelete,
    renameConversation: handleRename,
    sendMessage: handleSend,
    regenerateLastResponse: handleRegenerate,
    searchConversations: handleSearch,
    isGenerating,
    loadingStage,
    formatCitations,
  };
};
