import { useEffect, useRef, useState } from 'react';
import MessageBubble from './MessageBubble';
import ChatInput from './ChatInput';
import SuggestedQuestions from './SuggestedQuestions';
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
  conversationLoading = false,
  onSend,
  onRegenerate,
  onStop,
  isGenerating,
  loadingStage,
  hasUploads,
  onAttach,
  showAttach,
  onSwitchProvider,
}) => {
  const messagesEndRef = useRef(null);
  const [evidence, setEvidence] = useState(null);
  const hasMessages = conversation?.messages?.length > 0;

  useEffect(() => {
    if (hasMessages || isGenerating) {
      messagesEndRef.current?.scrollIntoView({ behavior: 'smooth', block: 'end' });
    }
  }, [hasMessages, conversation?.messages?.length, isGenerating, loadingStage]);

  const lastAssistantIndex = conversation?.messages
    ? [...conversation.messages].reverse().findIndex((m) => m.role === 'assistant')
    : -1;

  const actualLastAssistantIndex =
    lastAssistantIndex >= 0 ? conversation.messages.length - 1 - lastAssistantIndex : -1;

  const isEnterprise = workspace !== MODES.UPLOAD;
  const suggestions = isEnterprise ? enterpriseSuggestions : uploadSuggestions;

  const handleCitationOpen = (citation, index = 0, allCitations = [], evidenceContract = null, question = '') => {
    setEvidence({
      citation,
      citations: allCitations && allCitations.length > 0 ? allCitations : [citation],
      currentIndex: index,
      file: getDocumentUrl(citation, workspace, conversation?.id),
      page: citation?.pageNumber || citation?.page || 1,
      highlights: normalizeHighlights(citation),
      mode: workspace,
      conversationId: conversation?.id,
      evidenceContract,
      question: question || evidenceContract?.question || '',
    });
  };

  const emptySubtitle = hasUploads
    ? 'Your files are ready. Ask anything about them.'
    : 'Upload files using the panel or paperclip, then start asking questions.';

  const welcomeHero = isEnterprise ? (
    <>
      <span className="text-white/90">AI-powered space to </span>
      <span className="text-glow font-medium">search, understand,</span>
      <span className="text-white/90"> and act on enterprise knowledge.</span>
    </>
  ) : (
    <>
      <span className="text-white/90">Drop in your files, then </span>
      <span className="text-glow font-medium">ask anything,</span>
      <span className="text-white/90"> answered with page-level evidence.</span>
    </>
  );

  return (
    <div className="relative isolate flex flex-col h-full flex-1 min-w-0 min-h-0">
      <div className="querya-chat-scroll relative z-10 flex-1 min-h-0 overflow-y-auto px-6 py-6 is-welcome-scene">
        {conversationLoading && !hasMessages ? (
          <div className="max-w-4xl mx-auto w-full space-y-5 pt-4" aria-live="polite" aria-busy="true">
            <div className="flex gap-3 justify-end">
              <div className="h-14 w-2/5 rounded-[22px] shimmer" />
            </div>
            <div className="flex gap-3">
              <div className="w-8 h-8 rounded-xl shimmer flex-shrink-0" />
              <div className="h-28 w-3/4 rounded-[22px] shimmer" />
            </div>
            <div className="flex gap-3 justify-end">
              <div className="h-12 w-1/3 rounded-[22px] shimmer" />
            </div>
          </div>
        ) : !hasMessages ? (
          <div className="relative z-10 querya-welcome-content flex flex-col items-center justify-center min-h-full gap-8 pb-8">
            <div className="text-center w-full px-4 mx-auto max-w-5xl">
              <h2 className="font-sans font-medium text-[clamp(24px,2.2vw,36px)] text-white/90 tracking-tight leading-tight">
                {welcomeHero}
              </h2>
              {!isEnterprise && (
                <p className="text-[0.9375rem] sm:text-base text-secondary-text leading-relaxed font-normal mt-3">
                  {emptySubtitle}
                </p>
              )}
              {isEnterprise && (
                <p className="text-[0.9375rem] sm:text-base text-secondary-text leading-relaxed font-normal mt-3 max-w-2xl mx-auto">
                  Ask questions across policies, handbooks, reports, and indexed enterprise records with cited evidence.
                </p>
              )}
            </div>

            <SuggestedQuestions questions={suggestions} onSelect={onSend} />
          </div>
        ) : (
          <div className="max-w-4xl mx-auto w-full">
            {conversation.messages.map((msg, i) => (
              <MessageBubble
                key={msg.id || i}
                message={msg}
                onRegenerate={onRegenerate}
                isLastAssistant={i === actualLastAssistantIndex && !msg.isLoading}
                workspace={workspace}
                conversationId={conversation.id}
                onOpenEvidence={handleCitationOpen}
                onSwitchProvider={onSwitchProvider}
              />
            ))}

            {isGenerating && loadingStage && (
              <div className="flex gap-3 mb-4">
                <div className="querya-brand-gradient w-8 h-8 rounded-xl flex items-center justify-center flex-shrink-0 opacity-60">
                  <div className="w-3 h-3 rounded-full bg-white/80" />
                </div>
                <div className="glass-card px-4 py-2">
                  <TypingIndicator stage={loadingStage} />
                </div>
              </div>
            )}

            <div ref={messagesEndRef} />
          </div>
        )}
      </div>

      <ChatInput
        onSend={onSend}
        onStop={onStop}
        isGenerating={isGenerating}
        onAttach={onAttach}
        showAttach={showAttach ?? !isEnterprise}
        isWelcome={!hasMessages}
        placeholder={
          isEnterprise
            ? 'Ask about enterprise documents...'
            : 'Ask about your uploaded documents...'
        }
      />

      {evidence && (
        <EvidenceViewer
          key={`${evidence.conversationId || 'session'}:${evidence.citation?.documentName || ''}:${evidence.currentIndex}:${evidence.evidenceContract?.question || ''}`}
          citation={evidence.citation}
          citations={evidence.citations}
          currentIndex={evidence.currentIndex}
          file={evidence.file}
          page={evidence.page}
          highlights={evidence.highlights}
          mode={evidence.mode}
          conversationId={evidence.conversationId}
          evidenceContract={evidence.evidenceContract}
          question={evidence.question}
          onClose={() => setEvidence(null)}
        />
      )}
    </div>
  );
};

export default ChatWindow;
