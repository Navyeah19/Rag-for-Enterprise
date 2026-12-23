import { describe, it, expect, vi, beforeEach } from 'vitest';
import { act, renderHook } from '@testing-library/react';
import { useChat } from '../useChat';

const api = vi.hoisted(() => ({
  createConversation: vi.fn(),
  deleteConversation: vi.fn(),
  getConversation: vi.fn(),
  getConversations: vi.fn(),
  renameConversation: vi.fn(),
  searchConversations: vi.fn(),
  sendWorkspaceMessage: vi.fn(),
  streamKnowledgeChat: vi.fn(),
}));

vi.mock('../../services/api', () => api);

const conversations = [
  { id: 'conv-1', title: 'What is our company leave policy?' },
  { id: 'conv-2', title: 'Connector A D56F incident review' },
];

const transcripts = {
  'conv-1': {
    id: 'conv-1',
    title: 'What is our company leave policy?',
    messages: [
      { id: 'm-1', role: 'user', content: 'first question' },
      { id: 'm-2', role: 'assistant', content: 'first answer' },
    ],
  },
  'conv-2': {
    id: 'conv-2',
    title: 'Connector A D56F incident review',
    messages: [{ id: 'm-3', role: 'user', content: 'second question' }],
  },
};

describe('useChat conversation history', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.getConversations.mockResolvedValue(conversations);
    api.getConversation.mockImplementation(async (id) => transcripts[id]);
  });

  it('loads the messages of the conversation that was selected', async () => {
    const { result } = renderHook(() => useChat('enterprise'));

    await act(async () => {
      await result.current.refreshConversations();
    });
    expect(api.getConversations).toHaveBeenCalledWith('enterprise');
    expect(result.current.conversations.map((c) => c.title)).toEqual([
      'What is our company leave policy?',
      'Connector A D56F incident review',
    ]);

    await act(async () => {
      await result.current.selectConversation('conv-2');
    });
    expect(api.getConversation).toHaveBeenLastCalledWith('conv-2');
    expect(result.current.activeConversationId).toBe('conv-2');
    expect(result.current.activeConversation.id).toBe('conv-2');
    expect(result.current.activeConversation.messages.map((m) => m.content)).toEqual([
      'second question',
    ]);

    await act(async () => {
      await result.current.selectConversation('conv-1');
    });
    expect(result.current.activeConversation.messages.map((m) => m.content)).toEqual([
      'first question',
      'first answer',
    ]);
  });

  it('never renames conversations just by selecting them', async () => {
    const { result } = renderHook(() => useChat('enterprise'));

    await act(async () => {
      await result.current.selectConversation('conv-1');
    });

    expect(api.renameConversation).not.toHaveBeenCalled();
    expect(result.current.activeConversation.title).toBe('What is our company leave policy?');
    expect(result.current.conversations).toEqual([]);
  });

  it('ignores a stale conversation fetch when the user switches conversations rapidly', async () => {
    let resolveFirst;
    let resolveSecond;
    api.getConversation.mockImplementation((id) => {
      if (id === 'conv-1') {
        return new Promise((resolve) => { resolveFirst = resolve; });
      }
      return new Promise((resolve) => { resolveSecond = resolve; });
    });

    const { result } = renderHook(() => useChat('enterprise'));

    await act(async () => {
      await result.current.refreshConversations();
    });

    let p1;
    let p2;
    await act(async () => {
      p1 = result.current.selectConversation('conv-1');
      p2 = result.current.selectConversation('conv-2');
    });

    // Immediate seed prevents flashing back to the empty welcome screen.
    expect(result.current.activeConversationId).toBe('conv-2');
    expect(result.current.activeConversation.id).toBe('conv-2');
    expect(result.current.conversationLoading).toBe(true);

    await act(async () => {
      resolveSecond(transcripts['conv-2']);
      await p2;
    });
    expect(result.current.activeConversation.messages.map((m) => m.content)).toEqual(['second question']);

    // Stale response for conv-1 arrives late and must not overwrite conv-2.
    await act(async () => {
      resolveFirst(transcripts['conv-1']);
      await p1;
    });
    expect(result.current.activeConversationId).toBe('conv-2');
    expect(result.current.activeConversation.messages.map((m) => m.content)).toEqual(['second question']);
    expect(result.current.conversationLoading).toBe(false);
  });

  it('clears stale conversations and active chat when switching workspaces', async () => {
    const { result, rerender } = renderHook(({ ws }) => useChat(ws), {
      initialProps: { ws: 'enterprise' },
    });

    await act(async () => {
      await result.current.refreshConversations();
      await result.current.selectConversation('conv-1');
    });
    expect(result.current.activeConversationId).toBe('conv-1');
    expect(result.current.conversations).toHaveLength(2);

    rerender({ ws: 'upload' });
    expect(result.current.activeConversationId).toBeNull();
    expect(result.current.activeConversation).toBeNull();
    expect(result.current.conversations).toEqual([]);
  });
});

describe('useChat provider failures', () => {
  beforeEach(() => {
    vi.clearAllMocks();
    api.getConversations.mockResolvedValue(conversations);
    api.getConversation.mockImplementation(async (id) => transcripts[id]);
  });

  const streamFailure = (failure) => {
    api.streamKnowledgeChat.mockImplementation(async (_question, _filter, _onChunk, onError) => {
      const error = new Error(failure.message);
      error.code = failure.code;
      error.retryable = failure.retryable;
      onError(error);
    });
  };

  it('shows the backend message for a retryable streaming failure and keeps it retryable', async () => {
    streamFailure({
      code: 'RATE_LIMITED',
      message: 'The AI response service is temporarily rate-limited. Please try again in a moment.',
      retryable: true,
    });
    const { result } = renderHook(() => useChat('enterprise'));

    await act(async () => {
      await result.current.selectConversation('conv-1');
      await result.current.sendMessageStream('What is the leave policy?', 'conv-1');
    });

    const last = result.current.activeConversation.messages.at(-1);
    expect(last.role).toBe('assistant');
    expect(last.isError).toBe(true);
    expect(last.retryable).toBe(true);
    expect(last.content).toBe('The AI response service is temporarily rate-limited. Please try again in a moment.');
  });

  it('does not mark an exhausted-quota failure retryable', async () => {
    streamFailure({
      code: 'QUOTA_EXHAUSTED',
      message: 'The AI response service has reached its usage limit for now.',
      retryable: false,
    });
    const { result } = renderHook(() => useChat('enterprise'));

    await act(async () => {
      await result.current.selectConversation('conv-1');
      await result.current.sendMessageStream('What is the leave policy?', 'conv-1');
    });

    const last = result.current.activeConversation.messages.at(-1);
    expect(last.isError).toBe(true);
    expect(last.retryable).toBe(false);
    expect(last.content).toBe('The AI response service has reached its usage limit for now.');
  });
});
