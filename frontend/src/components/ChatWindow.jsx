import { useEffect, useRef, useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import MessageBubble from './MessageBubble';
import ChatInput from './ChatInput';
import SuggestedQuestions from './SuggestedQuestions';
import LoadingAnimation from './LoadingAnimation';
import TypingIndicator from './TypingIndicator';
import EvidenceViewer from './EvidenceViewer';
import { MODES } from '../context/AppContext';
import { getDocumentUrl, normalizeHighlights } from '../utils/citationUtils';

const enterpriseSuggestions = [
  'What is our company leave policy?',
  'Summarize the employee handbook',
  'What are the security guidelines?',
  'List key project milestones',
];

const uploadSuggestions = [
  'Summarize this document',
  'What are the key points?',
  'Explain the main findings',
  'Who are the stakeholders mentioned?',
];

const ChatWindow = ({
  workspace,
  conversation,
  onSend,
  onRegenerate,
  isGenerating,
  loadingStage,
  hasUploads,
  onAttach,
  showAttach,
}) => {
  const messagesEndRef = useRef(null);
  const [evidence, setEvidence] = useState(null);
  const hasMessages = conversation?.messages?.length > 0;

  useEffect(() => {
    messagesEndRef.current?.scrollIntoView({ behavior: 'smooth' });
  }, [conversation?.messages, isGenerating, loadingStage]);

  const lastAssistantIndex = conversation?.messages
    ? [...conversation.messages].reverse().findIndex((m) => m.role === 'assistant')
    : -1;

  const actualLastAssistantIndex =
    lastAssistantIndex >= 0 ? conversation.messages.length - 1 - lastAssistantIndex : -1;

  const isEnterprise = workspace !== MODES.UPLOAD;
  const suggestions = isEnterprise ? enterpriseSuggestions : uploadSuggestions;

  const handleCitationOpen = (citation, index = 0, allCitations = []) => {
    setEvidence({
      citation,
      citations: allCitations && allCitations.length > 0 ? allCitations : [citation],
      currentIndex: index,
      file: getDocumentUrl(citation, workspace, conversation?.id),
      page: citation?.pageNumber || citation?.page || 1,
      highlights: normalizeHighlights(citation),
      mode: workspace,
      conversationId: conversation?.id,
    });
  };

  const emptyTitle = isEnterprise ? 'Enterprise Knowledge Base' : 'Upload & Ask';
  const emptySubtitle = isEnterprise
    ? 'Ask questions about enterprise documents indexed in the workspace.'
    : hasUploads
    ? 'Your files are ready. Ask anything about them.'
    : 'Upload files using the panel or paperclip, then start asking questions.';

  return (
    <div className="flex flex-col h-full flex-1 min-w-0">
      <div className="flex-1 overflow-y-auto px-6 py-6">
        <AnimatePresence mode="wait">
          {!hasMessages ? (
            <motion.div
              key="empty"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              className="flex flex-col items-center justify-center h-full gap-8 pb-8"
            >
              <motion.div
                animate={{ y: [0, -12, 0] }}
                transition={{ duration: 6, repeat: Infinity, ease: 'easeInOut' }}
              >
                <LoadingAnimation size="lg" />
              </motion.div>

              <div className="text-center space-y-2">
                <h2 className="text-2xl font-semibold text-white">{emptyTitle}</h2>
                <p className="text-sm text-muted max-w-md">{emptySubtitle}</p>
              </div>

              <SuggestedQuestions questions={suggestions} onSelect={onSend} />
            </motion.div>
          ) : (
            <motion.div
              key="messages"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              className="max-w-3xl mx-auto w-full"
            >
              {conversation.messages.map((msg, i) => (
                <MessageBubble
                  key={msg.id || i}
                  message={msg}
                  onRegenerate={onRegenerate}
                  isLastAssistant={i === actualLastAssistantIndex && !msg.isLoading}
                  workspace={workspace}
                  conversationId={conversation.id}
                  onOpenEvidence={handleCitationOpen}
                />
              ))}

              {isGenerating && loadingStage && (
                <div className="flex gap-3 mb-4">
                  <div className="w-8 h-8 rounded-xl bg-gradient-to-br from-primary to-secondary flex items-center justify-center flex-shrink-0 opacity-60">
                    <div className="w-3 h-3 rounded-full bg-white/80" />
                  </div>
                  <div className="glass-card px-4 py-2">
                    <TypingIndicator stage={loadingStage} />
                  </div>
                </div>
              )}

              <div ref={messagesEndRef} />
            </motion.div>
          )}
        </AnimatePresence>
      </div>

      <ChatInput
        onSend={onSend}
        isGenerating={isGenerating}
        onAttach={onAttach}
        showAttach={showAttach ?? !isEnterprise}
        placeholder={
          isEnterprise
            ? 'Ask about enterprise documents...'
            : 'Ask about your uploaded documents...'
        }
      />

      {evidence && (
        <EvidenceViewer
          citation={evidence.citation}
          citations={evidence.citations}
          currentIndex={evidence.currentIndex}
          file={evidence.file}
          page={evidence.page}
          highlights={evidence.highlights}
          mode={evidence.mode}
          conversationId={evidence.conversationId}
          onClose={() => setEvidence(null)}
        />
      )}
    </div>
  );
};

export default ChatWindow;
