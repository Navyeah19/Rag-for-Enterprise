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

const EnterpriseWelcomeArtwork = () => (
  <svg
    aria-hidden="true"
    viewBox="0 0 1400 800"
    preserveAspectRatio="none"
    className="welcome-moon-arc absolute inset-0 h-full w-full"
  >
    <defs>
      <radialGradient id="welcome-sky-atmosphere" cx="50%" cy="35%" r="70%">
        <stop stopColor="#10222e" stopOpacity="0.20" />
        <stop offset="100%" stopColor="#0b0d10" stopOpacity="0" />
      </radialGradient>
      <linearGradient id="welcome-horizon" x1="0" x2="1">
        <stop stopColor="#5b8296" stopOpacity="0.12" />
        <stop offset="42%" stopColor="#9fc6d8" stopOpacity="0.58" />
        <stop offset="49%" stopColor="#59c2e4" stopOpacity="0.98" />
        <stop offset="51%" stopColor="#dff6fd" stopOpacity="1" />
        <stop offset="58%" stopColor="#9fc6d8" stopOpacity="0.58" />
        <stop offset="100%" stopColor="#5b8296" stopOpacity="0.12" />
      </linearGradient>
      <linearGradient id="welcome-sun-beam" x1="0" x2="0" y1="0" y2="1">
        <stop stopColor="#3fb2d8" stopOpacity="0" />
        <stop offset="75%" stopColor="#3fb2d8" stopOpacity="0.03" />
        <stop offset="100%" stopColor="#cdeef9" stopOpacity="0.88" />
      </linearGradient>
      <linearGradient id="welcome-planet-surface" x1="0" x2="0" y1="0" y2="1">
        <stop stopColor="#0e2231" stopOpacity="0.82" />
        <stop offset="45%" stopColor="#0a1622" stopOpacity="0.78" />
        <stop offset="100%" stopColor="#0a0d12" stopOpacity="0.10" />
      </linearGradient>
      <radialGradient id="welcome-sun-glow">
        <stop stopColor="#eaf9ff" stopOpacity="0.98" />
        <stop offset="14%" stopColor="#7fd4ec" stopOpacity="0.88" />
        <stop offset="50%" stopColor="#2b9cc4" stopOpacity="0.26" />
        <stop offset="100%" stopColor="#12566f" stopOpacity="0" />
      </radialGradient>
      <filter id="welcome-horizon-blur" x="-10%" y="-150%" width="120%" height="400%">
        <feGaussianBlur stdDeviation="12" />
      </filter>
      <filter id="welcome-sun-blur" x="-250%" y="-250%" width="600%" height="600%">
        <feGaussianBlur stdDeviation="23" />
      </filter>
    </defs>

    <ellipse cx="700" cy="280" rx="800" ry="430" fill="url(#welcome-sky-atmosphere)" />
    <path d="M0 350 Q700 150 1400 350 L1400 800 L0 800 Z" fill="url(#welcome-planet-surface)" />
    <path d="M0 350 Q700 150 1400 350" fill="none" stroke="#7fb4cc" strokeOpacity="0.40" strokeWidth="18" filter="url(#welcome-horizon-blur)" />
    <path d="M0 350 Q700 150 1400 350" fill="none" stroke="url(#welcome-horizon)" strokeWidth="2" />
    <path d="M700 0 L700 250" stroke="url(#welcome-sun-beam)" strokeWidth="2" />
    <path d="M700 12 L700 250" stroke="#3fb2d8" strokeOpacity="0.10" strokeWidth="15" filter="url(#welcome-sun-blur)" />
    <ellipse cx="700" cy="250" rx="88" ry="20" fill="#46b7dc" fillOpacity="0.55" filter="url(#welcome-horizon-blur)" />
    <ellipse cx="700" cy="250" rx="43" ry="21" fill="url(#welcome-sun-glow)" />
    <path d="M660 250 Q700 239 740 250 Q700 258 660 250Z" fill="#e6f8fe" fillOpacity="0.96" />
    <path d="M700 236 L700 266" stroke="#f2fcff" strokeOpacity="0.90" strokeWidth="1.2" />
    <g fill="#c6d5e5" opacity="0.38">
      <circle cx="115" cy="125" r="1" /><circle cx="248" cy="206" r="0.8" />
      <circle cx="364" cy="95" r="1" /><circle cx="498" cy="178" r="0.8" />
      <circle cx="902" cy="120" r="0.9" /><circle cx="1036" cy="204" r="1" />
      <circle cx="1168" cy="102" r="0.8" /><circle cx="1304" cy="176" r="1" />
    </g>
    <g fill="none" stroke="#537598" strokeOpacity="0.08" strokeWidth="1">
      <path d="M0 382 Q700 196 1400 382" />
      <path d="M0 430 Q700 258 1400 430" />
      <path d="M0 488 Q700 338 1400 488" />
    </g>
  </svg>
);
const ChatWindow = ({
  workspace,
  conversation,
  onSend,
  onRegenerate,
  onStop,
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

  const emptyTitle = isEnterprise ? 'Enterprise Knowledge Base' : 'Upload & Ask';
  const emptySubtitle = isEnterprise
    ? 'AI-powered space to search, understand, and act on enterprise knowledge.'
    : hasUploads
    ? 'Your files are ready. Ask anything about them.'
    : 'Upload files using the panel or paperclip, then start asking questions.';

  return (
    <div className="relative isolate flex flex-col h-full flex-1 min-w-0">
      {isEnterprise && <EnterpriseWelcomeArtwork />}
      <div className={`querya-chat-scroll relative z-10 flex-1 overflow-y-auto px-6 py-6 ${isEnterprise ? 'is-welcome-scene' : ''}`}>
        <AnimatePresence mode="wait">
          {!hasMessages ? (
            <motion.div
              key="empty"
              initial={{ opacity: 0 }}
              animate={{ opacity: 1 }}
              exit={{ opacity: 0 }}
              className={`flex flex-col items-center justify-center h-full gap-8 pb-8 ${isEnterprise ? 'relative z-10 querya-welcome-content' : ''}`}
            >
              {!isEnterprise && (
                <motion.div
                  animate={{ y: [0, -12, 0] }}
                  transition={{ duration: 6, repeat: Infinity, ease: 'easeInOut' }}
                >
                  <LoadingAnimation size="lg" />
                </motion.div>
              )}

              <div className={`text-center w-full px-4 mx-auto ${isEnterprise ? 'max-w-6xl' : 'max-w-5xl'}`}>
                {isEnterprise ? (
                  <h2 className="font-serif italic font-normal text-[clamp(26px,2.05vw,38px)] text-white/90 tracking-tight leading-tight lg:whitespace-nowrap">
                    <span className="text-white/90">AI-powered space to </span>
                    <span className="text-cyan-400 font-normal">
                      search, understand,
                    </span>
                    <span className="text-white/90"> and act on enterprise knowledge.</span>
                  </h2>
                ) : (
                  <>
                    <h2 className="text-3xl font-bold text-white tracking-tight">{emptyTitle}</h2>
                    <p className="text-sm text-secondary-text leading-relaxed font-normal mt-3">
                      {emptySubtitle}
                    </p>
                  </>
                )}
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
                  <div className="querya-brand-gradient w-8 h-8 rounded-xl flex items-center justify-center flex-shrink-0 opacity-60">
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
        onStop={onStop}
        isGenerating={isGenerating}
        onAttach={onAttach}
        showAttach={showAttach ?? !isEnterprise}
        isWelcome={!hasMessages && isEnterprise}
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
