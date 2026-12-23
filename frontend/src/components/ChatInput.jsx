import { useState, useRef, useEffect, useCallback } from 'react';
import { motion } from 'framer-motion';
import { Send, Paperclip, Mic, Square } from 'lucide-react';
import useSpeechRecognition, { SPEECH_STATUS } from '../hooks/useSpeechRecognition';
import { correctQuery } from '../utils/spellCorrection';

const ChatInput = ({
  onSend,
  onStop,
  isGenerating,
  disabled,
  onAttach,
  showAttach = false,
  isWelcome = false,
  placeholder = 'Ask anything...',
}) => {
  const [message, setMessage] = useState('');
  const textareaRef = useRef(null);
  const [showSendAnimation, setShowSendAnimation] = useState(false);
  const animationTimeoutRef = useRef(null);
  // Tracks how much of the current session's transcript has already been
  // inserted, so overlapping cumulative results never duplicate text.
  const insertedCumulativeRef = useRef('');

  // Insert recognized speech into the chat input. The transcript is corrected
  // first so the corrected text is visible and editable before sending. The
  // corrected text stays fully editable so the user can adjust it.
  const handleTranscript = useCallback((text) => {
    const trimmed = (text || '').trim();
    if (!trimmed) return;
    const corrected = correctQuery(trimmed);
    const previous = insertedCumulativeRef.current;
    const delta = corrected.startsWith(previous)
      ? corrected.slice(previous.length).trim()
      : corrected;
    if (!delta) return;
    insertedCumulativeRef.current = corrected;
    setMessage((current) => (current ? `${current} ${delta}` : delta));
  }, []);

  const {
    status: speechStatus,
    error: speechError,
    supported: speechSupported,
    start: startSpeech,
    stop: stopSpeech,
  } = useSpeechRecognition({ onResult: handleTranscript });

  const isListening = speechStatus === SPEECH_STATUS.LISTENING;
  const isRequesting = speechStatus === SPEECH_STATUS.REQUESTING;
  const isRecording = isListening || isRequesting;
  const isError = speechStatus === SPEECH_STATUS.ERROR;
  const isStopped = speechStatus === SPEECH_STATUS.STOPPED;

  useEffect(() => {
    if (textareaRef.current) {
      textareaRef.current.style.height = 'auto';
      textareaRef.current.style.height = `${Math.min(textareaRef.current.scrollHeight, 160)}px`;
    }
  }, [message]);

  // If generation starts (or the input is disabled) while recording, stop
  // listening so the mic never keeps a session alive behind the pipeline.
  useEffect(() => {
    if ((isGenerating || disabled) && isRecording) {
      stopSpeech();
    }
  }, [isGenerating, disabled, isRecording, stopSpeech]);

  const handleSubmit = () => {
    const trimmed = message.trim();
    if (!trimmed || isGenerating || disabled) return;
    
    // Trigger send animation
    setShowSendAnimation(true);
    if (animationTimeoutRef.current) {
      clearTimeout(animationTimeoutRef.current);
    }
    animationTimeoutRef.current = setTimeout(() => {
      setShowSendAnimation(false);
    }, 1400);
    
    onSend(trimmed);
    setMessage('');
    insertedCumulativeRef.current = '';
    if (textareaRef.current) {
      textareaRef.current.style.height = 'auto';
    }
  };

  const handleKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      handleSubmit();
    }
  };

  const handleMicClick = () => {
    if (isGenerating || disabled) return;
    if (isRecording) {
      stopSpeech();
    } else {
      insertedCumulativeRef.current = '';
      startSpeech();
    }
  };

  const micLabel = isRecording
    ? 'Stop recording'
    : isError
    ? 'Microphone unavailable — click to retry'
    : isStopped
    ? 'Recording stopped — click to speak again'
    : 'Use microphone input';

  const micHint = isListening
    ? 'Listening… speak now'
    : isRequesting
    ? 'Requesting microphone…'
    : isStopped
    ? 'Recording stopped'
    : isError
    ? 'Microphone unavailable — type instead'
    : null;

  return (
    <div className={`querya-chat-dock ${isWelcome ? 'querya-chat-dock-welcome' : ''}`}>
      <div className={`flex items-end gap-2 glass-input rounded-card p-2 focus-within:border-primary/40 transition-colors ${
        showSendAnimation ? 'send-pulse' : ''
      } ${isGenerating ? 'generating-glow' : ''}`}>
        {showAttach && (
          <motion.button
            whileHover={{ scale: 1.05 }}
            whileTap={{ scale: 0.95 }}
            onClick={onAttach}
            disabled={isGenerating}
            className="p-2.5 rounded-xl text-muted hover:text-secondary-text hover:bg-white/5 transition-all flex-shrink-0 disabled:opacity-40"
            title="Attach files (up to 25)"
            type="button"
          >
            <Paperclip className="w-4 h-4" />
          </motion.button>
        )}

        <textarea
          ref={textareaRef}
          value={message}
          onChange={(e) => setMessage(e.target.value)}
          onKeyDown={handleKeyDown}
          placeholder={placeholder}
          rows={1}
          disabled={isGenerating || disabled}
          className="flex-1 bg-transparent text-[0.9375rem] sm:text-base text-white placeholder:text-muted resize-none outline-none py-2.5 max-h-40 leading-relaxed"
        />

        {speechSupported && (
          <motion.button
            whileHover={{ scale: 1.05 }}
            whileTap={{ scale: 0.95 }}
            onClick={handleMicClick}
            disabled={isGenerating || disabled}
            data-status={speechStatus}
            aria-label={micLabel}
            title={isError ? speechError?.message || micLabel : micLabel}
            type="button"
            className={`p-2.5 rounded-xl transition-all flex-shrink-0 disabled:opacity-40 ${
              isListening
                ? 'text-glow bg-primary/20 animate-pulseGlow'
                : isRequesting
                ? 'text-secondary-text bg-white/10 animate-pulse'
                : isError
                ? 'text-error hover:bg-error/10'
                : isStopped
                ? 'text-success hover:bg-white/5'
                : 'text-muted hover:text-secondary-text hover:bg-white/5'
            }`}
          >
            {isListening || isRequesting ? (
              <Square className="w-4 h-4" />
            ) : (
              <Mic className="w-4 h-4" />
            )}
          </motion.button>
        )}

        <motion.button
          whileHover={{ scale: 1.05 }}
          whileTap={{ scale: 0.95 }}
          onClick={isGenerating ? onStop : handleSubmit}
          disabled={isGenerating ? false : !message.trim() || disabled}
          className={`p-2.5 rounded-xl flex-shrink-0 transition-all ${
            isGenerating
              ? 'bg-red-500/20 border border-red-500/40 hover:bg-red-500/30'
              : 'gradient-btn disabled:opacity-40'
          }`}
          title={isGenerating ? 'Stop generation' : 'Send message'}
          type="button"
        >
          {isGenerating ? (
            <Square className="w-4 h-4 text-white" />
          ) : (
            <Send className="w-4 h-4 text-white" />
          )}
        </motion.button>
      </div>
      <p className="text-[0.8125rem] text-muted text-center mt-2">
        Enter to send · Shift+Enter for new line
        {showAttach && ' · Paperclip to upload PDFs'}
        {micHint && ` · ${micHint}`}
      </p>
    </div>
  );
};

export default ChatInput;
