import { render, screen, waitFor, fireEvent } from '@testing-library/react';
import { describe, it, expect, vi, beforeEach, afterEach } from 'vitest';
import KnowledgePanel from '../KnowledgePanel';

vi.mock('react-hot-toast', () => ({
  default: Object.assign(vi.fn(), { success: vi.fn(), error: vi.fn() }),
}));

vi.mock('../../services/api', () => ({
  kbListDocuments: vi.fn().mockResolvedValue([]),
  kbGetStats: vi.fn().mockResolvedValue({
    total_documents: 129,
    total_chunks: 2754,
    indexed_documents: 122,
    pending_documents: 0,
    failed_documents: 0,
    skipped_documents: 7,
  }),
  kbStartIndexJob: vi.fn(),
  kbGetIndexJob: vi.fn(),
  kbAddDocument: vi.fn(),
  kbReplaceDocument: vi.fn(),
  kbRemoveDocument: vi.fn(),
  kbReindexDocument: vi.fn(),
  kbGetHealth: vi.fn().mockResolvedValue({}),
  kbGetVersions: vi.fn().mockResolvedValue([]),
  kbGetSyncStatus: vi.fn().mockResolvedValue({}),
  kbRunSync: vi.fn(),
  kbFileUrl: (name) => `http://x/file/${name}`,
}));

const importApi = async () => import('../../services/api');

const badge = () => screen.getByTestId('index-status');

describe('KnowledgePanel indexing badge', () => {
  beforeEach(() => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
  });

  afterEach(() => {
    vi.useRealTimers();
    vi.clearAllMocks();
  });

  it('adopts the outcome the server reports when the panel opens', async () => {
    const api = await importApi();
    api.kbGetIndexJob.mockResolvedValue({ status: 'success', total: 129, processed: 129, message: 'done' });

    render(<KnowledgePanel />);

    await waitFor(() => expect(badge().textContent).toContain('Indexed'));
    expect(badge().textContent).not.toContain('Index Failed');
  });

  it('reports Index Failed only when the server says the job failed', async () => {
    const api = await importApi();
    api.kbGetIndexJob.mockResolvedValue({ status: 'failed', message: 'boom' });

    render(<KnowledgePanel />);

    await waitFor(() => expect(badge().textContent).toContain('Index Failed'));
  });

  it('does not call an unreadable progress an indexing failure', async () => {
    const api = await importApi();
    api.kbGetIndexJob.mockResolvedValue({ status: 'idle' });
    api.kbStartIndexJob.mockResolvedValue({ accepted: true, job: { status: 'running', total: 129, processed: 0 } });
    api.kbGetIndexJob.mockRejectedValue(new Error('socket hang up'));

    render(<KnowledgePanel />);

    fireEvent.click(screen.getByRole('button', { name: /re-index all documents/i }));

    // First misses are transport noise: the badge must stay on the running job.
    for (let attempt = 0; attempt < 2; attempt += 1) {
      await waitFor(() => expect(api.kbGetIndexJob).toHaveBeenCalledTimes(attempt + 2));
      vi.advanceTimersByTime(2000);
    }
    expect(badge().textContent).toContain('Indexing...');
    expect(badge().textContent).not.toContain('Index Failed');

    // A read that keeps failing says the progress is unreadable, nothing more.
    await waitFor(() => expect(api.kbGetIndexJob).toHaveBeenCalledTimes(4));
    vi.advanceTimersByTime(2000);
    await waitFor(() => expect(badge().textContent).toContain('Progress Unreadable'));
    expect(badge().textContent).not.toContain('Index Failed');
  });

  it('returns to the server truth once a read succeeds again', async () => {
    const api = await importApi();
    api.kbGetIndexJob.mockRejectedValue(new Error('socket hang up'));
    api.kbStartIndexJob.mockResolvedValue({ accepted: true, job: { status: 'running', total: 129, processed: 0 } });

    render(<KnowledgePanel />);

    fireEvent.click(screen.getByRole('button', { name: /re-index all documents/i }));
    await waitFor(() => expect(api.kbGetIndexJob).toHaveBeenCalledTimes(2));

    api.kbGetIndexJob.mockResolvedValue({ status: 'success', total: 129, processed: 129, message: 'done' });
    vi.advanceTimersByTime(2000);

    await waitFor(() => expect(badge().textContent).toContain('Indexed'));
  });
});
