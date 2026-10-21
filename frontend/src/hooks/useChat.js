import { useState, useCallback, useRef } from 'react';
import {
  createConversation,
  deleteConversation as deleteConversationApi,
  getConversation,
  getConversations,
  renameConversation as renameConversationApi,
  searchConversations as searchConversationsApi,
  sendWorkspaceMessage,
  streamKnowledgeChat,
} from '../services/api';

const generateTempId = () => `local-${Date.now()}-${Math.random().toString(36).slice(2, 9)}`;

const LOADING_PHASES = {
  RETRIEVING_SOURCES: 'RETRIEVING SOURCES...',
  GENERATING_ANSWER: 'GENERATING ANSWER...',
  COMPLETE: '',
};

const normalizeMessage = (msg) => ({
  ...msg,
  isLoading: false,
  isError: Boolean(msg.is_error),
  // The contract travels with the stored answer, so reopening a conversation
  // highlights the rows the answer was built from rather than a row guessed
  // from matching text — the same agreement a fresh streaming answer shows.
  evidenceContract: msg.evidenceContract || msg.metadata?.evidence_contract || null,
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
  const abortControllerRef = useRef(null);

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

      abortControllerRef.current = new AbortController();
      setIsGenerating(true);
      setLoadingStage(LOADING_PHASES.RETRIEVING_SOURCES);

      // Optimistic user bubble for immediate feedback.
      setActiveConversation((prev) =>
        prev && prev.id === convId
          ? { ...prev, messages: [...(prev.messages || []), { id: generateTempId(), role: 'user', content: question, timestamp: new Date().toISOString() }] }
          : prev
      );

      try {
        const response = await sendWorkspaceMessage(convId, question, workspace);
        if (abortControllerRef.current?.signal.aborted) return;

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
        if (abortControllerRef.current?.signal.aborted) return;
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

  const handleSendStream = useCallback(
    async (question, conversationId, metadataFilter = null) => {
      if (!question.trim() || isGenerating) return;

      let convId = conversationId;
      if (!convId) {
        convId = await handleNewChat();
      }

      abortControllerRef.current = new AbortController();
      setIsGenerating(true);
      setLoadingStage(LOADING_PHASES.RETRIEVING_SOURCES);

      // Optimistic user bubble for immediate feedback.
      setActiveConversation((prev) =>
        prev && prev.id === convId
          ? { ...prev, messages: [...(prev.messages || []), { id: generateTempId(), role: 'user', content: question, timestamp: new Date().toISOString() }] }
          : prev
      );

      // Create empty assistant message for streaming
      const assistantMessageId = generateTempId();
      setActiveConversation((prev) =>
        prev && prev.id === convId
          ? {
              ...prev,
              messages: [
                ...(prev.messages || []),
                { id: assistantMessageId, role: 'assistant', content: '', timestamp: new Date().toISOString(), isStreaming: true },
              ],
            }
          : prev
      );

      let fullAnswer = '';
      let citations = [];
      let citationDetails = [];
      let evidenceContract = null;
      let agentAction = 'agentic_rag';
      let generationStarted = false;

      try {
        await streamKnowledgeChat(
          question,
          metadataFilter,
          // onChunk
          (chunk, metadata) => {
            if (metadata) {
              citations = metadata.citations || [];
              citationDetails = metadata.citation_details || [];
              evidenceContract = metadata.evidence_contract || evidenceContract;
              agentAction = metadata.agent_action || 'agentic_rag';
              generationStarted = true;
              setLoadingStage(LOADING_PHASES.GENERATING_ANSWER);
            } else if (chunk) {
              if (!generationStarted) {
                generationStarted = true;
                setLoadingStage(LOADING_PHASES.GENERATING_ANSWER);
              }
              fullAnswer += chunk;
              setActiveConversation((prev) =>
                prev && prev.id === convId
                  ? {
                      ...prev,
                      messages: prev.messages.map((msg) =>
                        msg.id === assistantMessageId
                          ? { ...msg, content: fullAnswer }
                          : msg
                      ),
                    }
                  : prev
              );
            }
          },
          // onError
          (error) => {
            if (abortControllerRef.current?.signal.aborted) return;
            setActiveConversation((prev) =>
              prev && prev.id === convId
                ? {
                    ...prev,
                    messages: prev.messages.map((msg) =>
                      msg.id === assistantMessageId
                        ? { ...msg, content: `Sorry, something went wrong: ${error.message}`, isError: true, isStreaming: false }
                        : msg
                    ),
                  }
                : prev
            );
          },
          // onDone
          (finalData) => {
            if (abortControllerRef.current?.signal.aborted) return;
            
            // Update final state
            const finalCitations = finalData.citations || citations;
            const finalCitationDetails = finalData.citation_details || citationDetails;
            const finalEvidenceContract = finalData.evidence_contract ?? evidenceContract;
            const finalAgentAction = finalData.agent_action || agentAction;
            const finalAnswer = finalData.answer || fullAnswer;

            setActiveConversation((prev) =>
              prev && prev.id === convId
                ? {
                    ...prev,
                    messages: prev.messages.map((msg) =>
                      msg.id === assistantMessageId
                        ? {
                            ...msg,
                            content: finalAnswer,
                            citations: finalCitations,
                            citationDetails: finalCitationDetails,
                            evidenceContract: finalEvidenceContract,
                            agentAction: finalAgentAction,
                            isStreaming: false,
                          }
                        : msg
                    ),
                  }
                : prev
            );

            // Update conversation title if needed
            if (finalData.question && convId) {
              setConversations((prev) =>
                prev.map((c) =>
                  c.id === convId ? { ...c, title: finalData.question.substring(0, 50) } : c
                )
              );
            }
          },
          convId,
          abortControllerRef.current.signal
        );

      } catch (error) {
        if (abortControllerRef.current?.signal.aborted) return;
        setActiveConversation((prev) =>
          prev && prev.id === convId
            ? {
                ...prev,
                messages: prev.messages.map((msg) =>
                  msg.id === assistantMessageId
                    ? { ...msg, content: `Sorry, something went wrong: ${error.message}`, isError: true, isStreaming: false }
                    : msg
                ),
              }
            : prev
        );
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
    sendMessageStream: handleSendStream,
    regenerateLastResponse: handleRegenerate,
    searchConversations: handleSearch,
    isGenerating,
    loadingStage,
    formatCitations,
    stopGeneration: useCallback(() => {
      if (abortControllerRef.current) {
        abortControllerRef.current.abort();
      }
      setIsGenerating(false);
      setLoadingStage('');
    }, []),
  };
};
