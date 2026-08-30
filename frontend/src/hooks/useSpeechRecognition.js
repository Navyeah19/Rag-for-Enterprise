import { useCallback, useEffect, useRef, useState } from 'react';

export const SPEECH_STATUS = {
  IDLE: 'idle',
  REQUESTING: 'requesting',
  LISTENING: 'listening',
  STOPPED: 'stopped',
  ERROR: 'error',
};

const PERMISSION_ERRORS = new Set(['not-allowed', 'service-not-allowed', 'security']);

const getRecognitionConstructor = () => {
  if (typeof window === 'undefined') return null;
  return window.SpeechRecognition || window.webkitSpeechRecognition || null;
};

const PERMISSION_MESSAGE =
  'Microphone permission was denied. You can keep typing instead.';
const GENERIC_ERROR_MESSAGE =
  'Speech recognition is unavailable. You can keep typing instead.';

export const useSpeechRecognition = ({ onResult, onError, options } = {}) => {
  const [status, setStatus] = useState(SPEECH_STATUS.IDLE);
  const [transcript, setTranscript] = useState('');
  const [error, setError] = useState(null);
  const recognitionRef = useRef(null);
  const hasErrorRef = useRef(false);
  const supported = getRecognitionConstructor() != null;

  const releaseRecognition = useCallback(() => {
    const recognition = recognitionRef.current;
    if (recognition) {
      try {
        recognition.abort?.();
      } catch {
        // The engine may already be closed; nothing to clean up.
      }
    }
    recognitionRef.current = null;
  }, []);

  const start = useCallback(() => {
    const RecognitionCtor = getRecognitionConstructor();
    if (!RecognitionCtor) {
      hasErrorRef.current = true;
      const unsupported = {
        code: 'unsupported',
        message: GENERIC_ERROR_MESSAGE,
      };
      setError(unsupported);
      setStatus(SPEECH_STATUS.ERROR);
      if (typeof onError === 'function') onError(unsupported);
      return;
    }

    // A fresh session resets the previous transcript/error state.
    hasErrorRef.current = false;
    setTranscript('');
    setError(null);

    const recognition = new RecognitionCtor();
    const settings = { continuous: false, interimResults: false, ...(options || {}) };
    if (settings.lang) recognition.lang = settings.lang;
    recognition.continuous = settings.continuous;
    recognition.interimResults = settings.interimResults;

    recognition.onstart = () => setStatus(SPEECH_STATUS.LISTENING);

    recognition.onresult = (event) => {
      const parts = [];
      for (let index = 0; index < (event?.results?.length || 0); index += 1) {
        const item = event.results[index];
        if (item && item[0]) parts.push(item[0].transcript);
      }
      const text = parts.join(' ').trim();
      if (!text) return;
      setTranscript(text);
      if (typeof onResult === 'function') onResult(text);
    };

    recognition.onerror = (event) => {
      hasErrorRef.current = true;
      const code = event?.error || 'unknown';
      const failed = {
        code,
        message: PERMISSION_ERRORS.has(code)
          ? PERMISSION_MESSAGE
          : GENERIC_ERROR_MESSAGE,
      };
      setError(failed);
      setStatus(SPEECH_STATUS.ERROR);
      if (typeof onError === 'function') onError(failed);
    };

    recognition.onend = () => {
      // A permission/failure error already surfaced; never downgrade it to
      // a plain "stopped" state when the engine emits a trailing end event.
      if (!hasErrorRef.current) setStatus(SPEECH_STATUS.STOPPED);
    };

    recognitionRef.current = recognition;
    setStatus(SPEECH_STATUS.REQUESTING);
    try {
      recognition.start();
    } catch {
      hasErrorRef.current = true;
      const failed = {
        code: 'start-failed',
        message: GENERIC_ERROR_MESSAGE,
      };
      setError(failed);
      setStatus(SPEECH_STATUS.ERROR);
      if (typeof onError === 'function') onError(failed);
    }
  }, [onResult, onError, options]);

  const stop = useCallback(() => {
    const recognition = recognitionRef.current;
    if (!recognition) return;
    try {
      recognition.stop?.();
    } catch {
      // The engine may already be closed.
    }
    setStatus((current) =>
      current === SPEECH_STATUS.ERROR ? current : SPEECH_STATUS.STOPPED
    );
  }, []);

  const reset = useCallback(() => {
    releaseRecognition();
    hasErrorRef.current = false;
    setTranscript('');
    setError(null);
    setStatus(SPEECH_STATUS.IDLE);
  }, [releaseRecognition]);

  useEffect(() => releaseRecognition, [releaseRecognition]);

  return {
    status,
    transcript,
    error,
    supported,
    start,
    stop,
    reset,
  };
};

export default useSpeechRecognition;
