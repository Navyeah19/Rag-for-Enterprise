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
} from 'lucide-react';
import toast from 'react-hot-toast';
import CitationCard from './CitationCard';
import TypingIndicator from './TypingIndicator';

const formatTime = (iso) => {
  if (!iso) return '';
  return new Date(iso).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
};

const MessageBubble = ({ message, onRegenerate, isLastAssistant, workspace, conversationId, onOpenEvidence }) => {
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
        <div className="w-8 h-8 rounded-xl bg-gradient-to-br from-primary to-secondary flex items-center justify-center flex-shrink-0">
          <Bot className="w-4 h-4 text-white" />
        </div>
        <div className="flex-1 glass-card p-4 max-w-[85%]">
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
            : 'bg-gradient-to-br from-primary to-secondary'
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
          className={`p-4 rounded-card ${
            isUser
              ? 'bg-primary/20 border border-primary/30 text-white'
              : message.isError
              ? 'glass-card border border-error/30'
              : 'glass-card'
          }`}
        >
          {isUser ? (
            <p className="text-sm leading-relaxed whitespace-pre-wrap">{message.content}</p>
          ) : (
            <div className="markdown-body text-sm">
              <ReactMarkdown remarkPlugins={[remarkGfm]}>{message.content}</ReactMarkdown>
            </div>
          )}
        </div>

        {!isUser && message.citations?.length > 0 && (
          <div className="mt-3 space-y-2 w-full">
            <p className="text-[10px] uppercase tracking-widest text-muted">Sources</p>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              {message.citations.map((citation, i) => (
                <CitationCard
                  key={i}
                  citation={citation}
                  index={i}
                  onOpen={onOpenEvidence}
                  allCitations={message.citations}
                />
              ))}
            </div>
          </div>
        )}

        <div className={`flex items-center gap-1 mt-2 ${isUser ? 'flex-row-reverse' : ''}`}>
          <span className="text-[10px] text-muted mr-2">{formatTime(message.timestamp)}</span>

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
