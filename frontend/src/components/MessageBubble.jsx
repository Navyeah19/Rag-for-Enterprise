import { useState } from 'react';
import { motion } from 'framer-motion';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {
  Copy,
  Check,
  RefreshCw,
  ThumbsUp,
  ThumbsDown,
  User,
  Bot,
  FileText,
  AlertTriangle,
} from 'lucide-react';
import toast from 'react-hot-toast';
import CitationCard from './CitationCard';
import MessageImages from './MessageImages';
import TypingIndicator from './TypingIndicator';
import { detectSourceType } from '../utils/citationUtils';

const formatTime = (iso) => {
  if (!iso) return '';
  return new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
};

const MessageBubble = ({ message, onRegenerate, isLastAssistant, workspace, conversationId, onOpenEvidence, onSwitchProvider }) => {
  const [copied, setCopied] = useState(false);
  const [feedback, setFeedback] = useState(null);
  const isUser = message.role === 'user';

  const handleCopy = async () => {
    try {
      await navigator.clipboard.writeText(message.content);
      setCopied(true);
      toast.success('Copied to clipboard');
      setTimeout(() => setCopied(false), 2000);
    } catch {
      toast.error('Failed to copy');
    }
  };

  if (message.isLoading) {
    return (
      <motion.div
        initial={{ opacity: 0, y: 10 }}
        animate={{ opacity: 1, y: 0 }}
        className="flex gap-3 mb-6"
      >
        <div className="querya-brand-gradient w-8 h-8 rounded-xl flex items-center justify-center flex-shrink-0">
          <Bot className="w-4 h-4 text-white" />
        </div>
        <div className="flex-1 chat-message-loading p-5 max-w-[85%]">
          <TypingIndicator />
        </div>
      </motion.div>
    );
  }

  return (
    <motion.div
      initial={{ opacity: 0, y: 10 }}
      animate={{ opacity: 1, y: 0 }}
      className={`flex gap-3 mb-6 ${isUser ? 'flex-row-reverse' : ''}`}
    >
      <div
        className={`w-8 h-8 rounded-xl flex items-center justify-center flex-shrink-0 ${
          isUser
            ? 'bg-white/10 border border-border'
            : 'querya-brand-gradient'
        }`}
      >
        {isUser ? (
          <User className="w-4 h-4 text-secondary-text" />
        ) : (
          <Bot className="w-4 h-4 text-white" />
        )}
      </div>

      <div className={`flex-1 max-w-[85%] ${isUser ? 'flex flex-col items-end' : ''}`}>
        <div
          className={`p-5 rounded-[22px] ${
            isUser
              ? 'chat-message-user text-white'
              : message.isError
                ? 'chat-message-assistant chat-message-error'
                : 'chat-message-assistant'
          }`}
        >
          {isUser ? (
            <p className="text-[0.9375rem] sm:text-base leading-relaxed whitespace-pre-wrap">{message.content}</p>
          ) : (
            <div className="markdown-body text-[0.9375rem] sm:text-base">
              <ReactMarkdown
                remarkPlugins={[remarkGfm]}
                components={{
                  table: ({ children }) => (
                    <div className="table-wrapper">
                      <table>{children}</table>
                    </div>
                  ),
                }}
              >
                {message.content}
              </ReactMarkdown>
            </div>
          )}
        </div>

        {!isUser && message.isError && message.retryable && isLastAssistant && onRegenerate && (
          <button
            type="button"
            onClick={onRegenerate}
            data-testid="message-retry"
            className="mt-2.5 inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg border border-amber-500/30 bg-amber-500/10 text-amber-200 hover:bg-amber-500/20 transition-all text-sm font-medium"
          >
            <RefreshCw className="w-4 h-4" />
            Try again
          </button>
        )}

        {!isUser && message.isError && message.providerOffline && isLastAssistant && onSwitchProvider && (
          <div className="mt-2.5 flex items-center gap-2.5 flex-wrap">
            <span className="text-sm text-amber-300/70">Nemotron is offline. Try with:</span>
            <button
              type="button"
              onClick={() => onSwitchProvider('groq')}
              data-testid="switch-groq"
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg border border-primary/30 bg-primary/10 text-primary hover:bg-primary/20 transition-all text-sm font-medium"
            >
              ⚡ Switch to Groq
            </button>
            <button
              type="button"
              onClick={() => onSwitchProvider('gemini')}
              data-testid="switch-gemini"
              className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-lg border border-purple-500/30 bg-purple-500/10 text-purple-200 hover:bg-purple-500/20 transition-all text-sm font-medium"
            >
              ✨ Switch to Gemini
            </button>
          </div>
        )}

        {!isUser && message.incomplete?.is_incomplete && (
          <div
            data-testid="message-incomplete"
            className="mt-2.5 flex items-start gap-2.5 px-4 py-3.5 rounded-2xl border border-amber-500/25 bg-amber-500/10"
          >
            <AlertTriangle className="w-4 h-4 text-amber-400 flex-shrink-0 mt-0.5" />
            <p className="text-sm leading-relaxed text-amber-200">
              {message.incomplete.notice || 'This answer is incomplete.'}
            </p>
          </div>
        )}

        {!isUser && (
          <MessageImages
            images={message.images || []}
            intent={message.imageIntent}
            query={message.query || message.question || ''}
            onOpenEvidence={onOpenEvidence}
          />
        )}

        {!isUser && message.citations?.length > 0 && (
          <div className="mt-3.5 space-y-2.5 w-full">
            <div className="flex items-center justify-between gap-2">
              <p className="micro-label">Sources</p>
              {message.citations.some((c) => detectSourceType(c) === 'pdf') && (
                <button
                  type="button"
                  onClick={() => {
                    const firstPdfIndex = message.citations.findIndex((c) => detectSourceType(c) === 'pdf');
                    const idx = firstPdfIndex >= 0 ? firstPdfIndex : 0;
                    onOpenEvidence?.(
                      message.citations[idx],
                      idx,
                      message.citations,
                      message.evidenceContract,
                      message.query || message.question || ''
                    );
                  }}
                  className="flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-pink-500/10 border border-pink-500/25 text-[#F4A7BB] hover:bg-pink-500/20 hover:text-white transition-all text-[0.8125rem] font-medium"
                  title="Open all cited PDF pages with pale-pink evidence highlights"
                >
                  <FileText className="w-3.5 h-3.5 text-pink-300" />
                  <span>Combined PDF Evidence</span>
                </button>
              )}
            </div>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5">
              {message.citations.map((citation, i) => (
                <CitationCard
                  key={i}
                  citation={citation}
                  index={i}
                  onOpen={(citation, index, allCitations) =>
                    onOpenEvidence?.(
                      citation,
                      index,
                      allCitations,
                      message.evidenceContract,
                      message.query || message.question || ''
                    )
                  }
                  allCitations={message.citations}
                />
              ))}
            </div>
          </div>
        )}

        <div className={`flex items-center gap-1 mt-2 ${isUser ? 'flex-row-reverse' : ''}`}>
          <span className="text-[0.8125rem] text-muted mr-2">{formatTime(message.timestamp)}</span>

          {!isUser && (
            <>
              <button
                onClick={handleCopy}
                className="p-1.5 rounded-lg text-muted hover:text-white hover:bg-white/5 transition-all"
                title="Copy"
              >
                {copied ? <Check className="w-3.5 h-3.5 text-success" /> : <Copy className="w-3.5 h-3.5" />}
              </button>

              {isLastAssistant && onRegenerate && (
                <button
                  onClick={onRegenerate}
                  className="p-1.5 rounded-lg text-muted hover:text-white hover:bg-white/5 transition-all"
                  title="Regenerate"
                >
                  <RefreshCw className="w-3.5 h-3.5" />
                </button>
              )}

              <button
                onClick={() => setFeedback('up')}
                className={`p-1.5 rounded-lg transition-all ${
                  feedback === 'up' ? 'text-success bg-success/10' : 'text-muted hover:text-white hover:bg-white/5'
                }`}
                title="Good response"
              >
                <ThumbsUp className="w-3.5 h-3.5" />
              </button>

              <button
                onClick={() => setFeedback('down')}
                className={`p-1.5 rounded-lg transition-all ${
                  feedback === 'down' ? 'text-error bg-error/10' : 'text-muted hover:text-white hover:bg-white/5'
                }`}
                title="Bad response"
              >
                <ThumbsDown className="w-3.5 h-3.5" />
              </button>
            </>
          )}
        </div>
      </div>
    </motion.div>
  );
};

export default MessageBubble;
