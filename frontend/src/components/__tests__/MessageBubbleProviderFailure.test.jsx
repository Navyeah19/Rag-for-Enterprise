/**
 * A provider failure is a failed turn, not an answer.
 *
 * The bubble shows the backend's user-facing message and, only when the
 * failure is retryable and the turn is the latest one, an explicit retry.
 */
import { render, screen, fireEvent } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import MessageBubble from '../MessageBubble';

vi.mock('../../services/api', () => ({
  API_URL: 'http://127.0.0.1:8000',
  getAccessToken: () => 'mock-token',
}));

const failure = (over = {}) => ({
  id: 'm1',
  role: 'assistant',
  content: 'The AI response service is temporarily rate-limited. Please try again in a moment.',
  timestamp: '2026-11-04T10:00:00Z',
  citations: [],
  isError: true,
  retryable: true,
  ...over,
});

describe('MessageBubble after a provider failure', () => {
  it('offers a retry for a temporary failure and calls the regenerate handler', () => {
    const onRegenerate = vi.fn();
    render(
      <MessageBubble message={failure()} onRegenerate={onRegenerate} isLastAssistant />
    );

    expect(
      screen.getByText('The AI response service is temporarily rate-limited. Please try again in a moment.')
    ).toBeInTheDocument();
    fireEvent.click(screen.getByTestId('message-retry'));
    expect(onRegenerate).toHaveBeenCalledTimes(1);
  });

  it('does not offer a retry for a non-retryable failure such as exhausted quota', () => {
    render(
      <MessageBubble
        message={failure({
          content: 'The AI response service has reached its usage limit for now.',
          retryable: false,
        })}
        onRegenerate={vi.fn()}
        isLastAssistant
      />
    );

    expect(screen.queryByTestId('message-retry')).not.toBeInTheDocument();
  });

  it('keeps the retry on the latest assistant turn only', () => {
    render(<MessageBubble message={failure()} onRegenerate={vi.fn()} isLastAssistant={false} />);
    expect(screen.queryByTestId('message-retry')).not.toBeInTheDocument();
  });

  it('never shows a retry on the user bubble that asked the question', () => {
    render(
      <MessageBubble
        message={{ ...failure(), role: 'user', content: 'What is the leave policy?' }}
        onRegenerate={vi.fn()}
        isLastAssistant
      />
    );
    expect(screen.queryByTestId('message-retry')).not.toBeInTheDocument();
  });

  it('shows Switch to Groq and Switch to Gemini buttons when providerOffline is true', () => {
    const onSwitchProvider = vi.fn();
    render(
      <MessageBubble
        message={failure({ providerOffline: true })}
        onRegenerate={vi.fn()}
        onSwitchProvider={onSwitchProvider}
        isLastAssistant
      />
    );

    fireEvent.click(screen.getByTestId('switch-groq'));
    expect(onSwitchProvider).toHaveBeenCalledWith('groq');

    fireEvent.click(screen.getByTestId('switch-gemini'));
    expect(onSwitchProvider).toHaveBeenCalledWith('gemini');
  });
});
