/**
 * A chat answer the model could not finish must not read as a finished one.
 *
 * The incomplete warning arrives with the persisted message metadata (the send
 * path refetches the conversation), so these guard that the bubble shows the
 * backend's own notice, keeps the partial text, and offers a retry only where
 * a retry makes sense.
 */
import { render, screen, fireEvent } from '@testing-library/react';
import { describe, it, expect, vi } from 'vitest';
import MessageBubble from '../MessageBubble';

vi.mock('../../services/api', () => ({
  API_URL: 'http://127.0.0.1:8000',
  getAccessToken: () => 'mock-token',
}));

const NOTICE = 'Incomplete answer: the model reached its output limit before finishing.';

const answer = (over = {}) => ({
  id: 'm1',
  role: 'assistant',
  content: '**Employee ID',
  timestamp: '2026-11-01T10:00:00Z',
  citations: [],
  ...over,
});

describe('MessageBubble with an unfinished answer', () => {
  it('shows the warning the backend persisted, next to the partial answer', () => {
    render(
      <MessageBubble
        message={answer({ incomplete: { is_incomplete: true, reason: 'output_budget_exhausted', notice: NOTICE } })}
      />
    );

    expect(screen.getByTestId('message-incomplete')).toBeInTheDocument();
    expect(screen.getByText(NOTICE, { exact: false })).toBeInTheDocument();
    expect(screen.getByText('**Employee ID', { exact: false })).toBeInTheDocument();
  });

  it('leaves the retry to the answer action bar, which the notice points at', () => {
    const onRegenerate = vi.fn();
    render(
      <MessageBubble
        message={answer({ incomplete: { is_incomplete: true, notice: NOTICE } })}
        onRegenerate={onRegenerate}
        isLastAssistant
      />
    );

    // One retry control, not a duplicate inside the warning.
    expect(screen.getAllByTitle('Regenerate')).toHaveLength(1);
    fireEvent.click(screen.getByTitle('Regenerate'));
    expect(onRegenerate).toHaveBeenCalledTimes(1);
  });

  it('says nothing when the answer was completed', () => {
    render(
      <MessageBubble
        message={answer({ content: 'Employees receive 20 days of paid time off.', incomplete: { is_incomplete: false, reason: null, notice: '' } })}
      />
    );
    expect(screen.queryByTestId('message-incomplete')).not.toBeInTheDocument();
  });

  it('stays quiet for a user bubble and for answers written before this warning existed', () => {
    const { rerender } = render(<MessageBubble message={answer({ role: 'user', incomplete: { is_incomplete: true, notice: NOTICE } })} />);
    expect(screen.queryByTestId('message-incomplete')).not.toBeInTheDocument();

    rerender(<MessageBubble message={answer()} />);
    expect(screen.queryByTestId('message-incomplete')).not.toBeInTheDocument();
  });
});
