import { describe, it, expect, beforeEach, afterEach, vi } from 'vitest';
import { renderHook, act } from '@testing-library/react';
import useSpeechRecognition, { SPEECH_STATUS } from '../useSpeechRecognition';
import {
  installFakeSpeechRecognition,
  clearSpeechInstances,
  getSpeechInstances,
} from '../../test/speechMock';

describe('useSpeechRecognition', () => {
  beforeEach(() => {
    installFakeSpeechRecognition();
  });

  afterEach(() => {
    clearSpeechInstances();
  });

  it('starts idle with no transcript and no error', () => {
    const { result } = renderHook(() => useSpeechRecognition());
    expect(result.current.status).toBe(SPEECH_STATUS.IDLE);
    expect(result.current.transcript).toBe('');
    expect(result.current.error).toBeNull();
    expect(result.current.supported).toBe(true);
  });

  it('moves to listening after start', () => {
    const { result } = renderHook(() => useSpeechRecognition());
    act(() => result.current.start());
    expect(result.current.status).toBe(SPEECH_STATUS.LISTENING);
    expect(getSpeechInstances()[0].started).toBe(true);
  });

  it('moves to stopped after stop', () => {
    const { result } = renderHook(() => useSpeechRecognition());
    act(() => result.current.start());
    act(() => result.current.stop());
    expect(result.current.status).toBe(SPEECH_STATUS.STOPPED);
    expect(getSpeechInstances()[0].stopped).toBe(true);
  });

  it('captures the transcript and reports it through onResult', () => {
    const onResult = vi.fn();
    const { result } = renderHook(() => useSpeechRecognition({ onResult }));
    act(() => result.current.start());
    act(() => {
      getSpeechInstances()[0].dispatch('result', {
        results: [[{ transcript: 'hello world' }]],
      });
    });
    expect(result.current.transcript).toBe('hello world');
    expect(onResult).toHaveBeenCalledWith('hello world');
  });

  it('reports permission denial and keeps the error state across end', () => {
    const onError = vi.fn();
    const { result } = renderHook(() => useSpeechRecognition({ onError }));
    act(() => result.current.start());
    act(() => {
      getSpeechInstances()[0].dispatch('error', { error: 'not-allowed' });
    });
    expect(result.current.status).toBe(SPEECH_STATUS.ERROR);
    expect(result.current.error.code).toBe('not-allowed');
    expect(result.current.error.message).toMatch(/permission/i);
    expect(onError).toHaveBeenCalledWith(result.current.error);

    act(() => {
      getSpeechInstances()[0].dispatch('end');
    });
    expect(result.current.status).toBe(SPEECH_STATUS.ERROR);
  });

  it('reports a generic failure for other recognition errors', () => {
    const { result } = renderHook(() => useSpeechRecognition());
    act(() => result.current.start());
    act(() => {
      getSpeechInstances()[0].dispatch('error', { error: 'no-speech' });
    });
    expect(result.current.status).toBe(SPEECH_STATUS.ERROR);
    expect(result.current.error.code).toBe('no-speech');
    expect(result.current.error.message).toMatch(/typing instead/i);
  });

  it('does not throw when the browser has no SpeechRecognition', () => {
    clearSpeechInstances();
    const { result } = renderHook(() => useSpeechRecognition());
    expect(result.current.supported).toBe(false);
    act(() => result.current.start());
    expect(result.current.status).toBe(SPEECH_STATUS.ERROR);
    expect(result.current.error.code).toBe('unsupported');
  });

  it('stops the session when the hook unmounts', () => {
    const { result, unmount } = renderHook(() => useSpeechRecognition());
    act(() => result.current.start());
    expect(getSpeechInstances()[0].aborted).toBe(false);
    unmount();
    expect(getSpeechInstances()[0].aborted).toBe(true);
  });
});
