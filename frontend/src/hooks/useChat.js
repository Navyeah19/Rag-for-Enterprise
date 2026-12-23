import { useState, useCallback, useRef, useEffect } from 'react';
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
  // A stored error reply means the provider failed; the same query can be
  // retried, so the retry affordance survives a reload.
  retryable: msg.retryable ?? Boolean(msg.is_error),
  llmFailure: msg.llmFailure || msg.metadata?.llm_failure || null,
  // The contract travels with the stored answer, so reopening a conversation
  // highlights the rows the answer was built from rather than a row guessed
  // from matching text — the same agreement a fresh streaming answer shows.
  evidenceContract: msg.evidenceContract || msg.metadata?.evidence_contract || null,
  // Images are stored with the message, so a generated or annotated picture
  // survives a reload instead of being re-derived (and re-billed) per view.
  images: msg.images || msg.metadata?.images || [],
  imageIntent: msg.imageIntent || msg.metadata?.image_intent || null,
  // The backend records an answer the model could not finish, so the warning
  // stays attached to the message after a reload instead of vanishing.
  incomplete: msg.incomplete || msg.metadata?.incomplete || null,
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
  const [conversationLoading, setConversationLoading] = useState(false);

  const abortControllerRef = useRef(null);
  const workspaceRef = useRef(workspace);
  const conversationsRef = useRef(conversations);
  const activeConversationIdRef = useRef(activeConversationId);
  const listSeqRef = useRef(0);
  const convSeqRef = useRef(0);

  conversationsRef.current = conversations;
  activeConversationIdRef.current = activeConversationId;

  // When switching workspaces, immediately abort any pending work and reset
  // conversation selection so stale messages/lists from the prior workspace
  // can never flash or overwrite the newly opened workspace.
  useEffect(() => {
    if (workspaceRef.current === workspace) return;
    workspaceRef.current = workspace;
    listSeqRef.current += 1;
    convSeqRef.current += 1;
    abortControllerRef.current?.abort();
    abortControllerRef.current = null;
    setConversations([]);
    setActiveConversationId(null);
    activeConversationIdRef.current = null;
    setActiveConversation(null);
    setConversationLoading(false);
    setIsGenerating(false);
    setLoadingStage('');
  }, [workspace]);

  const setSelectedId = useCallback((id) => {
    activeConversationIdRef.current = id;
    setActiveConversationId(id);
  }, []);

  const refreshConversations = useCallback(async () => {
    const seq = ++listSeqRef.current;
    const requestedWorkspace = workspace;
    setConversationsLoading(true);
    try {
      const list = await getConversations(requestedWorkspace);
      if (seq !== listSeqRef.current || workspaceRef.current !== requestedWorkspace) return;
      setConversations(list || []);
    } catch {
      if (seq !== listSeqRef.current || workspaceRef.current !== requestedWorkspace) return;
      setConversations([]);
    } finally {
      if (seq === listSeqRef.current && workspaceRef.current === requestedWorkspace) {
        setConversationsLoading(false);
      }
    }
  }, [workspace]);

  const loadConversation = useCallback(async (conversationId, seq) => {
    const conversation = await getConversation(conversationId);
    const normalized = normalizeConversation(conversation);
    if (seq === undefined || (seq === convSeqRef.current && activeConversationIdRef.current === conversationId)) {
      setActiveConversation(normalized);
    }
    return normalized;
  }, []);

  const selectConversation = useCallback(
    async (conversationId) => {
      if (!conversationId) {
        convSeqRef.current += 1;
        setSelectedId(null);
        setActiveConversation(null);
        setConversationLoading(false);
        return;
      }
      const seq = ++convSeqRef.current;
      const summary = conversationsRef.current.find((c) => c.id === conversationId);
      setSelectedId(conversationId);
      // Seed immediately with the selected conversation metadata so the UI
      // never flashes back to the empty welcome screen while fetching messages.
      setActiveConversation((prev) =>
        prev && prev.id === conversationId
          ? prev
          : { ...(summary || {}), id: conversationId, title: summary?.title || 'Conversation', messages: [], files: [] }
      );
      setConversationLoading(true);
      try {
        await loadConversation(conversationId, seq);
      } catch {
        if (seq === convSeqRef.current && activeConversationIdRef.current === conversationId) {
          setActiveConversation((prev) =>
            prev && prev.id === conversationId
              ? prev
              : { id: conversationId, title: summary?.title || 'Conversation', messages: [], files: [] }
          );
        }
      } finally {
        if (seq === convSeqRef.current) {
          setConversationLoading(false);
        }
      }
    },
    [loadConversation, setSelectedId]
  );

  const handleNewChat = useCallback(async () => {
    convSeqRef.current += 1;
    const requestedWorkspace = workspace;
    const conversation = await createConversation(requestedWorkspace);
    if (workspaceRef.current !== requestedWorkspace) return null;
    setConversations((prev) => [conversation, ...prev.filter((c) => c.id !== conversation.id)]);
    setSelectedId(conversation.id);
    setActiveConversation({ ...conversation, messages: [], files: [] });
    setConversationLoading(false);
    return conversation.id;
  }, [workspace, setSelectedId]);

  const handleDelete = useCallback(
    async (conversationId) => {
      try {
        await deleteConversationApi(conversationId);
      } catch {
        // The refresh below shows the backend's real state either way.
      }
      setConversations((prev) => prev.filter((c) => c.id !== conversationId));
      if (activeConversationIdRef.current === conversationId) {
        convSeqRef.current += 1;
        setSelectedId(null);
        setActiveConversation(null);
        setConversationLoading(false);
      }
      // Re-read the backend list so the sidebar reflects what was actually
      // deleted rather than only the optimistic local removal.
      await refreshConversations();
    },
    [refreshConversations, setSelectedId]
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
        if (!convId) return;
      }

      const controller = new AbortController();
      abortControllerRef.current = controller;
      const sendWorkspace = workspace;
      setIsGenerating(true);
      setLoadingStage(LOADING_PHASES.RETRIEVING_SOURCES);

      // Optimistic user bubble for immediate feedback.
      setActiveConversation((prev) =>
        prev && prev.id === convId
          ? { ...prev, messages: [...(prev.messages || []), { id: generateTempId(), role: 'user', content: question, timestamp: new Date().toISOString() }] }
          : { id: convId, title: question.slice(0, 50), messages: [{ id: generateTempId(), role: 'user', content: question, timestamp: new Date().toISOString() }], files: [] }
      );

      try {
        const response = await sendWorkspaceMessage(convId, question, sendWorkspace);
        if (controller.signal.aborted || workspaceRef.current !== sendWorkspace) return;

        // Authoritative persisted state: use the conversation returned by
        // sendWorkspaceMessage when available to avoid an extra round-trip.
        const persisted = response?.conversation || (await getConversation(convId));
        const normalized = normalizeConversation(persisted);
        if (activeConversationIdRef.current === convId && workspaceRef.current === sendWorkspace) {
          setActiveConversation(normalized);
        }
        if (workspaceRef.current === sendWorkspace) {
          setConversations((prev) =>
            prev.map((c) =>
              c.id === convId ? { ...c, title: persisted.title, updated_at: persisted.updated_at || c.updated_at } : c
            )
          );
        }
        return response;
      } catch (error) {
        if (controller.signal.aborted || workspaceRef.current !== sendWorkspace) return;
        // The backend persists the user message and an error assistant reply.
        try {
          const persisted = await getConversation(convId);
          const normalized = normalizeConversation(persisted);
          if (activeConversationIdRef.current === convId && workspaceRef.current === sendWorkspace) {
            setActiveConversation(normalized);
          }
        } catch {
          if (activeConversationIdRef.current === convId && workspaceRef.current === sendWorkspace) {
            setActiveConversation((prev) =>
              prev && prev.id === convId
                ? {
                    ...prev,
                    messages: [
                      ...(prev.messages || []),
                      {
                        id: generateTempId(),
                        role: 'assistant',
                        content: error?.message || 'The AI response service is temporarily unavailable. Please try again shortly.',
                        timestamp: new Date().toISOString(),
                        isError: true,
                        retryable: Boolean(error?.retryable),
                      },
                    ],
                  }
                : prev
            );
          }
        }
        throw error;
      } finally {
        if (abortControllerRef.current === controller) {
          setIsGenerating(false);
          setLoadingStage('');
        }
      }
    },
    [isGenerating, workspace, handleNewChat]
  );

  const handleSendStream = useCallback(
    async (question, conversationId, metadataFilter = null, forceProvider = null) => {
      if (!question.trim() || isGenerating) return;

      let convId = conversationId;
      if (!convId) {
        convId = await handleNewChat();
        if (!convId) return;
      }

      const controller = new AbortController();
      abortControllerRef.current = controller;
      const sendWorkspace = workspace;
      setIsGenerating(true);
      setLoadingStage(LOADING_PHASES.RETRIEVING_SOURCES);

      // Optimistic user bubble for immediate feedback.
      if (activeConversationIdRef.current === convId && workspaceRef.current === sendWorkspace) {
        setActiveConversation((prev) =>
          prev && prev.id === convId
            ? { ...prev, messages: [...(prev.messages || []), { id: generateTempId(), role: 'user', content: question, timestamp: new Date().toISOString() }] }
            : prev
        );
      }

      // Create empty assistant message for streaming
      const assistantMessageId = generateTempId();
      if (activeConversationIdRef.current === convId && workspaceRef.current === sendWorkspace) {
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
      }

      let fullAnswer = '';
      let citations = [];
      let citationDetails = [];
      let evidenceContract = null;
      let agentAction = 'agentic_rag';
      let generationStarted = false;

      const isCurrent = () =>
        !controller.signal.aborted &&
        activeConversationIdRef.current === convId &&
        workspaceRef.current === sendWorkspace;

      try {
        await streamKnowledgeChat(
          question,
          metadataFilter,
          // onChunk
          (chunk, metadata) => {
            if (controller.signal.aborted || workspaceRef.current !== sendWorkspace) return;
            if (metadata) {
              citations = metadata.citations || [];
              citationDetails = metadata.citation_details || [];
              evidenceContract = metadata.evidence_contract || evidenceContract;
              agentAction = metadata.agent_action || 'agentic_rag';
              generationStarted = true;
              if (abortControllerRef.current === controller) {
                setLoadingStage(LOADING_PHASES.GENERATING_ANSWER);
              }
            } else if (chunk) {
              if (!generationStarted) {
                generationStarted = true;
                if (abortControllerRef.current === controller) {
                  setLoadingStage(LOADING_PHASES.GENERATING_ANSWER);
                }
              }
              fullAnswer += chunk;
              if (isCurrent()) {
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
            }
          },
          // onError
          (error) => {
            if (!isCurrent()) return;
            setActiveConversation((prev) =>
              prev && prev.id === convId
                ? {
                    ...prev,
                    messages: prev.messages.map((msg) =>
                      msg.id === assistantMessageId
                        ? {
                            ...msg,
                            content: error?.message || 'The AI response service is temporarily unavailable. Please try again shortly.',
                            isError: true,
                            retryable: Boolean(error?.retryable),
                            providerOffline: Boolean(error?.providerOffline),
                            isStreaming: false,
                          }
                        : msg
                    ),
                  }
                : prev
            );
          },
          // onDone
          (finalData) => {
            if (controller.signal.aborted || workspaceRef.current !== sendWorkspace) return;

            const finalCitations = finalData.citations || citations;
            const finalCitationDetails = finalData.citation_details || citationDetails;
            const finalEvidenceContract = finalData.evidence_contract ?? evidenceContract;
            const finalAgentAction = finalData.agent_action || agentAction;
            const finalAnswer = finalData.answer || fullAnswer;

            if (activeConversationIdRef.current === convId) {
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
            }

            if (finalData.question && convId) {
              setConversations((prev) =>
                prev.map((c) =>
                  c.id === convId ? { ...c, title: finalData.question.substring(0, 50) } : c
                )
              );
            }
          },
          convId,
          controller.signal,
          forceProvider
        );

      } catch (error) {
        if (controller.signal.aborted || workspaceRef.current !== sendWorkspace) return;
        if (activeConversationIdRef.current === convId) {
          setActiveConversation((prev) =>
            prev && prev.id === convId
              ? {
                  ...prev,
                  messages: prev.messages.map((msg) =>
                    msg.id === assistantMessageId
                      ? {
                          ...msg,
                          content: error?.message || 'The AI response service is temporarily unavailable. Please try again shortly.',
                          isError: true,
                          retryable: Boolean(error?.retryable),
                          providerOffline: Boolean(error?.providerOffline),
                          isStreaming: false,
                        }
                      : msg
                  ),
                }
              : prev
          );
        }
        throw error;
      } finally {
        if (abortControllerRef.current === controller) {
          setIsGenerating(false);
          setLoadingStage('');
        }
      }
    },
    [isGenerating, workspace, handleNewChat]
  );

  const handleRegenerate = useCallback(
    async (conversationId) => {
      const conversation = activeConversationIdRef.current === conversationId ? activeConversation : null;
      const messages = conversation?.messages || [];
      const lastUser = [...messages].reverse().find((m) => m.role === 'user');
      if (!lastUser) return;
      // Drop the trailing assistant reply (if the optimistic bubble is absent this is a no-op).
      const trimmed = messages.filter((m, index, arr) => !(m.role === 'assistant' && index === arr.length - 1));
      setActiveConversation((prev) => (prev && prev.id === conversationId ? { ...prev, messages: trimmed } : prev));
      await handleSend(lastUser.content, conversationId);
    },
    [activeConversation, handleSend]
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
    conversationLoading,
    activeConversation,
    activeConversationId,
    setActiveConversationId: setSelectedId,
    refreshConversations,
    selectConversation,
    createConversation: handleNewChat,
    deleteConversation: handleDelete,
    renameConversation: handleRename,
    sendMessage: handleSend,
    sendMessageStream: handleSendStream,
    sendMessageStreamWithProvider: (question, conversationId, metadataFilter, provider) =>
      handleSendStream(question, conversationId, metadataFilter, provider),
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
